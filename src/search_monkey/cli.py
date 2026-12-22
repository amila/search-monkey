"""Command line entry point."""

import argparse
import json
import sqlite3
import sys
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from . import agent, evaluate, store, tools, tracking
from .config import MEMORY_DB, Settings, load_settings
from .ingest import format_report, ingest, load_from_markdown, summarise
from .llm import LLM, GeminiLLM, LLMError, OllamaLLM


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="search-monkey", description="Question answering over documents")
    commands = parser.add_subparsers(dest="command", required=True)
    ingest_parser = commands.add_parser("ingest", help="convert and index new or changed files")
    ingest_parser.add_argument("--force", action="store_true", help="convert every file again")
    ingest_parser.add_argument("--ocr", action="store_true", help="run OCR on scanned pages")
    ingest_parser.add_argument(
        "--no-summaries", action="store_true", help="skip the catalogue entries"
    )
    ask_parser = commands.add_parser("ask", help="answer a question with page citations")
    ask_parser.add_argument("question")
    eval_parser = commands.add_parser("eval", help="run and score the test questions")
    eval_parser.add_argument("--sample", type=int, help="a repeatable mix of this many")
    eval_parser.add_argument("--ids", help="only these question ids, separated by commas")
    eval_parser.add_argument("--name", help="what this experiment tries, for MLflow")
    eval_parser.add_argument("--resume", type=Path, help="continue the run in this folder")
    eval_parser.add_argument("--no-mlflow", action="store_true", help="do not track the run")
    search_parser = commands.add_parser("search", help="show the best matching pages")
    search_parser.add_argument("query")
    search_parser.add_argument("--doc", type=int, help="only search the document with this id")
    search_parser.add_argument("--limit", type=int, default=10)
    commands.add_parser("docs", help="list indexed documents and their ids")
    args = parser.parse_args(argv)

    settings = load_settings()
    try:
        store.check_fts5()
    except store.FTS5Missing as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    conn = store.connect(settings.db_path)
    try:
        if settings.db_path == MEMORY_DB:
            load_from_markdown(conn, settings.markdown_dir)

        if args.command == "ingest":
            settings = replace(settings, ocr=args.ocr)
            return _ingest(conn, settings, args.force, not args.no_summaries)
        if args.command == "ask":
            return _ask(conn, settings, args.question)
        if args.command == "eval":
            return _eval(conn, settings, args)
        if args.command == "docs":
            print(tools.run_tool(conn, "list_docs", {}).text)
            return 0
        hits = tools.search(conn, args.query, args.doc, args.limit)
        print(tools.format_hits(hits) or "no matches")
        return 0
    except (FileNotFoundError, tools.ToolError, LLMError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    finally:
        conn.close()


def _llm(settings: Settings) -> LLM:
    if settings.provider == "gemini":
        if not settings.gemini_api_key:
            raise LLMError("GEMINI_API_KEY is empty; add it to the .env file")
        return GeminiLLM(settings.model, settings.gemini_api_key, rpm=settings.gemini_rpm)
    if settings.provider != "ollama":
        raise LLMError(f"Unknown SEARCH_MONKEY_PROVIDER: {settings.provider}")
    return OllamaLLM(settings.model, settings.llm_url, settings.num_ctx, settings.think)


def _progress(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def _ask(conn: sqlite3.Connection, settings: Settings, question: str) -> int:
    if not tools.list_docs(conn):
        print("error: nothing is indexed yet; run search-monkey ingest", file=sys.stderr)
        return 2
    answer = agent.ask(conn, _llm(settings), question, settings)
    print(answer.text)
    for flag in answer.flags:
        print(f"\nWARNING: {flag}")
    print(
        f"\n({len(answer.tool_calls)} tool calls, {len(answer.pages_read)} pages read, "
        f"{answer.prompt_tokens + answer.completion_tokens} tokens, {answer.seconds:.0f} s)",
        file=sys.stderr,
    )
    return 0


def _eval(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    documents = store.list_documents(conn)
    indexed = {row["path"] for row in documents}
    everything = evaluate.load_questions(settings.questions_path)
    questions = [q for q in everything if all(s["path"] in indexed for s in q["sources"])]
    if skipped := len(everything) - len(questions):
        _progress(f"leaving out {skipped} questions whose documents are not indexed yet")
    if args.ids:
        wanted = args.ids.split(",")
        questions = [q for q in questions if q["id"] in wanted]
    if args.sample is not None:
        questions = evaluate.sample(questions, max(args.sample, 0))
    if not documents or not questions:
        print("error: no questions can be run; check search-monkey docs and --ids", file=sys.stderr)
        return 2

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = args.resume or settings.data_dir / "eval" / stamp
    params = tracking.parameters(
        settings,
        settings.questions_path,
        list(store.document_hashes(conn).values()),
        [q["id"] for q in questions],
    )
    _progress(f"{len(questions)} questions; results in {out_dir}")
    results = evaluate.run(conn, _llm(settings), settings, questions, out_dir, _progress)
    summary = evaluate.summarise_results(results)
    print(evaluate.format_summary(summary))

    (out_dir / "params.json").write_text(json.dumps(params, indent=2), encoding="utf-8")
    if not args.no_mlflow:
        files = [out_dir / "results.jsonl", out_dir / "summary.json"]
        try:
            tracking.log_run(settings.data_dir, args.name or out_dir.name, params, summary, files)
        except ImportError:
            _progress("MLflow is not installed, so the run is only saved as files")
        except Exception as exc:  # the scores are already saved; tracking is extra
            _progress(f"MLflow tracking failed: {exc}")
    return 0


def _ingest(conn: sqlite3.Connection, settings: Settings, force: bool, summaries: bool) -> int:
    # Imported here because loading Docling is slow.
    from .extract import DoclingExtractor

    report = ingest(
        conn,
        settings,
        DoclingExtractor(ocr=settings.ocr),
        force=force,
        progress=_progress,
    )
    print(format_report(report))
    if summaries:
        for path, reason in summarise(conn, settings, _llm(settings), _progress).items():
            print(f"no summary for {path}: {reason}", file=sys.stderr)
    return 1 if report.failed else 0


if __name__ == "__main__":
    sys.exit(main())
