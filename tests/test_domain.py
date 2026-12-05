import tempfile
import unittest
from pathlib import Path
from app import domain


class QueryLoomTest(unittest.TestCase):
    def test_select_returns_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = domain.create({"database": str(Path(tmp) / "t.db"), "sql": "SELECT * FROM orders"})
            self.assertEqual(result["row_count"], 3)

    def test_write_rejected(self):
        with self.assertRaises(ValueError):
            domain.create({"database": "data/t.db", "sql": "DELETE FROM orders"})
