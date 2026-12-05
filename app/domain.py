import os
import re
import sqlite3
from pathlib import Path

TITLE = "Query Loom"
TAGLINE = "对 SQLite 做只读查询分析，保留 SQL、结果和可复核说明。"
KIND = "query_session"
FIELDS = [
    {"name": "database", "label": "数据库路径", "type": "text", "required": True, "placeholder": "data/query-loom.db"},
    {"name": "sql", "label": "只读 SQL", "type": "textarea", "required": True, "placeholder": "SELECT * FROM orders LIMIT 10"},
]
ACTIONS = [{"value": "explain", "label": "查看查询计划"}]

FORBIDDEN = re.compile(r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|ATTACH|DETACH|PRAGMA|VACUUM|REPLACE|CREATE)\b", re.I)


def _path(value):
    return Path(value or "data/query-loom.db")


def _prepare(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS orders (id INTEGER PRIMARY KEY, customer TEXT, amount REAL, status TEXT)")
        if conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0:
            conn.executemany("INSERT INTO orders (customer, amount, status) VALUES (?, ?, ?)", [("A", 120.0, "paid"), ("B", 80.0, "refunded"), ("C", 300.0, "paid")])


def _validate(sql):
    text = str(sql).strip()
    if not re.match(r"^(SELECT|WITH)\b", text, re.I):
        raise ValueError("只允许 SELECT/WITH 查询")
    if FORBIDDEN.search(text):
        raise ValueError("只读模式禁止写操作")
    return text


def create(p, existing=None):
    path = _path(p.get("database", ""))
    _prepare(path)
    sql = _validate(p.get("sql", ""))
    with sqlite3.connect(f"file:{path.resolve().as_posix()}?mode=ro", uri=True) as conn:
        cursor = conn.execute(sql)
        columns = [d[0] for d in cursor.description or []]
        rows = [list(row) for row in cursor.fetchmany(50)]
    return {"database": str(path), "sql": sql, "columns": columns, "rows": rows, "row_count": len(rows), "status": "executed", "summary": f"{path.name}: {len(rows)} 行"}


def act(record, action, form):
    if action != "explain":
        raise ValueError("未知操作")
    path = _path(record["result"]["database"])
    with sqlite3.connect(f"file:{path.resolve().as_posix()}?mode=ro", uri=True) as conn:
        plan = [list(row) for row in conn.execute("EXPLAIN QUERY PLAN " + record["result"]["sql"]).fetchall()]
    result = dict(record["result"])
    result["plan"] = plan
    result["status"] = "explained"
    result["summary"] = f"{Path(path).name}: 查询计划 {len(plan)} 行"
    return result


def demo():
    created = create({"database": "data/query-loom-demo.db", "sql": "SELECT status, COUNT(*) AS n FROM orders GROUP BY status"})
    return {"created": created, "action": act({"result": created}, "explain", {})}
