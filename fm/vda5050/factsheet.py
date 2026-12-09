"""`factsheet` VDA 5050 (§6.11): ficha del robot y del protocolo que soporta.

Lo construye el core a partir de dos ganchos opcionales del driver
(`describe_robot()` → ficha técnica, `describe_actions()` → actionTypes con
sus parámetros) más los límites del propio FM (una action por order, sin
edges, instantActions soportadas). Se publica retained al arrancar y al
recibir `factsheetRequest`.
"""
from __future__ import annotations

from fm.adapters.base import ActionInfo, RobotSpec, describe_actions
from fm.vda5050.state import drop_none
from fm.vda5050.order import MAX_NODE_ACTIONS, MAX_ORDER_NODES

# instantActions que atiende el core (fm/instant.py)
INSTANT_ACTIONS = ("startPause", "stopPause", "cancelOrder", "stateRequest", "factsheetRequest",
                   "startMaintenance", "stopMaintenance",   # propias: mantenimiento (decisión 167)
                   "retryIdleReturn",                       # propia: vuelta a la espera (decisión 171)
                   "clearErrors",                           # propia: reset y reanudar (decisión 173)
                   "confirmAction")                         # propia: dar por buena una action (decisión 223)

# Límites del FM, no del robot: los que impone el ciclo de orders (decisión 218;
# antes, un nodo y una action, decisiones 10/11).
PROTOCOL_LIMITS = {
    "maximumStringLengths": {"maximumMessageLength": 65536, "maximumIdLength": 128, "idNumericalOnly": False},
    "maximumArrayLengths": {"order.nodes": MAX_ORDER_NODES, "order.edges": MAX_ORDER_NODES - 1,
                            "node.actions": MAX_NODE_ACTIONS,
                            "instantActions": 8, "actions.actionsParameters": 16},
    "timing": {"minimumOrderInterval": 0.5, "minimumStateInterval": 1.0, "defaultStateInterval": 1.0},
}

# Campos opcionales de order/instantActions que el FM lee. Lo que no está
# aquí se ignora (p.ej. edges, nodePosition: el robot navega con sus missions).
OPTIONAL_PARAMETERS = [
    {"parameter": "order.nodes.actions.actionParameters", "support": "SUPPORTED",
     "description": "se traducen a los inputs de la misión (position_inputs/required_inputs)"},
    {"parameter": "order.nodes.actions.blockingType", "support": "SUPPORTED",
     "description": "se acepta cualquier valor; una sola action por order"},
]


def _generic_spec(name: str) -> RobotSpec:
    return RobotSpec(name, description=f"driver '{name}' sin ficha técnica")


def _param_description(p) -> str:
    if p.kind == "position" and p.choices:
        return f"nombre de posición: {', '.join(p.choices)}" if len(p.choices) <= 10 \
            else f"nombre de posición ({len(p.choices)} conocidas)"
    if p.kind == "tool" and p.choices:          # decisión 184: el nombre, del catálogo `tools:`
        return f"herramienta: {', '.join(p.choices)}"
    if p.kind == "number" and (p.min is not None or p.max is not None):
        lo = "-∞" if p.min is None else f"{p.min:g}"
        hi = "∞" if p.max is None else f"{p.max:g}"
        return f"number en [{lo}, {hi}]"
    return p.kind


def _action(a: ActionInfo) -> dict:
    return {
        "actionType": a.action_type,
        "actionDescription": a.description or None,
        "actionScopes": ["NODE"],
        "actionParameters": [{"key": p.key, "valueDataType": "NUMBER" if p.kind == "number" else "STRING",
                              "isOptional": not p.required, "description": _param_description(p)}
                             for p in a.params] or None,
        "blockingTypes": ["NONE", "SOFT", "HARD"],
        "pauseAllowed": True,      # startPause
        "cancelAllowed": True,     # cancelOrder
    }


def build_factsheet(header: dict, actions: list[ActionInfo], spec: RobotSpec | None,
                    driver_name: str = "") -> dict:
    spec = spec or _generic_spec(driver_name or header.get("manufacturer", "?"))
    mobile_actions = [_action(a) for a in actions]
    mobile_actions += [{"actionType": t, "actionScopes": ["INSTANT"], "blockingTypes": ["NONE"],
                        "pauseAllowed": False, "cancelAllowed": False} for t in INSTANT_ACTIONS]
    fs = {
        **header,
        "typeSpecification": {
            "seriesName": spec.series_name,
            "seriesDescription": spec.description or None,
            "mobileRobotKinematics": spec.kinematics,
            "mobileRobotClass": spec.robot_class,
            "maximumLoadMass": spec.max_load_kg,
            "localizationTypes": list(spec.localization_types),
            "navigationTypes": list(spec.navigation_types),
        },
        "physicalParameters": {
            "minimumSpeed": spec.min_speed, "maximumSpeed": spec.max_speed,
            "maximumAcceleration": spec.max_acceleration, "maximumDeceleration": spec.max_deceleration,
            "minimumHeight": spec.height, "maximumHeight": spec.height,
            "width": spec.width, "length": spec.length,
        },
        "protocolLimits": PROTOCOL_LIMITS,
        "protocolFeatures": {"optionalParameters": OPTIONAL_PARAMETERS, "mobileRobotActions": mobile_actions},
        "mobileRobotGeometry": {},
        "loadSpecification": {},
    }
    return drop_none(fs)


def factsheet_for(header: dict, driver, action_types: list[str] | None = None,
                  driver_name: str = "") -> dict:
    """Factsheet de un robot a partir de su driver (ganchos opcionales)."""
    actions = describe_actions(driver, action_types)
    describe_robot = getattr(driver, "describe_robot", None)
    spec = describe_robot() if describe_robot else None
    return build_factsheet(header, actions, spec, driver_name)
