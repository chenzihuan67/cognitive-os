"""Read-only, project-free tool for a caller and the trusted Studio console."""
import json
from .templates import TEMPLATES, COLORS
from .snapshots import compare


def preview(current, template, color):
    version, old, tone = current
    if not (type(version) is int and 0 <= version < 2**63 - 1 and
            all(type(v) is str for v in (old, tone, template, color)) and
            old in TEMPLATES and template in TEMPLATES and tone in COLORS and color in COLORS):
        raise ValueError("unsupported proposal")
    return compare((version, old, tone), (version + 1, template, color))


def request(raw):
    def unique(items):
        fields = dict(items)
        if len(fields) != len(items):
            raise ValueError("duplicate field")
        return fields
    if len(raw) > 1024:
        raise ValueError("oversize")
    obj = json.loads(raw, object_pairs_hook=unique)
    if (type(obj) is not dict or set(obj) != {"current", "template", "color"}
            or type(obj["current"]) is not list or len(obj["current"]) != 3):
        raise ValueError("bad proposal")
    return preview(**obj)
