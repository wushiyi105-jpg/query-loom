# Query Loom

Model-authored, read-only SQLite analysis with reviewable evidence.

## Core path

1. Create an analysis with a database inside `QUERY_ROOT` and a business question.
2. The model generates one SELECT/WITH query from the real schema.
3. The program validates and executes it through a read-only connection: no writes, multiple statements, comments, system tables or path escapes; 2 second timeout and at most 200 rows.
4. The model judges whether the result answers the question. Only `usable` results become reviewable.
5. The model explains the result and can inspect tables/columns/samples in at most four confirmed steps.
6. Only model-generated, reviewed tasks can export an analysis package.

Manual SQL is a clearly labelled fallback. It is not judged by the model and cannot be exported as an AI analysis. Without BYOK configuration, model capabilities report unavailable instead of faking success.

## Run

```bash
python -m pip install -e .
python -m app.cli demo
python -m app.cli serve --port 8080
```

Open `http://127.0.0.1:8080`. The demo database lives at `data/query-root/demo.db`. `QUERY_ROOT` defaults to `data/query-root`; `APP_DB` defaults to `data/app.db`.

## Author

shiyi · GitHub @wushiyi105-jpg
