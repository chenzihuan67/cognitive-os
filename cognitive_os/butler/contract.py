"""Shared schemas. The bridge has no Studio or filesystem authority."""
import re

VERSION = 1
ID = dict(type="string", pattern="^[0-9a-f]{32}$", maxLength=32)
OFFSET = dict(type="integer", minimum=0, maximum=100000)
REV = dict(type="integer", minimum=1, maximum=2147483647)
NOTE = dict(type="string", minLength=1, maxLength=180)


def obj(**fields):
    return dict(type="object", properties=fields, required=list(fields), additionalProperties=False)


def choice(*values):
    return dict(type="string", enum=list(values))


SCHEMAS = {
    "system_status": obj(),
    "engine_status": obj(engine=choice("report", "ollama", "comfy")),
    "task_list": obj(offset=OFFSET),
    "task_get": obj(task_id=ID),
    "asset_list": obj(offset=OFFSET),
    "update_check": obj(),
    "task_propose": obj(project_id=ID, kind=choice("report"),
                        typed_payload=obj(sample=choice("totals", "missing", "invalid"))),
    "task_cancel_queued": obj(task_id=ID, expected_revision=REV),
    "lesson_propose": obj(task_id=ID, evidence_ref=REV, method=NOTE,
                          scope=choice("report"), counterexample=NOTE,
                          replaces={"type": "string", "pattern": "^(none|[0-9a-f]{32})$", "maxLength": 32}),
}
MUTATIONS = frozenset(("task_propose", "task_cancel_queued", "lesson_propose"))
for name in MUTATIONS:
    SCHEMAS[name] = obj(request_id=ID, **SCHEMAS[name]["properties"])


def valid(schema, value):
    kind = schema["type"]
    if kind == "object":
        props = schema["properties"]
        return (type(value) is dict and value.keys() == props.keys()
                and all(valid(props[k], v) for k, v in value.items()))
    if kind == "integer":
        return type(value) is int and schema["minimum"] <= value <= schema["maximum"]
    return (type(value) is str and value.strip() and value.isprintable()
            and len(value) <= schema.get("maxLength", 64)
            and ("enum" not in schema or value in schema["enum"])
            and re.fullmatch(schema.get("pattern", ".*"), value) is not None)
