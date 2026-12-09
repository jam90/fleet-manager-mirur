"""Action con confirmación (decisión 223, #46 fase 2b): al terminar su
mission espera a que alguien la dé por buena (`confirmAction`) o a que pase
su plazo, con el robot ocupado. Sin red: drivers de prueba y robots simulados."""
import json
import sqlite3

import pytest

from fm.adapters.base import Job, Telemetry
from fm.adapters.sim import SimDriver, SimRobotConfig
from fm.config import AutoChargeConfig, ConfigError, FleetConfig, RobotConfig, _parse_catalog
from fm.fleet import Dispatcher
from fm.orders import OrderTracker, order_steps
from fm.robot import Robot
from fm.tasks import ASSIGNED, CANCELLED, FINISHED, QUEUED, SqliteTaskStore
from fm.vda5050.header import HeaderCounter, make_header, topic
from fm.vda5050.order import parse_order
from fm.vda5050.state import I_CONFIRM_IN, I_CONFIRM_PENDING
from test_fleet import FakeBus
from test_multinode import _Status, executed, multi, send_multi, states, states_of
from test_queue import CancelDriver, Clock, cancel, finish, responses, send

# coger → entregar (espera confirmación, 60 s) → dejar
STEPS = (("coger", "a1"), ("entregar", "a2"), ("dejar", "a3"))
ACTIONS = frozenset({"coger", "entregar", "dejar"})
CONFIRM = {"entregar": 60.0}


def _setup():
    cfg = FleetConfig(robots={"mir-1": RobotConfig("mir-1", action_types=ACTIONS, confirm_s=CONFIRM)})
    r = Robot(cfg.robots["mir-1"], CancelDriver())
    r.last_telemetry = Telemetry(battery=80.0)
    bus = FakeBus({"mir-1": "MiR"})
    clock = Clock()
    published = []
    disp = Dispatcher(cfg, {"mir-1": r}, bus, published.append, clock=clock)
    return disp, r, bus, clock, published


def confirm(disp, action_id=None, ia="ia-1"):
    params = [{"key": "actionId", "value": action_id}] if action_id is not None else []
    msg = {**make_header(HeaderCounter(), "MiR", "mir-1", "instantActions"),
           "actions": [{"actionType": "confirmAction", "actionId": ia, "blockingType": "NONE",
                        "actionParameters": params}]}
    disp.handle(topic("MiR", "mir-1", "instantActions"), json.dumps(msg))


def instant_result(r):
    [s] = r.orders.instant_states
    return s.actionStatus


def info(r, info_type):
    return next((i.infoDescriptor for i in r.overlay().information if i.infoType == info_type), None)


def _to_confirmation(disp, r):
    """Lanza la order y la lleva hasta que `entregar` espera confirmación."""
    send_multi(disp, steps=STEPS)
    finish(r); disp.tick()                 # a1 hecho, a2 lanzado
    finish(r); disp.tick()                 # a2 hecho: espera confirmación


# ----------------------------------------------------------------- config
def test_confirm_en_el_catalogo():
    cat = _parse_catalog({"entregar": {"mission": "m", "confirm": {"timeout_s": 180}}})
    assert cat["entregar"]["confirm"] == {"timeout_s": 180}
    for bad in (True, 180, {}, {"timeout_s": 0}, {"timeout_s": "180"}, {"timeout_s": 60, "otra": 1}):
        with pytest.raises(ConfigError, match="confirm"):
            _parse_catalog({"entregar": {"mission": "m", "confirm": bad}})


def test_confirm_s_solo_de_las_actions_habilitadas(tmp_path):
    from fm.config import load_config
    y = tmp_path / "fleet.yaml"
    y.write_text("actions:\n  entregar: {mission: m, confirm: {timeout_s: 90}}\n  coger: {mission: c}\n"
                 "robots:\n  mir-1: {host: h, actions: [entregar, coger]}\n  mir-2: {host: h, actions: [coger]}\n")
    cfg = load_config(y, tmp_path / ".env")
    assert cfg.robots["mir-1"].confirm_s == {"entregar": 90.0} and cfg.robots["mir-2"].confirm_s == {}


# ---------------------------------------------------------------- tracker
def test_tracker_espera_confirmacion_y_luego_sigue():
    t = OrderTracker("mir-1")
    t.confirm_for = CONFIRM.get
    o = parse_order(multi(steps=STEPS))
    t.accept(o, [Job(a, "j") for a in order_steps(o)], "10")
    t.poll(_Status("FINISHED")); t.next_job(); t.started("11")
    t.poll(_Status("FINISHED"))                     # la mission de entregar terminó
    a = t.active
    assert a.awaiting_confirm and t.busy and not a.advance_due
    assert states_of(t) == [("a1", "FINISHED"), ("a2", "RUNNING"), ("a3", "WAITING")]
    assert not t.confirm_tick(1000.0) and a.confirm_until == 1060.0
    assert not t.confirm_tick(1050.0) and a.confirm_left == 10.0
    t.confirm("confirmada (ia-1)")
    assert a.advance_due and not a.awaiting_confirm
    assert t.overlay().action_states[1].actionResult == "confirmada (ia-1)"


# ------------------------------------------------------------------ flota
def test_el_robot_sigue_ocupado_hasta_que_confirman():
    disp, r, bus, clock, _ = _setup()
    _to_confirmation(disp, r)
    assert executed(r) == ["a1", "a2"] and r.busy
    assert states(r) == [("a1", "FINISHED"), ("a2", "RUNNING"), ("a3", "WAITING")]
    assert info(r, I_CONFIRM_PENDING) == "a2" and info(r, I_CONFIRM_IN) == "60"
    assert disp.tasks.find("p1").confirm_until == clock.t + 60
    send(disp, "o2")                                   # otra order: espera, el robot está ocupado
    clock.t += 30; disp.tick()
    assert executed(r) == ["a1", "a2"] and info(r, I_CONFIRM_IN) == "30"
    assert responses(bus, "o2")[-1]["status"] == QUEUED
    confirm(disp, "a2")
    assert instant_result(r) == "FINISHED"
    disp.tick()                                        # se lanza el paso siguiente
    assert executed(r) == ["a1", "a2", "a3"] and info(r, I_CONFIRM_PENDING) is None
    assert disp.tasks.find("p1").confirm_until is None
    assert r.overlay().action_states[1].actionResult == "confirmada (ia-1)"
    finish(r); disp.tick()
    assert disp.tasks.find("p1").status == FINISHED and responses(bus, "o2")[-1]["status"] == ASSIGNED


def test_sin_confirmacion_se_da_por_hecha_al_vencer_el_plazo():
    disp, r, _, clock, published = _setup()
    _to_confirmation(disp, r)
    clock.t += 59; disp.tick()
    assert executed(r) == ["a1", "a2"]
    clock.t += 1; disp.tick()
    assert executed(r) == ["a1", "a2", "a3"] and published
    assert r.overlay().action_states[1].actionResult == "sin confirmación en 1 min: se da por hecha"


def test_la_ultima_action_con_confirmacion_cierra_la_order_al_confirmar():
    disp, r, _, _, _ = _setup()
    send_multi(disp, steps=(("coger", "a1"), ("entregar", "a2")))
    finish(r); disp.tick(); finish(r); disp.tick()
    assert r.busy and disp.tasks.find("p1").status == ASSIGNED
    confirm(disp)                                      # sin actionId: la que espere
    disp.tick()
    assert disp.tasks.find("p1").status == FINISHED and not r.busy


def test_confirm_action_sin_nada_que_confirmar_o_con_otro_action_id():
    disp, r, _, _, _ = _setup()
    confirm(disp)
    assert instant_result(r) == "FAILED"
    assert "ninguna action espera" in r.orders.instant_errors[0].errorDescription
    send_multi(disp, steps=STEPS)
    finish(r); disp.tick()
    confirm(disp, "a2")                                # aún no ha llegado: su mission está en marcha
    assert instant_result(r) == "FAILED" and "'a2' no espera" in r.orders.instant_errors[0].errorDescription
    finish(r); disp.tick()
    confirm(disp, "a3")
    assert instant_result(r) == "FAILED" and r.orders.active.awaiting_confirm


def test_doble_confirmacion_no_es_un_error():
    disp, r, _, _, _ = _setup()
    _to_confirmation(disp, r)
    confirm(disp, "a2"); confirm(disp, "a2", ia="ia-2")     # doble clic, antes del tick
    assert instant_result(r) == "FINISHED"
    disp.tick()
    confirm(disp, "a2", ia="ia-3")                          # y después, con a3 ya en marcha
    assert instant_result(r) == "FINISHED" and executed(r) == ["a1", "a2", "a3"]


def test_cancel_order_mientras_espera_confirmacion():
    disp, r, _, _, _ = _setup()
    _to_confirmation(disp, r)
    cancel(disp, "p1")
    assert disp.tasks.find("p1").status == CANCELLED and r.driver.cancelled == []   # nada vivo en el robot
    disp.tick()
    assert not r.busy and executed(r) == ["a1", "a2"]
    assert states(r) == [("a1", "FINISHED"), ("a2", "FAILED"), ("a3", "FAILED")]


def test_order_dirigida_tambien_espera():
    disp, r, _, clock, _ = _setup()
    msg = {**make_header(HeaderCounter(), "MiR", "mir-1", "order"), **multi(steps=STEPS[1:])}
    disp.handle(topic("MiR", "mir-1", "order"), json.dumps(msg))
    finish(r); disp.tick()
    assert r.orders.active.awaiting_confirm and executed(r) == ["a2"]
    clock.t += 60; disp.tick()
    assert executed(r) == ["a2", "a3"]


def test_la_carga_no_se_lanza_mientras_espera_confirmacion():
    t = {"now": 0.0}
    d = SimDriver(SimRobotConfig("sim-1", {"entregar"}, battery=21, duration_s=10, drain_pct_per_s=1.0,
                                 charge_duration_s=30), clock=lambda: t["now"])
    cfg = FleetConfig(robots={"sim-1": RobotConfig("sim-1", battery_min=15, action_types=frozenset({"entregar"}),
                                                   confirm_s=CONFIRM)},
                      auto_charge=AutoChargeConfig(battery_floor=20.0))
    r = Robot(cfg.robots["sim-1"], d, cfg.auto_charge)
    r.connect(); r.poll()
    clock = Clock()
    disp = Dispatcher(cfg, {"sim-1": r}, FakeBus({"sim-1": "SIM"}), lambda r: None, clock=clock)
    send_multi(disp, steps=(("entregar", "a1"),))
    t["now"] += 11; r.poll(); disp.tick()      # entregada, batería < 20 %: espera en la mesa
    assert r.orders.active.awaiting_confirm and not r.charge.active
    clock.t += 60; disp.tick()                 # plazo vencido: la order termina
    r.poll()
    assert disp.tasks.find("p1").status == FINISHED and r.charge.active


# ---------------------------------------------------------- reinicio del FM
def _sim_fm(store, t, clock, driver=None):
    d = driver or SimDriver(SimRobotConfig("sim-1", ACTIONS, battery=80, duration_s=10), clock=lambda: t["now"])
    cfg = FleetConfig(robots={"sim-1": RobotConfig("sim-1", action_types=ACTIONS, confirm_s=CONFIRM)})
    r = Robot(cfg.robots["sim-1"], d)
    r.connect(); r.poll()
    return Dispatcher(cfg, {"sim-1": r}, FakeBus({"sim-1": "SIM"}), lambda r: None, tasks=store, clock=clock), r


def test_reinicio_mientras_espera_conserva_el_plazo(tmp_path):
    t, clock = {"now": 0.0}, Clock()
    store = SqliteTaskStore(tmp_path / "cola.sqlite")
    disp, r = _sim_fm(store, t, clock)
    send_multi(disp, steps=STEPS)
    for _ in range(2):
        t["now"] += 11; r.poll(); disp.tick()
    assert r.orders.active.awaiting_confirm
    deadline = clock.t + 60
    assert store.find("p1").confirm_until == deadline
    store.close()
    # El FM se reinicia 40 s después; el robot sigue en la mesa.
    clock.t += 40
    store = SqliteTaskStore(tmp_path / "cola.sqlite")
    disp, r = _sim_fm(store, t, clock, driver=r.driver)
    disp.recover(); r.poll(); disp.tick()
    a = r.orders.active
    assert a.awaiting_confirm and a.confirm_until == deadline and states(r)[1] == ("a2", "RUNNING")
    assert info(r, I_CONFIRM_IN) == "20"
    clock.t += 20; disp.tick()                 # vence el plazo de antes del reinicio
    assert a.index == 2 and len(r.driver._jobs) == 3
    t["now"] += 11; r.poll(); disp.tick()
    assert store.find("p1").status == FINISHED


def test_sqlite_de_antes_gana_la_columna_confirm_until(tmp_path):
    db = tmp_path / "vieja.sqlite"
    con = sqlite3.connect(db)
    con.executescript("""CREATE TABLE tasks (id INTEGER PRIMARY KEY, order_id TEXT NOT NULL,
        update_id INTEGER NOT NULL, action_type TEXT NOT NULL, payload TEXT NOT NULL, status TEXT NOT NULL,
        announced INTEGER NOT NULL DEFAULT 0, serial TEXT, job_id TEXT, step INTEGER NOT NULL DEFAULT 0,
        received_at REAL NOT NULL, assigned_at REAL, finished_at REAL, result TEXT NOT NULL DEFAULT '',
        waiting TEXT NOT NULL DEFAULT '');""")
    con.execute("INSERT INTO tasks (order_id, update_id, action_type, payload, status, received_at) "
                "VALUES ('o1', 0, 'coger', ?, 'QUEUED', 1.0)", (json.dumps(multi("o1")),))
    con.commit(); con.close()
    store = SqliteTaskStore(db)
    [task] = store.alive()
    assert task.confirm_until is None
    task.confirm_until = 123.5
    store.save(task)
    store.close()
    assert SqliteTaskStore(db).alive()[0].confirm_until == 123.5


# ------------------------------------------------------------ Configurador
def test_el_configurador_pone_cambia_y_quita_confirm():
    import yaml
    from fm.config_edit import apply_edits
    from test_config_edit import CAT, _act
    act = lambda **extra: {"actions": {"coger": _act({"mission": "GUID-1", **extra})}}
    new = apply_edits(CAT, act(confirm={"timeout_s": 120}))
    assert yaml.safe_load(new)["actions"]["coger"] == {"mission": "GUID-1", "confirm": {"timeout_s": 120}}
    assert "# Comentario entre bloques" in new
    new2 = apply_edits(new, act(confirm={"timeout_s": 60}))
    assert yaml.safe_load(new2)["actions"]["coger"]["confirm"] == {"timeout_s": 60}
    assert _parse_catalog(yaml.safe_load(new2)["actions"])["coger"]["confirm"] == {"timeout_s": 60}
    assert "confirm" not in yaml.safe_load(apply_edits(new2, act()))["actions"]["coger"]
