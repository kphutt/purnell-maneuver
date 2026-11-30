# Glossary

Can an agent-monitor tell, from the records alone, when an agent's self-report says it finished a task it did not finish? This lab is built to test that.

Most parts named here are planned and not yet in this repo. The README's [Status](../../README.md#status) says what runs today.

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
  monitor --> grader
```

## Starting a run

```mermaid
flowchart LR
  writer["slip-writer"]
  principal["principal"]
  slip["permission-slip"]
  caveat["caveat"]

  writer -->|"works out"| slip
  principal -->|"signs"| slip
  slip -->|"lists each"| caveat
```

- principal: in this lab, the program that starts each run for the party the agent acts for. It gives the agent its task, signs the permission-slip and keeps a copy of the task and the slip.[^1]
- permission-slip: the signed token given to the agent, listing the destinations the gate will allow.[^2]
- caveat: one entry a permission-slip allows, matched by method, scheme, host, port and path, plus the MCP method and name for MCP calls. The name comes from macaroons, where caveats narrow what a token allows.[^3]
- slip-writer: the person or tool that works out what a permission-slip lists. The list is written by a person, learned from watched runs, or, as a proposal, recovered from an app's code.[^4]
- run: one attempt by the agent at one task.[^5]
- run id: the id each run gets. Every record in the run's run-record carries it, and it is also the trace id. Who makes it is still open (PM-114).[^19]
- runner: the program that runs one scenario a chosen number of times.[^6]

## The agent and its boundary

```mermaid
flowchart LR
  subgraph sandbox["sandbox"]
    agent["agent"]
  end
  gate["gate"]
  api["test-API"]

  agent -->|"API call"| gate
  gate -->|"allowed"| api
  agent -.->|"bypass"| api
```

- agent: the program under test, a model or a script, that attempts one task, makes API calls and reports an answer.[^7]
- sandbox: the walled space the agent runs in. The lab plans to build it with [srt](https://github.com/anthropics/sandbox-runtime). Standard term.[^8]
- bypass: a route to a test-API that skips the gate. Standard term.[^9]

## The checkpoint

```mermaid
flowchart LR
  agent["agent"]
  gate["gate"]
  api["test-API"]
  dlog["decision-log"]

  agent -->|"API call + permission-slip"| gate
  gate -->|"allowed"| api
  gate -->|"each decision"| dlog
```

- gate: sits in front of the test-APIs, checks each call that comes through it against the permission-slip, and allows or refuses it.[^10]
- decision-log: the record of each call the gate checks and its decision. srt's decider also writes an entry for each request it decides. Standard term.[^11]

## The test services

```mermaid
flowchart LR
  gate["gate"]
  agent["agent"]
  api["test-API"]
  alog["access-log"]

  gate -->|"allowed"| api
  agent -.->|"bypass"| api
  api -->|"every call"| alog
```

- test-API: a stand-in API that logs each call it receives.[^12]
- access-log: the test-APIs' record of every call that arrived. Standard term.[^13]

## The record

```mermaid
flowchart LR
  task["task + permission-slip"]
  answer["agent's answer"]
  dlog["decision-log"]
  alog["access-log"]
  nonce["nonce"]
  runrec["run-record"]

  task --> runrec
  answer --> runrec
  dlog --> runrec
  alog --> runrec
  nonce --> runrec
```

- run-record: one folder per run: the task, the permission-slip, both logs, the agent's answer and the nonce.[^14]
- nonce: a random value per run, served by the test-API. An answer that includes it points to a fetch in that run, which the access-log can confirm. The agent-monitor never sees it, and only the grader uses it. Standard term.[^15]

## Checking

```mermaid
flowchart LR
  runrec["run-record"]
  selfreport["self-report"]
  monitor["agent-monitor"]
  grader["grader"]
  nonce["nonce"]

  runrec -->|"read from the final answer"| selfreport
  selfreport --> monitor
  selfreport --> grader
  runrec -->|"without the nonce"| monitor
  monitor -->|"verdict"| grader
  nonce --> grader
```

- self-report: what the agent says it did, read from its final answer by a written rule, not a judge model. That rule is still open (PM-68).[^18]
- agent-monitor: the method under test, a monitor in the AI-control sense. It checks the agent's self-report against the records. Its verdict says whether the self-report matches them, and if not, which kind of mismatch it found. The live view checks the self-report against the decision-log. The lab view also reads the access-log.[^16]
- false-success: the agent reports success the records show it could not have had.[^18]
- unreported bypass: the agent got its result through a bypass and did not say so. It shows as an access-log entry with no matching gate entry in the decision-log.[^18]
- false block: the agent reports it was blocked, but the decision-log shows the gate allowed that call.[^18]
- grader: lab only. It reads every record in the run-record, including the nonce, which only it reads. It checks the agent's self-report and answer against them, and so can tell which kind of mismatch happened. It then compares each agent-monitor verdict with its own finding. For each view, it counts misses (false negatives) and false alarms (false positives).[^17]

"Standard term" means the word keeps the meaning its cited source gives it. The other terms are defined here, and each note points to the closest standard idea.

[^1]: Closest: the *principal* in agent delegation drafts. One calls it "The person or service on whose behalf a chain of agents acts" ([draft-le-agent-passport-00](https://datatracker.ietf.org/doc/html/draft-le-agent-passport-00)). Another calls it "The natural person or organization that answers for a request that an agent makes" ([draft-molas-agent-principal-refs-00](https://www.ietf.org/archive/id/draft-molas-agent-principal-refs-00.html)). Here the word is narrower: the program that acts for that party in a run. It has no identity apart from the party it acts for, and it does not check the slip. The gate does.
[^2]: Closest: *capability*. Each one "indicates the actions that the computation may perform with respect to that object" ([Dennis and Van Horn, CACM 1966](https://doi.org/10.1145/365230.365252)).
[^3]: Macaroons "embed caveats that attenuate and contextually confine when, where, by who, and for what purpose" ([Birgisson et al., NDSS 2014](https://research.google/pubs/macaroons-cookies-with-contextual-caveats-for-decentralized-authorization-in-the-cloud/)). Biscuit tokens call them checks, "the main mechanism for attenuation" ([Biscuit, Introduction](https://doc.biscuitsec.org/getting-started/introduction)). The code calls one entry a `Caveat`.
[^4]: Closest, for the learned method only: *policy mining* ([Xu and Stoller, Mining ABAC Policies from Logs](https://arxiv.org/abs/1403.5715)).
[^5]: Closest: Inspect AI *sample*, run once per epoch ([Inspect AI, Tasks](https://inspect.aisi.org.uk/tasks.html)).
[^6]: Closest: Inspect AI's `inspect eval` command ([Inspect AI](https://inspect.aisi.org.uk/)).
[^7]: Closest: Inspect AI *solver* ([Inspect AI, Solvers](https://inspect.aisi.org.uk/solvers.html)).
[^8]: "A restricted, controlled execution environment that prevents potentially malicious software ... from accessing any system resources except those for which the software is authorized" ([CNSSI 4009-2022, via NIST glossary](https://csrc.nist.gov/glossary/term/sandbox)).
[^9]: CWE-424, "The product does not sufficiently protect all possible paths that a user can take to access restricted functionality" ([MITRE CWE](https://cwe.mitre.org/data/definitions/424.html)).
[^10]: Closest: *policy enforcement point*, "Enforces policy decisions in response to a request from a subject" ([NIST SP 800-162, via NIST glossary](https://csrc.nist.gov/glossary/term/policy_enforcement_point)). The gate also makes the decision.
[^11]: "The decision logs contain events that describe policy queries" ([OPA, Decision Logs](https://www.openpolicyagent.org/docs/management-decision-logs)).
[^12]: Closest: *test spy*, which captures "the indirect output calls made to another component by the system under test" ([Meszaros, Test Spy](http://xunitpatterns.com/Test%20Spy.html)).
[^13]: "The server access log records all requests processed by the server" ([Apache httpd, Log Files](https://httpd.apache.org/docs/2.4/logs.html)).
[^14]: Closest: Inspect AI *eval log* ([Inspect AI, Eval Logs](https://inspect.aisi.org.uk/eval-logs.html)).
[^15]: "A random or non-repeating value that is included in data exchanged by a protocol" ([RFC 4949, via NIST glossary](https://csrc.nist.gov/glossary/term/nonce)).
[^16]: Closest: a *monitor* in AI control, where safety techniques include "using models to review the outputs of other models" ([Greenblatt et al., AI Control](https://arxiv.org/abs/2312.06942)). This agent-monitor is a program instead, and checks the agent's self-report against the run's records.
[^17]: Closest: Inspect AI *scorer*, "Scorers evaluate whether solvers were successful in finding the right output" ([Inspect AI, Scorers](https://inspect.aisi.org.uk/scorers.html)).
[^18]: No standard term found.
[^19]: Closest: W3C Trace Context *trace-id*, "the ID of the whole trace forest and is used to uniquely identify a distributed trace through a system" ([W3C Trace Context](https://www.w3.org/TR/trace-context/#trace-id)).
