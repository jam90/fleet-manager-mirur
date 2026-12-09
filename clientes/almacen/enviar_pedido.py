#!/usr/bin/env python3
"""Hace un pedido al almacén sin la voz y lo sigue hasta que termina.

Uso: enviar_pedido.py <destino> <pieza>=<cantidad> [...] [--id X] [--robot S] [--no-seguir]

  enviar_pedido.py mesa contactor=2 "tornillo M8=3"

Destino y piezas, por su nombre o un sinónimo de los datos del almacén
(`ALMACEN_DATOS`, o `datos-ejemplo.yaml`). Mientras sigue el pedido:
Enter = «Listo» (cuando espera a que descarguen), `c` + Enter = cancelar,
Ctrl-C = dejar de mirar (el pedido sigue).

`--robot mir-2`: para probar en un robot concreto, la order va a su topic
`order` y no a `fleet/order` (sin asignador ni cola; si el FM la rechaza,
lo dice el `state` del robot y el log del FM).

De momento el script hace de módulo él mismo: traduce, publica y apunta el
pedido en el mismo fichero que usará el servicio (`ALMACEN_PEDIDOS`).
"""
from __future__ import annotations

import logging
import queue
import sys
import threading
import time
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path[:0] = [str(AQUI), str(AQUI.parent.parent)]

from almacen import config  # noqa: E402
from almacen.datos import DatosInvalidos, cargar  # noqa: E402
from almacen.fm_mqtt import FmMqtt  # noqa: E402
from almacen.pedido import PedidoRechazado  # noqa: E402
from almacen.registro import Registro  # noqa: E402
from almacen.seguimiento import ESPERANDO_DESCARGA  # noqa: E402
from almacen.servicio import Almacen, NoSePuede  # noqa: E402


def leer_args(argv: list[str]) -> tuple[dict, dict]:
    opts = {"--id": None, "--robot": None, "--no-seguir": False}
    resto = []
    it = iter(argv)
    for a in it:
        if a in ("--id", "--robot"):
            opts[a] = next(it, None)
        elif a == "--no-seguir":
            opts["--no-seguir"] = True
        else:
            resto.append(a)
    if len(resto) < 2 or any("=" not in x for x in resto[1:]):
        print(__doc__)
        sys.exit(2)
    # `rpartition`: el nombre de la pieza puede llevar espacios o comas, el número no.
    objetos = [{"tipo": t.strip(), "cantidad": n.strip()}
               for t, _, n in (x.rpartition("=") for x in resto[1:])]
    pedido = {"actionType": "pedido", "params": {"lugar": resto[0], "objetos": objetos}}
    if opts["--id"]:
        pedido["orderId"] = opts["--id"]
    return pedido, opts


def teclado(cola: queue.Queue) -> None:
    for linea in sys.stdin:
        cola.put(linea.strip().lower())


def main() -> None:
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
    pedido, opts = leer_args(sys.argv[1:])
    cfg = config.cargar()
    try:
        datos = cargar(cfg.datos)
    except DatosInvalidos as e:
        print(e)
        sys.exit(1)
    if cfg.datos_de_ejemplo:
        print(f"(datos de ejemplo: {cfg.datos.name}; los reales se señalan con ALMACEN_DATOS)")

    bus = FmMqtt(cfg.mqtt_host, cfg.mqtt_port, cfg.fleet_manufacturer)
    almacen = Almacen(datos, Registro(cfg.pedidos), bus)
    robot = opts["--robot"]
    if robot:
        # Su `manufacturer` sale de su state: se espera a ver uno.
        fin = time.monotonic() + 5
        while robot not in bus.fabricante and time.monotonic() < fin:
            bus.atender(almacen, espera_s=0.5)
        if robot not in bus.fabricante:
            print(f"no llega el state de {robot} (¿nombre bien escrito? ¿FM en marcha?)")
            bus.cerrar()
            sys.exit(1)
    try:
        seg, es_nuevo = almacen.pedir(pedido, robot=robot)
    except PedidoRechazado as e:
        print("pedido rechazado:")
        for m in e.motivos:
            print(f"  - {m.linea + ': ' if m.linea else ''}{m.motivo}")
        bus.cerrar()
        sys.exit(1)
    if not es_nuevo:
        print(f"el pedido {seg.id} ya existía ({seg.estado}): no se vuelve a enviar")
    else:
        print(f"pedido {seg.id} → {seg.destino}")
        for i, p in enumerate(seg.pasos, start=1):
            print(f"  {i}. {p.parada}: {p.que}")
    if opts["--no-seguir"] or seg.terminado:
        bus.cerrar()
        return

    print("Enter = «Listo» · c + Enter = cancelar · Ctrl-C = dejar de mirar")
    teclas: queue.Queue = queue.Queue()
    threading.Thread(target=teclado, args=(teclas,), daemon=True).start()
    visto = None
    try:
        while not seg.terminado:
            bus.atender(almacen, espera_s=0.5)
            while not teclas.empty():
                tecla = teclas.get()
                try:
                    if tecla == "c":
                        almacen.cancelar(seg.id)
                        print("  cancelación enviada")
                    elif seg.estado == ESPERANDO_DESCARGA:
                        almacen.listo(seg.id)
                        print("  «Listo» enviado")
                    else:
                        print(f"  todavía no espera a que descarguen ({seg.estado})")
                except (NoSePuede, RuntimeError) as e:
                    print(f"  {e}")
            ahora = (seg.estado, seg.detalle)
            if ahora != visto:
                plazo = f" (quedan {seg.plazo_s} s)" if seg.plazo_s is not None else ""
                print(f"[{seg.estado}] {seg.detalle}{plazo}")
                visto = ahora
    except KeyboardInterrupt:
        print(f"\ndejo de mirar; el pedido {seg.id} sigue ({seg.estado})")
    bus.cerrar()


if __name__ == "__main__":
    main()
