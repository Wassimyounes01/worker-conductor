"""Add an inclusive sequence of integers. Accept an optional formatting instruction."""

import json
import sys

request = json.load(sys.stdin)
task = request["task"]
if task.get("combine") == "sum":
    value = sum(int(output.replace(",", "")) for output in request["inputs"].values())
else:
    value = sum(range(task["start"], task["stop"] + 1))
output = f"{value:,}" if request["directive"] == "group digits" else str(value)
print(json.dumps({"output": output}))
