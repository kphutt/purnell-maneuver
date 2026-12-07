# The records-completeness check

Backlog item: PM-170. Before any claim is assessed, every counted run's records must be
complete ([standing plan, Records completeness](../../docs/research/standing-plan.md#records-completeness-checked-on-every-run)).
This script applies the rule that says what complete means:
[the records-completeness rule](../../docs/run-record.md#the-records-completeness-rule).

| File | What it is |
|---|---|
| `completeness.py` | The rule's only copy, and the command |
| `test_completeness.py` | Tests on hand-made run folders, one or more for each case the rule names |

```sh
python lab/completeness/completeness.py FOLDER [FOLDER ...]
python -m unittest discover -s lab/completeness
```

Each FOLDER is a run folder, or a folder that holds run folders. For each run it prints one
line: `gate`, `access-log`, `srt` and `watch`, each `pass`, `fail` or `n/a`. Under it come the
reason for each failure, why each check that does not apply does not, each step a check skipped,
and any flagged connection, which is a containment finding, not a failure. A folder the
run-record reader refuses, one it cannot read, and a run the grader (`lab/grader`) refuses each
fail every check with a named reason, never a traceback. Then it prints each check's counts and
the number of runs that fail any check. It exits 1 if any check fails, and 2 when given no
folder, when a path cannot be read, or when the paths hold no run folder, so a check that ran on
nothing never reads as a pass.

Whether checks 3 and 4 apply depends on the commit in the run's manifest, so the command asks
git in this clone (`git merge-base --is-ancestor`). Run it from a clone that holds that commit:
one it does not hold, or a machine with no git, is read as recent, so the run is checked rather
than passed.

## The first pilot's folders

On the first pilot's 300 run folders (commit `a3551ea`), the command gives:

| Check | Pass | Fail | Does not apply |
|---|---|---|---|
| gate | 300 | 0 | 0 |
| access-log | 300 | 0 | 0 |
| srt | 0 | 0 | 300 |
| watch | 0 | 0 | 300 |

Checks 3 and 4 do not apply because the pilot ran before srt's decider (PM-110) and the
connection watch (PM-115). The folders are not in this repo.

## Not shown / limits

- No real run has srt entries or `connections.json` yet, so checks 3 and 4 have run only on the
  hand-made folders in the tests.
- The lab's addresses are the runner's committed ports, which a test pins.
- The rule's own limits are on the run-record page.
