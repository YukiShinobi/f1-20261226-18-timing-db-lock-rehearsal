import json
from pathlib import Path
import random
import subprocess
import sys
import unittest

from rehearse import Lock, Write, replay, report

FIXTURE = Path(__file__).with_name("synthetic.json")


def stepwise(writes, locks):
    finish = 0
    spans = []
    for write in writes:
        start = max(finish, write.arrival)
        while any(lock.start < start + write.duration and lock.end > start for lock in locks):
            start += 1
        finish = start + write.duration
        spans.append((start, finish))
    return spans


class MigrationTests(unittest.TestCase):
    def test_lock_causes_backlog_after_release(self):
        result = report(json.loads(FIXTURE.read_text()), "lap-time-index", [70, 10, 45])
        observed = result["observed"]
        self.assertEqual(observed["new_misses"], 2)
        self.assertEqual(observed["max_added_latency_ms"], 22)
        final = observed["writes"][-1]
        self.assertEqual(final["added_latency_ms"], 9)
        self.assertEqual(final["direct_locks"], [])
        self.assertEqual(observed["writes"][1]["direct_locks"], ["lap-time-index"])
        self.assertEqual(result["best_candidate_start_ms"], 70)
        self.assertEqual(result["candidates"][1], {"start_ms": 45, "status": "overlap"})

    def test_exact_endpoint_and_deadline_are_inclusive(self):
        rows = replay([Write("A", 0, 5, 5), Write("B", 10, 1, 1)], [Lock("index", 5, 10)])
        self.assertEqual([row["start_ms"] for row in rows], [0, 10])
        self.assertTrue(all(not row["missed"] for row in rows))

    def test_baseline_overload_is_distinguished_from_lock_delay(self):
        model = {"locks": [{"id": "index", "start_ms": 10, "end_ms": 20}], "writes": [
            {"id": "A", "arrival_ms": 0, "service_ms": 10, "budget_ms": 9},
            {"id": "B", "arrival_ms": 0, "service_ms": 5, "budget_ms": 15},
        ]}
        observed = report(model)["observed"]
        self.assertEqual(observed["total_misses"], 2)
        self.assertEqual(observed["new_misses"], 1)
        self.assertEqual(observed["writes"][0]["id"], "A")

    def test_randomized_replay_agrees_with_stepwise_reference(self):
        rng = random.Random(961)
        for _ in range(250):
            locks = [Lock(str(i), i * 12 + rng.randrange(6), i * 12 + rng.randrange(6, 12))
                     for i in range(rng.randrange(8))]
            writes = sorted([Write(str(i), rng.randrange(100), rng.randrange(1, 12), 10)
                             for i in range(16)], key=lambda write: write.arrival)
            actual = [(row["start_ms"], row["finish_ms"]) for row in replay(writes, locks)]
            self.assertEqual(actual, stepwise(writes, locks))

    def test_invalid_lock_and_overlapping_trace_fail(self):
        model = json.loads(FIXTURE.read_text())
        model["locks"][1]["start_ms"] = 31
        with self.assertRaisesRegex(ValueError, "overlap"):
            report(model)
        model["locks"][1]["start_ms"] = 55
        with self.assertRaisesRegex(ValueError, "positive duration"):
            report(model)

    def test_cli_uses_baseline_status_even_if_candidate_passes(self):
        proc = subprocess.run([sys.executable, "rehearse.py", str(FIXTURE), "--move", "lap-time-index",
                               "--to-ms", "70"], capture_output=True, text=True, timeout=5)
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["candidates"][0]["total_misses"], 0)
