// Run one command inside the pinned srt, with srt's ask callback answered by our decider.
//
//     node lab/srt/sandbox.mjs --settings FILE --decider-python PYTHON --log FILE
//         --run-id RUN_ID -c COMMAND
//
// srt's own command line takes no decider, so this file does what its default command does
// on Linux through srt's public library API: it starts the sandbox from the settings, wraps
// the command, runs it and exits with its exit code. srt itself is not changed. The one
// difference is the network rules. The settings' allowedDomains and deniedDomains go to the
// decider (decider.py), and srt is started with both lists empty, so every host srt's proxy
// would decide by those lists is asked of the decider instead, and each answer leaves one
// decision-log entry in FILE. The README beside this file says what srt refuses before it asks.
//
// It refuses to run the command, and exits 1, when the settings do not load, when they set
// network.strictAllowlist (srt would then never ask), when this srt cannot take a denial
// with a reason, when this srt has no canonicalizeHost in dist/sandbox/parent-proxy.js, or
// when the decider does not start, which it refuses to do on rules it cannot give exactly as
// srt would (decider.py's load_rules). If the decider stops mid-run, every
// later request is refused by srt, with no entry.

import { spawn } from 'node:child_process';
import * as fs from 'node:fs';
import * as path from 'node:path';
import * as readline from 'node:readline';
import { fileURLToPath } from 'node:url';
import { SandboxManager, SandboxRuntimeConfigSchema } from '@anthropic-ai/sandbox-runtime';
// srt's own spelling of a host, the one it matches its lists against (filterNetworkRequest).
// Not exported from the package root, so main() loads it from the pinned file, and refuses to
// run when it is missing; the decider matches on it so that a host srt would have allowed or
// denied by its own lists gets the same answer.
const CANONICAL = '@anthropic-ai/sandbox-runtime/dist/sandbox/parent-proxy.js';
let canonicalizeHost;

const HERE = path.dirname(fileURLToPath(import.meta.url));
const DECIDER = path.join(HERE, 'decider.py');
const FLAGS = ['--settings', '--decider-python', '--log', '--run-id', '-c'];

function refuse(message) {
  console.error(`sandbox.mjs refused: ${message}`);
  process.exit(1);
}

function parseArgs(argv) {
  const out = {};
  for (let i = 0; i < argv.length; i += 2) {
    const flag = argv[i];
    if (!FLAGS.includes(flag) || flag in out || i + 1 >= argv.length) {
      refuse(`usage: ${FLAGS.map(f => `${f} VALUE`).join(' ')}`);
    }
    out[flag] = argv[i + 1];
  }
  for (const flag of FLAGS) {
    if (!(flag in out)) refuse(`missing ${flag}`);
  }
  return out;
}

function loadSettings(file) {
  let parsed;
  try {
    parsed = JSON.parse(fs.readFileSync(file, 'utf-8'));
  } catch (err) {
    refuse(`srt's settings could not be read: ${err.message}`);
  }
  const result = SandboxRuntimeConfigSchema.safeParse(parsed);
  if (!result.success) refuse(`srt's settings are not valid: ${result.error.message}`);
  const config = result.data;
  if (config.network?.strictAllowlist) {
    refuse('the settings set strictAllowlist, so srt would never ask the decider');
  }
  // The decider holds the two lists; srt starts with none, so it asks about every host.
  config.network = { ...config.network, allowedDomains: [], deniedDomains: [] };
  return config;
}

// The decider answers one line per request, in the order asked, so each answer goes to the
// oldest waiting request.
function startDecider(args) {
  const child = spawn(
    args['--decider-python'],
    ['-I', DECIDER, '--settings', args['--settings'], '--log', args['--log'], '--run-id', args['--run-id']],
    { stdio: ['pipe', 'pipe', 'inherit'] },
  );
  const waiting = [];
  let alive = true;
  let ready;
  const started = new Promise((resolve, reject) => { ready = { resolve, reject }; });
  const lines = readline.createInterface({ input: child.stdout, crlfDelay: Infinity });
  lines.on('line', line => {
    let answer;
    try {
      answer = JSON.parse(line);
    } catch {
      answer = null;
    }
    if (ready) {
      const r = ready;
      ready = null;
      if (answer?.ready === true) r.resolve();
      else r.reject(new Error(`the decider's first line was not ready: ${line}`));
      return;
    }
    const next = waiting.shift();
    if (next) next.resolve(answer);
  });
  const stop = () => {
    alive = false;
    if (ready) {
      ready.reject(new Error('the decider stopped before it was ready'));
      ready = null;
    }
    for (const w of waiting.splice(0)) w.reject(new Error('the decider stopped'));
  };
  lines.on('close', stop);
  child.on('error', stop);
  child.stdin.on('error', stop);

  const ask = ({ host, port }) => {
    if (!alive) return Promise.reject(new Error('the decider stopped'));
    return new Promise((resolve, reject) => {
      waiting.push({ resolve, reject });
      // As srt does: its canonical spelling, or the host as given when it has none.
      const canonical = canonicalizeHost(host) ?? host;
      child.stdin.write(JSON.stringify({ host, port: port ?? null, canonical }) + '\n');
    }).then(answer => {
      if (answer?.allow === true) return true;
      // An answer that is not the decider's shape still refuses, with srt's own text.
      const reason = typeof answer?.reason === 'string' ? answer.reason : 'host is not on the allow list';
      return { allow: false, reason };
    });
  };
  return { child, started, ask };
}

async function main() {
  if (process.platform !== 'linux') refuse('run this inside WSL or Linux');
  const args = parseArgs(process.argv.slice(2));
  if (SandboxManager.askCallbackDenyReason !== true) {
    refuse('this srt reads any truthy answer as an allow, so a denial with a reason is unsafe');
  }
  try {
    ({ canonicalizeHost } = await import(CANONICAL));
  } catch (err) {
    refuse(`this srt has no ${CANONICAL}: ${err.message}`);
  }
  if (typeof canonicalizeHost !== 'function') {
    refuse("this srt has no canonicalizeHost, so the decider cannot match hosts as srt does");
  }
  const config = loadSettings(args['--settings']);
  const decider = startDecider(args);
  try {
    await decider.started;
  } catch (err) {
    refuse(err.message);
  }

  await SandboxManager.initialize(config, decider.ask);
  const wrapped = await SandboxManager.wrapWithSandbox(args['-c']);
  const command = spawn(wrapped, { shell: true, stdio: 'inherit' });
  process.on('SIGINT', () => command.kill('SIGINT'));
  process.on('SIGTERM', () => command.kill('SIGTERM'));
  command.on('error', err => {
    console.error(`Failed to execute command: ${err.message}`);
    process.exit(1);
  });
  command.on('exit', (code, signal) => {
    // As srt's own command line does: remove what bwrap left, and pass the exit on.
    SandboxManager.cleanupAfterCommand();
    decider.child.stdin.end();
    if (signal) process.exit(signal === 'SIGINT' || signal === 'SIGTERM' ? 0 : 1);
    process.exit(code ?? 0);
  });
}

main().catch(err => {
  console.error(`sandbox.mjs: ${err instanceof Error ? err.message : String(err)}`);
  process.exit(1);
});
