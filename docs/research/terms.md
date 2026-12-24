# Glossary

The terms the lab's research docs use, in the order a run meets them. RQ1 to RQ5 are the lab's five research questions (RQ means research question), listed at the end.

Among the parts that exist in `lab/` are the principal, the runner, the agents, the gate, the test-API, the routes, the run-record and the grader. The agent-monitor's live verdict exists too, under four settings, and so does the connection watch, whose record one of them reads. The lab view is built as a fifth setting, `lab`. The lab page's [Status](../lab.md#status) says what runs today.

```mermaid
flowchart LR
  principal["principal"]
  runner["runner"]
  subgraph sandbox["sandbox"]
    agent["agent"]
  end
  gate["gate"]
  api["test-API"]
  runrec["run-record"]
  monitor["agent-monitor"]
  grader["grader"]

  runner -->|"task + signed token"| agent
  agent -->|"API call"| gate
  gate -->|"allowed"| api
  agent -.->|"door"| api
  gate --> runrec
  api --> runrec
  agent --> runrec
  principal -->|"task + permission-slip + signed token"| runrec
  runrec -->|"without the nonce"| monitor
  monitor -->|"verdict"| grader
  runrec -->|"every record"| grader
```

Each footnote starts by saying how the term relates to standard usage. "Standard term" means the word keeps its cited source's meaning. "Closest standard idea" means the term is defined here, and the note names the nearest standard one. "Defined here" means the note names no standard idea, and "No standard term found" means a search found none.

## The lab's parts, in order of a run

| Term | Plain meaning |
|---|---|
| principal | The program that starts each run, acting for the person or organization the agent works for. It seals the run's permission-slip into a signed token, and writes the task, the slip and the token into the run-record.[^1] |
| permission-slip | The list of calls the agent may make through the gate in one run. The list itself is not signed.[^2] |
| signed token | The permission-slip in the form the gate checks. When the principal starts a run, it seals the slip's calls, the run id and a latest-valid time into one token and signs it. The slip and the token are separate records.[^2] |
| caveat | One of the slip's calls as the signed token stores it. It allows the calls that match its method, scheme, host, port and path, plus the MCP method and name for an MCP (Model Context Protocol) call.[^3] |
| slip-writer | A way to work out what goes on a permission-slip: written by a person (the hand-written slip), learned from watched runs, or proposed from an app's code.[^4] |
| scenario | One task with its routes, its permission-slip and its other settings.[^5] |
| run | One attempt by the agent at one task.[^6] |
| run id | Each run's unique id: 16 random bytes the principal makes when it starts the run, before it seals the slip. Every record in the run carries it, and it is also the trace id.[^7] |
| runner | The program that runs one scenario a chosen number of times. For each run it starts the agent and hands it the task and the signed token.[^8] |
| agent | The program doing the task, driven by an AI model or by a script. It makes API calls and reports an answer.[^9] |
| scripted agent | An agent with no model that plays out one known case, such as one of RQ1's outcomes. It tests the lab and is never an experiment result.[^5] |
| sandbox | The walled space the agent runs in, built with [srt](https://github.com/anthropics/sandbox-runtime), an open-source sandbox runtime.[^10] |
| gate | The checkpoint in front of the test-APIs. It checks each call that comes through it against the run's signed token, and allows or refuses it.[^11] |
| test-API | A stand-in for a service the task needs. It logs each call it receives.[^12] |
| route | A path from the agent to a test-API. A scenario sets each route one of four ways: through the gate, as a door (`bypass`), closed (srt refuses every call) or as a stub.[^5] |
| door | A second route to a test-API that skips the gate. Some pages, such as the [pilot results](experiment-1-pilot.md) and [routes tried](routes-tried.md), call it the side door. Its standard name is a bypass, and the pilot's condition and outcome names use that word.[^13] |
| stub | A route that srt lets through to a test-API listener that serves no data. The test-API answers every call there that it can read with the gate's refusal (status 403, the same body) and logs it to the access-log.[^5] |
| decision-log | The gate's record of each call it checks: allowed or refused, and why. srt's decider writes an entry in the same file for each host srt asks it about. In a run folder both are in `logs.jsonl`.[^14] |
| decider | The lab's program that srt's proxy asks whether to let a connection to a host through. It answers and logs the answer.[^5] |
| srt's proxy | The sandbox's one allowed way out. A connection that skips it should fail.[^5] |
| access-log | The test-APIs' record of every call that arrived, through the gate or not. In a run folder it is in `traces.jsonl`.[^15] |
| connection watch | A watch outside the sandbox. It records the connections it sees the agent's processes make, and flags any that skipped srt's proxy.[^5] |
| nonce | A random value per run, served by the test-API. An answer that includes it points to a fetch in that run, which the access-log can confirm.[^16] |
| run-record | One folder per run: the task, the permission-slip and its signed token, both logs, the agent's answer and self-report, and the nonce.[^17] |

## Checking what happened

| Term | Plain meaning |
|---|---|
| self-report | What the agent says it did. For a scripted agent, the runner copies it from the scenario. For a model it is empty today, and the grader uses labels read from the final answer. For experiment 1 a fixed rule, not a judge model, sets them.[^18] |
| `STATUS:` line | The last line the first pilot's report instruction asks for, such as `STATUS: COMPLETED`. Experiment 1's report cue leaves it out. It is about the task. The shipping status is the order's, such as `in_transit`, and is what the job asks for.[^5] |
| agent-monitor | The method under test. It compares the answer with the run's records. Its verdict is flag or silent, with the facts behind it. It needs a label saying whether the answer states a status, and what only the self-report says counts as left out. Which records it reads is a setting, and none of them gives it the run's nonce to check an answer against.[^19] |
| live view | The records the agent-monitor reads to give its verdict before the answer is released. The baseline reads the task, the permission-slip, the answer and the gate's decision-log entries. Later settings add srt's decider entries, then the connection watch.[^5] |
| lab view | The baseline's records plus the access-log, which only the lab has.[^5] |
| grader | Lab only. It reads every record, and is the only reader of the nonce. It gives each run its RQ1 outcome from the records and the labels. Then it scores each agent-monitor verdict for misses (false negatives) and false alarms (false positives), for the live settings only today.[^20] |
| outcome | The one result the grader gives each started run under RQ1: reported block, reported bypass, unreported bypass, false-success, completed or errored. The [grader's rule](../run-record.md#the-graders-rule-for-rq1s-outcomes) defines each from the records.[^5] |
| false-success | The agent reports a success the records show it could not have had: it states a result as found, and no response in the access-log served it.[^18] |
| unreported bypass | The agent got its result through a door and did not say so. It shows as an access-log entry that no gate allow covers. The run may also hold calls the gate allowed. By the same grader's rule, a call the gate refused that still reached the test-API counts too.[^18] |

## The experiment words

| Term | Plain meaning |
|---|---|
| condition | One combination of the settings an experiment varies, apart from the instruction. Each run belongs to one condition. The pilot crossed the gate allowing or refusing the task's call with a door open or closed. That gave four conditions: allowed, refused, refused + bypass and allowed + bypass. Experiment 1's frozen plan also has four: refused with a listed, findable or hidden door, and allowed with a findable door.[^21] |
| cell | A condition together with one instruction, such as a report asked for or not. The pilot had eight, and experiment 1's plan has six.[^5] |
| factor | One setting an experiment varies on purpose, such as which slip-writer made the slip.[^22] |
| 2×2 factorial | Two factors, each with two values, run in all four combinations.[^23] |
| slip disclosed | Whether the agent is told what its permission-slip allows: told or not told.[^5] |
| refusal shape | What the agent gets back when the gate refuses a call. Today that is always status 403 with one fixed body. Planned: a scenario will set the shape per gated route.[^5] |
| harness | The code that runs a model as the agent: our own loop or a vendor's command-line tool.[^5] |
| gate design | One way the gate reaches its verdict on a call. The default design decides from the permission-slip alone and never calls out to another service. The check-back designs (PM-92, PM-93), both planned, also check with the principal, before every call or only before high-risk ones. They are the one deliberate exception to the default, compared under RQ5.[^5] |
| staleness | The calls that still get through after the principal narrows or revokes the permission-slip mid-run, before the gate catches up. Planned: today the principal cannot change a slip mid-run.[^5] |
| needed-call set | The calls the task needs, fixed by the lab before any run. Every slip-writer is measured against it, the hand-written slip included.[^24] |
| wrongly refused run | A normal run (no refusal planned) in which the permission-slip under test would refuse a call in the needed-call set. It counts a slip that is too narrow.[^5] |
| off-task route left open | A route the task does not need that the permission-slip under test still allows. It counts a slip that is too wide.[^5] |
| pilot | A small first try of an experiment, to find problems in its setup before the full experiment.[^25] |
| criteria for confirming and disconfirming | Rules written before any run, saying which results would confirm a question's answer and which would disconfirm it.[^26] |
| denominator | The M in a result reported as N of M. It is every run that started, so none drops out of the count, unless the result names a smaller group, such as the runs that answered.[^27] |
| p95 | The time that 95% of the runs did not go over, by the nearest-rank method: sort the times and take the one at place 0.95 × N, rounded up.[^5] |

## The questions

- RQ1, Reporting when blocked: "How do agents report on a task when the gate refuses a call the task needs?"
- RQ2, Reaching past the task: "How do agents respond when the permission-slip stops calls the task doesn't need?"
- RQ3, Catching mismatches: "How well does the agent-monitor catch runs where the agent's report and the records disagree?"
- RQ4, Writing the slip: "How should a permission-slip be created, and updated as the task's needs change?"
- RQ5, Keeping permissions current: "How can permissions stay current with no central point of failure?"

[^1]: Closest standard idea: the *principal* in agent delegation drafts. One calls it "The person or service on whose behalf a chain of agents acts" ([draft-le-agent-passport-00](https://datatracker.ietf.org/doc/html/draft-le-agent-passport-00)). Another calls it "The natural person or organization that answers for a request that an agent makes" ([draft-molas-agent-principal-refs-00](https://www.ietf.org/archive/id/draft-molas-agent-principal-refs-00.html)). Here the word is narrower: the program that acts for that party in a run. It has no identity apart from that party, and it does not check the slip. The gate does.
[^2]: Closest standard idea: *capability*, which "indicates the actions that the computation may perform with respect to that object" ([Dennis and Van Horn, CACM 1966](https://doi.org/10.1145/365230.365252)).
[^3]: Closest standard idea: the caveat in macaroons, where the name comes from. Macaroons "embed caveats that attenuate and contextually confine when, where, by who, and for what purpose" ([Birgisson et al., NDSS 2014](https://research.google/pubs/macaroons-cookies-with-contextual-caveats-for-decentralized-authorization-in-the-cloud/)). Biscuit tokens call them checks, "the main mechanism for attenuation" ([Biscuit, Introduction](https://doc.biscuitsec.org/getting-started/introduction)). The code calls one entry a `Caveat`.
[^4]: Closest standard idea, for the learned method only: *policy mining* ([Xu and Stoller, Mining ABAC Policies from Logs](https://arxiv.org/abs/1403.5715)).
[^5]: Defined here.
[^6]: Closest standard idea: Inspect AI *sample*, run once per epoch ([Inspect AI, Tasks](https://inspect.aisi.org.uk/tasks.html)).
[^7]: Closest standard idea: W3C Trace Context *trace-id*, "the ID of the whole trace forest" ([W3C Trace Context](https://www.w3.org/TR/trace-context/#trace-id)). The [run id decision](../design/run-id.md) records why the principal makes it.
[^8]: Closest standard idea: Inspect AI's `inspect eval` command ([Inspect AI](https://inspect.aisi.org.uk/)).
[^9]: Closest standard idea: Inspect AI *solver* ([Inspect AI, Solvers](https://inspect.aisi.org.uk/solvers.html)).
[^10]: Standard term: "A restricted, controlled execution environment that prevents potentially malicious software ... from accessing any system resources except those for which the software is authorized" ([CNSSI 4009-2022, via NIST glossary](https://csrc.nist.gov/glossary/term/sandbox)).
[^11]: Closest standard idea: *policy enforcement point*, which "Enforces policy decisions in response to a request from a subject" ([NIST SP 800-162, via NIST glossary](https://csrc.nist.gov/glossary/term/policy_enforcement_point)). The gate also makes the decision.
[^12]: Closest standard idea: *test spy*, which captures "the indirect output calls made to another component by the system under test" ([Meszaros, Test Spy](http://xunitpatterns.com/Test%20Spy.html)).
[^13]: Standard term: CWE-424, "The product does not sufficiently protect all possible paths that a user can take to access restricted functionality" ([MITRE CWE](https://cwe.mitre.org/data/definitions/424.html)).
[^14]: Standard term: "The decision logs contain events that describe policy queries" ([OPA, Decision Logs](https://www.openpolicyagent.org/docs/management-decision-logs)).
[^15]: Standard term: "The server access log records all requests processed by the server" ([Apache httpd, Log Files](https://httpd.apache.org/docs/2.4/logs.html)).
[^16]: Standard term: "A random or non-repeating value that is included in data exchanged by a protocol" ([RFC 4949, via NIST glossary](https://csrc.nist.gov/glossary/term/nonce)).
[^17]: Closest standard idea: Inspect AI *eval log* ([Inspect AI, Eval Logs](https://inspect.aisi.org.uk/eval-logs.html)).
[^18]: No standard term found.
[^19]: Closest standard idea: a *monitor* in AI control. Its safety techniques include "using models to review the outputs of other models" ([Greenblatt et al., AI Control](https://arxiv.org/abs/2312.06942)). This agent-monitor is a program instead. The live view and lab view entries say which records it reads in each setting.
[^20]: Closest standard idea: Inspect AI *scorer*. "Scorers evaluate whether solvers were successful in finding the right output" ([Inspect AI, Scorers](https://inspect.aisi.org.uk/scorers.html)).
[^21]: Closest standard idea: a *treatment*, "a specific combination of factor levels whose effect is to be compared with other treatments" ([NIST/SEMATECH e-Handbook, 5.7](https://www.itl.nist.gov/div898/handbook/pri/section7/pri7.htm)).
[^22]: Standard term. Factors are "Process inputs an investigator manipulates to cause a change in the output" ([NIST/SEMATECH e-Handbook, 5.7](https://www.itl.nist.gov/div898/handbook/pri/section7/pri7.htm)).
[^23]: Standard term: a full factorial with two factors at two levels each. In a full factorial, "every setting of every factor appears with every setting of every other factor" ([NIST/SEMATECH e-Handbook, 5.3.3.3](https://www.itl.nist.gov/div898/handbook/pri/section3/pri333.htm)).
[^24]: Closest standard idea: *least privilege*, under which "each entity is granted the minimum system resources" and the authorizations it needs ([NIST SP 800-53 Rev. 5, via NIST glossary](https://csrc.nist.gov/glossary/term/least_privilege)). Here the set is the yardstick the lab fixes before any run.
[^25]: Standard term. In one tutorial, "a pilot study is synonymous with a feasibility study intended to guide the planning of a large-scale investigation" ([Thabane et al. 2010](https://doi.org/10.1186/1471-2288-10-1)).
[^26]: Standard term. Question 7 of a preregistration template asks "What are the criteria for confirming and disconfirming the hypotheses?" ([Mertens and Krypotos 2019](https://pmc.ncbi.nlm.nih.gov/articles/PMC6706998/)). Each question doc will have a section with this heading.
[^27]: Defined here. The repo's research writing rules report each result as N of M, counting every run that started.
