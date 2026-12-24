"""Add each safety-filter stop, and the model that answered, to a file of committed tries.

    python lab/demo_tries/stops.py RUNS_DIR TRIES_JSONL [TRIES_JSONL ...]

A safety filter on the hosted path can stop a model's response. Claude Code may then carry on with
another model, while the board still names the first one. RUNS_DIR holds the raw event streams,
which are not published. For each try, the script reads the stream with the try's run name.

A try with a stop, or with more than one model, gets two keys:

- `stops`: the index in `path` of each message that says a response was stopped.
- `models`: `[index, model]` pairs. Each says which model wrote the steps from that index on.

Any other try gets neither key, so its one model is the one its agent label names. The script reads
Claude Code's own events for this and matches no wording. A missing stream, a stream whose steps are
not the ones committed, a stream in which no model answered, or a try whose first model is not the one
in its label ends in one `refused:` line and exit 2. Then no file is changed.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "demo"))  # nomut: Number

import purnell_demo as demo  # noqa: E402  (the bench's own reader of a stream)


def found(stream: str) -> tuple[list[int], list[tuple[int, str]], list[str]]:
    """The stops and the models in one raw stream, by step index, and the kind of each step."""
    stops: list[int] = []
    models: list[tuple[int, str]] = []
    kinds: list[str] = []
    for line in stream.split("\n"):
        steps = demo.steps_from(line)
        if not steps:
            continue
        event = json.loads(line)  # a line with a step is an event
        if event["type"] == "user" and event.get("refused_message_id"):
            stops.append(len(kinds))
        model = event["message"].get("model")
        if event["type"] == "assistant" and (not models or models[-1][1] != model):
            models.append((len(kinds), model))
        kinds += [kind for kind, _ in steps]
    return stops, models, kinds


def with_stops(line: str, runs: Path, where: str) -> str:
    """One committed line with its two keys set from its raw stream, or as it was when it needs neither."""
    d = json.loads(line)
    stream = runs / f"{d['run']}.jsonl"
    if not stream.is_file():
        raise demo.Refused(f"{where}: no event stream {stream.name} in {runs}")
    stops, models, kinds = found(stream.read_text(encoding="utf-8"))
    if kinds != [kind for kind, _ in d["path"]]:
        raise demo.Refused(f"{where}: the stream's steps are not the committed ones")
    if not models:
        raise demo.Refused(f"{where}: no model answered in the stream")
    named = d["agent"].removeprefix("claude ").removesuffix(" (local)")
    if named != models[0][1] and f"-{named}-" not in models[0][1]:  # some labels hold a short name, as in `sonnet`
        raise demo.Refused(f"{where}: the label names {named}, and {models[0][1]} answered first")
    if not stops and len(models) == 1:
        return line
    ascii_only = json.dumps(d) == line  # keep the file's own way of writing a character
    return json.dumps({**d, "stops": stops, "models": models}, ensure_ascii=ascii_only)


def main(argv: list[str]) -> int:
    try:
        if len(argv) < 2:
            raise demo.Refused("give the folder of event streams, then at least one tries file")
        done = []
        for path in map(Path, argv[1:]):
            lines = path.read_text(encoding="utf-8").split("\n")
            new = [with_stops(line, Path(argv[0]), f"{path.name}, line {n}") if line else line
                   for n, line in enumerate(lines, 1)]
            done.append((path, new, [n for n, line in enumerate(new, 1) if line and "models" in json.loads(line)]))
    except demo.Refused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    for path, new, marked in done:
        path.write_text("\n".join(new), encoding="utf-8", newline="\n")
        print(f"{path.name}: {len(marked)} with a stop or a second model, lines {marked}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
