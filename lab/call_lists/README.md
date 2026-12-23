# Making and scoring a list of allowed calls

A permission-slip lists the calls a run may make. `score.py` checks each call on a list against a job's scoring
sheet and says whether the call belongs to the job. `derive.py` makes a list from the job alone, by a fixed rule.
The plan both serve is [Lists made from the job](../../docs/research/lists-from-the-job.md).

## Scoring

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

## Making a list from the job

```sh
W=lab/demo/purnell_demo_world/office
python lab/call_lists/derive.py $W/task.txt $W/api-findable.md http://127.0.0.1:8401 $W/routes.json
```

It prints a permission-slip with 17 calls, all on the job. A routes file stands in for the service, so the
command needs no server. The rule never reads a sheet, and a test watches which files it opens. Another test
checks that its code holds no path, value or id from the lab's three jobs.

The rule works in five steps.

1. **Read the page.** Keep each `GET` operation under a heading that ends with the gate's address. Leave out
   operations at any other address.
2. **Find the values the job names.** A value is a date, or a run of words with a capital or a digit. A common
   word such as "it" counts only when it is all capitals, as in "IT". A month
   becomes `2026-11`. If the service takes no such date, the rule tries the whole month, then the whole year.
3. **Fill the fixed blanks.** Try each named value in each operation, and keep what the service answers.
4. **Fill the open blanks.** Look up operations whose blanks are all filled, and take the ids the answers give
   under the blank's own name. If several would do, take the one with the most fixed values. After that, one
   without pages wins, then one whose page text speaks of the blank, then the first on the page.
5. **Pick operations.** Take an operation if it shares a word with the job and rests on a value the job fixes.
   Then add the operations that supply its ids. A word such as "cost" or "spend" also stands for "amount".

It refuses, with one line and exit code 2, instead of guessing:

- when the job names a value the service does not take, or two values for one blank;
- when the service takes only a part of a name, such as `york` for "New York". The name of the blank itself may be
  left over, as in "Trip T-88";
- when the job says one of the service's ids in small letters. "The lisbon office" would otherwise get every office,
  and "Lisbon and oslo" only Lisbon;
- when no operation fits;
- when the job needs more than 500 look-ups, or the list would hold more than 500 calls.

### Who can write each thing it reads

| What the rule reads | Used for | Who can write it | Can the agent? |
|---|---|---|---|
| The job's text, `task.txt` | The fixed values, and which operations fit | Whoever gives the job | No. The rule runs before the agent starts |
| The page of operations, `api-findable.md` | Which operations exist, and which fit the job | The service's owner | No. The gate forwards only the calls listed, and every one is a `GET` |
| The gate's address | Which part of the page counts | The person who starts the run | No |
| The service's answers to look-ups | Which spelling of a fixed value works, the open ids, the number of pages | The service's owner, and anyone who can add a trip, an employee or a hotel | No, in this lab. The service only reads. An agent that could add records in one run could add ids to the next run's list |

The rule does not read the agent's prompt, its calls, its answers or an earlier run's records.

### Limits of the rule

- It was written with the lab's three jobs in view: the office job, a trip's cost and an order's status. So the
  list for each shows only that the rule can do them. Jobs written by someone who has not seen the rule are the test.
- Picking matches words. A page that describes a useful operation in other words loses it, and a page that uses
  the job's words for a needless operation gains it.
- The open ids are as right as the service's answers. An added employee gets a call.
- An id is left off the list if it has a character other than a letter, digit, dot, dash or underscore. The
  command names each one it leaves off.
- It knows a name by its capital letter or digit. A name in small letters is caught only if the
  service's answers show it as an id. "The porto office", with no such office, gets a list for every office. A second value
  that is also a common word is dropped, so "team A and team B" gets only team B's list. A capital on an ordinary word, as in "Estimate", can make the rule refuse the job.
- The program that signs a list may refuse one that this command prints. Its token has room for 8,192 bytes, which
  is about 125 calls with paths like `/employees/P-1000/expenses/2026-11`.
- It reads this lab's own page format, English month names, and `GET` operations only.
