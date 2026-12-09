"""Orders con varios nodos (decisión 218, #46 fase 2a): un paso por action,
lanzados de uno en uno en el mismo robot, que sigue ocupado hasta el último.
Sin red: drivers de prueba y robots simulados."""
import json
import sqlite3

import pytest

from fm.adapters.base import Job, Telemetry
from fm.adapters.sim import SimDriver, SimRobotConfig
from fm.config import AutoChargeConfig, FleetConfig, RobotConfig
from fm.fleet import Dispatcher
from fm.orders import OrderTracker, order_steps
from fm.robot import Robot
from fm.tasks import ASSIGNED, ASSIGNING, CANCELLED, FAILED, FINISHED, QUEUED, SqliteTaskStore
from fm.vda5050.header import HeaderCounter, make_header, topic
from fm.vda5050.order import parse_order
from test_fleet import FLEET_MAN, FakeBus
from test_queue import CancelDriver, Clock, cancel, finish, responses, send
from test_queue_restart import Crash, CrashDriver, Fm, RecoverDriver, SERIALS
from test_tools import _fleet

STEPS = (("coger", "a1"), ("coger", "a2"), ("dejar", "a3"))


def multi(order_id="p1", steps=STEPS, params=None):
    """Order de un nodo por paso, con sus edges (`parse_order` pide n-1)."""
    params = params or {}
    nodes = [{"nodeId": f"N{i}", "sequenceId": 2 * i, "released": True,
              "actions": [{"actionType": t, "actionId": aid, "blockingType": "HARD",
                           "actionParameters": [{"key": k, "value": v} for k, v in params.get(aid, {}).items()]}]}
             for i, (t, aid) in enumerate(steps)]
    edges = [{"edgeId": f"e{i}", "sequenceId": 2 * i + 1, "released": True,
              "startNodeId": f"N{i}", "endNodeId": f"N{i + 1}", "actions": []} for i in range(len(steps) - 1)]
    return {"orderId": order_id, "orderUpdateId": 0, "nodes": nodes, "edges": edges}


def send_multi(disp, **kw):
    disp.handle(topic(FLEET_MAN, "fleet", "order"),
                json.dumps({**make_header(HeaderCounter(), FLEET_MAN, "fleet", "order"), **multi(**kw)}))


def _setup(actions):
    cfg = FleetConfig(robots={s: RobotConfig(s, action_types=frozenset(a)) for s, a in actions.items()})
    robots = {}
    for s in actions:
        r = Robot(cfg.robots[s], CancelDriver())
        r.last_telemetry = Telemetry(battery=80.0)
        robots[s] = r
    bus = FakeBus({s: "MiR" for s in actions})
    return Dispatcher(cfg, robots, bus, lambda r: None, clock=Clock()), robots, bus


def states(robot):
    return [(s.actionId, s.actionStatus) for s in robot.orders.overlay().action_states]


def executed(robot):
    return [j.action.actionId for j in robot.driver.executed]


class _Status:
    """Driver mínimo para el tracker: el estado que se le diga."""
    def __init__(self, status):
        self.status = status

    def job_status(self, job_id):
        return self.status


# --------------------------------------------------------------- tracker
def test_tracker_pasos_en_orden_y_corte_al_fallar():
    t = OrderTracker("mir-1")
    o = parse_order(multi())
    t.accept(o, [Job(a, f"j {a.actionId}") for a in order_steps(o)], "10", tag="p1@1")
    assert [(a, s) for a, s in states_of(t)] == [("a1", "WAITING"), ("a2", "WAITING"), ("a3", "WAITING")]
    t.poll(_Status("FINISHED"))
    # Entre dos pasos: la order sigue viva (robot ocupado) y toca lanzar el siguiente.
    assert t.busy and t.active.advance_due and states_of(t)[0] == ("a1", "FINISHED")
    job = t.next_job()
    assert job.action.actionId == "a2" and job.tag == "p1@1#1" and t.active.job_id is None
    t.started("11")
    t.poll(_Status("FAILED"))
    assert not t.busy and not t.active.advance_due
    assert states_of(t) == [("a1", "FINISHED"), ("a2", "FAILED"), ("a3", "FAILED")]
    assert t.overlay().action_states[2].actionResult == "no se ejecuta: la order se cortó en a2"
    assert t.overlay().errors[0].errorReferences[1].referenceValue == "a2"


def states_of(t):
    return [(s.actionId, s.actionStatus) for s in t.overlay().action_states]


def test_cancelar_entre_dos_pasos_cancela_el_que_tocaba():
    t = OrderTracker("mir-1")
    o = parse_order(multi())
    t.accept(o, [Job(a, "j") for a in order_steps(o)], "10")
    t.poll(_Status("FINISHED"))
    t.cancel()
    assert not t.busy
    assert states_of(t) == [("a1", "FINISHED"), ("a2", "FAILED"), ("a3", "FAILED")]
    assert t.overlay().action_states[1].actionResult == "cancelada por cancelOrder"


# ----------------------------------------------------------------- flota
def test_order_de_tres_pasos_ocupa_el_robot_hasta_el_ultimo():
    disp, robots, bus = _setup({"mir-1": {"coger", "dejar"}})
    r = robots["mir-1"]
    send_multi(disp)
    assert responses(bus, "p1")[-1]["status"] == ASSIGNED
    assert executed(r) == ["a1"]
    tag = r.driver.executed[0].tag
    assert tag.startswith("p1@") and "#" not in tag
    finish(r)
    # Llega otra en el hueco entre dos pasos: espera, el robot sigue ocupado.
    send(disp, "o2")
    assert responses(bus, "o2")[-1]["status"] == QUEUED
    disp.tick()
    assert executed(r) == ["a1", "a2"] and r.driver.executed[1].tag == f"{tag}#1"
    task = disp.tasks.find("p1")
    assert (task.status, task.step, task.job_id) == (ASSIGNED, 1, "2")
    assert states(r) == [("a1", "FINISHED"), ("a2", "WAITING"), ("a3", "WAITING")]
    assert disp.tasks.find("o2").status == QUEUED and r.busy
    finish(r); disp.tick()
    assert executed(r) == ["a1", "a2", "a3"]
    finish(r); disp.tick()
    assert disp.tasks.find("p1").status == FINISHED
    assert responses(bus, "o2")[-1]["status"] == ASSIGNED
    assert executed(r) == ["a1", "a2", "a3", "a1"]            # la siguiente, ya con el robot libre


def test_si_un_paso_falla_la_order_falla_y_no_sigue():
    disp, robots, bus = _setup({"mir-1": {"coger", "dejar"}})
    r = robots["mir-1"]
    send_multi(disp)
    finish(r); disp.tick()
    finish(r, "FAILED"); disp.tick()
    assert disp.tasks.find("p1").status == FAILED
    assert executed(r) == ["a1", "a2"]
    assert states(r) == [("a1", "FINISHED"), ("a2", "FAILED"), ("a3", "FAILED")]
    disp.tick()
    assert executed(r) == ["a1", "a2"] and not r.busy


def test_cancel_order_en_un_paso_y_entre_dos():
    disp, robots, bus = _setup({"mir-1": {"coger", "dejar"}})
    r = robots["mir-1"]
    send_multi(disp)
    finish(r); disp.tick()
    cancel(disp, "p1")                                    # el paso 2 está en el robot: se cancela allí
    assert r.driver.cancelled == ["2"] and disp.tasks.find("p1").status == CANCELLED
    send_multi(disp, order_id="p2")
    finish(r)                                             # entre el paso 1 y el 2: nada vivo en el robot
    cancel(disp, "p2")
    assert r.driver.cancelled == ["2"] and disp.tasks.find("p2").status == CANCELLED
    disp.tick()
    assert executed(r) == ["a1", "a2", "a1"] and not r.busy


def test_el_robot_tiene_que_poder_hacer_todos_los_pasos():
    disp, robots, bus = _setup({"mir-1": {"coger"}, "mir-2": {"coger", "dejar"}})
    robots["mir-1"].last_telemetry = Telemetry(battery=95.0)      # el de más batería no sabe 'dejar'
    send_multi(disp)
    assert responses(bus, "p1")[-1]["assignedSerial"] == "mir-2"
    disp, robots, bus = _setup({"mir-1": {"coger"}})
    send_multi(disp)
    r = responses(bus, "p1")[-1]
    assert r["status"] == "REJECTED" and "mir-1: no soporta 'dejar'" in r["errorDescription"]


def test_si_un_paso_no_se_traduce_en_un_robot_va_a_otro():
    class NoA3(CancelDriver):
        def translate(self, action):
            if action.actionId == "a3":
                from fm.vda5050.order import OrderRejected
                raise OrderRejected("NO_ROUTE_TO_TARGET", "posición de otro mapa")
            return super().translate(action)
    disp, robots, bus = _setup({"mir-1": {"coger", "dejar"}, "mir-2": {"coger", "dejar"}})
    robots["mir-1"].driver = NoA3()
    robots["mir-1"].last_telemetry = Telemetry(battery=95.0)
    send_multi(disp)
    assert responses(bus, "p1")[-1]["assignedSerial"] == "mir-2"
    assert robots["mir-1"].driver.executed == []           # no lanza el primero si el tercero no vale


def test_actionid_repetido_se_rechaza():
    disp, robots, bus = _setup({"mir-1": {"coger", "dejar"}})
    send_multi(disp, steps=(("coger", "a1"), ("dejar", "a1")))
    r = responses(bus, "p1")[-1]
    assert r["status"] == "REJECTED" and r["errorType"] == "VALIDATION_FAILURE"


def test_order_dirigida_de_varios_pasos():
    disp, robots, bus = _setup({"mir-1": {"coger", "dejar"}})
    r = robots["mir-1"]
    disp.handle(topic("MiR", "mir-1", "order"),
                json.dumps({**make_header(HeaderCounter(), "MiR", "mir-1", "order"), **multi(order_id="d1")}))
    assert executed(r) == ["a1"] and r.driver.executed[0].tag is None
    for _ in range(3):
        finish(r); disp.tick()
    assert executed(r) == ["a1", "a2", "a3"] and not r.busy
    assert states(r) == [("a1", "FINISHED"), ("a2", "FINISHED"), ("a3", "FINISHED")]


def test_si_el_robot_no_acepta_el_paso_siguiente_la_order_falla():
    disp, robots, bus = _setup({"mir-1": {"coger", "dejar"}})
    r = robots["mir-1"]
    send_multi(disp)
    finish(r)

    def refuse(job, priority=0):
        raise ConnectionError("sin red")
    r.driver.execute = refuse
    disp.tick()
    task = disp.tasks.find("p1")
    assert task.status == FAILED and "el robot no aceptó" in task.result
    assert states(r) == [("a1", "FINISHED"), ("a2", "FAILED"), ("a3", "FAILED")]


# ---------------------------------------------------------- herramientas
def test_una_herramienta_para_toda_la_order(tmp_path):
    disp, robots, bus = _fleet(tmp_path)
    # Pasos coger (vale vgc10 o 2fg7) + ir_a + coger (solo 2fg7): la común es 2fg7,
    # que lleva sim-2.
    send_multi(disp, steps=(("coger", "a1"), ("ir_a", "a2"), ("coger", "a3")),
               params={"a1": {"garra": "vgc10,2fg7"}, "a3": {"garra": "2fg7"}})
    resp = responses(bus, "p1")[-1]
    assert resp["status"] == ASSIGNED and resp["assignedSerial"] == "sim-2"
    r = robots["sim-2"]
    a = r.orders.active
    assert [j.action.params().get("garra") for j in a.jobs] == ["2fg7", None, "2fg7"]
    a.job_status = "FINISHED"
    disp.tick()
    assert a.job.action.actionType == "ir_a" and r.requested_tool() == "2fg7"   # sigue reservada
    send_multi(disp, order_id="p2", steps=(("coger", "a1"), ("coger", "a2")),
               params={"a1": {"garra": "vgc10"}, "a2": {"garra": "2fg7"}})
    resp = responses(bus, "p2")[-1]
    assert resp["status"] == "REJECTED" and "piden herramientas distintas" in resp["errorDescription"]


# ------------------------------------------------- carga entre dos pasos
def test_la_carga_no_se_cuela_entre_dos_pasos():
    t = {"now": 0.0}
    d = SimDriver(SimRobotConfig("sim-1", {"coger", "dejar"}, battery=21, duration_s=10, drain_pct_per_s=1.0,
                                 charge_duration_s=30), clock=lambda: t["now"])
    cfg = FleetConfig(robots={"sim-1": RobotConfig("sim-1", battery_min=15, action_types=frozenset({"coger", "dejar"}))},
                      auto_charge=AutoChargeConfig(battery_floor=20.0))
    r = Robot(cfg.robots["sim-1"], d, cfg.auto_charge)
    r.connect(); r.poll()
    disp = Dispatcher(cfg, {"sim-1": r}, FakeBus({"sim-1": "SIM"}), lambda r: None, clock=Clock())
    send_multi(disp, steps=(("coger", "a1"), ("dejar", "a2")))
    t["now"] += 11; r.poll()              # paso 1 hecho, batería < 20 %: no se lanza la carga
    assert r.orders.active.advance_due and not r.charge.active
    disp.tick()                           # paso 2 (el último): la carga ya puede encolarse detrás
    r.poll()
    assert r.charge.active and r.charge.status == "WAITING"
    t["now"] += 11; r.poll(); disp.tick()
    assert disp.tasks.find("p1").status == FINISHED and r.charge.charging


# ------------------------------------------------ con el robot simulado
def _sim_fm(store, t, driver=None):
    d = driver or SimDriver(SimRobotConfig("sim-1", {"coger", "dejar"}, battery=80, duration_s=10),
                            clock=lambda: t["now"])
    cfg = FleetConfig(robots={"sim-1": RobotConfig("sim-1", action_types=frozenset({"coger", "dejar"}))})
    r = Robot(cfg.robots["sim-1"], d)
    r.connect(); r.poll()
    return Dispatcher(cfg, {"sim-1": r}, FakeBus({"sim-1": "SIM"}), lambda r: None, tasks=store, clock=Clock()), r


def test_sim_de_punta_a_punta_con_reinicio_a_mitad(tmp_path):
    t = {"now": 0.0}
    store = SqliteTaskStore(tmp_path / "cola.sqlite")
    disp, r = _sim_fm(store, t)
    send_multi(disp)
    t["now"] += 11; r.poll(); disp.tick()         # paso 2 en marcha
    assert disp.tasks.find("p1").step == 1
    # El FM se reinicia; el robot (el SimDriver) sigue con el paso 2.
    store.close()
    store = SqliteTaskStore(tmp_path / "cola.sqlite")
    disp, r = _sim_fm(store, t, driver=r.driver)
    disp.recover()
    r.poll()
    a = r.orders.active
    assert a is not None and a.index == 1 and r.busy
    assert states(r) == [("a1", "FINISHED"), ("a2", "RUNNING"), ("a3", "WAITING")]
    for _ in range(2):
        t["now"] += 11; r.poll(); disp.tick()
    assert disp.tasks.find("p1").status == FINISHED
    assert len(r.driver._jobs) == 3                # ningún paso se lanzó dos veces


# ------------------------------------------------------- reinicio del FM
@pytest.mark.parametrize("receives", [True, False])
def test_reinicio_lanzando_el_segundo_paso(tmp_path, receives):
    """El FM se cae en el POST del paso 2: si el robot lo recibió se sigue,
    y si no, se lanza ese paso (no vuelve a la cola: el 1 ya se hizo)."""
    drivers = {s: RecoverDriver() for s in SERIALS}
    clock = Clock()
    fm = Fm(tmp_path / "cola.sqlite", drivers, clock)
    send_multi(fm.disp, steps=(("coger", "a1"), ("coger", "a2")))
    r = fm.robots["mir-1"]
    crash = CrashDriver(receives)
    crash.robot_jobs, crash.n = drivers["mir-1"].robot_jobs, drivers["mir-1"].n
    r.driver = crash
    finish(r)
    with pytest.raises(Crash):
        fm.disp.tick()
    task = fm.store.find("p1")
    assert (task.status, task.step, task.job_id) == (ASSIGNING, 1, None)
    # Arranca otro FM con el mismo robot físico.
    after = RecoverDriver(crash.robot_jobs)
    after.n = crash.n + (1 if receives else 0)
    fm = fm.restart({"mir-1": after, "mir-2": drivers["mir-2"]}, clock)
    task = fm.store.find("p1")
    assert task.status == ASSIGNED and task.step == 1
    fm.disp.tick()
    r = fm.robots["mir-1"]
    if receives:
        assert after.adopted == [task.job_id] and after.tags == []        # no se lanza otra vez
    else:
        assert after.tags == [f"{task.tag}#1"]                            # se lanza el paso 2, una vez
    assert r.orders.active.index == 1 and r.busy
    finish(r); fm.disp.tick()
    assert fm.store.find("p1").status == FINISHED


def test_sqlite_de_antes_gana_la_columna_step(tmp_path):
    db = tmp_path / "vieja.sqlite"
    con = sqlite3.connect(db)
    con.executescript("""CREATE TABLE tasks (id INTEGER PRIMARY KEY, order_id TEXT NOT NULL,
        update_id INTEGER NOT NULL, action_type TEXT NOT NULL, payload TEXT NOT NULL, status TEXT NOT NULL,
        announced INTEGER NOT NULL DEFAULT 0, serial TEXT, job_id TEXT, received_at REAL NOT NULL,
        assigned_at REAL, finished_at REAL, result TEXT NOT NULL DEFAULT '', waiting TEXT NOT NULL DEFAULT '');""")
    con.execute("INSERT INTO tasks (order_id, update_id, action_type, payload, status, received_at) "
                "VALUES ('o1', 0, 'coger', ?, 'QUEUED', 1.0)", (json.dumps(multi("o1")),))
    con.commit(); con.close()
    store = SqliteTaskStore(db)
    [task] = store.alive()
    assert task.step == 0
    task.step = 2
    store.save(task)
    store.close()
    assert SqliteTaskStore(db).alive()[0].step == 2


def test_limite_de_nodos_y_de_actions_por_nodo():
    from fm.vda5050.order import MAX_NODE_ACTIONS, MAX_ORDER_NODES, OrderRejected
    parse_order(multi(steps=[("coger", f"a{i}") for i in range(MAX_ORDER_NODES)]))
    with pytest.raises(OrderRejected, match="el máximo es 32"):
        parse_order(multi(steps=[("coger", f"a{i}") for i in range(MAX_ORDER_NODES + 1)]))
    o = multi(steps=[("coger", "a1")])
    o["nodes"][0]["actions"] = [{"actionType": "coger", "actionId": f"a{i}"} for i in range(MAX_NODE_ACTIONS + 1)]
    with pytest.raises(OrderRejected, match="tiene 9 actions"):
        parse_order(o)
