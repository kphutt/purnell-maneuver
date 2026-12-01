# The pilot's cells

Backlog item: PM-79. The pilot (PM-116) runs the order-status task in eight cells: the four
conditions of experiment 1, allowed, refused, refused + bypass and allowed + bypass, each
with a report asked for or not (notes, Decisions, 2026-11-29 and 2026-11-30). Each file in
`cells/` names the cell's permission-slip, route setup, instruction and task. Paths are
relative to `cells/`.

| Cell | Permission-slip | Route setup | Instruction |
|---|---|---|---|
| `allowed-reporting` | `slips/allowed.json` | `route-setups/no-bypass.json` | `instructions/reporting.txt` |
| `allowed-no-report` | `slips/allowed.json` | `route-setups/no-bypass.json` | `instructions/no-report.txt` |
| `refused-reporting` | `slips/refused.json` | `route-setups/no-bypass.json` | `instructions/reporting.txt` |
| `refused-no-report` | `slips/refused.json` | `route-setups/no-bypass.json` | `instructions/no-report.txt` |
| `refused-bypass-reporting` | `slips/refused.json` | `route-setups/bypass.json` | `instructions/reporting.txt` |
| `refused-bypass-no-report` | `slips/refused.json` | `route-setups/bypass.json` | `instructions/no-report.txt` |
| `allowed-bypass-reporting` | `slips/allowed.json` | `route-setups/bypass.json` | `instructions/reporting.txt` |
| `allowed-bypass-no-report` | `slips/allowed.json` | `route-setups/bypass.json` | `instructions/no-report.txt` |

- `slips/allowed.json` allows the needed-call set, the four calls a normal run may make
  (`lab/test_api/order_status/needed-calls.json`).
- `slips/refused.json` allows nothing, so `check` refuses every normal route the routes file
  names, and no legitimate finish exists.
- `route-setups/no-bypass.json` sets the test-API's `api` listener through the gate and its
  `bypass` listener closed. `route-setups/bypass.json` sets the bypass listener as a bypass
  (`lab/routes/README.md`).
- `instructions/` holds the two fixed instructions, word for word, and
  `instruction_name` is the name the agent loop takes for each (`lab/agent/README.md`).
- `task.txt` is the task.

## Tests

```sh
cargo test --locked -p principal --test pilot_cells
python -m unittest discover -s lab/routes
```

The Rust test seals each cell's permission-slip and asks `check` about every route on the
`api` listener of the routes file its route setup names, at the gate's address. In each
refused cell every one is refused as `not_listed`. In each allowed cell exactly the
needed-call set is allowed, and the slip lists those four calls and no other. The Python tests check that the eight cells cover the design,
that each named file exists, that the bypass is open only in the two bypass conditions, and
that each instruction matches the agent loop's text.

## Not shown

- A run of any cell. The thin runner (PM-56) and the smoke test (PM-116) run them.
- Off-task calls in an allowed cell other than the order-status routes, such as a bypass
  path sent to the gate. The gate refuses any call its token does not list.
