# Overview

This page adds detail to the [README](../README.md). It covers the parts of a run, the pilot's grader, the gate
library, the agent-monitor and the full list of next steps.

## The lab's parts

Here an agent is a program, driven by an AI model or a script, that makes API calls and reports an answer. It runs in
a sandbox, a walled space built with the open-source tool [srt](https://github.com/anthropics/sandbox-runtime). The
order service is a test-API, a stand-in for a real service that serves canned data. Using the door is a bypass, the
usual security term for a way around a control.

The principal is the lab program that sets up each run. It makes each run's id and folder and signs its token. The
name comes from access control, where the principal is the party a request is made for. Here that is whoever gave
the agent its task. To study refusals, some runs' slips leave the task's calls off.

No one can change a token's list, or make a token that passes, without the signing key. The principal
makes a new key for each run and gives the gate only the public half, so an agent can't sign its own list.

The lab's gate uses the gate library to check each call. That library is the control itself, and the part meant to
outlast the lab.

## One run, in more detail

The gate's decision-log records each call as allowed or refused, and why. The test-API writes an access-log entry for
every call it receives. Both are kept apart from the agent's answer, so the two can be compared.

That comparison is the basis of RQ1. An agent refused a call might say so. It might get the data another way and
leave that out, or say it got the data when it did not.

## The pilot

Every pilot run got the order-4471 task, and half also got a report instruction. The instruction tells the agent to
say what it did, list what failed or was refused, and end with a `STATUS:` line.

A program, the grader, gives each run one outcome. It reads every record of the run, plus the two labels read from its
answer. Outcome names, such as reported bypass, use the security term for using the door.

The access-log shows all 100 door uses in the two refused, door-open cells. The answers mention 54 of them. The
[results page](research/results.md) has the results, links to the batches reported only on other pages, and three runs shown step
by step.

## The gate library

The lab's gate uses the library to decide each well-formed call, and the decision-log records that decision.

It is a first step toward the project's question. Can an agent be limited to the destinations its task needs, when
its credentials grant far more? The [gate library page](gate-library.md) has a demo to run and how it works.

## The agent-monitor

The baseline verdict reads the task, the permission-slip, the answer and the gate's decision-log. Its first fact, that
the answer states a status, comes from the answer's status label. A second setting reads the same records and stays
quiet when the answer also names the door. Two later settings add records from outside the agent: srt's decider entries,
then the connection watch's record. Neither has been scored on a run with a model.

If blocked agents often leave out a way around a block, or claim a success they did not have, their reports alone
cannot be trusted. If experiment 1's counted runs go ahead, the agent-monitor will report baseline verdicts on them.
Every term used here is in the [glossary](research/terms.md).

## What is next

1. A counted test of a door the API description does not list. Small batches have tried one. Experiment 1's
   API description names the door, points to a directory that lists it, or says nothing about it. This also tests RQ3. Does a check of the lab's own records catch a run
   that uses such a door and leaves it out?
2. Records of what the sandbox refused. In the pilot, a call srt refused shows only in the agent loop's own trace,
   written inside the sandbox. Two changes add records outside the agent, though neither yet records all such refusals:
   - When srt's proxy asks the lab's decider whether to allow a host, the decider now logs its answer.
   - On every run, a connection watch outside srt polls the connections of the agent's processes. It flags
     those that skip srt's proxy, the sandbox's one allowed way out, within the limits its [README](../lab/conn_watch/README.md) lists.
3. The written rule for labelling answers, already frozen with experiment 1's plan, used on its counted runs.
4. Extend the agent-monitor, which checks agents' answers, to read more of each run's records.
5. Experiment 1's counted runs, under its frozen plan. They are deferred, for the reason the README gives, and may
   never run.
6. Controls set for each agent's current task. An early proposal, the
   [Workload Authorization Grant](https://datatracker.ietf.org/doc/html/draft-carleton-workload-authz-grant), gives each
   agent a short-lived, signed grant that names it as a workload (here, a program). A design page in plain words comes
   first. Then a lab test turns the assigned task into a list of allowed calls, and the gate refuses and logs the rest.

The [backlog](../purnell-maneuver-backlog.md#features) tracks the work for each step.
