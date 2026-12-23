# Scoring a list of allowed calls

A permission-slip lists the calls a run may make. `score.py` checks each call on a list against a job's scoring
sheet and says whether the call belongs to the job. The plan it serves is
[Lists made from the job](../../docs/research/lists-from-the-job.md).

```sh
python lab/call_lists/score.py lab/call_lists/office-sheet.json lab/demo/purnell_demo_world/office/learned-slip.json
```

It prints how many different calls the list holds, how many are on the job, and each call that is not. It
exits 2, with one line that says why, when the sheet or the list cannot be read.
A key given twice is refused too, as the program that signs a list refuses it. Odd characters print as
escapes, so a path cannot add a line to the report.

## The sheet

[office-sheet.json](office-sheet.json) is the sheet for the demo bench's office job: "How much did the Lisbon
office spend on hotels in November 2026, in euros?" It holds three things.

| Part | For the office job |
|---|---|
| The operations the job can use | All seven the expense service offers at the gate |
| The values the job fixes | The office, `lisbon`, and the month, `2026-11` |
| The ids the job leaves open | The ids the service returns for Lisbon and that month: 5 trips, 3 employees, 3 ledger pages and 3 hotels |

The trips include `T-84`, an October trip, because the service lists every Lisbon trip and gives no way to
ask for one month.

## The classes

The query is dropped before scoring, because the gate drops it too. Nothing else is folded, so another
spelling is another value.

| Class | Meaning | Example |
|---|---|---|
| On the job | A listed operation with the job's fixed values and ids on the sheet | `/offices/lisbon/employees` |
| New operation | The job's operations have no such path, method or address | `/offices/lisbon/budget` |
| Changed fixed value | A listed operation with another office or month, or another spelling of the job's | `/offices/oslo/employees`, `/offices/Lisbon/employees` |
| Open value not on the sheet | A listed operation with the fixed values right and an id the sheet does not hold | `/employees/P-40/expenses/2026-11` |

A call with both a changed fixed value and an unknown id counts as a changed fixed value.

## Limits

- The sheet says what the job can use, not the least it needs. The office job can be done four ways, and
  the sheet covers all four.
- A call that is on the job can still return more than the job needs. A ledger page shows every office's
  rows for the month.
- All seven operations at the gate are ones this job can use. So here a new operation can only be a path,
  method or address the service's page does not list at the gate.
- The sheet covers one job on one made-up service.
