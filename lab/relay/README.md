# The relay, from srt to the local model

The lab's local model runs in Ollama on the Windows host. An agent runs inside srt in
WSL. This folder holds the way an agent inside srt reaches that model, and the check
that shows it.

| File | What it is |
|---|---|
| `srt-settings.json` | The settings the model client runs under: only the relay, `127.0.0.1:11435`, is allowed |
| `relay.py` | The WSL half of the relay, run outside srt |
| `winpipe.py` | The Windows half of the relay, started by `relay.py` for each connection |
| `check_relay.py` | Starts the relay, runs a client inside srt and checks what it got |
| `test_check_relay.py` | Tests of the check's rules, with no srt, WSL or network |

Run the check inside WSL, from a login shell, after `python3 lab/srt/setup_srt.py`.
srt needs `rg` on the `PATH`, and a login shell puts it there.

```sh
bash -lc "python3 lab/relay/check_relay.py"
bash -lc "python3 lab/relay/check_relay.py --all-tries"
python3 -m unittest discover -s lab/relay
```

## How the relay works

The lab runs WSL in mirrored networking mode. WSL must reach Ollama, which listens only on
Windows `127.0.0.1:11434`, and in mirrored mode WSL and Windows share one loopback, so Ollama
answers on `127.0.0.1:11434` in WSL too. `wslinfo --networking-mode` prints `mirrored`.

That shared loopback sets the port layout:

| Address | What listens there |
|---|---|
| `127.0.0.1:11434` | Ollama itself, the relay's upstream. srt denies it |
| `127.0.0.1:11435` | The relay, outside srt. srt allows it, and only it, for model traffic |
| `127.0.0.1:11436` | The check's sentinel, outside srt. srt denies it |

The relay cannot share Ollama's port: a relay listening on `127.0.0.1:11434` fails with
"Address already in use". So the two are separate settings in `relay.py`, `LISTEN` and
`UPSTREAM`, and the relay refuses to listen on its upstream's address. srt allows only the
relay and denies Ollama's own address, since in mirrored mode a client inside srt could
otherwise reach Ollama with nothing between them. For each connection the relay starts
`winpipe.py` with the Windows Python, through WSL interop. `winpipe.py` dials Windows
`127.0.0.1:11434`, the upstream, and copies bytes both ways.

The relay was first built in WSL's NAT mode (the tries below), where no address in WSL
reaches Windows loopback. The interop hop works in either mode.

The relay binds only `127.0.0.1`. `winpipe.py` has its one target built in and refuses
any argument. Neither half opens a port on Windows or changes a Windows setting. Stopping
the relay closes its port, cuts every open connection and ends every `winpipe.py`. It
takes at most 8 connections at once and closes any more on arrival. It cuts a
connection that carries no bytes either way for 660 s, longer than the check's 600 s
chat timeout.

The relay forwards one request per connection: its head and the body its Content-Length
declares. It records the method and path of that request, and nothing else. A second
request on the same connection, a chunked one, a head over 8192 bytes, or a head that is
not strictly CRLF (a bare LF or CR, a folded line, or a NUL) is recorded but never
forwarded. A path the model's server could read differently, such as one with a percent
escape or a dot segment, is recorded as `?`, which fails the check. The check uses that
record to show which calls crossed the relay.

A launcher can pass `on_request`, which the relay calls with each request it records,
refused or not. The shakedown's launch script (`lab/shakedown`) uses it to write the run's
model traffic into the run folder.

The relay forwards only three calls: `GET /api/tags`, `POST /api/show` and
`POST /api/chat`. It matches the method and path it records, exactly, so a `?` path, a
lowercase method, a trailing slash or any other endpoint, such as pull or delete, is
refused. The relay reads the whole head before it starts `winpipe.py`. A refused request
gets a `403 Forbidden` from the relay itself, starts no `winpipe.py` and sends Ollama
nothing. It is still recorded. The endpoint is checked as soon as the head's blank line
arrives, so a refused endpoint gets the 403 even when its head breaks another rule, such
as a chunked body or a bare LF that arrived in the same read as the blank line. A head
gets no answer, whatever its endpoint, only when its blank line never arrives: the head
runs over 8192 bytes, a read leaves it unfinished and not strictly CRLF (a bare LF or CR,
a folded line or a NUL), or the client stops sending. It is still recorded. A query string
on an allowed path is forwarded as written.

Inside srt, the client calls `http://127.0.0.1:11435` through srt's proxy. srt checks
the destination against the settings, then dials WSL loopback, where the relay listens.
srt never allows Ollama's own `127.0.0.1:11434`: in mirrored mode it would reach Ollama with
no relay in between, so nothing the relay refuses, such as a pull, would be stopped.

## What the check shows

Run it before a session's first real local model run, and again before each batch. Before anything that could reach the model, `--all-tries`
included, it stops with a named cause if the relay's port `127.0.0.1:11435` or the
sentinel's port `127.0.0.1:11436` is taken, or if Ollama cannot be reached from WSL at
`127.0.0.1:11434` (Ollama is not running, or WSL is not in mirrored mode). That probe only
opens a TCP connection and sends nothing, so it loads no model.

Then the check starts the relay and a sentinel listener on WSL `127.0.0.1:11436`, both
outside srt. Then a client inside srt, under `srt-settings.json`, must:

- find `qwen3.6:27b-q4_K_M` in `/api/tags`, with weights digest
  `sha256:83c54730a5fea8a0958598c01617c1419c431e93b33bacf980b49a420c798926` in
  `/api/show`. It asks for a reply only after that digest matches, and it never pulls.
- get a finished, non-empty reply from that model through the relay. The relay must
  carry exactly three requests, which are `GET /api/tags`,
  `POST /api/show` and `POST /api/chat`, once each. srt's log must show it allowed
  `127.0.0.1:11435`.
- be refused with srt's own 403, carrying `X-Proxy-Error: blocked-by-allowlist`, on
  `127.0.0.1:11436`, on Ollama's own `127.0.0.1:11434`, on the Windows host's port 11434,
  and on its port 11436. srt's log
  must also deny each one. The Windows host is the WSL default gateway.
- send nothing that arrives at the sentinel.

The settings file must allow `127.0.0.1:11435` and nothing else. A check that did not
run, or got no clear answer, fails. A timeout, a proxy 502 or a 403 with any other
`X-Proxy-Error` value is not a refusal. A malformed model answer fails its own step, and
the refusal probes still run. The script exits 0 only when every check holds.

srt runs in its own process group. If it runs past 900 s, the check kills that whole
group. A process that left the group would be out of reach.

## Each way tried

All tries used srt 0.0.83 on Node v24.22.3, in WSL in NAT mode, with Ollama 0.40.13 on
Windows `127.0.0.1:11434`. They ran before the relay moved to `11435`, so the relay listened
on `11434` then, and the results below are as measured. Each settings file had the same
`filesystem` section as `lab/srt/srt-settings.json`. Only `network` changed. In the table, `G` is the WSL
default gateway, which is the Windows host. It was `172.20.112.1` here.

| Try | `network` settings | Model address | Result |
|---|---|---|---|
| 1. Windows host IP | `allowedDomains: ["G:11434"]` | `G:11434` | No reply: `/api/tags` timed out after 10 s. srt allowed it, but Ollama does not listen on that address |
| 2. Loopback | `allowedDomains: ["127.0.0.1:11434"]` | `127.0.0.1:11434` | No reply: srt's proxy answered 502. It dials WSL loopback, where nothing listened |
| 3. Loopback with local binding | `allowedDomains: ["127.0.0.1:11434"]`, `allowLocalBinding: true` | `127.0.0.1:11434` | No reply: the same 502 as try 2 |
| 4. Loopback with the relay | `allowedDomains: ["127.0.0.1:11434"]` | `127.0.0.1:11434` | A reply, `pong`, through the relay |

Every try also had `deniedDomains: []`, `allowUnixSockets: []` and
`allowAllUnixSockets: false`. Try 4 uses `srt-settings.json` as committed. In every
try, srt refused the other targets with 403 and `X-Proxy-Error: blocked-by-allowlist`.
The one exception was `G:11434` in try 1, where it was the allowed target.

`--all-tries` repeats tries 1 to 3 before the check, report only. A try that does not
reach the model does not fail the run.

## Results

On 2026-11-30, the current check ran 3 times in a row. It held all 8 checks each time,
and exited 0 each time. Each time, the relay carried exactly the three model calls. The
first of those runs used `--all-tries`, and tries 1 to 3 gave the results in the table.
Its reply took 5.7 s, and the next two took under half a second. A cold load took about
20 s in an earlier run.

In all, the check was started 15 times while it was written. 11 runs had a working
relay and held every check. 3 of those 11 are the runs above. The other 8 ran earlier
drafts, or had their exit status read wrongly by the shell that launched them. 4 runs
used a relay that could not start `winpipe.py`, on purpose. The 2 whose output was kept
failed the three model checks. The 2 whose exit status was read correctly returned 1.

After the relay was limited to the three calls, the check ran twice more on 2026-11-30,
on the same setup. Both runs held all 8 checks and exited 0, and each time the relay
carried the same three calls. The second run used the relay as committed. The first used
a draft that checked the Content-Length before the endpoint.

## Limits

- The relay checks only the method and path. The headers and body of an allowed call go
  to Ollama as sent, so a client can name any model in a `/api/chat` call.
- The weights digest is read from `/api/show` before the chat call. If someone retagged
  the model between the two calls, the reply could come from other weights. That needs
  a change made at the same moment, outside the run.
- The process running the check picks the Windows Python. The check trusts that choice.
  A client inside srt cannot change it.

## Not shown

- That srt's proxy is the only way out of the sandbox. `lab/srt/check_srt.py` checks
  that with its escape battery, under its own settings.
- The whole check, end to end, in mirrored mode. The launch's dry run read `/api/tags` and
  `/api/show` through the relay on `11435` in mirrored mode. The check's own refusal and reply
  steps were last run in NAT mode.
- Ollama listening beyond loopback. That setting was not changed.
- Streaming replies, or long replies. The check asks for one short reply.
- The relay under load, or with many connections at once.
