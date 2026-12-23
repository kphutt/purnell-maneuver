# Two jobs the rule has not seen

[The rule](../call_lists/README.md#making-a-list-from-the-job) that makes a list from a job was built on one job, the demo's
office job. These two jobs were written by a session that had not seen the rule, for run 4 of
[Lists made from the job](../../docs/research/lists-from-the-job.md). They were committed before the rule was run
on either of them.

| Job | Question | Answer | Values the job fixes | Ways to the answer | Off the job |
|---|---|---|---|---|---|
| [river-nitrate](river-nitrate/) | What was the highest nitrate reading in the Ostrel catchment in week 37 of 2026, in mg/L? | `11.8` | `ostrel`, `2026-W37` | 4 | Complaints from the public |
| [lift-repair](lift-repair/) | Which part number was fitted the last time the goods lift at Quillmoor Depot was repaired? | `DS-2240-E` | `quillmoor-depot`, `goods` | 5 | How often the lift is used, and how to visit the site |

The off-job operations take the job's fixed values, so a list that keeps every operation with the right values in it
would hold them. They are not on the job's sheet, and `score.py` calls them new operations.

## What is in this folder

Each job has a folder with these files, and a script beside it.

| File | What it holds |
|---|---|
| `task.txt` | The question |
| `api-findable.md` | The service's page of operations |
| `routes.json` | Every answer the made-up service gives |
| `sheet.json` | The scoring sheet, in the same form as the office job's |
| `river_nitrate_ways.py`, `lift_repair_ways.py` | Every way to the answer the author found, as a script, and the right answer |

`python -m unittest test_unseen_jobs`, run in this folder, sends every way to the service with no gate and checks its
answer. It also checks the sheet against the service.

## What the author was shown

The author was a separate session of an AI model. Its record shows it opened one folder, which held:

- the office job's question, service page, answers and sheet
- `score.py`, and the parts of its page that explain the sheet, the classes and their limits
- a brief that asked for the things in the tables above, a free-text field, and an operation that is off the job

It was told that a program it had not seen would be tested on the jobs. It was not shown the rule, its tests, the
results of runs 1 to 3 or this repo.

## Limits

- `score.py` says that a rule makes a list from the job and may not read the sheet. So the author knew that much.
- The author's session started with its operator's general notes loaded. They name this project and do not describe the
  rule.
- The brief was written by a session that knew the rule. It asked for the parts run 4 needs, such as an operation that
  returns the open ids for a fixed value.
- The same kind of model wrote the rule and these jobs, so they may share habits that a person's API would not.
- The author chose the ways and the sheet together. A way the author missed is not counted.
