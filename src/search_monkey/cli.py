"""Command line entry point."""

import argparse
import json
import shlex
import shutil
import sys
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path

from . import agent, evaluate, meaning, recipes, store, tools, tracking
from .config import CHUNKS, EMBEDDING_MODELS, KEY_VARIABLES, PROVIDERS, SEARCHES, Settings, load_settings
from .extract import extract
from .ingest import format_report, ingest, read_pictures, summarise
from .llm import LLMError, build_embedder, build_llm, build_vision_llm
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
    parser = argparse.ArgumentParser(prog="search-monkey", description="Build and run knowledge agents from your own documents")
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
    new_parser.add_argument(
        "--search", choices=SEARCHES,
        help="how it finds pages: by the words on them, good for names, codes and exact terms, or by "
        "meaning, good for questions in everyday language, which needs an embedding model too "
        "(default: it asks, or words in a script)"
    )
    new_parser.add_argument(
        "--chunks", choices=CHUNKS, default="passages",
        help="for search by meaning, how pages are cut up: in passages of about 1,200 characters, in whole "
        "sentences up to that size, not at all, or in a way that a model works out for your documents "
        "(default: passages)"
    )
    ingest_parser = commands.add_parser("ingest", help="read and index new or changed documents")
    ingest_parser.add_argument("--force", action="store_true", help="read every file again")
    ingest_parser.add_argument(
        "--no-summaries", action="store_true", help="skip the catalogue entries"
    )
    ingest_parser.add_argument(
        "--no-figures", action="store_true",
        help="skip reading pictures, which needs a vision model in the settings"
    )
    ask_parser = commands.add_parser("ask", help="answer a question with page citations")
    ask_parser.add_argument("question")
    eval_parser = commands.add_parser("eval", help="run and score the test questions")
    eval_parser.add_argument("--sample", type=int, help="a repeatable mix of this many")
    eval_parser.add_argument("--ids", help="only these question ids, separated by commas")
    eval_parser.add_argument("--name", help="what this experiment tries, for MLflow")
    eval_parser.add_argument("--resume", type=Path, help="continue the run in this folder")
    eval_parser.add_argument("--no-mlflow", action="store_true", help="do not track the run")
    recipe_parser = commands.add_parser("recipe", help="run a recipe over indexed documents")
    recipe_parser.add_argument("folder", type=Path, help="folder with recipe.yaml and its skills")
    recipe_parser.add_argument(
        "-i", "--input", action="append", default=[], metavar="NAME=DOCUMENT",
        help="a document for one of the recipe's inputs, as listed by docs"
    )
    search_parser = commands.add_parser("search", help="show the best matching pages")
    search_parser.add_argument("query")
    search_parser.add_argument("--doc", type=int, help="only search the document with this id")
    search_parser.add_argument("--limit", type=int, default=10)
    search_parser.add_argument(
        "--exact", action="store_true", help="find the text exactly as written; * is any letters"
    )
    serve_parser = commands.add_parser("serve", help="run an agent as a REST and MCP service")
    serve_parser.add_argument("agent", type=Path, metavar="folder", help="the agent's folder, with its agent.yaml")
    app_parser = commands.add_parser(
        "app", help="run Search Monkey on this computer, for yourself, and open its page",
        description="Runs Search Monkey on this computer, for one person, without Docker or accounts, and opens its page "
        "in your browser. Your monkeys and documents stay in one folder, and are there again the next time.")
    app_parser.add_argument("--folder", type=Path, metavar="DIR", help="where to keep everything (default: the usual place for apps)")
    app_parser.add_argument("--window", action="store_true", help=argparse.SUPPRESS)  # how the Mac app starts it
    import_parser = commands.add_parser(
        "import", help="move an agent to a control plane, with its documents and history",
        description="Moves an agent to a control plane. The agent's folder is only read, and keys stay in it. "
        "Set MONKEY_TOKEN to an API token of the control plane with the role operator.",
    )
    import_parser.add_argument("agent", type=Path, metavar="folder", help="the agent's folder, with its agent.yaml")
    import_parser.add_argument("--to", required=True, metavar="URL", help="like https://monkeys.example.com")
    import_parser.add_argument("--provider", default="", help="the control plane's provider, if several fit")
    import_parser.add_argument(
        "--embedding-provider", default="", help="the same for search by meaning, if several fit")
    import_parser.add_argument(
        "--rerank-provider", default="", help="the same for a model that re-sorts the results, if several fit")
    import_parser.add_argument(
        "--server-folder", action="append", default=[], metavar="DATASOURCE=NAME",
        help="use this server folder for a datasource, instead of uploading its documents",
    )
    import_parser.add_argument("--start", action="store_true", help="start it when all is there")
    docs_parser = commands.add_parser("docs", help="list indexed documents and their ids")
    for command in (ingest_parser, ask_parser, recipe_parser, search_parser, docs_parser):
        command.add_argument(
            "--agent", type=Path, metavar="FOLDER",
            help="use the agent in this folder instead of the .env settings"
        )
    args = parser.parse_args(argv)

    if args.command == "new":
        return _new(args)
    if args.command == "import":
        from .control import import_agent

        return import_agent.run(args.agent, args.to, args.provider, args.server_folder, args.start,
                                args.embedding_provider, args.rerank_provider)

    if args.command == "app":
        try:
            from .control import desktop
        except ImportError as exc:
            print(f"error: {exc}; install the 'control' extra (see the README)", file=sys.stderr)
            return 2
        return desktop.in_window(args.folder) if args.window else desktop.run(args.folder)

    agent_file = getattr(args, "agent", None)
    try:
        config = load_agent(agent_file) if agent_file else None
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    settings = config.settings if config else load_settings()
    if args.command == "serve":
        return _serve(config)

    try:
        conn = store.connect(settings.index_path)
    except store.IndexUnusable as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    try:
        if args.command == "ingest":
            summaries = not args.no_summaries and (config is None or config.summaries)
            with locks.workspace(config.workspace) if config else nullcontext():
                return _ingest(conn, settings, args.force, summaries, not args.no_figures)
        if args.command == "ask":
            return _ask(conn, settings, args.question)
        if args.command == "recipe":
            return _recipe(conn, settings, args)
        if args.command == "eval":
            return _eval(conn, settings, args)
        if args.command == "docs":
            print(tools.run_tool(conn, "list_docs", {}).text)
            return 0
        by_meaning = meaning.build_search(settings)
        if by_meaning and not (by_meaning.words and args.exact):
            if args.exact and not by_meaning.words:
                raise tools.ToolError("--exact is for search by words, and this one searches by meaning")
            hits, remark = tools.search_meaning(conn, by_meaning, args.query, args.doc, args.limit)
        else:
            hits, remark = tools.search(conn, args.query, args.doc, args.limit, args.exact), ""
        print(tools.format_hits(hits) or "no matches")
        if remark:
            print(remark, file=sys.stderr)
        return 0
    except (FileNotFoundError, tools.ToolError, LLMError, locks.Busy, store.IndexBusy,
            store.IndexUnusable) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    finally:
        conn.close()


def _ask_search() -> str:
    """How the new agent finds pages. Only a person at a terminal is asked."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return "words"
    print("How should it search your documents?\n"
          "  1. By words: names, codes, figures and exact terms\n"
          "  2. By meaning: questions in everyday language, also when the documents use other words.\n"
          "     It needs an embedding model, and reading the documents takes longer")
    while True:
        try:
            given = input("1 or 2 [1]: ").strip().lower()
        except EOFError:
            return "words"
        if given in ("", "1", "words"):
            return "words"
        if given in ("2", "meaning"):
            return "meaning"


def _new(args: argparse.Namespace) -> int:
    try:
        search = args.search or _ask_search()
        path = create_agent(args.name, args.folder, args.provider, args.documents, search, args.chunks)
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
    if search != "words":
        steps.append(f"Get the embedding model: ollama pull {EMBEDDING_MODELS['ollama']}")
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
    except (LLMError, ConfigError, locks.Busy, app.PortBusy, store.IndexUnusable) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


def _progress(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def _ask(conn: store.Store, settings: Settings, question: str) -> int:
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


def _recipe(conn: store.Store, settings: Settings, args: argparse.Namespace) -> int:
    try:
        recipe = recipes.load(args.folder)
        given: dict = {}
        for name, _, value in (one.partition("=") for one in args.input):
            if recipe.inputs.get(name, {}).get("kind") == "documents":
                given.setdefault(name, []).append(value)
            else:
                given[name] = value
        findings = recipes.run(recipe, conn, build_llm(settings), given, settings.num_ctx, _progress)
    except recipes.RecipeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(recipes.report(recipe, findings))
    return 0


def _eval(conn: store.Store, settings: Settings, args: argparse.Namespace) -> int:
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


def _ingest(
    conn: store.Store, settings: Settings, force: bool, summaries: bool, pictures: bool
) -> int:
    report = ingest(conn, settings, extract, force=force, progress=_progress)
    print(format_report(report))
    unprepared = _prepare(conn, settings)
    if summaries:
        for path, reason in summarise(conn, settings, build_llm(settings), _progress).items():
            print(f"no summary for {path}: {reason}", file=sys.stderr)
    if pictures and settings.vision_model:
        llm = build_vision_llm(settings)
        for place, reason in read_pictures(conn, settings, llm, _progress).items():
            print(f"pictures not read in {place}: {reason}", file=sys.stderr)
        unprepared = _prepare(conn, settings)  # for the text that was added
    for path, reason in unprepared.items():
        print(f"not ready for search by meaning: {path}: {reason}", file=sys.stderr)
    return 1 if report.failed or unprepared else 0


def _prepare(conn: store.Store, settings: Settings) -> dict[str, str]:
    if settings.search == "words":
        return {}
    return meaning.prepare(conn, settings, build_embedder(settings), _progress)


if __name__ == "__main__":
    sys.exit(main())
