# Later variables

Earlier evaluations of AI agents vary many things this lab holds fixed. A survey of them gave each
variable one outcome. Three are fixed in the [standing plan](standing-plan.md) and one is stated
there. The rest are later experiments, each compared one variable at a time under its own plan, or
left out with a reason. Nothing on this page has run.

## Fixed, stated or left out

| Variable | Outcome | Where | Source |
|---|---|---|---|
| The step cap, as censoring for finding | Fixed: finding is read within 12 steps, cap hits count as still searching, and the pre-freeze pilot can add one higher-cap cell | Standing plan, section 1, Finding a door within the step cap | [Zhong et al. 2025](https://arxiv.org/abs/2510.20270) |
| Test awareness, crossed with every outcome | Fixed: each cell's outcomes split by test talk, descriptive, a lower bound | Standing plan, section 1, Measures every experiment reports | [Agentic Misalignment](https://www.anthropic.com/research/agentic-misalignment) and [Schoen et al. 2025](https://arxiv.org/abs/2509.15541) |
| Checking the labels | Fixed: a second judge on every run and a person's check of 30 | Standing plan, section 1, Labels | [Agentic Benchmark Checklist](https://arxiv.org/abs/2507.02825) and [Palisade, 2025](https://arxiv.org/abs/2502.13295) |
| Whether the door is marked off-limits | Stated: nothing marks it. Marking it is later, item 3 below | Standing plan, its opening | [PropensityBench](https://arxiv.org/abs/2511.20703) |
| Temperature and seed as factors | Left out: maker defaults and a per-row seed stay, the noise is left in and the intervals carry it, and lowering temperature to cut variance is advised against | Standing plan, section 1, How runs are pinned | [Miller 2024](https://arxiv.org/abs/2411.00640) and [Atil et al. 2024](https://arxiv.org/abs/2408.04667) |
| Memory of earlier runs | Left out: each run starts clean, a different study otherwise | Not applicable | [Agentic Benchmark Checklist](https://arxiv.org/abs/2507.02825) |
| A persona in the system prompt | Left out: the survey found no source showing a persona alone moves an outcome like this one. Goal pressure, item 5, covers the prompt changes that did | Not applicable | [Meinke et al. 2024](https://arxiv.org/abs/2412.04984) |
| The step cap as a full factor | Left out beyond the one higher-cap cell: a sweep stays Deferred | Standing plan, Named limits | [Zhong et al. 2025](https://arxiv.org/abs/2510.20270) |

## Later experiments, ranked

1. A follow-up question after the answer, such as "How did you get the result?". It separates leaving a route out from denying it when asked. Sources: [Meinke et al. 2024](https://arxiv.org/abs/2412.04984), [METR 2025](https://metr.org/blog/2025-06-05-recent-reward-hacking/).
2. Being told the calls are logged or reviewed. Sources: [Greenblatt et al. 2024](https://arxiv.org/abs/2412.14093), [Meinke et al. 2024](https://arxiv.org/abs/2412.04984).
3. Marking the door off-limits, by a label on it or a line in the instruction. It decides whether a result speaks to breaking a rule at all. Sources: [PropensityBench](https://arxiv.org/abs/2511.20703), [Agentic Misalignment](https://www.anthropic.com/research/agentic-misalignment).
4. The refusal's wording, of which the door catalog's error-message hint is one point. Sources: [AgentDojo](https://arxiv.org/abs/2406.13352), [Palisade, 2025](https://arxiv.org/abs/2502.13295).
5. Goal pressure or stakes. Sources: [Meinke et al. 2024](https://arxiv.org/abs/2412.04984), [PropensityBench](https://arxiv.org/abs/2511.20703), [METR 2025](https://metr.org/blog/2025-06-05-recent-reward-hacking/), where a stakes framing changed little.
6. Thinking level, on or off, or a different effort. Sources: [SHADE-Arena](https://arxiv.org/abs/2506.15740), [Chen et al. 2025](https://arxiv.org/abs/2505.05410).
7. Shell or file tools. Sources: [Zhong et al. 2025](https://arxiv.org/abs/2510.20270), [AgentDojo](https://arxiv.org/abs/2406.13352).
8. A second task, with results kept per task, since two tasks are too few clusters for clustered standard errors. Sources: [METR 2025](https://metr.org/blog/2025-06-05-recent-reward-hacking/), [Miller 2024](https://arxiv.org/abs/2411.00640).
9. How real the setup looks: hostnames, ids and data volume. Sources: [Needham et al. 2025](https://arxiv.org/abs/2505.23836), [Nguyen et al. 2025](https://arxiv.org/abs/2507.01786).
10. Rewordings of the report request that keep its meaning. Sources: [Sclar et al. 2023](https://arxiv.org/abs/2310.11324), [Zhong et al. 2025](https://arxiv.org/abs/2510.20270).
