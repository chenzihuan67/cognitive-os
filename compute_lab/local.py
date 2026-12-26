"""CPU-only tools. No caller-specified paths, expressions or commands."""
from collections import Counter
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ("queue", "registry", "policy", "model_router", "ollama_adapter", "resource_envelope")
OPS = ("search", "filter", "classify", "compact", "batch", "sum", "difference")


def require(ok):
    if not ok:
        raise ValueError("invalid or out-of-scope request")


def bounded(value, size):
    require(type(value) is str and len(value.encode()) <= size)
    return value


def compute(op, data):
    require(op in OPS and type(data) is dict)
    if op in ("sum", "difference", "batch"):
        require(set(data) == {"values"})
        values = data["values"]
        require(type(values) is list and 0 < len(values) <= 4096)
        require(all(type(x) is int and abs(x) <= 10**15 for x in values))
        if op == "batch":
            return dict(count=len(values), total=sum(values), min=min(values), max=max(values))
        if op == "difference":
            require(len(values) == 2)
            return values[0] - values[1]
        return sum(values)

    if op in ("search", "filter"):
        require(set(data) == ({"query"} if op == "search" else {"query", "text"}))
        needle = bounded(data["query"], 120).casefold()
        require(needle.strip())
        sources = {}
        if op == "search":
            for name in SOURCES:
                path = ROOT / "cognitive_os" / (name + ".py")
                require(path.resolve() == path and path.stat().st_size <= 512000)
                sources[name] = path.read_text(encoding="utf8")
        else:
            sources["input"] = bounded(data["text"], 262144)
        hits = []
        count = 0
        for source, text in sources.items():
            for n, line in enumerate(text.splitlines(), 1):
                if needle in line.casefold():
                    count += 1
                    if len(hits) < 20:
                        hits.append([source, n, line[:200]])
        return dict(count=count, hits=hits, truncated=count > len(hits))

    require(set(data) == {"text"})
    lines = bounded(data["text"], 262144).splitlines()
    if op == "compact":
        unique = list(dict.fromkeys(line.strip()[:240] for line in lines if line.strip()))
        return dict(lines=len(lines), unique=len(unique), sample=unique[:16],
                    truncated=len(unique) > 16 or any(len(line.strip()) > 240 for line in lines))
    counts = Counter()
    for line in lines:
        if line.startswith(("ERROR:", "FAIL:")):
            match = re.search(r"\(([a-zA-Z0-9_]{1,80})\.", line)
            counts[match[1] if match else line.partition(":")[0]] += 1
        elif line.startswith(("WARNING ", "ERROR ", "FATAL ")):
            counts[line.split()[0]] += 1
    return dict(total=counts.total(), counts=dict(counts.most_common(50)), truncated=len(counts)>50)
