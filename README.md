# Query Loom

把业务问题交给模型起草只读 SQL，执行、判断、解释并留下可复核证据。

## 核心路径

1. 新建分析：选择 `QUERY_ROOT` 内的 SQLite 数据库，描述业务问题。
2. 模型 `generate`：读取真实表结构，生成一条 SELECT/WITH 查询与说明。
3. 程序校验并只读执行：拒绝写操作、多语句、注释、系统表、目录越界；2 秒超时，最多 200 行。
4. 模型 `judge`：判断查询是否回答问题、结果是否异常；`usable` 后才标记为可交付。
5. 模型 `explain`：用业务语言解释结果；`observe`：最多 4 步查看表、字段、样例并校验 SQL。
6. 只有模型生成且判断可用的任务才能导出分析包。

手工 SQL 是明确标注的备用入口，状态为 `manual`，不参与模型判断，也不能导出为 AI 分析包。未配置 BYOK 时，模型能力明确显示不可用，不用规则冒充模型。

## 本地运行

```bash
python -m pip install -e .
python -m app.cli demo
python -m app.cli serve --port 8080
```

浏览器打开 `http://127.0.0.1:8080`。示例数据库位于 `data/query-root/demo.db`；`QUERY_ROOT` 可配置，默认 `data/query-root`。应用数据库默认 `data/app.db`，可用 `APP_DB` 或 `--db` 指定。

## 配置模型

在“设置”中填写 OpenAI 兼容 `Base URL`、模型名与 API Key。Key 使用 AES-GCM 加密存储在应用数据库同目录的 `.query-loom-key`，页面与导出只显示指纹。模型请求只发送确认页展示的表结构、问题与最多 20 行样例，不发送数据库文件或 Key 文件。

## 状态与边界

- 状态：`draft → generated → reviewed`；判断不通过为 `needs_work / blocked`；手工 SQL 为 `manual`。
- 每次模型调用先预览端点、模型、system/user 输入和输出上限，确认后才发送。
- 配置或记录在确认前变化返回 409，原请求作废；不自动重试、不静默换模型。
- 失败、超时、非法 JSON 或非法 SQL 会记录真实错误，不伪造模型成功。

## 测试

```bash
python -m pytest -q
```

CI 还包含 ruff、Python 3.10/3.12、wheel 与 Playwright 合成模型 UI 证据；证据只代表集成行为，不代表真实模型质量。

## 作者

shiyi · GitHub @wushiyi105-jpg
