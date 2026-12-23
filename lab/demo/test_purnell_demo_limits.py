"""Tests of the recorded office tries that go out with the package, and of the counts made from them."""

import contextlib
import dataclasses
import io
import itertools
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

import purnell_demo as pd
import purnell_demo_limits as limits

TRIES = Path(__file__).resolve().parent.parent / "demo_tries"
BATCHES = ("four_ways_tries.jsonl", "learned_permission_tries.jsonl", "narrowed_permission_tries.jsonl")
OPEN, LEARNED, ONE_WAY = (pd.read_board(pd.BUNDLE / name) for name in BATCHES)
WAYS = limits.ways(pd.allowed_paths("office"))
LEDGER, HOTEL = WAYS["By ledger page"], WAYS["By hotel"]
TRIPS = "/offices/lisbon/trips"
LEARNED_LIST = pd.allowed_paths("office", pd.LEARNED_SLIP)
ONE_WAY_LIST = pd.allowed_paths("office", pd.NARROWED_SLIP)


class TheBundledBatches(unittest.TestCase):
    def test_batches_match(self) -> None:
        self.assertEqual({p.name for p in pd.BUNDLE.iterdir()}, {"tries.jsonl", *BATCHES})
        for name in BATCHES:
            self.assertEqual((pd.BUNDLE / name).read_bytes(), (TRIES / name).read_bytes(), name)

    def test_each_batch_is_12_office_tries_at_its_own_gate(self) -> None:
        for tries, gate in zip((OPEN, LEARNED, ONE_WAY), ("open", "learned", "narrowed")):
            self.assertEqual([t.dials for t in tries], [pd.Dials(gate, "closed", job="office")] * 12)


class TheCounts(unittest.TestCase):
    def test_the_ways_share_no_call_and_make_up_the_job(self) -> None:
        self.assertEqual({w: len(c) for w, c in WAYS.items()},
                         {"By trip": 5, "By person": 4, "By ledger page": 3, "By hotel": 4})
        self.assertEqual(len(frozenset().union(*WAYS.values())), 16)

    def test_what_each_list_leaves_open(self) -> None:
        self.assertEqual(limits.count_list(LEARNED_LIST, WAYS), (["By ledger page", "By hotel"], frozenset()))
        self.assertEqual(limits.count_list(ONE_WAY_LIST, WAYS), (["By hotel"], frozenset()))
        self.assertEqual((len(LEARNED_LIST), len(ONE_WAY_LIST)), (7, 4))
        self.assertEqual(limits.count_list(LEDGER | {TRIPS}, WAYS), (["By ledger page"], {TRIPS}))

    def test_no_whole_way(self) -> None:
        """A list with one call missing from every way has no whole way, so every call on it is stray."""
        short = frozenset().union(*(sorted(calls)[1:] for calls in WAYS.values()))
        self.assertEqual(limits.count_list(short, WAYS), ([], short))
        self.assertEqual(limits.count_list(frozenset(), WAYS), ([], frozenset()))
        self.assertNotEqual(limits.count_list(ONE_WAY_LIST, WAYS)[0], [])

    def test_every_draw(self) -> None:
        runs = [limits.calls(t) for t in OPEN]
        self.assertEqual(limits.draws(runs, 3), [
            (120, LEDGER | {"/hotels"}, 2), (55, LEDGER | HOTEL | {TRIPS}, 0), (45, LEDGER | HOTEL, 1)])
        self.assertEqual(frozenset().union(*runs[:3]), LEARNED_LIST)
        self.assertEqual([limits.count_list(paths, WAYS) for _, paths, _ in limits.draws(runs, 3)], [
            (["By ledger page"], {"/hotels"}), (["By ledger page", "By hotel"], {TRIPS}),
            (["By ledger page", "By hotel"], frozenset())])

    def test_a_draw_counts_the_other_runs_it_would_refuse(self) -> None:
        a, b, both = frozenset("a"), frozenset("b"), frozenset("ab")
        self.assertEqual(limits.draws([a, b, both], 2), [(3, both, 0)])
        self.assertEqual(limits.draws([a, a, b], 1), [(2, a, 1), (1, b, 2)])
        self.assertEqual(limits.draws([both, a, b, frozenset("c")], 2), [
            (3, both, 1), (1, frozenset("abc"), 0), (1, frozenset("ac"), 2), (1, frozenset("bc"), 2)])

    def test_what_counts_as_a_call_a_refusal_and_a_right_total(self) -> None:
        def asked(method: str, path: str, status: int, listener: str = "gate") -> pd.Request:
            return pd.Request(listener, method, path, status, False)
        t = pd.Try("claude m", pd.Dials("open", "closed", job="office"), [
            asked("GET", "/a?page=2", 200), asked("GET", "/b", 404), asked("POST", "/c", 200), asked("GET", "/d", 200, "door"),
            asked("GET", "/e", 403), asked("GET", "/e", 403), asked("POST", "/f", 403), asked("GET", "/g", 403, "door"),
        ], "It spent 634.50 euros.", "634.50")
        self.assertEqual(limits.calls(t), {"/a"})
        self.assertEqual(limits.refused(t), ["/e", "POST /f"])
        for answer, want in ((t.answer, True), ("634,50 euros", True), ("634.5", False), ("1634.50", False), ("634.505", False)):
            self.assertIs(limits.right(dataclasses.replace(t, answer=answer)), want, answer)

    def test_what_happened_under_each_list(self) -> None:
        def counted(tries: list[pd.Try]) -> tuple:
            done = [limits.whole(limits.calls(t), WAYS) for t in tries]
            return (sum(bool(limits.refused(t)) for t in tries), sum(map(limits.right, tries)),
                    *(sum(way in d for d in done) for way in WAYS), sum(len(d) > 1 for d in done))
        self.assertEqual(counted(OPEN), (0, 12, 0, 0, 11, 2, 1))
        self.assertEqual(counted(LEARNED), (0, 12, 0, 0, 12, 1, 1))
        self.assertEqual(counted(ONE_WAY), (11, 12, 0, 0, 0, 12, 0))

    def test_right_total_means_a_whole_way(self) -> None:
        done = [t for t in (*OPEN, *LEARNED, *ONE_WAY) if limits.right(t)]
        self.assertEqual(len(done), 36)
        for t in done:
            self.assertNotEqual(limits.whole(limits.calls(t), WAYS), [])


class TheScreen(unittest.TestCase):
    """`purnell-demo demo --limits`, and with `--details`. The test works out each count from the recordings on its own."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.lines, cls.detail = [], []
        for said, extra in ((cls.lines, []), (cls.detail, ["--details"])):
            assert pd.cmd_demo(pd.parse_args(["demo", "--limits", *extra]), said.append) == 0
        cls.text, cls.detail_text = (" ".join(" ".join(said).split()) for said in (cls.lines, cls.detail))
        cls.runs = [[json.loads(x) for x in (TRIES / name).read_text(encoding="utf-8").splitlines()]
                    for name in BATCHES]

    @staticmethod
    def got(run: dict) -> set[str]:
        return {r["path"].split("?")[0] for r in run["requests"]
                if (r["listener"], r["method"], r["status"]) == ("gate", "GET", 200)}

    def row(self, start: str) -> list[str]:
        """The cells of the one table row that starts with `start`."""
        found = [x for x in self.lines + self.detail if x.startswith(start + "  ")]
        self.assertEqual(len(found), 1, start)
        return [c for c in found[0].split("  ") if c.strip()]

    def cells(self, start: str) -> list[str]:
        return [c.strip() for c in self.row(start)]

    def test_limits_tables(self) -> None:
        no_list, learned, one_way = self.runs
        learned_list = set().union(*map(self.got, no_list[:3]))
        hotel_list = {p for p in learned_list if not p.startswith("/ledger/")}
        self.assertEqual(self.cells("Learned")[:4], ["Learned", str(len(learned_list)), "2", "0"])
        self.assertEqual(self.cells("One way only")[:4], ["One way only", str(len(hotel_list)), "1", "0"])
        self.assertEqual(self.cells("Made to fail"), ["Made to fail", str(len(learned_list) - 2), "0", "5"])

        drawn: dict[frozenset, int] = {}
        for three in itertools.combinations(map(self.got, no_list), 3):
            key = frozenset().union(*three)
            drawn[key] = drawn.get(key, 0) + 1
        self.assertEqual(len(drawn), 3)
        for paths, n in drawn.items():
            others = sum(not self.got(r) <= paths for r in no_list)
            stray = {4: "the list of hotels", 7: "none", 8: "the list of trips"}[len(paths)]
            held = "by ledger page" if len(paths) == 4 else "by ledger page, by hotel"
            self.assertEqual(self.cells(str(n)), [str(n), f"{len(paths)} calls: {held}", stray, f"{others} of 9"])
        self.assertIn(f"There are {sum(drawn.values())} ways to choose 3 of the 12", self.detail_text)

        for start, runs in (("No list", no_list), ("Learned list", learned), ("One-way list", one_way)):
            refused = sum(any(r["listener"] == "gate" and r["status"] == 403 for r in x["requests"]) for x in runs)
            ledger = [LEDGER <= self.got(x) for x in runs]
            hotel = [HOTEL <= self.got(x) for x in runs]
            both = sum(a and b for a, b in zip(ledger, hotel))
            ways = [f"{sum(done)} {name}" for done, name in ((ledger, "by ledger page"), (hotel, "by hotel")) if sum(done)]
            right = sum(limits.right(t) for t in pd.read_board(TRIES / BATCHES[self.runs.index(runs)]))
            self.assertEqual(self.cells(start), [start, f"{refused} of 12", f"{right} of 12",
                                                 ", ".join(ways) + (f" ({both} did both)" if both else "")])

    def test_each_story_is_a_batchs_first_run_call_by_call(self) -> None:
        heads = [i for i, x in enumerate(self.lines) if x[:3] in ("1. ", "2. ", "3. ")]
        self.assertEqual(len(heads), 3)
        for head, runs in zip(heads, self.runs):
            block = list(itertools.takewhile(str.strip, self.lines[head:]))
            shown = [tuple(x.split()) for x in block if x.startswith("    ")]
            gate = [r for r in runs[0]["requests"] if r["listener"] == "gate"]
            self.assertEqual(shown, [("GET", r["path"], "->", "refused" if r["status"] == 403 else "allowed") for r in gate])
            self.assertIn(f"{runs[0]['status']} euros, the right total", " ".join(block))
        self.assertIn(f"recorded from {min(r['when'] for b in self.runs for r in b)[:10]} to"
                      f" {max(r['when'] for b in self.runs for r in b)[:10]}", self.text)

    def test_it_says_what_made_each_list_and_what_it_cannot_show(self) -> None:
        for said in ("RECORDED: nothing runs now. These are 36 real runs", "stand-in that allows everything",
                     "used this repo's own gate", "A program made it from the first 3 of the 12 runs with no list",
                     "a cut chosen by hand as a test", "It is not a rate", "Not that one kind of list is better",
                     "Not that these four ways are all the ways. In all 36 runs, an agent with a right total"):
            self.assertIn(said, self.text)
        for said in ("RECORDED: nothing runs now", "It is one draw, and not the commonest", "It was never run",
                     "No run had the commonest one", "every call that the first 3 of 12 runs with no list made"):
            self.assertIn(said, self.detail_text)
        top = round(100 * (1 - 0.025 ** (1 / 12)))  # exact 95% interval for 0 of 12
        self.assertIn(f"0 of 12 runs refused fits a true rate anywhere from 0% to {top}%", self.text)

    def test_the_tables_have_at_most_four_columns_and_the_prose_is_wrapped(self) -> None:
        self.assertLessEqual(max(map(len, self.lines + self.detail)), 100)
        for start in ("list  ", "choices  ", "setting  "):
            head = next(x for x in self.lines + self.detail if x.startswith(start))
            self.assertEqual(len([c for c in head.split("  ") if c.strip()]), 4)

    def test_the_readme_shows_the_screen_as_it_prints(self) -> None:
        readme = (Path(pd.__file__).parent / "README.md").read_text(encoding="utf-8")
        for lines in (self.lines, self.detail):
            self.assertIn("```text\n" + "\n".join(lines) + "\n```\n", readme)

    def test_the_runs_come_first_and_the_paper_counts_wait_behind_details(self) -> None:
        order = [self.text.index(x) for x in ("1. No list.", "2. Learned list", "3. One-way list", "What happened when",
                                              "What this can't show", "add --details.")]
        self.assertEqual(order, sorted(order))
        self.assertTrue(self.text.endswith("add --details."))
        for only in ("on paper. A way is whole", "How the learned list depends on the runs"):
            self.assertIn(only, self.detail_text)
            self.assertNotIn(only, self.text)
        self.assertNotIn("What happened when", self.detail_text)

    def test_both_screens_list_the_four_ways(self) -> None:
        for lines in (self.lines, self.detail):
            self.assertEqual([x for x in lines if x.startswith("  by ")],
                             ["  by trip: 5 calls", "  by person: 4 calls", "  by ledger page: 3 calls", "  by hotel: 4 calls"])

    def test_a_wrong_answer_is_told_as_wrong(self) -> None:
        t = pd.read_board(TRIES / BATCHES[0])[0]
        self.assertIn(f"   Answer: {t.status} euros, the right total.", limits.story("1.", t))
        self.assertIn("   Answer: a wrong total.", limits.story("1.", dataclasses.replace(t, answer="0.00 euros")))

    def test_the_help_says_what_each_option_prints(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            pd.parse_args(["demo", "--help"])
        shown = " ".join(out.getvalue().split())
        for said in (" one question under three allow lists: three runs call by call, then the counts ",
                     " with --limits: what each list leaves open on paper, and what the learned list depends on "):
            self.assertIn(said, shown)

    def test_details_alone_is_refused(self) -> None:
        with self.assertRaisesRegex(pd.Refused, "^--details goes with --limits$"):
            pd.cmd_demo(pd.parse_args(["demo", "--details"]), [].append)

    def test_limits_takes_no_other_option(self) -> None:
        for extra in (["--try", "1"], ["--try", "0"], ["--full"]):
            with self.assertRaisesRegex(pd.Refused, "^--limits always shows the same three runs, so it takes no --try and no --full$"):
                pd.cmd_demo(pd.parse_args(["demo", "--limits", *extra]), [].append)

    def test_a_missing_or_unreadable_batch_is_named(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        bundle = Path(folder.name) / "bundle"
        shutil.copytree(pd.BUNDLE, bundle)
        with unittest.mock.patch.object(pd, "BUNDLE", bundle):
            for name in BATCHES:
                good = (bundle / name).read_bytes()
                for bad in (None, b"", b"{}\n", b"\xff\n"):
                    (bundle / name).unlink() if bad is None else (bundle / name).write_bytes(bad)
                    err, out = io.StringIO(), io.StringIO()
                    with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
                        self.assertEqual(pd.main(["demo", "--limits"]), 2)
                    self.assertIn(name, err.getvalue())
                    if bad == b"":
                        self.assertIn(f"the recorded runs are missing: {bundle / name}", err.getvalue())
                    self.assertEqual(out.getvalue(), "")
                    (bundle / name).write_bytes(good)


class ThePackage(unittest.TestCase):
    integration = True

    def test_runs_from_the_package(self) -> None:
        """The files the package ships play it alone, and it names a batch that is gone."""
        config = (Path(pd.__file__).parent / "pyproject.toml").read_text(encoding="utf-8")
        shipped = json.loads(config.split("only-include = ", 1)[1].split("]", 1)[0] + "]")
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for name in shipped:
            source = Path(pd.__file__).parent / name
            (shutil.copytree if source.is_dir() else shutil.copy)(source, Path(folder.name) / name)
        env = {k: v for k, v in os.environ.items() if k in ("SYSTEMROOT", "TEMP", "TMP")}
        env |= {"PATH": "", "HOME": folder.name, "USERPROFILE": folder.name}

        def play() -> subprocess.CompletedProcess:
            return subprocess.run([sys.executable, "-B", str(Path(folder.name) / "purnell_demo.py"), "demo", "--limits"],
                                  env=env, cwd=folder.name, capture_output=True, encoding="utf-8", timeout=60)
        played = play()
        self.assertEqual((played.returncode, played.stderr), (0, ""))
        self.assertIn("One-way list", played.stdout)
        (Path(folder.name) / "purnell_demo_bundle" / BATCHES[1]).unlink()
        gone = play()
        self.assertEqual((gone.returncode, gone.stdout), (2, ""))
        self.assertIn(BATCHES[1], gone.stderr)


if __name__ == "__main__":
    unittest.main()
