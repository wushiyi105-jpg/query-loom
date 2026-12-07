import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import domain


class QueryLoomDomainTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.env = patch.dict(os.environ, {"QUERY_ROOT": str(self.root)})
        self.env.start()
        domain.make_demo_database(self.root / "demo.db")

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_create_task_is_draft_and_does_not_execute(self):
        task = domain.create_task({"database": "demo.db", "question": "按状态统计订单", "max_rows": 20})
        self.assertEqual(task["status"], "draft")
        self.assertFalse(task["model_generated"])
        self.assertEqual(task["sql"], "")
        self.assertEqual(task["rows"], [])

    def test_generated_sql_executes_and_saves_rows(self):
        task = domain.create_task({"database": "demo.db", "question": "按状态统计订单", "max_rows": 20})
        output = {
            "title": "状态汇总",
            "sql": "SELECT status, COUNT(*) AS n FROM orders GROUP BY status ORDER BY status",
            "rationale": "按订单状态分组统计。",
            "assumptions": ["status 表示状态"],
        }
        result = domain.apply_generated(task, output, generated_by_model="synthetic")
        self.assertEqual(result["status"], "generated")
        self.assertTrue(result["model_generated"])
        self.assertEqual(result["columns"], ["status", "n"])
        self.assertEqual(len(result["rows"]), 2)

    def test_write_sql_is_rejected(self):
        task = domain.create_task({"database": "demo.db", "question": "删除退款订单", "max_rows": 20})
        with self.assertRaises(ValueError):
            domain.apply_generated(task, {"sql": "DELETE FROM orders", "rationale": "x"}, generated_by_model="synthetic")

    def test_scope_and_suffix_are_enforced(self):
        with self.assertRaises(ValueError):
            domain.create_task({"database": "../escape.db", "question": "读取外部数据库", "max_rows": 20})
        with self.assertRaises(ValueError):
            domain.create_task({"database": "demo.txt", "question": "读取文本文件", "max_rows": 20})

    def test_judge_changes_status_only_for_usable(self):
        task = domain.create_task({"database": "demo.db", "question": "按状态统计订单", "max_rows": 20})
        generated = domain.apply_generated(
            task,
            {"sql": "SELECT status, COUNT(*) AS n FROM orders GROUP BY status", "rationale": "统计"},
            generated_by_model="synthetic",
        )
        reviewed = domain.apply_judge(
            generated,
            {"verdict": "usable", "risk": "low", "findings": [{"finding": "结果回答了问题"}], "missing": []},
            judged_by_model="synthetic",
        )
        self.assertEqual(reviewed["status"], "reviewed")
        self.assertEqual(reviewed["review"]["verdict"], "usable")

    def test_manual_query_is_marked_and_not_model_generated(self):
        manual = domain.create_manual({"database": "demo.db", "sql": "SELECT * FROM orders", "max_rows": 4})
        self.assertEqual(manual["status"], "manual")
        self.assertFalse(manual["model_generated"])
        self.assertEqual(manual["row_count"], 4)
        self.assertTrue(manual["truncated"])

    def test_observe_tools_return_real_database_facts(self):
        task = domain.create_task({"database": "demo.db", "question": "查看订单表", "max_rows": 20})
        generated = domain.apply_generated(
            task,
            {"sql": "SELECT * FROM orders", "rationale": "查看明细"},
            generated_by_model="synthetic",
        )
        tables = domain.run_tool(generated, "list_tables", {})
        self.assertIn("orders", tables["tables"])
        described = domain.run_tool(generated, "describe_table", {"table": "orders"})
        self.assertIn("amount", [column["name"] for column in described["columns"]])
        invalid = domain.run_tool(generated, "check_sql", {"sql": "DELETE FROM orders"})
        self.assertFalse(invalid["valid"])
        sample = domain.run_tool(generated, "sample_column", {"table": "orders", "column": "status"})
        self.assertTrue(sample["valid"])
        self.assertIn("paid", sample["values"])

    def test_comments_and_multiple_statements_are_rejected(self):
        with self.assertRaises(ValueError):
            domain.validate_sql("SELECT * FROM orders; SELECT 1")
        with self.assertRaises(ValueError):
            domain.validate_sql("SELECT * FROM orders -- comment")

    def test_demo_is_end_to_end(self):
        result = domain.demo()
        self.assertEqual(result["generated"]["status"], "generated")
        self.assertGreater(result["generated"]["row_count"], 0)


if __name__ == "__main__":
    unittest.main()
