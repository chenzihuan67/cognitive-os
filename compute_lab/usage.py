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


def report_groups(raw):
    """Unwrap the two native shapes without using the human response as data."""
    check(
        type(raw) is dict
        and not raw.get("error")
        and raw.get("status", "SUCCESS") == "SUCCESS"
        and not raw.get("disabled")
        and type(raw.get("num_turns", 0)) is int
        and raw.get("num_turns", 0) == 0
    )
    if "command" in raw:
        command = raw["command"]
        check(
            type(command) is dict
            and command.get("name") == "usage"
            and "groups" not in raw
            and not command.get("error")
            and not command.get("disabled")
            and command.get("status", "SUCCESS") == "SUCCESS"
        )
        raw = command.get("data")
    if type(raw) is not dict or "groups" not in raw:
        raise UnsupportedReport("unknown usage format")
    check(
        not raw.get("disabled")
        and not raw.get("error")
        and raw.get("status", "SUCCESS") == "SUCCESS"
    )
    groups = raw["groups"]
    check(type(groups) is list and all(type(g) is dict for g in groups))
    return groups


def group_meter(groups, title, prefix):
    matching = [g for g in groups if g.get("name") == title]
    check(len(matching) <= 1)
    if not matching:
        raise UnsupportedReport("missing quota group")
    group = matching[0]
    check(
        not group.get("disabled")
        and not group.get("error")
        and type(group.get("buckets")) is list
    )
    ids = {prefix + "-" + key: key for key in WINDOWS}
    found = {}
    for b in group["buckets"]:
        check(type(b) is dict)
        ident = b.get("id")
        check(type(ident) is str)
        if ident not in ids:
            check(
                b.get("window") not in WINDOWS
                and not (isinstance(b.get("name"), str) and LABEL.fullmatch(b["name"]))
            )
            continue
        key = ids[ident]
        check(
            key not in found
            and not b.get("disabled")
            and not b.get("error")
            and b.get("window", key) == key
            and b.get("remaining_amount") is None
        )
        if "name" in b:
            check(window(b["name"]) == key)
        fraction = b.get("remaining_fraction")
        check(type(fraction) in (float, int) and 0 <= fraction <= 1)
        found[key] = (fraction * 100, b.get("reset_time"))
    return assemble(found)


def structured_meter(raw):
    return group_meter(report_groups(raw), "Gemini Models", "gemini")


def parse_json_report(text):
    try:
        return json.loads(text, object_pairs_hook=unique)
    except (ValueError, RecursionError):
        raise InvalidReport("ambiguous usage JSON") from None


def check_included_groups(report):
    """A second check for the echo-only, unlabelled consumer quota display."""
    text = clean(report)
    if text.startswith("{"):
        groups = report_groups(parse_json_report(text))
        check(len(groups) == 2)
        group_meter(groups, "Gemini Models", "gemini")
        group_meter(groups, "Claude and GPT models", "3p")
        return
    rows = [" ".join(x.split()) for x in text.splitlines() if x.strip()]
    check(len(rows) == 5 and rows[0] == "Quota:")
    for group in ("Gemini Models", "Claude and GPT models"):
        lines = [x for x in rows[1:] if x.startswith(group + " ")]
        check(len(lines) == 2)
        text_meter(
            "Quota:\n" + "\n".join("Gemini Models" + x[len(group) :] for x in lines)
        )


def decode_meter(value):
    text = clean(value)
    if not text.startswith("{"):
        if "Quota:" in text:
            return text_meter(text)
        raise UnsupportedReport("usage output unavailable")
    return structured_meter(parse_json_report(text))
