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
python lab/experiment-1/sizing.py cost RUNS --price-in 0 --price-out 0 --design first-results --smoke 3
python lab/experiment-1/sizing.py power --p1 0.25 --p2 0.5 --n 100
python lab/experiment-1/sizing.py power --p1 0.321 --p2 0.071 --n 100 --n2 50 --alpha 0.0166667
python lab/experiment-1/sizing.py confound --n 25 --k 5
python -m unittest discover -s lab/experiment-1
```

RUNS holds run folders, such as the pilot's. `power` needs none; with `--p1`, `--p2`, `--n` and
`--alpha` it gives one figure instead of the table, and `--n2` sets a second cell of another size.
`confound` gives how often two pilot arms of `--n` runs, at a few pairs of true shares, give counts
that differ by at most `--k`, which is how often the confound rule keeps a test. `cost` counts each cell of a design at its run
count plus 3 smoke runs, or `--per-cell` runs and `--smoke` smoke runs, and takes each new cell's
tokens and run time from the pilot cell nearest it. `--design full` (the default) is the standing
plan's 12 cells; `--design first-results` is experiment 1's six (`DESIGNS` in the script).

The script uses only Python's standard library, as the lab's other analysis scripts do. It writes
out Fisher's exact test, its exact power and Fleiss's formula, so the numbers need no extra package.
The tests check each formula against known values.
