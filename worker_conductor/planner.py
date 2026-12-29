"""Admission control for a single pool shared with a foreground client."""

import re
import unicodedata
from pathlib import PureWindowsPath


def _integer(value, field, minimum=0):
    if type(value) is not int or value < minimum:
        raise ValueError(f"{field} must be an integer >= {minimum}")
    return value


def compute_kv_budget(kv_pool=32768, fg_reserve=4096, slots=4, max_parallel=0):
    """Keep one foreground slot and 10% of the token pool in reserve."""
    _integer(kv_pool, "kv_pool", 1)
    _integer(fg_reserve, "fg_reserve")
    _integer(slots, "slots", 2)
    _integer(max_parallel, "max_parallel")
    operating_cap = kv_pool * 9 // 10
    background = operating_cap - fg_reserve
    if background <= 0:
        raise ValueError("Foreground reserve leaves no worker budget")
    cap = min(slots - 1, max_parallel or slots - 1, 128)
    return {"kv_pool": kv_pool, "operating_cap": operating_cap, "fg_reserve": fg_reserve,
            "bg_budget": background, "slots": slots, "wave_slot_cap": cap}


def _path_key(path):
    """Normalize logical names consistently on case-sensitive and insensitive hosts."""
    if not isinstance(path, str) or not path:
        raise ValueError("File claims must be nonempty strings")
    parts = unicodedata.normalize("NFC", path).replace("\\", "/").casefold().split("/")
    for part in parts:
        if (not part or part.endswith((".", " ")) or ":" in part or "\x00" in part
                or PureWindowsPath(part).drive or part == ".git"):
            raise ValueError(f"Invalid relative file claim: {path}")
    return tuple(parts)


def validate_disjoint_ownership(tasks, protected):
    if not isinstance(protected, list):
        raise ValueError("protected must be a list of relative paths")
    seen = {_path_key(path): "protected" for path in protected}
    for task in tasks:
        paths = task["owned_files"]
        if not isinstance(paths, list):
            raise ValueError("owned_files must be a list")
        for path in paths:
            key = _path_key(path)
            for existing, owner in seen.items():
                common = min(len(key), len(existing))
                if key[:common] == existing[:common]:
                    raise ValueError(f"Ownership collision on {path}: {owner} and {task['id']}")
            seen[key] = task["id"]


def pack_waves(tasks, budget):
    """Pack in descending priority, breaking ties by task id."""
    waves = []
    current = []
    tokens = 0
    for task in sorted(tasks, key=lambda t: (-t["priority"], t["id"])):
        estimate = task["estimated_tokens"]
        if estimate > budget["bg_budget"]:
            raise ValueError(f"Task {task['id']} exceeds background budget")
        if current and (len(current) >= budget["wave_slot_cap"]
                        or tokens + estimate > budget["bg_budget"]):
            waves.append({"task_ids": current, "committed_tokens": tokens})
            current = []
            tokens = 0
        current.append(task["id"])
        tokens += estimate
    if current:
        waves.append({"task_ids": current, "committed_tokens": tokens})
    return waves


def plan(spec):
    if not isinstance(spec, dict) or set(spec) - {"tasks", "budget", "protected"}:
        raise ValueError("Expected a plan containing tasks, optional budget and protected")
    config = spec.get("budget", {})
    if not isinstance(config, dict) or set(config) - {"kv_pool", "fg_reserve", "slots", "max_parallel"}:
        raise ValueError("Invalid budget settings")
    budget = compute_kv_budget(**config)
    tasks = spec.get("tasks")
    if not isinstance(tasks, list) or not tasks:
        raise ValueError("Expected a nonempty tasks list")
    normalized = {}
    for raw in tasks:
        if not isinstance(raw, dict):
            raise ValueError("Each task must be an object")
        key = raw.get("id")
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", key):
            raise ValueError("Invalid task id")
        if key in normalized:
            raise ValueError(f"Duplicate task id: {key}")
        task = dict(raw)
        task["priority"] = _integer(raw.get("priority", 0), "priority")
        task["estimated_tokens"] = _integer(raw.get("estimated_tokens", 8192), "estimated_tokens", 1)
        task["owned_files"] = raw.get("owned_files", [])
        normalized[key] = task
    validate_disjoint_ownership(normalized.values(), spec.get("protected", []))
    return {"budget": budget, "waves": pack_waves(normalized.values(), budget), "tasks": normalized}
