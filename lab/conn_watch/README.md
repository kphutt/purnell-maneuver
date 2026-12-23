# The connection watch

Backlog item: PM-115. On every run, a watch outside the sandbox records each connection the
agent's processes make, and flags any that did not go through srt's proxy. The runner
(`lab/runner`) starts it on srt's process and writes its record into the run folder as
`connections.json`. The escape battery (`lab/srt/check_srt.py`) tries only the exits it lists.
The watch can show an exit nobody listed.

| File | What it is |
|---|---|
| `conn_watch.py` | The watch, and `write_record`, which writes its record into a run folder |
| `test_conn_watch.py` | Tests on a stand-in for `/proc`, on the real `/proc`, and on the real srt |

```sh
python3 -m unittest discover -s lab/conn_watch
```

The tests that use the real `/proc` and srt run in WSL or Linux from a login shell, after
`python3 lab/srt/setup_srt.py`, and skip elsewhere. Like the launch script's tests, they also
take the pinned srt from another clone through `PURNELL_SRT_DIR`.

## How it watches

It reads `/proc` as the same user, with no root and no setup step.

- Each poll walks srt's process tree, reads each process's network namespace and the socket
  inodes its file descriptors hold, and reads the TCP and UDP tables of each namespace the tree
  uses. Each table is opened once, through the first process seen in that namespace, and stays
  open, so it can still be read after that namespace's processes end.
- When the run ends, the watch polls once more and reads each sandbox namespace's own counters
  (`snmp`, `snmp6`). srt puts the agent in a network namespace of its own, so those counters
  count every TCP open and every UDP datagram the agent started, even one that began and ended
  between two polls.

A namespace is a sandbox namespace when it is not the proxy's. srt's own process is the proxy.

## What is flagged

| Where | Routed through the proxy | Flagged |
|---|---|---|
| In a sandbox namespace | a TCP connection to or from loopback port 3128 or 1080, srt's two bridges to its proxy | every other connection or listener, and every UDP socket |
| A sandbox namespace's counters | as many TCP opens as the bridges accepted | each TCP open beyond those, and each UDP datagram sent |
| In the proxy's namespace | a socket srt's process holds, or a connection to a port it listens on | every other socket of the tree's processes |

The proxy's namespace is the machine's, so the watch keeps only the sockets the tree's processes
hold, and reads no counters there, since they count every program on the machine.

## The record

`connections.json` holds one JSON object:

| Key | Holds |
|---|---|
| `run_id` | the run id |
| `watch` | `method` (`proc-poll`), `interval_s`, `polls`, `unreadable_pids` and `complete` |
| `connections` | one object per socket seen: `netns`, `sandbox`, `proto`, `local`, `remote`, `states` (each state it was seen in), `pid` and `process` (null when no process could be matched), `route` (`proxy` or null), `flagged` and `first_seen_s` (seconds after the watch started, when srt did) |
| `namespaces` | one object per namespace: `netns`, `sandbox`, `tcp_active_opens`, `tcp_passive_opens`, `udp_out_datagrams` (null in the proxy's namespace), `unrouted_opens` and `flagged` |
| `flagged` | true when any connection or namespace is flagged |

`complete` is false when the watch may have missed something: no poll found srt's process or
read the proxy's namespace, no sandbox namespace was seen, a namespace's files could not all be
opened (as on a kernel with no IPv6, which has no `tcp6`), a table or a counter could not be read,
a poll failed, or a process beside the proxy stayed unreadable. A process is unreadable for a
moment while it runs `execve`, and its command line then reads empty, so that alone is not a
gap. Inside a sandbox, an unreadable process is no gap either, since the namespace's own table
holds every socket. srt's `apply-seccomp` processes were unreadable there in every probe.
`unreadable_pids` counts every process that was unreadable at least once.

The run-record reader (`lab/run_record`) checks the record's keys, its run id, the `watch`
object, that each connection and namespace says whether it is flagged, and that `flagged`
agrees with them. The agent-monitor's `connection-watch` setting reads it
([`lab/monitor`](../monitor/README.md)). The grader's outcome rule does not.

## Decisions

- 2026-12-04. Decision: watch by polling `/proc` from outside srt, reading each namespace's
  tables through `/proc/<pid>/net` and each sandbox namespace's counters, not by polling
  `ss -tpn`. Data: in WSL with srt 0.0.83, srt runs the agent under `bwrap --unshare-net`
  (`linux-sandbox-utils.js`), so the agent's sockets sit in a namespace of its own, which `ss`
  run outside does not show. `/proc/<pid>/net` shows the namespace of process `<pid>`
  ([proc_pid_net(5)](https://man7.org/linux/man-pages/man5/proc_pid_net.5.html)), and a probe
  read the sandbox's tables that way, as the same user, through every srt process. Only
  `apply-seccomp`'s file descriptors were refused. A held `snmp` file still
  read the sandbox's counters after it ended: 2 TCP opens, 1 accepted, 1 UDP datagram, for one
  call through the bridge, one refused call to port 9 and one datagram. The tools that read
  connection events need privileges the runner lacks: WSL's kernel sets
  `kernel.unprivileged_bpf_disabled` to 2, and reading `/proc/net/nf_conntrack` is refused.
  Cost accepted: outside the sandbox the watch only polls, and a short connection there is
  missed (see Limits). Revisit: when a flagged connection or an unreadable process is found
  outside a sandbox, or when srt changes how it isolates the network.
- 2026-12-04. Dial (calibrate, then fix): the poll interval = 0.1 s. Lives:
  `conn_watch.INTERVAL`. Moves on: the watch's CPU cost and how short a connection outside the
  sandbox it catches. Data so far, in WSL on a 16-thread machine: a poll of srt's tree takes
  about 10 ms, mostly in reading the four TCP tables (about 2 ms each, since the kernel walks
  its 262,144-bucket established-connection table each time). Over an 8 s run the watch used
  12% of one core at 0.1 s and 41% at 0.02 s. Of 40 connections outside the sandbox, each held
  open for 150 ms, it caught 40 at either interval; held 50 ms, 18 at 0.1 s and 40 at 0.02 s;
  closed at once, 0 at either. Adjusted by: the agent that runs experiment 1's first batch.
  Fixes when: that batch has run, from the CPU the guard saw.
- 2026-12-04. Deferred: an event-based watch, such as an eBPF tracer, for connections outside
  the sandbox. It needs root on every run, or a one-time setup that grants capabilities to the
  tracer, which the runner does not have today. Reopens: when the watch flags a connection or
  finds an unreadable process outside a sandbox, or before a result claims that no agent
  process made a connection outside srt. Collect: each run's `connections.json`, and for each
  flagged connection outside a sandbox, how long it stayed open.

## Not shown / limits

- Outside the sandbox the watch only polls. A connection a process outside the sandbox opens
  and closes between two polls is missed: 0 of 40 such connections were caught when each closed
  at once. Today only srt's own processes run there, so this matters only if an agent's process
  gets out of srt's namespace.
- Inside a sandbox namespace, the counters show every TCP open and UDP datagram, but not where
  it went. Its endpoints are in the record only when a poll saw the socket, or the
  `TIME_WAIT` row the closing side leaves for 60 seconds. A refused connection leaves no row.
- A connection to an unreachable address, such as one outside the sandbox's loopback-only
  network, fails before any packet is sent, so no counter moves. Nothing leaves either.
- A listener the agent starts inside the sandbox, and connections to it, are flagged when a poll
  sees them. A connection to it that a poll misses counts as accepted, as a bridge's would.
- ICMP and raw sockets are not watched.
- On a kernel with no IPv6, a namespace has no `tcp6`, `udp6` or `snmp6`, so the watch cannot
  hold its files and every record says `complete` is false.
- A process that leaves srt's tree, by being reparented after its parent ends, is no longer
  walked. Inside a sandbox its sockets still show in the namespace's table and counters.
- Addresses are written as the kernel gives them, with an IPv4-mapped one always as
  `::ffff:` and a dotted address, whatever Python writes.
- The tests run the real srt with a scripted client. No model run has been watched yet.
