"""Saved state tests: all-or-nothing, fast-forward only (spec B9)."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tr.state import StaleState, StateStore


class State(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.s = StateStore(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_empty_store(self):
        self.assertEqual(self.s.version(), 0)
        self.assertEqual(self.s.read("roster.json", default={}), {})
        self.assertEqual(self.s.read_lines("runs.jsonl"), [])

    def test_commit_and_read(self):
        v = self.s.commit(0, writes={"roster.json": {"a": 1}, "ledgers/S1.json": {"cash": 5}},
                          appends={"runs.jsonl": [{"n": 1}]})
        self.assertEqual(v, 1)
        self.assertEqual(self.s.read("roster.json"), {"a": 1})
        self.assertEqual(self.s.read("ledgers/S1.json"), {"cash": 5})
        self.s.commit(1, writes={"roster.json": {"a": 2}}, appends={"runs.jsonl": [{"n": 2}]})
        self.assertEqual(self.s.read("roster.json"), {"a": 2})
        self.assertEqual(self.s.read("ledgers/S1.json"), {"cash": 5})  # untouched files carry over
        self.assertEqual(self.s.read_lines("runs.jsonl"), [{"n": 1}, {"n": 2}])

    def test_overlapping_runs_cannot_both_commit(self):
        other = StateStore(self.root)
        start_a, start_b = self.s.version(), other.version()
        other.commit(start_b, writes={"x": 1})
        with self.assertRaises(StaleState):
            self.s.commit(start_a, writes={"x": 2})
        self.assertEqual(self.s.read("x"), 1)  # the first committer's state is untouched

    def test_crash_before_the_switch_keeps_old_state(self):
        self.s.commit(0, writes={"x": 1})
        with mock.patch("os.replace", side_effect=RuntimeError("crash")):
            with self.assertRaises(RuntimeError):
                self.s.commit(1, writes={"x": 2})
        fresh = StateStore(self.root)
        self.assertEqual(fresh.version(), 1)
        self.assertEqual(fresh.read("x"), 1)
        fresh.commit(1, writes={"x": 3})  # and the store keeps working afterwards
        self.assertEqual(fresh.read("x"), 3)

    def test_a_held_lock_blocks_a_second_commit(self):
        (self.root / "LOCK").write_text("")
        with self.assertRaises(StaleState):
            self.s.commit(0, writes={"x": 1})

    def test_a_stale_lock_from_a_crashed_run_is_broken(self):
        lock = self.root / "LOCK"
        lock.write_text("")
        os.utime(lock, (0, 0))  # the lock is decades old
        self.assertEqual(self.s.commit(0, writes={"x": 1}), 1)
        self.assertFalse(lock.exists())

    def test_old_versions_are_pruned(self):
        for i in range(6):
            self.s.commit(i, writes={"x": i})
        versions = sorted(p.name for p in self.root.glob("v*"))
        self.assertEqual(len(versions), 3)
        self.assertEqual(self.s.read("x"), 5)

    def test_leftover_temp_dirs_are_cleaned(self):
        (self.root / ".tmp-000009-1").mkdir()
        self.s.commit(0, writes={"x": 1})
        self.assertEqual(list(self.root.glob(".tmp-*")), [])
