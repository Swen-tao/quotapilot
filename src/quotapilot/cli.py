import argparse
import json
import sys

from . import mcp_server
from .server import serve
from .service import Service
from .transport import diagnostic


def parser():
    root = argparse.ArgumentParser(prog="quotapilot")
    root.add_argument("--config")
    subs = root.add_subparsers(dest="command", required=True)
    for name in ("serve", "check", "agy-usage", "digest", "ingest", "recommend", "radar", "mcp"):
        cmd = subs.add_parser(name)
        cmd.add_argument("--config", default=argparse.SUPPRESS)
        if name == "serve":
            cmd.add_argument("--port", type=int, default=8765)
            cmd.add_argument("--interval", type=int, help="Refresh seconds, 0 disables background collection")
            cmd.add_argument("--send-urgent", action="store_true", help="Send live surge alerts")
        if name in ("digest", "radar"):
            group = cmd.add_mutually_exclusive_group()
            group.add_argument("--dry-run", action="store_true")
            group.add_argument("--send", action="store_true")
            cmd.add_argument("--lang", choices=("zh", "en"), default="zh")
        if name == "digest":
            cmd.add_argument("--urgent", action="store_true")
            cmd.add_argument("--refresh", action="store_true")
        if name == "ingest":
            cmd.add_argument("provider")
            cmd.add_argument("report", nargs="?", help="JSON or plain text, defaults to stdin")
            cmd.add_argument("--manual", action="store_true")
        if name == "recommend":
            cmd.add_argument("--task-type", default="general")
            cmd.add_argument("--privacy", choices=("public", "private"), default="public")
            cmd.add_argument("--estimate", default="0")
            cmd.add_argument("--unit")
            cmd.add_argument("--cash-authorized", action="store_true")
    return root


def main():
    args = parser().parse_args()
    try:
        service = Service(args.config)
        failure = False
        match args.command:
            case "serve":
                serve(service, args.port, args.interval, args.send_urgent)
                return 0
            case "mcp":
                mcp_server.run(service)
                return 0
            case "check":
                result = service.refresh()
            case "agy-usage":
                result = service.agy_usage()
                failure = not result["ok"]
            case "ingest":
                report = args.report if args.report is not None else sys.stdin.buffer.read(65537).decode("utf-8")
                result = service.ingest(args.provider, report, "manual" if args.manual else "assistant")
            case "recommend":
                result = service.recommend(task_type=args.task_type, privacy=args.privacy, estimate=args.estimate,
                                           unit=args.unit, cash_authorized=args.cash_authorized)
            case "digest":
                if args.refresh:
                    service.refresh()
                result = service.digest(args.send, args.urgent, args.lang)
                failure = any(row["status"] == "failed" for row in result)
            case "radar":
                data = service.refresh(radar_only=True)
                messages = service.digest(args.send, True, args.lang)
                result = {"radar": data["radar"], "alerts": data["alerts"], "notifications": messages}
                failure = bool(data["radar"].get("error")) or any(m["status"] == "failed" for m in messages)
        sys.stdout.buffer.write((json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode())
        return 1 if failure else 0
    except KeyboardInterrupt:
        return 0
    except (KeyError, ValueError, OSError, TypeError, OverflowError, ArithmeticError) as error:
        print("QuotaPilot:", diagnostic(error), file=sys.stderr)
        return 2
