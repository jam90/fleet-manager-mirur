"""Sincronización del catálogo (`catalog/`) con un MiR (docs/plan-admin.md §3).

El catálogo guarda sessions, mapas, positions, sonidos, zonas, grupos y
missions con **GUIDs comunes en toda la flota** (§4). Este módulo lleva a un robot
una **selección** de ese catálogo:

1. `Catalog.closure(seleccion)` añade lo que la selección necesita (una
   mission arrastra su grupo, su session, sus positions, sus sub-missions y
   sus sonidos; una position o una zona, su mapa) y lo ordena por
   dependencias.
2. `fetch_view(client, ...)` lee del robot solo lo que hace falta comparar.
3. `plan(...)` — **puro, sin red** — compara y decide una operación por
   recurso: crear, igual (no se toca), distinta (no se toca) o, para las
   distintas que se piden en `replace`, sustituir (una mission se borra y se
   vuelve a crear con el mismo GUID, decisión 117; una position, zona o mapa
   se corrige en su sitio, decisiones 124 y 178). La entrada de un marcador
   recién creado se coloca sola en su pose; una que ya estaba y se ha movido
   en el robot es una distinta más (decisión 213).
4. `apply(...)` ejecuta las operaciones por REST e informa de cada una.

Además, `MirSync.check()` dice qué recursos del catálogo tiene el robot
(decisiones 86–88): la comprobación **rápida** solo mira si existe cada GUID
(una lectura por tipo de recurso) y detecta lo que **falta**; la
**completa** compara el contenido (es la vista previa de todo el catálogo)
y detecta además lo **distinto**. Lo que el robot **debe** tener sale de las
missions de su `fleet.yaml` y sus dependencias.

Así sincronizar una mission suelta es barato: sus dependencias que el robot
ya tiene salen "igual" y no generan escrituras.

Qué lleva GUID nuestro y qué no (decisiones 77 y 78 de docs/avance.md): la
entrada de un marcador o cargador, el docking offset y las actions de una
mission los crea el MiR con sus propios GUIDs; se localizan por su padre.
Lo mismo las actions de una zona y sus parámetros: en el catálogo van sin
GUID.

Las actions de una mission van en **orden de árbol** (cada contenedora
antes de las de dentro) y una action anidada dice dónde está con
`scope: {"index": i, "parameter": p}`: la posición `i` de la contenedora en
la lista y el parámetro (`true`, `content`, `try`…) del que cuelga. No con
su `priority`: el MiR la numera dentro de cada bloque (las de dentro de un
`loop` vuelven a empezar), así que se repite (decisión 229).
"""
from __future__ import annotations

import base64
import json
import logging
import re
import threading
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable

from fm.adapters.mir.client import MirApiError, MirClient

log = logging.getLogger("fm.mir.sync")

PREFIX = "imperialfleet"
# Tipos de position que el MiR crea solo al crear su madre (entrada de
# marcador VL = 12, de cargador = 21).
AUTO_CHILD_TYPES = (12, 21)
# Recursos de fábrica: mismo GUID en todos los MiR, se referencian tal cual.
FACTORY = "mirconst-"
GUIDISH = re.compile(r"^[0-9a-z]{8}-[0-9a-z]{4}-[0-9a-z]{4}-[0-9a-z]{4}-[0-9a-z]{12}$")
POSE = ("pos_x", "pos_y", "orientation")
POSE_TOL = 1e-3
MAP_FIELDS = ("name", "session_id", "resolution", "origin_x", "origin_y", "origin_theta")
# Lo que se compara y se corrige con PUT del docking offset de un marcador.
OFFSET_FIELDS = ("x_offset", "y_offset", "orientation_offset")
# Lo que se compara y se escribe de una zona (decisión 124). `type_id` no se
# puede cambiar con PUT (el MiR lo ignora, probado en mir-2 el 2026-10-29).
ZONE_FIELDS = ("name", "type_id", "shape_type", "stroke_width", "direction", "polygon", "actions")

# Campos que `Catalog.load` añade al leer y que no se escriben en disco.
LOAD_ONLY = ("_actions_error",)

# tipo del GUID → carpeta del catálogo. El orden es el de despliegue.
FOLDERS = {
    "session": "sessions",
    "map": "maps",
    "position": "positions",
    "sound": "sounds",
    "zone": "zones",            # después de los sonidos: una zona de sonido usa uno
    "missiongrp": "mission_groups",
    "mission": "missions",
}
KIND_ORDER = {k: i for i, k in enumerate(FOLDERS)}
def n_actions(n: int) -> str:
    """«1 acción», «4 acciones»: los bloques de una misión, para la web."""
    return f"{n} acción" if n == 1 else f"{n} acciones"


KIND_LABEL = {"session": "session", "map": "mapa", "position": "position",
              "sound": "sonido", "zone": "zona", "missiongrp": "grupo", "mission": "mission"}


# --------------------------------------------------------------------- GUIDs
def std_guid(tipo: str, inst: int, padre: int, numero: int) -> str:
    """GUID estándar: `imperialfleet-<tipo relleno a 10>-II-PPPP-NNN` (36 caracteres)."""
    g = f"{PREFIX}-{tipo.ljust(10, '0')}-{inst:02d}-{padre:04d}-{numero:03d}"
    assert len(g) == 36, g
    return g


def parse_std(guid: str) -> tuple[str, int, int, int]:
    """Inversa de std_guid: (tipo, inst, padre, número)."""
    _, tipo, inst, padre, numero = guid.split("-")
    return tipo.rstrip("0"), int(inst), int(padre), int(numero)


def is_std(value) -> bool:
    return isinstance(value, str) and value.startswith(PREFIX + "-") and len(value) == 36


def mission_group_body(d: dict) -> dict:
    """Lo que se manda al MiR para crear un grupo del catálogo: solo el nombre
    es nuestro; prioridad, `feature` e icono, los de un grupo hecho en su web."""
    return {"guid": d["guid"], "name": d["name"], "priority": 0, "feature": "default", "icon": ""}


def guess_input_kind(param: dict) -> str:
    """Tipo de un input de Blockly por su parámetro en la mission capturada:
    el de un bloque de movimiento (`id: position`) o con un GUID de position
    como valor por defecto es una position; con un número, un número; lo
    demás, texto. Es solo una propuesta para el formulario."""
    value = param.get("value")
    if param.get("id") == "position" or (isinstance(value, str) and "position" in value):
        return "position"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return "number"
    return "text"


# ------------------------------------------------------------------ catálogo
@dataclass
class Catalog:
    root: Path
    items: dict[str, dict] = field(default_factory=dict)   # GUID → documento
    # Borradores: creados vacíos desde la pestaña Crear (fm/adapters/mir/create.py)
    # y aún sin capturar. Reservan su número de GUID, pero no se despliegan ni
    # cuentan como "lo que el robot debe tener" hasta capturarlos.
    drafts: dict[str, dict] = field(default_factory=dict)

    @classmethod
    def load(cls, root: Path) -> "Catalog":
        cat = cls(Path(root))
        for folder in FOLDERS.values():
            for f in sorted((cat.root / folder).glob("*.json")):
                d = json.loads(f.read_text(encoding="utf-8"))
                for k in LOAD_ONLY:           # se recalcula siempre; no debería estar en disco
                    d.pop(k, None)
                if folder == "missions" and d.get("actions"):
                    try:
                        d["actions"] = upgrade_actions(d["actions"])
                    except ValueError as e:
                        # Se carga igual (se ve en la web), pero no se despliega.
                        d["_actions_error"] = f"{e}: vuelve a capturarla"
                        log.warning("catálogo: %s (%s): %s", d.get("name"), d["guid"], d["_actions_error"])
                (cat.drafts if d.get("borrador") else cat.items)[d["guid"]] = d
        return cat

    @staticmethod
    def kind(guid: str) -> str:
        return parse_std(guid)[0]

    def site_of(self, guid: str) -> str | None:
        """Site al que pertenece un recurso (decisión 129, fase 2): el suyo si
        es un site, el de su mapa si es una position o una zona, y el campo
        `session_id` en mapas y missions. Grupos y sonidos son de toda la
        flota: None. Mira también los borradores."""
        d = self.items.get(guid) or self.drafts.get(guid)
        if d is None:
            return None
        k = self.kind(guid)
        if k == "session":
            return guid
        if k in ("map", "mission"):
            return d.get("session_id")
        if k in ("position", "zone"):
            return self.site_of(d["map_id"]) if d.get("map_id") else None
        return None

    def maps_of(self, guid: str, seen: set[str] | None = None) -> set[str]:
        """Mapas a los que está atada una mission (decisión 131): los de sus
        positions FIJAS y los de las sub-missions que carga. Una position que
        llega como input no ata: el FM la busca por nombre en el mapa activo
        de cada robot. Vacío = vale en cualquier mapa."""
        d = self.items.get(guid) or self.drafts.get(guid)
        seen = set() if seen is None else seen
        if d is None or self.kind(guid) != "mission" or guid in seen:
            return set()
        seen.add(guid)
        out: set[str] = set()
        for a in d["actions"]:
            for p in a["parameters"]:
                v = p["value"]
                if p.get("input_name") or not is_std(v):
                    continue
                if self.kind(v) == "position" and (self.items.get(v) or {}).get("map_id"):
                    out.add(self.items[v]["map_id"])
                elif self.kind(v) == "mission":
                    out |= self.maps_of(v, seen)
        return out

    def map_names(self, maps: Iterable[str]) -> list[str]:
        return sorted((self.items.get(m) or {}).get("name", m) for m in maps)

    def entry_of(self, parent: str) -> str | None:
        """Entrada (creada por el MiR) de un marcador o cargador del catálogo."""
        return next((g for g, d in self.items.items()
                     if d.get("creada_por_mir") and d.get("parent_id") == parent), None)

    def deps(self, guid: str) -> set[str]:
        """Recursos del catálogo que tienen que existir antes que `guid`."""
        d, k = self.items[guid], self.kind(guid)
        if k == "map":
            return {d["session_id"]}
        if k == "position":
            return {d["map_id"]} | ({d["parent_id"]} if d.get("parent_id") else set())
        if k == "zone":
            return {d["map_id"]} | {p["value"] for a in d["actions"] for p in a["parameters"]
                                    if is_std(p["value"])}
        if k == "mission":
            refs = {p["value"] for a in d["actions"] for p in a["parameters"] if is_std(p["value"])}
            return {d["group_id"], d["session_id"]} | refs
        return set()

    def closure(self, selected: Iterable[str]) -> list[str]:
        """Selección + todo lo que necesita, en orden de despliegue."""
        todo, out = list(selected), set()
        while todo:
            g = todo.pop()
            if g in out:
                continue
            if g not in self.items:
                raise ValueError(f"{g} no está en el catálogo")
            out.add(g)
            todo += self.deps(g)
            # Un marcador o cargador arrastra su entrada (hay que dejarla en su sitio).
            child = self.entry_of(g) if self.kind(g) == "position" else None
            if child:
                todo.append(child)
        # Missions: la llamada por load_mission antes que la que llama.
        missions: list[str] = []

        def visit(g: str, path: tuple = ()) -> None:
            if g in missions:
                return
            if g in path:
                raise ValueError("load_mission circular: " + " → ".join(path + (g,)))
            for dep in sorted(x for x in self.deps(g) if self.kind(x) == "mission"):
                visit(dep, path + (g,))
            missions.append(g)
        for g in sorted(x for x in out if self.kind(x) == "mission"):
            visit(g)
        rest = sorted((x for x in out if self.kind(x) != "mission"),
                      key=lambda x: (KIND_ORDER[self.kind(x)], x))
        return rest + missions

    def map_png(self, guid: str) -> bytes:
        return (self.root / "maps" / self.items[guid]["base_map"]).read_bytes()

    def sound_bytes(self, guid: str) -> bytes:
        return (self.root / "sounds" / self.items[guid]["sound"]).read_bytes()

    def summary(self) -> list[dict]:
        """Lista para la UI: un elemento por recurso, en orden de despliegue."""
        out = []
        for g in sorted(self.items, key=lambda x: (KIND_ORDER[self.kind(x)], x)):
            d, k = self.items[g], self.kind(g)
            parent = d.get("group_id") or d.get("map_id") or d.get("session_id")
            extra = ""
            if k == "position":
                extra = f"tipo {d['type_id']}"
            elif k == "zone":
                extra = zone_label(d["type_id"])
            elif k == "mission":
                maps = self.map_names(self.maps_of(g))
                extra = n_actions(len(d['actions'])) + (f" · mapa {', '.join(maps)}" if maps else "")
            o = d.get("_origen", {})
            # `deps`: lo que usa (para «Usa» y «Lo usan» de la ficha del Catálogo).
            out.append({"guid": g, "kind": k, "name": d["name"], "parent": parent, "extra": extra,
                        "site": self.site_of(g), "deps": sorted(self.deps(g)),
                        "auto": bool(d.get("creada_por_mir")), "parent_id": d.get("parent_id"),
                        "origin": o.get("robot", ""), "captured": o.get("capturado", ""),
                        "origin_group": o.get("grupo", "")})
        return out


# ------------------------------------------------------------- vista robot
@dataclass
class RobotView:
    """Lo que hay en el robot de los recursos que interesan (por GUID)."""
    sessions: dict[str, dict] = field(default_factory=dict)
    maps: dict[str, dict] = field(default_factory=dict)
    positions: dict[str, dict] = field(default_factory=dict)   # todas las de los mapas del catálogo
    sounds: dict[str, dict] = field(default_factory=dict)
    zones: dict[str, dict] = field(default_factory=dict)       # todas las de los mapas del catálogo, normalizadas
    groups: dict[str, dict] = field(default_factory=dict)
    missions: dict[str, dict] = field(default_factory=dict)    # {name, group_id, actions normalizadas}
    offsets: dict[str, dict] = field(default_factory=dict)     # position → su docking offset en el robot
    active_map: str | None = None                              # mapa activo del robot

    def entry_of(self, parent: str) -> dict | None:
        return next((p for p in self.positions.values() if p.get("parent_id") == parent), None)


def tree_actions(acts: list[dict]) -> list[tuple[dict, dict | None]]:
    """Actions del robot (con GUID y `scope_reference`) en orden de árbol, cada
    una con su `scope` del catálogo (`{"index", "parameter"}` o None).

    El MiR numera la `priority` dentro de cada bloque: las de un `loop` o un
    `if` empiezan otra vez (visto con `cogerv2`, 2026-12-09). Por eso se
    ordena por bloque: las de primer nivel por priority y, tras cada una, las
    de cada parámetro suyo, por priority, recursivamente. Así la contenedora
    va siempre antes que sus hijas, que es el orden en que hay que crearlas."""
    owner = {p["guid"]: (x["guid"], p["id"]) for x in acts for p in x["parameters"]}
    children: dict[tuple[str, str] | None, list[dict]] = {}
    for x in acts:
        children.setdefault(owner.get(x["scope_reference"]) if x["scope_reference"] else None, []).append(x)
    out: list[dict] = []

    def visit(key) -> None:
        for x in sorted(children.get(key, []), key=lambda a: a["priority"]):
            out.append(x)
            for p in x["parameters"]:
                visit((x["guid"], p["id"]))
    visit(None)
    # Una que apunta a un parámetro que no existe (no debería pasar): al final,
    # para que no se pierda y la comparación con el catálogo la vea distinta.
    seen = {x["guid"] for x in out}
    out += sorted((x for x in acts if x["guid"] not in seen), key=lambda a: a["priority"])
    index = {x["guid"]: i for i, x in enumerate(out)}
    result = []
    for x in out:
        own = owner.get(x["scope_reference"]) if x["scope_reference"] else None
        result.append((x, {"index": index[own[0]], "parameter": own[1]} if own else None))
    return result


def normalized_actions(client: MirClient, mission_guid: str) -> list[dict]:
    """Actions de una mission del robot con el formato del catálogo: en orden
    de árbol, sin GUIDs, y el anidamiento como (posición de la contenedora,
    parámetro); ver `tree_actions`."""
    acts = [client._req("GET", f"missions/{mission_guid}/actions/{x['guid']}")
            for x in client._req("GET", f"missions/{mission_guid}/actions")]
    return [{"priority": x["priority"], "action_type": x["action_type"], "scope": scope,
             "parameters": [{"id": p["id"], "value": p["value"], "input_name": p["input_name"]}
                            for p in x["parameters"]]}
            for x, scope in tree_actions(acts)]


def upgrade_actions(actions: list[dict]) -> list[dict]:
    """Actions del catálogo en el formato de antes del 2026-12-09
    (`scope: {"action": <priority de la contenedora>}`, en orden de
    priority) → formato actual. Solo vale si cada contenedora tiene una
    priority que no se repite; si no, no se sabe de cuál cuelga cada una y
    lanza ValueError. Sin anidamiento, o ya en el formato nuevo, no cambia."""
    if not any(a.get("scope") and "action" in a["scope"] for a in actions):
        return actions
    by_prio: dict[int, list[int]] = {}
    for i, a in enumerate(actions):
        by_prio.setdefault(a["priority"], []).append(i)
    # Se reconstruye la forma del robot (GUIDs inventados) y se ordena igual.
    fake = []
    for i, a in enumerate(actions):
        ref = None
        if a.get("scope"):
            owners = by_prio.get(a["scope"]["action"], [])
            if len(owners) != 1:
                raise ValueError(f"actions capturadas con el formato antiguo y priority {a['scope']['action']} "
                                 "repetida: no se sabe de qué bloque cuelga cada una")
            ref = f"{owners[0]}/{a['scope']['parameter']}"
        fake.append({**a, "guid": str(i), "scope_reference": ref,
                     "parameters": [{**p, "guid": f"{i}/{p['id']}"} for p in a["parameters"]]})
    return [{"priority": x["priority"], "action_type": x["action_type"], "scope": scope,
             "parameters": [{k: v for k, v in p.items() if k != "guid"} for p in x["parameters"]]}
            for x, scope in tree_actions(fake)]


def zone_label(type_id: int) -> str:
    from fm.adapters.mir.create import ZONE_TYPES
    return ZONE_TYPES[type_id]["label"] if type_id in ZONE_TYPES else f"tipo {type_id}"


def normalized_zone(z: dict) -> dict:
    """Zona del robot con el formato del catálogo: solo `ZONE_FIELDS` y
    `map_id`, y las actions sin GUIDs (el MiR pone uno a cada action y a cada
    parámetro, y en `type` el nombre que enseña su web)."""
    return {"name": z["name"], "type_id": z["type_id"], "shape_type": z.get("shape_type", "shape"),
            "stroke_width": z.get("stroke_width", 0.0), "direction": z.get("direction", 0.0),
            "polygon": [{"x": q["x"], "y": q["y"]} for q in z["polygon"]],
            "actions": [{"type_id": a["type_id"],
                         "parameters": [{"name": p["name"], "value": p["value"]} for p in a["parameters"]]}
                        for a in z.get("actions", [])],
            "map_id": z["map_id"]}


def zone_diff(have: dict, d: dict) -> list[str]:
    """Campos en que difieren dos zonas normalizadas (vértices con `POSE_TOL`)."""
    out = [f for f in ("name", "type_id", "shape_type", "actions", "map_id") if have.get(f) != d[f]]
    if any(abs(have[f] - d[f]) > POSE_TOL for f in ("stroke_width", "direction")):
        out.append("forma")
    a, b = have["polygon"], d["polygon"]
    if len(a) != len(b) or any(abs(p["x"] - q["x"]) > POSE_TOL or abs(p["y"] - q["y"]) > POSE_TOL
                               for p, q in zip(a, b)):
        out.append("polígono")
    return out


def fetch_view(client: MirClient, cat: Catalog, guids: list[str]) -> RobotView:
    """Lee del robot lo necesario para planificar `guids` (solo GET)."""
    v = RobotView()
    want = {k: [g for g in guids if cat.kind(g) == k] for k in FOLDERS}
    v.sessions = {s["guid"]: s for s in client._req("GET", "sessions")}
    v.sounds = {s["guid"]: s for s in client._req("GET", "sounds")}
    v.groups = {s["guid"]: s for s in client._req("GET", "mission_groups")}
    robot_maps = {m["guid"] for m in client._req("GET", "maps")}
    maps_needed = {g for g in guids if cat.kind(g) == "map"}
    for g in maps_needed & robot_maps:
        v.maps[g] = client._req("GET", f"maps/{g}")
        for p in client._req("GET", f"maps/{g}/positions"):
            v.positions[p["guid"]] = client._req("GET", f"positions/{p['guid']}")
        for z in client._req("GET", f"maps/{g}/zones"):
            v.zones[z["guid"]] = normalized_zone(client._req("GET", f"zones/{z['guid']}"))
    # Docking offset de los marcadores (el del catálogo es el que se calibró):
    # un marcador recalibrado puede cambiar solo el offset.
    for g in want["position"]:
        if g in v.positions and cat.items[g].get("docking_offsets"):
            offs = client._req("GET", f"positions/{g}/docking_offsets")
            if offs:
                v.offsets[g] = client._req("GET", f"docking_offsets/{offs[0]['guid']}")
    if maps_needed & robot_maps:
        v.active_map = client._req("GET", "status").get("map_id")
    robot_missions = {m["guid"] for m in client._req("GET", "missions")}
    for g in set(want["mission"]) & robot_missions:
        m = client._req("GET", f"missions/{g}")
        v.missions[g] = {"name": m["name"], "group_id": m["group_id"],
                         "actions": normalized_actions(client, g)}
    return v


def presence(client: MirClient, cat: Catalog) -> dict[str, bool]:
    """Comprobación rápida: ¿existe en el robot cada GUID del catálogo? Una
    lectura por tipo de recurso. La entrada de un marcador no tiene nuestro
    GUID en el robot: se da por presente si lo está su marcador."""
    have: set[str] = set()
    for path in ("sessions", "maps", "positions", "sounds", "zones", "mission_groups", "missions"):
        have |= {x["guid"] for x in client._req("GET", path)}
    return {g: (d["parent_id"] in have if d.get("creada_por_mir") else g in have)
            for g, d in cat.items.items()}


# ----------------------------------------------------------------- plan
@dataclass
class Op:
    guid: str
    kind: str
    name: str
    verb: str                   # crear | corregir | igual | distinta | sustituir
    detail: str = ""
    warning: str = ""
    status: str = "pendiente"   # pendiente | hecho | error | saltada | sin cambios
    target: str | None = None   # GUID en el robot (entrada de marcador a corregir)
    replaceable: bool = False   # distinta y se puede sustituir (la UI enseña la casilla)

    def to_dict(self) -> dict:
        return asdict(self)


def _pose_differs(a: dict, b: dict) -> bool:
    return any(abs(a[k] - b[k]) > POSE_TOL for k in POSE)


def _offset_differs(cat_offsets: list[dict], robot: dict | None) -> bool:
    """¿Difiere el docking offset del robot del del catálogo? Sin uno de los
    dos no se compara (no hay nada que corregir con PUT)."""
    if not cat_offsets or robot is None:
        return False
    return any(abs(float(cat_offsets[0].get(k) or 0) - float(robot.get(k) or 0)) > POSE_TOL for k in OFFSET_FIELDS)


def _fmt_pose(p: dict) -> str:
    return f"({p['pos_x']:.3f}, {p['pos_y']:.3f}, {p['orientation']:.1f}°)"


def plan(cat: Catalog, view: RobotView, guids: list[str], serial: str,
         map_png_b64: Callable[[str], str] | None = None, replace: Iterable[str] = ()) -> list[Op]:
    """Una operación por recurso de `guids` (ya en orden). Puro: no hay red.

    `map_png_b64(guid)` da la imagen del catálogo en base64 para comparar el
    `base_map`; por defecto la lee del catálogo. `replace`: recursos que, si
    salen distintos, se sustituyen: missions (se borran y se crean, decisión
    117), zonas (124), positions y mapas (178; estos tres, corregidos en su
    sitio con PUT)."""
    replace = set(replace)
    png = map_png_b64 or (lambda g: base64.b64encode(cat.map_png(g)).decode())
    ops: list[Op] = []
    for g in guids:
        d, k = cat.items[g], cat.kind(g)
        op = Op(g, k, d["name"], "crear")
        if k in ("session", "missiongrp", "sound"):
            have = {"session": view.sessions, "missiongrp": view.groups, "sound": view.sounds}[k].get(g)
            if have is not None:
                op.verb = "igual" if have.get("name") == d["name"] else "distinta"
                if op.verb == "distinta":
                    op.detail = f"en el robot se llama {have.get('name')!r}"
        elif k == "map":
            have = view.maps.get(g)
            if have is not None:
                diff = [f for f in MAP_FIELDS if have.get(f) != d[f]]
                if have.get("base_map") != png(g):
                    diff.append("imagen")
                op.verb = "distinta" if diff else "igual"
                op.detail = ("difiere: " + ", ".join(diff)) if diff else ""
                # El site de un mapa no se cambia con PUT (no se ha probado y no tiene sentido).
                op.replaceable = bool(diff) and "session_id" not in diff
                if op.replaceable and g in replace:
                    op.verb = "sustituir"
                    op.detail = f"corregir en su sitio ({op.detail})"
                    if view.active_map == g:
                        op.warning = "es su mapa activo: después, comprueba en su web que sigue bien localizado"
        elif k == "position" and d.get("creada_por_mir"):
            have = view.entry_of(d["parent_id"])
            if have is None:
                # La crea el MiR al crear su marcador, donde él quiere: `apply`
                # la lleva a la pose del catálogo sin preguntar (no hay nada que perder).
                op.detail = "la crea el MiR con su madre; se deja en su sitio"
            else:
                op.target = have["guid"]
                if _pose_differs(have, d):
                    # Ya estaba y alguien la ha movido en el robot (quizá a propósito, para
                    # que ese robot atraque mejor): como cualquier position distinta, solo
                    # se toca con «Sustituir» (decisión 213; antes se corregía sola).
                    op.verb = "distinta"
                    op.detail = f"difiere: pose de la entrada {_fmt_pose(have)}, en el catálogo {_fmt_pose(d)}"
                    op.replaceable = True
                    if g in replace:
                        op.verb = "sustituir"
                        op.detail = f"mover la entrada {_fmt_pose(have)} → {_fmt_pose(d)}"
                else:
                    op.verb = "igual"
        elif k == "position":
            have = view.positions.get(g)
            if have is not None:
                diff = [f for f in ("name", "type_id", "map_id") if have.get(f) != d[f]]
                if _pose_differs(have, d):
                    diff.append("pose")
                if _offset_differs(d.get("docking_offsets"), view.offsets.get(g)):
                    diff.append("docking offset")
                op.verb = "distinta" if diff else "igual"
                op.detail = ("difiere: " + ", ".join(diff)) if diff else ""
                # El tipo no se puede cambiar en el MiR (decisión 119), ni el mapa de una position.
                op.replaceable = bool(diff) and "type_id" not in diff and "map_id" not in diff
                if diff and not op.replaceable:
                    op.detail += " (el tipo o el mapa no se cambian en el robot: retírala y vuelve a crearla)"
                if op.replaceable and g in replace:
                    op.verb = "sustituir"
                    op.detail = f"corregir en su sitio ({op.detail})"
            # El offset es del robot del que se trajo por última vez (#19).
            calib = (d.get("_recapturado") or d.get("_origen") or {}).get("robot")
            if d.get("docking_offsets") and calib not in (None, serial):
                op.warning = f"docking offset calibrado con {calib}: comprobar el atraque en {serial}"
        elif k == "zone":
            have = view.zones.get(g)
            if have is None:
                op.detail = zone_label(d["type_id"])
            else:
                diff = zone_diff(have, d)
                op.verb = "distinta" if diff else "igual"
                op.detail = ("difiere: " + ", ".join(diff)) if diff else ""
                op.replaceable = bool(diff)
                if diff and g in replace:
                    op.verb = "sustituir"
                    op.detail = (f"borrar y volver a crear ({op.detail})" if "type_id" in diff
                                 else f"corregir en su sitio ({op.detail})")
        elif k == "mission":
            have = view.missions.get(g)
            if have is None:
                op.detail = n_actions(len(d['actions']))
            else:
                diff = [f for f in ("name", "group_id") if have.get(f) != d[f]]
                if have["actions"] != d["actions"]:
                    diff.append("actions")
                op.verb = "distinta" if diff else "igual"
                op.detail = ("difiere: " + ", ".join(diff)) if diff else ""
                op.replaceable = bool(diff)
                if diff and g in replace:
                    op.verb = "sustituir"
                    op.detail = f"borrar y volver a crear con {n_actions(len(d['actions']))} ({op.detail})"
                    # El MiR deja borrarla aunque otra la cargue (`load_mission`
                    # guarda el GUID y vuelve a valer al recrearla, probado en
                    # mir-2 el 2026-10-23): se avisa, no se bloquea.
                    users = sorted(cat.items[u]["name"] for u in view.missions
                                   if u != g and u in cat.items and g in cat.deps(u))
                    if users:
                        op.warning = f"la cargan {', '.join(users)}: unos segundos sin ella"
        if op.verb == "distinta":
            op.detail += " — no se toca (márcala para sustituirla)" if op.replaceable else " — no se toca"
        ops.append(op)
    return ops


# ----------------------------------------------------------------- apply
Progress = Callable[[Op], None]


def apply(client: MirClient, cat: Catalog, ops: list[Op], progress: Progress = lambda op: None) -> list[Op]:
    """Ejecuta `ops` en orden. Si una falla, las que dependen de ella se saltan."""
    failed: set[str] = set()
    for op in ops:
        if op.verb in ("igual", "distinta"):
            op.status = "sin cambios"
            progress(op)
            continue
        blocked = cat.deps(op.guid) & failed
        if blocked:
            op.status, op.detail = "saltada", f"falló antes: {', '.join(sorted(blocked))}"
            failed.add(op.guid)
            progress(op)
            continue
        try:
            _apply_one(client, cat, op)
            op.status = "hecho"
        except Exception as e:      # noqa: BLE001 — cualquier fallo tiene que verse como «error»
            # Antes solo se recogían los de red y RuntimeError: un KeyError
            # cortaba el despliegue sin decir en qué recurso (decisión 229).
            op.status = "error"
            op.detail = str(e) if isinstance(e, (MirApiError, OSError, RuntimeError)) else f"{type(e).__name__}: {e}"
            failed.add(op.guid)
        progress(op)
    return ops


def _apply_one(client: MirClient, cat: Catalog, op: Op) -> None:
    d, g = cat.items[op.guid], op.guid
    if op.kind == "session":
        client._req("POST", "sessions", json={"guid": g, "name": d["name"],
                                              "description": d.get("description", "")})
    elif op.kind == "map" and op.verb == "sustituir":
        # Corregir en su sitio (decisión 178): mismo GUID, así sus positions y
        # zonas siguen colgando de él. El site no se toca.
        body = {"name": d["name"], "base_map": base64.b64encode(cat.map_png(g)).decode(),
                **{f: d[f] for f in ("resolution", "origin_x", "origin_y", "origin_theta")}}
        client._req("PUT", f"maps/{g}", json=body)
        have = client._req("GET", f"maps/{g}")
        if any(have.get(k) != v for k, v in body.items()):
            raise RuntimeError("escrito, pero al releerlo no coincide con el catálogo")
    elif op.kind == "map":
        client._req("POST", "maps", json={
            "guid": g, "session_id": d["session_id"], "name": d["name"],
            "base_map": base64.b64encode(cat.map_png(g)).decode(),
            **{f: d[f] for f in ("resolution", "origin_x", "origin_y", "origin_theta")}})
    elif op.kind == "position" and d.get("creada_por_mir"):
        target = op.target
        if target is None:      # recién creada con su madre: buscarla
            hijas = client._req("GET", f"positions/{d['parent_id']}/helper_positions")
            if not hijas:
                raise RuntimeError("el MiR no ha creado la entrada del marcador")
            target = hijas[0]["guid"]
            op.target = target
        have = client._req("GET", f"positions/{target}")
        if _pose_differs(have, d):
            client._req("PUT", f"positions/{target}", json={k: d[k] for k in POSE})
    elif op.kind == "position" and op.verb == "sustituir":
        # Corregir en su sitio (decisión 178): borrarla y crearla rompería las
        # missions de la web del robot que van a ella. Nombre y pose con PUT;
        # el docking offset, que tiene GUID propio en cada robot, también.
        client._req("PUT", f"positions/{g}", json={k: d[k] for k in ("name", *POSE)})
        have = client._req("GET", f"positions/{g}")
        if have.get("name") != d["name"] or _pose_differs(have, d):
            raise RuntimeError("escrita, pero al releerla no coincide con el catálogo")
        if d.get("docking_offsets"):
            offs = client._req("GET", f"positions/{g}/docking_offsets")
            if offs:
                want = {k: d["docking_offsets"][0][k] for k in OFFSET_FIELDS}
                client._req("PUT", f"docking_offsets/{offs[0]['guid']}", json=want)
                if _offset_differs(d["docking_offsets"], client._req("GET", f"docking_offsets/{offs[0]['guid']}")):
                    raise RuntimeError("docking offset escrito, pero al releerlo no coincide con el catálogo")
    elif op.kind == "position":
        body = {k: d[k] for k in ("guid", "name", "type_id", *POSE, "map_id")}
        if d["docking_offsets"]:
            o = d["docking_offsets"][0]       # el MiR exige los offsets al crear un marcador
            body |= {"offset_x": o["x_offset"], "offset_y": o["y_offset"],
                     "offset_orientation": o["orientation_offset"]}
        client._req("POST", "positions", json=body)
    elif op.kind == "sound":
        client._req("POST", "sounds", json={
            "guid": g, "name": d["name"], "note": d.get("note", ""), "volume": d.get("volume", 100),
            "sound": base64.b64encode(cat.sound_bytes(g)).decode()})
    elif op.kind == "zone":
        body = {k: d[k] for k in ZONE_FIELDS}
        same_type = op.verb == "sustituir" and client._req("GET", f"zones/{g}")["type_id"] == d["type_id"]
        if same_type:
            # Corregir en su sitio: el PUT cambia todo menos el tipo.
            client._req("PUT", f"zones/{g}", json={k: v for k, v in body.items() if k != "type_id"})
        else:
            if op.verb == "sustituir":      # otro tipo: el PUT no lo cambia
                client._req("DELETE", f"zones/{g}")
            client._req("POST", "zones", json={"guid": g, "map_id": d["map_id"], **body})
        if zone_diff(normalized_zone(client._req("GET", f"zones/{g}")), {**body, "map_id": d["map_id"]}):
            raise RuntimeError("escrita, pero al releerla no coincide con el catálogo")
    elif op.kind == "missiongrp":
        client._req("POST", "mission_groups", json=mission_group_body(d))
    elif op.kind == "mission":
        if d.get("_actions_error"):
            # Antes de borrar nada: si no, sustituir dejaría el robot sin ella.
            raise RuntimeError(d["_actions_error"])
        if op.verb == "sustituir":
            # El MiR no deja cambiar el GUID ni reemplazar las actions de golpe:
            # se borra y se crea igual que una nueva. Si la creación falla, el
            # robot se queda sin ella (status "error"): se vuelve a desplegar.
            client._req("DELETE", f"missions/{g}")
        client._req("POST", "missions", json={k: d[k] for k in
                                              ("guid", "name", "description", "group_id", "session_id", "hidden")})
        # El anidamiento apunta al GUID de un parámetro de la action contenedora,
        # que pone el MiR al crearla: se lee y se usa en las de dentro. La
        # contenedora va antes en la lista (orden de árbol, `tree_actions`).
        param_guid: dict[tuple[int, str], str] = {}
        for i, a in enumerate(d["actions"]):
            body = {"action_type": a["action_type"], "priority": a["priority"],
                    "parameters": a["parameters"]}
            if a["scope"]:
                ref = (a["scope"]["index"], a["scope"]["parameter"])
                if ref not in param_guid:
                    raise RuntimeError(f"la acción {i + 1} ({a['action_type']}) cuelga de un bloque que no "
                                       f"está antes en la lista ({ref}): vuelve a capturarla")
                body["scope_reference"] = param_guid[ref]
            resp = client._req("POST", f"missions/{g}/actions", json=body)
            for p in client._req("GET", f"missions/{g}/actions/{resp['guid']}")["parameters"]:
                param_guid[(i, p["id"])] = p["guid"]
        if normalized_actions(client, g) != d["actions"]:
            raise RuntimeError("creada, pero al releerla no coincide con el catálogo")


# ------------------------------------------------------ servicio por robot
class MirSync:
    """Lo que ofrece el driver MiR a la web (`driver.make_sync`). Usa su propio
    cliente REST: corre en un hilo aparte del poll de 1 Hz."""

    def __init__(self, serial: str, host: str, auth: str, catalog_dir: Path,
                 wanted: Iterable[str] | Callable[[], Iterable[str]] = ()):
        self.serial = serial
        self.catalog_dir = Path(catalog_dir)
        # Missions que el robot necesita según fleet.yaml: GUID del catálogo o
        # nombre. El driver pasa una función: así sigue al día si la config
        # cambia en caliente.
        self._wanted = wanted
        # Lectura más larga que el poll: un POST /maps sube la imagen entera.
        self.client = MirClient(host, auth, timeout=(2.0, 20.0))
        # Comprobación periódica, vista previa y despliegue pueden pedirse a la
        # vez desde hilos distintos: el cliente REST se usa de uno en uno.
        self.lock = threading.Lock()

    @property
    def wanted(self) -> list[str]:
        return list(self._wanted() if callable(self._wanted) else self._wanted)

    def catalog(self) -> Catalog:
        # Se relee cada vez: el catálogo cambia al capturar (git, script).
        return Catalog.load(self.catalog_dir)

    @staticmethod
    def _resolve(cat: Catalog, ref: str) -> str | None:
        """Mission de fleet.yaml (GUID del catálogo o nombre) → GUID del
        catálogo, o None si no está. Un nombre se busca entre las missions
        del catálogo; si hay varias con ese nombre, cuenta como fuera."""
        if ref in cat.items:
            return ref
        hits = [g for g, d in cat.items.items() if cat.kind(g) == "mission" and d["name"] == ref]
        return hits[0] if len(hits) == 1 else None

    def required(self, cat: Catalog) -> tuple[list[str], list[str]]:
        """(GUIDs del catálogo que el robot debe tener, missions de fleet.yaml
        que no están en el catálogo)."""
        found, outside = [], []
        for w in self.wanted:
            g = self._resolve(cat, w)
            if g is None:
                outside.append(w)
            else:
                found.append(g)
        return (cat.closure(found) if found else []), outside

    def action_needs(self, definitions: dict[str, dict]) -> dict[str, dict]:
        """Para la matriz del configurador: qué recursos del catálogo necesita
        cada action del catálogo `actions:` de fleet.yaml (definición cruda).
        No depende del robot (el catálogo es común); el estado de cada recurso
        en cada robot lo da `check()`. Sin red."""
        cat = self.catalog()
        out = {}
        for name, d in definitions.items():
            ref = str(d.get("mission") or "")
            g = self._resolve(cat, ref) if ref else None
            out[name] = {"mission": ref, "mission_guid": g,
                         "mission_name": cat.items[g]["name"] if g else None,
                         "site": cat.site_of(g) if g else None,
                         "maps": cat.map_names(cat.maps_of(g)) if g else [],
                         "required": cat.closure([g]) if g else []}
        return out

    def _preview(self, cat: Catalog, selected: Iterable[str], replace: Iterable[str] = ()) -> list[Op]:
        guids = cat.closure(selected)
        return plan(cat, fetch_view(self.client, cat, guids), guids, self.serial, replace=replace)

    # ---- pestaña Crear (fm/adapters/mir/create.py)
    def web_url(self, guid: str, map_guid: str | None = None) -> str:
        """Dónde seguir en la web del MiR: el editor de la mission o, para una
        position o una zona, el del mapa en el que está. Rutas comprobadas por el usuario
        en mir-1 el 2026-10-14 (`/missions/<guid>`; el prefijo `/setup` del
        router de su web da 404)."""
        host = self.client.host
        if is_std(guid) and self.catalog_kind(guid) in ("position", "zone"):
            if map_guid is None:
                cat = self.catalog()
                map_guid = (cat.items.get(guid) or cat.drafts.get(guid) or {}).get("map_id", "")
            return f"http://{host}/maps/{map_guid}"
        return f"http://{host}/missions/{guid}"

    @staticmethod
    def catalog_kind(guid: str) -> str:
        return Catalog.kind(guid)

    def std_guids(self, kind: str, map_guid: str | None = None) -> set[str]:
        from fm.adapters.mir.create import robot_std_guids
        with self.lock:
            return robot_std_guids(self.client, kind, map_guid)

    def create_mission(self, name: str, group_guid: str, others=(), site: str | None = None) -> dict:
        from fm.adapters.mir.create import create_mission
        return create_mission(self, name, group_guid, others, site)

    def position_names(self) -> dict[str, tuple[str, str]]:
        """Nombres de las positions del robot, en todos sus mapas (decisión 174)."""
        from fm.adapters.mir.create import position_names
        with self.lock:
            return position_names(self.client)

    def create_position(self, name: str, map_guid: str, others=(), type_id: int = 0,
                        other_names=None) -> dict:
        from fm.adapters.mir.create import create_position
        return create_position(self, name, map_guid, others, type_id, other_names)

    def capturable_maps(self) -> list[dict]:
        from fm.adapters.mir.create import capturable_maps
        return capturable_maps(self)

    def capture_map(self, source: str, name: str = "", session_guid: str | None = None, new_session: str = "",
                    others=()) -> dict:
        from fm.adapters.mir.create import capture_map
        return capture_map(self, source, name, session_guid, new_session, others)

    def copy_map(self, source: str, name: str, affix: str, at: str = "suffix", session_guid: str | None = None,
                 others=(), other_names=None) -> dict:
        from fm.adapters.mir.create import copy_map
        return copy_map(self, source, name, affix, at, session_guid, others, other_names)

    def create_session(self, name: str, description: str = "", others=()) -> dict:
        from fm.adapters.mir.create import create_session
        return create_session(self, name, description, others)

    def create_group(self, name: str, others=()) -> dict:
        from fm.adapters.mir.create import create_group
        return create_group(self, name, others)

    def create_map(self, name: str, png: bytes, resolution: float, origin_x: float, origin_y: float,
                   session_guid: str | None = None, new_session: str = "", others=(), filename: str = "") -> dict:
        from fm.adapters.mir.create import create_map
        return create_map(self, name, png, resolution, origin_x, origin_y, session_guid, new_session,
                          others, filename)

    def create_zone(self, name: str, map_guid: str, others=(), type_id: int = 206) -> dict:
        from fm.adapters.mir.create import create_zone
        return create_zone(self, name, map_guid, others, type_id)

    def capture(self, guid: str) -> dict:
        from fm.adapters.mir.create import capture
        return capture(self, guid)

    def recapture(self, guid: str) -> dict:
        """Trae al catálogo la versión de este robot de un recurso del catálogo (#19)."""
        from fm.adapters.mir.create import recapture
        return recapture(self, guid)

    def foreign(self) -> list[dict]:
        """Lo hecho en la web de este robot dentro de lo de la flota, con su GUID propio (#19)."""
        from fm.adapters.mir.create import foreign
        return foreign(self)

    def bring(self, kind: str, source: str, others=lambda kind, parent: set(), other_names=None,
              config_refs=()) -> dict:
        """Lo trae al catálogo con GUID del proyecto y lo sustituye en este robot (#19)."""
        from fm.adapters.mir.create import bring
        return bring(self, kind, source, others, other_names, config_refs)

    def adoptable(self) -> list[dict]:
        from fm.adapters.mir.create import adoptable
        return adoptable(self)

    def adopt(self, source: str, target: str | None = None, others=(), site: str | None = None) -> dict:
        from fm.adapters.mir.create import adopt
        return adopt(self, source, target, others, site)

    def create_choices(self) -> dict:
        """Para la pestaña Crear (sin red): grupos y mapas del catálogo, y lo
        creado desde la pestaña (borradores primero, luego lo ya capturado)."""
        from fm.adapters.mir.create import created_here
        cat = self.catalog()
        pick = lambda kind: [{"guid": g, "name": d["name"], "site": cat.site_of(g)}  # noqa: E731
                             for g, d in sorted(cat.items.items()) if cat.kind(g) == kind]
        created = []
        for g in sorted({*cat.drafts, *cat.items}):
            d = created_here(cat, g)
            if d is not None:
                created.append({"guid": g, "kind": cat.kind(g), "name": d["name"], "draft": g in cat.drafts,
                                "site": cat.site_of(g),
                                "robot": d.get("_origen", {}).get("robot"),
                                "date": d.get("_origen", {}).get("capturado")})
        created.sort(key=lambda x: (not x["draft"], x["guid"]))
        from fm.adapters.mir.create import POSITION_TYPES, ZONE_TYPES
        types = [{"type_id": k, "label": v["label"]} for k, v in POSITION_TYPES.items()]
        zone_types = [{"type_id": k, **v} for k, v in ZONE_TYPES.items()]
        # Para «Copiar del catálogo» (#33): qué se lleva cada mapa y un nombre de
        # ejemplo para enseñar cómo quedará con el prefijo o el sufijo.
        maps = pick("map")
        for m in maps:
            on = [d for g, d in sorted(cat.items.items()) if d.get("map_id") == m["guid"]]
            pos = [d for d in on if cat.kind(d["guid"]) == "position" and not d.get("creada_por_mir")]
            m.update(positions=len(pos), zones=sum(1 for d in on if cat.kind(d["guid"]) == "zone"),
                     example=pos[0]["name"] if pos else None)
        return {"groups": pick("missiongrp"), "maps": maps, "missions": pick("mission"),
                "sessions": pick("session"),
                "position_types": types, "zone_types": zone_types, "created": created}

    def delete_blockers(self, guid: str, definitions: dict, wanted) -> list[str]:
        from fm.adapters.mir.create import delete_blockers
        return delete_blockers(self, guid, definitions, wanted)

    def in_use_here(self, guid: str) -> list[str]:
        """Lo que impide borrar `guid` de ESTE robot aunque el catálogo no lo
        vea (vacío = nada): un grupo con missions hechas en su web."""
        from fm.adapters.mir.remove import in_use_on
        with self.lock:
            return in_use_on(self.client, guid)

    def exists(self, guid: str) -> bool:
        from fm.adapters.mir.remove import exists_on
        with self.lock:
            return exists_on(self.client, guid)

    def delete(self, guid: str) -> None:
        from fm.adapters.mir.remove import delete_on
        with self.lock:
            delete_on(self.client, guid)

    def dependents(self, guid: str) -> list[dict]:
        """Lo que se va con `guid` al quitarlo (un mapa: sus positions y zonas)."""
        from fm.adapters.mir.remove import dependents
        cat = self.catalog()
        return [{"guid": g, "kind": cat.kind(g), "name": (cat.items.get(g) or cat.drafts.get(g))["name"]}
                for g in dependents(cat, guid)]

    def forget(self, guid: str, retire: bool = False, robots=()) -> list[str]:
        from fm.adapters.mir.remove import forget
        return forget(self, guid, retire, robots)

    # ---- quitar de este robot / retirar de la flota (fm/adapters/mir/remove.py)
    def remove_blockers(self, guid: str) -> list[str]:
        from fm.adapters.mir.remove import remove_blockers
        return remove_blockers(self, guid)

    def retire_blockers(self, guid: str, definitions: dict, wanted) -> list[str]:
        from fm.adapters.mir.remove import retire_blockers
        return retire_blockers(self, guid, definitions, wanted)

    def catalog_item(self, guid: str) -> dict | None:
        """Nombre y tipo de un recurso del catálogo (o None)."""
        cat = self.catalog()
        d = cat.items.get(guid)
        return None if d is None else {"guid": guid, "kind": cat.kind(guid), "name": d["name"]}

    def describe(self, guid: str) -> dict | None:
        """Nombre y tipo de un recurso creado desde la pestaña (o None)."""
        from fm.adapters.mir.create import created_here
        cat = self.catalog()
        d = created_here(cat, guid)
        return None if d is None else {"guid": guid, "kind": cat.kind(guid), "name": d["name"]}

    def fleet_maps(self) -> list[dict]:
        """Mapas del catálogo para la sección Flota (decisión 141), sin red:
        lo necesario para pasar metros a píxeles (resolución, origen en la
        esquina inferior izquierda y tamaño del PNG) y lo que se puede pintar
        encima (positions, sin las entradas de los marcadores, y zonas)."""
        from fm.adapters.mir.create import png_size
        cat = self.catalog()
        on_map = lambda kind, m: [d for g, d in sorted(cat.items.items())  # noqa: E731
                                  if cat.kind(g) == kind and d.get("map_id") == m]
        out = []
        for g, d in sorted(cat.items.items()):
            png = self.map_png(g)
            if png is None:
                continue
            try:
                width, height = png_size(png.read_bytes())
            except Exception as e:           # un PNG roto no debe dejar sin mapa a los demás
                log.warning("mapa %s del catálogo: no se puede leer su imagen (%s)", g, e)
                continue
            out.append({
                "guid": g, "name": d["name"], "site": cat.site_of(g),
                "resolution": d["resolution"], "origin_x": d["origin_x"], "origin_y": d["origin_y"],
                "width": width, "height": height,
                "positions": [{"name": p["name"], "x": p["pos_x"], "y": p["pos_y"], "type_id": p["type_id"],
                               "theta": p.get("orientation", 0.0)}   # grados, como en el MiR
                              for p in on_map("position", g) if p.get("type_id") not in AUTO_CHILD_TYPES],
                "zones": [{"name": z["name"], "type_id": z["type_id"], "polygon": z["polygon"]}
                          for z in on_map("zone", g)],
            })
        return out

    def map_png(self, guid: str) -> Path | None:
        """El PNG de un mapa del catálogo, o None si `guid` no es uno."""
        d = self.catalog().items.get(guid)
        if d is None or Catalog.kind(guid) != "map" or not d.get("base_map"):
            return None
        png = self.catalog_dir / FOLDERS["map"] / d["base_map"]
        return png if png.is_file() else None

    def form_choices(self) -> dict:
        """Para el formulario de actions del configurador (sin red): missions
        del catálogo con sus inputs de Blockly y el tipo que parece tener cada
        uno, y los nombres de las positions del catálogo (para la allowlist)."""
        cat = self.catalog()
        missions = []
        for g, d in sorted(cat.items.items(), key=lambda x: x[1]["name"].lower()):
            if cat.kind(g) != "mission":
                continue
            inputs: dict[str, str] = {}
            for a in d["actions"]:
                for p in a.get("parameters", []):
                    if p.get("input_name") and p["input_name"] not in inputs:
                        inputs[p["input_name"]] = guess_input_kind(p)
            missions.append({"guid": g, "name": d["name"], "site": cat.site_of(g),
                             "inputs": [{"name": n, "kind": k} for n, k in inputs.items()]})
        # Por nombre (la allowlist es de nombres), con los sites en que hay una
        # position así: la UI enseña las del site de la flota (decisión 129).
        position_sites: dict[str, set] = {}
        for g, d in cat.items.items():
            if cat.kind(g) == "position" and not d.get("creada_por_mir"):
                position_sites.setdefault(d["name"], set()).add(cat.site_of(g))
        # Zonas, para la de la vuelta a la espera (decisión 138): por GUID, que
        # es el mismo en todos los robots, con su mapa para distinguirlas.
        zones = sorted(({"guid": g, "name": d["name"], "site": cat.site_of(g),
                         "map": cat.items.get(d.get("map_id"), {}).get("name", "")}
                        for g, d in cat.items.items() if cat.kind(g) == "zone"),
                       key=lambda z: (z["map"].lower(), z["name"].lower()))
        return {"missions": missions, "positions": sorted(position_sites),
                "position_sites": {n: sorted(s for s in v if s) for n, v in position_sites.items()},
                "zones": zones}

    def preview(self, selected: Iterable[str], replace: Iterable[str] = ()) -> tuple[Catalog, list[Op]]:
        cat = self.catalog()
        with self.lock:
            return cat, self._preview(cat, selected, replace)

    def deploy(self, selected: Iterable[str], progress: Progress = lambda op: None,
               only_create: bool = False, replace: Iterable[str] = ()) -> list[Op]:
        """Aplica la selección. `only_create`: el robot está ocupado (decisión
        103), así que solo se admite CREAR lo que no tiene; si al replanificar
        sale algo que corregir o sustituir en un recurso que ya tiene (y que
        podría estar usando), no se toca nada."""
        cat = self.catalog()
        with self.lock:
            ops = self._preview(cat, selected, replace)   # se replanifica: el robot puede haber cambiado
            if only_create:
                touch = [o.name for o in ops if o.verb in ("corregir", "sustituir")]
                if touch:
                    raise RuntimeError("el robot está ocupado y habría que corregir recursos que ya tiene "
                                       f"({', '.join(touch)}): se despliega cuando quede libre")
            return apply(self.client, cat, ops, progress)

    def check(self, deep: bool = False) -> dict:
        """Estado de cada recurso del catálogo en el robot: "ok", "falta" y,
        solo en la completa, "distinta" o "corregir". Lanza si no hay red."""
        cat = self.catalog()
        required, outside = self.required(cat)
        with self.lock:
            if deep:
                verb = {"igual": "ok", "crear": "falta", "corregir": "corregir", "distinta": "distinta"}
                state = {op.guid: verb[op.verb] for op in self._preview(cat, list(cat.items))}
            else:
                state = {g: "ok" if ok else "falta" for g, ok in presence(self.client, cat).items()}
        # Sobrantes: missions del catálogo que el robot tiene y su fleet.yaml no
        # pide (ni nada de lo que pide las usa). Las positions no: una order
        # puede pedir cualquiera por nombre (decisión 106).
        needed = set(required)
        surplus = [g for g in cat.items if cat.kind(g) == "mission" and g not in needed
                   and state.get(g) in ("ok", "distinta", "corregir")]
        return {"level": "completa" if deep else "rápida",
                "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
                "state": state, "required": required, "outside": outside, "surplus": surplus}
