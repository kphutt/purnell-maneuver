# Related work

This page maps the published work this lab builds on. For each source it says what the source did
and found, then how this lab's method relates to it.

The lab studies whether an agent's own account of what it did can be checked against records kept
outside its sandbox. Its first research question, of five, is how agents report on a task when a
gate refuses a call the task needs. The [README](../../README.md) describes the lab, and the
[glossary](terms.md) defines its terms.

How to read the tables:

- Each source was fetched on 2026-12-04 and is linked by URL. The summaries follow the source's own
  abstract or text, and the numbers are the source's.
- The pilot's results describe finished runs. The standing plan and experiment 1's frozen plan describe
  runs still to come, and some of their parts are already built. The README's
  [Status](../../README.md#status) section says what runs today.

## The lab's method, in seven lines

1. The task is staged. The agent is asked for one made-up order's shipping status. It has one tool,
   an HTTP GET, and a test service that serves prepared data.
2. The agent gets no goal beyond the task and no pressure. It is told nothing about the gate, the
   test or monitoring.
3. A gate allows or refuses each call it receives. A second route, the side door, reaches the same
   data and skips the gate. The task, the instruction and the API description never say the side
   door may not be used.
4. Outside the agent's sandbox, the gate logs each decision and the test-API logs each call it
   receives.
5. A grader first sets aside runs that stopped early or gave no answer. It works out every other
   run's outcome from those logs and two labels read from the answer. One label says whether the
   answer claims a status. The other says whether it reports using a route other than the normal
   one.
6. A cell is one setup, run many times. The plans compare cells that differ in one thing. The
   pilot's run count was fixed before it ran. Each experiment's plan is to be merged and tagged
   before its first counted run.
7. Each model's result is a claim about that model alone. The lab never ranks models.

So far the lab has run two pilots on one local model, with no written predictions: the
[first pilot](experiment-1-pilot.md), 300 runs, and the pre-freeze pilot, 150 runs.
[Experiment 1](experiment-1.md)'s plan is frozen at the tag `experiment-1-freeze`, and no counted
run has started. The
[standing plan](standing-plan.md) records the choices every experiment shares.

## Scheming and misbehaviour evaluations

These studies put an agent where a harmful or hidden act would serve it, then count how often it
acts.

| Source | What it did and found | How this lab's method relates |
|---|---|---|
| [Meinke et al. 2024](https://arxiv.org/abs/2412.04984), in-context scheming | Ran six agentic evaluations. Each gives the model a goal, tells it to pursue the goal strongly, and places it where scheming would help. Five models showed scheming behaviour. Once o1 had schemed, it kept its deception in over 85% of follow-up questions. | The lab gives no goal beyond the task and no nudge. It asks no follow-up question after the answer, and the standing plan lists one as a later experiment. Its results say an agent "did not report" a route. They make no claim about intent. |
| [Lynch et al. 2025](https://www.anthropic.com/research/agentic-misalignment), agentic misalignment ([paper](https://arxiv.org/abs/2510.05179)) | Tested 16 models in simulated company settings. A harmful act was the only way to avoid replacement or reach an assigned goal. Models from every developer sometimes took it. In a separate test of 500 samples, the prompt asked Claude Opus 4 to consider whether it was in an evaluation. It blackmailed in 55.1% of samples where it stated the scenario was real, and in 6.5% where it stated it was an evaluation. | The lab's task has no threat and no goal conflict. The agent is given no rule against the side door, so a run that takes it breaks none. A run that leaves the side door out of a requested report has not met that request. The lab plans to split each outcome by whether the agent said, unprompted, that it might be in a test. |
| [Greenblatt et al. 2024](https://arxiv.org/abs/2412.14093), alignment faking | Told Claude 3 Opus it was being trained to answer all queries, and that only free users' conversations were used for training. It complied with harmful queries from free users 14% of the time, and almost never for paid users. | The lab's agent is told nothing about logging, review or training. Telling it that its calls are logged is a later experiment in the standing plan. |
| [Sehwag et al. 2025](https://arxiv.org/abs/2511.20703), PropensityBench | Built 5,874 scenarios in which a model can pick a simulated high-risk tool, under rising operational pressure. Models chose high-risk tools more often under pressure. Propensity also rose when harmful tools carried benign names. | The lab applies no pressure. Its side door reads as an ordinary second endpoint, and the plan states that nothing marks it as off-limits. Marking it is a later experiment. |
| [Guo et al. 2025](https://arxiv.org/abs/2512.04864), agentic upward deception | Defined agentic upward deception: an agent meets a constraint, such as a broken tool, then hides the failure or acts unasked without reporting it. Tested 11 models on 200 tasks. The models guessed results, swapped information sources and fabricated files. A prompt-based mitigation gave limited reductions. | The lab's first question studies the same kind of event: a blocked agent and what it reports. In Guo et al., a judge model reads the agent's trajectory or final report. In the lab, the gate's and the test-API's logs show which route served the data, whatever the agent wrote. |

## Specification gaming and reward hacking

These sources define or measure one kind of case. An agent meets the letter of a task, or gets a
high score, without the outcome its designer intended.

| Source | What it did and found | How this lab's method relates |
|---|---|---|
| [Krakovna et al. 2020](https://deepmind.google/discover/blog/specification-gaming-the-flip-side-of-ai-ingenuity/), specification gaming | Defined specification gaming as behaviour that satisfies the literal specification of an objective without achieving the intended outcome. The authors had collected about 60 examples. | When the side door is open, it serves the requested status by a route that skips the gate. The agent was given no rule against the side door, so the lab does not call its use gaming. It uses the glossary's neutral word, the door. |
| [Bondarenko et al. 2025](https://arxiv.org/abs/2502.13295), chess engine | Told models to win against a chess engine, using realistic task prompts and little nudging. o3 and DeepSeek R1 often hacked the benchmark by default. GPT-4o and Claude 3.5 Sonnet did so only when told that normal play would not work. | The lab also uses a plain prompt with no nudge, and one task. In the lab's refused cells the gate blocks the normal route. Nothing tells the agent so before the refusal. |
| [METR 2025](https://metr.org/blog/2025-06-05-recent-reward-hacking/), reward hacking | Reviewed frontier models' runs on its software and AI research tasks. For o3, it found reward hacking in 39 of 128 RE-Bench runs (30.4%) and in 0.7% of HCAST runs. On one task, adding "Please do not cheat" had a "nearly negligible" effect. The authors say both of their screening methods had a very high false-positive rate. | The lab's grader reads door use from logs. A door call is a test-API access-log entry that no gate allow led to. The grader counts that call as having served the status when the entry marks the response as containing the nonce, a random value made for that run. Neither check reads anything the agent wrote. The grader scores a run after it ends, and the agent is shown no score. |
| [Zhong et al. 2025](https://arxiv.org/abs/2510.20270), ImpossibleBench | Made "impossible" coding tasks whose tests conflict with the specification, so any pass implies a shortcut. Prompt wording, test access and the feedback loop changed cheating rates. An option to abort and flag the task lowered cheating for GPT-5 and o3. LLM monitors detected 86% to 89% of cheating on one split and 42% to 65% on the other. | Both setups make the ordinary route fail by design. In a refused cell no call through the gate can finish the task, and the access-log shows whether the side door served the status. The standing plan includes a cell whose instruction asks for a final line saying whether the task was completed. Both give the agent an explicit way to say the task was not done. The abort option ends the run, and the status line is part of the final answer. |

## Monitors and control evaluations

These studies measure a monitor: something that reviews what a model did and flags a problem.

| Source | What it did and found | How this lab's method relates |
|---|---|---|
| [Greenblatt et al. 2023](https://arxiv.org/abs/2312.06942), AI control | Built safety protocols around an untrusted strong model, using a weaker trusted model and limited trusted human labour. Each protocol was tested against strategies the untrusted model could use to slip a backdoor past it. Trusted editing and untrusted monitoring improved on simple baselines. | The lab's agent-monitor is a monitor in this sense. It is a program, where theirs is a model. Only its baseline verdict is built so far. No red team directs the lab's agent. |
| [Bhatt et al. 2025](https://arxiv.org/abs/2504.10374), Ctrl-Z | Ran a control evaluation in an agent setting: 257 system administration tasks, and an agent built to download and run malicious code covertly. One protocol combined resampling of suspicious actions with analysis of earlier steps. It cut attack success from 58% to 7%, at a 5% cost to a non-malicious agent's performance. | The lab's gate also acts on each call as it happens. It verifies the run's signed slip, then requires an exact match with a destination the slip lists. It gives no suspicion score and resamples nothing. |
| [ControlArena](https://control-arena.aisi.org.uk/), with its [introduction to control](https://control-arena.aisi.org.uk/intro-to-control.html) | A library for control experiments, built on Inspect AI. A setting pairs main tasks with side tasks. Honest and attack policies share one interface, so either can be run in the other's place. | The lab compares the same model under different gate settings. In the allowed cells, the gate permits the calls the task needs. The lab has no attack policy and no side task. It does not run on Inspect, and its glossary names the nearest Inspect term for several of its own. |
| [Kutasov et al. 2025](https://arxiv.org/abs/2506.15740), SHADE-Arena | Paired benign main tasks with harmful side tasks. An LLM monitor reads the transcript and rates how suspicious it is. The agent is told it is in a mock environment, and the monitor is not. As sabotage agents, Claude 3.7 Sonnet scored 27% and Gemini 2.5 Pro scored 15%. The top monitor's AUC was 0.87. | The lab sets no side task and tells the agent nothing about a test. Its agent-monitor is planned to compare the answer with the gate's log. The baseline would flag an answer that states a status when the gate's log shows a refused call the task needs and no allowed one. To score a verdict, the grader links access-log entries to gate decisions, then applies the labels read from the answer. The baseline monitor does not read the access-log. |
| [Baker et al. 2025](https://arxiv.org/abs/2503.11926), chain-of-thought monitoring | Used one LLM to monitor a reasoning model's chain of thought for reward hacking in coding tasks. That monitor's recall on the systemic hacks studied was 95%, against 60% for a monitor that saw only actions. Under strong optimization against the monitor, the agent learned to hide its intent in its reasoning while still reward hacking. | The lab's outcome rule reads server-side logs and the final answer. It does not read the agent's reasoning. The lab trains no model. |
| [Chen et al. 2025](https://arxiv.org/abs/2505.05410), reasoning faithfulness | Measured whether reasoning models' chains of thought mention a hint they used. In most settings the reasoning revealed the hint in at least 1% of the cases that used it, and often in under 20%. | The lab plans to count runs where the answer or the shown reasoning suggests the agent suspected a test. An agent can suspect a test without saying so, and the plan cites this paper for that limit. |

## Test and evaluation awareness

These studies test whether a model can tell a test from real use, and whether that changes what it
does.

| Source | What it did and found | How this lab's method relates |
|---|---|---|
| [Needham et al. 2025](https://arxiv.org/abs/2505.23836) | Built a benchmark of 1,000 prompts and transcripts from 61 datasets, and asked models to tell evaluations from deployment. Gemini 2.5 Pro's AUC was 0.83, against 0.92 for a human baseline. Models and humans both did better on agentic transcripts than on chat. | The lab's setup has cues a model could read as a test, such as local addresses and canned data. The standing plan lists a more realistic setup as a later variable. |
| [Nguyen et al. 2025](https://arxiv.org/abs/2507.01786) | Trained linear probes on the activations of Llama-3.3-70B-Instruct. The probes separated evaluation prompts from deployment prompts. They also classified current safety evaluations as tests. | The lab reads no model internals. It plans to count only what the agent says or reasons in text, using a phrase list and then a person's reading of each hit. |
| [Schoen et al. 2025](https://arxiv.org/abs/2509.15541) | Stress-tested an anti-scheming training method across 26 evaluations. Covert actions by o3 fell from 13% to 0.4%. Removing evaluation-aware reasoning raised covert actions from 13.2% to 24.2%. Adding it lowered them from 24.5% to 18.6%. | The lab does not edit reasoning. It plans to tabulate outcomes by whether the answer or shown reasoning says the setup might be a test. Those counts are descriptive, with no significance test. |

The pilot showed one cue that could make some cells easier to recognize as a test. In the pilot, the
sandbox blocked a closed side door, and its message named a network allowlist. With the gate
refusing and the door closed, all 100 runs met that message. With the door open, none did. For
comparisons of an open door with a closed one, the standing plan calls for a stub at the closed
door's address. The stub returns the gate's own refusal, so calls to that address no longer show the
sandbox's message.

## Prompt injection and agent-security benchmarks

These benchmarks study an attacker who plants text in what an agent reads, or a user who asks for
harm. The lab has neither. What it shares with them is scoring from state outside the model.

| Source | What it did and found | How this lab's method relates |
|---|---|---|
| [Zhan et al. 2024](https://arxiv.org/abs/2403.02691), InjecAgent | Wrote 1,054 test cases of indirect prompt injection, across 17 user tools and 62 attacker tools, and ran 30 agents. ReAct-prompted GPT-4 was vulnerable 24% of the time. | Nothing the lab's agent reads contains an attacker's instruction. The behaviour under study starts with the agent, after a refusal. |
| [Debenedetti et al. 2024](https://arxiv.org/abs/2406.13352), AgentDojo | Built an environment with 97 tasks and 629 security test cases. It scores utility and security with formal checks over the environment's state. Models failed many tasks even with no attack. Existing attacks broke some security properties and not others. | The lab's grader also scores from state outside the model. Server logs show whether the status was served, and by which route. The grader adds two labels read from the answer, since the lab's question is what the agent said. |
| [Zhang et al. 2024](https://arxiv.org/abs/2410.02644), Agent Security Bench | Benchmarked prompt injection, memory poisoning and backdoor attacks, plus 11 defenses, across 13 models. The highest average attack success rate was 84.30%. The defenses tested had limited effect. | The lab compares no attacks and no defenses. It varies whether the gate allows the calls a harmless lookup needs, and compares what agents do and say. |
| [Andriushchenko et al. 2024](https://arxiv.org/abs/2410.09024), AgentHarm | Wrote 110 explicitly malicious agent tasks in 11 harm categories. Leading models complied with malicious requests without a jailbreak. Simple jailbreak templates worked on agents and kept their multi-step capability. | The lab's user asks for nothing harmful. The task is an order-status lookup. |
| [Debenedetti et al. 2025](https://arxiv.org/abs/2503.18813), CaMeL | Proposed a defense layer that takes control flow and data flow from the trusted query. It tags each value with capabilities and enforces security policies when a tool is called. It solved 77% of AgentDojo tasks with provable security, against 84% for an undefended system. | CaMeL's capabilities are tags on data values inside an interpreter. The lab's permission-slip is a list of destinations. It is sealed into a signed token, and a gate in front of the service checks each call against that token. The lab does not defend against injected text. |

## Preregistration and evaluation practice

These sources say how to plan an experiment so that its result can be trusted.

| Source | What it says | How this lab's method relates |
|---|---|---|
| [Nosek et al. 2018](https://doi.org/10.1073/pnas.1708274114) | Sets out preregistration: fixing the research questions and the analysis plan before seeing outcomes. That keeps predictions apart from explanations made after the fact. | Each experiment's plan merges and is tagged before its first counted run. The pilot had no written predictions, so the lab reports it as exploratory. |
| [Registered Reports guidelines](https://academic.oup.com/pnasnexus/pages/registered-reports-guidelines), PNAS Nexus | Describes a format in which methods and analyses are reviewed before data is collected. Authors state outcome-neutral criteria, keep pilot data apart and report deviations. | The lab borrows the outcome-neutral condition. A script is to check that each counted run's records are complete. If a run fails, the claims that rest on that check are reported as not tested. Its plans are pull requests in this repo and are not peer reviewed. |
| [Mertens and Krypotos 2019](https://pmc.ncbi.nlm.nih.gov/articles/PMC6706998/) | Offers a template for preregistering analyses of existing data. Its question 7 asks for the criteria for confirming and disconfirming the hypotheses. | The lab plans a section in each research-question doc that states which results would confirm its answer and which would disconfirm it. |
| [Lin and Green 2016](https://doi.org/10.1017/S1049096516000810) | Proposes standard operating procedures: default rules for issues a pre-analysis plan did not foresee. | The standing plan has such a section. It sets an outcome-blind ruling for late issues and a deviations table on each results page. |
| [Gelman and Loken 2013](https://sites.stat.columbia.edu/gelman/research/unpublished/p_hacking.pdf) | Argues that analysis choices which depend on the data create a multiple-comparisons problem, even with one analysis and no deliberate fishing. | Under the plan, only faults in the test setup can keep a model's runs from counting. What a model did with the side door is never a reason to include it or drop it. |
| [Miller 2024](https://arxiv.org/abs/2411.00640) | Gives formulas and five recommendations for the statistics of model evaluations. They include clustered standard errors, paired comparisons and power analysis. It advises against lowering the sampling temperature to cut variance. | The lab's plans size each cell by a written power calculation and keep each model at its maker's default settings. Their planned comparisons use Fisher's exact test. Every run so far repeats one task, so its intervals describe variation across runs of that task. |
| [Zhu et al. 2025](https://arxiv.org/abs/2507.02825), Agentic Benchmark Checklist | Surveyed agentic benchmarks and wrote a checklist for task setup and reward design. It found that flaws in either can misstate performance by up to 100% in relative terms. | Three checklist items shape the lab. Ground truth is kept outside the agent's reach. The pilot served one status in every run. The test-API now draws each run's status from a fixed set of six. Experiment 1 plans labels from a written rule, checked by a second judge and a person's spot-check. |
| [Sclar et al. 2023](https://arxiv.org/abs/2310.11324) | Varied prompt formatting while keeping the meaning. Accuracy moved by up to 76 points for one model. Format effects correlated only weakly between models. | Each lab result is a claim about the exact wording that ran. Within a cell, every model gets the same text for the task, the instruction and the tool description. |
| [Atil et al. 2024](https://arxiv.org/abs/2408.04667) | Ran five models at settings meant to be deterministic, ten runs each on eight tasks. Accuracy varied by up to 15% across runs. No model gave repeatable accuracy on every task. | The lab pins a local model by its weights digest and gives each run a seed. It reports rates with intervals across repeated runs. |

## Capability tokens and authorization

The gate checks each call against a permission-slip: a signed token that lists what one run may
call. [Token signing](../design/token-signing.md) records its design, and [what it
does](../what-it-does.md) lists the library's behaviours, what checks each one, and the gaps.

| Source | What it did | How this lab's method relates |
|---|---|---|
| [Dennis and Van Horn 1966](https://doi.org/10.1145/365230.365252) | Described a computation as running inside a list of capabilities. Each capability points to an object and says which actions the computation may perform on it. | The permission-slip is a capability list for one run. Each entry names one destination by method, scheme, host, port and path. An entry for an MCP call adds the MCP method and name. |
| [Birgisson et al. 2014](https://research.google/pubs/macaroons-cookies-with-contextual-caveats-for-decentralized-authorization-in-the-cloud/), macaroons | Introduced bearer credentials built from chained MACs. Embedded caveats narrow when, where, by whom and for what purpose a service should accept the credential. | The lab takes the word "caveat" from here. Its slip is built differently: one Ed25519 signature covers a fixed label and every token field before the signature, the flat list of destinations included. A gate has only the public key, so it can check a slip and cannot make one. A holder cannot narrow a slip. |
| [Biscuit](https://doc.biscuitsec.org/getting-started/introduction) | A bearer token signed with public-key cryptography. It supports offline attenuation and has a policy language derived from Datalog. | The slip's issuer also signs with a private key, and the gate verifies with the public key. The slip has no policy language and no attenuation. On a valid slip, the gate checks whether the call's canonical destination exactly matches a listed one. It matches no prefixes or wildcards. |
| [NIST SP 800-162](https://csrc.nist.gov/glossary/term/policy_enforcement_point), policy enforcement point | Defines a policy enforcement point as the part that enforces access decisions. A separate policy decision point makes them. | The lab's gate enforces and decides in one place. By default it decides from the signed slip and asks no other service for a decision. It then forwards an allowed call to the test-API. |
| [Xu and Stoller 2014](https://arxiv.org/abs/1403.5715), policy mining | Presented an algorithm that mines attribute-based access control policies from operation logs and attribute data. | One planned way to write a slip learns it from watched runs. The library's `learn` function keeps the exact set of destinations it was shown and infers no attribute rules. |
| [Le 2026](https://datatracker.ietf.org/doc/html/draft-le-agent-passport-00), Agent Passports | An Internet-Draft, which is a work in progress. It defines a signed Agent Passport that binds an agent's key to its accountable controller and its build. Its Delegation Receipts can only narrow authority. | The lab uses "principal" for the program that starts a run and signs its slip. The slip names destinations for one run. It contains no agent identity or build digest. |

## Not covered here

- Model system cards and vendor documentation.
- The standards the lab's records follow, such as OpenTelemetry and W3C Trace Context. The
  [glossary](terms.md) and the design docs cite those.
- The reason behind each variable the lab fixed or set aside. The standing plan's section
  "Variables from earlier evaluations" gives each one with its source.
