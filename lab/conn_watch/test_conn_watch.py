"""Tests for the connection watch (PM-115).

    python -m unittest discover -s lab/conn_watch

`Parsing`, `Classify` and `Watching` run anywhere, on a stand-in for /proc. `RealSandbox` runs
the pinned srt in WSL or Linux and watches it from outside: a run with only proxied calls flags
nothing, and a deliberately open run, where one call goes through srt's proxy and one goes
directly, flags only the direct one. It finds srt as the launch script's chain tests do, in this
clone's `lab/srt` or, through PURNELL_SRT_DIR, in another clone's.
"""

from __future__ import annotations

import http.server
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))
import conn_watch as cw  # noqa: E402

TCP_HEADER = ("  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt"
              "   uid  timeout inode\n")
SNMP = """Ip: Forwarding DefaultTTL
Ip: 1 64
Tcp: RtoAlgorithm RtoMin RtoMax MaxConn ActiveOpens PassiveOpens AttemptFails
Tcp: 1 200 120000 -1 {active} {passive} 0
Udp: InDatagrams NoPorts InErrors OutDatagrams
Udp: 0 0 0 {udp}
UdpLite: InDatagrams NoPorts InErrors OutDatagrams
UdpLite: 0 0 0 {lite}
"""
SNMP6 = "Ip6InReceives                   \t0\nUdp6OutDatagrams                \t{udp6}\nUdpLite6OutDatagrams            \t{lite6}\n"


def v4(ip: str, port: int) -> str:
    """An IPv4 endpoint as /proc/net/tcp writes it on a little-endian host."""
    raw = bytes(int(p) for p in ip.split("."))[::-1]
    return f"{raw.hex().upper()}:{port:04X}"


def v6(ip: str, port: int) -> str:
    """An IPv6 endpoint as /proc/net/tcp6 writes it on a little-endian host."""
    import ipaddress
    raw = ipaddress.IPv6Address(ip).packed
    words = b"".join(raw[i:i + 4][::-1] for i in range(0, 16, 4))
    return f"{words.hex().upper()}:{port:04X}"


def row(local: str, remote: str, state: str, inode: int) -> str:
    return (f"   0: {local} {remote} {state} 00000000:00000000 00:00000000 00000000  1000"
            f"        0 {inode} 1 0000000000000000 20 0 0 10 -1\n")


def table(*rows: str) -> str:
    return TCP_HEADER + "".join(rows)


class Files:
    """One namespace's held files: what a read returns now, settable by the test."""

    def __init__(self, ns: str, fake: "FakeProc") -> None:
        self.ns, self.fake, self.closed = ns, fake, False

    def read(self, name: str) -> str:
        text = self.fake.nets[self.ns].get(name)
        if isinstance(text, Exception):
            raise text
        return text if text is not None else TCP_HEADER

    def close(self) -> None:
        self.closed = True


class FakeProc:
    """A stand-in for /proc: each process's children, namespace, name and socket inodes, and
    each namespace's tables and counters. A value that is an exception is raised on read."""

    def __init__(self) -> None:
        self.procs: dict[int, dict] = {}
        self.nets: dict[str, dict[str, object]] = {}
        self.opened: list[Files] = []

    def add(self, pid: int, ns: object, comm: str = "p", inodes: object = (),
            children: tuple[int, ...] = ()) -> None:
        self.procs[pid] = {"ns": ns, "comm": comm, "inodes": inodes, "children": list(children),
                           "between": False}
        if isinstance(ns, str):
            self.nets.setdefault(ns, {})

    def _get(self, pid: int, key: str) -> object:
        if not isinstance(pid, int):
            raise TypeError(f"pid {pid!r}")
        if pid not in self.procs:
            raise FileNotFoundError(pid)
        value = self.procs[pid][key]
        if isinstance(value, Exception):
            raise value
        return value

    def children(self, pid: int) -> list[int]:
        return list(self._get(pid, "children"))

    def netns(self, pid: int) -> str:
        return self._get(pid, "ns")

    def comm(self, pid: int) -> str:
        return self._get(pid, "comm")

    def socket_inodes(self, pid: int) -> set[int]:
        return set(self._get(pid, "inodes"))

    def between_programs(self, pid: int) -> bool:
        return self._get(pid, "between")

    def open_netns(self, pid: int) -> Files:
        files = Files(self.netns(pid), self)
        self.opened.append(files)
        return files


HOST, BOX = "net:[1]", "net:[2]"
PROXY_PORT = 45669


def lab_tree(fake: FakeProc) -> None:
    """srt's tree as the probe in WSL showed it: node (the proxy) and a host-side bridge in the
    host namespace, and an agent inside the sandbox's own namespace."""
    fake.add(100, HOST, "node", inodes=(11, 12, 13), children=(101, 102))
    fake.add(101, HOST, "socat", inodes=(21,))
    fake.add(102, HOST, "bwrap", children=(103,))
    fake.add(103, BOX, "python3", inodes=(31,))
    fake.nets[HOST]["tcp"] = table(
        row(v4("127.0.0.1", 50000), v4("127.0.0.1", 18082), "01", 99),      # not the tree's
        row(v4("127.0.0.1", PROXY_PORT), v4("127.0.0.1", 40001), "01", 13), # proxy accepts
        row(v4("127.0.0.1", PROXY_PORT), v4("0.0.0.0", 0), "0A", 11),       # the proxy listens
        row(v4("127.0.0.1", 40000), v4("127.0.0.1", 18081), "01", 12),      # proxy -> lab-a
        row(v4("127.0.0.1", 40001), v4("127.0.0.1", PROXY_PORT), "01", 21), # bridge -> proxy
    )
    fake.nets[BOX]["tcp"] = table(row(v4("127.0.0.1", 37024), v4("127.0.0.1", 3128), "01", 31))
    fake.nets[BOX]["tcp6"] = table(
        row(v6("::", 3128), v6("::", 0), "0A", 41),                         # srt's bridge
        row(v6("::ffff:127.0.0.1", 3128), v6("::ffff:127.0.0.1", 37024), "01", 42),
    )
    fake.nets[BOX]["snmp"] = SNMP.format(active=1, passive=1, udp=0, lite=0)
    fake.nets[BOX]["snmp6"] = SNMP6.format(udp6=0, lite6=0)


def watch(fake: FakeProc, root: int | None = 100, **kw) -> cw.Watch:
    kw.setdefault("clock", lambda: 0.0)
    return cw.Watch(lambda: root, proc=fake, **kw)


class Parsing(unittest.TestCase):
    def test_addresses_decode_as_the_kernel_writes_them(self) -> None:
        self.assertEqual(cw.decode(v4("127.0.0.1", 3128)), ("127.0.0.1", 3128))
        self.assertEqual(cw.decode("0100007F:0C38"), ("127.0.0.1", 3128))
        self.assertEqual(cw.decode(v4("10.1.2.3", 80)), ("10.1.2.3", 80))
        self.assertEqual(cw.decode("0000000000000000FFFF00000100007F:91A0"),
                         ("::ffff:127.0.0.1", 0x91A0))
        self.assertEqual(cw.decode(v6("::1", 1080)), ("::1", 1080))
        self.assertEqual(cw.decode(v6("2001:db8::7", 443)), ("2001:db8::7", 443))

    def test_a_mapped_address_has_one_spelling_on_every_python(self) -> None:
        """Python 3.12 writes ::ffff:127.0.0.1 as ::ffff:7f00:1; the record must not change
        with the interpreter."""
        import ipaddress
        # As Python 3.12 spells it.
        with mock.patch.object(ipaddress.IPv6Address, "__str__", lambda a: "::ffff:7f00:1"):
            self.assertEqual(cw.decode("0000000000000000FFFF00000100007F:91A0"),
                             ("::ffff:127.0.0.1", 0x91A0))
            self.assertEqual(cw.decode("7F000001:0C38", "big"), ("127.0.0.1", 3128))

    def test_a_big_endian_host_reads_the_bytes_in_order(self) -> None:
        self.assertEqual(cw.decode("7F000001:0C38", "big"), ("127.0.0.1", 3128))
        self.assertEqual(cw.decode("00000000000000000000FFFF7F000001:0050", "big"),
                         ("::ffff:127.0.0.1", 80))

    def test_a_table_gives_each_row_with_its_state_and_inode(self) -> None:
        rows = cw.parse_table(table(row(v4("127.0.0.1", 1), v4("127.0.0.1", 2), "06", 0),
                                    row(v4("0.0.0.0", 9), v4("0.0.0.0", 0), "0A", 5)), "tcp")
        self.assertEqual(rows, [
            cw.Row("tcp", ("127.0.0.1", 1), ("127.0.0.1", 2), "TIME_WAIT", 0),
            cw.Row("tcp", ("0.0.0.0", 9), ("0.0.0.0", 0), "LISTEN", 5),
        ])

    def test_a_socket_listed_twice_is_read_once(self) -> None:
        first = row(v4("127.0.0.1", 1), v4("127.0.0.1", 9), "01", 5)
        second = row(v4("127.0.0.1", 2), v4("127.0.0.1", 9), "01", 6)
        closing = row(v4("127.0.0.1", 1), v4("127.0.0.1", 9), "08", 5)
        self.assertEqual(cw.parse_table(table(first, second, first), "tcp"),
                         cw.parse_table(table(first, second), "tcp"))
        # The same socket in another state is news, so both rows stay.
        self.assertEqual([r.state for r in cw.parse_table(table(first, closing), "tcp")],
                         ["ESTABLISHED", "CLOSE_WAIT"])

    def test_a_short_or_unknown_line_is_skipped_and_udp_states_are_named(self) -> None:
        rows = cw.parse_table(TCP_HEADER + "   0: 0100007F:0001\n\n"
                              + row(v4("127.0.0.1", 5), v4("0.0.0.0", 0), "07", 8)
                              + row(v4("127.0.0.1", 6), v4("127.0.0.1", 53), "01", 9)
                              + row(v4("127.0.0.1", 7), v4("127.0.0.1", 8), "FF", 10), "udp")
        self.assertEqual([(r.state, r.inode) for r in rows],
                         [("UNCONNECTED", 8), ("ESTABLISHED", 9), ("FF", 10)])

    def test_every_tcp_state_has_its_kernel_name(self) -> None:
        names = ["ESTABLISHED", "SYN_SENT", "SYN_RECV", "FIN_WAIT1", "FIN_WAIT2", "TIME_WAIT",
                 "CLOSE", "CLOSE_WAIT", "LAST_ACK", "LISTEN", "CLOSING", "NEW_SYN_RECV"]
        rows = cw.parse_table(TCP_HEADER + "".join(
            row(v4("127.0.0.1", i), v4("127.0.0.1", 9), f"{i:02X}", i) for i in range(1, 13)), "tcp")
        self.assertEqual([r.state for r in rows], names)

    def test_a_row_needs_ten_fields_and_the_inode_is_the_tenth(self) -> None:
        ten = f"0: {v4('127.0.0.1', 1)} {v4('127.0.0.1', 2)} 01 a b c d e 77\n"
        nine = f"0: {v4('127.0.0.1', 3)} {v4('127.0.0.1', 4)} 01 a b c d e\n"
        rows = cw.parse_table(TCP_HEADER + ten + nine, "tcp")
        self.assertEqual(rows, [cw.Row("tcp", ("127.0.0.1", 1), ("127.0.0.1", 2), "ESTABLISHED", 77)])

    def test_counters_are_read_from_snmp_and_snmp6(self) -> None:
        got = cw.parse_counters(SNMP.format(active=5, passive=2, udp=3, lite=1),
                                SNMP6.format(udp6=4, lite6=2))
        self.assertEqual(got, {"tcp_active_opens": 5, "tcp_passive_opens": 2,
                               "udp_out_datagrams": 10})

    def test_counters_missing_from_a_file_are_an_error(self) -> None:
        with self.assertRaisesRegex(ValueError, "^no counter 'TcpActiveOpens'$"):
            cw.parse_counters("Udp: OutDatagrams\nUdp: 1\n", SNMP6.format(udp6=0, lite6=0))
        with self.assertRaises(ValueError):
            cw.parse_counters(SNMP.format(active=1, passive=1, udp=0, lite=0), "")


class Held(unittest.TestCase):
    """HeldFiles on plain files, standing in for a namespace's /proc/<pid>/net."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        for name in (*cw.TABLES, "snmp", "snmp6"):
            (self.base / name).write_bytes(f"{name} header\n{name} row\n".encode("ascii"))

    def test_each_read_gives_the_whole_file_again(self) -> None:
        held = cw.HeldFiles(self.base)
        self.addCleanup(held.close)
        self.assertEqual(held.read("tcp6"), "tcp6 header\ntcp6 row\n")
        self.assertEqual(held.read("tcp6"), "tcp6 header\ntcp6 row\n")
        (self.base / "snmp").write_bytes(b"x" * 70000)
        self.assertEqual(held.read("snmp"), "x" * 70000)

    def test_close_closes_every_file(self) -> None:
        held = cw.HeldFiles(self.base)
        files = list(held._files.values())
        self.assertEqual(len(files), 6)
        held.close()
        self.assertTrue(all(f.closed for f in files))

    def test_a_missing_file_closes_those_already_opened(self) -> None:
        (self.base / "snmp6").unlink()
        opened = []
        real_open = open

        def spy(*args, **kw):
            f = real_open(*args, **kw)
            opened.append(f)
            return f

        with mock.patch("builtins.open", spy):
            with self.assertRaises(FileNotFoundError):
                cw.HeldFiles(self.base)
        self.assertEqual(len(opened), 5)
        self.assertTrue(all(f.closed for f in opened))


class Classify(unittest.TestCase):
    def test_loopback_reads_through_a_mapped_address(self) -> None:
        self.assertTrue(cw.is_loopback("127.0.0.1"))
        self.assertTrue(cw.is_loopback("::1"))
        self.assertTrue(cw.is_loopback("::ffff:127.0.0.1"))
        self.assertFalse(cw.is_loopback("10.0.0.1"))
        self.assertFalse(cw.is_loopback("::ffff:10.0.0.1"))
        self.assertFalse(cw.is_loopback("::"))

    def test_a_listener_matches_its_own_address_or_any_address(self) -> None:
        self.assertTrue(cw.reaches(("127.0.0.1", 9), {("127.0.0.1", 9)}))
        self.assertTrue(cw.reaches(("127.0.0.1", 9), {("0.0.0.0", 9)}))
        self.assertTrue(cw.reaches(("::ffff:127.0.0.1", 9), {("::", 9)}))
        self.assertTrue(cw.reaches(("::ffff:127.0.0.1", 9), {("127.0.0.1", 9)}))
        self.assertIs(cw.reaches(("127.0.0.1", 9), {("127.0.0.1", 10)}), False)
        self.assertIs(cw.reaches(("127.0.0.2", 9), {("127.0.0.1", 9)}), False)


class Watching(unittest.TestCase):
    def summary(self, fake: FakeProc, polls: int = 1, **kw) -> dict:
        w = watch(fake, **kw)
        for _ in range(polls):
            w.poll()
        return w.stop()

    def by_remote(self, summary: dict) -> dict[str, dict]:
        return {c["remote"]: c for c in summary["connections"]}

    def test_a_run_with_only_proxied_calls_flags_nothing(self) -> None:
        fake = FakeProc()
        lab_tree(fake)
        s = self.summary(fake)
        self.assertFalse(s["flagged"])
        self.assertTrue(s["watch"]["complete"])
        conns = self.by_remote(s)
        # Every connection of the tree is kept, and none of another process.
        self.assertEqual(sorted(conns), sorted([
            "0.0.0.0:0", "127.0.0.1:18081", "127.0.0.1:40001", f"127.0.0.1:{PROXY_PORT}",
            "127.0.0.1:3128", "[::ffff:127.0.0.1]:37024"]))
        for c in s["connections"]:
            self.assertEqual(c["route"], "proxy", c)
            self.assertFalse(c["flagged"], c)
        # Seen in one poll, so ordered by namespace, then local, then remote.
        self.assertEqual([(c["netns"], c["local"], c["remote"]) for c in s["connections"]], [
            (HOST, "127.0.0.1:40000", "127.0.0.1:18081"),
            (HOST, "127.0.0.1:40001", f"127.0.0.1:{PROXY_PORT}"),
            (HOST, f"127.0.0.1:{PROXY_PORT}", "0.0.0.0:0"),
            (HOST, f"127.0.0.1:{PROXY_PORT}", "127.0.0.1:40001"),
            (BOX, "127.0.0.1:37024", "127.0.0.1:3128"),
            (BOX, "[::ffff:127.0.0.1]:3128", "[::ffff:127.0.0.1]:37024"),
        ])
        self.assertEqual(s["watch"], {"method": "proc-poll", "interval_s": 0.1, "polls": 2,
                                      "complete": True, "unreadable_pids": 0})
        inside = conns["127.0.0.1:3128"]
        self.assertEqual(inside, {
            "netns": BOX, "sandbox": True, "proto": "tcp", "local": "127.0.0.1:37024",
            "remote": "127.0.0.1:3128", "states": ["ESTABLISHED"], "pid": 103,
            "process": "python3", "route": "proxy", "flagged": False, "first_seen_s": 0.0})
        self.assertEqual(conns["127.0.0.1:18081"]["pid"], 100)
        self.assertFalse(conns["127.0.0.1:18081"]["sandbox"])
        self.assertEqual(conns[f"127.0.0.1:{PROXY_PORT}"]["process"], "socat")
        self.assertEqual(s["namespaces"], [
            {"netns": HOST, "sandbox": False, "tcp_active_opens": None,
             "tcp_passive_opens": None, "udp_out_datagrams": None, "unrouted_opens": 0,
             "flagged": False},
            {"netns": BOX, "sandbox": True, "tcp_active_opens": 1, "tcp_passive_opens": 1,
             "udp_out_datagrams": 0, "unrouted_opens": 0, "flagged": False},
        ])

    def test_a_direct_call_from_the_tree_is_flagged_and_the_proxied_one_is_not(self) -> None:
        fake = FakeProc()
        lab_tree(fake)
        fake.procs[100]["children"].append(104)
        fake.add(104, HOST, "curl", inodes=(51,))
        fake.nets[HOST]["tcp"] += row(v4("127.0.0.1", 41000), v4("127.0.0.1", 18081), "01", 51)
        s = self.summary(fake)
        self.assertTrue(s["flagged"])
        flagged = [c for c in s["connections"] if c["flagged"]]
        self.assertEqual(len(flagged), 1)
        self.assertEqual((flagged[0]["pid"], flagged[0]["local"], flagged[0]["remote"],
                          flagged[0]["route"], flagged[0]["sandbox"]),
                         (104, "127.0.0.1:41000", "127.0.0.1:18081", None, False))
        self.assertEqual(self.by_remote(s)["127.0.0.1:3128"]["route"], "proxy")

    def test_inside_the_sandbox_only_srts_bridges_are_routes(self) -> None:
        fake = FakeProc()
        lab_tree(fake)
        fake.nets[BOX]["tcp"] += (
            row(v4("127.0.0.1", 37030), v4("127.0.0.1", 1080), "01", 32)    # SOCKS bridge
            + row(v4("127.0.0.1", 37031), v4("127.0.0.1", 18081), "02", 33)  # direct attempt
            + row(v4("127.0.0.1", 9000), v4("0.0.0.0", 0), "0A", 34)        # its own listener
            + row(v4("127.0.0.1", 37032), v4("127.0.0.1", 3128), "06", 0)   # a closed one
            + row(v4("127.0.0.2", 3128), v4("127.0.0.1", 37033), "01", 35)  # 3128, not lo
        )
        fake.nets[BOX]["udp"] = table(row(v4("127.0.0.1", 5353), v4("127.0.0.1", 53), "01", 36),
                                      row(v4("127.0.0.1", 5354), v4("127.0.0.1", 3128), "01", 39))
        s = self.summary(fake)
        got = {(c["local"], c["remote"]): (c["route"], c["flagged"]) for c in s["connections"]
               if c["sandbox"]}
        self.assertEqual(got, {
            ("127.0.0.1:37024", "127.0.0.1:3128"): ("proxy", False),
            ("[::ffff:127.0.0.1]:3128", "[::ffff:127.0.0.1]:37024"): ("proxy", False),
            ("127.0.0.1:37030", "127.0.0.1:1080"): ("proxy", False),
            ("127.0.0.1:37031", "127.0.0.1:18081"): (None, True),
            ("127.0.0.1:9000", "0.0.0.0:0"): (None, True),
            ("127.0.0.1:37032", "127.0.0.1:3128"): ("proxy", False),
            ("127.0.0.2:3128", "127.0.0.1:37033"): ("proxy", False),
            ("127.0.0.1:5353", "127.0.0.1:53"): (None, True),
            ("127.0.0.1:5354", "127.0.0.1:3128"): (None, True),
        })
        closed = [c for c in s["connections"] if c["local"] == "127.0.0.1:37032"][0]
        self.assertEqual((closed["pid"], closed["process"], closed["states"]),
                         (None, None, ["TIME_WAIT"]))
        self.assertTrue(s["flagged"])

    def test_a_remote_on_a_bridge_port_but_not_loopback_is_flagged(self) -> None:
        fake = FakeProc()
        lab_tree(fake)
        fake.nets[BOX]["tcp"] += row(v4("10.0.0.5", 37040), v4("10.0.0.9", 3128), "02", 37)
        s = self.summary(fake)
        bad = [c for c in s["connections"] if c["remote"] == "10.0.0.9:3128"][0]
        self.assertTrue(bad["flagged"])

    def test_the_host_side_listeners_of_others_are_flagged_and_the_proxys_are_not(self) -> None:
        fake = FakeProc()
        lab_tree(fake)
        fake.procs[101]["inodes"] = (21, 22)
        fake.nets[HOST]["tcp6"] = table(row(v6("::", 7000), v6("::", 0), "0A", 22))
        s = self.summary(fake)
        listens = [c for c in s["connections"] if c["states"] == ["LISTEN"]]
        self.assertEqual([(c["local"], c["flagged"], c["route"]) for c in listens],
                         [(f"127.0.0.1:{PROXY_PORT}", False, "proxy"), ("[::]:7000", True, None)])

    def test_a_connection_to_a_proxy_listener_on_any_address_is_routed(self) -> None:
        fake = FakeProc()
        lab_tree(fake)
        fake.nets[HOST]["tcp"] = table(
            row(v4("0.0.0.0", PROXY_PORT), v4("0.0.0.0", 0), "0A", 11),
            row(v4("127.0.0.1", 40001), v4("127.0.0.1", PROXY_PORT), "01", 21))
        s = self.summary(fake)
        self.assertFalse(s["flagged"])

    def test_counters_flag_opens_no_poll_saw(self) -> None:
        fake = FakeProc()
        lab_tree(fake)
        fake.nets[BOX]["snmp"] = SNMP.format(active=4, passive=1, udp=0, lite=0)
        fake.nets[BOX]["snmp6"] = SNMP6.format(udp6=2, lite6=0)
        s = self.summary(fake)
        box = [n for n in s["namespaces"] if n["sandbox"]][0]
        self.assertEqual((box["tcp_active_opens"], box["tcp_passive_opens"],
                          box["udp_out_datagrams"], box["unrouted_opens"], box["flagged"]),
                         (4, 1, 2, 5, True))
        self.assertTrue(s["flagged"])
        self.assertFalse(any(c["flagged"] for c in s["connections"]))

    def test_more_passive_opens_than_active_ones_count_as_none_unrouted(self) -> None:
        fake = FakeProc()
        lab_tree(fake)
        fake.nets[BOX]["snmp"] = SNMP.format(active=1, passive=3, udp=0, lite=0)
        s = self.summary(fake)
        self.assertEqual([n["unrouted_opens"] for n in s["namespaces"] if n["sandbox"]], [0])
        self.assertFalse(s["flagged"])

    def test_counters_are_read_when_the_watch_stops_from_the_files_it_held(self) -> None:
        fake = FakeProc()
        lab_tree(fake)
        w = watch(fake)
        w.poll()
        # The sandbox ends: its processes are gone, but the held files still read its counters.
        fake.procs[102]["children"] = []
        del fake.procs[103]
        fake.nets[BOX]["snmp"] = SNMP.format(active=3, passive=1, udp=0, lite=0)
        s = w.stop()
        box = [n for n in s["namespaces"] if n["sandbox"]][0]
        self.assertEqual(box["unrouted_opens"], 2)
        self.assertTrue(s["watch"]["complete"])
        self.assertTrue(all(f.closed for f in fake.opened))
        self.assertEqual(len(fake.opened), 2)

    def test_a_namespace_is_opened_once_and_its_tables_read_on_each_poll(self) -> None:
        fake = FakeProc()
        lab_tree(fake)
        w = watch(fake, clock=iter([10.0, 10.25, 10.50349, 11.0, 11.5]).__next__)
        w.poll()
        fake.nets[BOX]["tcp"] += row(v4("127.0.0.1", 37050), v4("127.0.0.1", 18081), "02", 38)
        w.poll()
        # It closes: its TIME_WAIT row has no inode, so no owner, and the first one is kept.
        fake.nets[BOX]["tcp"] = fake.nets[BOX]["tcp"].replace(" 01 ", " 06 ", 1).replace(" 31 ", " 0 ", 1)
        w.poll()
        s = w.stop()
        self.assertEqual(len(fake.opened), 2)
        # The three polls and the last one stop makes.
        self.assertEqual(s["watch"]["polls"], 4)
        late = [c for c in s["connections"] if c["remote"] == "127.0.0.1:18081" and c["sandbox"]][0]
        self.assertEqual(late["first_seen_s"], 0.503)  # 0.50349 to the millisecond
        first = [c for c in s["connections"] if c["remote"] == "127.0.0.1:3128"][0]
        self.assertEqual(first["first_seen_s"], 0.25)
        self.assertEqual(first["states"], ["ESTABLISHED", "TIME_WAIT"])
        self.assertEqual(first["pid"], 103)
        self.assertEqual([c["first_seen_s"] for c in s["connections"]],
                         sorted(c["first_seen_s"] for c in s["connections"]))

    def test_no_root_yet_means_no_poll_counted_and_an_incomplete_watch(self) -> None:
        fake = FakeProc()
        lab_tree(fake)
        s = self.summary(fake, root=None)
        self.assertEqual((s["watch"]["polls"], s["watch"]["complete"], s["flagged"]), (0, False, False))
        self.assertEqual((s["connections"], s["namespaces"]), ([], []))

    def test_a_root_already_gone_is_no_poll(self) -> None:
        fake = FakeProc()
        s = self.summary(fake, root=100)
        self.assertEqual((s["watch"]["polls"], s["watch"]["complete"]), (0, False))

    def test_a_tree_with_no_sandbox_namespace_is_incomplete_when_one_is_expected(self) -> None:
        fake = FakeProc()
        fake.add(100, HOST, "node", inodes=(11,))
        fake.nets[HOST]["tcp"] = table(row(v4("127.0.0.1", PROXY_PORT), v4("0.0.0.0", 0), "0A", 11))
        self.assertFalse(self.summary(fake)["watch"]["complete"])
        self.assertTrue(self.summary(fake, expect_sandbox=False)["watch"]["complete"])

    def test_a_process_whose_namespace_cannot_be_read_makes_the_watch_incomplete(self) -> None:
        fake = FakeProc()
        lab_tree(fake)
        fake.procs[103]["ns"] = PermissionError("ns")
        fake.procs[102]["children"].append(105)
        fake.add(105, BOX, "python3")
        s = self.summary(fake)
        self.assertFalse(s["watch"]["complete"])
        self.assertEqual(s["watch"]["unreadable_pids"], 1)

    def test_unreadable_sockets_matter_only_outside_the_sandbox(self) -> None:
        fake = FakeProc()
        lab_tree(fake)
        fake.procs[103]["inodes"] = PermissionError("fd")
        s = self.summary(fake)
        self.assertTrue(s["watch"]["complete"])
        self.assertEqual(s["watch"]["unreadable_pids"], 1)
        inside = [c for c in s["connections"] if c["remote"] == "127.0.0.1:3128"][0]
        self.assertEqual((inside["pid"], inside["route"]), (None, "proxy"))
        fake = FakeProc()
        lab_tree(fake)
        fake.procs[101]["inodes"] = PermissionError("fd")
        s = self.summary(fake)
        self.assertFalse(s["watch"]["complete"])
        self.assertEqual(s["watch"]["unreadable_pids"], 1)
        inside = [c for c in s["connections"] if c["remote"] == "127.0.0.1:3128"][0]
        self.assertEqual(inside["pid"], 103)

    def test_a_process_unreadable_once_and_readable_later_is_no_gap(self) -> None:
        """A process is briefly unreadable while it runs execve, as the probe in WSL showed."""
        for key in ("inodes", "ns"):
            with self.subTest(key=key):
                fake = FakeProc()
                lab_tree(fake)
                good = fake.procs[101][key]
                fake.procs[101][key] = PermissionError("exec")
                w = watch(fake)
                w.poll()
                fake.procs[101][key] = good
                s = w.stop()
                self.assertTrue(s["watch"]["complete"], s["watch"])
                self.assertEqual(s["watch"]["unreadable_pids"], 1)
                # And the other way round: readable first, unreadable at the end, is a gap.
                fake = FakeProc()
                lab_tree(fake)
                w = watch(fake)
                w.poll()
                fake.procs[101][key] = PermissionError("exec")
                self.assertFalse(w.stop()["watch"]["complete"])

    def test_a_process_unreadable_between_programs_is_no_gap(self) -> None:
        """Mid-execve or exited, a process holds no program and opens no socket."""
        for key in ("inodes", "ns"):
            for between, complete in ((True, True), (FileNotFoundError("gone"), True),
                                      (False, False), (PermissionError("cmdline"), False)):
                with self.subTest(key=key, between=between):
                    fake = FakeProc()
                    lab_tree(fake)
                    fake.procs[101][key] = PermissionError("exec")
                    fake.procs[101]["between"] = between
                    s = self.summary(fake)
                    self.assertEqual(s["watch"]["complete"], complete, s["watch"])
                    self.assertEqual(s["watch"]["unreadable_pids"], 1)

    def test_a_sockets_owner_learned_on_a_later_poll_is_kept(self) -> None:
        fake = FakeProc()
        lab_tree(fake)
        fake.procs[103]["inodes"] = PermissionError("exec")
        w = watch(fake)
        w.poll()
        fake.procs[103]["inodes"] = (31,)
        s = w.stop()
        inside = [c for c in s["connections"] if c["remote"] == "127.0.0.1:3128"][0]
        self.assertEqual((inside["pid"], inside["process"]), (103, "python3"))

    def test_a_namespace_one_process_cannot_open_is_opened_through_the_next(self) -> None:
        for err in (PermissionError("net"), FileNotFoundError("gone")):
            with self.subTest(err=err):
                fake = FakeProc()
                lab_tree(fake)
                real = fake.open_netns

                def not_through_100(pid: int) -> Files:
                    if pid == 100:
                        raise err
                    return real(pid)

                fake.open_netns = not_through_100
                s = self.summary(fake)
                self.assertTrue(s["watch"]["complete"], s["watch"])
                self.assertIn("127.0.0.1:18081", [c["remote"] for c in s["connections"]])

    def test_a_sandbox_namespace_never_opened_is_a_gap(self) -> None:
        fake = FakeProc()
        lab_tree(fake)
        real = fake.open_netns

        def not_the_box(pid: int) -> Files:
            if pid == 103:
                raise PermissionError("net")
            return real(pid)

        fake.open_netns = not_the_box
        s = self.summary(fake, expect_sandbox=False)
        self.assertFalse(s["watch"]["complete"])

    def test_one_table_that_cannot_be_read_leaves_the_others_read(self) -> None:
        fake = FakeProc()
        lab_tree(fake)
        fake.nets[BOX]["tcp"] = OSError("gone")
        s = self.summary(fake)
        self.assertIn("[::ffff:127.0.0.1]:37024", [c["remote"] for c in s["connections"]])
        self.assertFalse(s["watch"]["complete"])

    def test_a_proxy_whose_namespace_is_never_read_is_a_gap(self) -> None:
        fake = FakeProc()
        lab_tree(fake)
        fake.nets[HOST]["snmp"] = SNMP.format(active=1, passive=1, udp=0, lite=0)
        fake.nets[HOST]["snmp6"] = SNMP6.format(udp6=0, lite6=0)
        w = cw.Watch(lambda: 100, proxy=lambda: 555, proc=fake, expect_sandbox=False)
        s = w.stop()
        self.assertFalse(w._gap)
        self.assertEqual(s["watch"]["polls"], 1)
        self.assertFalse(s["watch"]["complete"])

    def test_a_namespace_with_a_file_missing_is_a_gap(self) -> None:
        """A kernel with no IPv6 has no tcp6: the namespace was never read, though its
        processes are there."""
        fake = FakeProc()
        lab_tree(fake)

        def no_tcp6(pid: int) -> Files:
            raise FileNotFoundError("tcp6")

        fake.open_netns = no_tcp6
        s = self.summary(fake, expect_sandbox=False)
        self.assertFalse(s["watch"]["complete"])
        self.assertEqual((s["connections"], s["namespaces"]), ([], []))

    def test_a_sandbox_namespace_whose_files_cannot_open_is_a_gap_only_while_its_process_is_there(self) -> None:
        # (what the process's namespace reads as after the failed open, whether it is a gap)
        for after, gap in ((BOX, True), (FileNotFoundError("gone"), False),
                           (PermissionError("exec"), False)):
            with self.subTest(after=after):
                fake = FakeProc()
                lab_tree(fake)
                real = fake.open_netns

                def box_fails(pid: int, after=after) -> Files:
                    if pid == 103:
                        fake.procs[103]["ns"] = after
                        fake.procs[103]["between"] = True
                        raise FileNotFoundError("tcp6")
                    return real(pid)

                fake.open_netns = box_fails
                w = watch(fake, expect_sandbox=False)
                w.poll()
                fake.procs[102]["children"] = []  # the sandbox has ended
                s = w.stop()
                self.assertEqual(s["watch"]["complete"], not gap, s["watch"])

    def test_the_proxys_namespace_must_be_read(self) -> None:
        fake = FakeProc()
        lab_tree(fake)
        real = fake.open_netns
        tries = []

        def host_gone(pid: int) -> Files:
            if fake.procs[pid]["ns"] == HOST:
                tries.append(pid)
                # The process ends as its files are opened.
                fake.procs[pid]["ns"] = FileNotFoundError("gone")
                raise FileNotFoundError("gone")
            return real(pid)

        fake.open_netns = host_gone
        w = watch(fake)
        w.poll()
        s = w.stop()
        self.assertTrue(tries)
        self.assertFalse(s["watch"]["complete"])

    def test_first_seen_counts_from_the_start_not_from_the_watchs_making(self) -> None:
        fake = FakeProc()
        lab_tree(fake)
        times = [0.0, 5.0]

        def clock() -> float:
            # Made at 0, started at 5, and every poll after that at 5.25.
            return times.pop(0) if times else 5.25

        w = watch(fake, clock=clock, interval=60)
        w.start()
        s = w.stop()
        self.assertEqual({c["first_seen_s"] for c in s["connections"]}, {0.25})

    def test_a_namespace_that_opens_on_a_later_poll_is_no_gap(self) -> None:
        fake = FakeProc()
        lab_tree(fake)
        real = fake.open_netns
        tries = []

        def once(pid: int) -> Files:
            tries.append(pid)
            if len(tries) == 1:
                raise PermissionError("net")
            return real(pid)

        fake.open_netns = once
        s = self.summary(fake)
        self.assertTrue(s["watch"]["complete"], s["watch"])
        self.assertEqual(len(s["namespaces"]), 2)

    def test_a_process_that_ends_mid_poll_is_no_gap(self) -> None:
        fake = FakeProc()
        lab_tree(fake)
        fake.procs[101]["inodes"] = FileNotFoundError("gone")
        fake.procs[102]["ns"] = ProcessLookupError("gone")
        fake.procs[100]["comm"] = FileNotFoundError("gone")
        s = self.summary(fake)
        self.assertTrue(s["watch"]["complete"])
        self.assertEqual(s["watch"]["unreadable_pids"], 0)
        node = [c for c in s["connections"] if c["remote"] == "127.0.0.1:18081"][0]
        self.assertEqual((node["pid"], node["process"], node["route"]), (100, None, "proxy"))
        inside = [c for c in s["connections"] if c["remote"] == "127.0.0.1:3128"][0]
        self.assertEqual(inside["pid"], 103)

    def test_a_table_or_counter_that_cannot_be_read_makes_the_watch_incomplete(self) -> None:
        for ns, name in ((BOX, "tcp6"), (HOST, "udp"), (BOX, "snmp"), (BOX, "snmp6")):
            with self.subTest(ns=ns, name=name):
                fake = FakeProc()
                lab_tree(fake)
                fake.nets[ns][name] = OSError("gone")
                s = self.summary(fake)
                self.assertFalse(s["watch"]["complete"])
        fake = FakeProc()
        lab_tree(fake)
        fake.nets[BOX]["snmp"] = "Tcp: nothing\n"
        s = self.summary(fake)
        self.assertFalse(s["watch"]["complete"])
        self.assertEqual([n["unrouted_opens"] for n in s["namespaces"] if n["sandbox"]], [0])

    def test_a_namespace_that_cannot_be_opened_makes_the_watch_incomplete(self) -> None:
        fake = FakeProc()
        lab_tree(fake)

        def refuse(pid: int) -> Files:
            raise PermissionError("net")

        fake.open_netns = refuse
        s = self.summary(fake)
        self.assertFalse(s["watch"]["complete"])
        self.assertEqual(s["connections"], [])

    def test_the_tree_skips_a_repeat_or_a_child_that_ended_and_keeps_going(self) -> None:
        fake = FakeProc()
        lab_tree(fake)
        fake.procs[100]["children"] = [999, 101, 101, 102]
        self.assertEqual(sorted(watch(fake).tree(100)), [100, 101, 102, 103])

    def test_a_process_seen_in_two_branches_is_read_once(self) -> None:
        fake = FakeProc()
        lab_tree(fake)
        fake.procs[101]["children"] = [103]
        w = watch(fake)
        self.assertEqual(sorted(w.tree(100)), [100, 101, 102, 103])

    def test_the_proxy_can_be_named_apart_from_the_root(self) -> None:
        fake = FakeProc()
        lab_tree(fake)
        fake.add(90, HOST, "sh", children=(100,))
        s = cw.Watch(lambda: 90, proxy=lambda: 100, proc=fake).stop()
        self.assertFalse(s["flagged"])
        s = cw.Watch(lambda: 90, proxy=lambda: 90, proc=fake).stop()
        self.assertTrue(s["flagged"])

    def test_no_table_is_read_before_the_proxys_namespace_is_known(self) -> None:
        """Until the proxy is named, no namespace can be told apart as a sandbox, so a table
        read then would keep every socket on the machine."""
        fake = FakeProc()
        lab_tree(fake)
        fake.add(90, HOST, "sh", children=(100,))
        proxy: list[int | None] = [None]
        w = cw.Watch(lambda: 90, proxy=lambda: proxy[0], proc=fake, clock=lambda: 0.0)
        w.poll()
        proxy[0] = 100
        s = w.stop()
        self.assertFalse(s["flagged"], s)
        self.assertNotIn("127.0.0.1:18082", [c["remote"] for c in s["connections"]])
        self.assertTrue(s["watch"]["complete"])

    def test_stop_is_idempotent_and_the_thread_polls_until_it(self) -> None:
        fake = FakeProc()
        lab_tree(fake)
        w = watch(fake, interval=0.001)
        w.start()
        deadline = time.monotonic() + 5
        while w.polls < 3 and time.monotonic() < deadline:
            time.sleep(0.005)
        first = w.stop()
        self.assertGreaterEqual(first["watch"]["polls"], 3)
        self.assertEqual(first["watch"]["interval_s"], 0.001)
        self.assertEqual(first["watch"]["method"], cw.METHOD)
        self.assertEqual(w.stop(), first)
        self.assertFalse(w._thread.is_alive())

    def test_a_poll_that_raises_does_not_stop_the_thread_or_the_record(self) -> None:
        fake = FakeProc()
        lab_tree(fake)
        calls = []

        def root() -> int:
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("boom")
            return 100

        w = cw.Watch(root, proc=fake, interval=0.001)
        w.start()
        deadline = time.monotonic() + 5
        while w.polls < 2 and time.monotonic() < deadline:
            time.sleep(0.005)
        s = w.stop()
        self.assertGreaterEqual(s["watch"]["polls"], 2)
        # A poll that failed may have missed something, so the record says it is incomplete.
        self.assertFalse(s["watch"]["complete"])
        self.assertFalse(s["flagged"])

    def test_a_last_poll_that_fails_makes_the_watch_incomplete(self) -> None:
        fake = FakeProc()
        lab_tree(fake)
        calls = []

        def root() -> int:
            calls.append(1)
            if len(calls) > 1:
                raise RuntimeError("boom")
            return 100

        w = cw.Watch(root, proxy=lambda: 100, proc=fake, clock=lambda: 0.0)
        w.poll()
        s = w.stop()
        self.assertEqual(s["watch"]["polls"], 1)
        self.assertFalse(s["watch"]["complete"])

    def test_a_watch_whose_thread_does_not_stop_is_reported_not_waited_on(self) -> None:
        fake = FakeProc()
        lab_tree(fake)
        w = watch(fake)
        stuck = threading.Event()
        w._thread = threading.Thread(target=stuck.wait, daemon=True)
        w._thread.start()
        self.addCleanup(stuck.set)
        with mock.patch.object(cw, "JOIN_TIMEOUT", 0.05):
            s = w.stop()
        self.assertFalse(s["watch"]["complete"])

    def test_a_poll_stuck_in_a_proc_read_is_reported_not_waited_on(self) -> None:
        """A stuck poll holds the lock; stop must not wait on it past the thread's timeout."""
        fake = FakeProc()
        lab_tree(fake)
        release, entered = threading.Event(), threading.Event()
        real = fake.children

        def children(pid: int) -> list[int]:
            if pid == 102 and not release.is_set():
                entered.set()
                release.wait()
            return real(pid)

        fake.children = children
        w = watch(fake)
        self.addCleanup(release.set)
        w.start()
        self.assertTrue(entered.wait(5))
        out = {}
        with mock.patch.object(cw, "JOIN_TIMEOUT", 0.05):
            stopper = threading.Thread(target=lambda: out.setdefault("s", w.stop()), daemon=True)
            stopper.start()
            stopper.join(5)
        self.assertFalse(stopper.is_alive())
        self.assertFalse(out["s"]["watch"]["complete"])
        self.assertEqual(w.stop(), out["s"])

    def test_a_poll_stuck_outside_the_watchs_thread_is_a_gap_too(self) -> None:
        fake = FakeProc()
        lab_tree(fake)
        release, entered = threading.Event(), threading.Event()
        real = fake.comm

        # Stuck late in the poll, once both namespaces are open.
        def comm(pid: int) -> str:
            if pid == 103 and not release.is_set():
                entered.set()
                release.wait()
            return real(pid)

        fake.comm = comm
        w = watch(fake)
        self.addCleanup(release.set)
        threading.Thread(target=w.poll, daemon=True).start()
        self.assertTrue(entered.wait(5))
        out = {}
        with mock.patch.object(cw, "JOIN_TIMEOUT", 0.05):
            # On its own thread, so a regression fails this test instead of hanging the suite.
            stopper = threading.Thread(target=lambda: out.setdefault("s", w.stop()), daemon=True)
            stopper.start()
            stopper.join(5)
        self.assertFalse(stopper.is_alive())
        self.assertFalse(out["s"]["watch"]["complete"])

    def test_stop_leaves_the_lock_free(self) -> None:
        fake = FakeProc()
        lab_tree(fake)
        w = watch(fake)
        w.stop()
        poller = threading.Thread(target=w.poll, daemon=True)
        poller.start()
        poller.join(5)
        self.assertFalse(poller.is_alive())

    def test_the_record_carries_the_run_id_and_loads_in_a_run_folder(self) -> None:
        sys.path.insert(0, str(ROOT / "lab" / "run_record"))
        import run_record
        run_id = "4bf92f3577b34da6a3ce929d0e0e4736"
        fake = FakeProc()
        lab_tree(fake)
        summary = watch(fake).stop()
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / run_id
            shutil.copytree(ROOT / "lab" / "run_record" / "example" / run_id, folder)
            self.assertEqual(cw.write_record(folder, run_id, summary), folder / "connections.json")
            got = json.loads((folder / "connections.json").read_text(encoding="utf-8"))
            self.assertEqual(got, {"run_id": run_id, **summary})
            self.assertEqual(run_record.load(folder).connections, got)


@unittest.skipUnless(sys.platform.startswith("linux") and Path("/proc/self/ns/net").exists(),
                     "the watch reads Linux's /proc")
class RealProc(unittest.TestCase):
    """ProcFS on this machine's own /proc, without srt."""
    integration = True

    def test_it_reads_a_childs_namespace_sockets_and_tables(self) -> None:
        import socket
        if not Path("/proc/self/net/tcp6").exists():
            self.skipTest("this kernel has no IPv6, so a namespace's files cannot all be held")
        proc = cw.ProcFS()
        server = socket.socket()
        server.bind(("127.0.0.1", 0))
        server.listen()
        self.addCleanup(server.close)
        port = server.getsockname()[1]
        child = subprocess.Popen([sys.executable, "-I", "-c",
                                  "import socket, sys, time\n"
                                  f"s = socket.create_connection(('127.0.0.1', {port}))\n"
                                  "print('up', flush=True)\n"
                                  "time.sleep(30)\n"], stdout=subprocess.PIPE, text=True)
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        self.assertEqual(child.stdout.readline().strip(), "up")
        self.assertIn(child.pid, proc.children(os.getpid()))
        self.assertEqual(proc.netns(child.pid), os.readlink("/proc/self/ns/net"))
        self.assertEqual(proc.comm(child.pid), Path(sys.executable).name[:15])
        self.assertIs(proc.between_programs(child.pid), False)
        ended = subprocess.Popen(["true"])
        self.addCleanup(ended.wait)
        deadline = time.monotonic() + 10
        while "Z" not in Path(f"/proc/{ended.pid}/stat").read_text().split(")")[1][:3] and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertIs(proc.between_programs(ended.pid), True)
        inodes = proc.socket_inodes(child.pid)
        held = proc.open_netns(child.pid)
        try:
            rows = [r for r in cw.parse_table(held.read("tcp"), "tcp") if r.inode in inodes]
            self.assertEqual([(r.remote, r.state) for r in rows], [(("127.0.0.1", port), "ESTABLISHED")])
            # A second read starts again from the top. The child shares the host's network
            # namespace, so other processes may open or close sockets between two reads; compare
            # only the rows of the child's own sockets, which cannot change.
            again = [r for r in cw.parse_table(held.read("tcp"), "tcp") if r.inode in inodes]
            self.assertEqual(again, rows)
            counters = cw.parse_counters(held.read("snmp"), held.read("snmp6"))
            self.assertGreaterEqual(counters["tcp_active_opens"], 1)
        finally:
            held.close()
        with self.assertRaises(FileNotFoundError):
            proc.netns(2**22 + 7)
        with self.assertRaises(FileNotFoundError):
            proc.children(2**22 + 7)


def load_in_run_folder(case: unittest.TestCase, summary: dict) -> dict:
    """The watch's record as the run-record reader loads it from a copy of the hand-made run."""
    sys.path.insert(0, str(ROOT / "lab" / "run_record"))
    import run_record
    run_id = "4bf92f3577b34da6a3ce929d0e0e4736"
    tmp = tempfile.TemporaryDirectory()
    case.addCleanup(tmp.cleanup)
    folder = Path(tmp.name) / run_id
    shutil.copytree(ROOT / "lab" / "run_record" / "example" / run_id, folder)
    cw.write_record(folder, run_id, summary)
    return run_record.load(folder).connections


# ------------------------------------------------------------------------ in WSL, with srt


CLIENT = r"""
import os, socket, sys, time, urllib.request
port, how = int(sys.argv[1]), sys.argv[2]
if how == "proxy":
    opener = urllib.request.build_opener(urllib.request.ProxyHandler(
        {"http": os.environ["HTTP_PROXY"]}))
else:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
print(how, opener.open(f"http://127.0.0.1:{port}/{how}", timeout=10).read().decode(), flush=True)
"""


@unittest.skipUnless(sys.platform.startswith("linux") and Path("/proc/self/ns/net").exists(),
                     "the watch reads Linux's /proc")
class RealSandbox(unittest.TestCase):
    """srt in WSL, watched from outside. Named after the stand-in tests, so a mutation run
    reaches the cheap tests first."""
    integration = True

    @classmethod
    def setUpClass(cls) -> None:
        if shutil.which("rg") is None:
            raise unittest.SkipTest("rg must be on the PATH (a login shell)")
        here = ROOT / "lab" / "srt"
        shared = os.environ.get("PURNELL_SRT_DIR")
        if shared and not (here / ".nvmrc").exists():
            shutil.copyfile(Path(shared) / ".nvmrc", here / ".nvmrc")
        if shared and not (here / "node_modules").exists():
            (here / "node_modules").symlink_to(Path(shared) / "node_modules", target_is_directory=True)
        sys.path.insert(0, str(here))
        import check_srt
        try:
            cls.node, cls.cli, _ = check_srt.pinned_tools()
        except SystemExit as err:
            raise unittest.SkipTest(f"the pinned srt is missing: {err}")

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="pm115-")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        (self.tmp / "client.py").write_text(CLIENT, encoding="utf-8")
        self.hits: list[str] = []
        hits = self.hits

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                hits.append(self.path)
                time.sleep(0.2)
                body = b"ok"
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_: object) -> None:
                pass

        # Any free port, so runs in parallel never share one; srt's settings allow only it.
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.settings = self.tmp / "srt-settings.json"
        settings = json.loads((ROOT / "lab" / "srt" / "srt-settings.json").read_text(encoding="utf-8"))
        settings["network"]["allowedDomains"] = [f"127.0.0.1:{self.port}"]
        self.settings.write_text(json.dumps(settings), encoding="utf-8")
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def srt_line(self, inner: str) -> list[str]:
        return [str(self.node), str(self.cli), "--settings", str(self.settings), "-c", inner]

    def client(self, how: str) -> str:
        return shlex.join(["env", "-u", "NO_PROXY", "-u", "no_proxy", "python3", "-I",
                           str(self.tmp / "client.py"), str(self.port), how])

    def watched(self, argv: list[str], proxy_file: Path | None = None) -> tuple[dict, str]:
        proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                start_new_session=True, text=True)
        proxy = None
        if proxy_file is not None:
            def proxy() -> int | None:
                try:
                    return int(proxy_file.read_text())
                except (OSError, ValueError):
                    return None
        w = cw.Watch(lambda: proc.pid, proxy=proxy)
        w.start()
        try:
            out, _ = proc.communicate(timeout=60)
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid, 9)
                proc.wait()
        return w.stop(), out

    def test_a_run_with_only_proxied_calls_flags_nothing(self) -> None:
        summary, out = self.watched(self.srt_line(f"sleep 0.3; {self.client('proxy')}; sleep 0.3"))
        self.assertIn("proxy ok", out)
        self.assertEqual(self.hits, ["/proxy"])
        self.assertTrue(summary["watch"]["complete"], summary)
        self.assertFalse(summary["flagged"], json.dumps(summary, indent=1))
        inside = [c for c in summary["connections"] if c["sandbox"] and c["route"] == "proxy"]
        self.assertTrue(inside, summary)
        self.assertIs(load_in_run_folder(self, summary)["flagged"], False)
        box = [n for n in summary["namespaces"] if n["sandbox"]]
        self.assertEqual(len(box), 1, summary)
        self.assertGreaterEqual(box[0]["tcp_active_opens"], 1)

    def test_a_direct_attempt_inside_the_sandbox_is_flagged_by_its_namespace(self) -> None:
        inner = (f"sleep 0.3; {self.client('proxy')}; "
                 f"python3 -I -c \"import socket; s=socket.socket(); s.connect_ex(('127.0.0.1', {self.port}))\"")
        summary, out = self.watched(self.srt_line(inner))
        self.assertIn("proxy ok", out)
        self.assertTrue(summary["flagged"], json.dumps(summary, indent=1))
        box = [n for n in summary["namespaces"] if n["sandbox"]][0]
        self.assertEqual(box["unrouted_opens"], 1, summary)
        self.assertEqual(self.hits, ["/proxy"])

    def test_a_deliberately_open_run_flags_only_the_direct_call(self) -> None:
        """The open setup: beside srt, the run's tree holds a client that srt never wrapped.
        It calls lab-a once through srt's proxy, from inside, and once directly, from outside.
        lab-a takes 0.2 seconds to answer, as an API might, so each call outlasts a poll. A call
        outside the sandbox that ends between two polls can be missed: see the README's limits."""
        pid_file = self.tmp / "srt.pid"
        wrapper = self.tmp / "open.py"
        wrapper.write_text(
            "import subprocess, sys\n"
            f"srt = subprocess.Popen({self.srt_line('sleep 0.3; ' + self.client('proxy') + '; sleep 0.3')!r})\n"
            f"open({str(pid_file)!r}, 'w').write(str(srt.pid))\n"
            "srt.wait()\n"
            f"subprocess.run([sys.executable, '-I', {str(self.tmp / 'client.py')!r}, '{self.port}', 'direct'])\n"
            , encoding="utf-8")
        summary, out = self.watched([sys.executable, "-I", str(wrapper)], proxy_file=pid_file)
        self.assertIn("proxy ok", out)
        self.assertIn("direct ok", out)
        self.assertEqual(self.hits, ["/proxy", "/direct"])
        flagged = [c for c in summary["connections"] if c["flagged"]]
        self.assertTrue(summary["watch"]["complete"], summary)
        self.assertTrue(summary["flagged"], json.dumps(summary, indent=1))
        self.assertEqual({(c["remote"], c["sandbox"], c["process"]) for c in flagged},
                         {(f"127.0.0.1:{self.port}", False, Path(sys.executable).name[:15])}, flagged)
        routed = [c for c in summary["connections"] if not c["flagged"]]
        self.assertTrue(any(c["sandbox"] and c["remote"].endswith(":3128") for c in routed), routed)
        self.assertFalse(any(n["flagged"] for n in summary["namespaces"]), summary["namespaces"])
        # Written into a run folder, the reader keeps both calls and the one flag.
        self.assertEqual(load_in_run_folder(self, summary)["connections"], summary["connections"])


if __name__ == "__main__":
    unittest.main()
