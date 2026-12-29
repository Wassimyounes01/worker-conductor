"""Check each sum independently using the arithmetic series formula."""

import json
import sys

report = json.load(sys.stdin)
tasks = {task["id"]: task for task in report["tasks"]}
errors = []
for job in report["jobs"]:
    key = job["id"]
    task = tasks.pop(key)
    start, stop = task["start"], task["stop"]
    expected = (stop - start + 1) * (start + stop) // 2
    formatted = f"{expected:,}" if job["directive"] == "group digits" else str(expected)
    if job["outcome"]["output"] != formatted:
        errors.append(key)
errors.extend(tasks)
print(json.dumps({"verdict": "REJECT" if errors else "PASS", "errors": errors}))
