"""El módulo habla con el FM por MQTT, como cualquier emisor de orders
(README del FM, «Contrato de integración»):

- publica `fleet/order` y, para cancelar, `fleet/instantActions` con
  `cancelOrder` + `orderId` (vale esté en la cola o en un robot);
- el «Listo» es `confirmAction` en las instantActions **del robot**, cuyo
  `manufacturer` se aprende de su `state` (cada robot lleva el de su marca);
- escucha `fleet/order_response` y el `state` de todos los robots.

Como en el FM (decisión 14), paho solo encola desde su hilo; quien usa el
bus vacía la cola en su propio hilo con `atender()`, así `Almacen` nunca se
toca desde dos hilos a la vez.
"""
from __future__ import annotations

import json
import logging
import queue
import uuid

import paho.mqtt.client as mqtt

from fm.vda5050.header import HeaderCounter, make_header, parse_topic, topic

log = logging.getLogger("almacen.mqtt")

FLEET = "fleet"


class FmMqtt:
    def __init__(self, host: str = "localhost", port: int = 1883, fleet_manufacturer: str = "imperial_fleet"):
        self.fleet_man = fleet_manufacturer
        self.headers = HeaderCounter()
        self.inbox: queue.Queue = queue.Queue()
        self.fabricante: dict[str, str] = {}      # serial → manufacturer, visto en su state
        # Client id propio y único: dos clientes con el mismo id se echan
        # uno a otro del broker.
        self.c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"almacen-{uuid.uuid4().hex[:8]}")
        self.c.on_connect = self._on_connect
        self.c.on_message = self._on_message
        self.c.connect(host, port, keepalive=30)
        self.c.loop_start()

    def cerrar(self) -> None:
        self.c.loop_stop()
        self.c.disconnect()

    # --- hilo de paho: solo encola ---------------------------------------------
    def _on_connect(self, c, _userdata, _flags, reason_code, _props) -> None:
        if reason_code.is_failure:
            log.error("no se pudo conectar al broker: %s", reason_code)
            return
        c.subscribe(topic(self.fleet_man, FLEET, "order_response"), 1)
        c.subscribe(topic("+", "+", "state"), 0)

    def _on_message(self, _c, _userdata, msg) -> None:
        t = parse_topic(msg.topic)
        if t is None:
            return
        try:
            d = json.loads(msg.payload)
        except ValueError:
            return
        # Topic ≡ header (CLAUDE.md §5.1): un mensaje que no cuadra no es del FM.
        if not isinstance(d, dict) or d.get("manufacturer") != t.manufacturer or d.get("serialNumber") != t.serial:
            return
        self.inbox.put((t, d))

    # --- hilo de quien usa el bus -------------------------------------------------
    def atender(self, almacen, espera_s: float = 0.0) -> list:
        """Aplica al `almacen` lo que haya llegado (esperando hasta
        `espera_s` al primer mensaje). Devuelve los pedidos que cambiaron."""
        cambiados = []
        try:
            item = self.inbox.get(timeout=espera_s) if espera_s > 0 else self.inbox.get_nowait()
        except queue.Empty:
            return cambiados
        while True:
            t, d = item
            if t.subtopic == "order_response" and t.serial == FLEET:
                seg = almacen.con_respuesta(d)
            elif t.subtopic == "state" and t.serial != FLEET:
                self.fabricante[t.serial] = t.manufacturer
                seg = almacen.con_state(t.serial, d)
            else:
                seg = None
            if seg is not None:
                cambiados.append(seg)
            try:
                item = self.inbox.get_nowait()
            except queue.Empty:
                return cambiados

    def _publicar(self, manufacturer: str, serial: str, subtopic: str, cuerpo: dict) -> None:
        t = topic(manufacturer, serial, subtopic)
        msg = {**make_header(self.headers, manufacturer, serial, subtopic), **cuerpo}
        self.c.publish(t, json.dumps(msg), qos=1)

    def publicar_order(self, order: dict, serial: str | None = None) -> None:
        """A `fleet/order` (elige el FM) o, con `serial`, al topic `order` de
        ese robot (para probar en uno concreto; sin cola ni
        `order_response`: si el FM la rechaza, solo lo dice su `state`)."""
        if serial is None:
            self._publicar(self.fleet_man, FLEET, "order", order)
            return
        manufacturer = self.fabricante.get(serial)
        if manufacturer is None:
            raise RuntimeError(f"no se ha visto ningún state de {serial}: no sé su manufacturer")
        self._publicar(manufacturer, serial, "order", order)

    def _instant(self, action_type: str, params: dict) -> dict:
        return {"actions": [{"actionType": action_type, "actionId": f"alm-{uuid.uuid4().hex[:8]}",
                             "blockingType": "HARD",
                             "actionParameters": [{"key": k, "value": v} for k, v in params.items()]}]}

    def cancelar(self, order_id: str) -> None:
        self._publicar(self.fleet_man, FLEET, "instantActions", self._instant("cancelOrder", {"orderId": order_id}))

    def confirmar(self, serial: str, action_id: str) -> None:
        manufacturer = self.fabricante.get(serial)
        if manufacturer is None:
            raise RuntimeError(f"no se ha visto ningún state de {serial}: no sé su manufacturer")
        self._publicar(manufacturer, serial, "instantActions", self._instant("confirmAction", {"actionId": action_id}))
