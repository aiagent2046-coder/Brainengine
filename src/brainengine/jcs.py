"""Clean-room IETF RFC 8785 (JSON Canonicalization Scheme) & SHA-256 receipt helper.

Zero third-party dependencies. Guarantees `10.0 == 10` and UTF-16 code-unit key sorting
for deterministic verification of BrainEngine & Drydock cryptographic receipts.
"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any


def _format_number(val: int | float) -> str:
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, int):
        return str(val)
    if not math.isfinite(val):
        raise ValueError("RFC 8785 forbids NaN or Infinity in JSON numbers.")
    if val == 0.0:
        return "0"
    if val.is_integer() and abs(val) < (1 << 53):
        return str(int(val))
    return json.dumps(val)


def jcs_canonicalize(obj: Any) -> str:
    """Serializes JSON-compatible Python data per IETF RFC 8785."""
    if obj is None:
        return "null"
    if isinstance(obj, bool):
        return "true" if obj else "false"
    if isinstance(obj, (int, float)):
        return _format_number(obj)
    if isinstance(obj, str):
        return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    if isinstance(obj, (list, tuple)):
        return "[" + ",".join(jcs_canonicalize(item) for item in obj) + "]"
    if isinstance(obj, dict):
        sorted_items = sorted(
            obj.items(),
            key=lambda kv: list(str(kv[0]).encode("utf-16-be")),
        )
        parts = [
            f"{json.dumps(str(k), ensure_ascii=False)}:{jcs_canonicalize(v)}"
            for k, v in sorted_items
        ]
        return "{" + ",".join(parts) + "}"
    raise TypeError(f"Unsupported type for RFC 8785 canonicalization: {type(obj)!r}")


def jcs_sha256(obj: Any) -> str:
    """Computes lowercase hex SHA-256 over the RFC 8785 canonical JSON form."""
    return hashlib.sha256(jcs_canonicalize(obj).encode("utf-8")).hexdigest()
