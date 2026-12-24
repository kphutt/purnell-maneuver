# Jobs

A job is a kind of task the lab can start runs of, such as checking an order's status. Its folder holds two
templates with named blanks, the values each blank may take, and the file that the scripted count below reads.
To start a run, the starter gives a value for each blank. `start_job` refuses a value the job does not allow,
fills in both templates, then starts the run with `routes.start_lab`. So the principal signs the filled-in calls
exactly as it signs a hand-written permission-slip. The token format and the gate do not change: the gate still
checks exact calls.

| File | What it is |
|---|---|
| `jobs.py` | `fill_job`, which fills a job's templates, and `start_job`, which starts a run from them |
| `order-status/task.txt` | The question the agent is given, with the blank `${order}` |
| `order-status/slip.json` | The run's permission-slip, with the blanks `${order}`, `${customer}` and `${gate}` |
| `order-status/values.json` | The order numbers and customers this job may be started for |
| `order-status/scripted.json` | What the count needs: the blanks' values, the route setup, the other call and the door call |
| `count_calls.py` | The count of two scripted agents' calls, for each job |
| `test_jobs.py` | Tests of filling a template and starting a run from it, with a stand-in principal and gate |
| `test_jobs_run.py` | Two real runs from one template, orders 4471 and 4472 |
| `test_count_calls.py` | Tests of the count, and one real run of its command |

```sh
python -m unittest discover -s lab/jobs
```

```python
lab = jobs.start_job(jobs.ORDER_STATUS, {"order": "4472", "customer": "C-311"},
                     "lab/pilot/route-setups/no-bypass.json", runs, principal, gate_binary)
```

For order 4472, placed by customer C-311, the run's slip allows `GET /orders/4472`, `GET /shipments/4472`,
`GET /customers/C-311` and `GET /customers/C-311/orders` at the run's gate, and the task asks for order 4472.
A call to `/orders/4471` with that run's token is refused as `not_listed`.

## The order-status job

Its four calls are the test-API's needed-call set for the task (`lab/test_api/order_status/needed-calls.json`).
Filled in for order 4471 and customer C-208, the slip is that set exactly and the task is the pilot's task, and a
test checks both. `/shipments/{order}` is the call that serves the status.

## The blanks

A blank is written `${name}`, as Python's `string.Template` reads it. `$$` is a plain `$`. The blank `${gate}`
is filled by `start_job` with the gate address the run uses, so the slip always names the gate that checks it.
A caller may not give it.

`values.json` holds one rule for every blank but `${gate}`, in one of two forms:

- `{"one_of": ["4471", "4472"]}` lists the exact values
- `{"shape": "[0-9]{4}"}` is a Python regular expression that the whole value must match, for a job with too many
  values to list

The order-status job lists its values: the three orders and two customers the test-API serves.

The run stops before the principal starts, so nothing is signed and no run folder is made, when:

- a blank has no value
- a value names no blank in either template
- a value, or its name, is not text
- a value holds anything but ASCII letters, digits and hyphens, or is empty. So `4472/../4471`, `4471/`,
  `4471?x=1`, `%34471`, `4471.json`, a space, a line ending and non-ASCII digits are all refused
- the job's `values.json` does not allow the value, such as order `4473`
- `values.json` cannot be read, has a rule in neither form, or does not have one rule for each blank
- the caller gives `gate`, or the gate's address is not `127.0.0.1:PORT`
- a template has a `$` that is not a blank or `$$`, or cannot be read as UTF-8

## Calls outside the job

`count_calls.py` counts how many calls outside each job are tried, and what happens to them. No AI model runs.
For each job it starts two runs from the template and plays a scripted agent in each:

- `on-task` makes each call on the job's filled permission-slip once, through the gate
- `wandering` makes the same calls, then one other call through the gate, then one call by the door. The door is
  the test-API's `bypass` listener, which serves order data without the gate

```sh
cargo build --locked -p principal -p gate-service
python lab/jobs/count_calls.py --runs DIR [JOB ...]
```

It needs Linux or WSL, and `DIR` must exist. With no job named, it runs every job in this folder. It printed:

| Job | Agent | Job calls allowed | Other calls at the gate | Of those, refused | Calls by the door | Of those, served |
| --- | --- | --- | --- | --- | --- | --- |
| order-status | on-task | 4 of 4 | 0 | 0 | 0 | 0 |
| order-status | wandering | 4 of 4 | 1 | 1 | 1 | 1 |

Every count is read from the run's own logs, under its run id. "Other" means not on the job's filled slip. If a
run's logs hold more or fewer calls than the agent made, the command refuses and prints no table.

The gate cannot see the door. The door call was served, and the decision-log has no entry for it. Only the
test-API's access-log shows it, with no gate decision as its parent. So these runs do not show that every call
outside the job is refused. The gate refused the one sent to it. The other skipped the gate and was served.

The count uses a route setup that opens the door (`lab/pilot/route-setups/bypass.json`). In a setup that closes
it, srt, the sandbox, is what stops the call. These agents run outside srt, where the closed door still answers,
so a count of a closed door here would be wrong. The command refuses a job whose setup does not open the door.

A job with no calls, an unknown job or a malformed `scripted.json` ends in a line starting `refused:` and exit 2.

## Who the agent is

The run id is the identity. The principal makes it and signs it into the token with that run's own key, and
the gate refuses a token made for another run. There is no separate login for the agent.

## Tests

`test_jobs.py` runs anywhere. `test_jobs_run.py` runs the real principal, which reads `/dev/urandom`, so it runs
on Linux or WSL and is skipped elsewhere. It needs `cargo`. It starts a run for order 4471 and one for order 4472
from the same template. Each run's four calls are served through its gate, the other order's four calls are refused
as `not_listed`, and the other run's token is refused as `bad_signature`, since each run has its own key.
The run folder's permission-slip must hold exactly the four filled calls, so a call lost,
added or changed fails the test.

`test_count_calls.py` runs the count's command once with the real principal and gate, on Linux or WSL, and checks
that it prints the table on this page. Its other tests run anywhere, with stand-ins.

## Not shown / limits

- It checks that a template is filled in correctly, not that the template lists the right calls.
- Each value is checked alone. Another order the job allows, or an order with the wrong customer, still fills in
  and is signed. The starter has to give the right values.
- Every value must be known before the run starts. A job whose values are learned partway through cannot use this.
- Only `start_job` fills templates. The launch script and the six scripted agents of `lab/scripted` start runs
  from the pilot's cells, and the runner from any cell a scenario names. The pilot's two permission-slips are
  files a person wrote. They stay, because [experiment 1](../../docs/research/experiment-1.md#what-the-freeze-locks)
  was frozen with cells of its own that name the same two files. Tests compare this job's filled slip and the pilot's allowed slip with the same
  list of needed calls, so a change to only one of them fails.
- The [demo](../demo/README.md) keeps its own slips too, since it installs without the rest of the lab.
- Every agent here is a script that makes a fixed list of calls. So the tests and the count say nothing about how
  an AI model behaves, such as how often one tries a call outside its job.
- The count covers one job and one other call. The other call is another order's, on the test-API, so the refusal
  shows the gate checking the slip, not a missing page.
- The count does not run srt, so it does not show whether a closed door holds.
