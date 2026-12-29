"""Command line interface for the local scheduler."""

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from . import execute, plan, route, status, steer


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    preview = commands.add_parser("plan", help="validate claims and show waves")
    preview.add_argument("spec", type=Path)
    compare = commands.add_parser("route", help="compare allowed worker limits using estimated_ms")
    compare.add_argument("spec", type=Path)
    compare.add_argument("--spec-only", action="store_true", help="print a runnable plan")
    run = commands.add_parser("run", help="launch workers and verify their outputs")
    run.add_argument("spec", type=Path)
    run.add_argument("database", type=Path)
    run.add_argument("--worker", required=True, type=Path)
    run.add_argument("--reviewer", required=True, type=Path)
    run.add_argument("--timeout", type=float, default=60, help="seconds per provider call")
    snapshot = commands.add_parser("status", help="show the current run state")
    snapshot.add_argument("database", type=Path)
    edit = commands.add_parser("steer", help="set a directive for a queued task")
    edit.add_argument("database", type=Path)
    edit.add_argument("task_id")
    edit.add_argument("directive")
    args = parser.parse_args()

    try:
        if args.action == "plan":
            result = plan(json.loads(args.spec.read_text(encoding="utf-8")))
        elif args.action == "route":
            result = route(json.loads(args.spec.read_text(encoding="utf-8")))
            if args.spec_only:
                result = result["spec"]
        elif args.action == "run":
            result = execute(json.loads(args.spec.read_text(encoding="utf-8")), args.database,
                             args.worker, args.reviewer, args.timeout)
        else:
            if args.action == "steer":
                steer(args.database, args.task_id, args.directive)
            result = status(args.database)
    except (OSError, ValueError, sqlite3.Error) as exc:
        print(f"Cannot {args.action}: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return int(args.action == "run" and result["state"] != "passed")


if __name__ == "__main__":
    sys.exit(main())
