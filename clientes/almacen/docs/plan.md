# Plan: recogida de pedidos con AMR + brazo (módulo almacén)

Estado (2026-12-09): **plan revisado; hechas en el FM las fases 2a y 2b**
(orders de varios nodos y action con confirmación); del módulo (fase 3),
datos, traducción, seguimiento por MQTT y script (decisiones 227–228 del
FM); faltan la API HTTP y la página.
Esquema de cómo encaja cada pieza: [`encaje.png`](encaje.png) (y su
`encaje.html`).

Este plan abarca cuatro sitios: el Fleet Manager (este repo), un
módulo nuevo, la web del MiR y el programa del UR. Las decisiones que tocan al
FM se anotan además en su bitácora ([`docs/avance.md`](../../../docs/avance.md),
decisiones 217–223, punto #46).

## 1. Qué se quiere

Una persona dice: «tráeme a la mesa 2 tres contactores, dos cables de 0,5 mm y
seis tornillos M8». Un AMR con brazo recorre el almacén, coge cada cosa, la
deja en la mesa que lleva encima y la lleva a la mesa 2. La persona descarga
y pulsa «Listo».

## 2. Decisiones tomadas (2026-12-04)

| | Decisión | Motivo |
|---|---|---|
| A1 | El **módulo almacén es un proceso aparte**, cliente del FM por MQTT. | Quien usa el FM sin brazo no lo arranca. El FM no sabe qué es una pieza. La API REST del FM solo admite orders de un nodo. |
| A2 | Los **datos del almacén** (piezas, ubicaciones, destinos) viven en un conjunto propio, aparte de los del FM: la carpeta `almacen/` del repo privado de la instalación (`mirur-instalacion`), que el FM no lee. Cambiado el 2026-12-09 (decisión 224 del FM); antes decía «fuera de `mirur-instalacion`». | No son del sistema MiR-UR: valen igual para el OMRON digital. Son de la instalación y no van en el repo público, como `fleet.yaml` (decisión 135); un repo privado más no compensa. |
| A3 | En el MiR, **una mission genérica** `coger` con parámetros. En el UR, **un programa** con un subprograma por tipo de cogida. | Una mission por pieza no escala; una mission por pedido no recorre listas de largo variable. |
| A4 | Los **registros PLC los escribe la mission** al llegar a la parada, y START el último. El FM no escribe registros. | Los datos van atados al paso y no hay carrera entre el FM y la llegada del robot. |
| A5 | El pedido llega al FM como **una order VDA 5050 con un nodo por parada**. El FM los ejecuta en orden en el mismo robot. | Da la reserva del robot, es estándar y sirve a cualquiera. |
| A6 | Atraque con marcador VL, **sin corrección de pose** por ahora. | Simplifica la primera versión. |
| A7 | Las piezas se dejan **sueltas en la mesa del robot** y en destino **descarga la persona**. | Sin visión el brazo no puede volver a cogerlas. |
| A8 | Las paradas se ordenan por un campo **`orden_ruta`** de cada ubicación. | No depende de mapas ni de marcas. |
| A9 | La **voz** entrega un JSON con el destino y una lista de objeto + cantidad. | Es lo que produce el diccionario del compañero de voz. |
| A10 | **Una sola garra en la v1.** El módulo rechaza, con motivo, un pedido que mezcle garras. | Primero ver que todo funciona; la multigarra es la fase siguiente a la v1. |
| A11 | **N unidades, misma pose.** La ubicación da una pose y el UR repite la cogida N veces. | Las piezas llegan siempre al mismo sitio (dispensador o rampa); no hace falta contar huecos. |
| A12 | **Entrega con confirmación.** El robot no se va de la mesa hasta que la persona pulsa «Listo»; pasado un tiempo sin respuesta se da por hecho. El botón sale, por ahora, en la página del módulo almacén. | Que el robot no se lleve las piezas antes de descargar. La interfaz definitiva está por decidir. |
| A13 | La confirmación es **una capacidad genérica del FM** (action que espera a una persona), no del almacén. | Cualquier interfaz puede dar el OK, y el plazo lo lleva el FM: si el módulo se cae, el robot no queda retenido. |
| A14 | **Reparto:** mission del MiR, programa del UR, FM y módulo almacén, el usuario con Claude. La voz, el compañero. | |

## 3. Contratos

Los nombres de campos y los números de registro son **propuesta**; se cierran
en la fase 0.

### 3.1. Pedido (voz → módulo almacén)

Formato que manda el compañero de voz (recibido el 2026-12-04; el módulo se
adapta a él, no al revés):

```json
{ "actionType": "pedido",
  "orderId": "mm-a1b2c3d4",
  "params": {
    "objetos": {
      "objeto_1": { "tipo": "diferencial", "cantidad": 2 },
      "objeto_2": { "tipo": "tornillo",    "cantidad": 3 } },
    "lugar": "mesa" } }
```

Cómo lo lee el módulo:

- `orderId` es el **id del pedido** y la clave de idempotencia: el mismo
  `orderId` dos veces no crea dos pedidos. La `fleet/order` lleva ese mismo
  id, para seguirlo de punta a punta.
- `params.lugar` es el **destino** y `params.objetos` las **líneas**; la
  clave (`objeto_1`…) sirve para decir qué línea no vale. El orden de las
  líneas da igual: las paradas se ordenan por `orden_ruta` (A8). Dos líneas
  del mismo `tipo` se suman.
- `tipo` y `lugar` se buscan por nombre o sinónimo en el catálogo del
  almacén (`GET /catalogo`).
- `actionType` es la **intención** de la voz, no una action del FM. Lo
  fijamos nosotros: **`pedido`** (la voz mandaba `coger`, que se confunde
  con la action `coger` del FM). Otro valor se rechaza con motivo.
- `objetos` se admite como diccionario (`objeto_N`) o como lista.

Pendiente con el compañero:

1. **Canal.** Hoy la pasarela manda sus órdenes a la API REST del FM
   (`POST /api/fleet/order`), que las convierte en una order VDA 5050 de un
   nodo; un pedido con piezas iría como un `coger` con un parámetro
   `objetos` que la mission ignora. Los pedidos tienen que ir al módulo:
   `POST /pedidos` (`ALMACEN_URL` en la pasarela). Lo pedido a la pasarela
   está en [`clientes/voz/AGENTS.md`](../../voz/AGENTS.md), «Pedidos de varias
   piezas al almacén» (2026-12-04).
2. **`lugar: "mesa"`** tiene que ser un destino del catálogo; si hay más de
   una mesa, la voz tiene que distinguirlas («mesa 2»).
3. **`tipo`** con el nombre del catálogo o un sinónimo (p.ej. «tornillo» →
   «tornillo M8» si solo hay uno).
4. Qué otros `actionType` piensa mandar la voz.

- Canal: **HTTP** (`POST /pedidos` en el módulo). La respuesta es inmediata y
  la voz puede decirle a la persona qué no ha entendido el almacén. A
  confirmar con el compañero; la alternativa es un topic MQTT propio.
- Respuesta: `pedidoId` si se acepta, o el motivo **por línea** si no (objeto
  o destino desconocido, cantidad no válida, garras mezcladas).
- `GET /pedidos/<id>`: estado (en cola, en marcha con la parada actual,
  esperando descarga, entregado, fallado y por qué).
- `POST /pedidos/<id>/cancelar` y `POST /pedidos/<id>/listo` (el OK de
  descarga).
- `GET /catalogo`: nombres y sinónimos de piezas y destinos, para que el
  diccionario de voz salga de aquí y no haya dos listas que mantener.

### 3.2. Datos del almacén

Un YAML en `mirur-instalacion/almacen/`, señalado desde `.env` con
`ALMACEN_DATOS` (A2). Con el módulo irán unos datos de ejemplo, inventados,
para los tests y para probar con el FM simulado:

```yaml
piezas:
  contactor:
    sinonimos: [contactores]
    ubicacion: E1-B3
    cogida: pinza_caja         # tipo de cogida → subprograma del brazo
    herramienta: dh            # nombre de `tools:` del FM
    max_por_pedido: 6

ubicaciones:
  E1-B3:
    parada: H2D1-VL            # nombre lógico; cada driver lo resuelve (position MiR, goal OMRON)
    orden_ruta: 30
    brazo:
      ur: { pose: [0.412, -0.180, 0.655, 0.0, 3.14, 0.0] }   # m y rad, base del brazo

destinos:
  mesa 2: { parada: MESA_2-VL, sinonimos: [mesa dos] }

cogidas:
  pinza_caja: { ur: { subprograma: 1 } }
```

Pieza (qué es y cómo se coge) y ubicación (dónde está) van separadas: mover
una pieza de balda no toca la pieza.

### 3.3. Order (módulo almacén → FM)

Una `fleet/order` normal, con un nodo por parada, uno final y los edges que
los unen:

```json
{ "orderId": "ped-000123", "orderUpdateId": 0,
  "nodes": [
    { "nodeId": "E1-B3", "sequenceId": 0, "released": true, "actions": [
      { "actionType": "coger", "actionId": "ped-000123-1", "blockingType": "HARD",
        "actionParameters": [
          { "key": "target_pos", "value": "H2D1-VL" },
          { "key": "garra", "value": "dh" },
          { "key": "subprograma", "value": 1 }, { "key": "cantidad", "value": 3 },
          { "key": "x", "value": 0.412 }, "…" ] } ] },
    { "nodeId": "mesa 2", "sequenceId": 2, "released": true, "actions": [
      { "actionType": "entregar", "actionId": "ped-000123-2", "blockingType": "HARD",
        "actionParameters": [ { "key": "target_pos", "value": "MESA_2-VL" } ] } ] }
  ],
  "edges": [
    { "edgeId": "e1", "sequenceId": 1, "released": true,
      "startNodeId": "E1-B3", "endNodeId": "mesa 2", "actions": [] } ] }
```

- **Edges:** el FM ya exige `n - 1` edges para `n` nodos
  (`fm/vda5050/order.py`), como pide la norma. No los usa para navegar: el
  robot va de una parada a otra con su propia mission.
- **Garra:** el mismo valor en todos los nodos (A10).
- `coger` y `entregar` son dos actions más del catálogo de `fleet.yaml`.

### 3.4. Registros PLC del MiR (mission ↔ UR)

| Registro | Nombre | Lo escribe | Contenido |
|---|---|---|---|
| 1 | `M2D_Comando` | mission | subprograma |
| 22 | `M2D_Unidades_pedidas` | mission | cantidad |
| 130–135 | | mission | pose de inicio: x, y, z, rx, ry, rz |
| 11 | `M2D_Start` | mission | **START** (1 = hay trabajo; se escribe el último) |
| 6 | `D2M_estado` | UR | **ESTADO**: 0 libre, 1 trabajando, 2 hecho, 3 error |
| 23 | `D2M_Unidades_cogidas` | UR | unidades cogidas |

Números fijados por el usuario el 2026-12-09: son los registros que el
sistema MiR-UR ya reservaba para eso (`M2D_` los escribe el MiR, `D2M_` el
brazo). Otros registros en uso en el grupo `mirur-tknika`, que no se tocan:
4 (herramienta pedida), 5 (herramienta montada) y 20 (fase de la mission
`coger` del compañero). **Cada registro tiene un solo escritor**: la mission
no toca ESTADO y el UR no toca START.

Secuencia dentro de la mission `coger`:

1. START = 0. Esperar ESTADO = 0, con tiempo máximo. Si no llega, error: el
   programa del UR no está en marcha.
2. Mover a `target_pos`.
3. Escribir subprograma, cantidad y pose. Escribir START = 1.
4. Esperar ESTADO = 2, con tiempo máximo. Si ESTADO = 3 o se agota, error de
   mission (el FM la ve `Aborted` y la order falla).
5. START = 0.

El programa del UR es un bucle:

1. Con START = 0, pone ESTADO = 0 y espera START = 1.
2. Pone ESTADO = 1 y lee subprograma, cantidad y pose.
3. Llama al subprograma `cantidad` veces, siempre desde la misma pose (A11),
   dejando cada pieza en la mesa. Termina en la **postura de viaje**.
4. Escribe las unidades y ESTADO = 2 (o 3 si falló).
5. Espera START = 0 y vuelve al paso 1.

El paso 1 de la mission hace que el arranque se cure solo: si una mission
anterior se canceló a medias y dejó START = 1, la siguiente lo baja y espera
a que el UR vuelva a libre.

**Límite conocido:** cancelar la order quita la mission del MiR pero **no
para el brazo**; el UR termina la cogida en curso.

**Error del brazo o tiempo agotado** (probado el 2026-12-09 con `cogerv2` y
el brazo simulado): el *Throw error* deja la mission `Aborted` con su
mensaje, la order `FAILED` y **el MiR en Error**, sin recibir más trabajo
hasta que alguien lo rearma (`clearErrors`: «Reset y reanudar» en la web
del FM, o por MQTT). Se deja así a propósito (decisión 222 del FM): el
brazo puede no estar en postura de viaje. Cancelar, en cambio, deja el
MiR `Ready`. Los registros 101–200 del MiR guardan decimales y negativos.

### 3.5. Action con confirmación (FM, genérica)

Una action del catálogo puede declarar que, al terminar, espera a una persona:

```yaml
actions:
  entregar:
    mission: "Ir a mesa"
    position_inputs: [target_pos]
    confirm: { timeout_s: 180 }      # tras llegar, espera un OK o este tiempo
```

- Al terminar la mission, la action sigue `RUNNING` y el robot ocupado. El
  `state` lo dice en `information[]` (esperando confirmación y hasta cuándo).
- Se cierra con una instantAction propia, `confirmAction`, o al vencer
  `timeout_s`. Ya hay instantActions propias (`startMaintenance`,
  `requeueOrder`).
- El plazo lo lleva el FM y se guarda en el SQLite de la cola, así que
  sobrevive a un reinicio del FM y no depende del módulo.

Descartado: que la mission espere un registro PLC. Nadie fuera del robot
escribe registros (A4).

## 4. Fases

El camino físico (mission + UR) se prueba primero y con el FM de hoy, porque
es donde están las incógnitas. El FM y el módulo se hacen después sin robot.
Salvo la fase 4, todas las lleva el usuario con Claude (A14).

### Fase 0 — Comprobaciones previas

Con robot, pidiendo permiso antes de mover nada:

- Que los registros 101–200 del MiR guardan decimales y que *Set PLC
  register* acepta una variable de mission con decimales. Si no: pose en
  enteros (décimas de mm y milirradianes).
- Que una mission admite los parámetros que hacen falta (posición, garra,
  subprograma, cantidad y seis de pose). El FM ya los pasa: `number_inputs`
  conserva los decimales y no limita cuántos son.
- Que el UR lee y escribe esos registros con el URCap `MiRintegration 1.0.6`,
  también los decimales, y cuánto tarda cada lectura (el daemon tiene 1 s de
  tiempo máximo).

Sin robot: cerrar con el compañero de voz el JSON del pedido y el canal (§3.1).

**Sale de aquí:** la tabla de §3.4 y el JSON de §3.1 definitivos.

### Fase 1 — Una parada, de punta a punta (sin tocar el FM)

- Mission **`cogerv2`** en la web del MiR (grupo `mirur-tknika`), capturada
  al catálogo, y action `cogerv2` en `fleet.yaml` con sus `position_inputs`
  y `number_inputs`. No se toca la `coger` que ya existe: la usa un
  compañero para sus pruebas (2026-12-04). Mientras no esté el programa del
  brazo, la espera de ESTADO = 2 se simula con un *Wait*.
- Programa del UR con el bucle de §3.4 y un primer subprograma de cogida,
  que acaba en la postura de viaje.
- Una ubicación real con su pose enseñada.

**Prueba:** desde «Nueva tarea» de la web del FM, una order `coger` con una
parada. El robot va, el UR coge N piezas y las deja en su mesa. Además:

- El error (UR en ESTADO = 3) y los dos tiempos máximos.
- El programa del UR parado: la mission falla en su paso 1.
- **En qué estado queda el MiR tras el error de mission** (si hay que
  rearmarlo a mano) y si el FM acepta la siguiente order sin intervención.
- Cancelar a mitad de cogida y lanzar otra: arranca limpia.

### Fase 2 — FM: orders con varios nodos y action con confirmación

En el FM (`fm/`), sin nada de almacén. Hoy todo depende de «hay una
mission viva», así que entre dos nodos el robot quedaría libre. Va en dos
partes, cada una con sus tests.

**2a — Varios nodos** — hecha el 2026-12-09 y probada ese día con mir-1
(tres `cogerv2` y `ir_a_espera`; y un paso que falla corta la order).
Bitácora del FM, decisión 218.

- `fm/orders.py`: `pick_action` y `OrderTracker` pasan de una action a una
  secuencia, una mission cada vez.
- **Order viva = robot ocupado**, también entre nodo y nodo, para todo lo
  que hoy mira si hay mission: asignador y cola (`fm/robot.py`, `busy`),
  carga (`fm/charge.py`), vuelta a la espera (`fm/idle.py`, que salta a los
  30 s), mantenimiento y reserva de herramienta del soporte.
- Al aceptar se traducen **todos** los nodos en el robot candidato
  (`_check_feasible`, `_try_assign` y `_readopt` en `fm/fleet.py`). Si alguno
  no se puede, se rechaza entera antes de empezar.
- La herramienta se elige una vez para toda la order.
- `state.actionStates` con una entrada por action (`WAITING` las que
  faltan). Si un nodo falla, la order falla ahí y el resto no se ejecuta.
  `cancelOrder` cancela el nodo en curso y descarta el resto.
- Reinicio: guardar en SQLite (`fm/tasks.py`) por qué action va y cuáles
  terminó, y poner el `actionId` en la etiqueta de la mission
  (`Task.tag`, que hoy solo identifica la order) para reconocerla.
- `find_job` / `adopt_job` en el driver sim, que hoy no los tiene, para
  probar el reinicio sin robot.
- Batería: sin cambios. `battery_min` se mira al asignar y la carga espera
  al final de la order, como hoy.

**2b — Action con confirmación** (§3.5) — hecha el 2026-12-09 con tests y
el FM simulado (decisión 223 del FM). Falta probarla con mir-1.

- `confirm` en la action del catálogo, la espera tras la mission, la
  instantAction `confirmAction`, el plazo y su persistencia.
- Botón «Listo» también en Operación de la web del FM (es barato y deja
  probarlo sin el módulo).

Documentación en el mismo cambio: README, `docs/api-rest.md`, Guía y brief
(`CLAUDE.md` §5.4 y §5.5). La API REST sigue admitiendo un nodo; ampliarla
queda fuera de la v1.

**Prueba:** tests sin red y flota simulada (`config/fleet-sim.yaml`):
order de tres nodos, fallo en el segundo, cancelar, reinicio a mitad, y
confirmación por OK y por plazo. Después, con mir-2, una order de dos
`coger` y un `entregar` enviada a mano.

### Fase 3 — Módulo almacén v1

**Alcance para empezar (2026-12-09, decisión 225 del FM):** sin datos
reales, con una lista de prueba de piezas inventadas en positions que
existen (`Almacen_1` a `Almacen_4`, en `suberri_mirur`, decisión 226); el brazo, simulado con
`prueba_estado`; la voz se conecta después, cuando esté la API (avisa el
usuario al compañero). El «Listo» y una interfaz unificada de las tres
partes (voz, almacén y FM) se piensan al final; por ahora, la página del
almacén y la web del FM.

Esta carpeta, `clientes/almacen/` (junto a `clientes/voz/`),
con su README. No importa nada de `fm/` salvo `fm/vda5050/header.py`, como
hacen los scripts.

- Cargar y validar los datos (§3.2): pieza sin ubicación, ubicación sin
  parada, nombres o sinónimos repetidos → error claro al arrancar.
- Traducir un pedido: validar líneas, rechazar garras mezcladas (A10),
  juntar las de la misma parada si procede, ordenar por `orden_ruta`, añadir
  `entregar` y los edges, y publicar la order.
- Seguir el pedido con `order_response` y el `state` del robot asignado, y
  dar su estado por `GET /pedidos/<id>`.
- Cancelar: `cancelOrder` al FM.
- **Pedir sin voz.** Un pedido se tiene que poder hacer sin el módulo de
  voz: un script (`enviar_pedido.py mesa_2 contactor=3 …`) y una página
  propia del módulo con un formulario (destino, piezas del catálogo y
  cantidades) y la lista de pedidos con su estado. La voz es un cliente más
  de `POST /pedidos`, no el único.
- **«Listo».** En esa página, cuando el robot llega a la mesa, el pedido
  enseña el botón y el tiempo que queda. Pulsarlo manda `confirmAction`.
- Los pedidos se guardan en un fichero propio del módulo, para no perderlos
  si se reinicia.
- Si la order falla a mitad: el pedido queda «fallado en la parada X». La v1
  **no reemite** el resto; lo decide la persona.

**Hecho (2026-12-09, decisión 227 del FM):** datos (`almacen/datos.py`,
con el bloque `order:` que nombra las actions del FM) y traducción
(`almacen/pedido.py`), con tests. Y seguimiento por MQTT (`order_response` y `state`), cancelar,
«Listo», pedidos guardados en JSON y `enviar_pedido.py` (decisión 228),
probados contra el FM con la flota simulada. Falta: API HTTP y página.

**Prueba:** tests sin red; después contra el FM con la flota simulada y con el
OMRON digital. No necesita robot real.

### Fase 4 — Voz

Trabajo del compañero, con este apoyo:

- La pasarela de voz envía el JSON a `POST /pedidos` y dice a la persona el
  resultado (aceptado, o qué línea no vale).
- Su diccionario se genera desde `GET /catalogo`.

**Prueba:** frase hablada → pedido en el módulo → order en el FM simulado.

### Fase 5 — Prueba completa con robot

Un pedido real de dos o tres líneas, por voz, con un MiR + UR, hasta la mesa
y con el «Listo». Se anotan tiempos por parada y fallos de cogida. Con
permiso antes de lanzar. **Aquí termina la v1.**

### Fase 6 — Multigarra

Un pedido con piezas de garras distintas, con el cambio entre paradas.

- FM: la herramienta pasa de decidirse por order a decidirse por nodo
  (asignador, existencias del soporte de cambio, reserva).
- Módulo: deja de rechazar la mezcla y agrupa las paradas por garra para
  cambiar las menos veces posibles.

### Más adelante (sin orden decidido)

- **Unidades cogidas en `state`**: el driver lee el registro 23 al acabar
  cada nodo y lo publica en `information[]`; el módulo sabe si faltó algo.
- **Reemitir lo que falta** cuando un pedido falla a mitad.
- **Existencias**: descontar lo cogido y rechazar lo que no hay.
- **Capacidad de la mesa**: partir un pedido grande en varios viajes.
- **Orden por distancia real** en vez de `orden_ruta`.
- **Pantalla para editar los datos del almacén** (hoy, el YAML a mano).
- **Corrección de pose** con cámara (`posicionador/`) si el atraque no basta.
- **Orders de varios nodos por la API REST** del FM.

### Por pensar — Integración visual del FM y el módulo almacén

Sin fase asignada; hay que decidirlo antes de dar la fase 3 por cerrada.

Quien está delante de la web del FM ve «Nueva tarea», que lanza una action
suelta. Nada le dice que un pedido compuesto se hace desde el almacén, ni
dónde está.

Cómo está hoy la web del FM (comprobado el 2026-12-04):

- El menú lateral está escrito a mano en la página; no admite enlaces de
  fuera.
- «Nueva tarea» enseña todas las actions del catálogo; no hay forma de
  ocultar una.
- La «Cola de tareas» solo enseña lo que espera o está en duda, no lo que
  está en marcha.

Preguntas a resolver:

- **Cómo se llega del FM al almacén.** Opciones: un enlace en el menú del FM
  que solo aparece si el módulo está en marcha; una pestaña del FM que
  enseña la página del módulo; o dos webs separadas y una nota en la Guía.
- **Cómo sabe el FM que el módulo existe**, sin conocerlo: por ejemplo, que
  el módulo se anuncie en un topic retenido (como `connection`) con su
  nombre y su dirección web.
- **Qué se ve en el FM de un pedido en marcha**: por qué parada va y que
  viene del almacén.
- **Qué pasa con `coger` y `entregar` en «Nueva tarea».** Saldrían en el
  formulario con todos sus parámetros. Decidir si se ocultan, se marcan como
  «de uso interno» o se dejan para pruebas.
- **Dónde se da el «Listo».** Con la fase 2b puede darse desde la web del FM
  y desde el módulo; decidir cuál es la que usa la persona en la mesa.
- **Aspecto.** La página del módulo tiene referencia visual propia (abajo),
  distinta de la web del FM. Falta decidir si los términos sí son comunes
  (tarea, robot, cola) y si el FM adopta algo de ese aspecto o se quedan
  como dos productos que se enlazan.

### Aspecto de la página del módulo (referencia del usuario, 2026-12-04)

Referencia: `C:\Users\User\Pictures\Screenshots\referencia_interfaz_almacen.jpg`
(imagen de banco con marca de agua: sirve de guía, no se copia al repo).
Lo que se toma de ella:

- **Fondo** verde azulado oscuro, en degradado (de petróleo a casi negro).
- **Paneles** translúcidos más claros que el fondo, con esquinas muy
  redondeadas y una cabecera más clara con icono y título en mayúsculas.
- **Un solo color de acción**, cian vivo, para el botón principal (aquí:
  «Pedir» y «Listo»). Lo demás, en blanco y grises azulados.
- **Texto** blanco, sin serifa, de trazo limpio; etiquetas en mayúsculas.
- **Campos** de formulario como bandas planas dentro del panel, sin borde.
- **Listas** en filas anchas con icono a la izquierda (menú, pedidos).
- **Botones redondos** para acciones de un toque.

Reparto que sugiere la referencia: menú a la izquierda, formulario del
pedido en el centro y lista de pedidos con su estado a la derecha. Hay que
cuidar el contraste: el texto pequeño de la referencia se lee mal sobre los
paneles translúcidos.

## 5. Dependencias

```
Fase 0 ──► Fase 1 (mission + UR) ─────────────────┐
       └─► Fase 2a ─► 2b (FM) ──► Fase 3 (módulo) ──► Fase 5 (prueba completa) ──► Fase 6 (multigarra)
                                      └─► Fase 4 (voz) ──┘
```

Las fases 1 y 2 no dependen una de otra y pueden ir a la vez. La 3 y la 4
solo necesitan robot real al final.

## 6. Dudas abiertas

1. **JSON de voz:** formato recibido (§3.1); faltan el canal y los puntos
   pendientes de §3.1. Fase 0.
2. **Decimales en los registros del MiR.** Fase 0.
3. **Los dos MiR + UR con la misma pose**: si los brazos no están montados
   igual, hará falta un ajuste por robot en los datos del almacén.
4. **Plazo de la entrega** (`timeout_s`): cuánto espera el robot en la mesa
   antes de dar la descarga por hecha. Propuesta: 180 s.
5. **Integración visual del FM y el módulo almacén** (apartado «Por pensar»
   de §4).
