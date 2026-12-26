"""Read-only parsing of agy usage. No agent call, identity grant or billing decision."""

import json
import re
from datetime import datetime, timedelta, timezone

from .pair import unique


class UnsupportedReport(ValueError):
    """The CLI offered no supported structured representation."""


class InvalidReport(ValueError):
    """Do not override explicit errors, disabled buckets or conflicting records."""


def check(ok):
    if not ok:
        raise InvalidReport("invalid usage report")


def clean(s):
    check(type(s) is str and len(s) < 262144)
    return re.sub(r"\x1b\[[0-9;]*m", "", s).strip("\ufeff \r\n\t")


WINDOWS = ("5h", "weekly")
LABEL = re.compile(r"(?:Five[ -]Hour|5[ -]Hour|Weekly) Limit Remaining", re.IGNORECASE)
ROW = re.compile(
    r"Gemini Models (.+?) ([0-9]{1,3}(?:\.[0-9]{1,6})?)%(?: (.+))?", re.IGNORECASE
)
ZONES = {"JST": 9, "UTC": 0, "GMT": 0}


def window(label):
    check(isinstance(label, str) and LABEL.fullmatch(label))
    return "weekly" if label.lower().startswith("weekly") else "5h"


def reset(value, percent):
    if value is None:
        if percent == 100:
            return 0
        raise UnsupportedReport("missing reset")
    check(type(value) is str)
    body, _, zone = value.rpartition(" ")
    try:
        if zone in ZONES:
            dt = datetime.strptime(body, "%Y-%m-%d %H:%M").replace(
                tzinfo=timezone(timedelta(hours=ZONES[zone]))
            )
        else:
            dt = datetime.fromisoformat(value)
        check(dt.tzinfo is not None)
        return int(dt.timestamp())
    except (ValueError, OverflowError, OSError):
        raise InvalidReport("invalid reset") from None


def assemble(found):
    if set(found) != set(WINDOWS):
        raise UnsupportedReport("missing Gemini window")
    summary = {}
    for key in WINDOWS:
        value, stamp = found[key]
        check(type(value) in (int, float) and 0 <= value <= 100)
        summary[key] = value
        summary[key + "_reset"] = reset(stamp, value)
    return summary


def text_meter(text):
    """Read only Gemini percentages. The last partner row can lack a reset."""
    found = {}
    header = False
    for line in clean(text).splitlines():
        line = " ".join(line.split())
        if line == "Quota:":
            check(not header)
            header = True
        elif line.casefold().startswith("gemini models"):
            match = ROW.fullmatch(line)
            check(header and match)
            label, amount, stamp = match.groups()
            key = window(label)
            check(key not in found)
            found[key] = (float(amount), stamp)
    return assemble(found)


def structured_meter(raw):
    check(
        type(raw) is dict
        and not raw.get("error")
        and raw.get("status", "SUCCESS") == "SUCCESS"
    )
    if "command" in raw:
        command = raw["command"]
        check(
            type(command) is dict
            and command.get("name") == "usage"
            and "groups" not in raw
        )
        raw = command.get("data")
    if type(raw) is not dict or "groups" not in raw:
        raise UnsupportedReport("unknown usage format")
    groups = raw["groups"]
    check(type(groups) is list and all(type(g) is dict for g in groups))
    matching = [g for g in groups if g.get("name") == "Gemini Models"]
    check(len(matching) <= 1)
    if not matching:
        raise UnsupportedReport("no Gemini group")
    group = matching[0]
    check(not group.get("disabled") and type(group.get("buckets")) is list)
    found = {}
    for b in group["buckets"]:
        check(type(b) is dict)
        ident = b.get("id")
        if ident not in ("gemini-5h", "gemini-weekly"):
            check(not (isinstance(b.get("name"), str) and LABEL.fullmatch(b["name"])))
            continue
        key = ident.removeprefix("gemini-")
        check(
            key not in found and not b.get("disabled") and b.get("window", key) == key
        )
        if "name" in b:
            check(window(b["name"]) == key)
        fraction = b.get("remaining_fraction")
        check(type(fraction) in (float, int) and 0 <= fraction <= 1)
        found[key] = (fraction * 100, b.get("reset_time"))
    return assemble(found)


def decode_meter(value):
    text = clean(value)
    if not text.startswith("{"):
        if "Quota:" in text:
            return text_meter(text)
        raise UnsupportedReport("usage output unavailable")
    try:
        obj = json.loads(text, object_pairs_hook=unique)
    except (ValueError, RecursionError):
        raise InvalidReport("ambiguous usage JSON") from None
    return structured_meter(obj)
