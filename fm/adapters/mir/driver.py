"""`MirDriver`: implementa `RobotDriver` (fm/adapters/base.py) sobre `MirClient`.

Aquí vive todo lo que el core no debe saber del MiR: los índices nombre →
GUID (distintos en cada robot, §9.2), la `mission_queue` y sus estados, y
qué missions lanzó el FM (para distinguirlas de las lanzadas desde la web).
La traducción pura está en `translate.py`; aquí solo la parte con red.
"""
from __future__ import annotations

import logging
import time
from typing import Callable

from fm.adapters.base import ActionInfo, Job, JobStatus, ParamInfo, RobotSpec, Telemetry
from fm.adapters.mir.client import (STATE_PAUSE, STATE_READY, MirClient, MirStatus, fixed_position_maps,
                                    loaded_missions, mission_input_names, point_in_polygon, position_map_id)
from fm.adapters.mir.config import MirRobotConfig
from fm.adapters.mir.translate import MissionRequest, from_vda_order, render_message, to_telemetry
from fm.tools import tool_name
from fm.vda5050.order import Action, OrderRejected
from fm.vda5050.state import E_MOBILE_ROBOT_NOT_AVAILABLE, E_NO_ROUTE_TO_TARGET, State

log = logging.getLogger("fm.mir")

# mission_queue.state → JobStatus (= actionStatus VDA, granularidad gruesa, §5.2)
QUEUE_TO_JOB: dict[str, JobStatus] = {
    "Pending": "WAITING", "Executing": "RUNNING", "Done": "FINISHED",
    "Aborted": "FAILED", "Cancelled": "FAILED", "Canceled": "FAILED",
}
# Estados transitorios vistos en robot real (2026-09-17): el MiR responde
# 'Abort' durante un tick antes de 'Aborted'. No se sabe aún el resultado →
# None (el core conserva el último estado y repregunta).
QUEUE_TRANSIENT = {"Abort", "Cancel"}

# Ficha del MiR250 (hoja de datos MiR): 800×580×300 mm, 250 kg, 2.0 m/s.
MIR250_SPEC = RobotSpec("MiR250", kinematics="DIFF", robot_class="CARRIER", max_load_kg=250.0,
                        localization_types=["NATURAL"], navigation_types=["AUTONOMOUS"],
                        min_speed=0.0, max_speed=2.0, max_acceleration=1.0, max_deceleration=1.0,
                        width=0.58, length=0.80, height=0.30,
                        description="MiR250 vía REST API v2.0.0; cada actionType es una misión de la web")

# Cada cuánto se vuelve a leer el polígono de una zona (`in_zone`): si se
# redibuja en la web del MiR, el FM lo ve en como mucho este tiempo.
ZONE_TTL_S = 60.0

# `find_job`: cuántas entradas de la mission_queue, de las más nuevas, se
# miran buscando la etiqueta. Basta con unas pocas: la que se busca es la que
# el FM lanzaba al caerse; entre medias solo cabe lo que se lanzó a mano.
FIND_JOB_RECENT = 20


class MirDriver:
    manufacturer = "MiR"

    def __init__(self, cfg: MirRobotConfig, client: MirClient | None = None,
                 clock: Callable[[], float] = time.monotonic):
        self.cfg = cfg
        self.clock = clock
        self.serial = cfg.serial
        self.client = client or MirClient(cfg.host, cfg.auth)
        # Prefijo [serial] en cada línea para poder filtrar el log por robot.
        self.log = logging.LoggerAdapter(log, {})
        self.log.process = lambda msg, kw: (f"[{self.serial}] {msg}", kw)
        # Índices por robot (los GUIDs no coinciden entre robots).
        self.missions: dict[str, str] = {}              # nombre o GUID → GUID
        self.mission_names: dict[str, str] = {}         # GUID → nombre (para logs y UI)
        self.positions: dict[str, str] = {}             # nombre → GUID
        self.position_maps: dict[str, str | None] = {}  # GUID position → su mapa
        self.mission_inputs: dict[str, set[str]] = {}   # GUID mission → input_names
        self.mission_maps: dict[str, set[str]] = {}     # GUID mission → mapas de sus positions fijas
        self.map_names: dict[str, str] = {}             # GUID mapa → nombre (para los mensajes)
        self.indexed = False
        self.last_status: MirStatus | None = None
        self.last_error: str | None = None
        # Entradas de mission_queue lanzadas por el FM: lo demás es "ajeno".
        self._own_queue_ids: set[int] = set()
        # Todas las que ha lanzado este FM desde que arrancó (las de arriba se
        # olvidan al terminar): para marcar "lanzada por el FM" en el historial
        # de la pestaña Robot. Crece una por order: no hace falta podarla.
        self._launched_ids: set[int] = set()
        # mapa → (site, nombre del site): `_site_of`.
        self._map_sites: dict[str, tuple[str | None, str | None]] = {}
        # (mapa, zona) → (cuándo se leyó, polígono o None si no está): `in_zone`.
        self._zones: dict[tuple[str, str], tuple[float, list[dict] | None]] = {}
        # `message` de mission_queue/<id> al terminar: el MiR pone `Aborted`
        # tanto si se para a mano como si falla, y solo el message lo distingue.
        self._job_results: dict[str, str] = {}

    def reconfigure(self, other: "MirDriver") -> None:
        """Gancho opcional (fm/reload.py): adopta la config de `other`, un
        driver recién construido con el `fleet.yaml` nuevo. Sin red: los
        índices de las missions nuevas los carga el próximo `connect()`, que
        el core pide en el hilo de poll. Hasta entonces se conservan los
        índices actuales (todas las missions del grupo ya están indexadas)."""
        self.cfg = other.cfg

    # ------------------------------------------------------------- conexión
    def connect(self) -> bool:
        """Resuelve nombres → GUID. Tolerante: si falla, se reintenta en el
        próximo tick y mientras tanto el robot solo publica telemetría."""
        try:
            rows = self.client.group_missions(self.cfg.mission_group)
            self.missions = self.client.index_missions_by_name(missions=rows)
            # En fleet.yaml una mission se puede nombrar por su GUID del
            # catálogo (común a toda la flota, decisión 87) o por su nombre.
            # Por GUID se encuentran TODAS, también si otra se llama igual (una
            # copia de «Guardar como» no debe tapar a la de la flota, decisión 118).
            self.mission_names = {m["guid"]: m.get("name", "") for m in rows}
            self.missions.update({g: g for g in self.mission_names})
            st = self.last_status or self.client.status_get()
            rows = self.client.positions_get()
            self.positions = self.client.index_positions_by_name(st.map_id, rows)
            position_maps = {p["guid"]: position_map_id(p) for p in rows}
            self.position_maps = position_maps
            self.map_names = {m["guid"]: m.get("name", "") for m in self.client.maps_get()}
            wanted = {a.mission for a in self.cfg.actions.values()}
            if self.cfg.charge_mission:
                wanted.add(self.cfg.charge_mission)
            for name in sorted(wanted):
                guid = self.missions.get(name)
                if guid is None:
                    self.log.warning("mission '%s' no existe en este robot (irá a NO_ROUTE_TO_TARGET)", name)
                    continue
                actions = self.client.missions_mission_id_actions_get(guid)
                self.mission_inputs[guid] = mission_input_names(actions)
                self.mission_maps[guid] = self._fixed_maps(guid, actions, position_maps, set())
            self._check_inputs()
            self.indexed = True
            self.log.info("índices: %d missions, %d positions", len(self.mission_names), len(self.positions))
            return True
        except Exception as e:   # red, 4xx, JSON raro: todo se reintenta luego
            self.log.warning("no se pudieron cargar los índices: %s", e)
            return False

    def _fixed_maps(self, guid: str, actions: list[dict], position_maps: dict[str, str], seen: set[str]) -> set[str]:
        """Mapas de las positions fijas de una mission y de las sub-missions
        que carga (decisión 131). `seen` evita los ciclos de `load_mission`."""
        seen.add(guid)
        maps = fixed_position_maps(actions, position_maps)
        for sub in loaded_missions(actions) - seen:
            maps |= self._fixed_maps(sub, self.client.missions_mission_id_actions_get(sub), position_maps, seen)
        return maps

    def _check_inputs(self) -> None:
        """Avisa al arrancar si `fleet.yaml` declara un input que la mission no
        expone en este robot: si no, el fallo saldría como un 400 del MiR al
        postear (`parameter_input_name_not_valid`) en mitad de una order."""
        for a in self.cfg.actions.values():
            guid = self.missions.get(a.mission)
            if guid is None:
                continue
            exposed = self.mission_inputs.get(guid, set())
            inputs = [*a.position_inputs, *a.required_inputs, *a.number_inputs, *filter(None, [a.tool_input])]
            for key in inputs:
                if key not in exposed:
                    self.log.warning("actions.%s: la mission '%s' no tiene el input '%s' (tiene %s)",
                                     a.action_type, a.mission, key, sorted(exposed))
            for name in sorted(a.positions_allowlist or ()):
                if name not in self.positions:
                    self.log.warning("actions.%s: la position '%s' de la allowlist no existe en este robot",
                                     a.action_type, name)

    def poll(self) -> Telemetry | None:
        """GET /status tolerante → `Telemetry`. None si falla (motivo en `last_error`)."""
        try:
            self.last_status = self.client.status_get()
            self.last_error = None
        except Exception as e:
            # Resumen corto: el detalle completo de requests es ilegible en state.errors
            self.last_error = f"{type(e).__name__}: {str(e)[:160]}"
            self.log.warning("GET /status falló: %s", self.last_error)
            return None
        t = to_telemetry(self.last_status, self._own_queue_ids)
        t.site_id, t.site_name = self._site_of(t.map_id)
        t.tool = self._tool()
        return t

    def _tool(self) -> str | None:
        """Herramienta montada (decisión 184): el programa del brazo escribe su
        código en `tool_register`. None si no se lee o falla la lectura: sin
        saberlo, el asignador solo le da lo que tenga en su cambiador. Con
        herramienta fija (`tool:`, decisión 193), esa, sin leer nada."""
        if self.cfg.fixed_tool:
            return self.cfg.fixed_tool
        if self.cfg.tool_register is None:
            return None
        try:
            value = self.client.registers_id_get(self.cfg.tool_register)["value"]
            return tool_name(int(round(float(value))), self.cfg.tool_codes)
        except Exception as e:
            self.log.warning("GET registers/%s falló: %s", self.cfg.tool_register, str(e)[:160])
            return None

    def _site_of(self, map_id: str | None) -> tuple[str | None, str | None]:
        """Site (session) del mapa activo, con su nombre (decisión 129). Se
        pregunta una vez por mapa: el mapa activo casi nunca cambia. Si falla,
        no se guarda nada y se vuelve a preguntar en el siguiente poll."""
        if not map_id:
            return None, None
        if map_id not in self._map_sites:
            try:
                session = self.client.maps_map_id_get(map_id).get("session_id")
                name = self.client.sessions_session_id_get(session).get("name") if session else None
            except Exception as e:
                self.log.warning("no se pudo saber el site del mapa %s: %s", map_id, e)
                return None, None
            self._map_sites[map_id] = (session, name)
        return self._map_sites[map_id]

    def in_zone(self, zone: str, t: Telemetry) -> bool | None:
        """¿La pose de `t` cae dentro de la zona `zone` (GUID, o nombre) de su
        mapa activo? Para la vuelta a la espera (decisión 138). None si no hay
        pose o la zona no está en ese mapa."""
        if t.pose is None or not t.map_id:
            return None
        polygon = self._zone_polygon(t.map_id, zone)
        return None if polygon is None else point_in_polygon(t.pose[0], t.pose[1], polygon)

    def _zone_polygon(self, map_id: str, zone: str) -> list[dict] | None:
        """Polígono de la zona en ese mapa, leído del robot y guardado
        `ZONE_TTL_S`. Se busca primero por GUID (el del catálogo es el mismo en
        toda la flota) y si no, por nombre. Si falla la red se conserva lo que
        hubiera: un corte no debe cambiar la decisión."""
        key = (map_id, zone)
        read_at, polygon = self._zones.get(key, (None, None))
        if read_at is not None and self.clock() - read_at < ZONE_TTL_S:
            return polygon
        try:
            rows = self.client.maps_map_id_zones_get(map_id)
            row = (next((z for z in rows if z.get("guid") == zone), None)
                   or next((z for z in rows if z.get("name") == zone), None))
            polygon = self.client.zones_zone_id_get(row["guid"]).get("polygon") if row else None
        except Exception as e:
            self.log.warning("no se pudo leer la zona %r del mapa %s: %s", zone, map_id, e)
            return polygon
        if polygon is None and read_at is None:
            self.log.warning("la zona %r no está en el mapa activo (%s): la vuelta a la espera no la tiene en cuenta",
                             zone, self.map_names.get(map_id, map_id))
        self._zones[key] = (self.clock(), polygon or None)
        return polygon or None

    # ----------------------------------------------------------------- jobs
    def translate(self, action: Action) -> Job:
        """`Action` VDA → `Job` con la `MissionRequest` a postear. Sin red."""
        if not self.indexed:
            raise OrderRejected(E_MOBILE_ROBOT_NOT_AVAILABLE, "aún no se han leído las misiones y posiciones del robot")
        req = from_vda_order(action, self.cfg, self.missions, self.positions,
                             self.mission_inputs, self.cfg.positions_allowlist)
        self._check_map(req)
        self._check_positions(action, req)
        return Job(action, f"misión '{req.mission_name}'", req)

    def _check_map(self, req: MissionRequest) -> None:
        """Una mission con positions fijas solo se puede hacer en su mapa
        (decisión 131). Con otro mapa activo se rechaza, y el asignador de la
        flota prueba el siguiente robot (decisión 89)."""
        maps = self.mission_maps.get(req.mission_guid)
        active = self.last_status.map_id if self.last_status else None
        if not maps or not active or active in maps:
            return
        names = ", ".join(sorted(f"«{self.map_names.get(m, m)}»" for m in maps))
        raise OrderRejected(E_NO_ROUTE_TO_TARGET,
                            f"la misión '{self.mission_names.get(req.mission_guid) or req.mission_name}' va a "
                            f"posiciones fijas del mapa {names} y el robot "
                            f"está en «{self.map_names.get(active, active)}»")

    def _check_positions(self, action, req: MissionRequest) -> None:
        """Una position que se pasa como parámetro tiene que ser del mapa
        activo: si no, el MiR da error al llegar al *Move*. Se rechaza antes
        de postear, y el asignador prueba el siguiente robot (decisión 89)."""
        active = self.last_status.map_id if self.last_status else None
        acfg = self.cfg.actions.get(action.actionType)
        if not active or acfg is None:
            return
        given = action.params()
        values = {p["id"]: p["value"] for p in req.parameters or []}
        for key in acfg.position_inputs:
            pmap = self.position_maps.get(values.get(key))
            if pmap and pmap != active:
                raise OrderRejected(E_NO_ROUTE_TO_TARGET,
                                    f"la posición '{given.get(key)}' es del mapa "
                                    f"«{self.map_names.get(pmap, pmap)}» y el robot está en "
                                    f"«{self.map_names.get(active, active)}»")

    def execute(self, job: Job, priority: int = 0) -> str:
        req: MissionRequest = job.payload
        q = self.client.mission_queue_post(req.mission_guid, req.parameters or None, priority,
                                           description=job.tag)
        qid = int(q["id"])
        self._own_queue_ids.add(qid)
        self._launched_ids.add(qid)
        return str(qid)

    def find_job(self, tag: str) -> str | None:
        """Entrada de la mission_queue lanzada con `description == tag` (el
        orderId, decisión 161). El listado solo trae ids, así que se miran
        las `FIND_JOB_RECENT` más nuevas una a una: el FM busca justo la que
        estaba lanzando al caerse, que es de las últimas. Lanza si el robot
        no responde: entonces no se sabe."""
        recent = sorted((int(e["id"]) for e in self.client.mission_queue_get()), reverse=True)
        for qid in recent[:FIND_JOB_RECENT]:
            if self.client.mission_queue_id_get(qid).get("description") == tag:
                return str(qid)
        return None

    def adopt_job(self, job_id: str) -> None:
        """La lanzó el FM anterior: es propia, no trabajo ajeno."""
        self._own_queue_ids.add(int(job_id))
        self._launched_ids.add(int(job_id))

    def job_status(self, job_id: str) -> JobStatus | None:
        try:
            q = self.client.mission_queue_id_get(int(job_id))
        except Exception as e:
            self.log.warning("GET mission_queue/%s falló: %s", job_id, e)
            return None
        state = str(q.get("state", ""))
        status = QUEUE_TO_JOB.get(state)
        if status is None and state not in QUEUE_TRANSIENT:
            self.log.warning("mission_queue/%s en estado desconocido '%s'", job_id, state)
        elif status in ("FINISHED", "FAILED"):
            self._own_queue_ids.discard(int(job_id))
            if q.get("message"):
                self._job_results[job_id] = render_message(q["message"])
        return status

    def job_result(self, job_id: str) -> str | None:
        """P.ej. "Aborted - User Request" (parada desde la web) o el error de
        la mission. Ver docs/avance.md, decisión 57."""
        return self._job_results.pop(job_id, None)

    def cancel(self, job_id: str) -> None:
        self.client.mission_queue_id_delete(int(job_id))

    def pause(self) -> None:
        self.client.status_put(STATE_PAUSE)

    def resume(self) -> None:
        self.client.status_put(STATE_READY)

    def clear_errors(self) -> None:
        """Reset y reanudar (decisión 173): `clear_error` hace lo que el reset
        de la web y deja el robot en Pause; luego se reanuda."""
        self.client.status_put(clear_error=True)
        self.client.status_put(STATE_READY)

    def web_url(self) -> str:
        """La web del MiR (pide su propio usuario)."""
        return f"http://{self.cfg.host}/"

    def charge_job(self) -> Job | None:
        """Job de auto-carga (H4): la mission configurada, sin parámetros."""
        name = self.cfg.charge_mission
        guid = self.missions.get(name) if name else None
        if guid is None:
            return None
        action = Action("charge", "auto-charge", actionDescription="auto-carga del FM")
        return Job(action, f"misión '{name}'", MissionRequest(action, name, guid, []))

    def extra_state(self, s: State) -> None:
        """Nada que añadir: el MiR no expone más de lo que ya va en Telemetry."""

    def describe_robot(self) -> RobotSpec:
        return MIR250_SPEC

    def _position_choices(self, a) -> list[str] | None:
        """Positions que se ofrecen en la UI para una action: las del mapa
        activo del robot (si ya hay índices; a otro mapa no puede ir)
        filtradas por la allowlist del robot y la de la action. Sin índices,
        la allowlist de la action tal cual (es config)."""
        active = self.last_status.map_id if self.last_status else None
        names = ({n for n, g in self.positions.items()
                  if not active or self.position_maps.get(g) in (None, active)}
                 if self.positions else None)
        for allow in (self.cfg.positions_allowlist, a.positions_allowlist):
            if allow is not None:
                names = set(allow) if names is None else names & allow
        return sorted(names) if names else None

    def describe_actions(self) -> list[ActionInfo]:
        """Actions de `fleet.yaml` con sus inputs; las positions indexadas
        (si ya hay índices) como opciones de los `position_inputs`."""
        out = []
        for a in self.cfg.actions.values():
            choices = self._position_choices(a)
            params = [ParamInfo(k, "position", True, choices) for k in a.position_inputs]
            params += [ParamInfo(k, "text", True) for k in a.required_inputs]
            for k in a.number_inputs:
                r = a.number_ranges.get(k)
                params.append(ParamInfo(k, "number", True, min=r and r.min, max=r and r.max,
                                        step=r and r.step))
            if a.tool_input:
                # Con `tools` en el tipo de tarea (decisión 212) la order puede no traerla.
                params.append(ParamInfo(a.tool_input, "tool", not a.tools, a.tools or sorted(self.cfg.tool_codes)))
            name = self.mission_names.get(a.mission, a.mission)
            out.append(ActionInfo(a.action_type, params, f"misión '{name}'"))
        return out

    # -------------------------------------------------------- sincronización
    def make_missions(self):
        """Capacidad opcional (`RobotDriver.make_missions`): misiones del robot
        para la pestaña Robot, con su propio cliente (corre en el hilo de la web)."""
        from fm.adapters.mir.missions import MirMissions   # import tardío: solo si se usa
        return MirMissions(MirClient(self.cfg.host, self.cfg.auth),
                           is_own=lambda qid: qid in self._launched_ids)

    def make_sync(self, catalog_dir):
        """Capacidad opcional (no está en `RobotDriver`): la web la busca con
        `getattr` para la pestaña Sincronización. Ver `sync.py`."""
        from fm.adapters.mir.sync import MirSync   # import tardío: solo si se usa
        return MirSync(self.serial, self.cfg.host, self.cfg.auth, catalog_dir, self.sync_wanted)

    def sync_wanted(self) -> list[str]:
        """Missions que este robot necesita según su config ACTUAL (cambia al
        reconfigurar en caliente): las de sus actions y la de carga."""
        wanted = [a.mission for a in self.cfg.actions.values()]
        if self.cfg.charge_mission:
            wanted.append(self.cfg.charge_mission)
        return wanted
