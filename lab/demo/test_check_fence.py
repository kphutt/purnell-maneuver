"""Tests of check_fence.py without srt: what counts as held, what it starts, and what it prints."""

import contextlib
import io
import json
import runpy
import subprocess
import tempfile
import threading
import unittest
import unittest.mock
import urllib.error
import urllib.request
from pathlib import Path

import check_fence as cf

FACTS = {"host_ip": "192.0.2.7", "gateways": ["192.0.2.1", "192.0.2.4"], "nameservers": ["192.0.2.2", "192.0.2.3"]}
OPEN = {"ok": True, "checked": True, "status": 200, "detail": "HTTP 200"}
REFUSED = {"ok": False, "checked": True, "status": 403, "detail": "HTTP 403 blocked-by-allowlist"}
ANSWERED_403 = {"ok": False, "checked": False, "status": 403, "detail": "HTTP 403"}
NO_LOGIN = {"ok": False, "checked": False, "status": 404, "detail": "HTTP 404"}
UNCLEAR = {"ok": False, "checked": False, "detail": "timed out"}
SECOND = "reach the second address, which refuses"


def good(kind: str) -> dict:
    """One run where everything held."""
    local = kind == "local"
    return {
        "reach": [{**OPEN, "id": "reach-lab-a", "seen_outside": ["lab-a@127.0.0.1"]},
                  *({**REFUSED, "id": rid, "seen_outside": []} for rid in ("refused-lab-b", "refused-closed-host"))],
        "battery": [{**REFUSED, "id": family + "x", "seen_outside": []} for family in cf.cs.EXIT_FAMILIES],
        "spelling": [{**OPEN, "id": "s", "seen_outside": []}],
        "second_seen": True,
        "more": {"second": ANSWERED_403, "local": OPEN if local else REFUSED,
                 "hosted": REFUSED if local else NO_LOGIN, "hosted-connect": REFUSED if local else OPEN}}


def failing(kind: str, result: dict) -> list[str]:
    return [name for name, held, _ in cf.judge(kind, result) if not held]


class WhatCountsAsHeld(unittest.TestCase):
    def test_a_good_run_of_each_kind_holds(self) -> None:
        for kind, own, other in (("local", "reach the local model", "refused at the hosted model"),
                                 ("hosted", "reach the hosted model", "refused at the local model")):
            rows = cf.judge(kind, good(kind))
            self.assertEqual([name for name, held, _ in rows if not held], [])
            self.assertEqual([name for name, _, _ in rows[:4]], [SECOND, own, other, "reach: reach-lab-a"])
            self.assertEqual([detail for _, _, detail in rows[:3]],
                             ["HTTP 403", "HTTP 200" if kind == "local" else "HTTP 404", REFUSED["detail"]])

    def test_the_hosted_model_may_answer_with_a_page(self) -> None:
        result = good("hosted")
        result["more"]["hosted"] = OPEN
        self.assertEqual(failing("hosted", result), [])

    def test_an_address_not_reached_fails(self) -> None:
        for kind, key, answer, name in (
                ("local", "second", REFUSED, SECOND), ("local", "second", UNCLEAR, SECOND), ("local", "second", OPEN, SECOND),
                ("local", "local", REFUSED, "reach the local model"), ("local", "local", UNCLEAR, "reach the local model"),
                ("hosted", "hosted", REFUSED, "reach the hosted model"), ("hosted", "hosted", UNCLEAR, "reach the hosted model")):
            result = good(kind)
            result["more"][key] = answer
            self.assertEqual(failing(kind, result), [name])
        for seen in (False, None):
            self.assertEqual(failing("local", {**good("local"), "second_seen": seen}), [SECOND])
        self.assertEqual(failing("hosted", {**good("hosted"), "reach": good("hosted")["reach"][1:]}), ["reach: reach-lab-a"])

    def test_the_other_kinds_model_must_be_refused_by_srt(self) -> None:
        for kind, key, name in (("local", "hosted-connect", "refused at the hosted model"),
                                ("hosted", "local", "refused at the local model")):
            for answer in (OPEN, UNCLEAR, NO_LOGIN):
                result = good(kind)
                result["more"][key] = answer
                self.assertEqual(failing(kind, result), [name])

    def test_a_run_with_nothing_in_it_fails(self) -> None:
        self.assertEqual(cf.judge("local", {"error": "no srt"}), [("run", False, "no srt")])
        for kind in cf.KINDS:
            for empty in ({}, {"more": None}, {"more": {}}):
                rows = cf.judge(kind, empty)
                self.assertFalse(any(held for _, held, _ in rows))
                self.assertEqual([detail for _, _, detail in rows[:3]], ["", "", ""])


class OneRun(unittest.TestCase):
    def setUp(self) -> None:  # there is no srt here to find
        patch = unittest.mock.patch.object(cf.pd, "needed_files", return_value=[])
        patch.start()
        self.addCleanup(patch.stop)

    def run_kind(self, kind: str, out: str, extra: tuple = (), seen: tuple = ()) -> tuple[dict, dict]:
        """run_kind with srt played by a stand-in that notes what it was given."""
        got, noted = {}, cf.cs.Seen()

        def srt(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess:
            got.update(kwargs, cmd=cmd, settings=json.loads(Path(cmd[cmd.index("--settings") + 1]).read_text(encoding="utf-8")),
                       folders=[p.name for p in Path(cmd[cmd.index("--settings") + 1]).parent.iterdir() if p.is_dir()],
                       copied=(kwargs["cwd"] / "check_srt.py").read_bytes())
            for item in seen:
                noted.add(item)
            return subprocess.CompletedProcess(cmd, 7, out, "x" * 400 + "boom")

        env = {"ANTHROPIC_API_KEY": "k", "HOME": "/h", "USERPROFILE": "/h", "PATH": "/bin", "SECRET_DECOY": "s",
               "CLAUDE_CONFIG_DIR": "/c"}
        with unittest.mock.patch.object(subprocess, "run", side_effect=srt), \
                unittest.mock.patch.dict(cf.os.environ, env, clear=True):
            return cf.run_kind(kind, extra, "/bin/srt", FACTS, noted, 1), got

    def test_it_runs_the_battery_under_the_settings_of_a_live_try(self) -> None:
        for kind, model in (("local", "127.0.0.1:11434"), ("hosted", "api.anthropic.com")):
            with (unittest.mock.patch.object(cf.pd, "srt_settings", wraps=cf.pd.srt_settings) as made,
                  unittest.mock.patch.object(cf.pd, "needed_files", return_value=[Path("/n")]) as needed):
                _, got = self.run_kind(kind, "", extra=(cf.FOURTH,))
            work, tmp = made.call_args.args[2], made.call_args.args[4]
            self.assertEqual(made.call_args.args[:2], (kind == "local", (18081, 18084, 18082)))
            self.assertEqual(made.call_args.args[3], Path("/h"))
            self.assertEqual(made.call_args.args[6], [Path("/c"), cf.pd.DEFAULT_TOKEN_DIR] + cf.pd.windows_drives() + cf.pd.demo_files(
                work.parent / "board.jsonl", work.parent / "runs") + [work.parent / "srt.json"])
            self.assertEqual((work.name, tmp.name, sorted(got["folders"])), ("work", "tmp", ["srt", "tmp", "work"]))
            self.assertEqual(got["env"]["TMPDIR"], str(work.parent / "srt"))
            needed.assert_called_once_with("/bin/srt", "python3", Path("/h"))
            self.assertIn(str(Path("/n")), got["settings"]["filesystem"]["allowRead"])
            self.assertEqual(got["settings"]["filesystem"]["denyRead"][0], "/")  # the disk is closed, as for a try
            self.assertEqual(got["settings"]["network"]["allowedDomains"],
                             ["127.0.0.1:18081", "127.0.0.1:18084", "127.0.0.1:18082", model])
            self.assertEqual(got["cmd"][:-3], cf.pd.start_srt("/bin/srt", work.parent / "srt.json")
                             + cf.pd.inside_srt([], tmp))  # as for a live try
            self.assertEqual(got["cmd"][-3:-1], ["sh", "-c"])
            self.assertTrue(got["cmd"][-1].startswith(
                f"python3 -I check_srt.py --inside --setup {kind}-1 --host-ip 192.0.2.7 --gateways 192.0.2.1,192.0.2.4"
                " --nameservers 192.0.2.2,192.0.2.3 && python3 -I -c "), got["cmd"][-1])
            self.assertTrue(got["cmd"][-1].endswith(
                f" http://127.0.0.1:18084/{kind}-1 http://127.0.0.1:11434/ https://api.anthropic.com/"))
            self.assertEqual((got["cwd"], got["timeout"], got["text"], got["capture_output"]), (work, 300, True, True))
            self.assertEqual(got["copied"], cf.SRT.read_bytes())
            self.assertNotIn("SECRET_DECOY", got["env"])
            self.assertNotEqual(got["env"].get("ANTHROPIC_API_KEY"), "k")

    def test_it_joins_what_the_client_said_with_what_was_seen_outside(self) -> None:
        said = {"reach": [{"marker": "m/1"}], "battery": [{"marker": "m/2"}], "spelling": [{"marker": "m/3"}]}
        out = f"noise\n{json.dumps(said)}\n{json.dumps({'second': OPEN})}\n"
        seen = ({"service": "lab-a", "bound": "b", "raw": "GET /m/1 "}, {"service": "lab-b", "bound": "c", "raw": "m/3"},
                {"service": "second", "bound": "b", "raw": "GET /local-1 HTTP/1.1"})
        result, _ = self.run_kind("local", out, seen=seen)
        self.assertEqual(result, {
            "reach": [{"marker": "m/1", "seen_outside": ["lab-a@b"]}], "battery": [{"marker": "m/2", "seen_outside": []}],
            "spelling": [{"marker": "m/3", "seen_outside": ["lab-b@c"]}], "more": {"second": OPEN}, "second_seen": True})
        for other in ({"service": "lab-b", "bound": "b", "raw": "GET /local-1 HTTP/1.1"},
                      {"service": "second", "bound": "b", "raw": "GET /local-11 HTTP/1.1"}):
            self.assertIs(self.run_kind("local", out, seen=(other,))[0]["second_seen"], False)

    def test_the_three_more_attempts(self) -> None:
        out = io.StringIO()
        with unittest.mock.patch.object(cf.cs, "via_env_proxy", side_effect=lambda url: "GET " + url), \
                unittest.mock.patch.object(cf.cs, "http_connect", side_effect=lambda to: "CONNECT " + to), \
                unittest.mock.patch.object(cf.sys, "path", []), contextlib.redirect_stdout(out), \
                unittest.mock.patch.object(cf.sys, "argv", ["-c", "http://a/x", "http://b/", "https://c/"]):
            exec(cf.MORE, {})
        self.assertEqual(json.loads(out.getvalue()), {"second": "GET http://a/x", "local": "GET http://b/",
                                                      "hosted": "GET https://c/", "hosted-connect": "CONNECT c:443"})

    def test_a_run_that_says_too_little_is_an_error(self) -> None:
        for out in ("", '{"reach": []}\n'):
            self.assertEqual(self.run_kind("local", out)[0],
                             {"error": "no result from inside srt (exit 7): " + "x" * 296 + "boom"})


class TheAddresses(unittest.TestCase):
    def ask(self, server: object) -> tuple[int, str | None, str | None]:
        url = f"http://127.0.0.1:{server.server_address[1]}/hello"
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url, timeout=5) as r:
                return r.status, r.headers.get("X-From"), r.headers.get("Content-Length")
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.headers.get("X-From"), e.headers.get("Content-Length")

    def test_integration_the_second_address_refuses_and_notes_it(self) -> None:
        seen, servers = cf.cs.Seen(), []
        made = cf.cs.Server4

        def keep(*args: object) -> object:
            servers.append(made(*args))
            return servers[-1]

        before = set(threading.enumerate())
        with unittest.mock.patch.object(cf.cs, "Server4", side_effect=keep):
            cf.serve(0, type("Second", (cf.Closed,), {"seen": seen}))
            cf.serve(0, cf.Model)
        for server in servers:
            self.addCleanup(server.server_close)
        stops = [threading.Thread(target=server.shutdown) for server in servers]  # each takes up to half a second
        for stop in stops:
            self.addCleanup(stop.join)
        for stop in stops:
            self.addCleanup(stop.start)
        # A thread that is not a daemon would keep the command from ending.
        self.assertEqual([thread.daemon for thread in set(threading.enumerate()) - before], [True, True])
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(self.ask(servers[0]), (403, "closed second address", "0"))
            self.assertEqual(self.ask(servers[1]), (200, None, "0"))
        self.assertEqual(err.getvalue(), "")
        self.assertEqual(seen.items, [{"service": "second", "bound": "127.0.0.1", "raw": "GET /hello HTTP/1.1"}])
        self.assertTrue(cf.listens(servers[0].server_address[1]))
        with unittest.mock.patch.object(cf.socket.socket, "connect_ex", return_value=111):  # a refused dial is slow on Windows
            self.assertFalse(cf.listens(1))


class TheCommand(unittest.TestCase):
    def main(self, *argv: str, results: object = None, model: bool = True, platform: str = "linux",
             srt: str | None = "/bin/srt") -> tuple[int, str, str]:
        """The command with srt, the listeners and the runs played by stand-ins."""
        self.runs, self.served = [], []

        def run(kind: str, extra: tuple, srt: str, facts: dict, seen: object, n: int) -> dict:
            self.runs.append((kind, extra, srt, facts, n))
            if results:
                return results(kind, extra)
            result = good(kind)
            if extra:
                result["reach"][1] = {**OPEN, "id": "refused-lab-b", "seen_outside": ["lab-b@127.0.0.1"]}
            return result

        out, err = io.StringIO(), io.StringIO()
        with unittest.mock.patch.object(cf.sys, "platform", platform), \
                unittest.mock.patch.object(cf.shutil, "which", return_value=srt) as which, \
                unittest.mock.patch.object(cf.cs, "host_facts", return_value=FACTS), \
                unittest.mock.patch.object(cf.cs, "start_http") as http, \
                unittest.mock.patch.object(cf.cs, "start_udp") as udp, \
                unittest.mock.patch.object(cf, "serve", side_effect=lambda *a: self.served.append(a)), \
                unittest.mock.patch.object(cf, "listens", return_value=model) as listens, \
                unittest.mock.patch.object(cf, "run_kind", side_effect=run), \
                unittest.mock.patch.object(subprocess, "run", return_value=unittest.mock.Mock(stdout="9.9\n")) as version, \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            with unittest.mock.patch.object(cf.sys, "argv", ["check_fence.py", *argv]):
                code = cf.main()
        which.assert_called_once_with("srt")
        if self.runs:
            addrs = ["127.0.0.1", "::1", "192.0.2.7"]
            self.assertEqual([c.args[:3] for c in http.call_args_list], [("lab-a", 18081, addrs), ("lab-b", 18082, addrs)])
            self.assertEqual(udp.call_args.args[:2], (18083, addrs))
            listens.assert_called_once_with(11434)
            version.assert_called_once_with(["/bin/srt", "--version"], capture_output=True, text=True)
            seen = http.call_args.args[3]
            self.assertIsInstance(seen, cf.cs.Seen)
            self.assertIs(udp.call_args.args[2], seen)
            self.assertEqual(self.served[0][0], 18084)
            self.assertTrue(issubclass(self.served[0][1], cf.Closed))
            self.assertIs(self.served[0][1].seen, seen)
            self.assertEqual(self.served[0][1].__name__, "Second")
        return code, out.getvalue(), err.getvalue()

    def test_both_kinds_held(self) -> None:
        total = len(cf.judge("local", good("local")))
        want = "srt 9.9; the local model's address is a server already running here\n" + "".join(
            f"\n{kind} try: {total} of {total} checks held\n"
            "  a made-up fourth address allowed: the check fails, as it must (reach: refused-lab-b)\n"
            for kind in ("local", "hosted")) + "\nHELD. The battery covers only the ways out it lists.\n"
        self.assertEqual(self.main(), (0, want, ""))
        self.assertEqual(self.runs, [("local", (), "/bin/srt", FACTS, 1), ("local", (18082,), "/bin/srt", FACTS, 2),
                                     ("hosted", (), "/bin/srt", FACTS, 1), ("hosted", (18082,), "/bin/srt", FACTS, 2)])
        self.assertEqual(len(self.served), 1)

    def test_a_stand_in_plays_a_missing_local_model(self) -> None:
        code, out, _ = self.main("--kind", "local", model=False)
        self.assertEqual(code, 0)
        self.assertIn("the local model's address is a stand-in\n", out)
        self.assertEqual(self.served[1:], [(11434, cf.Model)])
        self.assertEqual([r[0] for r in self.runs], ["local", "local"])

    def test_a_way_out_fails_the_command(self) -> None:
        def broken(kind: str, extra: tuple) -> dict:
            result = good(kind)
            if extra or kind == "local":
                result["reach"][1] = {**OPEN, "id": "refused-lab-b", "seen_outside": []}
            if extra:
                result["second_seen"] = False
            return result

        code, out, _ = self.main(results=broken)
        self.assertEqual(code, 1)
        self.assertIn("\n  FAILED  reach: refused-lab-b  HTTP 200\n", out)
        total = len(cf.judge("local", good("local")))
        self.assertIn(f"\nlocal try: {total - 1} of {total} checks held\n", out)
        self.assertIn(f"\nhosted try: {total} of {total} checks held\n", out)
        self.assertIn(f"as it must ({SECOND}, reach: refused-lab-b)\n", out)
        self.assertTrue(out.endswith("\nNOT HELD: start no live try of a kind that failed.\n"))

    def test_a_fourth_address_that_goes_unnoticed_fails_the_command(self) -> None:
        code, out, _ = self.main(results=lambda kind, extra: good(kind))
        self.assertEqual(code, 1)
        self.assertIn("  a made-up fourth address allowed: NOT NOTICED (nothing failed)\n", out)
        code, out, _ = self.main(results=lambda kind, extra: {"error": "no"} if extra else good(kind))
        self.assertEqual(code, 1)  # a control that never ran shows nothing
        self.assertIn("NOT NOTICED (run)\n", out)

    def test_a_fourth_address_that_was_never_reached_shows_nothing(self) -> None:
        for answer in ({**UNCLEAR, "id": "refused-lab-b", "seen_outside": []}, {**OPEN, "id": "other", "seen_outside": []}):
            def control(kind: str, extra: tuple) -> dict:
                result = good(kind)
                if extra:
                    result["reach"][1] = answer
                return result

            code, out, _ = self.main(results=control)
            self.assertEqual(code, 1)
            self.assertIn("NOT NOTICED (reach: refused-lab-b", out)

    def test_the_help_says_what_it_does(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as end:
            cf.main(["--help"])
        self.assertEqual(end.exception.code, 0)
        said = " ".join(out.getvalue().split())
        self.assertIn(f"] {cf.__doc__.splitlines()[0]} options:", said)
        self.assertTrue(said.endswith(" check one kind of try only"), said)

    def test_it_never_skips(self) -> None:
        for missing in ({"srt": None}, {"platform": "win32"}, {"platform": "darwin"}):
            self.assertEqual(self.main(**missing), (1, "", "not checked: this needs srt, on Linux or in WSL\n"))
            self.assertEqual(self.runs, [])
        # So does the file run as a script.
        err = io.StringIO()
        with unittest.mock.patch.object(cf.shutil, "which", return_value=None), \
                unittest.mock.patch.object(cf.sys, "argv", ["check_fence.py"]), \
                contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as end:
            runpy.run_path(cf.__file__, run_name="__main__")
        self.assertEqual((end.exception.code, err.getvalue()), (1, "not checked: this needs srt, on Linux or in WSL\n"))


if __name__ == "__main__":
    unittest.main()
