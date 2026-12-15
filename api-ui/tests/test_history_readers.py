from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event, Lock
from unittest import TestCase
from urllib.error import HTTPError

from copy_pressure import LocalBackoff, Pressure
from history_snapshot import read_versions


class HistoryReaders(TestCase):
    def setUp(self):
        self.rows = [{"id": i} for i in range(17)]
        self.pressure = Pressure()
        self.pool = ThreadPoolExecutor(max_workers=4)
        self.addCleanup(self.pool.shutdown)

    def test_idle_readers_advance_within_eight_of_the_oldest_unfinished_read(self):
        first = Barrier(4, timeout=5)
        release = Event()
        lock = Lock()
        started = set()
        busy = 0
        peak = 0

        def read(row):
            nonlocal busy, peak
            i = row["id"]
            with lock:
                self.assertNotIn(i, started)
                started.add(i)
                busy += 1
                peak = max(peak, busy)
            if i < 4:
                first.wait()
            if i == 0:
                self.assertTrue(release.wait(5))
            elif i == 7:
                release.set()
            with lock:
                if i >= 8:
                    self.assertIn("versions", self.rows[0])
                busy -= 1
            return [i, i + 1]

        read_versions(self.pool, self.rows, read, self.pressure, refill=True)
        self.assertEqual(peak, 4)
        self.assertEqual(started, set(range(17)))
        self.assertEqual([r["versions"] for r in self.rows], [[i, i + 1] for i in range(17)])

    def test_lookahead_moves_with_a_delayed_document_in_the_middle(self):
        release = Event()

        def read(row):
            i = row["id"]
            if i == 5:
                self.assertTrue(release.wait(5))
            if i == 12:
                release.set()
            if i >= 13:
                self.assertIn("versions", self.rows[5])
            return [i]

        read_versions(self.pool, self.rows, read, self.pressure, refill=True)
        self.assertEqual([r["versions"] for r in self.rows], [[i] for i in range(17)])

    def test_low_quota_and_ordinary_delta_keep_four_at_a_time(self):
        for refill in (True, False):
            with self.subTest(refill=refill):
                rows = [{"id": i} for i in range(10)]
                barrier = Barrier(4, timeout=5)
                pressure = Pressure()

                def read(row):
                    i = row["id"]
                    if refill and i == 0:
                        pressure.observe(200, {"RateLimit-Limit": "100", "RateLimit-Remaining": "15"},
                                         "source-info")
                    if i < 4:
                        barrier.wait()
                    self.assertTrue(all("versions" in earlier for earlier in rows[:i // 4 * 4]))
                    return [i]

                read_versions(self.pool, rows, read, pressure, refill=refill)
                self.assertEqual([r["versions"] for r in rows], [[i] for i in range(10)])

    def test_hard_backoff_stops_before_a_new_read(self):
        self.pressure.observe(429, {"Retry-After": "45"})
        with self.assertRaises(LocalBackoff) as exc:
            read_versions(self.pool, self.rows, self.fail, self.pressure, refill=True)
        self.assertEqual(exc.exception.headers["Retry-After"], "45")

    def test_refusal_prevents_replenishment(self):
        barrier = Barrier(4, timeout=5)
        started = set()

        def read(row):
            i = row["id"]
            started.add(i)
            if i == 1:
                self.pressure.observe(429, {"Retry-After": "60"})
            barrier.wait()
            if i == 1:
                raise HTTPError("https://graph.microsoft.com", 429, "wait", {"Retry-After": "60"}, None)
            return [i]

        with self.assertRaises(HTTPError) as exc:
            read_versions(self.pool, self.rows, read, self.pressure, refill=True)
        self.assertEqual(exc.exception.code, 429)
        self.assertEqual(started, set(range(4)))
