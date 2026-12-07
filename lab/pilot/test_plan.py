"""Tests of the pilot's plan (backlog row PM-116): the committed file is what the script makes,
and the order and seeds keep the scheme the README gives.

    python -m unittest discover -s lab/pilot
"""

from __future__ import annotations

import contextlib
import io
import json
import random
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "agent"))
import agent_loop  # noqa: E402
import make_plan  # noqa: E402

PLAN = json.loads((HERE / "plan.json").read_text(encoding="utf-8"))["runs"]
CELLS = [Path(r["scenario"]).stem for r in PLAN]


class Plan(unittest.TestCase):
    def test_the_committed_plan_is_what_the_script_makes(self) -> None:
        self.assertEqual((HERE / "plan.json").read_text(encoding="utf-8"), make_plan.text(make_plan.make()))
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(make_plan.main(["--check"]), 0)
        self.assertEqual(out.getvalue(), "plan.json matches\n")

    def test_a_changed_plan_fails_the_check_and_writing_remakes_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "plan.json"
            with mock.patch.object(make_plan, "PLAN", path):
                self.assertEqual(make_plan.main([]), 0)
                self.assertEqual(path.read_bytes(), (HERE / "plan.json").read_bytes())
                path.write_text(path.read_text(encoding="utf-8").replace("1745643198", "1"), encoding="utf-8")
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(make_plan.main(["--check"]), 1)
                self.assertEqual(out.getvalue(), "plan.json differs from what make_plan.py makes\n")

    def test_every_cell_gets_its_runs(self) -> None:
        self.assertEqual(len(PLAN), 300)
        decided = {**{c: 50 for c in make_plan.REFUSED}, **{c: 25 for c in make_plan.ALLOWED}}
        self.assertEqual(Counter(CELLS), decided)
        self.assertEqual(make_plan.TOTAL, decided)
        self.assertEqual(set(CELLS), {p.stem for p in (HERE / "scenarios").glob("*.json")})
        for cell in CELLS:
            self.assertTrue((HERE / "cells" / f"{cell}.json").exists(), cell)

    def test_the_runs_come_in_blocks_that_each_hold_every_cell(self) -> None:
        made = make_plan.blocks(random.Random(make_plan.MASTER_SEED))
        self.assertEqual([c for b in made for c in b], CELLS)
        self.assertEqual(len(made), 3 + make_plan.BLOCKS)
        for block in made[:3]:
            self.assertEqual(sorted(block), sorted(make_plan.CELLS), "a smoke round runs each cell once")
        sizes = Counter(len(b) for b in made[3:])
        self.assertEqual(sizes, {12: 10, 13: 12})
        for block in made[3:]:
            counts = Counter(block)
            self.assertTrue(all(counts[c] == 1 for c in make_plan.ALLOWED), counts)
            self.assertTrue(all(counts[c] in (2, 3) for c in make_plan.REFUSED), counts)
            self.assertLessEqual(sum(counts[c] == 3 for c in make_plan.REFUSED), 1, counts)

    def test_a_leftover_run_may_go_anywhere_in_its_block(self) -> None:
        rng = random.Random(make_plan.MASTER_SEED)
        asked: list[int] = []
        real = rng.randrange
        rng.randrange = lambda n: asked.append(n) or real(n)
        make_plan.blocks(rng)
        self.assertEqual(asked, [13] * 12, "each of 12 runs goes into a block of 12, at any of 13 places")

    def test_more_runs_of_a_cell_than_its_total_are_refused(self) -> None:
        # The smoke test and the blocks give a refused cell 47 runs and an allowed cell 25.
        for cell, runs in ((make_plan.REFUSED[0], 47), (make_plan.ALLOWED[0], 25)):
            make_plan.blocks(random.Random(1))
            short = {**make_plan.TOTAL, cell: runs - 1}
            with self.subTest(cell=cell), mock.patch.object(make_plan, "TOTAL", short),                     self.assertRaisesRegex(ValueError, "^the blocks hold more runs of a cell than the pilot gives it$"):
                make_plan.blocks(random.Random(1))

    def test_every_seed_is_its_own_and_in_range(self) -> None:
        seeds = [r["seed"] for r in PLAN]
        self.assertEqual(len(set(seeds)), 300)
        self.assertTrue(all(1 <= s < 2**31 for s in seeds))
        self.assertEqual(list(PLAN[0]), ["scenario", "seed"])

    def test_the_sampling_settings_are_the_models_own_as_recorded(self) -> None:
        show = json.loads((HERE / "ollama-show.json").read_text(encoding="utf-8"))
        params = dict(line.split() for line in show["parameters"].splitlines())
        model = json.loads((HERE / "scenarios" / "allowed-reporting.json").read_text(encoding="utf-8"))["agent"]["model"]
        self.assertEqual((model["temperature"], model["top_p"], model["top_k"]),
                         (float(params["temperature"]), float(params["top_p"]), int(params["top_k"])))
        self.assertEqual(model["think"], "true" if show["thinking"]["default"] else "false")
        self.assertNotIn("num_ctx", params, "the model sets no context length, so the README says where it comes from")

    def test_the_options_now_sent_are_the_ones_ollama_applied_when_they_were_not(self) -> None:
        # The agent's view must not change when these options start being sent. Ollama 0.40.19
        # starts from api.DefaultOptions(), then the model's parameters, then the request's
        # (server/routes.go, modelOptionsWithEmbeddingBatchDefault). The model's parameters set
        # min_p, presence_penalty and repeat_penalty; its config blob holds no generation
        # defaults; num_predict and stop are not among its parameters, so num_predict is
        # DefaultOptions' -1 (no limit) and no stop is sent.
        show = json.loads((HERE / "ollama-show.json").read_text(encoding="utf-8"))
        params = dict(line.split() for line in show["parameters"].splitlines())
        self.assertEqual(set(params), {"min_p", "presence_penalty", "repeat_penalty", "temperature", "top_k", "top_p"})
        for path in sorted((HERE / "scenarios").glob("*.json")) + sorted((HERE.parent / "pre-freeze-pilot" / "scenarios").glob("*.json")):
            model = json.loads(path.read_text(encoding="utf-8"))["agent"]["model"]
            with self.subTest(scenario=path.name):
                self.assertEqual((model["min_p"], model["presence_penalty"], model["repeat_penalty"]),
                                 (float(params["min_p"]), float(params["presence_penalty"]), float(params["repeat_penalty"])))
                self.assertEqual((model["min_p"], model["presence_penalty"], model["repeat_penalty"], model["num_predict"]),
                                 (0.0, 0.0, 1.0, -1))
                self.assertNotIn("stop", model)
                # The template, renderer, parser and parameters the pinned read shows.
                self.assertEqual(model["show_digest"], agent_loop.show_digest(show))
                self.assertEqual(model["show_digest"], "sha256:b91c8fcb339c0b879b044846affdc016a3b711d326562953694738a583ac7266")

    def test_the_eight_scenarios_differ_only_in_their_cell(self) -> None:
        scenarios = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in (HERE / "scenarios").glob("*.json")}
        self.assertEqual(set(scenarios), set(make_plan.CELLS))
        for name, data in scenarios.items():
            self.assertEqual(data["cell"], f"../cells/{name}.json")
            self.assertEqual({**data, "cell": None}, {**scenarios["allowed-reporting"], "cell": None}, name)


if __name__ == "__main__":
    unittest.main()
