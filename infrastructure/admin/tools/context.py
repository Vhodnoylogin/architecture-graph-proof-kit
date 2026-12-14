"""Task context and knowledge freshness.
Tags: архитектура, знание, токены

    python context.py pack "question" --goal goal --limit 6
    python context.py freshness [path.md]
    python context.py attest path.md --source path.py --actor chat --evidence "verification" [--common]
    python context.py obligations [--id obligation-id]

The transport budget counts JSON characters; an optional token cap requires an explicit encoding.
Mandatory decisions and maps are never truncated.
attest records a completed check; it does not execute commands from evidence.
"""
from __future__ import annotations
import argparse
from contextlib import closing, redirect_stdout
import io
import json
import sqlite3
import sys

import ledger
from paths import P
import context_packet
import knowledge_freshness as freshness
import requirements_graph
import schema


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    pack = subs.add_parser("pack")
    pack.add_argument("query")
    pack.add_argument("--goal")
    pack.add_argument("--max-chars", type=int, default=context_packet.DEFAULT_MAX_CHARS,
                      help="serialized JSON character cap (default: %(default)s)")
    pack.add_argument('--max-tokens', type=int, help='additional serialized JSON token cap')
    pack.add_argument('--tokenizer', help='explicit tiktoken encoding name; requires optional tiktoken')
    pack.add_argument("--limit", type=int, default=6)
    pack.add_argument('--mandatory-only', action='store_true', help='skip optional discovery and report its omission')
    pack.add_argument('--excerpt-chars', type=int, default=2800)
    pack.add_argument('--full-sections', action='store_true')
    check = subs.add_parser("freshness")
    check.add_argument("path", nargs="?")
    obligations = subs.add_parser("obligations", help="report requirements and evidence input freshness")
    obligations.add_argument("--id", help="select one obligation by ID")
    attest = subs.add_parser("attest")
    attest.add_argument("path")
    attest.add_argument("--source", action="append", required=True)
    attest.add_argument("--actor", required=True)
    attest.add_argument("--evidence", action="append", required=True)
    attest.add_argument("--common", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.command == "attest":
            result = freshness.attest(P.repo, P.project_id, args.path, args.source, at=ledger.now(),
                                      actor=args.actor, evidence=args.evidence, common=args.common)
        elif args.command == "freshness":
            checks = freshness.records(P.repo, P.project_id)
            names = [args.path] if args.path else sorted(checks)
            result = [freshness.check(P.repo, P.project_id, name, checks) for name in names]
        elif args.command == "obligations":
            result = requirements_graph.report(P.repo, P.project_id, args.id)
        else:
            if args.max_tokens is not None and not args.tokenizer:
                raise ValueError('--max-tokens requires an explicit --tokenizer encoding')
            if args.tokenizer and args.max_tokens is None:
                raise ValueError('--tokenizer requires --max-tokens')
            counter = context_packet.exact_token_counter(args.tokenizer) if args.tokenizer else None
            from dolt_project import ProjectStore, descriptor, direct
            dump_dir = P.index / "db-text"
            direct_search = direct(P.repo_project)
            if descriptor(P.repo_project):
                ProjectStore(P.repo, P.project_id).require_readable()
                dump_dir = None
            else:
                schema.validate_dump(dump_dir/"meta_schema.jsonl")
                old_decisions = dump_dir / "decisions.jsonl"
                if not P.db.exists() and old_decisions.is_file() and old_decisions.read_text(encoding="utf-8-sig").strip():
                    raise ValueError("local database not restored: run db-export.py --restore first; an empty database is not complete context")
            if not args.mandatory_only:
                with redirect_stdout(io.StringIO()):
                    ledger.fresh_catalog()
            with closing(ledger.connect()) as con:
                result = context_packet.build(P.repo, P.project_id, con, P.index_data/"search.db", args.query,
                                              goal=args.goal, max_chars=args.max_chars, limit=args.limit,
                                              dump_dir=dump_dir, excerpt_chars=args.excerpt_chars, full_sections=args.full_sections,
                                              max_tokens=args.max_tokens, tokenizer=args.tokenizer, token_counter=counter,
                                              direct_search=direct_search, mandatory_only=args.mandatory_only)
            print(context_packet.render(result))
            return 0 if result["complete"] else 3
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (ValueError, RuntimeError, OSError, sqlite3.Error) as error:
        print(json.dumps({"complete": False, "error": str(error)}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
