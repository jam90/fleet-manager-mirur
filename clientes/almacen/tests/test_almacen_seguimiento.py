"""Seguimiento del pedido con lo que publica el FM, y el servicio con un bus falso."""
from dataclasses import asdict
from pathlib import Path

import pytest

from almacen.datos import cargar
from almacen.pedido import PedidoRechazado
from almacen.registro import Registro
from almacen.seguimiento import (CANCELADO, EN_COLA, EN_MARCHA, ENTREGADO, ENVIADO, ESPERANDO_DESCARGA,
                                 FALLADO, RECHAZADO)
from almacen.servicio import Almacen, NoSePuede
from fm.vda5050.state import Info

EJEMPLO = Path(__file__).resolve().parent.parent / "datos-ejemplo.yaml"
ID = "mm-1"


class BusFalso:
    def __init__(self):
        self.orders, self.cancelados, self.confirmados = [], [], []

    def publicar_order(self, order, serial=None):
        self.orders.append(order)
        self.a_robot = serial

    def cancelar(self, order_id):
        self.cancelados.append(order_id)

    def confirmar(self, serial, action_id):
        self.confirmados.append((serial, action_id))


@pytest.fixture
def bus():
    return BusFalso()


@pytest.fixture
def almacen(bus, tmp_path):
    return Almacen(cargar(EJEMPLO), Registro(tmp_path / "pedidos.json"), bus)


def pedir(almacen, order_id=ID):
    """Contactor (Almacen_1) y cable (Almacen_4) a la mesa: pasos mm-1-1, -2 y la entrega -3."""
    seg, _ = almacen.pedir({"actionType": "pedido", "orderId": order_id, "params": {
        "lugar": "mesa", "objetos": [{"tipo": "cable", "cantidad": 2}, {"tipo": "contactor", "cantidad": 1}]}})
    return seg


def respuesta(status, **extra):
    return {"orderId": ID, "orderUpdateId": 0, "status": status, **extra}


def state(*estados, info=(), errors=(), order_id=ID, paused=False):
    """`state` del robot con un actionStatus por paso (y su actionResult si es una tupla)."""
    acts = []
    for i, e in enumerate(estados, start=1):
        st, res = e if isinstance(e, tuple) else (e, None)
        acts.append({"actionId": f"{order_id}-{i}", "actionType": "x", "actionStatus": st,
                     **({"actionResult": res} if res else {})})
    return {"orderId": order_id, "orderUpdateId": 0, "paused": paused, "actionStates": acts,
            # Con la clase del FM: si cambia un nombre de campo, el test lo ve.
            "information": [asdict(Info(k, "INFO", v)) for k, v in info],
            "errors": list(errors)}


def test_pedir_publica_y_guarda(almacen, bus, tmp_path):
    seg = pedir(almacen)
    assert seg.estado == ENVIADO
    assert [(p.action_id, p.parada, p.que) for p in seg.pasos] == [
        ("mm-1-1", "Almacen_1", "contactor ×1"), ("mm-1-2", "Almacen_4", "cable 0,5 mm ×2"),
        ("mm-1-3", "Montaje", "entrega")]
    assert len(bus.orders) == 1 and bus.orders[0]["orderId"] == ID
    # Otro proceso que lee el fichero lo ve igual.
    otro = Registro(tmp_path / "pedidos.json").get(ID)
    assert otro.as_dict() == seg.as_dict()


def test_el_mismo_pedido_dos_veces_no_se_publica_otra_vez(almacen, bus):
    pedir(almacen)
    seg, es_nuevo = almacen.pedir({"actionType": "pedido", "orderId": ID,
                                   "params": {"lugar": "mesa", "objetos": [{"tipo": "borne", "cantidad": 1}]}})
    assert not es_nuevo and seg.lineas[0]["pieza"] == "contactor"
    assert len(bus.orders) == 1


def test_pedido_rechazado_no_publica(almacen, bus):
    with pytest.raises(PedidoRechazado):
        almacen.pedir({"params": {"lugar": "mesa", "objetos": [{"tipo": "tuerca", "cantidad": 1}]}})
    assert bus.orders == [] and almacen.registro.pedidos == {}


def test_de_la_cola_a_la_entrega(almacen, bus):
    seg = pedir(almacen)
    almacen.con_respuesta(respuesta("QUEUED", queuePosition=1, description="ahora no puede ningún robot"))
    assert seg.estado == EN_COLA and "puesto 1" in seg.detalle
    almacen.con_respuesta(respuesta("ASSIGNED", assignedSerial="mir-1"))
    assert (seg.estado, seg.serial) == (EN_MARCHA, "mir-1")

    almacen.con_state("mir-1", state("RUNNING", "WAITING", "WAITING"))
    assert seg.detalle == "paso 1/3: contactor ×1 en Almacen_1" and seg.paso_actual == "mm-1-1"
    # Entre dos pasos (uno acabado, el siguiente sin empezar) sigue en marcha.
    almacen.con_state("mir-1", state("FINISHED", "WAITING", "WAITING"))
    assert seg.detalle == "paso 2/3: cable 0,5 mm ×2 en Almacen_4"
    almacen.con_state("mir-1", state("FINISHED", "RUNNING", "WAITING", paused=True))
    assert seg.detalle.endswith("(en pausa)")

    almacen.con_state("mir-1", state("FINISHED", "FINISHED", "RUNNING",
                                     info=[("CONFIRM_PENDING", "mm-1-3"), ("CONFIRM_IN", "175")]))
    assert (seg.estado, seg.paso_actual, seg.plazo_s) == (ESPERANDO_DESCARGA, "mm-1-3", 175)
    almacen.listo(ID)
    assert bus.confirmados == [("mir-1", "mm-1-3")]

    almacen.con_state("mir-1", state("FINISHED", "FINISHED", "FINISHED"))
    assert seg.estado == ENTREGADO and seg.plazo_s is None
    # Terminado ya no cambia, diga lo que diga el robot después.
    assert almacen.con_state("mir-1", state("RUNNING", "WAITING", "WAITING")) is None
    assert almacen.registro.vivos() == []


def test_falla_en_una_parada(almacen):
    seg = pedir(almacen)
    almacen.con_state("mir-1", state("FINISHED", ("FAILED", "mission Aborted: brazo en error"),
                                     ("FAILED", "no se ejecuta: la order se cortó en mm-1-2")))
    assert seg.estado == FALLADO
    assert seg.detalle == "falló en el paso 2/3 (cable 0,5 mm ×2 en Almacen_4): mission Aborted: brazo en error"


def test_fallo_sin_actionResult_usa_el_error_de_la_order(almacen):
    seg = pedir(almacen)
    err = {"errorType": "ORDER_EXECUTION_FAILED", "errorLevel": "WARNING", "errorDescription": "Aborted",
           "errorReferences": [{"referenceKey": "orderId", "referenceValue": ID}]}
    almacen.con_state("mir-1", state("FAILED", "FAILED", "FAILED", errors=[err]))
    assert seg.detalle.endswith(": Aborted")


def test_cancelar(almacen, bus):
    seg = pedir(almacen)
    almacen.cancelar(ID)
    assert bus.cancelados == [ID]
    almacen.con_state("mir-1", state(("FAILED", "cancelada por cancelOrder"), "FAILED", "FAILED"))
    assert seg.estado == CANCELADO and "paso 1/3" in seg.detalle
    with pytest.raises(NoSePuede, match="ya terminó"):
        almacen.cancelar(ID)


def test_cancelar_en_la_cola_y_cancelacion_fallida(almacen):
    seg = pedir(almacen)
    almacen.con_respuesta(respuesta("CANCEL_FAILED", errorDescription="no está en la cola"))
    assert seg.estado == ENVIADO and seg.detalle == "no se pudo cancelar: no está en la cola"
    almacen.con_respuesta(respuesta("CANCELLED", description="descartada con cancelOrder"))
    assert seg.estado == CANCELADO


@pytest.mark.parametrize("status, estado", [("REJECTED", RECHAZADO), ("FAILED", FALLADO), ("EXPIRED", FALLADO),
                                            ("FINISHED", ENTREGADO)])
def test_respuestas_que_terminan(almacen, status, estado):
    seg = pedir(almacen)
    almacen.con_respuesta(respuesta(status, errorDescription="motivo"))
    assert seg.estado == estado and seg.terminado


def test_listo_solo_si_espera_descarga(almacen):
    pedir(almacen)
    with pytest.raises(NoSePuede, match="no está esperando"):
        almacen.listo(ID)
    with pytest.raises(KeyError):
        almacen.listo("otro")


def test_ignora_otras_orders(almacen):
    seg = pedir(almacen)
    assert almacen.con_state("mir-1", state("RUNNING", order_id="otra")) is None
    # Mismo id pero con otras actions: no es la order que publicamos.
    assert almacen.con_state("mir-1", {"orderId": ID, "actionStates": [{"actionId": "a1", "actionStatus": "RUNNING"}]}) is None
    assert seg.estado == ENVIADO


def test_la_cuenta_atras_se_guarda_sin_ensuciar_el_log(almacen, caplog):
    pedir(almacen)
    caplog.set_level("INFO", logger="almacen")
    for quedan in ("60", "59", "58"):
        almacen.con_state("mir-1", state("FINISHED", "FINISHED", "RUNNING",
                                         info=[("CONFIRM_PENDING", "mm-1-3"), ("CONFIRM_IN", quedan)]))
    assert almacen.registro.get(ID).plazo_s == 58
    assert len([r for r in caplog.records if "ESPERANDO_DESCARGA" in r.getMessage()]) == 1


def test_pedido_a_un_robot_concreto(almacen, bus):
    seg, _ = almacen.pedir({"orderId": ID, "params": {"lugar": "mesa", "objetos": [{"tipo": "cable", "cantidad": 1}]}},
                           robot="mir-2")
    assert bus.a_robot == "mir-2" and seg.serial == "mir-2"
    almacen.con_state("mir-2", state("RUNNING", "WAITING"))
    assert seg.estado == EN_MARCHA
