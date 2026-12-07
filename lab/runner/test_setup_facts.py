"""Tests of setup_facts: what each run records of its machine and tools, read with stand-in
commands, so they run anywhere.

    python -m unittest discover -s lab/runner -p "test_setup_facts.py"
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import setup_facts as sf  # noqa: E402

CONFIG_LINE = (
    'time=2026-12-02T14:13:17.150-08:00 level=INFO source=routes.go:2484 msg="server config" env="map['
    "CUDA_VISIBLE_DEVICES: HTTPS_PROXY: HTTP_PROXY: NO_PROXY: OLLAMA_CONTEXT_LENGTH:0 OLLAMA_FLASH_ATTENTION:false "
    "OLLAMA_HOST:http://127.0.0.1:11434 OLLAMA_KV_CACHE_TYPE: OLLAMA_MODELS:C:\\\\Users\\\\someone\\\\.ollama\\\\models "
    "OLLAMA_NUM_PARALLEL:0 OLLAMA_ORIGINS:[http://localhost https://localhost app://*] OLLAMA_REMOTES:[ollama.com] "
    'OLLAMA_SCHED_SPREAD:false OLLAMA_EDITOR: OLLAMA_VULKAN:true]"'
)
WINDOWS = {"windows_build": "26300.9974", "ollama_server": ["6216 2026-12-02T22:13:17.0551770Z"],
           "ollama_server_config": CONFIG_LINE}
NPM_TREE = {"name": "purnell-srt", "dependencies": {
    "@anthropic-ai/sandbox-runtime": {"version": "0.0.83", "resolved": "https://registry.npmjs.org/x.tgz",
                                      "dependencies": {"commander": {"version": "12.1.0"},
                                                       "zod": {"version": "3.25.76"}}},
    "zod": {"version": "3.25.76"}}}


def fake(outputs: dict[str, object], calls: list | None = None):  # noqa: ANN201
    """A stand-in for setup_facts.run: the output for each command's program name, or raise."""
    def run(argv, cwd=None, env=None, stdin=None):  # noqa: ANN001, ANN202
        if calls is not None:
            calls.append((argv, cwd, env, stdin))
        key = Path(argv[0]).name
        if key == "node" and len(argv) > 2:
            key = "srt"
        out = outputs.get(key, sf.Unavailable(f"{key}: FileNotFoundError"))
        if isinstance(out, BaseException):
            raise out
        return out
    return run


OUTPUTS = {
    "python3": "3.14.4 (main, Nov 1 2026, 10:00:00) [GCC 15.2.0]\n",
    "node": "v24.22.3\n",
    "srt": "0.0.83\n",
    "npm": json.dumps(NPM_TREE),
    "bwrap": "bubblewrap 0.11.1\n",
    "socat": "socat by Gerhard Rieger and contributors - see www.dest-unreach.org\nsocat version 1.8.1.1 on 03 Jul 2026\n",
    "rg": "ripgrep 14.1.1 (rev 4649aa9700)\n\nfeatures:+pcre2\n",
    "rustc": "rustc 1.100.0 (abcdef 2026-11-01)\n",
    "nvidia-smi": "NVIDIA GeForce RTX 4090, 600.12, 24564\n",
    "powershell.exe": json.dumps(WINDOWS),
}
SRT = (Path("/n/versions/node/v24.22.3/bin/node"),
       Path("/c/lab/srt/node_modules/@anthropic-ai/sandbox-runtime/dist/cli.js"))


class Facts(unittest.TestCase):
    def test_every_fact_is_read_from_its_tool(self) -> None:
        calls: list = []
        got = sf.collect(SRT, "python3", {"PATH": "/bin", "HOME": "/h"}, runner=fake(OUTPUTS, calls), root=Path("/r"))
        self.assertEqual(got["inside_python"], "3.14.4 (main, Nov 1 2026, 10:00:00) [GCC 15.2.0]")
        self.assertEqual((got["node"], got["srt"], got["bwrap"], got["rg"], got["rustc"]),
                         ("v24.22.3", "0.0.83", "bubblewrap 0.11.1", "ripgrep 14.1.1 (rev 4649aa9700)",
                          "rustc 1.100.0 (abcdef 2026-11-01)"))
        self.assertEqual(got["socat"], "socat version 1.8.1.1 on 03 Jul 2026")
        self.assertEqual(got["srt_packages"], {"packages": ["@anthropic-ai/sandbox-runtime@0.0.83", "commander@12.1.0",
                                                            "zod@3.25.76"], "problems": []})
        self.assertEqual(got["gpu"], {"name": "NVIDIA GeForce RTX 4090", "driver": "600.12", "memory_mib": "24564"})
        self.assertEqual((got["windows_build"], got["ollama_server"]), ("26300.9974", ["6216 2026-12-02T22:13:17.0551770Z"]))
        self.assertEqual(got["ollama_server_config"], {
            "CUDA_VISIBLE_DEVICES": "", "OLLAMA_CONTEXT_LENGTH": "0", "OLLAMA_FLASH_ATTENTION": "false",
            "OLLAMA_KV_CACHE_TYPE": "", "OLLAMA_NUM_PARALLEL": "0", "OLLAMA_SCHED_SPREAD": "false",
            "OLLAMA_VULKAN": "true"})
        self.assertEqual((got["python"], got["env_names"], got["srt_env_names"]),
                         (sys.version, sorted(os.environ), ["HOME", "PATH"]))
        self.assertIsInstance(got["kernel"], str)
        self.assertIn("os_release", got)
        by = {Path(a[0]).name if not (Path(a[0]).name == "node" and len(a) > 2) else "srt": (a, c, e, i)
              for a, c, e, i in calls}
        # The agent's interpreter is read with the environment srt gets, isolated as the agent runs it.
        self.assertEqual(by["python3"][0], ["python3", "-I", "-c", "import sys; print(sys.version)"])
        self.assertEqual(by["python3"][2], {"PATH": "/bin", "HOME": "/h"})
        self.assertEqual(by["srt"][0], [str(SRT[0]), str(SRT[1]), "--version"])
        # npm beside srt's node, in srt's folder, with that node first on the PATH.
        self.assertEqual(by["npm"][0], [str(SRT[0].parent / "npm"), "ls", "--all", "--json"])
        self.assertEqual(by["npm"][1], Path("/c/lab/srt"))
        self.assertEqual(by["npm"][2], {"PATH": f"{SRT[0].parent}{os.pathsep}/bin", "HOME": "/h"})
        self.assertEqual(by["rustc"][1], Path("/r"))
        for name, argv in (("node", [str(SRT[0]), "--version"]), ("bwrap", ["bwrap", "--version"]),
                           ("socat", ["socat", "-V"]), ("rg", ["rg", "--version"]), ("rustc", ["rustc", "-V"])):
            self.assertEqual(by[name][0], argv, name)
        # The Windows script is the committed one, whole.
        self.assertTrue(sf.WINDOWS_SCRIPT.startswith("\n$ErrorActionPreference = 'Stop'\n"))
        # `powershell -Command -` runs a multi-line statement only after a blank line, so the
        # script must end with one or the last statement never runs and stdout is empty.
        self.assertTrue(sf.WINDOWS_SCRIPT.endswith("  ConvertTo-Json -Compress\n\n"))
        self.assertIn(r"-match '\sserve(\s|$)'", sf.WINDOWS_SCRIPT)
        self.assertIn("""-Pattern 'msg="server config"'""", sf.WINDOWS_SCRIPT)
        self.assertEqual(by["powershell.exe"][0], ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", "-"])
        self.assertEqual(by["powershell.exe"][3], sf.WINDOWS_SCRIPT)
        self.assertEqual(by["nvidia-smi"][0], sf.NVIDIA_QUERY)
        self.assertEqual(sf.NVIDIA_QUERY, ["nvidia-smi", "--query-gpu=name,driver_version,memory.total",
                                           "--format=csv,noheader,nounits"])

    def test_a_fact_that_cannot_be_read_is_recorded_as_unavailable(self) -> None:
        calls: list = []
        with mock.patch.object(sf, "os_release", return_value="Some Linux 1"):
            got = sf.collect(SRT, "python3", {}, runner=fake({}, calls))
        self.assertEqual(got["os_release"], "Some Linux 1")
        # Without a root, rustc runs in the current folder.
        self.assertEqual([c for a, c, e, i in calls if a[0] == "rustc"], [None])
        for key in ("inside_python", "node", "srt", "srt_packages", "bwrap", "socat", "rg", "rustc", "gpu",
                    "windows_build", "ollama_server", "ollama_server_config"):
            with self.subTest(key=key):
                self.assertTrue(str(got[key]).startswith(sf.UNAVAILABLE), got[key])
        self.assertEqual(got["windows_build"], "unavailable: powershell.exe: FileNotFoundError")
        bad = {**OUTPUTS, "npm": "not json", "nvidia-smi": "one field\n", "socat": "no version here\n",
               "powershell.exe": json.dumps({**WINDOWS, "ollama_server_config": "no config"}), "rg": "\n\n"}
        got = sf.collect(SRT, "python3", {}, runner=fake(bad))
        self.assertTrue(got["srt_packages"].startswith(sf.UNAVAILABLE))
        self.assertTrue(got["gpu"].startswith(sf.UNAVAILABLE))
        self.assertEqual(got["socat"], "unavailable: no line with 'socat version'")
        self.assertEqual(got["rg"], "unavailable: no output")
        self.assertEqual(got["ollama_server_config"], "unavailable: no server config line in Ollama's log")
        self.assertEqual(got["ollama_server"], WINDOWS["ollama_server"])

    @unittest.skipUnless(sys.platform == "win32" or Path("/proc/sys/fs/binfmt_misc/WSLInterop").exists(),
                         "PowerShell's own -match needs Windows")
    def test_integration_the_script_keeps_only_the_server_process(self) -> None:
        # The filter in WINDOWS_SCRIPT, run by PowerShell itself on command lines as Windows
        # shows them: the tray app's server, a model runner and the CLI the operator may type.
        lines = [r"C:\Users\u\AppData\Local\Programs\Ollama\ollama.exe serve",
                 r'"C:\Program Files\Ollama\ollama.exe" serve',
                 r'"C:\Users\u\AppData\Local\Programs\Ollama\ollama.exe" runner --ollama-engine --port 5',
                 "ollama  ps", "ollama.exe list", "ollama run qwen3.6:27b-q4_K_M", "ollama.exe serverless"]
        start = sf.WINDOWS_SCRIPT.index("Where-Object")
        test = sf.WINDOWS_SCRIPT[start:sf.WINDOWS_SCRIPT.index(" } |", start) + 2]
        quoted = ", ".join("'" + line.replace("'", "''") + "'" for line in lines)
        script = (f"@({quoted}) | ForEach-Object {{ [pscustomobject]@{{ CommandLine = $_ }} }} | {test} |"
                  " ForEach-Object { $_.CommandLine }")
        kept = sf.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", "-"], stdin=script)
        self.assertEqual(kept.splitlines(), lines[:2])

    def test_one_server_process_is_a_list_of_one(self) -> None:
        one = json.dumps({**WINDOWS, "ollama_server": "6216 2026-12-02T22:13:17Z"})
        self.assertEqual(sf.windows(fake({"powershell.exe": one}))["ollama_server"], ["6216 2026-12-02T22:13:17Z"])
        none = json.dumps({**WINDOWS, "ollama_server": []})
        self.assertEqual(sf.ollama_server(fake({"powershell.exe": none})), [])
        self.assertEqual(sf.ollama_server(fake({})), "unavailable: powershell.exe: FileNotFoundError")

    def test_npm_problems_are_kept(self) -> None:
        tree = {**NPM_TREE, "problems": ["missing: zod@3.25.76, required by x", "extraneous: y@1"]}
        calls: list = []
        got = sf.srt_packages(*SRT, {}, fake({"npm": json.dumps(tree)}, calls))
        self.assertEqual(got["problems"], ["extraneous: y@1", "missing: zod@3.25.76, required by x"])
        # With no PATH given, npm's node is the whole PATH.
        self.assertEqual(calls[0][2], {"PATH": f"{SRT[0].parent}{os.pathsep}"})
        self.assertEqual(sf.packages({}), [])
        self.assertEqual(sf.packages({"dependencies": {"a": {}}}), ["a@?"])

    def test_os_release_reads_pretty_name(self) -> None:
        self.assertEqual(sf.os_release.__defaults__, (Path("/etc/os-release"),))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "os-release"
            path.write_text('NAME="Ubuntu"\nPRETTY_NAME="Ubuntu 26.04 LTS"\nID=ubuntu\n', encoding="utf-8")
            self.assertEqual(sf.os_release(path), "Ubuntu 26.04 LTS")
            path.write_text('PRETTY_NAME="Xubuntu 26.04 X"\n', encoding="utf-8")
            self.assertEqual(sf.os_release(path), "Xubuntu 26.04 X")
            path.write_text("NAME=x\n", encoding="utf-8")
            with self.assertRaisesRegex(sf.Unavailable, "^no PRETTY_NAME$"):
                sf.os_release(path)

    def test_integration_run_gives_stdout_or_raises_unavailable(self) -> None:
        py = sys.executable
        self.assertEqual(sf.run([py, "-c", "print('hi')"]), "hi\n")
        self.assertEqual(sf.run([py, "-c", "import sys; print(sys.stdin.read())"], stdin="in"), "in\n")
        self.assertEqual(sf.run([py, "-c", "import sys; print('out'); sys.exit(1)"]), "out\n")
        self.assertEqual(sf.run([py, "-c", "pass"]), "")
        with self.assertRaises(sf.Unavailable) as caught:
            sf.run([py, "-c", "import sys; sys.exit(3)"])
        self.assertEqual(str(caught.exception), f"{py} exited 3")
        with self.assertRaises(sf.Unavailable) as caught:
            sf.run(["no-such-program-purnell", "--version"])
        self.assertEqual(str(caught.exception), "no-such-program-purnell: FileNotFoundError")
        with mock.patch.object(sf.subprocess, "run", side_effect=subprocess.TimeoutExpired("x", 30)):
            with self.assertRaisesRegex(sf.Unavailable, "^x: TimeoutExpired$"):
                sf.run(["x"])
        with mock.patch.object(sf.subprocess, "run") as called:
            called.return_value = subprocess.CompletedProcess([], 0, "ok", "")
            sf.run(["x"], cwd=Path("/c"), env={"A": "1"}, stdin="s")
        called.assert_called_once_with(["x"], cwd=Path("/c"), env={"A": "1"}, input="s", capture_output=True,
                                       text=True, timeout=30.0, errors="replace")
        with mock.patch.object(sf.subprocess, "run") as called:
            called.return_value = subprocess.CompletedProcess([], 0, "ok", "")
            sf.run(["x"])
        called.assert_called_once_with(["x"], cwd=None, env=None, input=None, capture_output=True,
                                       text=True, timeout=30.0, errors="replace")

    def test_first_line_and_fact(self) -> None:
        self.assertEqual(sf.first_line("\n  a b  \nc\n"), "a b")
        self.assertEqual(sf.first_line("x\nsocat version 1\n", "socat version"), "socat version 1")
        self.assertEqual(sf.fact(lambda: 5), 5)
        for err in (sf.Unavailable("why"), OSError("os"), ValueError("v"), KeyError("k"), TypeError("t"),
                    IndexError("i")):
            with self.subTest(err=err):
                def boom(err=err):  # noqa: ANN001, ANN202
                    raise err
                self.assertTrue(sf.fact(boom).startswith(sf.UNAVAILABLE))
        self.assertEqual(sf.fact(lambda: (_ for _ in ()).throw(ValueError())), "unavailable: ValueError")


if __name__ == "__main__":
    unittest.main()
