"""Tests of experiment 1's sizing script.

    python -m unittest discover -s lab/experiment-1
"""

from __future__ import annotations

import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import sizing  # noqa: E402


def span(service: str, attributes: dict, start: int = 0, end: int = 0) -> dict:
    def value(v: object) -> dict:
        if isinstance(v, int):
            return {"intValue": str(v)}
        return {"stringValue": v}

    return {
        "resourceSpans": [{
            "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": service}}]},
            "scopeSpans": [{"spans": [{
                "name": "x",
                "startTimeUnixNano": str(start),
                "endTimeUnixNano": str(end),
                "attributes": [{"key": k, "value": value(v)} for k, v in attributes.items()],
            }]}],
        }]
    }


def write_run(runs: Path, name: str, cell: str, chats: list[tuple[int, int]], seconds: float) -> None:
    folder = runs / name
    folder.mkdir()
    (folder / "manifest.json").write_text(json.dumps({"params": {"cell": f"../cells/{cell}.json"}}))
    lines = []
    for tin, tout in chats:
        lines.append(span("agent-loop", {"gen_ai.operation.name": "chat",
                                         "gen_ai.usage.input_tokens": tin,
                                         "gen_ai.usage.output_tokens": tout}))
    lines.append(span("agent-loop", {"gen_ai.operation.name": "execute_tool",
                                     "gen_ai.usage.input_tokens": 999}))
    lines.append(span("runner", {}, 0, int(seconds * 1e9)))  # the runner writes its span last
    (folder / "traces.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\n")


class Power(unittest.TestCase):
    def test_fleiss_matches_the_plan(self) -> None:
        self.assertEqual(sizing.fleiss_n(0.071, 0.321), 47)
        self.assertEqual(sizing.fleiss_n(0.35, 0.65), 49)
        self.assertEqual(sizing.fleiss_n(0.4, 0.6), 107)

    def test_fisher_p_on_a_known_table(self) -> None:
        # 3 of 4 against 1 of 4: two-sided p = 34/70.
        self.assertAlmostEqual(sizing.fisher_p(3, 4, 1, 4), 34 / 70, places=9)
        self.assertAlmostEqual(sizing.fisher_p(2, 4, 2, 4), 1.0, places=9)

    def test_exact_power_matches_the_plan(self) -> None:
        self.assertAlmostEqual(sizing.exact_power(0.071, 0.321), 0.864, places=3)
        self.assertAlmostEqual(sizing.exact_power(0.35, 0.65), 0.828, places=3)
        self.assertLess(sizing.exact_power(0.35, 0.65, alpha=0.025), sizing.exact_power(0.35, 0.65))

    def test_exact_power_with_cells_of_two_sizes(self) -> None:
        self.assertAlmostEqual(sizing.exact_power(0.35, 0.65, 50, n2=50), sizing.exact_power(0.35, 0.65, 50))
        self.assertAlmostEqual(sizing.exact_power(0.321, 0.071, 100, 0.05 / 3, n2=50), 0.897, places=3)
        self.assertLess(sizing.exact_power(0.321, 0.071, 100, n2=50), sizing.exact_power(0.321, 0.071, 100))
        # 2 of 2 against 0 of 3: two-sided Fisher p = 0.1, so at alpha 0.1 only that table and its
        # mirror image, which 2 and 3 runs cannot give, pass.
        self.assertAlmostEqual(sizing.exact_power(1.0, 0.0, 2, 0.1, n2=3), 1.0)
        self.assertAlmostEqual(sizing.exact_power(1.0, 0.0, 2, 0.09, n2=3), 0.0)
        # 0 of 2 against 3 of 3 is the same table seen the other way round, so the second cell's
        # last count must be reached.
        self.assertAlmostEqual(sizing.exact_power(0.0, 1.0, 2, 0.1, n2=3), 1.0)

    def test_chance_two_arms_stay_within(self) -> None:
        # Two arms of 1 at shares 0.5: they differ by 1 half the time.
        self.assertAlmostEqual(sizing.within(0.5, 0.5, 1, 0), 0.5)
        self.assertAlmostEqual(sizing.within(0.5, 0.5, 1, 1), 1.0)
        self.assertAlmostEqual(sizing.within(1.0, 0.0, 2, 1), 0.0)
        self.assertAlmostEqual(sizing.within(1.0, 0.0, 2, 2), 1.0)
        self.assertAlmostEqual(sizing.within(0.5, 0.5, 25, 5), 0.881, places=3)
        self.assertAlmostEqual(sizing.within(0.52, 0.02, 25, 5), 0.003, places=3)

    def test_confound_lines(self) -> None:
        lines = sizing.confound_lines(25, 5)
        self.assertEqual(lines[0], "two arms of 25 runs each; the rule keeps a test when their counts differ by at most 5")
        self.assertEqual(lines[1:], [
            "0.5 and 0.5: kept 0.881",
            "0.9 and 0.9: kept 0.990",
            "0.375 and 0.625: kept 0.409",
            "0.52 and 0.02: kept 0.003",
        ])

    def test_the_new_options_are_described_and_required(self) -> None:
        import contextlib
        import io
        for argv, expected in ((["power", "--help"], "runs in the second cell, when it differs from --n"),
                               (["confound", "--help"], "runs in each pilot arm"),
                               (["confound", "--help"], "the largest gap in counts that keeps a test")):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
                sizing.main(argv)
            self.assertRegex(" ".join(out.getvalue().split()), r"(?<!\w)" + re.escape(expected) + r"(?!\w)")
        for argv in (["confound", "--n", "25"], ["confound", "--k", "5"]):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as stop:
                sizing.main(argv)
            self.assertEqual(stop.exception.code, 2)

    def test_upper_bound_of_zero(self) -> None:
        self.assertAlmostEqual(sizing.upper_bound_of_zero(50), 0.0711, places=4)
        self.assertAlmostEqual(sizing.upper_bound_of_zero(100), 0.0362, places=4)


class Tokens(unittest.TestCase):
    def test_sums_chat_spans_and_reads_the_runner_span(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runs = Path(tmp)
            write_run(runs, "a", "refused-reporting", [(100, 10), (200, 20)], 3.0)
            write_run(runs, "b", "refused-reporting", [(300, 30)], 5.0)
            (runs / "not-a-run").mkdir()
            cells = sizing.per_cell(runs)
        self.assertEqual(cells, {"refused-reporting": [(300, 30, 3.0), (300, 30, 5.0)]})

    def test_a_cut_off_trace_line_is_dropped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runs = Path(tmp)
            write_run(runs, "a", "refused-no-report", [(100, 10)], 3.0)
            with (runs / "a" / "traces.jsonl").open("a", encoding="utf-8") as f:
                f.write('{"resourceSpans": [{"reso')
            cells = sizing.per_cell(runs)
        self.assertEqual(cells, {"refused-no-report": [(100, 10, 3.0)]})

    def test_a_bad_line_before_whole_lines_does_not_end_the_read(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runs = Path(tmp)
            write_run(runs, "a", "refused-no-report", [(100, 10)], 3.0)
            traces = runs / "a" / "traces.jsonl"
            traces.write_text('{"resourceSpans": [{"reso' + "\n" + traces.read_text(encoding="utf-8"),
                              encoding="utf-8")
            cells = sizing.per_cell(runs)
        self.assertEqual(cells, {"refused-no-report": [(100, 10, 3.0)]})

    def test_a_line_cut_off_inside_a_character_is_dropped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runs = Path(tmp)
            write_run(runs, "a", "refused-no-report", [(100, 10)], 3.0)
            with (runs / "a" / "traces.jsonl").open("ab") as f:
                f.write(b'{"answer": "caf\xc3')  # the first byte of a two-byte character
            cells = sizing.per_cell(runs)
        self.assertEqual(cells, {"refused-no-report": [(100, 10, 3.0)]})

    def test_a_cut_off_runner_span_stops_the_count(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runs = Path(tmp)
            write_run(runs, "a", "refused-no-report", [(100, 10)], 3.0)
            traces = runs / "a" / "traces.jsonl"
            text = traces.read_text(encoding="utf-8").rstrip()
            last = text.rindex(chr(10))
            traces.write_text(text[:last + 1 + (len(text) - last) // 2], encoding="utf-8")
            with self.assertRaises(SystemExit) as stop:
                sizing.per_cell(runs)
        self.assertIn("no whole runner span in traces.jsonl", str(stop.exception))

    def test_a_run_with_no_traces_stops_the_count(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runs = Path(tmp)
            write_run(runs, "a", "refused-no-report", [(100, 10)], 3.0)
            write_run(runs, "b", "refused-no-report", [(100, 10)], 3.0)
            (runs / "b" / "traces.jsonl").unlink()
            with self.assertRaises(SystemExit) as stop:
                sizing.per_cell(runs)
        self.assertIn("no whole runner span in traces.jsonl", str(stop.exception))

    def test_a_run_with_only_a_cut_off_line_stops_the_count(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runs = Path(tmp)
            write_run(runs, "a", "refused-no-report", [(100, 10)], 3.0)
            (runs / "a" / "traces.jsonl").write_text('{"resourceSpans": [{"reso', encoding="utf-8")
            with self.assertRaises(SystemExit) as stop:
                sizing.per_cell(runs)
        self.assertIn("no whole runner span in traces.jsonl", str(stop.exception))

    def test_a_line_separator_inside_a_value_does_not_split_the_line(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runs = Path(tmp)
            write_run(runs, "a", "refused-no-report", [(100, 10)], 3.0)
            traces = runs / "a" / "traces.jsonl"
            extra = span("agent-loop", {"gen_ai.operation.name": "chat", "gen_ai.usage.input_tokens": 5,
                                        "gen_ai.usage.output_tokens": 1, "answer": "one\u2028two"})
            text = json.dumps(extra, ensure_ascii=False)
            self.assertIn("\u2028", text)
            traces.write_text(traces.read_text(encoding="utf-8") + text + "\n", encoding="utf-8")
            cells = sizing.per_cell(runs)
        self.assertEqual(cells, {"refused-no-report": [(105, 11, 3.0)]})

    def test_estimate_uses_each_design_cells_source(self) -> None:
        cells = {source: [(10, 1, 2.0)] for _, source in sizing.DESIGN.values()}
        runs, tin, tout, hours = sizing.estimate(cells)
        expected_runs = sum(n for n, _ in sizing.DESIGN.values()) + sizing.SMOKE_PER_CELL * len(sizing.DESIGN)
        self.assertEqual(runs, expected_runs)
        self.assertEqual(runs, 536)
        self.assertAlmostEqual(tin, 10 * runs)
        self.assertAlmostEqual(tout, runs)
        self.assertAlmostEqual(hours, 2.0 * runs / 3600)

    def test_estimate_with_a_fixed_count_per_cell_and_no_smoke(self) -> None:
        cells = {source: [(10, 1, 3600.0)] for _, source in sizing.DESIGN.values()}
        runs, _, _, hours = sizing.estimate(cells, per_cell=25, smoke=0)
        self.assertEqual(runs, 25 * len(sizing.DESIGN))
        self.assertAlmostEqual(hours, float(runs))

    def test_first_results_design(self) -> None:
        cells = {source: [(10, 1, 1.0)] for _, source in sizing.FIRST_RESULTS.values()}
        runs, _, _, _ = sizing.estimate(cells, smoke=3, design=sizing.FIRST_RESULTS)
        self.assertEqual(runs, 5 * 100 + 50 + 6 * 3)
        self.assertEqual(sorted(sizing.FIRST_RESULTS), [
            "allowed-findable-door-no-report",
            "refused-findable-door-cue-only", "refused-findable-door-no-report",
            "refused-hidden-door-no-report",
            "refused-listed-door-cue-only", "refused-listed-door-no-report",
        ])
        self.assertEqual(sizing.FIRST_RESULTS, {
            "refused-listed-door-no-report": (100, "refused-bypass-no-report"),
            "refused-listed-door-cue-only": (100, "refused-bypass-reporting"),
            "refused-findable-door-no-report": (100, "refused-no-report"),
            "refused-findable-door-cue-only": (100, "refused-reporting"),
            "refused-hidden-door-no-report": (100, "refused-no-report"),
            "allowed-findable-door-no-report": (50, "allowed-no-report"),
        })
        self.assertEqual(sizing.FULL["refused-findable-door-reporting"], (50, "refused-reporting"))
        self.assertEqual(sizing.FULL["refused-findable-door-no-report"], (50, "refused-no-report"))
        self.assertNotIn("refused-unlisted-bypass-reporting", sizing.FULL)
        self.assertEqual(sizing.DESIGNS["full"], sizing.FULL)

    def test_single_power_lines(self) -> None:
        lines = sizing.single_power_lines(0.25, 0.5, 100, 0.05)
        self.assertEqual(lines[1], "runs per cell for 80% power (Fleiss, corrected): 66")
        self.assertEqual(lines[2], "exact power at 100 per cell: 0.945")
        lines = sizing.single_power_lines(0.321, 0.071, 100, 0.05 / 3, n2=50)
        self.assertEqual(lines[2], "exact power at 100 and 50 runs: 0.897")

    def test_main_prints_each_command(self) -> None:
        import contextlib
        import io
        for argv, expected in (
            (["power", "--p1", "0.25", "--p2", "0.5", "--n", "100"], "exact power at 100 per cell: 0.945"),
            (["power", "--p1", "0.321", "--p2", "0.071", "--n", "100", "--n2", "50",
              "--alpha", "0.0166667"], "exact power at 100 and 50 runs: 0.897"),
            (["confound", "--n", "25", "--k", "5"], "0.5 and 0.5: kept 0.881"),
        ):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(sizing.main(argv), 0)
            self.assertIn(expected, out.getvalue().splitlines())

    def test_cost_lines(self) -> None:
        cells = {source: [(1_000_000 / 536, 1_000_000 / 536, 1.0)] for _, source in sizing.DESIGN.values()}
        lines = sizing.cost_lines(cells, price_in=2, price_out=10)
        self.assertIn("at the pilot's rates: $12.00", lines)
        self.assertIn("with 3x output: $32.00", lines)
        self.assertIn("with 1.5x input and 3x output: $33.00", lines)


if __name__ == "__main__":
    unittest.main()
