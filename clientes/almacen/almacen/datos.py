"""Datos del almacén (plan §3.2): qué piezas hay, dónde está cada una, cómo
se coge y a qué destinos se puede llevar.

El fichero es un YAML de la instalación (`mirur-instalacion/almacen/`,
señalado con `ALMACEN_DATOS`); en el repo solo va `datos-ejemplo.yaml`,
inventado. Se valida entero al arrancar y se devuelven **todos** los fallos
de una vez: quien edita el YAML a mano prefiere ver la lista completa a
arreglarlos de uno en uno.

Pieza (qué es y cómo se coge) y ubicación (dónde está) van separadas a
propósito: mover una pieza de balda solo cambia su `ubicacion`.
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

# Una pose del brazo son 6 números: x, y, z en metros y rx, ry, rz en
# radianes, en la base del brazo (los registros 130–135 del MiR, plan §3.4).
POSE_LEN = 6


class DatosInvalidos(ValueError):
    """Los datos no se pueden usar. `errores` trae un motivo por fallo."""

    def __init__(self, errores: list[str]):
        self.errores = errores
        super().__init__("datos del almacén no válidos:\n- " + "\n- ".join(errores))


def normaliza(texto: str) -> str:
    """Forma de comparar nombres: sin mayúsculas, sin tildes y con un solo
    espacio entre palabras. «Tornillo  M8» y «tornillo m8» son lo mismo;
    la voz no siempre escribe igual que quien rellenó el YAML."""
    sin_tildes = "".join(c for c in unicodedata.normalize("NFKD", str(texto))
                         if not unicodedata.combining(c))
    return " ".join(sin_tildes.casefold().split())


@dataclass(frozen=True)
class Cogida:
    nombre: str
    subprograma: int          # subprograma del brazo (registro 1, M2D_Comando)


@dataclass(frozen=True)
class Ubicacion:
    nombre: str
    parada: str               # nombre lógico de la parada (position del MiR, goal del OMRON)
    orden_ruta: float         # las paradas se recorren de menor a mayor (A8)
    pose: tuple[float, ...]   # pose de inicio del brazo, POSE_LEN números


@dataclass(frozen=True)
class Pieza:
    nombre: str
    sinonimos: tuple[str, ...]
    ubicacion: str
    cogida: str
    herramienta: str | None   # nombre de `tools:` del FM; un pedido no mezcla (A10)
    max_por_pedido: int | None


@dataclass(frozen=True)
class Destino:
    nombre: str
    parada: str
    sinonimos: tuple[str, ...]


@dataclass(frozen=True)
class OrderCfg:
    """Cómo se llaman, en el `fleet.yaml` del FM, las actions que usa el
    módulo y sus parámetros. El FM no sabe de piezas; el módulo no sabe qué
    mission hay detrás de cada action: este bloque es el punto de unión."""
    brazo: str                          # qué datos de brazo se usan (`brazo.<esto>`, `cogidas.*.<esto>`)
    coger: str                          # action de una parada (p. ej. `cogerv2`)
    entregar: str                       # action de la entrega, con confirmación (`entregar`)
    parada_input: str = "target_pos"    # parámetro con el nombre de la parada (position_inputs)
    herramienta_input: str | None = None  # parámetro de herramienta (tool_input), si la action lo tiene
    fijos: dict[str, Any] = field(default_factory=dict)  # parámetros fijos de `coger` (pruebas)


@dataclass(frozen=True)
class Datos:
    piezas: dict[str, Pieza]
    ubicaciones: dict[str, Ubicacion]
    destinos: dict[str, Destino]
    cogidas: dict[str, Cogida]
    order: OrderCfg
    # nombre o sinónimo normalizado → nombre canónico
    _por_nombre_pieza: dict[str, str] = field(repr=False, default_factory=dict)
    _por_nombre_destino: dict[str, str] = field(repr=False, default_factory=dict)

    def buscar_pieza(self, texto: str) -> Pieza | None:
        nombre = self._por_nombre_pieza.get(normaliza(texto))
        return self.piezas[nombre] if nombre else None

    def buscar_destino(self, texto: str) -> Destino | None:
        nombre = self._por_nombre_destino.get(normaliza(texto))
        return self.destinos[nombre] if nombre else None

    def catalogo(self) -> dict:
        """Nombres y sinónimos de piezas y destinos (lo que dará
        `GET /catalogo`, para que el diccionario de la voz salga de aquí)."""
        return {
            "piezas": [{"nombre": p.nombre, "sinonimos": list(p.sinonimos),
                        "max_por_pedido": p.max_por_pedido} for p in self.piezas.values()],
            "destinos": [{"nombre": d.nombre, "sinonimos": list(d.sinonimos)}
                         for d in self.destinos.values()],
        }


def cargar(ruta: str | Path) -> Datos:
    """Lee y valida el YAML. Lanza `DatosInvalidos` con todos los fallos."""
    try:
        crudo = yaml.safe_load(Path(ruta).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as e:
        raise DatosInvalidos([f"no se puede leer {ruta}: {e}"]) from e
    return desde_dict(crudo)


# --- validación --------------------------------------------------------------
# Cada función recibe la lista `errores` y le añade lo que encuentra; así una
# sola pasada da la lista completa. Devuelven lo que se pudo leer, aunque sea
# parcial, para que las comprobaciones cruzadas sigan adelante.

def _seccion(d: dict, clave: str, errores: list[str]) -> dict:
    valor = d.get(clave)
    if valor is None:
        errores.append(f"falta la sección '{clave}'")
        return {}
    if not isinstance(valor, dict):
        errores.append(f"'{clave}' debe ser un diccionario (nombre: datos)")
        return {}
    return valor


def _texto(v: Any) -> bool:
    return isinstance(v, str) and v.strip() != ""


def _numero(v: Any) -> bool:
    # bool es subclase de int en Python: `true` en el YAML no es un número.
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _sinonimos(v: Any, donde: str, errores: list[str]) -> tuple[str, ...]:
    if v is None:
        return ()
    if not isinstance(v, list) or not all(_texto(s) for s in v):
        errores.append(f"{donde}: 'sinonimos' debe ser una lista de textos")
        return ()
    return tuple(v)


def _leer_order(d: Any, errores: list[str]) -> OrderCfg | None:
    if not isinstance(d, dict):
        errores.append("falta la sección 'order' (brazo, coger, entregar)")
        return None
    faltan = [k for k in ("brazo", "coger", "entregar") if not _texto(d.get(k))]
    if faltan:
        errores.append(f"order: faltan {', '.join(faltan)}")
        return None
    fijos = d.get("fijos") or {}
    if not isinstance(fijos, dict):
        errores.append("order.fijos debe ser un diccionario (parámetro: valor)")
        fijos = {}
    herr = d.get("herramienta_input")
    if herr is not None and not _texto(herr):
        errores.append("order.herramienta_input debe ser un texto")
        herr = None
    return OrderCfg(brazo=d["brazo"], coger=d["coger"], entregar=d["entregar"],
                    parada_input=d.get("parada_input") or "target_pos",
                    herramienta_input=herr, fijos=dict(fijos))


def desde_dict(d: Any) -> Datos:
    """Valida un diccionario ya leído (los tests lo usan sin fichero)."""
    errores: list[str] = []
    if not isinstance(d, dict):
        raise DatosInvalidos(["el fichero no tiene secciones (¿está vacío?)"])

    order = _leer_order(d.get("order"), errores)
    brazo = order.brazo if order else None

    cogidas: dict[str, Cogida] = {}
    for nombre, c in _seccion(d, "cogidas", errores).items():
        sub = (c or {}).get(brazo, {}).get("subprograma") if isinstance(c, dict) and brazo else None
        if brazo and not (isinstance(sub, int) and not isinstance(sub, bool)):
            errores.append(f"cogida '{nombre}': falta '{brazo}.subprograma' (entero)")
            continue
        if brazo:
            cogidas[nombre] = Cogida(nombre, sub)

    ubicaciones: dict[str, Ubicacion] = {}
    for nombre, u in _seccion(d, "ubicaciones", errores).items():
        donde = f"ubicación '{nombre}'"
        if not isinstance(u, dict):
            errores.append(f"{donde}: sin datos")
            continue
        ok = True
        if not _texto(u.get("parada")):
            errores.append(f"{donde}: sin 'parada'")
            ok = False
        if not _numero(u.get("orden_ruta")):
            errores.append(f"{donde}: 'orden_ruta' debe ser un número")
            ok = False
        pose = ((u.get("brazo") or {}).get(brazo) or {}).get("pose") if brazo else None
        if brazo and not (isinstance(pose, list) and len(pose) == POSE_LEN and all(_numero(x) for x in pose)):
            errores.append(f"{donde}: 'brazo.{brazo}.pose' debe tener {POSE_LEN} números "
                           "(x, y, z en m; rx, ry, rz en rad)")
            ok = False
        if ok and brazo:
            ubicaciones[nombre] = Ubicacion(nombre, u["parada"], float(u["orden_ruta"]),
                                            tuple(float(x) for x in pose))

    piezas: dict[str, Pieza] = {}
    for nombre, p in _seccion(d, "piezas", errores).items():
        donde = f"pieza '{nombre}'"
        if not isinstance(p, dict):
            errores.append(f"{donde}: sin datos")
            continue
        ok = True
        ubic = p.get("ubicacion")
        if not _texto(ubic):
            errores.append(f"{donde}: sin 'ubicacion'")
            ok = False
        elif ubic not in ubicaciones and ubic not in (d.get("ubicaciones") or {}):
            errores.append(f"{donde}: la ubicación '{ubic}' no existe")
            ok = False
        cog = p.get("cogida")
        if not _texto(cog):
            errores.append(f"{donde}: sin 'cogida'")
            ok = False
        elif cog not in cogidas and cog not in (d.get("cogidas") or {}):
            errores.append(f"{donde}: la cogida '{cog}' no existe")
            ok = False
        herr = p.get("herramienta")
        if herr is not None and not _texto(herr):
            errores.append(f"{donde}: 'herramienta' debe ser un texto")
            ok = False
        maximo = p.get("max_por_pedido")
        if maximo is not None and not (isinstance(maximo, int) and not isinstance(maximo, bool) and maximo >= 1):
            errores.append(f"{donde}: 'max_por_pedido' debe ser un entero ≥ 1")
            ok = False
        sin = _sinonimos(p.get("sinonimos"), donde, errores)
        if ok:
            piezas[nombre] = Pieza(nombre, sin, ubic, cog, herr, maximo)

    destinos: dict[str, Destino] = {}
    for nombre, de in _seccion(d, "destinos", errores).items():
        donde = f"destino '{nombre}'"
        if not isinstance(de, dict) or not _texto(de.get("parada")):
            errores.append(f"{donde}: sin 'parada'")
            continue
        destinos[nombre] = Destino(nombre, de["parada"], _sinonimos(de.get("sinonimos"), donde, errores))

    # Un nombre o sinónimo solo puede señalar a una cosa; si no, «tornillo»
    # sería ambiguo y el pedido iría a la pieza que tocara. Se mira por
    # separado en piezas y en destinos: no se confunden en un pedido.
    por_pieza = _indice({n: (n, *p.sinonimos) for n, p in piezas.items()}, "pieza", errores)
    por_destino = _indice({n: (n, *de.sinonimos) for n, de in destinos.items()}, "destino", errores)

    if errores:
        raise DatosInvalidos(errores)
    return Datos(piezas, ubicaciones, destinos, cogidas, order, por_pieza, por_destino)


def _indice(nombres: dict[str, tuple[str, ...]], que: str, errores: list[str]) -> dict[str, str]:
    indice: dict[str, str] = {}
    for canonico, todos in nombres.items():
        for n in todos:
            clave = normaliza(n)
            otro = indice.get(clave)
            if otro is not None and otro != canonico:
                errores.append(f"'{n}' señala a dos {que}s: '{otro}' y '{canonico}'")
            indice[clave] = canonico
    return indice
