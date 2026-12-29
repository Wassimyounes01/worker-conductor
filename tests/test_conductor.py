import json
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from worker_conductor import execute, plan, status, steer
from worker_conductor import runner

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
WORKER = EXAMPLES / "worker.py"
REVIEWER = EXAMPLES / "reviewer.py"


def example():
    return json.loads((EXAMPLES / "plan.json").read_text(encoding="utf-8"))


class SchedulingTests(unittest.TestCase):
    def test_priority_slot_and_token_caps(self):
        spec = example()
        spec["tasks"].reverse()
        result = plan(spec)
        self.assertEqual(result["budget"]["bg_budget"], 8000)
        self.assertEqual(result["waves"], [
            {"task_ids": ["north", "south"], "committed_tokens": 8000},
            {"task_ids": ["west"], "committed_tokens": 3000}
        ])
        spec["budget"]["max_parallel"] = 1
        self.assertEqual(len(plan(spec)["waves"]), 3)
        spec["budget"].update(max_parallel=0, slots=6, fg_reserve=2801)
        self.assertEqual(plan(spec)["waves"][0]["task_ids"], ["north"])

    def test_invalid_inputs_are_rejected(self):
        for bad in [None, [], {}, {"tasks": [1]}, {"tasks": [{"id": "a"}, {"id": "a"}]},
                    {"tasks": [{"id": "../a"}]}, {"tasks": [{"id": "a", "owned_files": "doc"}]},
                    {"tasks": [{"id": "a", "estimated_tokens": True}]},
                    {"tasks": [{"id": "a", "estimated_tokens": 50000}]},
                    {"tasks": [{"id": "a"}], "budget": {"slots": 1}},
                    {"tasks": [{"id": "a"}], "budget": {"fg_reserve": 50000}}]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                plan(bad)

    def test_portable_file_claims(self):
        for name in ["../x", "bad/./file", "/root", "X:relative", "archive/notes",
                     ".git/config", r"Reports\NORTH.txt", "reports", "reports/north.txt/x"]:
            spec = example()
            spec["tasks"][1]["owned_files"] = [name]
            with self.subTest(name=name), self.assertRaises(ValueError):
                plan(spec)


class RunnerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / "test.sqlite"

    def provider(self, code):
        path = self.root / "provider.py"
        path.write_text(code, encoding="utf-8")
        return path

    def test_cli_round_trip(self):
        cli = [sys.executable, "-B", "-m", "worker_conductor"]
        result = subprocess.run(cli + ["run", str(EXAMPLES / "plan.json"), str(self.db),
                                       "--worker", str(WORKER), "--reviewer", str(REVIEWER)],
                                check=True, capture_output=True)
        report = json.loads(result.stdout)
        self.assertEqual(report["state"], "passed")
        self.assertEqual([job["outcome"]["output"] for job in report["jobs"]],
                         ["3240", "9640", "18495"])
        self.assertEqual(report, status(self.db))
        with self.assertRaises(FileExistsError):
            execute(example(), self.db, WORKER, REVIEWER)

    def test_distinct_scripts_required(self):
        copy = self.provider(WORKER.read_text(encoding="utf-8"))
        for verifier in (WORKER, copy):
            with self.assertRaises(ValueError):
                execute(example(), self.db, WORKER, verifier)
        self.assertFalse(self.db.exists())

    def test_wrong_result_rejected(self):
        worker = self.provider('print(\'{"output": "0"}\')')
        result = execute(example(), self.db, worker, REVIEWER)
        self.assertEqual(result["state"], "rejected")
        self.assertEqual(len(result["review"]["errors"]), 3)

    def test_verifier_must_accept_explicitly(self):
        for i, reply in enumerate(["invalid", "{}", '{"verdict":"FAIL"}',
                                   '{"verdict":"PASS","error":"unavailable"}',
                                   '{"verdict":"PASS","errors":["missing"]}']):
            script = self.provider(f"print({reply!r})")
            spec = {"tasks": example()["tasks"][:1]}
            with self.subTest(reply=reply):
                result = execute(spec, self.root / f"{i}.sqlite", WORKER, script)
                self.assertEqual(result["state"], "rejected")

    def test_timeout_skips_later_waves(self):
        script = self.provider("import time\ntime.sleep(10)")
        result = execute(example(), self.db, script, REVIEWER, timeout=0.1)
        self.assertEqual(result["state"], "failed")
        self.assertIsNone(result["review"])
        self.assertEqual(result["jobs"][2]["state"], "skipped")
        self.assertEqual(result["jobs"][0]["outcome"]["error"], "provider timed out")

    def test_running_and_queued_workers_steered_atomically(self):
        # Block the first wave at a barrier until both workers can be observed.
        all_started = threading.Barrier(3, timeout=10)
        release = threading.Event()
        original = runner._call

        def pause_first_wave(script, payload, timeout):
            if script == WORKER and payload["task"]["id"] != "west":
                all_started.wait()
                release.wait(10)
            return original(script, payload, timeout)

        with patch.object(runner, "_call", pause_first_wave), ThreadPoolExecutor(1) as pool:
            future = pool.submit(execute, example(), self.db, WORKER, REVIEWER)
            try:
                all_started.wait()
                states = [job["state"] for job in status(self.db)["jobs"]]
                self.assertEqual(states, ["running", "running", "queued"])
                with self.assertRaises(ValueError):
                    steer(self.db, "north", "too late")
                steer(self.db, "west", "group digits")
            finally:
                release.set()
            result = future.result(timeout=10)
        self.assertEqual(result["state"], "passed")
        self.assertEqual(result["jobs"][2]["outcome"]["output"], "18,495")
        with self.assertRaises(ValueError):
            steer(self.db, "west", "too late")
