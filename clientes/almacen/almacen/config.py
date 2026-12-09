"""Dónde están los datos y el broker. Lee el `.env` de la raíz del repo, el
mismo que el FM:

- `ALMACEN_DATOS`: el YAML de datos (los reales, en
  `mirur-instalacion/almacen/`). Sin ella, `datos-ejemplo.yaml`.
- `ALMACEN_PEDIDOS`: el JSON de pedidos. Por defecto
  `data/almacen-pedidos.json` (en `.gitignore`, como la cola del FM).
- `MQTT_HOST`, `MQTT_PORT`: los del FM.
- `FM_FLEET_MANUFACTURER`: el `mqtt.fleet_manufacturer` del `fleet.yaml`
  del FM (`imperial_fleet` si no se dice). El módulo no lee `fleet.yaml`.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

MODULO = Path(__file__).resolve().parent.parent        # clientes/almacen
REPO = MODULO.parent.parent


@dataclass(frozen=True)
class Config:
    datos: Path
    pedidos: Path
    mqtt_host: str
    mqtt_port: int
    fleet_manufacturer: str
    datos_de_ejemplo: bool


def cargar() -> Config:
    load_dotenv(REPO / ".env")
    datos = os.environ.get("ALMACEN_DATOS")
    return Config(
        datos=Path(datos) if datos else MODULO / "datos-ejemplo.yaml",
        pedidos=Path(os.environ.get("ALMACEN_PEDIDOS") or REPO / "data" / "almacen-pedidos.json"),
        mqtt_host=os.environ.get("MQTT_HOST", "localhost"),
        mqtt_port=int(os.environ.get("MQTT_PORT", "1883")),
        fleet_manufacturer=os.environ.get("FM_FLEET_MANUFACTURER", "imperial_fleet"),
        datos_de_ejemplo=not datos,
    )
