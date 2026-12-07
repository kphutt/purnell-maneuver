"""Tests of the load guard (backlog row PM-116), with fake samples and fake processes.

    python -m unittest discover -s lab/guard

Everything but `OnWindows` runs anywhere and never reads the real machine. `OnWindows` reads
this machine (its processes, RAM, CPU times, GPU engine counters, nvidia-smi and Ollama's
read-only /api/ps, which loads nothing) and changes only the test's own priority.
"""

from __future__ import annotations

import contextlib
import ctypes
import dataclasses
import http.server
import io
import json
import os
import signal
import subprocess
import sys
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import guard  # noqa: E402

TH = guard.Thresholds(interval=5.0, window=15.0, vram_need_mb=20000.0)  # three samples to a window
NORMAL, ABOVE = 0x20, 0x8000
# The model's need, sized from what this model's Ollama /api/show and /api/tags give.
QWEN_INFO = {"general.architecture": "qwen35", "qwen35.block_count": 64,
             "qwen35.attention.head_count_kv": [0, 0, 0, 4] * 16, "qwen35.attention.head_count": 24,
             "qwen35.attention.key_length": 256, "qwen35.attention.value_length": 256}
QWEN_SIZE = 17420433079


def s(cpu: float | None = 10.0, ram: float | None = 20000.0, gpu: float | None = 50.0, *,
      others: float | None = 1000.0, util: float | None = 2.0, free: float | None = 23000.0,
      on_gpu: bool | None = None, used: float | None = 2700.0, other_models: float | None = 0.0,
      own: float | None = 0.0) -> guard.Sample:
    return guard.Sample(t=0.0, cpu_pct=cpu, ram_avail_mb=ram, gpu_util_pct=90.0, gpu_mem_mb=used,
                        gpu_temp_c=gpu, ollama_vram_mb=17000.0, other_models_mb=other_models, others_vram_mb=others, others_gpu_util_pct=util,
                        vram_free_mb=free, model_on_gpu=on_gpu, wsl_mb=3000.0, ollama_mb=own)


OK = s()
NONE = s(None, None, None, others=None, util=None, free=None, used=None)


class Step(unittest.TestCase):
    def test_the_states(self) -> None:
        R, H, X = guard.RUN, guard.HOLD, guard.STOP
        # (case, state, recent samples, STOP file, HOLD file, next state, reason)
        table = [
            ("normal", R, [OK] * 3, False, False, R, ""),
            ("normal, a short history", R, [OK], False, False, R, ""),
            ("cpu high for a window", R, [s(cpu=95)] * 3, False, False, H, "cpu 95% over 15 s"),
            ("cpu at the hold level", R, [s(cpu=90)] * 3, False, False, H, "cpu 90% over 15 s"),
            ("cpu just under", R, [s(cpu=89.9)] * 3, False, False, R, ""),
            ("cpu high, less than a window", R, [s(cpu=100)] * 2, False, False, R, ""),
            ("cpu mean of a mixed window", R, [s(cpu=100), s(cpu=100), s(cpu=70)], False, False, H, "cpu 90%"),
            ("cpu unreadable", R, [s(cpu=None)] * 3, False, False, R, ""),
            ("ram low", R, [OK, OK, s(ram=6000)], False, False, H, "other programs leave 6000 MB of ram"),
            ("ram at the hold level", R, [s(ram=6144)], False, False, R, ""),
            ("gpu hot", R, [OK, s(gpu=80)], False, False, H, "gpu 80 C"),
            ("gpu just under", R, [s(gpu=79.9)], False, False, R, ""),
            ("two reasons", R, [s(ram=5000, gpu=85)], False, False, H, "other programs leave 5000 MB of ram; gpu 85 C"),
            ("unreadable metrics, a window long", R, [NONE] * 3, False, False, H, "gpu not read for 15 s"),
            ("unreadable metrics, less than a window", R, [NONE] * 2, False, False, R, ""),
            ("nvidia-smi failing for a window", R, [s(gpu=None, used=None)] * 3, False, False, H, "gpu not read"),
            ("/api/ps failing for a window", R, [s(free=None)] * 3, False, False, H, "gpu not read for 15 s"),
            ("the gpu read once in a window", R, [s(free=None), OK, s(free=None)], False, False, R, ""),
            ("too little gpu memory to load the model", R, [s(free=15000)], False, False, H,
             "gpu 15000 MB free for the model, needs 20000"),
            ("just enough gpu memory", R, [s(free=20000)], False, False, R, ""),
            ("the model loaded wholly on the gpu", R, [s(free=100, on_gpu=True)], False, False, R, ""),
            ("the model loaded partly off the gpu", R, [s(on_gpu=False)], False, False, H, "model partly off the GPU"),
            ("free gpu memory unreadable", R, [s(free=None)], False, False, R, ""),
            ("loading the model would pass the ceiling", R, [s(others=3600)], False, False, H,
             "gpu memory would reach 23600 MB, over the 23552 MB ceiling"),
            ("loading the model would reach the ceiling", R, [s(others=3552)], False, False, R, ""),
            ("loading beside another ollama model would pass the ceiling", R, [s(others=1000, other_models=2600)],
             False, False, H, "gpu memory would reach 23600 MB, over the 23552 MB ceiling"),
            ("other ollama models unreadable", R, [s(other_models=None)], False, False, R, ""),
            ("the model loaded, used unreadable", R, [s(used=None, on_gpu=True)], False, False, R, ""),
            ("the model loaded, under the ceiling", R, [s(used=23552, on_gpu=True)], False, False, R, ""),
            ("the model loaded, over the ceiling", R, [s(used=23553, on_gpu=True, free=100)], False, False, H,
             "gpu memory would reach 23553 MB, over the 23552 MB ceiling"),
            ("used memory unreadable", R, [s(used=None)], False, False, R, ""),
            ("held, over the ceiling a window ago", H, [s(others=4000), OK, OK], False, False, H, ""),
            ("other programs hold gpu memory", R, [s(others=4608, on_gpu=True)], False, False, H,
             "other programs use 4608 MB of gpu memory"),
            ("other programs hold just under", R, [s(others=4607, on_gpu=True)], False, False, R, ""),
            ("the desktop on its own", R, [s(others=2700, util=21)] * 3, False, False, R, ""),
            ("other programs use the gpu for a window", R, [s(util=45)] * 3, False, False, H,
             "other programs use the gpu 45% over 15 s"),
            ("other programs use the gpu, less than a window", R, [s(util=100)] * 2, False, False, R, ""),
            ("other programs use the gpu just under", R, [s(util=44.9)] * 3, False, False, R, ""),
            ("a game: every gpu reason", R, [s(others=9200, util=55, free=15300)] * 3, False, False, H,
             "gpu 15300 MB free for the model, needs 20000; gpu memory would reach 29200 MB, over the 23552 MB"
             " ceiling; other programs use 9200 MB of gpu memory; other programs use the gpu 55% over 15 s"),
            ("held, ram between hold and resume", H, [s(ram=7000)] * 3, False, False, H, ""),
            ("held, cpu at the resume level", H, [s(cpu=70)] * 3, False, False, H, ""),
            ("held, gpu at the resume level", H, [OK, OK, s(gpu=75)], False, False, H, ""),
            ("held, still short of gpu memory", H, [OK, OK, s(free=19999)], False, False, H, ""),
            ("held, the model partly off the gpu", H, [OK, OK, s(on_gpu=False)], False, False, H, ""),
            ("held, other programs hold the resume level", H, [OK, OK, s(others=3584)], False, False, H, ""),
            ("held, other programs use the resume level", H, [s(util=30)] * 3, False, False, H, ""),
            ("held, the desktop on its own resumes", H, [s(others=2700, util=21)] * 3, False, False, R, "pressure cleared"),
            ("held, cleared but not for a window", H, [OK] * 2, False, False, H, ""),
            ("resume", H, [s(cpu=69.9, ram=8192, gpu=74.9, others=3583, util=29.9, free=20000, on_gpu=True)] * 3, False, False, R,
             "pressure cleared"),
            ("resume with only the cpu, ram and other programs' use unreadable", H,
             [s(None, None, others=None, util=None)] * 3, False, False, R, "pressure cleared"),
            ("held, the memory free for the model unreadable once", H, [OK, s(free=None), OK], False, False, H, ""),
            ("held, the gpu unreadable for the whole window", H, [NONE] * 3, False, False, H, ""),
            ("held, the gpu temperature unreadable once", H, [OK, s(gpu=None), OK], False, False, H, ""),
            ("held, the gpu memory unreadable once", H, [OK, OK, s(used=None)], False, False, H, ""),
            ("held, one old sample still hot", H, [s(gpu=76), OK, OK], False, False, H, ""),
            ("stop: ram nearly gone twice", R, [OK, s(ram=2000), s(ram=1000)], False, False, X, "ram 1000 MB available"),
            ("stop from a hold", H, [s(ram=2000)] * 2, False, False, X, "ram 2000 MB available"),
            ("ram nearly gone once is a hold", R, [OK, s(ram=1000)], False, False, H, "other programs leave 1000 MB of ram"),
            ("ram at the stop level", R, [s(ram=2048)] * 2, False, False, H, "other programs leave 2048 MB of ram"),
            ("ram nearly gone, the first sample", R, [s(ram=1000)], False, False, H, "other programs leave 1000 MB of ram"),
            ("STOP file", R, [OK], True, False, X, "STOP file"),
            ("STOP file while held", H, [OK], True, True, X, "STOP file"),
            ("HOLD file", R, [OK] * 3, False, True, H, "HOLD file"),
            ("HOLD file, cleared", H, [OK] * 3, False, True, H, ""),
            ("a stop is final", X, [OK] * 3, False, False, X, ""),
        ]
        for case, state, recent, stop_file, hold_file, want, reason in table:
            with self.subTest(case):
                got, why = guard.step(TH, state, recent, stop_file, hold_file)
                self.assertEqual(got, want)
                if reason:
                    self.assertIn(reason, why)
                else:
                    self.assertEqual(why, "")

    def test_a_model_partly_off_the_gpu_says_so(self) -> None:
        self.assertEqual(guard.step(TH, guard.RUN, [s(on_gpu=False)], False, False),
                         (guard.HOLD, "model partly off the GPU"))
        tiny = guard.Thresholds(interval=5.0, window=15.0, vram_need_mb=1.0)
        self.assertEqual(guard.step(tiny, guard.RUN, [s(free=0.5)], False, False),
                         (guard.HOLD, "gpu 0 MB free for the model, needs 1"))

    def test_a_stop_names_the_last_reading(self) -> None:
        th = guard.Thresholds(interval=5.0, window=15.0, stop_samples=3)
        self.assertEqual(guard.step(th, guard.RUN, [s(ram=1000), s(ram=900), s(ram=800)], False, False),
                         (guard.STOP, "ram 800 MB available"))

    def test_tonights_machine_resumes_with_the_model_loaded_and_holds_nothing_while_it_loads(self) -> None:
        th = guard.Thresholds(interval=5.0, window=15.0, vram_need_mb=19685.0)
        total, desktop, ollama = 24564.0, 2969.0, 18838.0
        mine = {"name": "m:1", "model": "m:1", "size": 18254670067, "size_vram": 18254670067}

        def sample(used: float, ps: list[dict], ollama_mb: float) -> guard.Sample:
            own, others, free, on_gpu, other_models = guard.gpu_view(used, total, ps, "m:1", ollama_mb)
            return s(used=used, others=others, free=free, on_gpu=on_gpu, other_models=other_models)

        loaded = sample(desktop + ollama, [mine], ollama)
        self.assertEqual((loaded.gpu_mem_mb, loaded.others_vram_mb), (21807.0, 2969.0))
        self.assertEqual(guard.step(th, guard.HOLD, [loaded] * 3, False, False), (guard.RUN, "pressure cleared"))
        # While the model loads, /api/ps lists nothing, and the loading process is Ollama's.
        for part in (0.0, 4000.0, 12000.0, ollama):
            with self.subTest(part=part):
                loading = sample(desktop + part, [], part)
                self.assertEqual(loading.others_vram_mb, desktop)
                self.assertEqual(guard.holding(th, [loading] * 3), {})
                self.assertEqual(guard.not_cleared(th, [loading] * 3), [])
        # Another model of 11 GB left loaded in Ollama: the pilot's load would pass the ceiling.
        other = {"name": "o:1", "model": "o:1", "size": 11 * 2**30, "size_vram": 11 * 2**30}
        crowded = sample(desktop + 11264.0, [other], 11264.0)
        self.assertEqual(crowded.others_vram_mb, desktop)
        self.assertIn("vram_ceiling", guard.holding(th, [crowded] * 3))
        self.assertIn("vram_need", guard.holding(th, [crowded] * 3))
        # Measured by size_vram alone, the same machine reads 4.4 GB of other programs and holds.
        size_only = sample(desktop + ollama, [mine], mine["size_vram"] / 2**20)
        self.assertGreater(size_only.others_vram_mb, th.others_vram_resume_mb)

    def test_ram_holds_on_what_other_programs_leave_and_stops_on_what_is_available(self) -> None:
        R, H, X = guard.RUN, guard.HOLD, guard.STOP
        # (case, state, recent samples, next state, reason)
        table = [
            ("ollama's own ram does not hold", R, [s(ram=4021, own=7978)], R, ""),
            ("left just under the hold level", R, [s(ram=2143, own=4000)], H, "other programs leave 6143 MB of ram"),
            ("left at the hold level", R, [s(ram=2144, own=4000)], R, ""),
            ("ollama's ram unreadable counts as none", R, [s(ram=6000, own=None)], H,
             "other programs leave 6000 MB of ram"),
            ("ram unreadable holds nothing", R, [s(ram=None, own=8000)], R, ""),
            ("held, left at the resume level resumes", H, [s(ram=4192, own=4000)] * 3, R, "pressure cleared"),
            ("held, left just under the resume level", H, [s(ram=4191.9, own=4000)] * 3, H, ""),
            ("held, tonight's machine resumes with the model loaded", H, [s(ram=6382, own=7978)] * 3, R,
             "pressure cleared"),
            ("held, ram unreadable clears", H, [s(ram=None, own=8000)] * 3, R, "pressure cleared"),
            ("held, one old sample left under the resume level", H,
             [s(ram=4000, own=4000), s(ram=6000, own=4000), s(ram=6000, own=4000)], H, ""),
            ("running, an old sample left under the hold level", R,
             [s(ram=1000, own=4000), s(ram=6000, own=4000), s(ram=6000, own=4000)], R, ""),
            ("the stop reads available ram, ollama's included", R, [s(ram=2000, own=9000), s(ram=1000, own=9000)],
             X, "ram 1000 MB available"),
            ("available ram at the stop level, ollama's included", R, [s(ram=2048, own=9000)] * 2, R, ""),
        ]
        for case, state, recent, want, reason in table:
            with self.subTest(case):
                self.assertEqual(guard.step(TH, state, recent, False, False), (want, reason))

    def test_ram_left_is_available_ram_plus_ollamas_private_working_set(self) -> None:
        self.assertEqual(guard.ram_left_mb(s(ram=4021.1, own=7977.7)), 11998.8)
        self.assertEqual(guard.ram_left_mb(s(ram=4021.1, own=None)), 4021.1)
        self.assertEqual(guard.ram_left_mb(s(ram=4021.1, own=0.0)), 4021.1)
        self.assertIsNone(guard.ram_left_mb(s(ram=None, own=7977.7)))
        self.assertEqual(guard.ram_left_mb(s(ram=0.04, own=0.04)), 0.1, "rounded to a tenth")

    def test_without_a_known_need_the_free_memory_holds_nothing(self) -> None:
        th = guard.Thresholds(interval=5.0, window=15.0)
        self.assertEqual(guard.step(th, guard.RUN, [s(free=10)], False, False), (guard.RUN, ""))
        self.assertEqual(guard.step(th, guard.RUN, [s(on_gpu=False)], False, False), (guard.RUN, ""))

    def test_what_still_blocks_a_resume(self) -> None:
        self.assertEqual(guard.not_cleared(TH, [OK]), ["window"])
        self.assertEqual(guard.not_cleared(TH, [OK] * 3), [])
        held = [s(cpu=80, ram=7000, gpu=76, free=100, others=5000, util=35, used=5000)] * 3
        self.assertEqual(guard.not_cleared(TH, held), list(guard.CONDITIONS[:-2]))
        self.assertEqual(guard.not_cleared(TH, [OK, s(used=None), OK]), ["gpu_unreadable"])

    def test_samples_and_thresholds_cannot_change(self) -> None:
        with self.assertRaises(dataclasses.FrozenInstanceError):
            OK.cpu_pct = 1.0
        with self.assertRaises(dataclasses.FrozenInstanceError):
            TH.cpu_hold = 1.0

    def test_the_window_counts_whole_samples(self) -> None:
        self.assertEqual(guard.Thresholds().samples, 12)
        self.assertEqual(guard.Thresholds(interval=5, window=61).samples, 13)
        self.assertEqual(guard.Thresholds(interval=5, window=5).samples, 1)

    def test_thresholds_that_cannot_work_are_refused(self) -> None:
        guard.Thresholds().check()
        guard.Thresholds(interval=0.5, window=0.5, stop_samples=1, vram_ceiling_mb=0.5).check()
        guard.Thresholds(interval=5, window=10, stop_samples=2).check()
        with self.assertRaisesRegex(ValueError, "^stop_samples must be at most the 2 samples of one window$"):
            guard.Thresholds(interval=5, window=10, stop_samples=3).check()
        with self.assertRaisesRegex(ValueError, "^stop_samples must be at most the 12 samples of one window$"):
            guard.Thresholds(stop_samples=13).check()
        for change, text in (({"interval": 0}, "interval must be above 0, window at least one interval, stop_samples"
                                               " 1 or more"),
                             ({"cpu_resume": 90}, "each resume level must be below its hold level"),
                             ({"ram_stop_mb": 6144}, "RAM levels must rise from stop to hold to resume"),
                             ({"vram_ceiling_mb": 0}, "the GPU memory ceiling must be above 0")):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, f"^{text}$"):
                guard.Thresholds(**change).check()
        bad = [{"interval": 0}, {"window": 1}, {"stop_samples": 0}, {"cpu_resume": 90},
               {"gpu_resume_c": 80}, {"ram_stop_mb": 6144}, {"ram_resume_mb": 6144},
               {"others_vram_resume_mb": 4608}, {"others_util_resume": 45}, {"vram_ceiling_mb": 0}]
        for change in bad:
            with self.subTest(change=change), self.assertRaises(ValueError):
                guard.Thresholds(**change).check()

    def test_the_summary_gives_min_median_and_peak_and_time_by_reason(self) -> None:
        samples = [s(cpu=10, gpu=None), s(cpu=30, gpu=None), s(cpu=20, gpu=None)]
        out = guard.summary(samples, 12.34, {"vram_need": 10.36, "cpu": 2.0}, {"holds": 1, "resumes": 1, "stops": 0})
        self.assertEqual(out["cpu_pct"], {"min": 10, "median": 20, "peak": 30})
        self.assertIsNone(out["gpu_temp_c"])
        self.assertEqual((out["samples"], out["held_s"], out["holds"]), (3, 12.3, 1))
        self.assertEqual(out["held_s_by_reason"], {"cpu": 2.0, "vram_need": 10.4})
        self.assertEqual(list(out["held_s_by_reason"]), ["cpu", "vram_need"])
        self.assertEqual(set(out) - {"samples", "held_s", "held_s_by_reason", "holds", "resumes", "stops"},
                         set(guard.METRICS))


class Gpu(unittest.TestCase):
    def test_the_models_need_is_its_files_its_kv_cache_and_the_margin(self) -> None:
        # 16 attention layers of 4 KV heads, 512 bytes of key and value, 2 bytes each: 64 KiB a token.
        self.assertEqual(guard.model_need_mb(QWEN_SIZE, QWEN_INFO, 16384, 2048),
                         round(QWEN_SIZE / 2**20 + 1024 + 2048, 1))
        self.assertEqual(guard.model_need_mb(QWEN_SIZE, QWEN_INFO, 32768, 0), round(QWEN_SIZE / 2**20 + 2048, 1))
        plain = {"general.architecture": "llama", "llama.block_count": 32, "llama.attention.head_count_kv": 8,
                 "llama.attention.key_length": 128, "llama.attention.value_length": 128}
        self.assertEqual(guard.model_need_mb(2**30, plain, 8192, 0), 1024 + 32 * 8 * 256 * 2 * 8192 / 2**20)
        no_kv = {**plain, "llama.attention.head_count": 32}
        del no_kv["llama.attention.head_count_kv"]
        self.assertEqual(guard.model_need_mb(2**30, no_kv, 1024, 0), 1024 + 32 * 32 * 256 * 2 * 1024 / 2**20)
        self.assertEqual(guard.model_need_mb(1, plain, 1, 0), round((1 + 32 * 8 * 256 * 2) / 2**20, 1))
        no_layers = {k: v for k, v in plain.items() if k != "llama.block_count"}
        with self.assertRaises(ValueError):
            guard.model_need_mb(2**30, no_layers, 1024, 0)
        no_heads = {k: v for k, v in plain.items() if "head_count" not in k}
        with self.assertRaises(ValueError):
            guard.model_need_mb(2**30, no_heads, 1024, 0)
        only_key = {**plain, "llama.attention.value_length": None}
        self.assertEqual(guard.model_need_mb(2**30, only_key, 1024, 0), 1024 + 32 * 8 * 128 * 2 * 1024 / 2**20)
        with self.assertRaisesRegex(ValueError, "^cannot size the model: x gives no head counts or key and value "
                                                "lengths$"):
            guard.model_need_mb(1, {"general.architecture": "x"}, 1, 0)
        for info, size, ctx in (({"general.architecture": "x"}, 1, 1), (plain, 0, 1), (plain, 1, 0),
                                ({**plain, "llama.attention.key_length": 0, "llama.attention.value_length": 0}, 1, 1)):
            with self.subTest(info=info, size=size, ctx=ctx), self.assertRaises(ValueError):
                guard.model_need_mb(size, info, ctx, 0)

    def test_other_programs_gpu_memory_is_the_total_less_what_ollamas_processes_hold(self) -> None:
        mine = {"name": "m:1", "model": "m:1", "size": 18 * 2**30, "size_vram": 18 * 2**30}
        # (used, total, /api/ps, model, Ollama's processes' MB)
        #   -> (ollama, others, free for the model, on the GPU, Ollama's other models)
        table = [
            ((9200.0, 24564.0, [], "m:1", 0.0), (0.0, 9200.0, 15364.0, None, 0.0)),
            ((20000.0, 24564.0, [mine], "m:1", 18432.0), (18432.0, 1568.0, 22996.0, True, 0.0)),
            # Ollama's processes hold more than size_vram: the KV cache and the CUDA context.
            ((21807.0, 24564.0, [mine], "m:1", 18838.0), (18838.0, 2969.0, 21595.0, True, 0.0)),
            ((20000.0, 24564.0, [{**mine, "size_vram": 2**30}], "m:1", 1024.0), (1024.0, 18976.0, 5588.0, False, 0.0)),
            ((20000.0, 24564.0, [{**mine, "name": "o:1", "model": "o:1"}], "m:1", 18432.0),
             (18432.0, 1568.0, 4564.0, None, 18432.0)),
            ((20000.0, 24564.0, [{**mine, "name": "alias"}], "m:1", 18432.0), (18432.0, 1568.0, 22996.0, True, 0.0)),
            ((20000.0, 24564.0, [{**mine, "model": "other"}], "m:1", 18432.0), (18432.0, 1568.0, 22996.0, True, 0.0)),
            ((100.0, 24564.0, [mine], "m:1", 18432.0), (18432.0, None, None, True, 0.0)),
            ((None, 24564.0, [mine], "m:1", 18432.0), (18432.0, None, None, True, 0.0)),
            ((9200.0, None, [], "m:1", 0.0), (0.0, None, None, None, 0.0)),
            ((9200.0, 24564.0, [mine], "m:1", None), (None, None, None, True, 0.0)),
            ((9200.0, 24564.0, None, "m:1", 0.0), (None, None, None, None, None)),
            ((9200.0, 24564.0, [{"name": "m:1", "model": "m:1", "size": 0, "size_vram": 0}], "m:1", 0.0),
             (0.0, 9200.0, 15364.0, False, 0.0)),
            ((9200.0, 24564.0, [{"name": "m:1"}], "m:1", 0.0), (None, None, None, None, None)),
            ((9200.0, 24564.0, [{"name": "m:1", "size_vram": 5}], "m:1", 0.0), (0.0, 9200.0, 15364.0, False, 0.0)),
            ((9200.0, 24564.0, [{"name": "m:1", "size": 1}], "m:1", 0.0), (None, None, None, None, None)),
            ((9200.0, 24564.0, [{"name": "m:1", "size": 1, "size_vram": 0}], "m:1", 0.0),
             (0.0, 9200.0, 15364.0, False, 0.0)),
            ((9200.0, 24564.0, [{"name": "m:1", "size": 1, "size_vram": 1}], "m:1", 0.0), (0.0, 9200.0, 15364.0, True, 0.0)),
            ((9200.3, 24564.0, [], "m:1", 0.0), (0.0, 9200.3, 15363.7, None, 0.0)),
            ((9200.37, 24564.0, [], "m:1", 0.0), (0.0, 9200.4, 15363.6, None, 0.0)),
            ((9200.0, 24564.33, [], "m:1", 0.0), (0.0, 9200.0, 15364.3, None, 0.0)),
            ((9200.0, 24564.0, [], "m:1", 1.25), (1.25, 9198.8, 15365.2, None, 0.0)),
            # Another model loaded in Ollama by hand: its memory is not free for the pilot's model.
            ((13969.0, 24564.0, [{"name": "o:1", "size": 11 * 2**30, "size_vram": 11 * 2**30}], "m:1", 11000.0),
             (11000.0, 2969.0, 10331.0, None, 11264.0)),
            ((21000.0, 24564.0, [mine, {"name": "o:1", "size_vram": int(1.25 * 2**20)}], "m:1", 18000.0),
             (18000.0, 3000.0, 21562.8, True, 1.2)),
            # Ollama's processes reading more than the GPU's whole use: not to be believed.
            ((9200.0, 24564.0, [], "m:1", 9456.0), (9456.0, 0.0, 24564.0, None, 0.0)),
            ((9200.0, 24564.0, [], "m:1", 9456.1), (9456.1, None, None, None, 0.0)),
        ]
        for args, want in table:
            with self.subTest(args=args):
                self.assertEqual(guard.gpu_view(*args), want)

    def test_ollamas_memory_counts_only_when_it_holds_still_across_nvidia_smi(self) -> None:
        self.assertEqual(guard.steady(18000.0, 18000.0), 18000.0)
        self.assertEqual(guard.steady(18000.0, 18256.0), 18256.0)
        self.assertEqual(guard.steady(18256.0, 18000.0), 18000.0)
        self.assertIsNone(guard.steady(18000.0, 18256.1), "a load moving memory under the reading")
        self.assertIsNone(guard.steady(18256.1, 18000.0), "an unload moving memory under the reading")
        self.assertIsNone(guard.steady(None, 18000.0))
        self.assertIsNone(guard.steady(18000.0, None))

    def test_ollamas_gpu_memory_is_its_processes_dedicated_memory(self) -> None:
        luid = "luid_0x00000000_0x0001673C_phys_0"
        items = [(f"pid_27388_{luid}", 18840 * 2**20), (f"pid_1928_{luid}", 8638 * 2**20),
                 (f"pid_44644_{luid}", 1.25 * 2**20), ("not a process", 2**30)]
        gpu = (0, 0x1673C)
        self.assertEqual(guard.process_vram_mb(items, {27388, 44644}, gpu), 18841.2)
        self.assertEqual(guard.process_vram_mb(items, {27388}, gpu), 18840.0)
        self.assertEqual(guard.process_vram_mb(items, set(), gpu), 0.0)
        self.assertIsNone(guard.process_vram_mb([], {27388}, gpu), "no counters is unreadable")
        self.assertIsNone(guard.process_vram_mb([("not a process", 1.0)], {27388}, gpu))
        self.assertEqual(guard.process_vram_mb([("not a process", 1.0), (f"pid_5_{luid}", 2**20)], {5}, gpu), 1.0)
        self.assertIsNone(guard.process_vram_mb(items, {27388}, None), "the GPU's adapter not known")
        self.assertIsNone(guard.process_vram_mb(items, {27388}, (1, 0x1673C)), "the high word counts")
        # No counter names the adapter, as after a driver restart gives it a new id: unknown, not 0.
        self.assertIsNone(guard.process_vram_mb(items, {27388}, (0, 0x99999)))
        self.assertEqual(guard.process_vram_mb([(f"pid_5_{luid}", 0.0)], {27388}, gpu), 0.0, "named, Ollama absent")

    def test_an_unexpected_api_ps_reads_as_unknown(self) -> None:
        mine = {"name": "m:1", "model": "m:1", "size": 2**30, "size_vram": 2**30}
        unknown = (None, None, None, None, None)
        for ps in (None, {"models": []}, [None], ["m:1"], [{"name": "o:1", "size_vram": None}],
                   [mine, {"name": "o:1", "size_vram": "1"}], [{"name": "o:1", "size_vram": 1.5}],
                   [{"name": "o:1", "size_vram": True}], [{"name": "o:1", "size_vram": -1}]):
            with self.subTest(ps=ps):
                self.assertEqual(guard.gpu_view(4000.0, 24564.0, ps, "m:1", 1000.0), unknown)
        self.assertEqual(guard.gpu_view(4000.0, 24564.0, [mine, {"name": "o:1", "size_vram": 0}], "m:1", 1100.0),
                         (1100.0, 2900.0, 21664.0, True, 0.0))
        self.assertFalse(guard.is_count(False))
        self.assertTrue(guard.is_count(0))

    def test_only_runners_ollama_started_are_ollamas(self) -> None:
        procs = [{"pid": 2, "ppid": 1, "name": "ollama.exe", "created": 100},
                 {"pid": 3, "ppid": 2, "name": "llama-server.exe", "created": 200},
                 {"pid": 4, "ppid": 2, "name": "Ollama.exe", "created": 100},
                 {"pid": 5, "ppid": 9, "name": "llama-server.exe", "created": 200},
                 {"pid": 6, "ppid": 1, "name": "ollama app.exe", "created": 100},
                 {"pid": 7, "ppid": 6, "name": "llama-server.exe", "created": 200},
                 {"pid": 8, "ppid": 2, "name": "game.exe", "created": 200},
                 {"pid": 9, "ppid": 1, "name": "LLAMA-SERVER.EXE", "created": 100}]
        self.assertEqual(guard.ollama_pids(procs), {2, 3, 4, 6})
        # A runner whose launcher exited, beside a newer ollama.exe that took the launcher's id.
        reused = [{"pid": 10, "ppid": 4, "name": "ollama.exe", "created": 200, "working_set": 1},
                  {"pid": 20, "ppid": 10, "name": "llama-server.exe", "created": 100, "working_set": 1}]
        self.assertEqual(guard.ollama_pids(reused), {10})
        same_tick = [dict(reused[0], created=100), reused[1]]
        self.assertEqual(guard.ollama_pids(same_tick), {10, 20}, "started in the same clock tick")
        # Windows' names are not case-sensitive, so a launcher spelled `Ollama.exe` is Ollama.
        upper = [{"pid": 10, "ppid": 1, "name": "Ollama.exe", "created": 100},
                 {"pid": 11, "ppid": 10, "name": "llama-server.exe", "created": 200}]
        self.assertEqual(guard.ollama_pids(upper), {10, 11})

    def test_the_ceiling_counts_what_is_used_now_while_a_load_is_unlisted(self) -> None:
        th = guard.Thresholds(vram_need_mb=19685.4)
        # A load past its projected need, before /api/ps lists the model.
        loading = s(used=24000.0, others=2969.0, on_gpu=None)
        self.assertEqual(guard.gpu_total_with_model(th, loading), 24000.0)
        self.assertIn("vram_ceiling", guard.holding(th, [loading] * 3))
        projected = s(used=5000.0, others=2969.0, on_gpu=None)
        self.assertEqual(guard.gpu_total_with_model(th, projected), 22654.4)
        self.assertEqual(guard.gpu_total_with_model(th, s(used=None, others=2969.0, on_gpu=None)), 22654.4)
        self.assertEqual(guard.gpu_total_with_model(th, s(used=24000.0, others=None, on_gpu=None)), 24000.0)
        self.assertEqual(guard.gpu_total_with_model(th, s(used=24000.0, other_models=None, on_gpu=None)), 24000.0)
        self.assertIsNone(guard.gpu_total_with_model(th, s(used=None, others=None, on_gpu=None)))
        self.assertTrue(guard.over_ceiling(th, s(used=23552.1, others=None, on_gpu=None)))
        self.assertFalse(guard.over_ceiling(th, s(used=23552.0, others=None, on_gpu=None)))
        self.assertFalse(guard.over_ceiling(th, s(used=None, others=None, on_gpu=None)))
        self.assertEqual(guard.gpu_total_with_model(th, s(used=21000.0, others=2969.0, on_gpu=True)), 21000.0)

    def test_the_gpu_is_the_one_nvidia_adapter(self) -> None:
        nv, amd, soft = 0x10DE, 0x1002, 0x1414
        cases = [
            ([], None),
            ([(nv, 0, 0x1673C)], (0, 0x1673C)),
            ([(nv, 0, 0x1673C), (amd, 0, 0x17A59), (soft, 0, 0x17A17)], (0, 0x1673C)),
            ([(amd, 0, 0x17A59), (soft, 0, 0x17A17)], None),
            ([(nv, 0, 0x1673C), (nv, 0, 0x1673C)], (0, 0x1673C)),
            ([(nv, 0, 0x1673C), (nv, 1, 0x1673C)], None),
        ]
        for adapters, want in cases:
            with self.subTest(adapters=adapters):
                self.assertEqual(guard.pick_nvidia(adapters), want)

    def test_ollamas_memory_on_another_gpu_is_not_taken_from_this_ones(self) -> None:
        # This GPU uses 4000 MiB: the desktop 3000 and Ollama 1000. Ollama holds 3000 more on a
        # second adapter, which nvidia-smi's figure for this GPU leaves out.
        items = [("pid_7_luid_0x00000000_0x0001673C_phys_0", 1000 * 2**20),
                 ("pid_7_luid_0x00000000_0x0002AAAA_phys_0", 3000 * 2**20),
                 ("pid_8_luid_0x00000000_0x0002AAAA_phys_0", 500 * 2**20)]
        this = guard.process_vram_mb(items, {7}, (0, 0x1673C))
        self.assertEqual(this, 1000.0)
        self.assertEqual(guard.gpu_view(4000.0, 24564.0, [], "m:1", this)[1], 3000.0)
        self.assertEqual(guard.process_vram_mb(items, {7}, (0, 0x2AAAA)), 3000.0)
        self.assertEqual(guard.process_vram_mb(items[:1] + items[2:], {7}, (0, 0x1673C)), 1000.0)
        # The adapter not known, as with two NVIDIA GPUs: even memory on one adapter alone may be
        # the second GPU's, so the reading is unknown and the guard holds.
        for some in (items, items[:1], items[1:], [("pid_7_luid_0x00000000_0x0002AAAA_phys_0", 0.0)]):
            self.assertIsNone(guard.process_vram_mb(some, {7, 8}, None))
        self.assertIsNone(guard.gpu_view(4000.0, 24564.0, [], "m:1", None)[1])

    def test_other_programs_gpu_use_leaves_out_ollamas_processes(self) -> None:
        e0 = "luid_0x00000000_0x0001673C_phys_0_eng_0"
        e1 = "luid_0x00000000_0x0001673C_phys_0_eng_1"
        gpu = (0, 0x1673C)
        items = [(f"pid_10_{e0}_engtype_3D", 40.0), (f"pid_11_{e0}_engtype_3D", 15.0),
                 (f"pid_12_{e1}_engtype_Compute", 90.0), (f"pid_13_{e1}_engtype_Compute", 5.0),
                 ("not an engine", 99.0)]
        self.assertEqual(guard.others_gpu_util(items, {12}, gpu), 55.0)
        self.assertEqual(guard.others_gpu_util(items, set(), gpu), 95.0)
        self.assertEqual(guard.others_gpu_util(items, {10, 11, 12, 13}, gpu), 0.0)
        two = [(f"pid_1_{e0}_engtype_3D", 80.0), (f"pid_2_{e0}_engtype_3D", 70.0)]
        self.assertEqual(guard.others_gpu_util(two, set(), gpu), 100.0)
        self.assertEqual(guard.others_gpu_util([(f"pid_1_{e0}_engtype_3D", 40.33), (f"pid_2_{e0}_engtype_3D", 15.0)],
                                               set(), gpu), 55.3)
        first = [("not an engine", 1.0), (f"pid_12_{e0}_engtype_3D", 90.0), (f"pid_10_{e0}_engtype_3D", 30.0)]
        self.assertEqual(guard.others_gpu_util(first, {12}, gpu), 30.0, "an Ollama engine first skips only itself")
        self.assertIsNone(guard.others_gpu_util([], set(), gpu))
        self.assertIsNone(guard.others_gpu_util([("no engine", 1.0)], set(), gpu))

    def test_other_programs_gpu_use_is_on_the_gpu_nvidia_smi_reads(self) -> None:
        gpu = (0, 0x1673C)
        here = "luid_0x00000000_0x0001673C_phys_0_eng_0_engtype_3D"
        igpu = "luid_0x00000000_0x00017A59_phys_0_eng_0_engtype_VideoDecode"
        video = [(f"pid_10_{here}", 5.0), (f"pid_20_{igpu}", 95.0)]
        self.assertEqual(guard.others_gpu_util(video, set(), gpu), 5.0, "a video on the integrated GPU")
        self.assertEqual(guard.others_gpu_util(video, set(), (0, 0x17A59)), 95.0)
        # No counter names the adapter: unknown, not idle.
        self.assertIsNone(guard.others_gpu_util(video, set(), (0, 0x99999)))
        self.assertIsNone(guard.others_gpu_util(video, set(), (1, 0x1673C)), "the high word counts")
        # The adapter not known: busy engines on two adapters cannot be told apart.
        self.assertIsNone(guard.others_gpu_util(video, set(), None))
        self.assertEqual(guard.others_gpu_util([(f"pid_10_{here}", 5.0), (f"pid_20_{igpu}", 0.0)], set(), None), 5.0)
        self.assertEqual(guard.others_gpu_util([(f"pid_10_{here}", 0.0), (f"pid_20_{igpu}", 0.0)], set(), None), 0.0)
        self.assertIsNone(guard.others_gpu_util([(f"pid_10_{here}", 5.0), (f"pid_20_{igpu}", 0.5)], set(), None))

    def test_the_scenario_or_plan_names_the_model_and_its_context(self) -> None:
        pilot = HERE.parent / "pilot"
        self.assertEqual(guard.read_scenario_model(pilot / "plan.json"), ("qwen3.6:27b-q4_K_M", 32768))
        self.assertEqual(guard.read_scenario_model(pilot / "scenarios" / "refused-reporting.json"),
                         ("qwen3.6:27b-q4_K_M", 32768))


class Readings(unittest.TestCase):
    def test_nvidia_smi_lines(self) -> None:
        self.assertEqual(guard.parse_nvidia("100, 23522, 24564, 39\n"), (100.0, 23522.0, 24564.0, 39.0))
        self.assertEqual(guard.parse_nvidia("7, 1, 2, 60\n5, 2, 3, 70\n"), (7.0, 1.0, 2.0, 60.0))
        self.assertEqual(guard.parse_nvidia("[N/A], 512, [N/A], 41"), (None, 512.0, None, 41.0))
        for bad in ("", "1, 2, 3", "1, 2, 3, 4, 5", "\n"):
            with self.subTest(bad=bad):
                self.assertEqual(guard.parse_nvidia(bad), (None, None, None, None))

    def test_cpu_busy_from_two_readings(self) -> None:
        self.assertEqual(guard.cpu_pct((100, 300, 100), (175, 400, 200)), 62.5)
        self.assertEqual(guard.cpu_pct((0, 0, 0), (100, 100, 0)), 0.0)
        self.assertEqual(guard.cpu_pct((0, 0, 0), (0, 50, 50)), 100.0)
        self.assertEqual(guard.cpu_pct((0, 0, 0), (1, 3, 0)), 66.7)
        self.assertEqual(guard.cpu_pct((0, 0, 0), (0, 1, 0)), 100.0)
        self.assertIsNone(guard.cpu_pct((5, 5, 5), (5, 5, 5)))

    def test_process_memory_by_name(self) -> None:
        procs = [{"name": "vmmemWSL", "working_set": 3 * 2**20}, {"name": "Ollama.exe", "working_set": 2**20},
                 {"name": "ollama app.exe", "working_set": 2**20},
                 {"name": "llama-server.exe", "working_set": 2**19}, {"name": "x.exe", "working_set": 2**30}]
        self.assertEqual(guard.memory_of(procs, guard.VM_NAMES), 3.0)
        self.assertEqual(guard.memory_of(procs, guard.OLLAMA_NAMES), 2.5)
        self.assertIsNone(guard.memory_of(procs, frozenset({"none.exe"})))
        self.assertEqual(guard.memory_of([{"name": "vmmemWSL", "working_set": int(1.234 * 2**20)}], guard.VM_NAMES), 1.2)


class FakeOs:
    BELOW_NORMAL = 0x4000

    def __init__(self, procs: list[dict], deny: set[int] = frozenset()) -> None:
        self.procs = procs
        self.deny = set(deny)
        self.classes = {p["pid"]: p.pop("class") for p in procs}
        self.calls: list[tuple] = []

    def processes(self) -> list[dict]:
        return list(self.procs)

    def get_priority(self, pid: int) -> int:
        if pid in self.deny:
            raise OSError(5, "access denied")
        return self.classes[pid]

    def set_priority(self, pid: int, cls: int) -> None:
        if pid in self.deny:
            raise OSError(5, "access denied")
        self.calls.append((pid, cls))
        self.classes[pid] = cls


def proc(pid: int, ppid: int, name: str, cls: int = NORMAL, created: int = 1) -> dict:
    return {"pid": pid, "ppid": ppid, "name": name, "created": created, "working_set": 2**20, "class": cls}


def machine_procs() -> list[dict]:
    return [proc(1, 0, "ollama app.exe"), proc(2, 1, "ollama.exe"), proc(3, 2, "llama-server.exe", ABOVE),
            proc(4, 0, "vmmemWSL"), proc(5, 9, "llama-server.exe"), proc(6, 2, "ollama.exe"),
            proc(7, 0, "code.exe")]


class Scratch(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="pm116-guard-")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.control = self.tmp / "control"
        self.control.mkdir()
        self.state = self.control / guard.PRIORITIES


class PrioritiesTest(Scratch):
    def test_only_the_vm_and_ollamas_runners_are_lowered_and_each_is_put_back(self) -> None:
        osapi = FakeOs(machine_procs())
        notes: list[dict] = []
        pr = guard.Priorities(osapi, self.state, notes.append)
        pr.lower(osapi.processes())
        below = guard.WindowsMachine.BELOW_NORMAL
        self.assertEqual(osapi.classes, {1: NORMAL, 2: NORMAL, 3: below, 4: below, 5: NORMAL, 6: below, 7: NORMAL})
        saved = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertEqual({(p["pid"], p["class"]) for p in saved}, {(3, ABOVE), (4, NORMAL), (6, NORMAL)})
        pr.lower(osapi.processes())
        self.assertEqual(len(osapi.calls), 3, "each process is lowered once")
        pr.restore()
        self.assertEqual(osapi.classes, {1: NORMAL, 2: NORMAL, 3: ABOVE, 4: NORMAL, 5: NORMAL, 6: NORMAL, 7: NORMAL})
        self.assertFalse(self.state.exists())
        below = guard.WindowsMachine.BELOW_NORMAL
        self.assertEqual(notes, [
            {"event": "lowered", "name": "llama-server.exe", "pid": 3, "was": ABOVE},
            {"event": "lowered", "name": "vmmemWSL", "pid": 4, "was": NORMAL},
            {"event": "lowered", "name": "ollama.exe", "pid": 6, "was": NORMAL},
            {"event": "restored", "name": "llama-server.exe", "pid": 3, "to": ABOVE},
            {"event": "restored", "name": "vmmemWSL", "pid": 4, "to": NORMAL},
            {"event": "restored", "name": "ollama.exe", "pid": 6, "to": NORMAL},
        ])
        self.assertEqual(below, 0x4000)
        self.assertEqual(pr.lowered, {})

    def test_a_runner_whose_launcher_exited_is_not_lowered_under_a_reused_pid(self) -> None:
        pr = guard.Priorities(FakeOs([]), self.state, lambda note: None)
        procs = [proc(10, 4, "ollama.exe", created=200), proc(20, 10, "llama-server.exe", created=100),
                 proc(30, 10, "ollama.exe", created=200), proc(40, 10, "llama-server.exe", created=300)]
        self.assertEqual([p["pid"] for p in pr.targets(procs)], [30, 40])
        upper = [proc(10, 1, "Ollama.exe", created=100), proc(11, 10, "llama-server.exe", created=200)]
        self.assertEqual([p["pid"] for p in pr.targets(upper)], [11], "a launcher spelled Ollama.exe")

    def test_a_process_the_guard_may_not_change_is_noted_once_and_skipped(self) -> None:
        osapi = FakeOs(machine_procs(), deny={4})
        notes: list[dict] = []
        pr = guard.Priorities(osapi, self.state, notes.append)
        pr.lower(osapi.processes())
        pr.lower(osapi.processes())
        denied = [n for n in notes if n["event"] == "not lowered"]
        self.assertEqual(denied, [{"event": "not lowered", "name": "vmmemWSL", "pid": 4, "error": "[Errno 5] access denied"}])
        self.assertNotIn(4, {p["pid"] for p in json.loads(self.state.read_text(encoding="utf-8"))})
        self.assertEqual(osapi.classes[4], NORMAL)

    def test_a_failed_lowering_leaves_nothing_to_restore(self) -> None:
        osapi = FakeOs([proc(1, 0, "vmmemWSL")])
        osapi.set_priority = lambda pid, cls: (_ for _ in ()).throw(OSError(5, "access denied"))
        pr = guard.Priorities(osapi, self.state, lambda r: None)
        pr.lower(osapi.processes())
        self.assertEqual(pr.lowered, {})
        self.assertEqual(json.loads(self.state.read_text(encoding="utf-8")), [])

    def test_only_the_same_live_process_is_put_back(self) -> None:
        osapi = FakeOs(machine_procs())
        notes: list[dict] = []
        pr = guard.Priorities(osapi, self.state, notes.append)
        pr.lower(osapi.processes())
        # The runner 3 has exited and its pid was reused; the runner 6 has exited.
        osapi.procs = [p for p in osapi.procs if p["pid"] not in (3, 6)] + [{**proc(3, 0, "other.exe", created=2)}]
        osapi.classes[3] = NORMAL
        osapi.calls.clear()
        pr.restore()
        self.assertEqual(osapi.calls, [(4, NORMAL)])

    def test_a_restore_that_fails_is_noted_and_the_rest_go_on(self) -> None:
        osapi = FakeOs(machine_procs())
        notes: list[dict] = []
        pr = guard.Priorities(osapi, self.state, notes.append)
        pr.lower(osapi.processes())
        osapi.deny = {3}
        left = pr.restore()
        self.assertEqual([p["pid"] for p in left], [3])
        self.assertEqual(notes[3:], [
            {"event": "not restored", "name": "llama-server.exe", "pid": 3, "error": "[Errno 5] access denied"},
            {"event": "restored", "name": "vmmemWSL", "pid": 4, "to": NORMAL},
            {"event": "restored", "name": "ollama.exe", "pid": 6, "to": NORMAL},
        ])
        self.assertEqual(osapi.classes[4], NORMAL)
        # The one Windows refused stays in the state file for a later --restore.
        self.assertEqual([p["pid"] for p in json.loads(self.state.read_text(encoding="utf-8"))], [3])
        osapi.deny = set()
        self.assertEqual(pr.restore(), [])
        self.assertEqual(osapi.classes[3], ABOVE)
        self.assertFalse(self.state.exists())

    def test_a_kill_while_lowering_leaves_the_process_in_the_state_file(self) -> None:
        osapi = FakeOs([proc(1, 0, "vmmemWSL")])

        def killed(pid: int, cls: int) -> None:
            raise KeyboardInterrupt

        osapi.set_priority = killed
        pr = guard.Priorities(osapi, self.state, lambda r: None)
        with self.assertRaises(KeyboardInterrupt):
            pr.lower(osapi.processes())
        self.assertEqual([p["pid"] for p in json.loads(self.state.read_text(encoding="utf-8"))], [1])

    def test_the_state_file_is_written_whole(self) -> None:
        osapi = FakeOs(machine_procs())
        guard.Priorities(osapi, self.state, lambda r: None).lower(osapi.processes())
        self.assertEqual(sorted(p.name for p in self.control.iterdir()), [guard.PRIORITIES])

    def test_a_state_file_that_cannot_be_read_is_refused(self) -> None:
        self.state.write_text("[{", encoding="utf-8")
        with self.assertRaises(ValueError) as caught:
            guard.Priorities(FakeOs([]), self.state, lambda r: None).load()
        self.assertEqual(str(caught.exception), f"{self.state} cannot be read (JSONDecodeError); check each "
                                                 "process's priority by hand, then delete it")
        for text in ("[{", "[1]", '[{"pid": 1}]'):
            with self.subTest(text=text):
                self.state.write_text(text, encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "cannot be read .*; check each process's priority by hand, "
                                                        "then delete it$"):
                    guard.Priorities(FakeOs([]), self.state, lambda r: None).load()

    def test_lowering_and_restoring_never_run_at_once(self) -> None:
        osapi = FakeOs(machine_procs())
        pr = guard.Priorities(osapi, self.state, lambda r: None)
        inside = threading.Event()
        go_on = threading.Event()
        real_get = osapi.get_priority

        def slow_get(pid: int) -> int:
            inside.set()
            go_on.wait(5)
            return real_get(pid)

        osapi.get_priority = slow_get
        lowering = threading.Thread(target=pr.lower, args=(osapi.processes(),), daemon=True)
        lowering.start()
        inside.wait(5)
        restoring = threading.Thread(target=pr.restore, daemon=True)
        restoring.start()
        restoring.join(0.2)
        self.assertTrue(restoring.is_alive(), "restore waits while lower runs")
        go_on.set()
        lowering.join(5)
        restoring.join(5)
        self.assertEqual(osapi.classes, {1: NORMAL, 2: NORMAL, 3: ABOVE, 4: NORMAL, 5: NORMAL, 6: NORMAL, 7: NORMAL})
        self.assertFalse(self.state.exists())

    def test_a_restore_with_nothing_lowered_does_nothing(self) -> None:
        osapi = FakeOs(machine_procs())
        guard.Priorities(osapi, self.state, lambda r: None).restore()
        self.assertEqual(osapi.calls, [])
        self.assertFalse(self.state.exists())

    def test_a_process_that_appears_later_is_lowered_after_ones_already_lowered(self) -> None:
        osapi = FakeOs([proc(1, 0, "vmmemWSL")])
        pr = guard.Priorities(osapi, self.state, lambda r: None)
        pr.lower(osapi.processes())
        osapi.procs.append(proc(2, 0, "ollama.exe"))
        osapi.procs.append(proc(3, 2, "llama-server.exe"))
        osapi.classes.update({2: NORMAL, 3: ABOVE})
        pr.lower(osapi.processes())
        self.assertEqual(osapi.classes[3], guard.WindowsMachine.BELOW_NORMAL)

    def test_what_a_guard_left_lowered_is_read_back_and_restored(self) -> None:
        osapi = FakeOs(machine_procs())
        guard.Priorities(osapi, self.state, lambda r: None).lower(osapi.processes())
        later = guard.Priorities(osapi, self.state, lambda r: None)
        later.load()
        self.assertEqual(len(later.lowered), 3)
        later.restore()
        self.assertEqual(osapi.classes[3], ABOVE)
        empty = guard.Priorities(osapi, self.state, lambda r: None)
        empty.load()
        self.assertEqual(empty.lowered, {})


class FakeMachine:
    def __init__(self, samples: list, osapi: FakeOs) -> None:
        self.samples = list(samples)
        self.osapi = osapi

    def sample(self) -> guard.Sample:
        item = self.samples.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    def processes(self) -> list[dict]:
        return self.osapi.processes()


class FakeChild:
    """Runs for `ticks` polls, then exits with `code`. `on_wait` sees the control folder when
    the guard waits for it, as the runner would."""

    def __init__(self, ticks: int, code: int = 0, on_wait=None, timeouts: int = 0) -> None:  # noqa: ANN001
        self.ticks, self.code, self.on_wait, self.timeouts = ticks, code, on_wait, timeouts
        self.returncode: int | None = None
        self.waits: list[float | None] = []

    def poll(self) -> int | None:
        if self.ticks <= 0:
            self.returncode = self.code
            return self.code
        self.ticks -= 1
        return None

    def wait(self, timeout: float | None = None) -> int:
        self.waits.append(timeout)
        if self.timeouts:
            self.timeouts -= 1
            raise subprocess.TimeoutExpired("runner", timeout)
        if self.on_wait:
            self.on_wait()
        self.ticks = 0
        self.returncode = self.code
        return self.code


class GuardRun(Scratch):
    def setUp(self) -> None:
        super().setUp()
        self.said: list[str] = []
    def make(self, samples: list, child: FakeChild, sleeps: list | None = None) -> tuple[guard.Guard, FakeOs]:
        osapi = FakeOs(machine_procs())
        log = self.tmp / "guard.jsonl"
        clock = iter(range(0, 10_000, 5))
        pending = list(sleeps or [])

        def sleep(_s: float) -> None:
            if pending:
                item = pending.pop(0)
                if item is not None:
                    raise item

        g = guard.Guard(TH, self.control, log, FakeMachine(samples, osapi), None, child,
                        clock=lambda: next(clock), sleep=sleep, wall=lambda: 1.23456, say=self.said.append)
        g.priorities = guard.Priorities(osapi, self.state, g.log)
        return g, osapi

    def records(self) -> list[dict]:
        return [json.loads(line) for line in (self.tmp / "guard.jsonl").read_text(encoding="utf-8").splitlines()]

    def assert_put_back(self, osapi: FakeOs, left: list[str] | None = None) -> None:
        self.assertEqual(osapi.classes, {1: NORMAL, 2: NORMAL, 3: ABOVE, 4: NORMAL, 5: NORMAL, 6: NORMAL, 7: NORMAL})
        self.assertFalse(self.state.exists())
        self.assertEqual(sorted(p.name for p in self.control.iterdir()), left or [])

    def test_every_way_out_restores_the_priorities_and_clears_the_guards_files(self) -> None:
        seen: dict[str, list[str]] = {}

        def watch(case: str):  # noqa: ANN202
            return lambda: seen.setdefault(case, sorted(p.name for p in self.control.iterdir() if p.name != guard.PRIORITIES))

        # (case, samples, child, sleep raises, result: exit code or raised, guard files while it waits)
        table = [
            ("the command ends", [OK] * 3, FakeChild(3, 0), [], 0, None),
            ("the command fails", [OK], FakeChild(1, 7), [], 7, None),
            ("a severe stop", [OK, s(ram=1000), s(ram=1000)], FakeChild(3, 130), [], 130, None),
            ("Ctrl-C", [OK] * 3, FakeChild(5, 130, watch("Ctrl-C"), timeouts=2), [None, KeyboardInterrupt()], 130,
             [guard.GUARD_STOP]),
            ("a crash in sampling", [OK, RuntimeError("boom")], FakeChild(5, 130, watch("crash")), [], RuntimeError,
             [guard.GUARD_STOP]),
            ("Ctrl-C while waiting", [OK], FakeChild(5, 130, lambda: (_ for _ in ()).throw(KeyboardInterrupt())),
             [KeyboardInterrupt()], 1, None),
        ]
        for case, samples, child, sleeps, result, files in table:
            with self.subTest(case):
                for p in self.control.iterdir():
                    p.unlink()
                (self.tmp / "guard.jsonl").unlink(missing_ok=True)
                g, osapi = self.make(samples, child, sleeps)
                if isinstance(result, int):
                    self.assertEqual(g.run(), result)
                else:
                    with self.assertRaises(result):
                        g.run()
                # A command still running keeps its stop file, so it stops when it next looks.
                self.assert_put_back(osapi, [guard.GUARD_STOP] if case == "Ctrl-C while waiting" else [])
                records = self.records()
                self.assertEqual(records[0]["event"], "start")
                self.assertIn("summary", records[-1])
                self.assertTrue(any(r.get("event") == "lowered" for r in records))
                if files is not None:
                    self.assertEqual(seen[case.split()[0] if case == "Ctrl-C" else "crash"], files)
                if case == "Ctrl-C":
                    self.assertEqual(child.waits, [1, 1, 1], "the wait goes in one-second steps")
                    self.assertIn({"event": "stop", "reason": "Ctrl-C"},
                                  [{k: r[k] for k in ("event", "reason") if k in r} for r in records])
                if case == "Ctrl-C while waiting":
                    self.assertIn("stopped waiting for the command", [r.get("event") for r in records])

    def test_ctrl_c_and_ctrl_break_are_the_signals_ignored(self) -> None:
        want = (signal.SIGINT, signal.SIGBREAK) if hasattr(signal, "SIGBREAK") else (signal.SIGINT,)
        self.assertEqual(guard.CTRL_SIGNALS, want)

    def test_ctrl_c_is_ignored_while_the_priorities_go_back(self) -> None:
        g, osapi = self.make([OK], FakeChild(1))
        seen = []
        real = g.priorities.restore
        g.priorities.restore = lambda: (seen.append(signal.getsignal(signal.SIGINT)), real())[1]
        self.addCleanup(signal.signal, signal.SIGINT, signal.getsignal(signal.SIGINT))

        def before(*_: object) -> None:
            pass

        signal.signal(signal.SIGINT, before)
        g.run()
        self.assertEqual(seen, [signal.SIG_IGN])
        self.assertEqual(signal.getsignal(signal.SIGINT), before)

    def test_a_log_that_cannot_be_written_still_puts_everything_back(self) -> None:
        g, osapi = self.make([OK, RuntimeError("boom")], FakeChild(5, 0))
        g.prepare()
        real = g.log

        def log(record: dict) -> None:
            if "sample" not in record:
                raise OSError(5, "cannot write")
            real(record)

        g.log = log
        with self.assertRaisesRegex(RuntimeError, "^boom$"):
            g.run()
        self.assert_put_back(osapi)

    def test_a_crash_in_the_priorities_still_restores_what_was_lowered(self) -> None:
        g, osapi = self.make([OK] * 3, FakeChild(3, 0))
        real = g.priorities.lower
        calls = {"n": 0}

        def lower(procs: list[dict]) -> None:
            calls["n"] += 1
            if calls["n"] == 2:
                raise OSError(1, "no")
            real(procs)

        g.priorities.lower = lower
        with self.assertRaises(OSError):
            g.run()
        self.assert_put_back(osapi)
        crash = [r for r in self.records() if r.get("event") == "guard error"]
        self.assertEqual([r["error"] for r in crash], ["PermissionError(1, 'no')"])

    def test_hold_resume_and_stop_write_the_files_the_runner_reads_and_log_each(self) -> None:
        files: list[list[str]] = []
        hot, cool = s(gpu=85), s(gpu=60)
        samples = [OK, hot, hot, cool, cool, cool, s(ram=1000), s(ram=1000), OK]
        child = FakeChild(len(samples))
        g, osapi = self.make(samples, child)
        real_tick = g.tick

        def tick() -> None:
            real_tick()
            files.append(sorted(p.name for p in self.control.iterdir() if p.name != guard.PRIORITIES))

        g.tick = tick
        self.assertEqual(g.run(), 0)
        H, X = [guard.GUARD_HOLD], [guard.GUARD_STOP]
        self.assertEqual(files, [[], H, H, H, H, [], H, X, X])
        records = self.records()
        events = [(r["event"], r.get("reason")) for r in records if r.get("event") in ("hold", "resume", "stop")]
        self.assertEqual(events, [("hold", "gpu 85 C"), ("resume", "pressure cleared"),
                                  ("hold", "other programs leave 1000 MB of ram"), ("stop", "ram 1000 MB available")])
        self.assertEqual(sum(1 for r in records if "sample" in r), len(samples))
        logged = [(r["state"], r["blocking"]) for r in records if "sample" in r]
        gt, rm = ["gpu_temp"], ["ram"]
        self.assertEqual(logged, [("run", []), ("hold", gt), ("hold", gt), ("hold", gt), ("hold", gt), ("run", []),
                                  ("hold", rm), ("stop", []), ("stop", [])])
        total = records[-1]["summary"]
        self.assertEqual((total["holds"], total["resumes"], total["stops"], total["samples"]), (2, 1, 1, 9))
        self.assertEqual(total["held_s"], 25.0)
        self.assertEqual(total["held_s_by_reason"], {"gpu_temp": 20.0, "ram": 5.0})
        self.assertEqual(self.said[:2], ["guard: hold: gpu 85 C", "guard: resume: pressure cleared"])
        self.assertTrue(self.said[-1].startswith('guard summary: {"samples": 9,'))
        self.assertEqual(total["gpu_temp_c"]["peak"], 85.0)
        self.assertEqual(total["ram_avail_mb"]["min"], 1000.0)
        self.assert_put_back(osapi)

    def test_a_game_on_the_gpu_holds_the_pilot_and_the_summary_says_how_long_for_each_reason(self) -> None:
        game, clear = s(others=9200, util=55, free=15300), OK
        samples = [game] * 3 + [clear] * 4
        g, osapi = self.make(samples, FakeChild(len(samples)))
        self.assertEqual(g.run(), 0)
        records = self.records()
        self.assertEqual({r["t"] for r in records}, {1.235}, "every line carries the time, to the millisecond")
        holds = [r["reason"] for r in records if r.get("event") == "hold"]
        self.assertEqual(holds, ["gpu 15300 MB free for the model, needs 20000; gpu memory would reach 29200 MB, over the "
                                 "23552 MB ceiling; other programs use 9200 MB of gpu memory"])
        both = ["vram_need", "vram_ceiling", "others_vram"]
        three = ["vram_need", "vram_ceiling", "others_vram", "others_gpu_util"]
        self.assertEqual([r["blocking"] for r in records if "sample" in r], [both, both, three, three, both, [], []])
        total = records[-1]["summary"]
        self.assertEqual(total["held_s"], 25.0)
        self.assertEqual(total["held_s_by_reason"], {"others_gpu_util": 10.0, "others_vram": 25.0, "vram_ceiling": 25.0, "vram_need": 25.0})
        self.assertEqual(total["others_vram_mb"]["peak"], 9200.0)
        self.assert_put_back(osapi)

    def test_a_ceiling_hold_before_the_window_fills_names_its_reason(self) -> None:
        g, _ = self.make([s(others=4000)], FakeChild(1))
        g.run()
        self.assertEqual([r["blocking"] for r in self.records() if "sample" in r], [["vram_ceiling"]])

    def test_a_hold_before_the_window_fills_names_its_reason(self) -> None:
        g, _ = self.make([s(ram=5000)], FakeChild(1))
        g.run()
        self.assertEqual([r["blocking"] for r in self.records() if "sample" in r], [["ram"]])

    def test_the_hold_file_counts_as_its_own_reason(self) -> None:
        g, _ = self.make([OK] * 2, FakeChild(2))
        (self.control / "HOLD").write_text("")
        g.run()
        self.assertEqual(self.records()[-1]["summary"]["held_s_by_reason"], {"HOLD file": 10.0})

    def test_the_operators_files_hold_and_stop_and_are_never_removed(self) -> None:
        samples = [OK] * 6
        child = FakeChild(6)
        g, _ = self.make(samples, child)
        real_tick = g.tick
        n = {"i": 0}

        def tick() -> None:
            n["i"] += 1
            if n["i"] == 2:
                (self.control / "HOLD").write_text("")
            if n["i"] == 4:
                (self.control / "STOP").write_text("")
            real_tick()

        g.tick = tick
        g.run()
        reasons = [r.get("reason") for r in self.records() if r.get("event") in ("hold", "stop")]
        self.assertEqual(reasons, ["HOLD file", "STOP file"])
        self.assertEqual(sorted(p.name for p in self.control.iterdir()), ["HOLD", "STOP"])

    def test_a_guard_held_at_start_holds_until_a_full_window_clears(self) -> None:
        osapi = FakeOs(machine_procs())
        files: list[list[str]] = []
        log = self.tmp / "guard.jsonl"
        clock = iter(range(0, 10_000, 5))
        g = guard.Guard(TH, self.control, log, FakeMachine([OK] * 4, osapi), None, FakeChild(4),
                        clock=lambda: next(clock), sleep=lambda s: None, wall=lambda: 1.0, say=self.said.append,
                        held_at_start=True)
        g.priorities = guard.Priorities(osapi, self.state, g.log)
        g.prepare()
        self.assertEqual(sorted(p.name for p in self.control.iterdir()), [guard.GUARD_HOLD],
                         "held before the command starts")
        real_tick = g.tick
        g.tick = lambda: (real_tick(), files.append(sorted(p.name for p in self.control.iterdir()
                                                           if p.name != guard.PRIORITIES)))
        g.run()
        H = [guard.GUARD_HOLD]
        self.assertEqual(files, [H, H, [], []])
        records = self.records()
        self.assertEqual(records[0]["state"], "hold")
        self.assertEqual([r["blocking"] for r in records if "sample" in r], [["window"], ["window"], [], []])
        self.assertEqual(records[-1]["summary"]["held_s_by_reason"], {"window": 10.0})
        self.assertEqual(guard.Guard(TH, self.control, log, None, None, None).state, guard.RUN)

    def test_a_gpu_that_cannot_be_read_is_named_as_what_holds(self) -> None:
        g, _ = self.make([s(used=None)] * 3, FakeChild(3))
        g.state = guard.HOLD
        g.run()
        self.assertEqual([r["blocking"] for r in self.records() if "sample" in r][-1], ["gpu_unreadable"])

    def test_a_hold_that_becomes_a_stop_never_leaves_neither_file(self) -> None:
        g, _ = self.make([OK], FakeChild(0))
        g.state = guard.HOLD
        g.files()
        seen = []
        real_unlink = Path.unlink

        def unlink(path: Path, missing_ok: bool = False) -> None:
            seen.append(sorted(q.name for q in self.control.iterdir()))
            real_unlink(path, missing_ok=missing_ok)

        g.state = guard.STOP
        with mock.patch.object(Path, "unlink", unlink):
            g.files()
        self.assertEqual(seen[0], [guard.GUARD_HOLD, guard.GUARD_STOP])
        self.assertEqual(sorted(p.name for p in self.control.iterdir()), [guard.GUARD_STOP])

    def test_a_guard_makes_its_control_folder(self) -> None:
        self.control = self.tmp / "new" / "control"
        g, _ = self.make([OK], FakeChild(1))
        g.run()
        self.assertTrue(self.control.is_dir())

    def test_a_guard_starts_from_a_clean_control_folder(self) -> None:
        (self.control / guard.GUARD_STOP).write_text("old")
        (self.control / guard.GUARD_HOLD).write_text("old")
        seen: list[list[str]] = []
        child = FakeChild(1)
        g, _ = self.make([OK], child)
        real_tick = g.tick
        g.tick = lambda: (seen.append(sorted(p.name for p in self.control.iterdir() if p.name != guard.PRIORITIES)), real_tick())
        g.run()
        self.assertEqual(seen, [[]])


class Console(unittest.TestCase):
    def test_the_file_names_the_runner_reads(self) -> None:
        self.assertEqual((guard.GUARD_HOLD, guard.GUARD_STOP, guard.OPERATOR_HOLD, guard.OPERATOR_STOP, guard.PRIORITIES),
                         ("guard-hold", "guard-stop", "HOLD", "STOP", "priorities.json"))

    def test_closing_the_window_logging_off_or_shutting_down_puts_priorities_back(self) -> None:
        # (event, puts back and handles it)
        for event, closes in ((0, False), (1, False), (2, True), (3, False), (4, False), (5, True), (6, True)):
            with self.subTest(event=event):
                called = []
                self.assertEqual(guard.console_event(event, lambda: called.append(1)), closes)
                self.assertEqual(called, [1] if closes else [])


class Args(unittest.TestCase):
    def test_every_threshold_is_a_flag_with_its_default(self) -> None:
        base = ["--control", "c", "--log", "l", "--scenario", "p.json", "--ollama", "http://h:1"]
        ns, th, command = guard.parse_args([*base, "--", "wsl.exe", "-e", "true"])
        self.assertEqual(th, guard.Thresholds())
        self.assertEqual(command, ["wsl.exe", "-e", "true"])
        self.assertEqual((ns.control, ns.log, ns.scenario, ns.restore, ns.ollama),
                         (Path("c"), Path("l"), Path("p.json"), False, "http://h:1"))
        _, th, _ = guard.parse_args([*base, "--cpu-hold", "95", "--stop-samples", "3", "--ram-stop-mb", "1024",
                                     "--others-vram-hold-mb", "5000", "--vram-margin-mb", "1000", "--", "x"])
        self.assertEqual((th.cpu_hold, th.stop_samples, th.ram_stop_mb, th.others_vram_hold_mb, th.vram_margin_mb),
                         (95.0, 3, 1024.0, 5000.0, 1000.0))
        self.assertEqual(th.vram_need_mb, 0.0)
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            guard.parse_args([*base, "--vram-need-mb", "5", "--", "x"])
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            guard.parse_args(["--restore"])
        ns, _, command = guard.parse_args(["--control", "c", "--restore"])
        self.assertTrue(ns.restore)
        self.assertEqual(command, [])

    def test_a_guard_needs_a_log_a_scenario_a_command_and_sound_thresholds(self) -> None:
        full = ["--control", "c", "--log", "l", "--scenario", "p", "--ollama", "http://h:1", "--", "x"]
        guard.parse_args(full)
        for drop in ("--log", "--scenario", "--ollama", "--"):
            at = full.index(drop)
            argv = full[:at] + (full[at + 1:] if drop == "--" else full[at + 2:])
            if drop == "--":
                argv = full[:at]
            with self.subTest(drop=drop), self.assertRaises(SystemExit), \
                    contextlib.redirect_stderr(io.StringIO()) as err:
                guard.parse_args(argv)
            self.assertIn("error: give --log, --scenario, --ollama and the command to guard after --, or --restore",
                          err.getvalue())
        with self.assertRaises(ValueError):
            guard.parse_args([*full[:-2], "--cpu-resume", "95", "--", "x"])


class Stub(http.server.BaseHTTPRequestHandler):
    """A stand-in Ollama for the read-only calls: it answers each path from `replies`, and
    echoes a POST body under "got"."""

    replies: dict[str, bytes] = {}
    posted: list[tuple[str, dict]] = []

    def do_GET(self) -> None:  # noqa: N802
        self.answer(self.replies.get(self.path, b"{}"))

    def do_POST(self) -> None:  # noqa: N802
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.posted.append((self.path, json.loads(body)))
        reply = json.loads(self.replies.get(self.path, b"{}"))
        self.answer(json.dumps({**reply, "got": json.loads(body)}).encode())

    def answer(self, body: bytes) -> None:
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_: object) -> None:
        pass


class Served(unittest.TestCase):
    def serve(self, replies: dict[str, bytes]) -> str:
        handler = type("H", (Stub,), {"replies": replies, "posted": []})
        self.handler = handler
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_address[1]}"


class Ollama(Served):
    integration = True
    def test_a_read_is_a_get_or_a_post_of_json(self) -> None:
        url = self.serve({"/api/ps": b'{"models": [1]}', "/api/show": b'{"model_info": {}}'})
        self.assertEqual(guard.ollama_json(f"{url}/api/ps"), {"models": [1]})
        self.assertEqual(guard.ollama_json(f"{url}/api/show", {"model": "m"}),
                         {"model_info": {}, "got": {"model": "m"}})

    def test_the_need_is_read_from_tags_and_show(self) -> None:
        tags = json.dumps({"models": [{"name": "other:1", "size": 1}, {"name": "x", "model": "m:1", "size": QWEN_SIZE},
                                      {"name": "n:1", "size": QWEN_SIZE}]})
        url = self.serve({"/api/tags": tags.encode(), "/api/show": json.dumps({"model_info": QWEN_INFO}).encode()})
        self.assertEqual(guard.need_from_ollama(url, "m:1", 16384, 100), round(QWEN_SIZE / 2**20 + 1024 + 100, 1))
        self.assertEqual(self.handler.posted, [("/api/show", {"model": "m:1"})])
        self.assertEqual(guard.need_from_ollama(url, "n:1", 16384, 100), round(QWEN_SIZE / 2**20 + 1024 + 100, 1))
        with self.assertRaises(ValueError):
            guard.need_from_ollama(url, "missing:1", 16384, 100)

    def test_the_machine_reads_ollamas_models_or_none(self) -> None:
        machine = bare()
        machine.ollama = self.serve({"/api/ps": b'{"models": [{"name": "m:1"}]}'})
        self.assertEqual(machine._ps(), [{"name": "m:1"}])
        for replies in ({"/api/ps": b"not json"}, {"/api/ps": b'{"other": 1}'}):
            with self.subTest(replies=replies):
                machine.ollama = self.serve(replies)
                self.assertIsNone(machine._ps())
        machine.ollama = "http://[::1"  # not an address at all
        self.assertIsNone(machine._ps())


def bare() -> guard.WindowsMachine:
    """A WindowsMachine with none of its Windows calls set up, for the parts that need none."""
    machine = object.__new__(guard.WindowsMachine)
    machine.ctypes = ctypes
    machine.model = "m:1"
    machine.luid = (0, 1)
    return machine


class WindowsParts(unittest.TestCase):
    """The machine's parts that run anywhere, with its Windows calls given as fakes."""

    def test_integration_nvidia_smi_is_read_or_unknown(self) -> None:
        machine = bare()
        table = [
            ([sys.executable, "-c", "print('7, 100, 200, 41')"], (7.0, 100.0, 200.0, 41.0)),
            ([sys.executable, "-c", "print('7, 100, 200, 41'); raise SystemExit(3)"], (None, None, None, None)),
            ([str(Path(tempfile.gettempdir()) / "no-such-nvidia-smi")], (None, None, None, None)),
        ]
        for command, want in table:
            with self.subTest(command=command):
                machine.nvidia = command
                self.assertEqual(machine._gpu(), want)
        self.assertEqual(guard.NVIDIA_QUERY[1:], ["--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu",
                                                  "--format=csv,noheader,nounits"])

    def test_no_gpu_counters_read_as_none(self) -> None:
        machine = bare()
        machine.wintypes = None  # not read before the query is looked at
        machine.query = machine.memory_query = None
        self.assertEqual(machine.engine_items(), [])
        self.assertEqual(machine.memory_items(), [])

    def test_a_process_list_that_does_not_end_is_refused(self) -> None:
        machine = bare()

        class Nt:
            def NtQuerySystemInformation(self, kind, buf, size, need):  # noqa: ANN001, ANN201, N802
                # Every entry says the next is 8 bytes on, so the list never ends.
                pattern = ((8).to_bytes(4, "little") + bytes(4)) * (size // 8)
                ctypes.memmove(buf, pattern, len(pattern))
                return 0

        machine.ntdll = Nt()
        with self.assertRaises(OSError) as caught:
            machine.processes(size=400)
        self.assertEqual((caught.exception.errno, caught.exception.strerror), (0, "the process list does not end"))

    def test_a_sample_puts_the_readings_together(self) -> None:
        machine = bare()
        machine.times = (0, 0, 0)
        machine._times = lambda: (25, 50, 50)
        procs = [{"pid": 1, "ppid": 0, "name": "vmmemWSL", "created": 1, "working_set": 3 * 2**20, "private": 2**20},
                 {"pid": 2, "ppid": 0, "name": "ollama.exe", "created": 1, "working_set": 2**20, "private": 2**19},
                 {"pid": 3, "ppid": 2, "name": "llama-server.exe", "created": 1, "working_set": 2**20 + 2**18,
                  "private": 2**20 + 2**17},
                 {"pid": 4, "ppid": 0, "name": "other.exe", "created": 1, "working_set": 2**30, "private": 2**30},
                 {"pid": 5, "ppid": 4, "name": "llama-server.exe", "created": 1, "working_set": 7 * 2**20,
                  "private": 7 * 2**20}]
        machine.processes = lambda: procs
        machine._gpu = lambda: (60.0, 20000.0, 24564.0, 55.0)
        machine._ps = lambda: [{"name": "m:1", "model": "m:1", "size": 18 * 2**30, "size_vram": 18 * 2**30}]
        # Available RAM, read before and after the process list: the lower one counts.
        ram = [9000.0, 7000.0]
        machine._ram_avail_mb = lambda: ram.pop(0)
        eng = "luid_0x0_0x1_phys_0_eng_0_engtype_3D"
        mem = "luid_0x0_0x1_phys_0"
        engines = [[(f"pid_3_{eng}", 90.0), (f"pid_4_{eng}", 15.0), (f"pid_5_{eng}", 5.0), (f"pid_2_{eng}", 5.0)]]
        readings = [
            [(f"pid_3_{mem}", 17900 * 2**20), (f"pid_2_{mem}", 432 * 2**20), (f"pid_4_{mem}", 800 * 2**20),
             (f"pid_5_{mem}", 100 * 2**20)],
            [(f"pid_3_{mem}", 18000 * 2**20), (f"pid_2_{mem}", 432 * 2**20), (f"pid_4_{mem}", 800 * 2**20),
             (f"pid_5_{mem}", 100 * 2**20)],
        ]
        machine.engine_items = lambda: engines.pop(0)
        machine.memory_items = lambda: readings.pop(0)
        sample = machine.sample()
        self.assertEqual(asdict_but_t(sample), {
            "cpu_pct": 75.0, "ram_avail_mb": 7000.0, "gpu_util_pct": 60.0, "gpu_mem_mb": 20000.0, "gpu_temp_c": 55.0,
            "ollama_vram_mb": 18432.0, "other_models_mb": 0.0, "others_vram_mb": 1568.0, "others_gpu_util_pct": 20.0,
            "vram_free_mb": 22996.0,
            "model_on_gpu": True, "wsl_mb": 3.0, "ollama_mb": 1.6})
        self.assertEqual(machine.times, (25, 50, 50))
        self.assertGreater(sample.t, 1.0e9)
        self.assertEqual(readings, [], "memory is read once before nvidia-smi and once after")
        self.assertEqual(engines, [], "engine use is read once")
        self.assertEqual(ram, [], "available ram is read twice")
        # Without Ollama running, its memory is unknown rather than 0.
        procs[1:3] = []
        engines.append([])
        readings.extend([[], []])
        # Ollama unloads between the two readings: the one before counts.
        ram.extend([5000.0, 9000.0])
        alone = machine.sample()
        self.assertIsNone(alone.ollama_mb)
        self.assertEqual(alone.ram_avail_mb, 5000.0)

    def test_the_process_list_grows_its_buffer_or_refuses(self) -> None:
        machine = bare()

        class Nt:
            def __init__(self, statuses: list[int]) -> None:
                self.statuses, self.sizes = statuses, []

            def NtQuerySystemInformation(self, kind, buf, size, need):  # noqa: ANN001, ANN201, N802
                self.sizes.append(size)
                need._obj.value = 100
                return self.statuses.pop(0) if self.statuses else 0xC0000004

        machine.ntdll = Nt([])
        with self.assertRaises(OSError) as caught:
            machine.processes(size=8)
        self.assertEqual((caught.exception.errno, caught.exception.strerror),
                         (0, "NtQuerySystemInformation never fitted its buffer"))
        self.assertEqual(len(machine.ntdll.sizes), 8)
        self.assertEqual(machine.ntdll.sizes[:3], [8, 65636, 131272])
        machine.ntdll = Nt([0xC0000005])
        with self.assertRaises(OSError) as caught:
            machine.processes()
        self.assertEqual((caught.exception.errno, caught.exception.strerror),
                         (0xC0000005, "NtQuerySystemInformation failed"))


def asdict_but_t(sample: guard.Sample) -> dict:
    out = dataclasses.asdict(sample)
    del out["t"]
    return out


class FakeWin(FakeOs):
    """The machine main() runs: fake processes and priorities, and samples from a list."""

    def __init__(self, procs: list[dict], samples: list[guard.Sample]) -> None:
        super().__init__(procs)
        self.samples = list(samples)

    def sample(self) -> guard.Sample:
        return self.samples.pop(0)


class Main(Scratch):
    def run_main(self, argv: list[str], machine: FakeWin | None = None, child: FakeChild | None = None,
                 sizing=None, platform: str = "win32") -> tuple[int, str, list[str]]:  # noqa: ANN001
        said: list[str] = []
        started: list[list[str]] = []
        machine = machine or FakeWin(machine_procs(), [OK] * 3)
        self.made: list[tuple[str, str]] = []

        def machine_of(ollama: str, model: str) -> FakeWin:
            self.made.append((ollama, model))
            return machine

        def start(command: list[str]) -> FakeChild:
            started.append(command)
            return child or FakeChild(1, 5)

        self.started = started
        self.watched: list[object] = []
        with contextlib.redirect_stderr(io.StringIO()) as err:
            code = guard.main(argv, platform=platform, machine_of=machine_of,
                              start=start, sizing=sizing or (lambda *a: 20000.0), say=said.append,
                              sleep=lambda s: None, watch=lambda pr: self.watched.append((pr, list(started))))
        return code, err.getvalue(), said

    def argv(self, *more: str) -> list[str]:
        scenario = HERE.parent / "pilot" / "scenarios" / "refused-reporting.json"
        return ["--control", str(self.control), "--log", str(self.tmp / "g.jsonl"), "--scenario", str(scenario),
                "--ollama", "http://h:1", *more, "--", "runner"]

    def test_anywhere_but_windows_is_refused(self) -> None:
        self.assertEqual(self.run_main(self.argv(), platform="linux"),
                         (2, "refused: run the guard with Windows' own Python, so it sees the whole machine\n", []))

    def test_thresholds_that_cannot_work_are_refused(self) -> None:
        self.assertEqual(self.run_main(self.argv("--cpu-resume", "95")),
                         (2, "refused: each resume level must be below its hold level\n", []))

    def test_a_model_it_cannot_size_is_refused(self) -> None:
        def fails(*_a: object) -> float:
            raise OSError("no Ollama")

        self.control = self.tmp / "made-by-the-guard"
        code, err, _ = self.run_main(self.argv(), sizing=fails)
        self.assertEqual((code, err), (2, "refused: cannot size the model's GPU need: no Ollama\n"))
        self.assertTrue(self.control.is_dir())
        self.assertEqual(self.started, [])

    def test_a_guard_sizes_the_model_starts_the_command_and_returns_its_code(self) -> None:
        asked = []

        def sizing(*args: object) -> float:
            asked.append(args)
            return 19685.0

        code, err, said = self.run_main(self.argv(), sizing=sizing)
        self.assertEqual((code, err), (5, ""))
        self.assertEqual(asked, [("http://h:1", "qwen3.6:27b-q4_K_M", 32768, 1024.0)])
        self.assertEqual(self.started, [["runner"]])
        self.assertEqual(len(self.watched), 1)
        self.assertEqual(self.watched[0][1], [], "the console is watched before the command starts")
        start_line = json.loads((self.tmp / "g.jsonl").read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(start_line["state"], "hold", "a guard from the command line starts held")
        self.assertEqual(self.made, [("http://h:1", "qwen3.6:27b-q4_K_M")])
        self.assertEqual(said[0], "guard: qwen3.6:27b-q4_K_M at num_ctx 32768 needs 19685 MB of GPU memory")
        self.assertTrue(said[-1].startswith("guard summary: "))
        start = json.loads((self.tmp / "g.jsonl").read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(start["thresholds"]["vram_need_mb"], 19685.0)
        lowered = [json.loads(line) for line in (self.tmp / "g.jsonl").read_text(encoding="utf-8").splitlines()
                   if '"lowered"' in line]
        self.assertEqual(len(lowered), 3, "the guard's own log gets the priority notes")

    def test_restore_puts_back_what_a_guard_left_and_clears_its_files(self) -> None:
        machine = FakeWin(machine_procs(), [])
        guard.Priorities(machine, self.state, lambda r: None).lower(machine.processes())
        for name in (guard.GUARD_HOLD, guard.GUARD_STOP):
            (self.control / name).write_text("")
        (self.control / "HOLD").write_text("")
        code, err, said = self.run_main(["--control", str(self.control), "--restore"], machine=machine)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual([json.loads(line)["event"] for line in said], ["restored"] * 3)
        self.assertEqual(machine.classes[3], ABOVE)
        self.assertEqual(self.made, [("", "")])
        self.assertEqual(sorted(p.name for p in self.control.iterdir()), ["HOLD"])
        self.assertEqual(self.started, [])

    def test_restore_makes_a_control_folder_that_is_not_there(self) -> None:
        self.control = self.tmp / "a" / "b"
        self.state = self.control / guard.PRIORITIES
        code, err, _ = self.run_main(["--control", str(self.control), "--restore"], machine=FakeWin([], []))
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(self.control.is_dir())

    def test_restore_says_what_windows_would_not_put_back(self) -> None:
        machine = FakeWin(machine_procs(), [])
        guard.Priorities(machine, self.state, lambda r: None).lower(machine.processes())
        machine.deny = {4}
        code, err, _ = self.run_main(["--control", str(self.control), "--restore"], machine=machine)
        self.assertEqual((code, err), (1, "still lowered: vmmemWSL (pid 4); run --restore again, from an elevated "
                                          "prompt if Windows refused\n"))
        self.assertTrue(self.state.exists())

    def test_a_restore_with_no_guard_files_still_works(self) -> None:
        code, err, _ = self.run_main(["--control", str(self.control), "--restore"], machine=FakeWin([], []))
        self.assertEqual((code, err), (0, ""))

    def test_an_unreadable_state_file_is_refused(self) -> None:
        self.state.write_text("[{", encoding="utf-8")
        code, err, _ = self.run_main(self.argv())
        self.assertEqual(code, 2)
        self.assertTrue(err.startswith("refused: ") and err.endswith("then delete it\n"), err)
        self.assertEqual(self.started, [])

    def test_a_log_it_cannot_open_is_refused_before_the_command_starts(self) -> None:
        argv = self.argv()
        argv[argv.index("--log") + 1] = str(self.tmp / "no-such-folder" / "g.jsonl")
        code, err, _ = self.run_main(argv)
        self.assertEqual(code, 2)
        self.assertTrue(err.startswith("refused: cannot prepare the control folder or the log: "), err)
        self.assertEqual(self.started, [])

    def test_a_guard_will_not_start_over_priorities_left_lowered(self) -> None:
        machine = FakeWin(machine_procs(), [])
        guard.Priorities(machine, self.state, lambda r: None).lower(machine.processes())
        code, err, _ = self.run_main(self.argv(), machine=machine)
        self.assertEqual((code, err), (2, "refused: a guard left priorities lowered; run --restore first\n"))
        self.assertEqual(self.started, [])


@unittest.skipUnless(sys.platform == "win32", "reads Windows' own counters")
class OnWindows(unittest.TestCase):
    """Reads this machine once and changes only this test's own priority."""

    @classmethod
    def setUpClass(cls) -> None:
        # An address nothing listens on: these tests read no model.
        cls.machine = guard.WindowsMachine("http://127.0.0.1:9", "m:1")

    def test_the_process_list_names_this_process_and_its_parent(self) -> None:
        procs = self.machine.processes()
        self.assertEqual([p["name"] for p in procs if p["pid"] == 0], ["System Idle Process"])
        me = [p for p in procs if p["pid"] == os.getpid()]
        self.assertEqual(len(me), 1)
        self.assertEqual(me[0]["ppid"], os.getppid())
        self.assertTrue(me[0]["name"].lower().startswith("python"), me[0]["name"])
        self.assertGreater(me[0]["working_set"], 2**20)
        self.assertTrue(0 < me[0]["private"] <= me[0]["working_set"], me[0])
        self.assertGreater(me[0]["created"], 0)
        self.assertGreater(len(procs), 10)
        self.assertEqual(len({p["pid"] for p in procs}), len(procs))

    @staticmethod
    def powershell(command: str) -> str:
        return subprocess.run(["powershell.exe", "-NoProfile", "-Command", command], capture_output=True,
                              text=True, check=True).stdout.strip()

    def test_integration_ram_and_this_process_agree_with_windows_own_tools(self) -> None:
        free_kb = int(self.powershell("(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory"))
        self.assertLess(abs(self.machine._ram_avail_mb() - free_kb / 1024), 2048)
        me = [p for p in self.machine.processes(size=4096) if p["pid"] == os.getpid()][0]
        start = float(self.powershell(f"(Get-Process -Id {os.getpid()}).StartTime.ToFileTimeUtc()"))
        self.assertLess(abs(me["created"] - start), 10**7, "creation time is a FILETIME")
        ws = int(self.powershell(f"(Get-Process -Id {os.getpid()}).WorkingSet64"))
        self.assertLess(abs(me["working_set"] - ws), 64 * 2**20)
        private = int(self.powershell("(Get-CimInstance Win32_PerfRawData_PerfProc_Process"
                                      f" -Filter 'IDProcess={os.getpid()}').WorkingSetPrivate"))
        # A quarter either way: this process barely moves between the two readings.
        self.assertLess(abs(me["private"] - private), private / 4)

    @unittest.skipUnless(shutil.which("nvidia-smi"), "no nvidia-smi")
    def test_integration_nvidia_smi_gives_four_numbers(self) -> None:
        util, used, total, temp = self.machine._gpu()
        self.assertTrue(0 <= util <= 100 and 0 < used <= total and 0 < temp < 120, (util, used, total, temp))

    def test_restore_with_the_real_machine(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(guard.main(["--control", tmp, "--restore"]), 0)
        self.assertEqual(err.getvalue(), "")

    def test_integration_a_sample_reads_cpu_and_ram(self) -> None:
        subprocess.run([sys.executable, "-c", "sum(range(10**6))"], check=True)
        sample = self.machine.sample()
        self.assertIsNotNone(sample.cpu_pct)
        self.assertTrue(0.0 <= sample.cpu_pct <= 100.0)
        self.assertGreater(sample.ram_avail_mb, 0)
        self.assertGreater(sample.t, 0)

    def test_integration_the_gpu_engine_counters_name_a_process_and_an_engine(self) -> None:
        self.machine.engine_items()
        subprocess.run([sys.executable, "-c", "pass"], check=True)
        items = self.machine.engine_items()
        self.assertTrue(items, "Windows lists no GPU engine counters")
        named = [n for n, _ in items if guard.ENGINE.search(n)]
        self.assertEqual(len(named), len(items))
        self.assertTrue(all(0.0 <= v <= 100.0 for _, v in items))
        self.assertIsNotNone(guard.others_gpu_util(items, set(), self.machine.luid))
        memory = self.machine.memory_items()
        self.assertTrue(memory, "Windows lists no per-process GPU memory counters")
        self.assertTrue(all(guard.PROCESS.search(n) and v >= 0 for n, v in memory))
        self.assertIsNotNone(guard.process_vram_mb(memory, set(), self.machine.luid))

    def test_integration_this_machines_one_nvidia_gpu_is_named_by_the_counters(self) -> None:
        try:
            listed = subprocess.run(["nvidia-smi", "-L"], capture_output=True, text=True, timeout=10).stdout
        except OSError:
            listed = ""
        if len([line for line in listed.splitlines() if line.startswith("GPU ")]) != 1:
            self.skipTest("no single NVIDIA GPU on this machine")
        adapters = guard.dxgi_adapters()
        self.assertIn(0x1414, [vendor for vendor, _, _ in adapters], "Windows' software adapter")
        luid = guard.nvidia_luid()
        self.assertIsNotNone(luid)
        self.assertEqual(self.machine.luid, luid)
        named = {(int(m.group(2), 16), int(m.group(3), 16))
                 for m in (guard.PROCESS.search(n) for n, _ in self.machine.memory_items()) if m}
        self.assertIn(luid, named)

    def test_priority_is_read_and_set_on_this_process(self) -> None:
        pid = os.getpid()
        before = self.machine.get_priority(pid)
        try:
            self.machine.set_priority(pid, guard.WindowsMachine.BELOW_NORMAL)
            self.assertEqual(self.machine.get_priority(pid), guard.WindowsMachine.BELOW_NORMAL)
        finally:
            self.machine.set_priority(pid, before)
        self.assertEqual(self.machine.get_priority(pid), before)
        for call in (lambda: self.machine.get_priority(4), lambda: self.machine.set_priority(4, before)):
            # 4 is the System process, which no user may open.
            with self.assertRaises(OSError) as caught:
                call()
            self.assertEqual(str(caught.exception), "[Errno 5] access denied")
        with self.assertRaises(OSError) as caught:
            self.machine.get_priority(0xFFFFFFF0)  # no such process
        self.assertEqual(str(caught.exception), "[Errno 87] OpenProcess failed (87)")
        with self.assertRaises(OSError) as caught:
            self.machine.set_priority(pid, 0x1)  # not a priority class
        self.assertEqual(caught.exception.strerror, "SetPriorityClass failed")


if __name__ == "__main__":
    unittest.main()
