"""Decode only an Antigravity CLI MCP output field, never a model answer."""

import json
import re

from .local import require
from .pair import unique

# Native 1.6.4 adds this display line to a slow MCP call, e.g. "Duration: 29s".
_DURATION = re.compile(r"Duration: (?:0|[1-9][0-9]{0,2})s\r?\n")


def tool_output(raw, *, expected=None):
    require(type(raw) is str and 0 < len(raw) <= 262144)
    prefix = _DURATION.match(raw)
    if prefix:
        raw = raw[prefix.end() :]
    value = json.loads(raw, object_pairs_hook=unique)
    require(type(value) is dict)
    # JSON booleans, numbers and numeric strings must stay distinct.
    canonical = json.dumps(value, sort_keys=True, allow_nan=False)
    if expected is not None:
        require(canonical == json.dumps(expected, sort_keys=True, allow_nan=False))
    return value
