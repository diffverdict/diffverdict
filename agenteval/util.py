"""Small helpers shared by graders: dotted-path lookup, subset matching, a JSON-schema subset."""

from __future__ import annotations

import json
import re
from typing import Any

_MISSING = object()


def get_path(data: Any, path: str, default: Any = _MISSING) -> Any:
    """Look up ``a.b.0.c`` in nested dicts/lists. Raises KeyError if absent and no default."""
    if path in ("", "$", None):
        return data
    cur = data
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, list) and part.lstrip("-").isdigit() and -len(cur) <= int(part) < len(cur):
            cur = cur[int(part)]
        else:
            if default is _MISSING:
                raise KeyError(path)
            return default
    return cur


def has_path(data: Any, path: str) -> bool:
    return get_path(data, path, default=_MISSING_SENTINEL) is not _MISSING_SENTINEL


_MISSING_SENTINEL = object()


def is_subset(expected: Any, actual: Any) -> bool:
    """True if ``expected`` is contained in ``actual`` (dict keys recursively, list items in order-free way)."""
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            return False
        return all(k in actual and is_subset(v, actual[k]) for k, v in expected.items())
    if isinstance(expected, list):
        if not isinstance(actual, list):
            return False
        remaining = list(actual)
        for item in expected:
            for i, cand in enumerate(remaining):
                if is_subset(item, cand):
                    remaining.pop(i)
                    break
            else:
                return False
        return True
    if isinstance(expected, str) and isinstance(actual, str):
        return expected == actual
    if isinstance(expected, (int, float)) and isinstance(actual, (int, float)) and not isinstance(expected, bool):
        return abs(expected - actual) < 1e-9
    return expected == actual


def normalize_text(s: str) -> str:
    return re.sub(r"\s+", " ", s.strip().lower())


def parse_json_loose(text: str) -> Any:
    """Parse JSON from agent output, tolerating ```json fences and surrounding prose."""
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    for open_c, close_c in (("{", "}"), ("[", "]")):
        start, end = text.find(open_c), text.rfind(close_c)
        if start != -1 and end > start:
            try:
                return json.loads(text[start : end + 1])
            except json.JSONDecodeError:
                continue
    raise ValueError("no JSON found in output")


_TYPES = {
    "object": dict,
    "array": list,
    "string": str,
    "boolean": bool,
    "null": type(None),
}


def validate_schema(value: Any, schema: dict[str, Any], path: str = "$") -> list[str]:
    """Validate against a practical JSON-Schema subset. Returns a list of error strings."""
    errors: list[str] = []
    t = schema.get("type")
    if t:
        types = t if isinstance(t, list) else [t]
        ok = False
        for ty in types:
            if ty == "number":
                ok |= isinstance(value, (int, float)) and not isinstance(value, bool)
            elif ty == "integer":
                ok |= isinstance(value, int) and not isinstance(value, bool)
            elif ty in _TYPES:
                ok |= isinstance(value, _TYPES[ty]) and not (ty != "boolean" and isinstance(value, bool))
        if not ok:
            return [f"{path}: expected {t}, got {type(value).__name__}"]
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: {value!r} not in {schema['enum']}")
    if "const" in schema and value != schema["const"]:
        errors.append(f"{path}: expected {schema['const']!r}")
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            errors.append(f"{path}: shorter than {schema['minLength']}")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errors.append(f"{path}: longer than {schema['maxLength']}")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errors.append(f"{path}: does not match {schema['pattern']}")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{path}: {value} < {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{path}: {value} > {schema['maximum']}")
    if isinstance(value, dict):
        for req in schema.get("required", []):
            if req not in value:
                errors.append(f"{path}: missing required '{req}'")
        props = schema.get("properties", {})
        for k, v in value.items():
            if k in props:
                errors.extend(validate_schema(v, props[k], f"{path}.{k}"))
            elif schema.get("additionalProperties") is False:
                errors.append(f"{path}: unexpected property '{k}'")
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            errors.append(f"{path}: fewer than {schema['minItems']} items")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errors.append(f"{path}: more than {schema['maxItems']} items")
        if "items" in schema:
            for i, item in enumerate(value):
                errors.extend(validate_schema(item, schema["items"], f"{path}[{i}]"))
    return errors


def compare_value(actual: Any, spec: dict[str, Any]) -> tuple[bool, str]:
    """Apply a comparison spec such as {"equals": 3}, {"gte": 1}, {"in": [..]}, {"contains": "x"}."""
    checks = []
    if "equals" in spec:
        checks.append((is_subset(spec["equals"], actual) and is_subset(actual, spec["equals"]), f"== {spec['equals']!r}"))
    if "subset" in spec:
        checks.append((is_subset(spec["subset"], actual), f"contains subset {spec['subset']!r}"))
    if "in" in spec:
        checks.append((actual in spec["in"], f"in {spec['in']!r}"))
    if "not_equals" in spec:
        checks.append((actual != spec["not_equals"], f"!= {spec['not_equals']!r}"))
    if "contains" in spec:
        checks.append((spec["contains"] in actual if isinstance(actual, (str, list, dict)) else False, f"contains {spec['contains']!r}"))
    for op, fn in (("gt", lambda a, b: a > b), ("gte", lambda a, b: a >= b), ("lt", lambda a, b: a < b), ("lte", lambda a, b: a <= b)):
        if op in spec:
            try:
                checks.append((fn(actual, spec[op]), f"{op} {spec[op]!r}"))
            except TypeError:
                checks.append((False, f"{op} {spec[op]!r} (incomparable)"))
    if not checks:
        return True, "exists"
    failed = [desc for ok, desc in checks if not ok]
    if failed:
        return False, f"got {actual!r}, expected " + " and ".join(failed)
    return True, "ok"
