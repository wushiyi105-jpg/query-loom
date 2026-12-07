"""Server-rendered multi-page workbench for Query Loom."""

from __future__ import annotations

import html
import json
from typing import Any

from . import domain

STATUS_LABELS = {
    "draft": "草稿",
    "generated": "已执行",
    "reviewed": "可交付",
    "needs_work": "需修改",
    "blocked": "已阻断",
    "manual": "手工查询",
    "archived": "已归档",
    "succeeded": "成功",
    "failed": "失败",
    "pending": "待确认",
    "running": "执行中",
    "cancelled": "已作废",
    "done": "已完成",
}


def esc(value: Any) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def badge(status: str) -> str:
    return f'<span class="badge badge-{esc(status)}">{esc(STATUS_LABELS.get(status, status))}</span>'


def layout(title: str, body: str, active: str = "") -> str:
    links = [
        ("/", "首页", "home"),
        ("/app", "工作台", "app"),
        ("/app/tasks", "任务", "tasks"),
        ("/app/ai", "AI 记录", "ai"),
        ("/app/settings/ai", "设置", "settings"),
        ("/help", "帮助", "help"),
    ]
    nav = "".join(
        f'<a class="{"active" if key == active else ""}" href="{href}">{label}</a>'
        for href, label, key in links
    )
    return f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)} · {esc(domain.TITLE)}</title>
<style>
:root{{--ink:#172033;--muted:#667085;--line:#dfe5ee;--bg:#f4f7fb;--card:#fff;--brand:#155eef;--brand2:#0b3b8c;--soft:#eaf1ff;--warn:#b54708;--ok:#067647;--danger:#b42318}}
*{{box-sizing:border-box}} body{{margin:0;background:var(--bg);color:var(--ink);font-family:system-ui,-apple-system,"Segoe UI","Noto Sans SC",sans-serif;line-height:1.55}}
a{{color:var(--brand);text-decoration:none}} a:hover{{text-decoration:underline}}
.site{{max-width:1180px;margin:0 auto;padding:0 20px}} header{{background:#fff;border-bottom:1px solid var(--line);position:sticky;top:0;z-index:5}}
.top{{display:flex;align-items:center;justify-content:space-between;gap:18px;min-height:62px}}
.brand{{font-weight:800;letter-spacing:-.02em;font-size:19px;color:var(--ink)}} .brand span{{color:var(--brand)}}
nav{{display:flex;gap:4px;flex-wrap:wrap}} nav a{{padding:7px 10px;border-radius:8px;color:#475467;font-size:14px}} nav a.active,nav a:hover{{background:var(--soft);color:var(--brand);text-decoration:none}}
main{{padding:30px 0 56px}} h1{{font-size:34px;line-height:1.2;margin:0 0 8px;letter-spacing:-.03em}} h2{{font-size:22px;margin:0 0 12px}} h3{{font-size:15px;margin:20px 0 8px;color:#344054}}
.lead{{color:var(--muted);font-size:17px;max-width:760px;margin:0 0 24px}}
.hero{{background:linear-gradient(130deg,#0d2f6e,#155eef 55%,#4b8cff);color:#fff;border-radius:20px;padding:44px 40px;box-shadow:0 18px 50px #155eef33}}
.hero h1{{color:#fff;max-width:720px}} .hero p{{color:#dce8ff;max-width:700px;font-size:17px}} .hero .button{{background:#fff;color:#0b3b8c}} .hero .button.ghost{{background:#ffffff1a;color:#fff;border:1px solid #ffffff66}}
.button{{display:inline-block;border:0;border-radius:9px;background:var(--brand);color:#fff;padding:10px 16px;font:inherit;font-weight:650;cursor:pointer;margin:8px 8px 0 0}} .button:hover{{filter:brightness(.96);text-decoration:none}}
.button.ghost{{background:#fff;color:var(--brand);border:1px solid #b6c9f5}} .button.danger{{background:#fff;color:var(--danger);border:1px solid #f2b8b5}}
.grid{{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:16px;margin-top:22px}} .two{{display:grid;grid-template-columns:1.25fr .75fr;gap:18px;align-items:start}}
.card{{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:20px;box-shadow:0 3px 16px #1018280a;margin:16px 0}}
.muted{{color:var(--muted)}} .small{{font-size:13px}} .mono{{font-family:ui-monospace,SFMono-Regular,Consolas,monospace}}
.badge{{display:inline-block;padding:2px 9px;border-radius:999px;background:#eef2f7;color:#344054;font-size:12px;font-weight:650;white-space:nowrap}}
.badge-generated,.badge-succeeded,.badge-reviewed{{background:#dcfae6;color:#067647}} .badge-draft,.badge-pending{{background:#fef0c7;color:#93370d}} .badge-needs_work{{background:#fef0c7;color:#93370d}} .badge-blocked,.badge-failed{{background:#fee4e2;color:#b42318}} .badge-manual{{background:#e0eaff;color:#0b3b8c}}
.stats{{display:grid;grid-template-columns:repeat(4,1fr);gap:12px}} .stat{{background:#fff;border:1px solid var(--line);border-radius:12px;padding:16px}} .stat strong{{display:block;font-size:28px;letter-spacing:-.03em}} .stat span{{color:var(--muted);font-size:13px}}
table{{width:100%;border-collapse:collapse;font-size:14px}} th,td{{text-align:left;border-bottom:1px solid #eef2f7;padding:9px 8px;vertical-align:top}} th{{color:#475467;font-size:12px;text-transform:uppercase;letter-spacing:.04em;background:#f8fafc}} .table-wrap{{overflow:auto;border:1px solid var(--line);border-radius:10px}}
label{{display:block;margin:14px 0 0;font-weight:650;font-size:14px}} input,textarea,select{{display:block;width:100%;margin-top:5px;padding:10px 11px;border:1px solid #c7d2e0;border-radius:8px;font:inherit;background:#fff}} textarea{{min-height:88px;resize:vertical}}
.hint{{font-size:12px;color:var(--muted);margin-top:4px}} .notice{{background:#eff8ff;border-left:4px solid var(--brand);padding:11px 13px;border-radius:6px;margin:12px 0;color:#194185}}
.warn{{background:#fffaeb;border-left:4px solid #f79009;padding:11px 13px;border-radius:6px;margin:12px 0;color:#93370d}} .danger{{background:#fef3f2;border-left:4px solid #d92d20;padding:11px 13px;border-radius:6px;margin:12px 0;color:#b42318}}
pre{{white-space:pre-wrap;word-break:break-word;background:#101828;color:#e6edf7;padding:14px;border-radius:9px;overflow:auto;font-size:13px}}
pre.sql{{background:#0b1220;color:#d6e4ff}} .kbd{{border:1px solid #c7d2e0;border-bottom-width:2px;border-radius:5px;padding:1px 5px;font-size:12px;background:#fff}}
.list{{list-style:none;padding:0;margin:0}} .list li{{padding:11px 0;border-bottom:1px solid #eef2f7;display:flex;justify-content:space-between;gap:12px;align-items:center}} .list li:last-child{{border-bottom:0}}
.actions{{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin-top:12px}} .actions form{{margin:0}}
.meta{{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin:8px 0}} .meta div{{background:#f8fafc;border:1px solid #eef2f7;border-radius:9px;padding:10px}} .meta span{{display:block;font-size:12px;color:var(--muted)}}
.pill{{display:inline-block;background:#eef4ff;color:#1849a9;border-radius:999px;padding:3px 9px;font-size:12px;margin:2px 4px 2px 0}}
@media(max-width:860px){{.grid,.two,.stats,.meta{{grid-template-columns:1fr}} .top{{align-items:flex-start;padding:12px 0;flex-direction:column}} nav{{width:100%}} .hero{{padding:30px 22px}} h1{{font-size:28px}}}}
</style></head><body><header><div class="site top"><div class="brand">Query <span>Loom</span></div><nav>{nav}</nav></div></header>
<main class="site">{body}<footer class="small muted" style="margin-top:30px">模型起草 · 只读执行 · 程序守边界 · 用户逐次确认 · 作者 shiyi</footer></main></body></html>'''


def status_badge(status: str) -> str:
    return badge(status)


def index_page() -> str:
    return layout(
        "把业务问题变成可复核的查询",
        f'''
<section class="hero"><h1>把业务问题变成<br>可复核的只读查询</h1>
<p>{esc(domain.TAGLINE)}</p>
<a class="button" href="/app/tasks/new">开始一次分析</a><a class="button ghost" href="/app">进入工作台</a></section>
<div class="grid">
<div class="card"><h2>模型起草</h2><p class="muted">模型读取表结构，把自然语言问题转成 SQL。未配置模型时明确不可用，不用规则冒充。</p></div>
<div class="card"><h2>只读执行</h2><p class="muted">程序做 SELECT/WITH、单语句、目录与超时校验，最多返回 200 行；任何写操作被拒绝。</p></div>
<div class="card"><h2>判断与解释</h2><p class="muted">模型判断结果是否回答业务问题，再用业务语言解释；判断为可用后才能导出分析包。</p></div>
</div>''',
        "home",
    )


def dashboard_page(store) -> str:
    data = store.dashboard()
    records = store.list(domain.KIND)[:6]
    items = "".join(
        f'<li><div><a href="/app/tasks/{esc(item["id"])}">{esc(item["result"].get("title") or item["result"].get("question") or item["id"])}</a>'
        f'<div class="small muted">{esc(item["result"].get("database", ""))} · {esc(item["result"].get("question", "手工查询"))}</div></div>'
        f'{badge(item["result"].get("status", "unknown"))}</li>'
        for item in records
    ) or "<li><span class='muted'>暂无任务，先创建一次模型分析。</span></li>"
    return layout(
        "工作台",
        f'''
<h1>工作台</h1><p class="lead">模型是主路径：问题 → 模型 SQL → 只读执行 → 模型判断 → 解释/导出。</p>
<div class="stats"><div class="stat"><strong>{data["records"]}</strong><span>分析任务</span></div>
<div class="stat"><strong>{data["counts"].get("reviewed", 0)}</strong><span>可交付结果</span></div>
<div class="stat"><strong>{data["runs"].get("succeeded", 0)}</strong><span>模型运行成功</span></div>
<div class="stat"><strong>{data["pending"].get("pending", 0)}</strong><span>待确认请求</span></div></div>
<div class="two"><div class="card"><h2>最近任务</h2><ul class="list">{items}</ul>
<div class="actions"><a class="button" href="/app/tasks/new">新建模型分析</a><a class="button ghost" href="/app/tasks">查看全部任务</a></div></div>
<div class="card"><h2>当前规则</h2><p class="small">模型生成的 SQL 必须通过程序校验；执行使用只读连接，2 秒超时，默认最多 50 行。</p>
<p class="small">手工 SQL 可作为明确标注的备用入口，但不参与模型判断，也不能导出为 AI 分析包。</p>
<p class="small">每次模型调用都要在确认页核对端点、模型与输入后再发送。</p></div></div>''',
        "app",
    )


def tasks_page(store) -> str:
    records = store.list(domain.KIND)
    rows = "".join(
        f'<tr><td><a href="/app/tasks/{esc(item["id"])}">{esc(item["result"].get("title") or item["id"])}</a></td>'
        f'<td>{esc(item["result"].get("database", ""))}</td><td>{esc(item["result"].get("question", "手工 SQL"))[:60]}</td>'
        f'<td>{badge(item["result"].get("status", "unknown"))}</td><td>{esc(item["result"].get("row_count", 0))}</td>'
        f'<td class="small muted">{esc(item["created_at"])}</td></tr>'
        for item in records
    ) or '<tr><td colspan="6" class="muted">暂无任务。</td></tr>'
    return layout(
        "任务",
        f'''<h1>分析任务</h1><p class="lead">模型生成、只读执行、判断和解释都绑定在同一个可回查任务上。</p>
<div class="card"><div class="actions"><a class="button" href="/app/tasks/new">新建模型分析</a></div>
<div class="table-wrap"><table><thead><tr><th>任务</th><th>数据库</th><th>问题 / SQL</th><th>状态</th><th>行数</th><th>创建时间</th></tr></thead><tbody>{rows}</tbody></table></div></div>''',
        "tasks",
    )


def new_task_page() -> str:
    return layout(
        "新建分析",
        f'''<h1>新建分析</h1><p class="lead">默认走模型：你描述业务问题，模型根据真实表结构起草 SQL。手工 SQL 仅作为明确标注的备用入口。</p>
<div class="two"><div class="card"><h2>模型分析</h2>
<div class="notice">这是核心路径。点击生成后会先进入确认页，展示将发送的数据库结构与问题，确认后才调用模型。</div>
<form method="post" action="/app/tasks/create">
<label for="database">模型数据库</label><input id="database" name="database" placeholder="demo.db" required>
<div class="hint">相对路径位于 QUERY_ROOT，默认 data/query-root；必须是已存在的 .db/.sqlite 文件。</div>
<label for="question">分析问题</label><textarea id="question" name="question" placeholder="例如：按订单状态统计数量和金额，并按金额降序" required></textarea>
<label for="max_rows">最多返回行数</label><input id="max_rows" name="max_rows" type="number" min="1" max="200" value="50">
<button class="button" type="submit">保存草稿并继续</button></form></div>
<div class="card"><h2>手工 SQL</h2><div class="warn">手工 SQL 不经过模型，状态标记为“手工查询”，不参与模型判断，也不能导出 AI 分析包。</div>
<form method="post" action="/app/tasks/manual">
<label for="manual_database">手工数据库路径</label><input id="manual_database" name="database" placeholder="demo.db" required>
<label for="manual_sql">手工 SQL</label><textarea id="manual_sql" name="sql" placeholder="SELECT * FROM orders LIMIT 10" required></textarea>
<label for="manual_max_rows">手工最多行数</label><input id="manual_max_rows" name="max_rows" type="number" min="1" max="200" value="50">
<button class="button ghost" type="submit">执行手工查询</button></form></div></div>''',
        "tasks",
    )


def result_table(result: dict[str, Any], limit: int = 50) -> str:
    columns = result.get("columns") or []
    rows = result.get("rows") or []
    if not columns:
        return '<p class="muted">还没有查询结果。</p>'
    head = "".join(f"<th>{esc(column)}</th>" for column in columns)
    body = "".join(
        "<tr>" + "".join(f"<td>{esc('NULL' if value is None else value)}</td>" for value in row) + "</tr>"
        for row in rows[:limit]
    )
    more = f'<p class="small muted">仅展示前 {limit} 行，完整结果见导出。</p>' if len(rows) > limit else ""
    return f'<div class="table-wrap"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>{more}'


def _action_button(record: dict[str, Any], capability: str, label: str, cls: str = "") -> str:
    return (
        f'<form method="post" action="/app/tasks/{esc(record["id"])}/ai/{esc(capability)}">'
        f'<button class="button {esc(cls)}" type="submit">{esc(label)}</button></form>'
    )


def task_page(record: dict[str, Any], runs: list[dict[str, Any]]) -> str:
    result = record["result"]
    status = result.get("status", "unknown")
    review = result.get("review") or {}
    explanation = result.get("explanation") or {}
    actions = []
    if status in {"draft", "needs_work", "generated", "reviewed"}:
        actions.append(_action_button(record, "generate", "重新生成查询" if result.get("sql") else "生成查询"))
    if result.get("model_generated") and status in {"generated", "needs_work"}:
        actions.append(_action_button(record, "judge", "判断结果"))
    if status not in {"draft"}:
        actions.append(_action_button(record, "explain", "解释结果", "ghost"))
        actions.append(_action_button(record, "observe", "观察数据库", "ghost"))
    if status == "reviewed" and result.get("model_generated"):
        actions.append(f'<a class="button ghost" href="/app/tasks/{esc(record["id"])}/export">导出分析包</a>')
    if not result.get("model_generated"):
        actions.append('<span class="pill">手工查询，不进入 AI 交付</span>')
    runs_html = "".join(
        f'<li><a href="/app/ai/runs/{esc(run["id"])}">{esc(run["capability"])}</a> {badge(run["status"])} '
        f'<span class="small muted">{esc(run["created_at"])}</span></li>'
        for run in runs
    ) or "<li class='muted'>暂无 AI 运行。</li>"
    review_html = ""
    if review:
        findings = "".join(f"<li>{esc(item.get('finding', item))}</li>" for item in review.get("findings", []))
        review_html = f'''<div class="card"><h2>模型判断</h2><p>{badge(review.get("verdict", "unknown"))} 风险：{esc(review.get("risk", ""))} · 置信度 {esc(review.get("confidence", ""))}</p>
<ul>{findings or "<li>无额外发现。</li>"}</ul><p class="small">{esc(review.get("next_action", ""))}</p></div>'''
    explanation_html = ""
    if explanation:
        citations = "".join(f"<li>{esc(item)}</li>" for item in explanation.get("citations", []))
        explanation_html = f'''<div class="card"><h2>{esc(explanation.get("title", "结果解释"))}</h2><p>{esc(explanation.get("body", ""))}</p>
<h3>依据</h3><ul>{citations or "<li>无逐条引用。</li>"}</ul></div>'''
    return layout(
        result.get("title") or "分析任务",
        f'''<p class="small"><a href="/app/tasks">← 返回任务列表</a></p><h1>{esc(result.get("title") or "分析任务")}</h1>
<p>{badge(status)} <span class="pill">{esc(result.get("database", ""))}</span> <span class="small muted">记录 {esc(record["id"])} · 版本 {esc(record["version"])}</span></p>
<div class="meta"><div><span>业务问题</span>{esc(result.get("question") or "手工 SQL")}</div><div><span>返回行数</span>{esc(result.get("row_count", 0))}{'（已截断）' if result.get("truncated") else ''}</div><div><span>生成模型</span>{esc(result.get("generated_by") or "—")}</div></div>
<div class="card"><h2>只读 SQL</h2><pre class="sql">{esc(result.get("sql") or "还没有 SQL")}</pre>
<h3>模型说明</h3><p>{esc(result.get("rationale") or "—")}</p>
{'<h3>假设</h3><ul>' + ''.join(f'<li>{esc(item)}</li>' for item in result.get("assumptions", [])) + '</ul>' if result.get("assumptions") else ''}
<div class="actions">{''.join(actions)}</div></div>
<div class="card"><h2>查询结果</h2>{result_table(result)}</div>
{review_html}{explanation_html}
<div class="card"><h2>AI 运行记录</h2><ul class="list">{runs_html}</ul></div>''',
        "tasks",
    )


def pending_page(pending: dict[str, Any]) -> str:
    preview = pending["preview"]
    history = pending.get("tool_history") or []
    history_html = ""
    if history:
        history_html = "<h3>已观察步骤</h3><ul>" + "".join(
            f"<li>{esc(step.get('tool'))}：{esc((step.get('result') or {}).get('summary', ''))}</li>" for step in history
        ) + "</ul>"
    return layout(
        "确认模型请求",
        f'''<h1>确认模型请求</h1><p class="lead">这是第 {esc(int(preview.get("step", 0)) + 1)} 步。发送前请核对目标端点、模型和将外发的输入。</p>
<div class="card"><div class="meta"><div><span>能力</span>{esc(preview.get("label", pending["capability"]))}</div><div><span>端点</span>{esc(preview.get("target", {}).get("base_url", ""))}</div><div><span>模型</span>{esc(preview.get("target", {}).get("model", ""))}</div>
<div><span>最大输出 tokens</span>{esc(preview.get("max_output_tokens", ""))}</div><div><span>超时</span>{esc(preview.get("timeout_seconds", ""))} 秒</div><div><span>输入字符</span>{esc(preview.get("input_chars", ""))}</div></div>
<div class="warn">点击确认后，下面的输入会发送到上述端点；不会发送本地 Key 文件。若配置或记录在确认前变化，请求会作废并返回 409。</div>
<h3>System</h3><pre>{esc(preview.get("system", ""))}</pre><h3>User</h3><pre>{esc(preview.get("user", ""))}</pre>{history_html}
<div class="actions"><form method="post" action="/app/ai/pending/{esc(pending["id"])}/confirm"><button class="button" type="submit">确认并发送</button></form>
<form method="post" action="/app/ai/pending/{esc(pending["id"])}/cancel"><button class="button ghost" type="submit">取消</button></form></div></div>''',
        "tasks",
    )


def run_page(run: dict[str, Any]) -> str:
    return layout(
        "AI 运行",
        f'''<p class="small"><a href="/app/tasks/{esc(run["record_id"])}">← 返回任务</a></p><h1>AI 运行 {esc(run["id"])}</h1>
<p>{badge(run["status"])} <span class="pill">{esc(run["capability"])}</span></p>
<div class="meta"><div><span>请求模型</span>{esc(run.get("requested_model") or run.get("model"))}</div><div><span>实际模型</span>{esc(run.get("actual_model") or run.get("model"))}</div><div><span>耗时</span>{esc(run.get("latency_ms", 0))} ms</div>
<div><span>输入 tokens</span>{esc(run.get("input_tokens", 0))}</div><div><span>输出 tokens</span>{esc(run.get("output_tokens", 0))}</div><div><span>自动回退</span>{esc(run.get("used_fallback", False))}</div></div>
<div class="card"><h2>模型输出</h2><pre>{esc(json.dumps(run.get("output"), ensure_ascii=False, indent=2))}</pre>
{('<h3>错误</h3><div class="danger">' + esc(run.get("error")) + "</div>") if run.get("error") else ''}
<p class="small muted">输入摘要 {esc(run.get("input_digest", "")[:16])}… · 配置摘要 {esc(run.get("config_digest", "")[:16])}…</p></div>''',
        "ai",
    )


def ai_page(store) -> str:
    runs = store.list_runs()
    rows = "".join(
        f'<tr><td><a href="/app/ai/runs/{esc(run["id"])}">{esc(run["capability"])}</a></td><td>{badge(run["status"])}</td>'
        f'<td>{esc(run.get("actual_model") or run.get("model"))}</td><td>{esc(run.get("latency_ms"))} ms</td>'
        f'<td>{esc(run.get("input_tokens"))} / {esc(run.get("output_tokens"))}</td><td class="small muted">{esc(run["created_at"])}</td></tr>'
        for run in runs
    ) or '<tr><td colspan="6" class="muted">暂无模型运行。</td></tr>'
    return layout(
        "AI 记录",
        f'''<h1>AI 记录</h1><p class="lead">每次模型调用都记录请求模型、实际模型、耗时、tokens 和输出；失败不静默重试。</p>
<div class="card"><div class="table-wrap"><table><thead><tr><th>能力</th><th>状态</th><th>模型</th><th>耗时</th><th>输入 / 输出 tokens</th><th>时间</th></tr></thead><tbody>{rows}</tbody></table></div></div>''',
        "ai",
    )


def settings_page(settings: dict[str, Any], message: str = "") -> str:
    notice = f'<div class="notice">{esc(message)}</div>' if message else ""
    state = (
        f'<div class="notice">已配置 Key，指纹 {esc(settings.get("key_fingerprint", ""))}。模型是唯一主路径。</div>'
        if settings.get("has_key")
        else '<div class="danger">尚未配置 Key。模型生成、判断、解释、观察均不可用；手工 SQL 仍可使用但不计为 AI 分析。</div>'
    )
    return layout(
        "模型设置",
        f'''<h1>模型设置</h1><p class="lead">Query Loom 不提供“本地规则冒充模型”的模式。运行时核心任务必须调用你配置的 OpenAI 兼容端点。</p>
{state}{notice}<div class="card"><form method="post" action="/app/settings/ai">
<label for="base_url">Base URL</label><input id="base_url" name="base_url" value="{esc(settings.get("base_url", ""))}" required>
<label for="model_name">模型名</label><input id="model_name" name="model_name" value="{esc(settings.get("model_name", ""))}" required>
<label for="api_key">API Key（留空保留现有）</label><input id="api_key" name="api_key" type="password" autocomplete="new-password" placeholder="sk-...">
<label for="timeout_seconds">超时秒数</label><input id="timeout_seconds" name="timeout_seconds" type="number" min="5" max="60" value="{esc(settings.get("timeout_seconds", "20"))}">
<label for="max_output_tokens">最大输出 tokens</label><input id="max_output_tokens" name="max_output_tokens" type="number" min="100" max="4000" value="{esc(settings.get("max_output_tokens", "900"))}">
<label for="daily_limit">每日模型调用上限</label><input id="daily_limit" name="daily_limit" type="number" min="1" max="200" value="{esc(settings.get("daily_limit", "50"))}">
<button class="button" type="submit">保存设置</button></form>
<form method="post" action="/app/settings/ai/clear"><button class="button danger" type="submit">清除 Key</button></form></div>
<div class="card"><h2>安全边界</h2><p class="small">Key 使用 AES-GCM 加密存储在数据库同目录的本地密钥文件中，页面与导出只显示指纹。模型请求不携带数据库文件，只携带确认页展示的结构、问题与最多 20 行样例。</p></div>''',
        "settings",
    )


def help_page() -> str:
    return layout(
        "帮助",
        '''<h1>帮助</h1><p class="lead">Query Loom 的边界是“模型起草、程序守边界、用户确认”。</p>
<div class="card"><h2>状态</h2><ul><li>草稿：只保存问题和数据库，不执行查询。</li><li>已执行：模型生成 SQL，程序只读执行并保存列/行。</li><li>可交付：模型判断 usable，可以解释和导出分析包。</li><li>需修改 / 已阻断：模型判断不通过，可重新生成或调整问题。</li><li>手工查询：用户直接提交 SQL，明确标注，不参与 AI 判断。</li></ul></div>
<div class="card"><h2>硬约束</h2><ul><li>只允许 SELECT/WITH 单条语句，禁止注释、分号和写操作。</li><li>数据库必须位于 QUERY_ROOT；使用只读连接、2 秒超时、最多 200 行。</li><li>每次模型调用先预览端点、模型、输入，确认后才外发。</li><li>模型不可用、超时、返回非法 JSON 或非法 SQL 时显示真实失败，不伪造成功。</li><li>配置或记录在确认前变化会返回 409，原请求作废。</li></ul></div>
<div class="card"><h2>快速开始</h2><p>1. 在设置中填写 OpenAI 兼容端点和 Key。2. 新建分析，选择 QUERY_ROOT 内的 SQLite 数据库并描述问题。3. 在确认页核对输入后生成。4. 查看结果，运行模型判断。5. 判断可用后解释并导出分析包。</p><p class="small muted">CLI：<span class="kbd">python -m app.cli demo</span> / <span class="kbd">python -m app.cli serve --port 8080</span></p></div>''',
        "help",
    )


def error_page(message: str, status: int = 400) -> str:
    return layout(
        "请求未完成",
        f'''<div class="card"><h2>请求未完成</h2><div class="danger">{esc(message)}</div><p class="small muted">HTTP {status}</p>
<div class="actions"><a class="button" href="/app">返回工作台</a><a class="button ghost" href="javascript:history.back()">返回上一页</a></div></div>''',
        "",
    )
