"""Query Loom domain: model-authored, read-only SQL analysis."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Any

VERSION = "0.2.0"
TITLE = "Query Loom"
TAGLINE = "把业务问题交给模型起草只读 SQL，执行、判断、解释并留下可复核证据。"
KIND = "query_session"

MIN_QUESTION_CHARS = 5
MAX_QUESTION_CHARS = 2000
MAX_SQL_CHARS = 4000
MAX_ROWS = 200
QUERY_TIMEOUT_SECONDS = 2.0
MAX_SCHEMA_TABLES = 20
MAX_SCHEMA_COLUMNS = 40

FORBIDDEN = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|ATTACH|DETACH|PRAGMA|VACUUM|CREATE|REINDEX|ANALYZE|TRIGGER)\b",
    re.IGNORECASE,
)
IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
TABLE_ALLOWED = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

TOOL_SPECS = [
    {"name": "list_tables", "description": "列出数据库中的业务表", "args": {}},
    {"name": "describe_table", "description": "查看一张表的列与类型", "args": {"table": "表名"}},
    {"name": "sample_column", "description": "查看一列的去重样例值", "args": {"table": "表名", "column": "列名"}},
    {"name": "check_sql", "description": "只读校验一段 SQL，不实际执行", "args": {"sql": "SQL"}},
    {"name": "finish", "description": "结束观察并给出结论", "args": {"note": "结论"}},
]


def digest(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _root() -> Path:
    return Path(os.environ.get("QUERY_ROOT", "data/query-root")).resolve()


def resolve_database(value: str | Path) -> Path:
    text = str(value or "").strip()
    if not text:
        raise ValueError("数据库路径不能为空")
    root = _root()
    raw = Path(text)
    candidate = (root / raw).resolve() if not raw.is_absolute() else raw.resolve()
    if candidate != root and root not in candidate.parents:
        raise ValueError("数据库路径越界：只能使用 QUERY_ROOT 内的文件")
    if candidate.suffix.lower() not in {".db", ".sqlite", ".sqlite3"}:
        raise ValueError("数据库文件必须是 .db/.sqlite/.sqlite3")
    if not candidate.is_file():
        raise ValueError("数据库文件不存在")
    return candidate


def relative_database(path: Path) -> str:
    try:
        return path.resolve().relative_to(_root()).as_posix()
    except ValueError:
        return path.name


def validate_sql(value: str, *, max_rows: int = MAX_ROWS) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError("SQL 不能为空")
    if len(text) > MAX_SQL_CHARS:
        raise ValueError(f"SQL 超过 {MAX_SQL_CHARS} 字符")
    if text.endswith(";"):
        text = text[:-1].rstrip()
    if ";" in text:
        raise ValueError("只允许单条 SQL，不能包含分号")
    if "--" in text or "/*" in text:
        raise ValueError("SQL 不能包含注释")
    if not re.match(r"^(SELECT|WITH)\b", text, re.IGNORECASE):
        raise ValueError("只允许 SELECT/WITH 只读查询")
    if FORBIDDEN.search(text):
        raise ValueError("只读模式禁止写操作或管理语句")
    if re.search(r"\bsqlite_[A-Za-z0-9_]*", text, re.IGNORECASE):
        raise ValueError("不允许访问 SQLite 系统表")
    if not (1 <= int(max_rows) <= MAX_ROWS):
        raise ValueError(f"返回行数必须在 1–{MAX_ROWS} 之间")
    return text


def _json_value(value: Any) -> Any:
    if isinstance(value, bytes):
        return value.hex()
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _connect_readonly(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{path.resolve().as_posix()}?mode=ro", uri=True, timeout=3)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    return conn


def execute_query(path: Path, sql: str, max_rows: int = MAX_ROWS) -> dict[str, Any]:
    text = validate_sql(sql, max_rows=max_rows)
    deadline = time.monotonic() + QUERY_TIMEOUT_SECONDS
    conn = _connect_readonly(path)
    try:
        def abort() -> int:
            return 1 if time.monotonic() > deadline else 0

        conn.set_progress_handler(abort, 10_000)
        wrapped = f"SELECT * FROM ({text}) AS query_loom_result LIMIT {int(max_rows) + 1}"
        started = time.monotonic()
        try:
            cursor = conn.execute(wrapped)
            columns = [str(item[0]) for item in (cursor.description or [])]
            raw_rows = cursor.fetchmany(int(max_rows) + 1)
        except sqlite3.OperationalError as exc:
            if "interrupted" in str(exc).lower():
                raise ValueError(f"查询超过 {QUERY_TIMEOUT_SECONDS:g} 秒，已中止") from exc
            raise ValueError(f"查询执行失败：{exc}") from exc
        elapsed_ms = int((time.monotonic() - started) * 1000)
    finally:
        conn.close()
    truncated = len(raw_rows) > int(max_rows)
    rows = [[_json_value(value) for value in row] for row in raw_rows[: int(max_rows)]]
    return {
        "columns": columns,
        "rows": rows,
        "row_count": len(rows),
        "truncated": truncated,
        "elapsed_ms": elapsed_ms,
        "executed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }


def schema_context(path: Path) -> dict[str, Any]:
    conn = _connect_readonly(path)
    try:
        tables = [
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
                "ORDER BY name LIMIT ?",
                (MAX_SCHEMA_TABLES,),
            ).fetchall()
        ]
        schema = []
        for table in tables:
            if not TABLE_ALLOWED.fullmatch(table):
                continue
            columns = [
                {"name": str(row[1]), "type": str(row[2] or ""), "notnull": bool(row[3]), "pk": bool(row[5])}
                for row in conn.execute(f'PRAGMA table_info("{table}")').fetchall()[:MAX_SCHEMA_COLUMNS]
            ]
            sample = [
                [_json_value(value) for value in row]
                for row in conn.execute(f'SELECT * FROM "{table}" LIMIT 3').fetchall()
            ]
            schema.append({"table": table, "columns": columns, "sample_rows": sample})
        return {"tables": schema, "table_count": len(schema)}
    finally:
        conn.close()


def create_task(form: dict[str, Any]) -> dict[str, Any]:
    database = resolve_database(form.get("database", ""))
    question = str(form.get("question", "")).strip()
    if len(question) < MIN_QUESTION_CHARS:
        raise ValueError(f"分析问题至少 {MIN_QUESTION_CHARS} 个字")
    if len(question) > MAX_QUESTION_CHARS:
        raise ValueError(f"分析问题不能超过 {MAX_QUESTION_CHARS} 字")
    try:
        max_rows = int(form.get("max_rows", 50))
    except (TypeError, ValueError) as exc:
        raise ValueError("返回行数必须是整数") from exc
    if not (1 <= max_rows <= MAX_ROWS):
        raise ValueError(f"返回行数必须在 1–{MAX_ROWS} 之间")
    return {
        "task": question[:60],
        "database": relative_database(database),
        "question": question,
        "max_rows": max_rows,
        "status": "draft",
        "model_generated": False,
        "sql": "",
        "title": "",
        "rationale": "",
        "assumptions": [],
        "columns": [],
        "rows": [],
        "row_count": 0,
        "truncated": False,
        "elapsed_ms": 0,
        "generated_by": "",
        "generated_at": "",
        "review": None,
        "explanation": None,
    }


def create_manual(form: dict[str, Any]) -> dict[str, Any]:
    database = resolve_database(form.get("database", ""))
    sql = validate_sql(form.get("sql", ""), max_rows=int(form.get("max_rows", 50) or 50))
    result = execute_query(database, sql, int(form.get("max_rows", 50) or 50))
    result.update(
        {
            "task": "手工 SQL 查询",
            "database": relative_database(database),
            "question": "",
            "max_rows": int(form.get("max_rows", 50) or 50),
            "status": "manual",
            "model_generated": False,
            "sql": sql,
            "title": "手工 SQL 查询",
            "rationale": "用户直接提交的 SQL，不经过模型，不计入 AI 分析。",
            "assumptions": [],
            "generated_by": "",
            "generated_at": "",
            "review": None,
            "explanation": None,
        }
    )
    return result


def apply_generated(result: dict[str, Any], output: dict[str, Any], *, generated_by_model: str) -> dict[str, Any]:
    database = resolve_database(result.get("database", ""))
    sql = validate_sql(output.get("sql", ""), max_rows=int(result.get("max_rows", 50)))
    executed = execute_query(database, sql, int(result.get("max_rows", 50)))
    updated = dict(result)
    updated.update(executed)
    updated.update(
        {
            "status": "generated",
            "model_generated": True,
            "sql": sql,
            "title": str(output.get("title", "")).strip() or "模型生成查询",
            "rationale": str(output.get("rationale", "")).strip(),
            "assumptions": [str(item)[:300] for item in (output.get("assumptions") or [])[:8]],
            "generated_by": generated_by_model,
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "review": None,
            "explanation": None,
        }
    )
    return updated


def apply_judge(result: dict[str, Any], output: dict[str, Any], *, judged_by_model: str) -> dict[str, Any]:
    verdict = output.get("verdict")
    if verdict not in {"usable", "needs_work", "blocked"}:
        raise ValueError("判断结论非法")
    updated = dict(result)
    updated["review"] = {
        "verdict": verdict,
        "risk": output.get("risk", "medium"),
        "confidence": output.get("confidence", 0.5),
        "findings": output.get("findings") or [],
        "missing": output.get("missing") or [],
        "next_action": output.get("next_action", ""),
        "judged_by": judged_by_model,
        "judged_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    updated["status"] = {"usable": "reviewed", "needs_work": "needs_work", "blocked": "blocked"}[verdict]
    return updated


def apply_explanation(result: dict[str, Any], output: dict[str, Any]) -> dict[str, Any]:
    updated = dict(result)
    updated["explanation"] = {
        "title": output.get("title", ""),
        "body": output.get("body", ""),
        "citations": output.get("citations") or [],
        "uncertainties": output.get("uncertainties") or [],
    }
    return updated


def _table_columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [str(row[1]) for row in conn.execute(f'PRAGMA table_info("{table}")').fetchall()]


def run_tool(item: dict[str, Any], tool: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    args = args or {}
    result = item.get("result", item)
    database = resolve_database(result.get("database", ""))
    conn = _connect_readonly(database)
    try:
        if tool == "list_tables":
            rows = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
                "ORDER BY name LIMIT 20"
            ).fetchall()
            tables = [str(row[0]) for row in rows]
            return {"summary": f"共 {len(tables)} 张业务表", "tables": tables}
        if tool == "describe_table":
            table = str(args.get("table", "")).strip()
            if not IDENTIFIER.fullmatch(table):
                return {"summary": "表名非法", "table": table, "columns": [], "valid": False}
            columns = [
                {"name": str(row[1]), "type": str(row[2] or ""), "pk": bool(row[5])}
                for row in conn.execute(f'PRAGMA table_info("{table}")').fetchall()
            ]
            return {
                "summary": f"{table} 有 {len(columns)} 列" if columns else f"表 {table} 不存在",
                "table": table,
                "columns": columns,
                "valid": bool(columns),
            }
        if tool == "sample_column":
            table = str(args.get("table", "")).strip()
            column = str(args.get("column", "")).strip()
            if not IDENTIFIER.fullmatch(table) or not IDENTIFIER.fullmatch(column):
                return {"summary": "表名或列名非法", "valid": False, "values": []}
            if column not in _table_columns(conn, table):
                return {"summary": "列不存在", "valid": False, "values": []}
            values = [
                _json_value(row[0])
                for row in conn.execute(
                    f'SELECT DISTINCT "{column}" FROM "{table}" WHERE "{column}" IS NOT NULL LIMIT 5'
                ).fetchall()
            ]
            return {"summary": f"{table}.{column} 有 {len(values)} 个样例值", "valid": True, "values": values}
        if tool == "check_sql":
            try:
                checked = validate_sql(args.get("sql", ""), max_rows=int(result.get("max_rows", 50)))
                return {
                    "summary": "只读校验通过",
                    "valid": True,
                    "sql": checked,
                    "read_only": True,
                }
            except ValueError as exc:
                return {"summary": str(exc), "valid": False, "sql": str(args.get("sql", ""))[:500], "read_only": False}
        if tool == "finish":
            return {"summary": str(args.get("note", "观察结束"))[:500], "status": "finished"}
    finally:
        conn.close()
    raise ValueError(f"未登记工具：{tool}")


def make_demo_database(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS orders ("
            "id INTEGER PRIMARY KEY, customer TEXT, amount REAL, status TEXT, created_at TEXT)"
        )
        if conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0:
            conn.executemany(
                "INSERT INTO orders (customer, amount, status, created_at) VALUES (?, ?, ?, ?)",
                [
                    ("晨光商贸", 120.0, "paid", "2026-12-01"),
                    ("远山书店", 80.0, "refunded", "2026-12-02"),
                    ("星河科技", 300.0, "paid", "2026-12-03"),
                    ("青禾工作室", 45.5, "paid", "2026-12-04"),
                    ("北岸咖啡", 60.0, "refunded", "2026-12-05"),
                ],
            )
        conn.commit()
    return path


def ensure_demo() -> Path:
    return make_demo_database(_root() / "demo.db")


def demo() -> dict[str, Any]:
    path = ensure_demo()
    task = create_task({"database": "demo.db", "question": "按状态统计订单数量和金额", "max_rows": 20})
    output = {
        "title": "订单状态汇总",
        "sql": "SELECT status, COUNT(*) AS n, SUM(amount) AS total FROM orders GROUP BY status ORDER BY status",
        "rationale": "按 status 分组，统计每组订单数和金额合计。",
        "assumptions": ["amount 为订单金额", "status 为订单状态"],
    }
    return {"database": str(path), "task": task, "generated": apply_generated(task, output, generated_by_model="demo-model")}

