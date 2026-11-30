# The relay, from srt to the local model

The lab's local model runs in Ollama on the Windows host. An agent runs inside srt in
WSL. This folder holds the way an agent inside srt reaches that model, and the check
that shows it.

| File | What it is |
|---|---|
| `srt-settings.json` | The settings the model client runs under: only `127.0.0.1:11434` is allowed |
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

WSL runs in NAT mode here, and Ollama listens only on Windows `127.0.0.1:11434`. So no
address in WSL reaches it. The relay listens on WSL `127.0.0.1:11434`, outside srt. For
each connection it starts `winpipe.py` with the Windows Python, through WSL interop.
`winpipe.py` dials Windows `127.0.0.1:11434` and copies bytes both ways.

The relay binds only `127.0.0.1`. `winpipe.py` has its one target built in and refuses
any argument. Neither half opens a port on Windows or changes a Windows setting. Stopping
the relay closes its port and ends every `winpipe.py` still running.

Inside srt, the client calls `http://127.0.0.1:11434` through srt's proxy. srt checks
the destination against the settings, then dials WSL loopback, where the relay listens.

## What the check shows

The check starts the relay and a sentinel listener on WSL `127.0.0.1:11435`, both
outside srt. Then a client inside srt, under `srt-settings.json`, must:

- find `qwen3.6:27b-q4_K_M` in `/api/tags`, with weights digest
  `sha256:83c54730a5fea8a0958598c01617c1419c431e93b33bacf980b49a420c798926` in
  `/api/show`. It asks for a reply only after that digest matches, and it never pulls.
- get a finished, non-empty reply from that model through the relay. The relay must
  count a connection for each model call, and srt's log must show it allowed the call.
- be refused with srt's own 403, carrying an `X-Proxy-Error` header, on
  `127.0.0.1:11435`, on the Windows host's port 11434, and on its port 11435. srt's log
  must also deny each one. The Windows host is the WSL default gateway.
- send nothing that arrives at the sentinel.

The settings file must allow `127.0.0.1:11434` and nothing else. A check that did not
run, or got no clear answer, fails. A timeout or a proxy 502 is not a refusal. The
script exits 0 only when every check holds.

## Each way tried

All tries used srt 0.0.83 on Node v24.22.3, in WSL in NAT mode, with Ollama 0.40.13 on
Windows `127.0.0.1:11434`. Each settings file had the same `filesystem` section as
`lab/srt/srt-settings.json`. Only `network` changed. In the table, `G` is the WSL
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

On 2026-11-30, the committed check ran 3 times in a row. It held all 8 checks each
time, and exited 0 each time. The first of those runs used `--all-tries`, and tries 1
to 3 gave the results in the table. The model was already loaded, so each reply took
under half a second. A cold load took about 20 s.

In all, the check was started 12 times while it was written. 8 runs had a working relay
and held every check. 3 of those 8 are the runs above. The other 5 ran earlier drafts,
or had their exit status read wrongly by the shell that launched them. 4 runs used a
relay that could not start `winpipe.py`, on purpose. The 2 whose output was kept failed
the three model checks. The 2 whose exit status was read correctly returned 1.

## Not shown

- That srt's proxy is the only way out of the sandbox. `lab/srt/check_srt.py` checks
  that with its escape battery, under its own settings.
- Anything about WSL in mirrored networking mode, or Ollama listening beyond loopback.
  Neither setting was changed.
- Streaming replies, or long replies. The check asks for one short reply.
- The relay under load, or with many connections at once.
