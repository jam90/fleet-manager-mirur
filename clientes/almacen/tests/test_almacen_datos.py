"""Carga y validación de los datos del almacén (plan §3.2)."""
import copy
from pathlib import Path

import pytest
import yaml

from almacen.datos import DatosInvalidos, cargar, desde_dict, normaliza

EJEMPLO = Path(__file__).resolve().parent.parent / "datos-ejemplo.yaml"


def crudo() -> dict:
    return yaml.safe_load(EJEMPLO.read_text(encoding="utf-8"))


def test_el_ejemplo_carga():
    d = cargar(EJEMPLO)
    assert d.order.coger == "cogerv2" and d.order.entregar == "entregar"
    assert d.order.fijos == {"prueba_estado": 2}
    assert {u.parada for u in d.ubicaciones.values()} == {"Almacen_1", "Almacen_2", "Almacen_3", "Almacen_4"}
    assert d.ubicaciones["A1-balda1"].pose == (0.4, -0.15, 0.3, 0.0, 3.1416, 0.0)
    assert d.cogidas["pinza_suelta"].subprograma == 2


def test_busca_por_nombre_y_sinonimo_sin_mayusculas_ni_tildes():
    d = cargar(EJEMPLO)
    assert d.buscar_pieza("Tornillos  m8").nombre == "tornillo M8"
    assert d.buscar_pieza("CONTACTORES").nombre == "contactor"
    assert d.buscar_destino("mesa de montaje").nombre == "mesa montaje"
    assert d.buscar_pieza("tuerca") is None
    assert normaliza("Cajón  Único") == "cajon unico"


def test_catalogo_para_la_voz():
    cat = cargar(EJEMPLO).catalogo()
    contactor = next(p for p in cat["piezas"] if p["nombre"] == "contactor")
    assert contactor == {"nombre": "contactor", "sinonimos": ["contactores"], "max_por_pedido": 6}
    assert cat["destinos"] == [{"nombre": "mesa montaje", "sinonimos": ["mesa", "montaje", "mesa de montaje"]}]


def test_da_todos_los_fallos_de_una_vez():
    d = crudo()
    d["piezas"]["contactor"]["ubicacion"] = "no-existe"
    d["piezas"]["diferencial"]["cogida"] = "a_mano"
    del d["ubicaciones"]["A2-balda1"]["parada"]
    d["ubicaciones"]["A3-cajon1"]["brazo"]["ur"]["pose"] = [0.1, 0.2]
    d["cogidas"]["pinza_caja"] = {"otro_brazo": {"subprograma": 1}}
    with pytest.raises(DatosInvalidos) as e:
        desde_dict(d)
    texto = "\n".join(e.value.errores)
    assert "pieza 'contactor': la ubicación 'no-existe' no existe" in texto
    assert "pieza 'diferencial': la cogida 'a_mano' no existe" in texto
    assert "ubicación 'A2-balda1': sin 'parada'" in texto
    assert "ubicación 'A3-cajon1': 'brazo.ur.pose' debe tener 6 números" in texto
    assert "cogida 'pinza_caja': falta 'ur.subprograma'" in texto


def test_sinonimo_que_senala_a_dos_piezas():
    d = crudo()
    d["piezas"]["borne"]["sinonimos"].append("Cable")      # ya es sinónimo de «cable 0,5 mm»
    with pytest.raises(DatosInvalidos, match="'Cable' señala a dos piezas"):
        desde_dict(d)


def test_un_mismo_nombre_puede_ser_pieza_y_destino():
    d = crudo()
    d["destinos"]["mesa montaje"]["sinonimos"].append("borne")
    desde_dict(d)


@pytest.mark.parametrize("cambio, motivo", [
    (lambda d: d.pop("order"), "falta la sección 'order'"),
    (lambda d: d["order"].pop("coger"), "order: faltan coger"),
    (lambda d: d.pop("piezas"), "falta la sección 'piezas'"),
    (lambda d: d["ubicaciones"]["A1-balda1"].update(orden_ruta="primero"), "'orden_ruta' debe ser un número"),
    (lambda d: d["piezas"]["contactor"].update(max_por_pedido=0), "'max_por_pedido' debe ser un entero ≥ 1"),
    (lambda d: d["destinos"]["mesa montaje"].pop("parada"), "destino 'mesa montaje': sin 'parada'"),
])
def test_fallos_sueltos(cambio, motivo):
    d = copy.deepcopy(crudo())
    cambio(d)
    with pytest.raises(DatosInvalidos, match=motivo):
        desde_dict(d)


def test_fichero_vacio_o_que_no_existe(tmp_path):
    vacio = tmp_path / "vacio.yaml"
    vacio.write_text("")
    with pytest.raises(DatosInvalidos, match="no tiene secciones"):
        cargar(vacio)
    with pytest.raises(DatosInvalidos, match="no se puede leer"):
        cargar(tmp_path / "no-existe.yaml")
