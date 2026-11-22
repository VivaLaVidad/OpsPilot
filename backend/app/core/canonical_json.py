"""Stable JSON normalization and hashing shared by execution services."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping
from typing import TypeAlias

JSONValue: TypeAlias = None | bool | int | float | str | list["JSONValue"] | dict[str, "JSONValue"]


def normalize_json(value: object, *, path: str = "$") -> JSONValue:
    """Validate JSON-compatible input and recursively copy it into stable built-ins."""
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"Non-finite JSON number at {path}")
        return value
    if isinstance(value, list):
        return [normalize_json(item, path=f"{path}[{index}]") for index, item in enumerate(value)]
    if isinstance(value, Mapping):
        normalized: dict[str, JSONValue] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError(f"JSON object keys must be strings at {path}")
            normalized[key] = normalize_json(item, path=f"{path}.{key}")
        return normalized
    raise TypeError(f"Unsupported JSON value at {path}: {type(value).__name__}")


def canonical_json_hash(payload: Mapping[str, object]) -> str:
    normalized = normalize_json(payload)
    canonical = json.dumps(
        normalized,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()
