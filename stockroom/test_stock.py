import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from server import initialize, transact, Problem


class StockTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "test.db"
        initialize(self.path)

    def hold(self, key="x", qty=3):
        return transact(self.path, "hold", dict(id=key, sku="A-01", qty=qty))

    def available(self):
        return transact(self.path, "stock", {})[0]["available"]

    def test_retry(self):
        self.assertEqual(self.hold(), self.hold())
        with self.assertRaises(Problem):
            self.hold(qty=2)
        self.assertEqual(self.available(), 7)

    def test_release(self):
        self.hold()
        for _ in range(2):
            transact(self.path, "release", dict(id="x"))
        self.assertEqual(self.available(), 10)

    def test_sale_survives_restart(self):
        self.hold()
        transact(self.path, "sell", dict(id="x"))
        initialize(self.path)
        with self.assertRaises(Problem):
            transact(self.path, "release", dict(id="x"))
        self.assertEqual(self.available(), 7)

    def test_invalid(self):
        for qty in (0, -2, True, 1.5, "1"):
            with self.assertRaises(Problem):
                self.hold(qty=qty)
        self.assertEqual(self.available(), 10)

    def test_competing_buyers(self):
        def buy(i):
            try:
                self.hold(str(i), 6)
                return 200
            except Problem as exc:
                return exc.status
        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(pool.map(buy, range(2)), [200, 409])
        self.assertEqual(self.available(), 4)
