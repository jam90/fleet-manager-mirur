#!/usr/bin/env python3
"""Publica una order en vda5050/v3/MiR/fleet/order y espera el order_response.

Si todos los robots están ocupados la order queda en la cola del FM
(`QUEUED`) y el script sigue esperando a que se asigne, como mucho
`--wait` segundos (por defecto 120; Ctrl-C para dejar de esperar: la order
sigue en la cola).

Uso: send_fleet_order.py <actionType> [key=value ...] [--then <actionType> [key=value ...]]...
                           [--order-id X] [--update-id N] [--wait S]

Con `--then`, una order de varios nodos (un paso cada uno, decisión 218):
el FM la da a un robot que pueda hacerlos todos y los lanza en orden.
"""
from __future__ import annotations

import sys

from _common import load, setup_logging
from _mqtt import build_order_steps, connect, parse_cli, parse_kv, publish, wait_for
from fm.vda5050.header import topic


def main() -> None:
    setup_logging()
    opts, segments = parse_cli(sys.argv[1:], ("--order-id", "--update-id", "--wait"))
    order_id = opts.get("--order-id")
    update_id = int(opts.get("--update-id") or 0)
    wait_s = float(opts.get("--wait") or 120.0)
    if any(not seg for seg in segments):
        print(__doc__); sys.exit(2)
    steps = [(seg[0], parse_kv(seg[1:])) for seg in segments]
    action_type = "+".join(a for a, _ in steps)
    cfg = load()
    man = cfg.mqtt.fleet_manufacturer
    order = build_order_steps(man, "fleet", steps, order_id or f"fleet-{__import__('uuid').uuid4().hex[:8]}", update_id)

    c = connect(cfg)
    c.subscribe(topic(man, "fleet", "order_response"), 1)
    publish(c, topic(man, "fleet", "order"), order)
    print(f"[fleet] order {order['orderId']}/{order['orderUpdateId']} {action_type} publicada")
    resp = wait_for(c, topic(man, "fleet", "order_response"),
                    lambda d: d.get("orderId") == order["orderId"], 10)
    if resp is None:
        print("sin order_response en 10 s (¿FM arrancado?)")
    elif resp["status"] == "QUEUED":
        print(f"[fleet] QUEUED (puesto {resp.get('queuePosition')}): {resp.get('description')}")
        resp = wait_for(c, topic(man, "fleet", "order_response"),
                        lambda d: d.get("orderId") == order["orderId"] and d.get("status") != "QUEUED", wait_s)
        if resp is None:
            print(f"sigue en la cola tras {wait_s:.0f} s")
    if resp is not None and resp["status"] == "ASSIGNED":
        print(f"[fleet] ASSIGNED → {resp['assignedSerial']}: {resp.get('description')}")
    elif resp is not None and resp["status"] != "QUEUED":
        print(f"[fleet] {resp['status']} {resp.get('errorType') or ''}: "
              f"{resp.get('errorDescription') or resp.get('description')}")
    c.loop_stop()


if __name__ == "__main__":
    main()
