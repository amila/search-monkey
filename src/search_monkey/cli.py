"""Command line entry point."""

import argparse
import json
import shlex
import shutil
import sqlite3
import sys
from contextlib import nullcontext
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from . import agent, evaluate, store, tools, tracking
from .config import KEY_VARIABLES, MEMORY_DB, PROVIDERS, Settings, load_settings
from .ingest import format_report, ingest, load_from_markdown, summarise
from .llm import LLMError, build_llm
from .server import locks
from .server.agent_config import AgentConfig, ConfigError, load_agent
from .server.new_agent import DOCUMENTS, MODELS, create_agent

NEW_HELP = """\
Create an agent: a folder that holds its settings (agent.yaml) and its API keys (.env).
The folder gets the agent's name, unless you choose another with --folder."""
NEW_EXAMPLES = """\
examples:
  search-monkey new finance
      an agent called finance, in a new folder called finance, using a model on
      this machine

  search-monkey new finance --documents ~/reports --provider gemini
      the same, answering from the files in ~/reports with Google Gemini

  search-monkey new "HR policies" --folder ~/agents/hr
      an agent called HR policies, in the folder ~/agents/hr

then edit agent.yaml in the new folder, and start the agent by its folder:
  search-monkey serve finance"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="search-monkey", description="Question answering over documents")
    commands = parser.add_subparsers(dest="command", required=True)
    new_parser = commands.add_parser(
        "new", help="create an agent: a folder with a sample agent.yaml, ready to edit",
        description=NEW_HELP, epilog=NEW_EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    new_parser.add_argument(
        "name", help="what to call the agent, on its web page and to AI tools"
    )
    new_parser.add_argument(
        "--folder", type=Path, metavar="DIR",
        help="the folder to create for the agent (default: the agent's name, in the "
        "current folder)"
    )
    new_parser.add_argument(
        "--documents", type=Path, metavar="DIR",
        help="a folder you already have, with the files to answer from; they are only read "
        "(default: an empty documents folder inside the agent's, for you to fill)"
    )
    new_parser.add_argument(
        "--provider", choices=PROVIDERS, default="ollama",
        help="who runs the model: ollama is this machine, the others are hosted and need "
        "an API key (default: ollama)"
    )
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
    serve_parser = commands.add_parser("serve", help="run an agent as a REST and MCP service")
    serve_parser.add_argument("agent", type=Path, metavar="folder", help="the agent's folder, with its agent.yaml")
    docs_parser = commands.add_parser("docs", help="list indexed documents and their ids")
    for command in (ingest_parser, ask_parser, search_parser, docs_parser):
        command.add_argument(
            "--agent", type=Path, metavar="FOLDER",
            help="use the agent in this folder instead of the .env settings"
        )
    args = parser.parse_args(argv)

    if args.command == "new":
        return _new(args)

    agent_file = getattr(args, "agent", None)
    try:
        config = load_agent(agent_file) if agent_file else None
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    settings = config.settings if config else load_settings()
    try:
        store.check_fts5()
    except store.FTS5Missing as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.command == "serve":
        return _serve(config)

    conn = store.connect(settings.db_path)
    try:
        if settings.db_path == MEMORY_DB:
            load_from_markdown(conn, settings.markdown_dir)

        if args.command == "ingest":
            settings = replace(settings, ocr=args.ocr or settings.ocr)
            summaries = not args.no_summaries and (config is None or config.summaries)
            with locks.workspace(config.workspace) if config else nullcontext():
                return _ingest(conn, settings, args.force, summaries)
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
    except (FileNotFoundError, tools.ToolError, LLMError, locks.Busy) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    finally:
        conn.close()


def _new(args: argparse.Namespace) -> int:
    try:
        path = create_agent(args.name, args.folder, args.provider, args.documents)
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    folder = path.parent
    program = sys.argv[0]
    if Path(program).name != "search-monkey" or program == shutil.which("search-monkey"):
        program = "search-monkey"  # it is on the PATH
    steps = []
    if not args.documents:
        steps.append(f"Put your documents in {folder / DOCUMENTS}")
    if variable := KEY_VARIABLES.get(args.provider):
        steps.append(f"Put your key after {variable}= in {folder / '.env'}")
    else:
        steps.append(f"Get the model: ollama pull {MODELS[args.provider]}")
    edit = "the model, description and meta_prompt" if args.provider == "openai" else (
        "the description and meta_prompt")
    steps.append(f"Edit {edit} in {path}")
    steps.append(f"Start it: {shlex.join([program, 'serve', str(args.folder or args.name.strip())])}")
    print(f"Created the agent {args.name.strip()} in {folder}\n\nNext:")
    for number, step in enumerate(steps, start=1):
        print(f"  {number}. {step}")
    return 0


def _serve(config: AgentConfig) -> int:
    try:
        # Imported here so that the other commands do without the web packages.
        from .server import app
    except ImportError as exc:
        print(f"error: {exc}; install the 'serve' extra (see the README)", file=sys.stderr)
        return 2
    try:
        return app.serve(config)
    except (LLMError, ConfigError, locks.Busy, app.PortBusy) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


def _progress(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def _ask(conn: sqlite3.Connection, settings: Settings, question: str) -> int:
    if not tools.list_docs(conn):
        print("error: nothing is indexed yet; run search-monkey ingest", file=sys.stderr)
        return 2
    answer = agent.ask(conn, build_llm(settings), question, settings)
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
    results = evaluate.run(conn, build_llm(settings), settings, questions, out_dir, _progress)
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
    if settings.sources:  # an agent: take turns with other agents on this machine
        from .server.ingest_worker import LazyConverter

        extract = LazyConverter(
            settings.ocr,
            waiting=lambda: _progress("waiting for another agent to finish converting"),
            ready=lambda: None,
        )
    else:
        from .extract import DoclingExtractor

        extract = DoclingExtractor(ocr=settings.ocr)

    report = ingest(
        conn,
        settings,
        extract,
        force=force,
        progress=_progress,
    )
    print(format_report(report))
    if summaries:
        for path, reason in summarise(conn, settings, build_llm(settings), _progress).items():
            print(f"no summary for {path}: {reason}", file=sys.stderr)
    return 1 if report.failed else 0


if __name__ == "__main__":
    sys.exit(main())
