"""Use a separate local reviewer to check all completed jobs."""

import json
import runpy
from pathlib import Path

client = runpy.run_path(str(Path(__file__).with_name("model_client.py")))
print(json.dumps(client["provide"]("reviewer")))
