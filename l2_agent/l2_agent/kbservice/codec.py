"""
The service's wire format: one JSON object per line. Besides JSON it carries tuples, NaN, dicts with other keys than
strings and the few dataclasses the answers hold (:data:`TYPES`), so an answer decodes to the same Python value the
reference gave in the service.
"""

from __future__ import annotations

import dataclasses
import json
import math
from typing import Any

#: dataclasses an answer may hold, by name (filled by :func:`register`, or on first use by :func:`_known`)
TYPES: dict[str, type] = {}


def _known() -> None:
    """The dataclasses of the API's answers (imported when first needed: they live in the agent's modules)."""
    from ..knowledge import Area, Point  # noqa: PLC0415
    from ..signs.catalog import Box, Dungeon  # noqa: PLC0415
    from ..travel import Hop  # noqa: PLC0415

    register(Point, Area, Hop, Box, Dungeon)


def _type(name: str) -> type:
    if name not in TYPES:
        _known()
    return TYPES[name]


def register(*classes: type) -> None:
    """Let these dataclasses travel (both sides register the same ones)."""
    for cls in classes:
        TYPES[cls.__name__] = cls


def _to_wire(value: Any) -> Any:
    if isinstance(value, bool) or value is None or isinstance(value, (int, str)):
        return value
    if isinstance(value, float):
        return {"__f": "nan"} if math.isnan(value) else value
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        name = type(value).__name__
        if name not in TYPES:
            _known()
        if TYPES.get(name) is not type(value):
            raise TypeError(f"{name} is not registered with the codec")
        return {"__t": name, "f": [_to_wire(getattr(value, f.name)) for f in dataclasses.fields(value)]}
    if isinstance(value, tuple):
        return {"__tuple": [_to_wire(v) for v in value]}
    if isinstance(value, (set, frozenset)):
        return {"__set": [_to_wire(v) for v in sorted(value, key=repr)]}
    if isinstance(value, list):
        return [_to_wire(v) for v in value]
    if isinstance(value, dict):
        if all(isinstance(k, str) and not k.startswith("__") for k in value):
            return {k: _to_wire(v) for k, v in value.items()}
        return {"__dict": [[_to_wire(k), _to_wire(v)] for k, v in value.items()]}
    if getattr(value, "ndim", 0) and hasattr(value, "tolist"):  # a numpy array
        return _to_wire(value.tolist())
    if hasattr(value, "item") and hasattr(value, "dtype"):  # a numpy scalar
        return _to_wire(value.item())
    raise TypeError(f"cannot send a {type(value).__name__}")


def _from_wire(value: Any) -> Any:
    if isinstance(value, list):
        return [_from_wire(v) for v in value]
    if not isinstance(value, dict):
        return value
    if "__f" in value:
        return math.nan
    if "__t" in value:
        cls = _type(value["__t"])
        return cls(*(_from_wire(v) for v in value["f"]))
    if "__tuple" in value:
        return tuple(_from_wire(v) for v in value["__tuple"])
    if "__set" in value:
        return {_from_wire(v) for v in value["__set"]}
    if "__dict" in value:
        return {_from_wire(k): _from_wire(v) for k, v in value["__dict"]}
    return {k: _from_wire(v) for k, v in value.items()}


def dumps(value: Any) -> bytes:
    """One line, ending with a newline."""
    return json.dumps(_to_wire(value), separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode() + b"\n"


def loads(line: bytes | str) -> Any:
    return _from_wire(json.loads(line))
