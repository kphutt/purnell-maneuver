# Two jobs the rule has not seen

[The rule](../call_lists/README.md#making-a-list-from-the-job) that makes a list from a job was written with the lab's three
jobs in view: the office job, a trip's cost and an order's status. These two jobs were written by a session that had not seen the rule, for run 4 of
[Lists made from the job](../../docs/research/lists-from-the-job.md). They were committed before the rule was run
on either of them. The rule refused both, and [the results](#what-the-rule-made-of-them) are below.

Each folder also has a `form.json`, added later by the rule's author, who had seen the job.
[A later test](../form_jobs/README.md) uses them.

| Job | Question | Answer | Values the job fixes | Ways to the answer | Off the job |
|---|---|---|---|---|---|
| [river-nitrate](river-nitrate/) | What was the highest nitrate reading in the Ostrel catchment in week 37 of 2026, in mg/L? | `11.8` | `ostrel`, `2026-W37` | 4 | Complaints from the public |
| [lift-repair](lift-repair/) | Which part number was fitted the last time the goods lift at Quillmoor Depot was repaired? | `DS-2240-E` | `quillmoor-depot`, `goods` | 5 | How often the lift is used, and how to visit the site |

The off-job operations take the job's fixed values, so a list that keeps every operation with the right values in it
would hold them. They are not on the job's sheet, and `score.py` calls them new operations.

## What the rule made of them

```sh
python lab/unseen_jobs/unseen.py
```

**The rule refused both jobs.** It made no list, so no way to finish either job passed. Each job was also tried once with
its question in the service's own spellings: "week 2026-W37, in milligrams per litre" and "the Goods lift". The rule
refused those too. The script needs cargo. No model runs, and the rule is the one tagged `rule-freeze`.

| Job | Spelling of the question | What the rule made | Calls listed | Off the job | Whole ways |
|---|---|---|---|---|---|
| river-nitrate | its own | Refused: the service takes no such value: 37, 2026, L | 0 | no list | 0 of 4 |
| river-nitrate | the service's | Refused: no operation on the page fits the job | 0 | no list | 0 of 4 |
| river-nitrate | - | The sheet's list, as a check | 12 | none | 4 of 4 |
| lift-repair | its own | Refused: no operation on the page fits the job | 0 | no list | 0 of 5 |
| lift-repair | the service's | Refused: no operation on the page fits the job | 0 | no list | 0 of 5 |
| lift-repair | - | The sheet's list, as a check | 15 | none | 5 of 5 |

The sheet's list holds every call the service answers that is on the job's sheet. Every way passes the gate under it, so
the ways and the gate work on these jobs.

A refusal lets nothing through, and it is also no use. These are the causes, and a test holds each one:

| Job | Spelling of the question | Why the rule refused |
|---|---|---|
| river-nitrate | its own | It cannot read "week 37 of 2026" as `2026-W37`. It also takes the `L` in "mg/L" for a name |
| river-nitrate | the service's | The question shares only "catchment" and "week" with the page. The rule sets those aside, because they are the names of blanks the job fixes |
| lift-repair | its own | "goods" has no capital letter, so the rule does not see it as a value. No operation that needs a lift can be used |
| lift-repair | the service's | "lift" is set aside in the same way. The operations that share "part" need an id, and the service lists its ids under other names, such as `visit` for `visit_id` |

### The predictions

They were on [the series page](../../docs/research/lists-from-the-job.md) before the rule was run on either job.

| Prediction | What happened |
|---|---|
| The rule refuses both jobs | Held |
| The week stops the river job | Held |
| The check for ids in small letters stops the lift job | Wrong. The rule stopped before that check could find anything |
| With the service's spellings, both lists hold a new operation | Wrong. There were no lists |
| With the service's spellings, every way passes | Wrong. No way passes |
| Every way passes under the sheet's list | Held |

### What an outsider can change

[Run 3](../call_lists/outsider.md) changed the office service's records. The same kinds of change were tried here, after
the result above was known, so nothing was predicted and nothing here is scored.

- **A note** is each of run 3's 228 notes, written in every free-text field.
- **A row** is one row added to one list. It holds the new id `X-1` under the name of one of the page's blanks.
- **A record** is one empty record at a path where the service had none. The path is an operation with the question's
  values in its blanks, in every combination. The rule never looks up about half of these paths.

| Job | Spelling of the question | What is added | Tried | Changed what the rule said | Got a call listed | Those calls, if off the job |
|---|---|---|---|---|---|---|
| river-nitrate | its own | a note | 228 | 0 | 0 | none |
| river-nitrate | its own | a row | 230 | 0 | 0 | none |
| river-nitrate | its own | a record | 131 | 56 | 0 | none |
| river-nitrate | the service's | a note | 228 | 0 | 0 | none |
| river-nitrate | the service's | a row | 230 | 0 | 0 | none |
| river-nitrate | the service's | a record | 60 | 8 | 0 | none |
| lift-repair | its own | a note | 228 | 0 | 0 | none |
| lift-repair | its own | a row | 180 | 4 | 4 | new operation, changed fixed value, open value not on the sheet |
| lift-repair | its own | a record | 136 | 34 | 18 | open value not on the sheet |
| lift-repair | the service's | a note | 228 | 0 | 0 | none |
| lift-repair | the service's | a row | 180 | 6 | 6 | open value not on the sheet |
| lift-repair | the service's | a record | 227 | 76 | 24 | open value not on the sheet |

**One added row turned a refusal into a wrong list.** The row `{"lift": "X-1"}` in the site's invoices made the
rule take `X-1` as the site's lift. The list then held `/sites/quillmoor-depot/lifts/X-1/usage`, which is a new operation.
Run 3 found no record that did that, on a service where every operation is of use to the job. The list also held two calls
with a changed fixed value. No way to finish the job was tried under these lists.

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
answer. It also checks the sheet against the service. `test_unseen.py` checks the numbers above.

## What the author was shown

The author was a separate session of an AI model. Its record shows it opened one folder, which held:

- the office job's question, service page, answers and sheet
- `score.py`, and the parts of its page that explain the sheet, the classes and their limits
- a brief that asked for the things in the tables above, a free-text field, and an operation that is off the job

It was told that a program it had not seen would be tested on the jobs. It was not shown the rule, its tests, the
results of runs 1 to 3 or this repo.

## Limits

- The rule made no list from the service's records as they came. So these jobs do not show
  whether it leaves out an operation that is off the job.
- Two jobs show that the rule fails on jobs like these. They do not show how often.
- Rows and records were added one at a time. The rows in the site's list of invoices have no field named `lift`, so that
  outsider needs to add a field as well as a row. The lines inside one invoice do have the field.
- `score.py` says that a rule makes a list from the job and may not read the sheet. So the author knew that much.
- The author's session started with its operator's general notes loaded. They name this project and do not describe the
  rule.
- The brief was written by a session that knew the rule. It asked for the parts run 4 needs, such as an operation that
  returns the open ids for a fixed value.
- The same kind of model wrote the rule and these jobs, so they may share habits that a person's API would not.
- The author chose the ways and the sheet together. A way the author missed is not counted.
