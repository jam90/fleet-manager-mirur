#!/usr/bin/env python3
"""Publica una order VDA dirigida a UN robot: vda5050/v3/MiR/<serial>/order.

Uso: send_order.py <serial> <actionType> [key=value ...] [--then <actionType> [key=value ...]]...
                     [--order-id X] [--update-id N]
Con `--then`, una order de varios nodos (un paso cada uno, decisión 218).
Luego observa el `state` del robot unos segundos.
"""
from __future__ import annotations

import sys

from _common import load, manufacturer_for, setup_logging
from _mqtt import build_order_steps, connect, parse_cli, parse_kv, publish, wait_for
from fm.vda5050.header import topic


def main() -> None:
    setup_logging()
    opts, segments = parse_cli(sys.argv[1:], ("--order-id", "--update-id"))
    order_id = opts.get("--order-id")
    update_id = int(opts.get("--update-id") or 0)
    if len(segments[0]) < 2 or any(not seg for seg in segments):
        print(__doc__); sys.exit(2)
    serial, *first = segments[0]
    segments[0] = first
    steps = [(seg[0], parse_kv(seg[1:])) for seg in segments]
    action_type = "+".join(a for a, _ in steps)
    cfg = load()
    man = manufacturer_for(cfg, serial)
    order = build_order_steps(man, serial, steps, order_id, update_id)

    c = connect(cfg)
    publish(c, topic(man, serial, "order"), order)
    print(f"[{serial}] order {order['orderId']}/{order['orderUpdateId']} {action_type} publicada")
    st = wait_for(c, topic(man, serial, "state"),
                  lambda d: d.get("orderId") == order["orderId"] or d.get("errors"), 10)
    if st is None:
        print("sin state del robot en 10 s (¿FM arrancado?)")
    else:
        print(f"[{serial}] state: order={st.get('orderId')}/{st.get('orderUpdateId')} "
              f"acts={[(a['actionType'], a['actionStatus']) for a in st.get('actionStates', [])]}")
        for e in st.get("errors", []):
            print(f"   error {e['errorType']}: {e.get('errorDescription')}")
    c.loop_stop()


if __name__ == "__main__":
    main()
