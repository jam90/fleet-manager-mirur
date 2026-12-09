"""instantActions (H5, §6.4): acciones inmediatas fuera del ciclo de la order.

Soportadas (slugs literales de la norma, §6.10):

| actionType         | qué hace                                             |
|--------------------|------------------------------------------------------|
| `startPause`       | `driver.pause()` — el robot se detiene sin abortar   |
| `stopPause`        | `driver.resume()`                                    |
| `cancelOrder`      | `driver.cancel(job_id)` de la order activa           |
| `stateRequest`     | publica un `state` ya (fuera del tick)               |
| `factsheetRequest` | vuelve a publicar el `factsheet` retained             |
| `startMaintenance` | propia: el robot entra en mantenimiento (decisión 167) |
| `stopMaintenance`  | propia: sale del mantenimiento                        |
| `retryIdleReturn`  | propia: la espera está libre, ir ya (decisión 171)    |
| `clearErrors`      | propia: reset del robot y reanudar (decisión 173)     |
| `confirmAction`    | propia: da por buena la action que espera confirmación (decisión 223) |

El resultado de cada una va a `state.instantActionStates[]` (FINISHED /
FAILED) y, si falla, a `state.errors[]` con `errorReferences: actionId`.
Se conservan hasta el siguiente mensaje `instantActions` (decisión 39).

`startMaintenance` y `stopMaintenance` no son de la norma (como
`requeueOrder` en `fleet/`): son instantActions para que cualquier cliente
pueda poner un robot en mantenimiento, no solo la web (regla de la decisión
145). Las dos son idempotentes: pedir lo que ya está es FINISHED sin
cambiar nada (un doble clic no debe dar un error).

`confirmAction` (decisión 223) lleva, opcional, el parámetro `actionId` de
la action que se confirma: así un «Listo» que llega tarde no confirma la
espera siguiente. Confirmar otra vez una que ya terminó es FINISHED sin
cambiar nada (doble clic); sin `actionId`, confirma la que espere.
"""
from __future__ import annotations

import logging
from typing import Callable

from fm.adapters.base import JOB_ALIVE
from fm.robot import Robot
from fm.vda5050.order import Action
from fm.vda5050.state import (E_INVALID_INSTANT_ACTION, E_NO_ORDER_TO_CANCEL, ActionState, Error,
                              error_for_order)

log = logging.getLogger("fm.instant")


class InstantFailed(Exception):
    def __init__(self, error_type: str, description: str):
        self.error_type, self.description = error_type, description
        super().__init__(f"{error_type}: {description}")


def apply_instant_actions(robot: Robot, actions: list[Action],
                          publish_state: Callable[[Robot], None],
                          publish_factsheet: Callable[[Robot], None] | None = None) -> None:
    """Ejecuta las actions en orden y deja el resultado en el tracker del
    robot. `publish_state` se llama al final (y en `stateRequest`);
    `publish_factsheet` en `factsheetRequest` (None = no soportado)."""
    tr = robot.orders
    tr.instant_states = []
    tr.instant_errors = []
    for a in actions:
        try:
            _apply_one(robot, a, publish_state, publish_factsheet)
            status = "FINISHED"
            log.info("[%s] instantAction %s/%s FINISHED", robot.serial, a.actionType, a.actionId)
        except InstantFailed as e:
            status = "FAILED"
            tr.instant_errors.append(_error(e.error_type, e.description, a, robot))
            log.warning("[%s] instantAction %s/%s FAILED: %s", robot.serial, a.actionType, a.actionId, e)
        except Exception as e:   # red, 4xx del robot...
            status = "FAILED"
            tr.instant_errors.append(_error(E_INVALID_INSTANT_ACTION,
                                            f"{type(e).__name__}: {str(e)[:120]}", a, robot))
            log.warning("[%s] instantAction %s/%s FAILED: %s", robot.serial, a.actionType, a.actionId, e)
        tr.instant_states.append(ActionState(a.actionId, status, a.actionType))
    publish_state(robot)


def _error(error_type: str, description: str, a: Action, robot: Robot) -> Error:
    active = robot.orders.active
    return error_for_order(error_type, description, active.order.orderId if active else None,
                           level="WARNING", action_id=a.actionId)


def _apply_one(robot: Robot, a: Action, publish_state: Callable[[Robot], None],
               publish_factsheet: Callable[[Robot], None] | None) -> None:
    d = robot.driver
    if a.actionType == "startPause":
        _require(d, "pause")()
    elif a.actionType == "stopPause":
        _require(d, "resume")()
    elif a.actionType == "cancelOrder":
        active = robot.orders.active
        if active is None or not active.alive:
            raise InstantFailed(E_NO_ORDER_TO_CANCEL, "no hay ninguna order activa que cancelar")
        # Entre dos pasos de una order de varios nodos no hay nada vivo en el
        # robot: basta con no lanzar el siguiente (decisión 218).
        if active.job_status in JOB_ALIVE and active.job_id is not None:
            d.cancel(active.job_id)
        robot.orders.cancel()
    elif a.actionType == "stateRequest":
        publish_state(robot)
    elif a.actionType == "factsheetRequest":
        if publish_factsheet is None:
            raise InstantFailed(E_INVALID_INSTANT_ACTION, "factsheet no disponible")
        publish_factsheet(robot)
    elif a.actionType == "startMaintenance":
        robot.start_maintenance()
    elif a.actionType == "stopMaintenance":
        robot.stop_maintenance()
    elif a.actionType == "retryIdleReturn":
        if not robot.idle.cfg.enabled:
            raise InstantFailed(E_INVALID_INSTANT_ACTION, "este robot no tiene vuelta a la espera (idle_return)")
        robot.idle.retry()
    elif a.actionType == "clearErrors":
        _require(d, "clear_errors")()
    elif a.actionType == "confirmAction":
        _confirm(robot, a)
    else:
        raise InstantFailed(E_INVALID_INSTANT_ACTION, f"actionType '{a.actionType}' no soportado")


def _confirm(robot: Robot, a: Action) -> None:
    active = robot.orders.active
    wanted = a.params().get("actionId")
    if wanted is not None and not isinstance(wanted, str):
        raise InstantFailed(E_INVALID_INSTANT_ACTION, "el parámetro 'actionId' debe ser un texto")
    if active is not None and active.awaiting_confirm and wanted in (None, active.job.action.actionId):
        robot.orders.confirm(f"confirmada ({a.actionId})")
        return
    if wanted is not None and active is not None and (
            wanted in active.finished_action_ids
            or (wanted == active.job.action.actionId and active.confirmed)):
        return                     # ya confirmada (o se dio por hecha): un doble clic no es un error
    if wanted is not None:
        raise InstantFailed(E_INVALID_INSTANT_ACTION, f"la action '{wanted}' no espera confirmación")
    raise InstantFailed(E_INVALID_INSTANT_ACTION, "ninguna action espera confirmación")


def _require(driver, method: str):
    fn = getattr(driver, method, None)
    if fn is None:
        raise InstantFailed(E_INVALID_INSTANT_ACTION,
                            f"el driver {driver.manufacturer} no soporta '{method}'")
    return fn
