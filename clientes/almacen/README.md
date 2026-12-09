# Módulo almacén (en construcción)

Una persona pide varias piezas para una mesa («tráeme a la mesa 2 tres
contactores y seis tornillos M8») y un robot con brazo las recoge por el
almacén y se las lleva. Este módulo es el que sabe qué es una pieza y dónde
está: convierte el pedido en una order VDA 5050 con una parada por pieza y
la entrega, se la manda al Fleet Manager y sigue cómo va.

**Estado (2026-12-09):** el FM ya hace lo que el módulo necesita (orders de
varios nodos y la espera del «Listo»). El módulo en sí está sin empezar:
de momento aquí solo está el diseño.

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
