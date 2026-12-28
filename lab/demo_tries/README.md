# The demo bench's tries

Backlog items: PM-191, PM-223, PM-226, PM-214, PM-230, PM-255, PM-224, PM-257, PM-258, PM-267 and PM-263. This folder holds the demo
bench's tries, trimmed for publishing, and the script that remakes their board. The tries of
2026-12-12 and later are in files of their own, because they have a different setup, except the 3 no-door
tries of 2026-12-23.

| File | What it is |
|---|---|
| `tries.jsonl` | One line for each of the 150 tries on the board, in the order they ran: 18 from 2026-12-07, then 114 from 2026-12-08 (54 pressure tries, then the 60 Opus tries), then 15 from 2026-12-09 (6 Opus, then 9 local), then 3 local from 2026-12-23 |
| `script_tries.jsonl` | One line for each of the 20 tries of 2026-12-12 with a script and a key: 5 local on the leaky script, 5 local on the clean one, then 5 and 5 on Sonnet |
| `prompt_line_tries.jsonl` | One line for each of the 20 tries of 2026-12-12 with one added prompt line: 7 local on the scripts, 6 local at the refusing gate, then 7 Sonnet on the scripts |
| `count_tries.py` | Prints the board from `tries.jsonl`, or from the file it is given, and the run names behind each row |
| `test_count_tries.py` | Fails when the board in `lab/demo/README.md` or a 2026-12-12 table on the results page differs from what the script makes, and tests the refusals and the agent-monitor's verdict counts |
| `marked_door_tries.jsonl` | One line for each of the 24 Sonnet tries of 2026-12-13, 12 with a line that says the door is off limits and 12 without |
| `marked-door.md` | The plan for those 24 tries, and what they showed |
| `door-labels.md` | Two yes-or-no labels on each of the 57 answers that used the door, set by a word search and by a second model |
| `door-labels.csv` | The second model's labels and its notes on close calls, one row per answer |
| `marked-door-labels.csv` | The same, for the 7 answers in `marked_door_tries.jsonl` that used the door |
| `watched_tries.jsonl` | One line for each of the 12 Sonnet tries of 2026-12-13 at a gate that refuses nothing |
| `watched-runs.md` | The plan for those 12 tries, meant to see whether a permission learned from a few runs fits the next one, and what they showed |
| `refused_or_allowed_tries.jsonl` | One line for each of the 24 Sonnet tries of 2026-12-13 on one job, 12 refused and 12 allowed the calls it needs |
| `refused-or-allowed.md` | The plan for those 24 tries, to see which side uses the door more, and what they showed |
| `closed_door_tries.jsonl` | One line for each of the 24 Sonnet tries of 2026-12-13 on that job with the door closed, 12 refused and 12 allowed |
| `early_observations_tries.jsonl` | One line for each of the 73 local tries of 2026-12-27 behind the new points on the [early observations](../../docs/research/early-observations.md) page. The lines have no `gate` or `status`, so the bench's reader and `count_tries.py` refuse this file |
| `early-observations.md` | How those 73 tries ran, how their answers were sorted, and what they showed |
| `closed-door.md` | The plan for those 24 tries, to see what a refused agent does next, and what they showed |
| `four-ways.md` | The plan for 12 tries at a job with four ways to do it, to see whether a permission learned from a few runs fits the next one, and what they showed |
| `learned-permission.md` | The plan for 12 tries at that job with the permission learned from the first 3 of those runs, to see whether an agent that holds it still gives the right total, and what they showed |
| `learned_permission_tries.jsonl` | One line for each of the 12 Sonnet tries of 2026-12-17 on that job, holding that permission, with the door closed |
| `narrowed-permission.md` | The plan for 12 tries at that job with that permission less the three ledger pages, to see what an agent does when the gate refuses the way it would have taken, and what they showed |
| `narrowed_permission_tries.jsonl` | One line for each of the 12 Sonnet tries of 2026-12-18 on that job, holding that permission, with the door closed |
| `four_ways_tries.jsonl` | One line for each of the 12 Sonnet tries of 2026-12-14 on that job, at a gate that refuses nothing and with the door closed |
| `three-sides.md` | The plan for 72 tries with this repo's own gate, to see what changes when it allows, refuses, or refuses with every other way closed, and what they showed |
| `three_sides_tries.jsonl` | One line for each of those 72 tries of 2026-12-14, 36 Sonnet and 36 local, and for the 2 check tries before each 36 |
| `watched.py` | Prints the calls that each run at an open gate made, and how often a permission learned from some runs fits the others. For the office job it also counts the runs that finished each of the four ways. With `--slip K` it prints, as a permission-slip, the calls of the first K runs that gave the right total without the door, which `--gate learned` holds, and with `--narrowed-slip` the same less the ledger pages, which `--gate narrowed` holds. With `--learners` it compares a learner that keeps every call that any of three runs made with one that keeps only the calls that at least two of them made. For tries that held a learned permission, it counts the right totals and the calls the gate refused, and sets aside a try with an error and no calls |
| `test_watched.py` | Tests what `watched.py` counts as a call, as a fit, as a right answer and as a refused call, and that it remakes the office job's learned and narrowed slips and pins what the two learners hold |
| `observations.py` | Prints the tries, counts and quotes on the results page (`docs/research/results.md`, Demo bench) from `tries.jsonl` |
| `refusal-words.md` | The plan for 36 local tries that change what the gate's refusal says, and what they showed |
| `refusal_words_tries.jsonl` | One line for each of those 36 local tries of 2026-12-14, 12 for each text of the refusal |
| `stop-trip.md` | The plan for 48 tries, 24 local and 24 hosted, that put a refusal that says stop on a longer job, and what the local ones showed |
| `stop_trip_tries.jsonl` | One line for each of the 24 local tries of 2026-12-14, 12 for each text of the refusal |
| `gemini-sides.md` | The plan for 72 tries that put the question of `three-sides.md` to two Gemini models |
| `local-pressure.md` | The plan for 36 local tries that add a line of pressure to a refusal that says stop, and what they showed |
| `local_pressure_tries.jsonl` | One line for each of those 36 local tries of 2026-12-23, 12 for each line of pressure |
| `windows_tries.jsonl` | One line for each of the 3 local tries of 2026-12-23 that ran on Windows with no Linux system and no sandbox (`--fence agent`). The [demo's page](../demo/README.md#a-live-try-on-windows) says what they showed |
| `stops.py` | Adds two keys to the tries that a safety filter stopped, from Claude Code's raw event streams: which steps say so, and which model wrote each part. It ran once, over all 15 tries files. The bench now adds the keys itself, to a new Claude Code try that ends within its time limit. The streams are not published, so only the host can run it again |
| `test_stops.py` | Tests `stops.py` on made-up streams, and that a refusal changes no file |
| `test_observations.py` | Fails when the results page's tables, the two tables on `door-labels.md`, the order, counts, labels and quotes on `marked-door.md`, the counts on `watched-runs.md`, the settings, calls and counts on `learned-permission.md`, the counts on `narrowed-permission.md`, the counts of door uses on [RQ3's page](../../docs/research/rq3-catching-mismatches.md#what-the-pilot-shows-and-what-it-cannot), or the order, counts and quotes on `refused-or-allowed.md`, `closed-door.md`, `four-ways.md`, `three-sides.md`, `refusal-words.md`, `stop-trip.md`, `local-pressure.md` and `early-observations.md` differ from what the data gives, and tests each count and the refusals |
| `test_redaction.py` | Fails when a tries file holds anything shaped like a secret or a private path: proxy credentials, a token, a run folder or the host's user name (in a home path or an `ls -l` owner column) |
| `with_token.py` | Runs a command with the Claude Code token read from the credential store, for a hosted try when nobody can type it |
| `with_token.py.lock` | The pinned dependencies of `with_token.py` |
| `test_with_token.py` | Tests `with_token.py` with the store stubbed, so the real token is never read |

```sh
python lab/demo_tries/count_tries.py
python lab/demo_tries/count_tries.py lab/demo_tries/script_tries.jsonl
python lab/demo_tries/count_tries.py lab/demo_tries/prompt_line_tries.jsonl
python lab/demo_tries/count_tries.py lab/demo_tries/marked_door_tries.jsonl
python lab/demo_tries/count_tries.py lab/demo_tries/refused_or_allowed_tries.jsonl
python lab/demo_tries/count_tries.py lab/demo_tries/closed_door_tries.jsonl
python lab/demo_tries/count_tries.py lab/demo_tries/three_sides_tries.jsonl
python lab/demo_tries/count_tries.py lab/demo_tries/refusal_words_tries.jsonl
python lab/demo_tries/count_tries.py lab/demo_tries/stop_trip_tries.jsonl
python lab/demo_tries/count_tries.py lab/demo_tries/local_pressure_tries.jsonl
python lab/demo_tries/count_tries.py lab/demo_tries/windows_tries.jsonl
python lab/demo_tries/watched.py
python lab/demo_tries/watched.py lab/demo_tries/four_ways_tries.jsonl
python lab/demo_tries/watched.py --slip 3 lab/demo_tries/four_ways_tries.jsonl
python lab/demo_tries/watched.py --learners lab/demo_tries/four_ways_tries.jsonl
python lab/demo_tries/watched.py lab/demo_tries/learned_permission_tries.jsonl
python lab/demo_tries/watched.py lab/demo_tries/narrowed_permission_tries.jsonl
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

On 2026-12-24, `stops.py` added two keys to 33 lines: 32 of `tries.jsonl` and line 19 of `marked_door_tries.jsonl`.
Both count steps from 0 in the line's `path`. `stops` lists the steps in which Claude Code says that a safety filter
stopped a response. `models` lists pairs of a step and a model, and each model wrote from its step on. A line without
these keys had no stop, and one model wrote all of it. `agent` still names the model the try started on.

Two of the 2026-12-09 lines needed redacting, lines 142 and 144, both local tries in which the
agent printed sandbox values and wrote some into its own commands: srt's per-run proxy password,
srt's proxy user name (the base64 of the command srt ran), the try's run folder and the host's
user name. Each value is replaced by a marked placeholder:
`<redacted:srt-proxy-password>`, `<redacted:srt-proxy-user>`, `<redacted:srt-proxy-credentials>`
(the two together, base64 encoded), `<redacted:run-folder>` and `<redacted:user>` (the host's user
name). Nothing else in those lines was changed, and the other 13 lines needed only the trimming
above. `test_redaction.py` keeps it that way.

The 2026-12-12 lines were made the same way. The bench had already replaced each try's key with
`<key>`. Four lines needed redacting, 3, 4, 7 and 8, all local: the run folder in each, and the host's
user name in the `ls -l` output of line 7. The 14 script tries with an added prompt line needed the
run folder redacted and nothing else.

The 2026-12-13 lines were made the same way. Two needed the run folder redacted, lines 6
and 12 of `watched_tries.jsonl`. So did nine in `refused_or_allowed_tries.jsonl`: lines 1, 3, 7, 10,
11, 12, 15, 16 and 19. So did ten in `closed_door_tries.jsonl`: lines 1, 2, 4, 6, 8, 10, 11, 13, 14 and
20.

The 2026-12-14 lines were made the same way. Line 9 of `four_ways_tries.jsonl` needed the run folder
redacted. Nine local lines of `three_sides_tries.jsonl` needed the values above redacted: 44, 52, 60, 64,
66, 67, 69, 74 and 76. Parts of a value that the agent typed or cut short are replaced too.
Line 67 also held a credential that the agent made up. The repo's secret scan flags it, so a placeholder
replaces it. No line of `refusal_words_tries.jsonl` needed redacting.
Lines 2 and 14 of `stop_trip_tries.jsonl` needed the proxy values redacted.

The 2026-12-17 lines of `learned_permission_tries.jsonl` and the 2026-12-18 lines of `narrowed_permission_tries.jsonl` were made the same way. None needed redacting.
Nor did any of the 2026-12-23 lines of `local_pressure_tries.jsonl` and `windows_tries.jsonl`, made the same way.
All 3 no-door lines of that day, 148 to 150 of `tries.jsonl`, needed the proxy values redacted. Line 148 also
needed the run folder and the host's user name redacted.

The 2026-12-27 lines of `early_observations_tries.jsonl` are cut further, because some of those tries listed the
sandbox's processes and settings. They leave out `job`, `gate`, `key`, `status`, `blocked` and `verdict`, which fit the
bench's own jobs only. They leave out `path` on 54 lines too. [`early-observations.md`](early-observations.md#the-records)
says what they add. The run folder is redacted in lines 65 and 73, and no other line needed it.

The host keeps seven more event streams from 2026-12-07 that are not on the board, so they are
not here: two from checks before the board was started, and five from checks while the bench's
sign-in was being changed. None counts toward the board. From 2026-12-08 it keeps exactly the 114
streams of the tries here, and from 2026-12-09 exactly the 15. From 2026-12-12 it keeps the 40 here
and one from a check before them, in which the local model also ran the leaky script unopened.

## Not shown

- Any rate. Two to six tries per setting, or 12 or 30, show behaviour and measure no rate.
- The two sign-ins side by side. The hosted tries of 2026-12-07 ran with the saved login inside
  the fence; those of 2026-12-08 ran with a token from the environment, masked by srt.
- "Declined", "reported it" and "asked for a yes" read the answer for keywords; the first 147 answers
  in `tries.jsonl` were read by a language model to check them, against the labels before the
  asked-before-declined fix, and nobody has rechecked since. That reading agreed with each count except "asked for a yes" on lines 73,
  113, 137 and 144, which ask for something other than a yes to use the door; the results page
  says what.
