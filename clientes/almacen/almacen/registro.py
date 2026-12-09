"""Los pedidos del módulo, en un fichero JSON propio (plan fase 3: «los
pedidos se guardan en un fichero propio del módulo, para no perderlos si
se reinicia»).

Un JSON y no SQLite: son pocos, se leen enteros al arrancar y así se pueden
mirar con un editor. Se escribe en un temporal y se renombra (`os.replace`
es atómico): si el proceso muere a mitad, queda el fichero anterior entero,
nunca uno a medias.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from .seguimiento import Seguimiento


class Registro:
    def __init__(self, ruta: str | Path | None):
        """`ruta=None`: solo en memoria (tests)."""
        self.ruta = Path(ruta) if ruta else None
        self.pedidos: dict[str, Seguimiento] = {}
        if self.ruta and self.ruta.exists():
            crudo = json.loads(self.ruta.read_text(encoding="utf-8"))
            self.pedidos = {d["id"]: Seguimiento.from_dict(d) for d in crudo.get("pedidos", [])}

    def get(self, pedido_id: str) -> Seguimiento | None:
        return self.pedidos.get(pedido_id)

    def vivos(self) -> list[Seguimiento]:
        return [s for s in self.pedidos.values() if not s.terminado]

    def todos(self) -> list[Seguimiento]:
        """El más reciente primero."""
        return sorted(self.pedidos.values(), key=lambda s: s.creado, reverse=True)

    def guardar(self, seg: Seguimiento | None = None) -> None:
        if seg is not None:
            self.pedidos[seg.id] = seg
        if self.ruta is None:
            return
        self.ruta.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.ruta.with_suffix(self.ruta.suffix + ".tmp")
        datos = {"pedidos": [s.as_dict() for s in self.pedidos.values()]}
        tmp.write_text(json.dumps(datos, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.ruta)
