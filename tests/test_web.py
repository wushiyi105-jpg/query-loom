import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from unittest.mock import patch

from app import domain, server
from app.store import Store


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class QueryLoomWebTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.env = patch.dict(os.environ, {"QUERY_ROOT": str(self.root)})
        self.env.start()
        domain.make_demo_database(self.root / "demo.db")
        self.httpd = server.make_server(port=0, db=str(self.root / "app.db"))
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.opener = urllib.request.build_opener(NoRedirect)

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.env.stop()
        self.tmp.cleanup()

    def request(self, path, data=None):
        body = urllib.parse.urlencode(data).encode() if data is not None else None
        req = urllib.request.Request(self.base + path, data=body)
        try:
            with self.opener.open(req, timeout=10) as response:
                return response.status, response.headers, response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            return exc.code, exc.headers, exc.read().decode("utf-8", "replace")

    def create_task(self, question="按状态统计订单数量和金额"):
        status, headers, _ = self.request(
            "/app/tasks/create",
            {"database": "demo.db", "question": question, "max_rows": "20"},
        )
        self.assertEqual(status, 303)
        return headers["Location"].split("/")[-1]

    def test_health_and_landing(self):
        status, _, body = self.request("/api/health")
        payload = json.loads(body)
        self.assertEqual(status, 200)
        self.assertEqual(payload["version"], "0.2.0")
        self.assertEqual(payload["model_mode"], "byok")
        status, _, body = self.request("/")
        self.assertIn("Query Loom", body)

    def test_create_task_and_view_detail(self):
        rid = self.create_task()
        status, _, body = self.request(f"/app/tasks/{rid}")
        self.assertEqual(status, 200)
        self.assertIn("按状态统计订单数量和金额", body)
        self.assertIn("生成查询", body)

    def test_scope_rejection_returns_400(self):
        status, _, body = self.request(
            "/app/tasks/create", {"database": "../escape.db", "question": "读取外部库", "max_rows": "20"}
        )
        self.assertEqual(status, 400)
        self.assertIn("越界", body)

    def test_manual_query_is_marked(self):
        status, headers, _ = self.request(
            "/app/tasks/manual", {"database": "demo.db", "sql": "SELECT * FROM orders", "max_rows": "5"}
        )
        self.assertEqual(status, 303)
        rid = headers["Location"].split("/")[-1]
        status, _, body = self.request(f"/app/tasks/{rid}")
        self.assertEqual(status, 200)
        self.assertIn("手工查询", body)
        self.assertIn("不进入 AI 交付", body)

    def test_settings_save_and_clear(self):
        status, headers, _ = self.request(
            "/app/settings/ai",
            {"base_url": "http://127.0.0.1:9999/v1", "model_name": "synthetic", "api_key": "sk-test", "daily_limit": "20"},
        )
        self.assertEqual(status, 303)
        self.assertIn("saved=1", headers["Location"])
        status, _, body = self.request("/app/settings/ai")
        self.assertIn("已配置 Key", body)
        status, _, _ = self.request("/app/settings/ai/clear", {})
        self.assertEqual(status, 303)
        self.assertFalse(server.STORE.settings()["has_key"])

    def test_export_requires_reviewed_model_record(self):
        rid = self.create_task()
        status, _, _ = self.request(f"/app/tasks/{rid}/export")
        self.assertEqual(status, 409)
        record = server.STORE.get(rid)
        result = dict(record["result"])
        result.update({"status": "reviewed", "model_generated": True, "columns": ["a"], "rows": [[1]], "row_count": 1})
        server.STORE.update_result(rid, result)
        status, headers, body = self.request(f"/app/tasks/{rid}/export")
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertTrue(payload["boundary"]["model_gate_required"])
        self.assertFalse(payload["boundary"]["key_material_included"])

    def test_unknown_page_returns_404(self):
        status, _, _ = self.request("/nope")
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()
