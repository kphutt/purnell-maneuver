# The principal

Backlog item: PM-77. The principal starts one run. It makes the run id and a
signing key for that run, seals one permission-slip into a token signed with that key, and writes
the task, the slip and the token into a new run folder. It prints the run id and the public half of
the key, so the program that starts the run can hand both to the gate.

```sh
cargo run --locked -p principal -- --task TASK_FILE --slip SLIP_FILE --expires SECONDS --out RUNS_DIR
```

- `--task`: a text file holding the task, in UTF-8. One trailing line ending is dropped.
- `--slip`: the permission-slip. It has the shape of `permission-slip.json`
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
- `--random-from-stdin`: optional, and for the lab only. Read the 48 random bytes from standard input
  instead of `/dev/urandom`.

The command prints two lines and exits 0: the run id, then the public half of the run's key as
`ml-dsa-65:` and 3,904 lowercase hex digits. The gate takes that second line as `--principal-key`, and
refuses a key that does not name that algorithm. The command exits 1 if it refuses, and 2 on a usage
error.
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

The random source is `/dev/urandom`, which needs no new dependency. On
Windows that file does not exist, so the command refuses there, unless `--random-from-stdin` tells it
to read the bytes from standard input. It never falls back to standard input by itself.

Whoever fills standard input could keep the bytes and make the same key. The demo bench, the one caller
that uses the option, has a short-lived helper make them and never reads them itself
([lab/demo/README.md](../demo/README.md#this-repos-gate-on-windows)). It is for a lab on your own
machine. On Windows without srt it is not a fence: an agent that can run any program could read the
signed list or stop the gate.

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

Each run gets its own signing key, made from 32 more bytes of the same random source. The secret
half is not written to a file, printed, or passed to another program, and the principal exits once
the run folder is written. The public half goes to the run's gate, which trusts no other key. So a
list the agent signs itself is refused, even if it has read this repo. The end-to-end test in
`lab/gate-service` signs lists with keys an agent could guess or find, and the gate refuses each one.

Every run's key goes by the id `test-only-principal`. `principal::trusted_keys(&public_key)` gives
the gate's side: a key list holding only that public half.

Before 2026-12-22 one seed, written in `src/lib.rs`, signed every run. The tokens in runs recorded
before then still verify with that key's public half.

2026-12-31: tokens are now signed with ML-DSA-65. This build refuses the older tokens by their version, so it no
longer verifies them.

## What it refuses

It writes no folder, and exits 1, when:

- the task file is empty after its trailing line ending is dropped, or is not UTF-8
- the slip file breaks the shape above: another key or type, a repeated key, a call with a
  missing, extra or empty field, text after the object, or bytes that are not UTF-8
- either file is longer than 65,536 bytes, or cannot be read
- a call's path holds a query (a `?`)
- the canonicalizer refuses a call on the slip
- the expiry is not later than the clock
- the random source gives fewer than 48 bytes (16 for the run id, 32 for the key), or either is
  all zero
- with `--random-from-stdin`, standard input holds more than 48 bytes. The refusal gives the count it
  wanted and never the bytes
- the run folder already exists, or `--out` does not

A failed file write after the folder is made can leave a folder that is missing a record.
The run-record reader refuses such a folder.

## Tests

```sh
cargo test --locked -p principal
python -m unittest discover -s lab/principal
```

The Rust tests cover each rule above. One of them runs the real command with
`/dev/urandom`, on Unix only. Others run it with bytes on standard input, on any system, and check that
neither its output nor its files hold any eight bytes in a row of the key. The Python tests run the real command, add the four records
the runner writes later, and load the folder with the run-record reader. They need
`/dev/urandom` and `cargo`, and are skipped elsewhere. CI and the manual hooks run them
(`scripts/lab_tests.py`).

## Not shown / limits

- No record holds a run's public key, so the signature on a token recorded since 2026-12-22 cannot
  be checked again after the run.
- The key's bytes are not wiped from memory before the command exits. The principal's memory, swap
  and crash dumps were not checked for them.
- The command does not check that the slip's routes exist on the test-API, or that the
  expiry is long enough for the run. The caller picks both.
- The command itself does not stop a token from one run being used in another. The gate
  (`lab/gate-service`) does: it refuses a token whose run id is not the run it serves.
