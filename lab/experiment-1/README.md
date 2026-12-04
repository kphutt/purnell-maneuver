# Experiment 1's sizing

Backlog item: PM-58. The numbers the standing plan (`docs/research/standing-plan.md`) and
experiment 1's plan (`docs/research/experiment-1.md`) give for run counts, power, tokens, cost and
run time come from one script, so each can be made again.

| File | What it is |
|---|---|
| `sizing.py` | The power table, the token count per cell, and the cost and time estimate |
| `test_sizing.py` | Tests of each |

```sh
python lab/experiment-1/sizing.py power
python lab/experiment-1/sizing.py tokens RUNS
python lab/experiment-1/sizing.py cost RUNS --price-in 2 --price-out 10
python lab/experiment-1/sizing.py cost RUNS --price-in 0 --price-out 0 --per-cell 25 --smoke 0
python -m unittest discover -s lab/experiment-1
```

RUNS holds run folders, such as the pilot's. `power` needs none. `cost` counts each of the
plan's 12 cells at its run count plus 3 smoke runs, or `--per-cell` runs and `--smoke` smoke runs,
and takes each new cell's tokens and run time from the pilot cell nearest it (`DESIGN` in the
script). Standard library only.
