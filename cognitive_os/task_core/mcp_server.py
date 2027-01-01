"""Local stdio MCP server for an isolated Cognitive OS task_core instance.

Implements MCP JSON-RPC 2.0 (2024-11-05 / 2025-03-26) over stdio with zero
external dependencies, plus an optional bind_fastmcp() adapter for hosts that
have the official mcp Python SDK installed.

Strict boundaries:
- The local host selects the instance at startup; no tool accepts paths, roles,
  shell commands, URLs, or execution/approval overrides.
- Read-only by default; fixed CPU submission requires explicit --allow-cpu-submit
  and only enters waiting_authorization.
- Remote tunnel readiness check enforces loopback-only binding and zero raw secrets.
"""
import argparse
import json
from pathlib import Path
import re
import sys

from . import control, cpu, handoff, inspection, installation, integer, telemetry
from .. import ship_update

MAX_REQUEST_BYTES = 1024 * 1024
SUPPORTED_VERSIONS = ("2024-11-05", "2025-03-26")
PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "cognitive-os-task-core", "version": "2"}


def tunnel_readiness_check(*, bind_host, allow_cpu_submit=False, credential_in_config=False):
    """Fail-closed validation for future private Secure MCP Tunnel wiring."""
    if bind_host not in ("127.0.0.1", "localhost"):
        raise PermissionError("MCP tunnel backend must bind loopback only")
    if allow_cpu_submit:
        raise PermissionError("remote MCP tunnel must remain read-only by default")
    if credential_in_config:
        raise PermissionError("raw credentials are forbidden in MCP config")
    return {
        "ready": True,
        "bind_host": bind_host,
        "read_only": True,
        "public_exposure": False,
    }


def _status(path):
    with inspection.readonly(path) as db:
        def enabled(module):
            return inspection.workflow_enabled(path, module.OWNER, module.FLOW, module.PROJECT, module.GOAL, db=db)
        installs = enabled(installation)
        perms = installation.permission_snapshot(path, db) if installs else {}
        leases = db.execute("""SELECT l.resource, l.generation, l.attempt, a.task, a.node, a.phase
            FROM leases l JOIN attempts a ON a.id=l.attempt
            WHERE l.released IS NULL ORDER BY l.resource""")
        return dict(active_leases=[dict(row) for row in leases],
                    unresolved=inspection.unresolved_snapshot(path, db),
                    cpu_workflow_enabled=enabled(cpu), install_workflow_enabled=installs,
                    install_permissions={key: {"task": rec["task"], "allowed": rec["allowed"]}
                                         for key, rec in perms.items()})


def _tool_specs(allow_cpu_submit):
    tools = [
        {
            "name": "task_core_list_jobs",
            "description": "Read tasks in registration order. Pass next_cursor with the same filter to continue. New tasks wait for a fresh listing. Each page reads current states.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "installs_only": {"type": "boolean"},
                    "cursor": {"type": "string", "maxLength": 74},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 100},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "task_core_status",
            "description": "Read-only authority status: unresolved flag, active resource leases, and update hold.",
            "inputSchema": {
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
        },
        {
            "name": "task_core_events",
            "description": "Read latest events by default. Pass cursor 0 for oldest, then next_cursor while has_more.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "task": {"type": "string"},
                    "cursor": {"type": "integer", "minimum": 0},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 200},
                },
                "required": ["task"],
                "additionalProperties": False,
            },
        },
        {
            "name": "task_core_timeline",
            "description": "Latest 12 events without receipts or principal identifiers. For older pages pass anchor and next_before as before. Restart from latest if this task changes.",
            "inputSchema": {
                "type": "object",
                "properties": {"task": {"type": "string"},
                               "before": {"type": "string", "pattern": "^[1-9][0-9]{0,18}$"},
                               "anchor": {"type": "string", "pattern": "^[1-9][0-9]{0,18}$"}},
                "required": ["task"],
                "additionalProperties": False,
            },
        },
        {
            "name": "task_core_receipt",
            "description": "Read-only verified artifact receipt for a review/accepted task; refuses revoked/unknown.",
            "inputSchema": {
                "type": "object",
                "properties": {"task": {"type": "string"}},
                "required": ["task"],
                "additionalProperties": False,
            },
        },
        {
            "name": "task_core_handoff",
            "description": "Build read-only handoff metadata. Supply its package_digest and full revision_ref to check current task states. No Git or identity verification, execution or approval.",
            "inputSchema": {
                "type": "object",
                "properties": {"revision_ref": {"type": "string"},
                               "package_digest": {"type": "string", "pattern": "^[a-f0-9]{64}$"}},
                "required": ["revision_ref"],
                "additionalProperties": False,
            },
        },
        {
            "name": "task_core_performance",
            "description": "Read observed telemetry. Use devices=true for recorded GPU names, next_after as exclusive after. With task, return only its latest attempts and total count. Alternatively supply resource and metric for whole-device probe history, using next_before as exclusive before. Task GPU use and cost are unknown.",
            "inputSchema": {
                "type": "object",
                "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 200},
                               "task": {"type": "string"}, "resource": {"type": "string"},
                               "devices": {"type": "boolean"}, "after": {"type": "string"},
                               "metric": {"type": "string"}, "before": {"type": "integer", "minimum": 1}},
                "additionalProperties": False,
            },
        },
        {
            "name": "task_core_cpu_inspect",
            "description": "Read-only inspection of a registered isolated CPU difference task.",
            "inputSchema": {
                "type": "object",
                "properties": {"task": {"type": "string"}},
                "required": ["task"],
                "additionalProperties": False,
            },
        },
    ]
    if allow_cpu_submit:
        tools.append({
            "name": "task_core_cpu_submit",
            "description": "Submit a fixed two-integer CPU difference task into waiting_authorization only.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "request": {"type": "string"},
                    "values": {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2},
                    "deadline": {"type": "integer"},
                },
                "required": ["request", "values", "deadline"],
                "additionalProperties": False,
            },
        })
    return tools


class TaskCoreMCPServer:
    def __init__(self, instance_config, *, allow_cpu_submit=False):
        self.instance = Path(instance_config)
        if type(allow_cpu_submit) is not bool:
            raise ValueError("explicit boolean submission policy required")
        self.allow_cpu_submit = allow_cpu_submit
        path = inspection.existing(self.instance)
        if path is None:
            raise ValueError("missing isolated task_core authority")
        self.path = path

    def call_tool(self, name, arguments):
        if type(arguments) is not dict:
            raise ValueError("invalid tool arguments")
        if name == "task_core_list_jobs":
            if not set(arguments) <= {"installs_only", "limit", "cursor"}:
                raise ValueError("unexpected arguments")
            installs_only = arguments.get("installs_only", False)
            if type(installs_only) is not bool:
                raise ValueError("installs_only must be boolean")
            limit = arguments.get("limit", 100)
            integer(limit, 1, 100)
            scope = "installs" if installs_only else "all"
            cursor = arguments.get("cursor")
            if "cursor" in arguments and (type(cursor) is not str or
                    not re.fullmatch(scope + r":[0-9a-f]{32}:[0-9a-f]{32}", cursor)):
                raise ValueError("invalid listing cursor")
            after, last = cursor.split(":")[1:] if cursor else (None, None)
            page, count, boundary = inspection.jobs_page(self.path, installs_only=installs_only,
                                                          limit=limit, after=after, last=last)
            return {
                "tasks": page,
                "count": count,
                "truncated": boundary is not None,
                "next_cursor": f"{scope}:{page[-1]['id']}:{boundary}" if boundary is not None else None,
                "read_only": not self.allow_cpu_submit,
            }
        if name == "task_core_status":
            if arguments:
                raise ValueError("unexpected arguments")
            snapshot = _status(self.path)
            # Update readiness also consults independent stores. Never use
            # the displayed snapshot as permission to change a selection.
            return dict(snapshot, update_hold=ship_update.update_hold(self.instance),
                        update_hold_scope="independent_recheck")
        if name == "task_core_events":
            if not {"task"} <= set(arguments) <= {"task", "limit", "cursor"}:
                raise ValueError("unexpected arguments")
            return control.command(self.path, {"operation": "events", **arguments})
        if name == "task_core_timeline":
            if not {"task"} <= set(arguments) <= {"task", "before", "anchor"}:
                raise ValueError("unexpected arguments")
            return control.command(self.path, {"operation": "timeline", **arguments})
        if name == "task_core_receipt":
            if set(arguments) != {"task"}:
                raise ValueError("unexpected arguments")
            return control.command(self.path, {"operation": "result", "task": arguments["task"]})
        if name == "task_core_handoff":
            if set(arguments) == {"revision_ref", "package_digest"}:
                return handoff.check_local_package(self.path, **arguments)
            if set(arguments) != {"revision_ref"}:
                raise ValueError("unexpected arguments")
            return handoff.build_package(self.path, revision_ref=arguments["revision_ref"])
        if name == "task_core_performance":
            return telemetry.request(self.path, arguments)
        if name == "task_core_cpu_inspect":
            if set(arguments) != {"task"}:
                raise ValueError("unexpected arguments")
            if not cpu.enabled(self.path):
                raise PermissionError("isolated CPU workflow not enabled")
            return cpu.inspect(self.path, arguments["task"])
        if name == "task_core_cpu_submit":
            if not self.allow_cpu_submit:
                raise PermissionError("submission disabled on read-only MCP server")
            if set(arguments) != {"request", "values", "deadline"}:
                raise ValueError("unexpected arguments")
            return cpu.command(self.path, {
                "operation": "submit",
                "request": arguments["request"],
                "values": arguments["values"],
                "deadline": arguments["deadline"],
            })
        raise KeyError("unknown tool")

    def bind_fastmcp(self, fastmcp_app):
        """Attach allowlisted tools to an official mcp.server.fastmcp.FastMCP instance."""
        @fastmcp_app.tool()
        def task_core_list_jobs(installs_only: bool = False, limit: int = 100, cursor: str | None = None) -> dict:
            args = {"installs_only": installs_only, "limit": limit}
            if cursor is not None:
                args["cursor"] = cursor
            return self.call_tool("task_core_list_jobs", args)

        @fastmcp_app.tool()
        def task_core_status() -> dict:
            return self.call_tool("task_core_status", {})

        @fastmcp_app.tool()
        def task_core_events(task: str, limit: int = 50, cursor: int | None = None) -> dict:
            args = {"task": task, "limit": limit}
            if cursor is not None:
                args["cursor"] = cursor
            return self.call_tool("task_core_events", args)

        @fastmcp_app.tool()
        def task_core_timeline(task: str, before: str | None = None, anchor: str | None = None) -> dict:
            """Read 12 events newest first without receipts. Pass anchor and next_before as before."""
            args = {"task": task}
            if before is not None:
                args["before"] = before
            if anchor is not None:
                args["anchor"] = anchor
            return self.call_tool("task_core_timeline", args)

        @fastmcp_app.tool()
        def task_core_receipt(task: str) -> dict:
            return self.call_tool("task_core_receipt", {"task": task})

        @fastmcp_app.tool()
        def task_core_handoff(revision_ref: str, package_digest: str | None = None) -> dict:
            """Build read-only metadata, or check its digest with a full revision. No Git or identity verification."""
            args = {"revision_ref": revision_ref}
            if package_digest is not None:
                args["package_digest"] = package_digest
            return self.call_tool("task_core_handoff", args)

        @fastmcp_app.tool()
        def task_core_performance(limit: int = 50, task: str | None = None, resource: str | None = None,
                                  metric: str | None = None, before: int | None = None,
                                  devices: bool | None = None, after: str | None = None) -> dict:
            args = {"limit": limit}
            for key, value in (("task", task), ("resource", resource), ("metric", metric), ("before", before),
                               ("devices", devices), ("after", after)):
                if value is not None:
                    args[key] = value
            return self.call_tool("task_core_performance", args)

        @fastmcp_app.tool()
        def task_core_cpu_inspect(task: str) -> dict:
            return self.call_tool("task_core_cpu_inspect", {"task": task})

        return fastmcp_app

    def handle_message(self, message):
        if type(message) is not dict or message.get("jsonrpc") != "2.0":
            return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
        req_id = message.get("id")
        if "id" not in message:
            # A notification cannot authorize a tool call or require a reply.
            return None
        if type(req_id) not in (int, str):
            return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
        method = message.get("method")
        params = message.get("params", {})
        if (not isinstance(method, str) or method.startswith("notifications/")
                or "result" in message or "error" in message):
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32600, "message": "Invalid Request"}}
        if method == "initialize":
            requested = params.get("protocolVersion") if isinstance(params, dict) else None
            version = requested if requested in SUPPORTED_VERSIONS else PROTOCOL_VERSION
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": version,
                    "capabilities": {"tools": {}, "resources": {}, "prompts": {}},
                    "serverInfo": SERVER_INFO,
                },
            }
        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}
        if method == "resources/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"resources": []}}
        if method == "prompts/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"prompts": []}}
        if method == "tools/list":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"tools": _tool_specs(self.allow_cpu_submit)},
            }
        if method == "tools/call":
            if type(params) is not dict or not isinstance(params.get("name"), str):
                return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "Invalid params"}}
            name = params["name"]
            args = params.get("arguments", {})
            try:
                result = self.call_tool(name, args)
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(result, sort_keys=True, ensure_ascii=False)}],
                        "structuredContent": result,
                        "isError": False,
                    },
                }
            except KeyError:
                return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "Unknown tool"}}
            except (PermissionError, ValueError) as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps({"error": str(exc)}, ensure_ascii=False)}],
                        "isError": True,
                    },
                }
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": "Method not found"}}

    def serve_stdio(self, inp=None, out=None):
        from .offline_receipts import decode_json
        inp = getattr(sys.stdin, "buffer", sys.stdin) if inp is None else inp
        out = sys.stdout if out is None else out
        while line := inp.readline(MAX_REQUEST_BYTES + 1):
            delimiter = b"\n" if isinstance(line, bytes) else "\n"
            try:
                if len(line) > MAX_REQUEST_BYTES:
                    # Consume this entire frame so its tail cannot become a new request.
                    while line and not line.endswith(delimiter):
                        line = inp.readline(MAX_REQUEST_BYTES + 1)
                    raise ValueError("oversize MCP request")
                if not line.strip():
                    continue
                raw = line if isinstance(line, bytes) else line.encode("utf-8")
                if not raw.endswith(b"\n") or len(raw) > MAX_REQUEST_BYTES:
                    raise ValueError("invalid MCP frame")
                message = decode_json(raw)
            except ValueError:
                resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
            else:
                resp = self.handle_message(message)
            if resp is not None:
                out.write(json.dumps(resp, ensure_ascii=True) + "\n")
                out.flush()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Isolated Cognitive OS task_core stdio MCP server")
    parser.add_argument("--instance", required=True, help="Path to isolated instance.toml")
    parser.add_argument("--allow-cpu-submit", action="store_true",
                        help="Opt-in fixed CPU difference submission (waiting_authorization only)")
    args = parser.parse_args(argv)
    server = TaskCoreMCPServer(args.instance, allow_cpu_submit=args.allow_cpu_submit)
    server.serve_stdio()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
