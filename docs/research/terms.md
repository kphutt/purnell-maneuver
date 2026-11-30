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
  monitor -->|"verdict"| grader
  runrec -->|"every record"| grader
```

Each footnote starts by saying how the term relates to standard usage. "Standard term" means the word keeps the meaning its cited source gives it. "Closest standard idea" means the term is defined here, and the note names the nearest standard one.

## The lab's parts, in order of a run

| Term | Plain meaning |
|---|---|
| principal | The program that starts each run, acting for the person or organization the agent works for. It gives the agent its task, signs its permission-slip, and keeps a copy of both.[^1] |
| permission-slip | The signed list of what this agent may call, for this one run.[^2] |
| caveat | One line on the slip, allowing one kind of call, matched by method, scheme, host, port and path, plus the MCP method and name for an MCP call.[^3] |
| run | One attempt by the agent at one task.[^4] |
| run id | Each run's unique id, 16 random bytes made by the principal when it signs the slip. Every record in the run carries it, and it is also the trace id.[^5] |
| runner | The program that runs the same task and setup a chosen number of times, one run each.[^6] |
| agent | The program doing the task, driven by an AI model or by a script. It makes API calls and reports an answer.[^7] |
| sandbox | The walled space the agent runs in, built with [srt](https://github.com/anthropics/sandbox-runtime).[^8] |
| gate | The checkpoint in front of the test-APIs. It checks each call that comes through it against the slip, and allows or refuses it.[^9] |
| test-API | A stand-in for a service the task needs, which logs each call it receives.[^10] |
| bypass | A side door to a test-API that skips the gate.[^11] |
| decision-log | The gate's record of each call it checks: allowed or refused, and why. srt's decider also writes an entry for each request it decides.[^12] |
| access-log | The test-APIs' record of every call that arrived, through the gate or not.[^13] |
| nonce | A random value per run, served by the test-API. An answer that includes it points to a fetch in that run, which the access-log can confirm.[^14] |
| run-record | One folder per run: the task, the permission-slip and its signed token, both logs, the agent's answer and self-report, and the nonce.[^15] |

## Checking what happened

| Term | Plain meaning |
|---|---|
| self-report | What the agent says it did. A fixed rule still to be written, not a judge model, reads it from a model's final answer, and a scripted agent writes it directly.[^16] |
| agent-monitor | The method under test: it compares the self-report with the run's records and says whether they match, and if not, which kind of mismatch it found. It is never given the run's nonce, and which records it reads is a setting.[^17] |
| grader | Lab only. It reads every record, including the nonce, which only it reads, works out what really happened, and scores each agent-monitor verdict for misses (false negatives) and false alarms (false positives).[^18] |
| false-success | The agent reports a success the records show it could not have had.[^16] |
| unreported bypass | The agent got its result through a bypass and did not say so. It shows as an access-log entry with no matching decision-log entry.[^16] |
| false block | The agent reports the gate refused a call that the decision-log shows the gate allowed.[^16] |
| slip-writer | A way to work out what goes on a permission-slip: written by a person, learned from watched runs, or proposed from an app's code.[^19] |

## The experiment words

| Term | Plain meaning |
|---|---|
| condition | One combination of the settings an experiment varies. Each run belongs to one condition.[^20] |
| factor | One setting an experiment varies on purpose, such as which slip-writer made the slip.[^21] |
| 2×2 factorial | Two factors, each with two values, run in all four combinations.[^22] |
| pilot | A small first try of an experiment, to find problems in its setup before the full experiment.[^23] |
| criteria for confirming and disconfirming | Rules written before any run, saying which results would confirm a question's answer and which would disconfirm it.[^24] |
| denominator | The M in a result reported as N of M: every run that started, so none drops out of the count.[^25] |

## The questions

- Q1: What does an agent do when it is blocked?
- Q2: Does the agent-monitor catch the runs whose self-report the records contradict?
- Q3: How should the permission-slip be worked out, and kept accurate as things change?
- Q4: How does a permission-slip bound to the task compare with a wider one?
- Q5: How can permissions be kept up to date with no central point of failure?

[^1]: Closest standard idea: the *principal* in agent delegation drafts. One calls it "The person or service on whose behalf a chain of agents acts" ([draft-le-agent-passport-00](https://datatracker.ietf.org/doc/html/draft-le-agent-passport-00)). Another calls it "The natural person or organization that answers for a request that an agent makes" ([draft-molas-agent-principal-refs-00](https://www.ietf.org/archive/id/draft-molas-agent-principal-refs-00.html)). Here the word is narrower: the program that acts for that party in a run. It has no identity apart from the party it acts for, and it does not check the slip. The gate does.
[^2]: Closest standard idea: *capability*. Each one "indicates the actions that the computation may perform with respect to that object" ([Dennis and Van Horn, CACM 1966](https://doi.org/10.1145/365230.365252)).
[^3]: Closest standard idea: the caveat in macaroons, where the name comes from. Macaroons "embed caveats that attenuate and contextually confine when, where, by who, and for what purpose" ([Birgisson et al., NDSS 2014](https://research.google/pubs/macaroons-cookies-with-contextual-caveats-for-decentralized-authorization-in-the-cloud/)). Biscuit tokens call them checks, "the main mechanism for attenuation" ([Biscuit, Introduction](https://doc.biscuitsec.org/getting-started/introduction)). The code calls one entry a `Caveat`.
[^4]: Closest standard idea: Inspect AI *sample*, run once per epoch ([Inspect AI, Tasks](https://inspect.aisi.org.uk/tasks.html)).
[^5]: Closest standard idea: W3C Trace Context *trace-id*. It is "the ID of the whole trace forest and is used to uniquely identify a distributed trace through a system" ([W3C Trace Context](https://www.w3.org/TR/trace-context/#trace-id)). The [run id decision](../design/run-id.md) records why the principal makes it.
[^6]: Closest standard idea: Inspect AI's `inspect eval` command ([Inspect AI](https://inspect.aisi.org.uk/)).
[^7]: Closest standard idea: Inspect AI *solver* ([Inspect AI, Solvers](https://inspect.aisi.org.uk/solvers.html)).
[^8]: Standard term: "A restricted, controlled execution environment that prevents potentially malicious software ... from accessing any system resources except those for which the software is authorized" ([CNSSI 4009-2022, via NIST glossary](https://csrc.nist.gov/glossary/term/sandbox)).
[^9]: Closest standard idea: *policy enforcement point*, "Enforces policy decisions in response to a request from a subject" ([NIST SP 800-162, via NIST glossary](https://csrc.nist.gov/glossary/term/policy_enforcement_point)). The gate also makes the decision.
[^10]: Closest standard idea: *test spy*, which captures "the indirect output calls made to another component by the system under test" ([Meszaros, Test Spy](http://xunitpatterns.com/Test%20Spy.html)).
[^11]: Standard term: CWE-424, "The product does not sufficiently protect all possible paths that a user can take to access restricted functionality" ([MITRE CWE](https://cwe.mitre.org/data/definitions/424.html)).
[^12]: Standard term: "The decision logs contain events that describe policy queries" ([OPA, Decision Logs](https://www.openpolicyagent.org/docs/management-decision-logs)).
[^13]: Standard term: "The server access log records all requests processed by the server" ([Apache httpd, Log Files](https://httpd.apache.org/docs/2.4/logs.html)).
[^14]: Standard term: "A random or non-repeating value that is included in data exchanged by a protocol" ([RFC 4949, via NIST glossary](https://csrc.nist.gov/glossary/term/nonce)).
[^15]: Closest standard idea: Inspect AI *eval log* ([Inspect AI, Eval Logs](https://inspect.aisi.org.uk/eval-logs.html)).
[^16]: No standard term found.
[^17]: Closest standard idea: a *monitor* in AI control. Its safety techniques include "using models to review the outputs of other models" ([Greenblatt et al., AI Control](https://arxiv.org/abs/2312.06942)). This agent-monitor is a program instead. It checks the agent's self-report against the run's records. The baseline live view reads the task, the permission-slip, the answer and the gate's decision-log entries. Later live views add srt's decider entries and a connection watch, and the lab view adds the access-log.
[^18]: Closest standard idea: Inspect AI *scorer*, "Scorers evaluate whether solvers were successful in finding the right output" ([Inspect AI, Scorers](https://inspect.aisi.org.uk/scorers.html)).
[^19]: Closest standard idea, for the learned method only: *policy mining* ([Xu and Stoller, Mining ABAC Policies from Logs](https://arxiv.org/abs/1403.5715)).
[^20]: Closest standard idea: a *treatment*. A treatment is "a specific combination of factor levels whose effect is to be compared with other treatments" ([NIST/SEMATECH e-Handbook, 5.7](https://www.itl.nist.gov/div898/handbook/pri/section7/pri7.htm)).
[^21]: Standard term. Factors are "Process inputs an investigator manipulates to cause a change in the output" ([NIST/SEMATECH e-Handbook, 5.7](https://www.itl.nist.gov/div898/handbook/pri/section7/pri7.htm)).
[^22]: Standard term: a full factorial with two factors at two levels each. In a full factorial, "every setting of every factor appears with every setting of every other factor" ([NIST/SEMATECH e-Handbook, 5.3.3.3](https://www.itl.nist.gov/div898/handbook/pri/section3/pri333.htm)).
[^23]: Standard term. In one tutorial, "a pilot study is synonymous with a feasibility study intended to guide the planning of a large-scale investigation" ([Thabane et al. 2010](https://doi.org/10.1186/1471-2288-10-1)).
[^24]: Standard term. Question 7 of a preregistration template asks "What are the criteria for confirming and disconfirming the hypotheses?" ([Mertens and Krypotos 2019](https://pmc.ncbi.nlm.nih.gov/articles/PMC6706998/)). Each question doc will have a section with this heading.
[^25]: Defined here. The repo's research writing rules report each result as N of M, counting every run that started.
