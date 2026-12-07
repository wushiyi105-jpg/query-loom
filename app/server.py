"""HTTP workbench for Query Loom."""

from __future__ import annotations

import argparse
import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import VERSION, ai, domain, ui
from .store import BudgetError, ConflictError, Store

STORE: Store | None = None
ID = r"([a-f0-9]{12})"


class Handler(BaseHTTPRequestHandler):
    server_version = "QueryLoom/0.2"

    def _headers(self, code: int, content_type: str, length: int) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()

    def _html(self, code: int, body: str) -> None:
        data = body.encode("utf-8")
        self._headers(code, "text/html; charset=utf-8", len(data))
        self.wfile.write(data)

    def _json(self, code: int, value: object) -> None:
        data = json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self._headers(code, "application/json; charset=utf-8", len(data))
        self.wfile.write(data)

    def _redirect(self, location: str) -> None:
        self.send_response(303)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _read_form(self) -> dict[str, str]:
        length = min(int(self.headers.get("Content-Length", "0")), 1_000_000)
        raw = self.rfile.read(length).decode("utf-8", "replace")
        return {key: values[-1] for key, values in parse_qs(raw, keep_blank_values=True).items()}

    def _store(self) -> Store:
        if STORE is None:
            raise RuntimeError("store not initialized")
        return STORE

    def _export(self, record_id: str) -> None:
        store = self._store()
        record = store.get(record_id)
        if not record:
            return self._html(404, ui.error_page("任务不存在", 404))
        result = record["result"]
        if not result.get("model_generated") or result.get("status") != "reviewed":
            return self._html(409, ui.error_page("只有模型生成且判断可用的分析才能导出", 409))
        payload = {
            "version": VERSION,
            "task": {
                "id": record["id"],
                "created_at": record["created_at"],
                "updated_at": record["updated_at"],
                "record_version": record["version"],
                "payload": record["payload"],
                "result": record["result"],
            },
            "runs": store.list_runs(record["id"]),
            "boundary": {
                "model_primary_required": True,
                "manual_not_ai": True,
                "read_only_required": True,
                "root_scope_required": True,
                "query_timeout_seconds": domain.QUERY_TIMEOUT_SECONDS,
                "row_cap": domain.MAX_ROWS,
                "model_gate_required": True,
                "confirmation_required": True,
                "key_material_included": False,
            },
        }
        data = json.dumps(payload, ensure_ascii=False, allow_nan=False, indent=2).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Disposition", f'attachment; filename="query-loom-{record["id"]}.json"')
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        store = self._store()
        if path == "/":
            return self._html(200, ui.index_page())
        if path == "/app":
            return self._html(200, ui.dashboard_page(store))
        if path == "/app/tasks":
            return self._html(200, ui.tasks_page(store))
        if path == "/app/tasks/new":
            return self._html(200, ui.new_task_page())
        if path == "/app/ai":
            return self._html(200, ui.ai_page(store))
        if path == "/app/settings/ai":
            message = "设置已保存。" if parse_qs(parsed.query).get("saved") else ""
            return self._html(200, ui.settings_page(store.settings(), message))
        if path == "/help":
            return self._html(200, ui.help_page())
        if path == "/api/health":
            settings = store.settings()
            return self._json(200, {
                "status": "ok",
                "version": VERSION,
                "model_mode": "byok",
                "model_configured": bool(settings.get("has_key")),
                "model_base_url": settings.get("base_url"),
                "model_name": settings.get("model_name"),
            })
        if path == "/api/records":
            return self._json(200, {"records": store.list(domain.KIND)})
        match = re.fullmatch(r"/app/tasks/" + ID, path)
        if match:
            record = store.get(match.group(1))
            if not record:
                return self._html(404, ui.error_page("任务不存在", 404))
            return self._html(200, ui.task_page(record, store.list_runs(record["id"])))
        match = re.fullmatch(r"/app/tasks/" + ID + r"/export", path)
        if match:
            return self._export(match.group(1))
        match = re.fullmatch(r"/app/ai/runs/" + ID, path)
        if match:
            run = store.get_run(match.group(1))
            if not run:
                return self._html(404, ui.error_page("运行记录不存在", 404))
            return self._html(200, ui.run_page(run))
        match = re.fullmatch(r"/app/ai/pending/" + ID, path)
        if match:
            pending = store.get_pending(match.group(1))
            if not pending:
                return self._html(404, ui.error_page("待确认请求不存在", 404))
            if pending["status"] != "pending":
                return self._html(409, ui.error_page(f"待确认请求状态为 {pending['status']}，不能再次发送", 409))
            return self._html(200, ui.pending_page(pending))
        return self._html(404, ui.error_page("页面不存在", 404))

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        store = self._store()
        form = self._read_form()
        try:
            if path == "/app/tasks/create":
                result = domain.create_task(form)
                record = store.save(domain.KIND, form, result)
                return self._redirect(f"/app/tasks/{record['id']}")
            if path == "/app/tasks/manual":
                result = domain.create_manual(form)
                record = store.save(domain.KIND, form, result)
                return self._redirect(f"/app/tasks/{record['id']}")
            if path == "/app/settings/ai":
                store.save_settings(form, form.get("api_key"))
                return self._redirect("/app/settings/ai?saved=1")
            if path == "/app/settings/ai/clear":
                store.clear_api_key()
                return self._redirect("/app/settings/ai?saved=1")
            match = re.fullmatch(r"/app/tasks/" + ID + r"/ai/(generate|judge|explain|observe)", path)
            if match:
                record = store.get(match.group(1))
                if not record:
                    raise ValueError("任务不存在")
                result = ai.preview(store, record, match.group(2), form)
                return self._redirect(f"/app/ai/pending/{result['pending']['id']}")
            match = re.fullmatch(r"/app/ai/pending/" + ID + r"/confirm", path)
            if match:
                pending = store.get_pending(match.group(1))
                if not pending:
                    raise ValueError("待确认请求不存在")
                record = store.get(pending["record_id"])
                if not record:
                    raise ValueError("任务不存在")
                outcome = ai.confirm(store, match.group(1), record)
                if outcome["kind"] == "pending":
                    return self._redirect(f"/app/ai/pending/{outcome['pending']['id']}")
                return self._redirect(f"/app/ai/runs/{outcome['run']['id']}")
            match = re.fullmatch(r"/app/ai/pending/" + ID + r"/cancel", path)
            if match:
                pending = store.get_pending(match.group(1))
                if not pending:
                    raise ValueError("待确认请求不存在")
                store.cancel_pending(match.group(1))
                return self._redirect(f"/app/tasks/{pending['record_id']}")
        except ConflictError as exc:
            message = str(exc)
            code = 409 if "配置已变化" in message or "记录已变化" in message or "已被处理" in message else 409
            return self._html(code, ui.error_page(message, code))
        except BudgetError as exc:
            return self._html(429, ui.error_page(str(exc), 429))
        except (ai.AIError, ValueError) as exc:
            return self._html(400, ui.error_page(str(exc), 400))
        except Exception:
            return self._html(500, ui.error_page("请求处理失败，请查看任务与 AI 记录后重试", 500))
        return self._html(404, ui.error_page("路径不存在", 404))

    def log_message(self, fmt, *args):
        return


def make_server(port: int = 0, db: str | None = None) -> ThreadingHTTPServer:
    global STORE
    STORE = Store(db)
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=domain.TITLE)
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--db", default=None)
    args = parser.parse_args(argv)
    server = make_server(args.port, args.db)
    print(f"{domain.TITLE} {VERSION} running at http://127.0.0.1:{server.server_address[1]}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
