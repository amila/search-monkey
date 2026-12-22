"use strict";
// Everything from documents, questions and the model is set as text, never as markup.

const POLL_MS = 2000;
const $ = (id) => document.getElementById(id);
let about = null;

class NeedsToken extends Error {}

async function api(path, options = {}) {
  const token = sessionStorage.getItem("token");
  const headers = token ? { Authorization: `Bearer ${token}` } : {};
  const response = await fetch(path, { ...options, headers });
  if (response.status === 401) throw new NeedsToken();
  if (!response.ok) throw new Error(`${path}: ${response.status}`);
  return response.json();
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

const plural = (count, word) => `${count} ${word}${count === 1 ? "" : "s"}`;

function time(stamp) {
  const when = new Date(stamp);
  const today = when.toDateString() === new Date().toDateString();
  const clock = { hour: "2-digit", minute: "2-digit" };
  return when.toLocaleString([], today ? clock : { day: "numeric", month: "short", ...clock });
}

function duration(seconds) {
  const whole = Math.round(seconds);
  return whole < 60 ? `${whole} s` : `${Math.floor(whole / 60)} min ${whole % 60} s`;
}

// Rows are kept and only redrawn when their data changes, so an open answer stays open.
function drawList(list, items, key, draw) {
  const old = new Map([...list.children].map((node) => [node.dataset.key, node]));
  const nodes = items.map((item) => {
    const id = String(key(item));
    const version = JSON.stringify(item);
    let node = old.get(id);
    if (!node || node.dataset.version !== version) {
      const fresh = draw(item, node);
      fresh.dataset.key = id;
      fresh.dataset.version = version;
      node = fresh;
    }
    return node;
  });
  const same = nodes.length === list.children.length && nodes.every((n, i) => n === list.children[i]);
  if (!same) {
    const focused = document.activeElement?.closest?.("li")?.dataset.key;
    list.replaceChildren(...nodes);
    if (focused) nodes.find((n) => n.dataset.key === focused)?.querySelector("summary")?.focus();
  }
}

function step({ name, args }) {
  const where = args.doc_id ? ` in document ${args.doc_id}` : "";
  if (name === "search") return `Searched for “${args.query}”${where}`;
  if (name === "grep") return `Looked for the exact text “${args.pattern}”${where}`;
  if (name === "read_pages") {
    const pages = args.start === args.end ? `page ${args.start}` : `pages ${args.start} to ${args.end}`;
    return `Read ${pages} of document ${args.doc_id}`;
  }
  return name === "list_docs" ? "Listed the documents" : name;
}

const SOURCES = { rest: "REST", mcp: "MCP", cli: "Command line" };

function outcome(question) {
  switch (question.status) {
    case "queued": return ["", question.held ? "Waiting for files to be converted" : "Waiting"];
    case "running": return ["good", "Answering"];
    case "failed": return ["bad", "Failed"];
  }
  if (question.warnings.length) return ["bad", "Answered with a warning"];
  return question.not_found ? ["", "Not in the documents"] : ["good", "Answered"];
}

function drawQuestion(question, old) {
  const item = element("li", question.status);
  const details = element("details");
  details.open = old ? old.querySelector("details").open : false;
  const summary = element("summary");
  summary.append(element("p", "asked", question.question));
  const meta = element("p", "meta");
  meta.append(element("span", ...outcome(question)));
  meta.append(element("span", "", SOURCES[question.source] || "Unknown"));
  meta.append(element("span", "", time(question.asked_at)));
  if (question.finished_at) meta.append(element("span", "", duration(question.seconds)));
  if (question.tokens) meta.append(element("span", "", `${question.tokens.toLocaleString()} tokens`));
  summary.append(meta);
  if (question.status === "running" && question.tool_calls.length) {
    summary.append(element("p", "meta", step(question.tool_calls.at(-1))));
  }

  const body = element("div", "body");
  if (question.answer) body.append(element("p", "answer", question.answer));
  if (question.error) body.append(element("p", "answer bad", question.error));
  for (const warning of question.warnings) body.append(element("p", "bad", warning));
  const list = (title, lines) => {
    if (!lines.length) return;
    const entries = element("ul");
    entries.append(...lines.map((line) => element("li", "", line)));
    body.append(element("h3", "", title), entries);
  };
  const cited = question.citations.map((c) =>
    `${c.path || c.label}, page ${c.page}${c.verified ? "" : " (not read by the agent)"}`);
  list("Pages cited", [...new Set(cited)]);
  list("Steps", question.tool_calls.map(step));
  if (!body.children.length) body.append(element("p", "", "No steps yet."));
  details.append(summary, body);
  item.append(details);
  return item;
}

const RESULTS = {
  added: "Ingested", updated: "Ingested again after a change", reindexed: "Index rebuilt",
  duplicate: "Duplicate, skipped", failed: "Failed", removed: "Removed", stopped: "Ingestion stopped",
};

function drawFile(entry) {
  const bad = entry.event === "failed" || entry.event === "stopped";
  const item = element("li");
  if (entry.path) item.append(element("p", "path", entry.path));
  const meta = element("p", "meta");
  meta.append(element("span", bad ? "bad" : "", RESULTS[entry.event] || entry.event));
  if (entry.pages) meta.append(element("span", "", plural(entry.pages, "page")));
  if (entry.reused) meta.append(element("span", "", "text reused"));
  else if (entry.seconds >= 1) meta.append(element("span", "", duration(entry.seconds)));
  meta.append(element("span", "", time(entry.time)));
  item.append(meta);
  if (entry.duplicate_of) item.append(element("p", "why", `Same content as ${entry.duplicate_of}`));
  if (entry.error) item.append(element("p", "why bad", entry.error));
  if (entry.low_text_pages?.length) {
    const pages = entry.low_text_pages;
    const shown = pages.slice(0, 12).join(", ") + (pages.length > 12 ? " and more" : "");
    item.append(element("p", "why bad", `Almost no text on ${plural(pages.length, "page")} (${shown}); probably scans`));
  }
  return item;
}

function statusText(state) {
  const progress = state.total ? `, ${state.position} of ${state.total}` : "";
  switch (state.status) {
    case "checking": return "Checking the folders for changes";
    case "waiting": return "Waiting for another agent on this machine to finish converting";
    case "converting": return `Converting ${state.current}${progress}`;
    case "summarising": return `Describing ${state.current}${progress}`;
  }
  if (state.error) return "Ingestion needs attention";
  return state.next_check_at ? `Up to date, next check at ${time(state.next_check_at)}` : "Up to date, folder watching is off";
}

function drawIngestion(state) {
  const working = state.status === "converting" || state.status === "summarising";
  const done = working && state.total ? (state.position - 1) / state.total : state.status === "waiting" ? 0 : 1;
  $("lens").style.setProperty("--done", done);
  $("lens").classList.toggle("busy", working);
  $("lens").setAttribute("aria-label", `Ingestion ${Math.round(done * 100)}% complete`);
  const text = statusText(state);
  if ($("status").textContent !== text) $("status").textContent = text;
  $("rescan").disabled = state.rescan_requested;
  $("rescan").textContent = state.rescan_requested ? "Re-scan requested" : "Re-scan folders";
  const problems = [];
  if (state.error) problems.push(state.error);
  if (state.missing.length) problems.push(`Folder not found: ${state.missing.join(", ")}. Its documents are kept.`);
  $("problem").textContent = problems.join(" ");
  $("problem").hidden = !problems.length;
  const { ingested, duplicate, failed } = state.files;
  $("counts").textContent = `${ingested} ingested, ${plural(duplicate, "duplicate")}, ${failed} failed`;
}

function drawAbout() {
  document.title = about.name;
  $("name").textContent = about.name;
  $("description").textContent = about.description;
  const facts = [];
  if (about.protocols.includes("rest")) facts.push(["REST", `${location.origin}/api/ask`]);
  if (about.protocols.includes("mcp")) facts.push(["MCP", `${location.origin}/mcp`]);
  facts.push(["Model", `${about.model} (${about.provider})`]);
  for (const source of about.datasources) facts.push(["Folder", source.path]);
  $("facts").replaceChildren(...facts.flatMap(([k, v]) => [element("dt", "", k), element("dd", "", v)]));
}

async function refresh() {
  const latest = await api("/api/agent");
  if (JSON.stringify(latest) !== JSON.stringify(about)) {
    about = latest;
    drawAbout();
  }
  const [state, log, asked] = await Promise.all([
    api("/api/ingest"), api("/api/ingest/log?limit=200"), api("/api/questions"),
  ]);
  drawIngestion(state);
  const questions = asked.questions.map((q) => ({ ...q, held: q.status === "queued" && state.questions_held }));
  drawList($("questions"), questions, (q) => q.id, drawQuestion);
  $("no-questions").hidden = questions.length > 0;
  const count = (status) => questions.filter((q) => q.status === status).length;
  $("load").textContent = `${count("running")} of ${about.concurrent_questions} being answered, `
    + `${count("queued")} waiting (room for ${about.queue_size})`;
  drawList($("files"), log.entries, (e) => `${e.time} ${e.event} ${e.path || ""}`, drawFile);
  $("no-files").hidden = log.entries.length > 0;
}

let timer;
async function poll() {
  clearTimeout(timer);
  try {
    if (!document.hidden) {
      await refresh();
      $("sign-in").hidden = true;
      $("agent").hidden = false;
      $("offline").hidden = true;
    }
  } catch (error) {
    if (error instanceof NeedsToken) {
      if (sessionStorage.getItem("token")) $("sign-in-problem").textContent = "That token was not accepted.";
      sessionStorage.removeItem("token");
      $("agent").hidden = true;
      $("sign-in").hidden = false;
      $("token").focus();
      return; // carry on once a token is given
    }
    console.error(error);
    $("offline").hidden = false;
  }
  timer = setTimeout(poll, POLL_MS);
}

$("sign-in").addEventListener("submit", (event) => {
  event.preventDefault();
  $("sign-in-problem").textContent = "";
  sessionStorage.setItem("token", $("token").value.trim());
  $("token").value = "";
  poll();
});
$("rescan").addEventListener("click", async () => {
  $("rescan").disabled = true;
  try {
    await api("/api/ingest", { method: "POST" });
  } catch (error) {
    console.error(error);
  }
  poll();
});
document.addEventListener("visibilitychange", () => { if (!document.hidden && $("sign-in").hidden) poll(); });
poll();
