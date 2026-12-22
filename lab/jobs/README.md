# Jobs

A job is a kind of task the lab can start runs of, such as checking an order's status. Its folder holds two
templates with named blanks. To start a run, the starter gives a value for each blank. `start_job` fills in
both templates, then starts the run with `routes.start_lab`, so the principal signs the filled-in calls exactly
as it signs a hand-written permission-slip. The token format and the gate do not change: the gate still checks
exact calls.

| File | What it is |
|---|---|
| `jobs.py` | `fill_job`, which fills a job's templates, and `start_job`, which starts a run from them |
| `order-status/task.txt` | The question the agent is given, with the blank `${order}` |
| `order-status/slip.json` | The run's permission-slip, with the blanks `${order}`, `${customer}` and `${gate}` |
| `test_jobs.py` | Tests of each rule on this page, with a stand-in principal and gate |
| `test_jobs_run.py` | Two real runs from one template, orders 4471 and 4472 |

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

The run stops before the principal starts, so nothing is signed and no run folder is made, when:

- a blank has no value
- a value names no blank in either template
- a value, or its name, is not text
- a value holds anything but ASCII letters, digits and hyphens, or is empty. So `4472/../4471`, `4471/`,
  `4471?x=1`, `%34471`, `4471.json`, a space, a line ending and non-ASCII digits are all refused
- the caller gives `gate`, or the gate's address is not `127.0.0.1:PORT`
- a template has a `$` that is not a blank or `$$`, or cannot be read as UTF-8

## Who the agent is

The run id is the identity. The principal makes it and signs it into the token, and the gate refuses a token made
for another run as `other_run`. There is no separate login for the agent.

## Tests

`test_jobs.py` runs anywhere. `test_jobs_run.py` runs the real principal, which reads `/dev/urandom`, so it runs
on Linux or WSL and is skipped elsewhere. It needs `cargo`. It starts a run for order 4471 and one for order 4472
from the same template. Each run's four calls are served through its gate, the other order's four calls are refused
as `not_listed`, and the other run's token is refused as `other_run`. The run folder's permission-slip must hold
exactly the four filled calls, so a call lost, added or changed fails the test.

## Not shown / limits

- It checks that a template is filled in correctly, not that the template lists the right calls. A wrong but
  well-formed value, such as another customer's order number, still fills in and is signed. The starter has to give
  the right values.
- Every value must be known before the run starts. A job whose values are learned partway through cannot use this.
- Only `start_job` fills templates. The runner, the launch script and the scripted runs still start runs from
  hand-written slips.
- The test uses a script in the agent's place, so it shows nothing about how an AI agent copes with the list.
- The lab's signing key is still public (`lab/principal/README.md`).
