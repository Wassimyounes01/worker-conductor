import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from worker_conductor import execute, plan, route, runner

EX = Path(__file__).resolve().parents[1] / "examples"


def totals():
    return json.loads((EX / "totals.json").read_text(encoding="utf-8"))


class Routes(unittest.TestCase):
    def test_priorities_and_ties(self):
        spec = totals()
        result = route(spec)
        self.assertEqual(result["selected"], {"estimated_ms": 115, "max_parallel": 2, "waves": 2})
        self.assertEqual([r["estimated_ms"] for r in result["candidates"]], [200, 115, 115])
        self.assertEqual(spec, totals())
        waves = plan(result["spec"])["waves"]
        self.assertEqual([w["task_ids"] for w in waves], [["a", "b"], ["sum"]])

    def test_never_bypass_limits(self):
        spec = totals()
        spec["budget"]["max_parallel"] = 1
        self.assertEqual(len(route(spec)["candidates"]), 1)
        spec["budget"] = {"slots": 4, "kv_pool": 16000}
        self.assertEqual(route(spec)["selected"]["max_parallel"], 1)

    def test_invalid_graph(self):
        for needs in (None, "a", [False], ["absent"], ["sum"], ["a", "a"]):
            spec = totals()
            spec["tasks"][0]["depends_on"] = needs
            with self.subTest(needs=needs), self.assertRaises(ValueError):
                plan(spec)
        spec = totals()
        spec["tasks"][1]["depends_on"] = ["sum"]
        with self.assertRaisesRegex(ValueError, "cycle"):
            route(spec)

    def test_bad_duration(self):
        for value in (-10, None, True, 1.5):
            spec = totals()
            spec["tasks"][0]["estimated_ms"] = value
            with self.assertRaises(ValueError):
                route(spec)

    def test_inputs_and_review(self):
        with tempfile.TemporaryDirectory() as directory:
            spec = totals()
            spec["tasks"].append({"id": "other", "start": 2, "stop": 3, "estimated_ms": 10})
            with patch.object(runner, "_call", wraps=runner._call) as calls:
                out = execute(spec, Path(directory) / "jobs.db", EX / "worker.py", EX / "reviewer.py")
            self.assertEqual(out["state"], "passed")
            self.assertEqual(out["jobs"][-1]["outcome"]["output"], "5050")
            forwarded = [c.args[1]["inputs"] for c in calls.call_args_list if "inputs" in c.args[1]]
            self.assertEqual(forwarded, [{"a": "820", "b": "4230"}])

    def test_failed_parent_stops_child(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(runner, "_call", return_value={"error": "unavailable"}):
                result = execute(totals(), Path(directory) / "jobs.db", EX / "worker.py", EX / "reviewer.py")
            self.assertEqual(result["state"], "failed")
            self.assertEqual(result["jobs"][-1]["state"], "skipped")
