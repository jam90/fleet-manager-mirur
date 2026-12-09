"""Estado de la order VDA de un robot y su seguimiento a través del driver.

Un `OrderTracker` por robot. Sabe qué order está activa, qué `Job` del driver
la ejecuta, y traduce el estado de ese job a `actionStates[]`. También guarda
los errores de rechazo que la norma manda reportar "hasta que se acepte una
nueva order" (decisión 2). No toca la red: pregunta `driver.job_status()`.

**Orders con varios nodos** (decisión 218, #46 fase 2a): cada action de
cada nodo es un *paso*, y cada paso un `Job` del driver (en MiR, una
mission). Se lanzan de uno en uno, en orden de `sequenceId`: el siguiente
cuando el anterior termina bien. La order está viva hasta el último, así
que el robot sigue ocupado también en el hueco entre dos pasos (para el
asignador, la carga, la vuelta a la espera y el mantenimiento). Si un paso
falla o se cancela, la order termina ahí y el resto no se ejecuta. Lanzar
el paso siguiente sí toca la red: lo hace `Robot.advance()`, desde el hilo
principal, no `poll()`.

**Confirmación** (decisión 223, #46 fase 2b): una action del catálogo con
`confirm: {timeout_s}` no termina cuando acaba su mission. Su paso sigue
`RUNNING` en `actionStates` y el robot ocupado hasta que alguien la da por
buena (`confirm()`, instantAction `confirmAction`) o pasa el plazo
(`confirm_tick()`, que la da por hecha). En el `state`, `CONFIRM_PENDING`
(qué action espera) y `CONFIRM_IN` (segundos que quedan). El plazo lo lleva
el `Dispatcher` con su reloj y lo guarda en la tarea de la cola, así que
sobrevive a un reinicio del FM.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from typing import Callable

from fm.adapters.base import JOB_ALIVE, Job, JobStatus, RobotDriver, Telemetry, job_result
from fm.vda5050.order import Action, Order, OrderRejected
from fm.vda5050.state import (E_MOBILE_ROBOT_NOT_AVAILABLE, E_ORDER_DURATION_EXCEEDED, E_ORDER_EXECUTION_FAILED,
                              E_OTHER_ORDER_ACTIVE, E_OUTDATED_ORDER_UPDATE, E_VALIDATION_FAILURE,
                              I_CONFIRM_IN, I_CONFIRM_PENDING, ActionState, Error, Info, error_for_order)
from fm.vda5050.state_builder import StateOverlay

log = logging.getLogger("fm.orders")

# Rechazos de order que se guardan para el `state` (decisión 121). Solo se
# vacían al aceptar otra order: un emisor que reintenta contra un robot
# ocupado, cada vez con otro orderId, haría crecer el `state` sin límite.
MAX_ORDER_ERRORS = 10


class IgnoreOrder(Exception):
    """Order repetida (mismo orderId/orderUpdateId): se descarta en silencio."""


def order_steps(order: Order, done_action_ids: set[str] = frozenset()) -> list[Action]:
    """Los pasos a ejecutar, en orden: las actions de los nodos released por
    `sequenceId` (y, dentro de un nodo, en el orden en que vienen), sin las
    que ya terminaron en un update anterior. Antes solo se admitía una
    (decisiones 10–11); desde la 218, una o más. Regla VDA del FM,
    independiente de la marca."""
    released = order.released_actions()
    ids = [a.actionId for a in released]
    repeated = sorted({i for i in ids if ids.count(i) > 1})
    if repeated:
        # El actionId identifica cada paso en `actionStates` y tras un reinicio.
        raise OrderRejected(E_VALIDATION_FAILURE, f"actionId repetido en la order: {', '.join(repeated)}")
    steps = [a for a in released if a.actionId not in done_action_ids]
    if not steps:
        raise OrderRejected(E_VALIDATION_FAILURE, "la order no contiene ninguna action que ejecutar")
    return steps


def step_tag(tag: str | None, index: int) -> str | None:
    """Etiqueta del paso `index` en el robot (`Job.tag`, decisión 161): el
    primero lleva la de la tarea tal cual (como cuando había un solo paso);
    los demás, con `#<n>` detrás, para reconocer cuál se lanzó tras un
    reinicio."""
    if tag is None or index == 0:
        return tag
    return f"{tag}#{index}"


@dataclass
class ActiveOrder:
    order: Order
    jobs: list[Job]                       # un job por paso, en orden (traducidos al aceptar)
    job_id: str | None                    # el del paso en curso (None: aún no lanzado)
    index: int = 0                        # paso en curso
    job_status: JobStatus = "WAITING"     # = actionStatus VDA del paso en curso
    result: str | None = None             # = actionResult VDA del paso en curso
    finished_action_ids: set[str] = field(default_factory=set)
    step_results: dict[str, str | None] = field(default_factory=dict)   # actionResult de los pasos ya hechos
    tag: str | None = None                # etiqueta de la tarea de la cola (`Task.tag`); None = dirigida
    # Tiempo en ejecución del paso en curso (decisión 123): solo cuenta
    # RUNNING sin pausa, no la espera en la cola del robot (p. ej. detrás de
    # una carga).
    run_s: float = 0.0
    counted_at: float | None = None        # última observación que contaba
    slow_error: Error | None = None        # aviso de `expected_s` superado
    # Confirmación (decisión 223): segundos de plazo de cada paso (None = no
    # espera), tomados de la config al aceptar; y, del paso en curso, si ya
    # se resolvió, hasta cuándo espera (reloj del `Dispatcher`, epoch) y
    # cuánto le queda (para el `state`).
    confirm_s: list[float | None] = field(default_factory=list)
    confirmed: bool = False
    confirm_until: float | None = None
    confirm_left: float | None = None

    @property
    def job(self) -> Job:
        """El job del paso en curso."""
        return self.jobs[self.index]

    @property
    def step_confirm_s(self) -> float | None:
        """Plazo de confirmación del paso en curso (None = no la pide)."""
        return self.confirm_s[self.index] if self.index < len(self.confirm_s) else None

    @property
    def awaiting_confirm(self) -> bool:
        """Su mission terminó bien y espera a que alguien la dé por buena."""
        return self.job_status == "FINISHED" and self.step_confirm_s is not None and not self.confirmed

    @property
    def more_steps(self) -> bool:
        return self.index < len(self.jobs) - 1

    @property
    def advance_due(self) -> bool:
        """El paso en curso terminó bien (y, si la pedía, confirmado) y queda
        otro por lanzar."""
        return self.job_status == "FINISHED" and self.more_steps and not self.awaiting_confirm

    @property
    def alive(self) -> bool:
        """La order sigue: su paso en curso está vivo o espera confirmación,
        o queda alguno."""
        return self.job_status in JOB_ALIVE or self.awaiting_confirm or self.advance_due


class OrderTracker:
    def __init__(self, serial: str):
        self.serial = serial
        self.active: ActiveOrder | None = None
        self.order_errors: list[Error] = []       # rechazos de order (sin repetir, ≤ MAX_ORDER_ERRORS); se vacían al aceptar otra
        self.exec_errors: list[Error] = []        # fallo de ejecución de la order activa
        self.instant_errors: list[Error] = []     # (H5) rechazos de instantActions
        self.instant_states: list[ActionState] = []
        # Plazo de confirmación de un actionType (decisión 223); lo pone
        # `Robot` con su config, que puede cambiar en caliente. Se lee al
        # aceptar cada order.
        self.confirm_for: Callable[[str], float | None] = lambda action_type: None

    # ------------------------------------------------------------ consultas
    @property
    def busy(self) -> bool:
        return self.active is not None and self.active.alive

    def check_new(self, order: Order, telemetry: Telemetry | None) -> None:
        """Reglas §6.1.4 sobre `orderId`/`orderUpdateId` y disponibilidad del
        robot. Lanza `IgnoreOrder` o `OrderRejected`; si no lanza, se puede
        traducir y postear."""
        if telemetry is None:
            raise OrderRejected(E_MOBILE_ROBOT_NOT_AVAILABLE, "sin telemetría del robot")
        if not telemetry.available:
            raise OrderRejected(E_MOBILE_ROBOT_NOT_AVAILABLE,
                                telemetry.unavailable_reason or "robot no disponible")
        a = self.active
        if a is None:
            return
        same = a.order.orderId == order.orderId
        if same and order.orderUpdateId == a.order.orderUpdateId:
            raise IgnoreOrder()
        if same and order.orderUpdateId < a.order.orderUpdateId:
            raise OrderRejected(E_OUTDATED_ORDER_UPDATE,
                                f"orderUpdateId {order.orderUpdateId} < activo {a.order.orderUpdateId}")
        if a.alive:
            if same:
                raise OrderRejected(E_VALIDATION_FAILURE,
                                    "v1 no admite ampliar una order en curso (orderUpdateId > activo)")
            raise OrderRejected(E_OTHER_ORDER_ACTIVE,
                                f"order '{a.order.orderId}' aún activa ({a.job_status})")

    def done_action_ids(self, order: Order) -> set[str]:
        """Para un update de una order terminada: actions ya FINISHED."""
        a = self.active
        if a and a.order.orderId == order.orderId:
            return set(a.finished_action_ids)
        return set()

    # -------------------------------------------------------------- eventos
    def accept(self, order: Order, jobs: Job | list[Job], job_id: str, index: int = 0,
               tag: str | None = None) -> None:
        """La order queda activa con su primer paso lanzado (`job_id`). Tras un
        reinicio del FM (`index` > 0) se retoma por el paso en curso: los
        anteriores ya terminaron bien."""
        jobs = [jobs] if isinstance(jobs, Job) else list(jobs)
        done = self.done_action_ids(order) | {j.action.actionId for j in jobs[:index]}
        self.active = ActiveOrder(order, jobs, job_id, index=index, finished_action_ids=done, tag=tag,
                                  confirm_s=[self.confirm_for(j.action.actionType) for j in jobs])
        self.order_errors.clear()
        self.exec_errors.clear()
        steps = f" (paso {index + 1} de {len(jobs)})" if len(jobs) > 1 else ""
        log.info("[%s] order %s/%d aceptada → %s job=%s%s", self.serial, order.orderId,
                 order.orderUpdateId, jobs[index].label, job_id, steps)

    def next_job(self) -> Job:
        """Pasa al paso siguiente (el actual terminó bien: `advance_due`) y
        devuelve su job, con su etiqueta, para lanzarlo. Hasta `started`, el
        paso nuevo está WAITING y sin `job_id`."""
        a = self.active
        assert a is not None and a.advance_due
        a.step_results[a.job.action.actionId] = a.result
        a.finished_action_ids.add(a.job.action.actionId)
        a.index += 1
        a.job_id, a.job_status, a.result = None, "WAITING", None
        a.run_s, a.counted_at, a.slow_error = 0.0, None, None
        a.confirmed, a.confirm_until, a.confirm_left = False, None, None
        a.job.tag = step_tag(a.tag, a.index)
        return a.job

    def started(self, job_id: str) -> None:
        a = self.active
        a.job_id = job_id
        log.info("[%s] order %s: paso %d de %d → %s job=%s", self.serial, a.order.orderId,
                 a.index + 1, len(a.jobs), a.job.label, job_id)

    def start_failed(self, why: str) -> None:
        """El robot no aceptó el paso siguiente: la order falla ahí."""
        a = self.active
        a.job_status, a.result = "FAILED", why
        log.warning("[%s] order %s: no se pudo lanzar el paso %d: %s", self.serial, a.order.orderId,
                    a.index + 1, why)
        self.exec_errors.append(error_for_order(E_ORDER_EXECUTION_FAILED, why, a.order.orderId,
                                                level="WARNING", action_id=a.job.action.actionId))

    def cancel(self) -> None:
        """`cancelOrder` (H5): la order activa pasa a FAILED sin error de
        ejecución (es una cancelación pedida, no un fallo — decisión 38).
        El driver ya ha recibido `cancel(job_id)` si el paso estaba vivo. Entre
        dos pasos, el que tocaba no se lanza: es él el que queda cancelado."""
        a = self.active
        if a is not None and a.alive:
            log.info("[%s] order %s cancelada (%s job=%s)", self.serial, a.order.orderId, a.job.label, a.job_id)
            if a.advance_due:
                self.next_job()
            a.job_status = "FAILED"
            a.result = "cancelada por cancelOrder"
            a.confirm_until = a.confirm_left = None

    # --------------------------------------------------------- confirmación
    def confirm(self, how: str) -> None:
        """Da por bueno el paso que espera confirmación (decisión 223): pasa a
        FINISHED de verdad, con `how` como `actionResult`. Si queda otro paso,
        `Robot.advance` lo lanza en el tick; si era el último, la order termina."""
        a = self.active
        assert a is not None and a.awaiting_confirm
        a.confirmed, a.confirm_until, a.confirm_left = True, None, None
        a.result = how
        log.info("[%s] order %s: %s %s", self.serial, a.order.orderId, a.job.action.actionId, how)

    def confirm_tick(self, now: float) -> bool:
        """Cada tick, con el reloj del `Dispatcher` (epoch): pone el plazo al
        paso que acaba de quedarse esperando (si no lo trae ya, tras un
        reinicio), y si ha vencido lo da por hecho. True si lo ha resuelto."""
        a = self.active
        if a is None or not a.awaiting_confirm:
            return False
        limit = a.step_confirm_s
        if a.confirm_until is None:
            a.confirm_until = now + limit
            log.info("[%s] order %s: %s terminada; espera confirmación (%s como mucho)", self.serial,
                     a.order.orderId, a.job.action.actionId, _human_s(limit))
        a.confirm_left = max(0.0, a.confirm_until - now)
        if a.confirm_left > 0:
            return False
        log.warning("[%s] order %s: %s sin confirmación en %s: se da por hecha", self.serial,
                    a.order.orderId, a.job.action.actionId, _human_s(limit))
        self.confirm(f"sin confirmación en {_human_s(limit)}: se da por hecha")
        return True

    def reject(self, order_id: str | None, err: OrderRejected) -> Error:
        e = error_for_order(err.error_type, err.description, order_id, level="WARNING")
        # Un rechazo idéntico (misma order, mismo motivo) no se repite: pasa
        # al final, como el más reciente. De los distintos, los últimos N.
        if e in self.order_errors:
            self.order_errors.remove(e)
        self.order_errors.append(e)
        del self.order_errors[:-MAX_ORDER_ERRORS]
        log.warning("[%s] order %s rechazada: %s", self.serial, order_id, err)
        return e

    def poll(self, driver: RobotDriver) -> None:
        """Cada tick: refresca el estado del job por el driver (None = sin
        respuesta; se conserva el último estado y se reintenta)."""
        a = self.active
        if a is None or a.job_status not in JOB_ALIVE or a.job_id is None:
            return
        status = driver.job_status(a.job_id)
        if status is None or status == a.job_status:
            return
        took = f" ({a.run_s:.0f} s en ejecución)" if status in ("FINISHED", "FAILED") else ""
        log.info("[%s] order %s: %s job=%s %s → %s%s", self.serial, a.order.orderId,
                 a.job.label, a.job_id, a.job_status, status, took)
        a.job_status = status
        if status in ("FINISHED", "FAILED"):
            a.result = job_result(driver, a.job_id)
        if status == "FINISHED":
            a.finished_action_ids.add(a.job.action.actionId)
        elif status == "FAILED" and not self.exec_errors:
            why = f": {a.result}" if a.result else ""
            log.warning("[%s] order %s terminó FAILED%s", self.serial, a.order.orderId, why)
            self.exec_errors.append(error_for_order(
                E_ORDER_EXECUTION_FAILED, f"{a.job.label} terminó FAILED{why}",
                a.order.orderId, level="WARNING", action_id=a.job.action.actionId))

    def watch_duration(self, now: float, paused: bool, expected_s: dict[str, float]) -> None:
        """Cada tick, tras `poll`: suma el tiempo en ejecución de la order
        activa y, si supera el `expected_s` de su action, deja UN aviso
        WARNING (el robot puede seguir; no es un FAILED). El aviso se va solo
        cuando la order termina: `overlay` solo lo enseña mientras está viva.

        Mide entre observaciones: si el robot no respondió un rato, ese hueco
        cuenta como ejecución (lo último que se supo es que trabajaba)."""
        a = self.active
        if a is None or a.job_status not in JOB_ALIVE:
            return
        counting = a.job_status == "RUNNING" and not paused
        if counting and a.counted_at is not None:
            a.run_s += now - a.counted_at
        a.counted_at = now if counting else None
        limit = expected_s.get(a.job.action.actionType)
        if limit is None or a.run_s <= limit or a.slow_error is not None:
            return
        log.warning("[%s] order %s: %s lleva %.0f s en ejecución (expected_s %.0f)",
                    self.serial, a.order.orderId, a.job.label, a.run_s, limit)
        a.slow_error = error_for_order(
            E_ORDER_DURATION_EXCEEDED,
            f"{a.job.label} tarda más de lo normal: más de {_human_s(limit)} en ejecución "
            f"(expected_s de '{a.job.action.actionType}'); el robot sigue con ella",
            a.order.orderId, level="WARNING", action_id=a.job.action.actionId)

    # -------------------------------------------------------------- salida
    def overlay(self) -> StateOverlay:
        ov = StateOverlay()
        a = self.active
        if a is not None:
            ov.order_id = a.order.orderId
            ov.order_update_id = a.order.orderUpdateId
            # Todas las actions de la order: la del paso en curso con su fase,
            # las terminadas FINISHED y las que faltan WAITING; si la order
            # se cortó (paso FAILED), las que faltan ya no se harán: FAILED.
            cut = a.job_status == "FAILED"
            for act in a.order.released_actions():
                result = None
                if act.actionId == a.job.action.actionId and a.awaiting_confirm:
                    # Su mission acabó, pero la action no hasta que la confirmen.
                    st = "RUNNING"
                    ov.information.append(Info(I_CONFIRM_PENDING, "INFO", act.actionId))
                    left = a.confirm_left if a.confirm_left is not None else a.step_confirm_s
                    ov.information.append(Info(I_CONFIRM_IN, "INFO", str(math.ceil(left))))
                elif act.actionId == a.job.action.actionId:
                    st, result = a.job_status, a.result
                elif act.actionId in a.finished_action_ids:
                    st, result = "FINISHED", a.step_results.get(act.actionId)
                elif cut:
                    st, result = "FAILED", f"no se ejecuta: la order se cortó en {a.job.action.actionId}"
                else:
                    st = "WAITING"
                ov.action_states.append(ActionState(act.actionId, st, act.actionType, actionResult=result))
        slow = [a.slow_error] if a is not None and a.job_status in JOB_ALIVE and a.slow_error is not None else []
        ov.errors = [*self.order_errors, *self.exec_errors, *slow, *self.instant_errors]
        ov.instant_action_states = list(self.instant_states)
        return ov


def _human_s(s: float) -> str:
    """90 → "1 min 30 s"; 45 → "45 s". Para los avisos que lee un operario."""
    m, r = divmod(round(s), 60)
    return f"{r} s" if not m else f"{m} min" if not r else f"{m} min {r} s"
