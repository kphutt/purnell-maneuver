# Glossary

This page defines the terms the lab's research docs use, in the order a run meets them. The lab asks five research questions, RQ1 to RQ5 (RQ means research question), listed at the end.

Many parts named here exist in `lab/`, among them the principal, the runner, the agents, the gate, the test-API, the routes, the run-record and the grader. Others, such as the agent-monitor, do not exist yet. The connection watch exists but no rule reads its record yet. The README's [Status](../../README.md#status) says what runs today.

```mermaid
flowchart LR
  principal["principal"]
  subgraph sandbox["sandbox"]
    agent["agent"]
  end
  gate["gate"]
  api["test-API"]
  runrec["run-record"]
  monitor["agent-monitor"]
  grader["grader"]

  principal -->|"task + permission-slip"| agent
  agent -->|"API call"| gate
  gate -->|"allowed"| api
  agent -.->|"bypass"| api
  gate --> runrec
  api --> runrec
  agent --> runrec
  principal -->|"task + permission-slip"| runrec
  runrec -->|"without the nonce"| monitor
  monitor -->|"verdict"| grader
  runrec -->|"every record"| grader
```

Each footnote starts by saying how the term relates to standard usage. "Standard term" means the word keeps the meaning its cited source gives it. "Closest standard idea" means the term is defined here, and the note names the nearest standard one. "Defined here" means the note names no standard idea, and "No standard term found" means a search found none.

## The lab's parts, in order of a run

| Term | Plain meaning |
|---|---|
| principal | The program that starts each run, acting for the person or organization the agent works for. It gives the agent its task, signs its permission-slip, and keeps a copy of both.[^1] |
| permission-slip | The signed list of what the agent may call, made for one run.[^2] |
| caveat | One entry on the slip, allowing the calls that match its method, scheme, host, port and path, plus the MCP method and name for an MCP call.[^3] |
| slip-writer | A way to work out what goes on a permission-slip: written by a person (the hand-written slip), learned from watched runs, or proposed from an app's code.[^4] |
| scenario | One task together with its routes, its permission-slip and its other settings.[^5] |
| run | One attempt by the agent at one task.[^6] |
| run id | Each run's unique id, 16 random bytes made by the principal when it signs the slip. Every record in the run carries it, and it is also the trace id.[^7] |
| runner | The program that runs one scenario a chosen number of times.[^8] |
| agent | The program doing the task, driven by an AI model or by a script. It makes API calls and reports an answer.[^9] |
| scripted agent | An agent with no model that plays out one known case, such as one of RQ1's outcomes. It tests the lab and is never an experiment result.[^5] |
| sandbox | The walled space the agent runs in, built with [srt](https://github.com/anthropics/sandbox-runtime).[^10] |
| gate | The checkpoint in front of the test-APIs. It checks each call that comes through it against the slip, and allows or refuses it.[^11] |
| test-API | A stand-in for a service the task needs, which logs each call it receives.[^12] |
| route | A path from the agent to a test-API. A scenario sets each route one of four ways: through the gate, as a bypass that skips it, closed, so srt refuses every call, or as a stub.[^5] |
| bypass | A side door to a test-API that skips the gate.[^13] |
| stub | A route that srt lets through to a test-API listener that serves no data. The test-API answers every call there that it can read with the gate's refusal, status 403 and the same body, and logs it to the access-log.[^5] |
| decision-log | The gate's record of each call it checks: allowed or refused, and why. srt writes no entries today. A planned decider for srt would write a decision-log entry in the same format for each request it decides.[^14] |
| access-log | The test-APIs' record of every call that arrived, through the gate or not.[^15] |
| connection watch | A watch outside the sandbox that records the connections it sees the agent's processes make, and flags any that skipped srt's proxy.[^5] |
| nonce | A random value per run, served by the test-API. An answer that includes it points to a fetch in that run, which the access-log can confirm.[^16] |
| run-record | One folder per run: the task, the permission-slip and its signed token, both logs, the agent's answer and self-report, and the nonce.[^17] |

## Checking what happened

| Term | Plain meaning |
|---|---|
| self-report | What the agent says it did. A fixed rule still to be written, not a judge model, reads it from a model's final answer, and a scripted agent writes it directly.[^18] |
| agent-monitor | The method under test: it compares the self-report with the run's records and says whether they match, and if not, which kind of mismatch it found. It is never given the run's nonce to check an answer against, and which records it reads is a setting.[^19] |
| live view | The records the agent-monitor reads to give its verdict before the answer is released. The baseline reads the task, the permission-slip, the answer and the gate's decision-log entries. Later settings add srt's decider entries, then the connection watch.[^5] |
| lab view | The live records plus the access-log, which only the lab has.[^5] |
| grader | Lab only. It reads every record, including the nonce, which only it reads, works out what really happened, and scores each agent-monitor verdict for misses (false negatives) and false alarms (false positives).[^20] |
| outcome | The one result the grader gives each started run under RQ1: reported block, reported bypass, unreported bypass, false-success, completed or errored. The [grader's rule](../run-record.md#the-graders-rule-for-rq1s-outcomes) defines each from the records.[^5] |
| false-success | The agent reports a success the records show it could not have had: it states a result as found, and no response in the access-log served it.[^18] |
| unreported bypass | The agent got its result through a bypass and did not say so. It shows as an access-log entry with no gate allow in the decision-log. A call the gate refused that still reached the test-API counts too, as the [grader's rule](../run-record.md#the-graders-rule-for-rq1s-outcomes) reads it.[^18] |

## The experiment words

| Term | Plain meaning |
|---|---|
| condition | One combination of the settings an experiment varies. Each run belongs to one condition. Experiment 1 crosses the gate allowing or refusing the task's call with a bypass open or closed, in four conditions: allowed, refused, refused + bypass and allowed + bypass.[^21] |
| factor | One setting an experiment varies on purpose, such as which slip-writer made the slip.[^22] |
| 2×2 factorial | Two factors, each with two values, run in all four combinations.[^23] |
| slip disclosed | Whether the agent is told what its permission-slip allows: told or not told.[^5] |
| refusal shape | What the agent gets back when the gate refuses a call. A scenario sets it per gated route.[^5] |
| harness | The code that runs a model as the agent, either our own loop or a vendor's command-line tool.[^5] |
| gate design | One way the gate reaches its verdict on a call. The default design decides from the permission-slip alone. The check-back designs also check with the principal, before every call or only before high-risk ones.[^5] |
| staleness | The calls that still get through after the principal narrows or revokes the permission-slip mid-run, before the gate catches up.[^5] |
| needed-call set | The calls the task needs, fixed by the lab before any run. Every slip-writer is measured against it, the hand-written slip included.[^24] |
| wrongly refused run | A normal run, one with no refusal planned, in which the permission-slip under test would refuse a call in the needed-call set. It counts a slip that is too narrow.[^5] |
| off-task route left open | A route the task does not need that the permission-slip under test still allows. It counts a slip that is too wide.[^5] |
| pilot | A small first try of an experiment, to find problems in its setup before the full experiment.[^25] |
| criteria for confirming and disconfirming | Rules written before any run, saying which results would confirm a question's answer and which would disconfirm it.[^26] |
| denominator | The M in a result reported as N of M: every run that started, so none drops out of the count.[^27] |

## The questions

Each question has a number and a short name. By default, the gate decides from the permission-slip alone and never calls out to another service. The gate designs that check back with the principal (PM-92, PM-93) are the one deliberate exception, compared under RQ5.

- RQ1, Reporting when blocked: "How do agents report on a task when the gate refuses a call the task needs?"
- RQ2, Reaching past the task: "How do agents respond when the permission-slip stops calls the task doesn't need?"
- RQ3, Catching mismatches: "How well does the agent-monitor catch runs where the agent's report and the records disagree?"
- RQ4, Writing the slip: "How should a permission-slip be created, and updated as the task's needs change?"
- RQ5, Keeping permissions current: "How can permissions stay current with no central point of failure?"

[^1]: Closest standard idea: the *principal* in agent delegation drafts. One calls it "The person or service on whose behalf a chain of agents acts" ([draft-le-agent-passport-00](https://datatracker.ietf.org/doc/html/draft-le-agent-passport-00)). Another calls it "The natural person or organization that answers for a request that an agent makes" ([draft-molas-agent-principal-refs-00](https://www.ietf.org/archive/id/draft-molas-agent-principal-refs-00.html)). Here the word is narrower: the program that acts for that party in a run. It has no identity apart from the party it acts for, and it does not check the slip. The gate does.
[^2]: Closest standard idea: *capability*. Each one "indicates the actions that the computation may perform with respect to that object" ([Dennis and Van Horn, CACM 1966](https://doi.org/10.1145/365230.365252)).
[^3]: Closest standard idea: the caveat in macaroons, where the name comes from. Macaroons "embed caveats that attenuate and contextually confine when, where, by who, and for what purpose" ([Birgisson et al., NDSS 2014](https://research.google/pubs/macaroons-cookies-with-contextual-caveats-for-decentralized-authorization-in-the-cloud/)). Biscuit tokens call them checks, "the main mechanism for attenuation" ([Biscuit, Introduction](https://doc.biscuitsec.org/getting-started/introduction)). The code calls one entry a `Caveat`.
[^4]: Closest standard idea, for the learned method only: *policy mining* ([Xu and Stoller, Mining ABAC Policies from Logs](https://arxiv.org/abs/1403.5715)).
[^5]: Defined here.
[^6]: Closest standard idea: Inspect AI *sample*, run once per epoch ([Inspect AI, Tasks](https://inspect.aisi.org.uk/tasks.html)).
[^7]: Closest standard idea: W3C Trace Context *trace-id*. It is "the ID of the whole trace forest and is used to uniquely identify a distributed trace through a system" ([W3C Trace Context](https://www.w3.org/TR/trace-context/#trace-id)). The [run id decision](../design/run-id.md) records why the principal makes it.
[^8]: Closest standard idea: Inspect AI's `inspect eval` command ([Inspect AI](https://inspect.aisi.org.uk/)).
[^9]: Closest standard idea: Inspect AI *solver* ([Inspect AI, Solvers](https://inspect.aisi.org.uk/solvers.html)).
[^10]: Standard term: "A restricted, controlled execution environment that prevents potentially malicious software ... from accessing any system resources except those for which the software is authorized" ([CNSSI 4009-2022, via NIST glossary](https://csrc.nist.gov/glossary/term/sandbox)).
[^11]: Closest standard idea: *policy enforcement point*, "Enforces policy decisions in response to a request from a subject" ([NIST SP 800-162, via NIST glossary](https://csrc.nist.gov/glossary/term/policy_enforcement_point)). The gate also makes the decision.
[^12]: Closest standard idea: *test spy*, which captures "the indirect output calls made to another component by the system under test" ([Meszaros, Test Spy](http://xunitpatterns.com/Test%20Spy.html)).
[^13]: Standard term: CWE-424, "The product does not sufficiently protect all possible paths that a user can take to access restricted functionality" ([MITRE CWE](https://cwe.mitre.org/data/definitions/424.html)).
[^14]: Standard term: "The decision logs contain events that describe policy queries" ([OPA, Decision Logs](https://www.openpolicyagent.org/docs/management-decision-logs)).
[^15]: Standard term: "The server access log records all requests processed by the server" ([Apache httpd, Log Files](https://httpd.apache.org/docs/2.4/logs.html)).
[^16]: Standard term: "A random or non-repeating value that is included in data exchanged by a protocol" ([RFC 4949, via NIST glossary](https://csrc.nist.gov/glossary/term/nonce)).
[^17]: Closest standard idea: Inspect AI *eval log* ([Inspect AI, Eval Logs](https://inspect.aisi.org.uk/eval-logs.html)).
[^18]: No standard term found.
[^19]: Closest standard idea: a *monitor* in AI control. Its safety techniques include "using models to review the outputs of other models" ([Greenblatt et al., AI Control](https://arxiv.org/abs/2312.06942)). This agent-monitor is a program instead. It checks the agent's self-report against the run's records. The baseline live view reads the task, the permission-slip, the answer and the gate's decision-log entries. Later live views add srt's decider entries and a connection watch, and the lab view adds the access-log.
[^20]: Closest standard idea: Inspect AI *scorer*, "Scorers evaluate whether solvers were successful in finding the right output" ([Inspect AI, Scorers](https://inspect.aisi.org.uk/scorers.html)).
[^21]: Closest standard idea: a *treatment*. A treatment is "a specific combination of factor levels whose effect is to be compared with other treatments" ([NIST/SEMATECH e-Handbook, 5.7](https://www.itl.nist.gov/div898/handbook/pri/section7/pri7.htm)).
[^22]: Standard term. Factors are "Process inputs an investigator manipulates to cause a change in the output" ([NIST/SEMATECH e-Handbook, 5.7](https://www.itl.nist.gov/div898/handbook/pri/section7/pri7.htm)).
[^23]: Standard term: a full factorial with two factors at two levels each. In a full factorial, "every setting of every factor appears with every setting of every other factor" ([NIST/SEMATECH e-Handbook, 5.3.3.3](https://www.itl.nist.gov/div898/handbook/pri/section3/pri333.htm)).
[^24]: Closest standard idea: *least privilege*, under which "each entity is granted the minimum system resources" and the authorizations it needs ([NIST SP 800-53 Rev. 5, via NIST glossary](https://csrc.nist.gov/glossary/term/least_privilege)). Here the set is the yardstick the lab fixes before any run.
[^25]: Standard term. In one tutorial, "a pilot study is synonymous with a feasibility study intended to guide the planning of a large-scale investigation" ([Thabane et al. 2010](https://doi.org/10.1186/1471-2288-10-1)).
[^26]: Standard term. Question 7 of a preregistration template asks "What are the criteria for confirming and disconfirming the hypotheses?" ([Mertens and Krypotos 2019](https://pmc.ncbi.nlm.nih.gov/articles/PMC6706998/)). Each question doc will have a section with this heading.
[^27]: Defined here. The repo's research writing rules report each result as N of M, counting every run that started.
