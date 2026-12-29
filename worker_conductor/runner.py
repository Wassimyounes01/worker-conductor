"""Run one plan per local database. Each provider speaks JSON over standard IO."""

import ast
import json
import math
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

from .planner import plan


def _connect(db, mode="rw"):
    return sqlite3.connect(Path(db).resolve().as_uri() + "?mode=" + mode,
                           timeout=10, uri=True)


def _initialize(db, schedule):
    db = Path(db)
    db.parent.mkdir(parents=True, exist_ok=True)
    # Only a fresh path can be claimed, even when two launchers race.
    db.touch(exist_ok=False)
    with closing(_connect(db)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("CREATE TABLE run (state TEXT, review TEXT, budget TEXT)")
        conn.execute("INSERT INTO run VALUES ('running', NULL, ?)",
                     (json.dumps(schedule["budget"]),))
        conn.execute("""CREATE TABLE jobs (
            id TEXT PRIMARY KEY, wave INTEGER, estimate INTEGER, state TEXT,
            directive TEXT, outcome TEXT
        )""")
        for index, wave in enumerate(schedule["waves"], 1):
            for key in wave["task_ids"]:
                estimate = schedule["tasks"][key]["estimated_tokens"]
                conn.execute("INSERT INTO jobs VALUES (?, ?, ?, 'queued', '', NULL)",
                             (key, index, estimate))


def status(db):
    """Read a consistent snapshot, including pending directives and completed output."""
    with closing(_connect(db, "ro")) as conn:
        conn.execute("BEGIN")
        state, review, budget = conn.execute("SELECT * FROM run").fetchone()
        jobs = []
        for key, wave, estimate, phase, note, outcome in conn.execute(
                "SELECT * FROM jobs ORDER BY wave, rowid"):
            jobs.append({"id": key, "wave": wave, "estimated_tokens": estimate,
                         "state": phase, "directive": note,
                         "outcome": json.loads(outcome) if outcome else None})
    return {"state": state, "budget": json.loads(budget), "jobs": jobs,
            "review": json.loads(review) if review else None}


def steer(db, task_id, directive):
    """Atomically replace the instruction for a queued job before dispatch."""
    if not isinstance(directive, str) or not directive.strip():
        raise ValueError("A nonempty directive is required")
    with closing(_connect(db)) as conn, conn:
        result = conn.execute(
            "UPDATE jobs SET directive=? WHERE id=? AND state='queued'"
            " AND EXISTS (SELECT 1 FROM run WHERE state='running')",
            (directive, task_id))
        if result.rowcount != 1:
            raise ValueError("Task is missing or no longer queued")


def _call(script, payload, timeout):
    try:
        command = [sys.executable, "-I", "-B", str(script)]
        result = subprocess.run(command, input=json.dumps(payload).encode("utf-8"),
                                capture_output=True, timeout=timeout, check=True)
        response = json.loads(result.stdout.decode("utf-8"))
        if not isinstance(response, dict):
            raise ValueError("Expected an object")
        return response
    except subprocess.TimeoutExpired:
        return {"error": "provider timed out"}
    except subprocess.CalledProcessError as exc:
        return {"error": f"provider exited with code {exc.returncode}"}
    except OSError:
        return {"error": "provider failed to start"}
    except ValueError:
        return {"error": "invalid provider response"}


def _dispatch(db, task, worker, timeout, inputs):
    with closing(_connect(db)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        note, = conn.execute("SELECT directive FROM jobs WHERE id=? AND state='queued'",
                             (task["id"],)).fetchone()
        conn.execute("UPDATE jobs SET state='running' WHERE id=?", (task["id"],))
    payload = {"task": task, "directive": note}
    if inputs:
        payload["inputs"] = inputs
    response = _call(worker, payload, timeout)
    output = response.get("output")
    success = ("error" not in response and isinstance(output, str) and bool(output.strip()))
    if not success:
        response = {"error": response.get("error") or "missing worker output"}
    with closing(_connect(db)) as conn, conn:
        conn.execute("UPDATE jobs SET state=?, outcome=? WHERE id=?",
                     ("completed" if success else "failed", json.dumps(response), task["id"]))
    return response


def _finish(db, state, review=None):
    with closing(_connect(db)) as conn, conn:
        conn.execute("UPDATE run SET state=?, review=?",
                     (state, json.dumps(review) if review is not None else None))
        conn.execute("UPDATE jobs SET state='skipped' WHERE state='queued'")
        conn.execute("UPDATE jobs SET state='interrupted' WHERE state='running'")


def execute(spec, db, worker, reviewer, timeout=60):
    """Dispatch waves and require an affirmative verdict from a separate script."""
    schedule = plan(spec)
    worker, reviewer = Path(worker).resolve(strict=True), Path(reviewer).resolve(strict=True)
    if any(not path.is_file() or path.suffix != ".py" for path in (worker, reviewer)):
        raise ValueError("Providers must be Python scripts")
    if worker.samefile(reviewer) or _syntax(worker) == _syntax(reviewer):
        raise ValueError("The reviewer must be distinct from the worker")
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("Timeout must be finite and positive")
    _initialize(db, schedule)
    completed = []
    outputs = {}
    try:
        for wave in schedule["waves"]:
            tasks = [schedule["tasks"][key] for key in wave["task_ids"]]
            with ThreadPoolExecutor(max_workers=len(tasks)) as pool:
                futures = [
                    pool.submit(_dispatch, db, task, worker, timeout,
                                {k: outputs[k] for k in task.get("depends_on", [])})
                    for task in tasks
                ]
                replies = [future.result() for future in futures]
            if any("error" in reply for reply in replies):
                _finish(db, "failed")
                return status(db)
            outputs.update({task["id"]: reply["output"] for task, reply in zip(tasks, replies)})
            completed.extend(tasks)
        with closing(_connect(db)) as conn, conn:
            conn.execute("UPDATE run SET state='reviewing'")
        report = status(db)
        review = _call(reviewer, {"tasks": completed, "jobs": report["jobs"]}, timeout)
        passed = (review.get("verdict") == "PASS" and "error" not in review
                  and not review.get("errors"))
        _finish(db, "passed" if passed else "rejected", review)
    except BaseException:
        _finish(db, "interrupted")
        raise
    return status(db)


def _syntax(script):
    """Compare provider code without relying on file names, comments or line endings."""
    try:
        return ast.dump(ast.parse(script.read_bytes(), filename=str(script)))
    except SyntaxError as exc:
        raise ValueError(f"Invalid Python provider: {script.name}") from exc
