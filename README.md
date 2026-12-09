# Fleet Manager — VDA 5050 v3.0.0

Servicio Python autónomo que gestiona una flota de robots móviles hablando
**MQTT (VDA 5050 v3.0.0)** con el resto del sistema y, con cada robot, el
protocolo de su marca a través de un **driver enchufable** (`fm/adapters/`):
hoy MiR250 por REST y un robot simulado sin hardware; añadir otra marca es una
carpeta más. Sin ROS 2, sin MiR Fleet, sin Open-RMF. Pensado también como
material didáctico: el código está comentado explicando el *por qué*.

Todo lo de abajo está probado con dos MiR250 reales.
Detalle y decisiones en [`docs/avance.md`](docs/avance.md); brief de arranque
en [`CLAUDE.md`](CLAUDE.md).

## Qué hace

1. Publica `state` (1 Hz) y `connection` (retained + Last Will) por robot,
   cada uno bajo el `manufacturer` de su marca.
2. Acepta `order` dirigida a un robot (`<serial>/order`) o a la flota
   (`fleet/order`, extensión propia). En el segundo caso elige robot: no ocupado
   y con batería ≥ `battery_min`; entre varios, el de más batería. Si están
   todos ocupados, la order espera en la **cola del FM** y va al primero que
   quede libre, por orden de llegada.
3. Traduce cada `actionType` (con sus `actionParameters`) a un trabajo del
   robot a través de su driver — en MiR, una **mission ya creada en la web**
   con sus inputs — y sigue su progreso en `state.actionStates[]`.
4. Manda a cargar cuando la batería baja de `battery_floor` (sin abortar lo
   que esté en curso) y lo refleja en `powerSupply.charging`.
5. Atiende `instantActions`: `startPause`, `stopPause`, `cancelOrder`,
   `stateRequest`, y las propias `startMaintenance` / `stopMaintenance`
   (modo mantenimiento, ver abajo).
6. Tolera robots apagados (`ROBOT_UNREACHABLE`, backoff, sin perder cadencia)
   y missions lanzadas desde fuera del FM (el robot cuenta como ocupado).
7. Interfaz web en `http://<pc>:8050/`: batería y misión de cada robot en
   vivo, pausa / reanudar / cancelar, y envío de `fleet/order` con parámetros.
   Arriba, la sección **Robot** (`#robot/<serial>`): todo lo que se sabe de un
   robot (estado, velocidad, aviso si una mission espera al operario,
   identidad, odómetro, errores, la misión en curso paso a paso, la cola, las
   últimas misiones y el `state` VDA tal cual).

## Instalación

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env         # rellenar MIR_AUTH (o AUTH_HEADER) con el token Basic del MiR
```

Token: `base64("distributor:" + sha256_hex(password))`, o copiarlo de la web
del MiR (Help → API → Authorize). Broker de desarrollo: Mosquitto en
`localhost:1883` sin auth.

## Configuración (`config/fleet.yaml`)

`fleet.yaml` y `catalog/` son **los datos de una instalación** (sus robots,
sus positions, sus missions) y no van en este repo: para empezar, copia
`config/fleet.example.yaml` como `config/fleet.yaml` (fuera de git) y usa
el `catalog/` vacío del repo. Para guardarlos con historial, ponlos en un
repo aparte y di en `.env` dónde están (`FM_CONFIG`, `FM_CATALOG`, rutas
relativas a la raíz del FM); `--config` y `--catalog` de `run_fm.py`
mandan sobre `.env`. Lo que el FM escribe mientras funciona (la cola de
`fleet/order`) va aparte, en `data/` (`FM_DATA` o `--data`; ver
`data/README.md`). Ejemplo:

```yaml
mqtt: { fleet_manufacturer: imperial_fleet }   # segmento <manufacturer> de fleet/*
auto_charge: { battery_floor: 20 }  # genérico: umbrales; el job de carga lo pone el driver
site: imperialfleet-session000-01-0000-001   # opcional: solo trabajan los robots de este site
queue: { max_size: 50, max_wait_s: 600, keep_days: 30 }   # opcional: cola de fleet/order (Contrato MQTT)
drivers:                            # defaults por marca (cualquier robot los puede pisar)
  mir:
    mission_group: "mirur-tknika"   # solo se indexan las missions de este grupo
    charge_mission: imperialfleet-mission000-01-0001-002   # Carga en estación MIRUR
actions:                            # catálogo: cada actionType se define UNA vez
  coger: { mission: imperialfleet-mission000-01-0001-001 }   # GUID del catálogo
  dejar: { mission: "dejar" }                                # o nombre exacto
  abrir_puerta:
    mission: imperialfleet-mission000-01-0001-006   # Simular Apertura Puerta H2DX MIRUR
    position_inputs: [target_pos]   # la order trae {"key": "target_pos", "value": "H2D2"}
    expected_s: 90                  # opcional: más de 90 s en ejecución → aviso
  entregar:
    mission: imperialfleet-mission000-01-0001-003
    confirm: { timeout_s: 180 }     # opcional: al terminar, espera «Listo» (o 180 s)
robots:
  mir-1:
    driver: mir                     # por defecto "mir"
    host: 192.168.15.5              # ↓ a partir de aquí lo interpreta el driver
    battery_min: 25                 # > battery_floor (histéresis)
    actions: [coger, dejar, abrir_puerta]   # habilitadas en este robot
  mir-2:
    host: 192.168.15.15
    battery_min: 25
    actions: [coger, dejar]
```

El core solo lee `driver`, `manufacturer` (opcional; por defecto el del
driver), `battery_min` y la lista `actions` de cada robot (qué actionTypes
puede hacer), que tienen que estar en el catálogo `actions:`, y de cada
action del catálogo, `expected_s` y `confirm` (ver más abajo). Cada robot
recibe la definición del catálogo de las actions que tiene habilitadas; esa
definición, y el resto del bloque del robot, van crudos al driver, que los
valida al arrancar (`fm/adapters/mir/config.py`). No hay forma de cambiar una
action para un solo robot: si hace falta otra versión, es otra action del
catálogo. Formatos anteriores fallan al arrancar con la pista de cómo
migrar: `mission_group`, `positions_allowlist` o `auto_charge.mission` en la
raíz, y definiciones de actions dentro de cada robot (formato anterior al
2026-10-14).

Por `action` (driver `mir`):

| Clave | Significado |
|---|---|
| `mission` | GUID del catálogo (`catalog/missions/`, el mismo en toda la flota sincronizada) o nombre exacto de la mission en la web del MiR, que se resuelve a GUID **por robot** al arrancar |
| `position_inputs` | `actionParameters` cuyo valor es un **nombre de position**; se traduce a GUID. Ausente → `VALIDATION_FAILURE`; inexistente o de otro mapa que el activo del robot → `NO_ROUTE_TO_TARGET` (la flota prueba otro robot), y la UI solo ofrece las del mapa activo (decisión 221) |
| `required_inputs` | parámetros obligatorios que se reenvían tal cual (ausente → `VALIDATION_FAILURE`) |
| `number_inputs` | parámetros obligatorios **numéricos**: `5`, `5.0`, `"5"` o `"2,5"` se mandan al MiR como número (`5`, `2.5`); ausente o no numérico → `VALIDATION_FAILURE`. P.ej. `n_piezas_pedidas` (registro PLC 22). Lista de nombres, o mapping con rango `{n_piezas_pedidas: {min: 1, max: 10, step: 1}}`: fuera de rango → `VALIDATION_FAILURE`, y la UI pinta un deslizador |
| `positions_allowlist` | (por action) positions admitidas en los `position_inputs` de **esa** action; se suma a la del robot. Fuera de ella → `NO_ROUTE_TO_TARGET`; la UI solo ofrece estas |

Por `action` (driver `omron`, un OMRON LD/HD/MD por ARCL; decisiones
197–207, `docs/plan-omron.md`). El bloque va dentro de `omron:` (o directo):

| Clave | Significado |
|---|---|
| `goal_input` | trabajo de la cola del robot: `queuePickup "<goal>"`. El parámetro es un **nombre de goal** del mapa; inexistente → `NO_ROUTE_TO_TARGET` |
| `template` + `params` | macro template de MobilePlanner: `executeMacroTemplate <template> $1 $2 …`, con los `actionParameters` de `params` en ese orden (los de texto, entre comillas) |
| `goal_params` | de `params`, los que son goals: se comprueban contra `getGoals` **antes** de mandar (con un goal inexistente el robot da la macro por terminada sin hacer nada) |
| `number_params` | de `params`, los numéricos (no numérico → `VALIDATION_FAILURE`) |
| `macro` | macro sin parámetros: `executeMacro <macro>` |

```yaml
actions:
  ir_y_esperar:
    omron: { template: MacroTemplateFM, params: [destino, espera_s],
             goal_params: [destino], number_params: [espera_s] }
robots:
  omron-1: { driver: omron, host: 192.168.1.50, battery_min: 30, actions: [ir_y_esperar] }
```

La clave ARCL va en `.env` (`OMRON_PASSWORD`, o `OMRON_PASSWORD_<SERIAL>`),
nunca en `fleet.yaml`. Con `OMRON_MQTT_PASSWORD` (y `OMRON_MQTT_USER`,
por defecto `apiMonitor`) en `.env`, el estado, la batería y la posición
llegan por la API MQTT del robot (puerto 8883) en vez de preguntarlos
por ARCL en cada tick; si dejan de llegar, vuelve a ARCL solo. Las
órdenes van siempre por ARCL (decisión 207; `mqtt: false` en el robot lo
desactiva; `mqtt_host`, `mqtt_port` y `mqtt_tls: false` para apuntarlo al
OMRON digital con `--mqtt`). La carga la hace el autodock del propio robot
(decisión 198). Sin el robot, el **OMRON digital** (`python -m
simuladores.omron`, `simuladores/omron/README.md`) contesta como uno real.

**`expected_s`** (cualquier driver, opcional): segundos normales en
ejecución de la action. Si una order la supera, su robot lleva en
`state.errors[]` un `ORDER_DURATION_EXCEEDED` con `errorLevel: WARNING` y
`errorReferences` a la order y la action; el robot sigue con ella y el aviso
se va cuando termina. Solo cuenta el tiempo `RUNNING` sin pausa: no la
espera en la cola del robot (p. ej. detrás de una carga). Para elegir el
valor, `scripts/mission_durations.py <serial>` lo propone a partir de la
historia del robot. El log dice cuánto estuvo en ejecución cada order al
terminar.

**`confirm: {timeout_s: N}`** (cualquier driver, opcional; decisión 223):
al terminar su mission, la action no termina todavía. Espera a que alguien
la dé por buena, para que el robot no se vaya antes de que descarguen. Mientras
tanto:
- su `actionStatus` sigue `RUNNING` y el robot, ocupado: no recibe otras
  orders, no va a la espera, no se lanza la auto-carga y, en una order de
  varios nodos, el paso siguiente no empieza;
- `state.information[]` lleva `CONFIRM_PENDING` (su `actionId`) y
  `CONFIRM_IN` (segundos que quedan, como texto).

Termina con la instantAction propia `confirmAction` (abajo; en la web,
«✔ Listo» en la tarjeta del robot) o, si nadie confirma, a los `N` segundos:
entonces se da por hecha (`FINISHED`, `actionResult` «sin confirmación en …:
se da por hecha») y el robot sigue. El plazo lo lleva el FM y se guarda en
la cola de `fleet/order`: si el FM se reinicia, se retoma con el mismo plazo
(el tiempo caído cuenta). `cancelOrder` mientras espera cancela la order.

El resto de `actionParameters` se reenvían solo si la mission expone ese
`input_name`; si no, se ignoran. En el `POST /mission_queue` cada parámetro va
como `{"id": <input_name>, "value": …}`: el `input_name` es el nombre que se le
da en Blockly (igual en todos los robots); el `guid` interno del parámetro
cambia de un robot a otro y el FM no lo usa. Al arrancar, el driver avisa en
el log si un input de `fleet.yaml` no existe en la mission de ese robot.

Ejemplo de order con parámetro numérico:

```json
{ "actionType": "prueba_parametros", "actionId": "a1", "blockingType": "HARD",
  "actionParameters": [ { "key": "n_piezas_pedidas", "value": 5 } ] }
``` Los GUIDs nunca van en la config: cambian
de un robot a otro aunque el nombre coincida.

Variables de entorno (`.env`): `MIR_AUTH` (o `AUTH_HEADER`), `MIR_AUTH_<SERIAL>`
y `MIR_HOST_<SERIAL>` como override por robot, `MQTT_HOST`, `MQTT_PORT`.

## Ejecución

```bash
.venv/bin/python run_fm.py                      # todos los robots, 1 Hz
.venv/bin/python run_fm.py --robot mir-1 --period 0.5
.venv/bin/python run_fm.py --config config/fleet-sim.yaml   # flota simulada, sin robots
.venv/bin/python run_fm.py --validate           # orders entrantes contra el JSON Schema oficial
```
## Ejecución con docker-compose (broker incluido)

El FM no arranca sin broker MQTT, así que el compose trae un Mosquitto sin
auth (como el de desarrollo) junto al FM:

```bash
docker compose up --build                       # Mosquitto + robots reales, web :8050
docker compose --profile sim up --build fleet-sim   # demo sin robots, web :8051
docker compose run --rm fleet python run_fm.py --robot mir-1  # un solo robot
```

El token sigue en `.env` (fuera de git); dentro de compose el FM usa
`MQTT_HOST=mosquitto` y desde el host todo sigue en `localhost:1883`
(`mosquitto_sub`, `scripts/*`, Node-RED). `config/` está montado en modo
lectura: se retoca en el host sin reconstruir.

**`--validate`.** Sin la opción, el FM comprueba de cada `order`,
`fleet/order` e `instantActions` lo que necesita para ejecutarla (header ≡
topic, ids, nodos, una action…). Con ella, además, valida el mensaje entero
contra `schemas/` (VDA 5050 v3.0.0) y rechaza con `VALIDATION_FAILURE` lo que
no cumpla, p. ej. una action sin `blockingType`. El motivo lleva los tres
primeros fallos con su ruta (`nodes/0/actions/0: 'blockingType' is a
required property`). Útil al integrar un emisor nuevo (el sistema aguas arriba): lo que
pase con `--validate` cumple la norma, no solo lo que este FM tolera. La
web y los `scripts/` ya mandan mensajes válidos.

Arranca aunque un robot no responda: publica `state` con
`ROBOT_UNREACHABLE` y lo reintenta con backoff (1, 2, 4, 8, 8… s). La parte
de red de cada robot (`Robot.poll`) corre en un hilo propio y el tick espera
como mucho 0,5 s a los robots que respondían: un robot apagado no altera la
cadencia de 1 Hz de los demás. Ctrl-C / SIGTERM →
`connection: OFFLINE`; muerte brusca → el broker publica `CONNECTION_BROKEN`.

**Un solo FM por broker.** Al arrancar, antes de conectar, el FM lee los
`connection` retenidos de `fleet` y de sus robots: si alguno está `ONLINE`,
ya hay otro FM vivo y este no arranca (código 3, con el topic y la hora en el
log). Dos FM a la vez se echarían del broker (mismo client id) y atenderían
los dos cada `fleet/order`. Si ese `ONLINE` es antiguo (p. ej. tras caerse
el broker), `--force` arranca igual.

Log (una línea por robot y tick, filtrable por `[serial]`):

```
13:25:52,791 [mir-1] order fleet-3928d0aa/0 aceptada → misión 'coger' job=1311
13:25:52,792 [fleet] fleet/order fleet-3928d0aa → mir-1
13:26:24,666 [mir-1] state hdr=37 pos=(29.82,4.52) bat=74.9% mode=AUTOMATIC drv=1 order=fleet-3928d0aa/0 acts=coger:RUNNING errs=0
```

## Contrato MQTT

Topics `vda5050/v3/<manufacturer>/<serialNumber>/<subtopic>`. `serialNumber` es
el nombre lógico de `fleet.yaml`. `<manufacturer>` es **el del robot** (norma
§6.2): lo pone su driver (`MiR` para los MiR250) o `robots.<serial>.manufacturer`.
`fleet` es un pseudo-serial (extensión propia) y, como no es un robot, va bajo
el nombre de flota `mqtt.fleet_manufacturer` (`imperial_fleet`).

| Topic | Sentido | QoS | Retained |
|---|---|---|---|
| `vda5050/v3/MiR/<serial>/state` | FM → bus, 1 Hz + al aceptar/rechazar order | 0 | no |
| `vda5050/v3/MiR/<serial>/connection` | FM → bus | 1 | sí + Last Will |
| `vda5050/v3/MiR/<serial>/order` | bus → FM | 1 | no |
| `vda5050/v3/MiR/<serial>/instantActions` | bus → FM | 1 | no |
| `vda5050/v3/MiR/<serial>/factsheet` | FM → bus, al arrancar y en `factsheetRequest` | 0 | sí |
| `vda5050/v3/imperial_fleet/fleet/order` | bus → FM | 1 | no |
| `vda5050/v3/imperial_fleet/fleet/order_response` | FM → bus | 1 | no |
| `vda5050/v3/imperial_fleet/fleet/queue` | FM → bus, cuando cambia la cola | 1 | sí |
| `vda5050/v3/imperial_fleet/fleet/instantActions` | bus → FM (solo `cancelOrder`) | 1 | no |

El FM se suscribe a `vda5050/v3/+/+/order` e `instantActions` e ignora (log
DEBUG) cualquier `(manufacturer, serialNumber)` que no sea un robot
configurado o `(imperial_fleet, fleet)`.

**Header ≡ topic, siempre.** `manufacturer` y `serialNumber` del payload
deben coincidir con los segmentos del topic; para `fleet/*` el header es
`manufacturer: "imperial_fleet", serialNumber: "fleet"`. Si no cuadra → rechazo
`VALIDATION_FAILURE`.

### `order` aceptada (subset)

Uno o más nodos, cada uno con sus actions (decisión 218). Cada action es un
**paso**: en MiR, una mission. Los pasos se hacen en el mismo robot, de uno
en uno, por `sequenceId` del nodo: el siguiente cuando el anterior termina
bien. La order está viva hasta el último, así que el robot sigue ocupado
entre dos pasos (no recibe otras orders, no va a la espera y la auto-carga
espera al final). Si un paso falla o se cancela, la order termina ahí y los
que faltaban salen `FAILED` en `actionStates` («no se ejecuta: la order se
cortó en …»). Al aceptarla se traducen todos los pasos: si uno no se puede
en un robot (otro mapa, action que no tiene…), la flota prueba otro, y si
no vale ninguno se rechaza entera antes de empezar. Si la order pide
herramienta, se elige **una** para toda la order: la que vale en todos los
pasos que la usan. Hacen falta `nodes - 1` edges (el FM no los usa para
navegar); como mucho 32 nodos y 8 actions por nodo. Nodos no `released`
(horizon) → `VALIDATION_FAILURE`.

```json
{ "headerId": 1, "timestamp": "2026-09-16T11:25:52.000Z", "version": "3.0.0",
  "manufacturer": "imperial_fleet", "serialNumber": "fleet",
  "orderId": "fleet-3928d0aa", "orderUpdateId": 0,
  "nodes": [ { "nodeId": "N0", "sequenceId": 0, "released": true,
               "actions": [ { "actionType": "coger", "actionId": "act-1",
                              "blockingType": "HARD", "actionParameters": [] } ] } ],
  "edges": [] }
```

Reglas (§6.1.4 de la norma):

| Situación | Resultado |
|---|---|
| mismo `orderId` + mismo `orderUpdateId` | se ignora en silencio |
| mismo `orderId`, `orderUpdateId` menor | `OUTDATED_ORDER_UPDATE` |
| mismo `orderId`, `orderUpdateId` mayor, order viva | `VALIDATION_FAILURE` (v1 no amplía orders en curso) |
| mismo `orderId`, `orderUpdateId` mayor, order terminada | se acepta; se ejecutan las actions no `FINISHED` |
| otro `orderId` con order viva | `OTHER_ORDER_ACTIVE` |
| robot en Manual / Error / EmergencyStop, o llave no en `auto` | `MOBILE_ROBOT_NOT_AVAILABLE` |
| robot ejecutando una mission lanzada desde la web | `MOBILE_ROBOT_NOT_AVAILABLE` |
| mapa activo del robot de otro site que el de la flota (`site:`) | `MOBILE_ROBOT_NOT_AVAILABLE` |
| la mission va a positions fijas de un mapa que no es el activo del robot | `NO_ROUTE_TO_TARGET` (la flota prueba otro robot) |
| `actionId` repetido en la order, más de 32 nodos o de 8 actions en un nodo | `VALIDATION_FAILURE` |
| los pasos piden herramientas sin ninguna en común | `VALIDATION_FAILURE` |
| `actionType` no mapeado en ese robot | `INVALID_ORDER_ACTION` |
| position inexistente / fuera de allowlist / mission ausente en el robot | `NO_ROUTE_TO_TARGET` |
| el robot no responde al encolar la mission (red) | `ROBOT_UNREACHABLE` |
| el robot rechaza la mission al encolarla (4xx del MiR) | `ORDER_EXECUTION_FAILED` |

Los rechazos de `<serial>/order` van a `state.errors[]` (`errorLevel:
WARNING`, `errorReferences: [{orderId}]`) hasta que se acepte otra order.
Un rechazo repetido (misma order, mismo motivo) aparece una sola vez, y se
conservan como mucho los 10 últimos distintos.

### `fleet/order_response`

```json
{ "headerId": 3, "timestamp": "…", "version": "3.0.0", "manufacturer": "imperial_fleet", "serialNumber": "fleet",
  "orderId": "fleet-3928d0aa", "orderUpdateId": 0,
  "status": "ASSIGNED", "assignedSerial": "mir-1", "description": "asignado a mir-1" }
```

```json
{ "headerId": 4, "timestamp": "…", "version": "3.0.0", "manufacturer": "imperial_fleet", "serialNumber": "fleet",
  "orderId": "fleet-43912315", "orderUpdateId": 0,
  "status": "REJECTED", "errorType": "NO_ROUTE_TO_TARGET",
  "errorDescription": "ningún robot puede atender la order: mir-1: la misión 'coger' no existe en el robot; mir-2: no soporta 'coger'" }
```

`order_response` es el ACK del asignador. Con la cola, una misma order puede
recibir varios: `QUEUED` al llegar y `ASSIGNED` cuando un robot queda libre.

| `status` | Cuándo | Campos extra |
|---|---|---|
| `ASSIGNED` | lanzada en un robot (al llegar o al salir de la cola) | `assignedSerial`, `description` |
| `QUEUED` | al llegar, si no hay robot libre | `queuePosition`, `description` (por qué espera) |
| `REJECTED` | no se acepta: inválida, ningún robot de la flota puede hacerla, cola llena (`QUEUE_FULL`) | `errorType`, `errorDescription` |
| `FAILED` | estaba en la cola y el robot no la aceptó al lanzarla; o, tras reiniciar el FM, no se pudo retomar | `errorType`, `errorDescription` o `description` |
| `CANCELLED` | cancelada con `fleet/instantActions` | `description` |
| `EXPIRED` | más de `queue.max_wait_s` esperando robot | `description` |
| `CANCEL_FAILED` | `cancelOrder` de algo que no está en la cola ni en curso | `errorType`, `errorDescription` |
| `REQUEUE_FAILED` | `requeueOrder` de algo que no está en duda | `errorType`, `errorDescription` |

```json
{ "headerId": 5, "timestamp": "…", "version": "3.0.0", "manufacturer": "imperial_fleet", "serialNumber": "fleet",
  "orderId": "fleet-77a1c2e0", "orderUpdateId": 0, "status": "QUEUED", "queuePosition": 1,
  "description": "ahora no puede ningún robot: mir-1: ocupado; mir-2: ocupado" }
```

Los fallos posteriores de ejecución (mission `Aborted`) van a
`state.errors[]` del robot como `ORDER_EXECUTION_FAILED`. Una `fleet/order`
repetida (mismo `orderId` y `orderUpdateId`) que está en la cola, en curso o
terminada bien no se hace dos veces, pero **se contesta con su estado**:
`QUEUED` con su puesto, `ASSIGNED` con su robot o `FINISHED` (este solo sale
aquí) (decisión 179); si terminó `FAILED`, `CANCELLED` o `EXPIRED`, se acepta
otra vez. Un `orderUpdateId` mayor de una que espera la
sustituye en su mismo puesto (`QUEUED` otra vez); de una en curso, `REJECTED`.

Si el robot elegido no puede traducir la order a una mission suya (le falta
la mission o la position, o no tiene cargados los índices), se prueba el
siguiente del ranking. Si fallan todos, el `REJECTED` lleva el motivo de
cada robot y el `errorType` común (p.ej. `NO_ROUTE_TO_TARGET`), o
`NO_MOBILE_ROBOT_AVAILABLE` si los motivos son distintos. En dos casos no se
prueba otro robot: un `VALIDATION_FAILURE` (la order está mal y ningún robot
la aceptaría) y un fallo al encolar la mission en el robot (tras un timeout el
MiR pudo encolarla igual, y acabarían dos robots con la misma order).

### Cola de `fleet/order`

**Todos los robots ocupados → `QUEUED`.** La order espera en el FM y, en
cuanto un robot queda libre, va a él (`ASSIGNED`): así el trabajo lo hace el
robot que termina antes. Las tareas salen por orden de llegada, pero una que
espera a un robot concreto no bloquea a las de detrás, y una order nueva no
se cuela delante de las que esperan. Cada robot sigue teniendo como mucho una
mission del FM: la cola es del FM, no del robot. Se rechaza al llegar lo que
no podrá hacerse nunca (ningún robot tiene la action o puede traducirla);
eso no se encola. Si al salir de la cola el robot no acepta la mission, la
tarea termina `FAILED` y no se prueba en otro robot (mismo motivo que arriba).

Límites en `fleet.yaml` (bloque `queue`, opcional): `max_size` (50 por
defecto; la siguiente se rechaza con `QUEUE_FULL`), `max_wait_s` (vacío =
espera lo que haga falta; con segundos, la que se pasa sale `EXPIRED`) y
`keep_days` (días que se guardan las terminadas; 30 por defecto).

`fleet/queue` (retenido) lleva las tareas que esperan, en orden, con su
`status`: `QUEUED`, o `ASSIGNING` (y su `serial`) si está en duda tras un
reinicio del FM (abajo). Se publica cada vez que cambia, y al arrancar el
FM aunque esté vacía:

```json
{ "headerId": 3, "timestamp": "…", "version": "3.0.0", "manufacturer": "imperial_fleet", "serialNumber": "fleet",
  "tasks": [ { "orderId": "fleet-77a1c2e0", "orderUpdateId": 0, "actionType": "coger",
               "status": "QUEUED", "receivedAt": "2026-10-30T11:01:21.918Z",
               "waiting": "ahora no puede ningún robot: mir-1: ocupado; mir-2: ocupado" } ] }
```

Si su action pide herramienta, la tarea lleva también `"tool"` (la que pide, o las que valen separadas por comas: `dh,vgc10`).

Para cancelar una order de la cola (o en curso), `fleet/instantActions` con
`cancelOrder` y el parámetro `orderId` (por HTTP, `POST
/api/orders/<orderId>/cancel`). En curso es el `cancelOrder` del
robot. La respuesta llega por `order_response` (`CANCELLED` o
`CANCEL_FAILED`):

```json
{ "headerId": 1, "timestamp": "…", "version": "3.0.0", "manufacturer": "imperial_fleet", "serialNumber": "fleet",
  "actions": [ { "actionType": "cancelOrder", "actionId": "c-1", "blockingType": "HARD",
                 "actionParameters": [ { "key": "orderId", "value": "fleet-77a1c2e0" } ] } ] }
```

Igual, con `requeueOrder` (propia), se relanza una order **en duda** tras un
reinicio del FM (abajo), cuando alguien ha comprobado que el robot no la
tiene: vuelve a la cola en su sitio y cuenta desde ese momento. Respuesta:
`QUEUED` o `REQUEUE_FAILED`. Por HTTP, `POST /api/orders/<orderId>/requeue`.

**La cola sobrevive a un reinicio del FM** (SQLite en
`data/<nombre del fleet.yaml>.sqlite`; `docs/plan-cola.md` §5). Al volver:

- Las que esperaban siguen en la cola, en su sitio, y el FM repite su
  `QUEUED` (por si quien las seguía perdió el estado).
- Las que estaba haciendo un robot se siguen como si nada (el FM vuelve a
  seguir su mission) y repite su `ASSIGNED`. Con un driver que no lo permite
  (el simulado), pasan a `FAILED` con el motivo.
- Si el FM se cayó justo al lanzar una, la busca en el robot por una
  etiqueta que deja al lanzarla (en el MiR, el `description` de la entrada
  de su `mission_queue`, que se ve en su web): si la tiene, `ASSIGNED`; si
  no, vuelve a la cola. Si no se puede saber (robot sin red), se queda en
  duda (`ASSIGNING` en `fleet/queue`) y se reintenta cada 30 s; un
  `cancelOrder` la descarta y un `requeueOrder` la relanza. Nunca se lanza
  dos veces a ciegas.

### `state` (resumen del mapeo)

| MiR `/status` | VDA `state` |
|---|---|
| `state_id` 5 Executing / 4 Pause / 11 Manual / 12 Error / 10 EStop | `driving` / `paused` / `operatingMode: MANUAL` / `errors[] FATAL` / `safetyState.activeEmergencyStop: MANUAL` |
| `position.{x,y,orientation°}` | `mobileRobotPosition.{x,y,theta rad}` |
| `battery_percentage` | `powerSupply.stateOfCharge` |
| `mode_key_state` (llave) `auto` / `manual` / `idle` (neutra) | `operatingMode: AUTOMATIC` / `MANUAL` / `INTERVENED` |
| `map_id` | `mobileRobotPosition.mapId` |
| `mission_text` | `information[] {infoType: MISSION}` |
| `errors[]` | `errors[] {errorType: MIR_<code>}` |
| `mission_queue/<id>.state` de la order | `actionStates[].actionStatus`: Pending→WAITING, Executing→RUNNING, Done→FINISHED, Aborted/Cancelled→FAILED |
| `mission_queue/<id>.message` al terminar | `actionStates[].actionResult` y final de `errorDescription` (p.ej. `Aborted - User Request` = parada a mano). El MiR usa `Aborted` para todo; el motivo solo está aquí |
| `registers/<tool_register>` (registro PLC con el código de la herramienta) | `information[] {infoType: TOOL}` con su nombre del catálogo, o `ninguna` |
| (del FM) la herramienta que pide la order en curso | `information[] {infoType: TOOL_REQUESTED}` |

`powerSupply.charging` solo es `true` cuando la mission de carga del FM está
en ejecución (pendiente de validar en el dock).

### Tipos de error que emite el FM

Predefinidos v3: `VALIDATION_FAILURE`, `INVALID_ORDER_ACTION`,
`OUTDATED_ORDER_UPDATE`, `OTHER_ORDER_ACTIVE`, `NO_ROUTE_TO_TARGET`,
`MOBILE_ROBOT_NOT_AVAILABLE`. Propios (mismo estilo):
`NO_MOBILE_ROBOT_AVAILABLE` (asignador sin candidatos),
`ORDER_EXECUTION_FAILED` (mission Aborted/Cancelled), `MIR_<code>` (errores
del MiR), `ROBOT_UNREACHABLE`, `ORDER_DURATION_EXCEEDED` (WARNING: la order
supera el `expected_s` de su action), `ROBOT_OUTSIDE_SITE` (WARNING: el mapa
activo del robot es de otro site que el de la flota; no recibe orders),
`QUEUE_FULL` (la cola de `fleet/order` está llena), `TOOL_NOT_AVAILABLE`
(ningún robot lleva ni tiene en su cambiador la herramienta pedida; ver
«Herramientas»).

## Scripts (`scripts/`)

Todos leen `.env` y `config/fleet.yaml`. Los que publican MQTT construyen el
header con la misma función que el servicio.

| Script | Uso |
|---|---|
| `read_status.py <serial> [--raw]` | `GET /status` + resumen |
| `list_missions.py <serial> [--all]` | missions del grupo (con `input_name`s de las de `fleet.yaml`) y positions |
| `run_mission.py <serial> <mission> [k=v…]` | encola una mission por REST y la sigue hasta terminar (**mueve el robot**) |
| `send_order.py <serial> <actionType> [k=v…] [--then <actionType> [k=v…]]…` | publica `<serial>/order` y muestra el `state` resultante; con `--then`, un nodo por paso |
| `send_fleet_order.py <actionType> [k=v…] [--then <actionType> [k=v…]]…` | publica `fleet/order` y espera `order_response`; si queda `QUEUED`, sigue esperando a `ASSIGNED` (`--wait`, 120 s); con `--then`, una order de varios nodos (un paso cada uno) |
| `send_instant_action.py <serial> <actionType>…` | publica `instantActions` y muestra `instantActionStates` (**`stopPause` mueve el robot**) |
| `read_vda_state.py [serial]` | resume `state`/`connection` por línea y valida contra el schema |
| `mission_durations.py <serial> [--last N]` | solo lectura: duración real de cada action en la historia del robot y `expected_s` propuesto |

## Tests

```bash
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/python -m pytest -q
```

Sin red: cliente REST, header/topic, `state` contra el schema oficial,
traducción order → mission, ciclo `orderUpdateId`, asignador, configuración,
Dispatcher con bus falso. `tests/adapters/test_contract.py` ejecuta el mismo
escenario (connect → poll → translate → execute → job_status → cancel) contra
cada driver (`sim` y `mir` con cliente falso): es lo que debe pasar un driver
nuevo. (La variable evita que pytest cargue plugins de ROS presentes en el
entorno.)

## Clientes (`clientes/`)

Pasarelas que traducen interacción humana en orders para el FM. Cada una es un
servicio aparte que habla con el FM por la [API REST](docs/api-rest.md) (o por
MQTT), igual que lo haría un MES: el FM se despliega y se prueba sin ellas, y
`fm/` nunca las importa (`tests/test_independencia.py`).

| Cliente | Qué hace | Docs |
|---|---|---|
| `clientes/voz/` | Micro del navegador → whisper.cpp → orden con palabra de activación y confirmación → `POST /api/fleet/order` | [`clientes/voz/README.md`](clientes/voz/README.md), [propuesta y benchmarks](clientes/voz/docs/PROPUESTA_DETECCION_VOZ.md) |

Los modelos (whisper.cpp, LLM) no viven en este repo: se provisionan y sirven
desde el repo `inferencia`. La pasarela solo conoce sus URLs (`WHISPER_URL`).

```bash
docker compose --profile sim --profile voz up --build fleet-sim voz   # flota simulada + voz en :8000
(cd clientes/voz && uv sync && uv run pytest)                          # tests de la voz (16)
```

## Smoke de integración

1. `mosquitto_sub -t 'vda5050/v3/MiR/+/state' -v` → un mensaje/robot/s, `headerId` creciente.
2. Cliente nuevo en `+/connection` recibe `ONLINE` retained al instante.
3. `send_fleet_order.py coger` → `ASSIGNED` + mission en la cola del MiR elegido. ✔
4. Con ambos ocupados → `QUEUED` con detalle; al terminar uno, `ASSIGNED` a ese
   (probado con la flota simulada). ✔
5. Repetir la misma order → no se ejecuta otra vez; se contesta su estado (decisión 179). ✔
6. Header con `manufacturer`/`serialNumber` ≠ topic → `REJECTED VALIDATION_FAILURE`.
7. `kill -9` al FM → `CONNECTION_BROKEN` retained en cada `connection`. ✔

## Añadir una marca (driver)

El core no sabe de MiR: habla con cada robot a través de `fm/adapters/base.py`
(`RobotDriver`, un `Protocol`; tipos `Telemetry`, `Job`, `JobStatus`).
Añadir una marca es crear una carpeta y registrarla:

1. **`fm/adapters/<marca>/`** con una clase que cumpla `RobotDriver`
   (no hace falta heredar):

   | Método | Qué hace | Regla |
   |---|---|---|
   | `manufacturer` | segmento `<manufacturer>` de sus topics | atributo; `robots.<s>.manufacturer` lo pisa |
   | `connect() -> bool` | índices, handshake… | tolerante; mientras sea False el core lo reintenta cada 5 s (si el robot responde) |
   | `poll() -> Telemetry \| None` | snapshot normalizado | None = inalcanzable (motivo en `last_error`); nunca lanza |
   | `translate(Action) -> Job` | valida y prepara sin red | lanza `OrderRejected(errorType, texto)` |
   | `execute(Job, priority) -> str` | lanza el job | devuelve un `job_id` opaco; si el robot no lo acepta, lanza (el core lo convierte en rechazo de la order) |
   | `job_status(job_id) -> JobStatus \| None` | `WAITING/RUNNING/FINISHED/FAILED` | None = no se pudo consultar (se reintenta) |
   | `cancel(job_id)` | aborta el job (H5) | |
   | `charge_job() -> Job \| None` | job de auto-carga (H4) | None = no soporta |
   | `extra_state(State)` | gancho para campos que el core no deduce | puede no hacer nada |

   `Telemetry.available` (puede aceptar orders) y `foreign_busy` (ejecuta
   algo que no lanzó el FM) los decide el driver: son las dos cosas que el
   asignador necesita y que cada marca expresa a su manera.

2. **`make_driver(serial, raw, defaults, env)`** en el `__init__.py` del
   paquete: `raw` es el bloque `robots.<serial>` completo, `defaults` es
   `drivers.<marca>`. Valida ahí y lanza `ConfigError` con un mensaje claro.
   Convención: `raw["actions"]` es un mapping `actionType → config de la
   marca`. El core lo construye con las definiciones del catálogo `actions:`
   de las actions habilitadas en el robot; el driver solo las valida.

3. **Registrar** en `fm/adapters/__init__.py`: `DRIVERS["<marca>"] = "fm.adapters.<marca>"`.

4. **Añadir el driver a `tests/adapters/test_contract.py`** (una fixture que
   lo construya con su cliente falso). Si pasa el contrato, el core funciona
   con él. `fm/adapters/sim/` es el ejemplo mínimo (sin red, ~150 líneas);
   `fm/adapters/mir/` el completo (REST, índices por robot, cola de missions).

El `state` VDA lo construye siempre el core (`fm/vda5050/state_builder.py`)
a partir de `Telemetry` + lo que sabe de la order: un driver no puede
publicar un `state` mal formado.

### `instantActions` (bus → FM)

Mismo header que la order, campo `actions[]` con la misma forma que las
actions de una order. Soportadas:

| `actionType` | Efecto | Resultado |
|---|---|---|
| `startPause` | el robot se detiene sin abortar (MiR: `PUT /status {state_id: 4}`) | `FINISHED` |
| `stopPause` | reanuda (`state_id: 3`) | `FINISHED` |
| `cancelOrder` | aborta el job de la order activa (MiR: `DELETE /mission_queue/<id>`); la action pasa a `FAILED` sin error de ejecución | `FINISHED`, o `FAILED` + `NO_ORDER_TO_CANCEL` si no hay order |
| `stateRequest` | publica un `state` inmediatamente | `FINISHED` |
| `factsheetRequest` | vuelve a publicar el `factsheet` retained | `FINISHED` |
| `startMaintenance` | propia: pone el robot en mantenimiento (abajo) | `FINISHED`, también si ya lo estaba |
| `stopMaintenance` | propia: lo saca del mantenimiento | `FINISHED`, también si no lo estaba |
| `retryIdleReturn` | propia: la zona de espera está libre; tras fallar la vuelta a la espera, la manda ya | `FINISHED`, o `FAILED` si el robot no tiene vuelta a la espera |
| `clearErrors` | propia: reset del robot (como el de su web) y en marcha otra vez (MiR: `PUT /status {clear_error: true}` y `{state_id: 3}`) | `FINISHED`, o `FAILED` si el driver no lo soporta |
| `confirmAction` | propia: da por buena la action que espera confirmación (`confirm`, arriba). Parámetro opcional `actionId`: la que se confirma, para que un «Listo» que llega tarde no confirme la espera siguiente | `FINISHED` (también si esa action ya estaba confirmada), o `FAILED` + `INVALID_INSTANT_ACTION` si no espera ninguna |
| otros | no soportado | `FAILED` + `INVALID_INSTANT_ACTION` |

El resultado va en `state.instantActionStates[]` y los fallos en
`state.errors[]` con `errorReferences: [{actionId}]`; se conservan hasta el
siguiente mensaje `instantActions`. Un mensaje malformado deja un
`VALIDATION_FAILURE` suelto en `errors[]`.

### Modo mantenimiento

Para calibrar o intervenir un robot sin quitarlo de `fleet.yaml`: sigue
publicando su `state`, pero el FM no le manda nada.

- **Entrar:** `startMaintenance` en `<serial>/instantActions` (o el botón
  «Entrar en mantenimiento» de su tarjeta en Operación). Sale del reparto en el acto:
  una `fleet/order` va a otro robot o espera en la cola con el motivo, y
  una order dirigida a él se rechaza con `MOBILE_ROBOT_NOT_AVAILABLE`.
- **Lo que tenga en marcha, lo termina.** Si tiene una order o una carga
  del FM, no se aborta: mientras acaba, sigue en `AUTOMATIC` y
  `state.information[]` lleva `MAINTENANCE_PENDING` con el motivo. Al
  terminar, `operatingMode: SERVICE` (VDA §6.6.6: el gestor de flota no le
  manda orders ni actions) y `information[]` lleva `MAINTENANCE` con la hora
  (ISO 8601) en que se pidió. Una mission lanzada desde la web del robot no
  lo retrasa: no es del FM.
- **Ni carga ni vuelta a la espera:** en mantenimiento no se lanza la
  auto-carga aunque la batería baje del suelo, y la vuelta a la espera se
  cancela al entrar y no cuenta. La batería la vigila quien lo interviene.
- **Salir:** `stopMaintenance` (o «Salir de mantenimiento»). Vuelve al
  reparto y, si se queda parado fuera de la espera, vuelve a ella.
- **Sobrevive a reiniciar el FM:** se guarda en el mismo SQLite que la cola
  (`data/<flota>.sqlite`, tabla `maintenance`), no en `fleet.yaml`.

## Interfaz web

`run_fm.py` sirve una página en `http://<pc>:8050/` (`--web-port`, 0 = sin
web) para la LAN, sin login. Un fichero (`fm/web/static/index.html`, Vue 3
incluida en el repo: funciona sin internet) con un menú lateral único, por
grupos: **Trabajo diario** (Operación, Mapa de la flota, Robots),
**Administración** (Catálogo, Sincronización, Configuración) y **Ayuda**
(Guía). Operación empieza con un resumen (disponibles, trabajando, en cola,
otros estados), el panel "Nueva tarea" (action + parámetros, con
desplegable de positions cuando el driver las conoce) junto a la "Cola de
tareas" (las orders que esperan robot, con quitar, y las que quedan en duda
tras un reinicio, con relanzar o descartar); debajo, una tarjeta por robot
con batería, estado, `actionStates`, texto de la misión y errores, botones
⏸ ▶ ✖ (el mantenimiento, en «Más opciones») y enlaces a su detalle y al
mapa; al final, la lista de eventos.

La UI es **un cliente VDA más**: recibe por WebSocket (`/ws`) exactamente lo
que el FM publica por MQTT (`{topic, payload}`), y lo que envía
(`POST /api/fleet/order`, `POST /api/robots/<serial>/instant`) el servidor lo
publica en el broker con header VDA; el FM lo recibe por su suscripción normal.
Nada de lo que hace la UI es un camino aparte: se ve en `mosquitto_sub`.
`GET /api/fleet` da el catálogo (robots, actions y parámetros, umbrales);
`/api/docs` es el OpenAPI. Un robot de otra marca aparece solo: la página no
sabe nada de MiR.

Las pestañas de administración son para el profesor y no para el operario
(enlazables con `#catalogo`, `#crear`, `#configurador` y `#sincronizacion`;
`#sincronizacion/<robot>/<GUID o action>` llega con ese robot y ese recurso
ya marcados, como hacen «Sincronizar este recurso →» del Catálogo y el
enlace «sincronizar» del Configurador). **Catálogo** busca entre todos los
recursos (por nombre o GUID y por tipo) y lleva a **Crear** («+ Crear o
importar recurso»):

- **Crear** (`/api/create`): da de alta en el MiR elegido una mission vacía
  (en un grupo del catálogo), una position (donde está el robot, en su mapa
  activo si es del catálogo) o una zona del mapa (prohibida, preferida, de
  velocidad…: un cuadrado de 1 m delante del robot que se termina de dibujar
  en el editor del mapa) con GUID de la flota, y enlaza a su
  página en la web del MiR para terminarla (`/missions/<guid>` o el
  editor del mapa, `/maps/<guid>`). Queda como borrador en `catalog/`, que reserva su número
  de GUID; **Capturar** lo relee del robot al terminar y lo guarda en el
  catálogo, listo para Sincronización y Configuración. **Borrar** quita lo
  creado allí de los robots y del catálogo (con confirmación; no si lo usa
  `fleet.yaml` u otro recurso, ni con un robot sin conexión u ocupado).
  **Nuevo mapa** (`POST /api/create/map`) sube un PNG en gris de 8 bits,
  con su resolución y su origen, a un site del catálogo o a uno nuevo: solo
  escribe en el catálogo, y se lleva a los robots en Sincronización.
  **Capturar de un robot** (`POST /api/create/<serial>/capture-map`) trae al
  catálogo un mapa hecho en la web de un MiR, con sus positions y zonas;
  solo lee el robot, y volver a capturarlo actualiza la copia.
  **Nuevo grupo** (`POST /api/create/group`) da de alta un grupo de
  missions en el catálogo; llega a cada robot al crear en él su primera
  mission, que va al site de la flota.
  En **Sincronización**, con el robot ocupado solo se despliega lo que hay
  que crear; corregir lo que ya tiene espera a que quede libre. El estado
  de la flota marca las missions **sobrantes** de cada robot (su
  `fleet.yaml` no las pide) con un botón para **quitarlas de ese robot**
  (siguen en el catálogo), y cada mission, position o zona del catálogo tiene
  **Retirar de la flota** (se borra de los robots y del catálogo; su número
  de GUID queda reservado en `catalog/retirados.json`).

- **Configuración** (`GET /api/config`, `#configurador`): la matriz action × robot de
  `fleet.yaml`, con una marca por casilla que dice si el robot tiene grabada
  la mission y lo que usa (✓ / ✗ falta / ! distinta), según la última
  comprobación de Sincronización; los umbrales, los robots y el catálogo de
  actions. **Editar** permite cambiar las casillas, el `battery_min` de cada
  robot y los umbrales, y crear, editar o borrar actions del catálogo con un
  formulario que propone los inputs de la mission elegida (`POST
  /api/config`; una action no se renombra, y solo se borra si ningún robot
  la tiene): se valida con el mismo cargador
  del arranque, se deja copia `config/fleet.yaml.<fecha>.bak` y en el
  fichero solo cambia el valor editado (comentarios y formato intactos). Se
  aplica **en caliente**, entre dos ticks. En el panel Robots se dan de alta
  y de baja robots y se cambia su host: eso es estructural (también
  `drivers:` y MQTT), se guarda y la pestaña ofrece **Reiniciar el FM
  ahora** (`POST /api/restart`: cierre limpio y el proceso se relanza con
  los mismos argumentos). Si `fleet.yaml` se edita a mano con el FM en
  marcha, la pestaña lo detecta y ofrece **Aplicar el fichero**.
- **Sincronización**: lleva a cada robot lo que hay en `catalog/` (missions,
  positions, mapas…) con los mismos GUIDs en toda la flota
  (`docs/plan-admin.md` §3).

### API REST

El mismo servidor ofrece una API HTTP para quien no quiera hablar MQTT
(scripts, Node-RED con `http request`, un MES). Sigue el mismo principio: lo
que se envía se **publica en el broker** y lo que se lee sale de lo que el FM
**ha publicado** (no hay un segundo camino). Swagger en `/api/docs`; chuleta
lista para usar en `scripts/api.http`.

| Método | Ruta | Qué hace |
|---|---|---|
| `GET` | `/api/health` | `ok` + por robot: `connection` y si el FM lo alcanza (`reachable`) |
| `GET` | `/api/fleet` | catálogo: robots, actionTypes y parámetros, umbrales |
| `GET` | `/api/robots` · `/api/robots/<serial>` | resumen: batería, carga, posición, order, `actionStates`, errores |
| `GET` | `/api/robots/<serial>/state` · `/connection` · `/factsheet` | último mensaje VDA tal cual (503 si aún no hay) |
| `GET` | `/api/robots/<serial>/actions` | actionTypes que acepta ese robot |
| `POST` | `/api/fleet/order?wait=N` | `{actionType, params, orderId?}` → `fleet/order`; el FM elige robot |
| `POST` | `/api/robots/<serial>/order?wait=N` | igual, pero `<serial>/order` (sin asignador) |
| `POST` | `/api/robots/<serial>/instant` | `{actionType, params?}`: `startPause`, `stopPause`, `cancelOrder`, `stateRequest`, `startMaintenance`, `stopMaintenance`, `retryIdleReturn`, `clearErrors`, `confirmAction` (`params: {actionId}`) |
| `GET` | `/api/orders?limit=` · `/api/orders/<orderId>` | seguimiento de orders (últimas 200, en RAM) |
| `POST` | `/api/orders/<orderId>/cancel?wait=N` | cancela una fleet order, en la cola o en curso (200 `CANCELLED`, 409 si no se puede) |
| `POST` | `/api/orders/<orderId>/requeue?wait=N` | relanza una fleet order en duda tras reiniciar el FM (200 `QUEUED`, 409 si no está en duda) |
| `GET` | `/api/queue` | fleet orders esperando robot, en orden (lo de `fleet/queue`) |

`status` de una order: `PENDING` (enviada, sin veredicto) → `ASSIGNED`
(fleet) / `ACCEPTED` (dirigida) → `RUNNING` → `FINISHED` | `FAILED`; o
`REJECTED` con `errorType` y `description`. Una fleet order con todos los
robots ocupados pasa antes por `QUEUED` (con `queuePosition`) y puede
acabar `CANCELLED` o `EXPIRED` sin ejecutarse. Con `?wait=N` (máx. 30 s) el POST
espera al veredicto y devuelve el seguimiento (200); si no llega a tiempo,
202 con `PENDING` y se consulta después `GET /api/orders/<orderId>`. Sin
`wait` responde al momento con `PENDING`. `orderId` es opcional: si el
sistema que envía usa sus propios ids, los conserva (y repetir el mismo id no
la ejecuta otra vez: devuelve cómo va, también tras reiniciar el FM). Se siguen también las orders que llegan por MQTT.

```bash
curl -X POST 'http://localhost:8050/api/fleet/order?wait=5' \
     -H 'Content-Type: application/json' -d '{"actionType": "coger"}'
curl http://localhost:8050/api/orders/<orderId>
curl http://localhost:8050/api/robots
```

### `factsheet` (FM → bus, retained)

Ficha del robot y del protocolo (§6.11), construida por el core a partir de
dos ganchos opcionales del driver: `describe_robot()` (serie, cinemática,
carga, velocidades, dimensiones — para MiR250, los de la hoja de datos) y
`describe_actions()`. `protocolFeatures.mobileRobotActions` lista los
`actionType` de `fleet.yaml` (scope `NODE`, con sus `actionParameters`) y las
instantActions soportadas (scope `INSTANT`); `protocolLimits` refleja los
límites del FM (32 nodos, 8 actions por nodo). Válido contra el schema
oficial (con el parche `pauseAllowed`/`cancelAllowed` → boolean, ver
`schemas/README.md`).

## Auto-carga

En cada tick, por robot (`fm/charge.py`): si `battery < auto_charge.battery_floor`
y el robot está disponible, el FM pide al driver su job de carga
(`driver.charge_job()`; en MiR es `drivers.mir.charge_mission`) y lo encola
con `auto_charge.priority`. Reglas:

- **No aborta nada**: si hay una order en curso, la carga entra detrás y
  arranca al terminar. `battery_min` del asignador evita que le lleguen
  orders nuevas mientras tanto.
- La carga del FM cuenta como **ocupado** para el asignador mientras viva.
  Mientras tanto `state.information[]` lleva `AUTO_CHARGE` y, cuando el job
  está en ejecución, `powerSupply.charging = true`.
- Si la carga termina `FAILED` (abortada desde la web, dock ocupado…) o no
  se puede postear, se espera `auto_charge.abort_cooldown_s` antes de reintentar.
- Un driver que devuelva `None` en `charge_job()` desactiva la auto-carga
  para ese robot (log al primer intento).

La mission de carga del MiR debe terminar sola (porcentaje objetivo o tiempo
mínimo, **no** "cargar hasta nueva mission"): si no, nunca pasa a `Done`, el
robot queda ocupado para siempre y no sale del dock. La de `mirur-tknika`
(`Carga en estación MIRUR`) carga hasta el 70 % y sale del dock.

## Herramientas (cambio automático de herramienta)

Para robots con brazo que cambian de herramienta (decisión 184). Qué
herramienta necesita cada pieza **no es cosa del FM**: lo decide quien manda
la order (el MES, otro servicio) y la manda como parámetro. El FM elige un
robot que la **lleve puesta** o la **tenga en su cambiador**, y entre los que
valen prefiere el que ya la lleva (cambiarla lleva su tiempo); después, el de
más batería. El cambio lo hace la propia mission del robot: recibe la
herramienta pedida y, si no coincide con la que lleva, la cambia (en el MiR,
un *If* sobre el registro PLC y *Load mission* de la de cambio). El FM sigue
mandando una mission por action.

```yaml
tools:                                   # las de la planta
  vgc10: { code: 1, description: "Ventosa VGC10" }
  2fg7:  { code: 2, description: "Pinza 2FG7" }
actions:
  coger: { mission: coger, tool_input: garra }   # la order trae {"key": "garra", "value": "vgc10"}
  coger_caja: { mission: coger, tool_input: garra, tools: [vgc10, 2fg7] }   # se hace con estas; la order puede no traerla
drivers:
  mir: { tool_register: 5 }              # registro PLC donde el brazo escribe el `code` que lleva (0 = ninguna); por defecto, el 5
robots:
  mir-1: { tool_changer: [vgc10, 2fg7], actions: [coger], ... }   # con cambiador
  mir-2: { actions: [coger], ... }                                # sin cambiador: solo la que lleve
```

- `tools:` — el catálogo: cada herramienta con su `code` (entero > 0, sin
  repetir), el número con el que la identifica el programa del robot.
- `actions.<tipo>.tool_input` — el parámetro de la order con el nombre de la
  herramienta. Ausente o desconocida → `VALIDATION_FAILURE`. A la mission le
  llega su **código** (en el MiR, como un número para *Set/If PLC register*).
- `actions.<tipo>.tools` — con qué herramientas se hace ese tipo de tarea
  (decisión 212), en orden de preferencia. Con ella la order **puede no
  traer** el parámetro (valen todas, en ese orden) o acotar dentro de la
  lista; una que no está → `VALIDATION_FAILURE` («2fg7 no vale para
  'coger_caja'»). Sin `tools`, vale cualquiera del catálogo y cada order
  tiene que decir cuál.
- **Varias que valen** (decisión 211): `{"key": "garra", "value": "dh,vgc10"}`
  (o `["dh", "vgc10"]`). Primero va el robot que ya lleva una de ellas; si
  no, cada robot usa la primera de la lista que pueda ponerse y que quede
  libre en el soporte. La mission recibe **un solo código**, el de la
  elegida, y `TOOL_REQUESTED` dice cuál. En `fleet/queue`, `tool` sale como
  vino (`dh,vgc10`).
- `robots.<serial>.tool_changer` — las de su cambiador; puede ponerse
  cualquiera. Sin cambiador, solo vale la que lleve montada.
- `robots.<serial>.tool` — (MiR) la que lleva **siempre**, para un brazo sin
  cambiador cuyo programa no escribe el registro (p. ej. `tool: dh`). Con
  ella no se lee el registro; no se puede junto con `tool_changer`. Cambiarla
  pide reiniciar el FM.
- La **montada ahora** no se configura: la lee el driver (MiR:
  `tool_register`) y sale en `state.information[]` como `TOOL`, en Operación
  y en Robots. Por defecto, el registro 5, como en el protocolo MiR ↔ brazo
  de la instalación: `1` comando, `4` herramienta que quiere el MiR (la
  escribe la mission), `5` la que tiene montada el brazo (la escribe él).
  La que pide la order en curso sale como `TOOL_REQUESTED`
  (la pone el FM, no el driver), y la que pide cada tarea de la cola, en
  `fleet/queue` (`tool`).

Una `fleet/order` que ningún robot puede hacer (nadie la lleva ni la tiene
en su cambiador) se rechaza al llegar con `TOOL_NOT_AVAILABLE` y el motivo de
cada robot; si alguno puede pero está ocupado, espera en la cola. Una order
dirigida a un robot que no la lleva ni la tiene se rechaza igual. Al arrancar,
el FM avisa (log y Operación) de revisar que los cambiadores tienen lo que
dice `fleet.yaml`: si alguien quitó una y no lo cambió, la mission fallará al
intentar ponérsela. «Revisado» lo guarda el FM hasta el próximo arranque, para
todos los navegadores, con la hora y el equipo desde el que se pulsó
(`POST /api/tools/checked`; `tool_check` en `GET /api/fleet`). `tools:` y los `tool_changer` se aplican en caliente.

## Vuelta a la espera

Para que un robot no se quede estorbando donde acabó una mission
(`fm/idle.py`, decisión 136): si lleva `after_s` segundos **parado** —
disponible, en automático, sin pausa, en el site de la flota y sin order,
carga ni mission lanzada desde la web—, el FM le manda la action del
catálogo `idle_return.action` (con sus `params`), como si fuera una order.
Una parada de seguridad (alguien que se acerca demasiado) no pone la
cuenta a cero: sigue contando y, si se cumple el tiempo, sale en cuanto se
suelte (decisión 172). Lo demás (manual, pausa, error…) sí la pone a cero.

```yaml
idle_return:                 # toda la flota
  action: ir_a_espera        # una action del catálogo `actions:`
  after_s: 30                # segundos parado
  # params: { target_pos: Punto espera 1 }
robots:
  mir-1:
    idle_return: { action: ir_a, params: { target_pos: Espera 1 } }   # otra, solo para este robot
  sim-1:
    idle_return: false       # este no vuelve
```

- **Una vez:** no se repite hasta que el robot haga otra cosa (si no, al
  llegar a la espera volvería a estar parado y entraría en bucle). Al
  arrancar el FM, un robot parado se va a la espera.
- **No ocupa al robot:** el asignador lo puede elegir mientras va, y al
  lanzarle una order el FM cancela antes la vuelta. Mientras va,
  `state.information[]` lleva `IDLE_RETURN` y la web lo enseña «a la espera».
  Mientras cuenta, lleva `IDLE_RETURN_IN` con los segundos que faltan, y la
  web lo pinta como contador en la pestaña Robot y en Operación.
- La action tiene que estar habilitada en el robot. Si la de la flota no lo
  está en alguno, ese robot no vuelve (aviso al arrancar); si la de un robot
  no lo está, la config no carga.
- Si no se puede mandar, se dice en el log y no se insiste.
- **Si acaba `FAILED`** (p. ej. el MiR aborta porque el camino a la espera
  está bloqueado), vuelve a contar `after_s` y lo reintenta, hasta 3
  intentos seguidos. Desde el primer fallo, `state.errors[]` lleva
  `IDLE_RETURN_FAILED` (WARNING) con el motivo y el intento que viene; al
  tercero se rinde y el aviso pregunta si la espera está bloqueada. La
  instantAction propia `retryIdleReturn` (en la web, «La espera está libre:
  reintentar» en la tarjeta del robot) pone la cuenta a cero y lo manda ya.
  Cualquier otra cosa que haga el robot también la pone a cero.
- **Si el robot queda en error** al abortar (el MiR da el 10101, «Movement
  timed out», y espera un reset), no puede reintentar solo: el aviso lo
  dice («hay que hacer reset»). En la tarjeta salen «⟲ Reset y reanudar»
  (instantAction `clearErrors`) y el enlace a la web del robot. Tras el
  reset, vuelve a contar y lo reintenta.
- Se edita en Configuración y se aplica en caliente.

## Limitaciones conocidas

- Sin navegación por grafo `nodes`/`edges`: el MiR navega con sus missions;
  cada nodo es un punto lógico con sus actions, y cada action una mission.
- Tras un reinicio del FM, una order de varios nodos se retoma por el paso en
  curso; ese paso se guarda en la cola antes de lanzarlo, para no repetir
  ninguno. Las orders dirigidas a un robot (`<serial>/order`) no se guardan:
  tras un reinicio no se retoman, como antes.
- `fleet/order` y `order_response` son extensión propia fuera del estándar.
- Sin coordinación de tráfico entre robots.
- `safetyState.fieldViolation` siempre `false` (el MiR no lo expone).
- `operatingMode`: con la llave en neutra se publica `INTERVENED`, pero el FM
  **rechaza orders** (la norma las permite en ese modo). Y en `MANUAL` la
  norma pide borrar la order; el MiR la conserva en su cola.
- El `headerId` del Last Will se fija al conectar, así que llega menor que el
  último `ONLINE`.

## Layout

```
run_fm.py               punto de entrada
fm/config.py            .env + fleet.yaml → dataclasses
fm/config_edit.py       edición de fleet.yaml desde el configurador (solo el valor editado)
fm/reload.py            aplicar una config nueva en caliente, entre ticks
fm/robot.py             runtime por robot: driver + OrderTracker + última Telemetry
fm/orders.py            OrderTracker: ciclo orderUpdateId + seguimiento del job (vía driver)
fm/assigner.py          assign(): función pura
fm/fleet.py             Dispatcher: <serial>/order, fleet/order (con cola) → order_response, fleet/queue
fm/tasks.py             tareas de la cola de fleet/order y su almacén (TaskStore; SQLite en data/)
fm/mqtt_bus.py          paho: publish, LWT por robot, inbox (cola) de entrantes
fm/adapters/base.py     frontera core ↔ marca: Telemetry, Job, RobotDriver (Protocol)
fm/adapters/mir/        driver MiR250: client.py (REST), translate.py (puro), driver.py, config.py
fm/adapters/sim/        driver simulado (sin hardware): config/fleet-sim.yaml
fm/web/                 interfaz web: server.py (FastAPI, espejo MQTT ↔ WebSocket), static/index.html
fm/mir_client.py        shim: re-exporta fm/adapters/mir/client.py (lo usan scripts/)
fm/vda5050/             header.py (topic≡header), state.py, state_builder.py, order.py, schemas.py
schemas/                JSON Schemas oficiales v3.0.0 (con parches, ver schemas/README.md)
scripts/, tests/, docs/avance.md
clientes/voz/           pasarela de voz (servicio aparte, ver clientes/voz/README.md)
```
