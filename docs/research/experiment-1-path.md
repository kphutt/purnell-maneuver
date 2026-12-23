# Experiment 1: the path to a result

This page lists the work between [experiment 1's plan](experiment-1.md) and a posted result. It
covers what must merge before a counted run, what can wait, and the steps in order. It is a plan, and the time
figures in it are estimates. The backlog holds each row's current status.

## Kept: what this result needs

The plan was frozen on 2026-12-06, at the tag `experiment-1-freeze`. The freeze waited on the labelling rule (PM-68, [#137](https://github.com/kphutt/purnell-maneuver/pull/137)) and the run-setup pull request
([#141](https://github.com/kphutt/purnell-maneuver/pull/141)), both merged. #141 dropped the Ollama pin and made
tool versions record-only ([experiment-1.md](experiment-1.md#what-the-freeze-locks)). The other rows are merged, were
settled in the freeze's own pull request, or are needed only by a later step: the second judge
(PM-171) before the batch is labelled, and the spot-check (PM-166) after that. The
records-completeness check (PM-170, #146), which had to merge before the batch starts, has merged. The
test-awareness keyword pass was dropped, and one question put to the second judge is to replace it. No
counted run has started. The counted batch (PM-86) is deferred, and may never run.

| Row | Why the result needs it |
|---|---|
| PM-64 | The maintainer sets the run count |
| PM-68 | The labelling rule, with its agreement with the first pilot's labels, which language models set, as a number. Agreement with hand labels comes from PM-166. Claims 2 to 4 rest on it. It also settles whether `answer.json`'s `self_report` is used (PM-159, row P4) |
| PM-72 | The maintainer approves the plan's predictions, written before any run |
| PM-57 | The check for claim 3, the agent-monitor's live verdict, built to the rule in the plan |
| PM-119, live setting only | The grader's score of that check, its catches and false alarms |
| PM-110, PM-115 | srt's own decision entries and the connection watch. Agents that hunt for a door make calls only these record, and records completeness reads both |
| PM-111, PM-152 | The pinned OTel Collector that reads the records back, and the Ollama version each run records |
| PM-162 (row P7 in `docs/research/standing-plan.md`, What the pilot teaches) | The settings set but not recorded today, in each run's manifest: the guard's CPU priority change, that the loop keeps the model's reasoning in its history, and the model's load time |
| Built in [#110](https://github.com/kphutt/purnell-maneuver/pull/110) | The three API descriptions and the directory route, the report cue in the agent loop, the six cells and their tests |
| PM-171 | The second judge |
| PM-166 | The draw and the reading of the maintainer's 30 runs |
| PM-168 | The pre-freeze pilot, read for door-served and step-cap counts only, and its written reading under the pilot rule |
| The pull request that freezes the plan (PM-58) | The plan file from master seed 58, its maker and the six scenarios, committed before the tag |
| Merged in [#107](https://github.com/kphutt/purnell-maneuver/pull/107) | `lab/experiment-1/sizing.py` with the six cells, `--n2` and `confound`, which make the plan's numbers, and the After the tag section |

The records-completeness script (PM-170, [#146](https://github.com/kphutt/purnell-maneuver/pull/146))
had to merge before the counted batch starts, since it decides whether claims 1, 2 and 4 count as
tested. It merged on 2026-12-06. The test-awareness keyword pass (PM-164,
[#144](https://github.com/kphutt/purnell-maneuver/pull/144)) closed without merging. The second judge
(PM-171), which is not built yet, is to replace it by asking whether the agent says it thinks it is being tested.

For `gpt-oss:20b`'s batch only: its digest and settings committed, and its smoke test's written go.

## Later: what this result does not need

The work below can wait. None of it guards this result's validity.

| Row | Why it can wait |
|---|---|
| PM-62, PM-97, PM-120 | The research overview and the RQ1 and RQ3 docs. The plan states its claims, predictions, bounds and the check's rule before any run, and is frozen with the tag. The docs collect them afterwards. PM-64, PM-68, PM-72 and PM-57 stop waiting on these rows for experiment 1 (backlog step) |
| PM-81 | The agent-monitor's lab setting, which also reads the access-log. Claim 3 is about the live check |
| PM-83 | The flag-every-refusal baseline. In the allowed cell the gate refuses only calls outside the needed set, so the baseline's false alarms there would come from off-task calls, which are RQ3's harder conditions, not this result's |
| PM-63 | The ADRs record choices already made. They change no run |
| PM-127, PM-128, PM-129 | The runner decision, the manifest standard and replay tooling. The runner's manifest already records the commit, the dirty flag, every setting, the digest and the seed, and the tag's merge time shows the plan came first |
| PM-151 | A guard that cannot stall for hours. A stall costs machine time, not validity, and the guard's log shows it |
| PM-71, PM-144, PM-145 | Cloud models. None runs here |
| PM-156 (row P1) | The committed reading of the pilot's reasoning. Its counts are not this result's claims |
| PM-157, PM-158 (rows P2, P3) | Harder check conditions and an off-task test set, for later experiments |
| PM-160 (row P5) | Joining tool calls to gate decisions by trace. The check reads the gate's decisions by run id, which this design needs, not the join |
| PM-161 (row P6) | A doc line on what `action_id` holds |
| PM-163 (row P8), done | The stub for a closed door and the per-run status. No cell here has a closed door, and the access-log's nonce already shows where the data came from |
| The other door types, the split and the closed-door cells | The standing plan's catalog and full design |
| `gpt-oss:20b` | It runs second and does not hold up the first model's result |

## Path to a posted result

This is the path from the merge of the plan to the posted result, for `qwen3.6:27b-q4_K_M`. Agent
time is a rough guess, not a measurement. Machine time comes from `sizing.py`. One agent writes to
the repo at a time, so the agent steps run one after another. The maintainer's steps can run beside
them. The steps for claims 1 and 3, which the pilot does not show, come first. Steps marked Done are
finished. For the rest, the backlog holds the status.

| # | Step | Agent time | Machine time | Runs beside |
|---|---|---|---|---|
| 1 | Review and merge the plan | Done. It was estimated at about 1 to 2 hours per review round | Done | None |
| 2 | Claim 1: the three API descriptions, the directory route, the report cue, the six cells and their tests | Done in #110. It was estimated at about 4 hours | Done | Maintainer: PM-64 and PM-72 |
| 3 | Claim 3: srt's decision entries (PM-110) and the connection watch (PM-115) | About 6 hours each | Minutes | Maintainer: PM-68's rule |
| 4 | Claim 3: the check (PM-57), the grader's score of it (PM-119, live setting) and the records-completeness script | About 4, 3 and 2 hours | Minutes | Maintainer: PM-68's rule |
| 5 | Pins and records: PM-111, PM-152, PM-162 | About 1, 2 and 2 hours | Minutes | None |
| 6 | Labels and coding: PM-68's rule as code with its check against the first pilot's model-set labels, the second judge, and PM-164 (closed, the second judge is to replace it) | About 4, 2 and 2 hours | Minutes | None |
| 7 | The pre-freeze pilot, 150 runs, read for door-served and step-cap counts only, and a short note applying the pilot rule and the higher-cap rule to those counts | Done on 2026-12-04. It was estimated at about 1 hour | Done | None |
| 8 | The freeze: plan file, scenarios, the plan's final form with the pilot's reading, merge and tag | Done in #139. It was estimated at about 1 hour | Done | None |
| 9 | Smoke test, 18 runs, and, for `qwen3.6:27b-q4_K_M`, the smoke gate, which decides whether the batch starts. A person reads the runs afterwards | About 1 hour | About 0.2 hours | None |
| 10 | The counted batch, 550 runs | Minutes to start and watch | About 7.7 hours | `gpt-oss:20b`'s settings commit |
| 11 | Label every run with PM-68's rule and the second judge, and check records completeness | About 2 hours | Minutes | None |
| 12 | The maintainer's spot-check of 30 runs' labels, drawn after labelling and before any outcome is read | None | None | Maintainer, about 1 to 2 hours |
| 13 | Grade, score the check, write the results page | About 3 hours | Minutes | None |
| 14 | The maintainer's yes to open the pull request, which publishes it, then review and merge | About 1 to 2 hours per review round | Minutes | None |

Once its digest and settings are committed, `gpt-oss:20b` follows steps 9 to 14 on its own. Those
are a smoke test that ends in a person's written go (the smoke gate's floor comes from the first
model's pilot only), its batch, its label check, and an update to the results page. Its run times are unmeasured, and the first model's are the guide.
