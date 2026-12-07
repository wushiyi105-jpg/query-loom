"""Command line entry points for Query Loom."""

from __future__ import annotations

import argparse
import json

from . import VERSION, domain
from .store import Store


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=domain.TITLE)
    parser.add_argument("--db", default=None)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("demo", help="run the built-in model-shaped end-to-end demo")
    sub.add_parser("list", help="list saved analysis tasks")
    serve = sub.add_parser("serve", help="start the local workbench")
    serve.add_argument("--port", type=int, default=8080)
    args = parser.parse_args(argv)

    if args.command == "demo":
        print(json.dumps({"version": VERSION, **domain.demo()}, ensure_ascii=False, indent=2))
        return
    if args.command == "list":
        store = Store(args.db)
        print(json.dumps(store.list(domain.KIND), ensure_ascii=False, indent=2))
        return
    from .server import main as serve_main
    serve_main(["--port", str(args.port)] + (["--db", args.db] if args.db else []))


if __name__ == "__main__":
    main()
