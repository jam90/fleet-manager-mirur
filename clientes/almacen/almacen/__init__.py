"""Módulo almacén: convierte un pedido de piezas en una order VDA 5050 de
varios nodos para el Fleet Manager (plan en `clientes/almacen/docs/plan.md`).

- `datos`: carga y valida los datos del almacén (piezas, ubicaciones,
  destinos, cogidas y cómo se llaman las actions del FM).
- `pedido`: lee un pedido, lo valida línea a línea y lo traduce a order.

Las dos partes son puras (sin red ni MQTT) para poder probarlas sin FM.
"""
