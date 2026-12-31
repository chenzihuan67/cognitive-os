"""Read-only coverage check. No release judgment or machine operations."""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]


def table(text, pattern, count):
    rows = {}
    for line in text.splitlines():
        if not line.startswith("|"):
            continue
        cells = [s.strip() for s in line.split("|")[1:-1]]
        if not cells or not re.fullmatch(pattern, cells[0]):
            continue
        key = cells[0][:2].strip()
        if key in rows or not all(cells) or len(cells) != count:
            raise ValueError("duplicate or incomplete row " + key)
        rows[key] = cells
    return rows


def ids(size):
    return {f"{i:02d}" for i in range(1, size + 1)}


def check(read, exists):
    original = table(read("PRODUCT-CAPABILITY-REGISTER.zh-CN.md"), r"\d\d", 3)
    prior = table(read("research/V4-R1-47.md"), r"\d\d", 5)
    pool = table(read("research/V4-64.md"), r"\d\d", 4)
    if original.keys() != ids(47) or prior.keys() != ids(47) or pool.keys() != ids(64):
        raise ValueError("incomplete requirement or task register")
    if any(original[k][1] != prior[k][1] for k in original):
        raise ValueError("requirement renamed")
    journeys, handoff, preflight = [
        table(read(file), r"[A-H] .+", 4) for file in (
            "PRODUCT-JOURNEY-ACCEPTANCE.zh-CN.md", "research/E3-WINDOWS-3090-HANDOFF-A10.md",
            "research/V4-PREFLIGHT.md")]
    if any(rows.keys() != set("ABCDEFGH") for rows in (journeys, handoff, preflight)):
        raise ValueError("incomplete journey register")
    covered = set()
    for key, row in journeys.items():
        linked = set()
        for part in handoff[key][1].split(","):
            bounds = part.split("–")
            linked.update(f"{i:02d}" for i in range(int(bounds[0]), int(bounds[-1])+1))
        if linked != set(row[1].split(",")) or not linked <= original.keys():
            raise ValueError("journey requirements differ " + key)
        covered.update(linked)
        if not set(preflight[key][1].split(",")) <= pool.keys():
            raise ValueError("unknown task " + key)
        modules = re.findall(r"tests(?:_browser)?\.\w+", preflight[key][2])
        if not modules or not all(exists(module.replace(".", "/") + ".py") for module in modules):
            raise ValueError("missing evidence module " + key)
    if covered != ids(47):
        raise ValueError("requirements missing from journeys")
    return "V4_PREFLIGHT_LINKS_OK requirements=47 tasks=64 journeys=8 E3=UNVERIFIED"


if __name__ == "__main__":
    print(check(lambda name: (ROOT / "docs" / name).read_text(encoding="utf-8"),
                lambda name: (ROOT / name).is_file()))
