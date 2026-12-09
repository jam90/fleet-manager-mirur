"""Pedido → order VDA 5050 (plan §3.1 y §3.3).

Dos pasos, los dos puros:

1. `leer_pedido`: comprueba el pedido contra los datos del almacén y
   devuelve un `Pedido` con las piezas ya resueltas, o `PedidoRechazado`
   con el motivo **de cada línea** que no vale. La voz se lo dice a la
   persona («no conozco "tuerca"»), así que no basta con el primer fallo.
2. `a_order`: el `Pedido` en una order de varios nodos: una parada por sitio
   del almacén, en el orden de `orden_ruta`, y la entrega al final. Sin
   header: lo pone quien la publica, con `fm/vda5050/header.py`.

El FM ejecuta cada action como un paso, en orden y en el mismo robot
(decisión 218 del FM), y la entrega espera al «Listo» (decisión 223).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from .datos import Datos, Destino, Pieza

# Lo que la voz pone en `actionType`: la intención, no una action del FM.
INTENCION = "pedido"

# Parámetros de la mission de cogida (registros PLC del MiR, plan §3.4).
SUBPROGRAMA = "subprograma"
CANTIDAD = "cantidad"
POSE_KEYS = ("x", "y", "z", "rx", "ry", "rz")

# Límites de una order que el FM rechaza con validationError (CLAUDE.md §5.8).
# Mejor rechazarlo aquí, donde se puede explicar en términos de piezas.
MAX_NODOS = 32
MAX_ACTIONS_POR_NODO = 8


@dataclass(frozen=True)
class Motivo:
    linea: str | None       # clave de la línea (`objeto_1`); None si es del pedido entero
    motivo: str

    def as_dict(self) -> dict:
        return {"linea": self.linea, "motivo": self.motivo}


class PedidoRechazado(ValueError):
    def __init__(self, motivos: list[Motivo]):
        self.motivos = motivos
        super().__init__("; ".join(f"{m.linea}: {m.motivo}" if m.linea else m.motivo
                                   for m in motivos))


@dataclass(frozen=True)
class Linea:
    clave: str
    pieza: Pieza
    cantidad: int


@dataclass(frozen=True)
class Pedido:
    id: str
    destino: Destino
    lineas: tuple[Linea, ...]


def nuevo_id() -> str:
    return f"ped-{uuid.uuid4().hex[:8]}"


def _lineas_crudas(objetos: Any) -> list[tuple[str, Any]] | None:
    """`objetos` como diccionario (`objeto_N: {...}`, lo que manda la voz)
    o como lista; en la lista, la clave se inventa con la misma forma."""
    if isinstance(objetos, dict):
        return [(str(k), v) for k, v in objetos.items()]
    if isinstance(objetos, list):
        return [(f"objeto_{i}", v) for i, v in enumerate(objetos, start=1)]
    return None


def _cantidad(v: Any) -> int | None:
    """Entero ≥ 1. Se admite "3" (texto) porque la voz o un formulario
    pueden mandarlo así; no 2.5 ni true."""
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        n = v
    elif isinstance(v, str) and v.strip().isdigit():
        n = int(v.strip())
    else:
        return None
    return n if n >= 1 else None


def leer_pedido(d: Any, datos: Datos, id_si_falta: str | None = None) -> Pedido:
    """Valida el pedido (formato de §3.1). Si no trae `orderId`, usa
    `id_si_falta` o uno nuevo: el script y la página no tienen por qué
    inventarlo."""
    if not isinstance(d, dict):
        raise PedidoRechazado([Motivo(None, "el pedido no es un objeto JSON")])
    motivos: list[Motivo] = []

    intencion = d.get("actionType", INTENCION)
    if intencion != INTENCION:
        motivos.append(Motivo(None, f"actionType '{intencion}' no es un pedido (se espera '{INTENCION}')"))

    pedido_id = d.get("orderId")
    if pedido_id is None:
        pedido_id = id_si_falta or nuevo_id()
    elif not isinstance(pedido_id, str) or not pedido_id.strip():
        motivos.append(Motivo(None, "orderId debe ser un texto no vacío"))
        pedido_id = ""

    params = d.get("params")
    if not isinstance(params, dict):
        raise PedidoRechazado(motivos + [Motivo(None, "falta 'params' (lugar y objetos)")])

    destino = None
    lugar = params.get("lugar")
    if not isinstance(lugar, str) or not lugar.strip():
        motivos.append(Motivo(None, "falta el destino ('lugar')"))
    else:
        destino = datos.buscar_destino(lugar)
        if destino is None:
            motivos.append(Motivo(None, f"destino desconocido: '{lugar}'"))

    crudas = _lineas_crudas(params.get("objetos"))
    if not crudas:
        motivos.append(Motivo(None, "el pedido no tiene objetos"))
        crudas = []

    # Dos líneas de la misma pieza se suman en la primera: el robot para una
    # vez y el brazo coge el total (A11).
    sumadas: dict[str, list] = {}      # nombre de pieza → [clave, pieza, cantidad]
    for clave, linea in crudas:
        if not isinstance(linea, dict):
            motivos.append(Motivo(clave, "la línea no es un objeto (tipo y cantidad)"))
            continue
        tipo = linea.get("tipo")
        pieza = datos.buscar_pieza(tipo) if isinstance(tipo, str) else None
        cantidad = _cantidad(linea.get("cantidad"))
        if pieza is None:
            motivos.append(Motivo(clave, f"pieza desconocida: '{tipo}'" if tipo else "falta 'tipo'"))
        if cantidad is None:
            motivos.append(Motivo(clave, f"cantidad no válida: {linea.get('cantidad')!r} "
                                         "(un entero mayor que 0)"))
        if pieza is None or cantidad is None:
            continue
        if pieza.nombre in sumadas:
            sumadas[pieza.nombre][2] += cantidad
        else:
            sumadas[pieza.nombre] = [clave, pieza, cantidad]

    lineas = [Linea(c, p, n) for c, p, n in sumadas.values()]
    for ln in lineas:
        if ln.pieza.max_por_pedido is not None and ln.cantidad > ln.pieza.max_por_pedido:
            motivos.append(Motivo(ln.clave, f"{ln.cantidad} de '{ln.pieza.nombre}' es más de lo que "
                                            f"se coge en un pedido ({ln.pieza.max_por_pedido})"))

    # Una sola garra por pedido en la v1 (A10): el FM elige herramienta una
    # vez por order y no hay cambio entre paradas.
    garras: dict[str, list[str]] = {}
    for ln in lineas:
        if ln.pieza.herramienta:
            garras.setdefault(ln.pieza.herramienta, []).append(ln.pieza.nombre)
    if len(garras) > 1:
        detalle = "; ".join(f"{g}: {', '.join(ps)}" for g, ps in sorted(garras.items()))
        motivos.append(Motivo(None, f"mezcla piezas de garras distintas ({detalle}); "
                                    "de momento, una garra por pedido"))

    if lineas:
        por_parada: dict[str, int] = {}
        for ln in lineas:
            parada = datos.ubicaciones[ln.pieza.ubicacion].parada
            por_parada[parada] = por_parada.get(parada, 0) + 1
        # Igual que en `a_order`: cada parada, un nodo por cada 8 piezas; y la entrega.
        nodos = sum(-(-n // MAX_ACTIONS_POR_NODO) for n in por_parada.values()) + 1
        if nodos > MAX_NODOS:
            motivos.append(Motivo(None, f"demasiadas paradas para una order ({nodos - 1}); "
                                        f"como mucho {MAX_NODOS - 1}"))

    if motivos:
        raise PedidoRechazado(motivos)
    return Pedido(pedido_id, destino, tuple(lineas))


def _param(key: str, value: Any) -> dict:
    return {"key": key, "value": value}


def _accion(action_type: str, action_id: str, params: list[dict]) -> dict:
    return {"actionType": action_type, "actionId": action_id,
            "blockingType": "HARD", "actionParameters": params}


def ruta(pedido: Pedido, datos: Datos) -> list[Linea]:
    """Las líneas en el orden en que se cogen; la action `n` de la order
    (`<id>-n`) es la línea `n` de esta lista, y la entrega va detrás.

    Por `orden_ruta` de la ubicación (A8); el nombre desempata para que el
    mismo pedido dé siempre la misma order. Ubicaciones distintas en la
    misma parada (dos baldas de la misma estantería) van seguidas: el nodo
    va donde aparece su primera ubicación y el robot no se mueve entre
    ellas."""
    def clave_ruta(ln: Linea):
        u = datos.ubicaciones[ln.pieza.ubicacion]
        return (u.orden_ruta, u.nombre, ln.pieza.nombre)

    por_parada: dict[str, list[Linea]] = {}
    for ln in sorted(pedido.lineas, key=clave_ruta):
        por_parada.setdefault(datos.ubicaciones[ln.pieza.ubicacion].parada, []).append(ln)
    return [ln for lineas in por_parada.values() for ln in lineas]


def a_order(pedido: Pedido, datos: Datos) -> dict:
    """Order de `fleet/order` sin header (plan §3.3)."""
    cfg = datos.order
    # Un nodo por parada, con una action por pieza (ver `ruta`).
    por_parada: dict[str, list[Linea]] = {}
    for ln in ruta(pedido, datos):
        por_parada.setdefault(datos.ubicaciones[ln.pieza.ubicacion].parada, []).append(ln)

    pasos: list[tuple[str, list[dict]]] = []     # (parada, actions) de cada nodo
    n_action = 0

    def siguiente_id() -> str:
        nonlocal n_action
        n_action += 1
        return f"{pedido.id}-{n_action}"

    for parada, lineas in por_parada.items():
        acciones = []
        for ln in lineas:
            u = datos.ubicaciones[ln.pieza.ubicacion]
            params = [_param(cfg.parada_input, parada)]
            if cfg.herramienta_input and ln.pieza.herramienta:
                params.append(_param(cfg.herramienta_input, ln.pieza.herramienta))
            params.append(_param(SUBPROGRAMA, datos.cogidas[ln.pieza.cogida].subprograma))
            params.append(_param(CANTIDAD, ln.cantidad))
            params += [_param(k, v) for k, v in zip(POSE_KEYS, u.pose)]
            # Los fijos (p. ej. `prueba_estado` mientras el brazo es simulado)
            # no pisan lo calculado.
            usados = {p["key"] for p in params}
            params += [_param(k, v) for k, v in cfg.fijos.items() if k not in usados]
            acciones.append(_accion(cfg.coger, siguiente_id(), params))
        # Más de 8 actions por nodo: se parte en nodos seguidos en la misma
        # parada. El FM los hace en orden igual y la order sigue siendo válida.
        for i in range(0, len(acciones), MAX_ACTIONS_POR_NODO):
            pasos.append((parada, acciones[i:i + MAX_ACTIONS_POR_NODO]))

    pasos.append((pedido.destino.parada, [
        _accion(cfg.entregar, siguiente_id(), [_param(cfg.parada_input, pedido.destino.parada)])]))

    # VDA 5050: sequenceId par en los nodos e impar en los edges, n-1 edges
    # para n nodos. El MiR no navega por ellos (va con su mission), pero sin
    # ellos la order no es válida.
    nodos = [{"nodeId": parada, "sequenceId": 2 * i, "released": True, "actions": acciones}
             for i, (parada, acciones) in enumerate(pasos)]
    edges = [{"edgeId": f"e{i + 1}", "sequenceId": 2 * i + 1, "released": True,
              "startNodeId": nodos[i]["nodeId"], "endNodeId": nodos[i + 1]["nodeId"],
              "actions": []}
             for i in range(len(nodos) - 1)]
    return {"orderId": pedido.id, "orderUpdateId": 0, "nodes": nodos, "edges": edges}
