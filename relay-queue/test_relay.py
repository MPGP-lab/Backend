import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from queue_db import Conflict, Queue
from relay import process


class QueueTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.now = 100
        self.path = Path(folder.name) / "test.db"
        self.q = Queue(self.path, lambda: self.now)

    def test_submit_idempotency(self):
        self.assertTrue(self.q.submit("a", {"x": 1, "y": 2}))
        self.assertFalse(self.q.submit("a", {"y": 2, "x": 1}))
        with self.assertRaises(Conflict):
            self.q.submit("a", {})
        self.assertEqual(len(self.q.inspect("a")["events"]), 1)

    def test_order(self):
        for key in "abc":
            self.q.submit(key, {}, priority=int(key == "c"))
        self.assertEqual([self.q.claim()[0] for _ in range(3)], list("cab"))

    def test_race(self):
        for i in range(20):
            self.q.submit(str(i), {})
        with ThreadPoolExecutor(8) as pool:
            jobs = list(pool.map(lambda _: self.q.claim(), range(32)))
        self.assertCountEqual([j[0] for j in jobs if j], map(str, range(20)))

    def test_recover_after_crash(self):
        self.q.submit("a", {})
        _, old, _ = self.q.claim(5)
        self.now += 5
        with self.assertRaises(Conflict):
            self.q.finish("a", old)
        self.assertIsNone(self.q.claim())
        self.now += 1
        _, fresh, _ = self.q.claim()
        with self.assertRaises(Conflict):
            self.q.finish("a", old)
        self.q.finish("a", fresh, 42)
        saved = Queue(self.path).inspect("a")
        self.assertEqual(saved["result"], 42)
        self.assertEqual([e["state"] for e in saved["events"]],
                         ["queued", "running", "queued", "running", "done"])

    def test_backoff_and_dead_letter(self):
        self.q.submit("a", {"task": "bad", "text": ""})
        for delay in (1, 2):
            self.assertTrue(process(self.q))
            self.assertFalse(process(self.q))
            self.now += delay
        process(self.q)
        self.now += 500
        self.assertFalse(process(self.q))
        self.assertEqual(self.q.inspect("a")["state"], "dead")

    def test_rollback_bad_result(self):
        self.q.submit("x", {})
        key, token, _ = self.q.claim()
        with self.assertRaises(ValueError):
            self.q.finish(key, token, float("nan"))
        self.q.finish(key, token, 1)
        self.assertNotIn("token", self.q.inspect(key))

    def test_real_worker(self):
        self.q.submit("x", {"task": "words", "text": "Tea tea milk"})
        process(self.q)
        self.assertEqual(self.q.inspect("x")["result"], [["tea", 2], ["milk", 1]])
