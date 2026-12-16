"""只读 MCP，每行一个 UTF-8 JSON-RPC 消息。"""

import json
import sys

from .storage import encode

TOOLS = {
    "quota_status": "Read balances and freshness by pool",
    "quota_health": "Read health verdicts and advice",
    "quota_surge_alerts": "Read reset alerts and prioritized backlog",
    "quota_recommend": "Rank eligible pools without spending or reserving",
}
PARAMS = {"task_type": {"type": "string"}, "privacy": {"enum": ["public", "private"]},
          "estimate": {"type": "number", "minimum": 0}, "unit": {"type": "string"},
          "cash_authorized": {"type": "boolean"}}


def call(app, name, arguments):
    if name == "quota_recommend":
        return app.recommend(**arguments)
    if arguments:
        raise ValueError("unexpected arguments")
    data = app.dashboard()
    if name == "quota_status":
        return {"ledgers": data["ledgers"], "pools": data["pools"], "now": data["now"]}
    if name == "quota_health":
        return [{k: row[k] for k in ("id", "status", "advice", "pace_delta")} for row in data["pools"]]
    if name == "quota_surge_alerts":
        return data["alerts"]
    raise ValueError("unknown tool")


def handle(app, line):
    response = {"jsonrpc": "2.0", "id": None}
    try:
        request = json.loads(line)
        if not isinstance(request, dict) or request.get("jsonrpc") != "2.0" or "method" not in request:
            raise ValueError("invalid request")
        if "id" not in request:
            return None
        response["id"] = request["id"]
        params = request.get("params", {})
        match request["method"]:
            case "initialize":
                version = params.get("protocolVersion")
                if version not in ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"):
                    version = "2025-06-18"
                result = {"protocolVersion": version, "capabilities": {"tools": {}},
                          "serverInfo": {"name": "quotapilot", "version": "0.1.0"}}
            case "ping":
                result = {}
            case "tools/list":
                result = {"tools": [{"name": name, "description": description,
                                     "annotations": {"readOnlyHint": True},
                                     "inputSchema": {"type": "object", "additionalProperties": False,
                                                     "properties": PARAMS if name == "quota_recommend" else {}}}
                                    for name, description in TOOLS.items()]}
            case "tools/call":
                value = call(app, params["name"], params.get("arguments", {}))
                result = {"content": [{"type": "text", "text": encode(value)}]}
            case _:
                return {**response, "error": {"code": -32601, "message": "Method not found"}}
        response["result"] = result
    except json.JSONDecodeError:
        response["error"] = {"code": -32700, "message": "Parse error"}
    except (ValueError, TypeError, AttributeError, KeyError, ArithmeticError):
        response["error"] = {"code": -32602, "message": "Invalid parameters"}
    except OSError:
        response["error"] = {"code": -32603, "message": "Storage unavailable"}
    return response


def run(app):
    for line in sys.stdin.buffer:
        response = handle(app, line)
        if response is not None:
            sys.stdout.buffer.write((encode(response) + "\n").encode())
            sys.stdout.buffer.flush()
