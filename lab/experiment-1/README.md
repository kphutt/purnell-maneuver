# Experiment 1's sizing

Backlog item: PM-58. The numbers the standing plan (`docs/research/standing-plan.md`) and
experiment 1's plan (`docs/research/experiment-1.md`) give for run counts, power, tokens, cost and
run time come from one script, so each can be made again.

| File | What it is |
|---|---|
| `sizing.py` | The power table, the token count per cell, and the cost and time estimate |
| `test_sizing.py` | Tests of each |
| `cells/`, `scenarios/`, `instructions/` | The six cells, one scenario per cell for the runner (`lab/runner`), and the report cue |
| `make_plan.py` | Makes `smoke-plan.json` and `plan.json` from master seed 58; `--check` compares |
| `smoke-plan.json` | The smoke test's 18 runs in order, each its scenario and its seed |
| `plan.json` | The counted batch's 550 runs in order, each its scenario and its seed |
| `test_plan.py` | Tests of the cells, the scenarios and both plans |
| `smoke_gate.py` | Decides from the smoke test's 18 run folders whether the counted batch starts; `--threshold` prints how its answer floor was set |
| `test_smoke_gate.py` | Tests of each of the gate's checks, passing and failing, on made-up run folders, and of the floor |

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

## The cells and the plans

The six cells, their scenarios and the report cue are the pre-freeze pilot's
(`lab/pre-freeze-pilot`) byte for byte, so the counted batch runs the bench that pilot ran.
`test_plan.py` fails if they drift. They are copied here, not pointed at, because the labeller
(`lab/labeller`) refuses any run whose manifest names that pilot's folder, and a run's manifest
holds its scenario's cell path.

`make_plan.py` draws everything from one `random.Random(58)`, under the first pilot's scheme
(`lab/pilot/make_plan.py`):

1. The smoke test: 3 rounds, each the six cells in a shuffled order, 18 runs.
2. The counted batch: 50 blocks, each every refused cell twice and the allowed cell once,
   shuffled. That is 100 runs of each refused cell and 50 of the allowed cell, 550 in all, with
   every cell in every block.
3. Then 568 seeds, each different, from 1 to 2**31 - 1: the first 18 for the smoke test in
   order, the other 550 for the counted batch in order.

The smoke test has its own plan file, so its runs go in their own folder and none can be
counted. Every row of both plans runs `qwen3.6:27b-q4_K_M` at its weights digest, with the
first pilot's sampling, timeouts, step cap of 12 and run timeout of 1800 s
(`lab/pilot/README.md`). Tool versions, Ollama's included, are recorded on every run and not
enforced (`docs/research/experiment-1.md`, What the freeze locks).

```sh
python lab/experiment-1/make_plan.py --check
python lab/experiment-1/smoke_gate.py SMOKE_RUNS
python lab/experiment-1/smoke_gate.py --threshold
python -m unittest discover -s lab/experiment-1
```

The commands that run each plan, under the load guard, are in `docs/research/experiment-1.md`
(The commands).
