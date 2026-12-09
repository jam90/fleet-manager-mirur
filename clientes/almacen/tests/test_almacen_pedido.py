"""Pedido → order (plan §3.1 y §3.3)."""
import re
from pathlib import Path

import pytest
import yaml

from almacen.datos import cargar, desde_dict
from almacen.pedido import PedidoRechazado, a_order, leer_pedido
from fm.vda5050.header import HeaderCounter, make_header
from fm.vda5050.order import parse_order
from fm.vda5050.schemas import validation_errors

EJEMPLO = Path(__file__).resolve().parent.parent / "datos-ejemplo.yaml"


@pytest.fixture
def datos():
    return cargar(EJEMPLO)


def de_voz(objetos, lugar="mesa", order_id="mm-a1b2c3d4", **extra):
    """Pedido con el formato que manda la voz (§3.1)."""
    return {"actionType": "pedido", "orderId": order_id,
            "params": {"objetos": objetos, "lugar": lugar}, **extra}


def params(action) -> dict:
    return {p["key"]: p["value"] for p in action["actionParameters"]}


def motivos(e) -> list[tuple]:
    return [(m.linea, m.motivo) for m in e.value.motivos]


def test_pedido_de_la_voz_a_order(datos):
    pedido = leer_pedido(de_voz({
        "objeto_1": {"tipo": "tornillos", "cantidad": 3},
        "objeto_2": {"tipo": "Contactor", "cantidad": 2},
    }), datos)
    assert pedido.id == "mm-a1b2c3d4" and pedido.destino.parada == "Montaje"
    order = a_order(pedido, datos)

    assert order["orderId"] == "mm-a1b2c3d4" and order["orderUpdateId"] == 0
    # Por orden_ruta (Almacen_1 antes que Almacen_3), no por el del pedido.
    assert [n["nodeId"] for n in order["nodes"]] == ["Almacen_1", "Almacen_3", "Montaje"]
    assert [n["sequenceId"] for n in order["nodes"]] == [0, 2, 4]
    assert all(n["released"] for n in order["nodes"])
    contactor = order["nodes"][0]["actions"][0]
    assert contactor["actionType"] == "cogerv2" and contactor["actionId"] == "mm-a1b2c3d4-1"
    assert params(contactor) == {"target_pos": "Almacen_1", "subprograma": 1, "cantidad": 2,
                                 "x": 0.4, "y": -0.15, "z": 0.3, "rx": 0.0, "ry": 3.1416, "rz": 0.0,
                                 "prueba_estado": 2}
    entrega = order["nodes"][2]["actions"][0]
    assert entrega["actionType"] == "entregar" and entrega["actionId"] == "mm-a1b2c3d4-3"
    assert params(entrega) == {"target_pos": "Montaje"}
    assert order["edges"] == [
        {"edgeId": "e1", "sequenceId": 1, "released": True, "startNodeId": "Almacen_1",
         "endNodeId": "Almacen_3", "actions": []},
        {"edgeId": "e2", "sequenceId": 3, "released": True, "startNodeId": "Almacen_3",
         "endNodeId": "Montaje", "actions": []},
    ]


def test_la_order_la_acepta_el_fm_y_cumple_el_esquema(datos):
    pedido = leer_pedido(de_voz({"a": {"tipo": "cable", "cantidad": 1}, "b": {"tipo": "borne", "cantidad": 2},
                                 "c": {"tipo": "diferencial", "cantidad": 4}}), datos)
    order = {**make_header(HeaderCounter(), "imperial_fleet", "fleet", "order"), **a_order(pedido, datos)}
    assert validation_errors("order", order) == []
    parsed = parse_order(order)
    assert len(parsed.nodes) == 3


def test_dos_ubicaciones_en_la_misma_parada_son_un_nodo(datos):
    order = a_order(leer_pedido(de_voz([{"tipo": "borne", "cantidad": 2},
                                        {"tipo": "cable", "cantidad": 1}]), datos), datos)
    almacen_4 = order["nodes"][0]
    assert almacen_4["nodeId"] == "Almacen_4"
    # cable (orden_ruta 40) antes que borne (41), aunque el pedido diga lo contrario.
    assert [params(a)["cantidad"] for a in almacen_4["actions"]] == [1, 2]
    assert [params(a)["subprograma"] for a in almacen_4["actions"]] == [2, 2]
    assert len(order["nodes"]) == 2 and len(order["edges"]) == 1


def test_lista_sin_order_id(datos):
    pedido = leer_pedido({"params": {"lugar": "montaje", "objetos": [{"tipo": "cable", "cantidad": "3"}]}},
                         datos, id_si_falta="ped-prueba")
    assert pedido.id == "ped-prueba"
    assert pedido.lineas[0].clave == "objeto_1" and pedido.lineas[0].cantidad == 3
    assert leer_pedido({"params": {"lugar": "mesa", "objetos": [{"tipo": "cable", "cantidad": 1}]}},
                       datos).id.startswith("ped-")


def test_la_misma_pieza_dos_veces_se_suma(datos):
    pedido = leer_pedido(de_voz({"objeto_1": {"tipo": "tornillo", "cantidad": 3},
                                 "objeto_2": {"tipo": "tornillos M8", "cantidad": 4}}), datos)
    assert [(ln.clave, ln.pieza.nombre, ln.cantidad) for ln in pedido.lineas] == [("objeto_1", "tornillo M8", 7)]


def test_motivo_por_linea(datos):
    with pytest.raises(PedidoRechazado) as e:
        leer_pedido(de_voz({"objeto_1": {"tipo": "tuerca", "cantidad": 2},
                            "objeto_2": {"tipo": "contactor", "cantidad": 0},
                            "objeto_3": {"tipo": "cable", "cantidad": 1},
                            "objeto_4": {"tipo": "diferencial", "cantidad": 5}}), datos)
    assert motivos(e) == [
        ("objeto_1", "pieza desconocida: 'tuerca'"),
        ("objeto_2", "cantidad no válida: 0 (un entero mayor que 0)"),
        ("objeto_4", "5 de 'diferencial' es más de lo que se coge en un pedido (4)"),
    ]


def test_el_maximo_cuenta_lo_sumado(datos):
    with pytest.raises(PedidoRechazado, match="7 de 'contactor'"):
        leer_pedido(de_voz([{"tipo": "contactor", "cantidad": 4}, {"tipo": "contactores", "cantidad": 3}]), datos)


@pytest.mark.parametrize("pedido, motivo", [
    (de_voz([{"tipo": "cable", "cantidad": 1}], lugar="mesa 7"), "destino desconocido: 'mesa 7'"),
    (de_voz([{"tipo": "cable", "cantidad": 1}], lugar=""), "falta el destino ('lugar')"),
    (de_voz({}), "el pedido no tiene objetos"),
    (de_voz([{"tipo": "cable", "cantidad": 1}], actionType="coger"), "actionType 'coger' no es un pedido"),
    (de_voz([{"tipo": "cable", "cantidad": 1}], order_id=""), "orderId debe ser un texto no vacío"),
    ({"actionType": "pedido"}, "falta 'params'"),
    ("tres contactores", "no es un objeto JSON"),
])
def test_fallos_del_pedido_entero(datos, pedido, motivo):
    with pytest.raises(PedidoRechazado, match=re.escape(motivo)):
        leer_pedido(pedido, datos)


@pytest.mark.parametrize("cantidad", [2.5, True, "dos", None, -1])
def test_cantidades_no_validas(datos, cantidad):
    with pytest.raises(PedidoRechazado, match="cantidad no válida"):
        leer_pedido(de_voz([{"tipo": "cable", "cantidad": cantidad}]), datos)


def test_garras_mezcladas(datos):
    crudo = yaml.safe_load(EJEMPLO.read_text(encoding="utf-8"))
    crudo["piezas"]["contactor"]["herramienta"] = "dh"
    otros = desde_dict(crudo)
    with pytest.raises(PedidoRechazado) as e:
        leer_pedido(de_voz([{"tipo": "contactor", "cantidad": 1}, {"tipo": "cable", "cantidad": 1}]), otros)
    assert motivos(e) == [(None, "mezcla piezas de garras distintas (2f140: cable 0,5 mm; dh: contactor); "
                                 "de momento, una garra por pedido")]


def test_herramienta_como_parametro_si_la_action_la_pide():
    crudo = yaml.safe_load(EJEMPLO.read_text(encoding="utf-8"))
    crudo["order"]["herramienta_input"] = "garra"
    crudo["order"]["fijos"] = {"prueba_estado": 2, "cantidad": 99}    # un fijo no pisa lo calculado
    datos = desde_dict(crudo)
    order = a_order(leer_pedido(de_voz([{"tipo": "cable", "cantidad": 1}]), datos), datos)
    p = params(order["nodes"][0]["actions"][0])
    assert p["garra"] == "2f140" and p["cantidad"] == 1


def _muchas_en_una_parada(n: int) -> dict:
    crudo = yaml.safe_load(EJEMPLO.read_text(encoding="utf-8"))
    for i in range(n):
        crudo["ubicaciones"][f"A1-hueco{i}"] = {"parada": "Almacen_1", "orden_ruta": 100 + i,
                                               "brazo": {"ur": {"pose": [0, 0, 0, 0, 0, 0]}}}
        crudo["piezas"][f"pieza{i}"] = {"ubicacion": f"A1-hueco{i}", "cogida": "pinza_caja"}
    return crudo


def test_mas_de_ocho_cogidas_en_una_parada_se_parten_en_dos_nodos():
    datos = desde_dict(_muchas_en_una_parada(10))
    pedido = leer_pedido(de_voz([{"tipo": f"pieza{i}", "cantidad": 1} for i in range(10)]), datos)
    order = a_order(pedido, datos)
    assert [(n["nodeId"], len(n["actions"])) for n in order["nodes"]] == [
        ("Almacen_1", 8), ("Almacen_1", 2), ("Montaje", 1)]
    parse_order({**make_header(HeaderCounter(), "imperial_fleet", "fleet", "order"), **order})


def test_demasiadas_paradas():
    crudo = yaml.safe_load(EJEMPLO.read_text(encoding="utf-8"))
    for i in range(32):
        crudo["ubicaciones"][f"U{i}"] = {"parada": f"P{i}", "orden_ruta": i,
                                         "brazo": {"ur": {"pose": [0, 0, 0, 0, 0, 0]}}}
        crudo["piezas"][f"pieza{i}"] = {"ubicacion": f"U{i}", "cogida": "pinza_caja"}
    datos = desde_dict(crudo)
    with pytest.raises(PedidoRechazado, match=r"demasiadas paradas para una order \(32\); como mucho 31"):
        leer_pedido(de_voz([{"tipo": f"pieza{i}", "cantidad": 1} for i in range(32)]), datos)
