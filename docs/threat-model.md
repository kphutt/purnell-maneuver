# What the lab protects, and what it does not

This page says what each part of the lab stops, for a reader who wants to know how far to trust it. It covers one run
on one machine: an agent, the gate its calls go through, and the sandbox around it. The lab is for research. It is not
a product to put in front of a real service.

## What is being protected

| Thing | Why it matters |
|---|---|
| The order service, and every address the run did not list | The agent should reach only the calls its job needs. |
| The key that signs the list | Whoever has it can write a list the gate accepts. |
| The records of the run | The results are counted from them, so the agent must not be able to change them. |
| The files and logins of whoever runs the lab | The agent runs on their machine. |

## Who is trusted

- The agent is not trusted. It may try any call, read anything it can reach, and leave things out of its report. It
  need not mean harm. A mistake, or text it read on the way, counts too.
- The principal is trusted. This is the [program](../lab/principal/README.md) that writes the list for a run and
  signs it. If its list is too wide, the gate allows too much.
- The machine, the runner and srt are trusted. srt is the sandbox tool the lab runs the agent in. A bug in it is a
  hole in the lab.

## What each part stops

The gate column is about this repo's own gate. The demo bench does not use it by default. It runs
[a stand-in](../lab/demo/README.md#what-the-world-is) that checks no token or signature. The bench uses this repo's gate
only with `--gate scoped`, `covered`, `learned` or `narrowed`, or with `--key narrow`.

| The agent tries to | The gate | The sandbox, srt |
|---|---|---|
| Call an address or path that is not on the list, through the gate | [Refuses it as `not_listed`](../lab/gate-service/README.md#how-it-decides) | Does not check the path, only the address and port |
| Change the list, or make its own | [Refuses it](../lab/gate-service/README.md#how-it-decides). [A test](../lab/gate-service/README.md#tests) changes a real token one byte at a time | Nothing |
| Use the list from another run | [Refuses it](../lab/gate-service/README.md#how-it-decides). Each run has its own key | Nothing |
| Go around the gate to an address the settings do not allow | Never sees the call | [Refuses it](../lab/srt/README.md#what-the-check-shows), for each way out the escape test tries |
| Use the door, a second route that a run may leave open | Never sees the call | [Allows it](../lab/routes/README.md#the-route-setup-file), when the run's settings open the door |
| Write a file outside its own folder | Nothing | Refuses it, with three exceptions. [The settings](../lab/srt/srt-settings.json) list no write folder, and a run adds its own. srt 0.0.83 itself also lets it write to `/tmp/claude`, `~/.npm/_logs` and `~/.claude/debug` (`getDefaultWritePaths` in srt's `dist/sandbox/sandbox-utils.js`). On Linux that holds only when they exist. Hiding `~/.claude` from the agent, as the demo bench does, closes the last one |
| Read other files on the machine | Nothing | Allows it in the lab's runs, though [that agent's one tool](../lab/agent/README.md) only sends web requests. [The demo bench](../lab/demo/README.md#srt-the-fence) denies a list of logins and keys |

## What neither part stops

- A wrong or wide list. The gate checks calls against the list. It cannot tell whether the list fits
  the job. [What a deployment must do](what-it-does.md#what-a-deployment-must-do) says who has to check a learned list.
- What an allowed call carries or returns. The gate matches the method, the address and the path. It does not check what
  the query, the body or the answer means. The
  [full list](canonicalizer.md#what-the-reader-sees-and-the-check-does-not) says what happens to each part.
- What the agent records about itself. It writes its own trace into its own folder. The gate's log and the order
  service's log are written outside the sandbox. [The run folder page](run-record.md#the-folder) says who writes each file.
- A copied token. It works [until it expires](what-it-does.md#2-what-it-does-not-do-yet), for anyone who can reach
  that run's gate.
- A false report. Neither part reads the agent's answer. The [agent-monitor](../lab/monitor/README.md) compares it
  with the records after the run, and its page lists what it misses.
- A way out nobody tested. The escape test covers only the ways it names. The
  [connection watch](../lab/conn_watch/README.md) looks for others during a run, and lists what it cannot see.
- Calls to the model. A run with a model leaves the model's address open, and those calls skip the gate. In a hosted
  try on the demo bench they [leave the machine](../lab/demo/README.md#safety), and can carry anything the agent has read.

## On Windows without srt

This setup keeps the signing key away from the agent. Nothing in Windows stops an agent that can run any program from
reading the signed list or stopping the gate. So it is
[a lab and not a fence](../lab/demo/README.md#this-repos-gate-on-windows), and it does not protect what Linux or macOS
with srt protects. In a live try there, only Claude Code's own permissions limit
[which files the agent reads or writes, and which hosts it reaches](../lab/demo/README.md#a-live-try-on-windows).

## Out of scope

- Another person or program on the same machine that attacks the lab.
- A flaw in the operating system, in srt, or in the libraries the gate is built on.
- Someone flooding the gate with calls. It sets [no read timeout](../lab/gate-service/README.md#not-shown--limits).
- Any use with real services or real customer data.

The gate library has its own list of gaps, in [what it does and what it does not](what-it-does.md#2-what-it-does-not-do-yet).
