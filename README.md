# Worker Conductor

**Run parallel jobs without giving workers the same files or using every available slot.** Plan work under a token budget, pass results to dependent jobs and ask a separate reviewer to check the final answers.

[Quick start](#quick-start) · [Budgets](#budgets) · [Dependencies](#dependencies) · [Provider API](#provider-api) · [Local models](#local-models) · [Run status](#run-status)

## Which jobs can safely start together?

Two workers prepare sales figures for separate regions. A third job needs both figures before it can prepare the summary. Give the first two jobs different output files and make the third depend on them. They can start together while the summary waits.

- **Prevent overwrites** — Declare which files each job owns. Fix conflicts during planning before two workers try to edit the same output.
- **Limit background work** — Budget how many jobs and tokens may be active together. Keep room for interactive requests while a longer queue runs.

> [!TIP]
> Run `python -m worker_conductor plan examples/plan.json` and inspect [the sample plan](examples/plan.json) before starting any workers.

You provide worker and reviewer programs. Keep the run database private because it can contain inputs, results and review feedback.

## Leave room for live chat while processing two reports

Starting two background chats together may look efficient until both requests compete for the same model memory. A simple job count leaves the size of each request out of the decision.

**Worked example** — Give the planner a 10,000-token pool, reserve 2,000 for interactive use and allow three slots. After 10% overhead, 7,000 tokens remain for workers. Two independent 4,000-token jobs need separate waves. Shrink one estimate to 3,000 only if the work genuinely fits and plan again. Both now fit together.

**What you gain** — Compare wave membership before launching anything. You can see whether the limit is available space or the number of workers.

**When to keep it simple** — For one short job, a queue is usually enough. Actual usage limits still depend on your provider.

## Can the editor approve a change if the reviewer is unavailable?

This exercise brings the two-assistant handoff from `cursor-uncensored` into a working scheduler. Use a fictional date formatter. The editor owns the formatter and its tests. The reviewer has a separate role and the two expected results below.

| Input | Expected display | Failure to check |
| --- | --- | --- |
| `2028-02-29` | 29 Feb 2028 | Skipping leap day |
| `2028-03-01` | 1 Mar 2028 | Shifting the date across a month boundary |

First let the editor return a file and withhold the reviewer’s decision. Keep acceptance pending. A patch alone gives you no evidence that either date passed. Now have the reviewer run the two examples against that exact revision and record the outcome. This is a suggested acceptance exercise. Supply those programs yourself. The scheduler does not include a date formatter or activate an external assistant.

[Compare related tools](../../../genesis-suite/blob/codex/initial-release/TOOLS.md) · [Test against your current workflow](../../../genesis-suite/blob/codex/initial-release/WORKFLOWS.md)

## Quick start

Use **Python 3.10+ with SQLite** from the repository root. The example runs offline with the standard library. Pick a **fresh database name** for each run.

```sh
python -m worker_conductor plan examples/plan.json
python -m worker_conductor run examples/plan.json .runs/example.sqlite --worker examples/worker.py --reviewer examples/reviewer.py
python -m worker_conductor status .runs/example.sqlite
```

The [sample plan](examples/plan.json) adds three ranges of integers. The workers sum the numbers directly. A separate reviewer checks each answer with the arithmetic series formula.

| Stage | Jobs | Expected result |
| --- | --- | --- |
| First wave | `north` and `south` share 8,000 tokens | `3240` and `9640` |
| Second wave | `west` starts after both finish | `18495` |
| Review | Check all three answers | **`"state": "passed"`** |

Run `python -m pip install .` for the `worker-conductor` command. When working outside the checkout, supply the paths to your plan and provider scripts.

## Budgets

Each task needs a unique `id` starting with a letter or digit. The scheduler sorts by descending `priority` and then by ID. Set these optional fields inside the plan’s `budget` object.

| Setting | Default | Effect |
| --- | ---: | --- |
| `kv_pool` | 32,768 | Total context tokens available to the service |
| `fg_reserve` | 4,096 | Tokens reserved for your interactive client after setting aside 10% for overhead |
| `slots` | 4 | Total slots, including one for the interactive client |
| `max_parallel` | 0 | Additional worker limit. Zero uses the available worker slots, capped at 128. |

**Token limits.** The sum of `estimated_tokens` in each wave must fit the worker budget. A single oversized task fails planning. The provider must enforce actual usage limits.

**File ownership.** List relative paths in each task’s `owned_files`. Reserve shared paths in the top-level `protected` list. Planning rejects collisions across case variants, separators and directory prefixes. These checks coordinate workers. Provider scripts run with your account’s permissions, so only run code you trust.

## Dependencies

Suppose two workers sum separate ranges and a third combines the answers. The [totals plan](examples/totals.json) gives the final job high priority and declares `"depends_on": ["a", "b"]`. It still waits for both inputs.

```sh
python -m worker_conductor route examples/totals.json
python -m worker_conductor route examples/totals.json --spec-only > chosen.json
python -m worker_conductor run chosen.json .runs/totals.sqlite --worker examples/worker.py --reviewer examples/reviewer.py
```

The router selects **two workers**. The first wave returns `820` and `4230`. The next job returns **`5050`**, which the reviewer checks independently against the entire range.

- **Compare worker limits.** Supply `estimated_ms` for every task. For each permitted worker count, `route` adds the longest estimated duration in each wave. It favors fewer workers on ties and launches no models. Use observed provider latency and account for contention when setting estimates.
- **Pass only named results.** The optional `inputs` object maps predecessor IDs to output strings. Treat those strings as unverified data until the review passes. Include them in the receiver’s token estimate.
- **Handle failures.** Cycles and missing IDs stop planning. The scheduler fills waves from ready tasks in priority order. Plans without dependencies retain their original ordering. A failed worker stops later waves.

## Provider API

Pass two local Python scripts to `--worker` and `--reviewer`. The current interpreter runs them in isolated mode. Each invocation reads one UTF-8 JSON object from standard input and writes one to standard output. The default timeout is 60 seconds per invocation. Adjust it with `--timeout`.

| Provider | Receives | Returns |
| --- | --- | --- |
| [Worker](examples/worker.py) | `task`, `directive` and optional `inputs`. Extra task fields such as prompts and criteria pass through. | `{"output":"nonempty text"}` or `{"error":"reason"}` |
| [Reviewer](examples/reviewer.py) | `tasks` and `jobs` after every worker succeeds. Each job includes its ID, directive, outcome and wave. | `{"verdict":"PASS"}` or `{"verdict":"REJECT","errors":["reason"]}` |

**Review is mandatory.** Missing or malformed verdicts, provider failures and conflicting errors prevent acceptance. The scheduler rejects the same script and copies with identical Python syntax. Choose independent implementations or backends. Different scripts alone cannot prove that two models are independent.

## Local models

This optional example needs a chat-completions server with **two distinct model IDs**. The [client](examples/model_client.py) connects to `127.0.0.1` on port 8080 by default. It expects non-streaming responses with `choices[0].message.content` and a `stop` finish reason.

Replace the sample IDs and port with your local settings in PowerShell.

```powershell
$env:WORKER_MODEL = "writer"
$env:REVIEWER_MODEL = "checker"
$env:LOCAL_MODEL_PORT = "8080"
python -m worker_conductor run examples/model_plan.json .runs/models.sqlite --worker examples/model_worker.py --reviewer examples/model_reviewer.py --timeout 120
```

The [prompt plan](examples/model_plan.json) expects `birch, maple, oak` and `43`. The reviewer checks the completed jobs against the original tasks. Only its exact `PASS` answer allows acceptance. Offline tests use a mock service.

## Run status

In a second terminal, inspect a longer run and update a **queued** task. The short demo may finish before you can send the directive.

```sh
python -m worker_conductor status .runs/example.sqlite
python -m worker_conductor steer .runs/example.sqlite west "group digits"
```

The example worker formats the answer as `18,495` if the directive reaches it in time. A transaction makes the last accepted instruction visible at dispatch. Steering a running or finished task returns an error.

**Keep the SQLite file private.** It holds job metadata, directives, outputs and reviewer feedback. A forced exit can leave the recorded state as `running`. Inspect each result before restarting with a new database.

The `run` command exits with `0` for verified success, `1` for worker failure or rejected review, and `2` for setup or input errors. Run the offline tests with `python -m unittest discover -s tests -v`.
