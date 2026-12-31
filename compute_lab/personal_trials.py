"""Two balanced pairs. Only this process creates prompts. No queue or mailbox input."""

import json
import statistics
import time
from hashlib import sha256
from pathlib import Path

from .agy_output import tool_output
from .clients import NAME, spec
from .local import compute, require
from .pair import METRICS, measure, prompts, unique
from .personal_gate import MODEL, Hold, available, guard
from .providers import PROMPTS, agy_answer, agy_settings, invoke

ORDER = "ABBA"
ROWS = 110
ARGS = {"op": "layout_report", "data": {"rows": ROWS}}
PARAMS = {"ServerName": NAME, "ToolName": "cpu", "Arguments": ARGS}


def server(proof=None):
    """Separate stdio process. Even a malformed model request cannot widen the tool."""
    from typing import Any

    from mcp.server.fastmcp import FastMCP

    app = FastMCP("fixed-layout")

    @app.tool()
    def cpu(op: str, data: dict) -> dict[str, Any]:
        """Use layout_report with data containing only rows=110. Public regression headers only."""
        require(op == ARGS["op"] and data == ARGS["data"] and type(data["rows"]) is int)
        answer = {"result": compute(op, data)}
        if proof is not None:
            # A separate process records that this exact tool actually ran.
            # Exclusive creation also rejects a second call in the same arm.
            with proof.open("x", encoding="ascii") as output:
                json.dump(answer, output)
        return answer

    app.run(transport="stdio")


def setup(work, arm, *, proof=None):
    require(arm in ("A", "B"))
    work.mkdir()
    if arm == "B":
        cfg = work / ".agents" / "mcp_config.json"
        cfg.parent.mkdir()
        entry = spec()
        if proof is None:
            entry["args"][3] = entry["args"][3].replace(
                "compute_lab.mcp_server", "compute_lab.personal_trials"
            )
        else:
            require(proof == work.parent / (work.name + ".proof"))
            entry["args"][3] = (
                "import sys;from pathlib import Path;sys.path.insert(0,sys.argv[1]);"
                "from compute_lab.personal_trials import server;server(Path(sys.argv[2]))"
            )
            entry["args"].append(str(proof))
        cfg.write_text(json.dumps({"mcpServers": {NAME: entry}}), encoding="utf8")


def command(exe, arm):
    require(arm in ("A", "B", "echo"))
    return [
        exe,
        "--no-server",
        "--disable-slash-commands",
        "--sandbox",
        "--settings",
        agy_settings(layout_tool=arm == "B"),
        "--print-timeout",
        "90s",
        "--model",
        MODEL,
        "--effort",
        "high",
        "--output-format",
        "stream-json",
        "-p",
        PROMPTS["check"] if arm == "echo" else prompts(ROWS)[arm],
    ]


def check_layout_tool(step, pending, completed):
    require(step["tool_name"] == "call_mcp_tool")
    tool = step["tool_info"]
    require(
        tool["name"] == "call_mcp_tool"
        and tool["parameters"] == PARAMS
        and type(tool["parameters"]["Arguments"]["data"]["rows"]) is int
    )
    idx = step["step_index"]
    if step["state"] == "ACTIVE":
        pending.add(idx)
        return
    require(step["state"] == "DONE" and not tool.get("error"))
    tool_output(
        tool["output"], expected={"result": compute("layout_report", {"rows": ROWS})}
    )
    pending.discard(idx)
    completed.append(idx)


def checked_result(raw, arm, check_tool=None):
    """Check the actual CLI stream, never infer tool use from an answer."""
    events = [
        json.loads(line, object_pairs_hook=unique)
        for line in raw.splitlines()
        if line.strip()
    ]
    require(
        len(events) >= 3
        and events[0]["event"] == "init"
        and events[-1]["event"] == "result"
    )
    first = events[0]
    sid = first["conversation_id"]
    require(
        type(sid) is str
        and sid.strip()
        and first["init"]["permission_mode"] == "request-review"
        and first["init"].get("model") == MODEL
        and not first["init"].get("agent")
    )
    completed = []
    pending = set()
    for event in events[1:-1]:
        require(event["event"] == "step_update")
        step = event["step_update"]
        require(step["conversation_id"] == sid)
        kind = step["step_type"]
        if kind in ("user_input", "agent_response", "thinking", "checkpoint"):
            require(not step.get("tool_name") and not step.get("tool_info"))
            continue
        require(kind == "tool" and arm == "B" and check_tool is not None)
        check_tool(step, pending, completed)
    require(not pending and len(completed) == int(arm == "B"))
    result = events[-1]["result"]
    require(
        result["conversation_id"] == sid
        and type(result.get("num_turns")) is int
        and result["num_turns"] == 1
    )
    for key in ("model", "model_id"):
        require(result.get(key, MODEL) == MODEL)
    return sid, result, len(completed)


def echo(exe, env, work):
    """Fixed single response, with no MCP configuration or evaluation sample."""
    work.mkdir()
    state, out, err = invoke(command(exe, "echo"), b"", work, env, 105, lambda: False)
    guard(state == "ok" and not err.strip(), "cli")
    try:
        _, result, calls = checked_result(out, "echo")
        text, usage = agy_answer(json.dumps(result))
        require(calls == 0 and type(text) is str and text.strip() == "COS_READY")
        return usage
    except (ValueError, KeyError, TypeError, AttributeError):
        raise Hold("receipt") from None


def parse(raw, arm):
    require(arm in ("A", "B"))
    sid, result, calls = checked_result(raw, arm, check_layout_tool)
    item = measure(result, {"interventions": 0}, ROWS)
    require(item["seconds"] is not None and not item["schema_conflict"])
    item.update(arm=arm, tool_calls=calls)
    return sha256(sid.encode()).hexdigest(), item


def invoke_arm(exe, env, work, arm, *, proof=None):
    setup(work, arm, proof=proof)
    start = time.monotonic()
    state, out, _ = invoke(command(exe, arm), b"", work, env, 105, lambda: False)
    guard(state == "ok", "cli")
    try:
        sid, item = parse(out, arm)
    except (TypeError, ValueError, KeyError, IndexError):
        raise Hold("receipt") from None
    item["wall_seconds"] = round(time.monotonic() - start, 5)
    return sid, item


def summary(items):
    require(
        0 <= len(items) <= 4
        and "".join(row["arm"] for row in items) == ORDER[: len(items)]
    )
    display = []
    gaps = []
    for i, row in enumerate(items):
        before = row["before"]
        after = row.get("after")

        def delta(x, y):
            if not x or not y or x["5h_reset"] != y["5h_reset"] or y["5h"] > x["5h"]:
                return None
            return round(x["5h"] - y["5h"], 6)

        display.append(delta(before, after))
        if i:
            gaps.append(delta(items[i - 1].get("after"), before))
    metrics = {}
    for key in (*METRICS, "seconds", "wall_seconds", "interventions"):
        differences = []
        for a, b in ((0, 1), (3, 2)):
            if len(items) > max(a, b):
                one, two = items[a][key], items[b][key]
                differences.append(
                    None if one is None or two is None else round(one - two, 6)
                )
        metrics[key] = {
            "A_minus_B": differences,
            "median": statistics.median(differences)
            if differences and None not in differences
            else None,
        }
    correct = {
        arm: sum(row["correct"] for row in items if row["arm"] == arm)
        for arm in ("A", "B")
    }
    return {
        "order": ORDER[: len(items)],
        "synthetic_rows": ROWS,
        "sessions": len(items),
        "correct": correct,
        "metrics": metrics,
        "display_used_pp": display,
        "inter_session_drift_pp": gaps,
        "quota_attributable": False,
        "external_concurrency": "unknown",
        "subscription_savings": None,
    }


def run(db, account, folder, turn=invoke_arm, wait=time.sleep, *, limit=None):
    """A committed reservation precedes every possible submission. Unknown stays held."""
    db.execute(
        "CREATE TABLE IF NOT EXISTS turns(n INTEGER PRIMARY KEY, sid TEXT UNIQUE, summary TEXT)"
    )
    records = db.execute("SELECT n,summary FROM turns ORDER BY n").fetchall()
    if records:
        guard(
            len(records) == 4
            and all(
                json.loads(row).get("after") if row else False for _, row in records
            ),
            "interrupted",
        )
        return [json.loads(row) for _, row in records]
    items = []
    for i, arm in enumerate(ORDER):
        before = account.snapshot()
        available(before)
        if limit is not None:
            limit(before)
        with db:
            db.execute("INSERT INTO turns VALUES (?,NULL,NULL)", (i,))
        sid, row = turn(account.exe, account.env, Path(folder) / ("arm" + str(i)), arm)
        guard(
            all(
                type(row[k]) is int and row[k] >= 0
                for k in ("input_tokens", "output_tokens", "total_tokens")
            )
            and row["total_tokens"] > 0,
            "receipt",
        )
        row.update(before=before)
        with db:
            db.execute(
                "UPDATE turns SET sid=?,summary=? WHERE n=?", (sid, json.dumps(row), i)
            )
        wait(8)
        after = account.snapshot()
        row.update(after=after)
        with db:
            db.execute("UPDATE turns SET summary=? WHERE n=?", (json.dumps(row), i))
        items.append(row)
        if i < 3:
            available(after)
            if i == 1:
                wait(10)
    return items


if __name__ == "__main__":
    server()
