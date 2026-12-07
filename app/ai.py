"""Four model capabilities for Query Loom: generate, judge, explain, observe."""

from __future__ import annotations

import json
from typing import Any

from . import domain, model
from .store import BudgetError, ConflictError

CAP_LABELS = {
    "generate": "生成查询",
    "judge": "判断结果",
    "explain": "解释结果",
    "observe": "观察数据库",
}

SCHEMAS = {
    "generate": '{"title":"...","sql":"SELECT ...","rationale":"...","assumptions":["..."],"confidence":0.0}',
    "judge": '{"verdict":"usable|needs_work|blocked","risk":"low|medium|high","findings":[{"finding":"..."}],"missing":["..."],"next_action":"...","confidence":0.0}',
    "explain": '{"title":"...","body":"...","citations":["..."],"uncertainties":["..."]}',
    "observe": '{"action":"list_tables|describe_table|sample_column|check_sql|finish","args":{},"reason":"..."}',
}


class AIError(RuntimeError):
    pass


def _context(item: dict[str, Any], records: list[dict[str, Any]]) -> dict[str, Any]:
    result = item["result"]
    database = domain.resolve_database(result.get("database", ""))
    return {
        "record_id": item["id"],
        "task": result.get("task"),
        "database": result.get("database"),
        "question": result.get("question"),
        "status": result.get("status"),
        "model_generated": result.get("model_generated"),
        "max_rows": result.get("max_rows"),
        "sql": result.get("sql"),
        "title": result.get("title"),
        "rationale": result.get("rationale"),
        "assumptions": result.get("assumptions"),
        "columns": result.get("columns"),
        "rows": result.get("rows", [])[:20],
        "row_count": result.get("row_count"),
        "truncated": result.get("truncated"),
        "review": result.get("review"),
        "explanation": result.get("explanation"),
        "schema": domain.schema_context(database),
        "recent_tasks": records,
    }


def _messages(
    capability: str,
    item: dict[str, Any],
    payload: dict[str, Any] | None,
    records: list[dict[str, Any]],
    history: list[dict[str, Any]] | None = None,
) -> list[dict[str, str]]:
    context = _context(item, records)
    if capability == "generate":
        system = (
            "你是 Query Loom 的查询起草模型。只根据数据库结构和用户问题生成一条 SQLite 只读查询，"
            "不得编造表或列，不得生成写操作、PRAGMA、ATTACH 或多条语句。"
            "只返回 JSON，格式：" + SCHEMAS["generate"]
        )
        prompt = {
            "task": "把业务问题转成可执行的只读 SQL",
            "context": context,
            "user_input": payload or {},
            "rules": [
                "只能 SELECT/WITH，不能写库",
                "只使用 context.schema 中存在的表和列",
                "SQL 不超过 4000 字符，不包含注释和分号",
                "结果只返回 JSON，不执行 SQL",
            ],
        }
    elif capability == "judge":
        system = (
            "你是 Query Loom 的查询结果判断模型。检查 SQL 是否回答用户问题、是否只读、结果是否异常，"
            "并给出可用/需修改/阻断结论。只返回 JSON，格式：" + SCHEMAS["judge"]
        )
        prompt = {
            "task": "判断这次模型生成的查询和结果是否可交付",
            "context": context,
            "user_input": payload or {},
            "rules": [
                "verdict=usable 才能进入交付",
                "结果为空、SQL 与问题不符或存在只读风险时给 needs_work/blocked",
                "不得要求执行写操作",
            ],
        }
    elif capability == "explain":
        system = (
            "你是 Query Loom 的结果解释模型。用业务语言解释查询结果，引用列名、行数或具体值，"
            "指出不确定性。只返回 JSON，格式：" + SCHEMAS["explain"]
        )
        prompt = {"task": "解释查询结果及其业务含义", "context": context, "user_input": payload or {}}
    elif capability == "observe":
        prompt = {
            "task": "选择下一步数据库观察动作",
            "context": context,
            "user_input": payload or {},
            "history": history or [],
            "tools": domain.TOOL_SPECS,
            "rules": [
                "只能选择已登记工具",
                "先 list_tables，再按需 describe_table/sample_column/check_sql，最后 finish",
                "每次只选一个动作，最多 4 步",
            ],
        }
        system = (
            "你是 Query Loom 的数据库观察模型。只能调用已登记工具，不得访问数据库文件之外的内容。"
            "可用工具：" + ", ".join(tool["name"] for tool in domain.TOOL_SPECS) +
            "。只返回 JSON，格式：" + SCHEMAS["observe"]
        )
    else:
        raise AIError(f"未知模型能力: {capability}")
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": json.dumps(prompt, ensure_ascii=False)},
    ]


def _extract_json(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        raise AIError("模型没有返回 JSON 对象")
    try:
        value = json.loads(cleaned[start:end + 1])
    except ValueError as exc:
        raise AIError(f"模型 JSON 解析失败: {exc}") from exc
    if not isinstance(value, dict):
        raise AIError("模型 JSON 必须是对象")
    return value


def parse_output(capability: str, text: str) -> dict[str, Any]:
    value = _extract_json(text)
    if capability == "generate":
        sql = str(value.get("sql", "")).strip()
        try:
            sql = domain.validate_sql(sql)
        except ValueError as exc:
            raise AIError(f"模型生成的 SQL 未通过只读校验: {exc}") from exc
        rationale = str(value.get("rationale", "")).strip()
        if not rationale:
            raise AIError("generate.rationale 不能为空")
        assumptions = value.get("assumptions") or []
        if not isinstance(assumptions, list):
            raise AIError("generate.assumptions 必须是数组")
        try:
            confidence = float(value.get("confidence", 0.5))
        except (TypeError, ValueError) as exc:
            raise AIError("generate.confidence 必须是数字") from exc
        return {
            "title": str(value.get("title", "")).strip() or "模型生成查询",
            "sql": sql,
            "rationale": rationale[:2000],
            "assumptions": [str(item)[:300] for item in assumptions[:8]],
            "confidence": max(0.0, min(1.0, confidence)),
        }
    if capability == "judge":
        verdict = str(value.get("verdict", ""))
        if verdict not in {"usable", "needs_work", "blocked"}:
            raise AIError("judge.verdict 非法")
        risk = str(value.get("risk", ""))
        if risk not in {"low", "medium", "high"}:
            raise AIError("judge.risk 非法")
        findings = value.get("findings") or []
        missing = value.get("missing") or []
        if not isinstance(findings, list) or not isinstance(missing, list):
            raise AIError("judge.findings/missing 必须是数组")
        try:
            confidence = float(value.get("confidence", 0.5))
        except (TypeError, ValueError) as exc:
            raise AIError("judge.confidence 必须是数字") from exc
        return {
            "verdict": verdict,
            "risk": risk,
            "confidence": max(0.0, min(1.0, confidence)),
            "findings": [
                {"finding": str(item.get("finding", ""))[:300]}
                for item in findings[:12]
                if isinstance(item, dict)
            ],
            "missing": [str(item)[:200] for item in missing[:12]],
            "next_action": str(value.get("next_action", ""))[:500],
        }
    if capability == "explain":
        body = str(value.get("body", "")).strip()
        if not body:
            raise AIError("explain.body 不能为空")
        citations = value.get("citations") or []
        uncertainties = value.get("uncertainties") or []
        if not isinstance(citations, list) or not isinstance(uncertainties, list):
            raise AIError("explain.citations/uncertainties 必须是数组")
        return {
            "title": str(value.get("title", "")).strip() or "查询结果解释",
            "body": body[:4000],
            "citations": [str(item)[:200] for item in citations[:12]],
            "uncertainties": [str(item)[:200] for item in uncertainties[:12]],
        }
    if capability == "observe":
        action = str(value.get("action", ""))
        if action not in {tool["name"] for tool in domain.TOOL_SPECS}:
            raise AIError(f"observe.action 未登记工具：{action}")
        args = value.get("args")
        if args is None:
            args = {}
        if not isinstance(args, dict):
            raise AIError("observe.args 必须是对象")
        return {"action": action, "args": args, "reason": str(value.get("reason", ""))[:800]}
    raise AIError("未知模型能力")


def _validate_capability(item: dict[str, Any], capability: str) -> None:
    status = item["result"].get("status")
    model_generated = bool(item["result"].get("model_generated"))
    if capability == "generate":
        if status not in {"draft", "needs_work", "generated", "reviewed"}:
            raise AIError("当前状态不能生成查询")
    if capability == "judge":
        if not model_generated:
            raise AIError("手工 SQL 不进入模型判断")
        if status not in {"generated", "needs_work"}:
            raise AIError("先让模型生成并执行查询，再判断结果")
    if capability == "explain":
        if status in {"draft", "archived"}:
            raise AIError("草稿不能解释，先生成查询")
    if capability == "observe":
        if status in {"draft", "archived"}:
            raise AIError("草稿不能观察数据库，先生成查询")
    if capability not in CAP_LABELS:
        raise AIError("未知模型能力")


def _request(messages: list[dict[str, str]], settings: dict[str, Any]) -> dict[str, Any]:
    return {
        "model": settings["model_name"],
        "base_url": settings["base_url"],
        "messages": messages,
        "max_tokens": int(settings["max_output_tokens"]),
        "timeout_seconds": float(settings["timeout_seconds"]),
    }


def _preview(capability: str, item: dict[str, Any], request: dict[str, Any], settings: dict[str, Any], step: int) -> dict[str, Any]:
    messages = request["messages"]
    return {
        "capability": capability,
        "label": CAP_LABELS[capability],
        "record_id": item["id"],
        "step": step,
        "target": {"base_url": settings["base_url"], "model": settings["model_name"]},
        "system": messages[0]["content"],
        "user": messages[1]["content"],
        "max_output_tokens": int(settings["max_output_tokens"]),
        "timeout_seconds": float(settings["timeout_seconds"]),
        "input_chars": len(messages[0]["content"]) + len(messages[1]["content"]),
    }


def preview(store: Any, item: dict[str, Any], capability: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    settings = store.settings()
    if settings.get("mode") != "byok" or not settings.get("api_key"):
        raise AIError("请先在设置中配置 BYOK OpenAI 兼容端点和 Key；未配置时模型任务不可用")
    _validate_capability(item, capability)
    try:
        messages = _messages(capability, item, payload, store.context_records())
    except ValueError as exc:
        raise AIError(str(exc)) from exc
    request = _request(messages, settings)
    request["user_input"] = payload or {}
    send_digest = domain.digest(
        {"messages": messages, "record_version": item["version"], "capability": capability}
    )
    pending = store.create_pending(
        item,
        capability,
        request,
        _preview(capability, item, request, settings, 0),
        send_digest,
        store.config_digest(),
        0,
        [],
    )
    return {"pending": pending}


def _record_result(item: dict[str, Any], capability: str, output: dict[str, Any], model_name: str) -> dict[str, Any] | None:
    if capability == "generate":
        updated = domain.apply_generated(item["result"], output, generated_by_model=model_name)
        output["applied_status"] = updated["status"]
        output["executed_row_count"] = updated["row_count"]
        output["executed_sha256"] = domain.digest({"sql": updated["sql"], "rows": updated["rows"]})
        return updated
    if capability == "judge":
        updated = domain.apply_judge(item["result"], output, judged_by_model=model_name)
        output["applied_status"] = updated["status"]
        return updated
    if capability == "explain":
        return domain.apply_explanation(item["result"], output)
    return None


def confirm(store: Any, pending_id: str, item: dict[str, Any]) -> dict[str, Any]:
    pending = store.get_pending(pending_id)
    if not pending:
        raise AIError("待确认请求不存在")
    if pending["status"] != "pending":
        raise ConflictError(f"待确认请求状态为 {pending['status']}")
    if pending["config_digest"] != store.config_digest():
        store.cancel_pending(pending_id)
        raise ConflictError("配置已变化，原确认作废")
    expected = domain.digest(
        {
            "messages": pending["request"]["messages"],
            "record_version": item["version"],
            "capability": pending["capability"],
        }
    )
    if expected != pending["send_digest"]:
        store.cancel_pending(pending_id)
        raise ConflictError("记录已变化，原确认作废")
    settings = store.settings()
    if settings.get("mode") != "byok" or not settings.get("api_key"):
        raise AIError("BYOK 配置不可用")
    claimed = store.claim_pending(pending_id, int(settings["daily_limit"]))
    try:
        result = model.complete(settings, claimed["request"]["messages"])
        parsed = parse_output(claimed["capability"], result["content"])
        record_result = _record_result(item, claimed["capability"], parsed, result["actual_model"])
        if claimed["capability"] == "observe":
            tool = parsed["action"]
            tool_result = domain.run_tool(item, tool, parsed.get("args") or {})
            history = claimed["tool_history"] + [
                {"tool": tool, "args": parsed.get("args") or {}, "result": tool_result, "reason": parsed.get("reason", "")}
            ]
            if tool == "finish":
                final_output = {
                    "title": "观察结论",
                    "summary": tool_result["summary"],
                    "status": tool_result["status"],
                    "steps": history,
                }
                run = store.finish_pending(
                    claimed,
                    final_output,
                    model=result["actual_model"],
                    latency_ms=result["latency_ms"],
                    input_tokens=result["input_tokens"],
                    output_tokens=result["output_tokens"],
                    input_data=claimed["request"],
                )
                return {"kind": "run", "run": run}
            if len(history) >= 4:
                raise AIError("观察步骤已达 4 步上限")
            next_messages = _messages("observe", item, claimed["request"].get("user_input") or {}, store.context_records(), history)
            next_request = _request(next_messages, settings)
            next_preview = _preview("observe", item, next_request, settings, int(claimed["step"]) + 1)
            next_digest = domain.digest(
                {"messages": next_messages, "record_version": item["version"], "capability": "observe"}
            )
            run, next_pending = store.finish_pending_and_create_next(
                claimed,
                current_output=parsed,
                next_request=next_request,
                next_preview=next_preview,
                next_send_digest=next_digest,
                next_config_digest=store.config_digest(),
                next_step=int(claimed["step"]) + 1,
                next_tool_history=history,
                model=result["actual_model"],
                latency_ms=result["latency_ms"],
                input_tokens=result["input_tokens"],
                output_tokens=result["output_tokens"],
            )
            return {"kind": "pending", "pending": next_pending, "tool": tool}
        run = store.finish_pending(
            claimed,
            parsed,
            model=result["actual_model"],
            latency_ms=result["latency_ms"],
            input_tokens=result["input_tokens"],
            output_tokens=result["output_tokens"],
            input_data=claimed["request"],
            record_result=record_result,
            requested_model=result["requested_model"],
            actual_model=result["actual_model"],
        )
        return {"kind": "run", "run": run}
    except (AIError, ConflictError, BudgetError, ValueError) as exc:
        store.fail_pending(pending_id, str(exc), claimed.get("claim_token", ""))
        raise
    except Exception as exc:
        store.fail_pending(pending_id, str(exc), claimed.get("claim_token", ""))
        raise AIError(f"模型调用失败: {exc}") from exc
