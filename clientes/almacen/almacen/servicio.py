"""El módulo almacén: une datos, pedidos guardados y el FM.

`Almacen` no sabe de MQTT: recibe un `bus` con tres métodos (publicar una
order, cancelarla, confirmar la descarga) y le llegan las respuestas del FM
con `con_respuesta`/`con_state`. Así se prueba con un bus falso, y la misma
clase sirve al script, a la API HTTP y a la página.
"""
from __future__ import annotations

import logging
from typing import Protocol

from .datos import Datos
from .pedido import a_order, leer_pedido
from .registro import Registro
from .seguimiento import ESPERANDO_DESCARGA, Seguimiento, con_respuesta, con_state, nuevo

log = logging.getLogger("almacen")


class Bus(Protocol):
    def publicar_order(self, order: dict, serial: str | None = None) -> None: ...
    def cancelar(self, order_id: str) -> None: ...
    def confirmar(self, serial: str, action_id: str) -> None: ...


class NoSePuede(ValueError):
    """Una acción sobre un pedido que no la admite (cancelar uno terminado…)."""


class Almacen:
    def __init__(self, datos: Datos, registro: Registro, bus: Bus):
        self.datos = datos
        self.registro = registro
        self.bus = bus

    def pedir(self, d: object, id_si_falta: str | None = None,
              robot: str | None = None) -> tuple[Seguimiento, bool]:
        """Valida y publica un pedido. Devuelve `(seguimiento, nuevo)`.

        El `orderId` es la clave de idempotencia (plan §3.1): el mismo pedido
        dos veces (la voz reintenta si no oye respuesta) no crea dos ni
        vuelve a publicar; devuelve el que hay, con `nuevo=False`.
        Lanza `PedidoRechazado` con los motivos por línea.

        `robot`: para pruebas, la order va a ese robot y no al asignador."""
        pedido = leer_pedido(d, self.datos, id_si_falta)
        previo = self.registro.get(pedido.id)
        if previo is not None:
            return previo, False
        order = a_order(pedido, self.datos)
        seg = nuevo(pedido, order, self.datos)
        if robot:
            seg.serial, seg.detalle = robot, f"enviado a {robot}, sin respuesta todavía"
        self.bus.publicar_order(order, robot)
        self.registro.guardar(seg)
        log.info("pedido %s → %s: %s", seg.id, seg.destino,
                 ", ".join(f"{ln['pieza']} ×{ln['cantidad']}" for ln in seg.lineas))
        return seg, True

    def _vivo(self, pedido_id: str) -> Seguimiento:
        seg = self.registro.get(pedido_id)
        if seg is None:
            raise KeyError(pedido_id)
        if seg.terminado:
            raise NoSePuede(f"el pedido {pedido_id} ya terminó ({seg.estado})")
        return seg

    def cancelar(self, pedido_id: str) -> Seguimiento:
        """`cancelOrder` por `fleet/instantActions`: vale esté en la cola o
        en un robot. El resultado llega luego (`CANCELLED`). Ojo: no para el
        brazo, que termina la cogida en curso (plan §3.4)."""
        seg = self._vivo(pedido_id)
        self.bus.cancelar(seg.id)
        log.info("pedido %s: cancelación pedida", seg.id)
        return seg

    def listo(self, pedido_id: str) -> Seguimiento:
        """El «Listo» de la persona en la mesa: `confirmAction` al robot,
        con el `actionId` de la entrega para que un clic tardío no confirme
        otra espera (decisión 223)."""
        seg = self._vivo(pedido_id)
        if seg.estado != ESPERANDO_DESCARGA or not seg.serial or not seg.paso_actual:
            raise NoSePuede(f"el pedido {pedido_id} no está esperando a que descarguen ({seg.estado})")
        self.bus.confirmar(seg.serial, seg.paso_actual)
        log.info("pedido %s: «Listo» enviado a %s", seg.id, seg.serial)
        return seg

    # --- lo que llega del FM -------------------------------------------------
    def con_respuesta(self, d: dict) -> Seguimiento | None:
        seg = self.registro.get(d.get("orderId"))
        return self._aplica(seg, lambda: con_respuesta(seg, d))

    def con_state(self, serial: str, d: dict) -> Seguimiento | None:
        seg = self.registro.get(d.get("orderId"))
        return self._aplica(seg, lambda: con_state(seg, serial, d))

    def _aplica(self, seg: Seguimiento | None, aplicar) -> Seguimiento | None:
        """Aplica un mensaje; si cambió algo, lo guarda y lo devuelve. Al log
        solo va el cambio de estado o de detalle: la cuenta atrás del plazo
        cambia cada segundo y no dice nada nuevo."""
        if seg is None:
            return None
        antes = (seg.estado, seg.detalle)
        if not aplicar():
            return None
        self.registro.guardar(seg)
        if (seg.estado, seg.detalle) != antes:
            log.info("pedido %s: %s — %s", seg.id, seg.estado, seg.detalle)
        return seg
