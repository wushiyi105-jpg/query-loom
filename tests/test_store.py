import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import domain
from app.store import ConflictError, Store


class QueryLoomStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db = self.root / "app.db"
        self.env = patch.dict(os.environ, {"QUERY_ROOT": str(self.root)})
        self.env.start()
        domain.make_demo_database(self.root / "demo.db")

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_legacy_records_table_is_migrated(self):
        with sqlite3.connect(self.db) as conn:
            conn.execute(
                "CREATE TABLE records (id TEXT PRIMARY KEY, kind TEXT, payload TEXT, result TEXT, created_at TEXT)"
            )
            conn.execute(
                "INSERT INTO records VALUES ('old1', 'query_session', '{}', '{\"status\":\"manual\"}', '2026-01-01')"
            )
            conn.commit()
        store = Store(self.db)
        record = store.get("old1")
        self.assertEqual(record["version"], 1)
        self.assertEqual(record["result"]["status"], "manual")

    def test_settings_are_encrypted_and_digest_changes(self):
        store = Store(self.db)
        before = store.config_digest()
        store.save_settings({"base_url": "http://127.0.0.1:9999/v1", "model_name": "synthetic"}, api_key="sk-secret")
        settings = store.settings()
        self.assertTrue(settings["has_key"])
        self.assertEqual(settings["api_key"], "sk-secret")
        self.assertNotEqual(settings["key_fingerprint"], "")
        after = store.config_digest()
        self.assertNotEqual(before, after)
        raw = self.db.read_bytes()
        self.assertNotIn(b"sk-secret", raw)

    def test_clear_key_removes_access(self):
        store = Store(self.db)
        store.save_settings({}, api_key="sk-secret")
        self.assertTrue(store.settings()["has_key"])
        store.clear_api_key()
        self.assertFalse(store.settings()["has_key"])

    def test_update_result_enforces_version(self):
        store = Store(self.db)
        task = domain.create_task({"database": "demo.db", "question": "test question", "max_rows": 5})
        record = store.save(domain.KIND, {}, task)
        updated = store.update_result(record["id"], {**task, "status": "draft"}, expected_version=1)
        self.assertEqual(updated["version"], 2)
        with self.assertRaises(ConflictError):
            store.update_result(record["id"], task, expected_version=1)

    def test_pending_can_only_be_claimed_once(self):
        store = Store(self.db)
        task = domain.create_task({"database": "demo.db", "question": "test question", "max_rows": 5})
        record = store.save(domain.KIND, {}, task)
        pending = store.create_pending(
            record, "generate", {"messages": [], "model": "synthetic"}, {"step": 0}, "digest", store.config_digest(), 0, []
        )
        claimed = store.claim_pending(pending["id"], 10)
        self.assertEqual(claimed["status"], "running")
        with self.assertRaises(ConflictError):
            store.claim_pending(pending["id"], 10)


if __name__ == "__main__":
    unittest.main()
