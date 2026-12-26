"""CPU-only tools. No caller-specified paths, expressions or commands."""

import json
import re
from collections import Counter
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCES = {
    "queue": "6bd5237d599a90150d0fed2a467427ac62147fe159ae9be208bf77b179c6ffec",
    "registry": "4d783f5d956cbfe7d373386df069aa7f4eb0971364b7ed8158cd19c39705eb7d",
    "policy": "d5543695063ea4cda5b0e9391c3b48455bb50ee4d2418242eb0bd5f01c508e06",
    "model_router": "5b0e1389b515546a445e35318f43e1782b4c4aa0c4f935943f6d305d82ed42f6",
    "ollama_adapter": "2a71f6e0e0ae22d1f646308f3f79dcce1789ab0cb2b2d50f1e789fdff42a9bd3",
    "resource_envelope": "046eddad3936aad5b827a17bebeee70c82eb1f50a95ab3713c5a6a4ed754bbe0",
}
OPS = (
    "bundle",
    "layout_report",
    "search",
    "filter",
    "classify",
    "compact",
    "triage",
    "batch",
    "sum",
    "difference",
)


def require(ok):
    if not ok:
        raise ValueError("invalid or out-of-scope request")


def bounded(value, size):
    require(type(value) is str and len(value.encode()) <= size)
    return value


SIZES = (11, 110, 550, 1100)


def layout_sample(rows=11):
    require(type(rows) is int and rows in SIZES)
    source = ROOT / "compute_lab" / "layout-errors.txt"
    require(source.resolve() == source and source.stat().st_size <= 4096)
    sample = source.read_text(encoding="utf8")
    require(
        sha256(sample.encode()).hexdigest()
        == "3989d246aaaa03aa87e0a71c47afc9766b772dc895c6b7ab9f07d215ee932a9d"
    )
    if rows == 11:
        return sample
    headers = sample.splitlines()
    require(len(headers) == 11)
    return "".join(
        f"{header} [batch={batch:03d}]\n"
        for batch in range(rows // 11)
        for header in headers
    )


def validate(op, data):
    require(op in OPS and type(data) is dict)
    if op == "bundle":
        require(set(data) == {"tasks"})
        tasks = data["tasks"]
        require(type(tasks) is list and 1 <= len(tasks) <= 16)
        for task in tasks:
            require(type(task) is dict and set(task) == {"op", "data"})
            require(type(task["op"]) is str and task["op"] != "bundle")
            validate(task["op"], task["data"])
        require(len(json.dumps(tasks, ensure_ascii=False).encode()) <= 262144)
    elif op == "layout_report":
        rows = data.get("rows", 11)
        require(set(data) <= {"rows"} and type(rows) is int and rows in SIZES)
    elif op in ("sum", "difference", "batch"):
        require(set(data) == {"values"})
        values = data["values"]
        require(type(values) is list and 0 < len(values) <= 4096)
        require(all(type(x) is int and abs(x) <= 10**15 for x in values))
        require(op != "difference" or len(values) == 2)
    else:
        keys = (
            {"query"}
            if op == "search"
            else {"query", "text"}
            if op == "filter"
            else {"text"}
        )
        require(set(data) == keys)
        if "query" in keys:
            require(bounded(data["query"], 120).strip())
        if "text" in keys:
            bounded(data["text"], 262144)


def log_text(text):
    # Windows and colour-enabled runners can add a BOM, CRLF and SGR codes.
    # Other terminal control sequences are not interpreted.
    return re.sub(r"\x1b\[[0-9;:]{0,64}m", "", text.removeprefix("\ufeff")).replace(
        "\r\n", "\n"
    )


def triage(text):
    """Extract unittest or Node TAP counts without forwarding raw logs."""
    text = log_text(text)
    # Reject incomplete, duplicated or mixed summaries rather than allowing
    # a successful run to hide a failure from another runner.
    python = re.findall(r"^(?:Ran [0-9]|OK\b|FAILED\b)", text, re.MULTILINE)
    tap = re.findall(
        r"^(#|ℹ) (?:tests|pass|fail|skipped|todo|cancelled)\b", text, re.MULTILINE
    )
    if python:
        require(len(python) == 2 and not tap)
        run = re.search(
            r"^Ran ([0-9]{1,8}) tests? in [0-9]+(?:\.[0-9]+)?s[ \t]*\n"
            r"(?:[ \t]*\n)*(OK|FAILED)(?: \(([^\r\n]+)\))?[ \t]*$",
            text,
            re.MULTILINE,
        )
        require(run)
        count, status, fields = run.groups()
        numbers = {}
        for entry in fields.split(", ") if fields else []:
            match = re.fullmatch(
                r"(errors|failures|skipped|expected failures|unexpected successes)=([0-9]{1,8})",
                entry,
            )
            require(match and match[1] not in numbers)
            numbers[match[1]] = int(match[2])
        failed = sum(
            numbers.get(k, 0) for k in ("errors", "failures", "unexpected successes")
        )
        total = int(count)
        skipped = numbers.get("skipped", 0)
        expected = numbers.get("expected failures", 0)
        passed = total - failed - skipped - expected
        require((status == "OK") == (failed == 0))
        kind = "unittest"
    else:
        require(len(tap) == 6 and len(set(tap)) == 1)
        pairs = re.findall(
            r"^(?:#|ℹ) (tests|pass|fail|skipped|todo|cancelled) ([0-9]{1,8})[ \t]*$",
            text,
            re.MULTILINE,
        )
        summary = {k: int(v) for k, v in pairs}
        require(
            len(pairs) == 6
            and set(summary)
            == {"tests", "pass", "fail", "skipped", "todo", "cancelled"}
        )
        total, passed = summary["tests"], summary["pass"]
        failed = summary["fail"] + summary["cancelled"]
        skipped, expected = summary["skipped"], summary["todo"]
        kind = "tap"
    require(total > 0 and passed >= 0 and total == passed + failed + skipped + expected)
    return {
        "format": kind,
        "total": total,
        "passed": passed,
        "failed": failed,
        "skipped": skipped,
        "expected_or_todo": expected,
    }


def excerpt(line, needle):
    """Keep the first match inside the original (not case-folded) text."""
    if len(line) <= 200 or needle in line[:200].casefold():
        return line[:200]
    offset = line.casefold().index(needle)
    # A single character such as ß may expand during case folding.
    for index, char in enumerate(line):
        offset -= len(char.casefold())
        if offset < 0:
            start = min(max(0, index - 32), len(line) - 200)
            return line[start : start + 200]
    raise ValueError("invalid match offset")


def compute(op, data):
    validate(op, data)
    if op == "bundle":
        # One MCP round trip. Validate every operation before processing any.
        results = []
        remaining = 65536
        for task in data["tasks"]:
            try:
                value = compute(task["op"], task["data"])
                cost = len(json.dumps(value, ensure_ascii=True))
                if cost <= remaining:
                    remaining -= cost
                    item = {"status": "ok", "value": value}
                else:
                    item = {"status": "output_limit"}
            except (ValueError, OSError):
                item = {"status": "invalid_evidence"}
            results.append({"op": task["op"], **item})
        return {"failed": sum(x["status"] != "ok" for x in results), "results": results}
    if op == "triage":
        return triage(data["text"])
    if op == "layout_report":
        sample = layout_sample(data.get("rows", 11))
        return compute("classify", {"text": sample})
    if op in ("sum", "difference", "batch"):
        values = data["values"]
        if op == "batch":
            return {
                "count": len(values),
                "total": sum(values),
                "min": min(values),
                "max": max(values),
            }
        if op == "difference":
            return values[0] - values[1]
        return sum(values)

    if op in ("search", "filter"):
        require(set(data) == ({"query"} if op == "search" else {"query", "text"}))
        needle = bounded(data["query"], 120).casefold()
        require(needle.strip())
        sources = {}
        if op == "search":
            for name, pinned in SOURCES.items():
                path = ROOT / "cognitive_os" / (name + ".py")
                require(path.resolve() == path and path.stat().st_size <= 512000)
                sources[name] = path.read_text(encoding="utf8")
                require(sha256(sources[name].encode()).hexdigest() == pinned)
        else:
            sources["input"] = bounded(data["text"], 262144)
        hits = []
        count = 0
        clipped = False
        for source, text in sources.items():
            for n, line in enumerate(text.splitlines(), 1):
                if needle in line.casefold():
                    count += 1
                    if len(hits) < 20:
                        clipped |= len(line) > 200
                        hits.append([source, n, excerpt(line, needle)])
        return {"count": count, "hits": hits, "truncated": clipped or count > len(hits)}

    require(set(data) == {"text"})
    if op == "compact":
        lines = data["text"].splitlines()
        unique = dict.fromkeys(clean for line in lines if (clean := line.strip()))
        sample = []
        clipped = len(unique) > 16
        for line in unique:
            if len(sample) == 16:
                break
            if len(line) > 240:
                clipped = True
                line = line[:160] + "…" + line[-79:]
            sample.append(line)
        return {
            "lines": len(lines),
            "unique": len(unique),
            "sample": sample,
            "truncated": clipped,
        }
    counts = Counter()
    for line in log_text(data["text"]).splitlines():
        if line.startswith(("ERROR:", "FAIL:")):
            match = re.search(r"\(([a-zA-Z0-9_]{1,80})\.", line)
            counts[match[1] if match else line.partition(":")[0]] += 1
        elif level := re.match(r"^(ERROR|FAIL|WARNING|FATAL)(?=[:\s]|$)", line):
            counts[level[1]] += 1
    return {
        "total": counts.total(),
        "counts": dict(counts.most_common(50)),
        "truncated": len(counts) > 50,
    }
