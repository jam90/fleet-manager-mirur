# Módulo almacén (en construcción)

Una persona pide varias piezas para una mesa («tráeme a la mesa 2 tres
contactores y seis tornillos M8») y un robot con brazo las recoge por el
almacén y se las lleva. Este módulo es el que sabe qué es una pieza y dónde
está: convierte el pedido en una order VDA 5050 con una parada por pieza y
la entrega, se la manda al Fleet Manager y sigue cómo va.

**Estado (2026-12-09):** el FM ya hace lo que el módulo necesita (orders de
varios nodos y la espera del «Listo»). Del módulo están hechos, sin red y
con tests, los datos del almacén, la traducción de pedido a order, el
seguimiento por MQTT (cancelar y «Listo» incluidos) y el script
`enviar_pedido.py`, probado contra el FM con la flota simulada. Faltan la
API HTTP y la página.

## Probarlo

Con el FM en marcha (vale `run_fm.py --config config/fleet-sim.yaml` si su
flota tiene `cogerv2` y `entregar`):

```bash
env -u PYTHONPATH .venv/bin/python clientes/almacen/enviar_pedido.py mesa contactor=2 "tornillo M8=3"
```

Enseña las paradas y sigue el pedido: en cola, paso a paso, esperando a que
descarguen y entregado. Enter = «Listo»; `c` + Enter = cancelar; Ctrl-C =
dejar de mirar (el pedido sigue en el FM). Con `--robot mir-2` la order va
a ese robot y no al asignador (para probar en uno concreto). Un pedido que no vale sale con
el motivo de cada línea y no se envía. Los pedidos quedan en
`data/almacen-pedidos.json` (`ALMACEN_PEDIDOS`).

## Código

- `almacen/datos.py`: carga y valida el YAML de datos (piezas, ubicaciones,
  destinos, cogidas y el bloque `order:`, que dice cómo se llaman en el
  `fleet.yaml` del FM las actions de coger y de entregar). Da todos los
  fallos de una vez.
- `almacen/pedido.py`: `leer_pedido` valida un pedido con el formato de la
  voz (motivo por línea) y `a_order` lo convierte en la order: una parada
  por position, en el orden de `orden_ruta`, y la entrega al final.
- `almacen/seguimiento.py`: el estado del pedido a partir de
  `order_response` y del `state` del robot (puro).
- `almacen/registro.py`: los pedidos en un JSON propio.
- `almacen/servicio.py`: `Almacen` (pedir, cancelar, «Listo») sobre un bus
  cualquiera; `almacen/fm_mqtt.py`, el bus MQTT con el FM.
- `almacen/config.py`: `.env` de la raíz (`ALMACEN_DATOS`,
  `ALMACEN_PEDIDOS`, `MQTT_HOST`/`MQTT_PORT`, `FM_FLEET_MANUFACTURER`).
- `enviar_pedido.py`: pedir sin voz y seguir el pedido (abajo).
- `datos-ejemplo.yaml`: la lista de prueba, inventada, con las positions
  `Almacen_1` a `Almacen_4` y la entrega en `Montaje` (de `suberri_mirur`).
- `tests/`: entran en el `pytest` del repo (`pytest.ini`).

Usa el venv del FM (PyYAML; los tests importan `fm.vda5050` para comprobar
que el FM acepta la order).

## Cómo encaja

![Cómo encaja el módulo almacén con el Fleet Manager](docs/encaje.png)

- **La voz** (`clientes/voz/`) entiende la frase y manda el pedido a este
  módulo por HTTP (`POST /pedidos`), no al FM. Lo que tiene que cambiar en
  la pasarela está en [`clientes/voz/AGENTS.md`](../voz/AGENTS.md), apartado
  «Pedidos de varias piezas al almacén».
- **Este módulo** es un proceso aparte y opcional. Habla con el FM solo por
  MQTT, como cualquier otro emisor de orders: publica una `fleet/order` y
  lee `order_response` y el `state` del robot. Quien use el FM sin brazo no
  lo arranca.
- **El FM** no sabe qué es una pieza: recibe una order con varios nodos, la
  da a un robot, lanza los nodos en orden y, en la entrega, espera a que la
  persona pulse «Listo» (o a que pase el plazo).
- **El robot** (MiR + UR): en cada parada, la mission `cogerv2` escribe en
  registros PLC qué coger y cuántas, y el UR lo hace.

## Dónde va cada cosa

- **El código del módulo**, aquí, en `clientes/almacen/` (repo público).
- **Los datos reales del almacén** (piezas, ubicaciones, destinos, poses del
  brazo), en el repo privado de la instalación, carpeta `almacen/`, aparte
  de lo del FM (`fleet.yaml`, `catalog/`), que no los lee. El módulo la
  encuentra con `ALMACEN_DATOS` en `.env`. Aquí solo irán unos de ejemplo,
  inventados.

## Documentos

- [`docs/plan.md`](docs/plan.md): el plan completo. Qué se quiere, las
  decisiones, los contratos (pedido, datos del almacén, order, registros
  PLC), las fases y las dudas abiertas.
- [`docs/encaje.png`](docs/encaje.png): el esquema de arriba. Su fuente es
  [`docs/encaje.html`](docs/encaje.html); si se cambia, se vuelve a sacar la
  imagen.
- Las decisiones del FM sobre esto, en su bitácora
  ([`docs/avance.md`](../../docs/avance.md), decisiones 217–223, punto #46).
