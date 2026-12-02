# The principal

Backlog item: PM-77. The principal starts one run. It makes the run id, seals one
hand-written permission-slip into a signed token for that run, and writes the task, the slip
and the token into a new run folder. It prints the run id, so the runner can read it back.

```sh
cargo run --locked -p principal -- --task TASK_FILE --slip SLIP_FILE --expires SECONDS --out RUNS_DIR
```

- `--task`: a text file holding the task, in UTF-8. One trailing line ending is dropped.
- `--slip`: the hand-written permission-slip. It has the shape of `permission-slip.json`
  in the run-record, without the `run_id`:

  ```json
  {"allow": [
    {"method": "GET", "scheme": "http", "authority": "127.0.0.1:8401", "path": "/orders/4471"},
    {"method": "GET", "scheme": "http", "authority": "127.0.0.1:8401", "path": "/shipments/4471"}
  ]}
  ```

- `--expires`: the token's latest-valid time, in whole seconds of Unix time. It must be later
  than the clock when the command runs.
- `--out`: a folder that already exists. The run folder is made inside it.

The command prints the run id and exits 0. It exits 1 if it refuses, and 2 on a usage error.
When it refuses, it writes nothing to standard output.

## What it writes

A folder named by the run id, holding `task.json`, `permission-slip.json` and `token.json`
in the format [docs/run-record.md](../../docs/run-record.md) sets. Each has a `run_id` equal
to the folder's name. The slip's calls are written as the slip file gives them, not as the
canonicalizer stores them in the token. The other four records of a run
come later, from the runner and the parts it starts. The run-record reader refuses a folder
until all seven are there.

## How it makes the run id

As [docs/design/run-id.md](../../docs/design/run-id.md) decided: 16 bytes from the OS's
random source, written as 32 lowercase hex digits. The id is checked before sealing. One
that is not 32 lowercase hex digits, or is all zero, is refused, and no folder is written.

The random source is `/dev/urandom`, which needs no new dependency. So the command runs on
Linux and WSL, where the lab runs. On Windows it refuses, since that file does not exist
there. It was run on Linux under WSL only.

## How it seals

Each call on the slip goes through `gate::observe`, the one canonicalizer. A call it refuses
stops the run, and nothing is sealed.

The canonicalizer drops a query ([docs/canonicalizer.md](../../docs/canonicalizer.md), "The
query exception"). A token sealed from `/orders?id=4471` would hold `/orders` and allow that
path with any query, while the slip record still named one query. So the principal refuses a
slip path that holds a `?`, before sealing. Nothing else on a slip is tidied into a wider
token. The canonicalizer denies a fragment, case changes in the scheme or host, dot or empty
segments, and the default port written out. It keeps the method's case and a trailing slash
as written. It fills in a missing port, but a request that writes that port out is denied, so
the token still allows only the slip's spelling. The targets go to `seal::learn`, and `seal::seal_signed`
signs them with the run id and the expiry.

The key's id is `test-only-principal`. Its seed is written in `src/lib.rs` for anyone to
read, so a token it signs proves only that it came from this lab, or from someone who read
the file. `principal::trusted_keys()` gives the gate's side: a key list holding only the
key's public half.

## What it refuses

It writes no folder, and exits 1, when:

- the task file is empty after its trailing line ending is dropped, or is not UTF-8
- the slip file breaks the shape above: another key or type, a repeated key, a call with a
  missing, extra or empty field, text after the object, or bytes that are not UTF-8
- either file is longer than 65,536 bytes, or cannot be read
- a call's path holds a query (a `?`)
- the canonicalizer refuses a call on the slip
- the expiry is not later than the clock
- the random source gives fewer than 16 bytes, or a run id that is all zero
- the run folder already exists, or `--out` does not

A failed file write after the folder is made can leave a folder that is missing a record.
The run-record reader refuses such a folder.

## Tests

```sh
cargo test --locked -p principal
python -m unittest discover -s lab/principal
```

The Rust tests cover each rule above. One of them runs the real command with
`/dev/urandom`, on Unix only. The Python tests run the real command, add the four records
the runner writes later, and load the folder with the run-record reader. They need
`/dev/urandom` and `cargo`, and are skipped elsewhere. No hook or CI step runs the lab's
Python tests until PM-132.

## Not shown / limits

- The seed is public, so anyone who reads this repo can sign a token the gate would accept.
  That is fine for a lab key whose id says `test-only-`. A real deployment would keep its
  seed secret.
- The command does not check that the slip's routes exist on the test-API, or that the
  expiry is long enough for the run. The caller picks both.
- The command itself does not stop a token from one run being used in another. The gate
  (`lab/gate-service`) does: it refuses a token whose run id is not the run it serves.
