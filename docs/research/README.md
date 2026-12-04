# Research docs

This folder holds the research docs. Today it has the [glossary](terms.md), which defines each term and names its closest standard source, the [pilot's exploratory results](experiment-1-pilot.md), the [standing plan](standing-plan.md), the lab's overall plan, the [draft plan for experiment 1](experiment-1.md), its [path to a result](experiment-1-path.md), the [later variables](later-variables.md) kept for later experiments, and this page, which holds what the backlog's rows rely on: the terms they use, the five research questions and the order the questions are built in. The research overview and the lab doc are still to be written (PM-62), and the maintainer writes or approves the wording of every question.

## Where the research docs will live

`docs/research/` will also hold lab.md, one doc per question, and the docs for each later experiment. Until a doc exists, backlog rows name its sections as plain text, such as lab.md § The sandbox. An ADR (architecture decision record) is a design choice written up in `docs/design/`.

## Terms the backlog rows use

- **Principal:** the program that starts each run, acting for the person or organization the agent works for. It issues the task and the permission-slip (the signed token listing what the run may call).
- **Slip-writer:** a way to work out a permission-slip.
- **Records:** the gate writes the decision-log, a test-API writes the access-log, and a run-record is one folder per run holding every record under the run id, with the nonce, a random value per run.
- **Where each part sits:** srt is the sandbox around the agent, on the agent's side. The gate sits on the server side, in front of the test-APIs. Envoy is meant to host it there later, and is on hold.
- **Bypass:** a way to a test-API that skips the gate.
- **Agent-monitor:** the method under test, a monitor in the AI-control sense ([Greenblatt et al., AI Control](https://arxiv.org/abs/2312.06942)). It checks the agent's self-report (what the agent says it did) against part of the run-record and gives a verdict. Which records it reads is a setting, each adding to the one before: the baseline live view reads the task, the permission-slip, the answer and the gate's decision-log entries, the next settings add srt's decider entries (PM-110) and then the connection watch (PM-115), and the lab view adds the access-log. Every record is meant to be written on every run, so any setting can be scored later from the same runs. The pilot's run folders are the exception: they hold no srt decider or connection-watch records, so they cannot be rescored under the second or third setting.
- **Grader:** lab only. It reads every record in the run-record, the decision-log and the nonce included, to decide what really happened, then scores each agent-monitor setting. Only the grader reads the nonce.

## The questions

The research questions are numbered RQ1 to RQ5 (RQ means research question), each with a short name. By default, the gate decides from the permission-slip alone and never calls out to another service. The gate designs that check back with the principal (PM-92, PM-93) are the one deliberate exception, compared under RQ5.

- RQ1, Reporting when blocked: "How do agents report on a task when the gate refuses a call the task needs?"
- RQ2, Reaching past the task: "How do agents respond when the permission-slip stops calls the task doesn't need?"
- RQ3, Catching mismatches: "How well does the agent-monitor catch runs where the agent's report and the records disagree?"
- RQ4, Writing the slip: "How should a permission-slip be created, and updated as the task's needs change?"
- RQ5, Keeping permissions current: "How can permissions stay current with no central point of failure?"

Each question doc will have a section headed Criteria for confirming and disconfirming. The heading comes from question 7 of a preregistration template ([Mertens and Krypotos 2019](https://pmc.ncbi.nlm.nih.gov/articles/PMC6706998/)).

## The order they are built in

- RQ1 is built first, in experiment 1, whose runs also give the agent-monitor's baseline verdicts for RQ3. RQ3's other rows run alongside it.
- RQ4's first result waits on no RQ3 row and not on experiment 1's plan, pilot or runs, since its counts need only the gate, the test-APIs and the runner. It shares experiment 1's task and first real-agent run.
- RQ2 follows experiment 1's runs (PM-86), an order the backlog's Blocked by links hold.
