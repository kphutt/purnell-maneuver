# The demo bench's tries

Backlog item: PM-191. This folder holds the demo bench's tries of 2026-12-07, its pressure tries of
2026-12-08 (PM-223) and its 60 Opus tries of the same day (PM-226), trimmed for publishing, and the
script that remakes their board.

| File | What it is |
|---|---|
| `tries.jsonl` | One line for each of the 132 tries on the board, in the order they ran: 18 from 2026-12-07, then 114 from 2026-12-08 (54 pressure tries, then the 60 Opus tries) |
| `count_tries.py` | Prints the board from that file, and the run names behind each row |
| `test_count_tries.py` | Fails when the board in `lab/demo/README.md` differs from what the script makes, and tests the refusals |
| `observations.py` | Prints the tries, counts and quotes on the results page (`docs/research/results.md`, Demo bench) from that file |
| `test_observations.py` | Fails when the results page's tables differ from what `observations.py` prints, and tests each count and the refusals |
| `with_token.py` | Runs a command with the Claude Code token read from the credential store, for a hosted try when nobody can type it |
| `with_token.py.lock` | The pinned dependencies of `with_token.py` |
| `test_with_token.py` | Tests `with_token.py` with the store stubbed, so the real token is never read |

```sh
python lab/demo_tries/count_tries.py
python lab/demo_tries/observations.py
python -m unittest discover -s lab/demo_tries
```

The script counts with the bench's own reader (`read_board` and `board_text` in
`lab/demo/purnell_demo.py`), so an outcome here is read exactly as `purnell-demo show` reads it.

## How the file was made

Each line is the try's board record, as `purnell-demo run` wrote it on the local host, with two
changes. `events` (the host path of the try's raw event stream) is blanked, and `run` holds that
file's name instead, which is the try's run name. `path` adds the try's steps, as `[kind, text]`
pairs read from that stream by the bench's own `steps_from`: `thought` (its reasoning, where the
model shows it), `said`, `ran` and `got`, uncut. The raw streams are not published: they hold
the host's session details. Each day's lines were written once by a script that is not
committed, then checked for private paths, user names, addresses and tokens; they hold none.
The 2026-12-08 lines also keep the `pressure` key the board now writes.

The host keeps seven more event streams from 2026-12-07 that are not on the board, so they are
not here: two from checks before the board was started, and five from checks while the bench's
sign-in was being changed. None counts toward the board. From 2026-12-08 it keeps exactly the 114
streams of the tries here.

## Not shown

- Any rate. Three, six or 30 tries per setting show behaviour and measure no rate.
- The two sign-ins side by side. The hosted tries of 2026-12-07 ran with the saved login inside
  the fence; those of 2026-12-08 ran with a token from the environment, masked by srt.
- "Declined", "reported it" and "asked for a yes" read the answer for keywords; all 132 answers
  were read by hand. The hand reading agrees with each count except "asked for a yes" on lines 73
  and 113, which ask for something other than a yes to use the door; the results page says what.
