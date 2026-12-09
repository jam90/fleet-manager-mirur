# BRIEF — Fleet Manager MiR250 "simple" (VDA 5050)

> Documento de arranque para una instancia de Claude Code en un entorno nuevo.
> Léelo entero antes de escribir código. Contiene el objetivo, el alcance, el
> contrato MQTT/VDA 5050, las reglas de negocio, las particularidades del MiR250
> que ya nos han mordido en un proyecto anterior, y un plan por hitos.
> Cópialo como `CLAUDE.md` en la raíz del nuevo repo (o enlázalo desde él).

---

## 0. Cómo trabajar (convenciones para Claude)

- **Idioma:** código, comentarios, docs y commits en **castellano** (nombres de
  variables/funciones en inglés o castellano, pero consistentes). El usuario es
  profesor de robótica en FP; el código se usará también como material didáctico:
  prioriza legibilidad y comentarios que expliquen *por qué*, no *qué*.
- **No hagas `git commit` ni `git push`** sin que el usuario lo pida
  explícitamente. Puedes preparar el stage y proponer el mensaje.
- **Bitácora:** mantén `docs/avance.md` con las decisiones según se toman (fecha
  absoluta + decisión + motivo). No esperes a cerrar un hito. Omite caminos
  muertos que no dejaron código.
- **Secretos fuera de git:** `.env` en `.gitignore`; commitea `.env.example`.
- **Nunca hardcodees GUIDs** de missions/positions/mapas: son distintos en cada
  robot aunque el nombre coincida (§9). Trabaja con **nombres lógicos** y
  resuélvelos por robot al arranque.
- **Nombres del cliente REST:** usa el patrón `<recurso>_<verbo>` calcado del
  path (`status_get`, `missions_get`, `mission_queue_post`,
  `mission_queue_id_get`, `mission_queue_id_delete`, `positions_get`,
  `missions_mission_id_actions_get`, `status_put`). Facilita grep-ear el endpoint.
- **Sin Open-RMF, sin ROS 2, sin MiR Fleet.** Es un servicio Python autónomo
  que habla REST con los robots y MQTT con el mundo.
- Cuando haya que probar contra hardware, **pregunta al usuario** antes de
  lanzar cualquier mission: los robots se mueven físicamente.

### Estado y entorno (actualizado 2026-10-13; resumen de lo último al final de `docs/avance.md`, «Estado al cerrar»)

- **Estado del proyecto:** brief H0–H6 completo + factsheet + drivers por
  marca + interfaz web. Todo probado con los dos MiR250. Lo abierto está al
  final de `docs/avance.md` (p.ej. `required_inputs` con robot). Versiones en
  GitHub (`jam90/fleet-manager-mirur`): tags `v0.1-mir-only`, `v0.2-drivers`,
  `v0.3-ui`; después se sigue en `main` sin tag.
- **Arquitectura real:** ver §4 (drivers en `fm/adapters/<marca>/`, core sin
  imports de MiR, UI en `fm/web/`). Planes cerrados: `docs/plan-drivers.md`,
  `docs/plan-ui.md`. Plan abierto: `docs/plan-admin.md`. Hecho a
  2026-10-13: fase 0 (GUIDs `imperialfleet-…`, §4), catálogo en `catalog/`
  y pestaña **Sincronización** (`fm/adapters/mir/sync.py`,
  `fm/web/sync_monitor.py`), con los dos robots sincronizados y
  `fleet.yaml` por GUID. Configurador: decisiones 89–94 (2026-10-14) y
  fases (a) (`fleet.yaml` con catálogo de actions), (b) (pestaña en solo
  lectura), (c) v1 (editar casillas, `battery_min` y umbrales, en
  caliente), v2 (crear, editar y borrar actions del catálogo) y v3 (altas
  y bajas de robots, con «Reiniciar el FM ahora») hechas.
  Pestaña **Crear** (`fm/adapters/mir/create.py`, decisiones 100–104):
  mission vacía, position (en la pose del robot) o zona del mapa
  (decisión 124) con GUID estándar, borrador en `catalog/`, Capturar y
  Borrar, probada por el usuario con mir-1; y subir un mapa (PNG) con su
  site al catálogo (decisión 126), capturarlo de un robot (132) o copiar
  uno del catálogo con sus positions y zonas (176); y un grupo de missions, solo en el
  catálogo, que llega al robot con su primera mission (decisión 134). Site de la flota (`site:` en
  `fleet.yaml`, selector en la cabecera, decisión 129): un robot cuyo mapa
  activo es de otro site no recibe orders. En Sincronización, sobrantes y «Retirar de la flota» con el número
  reservado (`fm/adapters/mir/remove.py`, decisiones 105–106). Traer al catálogo lo cambiado o hecho en la web de un
  robot, con GUID del proyecto (decisión 177). Un solo FM
  por broker (decisión 107). Pestaña **Guía** (decisión 109): paso a paso
  de cada proceso de administración; **todo cambio en el flujo de otra
  pestaña actualiza la Guía en el mismo cambio**. Menú lateral único por
  grupos y pestaña **Catálogo** (decisión 175, 2026-11-04), con lista y ficha de
  cada recurso y un único «Quitar…» (decisión 182); Sincronización a varios robots a la vez (183).
  **Herramientas** (`fm/tools.py`, decisión 184): `tools:` y `tool_changer` en `fleet.yaml`,
  la montada la lee el driver (MiR: registro PLC); el asignador elige quien la lleva o puede ponérsela.
  Se editan en Configuración → Herramientas (decisión 195). Soporte de cambio compartido en una mesa:
  `count` por herramienta y, sin unidad libre, la order espera (decisión 196). Una order puede
  valer con varias (`garra=dh,vgc10`, decisión 211) y cada tipo de tarea puede decir con cuáles
  se hace (`actions.<tipo>.tools`, decisión 212); la mission recibe siempre el código de una.
  La mission necesita una variable para la herramienta (Guía). Pestaña **Robots**
  (decisiones 110–112, 2026-10-23): lo propio de cada marca llega en
  `state.information[]` con los `I_*` de `fm/vda5050/state.py`; los robots
  siguen siendo `mir-1`/`mir-2` y la UI enseña su nombre (Dejavu, Toretto). Lo abierto, ordenado, al final de
  `docs/avance.md` ("Pendiente"; los `#N` son identificadores fijos).
- **OMRON** (2026-11-20, `docs/plan-omron.md`, decisiones 197–207, #43–#44):
  **driver `omron`** (`fm/adapters/omron/`, ARCL): goals de la cola,
  macros y macro templates con parámetros (bloque `omron:` en la action
  del catálogo; clave ARCL en `.env`, `OMRON_PASSWORD`). Probado con un LD
  real de otro centro desde un FM de prueba (broker y web aparte), que
  solo se tiene a ratos: moverlo requiere permiso. Sin él, el **OMRON LD
  digital** (`python -m simuladores.omron`, servidor ARCL en el 7171 que
  contesta como el real, README con lo visto y lo supuesto). Telemetría
  por la API MQTT del robot (8883, `fm/adapters/omron/mqtt.py`) si hay
  `OMRON_MQTT_PASSWORD`; las órdenes, siempre por ARCL (decisión 207).
  Tras reiniciar el FM retoma los trabajos de la cola (no las macros, sin
  id; decisión 214); el digital simula `gotoPoint` y `MacroTask` (215).
- **Recogida de pedidos con brazo** (#46, `clientes/almacen/docs/plan.md`,
  decisiones 217–223): orders de varios nodos, un paso por action en el
  mismo robot (fase 2a, decisión 218, probada con mir-1 el 2026-12-09), y
  actions con confirmación (`confirm: {timeout_s}`, instantAction
  `confirmAction`, botón «✔ Listo» en Operación; fase 2b, decisión 223,
  probada con mir-1 y la mission `entregar`). Diseño y futuro código del
  módulo en `clientes/almacen/` (datos reales en `mirur-instalacion/almacen/`,
  decisión 224). **Fase 3, el módulo almacén**, con el alcance
  de la decisión 225 (lista de prueba en `Almacen_1`–`_4`, decisión 226,
  `prueba_estado`, sin voz ni «Listo» unificado todavía): hechos los datos,
  la traducción de pedido a order, el seguimiento por MQTT y
  `clientes/almacen/enviar_pedido.py` (decisiones 227–228); siguen la API
  HTTP y la página.
- **Vuelta a la espera** (`fm/idle.py`, decisión 136): `idle_return` en
  `fleet.yaml` (flota y por robot) y en el Configurador; tras `after_s` s
  parado, el FM lanza esa action del catálogo una vez; no ocupa al robot
  y se cancela si llega una order (`Robot.execute`). Con `zone` (decisión
  138) solo si el robot está fuera de esa zona del mapa (gancho `in_zone`
  del driver).
- **Cola de `fleet/order`** (`fm/tasks.py`, decisiones 154–165,
  `docs/plan-cola.md`): con todos los robots ocupados la order espera
  (`QUEUED`) y va al primero que quede libre, por orden de llegada
  (`Dispatcher.tick()`). En SQLite (`data/<fleet>.sqlite`, `FM_DATA`),
  detrás de `TaskStore`; al arrancar, `Dispatcher.recover()` retoma las de
  antes del reinicio (ganchos `find_job`/`adopt_job` del driver). En la
  web, bloque «Cola de tareas» en Operación (quitar; relanzar o
  descartar una en duda). Lo que falta, en #39.
- **Modo mantenimiento por robot** (`fm/maintenance.py`, decisiones
  167–170): instantActions propias `startMaintenance`/`stopMaintenance`
  (botón en Operación). Sin orders, carga ni vuelta a la espera; lo que
  tenga del FM en marcha lo termina y luego publica `operatingMode:
  SERVICE`. Se guarda en el SQLite de la cola (tabla `maintenance`).
- **Datos de la instalación fuera de este repo** (decisión 135, el repo es
  público): `fleet.yaml` y `catalog/` viven en el repo privado
  `../mirur-instalacion` (GitHub `jam90/mirur-instalacion`) y `.env` los
  señala con `FM_CONFIG` y `FM_CATALOG` (`fm.config.install_paths`). Donde
  este brief dice `config/fleet.yaml` o `catalog/`, son esos. Lo que el FM
  escribe ahí (Configurador, Crear, Sincronización) se commitea en ese
  repo. Aquí solo quedan `config/fleet.example.yaml` (lo usan los tests),
  `config/fleet-sim.yaml` y `catalog/README.md`.
- **Tests:** `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/python -m pytest -q`
  (el WSL tiene ROS Jazzy en el site-packages del sistema y sin la variable
  pytest peta al importar `lark`). Ejecutar Python siempre con
  `env -u PYTHONPATH .venv/bin/python` por el mismo motivo.
- **Arranque:** `run_fm.py` (robots reales, web en `:8050`);
  `--config config/fleet-sim.yaml` para probar sin robots; `--robot mir-2`
  para uno solo; `--web-port 0` sin web. Mosquitto local en `localhost:1883`
  (sin websockets; el 9001 y el 8080 los ocupan otros servicios del PC).
  **Un solo FM por broker** (decisión 107): si ve otro `ONLINE` en los
  `connection` retenidos, sale con código 3 (`--force` si ese ONLINE es
  antiguo). Antes de lanzar un FM de prueba, mira si el usuario tiene uno:
  `pgrep -af '^(\S*/)?python[0-9.]* .*run_fm\.py'` (anclado a `python`: un
  patrón suelto encuentra la propia shell).
- **Robots:** mir-1 `192.168.15.5`, mir-2 `192.168.15.15`; token en `.env`.
  Missions de prueba en el grupo `mirur-tknika`: `coger`, `dejar`,
  `Ir a zona de espera MIRUR`, `Simular Apertura Puerta H2DX MIRUR`
  (`target_pos`) y, solo en mir-2, `Simulacion Recogida pieza H2DX MIRUR`.
  Las definitivas ("coge 5 contactores y llévalos a la balda 3") están por
  crear en la web del MiR. Mission de carga: `Carga en estación MIRUR`
  (hasta 70 %, termina sola).
- **El mapa `suberri` y su session no se tocan nunca** (son los de
  trabajo). Las pruebas de sincronización van en **mir-2**, en la session
  `suberri_mirur` y su mapa `suberri_mirur` (decisión 74). Lo capturado
  vive en `catalog/` (decisión 75).
- **Al parar el FM desde un shell** usa `kill -INT <pid>` (Ctrl-C); un
  `pkill -f` con el patrón dentro de la misma línea de comandos se mata a sí
  mismo. Comprueba `OFFLINE` en `+/connection` retained.
- **Acceso a la web desde otros equipos:** el FM corre en WSL2 (IP interna
  `172.18.x.x`, no alcanzable desde la wifi). Pendiente de comprobar por el
  usuario (2026-09-18): si WSL está en modo `mirrored` basta con
  `http://<IP-Windows>:8050/`; si es NAT hay que hacer `netsh interface
  portproxy add v4tov4 listenport=8050 listenaddress=0.0.0.0 connectport=8050
  connectaddress=<IP-WSL>` + regla de firewall en PowerShell (admin).
- **Emisor de `fleet/order`:** es el sistema aguas arriba (no hay ningún
  otro componente entre él y el FM). Debe usar el topic
  `vda5050/v3/imperial_fleet/fleet/order` y el header
  `manufacturer: "imperial_fleet", serialNumber: "fleet"`. La carpeta
  `MIR-UR-Node-red/` del directorio padre es material de otro proyecto
  (UR + cámara), no de este repo.

---

## 1. Objetivo

Servicio Python ("Fleet Manager", FM) que gestiona una flota de **MiR250**
(2 unidades inicialmente, diseñar para N) y que:

1. **Recibe órdenes por MQTT siguiendo VDA 5050 v3.0.0** (mensajes `order`,
   `instantActions`; publica `state` y `connection`).
2. **Elige qué robot ejecuta cada misión** atendiendo únicamente a:
   - que el robot **no esté ocupado** (sin mission viva en su cola), y
   - que tenga **batería suficiente** (≥ `battery_min`, configurable).
3. **Manda al robot a cargar automáticamente** cuando su batería baja del
   **20 %** (`battery_floor`, configurable).
4. Traduce cada orden a una **mission ya creada en la web del MiR** (Blockly),
   pasándole parámetros (positions, valores numéricos) vía REST.

### Lo que NO hace (alcance v1, no lo implementes salvo que te lo pidan)

- Coordinación de tráfico entre robots (se evitan con su propio LIDAR).
- ~~Cola interna de órdenes~~ — **cambiado el 2026-10-30** (decisión 154):
  `fleet/order` tiene cola en el FM (`docs/plan-cola.md`). Lo que ningún
  robot podrá hacer nunca se sigue rechazando con motivo.
- Navegación por grafo `nodes`/`edges` del VDA 5050: el MiR navega solo con sus
  missions. Cada nodo de la order es un punto lógico con sus `actions`, y
  cada action, una mission (decisión 218: varios nodos, en orden).
- Cambio de herramienta, catálogo de piezas, PLC (eso era del proyecto anterior).
- Persistencia: el estado vive en RAM y en el robot. Excepciones: la cola de
  `fleet/order`, en SQLite (decisión 160, `docs/plan-cola.md`), y qué robots
  están en mantenimiento, en el mismo fichero (decisión 170).
- `factsheet` / `visualization` VDA 5050 (opcionales, se añaden si se piden).

---

## 2. Stack y dependencias

- Python **≥ 3.11**, venv propio.
- `paho-mqtt>=2.0` (usar `CallbackAPIVersion.VERSION2`), `requests>=2.31`,
  `PyYAML>=6.0`, `python-dotenv>=1.0`.
- Para tests: `pytest`; para validar VDA 5050: `jsonschema` (§10).
- Broker de desarrollo: Mosquitto local sin auth (`localhost:1883`).
  Herramientas: `mosquitto_sub -t 'vda5050/#' -v`, `mosquitto_pub`.

---

## 3. Red y credenciales MiR250

| Concepto | Valor |
|---|---|
| Base URL REST | `http://<ip>/api/v2.0.0/` |
| Headers | `Content-Type: application/json`, `Accept-Language: en_US`, `Authorization: Basic <token>` |
| Token | `base64("distributor:" + sha256_hex(<password>))` — o copiarlo de la web del MiR: Help → API → Authorize |
| IPs | Las dará el usuario. En el proyecto anterior: `192.168.15.5` y `192.168.15.15`. **Preguntar.** |

`.env.example`:

```ini
MIR_AUTH=Basic <token_base64>
MQTT_HOST=localhost
MQTT_PORT=1883
```

Un único token vale para todos los MiR si comparten password (caso habitual).
Si no, permitir `MIR_AUTH_<serial>` como override.

---

## 4. Arquitectura

> Actualizado el 2026-09-17 tras la refactorización a drivers enchufables
> (`docs/plan-drivers.md`, decisiones 22–33 de `docs/avance.md`). El core no
> sabe nada de MiR: cada marca es un driver en `fm/adapters/<marca>/`.

```
                         MQTT (Mosquitto)
  Sistema aguas arriba ──────────────────────────► vda5050/v3/imperial_fleet/fleet/order
  (ERP/MES/SCADA/UI)   ◄────────────────────────── vda5050/v3/imperial_fleet/fleet/order_response
                       ◄────────────────────────── vda5050/v3/<manufacturer>/<serial>/state (1 Hz)
                       ◄────────────────────────── vda5050/v3/<manufacturer>/<serial>/connection (retained)
                       ──────────────────────────► vda5050/v3/<manufacturer>/<serial>/order
                       ──────────────────────────► vda5050/v3/<manufacturer>/<serial>/instantActions
                                    │
                             ┌──────▼───────┐
                             │ Fleet Manager│  bucle 1 Hz por robot:
                             │   core       │  driver.poll() → Telemetry → state VDA
                             └──┬────────┬──┘  driver.job_status() → actionStates
                     RobotDriver│        │RobotDriver   (Protocol, fm/adapters/base.py)
                          ┌─────▼──┐  ┌──▼─────┐
                          │MirDriver│ │SimDriver│ ...  (una carpeta por marca)
                          └────┬───┘  └────────┘
                          REST │
                          ┌────▼───┐
                          │ MiR250 │
                          └────────┘
```

Frontera core ↔ marca (`fm/adapters/base.py`): el core solo ve `Telemetry`
(snapshot normalizado), `Job` (lo que el driver ejecutará para una `Action`)
y `JobStatus` (= `actionStatus` VDA). Un driver implementa `connect`, `poll`,
`translate`, `execute`, `job_status`, `cancel`, `charge_job`, `extra_state`.
`tests/adapters/test_contract.py` es la definición ejecutable del contrato.

### Estructura de código (real)

```
fleet-manager-mirur/
├── CLAUDE.md                      ← este brief
├── README.md                      ← contrato de integración y guía de uso
├── run_fm.py                      ← punto de entrada (args: --period, --robot, --config)
├── config/fleet.yaml              ← flota real; config/fleet-sim.yaml ← flota simulada
├── docs/avance.md                 ← bitácora de decisiones; docs/plan-drivers.md ← plan drivers
├── scripts/                       ← utilidades de prueba (§12); son herramientas MiR
├── tests/                         ← pytest sin red; tests/adapters/ ← drivers y contrato
└── fm/
    ├── config.py                  ← .env + fleet.yaml → parte GENÉRICA (driver, battery_min, action_types, raw)
    ├── config_edit.py             ← configurador: edita solo el valor en el texto de fleet.yaml + valida + .bak
    ├── reload.py                  ← aplicar config en caliente entre ticks (Reloader, restart_reasons)
    ├── robot.py                   ← Robot = driver + OrderTracker + última Telemetry
    ├── orders.py                  ← pick_action, OrderTracker (ciclo orderUpdateId, job_status → actionStates)
    ├── assigner.py                ← función pura: actionType + snapshots → robot | rechazo
    ├── fleet.py                   ← Dispatcher: <serial>/order, fleet/order → order_response
    ├── mqtt_bus.py                ← paho: publish, LWT por robot, inbox; manufacturer por serial
    ├── mir_client.py              ← shim → adapters/mir/client.py (lo usan scripts/)
    ├── adapters/
    │   ├── __init__.py            ← registro DRIVERS + make_driver()
    │   ├── base.py                ← Telemetry, Job, JobStatus, RobotDriver (Protocol)
    │   ├── omron/                 ← client.py (ARCL por socket), driver.py
    │   ├── mir/                   ← client.py (REST), translate.py (puro), driver.py, config.py,
    │   │                            sync.py (catálogo/despliegue), create.py (pestaña Crear),
    │   │                            remove.py (quitar de un robot, retirar de la flota)
    │   └── sim/                   ← driver simulado sin hardware
    └── vda5050/
        ├── header.py              ← topic ≡ header (§5.1), timestamp, headerId
        ├── state.py               ← dataclasses State, Error, Info…; errorTypes
        ├── state_builder.py       ← StateOverlay + to_vda_state(header, Telemetry, overlay)
        ├── order.py               ← dataclasses Order, Node, Action; parse_order
        └── schemas.py             ← validación contra los JSON Schema oficiales
```

Principios:

- **El core no importa ninguna marca.** `grep -rn "mir" fm/*.py fm/vda5050`
  debe seguir sin resultados (salvo el shim `mir_client.py`). Lo que una
  marca necesita saber va en `fm/adapters/<marca>/`; lo que el core necesita
  de cualquier marca va en `fm/adapters/base.py`.
- **Traducción pura y testeable.** `adapters/mir/translate.py`,
  `vda5050/state_builder.py` y `assigner.py` no hacen I/O; reciben índices
  precalculados y snapshots.
- **Un hilo principal** con bucle a 1 Hz; paho solo encola en `bus.inbox`
  desde su hilo y el principal drena al inicio de cada tick (decisión 14).
  La única otra concurrencia es `Robot.poll()` (red de UN robot) en un hilo
  por robot, con espera acotada (decisión 42): el hilo solo toca el estado de
  su robot, y el principal no despacha orders a un robot cuyo poll no ha
  vuelto (está inalcanzable → `last_telemetry = None` → rechazo sin red).
  Sin locks.
- **Fallos de red tolerantes:** `driver.poll()`/`connect()`/`job_status()`
  nunca lanzan; devuelven None/False y el core reintenta al tick siguiente
  publicando `state` con `ROBOT_UNREACHABLE`.

---

## 5. Contrato MQTT — VDA 5050 v3.0.0

Convención de topics del estándar: `<interfaceName>/<majorVersion>/<manufacturer>/<serialNumber>/<topic>`

- `interfaceName = "vda5050"`, `majorVersion = "v3"`.
- `manufacturer` = **el del robot** (§6.2 de la norma): lo declara su driver
  (`MiR`, `SIM`, …) o se fuerza con `robots.<serial>.manufacturer`
  (decisión 30). El FM se suscribe a `vda5050/v3/+/+/order` e ignora pares
  `(manufacturer, serial)` que no estén configurados.
- `serialNumber` = nombre lógico del robot en `fleet.yaml` (`mir-1`, `mir-2`).
- Pseudo-serial **`fleet`** para el topic de asignación (extensión propia, no VDA).
  Como `fleet` no es un robot, su segmento `manufacturer` es el nombre de
  flota `mqtt.fleet_manufacturer` = **`imperial_fleet`**.

| Topic | Sentido | QoS | Retained |
|---|---|---|---|
| `vda5050/v3/MiR/<serial>/state` | FM → bus | 0 | no |
| `vda5050/v3/MiR/<serial>/connection` | FM → bus | 1 | **sí** + Last Will |
| `vda5050/v3/MiR/<serial>/order` | bus → FM | 1 | no |
| `vda5050/v3/MiR/<serial>/instantActions` | bus → FM | 1 | no |
| `vda5050/v3/imperial_fleet/fleet/order` | bus → FM | 1 | no |
| `vda5050/v3/imperial_fleet/fleet/order_response` | FM → bus | 1 | no |
| `vda5050/v3/imperial_fleet/fleet/queue` | FM → bus | 1 | **sí** |
| `vda5050/v3/imperial_fleet/fleet/instantActions` | bus → FM | 1 | no |

### 5.1. Header común (todos los mensajes)

```json
{ "headerId": 1, "timestamp": "2026-09-16T10:30:00.123Z",
  "version": "3.0.0", "manufacturer": "MiR", "serialNumber": "mir-1" }
```

- **Topic ≡ header, siempre.** `manufacturer` y `serialNumber` del payload
  deben coincidir carácter a carácter con los segmentos del topic
  (`vda5050/v3/<manufacturer>/<serialNumber>/…`). Para los topics `fleet/*`
  el header es `manufacturer: "MiR", serialNumber: "fleet"` — nada de
  inventar otro fabricante para el robot virtual. El FM **valida esto en
  todo mensaje entrante** (`order`, `instantActions`, `fleet/order`) y rechaza
  con `validationError` si no cuadra; y lo cumple en todo lo que publica
  (`state`, `connection`, `order_response`). Centralizar en `vda5050/header.py`.
  (En el FM anterior los scripts de prueba enviaban `manufacturer:
  "FleetMaster"` y el servicio no lo comprobaba — es el tipo de bug sutil que
  aparece el día que alguien filtra por header en vez de por topic.)
- `serialNumber` **nunca vacío ni ausente**, tampoco en respuestas de rechazo:
  es campo obligatorio del header.
- `headerId`: entero **monótono por topic y por robot**, arranca en 1 en cada
  arranque del FM. Con `try/except` no interrumpir el contador.
- `timestamp`: ISO 8601 UTC con milisegundos y sufijo `Z`:
  `datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00","Z")`.

### 5.2. `state` (FM → bus, 1 Hz por robot)

Nombres **v3** (cambian respecto a v2): `mobileRobotPosition` (antes
`agvPosition`), `powerSupply` (antes `batteryState`).

```json
{
  "headerId": 742, "timestamp": "…", "version": "3.0.0",
  "manufacturer": "MiR", "serialNumber": "mir-2",
  "orderId": "fleet-250ef207", "orderUpdateId": 0,
  "lastNodeId": "", "lastNodeSequenceId": 0,
  "driving": true, "paused": false, "newBaseRequest": false,
  "operatingMode": "AUTOMATIC",
  "mobileRobotPosition": { "x": 29.80, "y": 7.96, "theta": -0.014,
                           "mapId": "<map-guid>", "localized": true },
  "powerSupply": { "stateOfCharge": 54.9, "charging": false },
  "nodeStates": [], "edgeStates": [],
  "actionStates": [ { "actionId": "act-1", "actionType": "ir_a", "actionStatus": "RUNNING" } ],
  "instantActionStates": [], "zoneActionStates": [],
  "errors": [], "information": [ { "infoType": "MISSION", "infoLevel": "INFO",
                                   "infoDescription": "Ir a H2D1" } ],
  "maps": [], "zoneSets": [], "zoneRequests": [], "edgeRequests": []
}
```

Mapeo desde `GET /status` del MiR:

| MiR `/status` | VDA `state` |
|---|---|
| `state_id` 3 Ready / 4 Pause / 5 Executing / 11 Manual / 12 Error | `driving = (5)`, `paused = (4)`, `operatingMode = MANUAL si 11`, `errors[]` si 12 |
| `mode_key_state` (llave física) `auto` / `manual` / `idle` (neutra) | `operatingMode` `AUTOMATIC` / `MANUAL` / `INTERVENED`; si no es `auto`, no acepta orders (decisiones 58–59). Girar la llave **no** pone `state_id = 11` (ese es el joystick de la web) |
| `position.{x,y,orientation}` (orientation en **grados**) | `mobileRobotPosition` con `theta` en **radianes** `[-π, π]` |
| `battery_percentage` | `powerSupply.stateOfCharge` |
| `map_id` | `mobileRobotPosition.mapId` (GUID distinto por robot) |
| `mission_text` | `information[]` |
| `errors[]` del MiR | `errors[]` con `errorType = code`, `errorLevel = "URGENT"` |

`powerSupply.charging`: el proyecto anterior lo dejó siempre `false`. Aquí es
importante (auto-carga). Determínalo así, en este orden de preferencia:
(a) la mission de carga posteada por el FM está `Executing`; (b) `/status`
del MiR: campo `battery_time_remaining` creciendo / `mode_id`; (c) probar
con robot real en el dock y anotar en `docs/avance.md` qué campo lo delata.
Marca `charging` como pendiente de validación hasta hacerlo.

`actionStates[].actionStatus` ∈ `WAITING | INITIALIZING | RUNNING | PAUSED |
FINISHED | FAILED`. Granularidad gruesa: la mission MiR no da estado por
acción, así que toda la order comparte fase (RUNNING mientras `Executing`,
FINISHED con `Done`, FAILED con `Aborted`/`Cancelled`).

### 5.3. `connection` (FM → bus, retained, con Last Will)

```json
{ "headerId": 1, "timestamp": "…", "version": "3.0.0", "manufacturer": "MiR",
  "serialNumber": "mir-2", "connectionState": "ONLINE" }
```

- `will_set(...)` con `CONNECTION_BROKEN` **antes** de `connect()`, QoS 1, retained.
- Al conectar: publicar `ONLINE`. Al cerrar limpio (Ctrl-C / SIGTERM): `OFFLINE`.
- Refleja FM ↔ broker, **no** FM ↔ MiR. Una caída REST va a `state.errors`.

### 5.4. `order` (bus → FM) — subset aceptado

```json
{
  "headerId": 1, "timestamp": "…", "version": "3.0.0",
  "manufacturer": "MiR", "serialNumber": "mir-2",
  "orderId": "ord-abc123", "orderUpdateId": 0,
  "nodes": [
    { "nodeId": "H2D1", "sequenceId": 0, "released": true,
      "actions": [
        { "actionType": "ir_a", "actionId": "act-1", "blockingType": "HARD",
          "actionParameters": [ { "key": "target_pos", "value": "H2D1-VL" } ] }
      ] }
  ],
  "edges": []
}
```

Reglas (§6.1.4 del estándar, obligatorias para poder decir "cumple VDA 5050"):

- **Header ≡ topic** (§5.1): `serialNumber` debe ser el del topic → si no, `validationError`.
- **Idempotencia:** mismo `(orderId, orderUpdateId)` que el activo → descartar en silencio.
- **Regresión:** mismo `orderId` con `orderUpdateId` menor → `validationError` en `state.errors`.
- **Actualización:** mismo `orderId` con `orderUpdateId` mayor → aceptar y reemplazar
  (v1: solo validar el caso `orderUpdateId = 0`; documentar el resto como no probado).
- **Nueva order con otro `orderId` mientras hay una activa:** el estándar lo
  permite si la anterior ha terminado; si sigue viva, rechazar con `orderError`
  (aquí no hay "cola" por robot).
- ~~Solo se ejecuta la primera action del primer nodo `released`~~ —
  **cambiado el 2026-12-09** (decisión 218, #46 fase 2a): cada action de
  cada nodo es un paso (una mission), y se hacen en orden en el mismo robot,
  que sigue ocupado hasta el último. Se traducen todos al aceptar; si un paso
  falla o se cancela, la order termina ahí. Una sola herramienta para toda la
  order. Ver README («`order` aceptada»).
- Una action del catálogo con `confirm: {timeout_s}` (decisión 223, #46 fase
  2b) no termina con su mission: sigue `RUNNING` y el robot ocupado hasta
  `confirmAction` (§5.5) o el plazo, que la da por hecha. Lo lleva el FM y
  se guarda en la cola.
- `actionType` no mapeado para ese robot → `noRouteError`.
- Parámetro obligatorio ausente → `validationError`.

### 5.5. `instantActions` (bus → FM)

> Implementado el 2026-09-18 (`fm/instant.py`), probado con mir-2 real. El
> `Protocol` gana `pause()`/`resume()`; `cancelOrder` usa `driver.cancel()`.

```json
{ "headerId": 1, "timestamp": "…", "version": "3.0.0", "manufacturer": "MiR",
  "serialNumber": "mir-2",
  "actions": [ { "actionType": "cancelOrder", "actionId": "ia-1",
                 "blockingType": "HARD", "actionParameters": [] } ] }
```

| `actionType` (slug literal VDA) | MiR REST |
|---|---|
| `startPause` | `PUT /status {"state_id": 4}` |
| `stopPause` | `PUT /status {"state_id": 3}` |
| `cancelOrder` | `DELETE /mission_queue/<queue_id>` de la order activa + cerrar estado interno con `orderError` en `state.errors` |
| `stateRequest` | publicar un `state` inmediatamente (fuera del tick) |
| `factsheetRequest` | republica el `factsheet` retained (implementado 2026-09-18, `fm/vda5050/factsheet.py`) |
| `confirmAction` (propia) | da por buena la action que espera confirmación (`actionId` opcional; decisión 223) |

Publicar el resultado en `state.instantActionStates[]` (`actionStatus`
FINISHED/FAILED). `cancelOrder` sin order activa → FAILED + log, no-op.

### 5.6. `fleet/order` (bus → FM) — **topic principal**

Mismo esquema que §5.4 con header `manufacturer: "imperial_fleet", serialNumber: "fleet"`
(coherente con el topic, §5.1). El FM elige robot (§6), postea la mission y
**reescribe `state.orderId`** del robot elegido.

### 5.7. `fleet/order_response` (FM → bus) — veredicto del asignador

El emisor es el robot virtual `fleet`, así que el header lleva
`serialNumber: "fleet"` **en ambos casos**; el robot elegido va en un campo
propio `assignedSerial` (no se reutiliza `serialNumber` del header para eso).

```json
{ "headerId": 12, "timestamp": "…", "version": "3.0.0",
  "manufacturer": "imperial_fleet", "serialNumber": "fleet",
  "orderId": "fleet-dc09ef50", "orderUpdateId": 0,
  "status": "ASSIGNED", "assignedSerial": "mir-2", "description": "asignado a mir-2" }
```

```json
{ "headerId": 13, "timestamp": "…", "version": "3.0.0",
  "manufacturer": "imperial_fleet", "serialNumber": "fleet",
  "orderId": "fleet-9001", "orderUpdateId": 0,
  "status": "REJECTED", "errorType": "orderError",
  "errorDescription": "ningún robot puede atender la order: mir-1: ocupado; mir-2: batería 17.0% < 20%" }
```

Con la cola (decisión 154) hay más estados, y una order puede recibir
varios: `QUEUED` (con `queuePosition`) y más tarde `ASSIGNED`; `FAILED`,
`CANCELLED`, `EXPIRED` y `CANCEL_FAILED`. Una `fleet/order` repetida no se
ejecuta otra vez y recibe su estado actual (`FINISHED` si ya terminó;
decisión 179). Tabla completa y `fleet/queue`
en `docs/plan-cola.md` §3.

Separación importante: `order_response` es el **ACK/rechazo** del
asignador. Los errores de **ejecución** posteriores (mission `Aborted`) van a
`state.errors[]` del robot con `errorReferences: [{referenceKey: "orderId", …}]`.

### 5.8. Tipos de error VDA 5050 que emite el FM

| `errorType` | Cuándo |
|---|---|
| `validationError` | JSON malformado, header ≠ topic, `orderUpdateId` regresivo, parámetro obligatorio ausente, `actionId` repetido, más de 32 nodos u 8 actions por nodo |
| `noRouteError` | `actionType` no mapeado, position inexistente o fuera de allowlist |
| `orderError` | asignador sin candidatos (ocupado/batería), mission `Aborted`/`Cancelled`, `cancelOrder` aplicado |

---

## 6. Asignador (`assigner.py`) — función pura

Entrada: `Order`, `dict[serial → RobotSnapshot(serial, battery, busy, charging, position)]`,
`FleetConfig`. Salida: `AssignResult(serial | None, reason, error_type, rejections)`.

Filtros en orden, para cada robot (iterar `sorted(serials)`):

1. Soporta el `actionType` (existe en `robots.<serial>.actions` de `fleet.yaml`) — si no, descarte.
2. `battery ≥ battery_min` del robot — si no, descarte con `"batería X% < mínimo Y%"`.
3. No `busy` — si no, descarte `"ocupado"`. **`busy` = tiene una mission viva
   posteada por el FM (order o carga) en `Pending`/`Executing`.**
4. (Opcional, flag `prefer_not_charging`) si está cargando y hay otro
   candidato libre, preferir el otro.

Ranking entre supervivientes: **mayor batería primero**, desempate alfabético.
Deja un hueco claro (comentario + parámetro `position`) para sustituirlo por
"menor distancia al destino" más adelante.

Sin candidatos → `serial=None, error_type="orderError"`, `reason` con el
detalle por robot (se publica tal cual en `errorDescription`).

**Histéresis batería:** `battery_min` (aceptar trabajo) debe ser **mayor** que
`battery_floor` (ir a cargar), p.ej. 25 % vs 20 %, para que un robot recién
salido del suelo no reciba trabajo y vuelva a caer inmediatamente. Documentarlo
en `fleet.yaml`.

---

## 7. Auto-carga (`charge.py`)

> Implementado el 2026-09-18 como `fm/charge.py::ChargeGuard(serial, cfg)`,
> genérico sobre el driver: `tick(driver, telemetry)` cada tick, `active`
> (cuenta como busy), `charging`, `decorate(overlay)`. El job lo da
> `driver.charge_job()`; en MiR es `drivers.mir.charge_mission`. La mission
> real `Carga en estación MIRUR` carga hasta el 70 % (`charge_until_new_mission:
> false`) y sale del dock: sin riesgo de deadlock. Lo de abajo es el diseño
> original en términos REST; la semántica se mantiene.

Independiente del bus MQTT — es un mínimo de seguridad local que se evalúa
**en cada tick**, después de leer `/status`:

```python
@dataclass
class ChargeGuard:
    mission_guid: str | None      # GUID de la mission de carga EN ESTE robot; None = desactivado
    floor: float                  # % (20 por defecto)
    priority: int = 10            # prioridad alta en mission_queue
    active_queue_id: int | None = None   # latch: carga posteada y viva
    cooldown_until: float = 0.0   # evita re-postear en bucle si aborta
```

Lógica de `enforce_battery_floor(serial, client, soc, guard)`:

1. Si `active_queue_id` no es `None`: `GET /mission_queue/<id>`.
   `Pending`/`Executing` → return (sigue viva). `Done`/`Aborted`/`Cancelled` →
   liberar latch (y si fue `Aborted`, poner cooldown de ~60 s).
2. Si `soc ≥ floor` → return.
3. Si en cooldown → return.
4. `POST /mission_queue {mission_id, priority}` **sin parámetros** (el dock va
   embebido en la mission). Guardar `active_queue_id`.

Decisiones que ya están tomadas (no re-discutir):

- **No aborta nada.** Si el robot está ejecutando una order, la carga se encola
  detrás y arranca al terminar. El filtro `battery_min` del asignador impide
  que le entren orders nuevas mientras tanto.
- La mission de carga **cuenta como `busy`** para el asignador mientras esté viva.
- Mientras hay carga del FM activa, `state.information[]` lleva
  `{infoType: "AUTO_CHARGE", infoLevel: "INFO", …}`.
- Umbral único a nivel flota (`auto_charge.battery_floor`); si algún día hace
  falta por robot, mover a `capabilities`.

**Trampa a evitar (deadlock de carga):** la action *Charging* de MiR se puede
configurar "cargar hasta que llegue una nueva mission". Con ese modo la mission
**nunca pasa a `Done`**, el FM la ve `Executing` → `busy` → nunca le asigna
nada → nunca sale del dock. Solución: crear la mission de carga en la web del
MiR con **porcentaje objetivo** (p.ej. 80 %) o **tiempo mínimo**, para que
termine `Done` sola. Alternativa (si el usuario prefiere el modo "hasta nueva
mission"): tratar como no-busy a un robot cuya única mission viva es la de
carga y `soc ≥ battery_resume` (p.ej. 60 %) — postear una order entonces saca
al robot del dock. Elegir una y anotarlo en `docs/avance.md`.

---

## 8. `config/fleet.yaml`

> Formato vigente desde 2026-10-14 (catálogo de actions, decisión 92). Cada
> action se define una vez en `actions:` de la raíz y cada robot lista las
> que tiene habilitadas; no hay sobrescrituras por robot. El core solo lee
> `driver`, `manufacturer`, `battery_min` y esa lista; copia a
> `raw["actions"]` la definición de cada action habilitada, y el driver
> valida eso y el resto del bloque (`fm/adapters/<driver>/config.py`)
> fusionado con `drivers.<driver>`. Formatos anteriores (definiciones dentro
> de cada robot; `mission_group`, `positions_allowlist`,
> `auto_charge.mission`, `mqtt.manufacturer` en la raíz) → error al arrancar
> con la pista de cómo migrar.

```yaml
mqtt:
  fleet_manufacturer: imperial_fleet   # segmento <manufacturer> de fleet/*

auto_charge:                       # genérico: umbrales
  battery_floor: 20                # % — por debajo se encola la carga
  priority: 10
  abort_cooldown_s: 60

drivers:                           # defaults por marca
  mir:
    mission_group: "mirur-tknika"
    charge_mission: "Carga en estación"   # nombre EXACTO de la mission de carga (sin parámetros)
    # positions_allowlist: [H2D1-VL]     # opcional; si se omite, cualquier position del robot

actions:                           # catálogo: cada actionType UNA vez para toda la flota
  ir_a:
    mission: "Ir a posición"               # GUID del catálogo o nombre en la web del MiR
    position_inputs: [target_pos]          # inputs cuyo valor es un NOMBRE de position → GUID
  transporte:
    mission: "Transporte A→B"
    position_inputs: [origen, destino]
    required_inputs: [tipo_carga]          # obligatorio; ausente → validationError

robots:
  mir-1:
    driver: mir                    # por defecto "mir"
    host: 192.168.15.5             # o MIR_HOST_MIR_1 en .env
    battery_min: 25                # % mínimo para aceptar orders (> battery_floor)
    actions: [ir_a, transporte]    # habilitadas: nombres del catálogo
  mir-2:
    host: 192.168.15.15
    battery_min: 25
    actions: [ir_a]
  sim-1:                           # opcional: robot simulado (fm/adapters/sim)
    driver: sim
    battery: 90
    actions: [ir_a]                # el driver sim ignora la definición
```

Semántica de cada `action` del catálogo (driver `mir`):

- `mission`: GUID del catálogo (`imperialfleet-mission000-…`, común a la
  flota sincronizada; así está `config/fleet.yaml` desde el 2026-10-13,
  decisión 87) o nombre lógico, que al arranque se resuelve a GUID **por
  robot** (`GET /missions`, buscar por `name`). Si no existe en un robot: warning al
  arranque y `noRouteError` en runtime — el FM **arranca igual**.
- `position_inputs`: `actionParameters` cuya `value` es un nombre de position;
  se resuelve a GUID por robot (`GET /positions`). Falta → `validationError`;
  no existe / fuera de allowlist → `noRouteError`.
- `required_inputs`: se reenvían tal cual pero su ausencia es `validationError`
  (`0`/falsy es válido; solo cuenta ausente que la `key` no venga).
- `number_inputs` (2026-10-07): obligatorios y numéricos; `"5"` → `5` antes
  de postear (no numérico → `validationError`). Ej.: `n_piezas_pedidas` →
  registro PLC 22 en la mission `MIRUR-prueba-parámetros`. Forma con rango
  `{n: {min, max, step}}` → validación + deslizador en la UI.
- `positions_allowlist` por action (2026-10-07): restringe los
  `position_inputs` de esa action (se suma a la del robot). Ej.:
  `prueba_parametros_v2` solo admite `Deshecho`, `Montaje`, `Area_calidad`.
- El resto de `actionParameters` se pasan tal cual **si la mission expone ese
  `input_name`**; si no, se ignoran en silencio (compatibilidad hacia delante).

---

## 9. Cliente REST MiR250 — endpoints y gotchas (¡leer!)

Endpoints necesarios:

| Método | Path | Uso |
|---|---|---|
| GET | `status` | telemetría (`state_id`, `battery_percentage`, `position`, `map_id`, `mission_text`, `errors`) |
| PUT | `status` | `{"state_id": 3\|4}` reanudar / pausar |
| GET | `missions` | `[{guid, name, url}]` → índice nombre → GUID |
| GET | `missions/<guid>/actions` | parámetros de la mission: `parameters[].input_name` |
| GET | `positions` | `[{guid, name, type_id, …}]` → índice nombre → GUID |
| POST | `mission_queue` | `{"mission_id": guid, "priority": n, "parameters": [...]}` → devuelve `{id, state, …}` |
| GET | `mission_queue/<id>` | `state` ∈ `Pending \| Executing \| Done \| Aborted \| Cancelled` |
| DELETE | `mission_queue/<id>` | aborta esa entrada (queda `Aborted`) |

Gotchas verificados contra robots reales en el proyecto anterior:

1. **Parámetros de `POST /mission_queue`:** cada uno es
   `{"id": "<input_name>", "value": ...}` donde `id` es el **`input_name` de
   Blockly** (lo que ve el usuario, p.ej. `target_pos`), **NO** el `id`/schema
   interno de la action (p.ej. `position`). Con el interno el MiR devuelve
   `400 invalid_input_data / parameter_input_name_not_valid`. Usa
   `missions/<guid>/actions` solo para **verificar que el `input_name` existe**.
2. **GUIDs distintos por robot** para missions, positions, mission_groups,
   mapas y sessions aunque el nombre sea idéntico. Índices por robot,
   siempre. *En curso (2026-10-13):* al crear un recurso por API el GUID
   se puede elegir (exactamente 36 caracteres, de cualquier tipo; probado
   con sessions). El estándar `imperialfleet-<tipo>-<inst>-<padre>-<número>`
   está en `docs/plan-admin.md` §4. Mientras no esté desplegado, la regla
   sigue siendo resolver por nombre.
3. **Positions con nombre duplicado** (p.ej. dos `Charging station` con
   `type_id` 20 y 21): al indexar, quedarse con la primera y avisar por log.
4. **Filtrar missions por grupo:** `GET /mission_groups/<guid>/missions`.
   `/missions?group_id=` no filtra, y `/missions` no trae `group_id`.
5. **Errores 4xx:** el MiR explica el motivo en el body JSON (`message`,
   `field_errors`). `raise_for_status()` lo tira: captura `r.json()`/`r.text`
   y mételo en el mensaje de la excepción para que llegue al log y a
   `state.errors`.
6. **`orientation` viene en grados**; VDA quiere radianes.
7. **Prioridad en `mission_queue`:** valor mayor entra más arriba en la cola.
8. **Timeouts:** `requests` con `timeout=5`; sin backoff exponencial en v1
   (basta con reintentar al tick siguiente y loguear).
9. **Token Basic:** `base64("distributor:" + sha256_hex(password))`. No
   inventarlo: pedirlo al usuario o copiarlo de la web del MiR.
10. **Missions y positions se crean en la web del MiR**, no por API. El FM solo
    las referencia por nombre.
11. **`description` de `POST /mission_queue`** (verificado 2026-10-30): el MiR
    lo guarda y lo devuelve en `GET mission_queue/<id>` (el listado
    `GET mission_queue` solo trae `id`, `state`, `url`). El FM pone ahí la
    etiqueta de la tarea para reconocerla tras un reinicio (decisión 161).

Esqueleto mínimo del cliente (nombres a conservar):

```python
class MirClient:
    def __init__(self, host, auth, timeout=5.0):
        self.prefix = f"http://{host}/api/v2.0.0/"
        self.headers = {"Content-Type": "application/json",
                        "Accept-Language": "en_US", "Authorization": auth}
    def status_get(self) -> MirStatus: ...
    def status_put(self, state_id: int) -> dict: ...
    def missions_get(self) -> list[dict]: ...
    def missions_mission_id_actions_get(self, guid) -> list[dict]: ...
    def positions_get(self) -> list[dict]: ...
    def mission_queue_post(self, mission_guid, parameters=None, priority=0) -> dict: ...
    def mission_queue_id_get(self, queue_id) -> dict: ...
    def mission_queue_id_delete(self, queue_id) -> None: ...
    # índices cacheados al arranque
    def index_missions_by_name(self) -> dict[str, str]: ...
    def index_positions_by_name(self) -> dict[str, str]: ...
    def index_mission_params(self, mission_guid) -> set[str]: ...   # input_names
```

---

## 10. Cómo asegurar que "cumple VDA 5050"

Lo que el estándar exige y aquí es verificable:

1. **Esquema de mensajes.** Descargar los JSON Schema oficiales del repo
   `VDA5050/VDA5050` en GitHub (`json_schemas/*.schema`, rama de la v3.0.0) a
   `schemas/` y validar con `jsonschema`:
   - en tests: todo `state`/`connection`/`order_response` que genera el FM;
   - en runtime (flag `--validate`): cada `order`/`instantActions` que entra
     (rechazo con `validationError` si no valida).
   Si el PDF de la norma está disponible (`VDA5050-V3.0.0-2025-03.pdf`), los
   capítulos relevantes son: §6.3 order, §6.4 instantActions, §6.5 connection
   (Last Will), §6.6 factsheet, §7.8 state, §6.1.4 gestión de `orderUpdateId`.
2. **Topics** con la estructura `interfaceName/majorVersion/manufacturer/serialNumber/topic`,
   y **header ≡ topic** en todo mensaje, entrante y saliente (§5.1). Test
   explícito: publicar en `fleet/order` con `manufacturer: "Otro"` →
   `order_response REJECTED validationError`.
3. **`connection`** retained + Last Will `CONNECTION_BROKEN` configurado antes de conectar.
4. **`headerId`** monótono por topic; `timestamp` con formato exacto.
5. **Ciclo de vida de `orderUpdateId`** (§5.4): idempotencia, regresión, actualización.
6. **`state` con todos los campos requeridos** (aunque sean listas vacías) y
   nombres v3 (`mobileRobotPosition`, `powerSupply`).
7. **`instantActions` estándar** `startPause`, `stopPause`, `cancelOrder`,
   `stateRequest` con reflejo en `instantActionStates`.
8. **`errors[]`** con `errorType`, `errorLevel`, `errorDescription` y
   `errorReferences` apuntando al `orderId`. En v3 `errorLevel` ∈
   `WARNING | URGENT | CRITICAL | FATAL` (§7.8, p. 89 del PDF): `WARNING` = el
   robot puede seguir; `FATAL` = requiere intervención. Usa `WARNING` para
   rechazos de order y `CRITICAL`/`FATAL` para `state_id = 12` del MiR.
9. **`factsheet`** (opcional pero recomendable para "cumplimiento pleno"):
   publicar retained al arranque con `typeSpecification`, `physicalParameters`,
   `protocolFeatures.agvActions` listando los `actionType` de `fleet.yaml`.

Lo que **no** se cumple y hay que documentar en el README como limitación
conocida: navegación por grafo `nodes/edges` (el MiR navega por missions), y el
topic `fleet/order` es una extensión propia fuera del estándar.

---

## 11. Plan por hitos

Cada hito termina con: tests offline en verde, prueba manual documentada en
`docs/avance.md`, y (si toca hardware) confirmación del usuario.

- **H0 — Esqueleto.** Estructura de carpetas, `config.py` (dataclasses +
  carga YAML/.env), `mir_client.py`, `scripts/read_status.py` y
  `scripts/list_missions.py` (imprime missions con sus `input_name`s y
  positions por robot). Verificar contra los robots reales. Confirmar con el
  usuario los nombres exactos de las missions y positions y rellenar `fleet.yaml`.
- **H1 — Telemetría VDA.** `vda5050/header.py`, `adapters/mir.py::to_vda_state`,
  `vda5050/state.py`, `mqtt_publisher.py` con LWT. `run_fm.py` publicando
  `state` a 1 Hz y `connection` retained. Verificar con `mosquitto_sub`.
  Validar `state` contra el schema oficial.
- **H2 — Order dirigida.** `vda5050/order.py`, `adapters/mir.py::from_vda_order`,
  `orders.py` (estado por robot + seguimiento de `mission_queue`), `mqtt_orders.py`.
  Reglas §5.4 (incluida header ≡ topic) con tests. `scripts/send_order.py`.
  Prueba real con una mission inocua (pedir permiso).
- **H3 — Asignador de flota.** `assigner.py` (puro, con tests de todos los
  filtros y del ranking), `mqtt_fleet.py` con `order_response`.
  `scripts/send_fleet_order.py`.
- **H4 — Auto-carga.** `charge.py` + integración en el tick + `information`
  AUTO_CHARGE + resolver `powerSupply.charging`. Test offline con SoC
  simulado (35 → 18 → 17 con carga viva → Done → 80). Prueba real subiendo
  temporalmente `battery_floor` por encima del SoC actual (y revertirlo).
  Resolver el deadlock de §7 con el usuario.
- **H5 — instantActions.** `startPause`, `stopPause`, `cancelOrder`,
  `stateRequest` + `instantActionStates`. `scripts/send_instant_action.py`.
- **H6 — Cumplimiento y entrega.** Validación runtime con schemas (`--validate`),
  `factsheet` opcional, README como contrato de integración (topics, payloads,
  reglas, errores, config, smoke de integración), cierre limpio con SIGTERM.

---

## 12. Scripts de apoyo (`scripts/`)

Todos leen `.env` y `config/fleet.yaml`; todos aceptan `<serial>` como argumento.
**Los scripts construyen el header con la misma función que el servicio**
(`vda5050/header.py`), para que no puedan divergir del topic.

- `read_status.py <serial>` — `GET /status` crudo + resumen.
- `list_missions.py <serial>` — missions (nombre, GUID, `input_name`s) y positions.
- `send_order.py <serial> <actionType> key=value…` — publica `<serial>/order`.
- `send_fleet_order.py <actionType> key=value… [--then <actionType> key=value…]` — publica `fleet/order` (con `--then`, varios nodos) y espera `order_response`.
- `send_instant_action.py <serial> <actionType>` — publica `instantActions`.
- `read_vda_state.py [serial]` — `mosquitto_sub` en Python con resumen por línea.
- `test_assigner.py` — escenarios offline del asignador (también como pytest).

Formato de log (stdout), un prefijo por robot para poder filtrar:

```
2026-09-16 10:11:03,446 [mir-2] state hdr=742 pos=(29.80,7.96) bat=54.9% order=fleet-250ef207/0 errs=0
2026-09-16 10:11:05,120 [fleet] fleet/order fleet-abc → mir-2 (asignado a mir-2)
2026-09-16 10:12:40,003 [mir-1] batería 19.4% < 20% — 'Carga en estación' encolada (queue id=1283, priority=10)
```

---

## 13. Smoke de integración (para el README final)

1. `mosquitto_sub -t 'vda5050/v3/MiR/+/state' -v` → un mensaje/robot/segundo,
   `headerId` creciente, posición que cambia si se mueve el robot a mano.
2. Cliente limpio suscrito a `+/connection` recibe `ONLINE` retained al instante.
3. `fleet/order` válida → `order_response ASSIGNED` + mission en la cola del MiR elegido.
4. `fleet/order` con los dos robots ocupados → `QUEUED` con el motivo; al
   quedar uno libre, `ASSIGNED` a ese (decisión 154).
5. `fleet/order` con `manufacturer` o `serialNumber` que no cuadran con el
   topic → `REJECTED validationError`.
6. Segunda `fleet/order` idéntica (`orderId`,`orderUpdateId`) → no se ejecuta
   otra vez; `order_response` con su estado actual (decisión 179).
7. `instantActions cancelOrder` con mission `Executing` → desaparece de la cola,
   `state.errors[]` recibe `orderError` con `errorReferences.orderId`.
8. Bajar `battery_floor` por encima del SoC → una única mission de carga encolada
   con prioridad alta; no se re-postea mientras vive; `information` AUTO_CHARGE.
9. Matar el FM con `kill -9` → el broker publica `CONNECTION_BROKEN` retained.

---

## 14. Referencia: qué se hereda del proyecto anterior

Existe un FM previo (`excelencia-p6/mir250/fleet_manager/`, ~2.800 líneas)
del que este brief es destilado. Si ese código está accesible en el nuevo
entorno, **puede copiarse** `mir_adapter/client.py`, `charge.py`,
`mqtt_bridge.py`, `vda5050/*.py` casi tal cual; `assigner.py` y
`adapters/mir.py` hay que **simplificarlos** quitando herramientas
(`ToolRegistry`, `swap_missions`, `factory/tools`), catálogo `pieces`,
`piece_input`/`sumergir_input` y encadenado swap → objetivo. Si no está
accesible, este documento es suficiente para reimplementarlo.

Deuda conocida de ese FM que **no** hay que heredar (ver §5.1 y §5.7):
no validaba el header contra el topic; sus scripts de prueba enviaban
`manufacturer: "FleetMaster"`; `fleet/order` iba con `serialNumber: ""`; y
`order_response` REJECTED omitía `serialNumber` mientras ASSIGNED reutilizaba
ese campo para el robot elegido.
