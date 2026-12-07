"""Capture deterministic Query Loom evidence with a synthetic model endpoint.

Only loopback synthetic HTTP calls are used. No real key, model, customer data
or supplier endpoint is contacted.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import struct
import sys
import tempfile
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import domain, server  # noqa: E402

SECRET = "sk-query-loom-evidence"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def png_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()[:24]
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"not a PNG: {path}")
    return struct.unpack(">II", data[16:24])


class FakeModel:
    def __init__(self):
        self.calls = 0
        self.hosts: list[str] = []
        self.targets: list[str] = []
        self.key_seen = False

    def response(self, messages: list[dict]) -> dict:
        system = messages[0].get("content", "")
        user = json.loads(messages[1].get("content", "{}"))
        if "查询起草模型" in system:
            question = str((user.get("context") or {}).get("question", ""))
            if "退款" in question:
                return {
                    "title": "退款订单明细",
                    "sql": "SELECT customer, amount, created_at FROM orders WHERE status = 'refunded' ORDER BY amount DESC",
                    "rationale": "筛选退款订单，展示客户、金额和日期。",
                    "assumptions": ["status=refunded 表示退款"],
                    "confidence": 0.91,
                }
            return {
                "title": "订单状态汇总",
                "sql": "SELECT status, COUNT(*) AS n, SUM(amount) AS total FROM orders GROUP BY status ORDER BY status",
                "rationale": "按状态分组，统计订单数和金额合计。",
                "assumptions": ["amount 为订单金额", "status 为订单状态"],
                "confidence": 0.93,
            }
        if "查询结果判断模型" in system:
            return {
                "verdict": "usable",
                "risk": "low",
                "confidence": 0.94,
                "findings": [{"finding": "SQL 回答了业务问题，结果为只读聚合。"}],
                "missing": [],
                "next_action": "可以解释并导出分析包。",
            }
        if "结果解释模型" in system:
            return {
                "title": "订单状态与金额",
                "body": "查询按状态分组，paid 与 refunded 的订单数和金额可以直接比较。",
                "citations": ["列 status", "列 n", "列 total"],
                "uncertainties": ["样例数据只有几天，不能代表长期趋势。"],
            }
        if "数据库观察模型" in system:
            history = user.get("history") or []
            if not history:
                return {"action": "list_tables", "args": {}, "reason": "先列出业务表"}
            if len(history) == 1:
                return {"action": "describe_table", "args": {"table": "orders"}, "reason": "查看订单表字段"}
            if len(history) == 2:
                return {"action": "check_sql", "args": {"sql": "DELETE FROM orders"}, "reason": "验证写操作被拒绝"}
            return {"action": "finish", "args": {"note": "表结构已核对，写操作被只读校验拒绝。"}, "reason": "结束观察"}
        return {"error": "unexpected"}


class ModelHandler(BaseHTTPRequestHandler):
    fake: FakeModel

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        self.fake.calls += 1
        self.fake.hosts.append(self.headers.get("Host", ""))
        self.fake.targets.append(self.path)
        self.fake.key_seen = self.fake.key_seen or self.headers.get("Authorization") == f"Bearer {SECRET}"
        payload = json.loads(raw.decode("utf-8"))
        value = self.fake.response(payload["messages"])
        body = json.dumps(
            {
                "id": f"chatcmpl-{self.fake.calls}",
                "object": "chat.completion",
                "model": payload.get("model", "synthetic"),
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": json.dumps(value, ensure_ascii=False)},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 120, "completion_tokens": 80, "total_tokens": 200},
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


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="ui-evidence")
    args = parser.parse_args()
    out = Path(args.out).resolve()
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)

    tmp = Path(tempfile.mkdtemp(prefix="query-loom-evidence-"))
    root = tmp / "query-root"
    root.mkdir()
    os.environ["QUERY_ROOT"] = str(root)
    domain.make_demo_database(root / "demo.db")

    fake = FakeModel()
    handler = type("BoundModelHandler", (ModelHandler,), {"fake": fake})
    model_server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=model_server.serve_forever, daemon=True).start()
    model_url = f"http://127.0.0.1:{model_server.server_address[1]}/v1"

    db = str(tmp / "app.db")
    web = server.make_server(port=0, db=db)
    threading.Thread(target=web.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{web.server_address[1]}"
    store = server.STORE
    assert store is not None

    shots: list[str] = []
    manifest: dict = {
        "version": domain.VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "synthetic_model_calls": 0,
        "synthetic_http_targets": [],
        "synthetic_http_hosts": [],
        "real_model_sent": False,
        "key_leak": False,
        "synthetic_key_seen": False,
        "local_runs": 0,
        "byok_runs": 0,
        "horizontal_overflow": False,
    }

    def shot(page, name: str, path: str | None = None) -> None:
        if path:
            page.goto(base + path)
        page.wait_for_load_state("networkidle")
        target = out / name
        page.screenshot(path=str(target), full_page=True)
        shots.append(name)
        width, height = png_size(target)
        if width > 2000 or height > 20000:
            raise ValueError(f"suspicious screenshot size {name}: {width}x{height}")

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            context = browser.new_context(viewport={"width": 1280, "height": 900})
            page = context.new_page()

            shot(page, "01-landing.png", "/")
            shot(page, "02-workbench-empty.png", "/app")
            shot(page, "03-tasks-empty.png", "/app/tasks")
            shot(page, "04-new-task.png", "/app/tasks/new")
            shot(page, "05-help.png", "/help")

            # Without BYOK the model path must fail explicitly, before any outbound call.
            page.goto(base + "/app/tasks/new")
            page.get_by_label("模型数据库").fill("demo.db")
            page.get_by_label("分析问题").fill("未配置模型时应当明确失败")
            page.get_by_label("最多返回行数").fill("20")
            page.get_by_role("button", name="保存草稿并继续").click()
            page.wait_for_load_state("networkidle")
            page.get_by_role("button", name="生成查询").click()
            page.wait_for_load_state("networkidle")
            unconfigured_text = page.inner_text("body")
            shot(page, "06-model-unconfigured.png")
            manifest["unconfigured"] = {
                "message": unconfigured_text[:300],
                "explicit_unavailable": "请先在设置中配置" in unconfigured_text,
                "model_calls": fake.calls,
            }

            # Scope rejection happens before any database access.
            page.goto(base + "/app/tasks/new")
            page.get_by_label("模型数据库").fill("../escape.db")
            page.get_by_label("分析问题").fill("读取范围外的数据库")
            page.get_by_role("button", name="保存草稿并继续").click()
            page.wait_for_load_state("networkidle")
            scope_text = page.inner_text("body")
            shot(page, "07-scope-reject.png")
            manifest["scope_reject"] = {
                "database": "../escape.db",
                "rejected": "越界" in scope_text or "请求未完成" in scope_text,
            }

            # Configure the synthetic OpenAI-compatible endpoint by UI.
            page.goto(base + "/app/settings/ai")
            page.get_by_label("Base URL").fill(model_url)
            page.get_by_label("模型名").fill("synthetic-query")
            page.get_by_label("API Key（留空保留现有）").fill(SECRET)
            page.get_by_label("每日模型调用上限").fill("50")
            page.get_by_role("button", name="保存设置").click()
            page.wait_for_load_state("networkidle")
            shot(page, "08-settings-configured.png")

            # Main path: model generates SQL, program executes it read-only.
            page.goto(base + "/app/tasks/new")
            page.get_by_label("模型数据库").fill("demo.db")
            page.get_by_label("分析问题").fill("按订单状态统计数量和金额，按金额降序")
            page.get_by_label("最多返回行数").fill("20")
            page.get_by_role("button", name="保存草稿并继续").click()
            page.wait_for_load_state("networkidle")
            main = next(item for item in store.list(domain.KIND) if item["result"].get("question") == "按订单状态统计数量和金额，按金额降序")
            rid = main["id"]
            shot(page, "09-task-draft.png", f"/app/tasks/{rid}")

            page.goto(base + f"/app/tasks/{rid}")
            page.get_by_role("button", name="生成查询").click()
            page.wait_for_load_state("networkidle")
            shot(page, "10-generate-confirm.png")
            page.get_by_role("button", name="确认并发送").click()
            page.wait_for_load_state("networkidle")
            shot(page, "11-generate-run.png")
            generated = store.get(rid)
            manifest["main_generate"] = {
                "status": generated["result"]["status"],
                "sql": generated["result"]["sql"],
                "columns": generated["result"]["columns"],
                "row_count": generated["result"]["row_count"],
                "model_generated": generated["result"]["model_generated"],
            }
            shot(page, "12-task-generated.png", f"/app/tasks/{rid}")

            page.goto(base + f"/app/tasks/{rid}")
            page.get_by_role("button", name="判断结果").click()
            page.wait_for_load_state("networkidle")
            shot(page, "13-judge-confirm.png")
            page.get_by_role("button", name="确认并发送").click()
            page.wait_for_load_state("networkidle")
            shot(page, "14-judge-run.png")
            reviewed = store.get(rid)
            manifest["judge"] = {
                "status": reviewed["result"]["status"],
                "verdict": (reviewed["result"].get("review") or {}).get("verdict"),
            }
            shot(page, "15-task-reviewed.png", f"/app/tasks/{rid}")

            page.goto(base + f"/app/tasks/{rid}")
            page.get_by_role("button", name="解释结果").click()
            page.wait_for_load_state("networkidle")
            shot(page, "16-explain-confirm.png")
            page.get_by_role("button", name="确认并发送").click()
            page.wait_for_load_state("networkidle")
            shot(page, "17-explain-run.png")

            page.goto(base + f"/app/tasks/{rid}")
            page.get_by_role("button", name="观察数据库").click()
            page.wait_for_load_state("networkidle")
            observe_steps = 0
            while "/app/ai/pending/" in page.url and observe_steps < 4:
                observe_steps += 1
                shot(page, f"18-observe-confirm-{observe_steps}.png")
                page.get_by_role("button", name="确认并发送").click()
                page.wait_for_load_state("networkidle")
            shot(page, "22-observe-run.png")
            observe_run = next(run for run in store.list_runs(rid) if run["capability"] == "observe")
            manifest["observe"] = {
                "confirmations": observe_steps,
                "tools": [step["tool"] for step in observe_run["output"]["steps"]],
                "check_sql_valid": observe_run["output"]["steps"][2]["result"]["valid"],
            }

            # Export the reviewed model result.
            page.goto(base + f"/app/tasks/{rid}")
            with page.expect_download() as download_info:
                page.get_by_role("link", name="导出分析包").click()
            download = download_info.value
            export_path = out / "export-main.json"
            download.save_as(str(export_path))
            export_text = export_path.read_text(encoding="utf-8")
            export = json.loads(export_text)
            manifest["export"] = {
                "boundary": export.get("boundary"),
                "key_material_included": SECRET in export_text,
                "run_count": len(export.get("runs", [])),
            }
            manifest["key_leak"] = manifest["key_leak"] or (SECRET in export_text)

            # A second model response must produce different, traceable product data.
            page.goto(base + "/app/tasks/new")
            page.get_by_label("模型数据库").fill("demo.db")
            page.get_by_label("分析问题").fill("列出退款订单明细，按金额降序")
            page.get_by_label("最多返回行数").fill("20")
            page.get_by_role("button", name="保存草稿并继续").click()
            page.wait_for_load_state("networkidle")
            second = next(item for item in store.list(domain.KIND) if item["result"].get("question") == "列出退款订单明细，按金额降序")
            sid = second["id"]
            page.goto(base + f"/app/tasks/{sid}")
            page.get_by_role("button", name="生成查询").click()
            page.wait_for_load_state("networkidle")
            page.get_by_role("button", name="确认并发送").click()
            page.wait_for_load_state("networkidle")
            generated_second = store.get(sid)["result"]
            shot(page, "23-second-variant.png", f"/app/tasks/{sid}")
            manifest["variant_a"] = {
                "question": generated["result"]["question"],
                "sql": generated["result"]["sql"],
                "columns": generated["result"]["columns"],
                "row_count": generated["result"]["row_count"],
            }
            manifest["variant_b"] = {
                "question": generated_second["question"],
                "sql": generated_second["sql"],
                "columns": generated_second["columns"],
                "row_count": generated_second["row_count"],
            }
            manifest["variants_distinct"] = (
                manifest["variant_a"]["sql"] != manifest["variant_b"]["sql"]
                and manifest["variant_a"]["columns"] != manifest["variant_b"]["columns"]
            )

            # Manual SQL is explicit fallback and cannot export an AI analysis.
            page.goto(base + "/app/tasks/new")
            page.get_by_label("手工数据库路径").fill("demo.db")
            page.get_by_label("手工 SQL").fill("SELECT * FROM orders LIMIT 5")
            page.get_by_label("手工最多行数").fill("5")
            page.get_by_role("button", name="执行手工查询").click()
            page.wait_for_load_state("networkidle")
            manual = next(item for item in store.list(domain.KIND) if item["result"].get("status") == "manual")
            shot(page, "24-manual-task.png", f"/app/tasks/{manual['id']}")
            manual_export = page.goto(base + f"/app/tasks/{manual['id']}/export")
            manifest["manual"] = {
                "status": manual["result"]["status"],
                "model_generated": manual["result"]["model_generated"],
                "export_http_status": manual_export.status if manual_export else 0,
                "export_blocked": "只有模型生成" in page.inner_text("body"),
            }

            # Config drift invalidates a pending request before any model call.
            page.goto(base + "/app/tasks/new")
            page.get_by_label("模型数据库").fill("demo.db")
            page.get_by_label("分析问题").fill("查询已支付订单金额")
            page.get_by_role("button", name="保存草稿并继续").click()
            page.wait_for_load_state("networkidle")
            drift_task = next(item for item in store.list(domain.KIND) if item["result"].get("question") == "查询已支付订单金额")
            page.goto(base + f"/app/tasks/{drift_task['id']}")
            page.get_by_role("button", name="生成查询").click()
            page.wait_for_load_state("networkidle")
            pending_url = page.url
            calls_before = fake.calls
            page.goto(base + "/app/settings/ai")
            page.get_by_label("模型名").fill("synthetic-query-v2")
            page.get_by_role("button", name="保存设置").click()
            page.wait_for_load_state("networkidle")
            page.goto(pending_url)
            page.get_by_role("button", name="确认并发送").click()
            page.wait_for_load_state("networkidle")
            drift_text = page.inner_text("body")
            shot(page, "25-config-drift-409.png")
            pending_id = pending_url.rstrip("/").split("/")[-1]
            manifest["drift"] = {
                "message": "配置已变化，原确认作废" if "配置已变化" in drift_text else drift_text[:200],
                "model_calls_before": calls_before,
                "model_calls_after": fake.calls,
                "pending_status": (store.get_pending(pending_id) or {}).get("status", ""),
            }

            # Keyboard and mobile layout.
            page.goto(base + "/app")
            page.keyboard.press("Tab")
            page.keyboard.press("Tab")
            shot(page, "26-keyboard-focus.png")
            manifest["keyboard_focus"] = page.evaluate("document.activeElement?.textContent?.trim() || ''")

            mobile = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2)
            mobile_page = mobile.new_page()
            mobile_page.goto(base + "/app")
            mobile_page.wait_for_load_state("networkidle")
            manifest["horizontal_overflow"] = bool(
                mobile_page.evaluate("document.documentElement.scrollWidth > window.innerWidth + 1")
            )
            mobile_page.screenshot(path=str(out / "27-mobile-workbench.png"), full_page=True)
            shots.append("27-mobile-workbench.png")
            mobile_page.goto(base + f"/app/tasks/{rid}")
            mobile_page.wait_for_load_state("networkidle")
            mobile_page.screenshot(path=str(out / "28-mobile-task.png"), full_page=True)
            shots.append("28-mobile-task.png")
            mobile.close()

            shot(page, "29-tasks-list.png", "/app/tasks")
            shot(page, "30-ai-records.png", "/app/ai")

            for path in ["/", "/app", "/app/tasks", f"/app/tasks/{rid}", "/app/ai", "/app/settings/ai", "/help"]:
                page.goto(base + path)
                text = page.inner_text("body")
                if SECRET in text:
                    manifest["key_leak"] = True

            context.close()
            browser.close()

        manifest["synthetic_model_calls"] = fake.calls
        manifest["synthetic_http_targets"] = [{"path": path} for path in fake.targets]
        manifest["synthetic_http_hosts"] = sorted(set(fake.hosts))
        manifest["synthetic_key_seen"] = fake.key_seen
        manifest["model_base_url"] = model_url
        manifest["real_model_sent"] = any(
            not host.startswith(("127.0.0.1", "localhost")) for host in fake.hosts
        )
        manifest["byok_runs"] = len([run for run in store.list_runs() if run["status"] == "succeeded"])
        manifest["local_runs"] = 0
        manifest["status_flow"] = ["draft", "generated", "reviewed"]
        manifest["model_primary"] = {
            "entry": "/app/tasks/new",
            "generated_sql_executed": manifest["main_generate"]["model_generated"],
            "judge_gate": manifest["judge"]["verdict"] == "usable" and manifest["judge"]["status"] == "reviewed",
        }
        manifest["screenshots"] = shots
        files = []
        for path in sorted(out.rglob("*")):
            if path.is_file():
                files.append(
                    {
                        "path": str(path.relative_to(out)).replace("\\", "/"),
                        "bytes": path.stat().st_size,
                        "sha256": sha256(path),
                    }
                )
        manifest["files"] = files
        manifest["file_count"] = len(files)
        (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"ok": True, "files": len(files), "model_calls": fake.calls}, ensure_ascii=False))
    finally:
        model_server.shutdown()
        web.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()

