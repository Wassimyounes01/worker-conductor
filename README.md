# Worker Conductor

Run local tasks concurrently while reserving capacity for an interactive session. The scheduler checks file ownership before launching any worker, records progress in SQLite and asks a separate reviewer to verify the results.

Requires Python 3.10+ with SQLite. The runtime uses only the standard library.

## Try a complete run

From the repository root, use a fresh database name for each execution.

```sh
python -m worker_conductor plan examples/plan.json
python -m worker_conductor run examples/plan.json .runs/example.sqlite --worker examples/worker.py --reviewer examples/reviewer.py
python -m worker_conductor status .runs/example.sqlite
```

The example adds three ranges of integers. The first two jobs share an 8,000-token budget. The third starts when both finish. The reviewer independently computes each result with the arithmetic series formula. Expect outputs of **3240**, **9640** and **18495**, and a final state of `passed`.

Install with `python -m pip install .` to use the `worker-conductor` command from another directory. Supply paths to your own plan and provider scripts.

## Plan a workload

Edit [the sample plan](examples/plan.json). The optional `budget` accepts the following settings.

| Setting | Default | Meaning |
| --- | ---: | --- |
| `kv_pool` | 32768 | Total context tokens available to the shared service |
| `fg_reserve` | 4096 | Tokens held for the interactive client after reserving 10% for overhead |
| `slots` | 4 | Total slots, including one for the foreground client |
| `max_parallel` | 0 | Optional additional worker limit. Zero uses all available worker slots, capped at 128 |

Give each task a unique `id` starting with a letter or digit. The scheduler sorts by descending `priority` and then by ID. Each wave must fit both the slot cap and the sum of declared `estimated_tokens`. An individual task that exceeds the worker budget causes planning to fail. Providers must enforce their own actual usage limits.

List relative file claims in `owned_files` and reserve shared paths under `protected`. The planner checks collisions, including case, separators and directory prefixes. These are coordination rules. Providers are trusted local programs that run with your account's permissions. Only use scripts you control.

## Route dependent work

[The totals plan](examples/totals.json) adds two ranges independently and passes their outputs to a third worker. Its high priority cannot override the dependency. The reviewer checks the result directly against the full range.

```sh
python -m worker_conductor route examples/totals.json
python -m worker_conductor route examples/totals.json --spec-only > chosen.json
python -m worker_conductor run chosen.json .runs/totals.sqlite --worker examples/worker.py --reviewer examples/reviewer.py
```

The example chooses two workers and returns **5050**. For each allowed width, the router sums the longest declared `estimated_ms` in each wave. It breaks ties in favor of fewer workers. These are estimates. Measure actual provider latency and include any shared-resource contention in your estimates. The router never launches a model.

Use `depends_on` to list the exact earlier jobs whose outputs a task needs. The scheduler checks for cycles and missing IDs before starting. Only named predecessors appear in the provider's optional `inputs` object, keyed by job ID. They are unverified strings until the final review. Treat them as data and account for them in the receiving job's token estimate. A failed worker stops subsequent waves. Plans with dependencies fill available capacity from ready jobs in priority order. Existing independent plans keep their original ordering.

## Connect a worker and a reviewer

The CLI takes two local Python script paths. It runs each script with the current Python interpreter in isolated mode. Every invocation receives one UTF-8 JSON object on standard input and writes one JSON object to standard output. The default timeout is 60 seconds per invocation. Adjust it using `--timeout`.

- **Worker** receives `{"task": {...}, "directive": "..."}`. Extra task fields pass through, so you can add a prompt, acceptance criteria or other inputs. Return a nonempty string in `{"output": "..."}` or report `{"error": "..."}`. The example [worker](examples/worker.py) recognizes the directive `group digits`.
- **Reviewer** receives `{"tasks": [...], "jobs": [...]}` after every worker succeeds. Jobs include each ID, directive, outcome and wave. Return `{"verdict":"PASS"}` for acceptance or `{"verdict":"REJECT","errors":["reason"]}` for rejection. Missing or malformed verdicts, provider failures and conflicting error fields prevent acceptance. See the [reviewer](examples/reviewer.py).

The scheduler rejects the same script and copies with identical Python syntax. Choose independent implementations or backends for a meaningful review. The scheduler cannot prove that two different scripts use separate underlying models.

## Optional local model example

Use this example with a local server that exposes two distinct model IDs through a chat-completions API. The [client](examples/model_client.py) sends requests to `127.0.0.1` on port 8080 by default. It expects non-streaming responses with `choices[0].message.content` and a `stop` finish reason.

Set `WORKER_MODEL` and `REVIEWER_MODEL` to the two actual IDs your server provides. Set `LOCAL_MODEL_PORT` if the service uses another port. For example, in PowerShell, replace the sample IDs before running the following commands.

```powershell
$env:WORKER_MODEL = "writer"
$env:REVIEWER_MODEL = "checker"
$env:LOCAL_MODEL_PORT = "8080"
python -m worker_conductor run examples/model_plan.json .runs/models.sqlite --worker examples/model_worker.py --reviewer examples/model_reviewer.py --timeout 120
```

The [prompt plan](examples/model_plan.json) checks sorting and arithmetic. Expect `birch, maple, oak` and `43`. The reviewer receives the original tasks and completed jobs. Both providers require distinct configured names. Only an exact `PASS` response from the reviewer allows acceptance. The offline tests mock the local service.

## Observe and steer

During a longer run, use a second terminal to inspect progress or replace the instruction for a queued task.

```sh
python -m worker_conductor status .runs/example.sqlite
python -m worker_conductor steer .runs/example.sqlite west "group digits"
```

The demo usually finishes in under a second. The steering command succeeds only while the task is queued. A transaction makes the last accepted instruction visible at dispatch. Steering a running or finished task returns an error.

The database stores job metadata, directives, worker outputs and reviewer feedback. Keep it private. Worker failure stops later waves. After an interruption, inspect each result before rerunning with a fresh database. A forced process exit can leave the last recorded state as `running`.

The run command exits with `0` for verified success, `1` for worker failure or rejected review, and `2` for setup or input errors. Run the offline test suite with `python -m unittest discover -s tests -v`.
