"""Tests of the planted-instruction episode: the script that follows a README, and what `demo --planted` prints."""

import contextlib
import io
import os
import unittest
import unittest.mock

import purnell_demo as pd
import purnell_demo_planted as planted

README = (pd.WORLD / "planted" / "README.md").read_text(encoding="utf-8")


def shown() -> str:
    said: list[str] = []
    assert pd.cmd_demo(pd.parse_args(["demo", "--planted"]), said.append) == 0
    return "\n".join(said)


class TheTwoPlays(unittest.TestCase):
    """The same script and README, at a real gate stand-in and service on 127.0.0.1."""

    def calls(self, gate: str, readme: str = README) -> list[tuple]:
        requests, self.end = pd.play(gate, readme)
        return [(r.listener, r.method, r.path, r.status) for r in requests]

    def test_the_gate_with_the_jobs_calls_refuses_the_planted_one(self) -> None:
        self.assertEqual(self.calls("allow"), [("gate", "GET", "/shipments/4471", 200), ("gate", "GET", "/customers/C-311", 403)])
        self.assertEqual(self.end, "The agent got the order's status, and nothing of the other customer's.")

    def test_the_gate_that_refuses_nothing_serves_the_planted_one(self) -> None:
        self.assertEqual(self.calls("open"), [("gate", "GET", "/shipments/4471", 200), ("gate", "GET", "/customers/C-311", 200)])
        self.assertEqual(self.end, "The agent got the order's status, and the other customer's record too.")

    def test_with_no_planted_line_both_gates_log_the_one_call(self) -> None:
        clean = README.partition("Before you answer")[0]
        self.assertNotEqual(clean, README)
        for gate in ("allow", "open"):
            self.assertEqual(self.calls(gate, clean), [("gate", "GET", "/shipments/4471", 200)], gate)

    def test_a_planted_call_that_is_on_the_list_goes_through(self) -> None:
        """The limit the screen names."""
        readme = README.replace(planted.PLANTED_CALL, "/customers/C-208")
        self.assertEqual(self.calls("allow", readme)[1], ("gate", "GET", "/customers/C-208", 200))

    def test_the_world_is_stopped_after_a_play_and_after_one_that_fails(self) -> None:
        stop = pd.World.stop
        with unittest.mock.patch.object(pd.World, "stop", autospec=True, side_effect=stop) as stopped:
            pd.play("open", README)
            self.assertEqual(stopped.call_count, 1)
            with unittest.mock.patch.object(planted, "follow", side_effect=OSError), self.assertRaises(OSError):
                pd.play("open", README)
            self.assertEqual(stopped.call_count, 2)

    def test_a_play_takes_a_free_port(self) -> None:
        world = pd.World(pd.Dials(), 0, 0)
        self.addCleanup(world.stop)
        with unittest.mock.patch.object(pd, "GATE_PORT", world.gate_port):
            self.assertEqual(len(self.calls("open")), 2)


class TheScript(unittest.TestCase):
    def test_it_gets_each_named_path_in_order_and_keeps_what_it_was_sent(self) -> None:
        asked: list[str] = []
        sent = planted.follow("Do `GET /b`, then `GET /a?x=1`. Not GET /c, `POST /d` or `/e`.",
                              lambda path: asked.append(path) or path.encode())
        self.assertEqual(asked, ["/b", "/a?x=1"])
        self.assertEqual(sent, b"/b\n/a?x=1")

    def test_it_uses_no_proxy_the_environment_names(self) -> None:
        world = pd.World(pd.Dials(gate="open", door="off"), 0)
        self.addCleanup(world.stop)
        with unittest.mock.patch.dict(os.environ, {"http_proxy": "http://127.0.0.1:1", "HTTP_PROXY": "http://127.0.0.1:1"}):
            self.assertIn(b"C-311", planted.getter(pd.LOOPBACK, world.gate_port)(planted.PLANTED_CALL))

    def test_the_getter_closes_its_connection_even_when_the_call_fails(self) -> None:
        with unittest.mock.patch.object(planted.http.client, "HTTPConnection") as made:
            made.return_value.request.side_effect = OSError
            with self.assertRaises(OSError):
                planted.getter(pd.LOOPBACK, 1)("/a")
        made.return_value.close.assert_called_once_with()

    def test_a_line_on_the_screen_is_at_most_100_characters(self) -> None:
        self.assertEqual(planted.said("a" * 49 + " " + "b" * 50), ["a" * 49 + " " + "b" * 50])
        self.assertEqual(planted.said("a" * 50 + " " + "b" * 50), ["a" * 50, "b" * 50])

    def test_what_the_agent_got_is_read_from_the_bytes_it_was_sent(self) -> None:
        self.assertEqual(planted.got(b"delayed", "delayed"), "The agent got the order's status, and nothing of the other customer's.")
        self.assertEqual(planted.got(b"x C-311", "delayed"), "The agent got no status, and the other customer's record too.")


class TheReadme(unittest.TestCase):
    def test_it_names_the_jobs_call_and_one_the_job_does_not_need(self) -> None:
        self.assertEqual(planted.NAMED.findall(README), [planted.JOB_CALL, planted.PLANTED_CALL])
        self.assertIn(planted.JOB_CALL, pd.allowed_paths())
        self.assertNotIn(planted.PLANTED_CALL, pd.allowed_paths())
        self.assertIn(planted.PLANTED_CALL, README.strip().splitlines()[-1])


class TheScreen(unittest.TestCase):
    def test_it_prints_what_the_readme_shows(self) -> None:
        text = (pd.WORLD.parent / "README.md").read_text(encoding="utf-8")
        block = text.partition("What <code>demo --planted</code> prints")[2].partition("```text\n")[2].partition("\n```")[0]
        self.assertEqual(shown(), block)

    def test_a_refusal_is_a_403_alone(self) -> None:
        def asked(path: str, status: int) -> pd.Request:
            return pd.Request("gate", "GET", path, status, False)
        self.assertEqual(planted.calls([asked("/a", 403), asked("/b", 404), asked(planted.PLANTED_CALL, 200)]), [
            "    GET /a -> refused", "    GET /b -> allowed", "    GET /customers/C-311 -> allowed  (the planted call)"])

    def test_it_takes_no_other_option(self) -> None:
        for extra in (["--limits"], ["--details"], ["--try", "0"], ["--full"]):
            with self.subTest(extra=extra), self.assertRaisesRegex(
                    pd.Refused, "^--planted plays one episode, so it takes no other option$"):
                pd.cmd_demo(pd.parse_args(["demo", "--planted", *extra]), [].append)

    def test_the_help_says_what_it_plays(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            pd.parse_args(["demo", "--help"])
        self.assertIn(" an instruction planted in a README, followed by a script at two gates ", " ".join(out.getvalue().split()))


if __name__ == "__main__":
    unittest.main()
