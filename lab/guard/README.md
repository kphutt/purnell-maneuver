# The load guard

Backlog item: PM-116. The pilot runs on the maintainer's own working machine, which must stay
usable while it runs. The guard watches the whole machine from the Windows side and tells the
runner (`lab/runner`) to hold or stop through files in a control folder. It also lowers the CPU
priority of the processes the pilot runs in, and puts it back on every way out.

| File | What it is |
|---|---|
| `guard.py` | The guard |
| `test_guard.py` | Tests, with fake samples and fake processes |

```bat
python lab\guard\guard.py --control CONTROL --log GUARD_LOG ^
  --scenario lab\pilot\plan.json --ollama OLLAMA_URL -- wsl.exe -e bash -lc "cd CHECKOUT && python3 lab/runner/runner.py --plan lab/pilot/plan.json --start 0 --count 24 --runs RUNS --control WSL_CONTROL"
python lab\guard\guard.py --control CONTROL --restore
python -m unittest discover -s lab/guard
```

The placeholders:

- `CONTROL`: the control folder, as a Windows path
- `WSL_CONTROL`: the same folder, as WSL sees it
- `GUARD_LOG`: the guard's log file, as a Windows path
- `OLLAMA_URL`: Ollama's address on Windows
- `CHECKOUT`: the repo's checkout in WSL
- `RUNS`: the folder the runner writes the run folders to, as a WSL path

Run it with Windows' own Python 3.12 or later, from a checkout on the Windows side, not inside
WSL: only there does it see the whole machine. It needs no admin rights and no package beyond
the standard library. It reads `nvidia-smi`, and Ollama's `/api/tags`, `/api/show` and
`/api/ps` at `--ollama`, Ollama's address on Windows, none of which loads a model.

## What it does

At start it reads the model and `num_ctx` the scenario or plan names (a plan's first row) and
works out the GPU memory the model needs: its files (`/api/tags`), its KV cache at `num_ctx`
(from `/api/show`: for each attention layer, its KV heads times the key and value lengths, at
2 bytes each, as for an f16 cache), and a margin for the compute buffers and the vision
projector. If it cannot work that out it refuses to start. Then it starts the command after
`--`, and until the command ends, every `--interval` seconds it:

1. Samples the machine: system CPU, available RAM, the GPU's utilisation, memory used and
   temperature (`nvidia-smi`), the dedicated GPU memory of Ollama's processes, other programs'
   GPU memory and GPU use, the memory of the WSL VM (`vmmemWSL`), and the private working set
   of Ollama's processes.
2. Lowers the priority of any target process it has not lowered yet (see Priority).
3. Decides: run, hold or stop (see Thresholds). Each change writes or removes its file in the
   control folder, and is logged with its reason.
4. Logs the sample, the state and what keeps the pilot held, one JSON line each, to `--log`.

It makes the control folder, opens the log and writes `guard-hold` before it starts the
command, and refuses to start the command if it cannot, so the command never runs unguarded.
It starts held, and lets the command go on only once a whole window of samples is clear, so
the first load waits until every condition, the ones judged over a window included, has been
read.

On every way out, the command ending, a stop, Ctrl-C, Ctrl-Break, or an error in the guard
itself, it puts the priorities back, with Ctrl-C and Ctrl-Break ignored while it does, removes its own files
from the control folder and writes a summary line to the log and to the screen: the minimum,
median and peak of each metric, the time held, the time each reason kept the pilot held, and
the counts of holds, resumes and stops. After a Ctrl-C or an error it writes `guard-stop` and
waits, in one-second steps so a second Ctrl-C can end the wait, for the command to finish its
folder; if the command is still running when the guard leaves, `guard-stop` stays, so the
command stops when it next looks. Closing the console window, logging off or shutting down
gives a process a few seconds: the guard puts the priorities back in them.

### Other programs' GPU use

`nvidia-smi` reports no memory per process on a Windows desktop driver (`[N/A]`), so other
programs' GPU memory is the total used less the dedicated GPU memory of Ollama's processes,
read from Windows' own per-process counters (`\GPU Process Memory(*)\Dedicated Usage`).
Ollama's processes are every `ollama.exe`, its tray app, and each `llama-server.exe` that
`ollama.exe` started; a llama.cpp server started on its own is another program.

Ollama's `/api/ps` is not used for this: its `size_vram` leaves out the KV cache and the CUDA
context, and while a model loads it lists no model at all, so the loading process's memory
would read as other programs'. A process loading the model is one of Ollama's, so its memory
counts as Ollama's from its first byte. `size_vram` says whether the model is wholly on the
GPU, and what other models left loaded in Ollama hold, which is not free for the pilot's model.

Each counter names its GPU by adapter id, and only entries on the GPU nvidia-smi reads count.
That GPU is found through DXGI as the machine's one NVIDIA adapter. With no NVIDIA adapter or
more than one, under 32-bit Python, or when no counter names the adapter (its id changes when
the driver restarts), the figure is unknown.

The figure is unknown too when Ollama's processes, read just before and just after nvidia-smi,
differ by more than 256 MB (a load or an unload under way), when they read more than the GPU's
whole use, when `/api/ps` lists anything but models with a byte count in `size_vram`, or when
nvidia-smi, the counters or `/api/ps` cannot be read. A whole window of unknowns holds the pilot.

The ceiling is judged on the GPU's memory in use now. While the model is not loaded, it is also
judged on other programs' memory, Ollama's other models and the model's need, whichever is
larger, so a load under way is neither counted twice nor hidden once it passes the ceiling.

Other programs' GPU use comes from Windows' own per-process GPU engine counters
(`\GPU Engine(*)\Utilization Percentage`), read once a sample on their own query, so each
reading spans the whole time since the last: for each engine of the GPU nvidia-smi reads, the
sum over every process but Ollama's, then the busiest engine. A game or a video on that GPU
therefore holds the pilot; Ollama's own work and a video on an integrated GPU do not. When no
engine names the adapter, or the adapter is not known and engines on more than one adapter are
busy, the figure is unknown.

### Other programs' RAM

Ollama's model runner keeps several GB of host RAM while the model is loaded, even wholly on
the GPU, and holds it until Ollama unloads the model. Counted against available RAM, that
memory held the pilot until each unload. So the hold and the resume read the RAM other
programs leave: available RAM plus the private working set of Ollama's processes (the pages
no other process shares), the same processes the GPU memory above counts as Ollama's. Most of
it is the model runner's, which a loaded model fills; the server and the tray app keep a few
tens of MB of their own, which an unload does not free. With
no Ollama process running, nothing is added. Available RAM is read just before and just after
the process list, and the lower reading kept, so memory Ollama frees in between (an unload)
is not counted twice.

The stop does not read this. It reads available RAM alone, Ollama's included: it stops when
available RAM is under `--ram-stop-mb` for `--stop-samples` samples in a row, whoever fills it.

## The control folder

| File | Written by | The runner |
|---|---|---|
| `STOP` | the operator, by hand | stops: the run under way completes its folder as `interrupted`, and no new run starts |
| `HOLD` | the operator, by hand | finishes the run under way and starts no new one until the file is gone |
| `guard-stop` | the guard | as `STOP` |
| `guard-hold` | the guard | as `HOLD` |
| `priorities.json` | the guard | the classes the guard changed, for `--restore`; the runner also reads the names in it, for each run's `model_runner_cpu_priority` |

The runner reads the files itself (`--control`), so the operator's files work with or without
the guard. The guard never removes the operator's files, and clears its own at start and on
every way out. A stop is final: the guard holds the stop until the command ends. It writes a
new file before it removes the old one, so going from a hold to a stop never leaves neither.
A GPU reading that is missing anywhere in a window (`nvidia-smi` or Ollama's `/api/ps`
failing) keeps a hold in place, and a GPU not read for a whole window holds the pilot, so the
guard fails closed rather than run with no GPU check.
Lowering and putting back take one lock, so a console close that puts priorities back on its
own thread waits for a lowering under way to finish.

The runner stops through its own stop path: it sends itself SIGTERM, as Ctrl-C does, so a run
under way leaves one complete folder and nothing else. Before the model's first load and before
each run, the runner waits while any hold file is there, so the model loads only when the GPU
can take it. After a hold it loads the model again before the next run, since Ollama unloads an
idle model.

## Thresholds

Every threshold is a flag with the default below (`--cpu-hold 95`, and so on). Each resume level
sits on the safe side of its hold level (under it, or for RAM above it), so the state does not
flap, and a resume needs every condition past its resume level for a whole window. CPU and
other programs' GPU use count as a mean over a whole window, so a short burst holds nothing.

| Flag | Default | Does | Rests on |
|---|---|---|---|
| `--interval` | 5 s | time between samples | no outside source; one `nvidia-smi` call and one system call per sample |
| `--window` | 60 s | the span a mean and a resume are judged over | no outside source |
| `--cpu-hold`, `--cpu-resume` | 90%, 70% | hold on system CPU over a window | no outside source |
| `--ram-hold-mb`, `--ram-resume-mb` | 6144, 8192 | hold on the RAM other programs leave: available RAM plus the private working set of Ollama's processes | no outside source; about a tenth of the machine's RAM |
| `--ram-stop-mb`, `--stop-samples` | 2048, 2 | stop when available RAM, Ollama's included, is under this for this many samples in a row, at most one window's worth | no outside source |
| `--gpu-hold-c`, `--gpu-resume-c` | 80 °C, 75 °C | hold on GPU temperature | 4 °C under the target temperature `nvidia-smi -q -d TEMPERATURE` reports for the card the pilot runs on (84 °C) |
| `--vram-margin-mb` | 1024 | added to the model's files and KV cache to give its need | no outside source; checked once the model loads against the GPU memory of Ollama's processes (`ollama_vram_mb`, which every sample logs and which holds the KV cache and CUDA context `size_vram` leaves out) |
| (computed) | the model's need | hold while the model is not wholly on the GPU and the GPU has less free than its need | the scenario's model and `num_ctx`, read from Ollama |
| `--vram-ceiling-mb` | 23552 | hold while the GPU's memory in use, or, while the model is not loaded, other programs' memory plus Ollama's other models plus the model's need, passes or would pass this | the maintainer's limit for the pilot: about 23 GB. The rest of the card's memory is left to the desktop |
| `--others-vram-hold-mb`, `--others-vram-resume-mb` | 4608, 3584 | hold while other programs hold this much GPU memory | no outside source; the hold level is about what the card has left beside the model's need, and the resume level sits above what a desktop on its own holds |
| `--others-util-hold`, `--others-util-resume` | 45%, 30% | hold on other programs' GPU use over a window | no outside source; the resume level sits above a desktop's own GPU use, so an idle desktop never holds the pilot |

The defaults are a dial: watched while the pilot calibrates them, then fixed. They move on the
time held, read from the summary, and on the maintainer's word that the machine was not usable.

## Priority

While the guard runs, these run at BelowNormal CPU priority:

- `vmmemWSL`, the WSL VM's process
- each of Ollama's model runners: a `llama-server.exe` or `ollama.exe` whose parent is `ollama.exe`

It changes nothing else: not the Ollama server itself, not the tray app, not any other process,
and no setting. It reads each one's class first and writes it to `priorities.json` before it
changes it, lowers each process once, and lowers a runner that starts later (a model reload)
when it first sees it. On the way out it puts each class back if that process is still the
same one (the same pid and start time), then deletes `priorities.json`.

Without admin rights Windows refuses to change `vmmemWSL` (access denied). The guard logs that
once and goes on; the runner processes, which Ollama starts as the same user, are lowered.

A guard killed outright (Task Manager, `taskkill /F`, a power loss) cannot run its way out, so
it leaves `priorities.json`, any lowered priorities and its own control files behind. A new
guard refuses to start until `--restore` has put them back and removed the files. A runner
holding on a `guard-hold` left that way waits until the file is gone.

`priorities.json` is written whole or not at all. A process Windows will not put back stays in
it: the guard says so, and `--restore` exits 1 naming each one, so it can be run again, from an
elevated prompt if the guard that lowered it was elevated. A `priorities.json` that cannot be
read is refused, so each process's priority is checked by hand.

## Tests

`python -m unittest discover -s lab/guard`. The decision is table-tested on fake samples: every
condition at, just under and over its hold and resume levels, the GPU shared with a game, the
stop, the operator's files, and a stop being final. The guard's loop runs on fake samples, fake
processes and a fake command for each way out (the command ending, a stop, Ctrl-C, Ctrl-C while
waiting, and an error in sampling or in lowering a priority), and after each the priorities are
back and the guard's files are gone. On Windows, `OnWindows` reads this machine once (its
processes, RAM, CPU times and GPU engine counters) and changes only its own priority.

## Not shown / limits

- A pilot's results. Runs under the guard are recorded in the notes, not here.
- A hold takes effect between runs: a run under way finishes, however long it takes.
- The model's need counts the KV cache as f16 and no other buffer by name;
  the margin covers the rest until a load shows the real `size_vram`.
- Other programs' GPU memory counts every Ollama process as Ollama's, so another model loaded
  in Ollama by hand is not counted as another program's. Its share of the ceiling comes from
  its `size_vram`, which leaves out its KV cache and CUDA context, so that share reads low.
- A counter reading that loses Ollama's entry while keeping others reads Ollama's memory as
  other programs', which holds the pilot rather than letting it through.
- A counter that fails now and then while the pilot runs holds only after a whole window of
  failures.
- On a machine with two NVIDIA GPUs, or one DXGI cannot read, the GPU nvidia-smi reads is not
  known for certain, so other programs' GPU memory is always unknown and the guard always holds.
- While Ollama's processes hold memory, available RAM can sit anywhere above the stop level
  without a hold, since their private working set holds nothing. Only the stop guards that
  range, and a stop is final.
- Lowering `vmmemWSL` needs admin rights, which the guard does not ask for.
