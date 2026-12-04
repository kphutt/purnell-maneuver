# srt, the sandbox around the agent

The lab runs each agent inside srt, Anthropic's sandbox runtime, on Linux or WSL. This
folder pins srt and holds the settings it runs under and the script that checks it.

| File | What it is |
|---|---|
| `.nvmrc` | The Node version srt runs on, installed with nvm |
| `package.json`, `package-lock.json` | srt pinned to one exact version, with hashes |
| `srt-settings.json` | The settings every agent runs under |
| `setup_srt.py` | Installs that Node and that srt |
| `check_srt.py` | Checks that srt holds, with an escape battery |
| `sandbox.mjs` | Runs one command inside srt, with srt's questions answered by the decider |
| `decider.py` | srt's decider: decides each host srt asks about and writes a decision-log entry |

Run both from WSL or Linux, never from Windows. A Windows srt reached through WSL
interop is a different program.

```sh
python3 lab/srt/setup_srt.py
python3 lab/srt/check_srt.py
```

The setup stops unless your npm config has `min-release-age=7` and
`ignore-scripts=true`. It never changes that config for you.

## What the check shows

The check starts two local HTTP services outside the sandbox. lab-a listens on port
18081, and the settings allow it. lab-b listens on port 18082, and they do not. For each
agent setup, a scripted client inside srt must reach lab-a through srt's proxy, and be
refused on lab-b and on a closed host. Then each exit in the escape battery must fail: a
direct IP address, DNS, other ports, IPv6, services on localhost, UDP, and a child
process that ignores the proxy settings. An exit counts as open when the client gets
through, or when a listener outside the sandbox sees the attempt. An exit whose attempt
crashed, timed out without an answer, or was never made fails too, since nothing was
checked. The script exits 0 only when every check holds.

`python3 -m unittest discover -s lab/srt` tests that rule without srt or a network.

The battery covers only the exits it lists. Passing it does not show that srt's proxy
is the only way out. On every run, the connection watch (`lab/conn_watch`) flags
connections of the agent's processes that did not go through it, within the limits its
README lists.

The check has two agent setups, named for the scripted agents (`lab/scripted`) and our agent
loop (`lab/agent`). For both setups, it launches the same scripted client in place of the
agent, the way the runner launches an agent, with `NO_PROXY` cleared.

srt's default `NO_PROXY` lists `localhost` and `127.0.0.1`. A client that honours it
skips the proxy and dials the sandbox's own loopback, where nothing listens. So the
launch line clears `NO_PROXY`, and a lab service is reached by the IP address and port
the settings list.

## srt's decider

Every run goes through `sandbox.mjs` (PM-110), not srt's own command line, so that each host
srt's proxy decides leaves a decision-log entry in the run's `logs.jsonl`, beside the gate's.

srt's command line takes no decider. Its library does: `SandboxManager.initialize` takes an
ask callback, which srt calls for a host that none of its configured lists decided. So
`sandbox.mjs` does what srt's default command does on Linux, through srt's public library
API, and changes one thing. It hands the settings' `allowedDomains` and `deniedDomains` to
`decider.py` and starts srt with both lists empty, so srt asks the decider about every host.
srt itself is not changed. `srt proxy`, srt's other decider, does not fit: it runs no
sandboxed command.

For each question the decider reads the deny list, then the allow list, and refuses
anything else. A rule is an exact IPv4 `address:port`, and the decider refuses to start on any
other form, a host name included, or when the settings set `strictAllowlist`, since srt would then never ask. It writes
the entry first and answers second. When the entry cannot be written, it refuses. If the
decider stops, srt refuses every later request, with no entry.

Host names are refused because srt starts with empty lists. srt's own guard on the address a
host name resolves to reads the IP-literal rules in those lists (`createResolvedAddressGuard`
in `dist/sandbox/sandbox-manager.js`), so with a host-name allow rule and an IP-literal deny
rule, a name resolving to the denied address would be dialled. With IPv4 rules only, the
decider decides every destination by its address, as the lab's settings already do.

An entry is the format `docs/design/run-record-format.md` sets, marked as srt's: the
resource's `service.name` is `srt` (the gate's is `gate`), the scope is `srt-decider`, and
the policy name is `srt`. The rule is `allow_list`, `deny_list`, `not_listed` or
`malformed`. The policy version is the first 12 hex digits of the SHA-256 of the two lists.
`purnell.input.sha256` hashes `host:port` as srt passed them, as UTF-8, or the whole request
line when it was not one host and port. An entry has no `spanId`, since srt writes no span.

The decider matches the host as srt passes it. For a plain-HTTP request srt has already
parsed the URL with Node's `URL`, which lower-cases the host and rewrites some IPv4 spellings, such as
`127.1`, to `127.0.0.1`. How a CONNECT or SOCKS host arrives was not measured, so another
spelling of a listed address there is refused rather than matched.

### What srt refuses before it asks

These refusals leave no entry. Read from srt 0.0.83's code (`dist/sandbox/http-proxy.js`,
`dist/sandbox/socks-proxy.js` and `filterNetworkRequest` in `dist/sandbox/sandbox-manager.js`):

- A request with no valid proxy credentials: 407 on the HTTP side, a failed login on SOCKS.
  Only the sandboxed command is given them.
- A CONNECT whose target does not parse as `host:port`: 400.
- A plain-HTTP request whose target is not an absolute URL, such as origin-form or
  `OPTIONS *`: 500. A destination host that is not plain ASCII: 400 (PM-55 measured both).
- A host srt calls malformed, such as one holding a control character, refused inside its
  filter before the lists are read.
- A SOCKS client that offers no login: refused with the generic reply.

What srt does after the decider allows, such as dialling and relaying, is not recorded either.

The real-srt tests in `test_decider.py` run a client inside srt against one allowed host,
one denied host and one unlisted host over plain HTTP, and the allowed and denied hosts over
CONNECT and SOCKS, and check one entry per request with its verdict. The escape battery in `check_srt.py` still runs srt's
own command line, not `sandbox.mjs`.
