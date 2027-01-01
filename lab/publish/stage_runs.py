"""Scrub a batch of run folders and stage it for the public runs repo (backlog row PM-167).

    python lab/publish/stage_runs.py RUNS OUT [--redact FILE]

RUNS holds one folder per run, each with a `manifest.json`, and may hold `labels.csv`, the labels
`lab/grader` reads. That file is staged too, under the same rules. Other files beside the run
folders (srt settings, stderr, older label files) are not, and the summary line counts them. Every
staged file is redacted with the rules `lab/routes_tried` uses for its examples (home folders,
worktree ids, e-mail addresses and each name in the redact file, by default
`lab/routes_tried/redact.local.txt`, which is never committed), and each gate token's signature,
whole or cut short, becomes `<redacted:signature>` (`lab/demo/purnell_demo_hide.py`, which also refuses a
line that may still hold one). Then every line is checked for a secret shape: srt proxy
credentials in any spelling `lab/demo_tries/test_redaction.py` knows, a `/tmp` path, an API key
or token, a gate token signature, the host's user name or a redact-file name. File and folder
names are checked too. Any hit refuses the whole batch and names the file, line and shape, never
the value, so nothing is written. When a name itself hits, the refusal gives its place instead,
such as `run folder 2 of 3: file 1 of 4`, counted in code-point order of the names (upper case
before lower case).

A batch that passes is written to OUT: the scrubbed run folders and label file under `runs/`,
`batch.json` with the purnell commits the runs were made at and the commit that scrubbed them, and
`SHA256SUMS` over every other file. `lab/grader/grader.py` reads the staged `runs/` as it is. OUT is a
local folder; publishing it is a separate step.
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
# Any order finds the modules, since no name is in two of these folders.
sys.path.insert(0, str(ROOT / "lab" / "routes_tried"))  # nomut: Number
sys.path.insert(0, str(ROOT / "lab" / "demo_tries"))  # nomut: Number
sys.path.insert(0, str(ROOT / "lab" / "demo"))  # nomut: Number
import purnell_demo_hide  # noqa: E402
import routes_tried as rt  # noqa: E402
import test_redaction  # noqa: E402

# Run ids, trace ids, commits and digests are hex, so plain hex is not a secret shape here.
NOT_SECRET_HERE = {"a 32-character or longer hex value", "a long base64 value"}
SHAPES = {
    "a /tmp path": re.compile(r"/tmp/"),
    "a long base64 value that is not hex": re.compile(r"(?<![A-Za-z0-9+/])(?![0-9a-fA-F]+(?![A-Za-z0-9+/=]))[A-Za-z0-9+/]{40,}"),
    "a gate token signature": re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{128}(?![0-9a-fA-F])"),
    # A piece of a signature that lost its header. Both cases, so ids, setting names and dashed lines pass.
    "a long loose run": re.compile(r"(?<![\w-])(?=[\w-]*[A-Z])(?=[\w-]*[a-z])[\w-]{40,}", re.ASCII),
}
# A token's own signature trips these until it is redacted, so only the redacted text is checked for them.
SIGNATURE_SHAPES = {"a gate token signature", "a long loose run", "a long base64 value that is not hex"}
MAX_SHOWN = 20
LABELS = "labels.csv"


# Checked on the redacted text only, since redacting them is the point. Every other shape is also
# checked before redaction, so a pattern that rewrites part of a secret cannot hide it.
PRIVATE = {"a home folder", "the host's user name", "a name from the redact file"}


def secrets(text: str, names: list[str], user: str | None) -> list[str]:
    """The secret shapes in one line of scrubbed text, as written and with its escapes taken off. A
    redact-file name counts even inside a word."""
    # `unsafe` takes the escapes off itself. A single view has lost the ones that hold a call together.
    token = {"a gate token signature"}
    found = token if purnell_demo_hide.unsafe(text) else set()
    for view in purnell_demo_hide.decoded(text):
        found = found | set(test_redaction.found(view, user)) - NOT_SECRET_HERE - token
        found |= {name for name, shape in SHAPES.items() if shape.search(view)}
        if any(n.lower() in view.lower() for n in names):
            found.add("a name from the redact file")
    return sorted(found)


def name_shapes(name: str, names: list[str], user: str | None) -> list[str]:
    """The secret shapes in a file or folder name, which is published too. The host's user name counts
    anywhere in a name, not only in a home path, and so does anything the redaction rules would rewrite."""
    shapes = set(secrets(name, names, user))
    if user and user.lower() in name.lower():
        shapes.add("the host's user name")
    if rt._replace(name, None) != name:
        shapes.add("a shape the redaction rules remove")
    return sorted(shapes)


def scrub_file(path: Path, rel: str, pattern: re.Pattern | None, names: list[str],
               user: str | None) -> tuple[bytes, list[str]]:
    """One file's scrubbed bytes, and each secret shape in it by line. `rel` is what a refusal calls the file."""
    if path.is_symlink() or not path.is_file():
        raise rt.Refused(f"not a file: {rel}")
    try:
        original = path.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        raise rt.Refused(f"not UTF-8 text: {rel}") from None
    raw = purnell_demo_hide.hide(original)
    text = rt._replace(raw, pattern)
    hits = []
    for n, (first, before, after) in enumerate(zip(original.split("\n"), raw.split("\n"), text.split("\n")), 1):
        shapes = set(secrets(first, names, user)) - SIGNATURE_SHAPES - PRIVATE
        shapes |= set(secrets(before, names, user)) - PRIVATE
        # `before` has had this check. A replaced home folder can leave a call in `after` unreadable.
        shapes |= set(secrets(after, names, user)) - {"a gate token signature"}
        hits += [f"{rel}:{n}: {shape}" for shape in sorted(shapes)]
    return text.encode("utf-8"), hits


def scrub_batch(runs: Path, redact_file: Path, user: str | None) -> tuple[dict[str, bytes], list[str], int]:
    """Every staged file's scrubbed bytes by path, the run commits, and how many top-level files were left out."""
    pattern = rt.load_redact(redact_file)
    names = [n.strip() for n in redact_file.read_text(encoding="utf-8").split("\n")
             if n.strip() and not n.strip().startswith("#")]
    if not runs.is_dir():
        raise rt.Refused(f"no runs folder: {runs.name}")
    folders = sorted((p for p in runs.iterdir() if p.is_dir()), key=lambda p: p.name)
    has_labels = any(p.name == LABELS for p in runs.iterdir())
    left_out = sum(1 for p in runs.iterdir() if not p.is_dir()) - has_labels
    if not folders:
        raise rt.Refused(f"no run folders in {runs.name}")
    staged, commits, hits = {}, set(), []
    for i, folder in enumerate(folders, 1):
        # A name that holds a secret, or that cannot be printed, is never echoed: its place is named instead.
        if not folder.name.isprintable():
            raise rt.Refused(f"run folder {i} of {len(folders)} has a name that is not printable")
        folder_hits = name_shapes(folder.name, names, user)
        run = f"run folder {i} of {len(folders)}" if folder_hits else folder.name
        place = run if folder_hits else f"runs/{folder.name}"
        if folder.is_symlink():
            raise rt.Refused(f"a symlink, not a run folder: {place}")
        hits += [f"{place}: folder name: {s}" for s in folder_hits]
        files = sorted(folder.iterdir(), key=lambda p: p.name)  # by name, so places match on every OS
        for j, f in enumerate(files, 1):
            if not f.name.isprintable():
                raise rt.Refused(f"{place}: file {j} of {len(files)} has a name that is not printable")
            file_hits = name_shapes(f.name, names, user)
            rel = f"{place}: file {j} of {len(files)}" if file_hits else f"{place}/{f.name}"
            data, text_hits = scrub_file(f, rel, pattern, names, user)
            hits += [f"{rel}: file name: {s}" for s in file_hits] + text_hits
            staged[f"runs/{folder.name}/{f.name}"] = data
        try:
            commit = json.loads(staged[f"runs/{folder.name}/manifest.json"])["revision"]["commit"]
        except KeyError:
            raise rt.Refused(f"no manifest.json or no revision.commit in {run}") from None
        except (ValueError, TypeError):
            raise rt.Refused(f"manifest.json is not a JSON object with a revision in {run}") from None
        if not isinstance(commit, str):
            raise rt.Refused(f"revision.commit is not text in {run}")
        hits += [f"{run}: revision.commit: {s}" for s in secrets(commit, names, user)]
        commits.add(commit)
    if has_labels:
        rel = f"runs/{LABELS}"
        staged[rel], text_hits = scrub_file(runs / LABELS, rel, pattern, names, user)
        hits += text_hits
    if hits:
        shown = hits[:MAX_SHOWN] + ([f"and {len(hits) - MAX_SHOWN} more"] if len(hits) > MAX_SHOWN else [])
        raise rt.Refused("secret shapes found, nothing written:\n" + "\n".join(shown))
    return staged, sorted(commits), left_out


def write_batch(out: Path, staged: dict[str, bytes], commits: list[str], scrubbed_by: str) -> int:
    """Write the staged files, batch.json and SHA256SUMS into OUT, which must be new or empty; return the run count."""
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise rt.Refused(f"output is not a new or empty folder: {out.name}")
    runs = len({p.split("/")[1] for p in staged} - {LABELS})
    batch = {"runs": runs, "run_commits": commits, "scrubbed_by": scrubbed_by}
    files = dict(staged, **{"batch.json": (json.dumps(batch, indent=2) + "\n").encode("utf-8")})
    for rel, data in files.items():
        (out / rel).parent.mkdir(parents=True, exist_ok=True)
        (out / rel).write_bytes(data)
    sums = "".join(f"{hashlib.sha256(d).hexdigest()}  {rel}\n" for rel, d in sorted(files.items()))
    (out / "SHA256SUMS").write_text(sums, encoding="utf-8", newline="\n")
    return batch["runs"]


def head_commit() -> str:
    """This repo's commit, with `-dirty` when the working tree has changes."""
    git = ["git", "-C", str(ROOT)]
    try:
        commit = subprocess.run([*git, "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
        dirty = subprocess.run([*git, "status", "--porcelain"], capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        raise rt.Refused("cannot read this repo's commit with git") from None
    return commit + ("-dirty" if dirty.strip() else "")


def main(argv: list[str] | None = None) -> int:
    # The description is shown to a person and changes no result.
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])  # nomut: Number, DictArray
    parser.add_argument("runs", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--redact", type=Path, default=rt.REDACT_FILE)
    args = parser.parse_args(argv)
    try:
        staged, commits, left_out = scrub_batch(args.runs, args.redact, getpass.getuser())
        runs = write_batch(args.out, staged, commits, head_commit())
    except rt.Refused as err:
        print(f"refused: {err}", file=sys.stderr)
        return 2
    print(f"staged {len(staged)} files from {runs} runs; "
          f"left out {left_out} files beside the run folders")
    return 0


if __name__ == "__main__":
    sys.exit(main())
