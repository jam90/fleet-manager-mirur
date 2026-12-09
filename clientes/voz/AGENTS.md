# AGENTS.md — Pasarela de voz (`clientes/voz`, antes mission-manager)

Pasarela voz → misiones de robot para la flota MiR250 (proyecto de robótica de Tknika).
El usuario habla en el navegador, un servidor whisper.cpp transcribe, esta app asocia el
texto con una misión y, tras confirmar por voz o con un clic, la envía al Fleet Manager (FM).

## Flujo

```
Navegador (app/static/index.html)
  ├─ Manos libres: micro → VAD Silero (@ricky0123/vad-web, CDN) → WAV de 16 kHz por frase
  └─ Botón: MediaRecorder (webm) → pulsar para hablar
        │  POST /api/voice
        ▼
FastAPI (app/main.py) ──► whisper.cpp  POST /inference (language=es, prompt=palabra de activación + vocabulario de comandos)
        │  decide(text) en app/logic.py → {wake, command, confirm, mission, kind, actionType}
        ▼
Máquina de estados del navegador (manos libres):
  escuchando ─"tonto"→ ARMADO (8 s) ─orden→ confirmar (10 s) ─"adelante"→ enviar
  escuchando ─"tonto, coge la caja"→ confirmar ─"adelante"→ enviar
  "tonto, para" → cancela al momento la última order (sin confirmación; en la cola del FM o en su robot)
  sin palabra de activación → se ignora · orden desconocida → "no entendido"
        │  POST /api/missions/{mission}?fleet=sim|real
        ▼
REST del Fleet Manager (docs/mir-ur-api.md)  POST /api/fleet/order?wait=5, consulta /api/orders/{id}
```

## Archivos

| Ruta | Qué |
|---|---|
| `app/main.py` | Rutas: `/`, `/api/voice`, `/api/missions/{m}`, `/api/orders/{id}`, `/api/orders/{id}/cancel`, `/api/config`, `/health` |
| `app/logic.py` | `normalize`, `levenshtein`, `is_word` (activación/confirmación, distancia de edición ≤ 1 + variantes), `load_missions`, `match_mission`, `decide` |
| `app/whisper_client.py` | `transcribe()` → `/inference` de whisper; `is_healthy()` |
| `app/voice_log.py` | `save_audio`, `log_event`: cada frase (`voice`), order enviada (`order`) y cancelación (`cancel`) → `logs/voice.jsonl` + `logs/audio/` |
| `app/fm_client.py` | `send_order`, `get_order`, `cancel_order` (`POST /api/orders/{id}/cancel` del FM: cola o robot), `instant_action` (todas reciben la `base_url` del FM) |
| `app/config.py` | pydantic-settings desde `.env`; `settings.fleet_url("sim"|"real")` |
| `app/static/index.html` | Toda la UI + máquina de estados de manos libres, VAD, codificador WAV, medidores, logs de depuración `[MM]` |
| `missions.json` | Tabla de misiones: `actionType` + `words` de disparo; las entradas con `"instant": "cancelOrder"` son órdenes de parada. Se relee en cada petición; montada en solo lectura en el contenedor |
| `tests/test_logic.py` | pytest del análisis de activación / orden / confirmación / parada |
| `tests/test_cancel.py` | "parar": la ruta de cancelar delega en el FM y le pasa sus errores |
| `tests/test_voice_log.py` | pytest del registro de voz |
| `docs/mir-ur-api.md` | Enlace a la API REST del FM (`../../docs/api-rest.md`) |
| `app/interprete.py` | **Experimental, no se usa en `main.py`**: comparador fonético + LLM con vetos, construido desde `missions.json` y `vocab.json` |
| `vocab.json` | Objetos y zonas (provisionales) para el intérprete y el prompt |
| `eval/` | Benchmarks (`bench_correction`, `bench_extraction`, `bench_audio`), casos (`eval/cases/`) y generador de audio (`make_audio`); `uv sync --extra eval`, se ejecutan con `uv run python -m eval.<script>` |
| `docs/PROPUESTA_DETECCION_VOZ.md` | Cómo funciona y cómo reproducirlo, con las cifras medidas |
| `docs/decisor.md` | Diagrama del intérprete experimental |
| `TODOS.md` | Mejoras pendientes |

## Configuración (`.env`, plantilla en `.env.example`)

`WHISPER_URL`, `WHISPER_HEALTH_URL`, `WHISPER_LANGUAGE`, `WHISPER_PROMPT`, `MISSIONS_FILE`,
`FM_URL` (flota real), `FM_SIM_URL` (flota simulada), `WAKE_WORD`, `WAKE_VARIANTS` (CSV),
`CONFIRM_WORD`, `ARM_WINDOW_S`, `CONFIRM_WINDOW_S`, `APP_PORT`, `VOICE_LOG_DIR` (vacío = apagado), `VOICE_LOG_AUDIO`.
Dentro de Docker usa `host.docker.internal` para los servicios del host (whisper :8080, FM :8050/:8051).

## Comandos

```bash
uv sync                                        # venv + dependencias
uv run pytest                                  # tests de la lógica
uv run uvicorn app.main:app --reload           # ejecución local (apunta las URLs de .env a localhost)
docker compose up -d --build --force-recreate app   # desplegar cambios de código (una reconstrucción)
docker compose up -d --force-recreate app      # aplicar solo cambios de .env
docker compose logs -f app                     # transcripciones, orders, errores
```

Desde la raíz del repo, con el FM: `docker compose --profile sim --profile voz up --build fleet-sim voz`
(servicio `voz`, contenedor `fm-voz`). Los modelos se sirven desde el repo `inferencia`
(whisper en el host `:8080`, LLM en `:8001`).

`whisper-check` (compose) espera a `WHISPER_HEALTH_URL`; si whisper está caído la app no arranca.

## Reglas de seguridad

- **El FM `:8050` es la flota real: los robots se mueven de verdad.** `:8051` es la flota simulada.
  La página y todos los endpoints del FM usan `fleet=sim` por defecto. Nunca enviar orders a la
  flota real salvo que el usuario lo pida explícitamente.
- Las orders solo salen tras confirmar ("adelante" o el botón Enviar). La parada ("para") es
  inmediata a propósito.
- `logs/audio/` contiene grabaciones de voz de quien hable: está en .gitignore; nunca commitearlo ni compartirlo.
  Pon `VOICE_LOG_AUDIO=false` para guardar solo el registro de texto.

## Cómo trabajar con el usuario

- Hacer solo lo que se pide; proponer extras y esperar. Confirmar antes de cambios en varios archivos.
- Una reconstrucción de Docker por cambio, con `--force-recreate` (un `up --build` a secas dejó una vez
  el contenedor viejo en marcha). No dejar nunca builds en segundo plano, servidores de prueba ni navegadores headless en marcha.
- Matar procesos por PID, no con `pkill -f <patrón>` (coincide con la propia shell del agente).
- El usuario escribe en castellano o en inglés; responder en el idioma que use.

## Reintentos y `orderId` (pendiente, a cargo del compañero; 2026-11-06)

Hoy `app/main.py` crea un `orderId` nuevo (`mm-<8 hex>`) en **cada** llamada a `/api/missions/{m}`.
Si `POST /api/fleet/order` falla por red o por tiempo (o vuelve con 202 `PENDING`) pero el FM ya
la había aceptado, y el usuario repite la orden, salen **dos tareas**: dos robots haciendo lo mismo.

Lo que se pide a la pasarela:

- Generar el `orderId` **una vez por orden del usuario** (al confirmarla) y, ante un error de red,
  un timeout o un 202, **reintentar con ese mismo `orderId`**, no con uno nuevo.
- Para eso, el `orderId` tiene que sobrevivir al reintento: que lo genere el navegador y lo pase
  a `/api/missions/{m}`, o que la ruta lo acepte opcional (cómo, a elección del compañero).

Lo que hace el FM con un reintento (decisión 179 de `../../docs/avance.md`): **no la ejecuta otra
vez** y contesta con su estado actual: `QUEUED` (con `queuePosition`), `ASSIGNED` (con `serial`) o
`FINISHED` si ya terminó; también tras reiniciar el FM. Todo eso ya lo trata la página
(`FINAL` incluye `FINISHED`). Si terminó `FAILED`, `CANCELLED` o `EXPIRED`, el mismo `orderId`
se vuelve a lanzar.

Aparte (idea, no pedido): dos «tonto, trae esa caja» seguidos con confirmación son dos `orderId`
distintos y el FM hace **las dos** (pueden ser dos cajas de verdad: el FM no compara contenidos).
Si se quiere evitar el doble encargo por voz, es cosa de la pasarela, p. ej. preguntar «¿otra
vez?» si llega la misma misión en pocos segundos.

## Pedidos de varias piezas al almacén (pendiente, a cargo del compañero; 2026-12-04)

Lo siguiente del proyecto: «tráeme a la mesa dos diferenciales y tres tornillos». Un robot con
brazo recorre el almacén, coge cada pieza y la lleva a la mesa. El formato de pedido que propone
la pasarela se queda **tal cual**, con un único cambio en el `actionType`:

```json
{
  "actionType": "pedido",
  "orderId": "mm-a1b2c3d4",
  "params": {
    "objetos": {
      "objeto_1": {"tipo": "diferencial", "cantidad": 2},
      "objeto_2": {"tipo": "tornillo",    "cantidad": 3}
    },
    "lugar": "mesa"
  }
}
```

**Por qué no puede ir al FM como hoy.** La pasarela no traduce a VDA 5050: manda el JSON a
`POST /api/fleet/order` y es el FM quien lo convierte en una order con **un solo nodo**, cada
`params` como un `actionParameter`. Al FM le llegaría una `coger` con un parámetro `objetos` que
la mission del robot no tiene. El FM lo ignoraría y el robot haría un `coger` sin piezas. El FM no
sabe qué es una pieza ni dónde está, y no debe saberlo: quien use el FM sin brazo no tiene por qué
cargar con eso.

**Entre la pasarela y el FM va un proceso nuevo, el módulo almacén** (`clientes/almacen/`, aún sin
construir, lo hace el profesor). Tiene el catálogo de piezas, ubicaciones y destinos, convierte el
pedido en una order VDA 5050 con una parada por pieza más la entrega, la manda al FM y sigue cómo va.
Esquema de cómo encaja todo y plan completo: [`clientes/almacen/README.md`](../almacen/README.md).

Lo que se pide a la pasarela:

1. **Mandar los pedidos con piezas al módulo almacén**, no al FM: `POST {ALMACEN_URL}/pedidos` con
   el JSON de arriba. Hace falta un ajuste nuevo, `ALMACEN_URL`, en `.env` y `.env.example`. Las
   órdenes sin piezas («deja la caja», «para») siguen yendo al FM como hasta ahora.
2. **`actionType: "pedido"`**, no `coger`. Es lo que quiere la persona, y así no se confunde con la
   action `coger` del FM, que es otra cosa (una sola parada del robot). Por ahora el módulo solo
   acepta `pedido`; otro valor se rechaza con motivo.
3. **`orderId` una vez por pedido** (al confirmarlo) y el **mismo** en los reintentos, igual que en
   el apartado de arriba. El módulo lo usa como id del pedido: dos `POST` con el mismo `orderId` son
   un solo pedido.
4. **`lugar` y `tipo` con los nombres del almacén.** Tienen que ser un destino y una pieza del
   catálogo, o uno de sus sinónimos. El módulo publicará `GET {ALMACEN_URL}/catalogo` con los
   nombres y sinónimos de piezas y destinos. El diccionario de la pasarela (`vocab.json`, hoy
   inventado) debería salir de ahí, para no mantener dos listas. Si hay varias mesas, la voz tiene
   que distinguirlas («mesa 2»): `"lugar": "mesa"` a secas no basta.
5. **Leer la respuesta y decírsela a la persona.** El módulo contesta al momento:
   - si lo acepta: `pedidoId` (= el `orderId`);
   - si no: el motivo **por línea**, con la clave `objeto_N` («objeto_2: no conozco "tornilo"»), o
     del pedido entero (destino desconocido, cantidad no válida, piezas que necesitan garras
     distintas: por ahora el robot lleva una sola garra por pedido).
6. **Estado y parada del pedido, al módulo:** `GET {ALMACEN_URL}/pedidos/{id}` (en cola, en marcha y
   por qué parada va, esperando descarga, entregado, fallado y dónde) y
   `POST {ALMACEN_URL}/pedidos/{id}/cancelar`. «Tonto, para» sobre un pedido va al módulo, no al FM.
7. **«Listo».** En la mesa, el robot espera a que la persona descargue y confirme
   (`POST {ALMACEN_URL}/pedidos/{id}/listo`); pasado un tiempo (propuesta: 3 min) se da por hecho.
   Opcional para la pasarela: un «tonto, listo» por voz.

Cantidades: entero ≥ 1. Si dos líneas piden el mismo `tipo`, el módulo las suma. El orden de las
líneas da igual: el robot sigue la ruta del almacén.

Detalle de forma, no obligatorio: `objetos` como lista (`[{"tipo": …, "cantidad": …}, …]`) sería
más natural que un diccionario con claves numeradas. El módulo admite las dos formas.

Hasta que exista el módulo, los nombres de las rutas y campos de respuesta son **propuesta**. Si
algo no le encaja a la pasarela, se cambia ahora, antes de construir el módulo.

## Problemas encontrados hasta ahora

- **El micro del navegador necesita un contexto seguro**: abrir `http://localhost:8000` desde Windows, no la IP de WSL.
- **AudioContext congelado en el Windows del usuario**: un `AudioContext` normal dice
  `running` pero `currentTime` nunca avanza (salida de audio bloqueada), así que Web Audio
  no recibe datos del micro. El VAD y el medidor usan `new AudioContext({ sinkId: { type: "none" } })`
  (Chrome/Edge ≥ 110); el pitido usa otro contexto normal y puede no sonar ahí.
- Whisper con audio corto o en silencio puede devolver `[MÚSICA]` o similar; no hace daño porque
  se exige la palabra de activación.
- Whisper oye mal algunas órdenes ("deja la caja" → "de hacha caja", "trae" → "traes"/"pra");
  ver TODOS.
- La librería del VAD (vad-web 0.0.31 + onnxruntime-web 1.22.0) se carga desde jsdelivr: el navegador necesita internet.
- Pruebas headless: el Chromium de Playwright está en caché en `~/.cache/ms-playwright`; manejarlo por
  CDP con `--use-fake-device-for-media-stream --use-file-for-fake-audio-capture=<wav>`.

## Estado (2026-10-26)

Funciona de punta a punta por voz en la flota simulada: "¡Tonto! Trae esa caja" → "Adelante"
→ order `coger` → asignada a sim-1 → FINISHED. Lo pendiente está en `TODOS.md`.
