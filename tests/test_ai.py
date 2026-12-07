import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from app import ai, domain
from app.store import ConflictError, Store

SECRET = "sk-query-loom-test"


class FakeModel:
    def __init__(self):
        self.calls = 0
        self.hosts = []
        self.targets = []
        self.key_seen = False
        self.observe_steps = 0

    def response(self, messages):
        system = messages[0]["content"]
        user = json.loads(messages[1]["content"])
        if "查询起草模型" in system:
            question = str((user.get("context") or {}).get("question", ""))
            if "退款" in question:
                return {
                    "title": "退款订单明细",
                    "sql": "SELECT customer, amount, created_at FROM orders WHERE status = 'refunded' ORDER BY amount DESC",
                    "rationale": "筛选退款订单并展示金额和日期。",
                    "assumptions": ["status=refunded 表示退款"],
                    "confidence": 0.91,
                }
            return {
                "title": "订单状态汇总",
                "sql": "SELECT status, COUNT(*) AS n, SUM(amount) AS total FROM orders GROUP BY status ORDER BY status",
                "rationale": "按状态分组，统计订单数和金额合计。",
                "assumptions": ["amount 为订单金额"],
                "confidence": 0.93,
            }
        if "查询结果判断模型" in system:
            return {
                "verdict": "usable",
                "risk": "low",
                "confidence": 0.94,
                "findings": [{"finding": "SQL 回答了问题，结果为只读聚合。"}],
                "missing": [],
                "next_action": "可以解释并导出分析包。",
            }
        if "结果解释模型" in system:
            return {
                "title": "订单状态与金额",
                "body": "查询按状态分组，paid 与 refunded 的订单数和金额可以直接比较。",
                "citations": ["列 status", "列 n", "列 total"],
                "uncertainties": ["样例数据只有两天，不能代表长期趋势。"],
            }
        if "数据库观察模型" in system:
            history = user.get("history") or []
            self.observe_steps = len(history)
            if not history:
                return {"action": "list_tables", "args": {}, "reason": "先列出业务表"}
            if len(history) == 1:
                return {"action": "describe_table", "args": {"table": "orders"}, "reason": "查看订单表字段"}
            if len(history) == 2:
                return {"action": "check_sql", "args": {"sql": "DELETE FROM orders"}, "reason": "验证写操作被拒绝"}
            return {"action": "finish", "args": {"note": "表结构已核对，写操作被只读校验拒绝。"}, "reason": "结束观察"}
        return {"error": "unexpected"}


class Handler(BaseHTTPRequestHandler):
    fake: FakeModel

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length).decode("utf-8"))
        self.fake.calls += 1
        self.fake.hosts.append(self.headers.get("Host", ""))
        self.fake.targets.append(self.path)
        self.fake.key_seen = self.fake.key_seen or self.headers.get("Authorization") == f"Bearer {SECRET}"
        value = self.fake.response(payload["messages"])
        body = json.dumps(
            {
                "id": f"chatcmpl-{self.fake.calls}",
                "model": payload.get("model", ""),
                "choices": [{"index": 0, "message": {"role": "assistant", "content": json.dumps(value, ensure_ascii=False)}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 50},
            },
            ensure_ascii=False,
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        return


class QueryLoomAITest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.env = patch.dict(os.environ, {"QUERY_ROOT": str(self.root)})
        self.env.start()
        domain.make_demo_database(self.root / "demo.db")
        self.fake = FakeModel()
        handler = type("BoundHandler", (Handler,), {"fake": self.fake})
        self.model_server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.model_server.serve_forever, daemon=True).start()
        self.store = Store(self.root / "app.db")
        self.store.save_settings(
            {
                "base_url": f"http://127.0.0.1:{self.model_server.server_address[1]}/v1",
                "model_name": "synthetic-query",
                "timeout_seconds": "20",
                "max_output_tokens": "900",
                "daily_limit": "50",
            },
            api_key=SECRET,
        )

    def tearDown(self):
        self.model_server.shutdown()
        self.model_server.server_close()
        self.env.stop()
        self.tmp.cleanup()

    def _task(self, question="按状态统计订单数量和金额"):
        task = domain.create_task({"database": "demo.db", "question": question, "max_rows": 20})
        return self.store.save(domain.KIND, {}, task)

    def _run(self, record, capability):
        pending = ai.preview(self.store, record, capability)["pending"]
        outcome = ai.confirm(self.store, pending["id"], self.store.get(record["id"]))
        return outcome

    def test_preview_requires_byok(self):
        bare = Store(self.root / "bare.db")
        task = domain.create_task({"database": "demo.db", "question": "按状态统计订单", "max_rows": 20})
        record = bare.save(domain.KIND, {}, task)
        with self.assertRaises(ai.AIError):
            ai.preview(bare, record, "generate")

    def test_generate_executes_model_sql(self):
        record = self._task()
        outcome = self._run(record, "generate")
        self.assertEqual(outcome["kind"], "run")
        saved = self.store.get(record["id"])
        self.assertEqual(saved["result"]["status"], "generated")
        self.assertTrue(saved["result"]["model_generated"])
        self.assertEqual(saved["result"]["columns"], ["status", "n", "total"])
        self.assertEqual(self.fake.hosts, [f"127.0.0.1:{self.model_server.server_address[1]}"])
        self.assertTrue(self.fake.key_seen)

    def test_two_model_responses_produce_different_products(self):
        summary = self._run(self._task("按状态统计订单数量和金额"), "generate")
        refund = self._run(self._task("列出退款订单明细"), "generate")
        first = self.store.get(summary["run"]["record_id"])["result"]
        second = self.store.get(refund["run"]["record_id"])["result"]
        self.assertNotEqual(first["sql"], second["sql"])
        self.assertNotEqual(first["columns"], second["columns"])
        self.assertNotEqual(first["rows"], second["rows"])

    def test_judge_explain_and_observe_flow(self):
        record = self._task()
        self._run(record, "generate")
        judged = self._run(self.store.get(record["id"]), "judge")
        self.assertEqual(self.store.get(record["id"])["result"]["status"], "reviewed")
        explained = self._run(self.store.get(record["id"]), "explain")
        self.assertEqual(explained["kind"], "run")
        self.assertIn("订单", explained["run"]["output"]["body"])

        steps = 0
        pending = ai.preview(self.store, self.store.get(record["id"]), "observe")["pending"]
        while steps < 4:
            steps += 1
            outcome = ai.confirm(self.store, pending["id"], self.store.get(record["id"]))
            if outcome["kind"] == "run":
                break
            pending = outcome["pending"]
        self.assertEqual(steps, 4)
        observe_run = next(run for run in self.store.list_runs(record["id"]) if run["capability"] == "observe")
        tools = [step["tool"] for step in observe_run["output"]["steps"]]
        self.assertEqual(tools, ["list_tables", "describe_table", "check_sql", "finish"])
        self.assertFalse(observe_run["output"]["steps"][2]["result"]["valid"])

    def test_invalid_model_sql_is_rejected(self):
        with self.assertRaises(ai.AIError):
            ai.parse_output("generate", json.dumps({"sql": "DELETE FROM orders", "rationale": "x"}))
        with self.assertRaises(ai.AIError):
            ai.parse_output("judge", json.dumps({"verdict": "maybe", "risk": "low"}))

    def test_config_drift_cancels_pending_without_model_call(self):
        record = self._task()
        pending = ai.preview(self.store, record, "generate")["pending"]
        calls = self.fake.calls
        self.store.save_settings({"model_name": "synthetic-query-v2"})
        with self.assertRaises(ConflictError):
            ai.confirm(self.store, pending["id"], self.store.get(record["id"]))
        self.assertEqual(self.fake.calls, calls)
        self.assertEqual(self.store.get_pending(pending["id"])["status"], "cancelled")


if __name__ == "__main__":
    unittest.main()
