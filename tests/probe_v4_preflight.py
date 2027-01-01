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


def cross_check(read, original, prior, pool):
    rows = table(read("research/V4-CROSS-47.md"), r"\d\d", 5)
    if rows.keys() != original.keys():
        raise ValueError("incomplete cumulative evidence")
    referenced = set()
    actual = set()
    for key, (_, name, tasks, grade, evidence) in rows.items():
        links = tasks.split(",")
        if (name != original[key][1] or grade != prior[key][2] or links != sorted(set(links))
                or not set(links) <= pool.keys()):
            raise ValueError("incorrect cumulative reference " + key)
        referenced.update(links)
        if evidence == "—":
            continue
        for proof in evidence.split("；"):
            match = re.fullmatch(r"(\d\d[a-z]+(?:/\d\d[a-z]+)*) .+ E[012]", proof)
            if not match:
                raise ValueError("invalid incremental evidence " + key)
            for tag in match[1].split("/"):
                if tag[:2] not in links or (key, tag) in actual:
                    raise ValueError("unlinked or duplicate evidence " + key)
                actual.add((key, tag))
    if referenced != pool.keys():
        raise ValueError("unmapped V4 task")
    expected = set()
    for section in re.split(r"^### V4-", read("../HANDOFF.md"), flags=re.M):
        if "关联原需求 " not in section:
            continue
        heading = re.match(r"(\d\d[a-z]+(?: / \d\d[a-z]+)*) · ", section)
        refs = re.findall(r"^关联原需求 ([0-9,]+)，", section, re.M)
        if not heading or len(refs) != 1:
            raise ValueError("malformed incremental handoff")
        for tag in heading[1].split(" / "):
            for key in refs[0].split(","):
                if (key, tag) in expected:
                    raise ValueError("duplicate handoff evidence")
                expected.add((key, tag))
    if not actual or actual != expected:
        raise ValueError("handoff and cumulative evidence disagree")
    return rows


def check(read, exists):
    original = table(read("PRODUCT-CAPABILITY-REGISTER.zh-CN.md"), r"\d\d", 3)
    prior = table(read("research/V4-R1-47.md"), r"\d\d", 5)
    pool = table(read("research/V4-64.md"), r"\d\d", 4)
    if original.keys() != ids(47) or prior.keys() != ids(47) or pool.keys() != ids(64):
        raise ValueError("incomplete requirement or task register")
    if any(original[k][1] != prior[k][1] for k in original):
        raise ValueError("requirement renamed")
    cross = cross_check(read, original, prior, pool)
    journeys, handoff, preflight = [
        table(read(file), r"[A-H] .+", 4) for file in (
            "PRODUCT-JOURNEY-ACCEPTANCE.zh-CN.md", "research/E3-WINDOWS-3090-HANDOFF-A10.md",
            "research/V4-PREFLIGHT.md")]
    if any(rows.keys() != set("ABCDEFGH") for rows in (journeys, handoff, preflight)):
        raise ValueError("incomplete journey register")
    covered = set()
    tasks = set()
    for key, row in journeys.items():
        linked = set()
        for part in handoff[key][1].split(","):
            bounds = part.split("–")
            linked.update(f"{i:02d}" for i in range(int(bounds[0]), int(bounds[-1])+1))
        if linked != set(row[1].split(",")) or not linked <= original.keys():
            raise ValueError("journey requirements differ " + key)
        covered.update(linked)
        scope = preflight[key][1].split(",")
        if scope != sorted(set(scope)) or not set(scope) <= pool.keys():
            raise ValueError("unknown, duplicated or unordered tasks " + key)
        # Text comparisons and document parsers can support requirement 19
        # without verifying that unavailable workspaces remain disabled.
        if linked & {"19", "47"} and "49" not in scope:
            raise ValueError("missing reserved workspace check " + key)
        tasks.update(scope)
        for requirement in linked:
            if not set(scope).intersection(cross[requirement][2].split(",")):
                raise ValueError("requirement without a task on journey " + key + "/" + requirement)
        modules = re.findall(r"tests(?:_browser)?\.\w+", preflight[key][2])
        if not modules or not all(exists(module.replace(".", "/") + ".py") for module in modules):
            raise ValueError("missing evidence module " + key)
    if tasks != ids(64):
        raise ValueError("tasks missing from journeys")
    if covered != ids(47):
        raise ValueError("requirements missing from journeys")
    return "V4_PREFLIGHT_LINKS_OK requirements=47 tasks=64 journeys=8 E3=UNVERIFIED"


def check_studio():
    from cognitive_os.host_check import studio_web_ready
    if not studio_web_ready(ROOT):
        raise ValueError("Studio host and web assets do not match")


if __name__ == "__main__":
    check_studio()
    print(check(lambda name: (ROOT / "docs" / name).read_text(encoding="utf-8"),
                lambda name: (ROOT / name).is_file()))
