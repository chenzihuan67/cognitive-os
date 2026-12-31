"""Local stdio MCP server for an isolated Cognitive OS task_core instance.

The local host selects the instance at startup. No tool accepts paths, roles,
shell commands, URLs, or execution/approval overrides. Read-only by default;
fixed CPU submission requires explicit --allow-cpu-submit from the host and
still enters waiting_authorization without auto-grant or execution.
"""
import argparse
import json
from pathlib import Path
import sys

from . import cpu, inspection, installation
from .. import ship_update

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "cognitive-os-task-core", "version": "1"}


def _active_leases(path):
    with inspection.readonly(path) as db:
        rows = db.execute("""SELECT l.resource, l.generation, l.attempt, a.task, a.node, a.phase
            FROM leases l JOIN attempts a ON a.id=l.attempt
            WHERE l.released IS NULL ORDER BY l.resource""").fetchall()
        return [dict(row) for row in rows]


def _tool_specs(allow_cpu_submit):
    tools = [
        {
            "name": "task_core_list_jobs",
            "description": "Read-only list of tasks in the host-selected isolated task_core instance.",
            "inputSchema": {
                "type": "object",
                "properties": {"installs_only": {"type": "boolean"}},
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
        self.allow_cpu_submit = bool(allow_cpu_submit)
        path = inspection.existing(self.instance)
        if path is None:
            raise ValueError("missing isolated task_core authority")
        self.path = path

    def call_tool(self, name, arguments):
        if type(arguments) is not dict:
            raise ValueError("invalid tool arguments")
        if name == "task_core_list_jobs":
            if not set(arguments) <= {"installs_only"}:
                raise ValueError("unexpected arguments")
            installs_only = arguments.get("installs_only", False)
            if type(installs_only) is not bool:
                raise ValueError("installs_only must be boolean")
            items = inspection.jobs(self.path, details=not installs_only, installs_only=installs_only)
            return {"tasks": items, "count": len(items), "read_only": not self.allow_cpu_submit}
        if name == "task_core_status":
            if arguments:
                raise ValueError("unexpected arguments")
            perms = {}
            if installation.enabled(self.path):
                perms = {
                    model: {"task": rec["task"], "allowed": rec["allowed"]}
                    for model, rec in installation.permissions(self.path).items()
                }
            return {
                "unresolved": inspection.unresolved(self.path),
                "update_hold": ship_update.update_hold(self.instance),
                "active_leases": _active_leases(self.path),
                "cpu_workflow_enabled": cpu.enabled(self.path),
                "install_workflow_enabled": installation.enabled(self.path),
                "install_permissions": perms,
            }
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

    def handle_message(self, message):
        if type(message) is not dict or message.get("jsonrpc") != "2.0":
            return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
        req_id = message.get("id")
        method = message.get("method")
        params = message.get("params", {})
        if not isinstance(method, str):
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32600, "message": "Invalid Request"}}
        if method.startswith("notifications/"):
            return None
        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": SERVER_INFO,
                },
            }
        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}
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
        inp = sys.stdin if inp is None else inp
        out = sys.stdout if out is None else out
        for line in inp:
            text = line.strip()
            if not text:
                continue
            try:
                message = json.loads(text)
            except json.JSONDecodeError:
                resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
            else:
                resp = self.handle_message(message)
            if resp is not None:
                out.write(json.dumps(resp, ensure_ascii=False) + "\n")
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
