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
