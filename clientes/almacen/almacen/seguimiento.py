"""Cómo va un pedido, a partir de lo que publica el FM (puro, sin MQTT).

Dos fuentes, las de cualquier emisor de orders:

- `fleet/order_response`: el veredicto del asignador (en cola, asignada,
  rechazada, cancelada…; tabla en `docs/plan-cola.md` §3). Dice poco de la
  ejecución: el final normal **no** llega por aquí.
- `state` del robot que la lleva: un `actionStates[]` por action de la order
  (decisión 218) y, en la entrega, `CONFIRM_PENDING`/`CONFIRM_IN` en
  `information[]` mientras espera el «Listo» (decisión 223).

Un pedido terminado (entregado, fallado, cancelado o rechazado) ya no
cambia: el robot sigue publicando su última order un rato y no debe
«resucitarlo».
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from fm.vda5050.header import now_iso

from .datos import Datos
from .pedido import Pedido, ruta

# Estados del pedido (lo que verá la persona en la página y la voz).
ENVIADO = "ENVIADO"                    # publicado, sin respuesta del FM todavía
EN_COLA = "EN_COLA"                    # todos los robots ocupados: espera en la cola del FM
EN_MARCHA = "EN_MARCHA"                # un robot lo está haciendo
ESPERANDO_DESCARGA = "ESPERANDO_DESCARGA"   # en la mesa, hasta el «Listo» o el plazo
ENTREGADO = "ENTREGADO"
FALLADO = "FALLADO"
CANCELADO = "CANCELADO"
RECHAZADO = "RECHAZADO"                # el FM no lo acepta (ningún robot puede, order mal…)

TERMINADOS = frozenset({ENTREGADO, FALLADO, CANCELADO, RECHAZADO})

# Lo que pone el FM en `actionResult` al cancelar (fm/orders.py, `cancel`).
_CANCELADA = "cancelada por cancelOrder"
_CONFIRM_PENDING = "CONFIRM_PENDING"
_CONFIRM_IN = "CONFIRM_IN"


@dataclass
class Paso:
    action_id: str
    parada: str
    que: str                 # «contactor ×2», «entrega»


@dataclass
class Seguimiento:
    id: str
    destino: str
    lineas: list[dict]                   # [{pieza, cantidad}] en el orden de la ruta
    pasos: list[Paso]
    order: dict                          # la order publicada (sin header)
    creado: str = field(default_factory=now_iso)
    actualizado: str = field(default_factory=now_iso)
    estado: str = ENVIADO
    detalle: str = ""
    serial: str | None = None            # robot que lo lleva
    paso_actual: str | None = None       # actionId del paso en curso
    plazo_s: int | None = None           # en ESPERANDO_DESCARGA: segundos que quedan

    @property
    def terminado(self) -> bool:
        return self.estado in TERMINADOS

    def paso(self, action_id: str | None) -> Paso | None:
        return next((p for p in self.pasos if p.action_id == action_id), None)

    def as_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Seguimiento":
        d = dict(d)
        d["pasos"] = [Paso(**p) for p in d.get("pasos", [])]
        return cls(**d)


def nuevo(pedido: Pedido, order: dict, datos: Datos) -> Seguimiento:
    lineas = ruta(pedido, datos)
    pasos = [Paso(f"{pedido.id}-{i}", datos.ubicaciones[ln.pieza.ubicacion].parada,
                  f"{ln.pieza.nombre} ×{ln.cantidad}")
             for i, ln in enumerate(lineas, start=1)]
    pasos.append(Paso(f"{pedido.id}-{len(lineas) + 1}", pedido.destino.parada, "entrega"))
    return Seguimiento(pedido.id, pedido.destino.nombre,
                       [{"pieza": ln.pieza.nombre, "cantidad": ln.cantidad} for ln in lineas],
                       pasos, order, detalle="enviado al FM, sin respuesta todavía")


def _cambia(seg: Seguimiento, **campos: Any) -> bool:
    cambios = {k: v for k, v in campos.items() if getattr(seg, k) != v}
    for k, v in cambios.items():
        setattr(seg, k, v)
    if cambios:
        seg.actualizado = now_iso()
    return bool(cambios)


def con_respuesta(seg: Seguimiento, d: dict) -> bool:
    """Aplica un `order_response` de este pedido. True si algo cambió."""
    if seg.terminado or d.get("orderId") != seg.id:
        return False
    status = d.get("status")
    texto = d.get("errorDescription") or d.get("description") or ""
    if status == "QUEUED":
        puesto = d.get("queuePosition")
        return _cambia(seg, estado=EN_COLA,
                       detalle=f"en la cola del FM (puesto {puesto}): {texto}" if puesto else texto)
    if status == "ASSIGNED":
        serial = d.get("assignedSerial")
        if seg.estado in (ENVIADO, EN_COLA):
            return _cambia(seg, estado=EN_MARCHA, serial=serial, detalle=f"asignado a {serial}")
        return _cambia(seg, serial=serial)
    if status == "REJECTED":
        return _cambia(seg, estado=RECHAZADO, detalle=texto)
    if status in ("FAILED", "EXPIRED"):
        return _cambia(seg, estado=FALLADO, detalle=texto)
    if status == "CANCELLED":
        return _cambia(seg, estado=CANCELADO, detalle=texto)
    if status == "FINISHED":
        return _cambia(seg, estado=ENTREGADO, detalle=texto, paso_actual=None, plazo_s=None)
    if status == "CANCEL_FAILED":
        return _cambia(seg, detalle=f"no se pudo cancelar: {texto}")
    return False


def con_state(seg: Seguimiento, serial: str, d: dict) -> bool:
    """Aplica el `state` de un robot. Solo cuenta si lleva este pedido."""
    if seg.terminado or d.get("orderId") != seg.id:
        return False
    estados = {a.get("actionId"): a for a in d.get("actionStates") or []}
    nuestros = [(p, estados.get(p.action_id)) for p in seg.pasos]
    if any(a is None for _, a in nuestros):
        return False        # no es la order que publicamos (otro emisor con el mismo id)
    n = len(seg.pasos)

    if all(a.get("actionStatus") == "FINISHED" for _, a in nuestros):
        return _cambia(seg, estado=ENTREGADO, serial=serial, paso_actual=None, plazo_s=None,
                       detalle=f"entregado en {seg.destino}")

    # El primer paso FAILED es el que cortó la order; los que van detrás
    # también salen FAILED («no se ejecuta: …») y no dicen nada nuevo.
    for i, (p, a) in enumerate(nuestros, start=1):
        if a.get("actionStatus") == "FAILED":
            motivo = a.get("actionResult") or _error_de_order(d, seg.id) or "sin motivo"
            if _CANCELADA in motivo:
                return _cambia(seg, estado=CANCELADO, serial=serial, plazo_s=None,
                               detalle=f"cancelado en el paso {i}/{n} ({p.que} en {p.parada})")
            return _cambia(seg, estado=FALLADO, serial=serial, paso_actual=p.action_id, plazo_s=None,
                           detalle=f"falló en el paso {i}/{n} ({p.que} en {p.parada}): {motivo}")

    # v3: `infoDescriptor` (en v2 era `infoDescription`).
    infos = {x.get("infoType"): x.get("infoDescriptor") for x in d.get("information") or []}
    esperando = seg.paso(infos.get(_CONFIRM_PENDING))
    if esperando is not None:
        plazo = infos.get(_CONFIRM_IN)
        plazo_s = int(plazo) if plazo and plazo.isdigit() else None
        return _cambia(seg, estado=ESPERANDO_DESCARGA, serial=serial, paso_actual=esperando.action_id,
                       plazo_s=plazo_s, detalle=f"en {esperando.parada}: esperando a que descarguen")

    # En marcha: el paso vivo; entre dos pasos, el primero que falta.
    vivo = next((p for p, a in nuestros if a.get("actionStatus") in ("INITIALIZING", "RUNNING", "PAUSED")), None)
    if vivo is None:
        vivo = next((p for p, a in nuestros if a.get("actionStatus") == "WAITING"), seg.pasos[-1])
    i = seg.pasos.index(vivo) + 1
    pausa = " (en pausa)" if estados[vivo.action_id].get("actionStatus") == "PAUSED" or d.get("paused") else ""
    return _cambia(seg, estado=EN_MARCHA, serial=serial, paso_actual=vivo.action_id, plazo_s=None,
                   detalle=f"paso {i}/{n}: {vivo.que} en {vivo.parada}{pausa}")


def _error_de_order(d: dict, order_id: str) -> str | None:
    """Descripción del primer error del `state` que apunta a esta order."""
    for e in d.get("errors") or []:
        for r in e.get("errorReferences") or []:
            if r.get("referenceKey") == "orderId" and r.get("referenceValue") == order_id:
                return e.get("errorDescription")
    return None
