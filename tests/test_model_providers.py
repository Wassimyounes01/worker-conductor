import contextlib
import io
import json
import os
import runpy
import unittest
from pathlib import Path
from unittest.mock import patch

from worker_conductor import plan

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


class ModelProviderTests(unittest.TestCase):
    def setUp(self):
        env = {"WORKER_MODEL": "writer", "REVIEWER_MODEL": "checker", "LOCAL_MODEL_PORT": "9000"}
        settings = patch.dict(os.environ, env)
        settings.start()
        self.addCleanup(settings.stop)
        connection = patch("http.client.HTTPConnection")
        self.connect = connection.start()
        self.addCleanup(connection.stop)
        self.client = self.connect.return_value
        self.response = self.client.getresponse.return_value
        self.response.status = 200

    def invoke(self, role, request, reply, reason="stop"):
        choice = {"finish_reason": reason, "message": {"content": reply}}
        self.response.read.return_value = json.dumps({"choices": [choice]}).encode()
        output = io.StringIO()
        with patch("sys.stdin", io.StringIO(json.dumps(request))), contextlib.redirect_stdout(output):
            runpy.run_path(str(EXAMPLES / f"model_{role}.py"))
        return json.loads(output.getvalue())

    def test_worker_and_distinct_reviewer(self):
        spec = json.loads((EXAMPLES / "model_plan.json").read_text(encoding="utf-8"))
        task = plan(spec)["tasks"]["count"]
        payload = {"task": task, "directive": "Keep the answer short"}
        result = self.invoke("worker", payload, "43")
        self.assertEqual(result, {"output": "43", "requested_model": "writer"})
        self.connect.assert_called_with("127.0.0.1", 9000, timeout=90)
        method, route, data, _ = self.client.request.call_args.args
        self.assertEqual((method, route), ("POST", "/v1/chat/completions"))
        self.assertEqual(json.loads(json.loads(data)["messages"][1]["content"]), payload)
        report = {"tasks": [task], "jobs": [{"id": "count", "outcome": result}]}
        self.assertEqual(self.invoke("reviewer", report, "PASS")["verdict"], "PASS")
        request = json.loads(self.client.request.call_args.args[2])
        self.assertEqual(request["model"], "checker")
        self.assertEqual(self.invoke("reviewer", report, "PASS but wrong")["verdict"], "REJECT")
        self.assertIn("error", self.invoke("reviewer", report, "PASS", "length"))

    def test_invalid_settings_rejected_before_request(self):
        for value in ("", " WRITER "):
            with patch.dict(os.environ, {"REVIEWER_MODEL": value}):
                self.assertIn("error", self.invoke("reviewer", {}, "PASS"))
        self.connect.assert_not_called()

    def test_declined_and_malformed_responses(self):
        self.response.status = 302
        self.assertIn("error", self.invoke("worker", {}, "redirect"))
        self.client.close.assert_called_once()
        self.response.status = 200
        self.assertIn("error", self.invoke("worker", {}, None))
