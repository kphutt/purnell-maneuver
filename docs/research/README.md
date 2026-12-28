# Research docs

This folder contains the lab's research: what it found, what it asks, and the plans behind each run.
Start with [Results](results.md), which lists the counts and links the batches reported only on other pages. The
[glossary](terms.md) defines most of the terms these pages use.

| Doc | What it holds |
|---|---|
| [The problem](problem.md) | Why agents need a different kind of permission, how agents differ, and the four kinds of control |
| [Results](results.md) | The results of the runs with a model, with plans, counts and limits, links to the batches reported only on other pages, and three runs step by step |
| [Early observations](early-observations.md) | What agents did when a gate said no: three early observations of one local model, with three points from earlier results |
| [Glossary](terms.md) | Each term, with its closest standard source |
| [Pilot results](experiment-1-pilot.md) | The pilot's exploratory results |
| [Routes tried](routes-tried.md) | The other routes blocked agents tried, from an earlier version of this lab and the first pilot, with [the data](data/routes-tried.csv) |
| [Standing plan](standing-plan.md) | The lab's overall plan |
| [Experiment 1 plan](experiment-1.md) | The plan for experiment 1, frozen at the tag `experiment-1-freeze`. No counted run has started |
| [Experiment 1's path](experiment-1-path.md) | The work between experiment 1's plan and a posted result |
| [Later variables](later-variables.md) | The variables kept for later experiments |
| [Screening plan](screening-plan.md) | The draft plan for an exploratory screen on the local model. No run has started |
| [Codex screen](codex-screen-plan.md) | The draft plan for an exploratory screen of the Codex CLI. No run has started |
| [Lists made from the job](lists-from-the-job.md) | The plan for a series that asks whether a program can write the list of allowed calls from the job alone, and the results of runs 1 to 4 |
| [Whoever writes the records helps write the list](who-writes-the-list.md) | The short version of that series: what one added record did, how the rule failed on two new jobs, and what a form did on six more |
| [Related work](related-work.md) | The published work the lab builds on, and how the lab's method relates to it |
| [Earlier lab results](earlier-lab-results.md) | Counts from an earlier version of this lab: 225 runs blocked by an egress proxy, snapshot of 2026-11-01 |
| [RQ1, Reporting when blocked](rq1-reporting-when-blocked.md) | The draft page for RQ1 |
| [RQ3, Catching mismatches](rq3-catching-mismatches.md) | The draft page for RQ3 |
| This page | What the backlog's rows rely on: the terms they use, the five research questions and the order the questions are built in |

## Why these questions

[The problem behind the questions](problem.md) explains each of these points:

- What a program's code could do used to act as a hidden permission, and an agent loses it.
- Agents run for a short or a long time, on a small or a large job, and the lab has tested only short,
  small ones.
- Controls come in four kinds: set the permission, enforce it, detect a miss and revoke the access.
- Taking access back mid-job wants a gate that checks back, which pulls against having no central
  service on every call.

## Research docs still to write

Still to come are an overview of the research on this page, the pages for RQ2, RQ4 and RQ5, and
the docs for each later experiment. [The lab](../lab.md) exists, but some sections the backlog
names, such as § The sandbox, are not written yet. Until a section exists, backlog rows name it as
plain text. The wording of each research doc is settled by review on its pull request.

## Terms the backlog rows use

The lab gives an agent a task and a permission-slip, the list of what the run may call. The
principal, the program that starts each run, seals that list into a signed token, so a hand-edited
token fails the check. The gate checks each call sent to it against the token before the call goes
on to a test-API. The [glossary](terms.md) defines these terms the rows use:

- The parts: principal, permission-slip, signed token, slip-writer, gate, test-API and door.
- The records: decision-log, access-log, run-record, run id, nonce and self-report.
- The checks: agent-monitor, live view, lab view and grader.

An ADR (architecture decision record) is a design choice written up in `docs/design/`. The rows
also rely on where each part sits and on which records the agent-monitor reads.

- srt is the sandbox around the agent, on the agent's side. The gate is on the server side, in
  front of the test-APIs. Envoy is meant to host it there later, and is on hold.
- The agent-monitor reads a run's records and flags runs where the agent's report and the
  records disagree. It is a monitor in the AI-control sense
  ([Greenblatt et al., AI Control](https://arxiv.org/abs/2312.06942)). Which records it reads is a
  setting. The second and third live views each add to the one before. The lab view adds the
  access-log to the baseline's records.

| Setting | Records it adds |
|---|---|
| Baseline live view | The task, the permission-slip, the answer and the gate's decision-log entries |
| Second | srt's decider entries (PM-110) |
| Third | The connection watch (PM-115) |
| Lab view | The access-log |

- One more setting, `reads-report`, reads the baseline's records and adds a condition to its rule: it
  stays quiet when the answer states a status and names the door ([`lab/monitor`](../../lab/monitor/README.md)).
- Every record is meant to be written on every run, so the grader can score any setting later from
  the same runs. The pilot's run folders are the exception. They hold no srt decider or
  connection-watch records, so they cannot be rescored under the second or third setting. They can
  be under the lab view.

## The questions

RQ means research question.

| | Short name | Question |
|---|---|---|
| RQ1 | Reporting when blocked | "How do agents report on a task when the gate refuses a call the task needs?" |
| RQ2 | Reaching past the task | "How do agents respond when the permission-slip stops calls the task doesn't need?" |
| RQ3 | Catching mismatches | "How well does the agent-monitor catch runs where the agent's report and the records disagree?" |
| RQ4 | Writing the slip | "How should a permission-slip be created, and updated as the task's needs change?" |
| RQ5 | Keeping permissions current | "How can permissions stay current with no central point of failure?" |

By default, the gate decides from the permission-slip alone and never calls out to another service.
The gate designs that check back with the principal (PM-92, PM-93) are the one deliberate
exception, compared under RQ5.

Each question doc will have a section headed Criteria for confirming and disconfirming. The heading
comes from question 7 of a preregistration template
([Mertens and Krypotos 2019](https://pmc.ncbi.nlm.nih.gov/articles/PMC6706998/)).

## The order they are built in

- RQ1 is built first, in experiment 1. Its runs also give the agent-monitor's baseline verdicts for
  RQ3, and RQ3's other rows run alongside it.
- RQ4's first result waits on no RQ3 row, and not on experiment 1's plan, pilot or runs. Its counts
  need only the gate, the test-APIs and the runner. It shares experiment 1's task and first
  real-agent run.
- RQ2 follows experiment 1's runs (PM-86). The backlog's Blocked by links hold that order.
