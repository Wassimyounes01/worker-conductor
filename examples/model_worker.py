"""Run a prompt with the configured local worker."""

import json
import runpy
from pathlib import Path

client = runpy.run_path(str(Path(__file__).with_name("model_client.py")))
print(json.dumps(client["provide"]("worker")))
