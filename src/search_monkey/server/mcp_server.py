"""The agent as an MCP server."""

import asyncio

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, TextContent, ToolAnnotations

from .. import clock, store, tools
from . import viewing
from .access import Access, Principal
from .agent_config import AgentConfig
from .checks import Checks
from .jobs import Job, NotReady, Questions, QueueFull

POLL_SECONDS = 0.2
# Clients give up on a silent tool call, so say something at least this often.
PROGRESS_SECONDS = 5


def _progress_text(job: Job) -> str:
    if job.status == "queued":
        return "waiting for earlier questions"
    calls, troubles = list(job.answer.tool_calls), list(job.answer.troubles)
    if troubles and troubles[-1]["wait"] and troubles[-1]["at"] >= (calls[-1]["at"] if calls else 0):
        return f"{troubles[-1]['said']}; trying again in {troubles[-1]['wait']} s"
    if not calls:
        return "reading the catalogue"
    args = ", ".join(str(value) for value in calls[-1]["args"].values())
    return f"{calls[-1]['name']} {args}"[:200]


def _result(job: Job, health: dict | None, base: str) -> CallToolResult:
    data = job.as_dict()
    data["citations"] = [c | {"link": viewing.link(base, c, data["id"])} for c in data["citations"]]
    lines = [data["answer"]]
    sources = dict.fromkeys(
        f"- {c['path']}, {c['place'] or 'p. ' + str(c['page'])}" + (f", {c['address']}" if c["address"] else "")
        + f", open: {c['link']}"
        for c in data["citations"] if c["path"]
    ) | dict.fromkeys(f"- the add-on {title}" for title in data["add_ons"])
    if sources:
        lines += ["", "Sources:", *sources]
    lines += [f"\nWARNING: {warning}" for warning in data["warnings"]]
    lines += [f"\nWARNING: {one['said']}." for one in job.answer.troubles if one["matters"]]
    # Here too, as many clients show their model only the text.
    lines.append(f'\nTo ask a follow-up question about this answer, call ask with follows "{job.id}".')
    if health:
        data["health"] = health
        lines.append(f"\nNOTE: {health['message']}")
    return CallToolResult(
        content=[TextContent(type="text", text="\n".join(lines))], structured_content=data
    )


def _principal(ctx: Context) -> Principal:
    """Who is asking, as Guard found out. Without that, nothing is answered."""
    principal = ctx.request_context.request.scope.get("principal")
    if not isinstance(principal, Principal):
        raise ToolError("It is not known who is asking.")
    return principal


def build_mcp(
    config: AgentConfig, questions: Questions, checks: Checks, access: Access | None = None
) -> MCPServer:
    about = config.description or "Answers questions about a set of documents."
    server = MCPServer(config.name, instructions=about, log_level="WARNING")
    read_only = ToolAnnotations(read_only_hint=True)

    @server.tool(
        name="ask",
        description=f"Ask {config.name} a question in plain language. {about} "
        "The answer comes only from its documents and cites pages. Each question stands "
        "alone, so include all the context it needs. Or, to go on from an earlier answer, give the id "
        "that came with it as follows. If you know the time zone of the person, give its name as time_zone, such as America/Toronto, so that "
        "words like today are right. It can take a minute or more.",
        annotations=read_only,
    )
    async def ask(question: str, ctx: Context, follows: str | None = None, time_zone: str | None = None) -> CallToolResult:
        zone = clock.valid(time_zone) or ctx.request_context.request.headers.get(clock.HEADER)
        try:
            job = await asyncio.to_thread(questions.submit, question, "mcp", _principal(ctx), follows, zone)
        except (ValueError, NotReady, QueueFull) as exc:
            raise ToolError(str(exc)) from None
        said, silent, step = None, 0.0, 0
        while not job.finished.is_set():
            text = _progress_text(job)
            if text != said or silent >= PROGRESS_SECONDS:
                step += 1
                await ctx.report_progress(step, message=text)
                said, silent = text, 0.0
            await asyncio.sleep(POLL_SECONDS)
            silent += POLL_SECONDS
        if job.status == "failed":
            said = job.problem or {}
            raise ToolError(f"{said['title']}. {said['text']} ({said['detail']})" if said else "The question failed.")
        base = viewing.base_of(ctx.request_context.request, config.public_url)
        return _result(job, await asyncio.to_thread(checks.notice), base)

    @server.tool(
        name="list_documents",
        description=f"List the documents {config.name} can answer questions about.",
        annotations=read_only,
    )
    async def list_documents(ctx: Context) -> str:
        principal = _principal(ctx)

        def read() -> str:
            if access:
                access.audit.write("list documents", principal)
            conn = store.snapshot(config.settings.index_path, principal.datasources)
            try:
                return tools.run_tool(conn, "list_docs", {}).text
            finally:
                conn.close()

        return await asyncio.to_thread(read)

    return server
