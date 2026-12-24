"""Start a run of a job from its templates: fill in the blanks, then sign the list as today.

A job is a folder holding two templates: `task.txt`, the question the agent is given, and
`slip.json`, the run's permission-slip with named blanks such as `${order}`. Its `values.json`
says which values each blank may take. `start_job` fills both templates from the values the
run's starter gives, checks every value first, and hands the filled files to
`routes.start_lab`, which runs the principal. So the principal signs exact calls, and
the token format and the gate do not change. Any refused value stops the run before the
principal runs, so nothing is signed. Standard library only.

The blank `${gate}` is the starter's own: it is filled with the gate address the run uses, so
the slip names the gate that checks it. A caller may not give it.
"""

from __future__ import annotations

import re
import string
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
# No other `routes` module is on the path, so the slot it takes does not matter.
sys.path.insert(0, str(ROOT / "lab" / "routes"))  # nomut: Number

import routes  # noqa: E402
from routes import Refused  # noqa: E402

ORDER_STATUS = HERE / "order-status"
TASK = "task.txt"
SLIP = "slip.json"
VALUES = "values.json"
# The blank the starter fills with the run's gate address.
GATE = "gate"
# A value holds only ASCII letters, digits and hyphens, at least one. A slash, a dot, a `?`, a
# `%`, a space or a line ending would let a value reach another path, so each is refused.
VALUE = re.compile(r"[A-Za-z0-9-]+")


def blanks(template: string.Template, name: str) -> set[str]:
    """The names of a template's blanks, refused if any `$` is not a blank or `$$`."""
    if not template.is_valid():
        raise Refused(f"the job's {name} has a `$` that is not a blank such as ${{order}}")
    return set(template.get_identifiers())


def read(job: Path, name: str) -> str:
    """One template file of the job, as text."""
    try:
        return (job / name).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as err:
        raise Refused(f"the job's {name} cannot be read: {err}") from None


def _is_texts(value: object) -> bool:
    """Whether the value is a list of one or more strings."""
    return isinstance(value, list) and bool(value) and all(isinstance(v, str) for v in value)


def allowed_values(job: Path) -> dict[str, set[str] | re.Pattern[str]]:
    """What the job's `values.json` allows for each blank, or Refused.

    `{"one_of": [...]}` lists the exact values, and `{"shape": "..."}` is a pattern that the
    whole value must match.
    """
    rules = routes._strict_json(read(job, VALUES), f"the job's {VALUES}")
    if not isinstance(rules, dict):
        raise Refused(f"the job's {VALUES} must be an object with one rule for each blank")
    allowed: dict[str, set[str] | re.Pattern[str]] = {}
    for name, rule in rules.items():
        keys = list(rule) if isinstance(rule, dict) else []
        if keys == ["one_of"] and _is_texts(rule["one_of"]):
            allowed[name] = set(rule["one_of"])
        elif keys == ["shape"] and isinstance(rule["shape"], str):
            try:
                allowed[name] = re.compile(rule["shape"])
            except Exception as err:  # re.compile raises at least four kinds for a bad pattern.
                raise Refused(f"the job's {VALUES}: the shape of {name} is not a pattern: {err}") from None
        else:
            raise Refused(f"the job's {VALUES}: {name} needs a one_of list of values or a shape, "
                          "and nothing else")
    return allowed


def check_allowed(job: Path, values: Mapping[str, str]) -> None:
    """Refused unless the job has a rule for exactly these blanks and allows each value."""
    allowed = allowed_values(job)
    if allowed.keys() != values.keys():
        odd = ", ".join(sorted(allowed.keys() ^ values.keys()))
        raise Refused(f"the job's {VALUES} must have one rule for each of the job's blanks: {odd}")
    for name, value in values.items():
        rule = allowed[name]
        if value not in rule if isinstance(rule, set) else rule.fullmatch(value) is None:
            raise Refused(f"the job does not allow the value {name}={value!r}")


def fill_job(job: Path, values: Mapping[str, str], gate: str) -> tuple[str, str]:
    """The job's task and permission-slip with every blank filled, or Refused.

    Refused when a value or its name is not text, when a value holds anything but letters,
    digits and hyphens, when the caller gives the starter's own blank, when a blank has no
    value, when a value names no blank, or when the job's `values.json` does not allow a value.
    """
    for key, value in values.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise Refused(f"a value and its name must be text: {key!r}={value!r}")
        if key == GATE:
            raise Refused(f"the blank {GATE} is filled by the run's starter, not given")
        if VALUE.fullmatch(value) is None:
            raise Refused(f"the value {key}={value!r} may hold only letters, digits and hyphens")
    filled = {**values, GATE: routes.check_address(gate, "the gate's address")}
    task, slip = string.Template(read(job, TASK)), string.Template(read(job, SLIP))
    names = blanks(task, TASK) | blanks(slip, SLIP)
    missing = sorted(names - filled.keys())
    if missing:
        raise Refused(f"no value for the job's blanks: {', '.join(missing)}")
    unknown = sorted(values.keys() - names)
    if unknown:
        raise Refused(f"the job has no blank named: {', '.join(unknown)}")
    check_allowed(job, values)
    return task.substitute(filled), slip.substitute(filled)


def start_job(
    job: Path,
    values: Mapping[str, str],
    setup_path: Path | str,
    runs: Path,
    principal: list[str],
    gate_binary: list[str],
    gate: str = routes.DEFAULT_GATE,
    **lab_args: object,
) -> routes.Lab:
    """Fill the job's templates with these values, then start the run with `routes.start_lab`.

    The filled task and slip are written to a folder that is removed once the principal has
    read them; the run folder keeps the principal's copies. `lab_args` go to `start_lab`.
    """
    task, slip = fill_job(job, values, gate)
    # The prefix only names the folder for a person who finds one left behind.
    with tempfile.TemporaryDirectory(prefix="job-") as folder:  # nomut: String
        task_file, slip_file = Path(folder) / TASK, Path(folder) / SLIP
        task_file.write_text(task, encoding="utf-8", newline="\n")
        slip_file.write_text(slip, encoding="utf-8", newline="\n")
        return routes.start_lab(setup_path, slip_file, task_file, runs, principal, gate_binary,
                                gate=gate, **lab_args)
