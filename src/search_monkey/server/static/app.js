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
  if (!response.ok) {
    const reply = await response.json().catch(() => ({}));
    throw new Error(reply.error || `${path}: ${response.status}`);
  }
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

const SOURCES = { web: "Test screen", rest: "REST", mcp: "MCP", cli: "Command line" };

function outcome(question) {
  switch (question.status) {
    case "queued": return ["", question.held ? "Waiting for files to be converted" : "Waiting"];
    case "running": return ["good", "Answering"];
    case "failed": return ["bad", "Failed"];
  }
  if (question.warnings.length) return ["bad", "Answered with a warning"];
  return question.not_found ? ["", "Not in the documents"] : ["good", "Answered"];
}

function drawQuestion(question, old, open = false) {
  const item = element("li", question.status);
  const details = element("details");
  details.open = old ? old.querySelector("details").open : open;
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
  if (question.answer) {
    const answer = element("p", "answer");
    // Models mark key figures as **bold**; every second part was between the asterisks.
    question.answer.split(/\*\*(\S(?:.*?\S)?)\*\*/).forEach((part, i) => {
      answer.append(i % 2 ? element("strong", "", part) : part);
    });
    body.append(answer);
  }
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

function drawTest(question, old) {
  const item = drawQuestion(question, old, true);
  if (question.finished_at) {
    const again = element("button", "again", "Edit and ask again");
    again.type = "button";
    again.addEventListener("click", () => {
      $("prompt").value = question.question;
      $("prompt").focus();
      $("prompt").scrollIntoView({ block: "center" });
    });
    item.querySelector(".body").append(again);
  }
  return item;
}

const RESULTS = {
  added: "Ingested", updated: "Ingested again after a change", reindexed: "Index rebuilt",
  duplicate: "Duplicate, skipped", failed: "Failed", removed: "Removed", stopped: "Ingestion stopped",
};

function drawEvent(entry) {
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

function fileSize(bytes) {
  if (bytes < 1000) return `${bytes} B`;
  return bytes < 1e6 ? `${Math.round(bytes / 1000)} KB` : `${(bytes / 1e6).toFixed(1)} MB`;
}

const fileName = (path) => path.split("/").at(-1);

function drawRecent(file) {
  const item = element("li");
  const link = element("a");
  link.href = filesLink({ q: file.path });
  link.append(element("span", "path", fileName(file.path)));
  const meta = element("span", "meta");
  meta.append(element("span", "", plural(file.page_count, "page")), element("span", "", time(file.updated_at)));
  link.append(meta);
  item.append(link);
  return item;
}

const STATUSES = { ingested: ["good", "Ingested"], duplicate: ["", "Duplicate"], failed: ["bad", "Failed"] };

function drawFile(file, old) {
  const item = element("li");
  const details = element("details");
  details.open = old ? old.querySelector("details").open : file.path === view().q;
  const summary = element("summary");
  const name = element("div", "file-name");
  name.append(element("p", "path", fileName(file.path)));
  // Without a summary the title is only the file's name.
  name.append(element("p", "under", file.summary ? file.title : file.path));
  summary.append(name);
  summary.append(element("span", STATUSES[file.status]?.[0], STATUSES[file.status]?.[1] || file.status));
  summary.append(element("span", "number", file.page_count ? plural(file.page_count, "page") : ""));
  summary.append(element("span", "number", fileSize(file.size)));
  summary.append(element("span", "when", time(file.updated_at)));

  const body = element("div", "body");
  if (file.error) body.append(element("p", "bad", file.error));
  if (file.summary) body.append(element("p", "answer", file.summary));
  const facts = [["Path", file.path]];
  if (file.duplicate_of) facts.push(["Same content as", file.duplicate_of]);
  if (file.doc_type) facts.push(["Type", file.doc_type]);
  if (file.doc_date) facts.push(["Date", file.doc_date]);
  facts.push(["First seen", new Date(file.first_seen).toLocaleString()], ["SHA-256", file.sha256]);
  const list = element("dl", "facts");
  list.append(...facts.flatMap(([k, v]) => [element("dt", "", k), element("dd", "", v)]));
  body.append(list);
  details.append(summary, body);
  item.append(details);
  return item;
}

// The files view lives in the address, as #files?q=...&status=..., so links and Back work.
const PAGE = 50;

function view() {
  const [name, query] = location.hash.slice(1).split("?");
  const given = new URLSearchParams(query);
  return {
    files: name === "files",
    test: name === "test",
    q: given.get("q") || "",
    status: given.get("status") || "",
    sort: given.get("sort") || "newest",
    page: Math.max(0, parseInt(given.get("page"), 10) || 0),
  };
}

function filesLink({ q = "", status = "", sort = "newest", page = 0 }) {
  const query = new URLSearchParams();
  if (q) query.set("q", q);
  if (status) query.set("status", status);
  if (sort !== "newest") query.set("sort", sort);
  if (page) query.set("page", page);
  return query.size ? `#files?${query}` : "#files";
}

function showView(focus) {
  const now = view();
  $("overview").hidden = $("overview-header").hidden = now.files || now.test;
  $("library").hidden = !now.files;
  $("test").hidden = !now.test;
  if (about) document.title = (now.files ? "Files, " : now.test ? "Test prompts, " : "") + about.name;
  if (now.test && focus) {
    scrollTo(0, 0);
    $("prompt").focus({ preventScroll: true });
  }
  if (!now.files) return;
  $("browser").hidden = now.status === "activity";
  $("activity").hidden = now.status !== "activity";
  if ($("search").value.trim() !== now.q) $("search").value = now.q;
  $("sort").value = now.sort;
  if (focus) {
    scrollTo(0, 0);
    $("library-title").focus({ preventScroll: true });
  }
}

function drawTabs(now, counts) {
  const all = Object.values(counts).reduce((sum, n) => sum + n, 0);
  const tabs = [["", `All (${all})`], ["ingested", `Ingested (${counts.ingested || 0})`],
    ["duplicate", `Duplicates (${counts.duplicate || 0})`], ["failed", `Failed (${counts.failed || 0})`],
    ["activity", "Activity log"]];
  if (!$("tabs").children.length) $("tabs").append(...tabs.map(() => element("a")));
  tabs.forEach(([status, label], i) => {
    const link = $("tabs").children[i];
    link.textContent = label;
    link.href = filesLink({ ...now, status, page: 0 });
    if (status === now.status) link.setAttribute("aria-current", "true");
    else link.removeAttribute("aria-current");
  });
}

async function refreshFiles() {
  const now = view();
  const asked = location.hash;
  const activity = now.status === "activity";
  const query = new URLSearchParams({
    q: now.q, status: activity ? "" : now.status, sort: now.sort, limit: PAGE, offset: now.page * PAGE,
  });
  const [found, log] = await Promise.all([
    api(`/api/files?${query}`), activity ? api("/api/ingest/log?limit=200") : null,
  ]);
  if (location.hash !== asked) return; // an answer to an earlier search
  drawTabs(now, found.counts);
  if (activity) {
    drawList($("activity"), log.entries, (e) => `${e.time} ${e.event} ${e.path || ""}`, drawEvent);
    return;
  }
  if (!found.files.length && found.total && now.page) { // the last page has gone
    history.replaceState(null, "", filesLink({ ...now, page: Math.ceil(found.total / PAGE) - 1 }));
    return refreshFiles();
  }
  drawList($("files"), found.files, (f) => f.path, drawFile);
  const first = now.page * PAGE + 1;
  $("shown").textContent = found.total > PAGE
    ? `Showing ${first} to ${first + found.files.length - 1} of ${found.total}`
    : found.total ? plural(found.total, "file") : now.q ? "No files match this search." : "No files here.";
  $("pager").hidden = found.total <= PAGE;
  $("previous").disabled = !now.page;
  $("next").disabled = (now.page + 1) * PAGE >= found.total;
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
  $("library-status").textContent = text;
  $("rescan").disabled = state.rescan_requested;
  $("rescan").textContent = state.rescan_requested ? "Re-scan requested" : "Re-scan folders";
  const problems = [];
  if (state.error) problems.push(state.error);
  if (state.missing.length) problems.push(`Folder not found: ${state.missing.join(", ")}. Its documents are kept.`);
  $("problem").textContent = problems.join(" ");
  $("problem").hidden = !problems.length;
  const { ingested, duplicate, failed } = state.files;
  const counts = [`${ingested} ingested, ${plural(duplicate, "duplicate")}, `];
  if (failed) {
    const link = element("a", "bad", `${failed} failed`);
    link.href = filesLink({ status: "failed" });
    counts.push(link);
  } else counts.push("0 failed");
  const line = element("p");
  line.append(...counts);
  if ($("counts").innerHTML !== line.innerHTML) $("counts").replaceChildren(...line.childNodes);
  const all = ingested + duplicate + failed;
  $("all-files").textContent = `Search all ${plural(all, "file")}`;
  $("all-files").hidden = !all;
}

function drawAbout() {
  for (const link of document.querySelectorAll(".back")) link.textContent = `Back to ${about.name}`;
  $("name").textContent = about.name;
  $("description").textContent = about.description;
  const facts = [];
  if (about.protocols.includes("rest")) facts.push(["REST", `${location.origin}/api/ask`]);
  if (about.protocols.includes("mcp")) facts.push(["MCP", `${location.origin}/mcp`]);
  facts.push(["Model", `${about.model} (${about.provider})`]);
  for (const source of about.datasources) facts.push(["Folder", source.path]);
  $("facts").replaceChildren(...facts.flatMap(([k, v]) => [element("dt", "", k), element("dd", "", v)]));
}

const withHeld = (questions, state) =>
  questions.map((q) => ({ ...q, held: q.status === "queued" && state.questions_held }));

async function refresh() {
  const latest = await api("/api/agent");
  if (JSON.stringify(latest) !== JSON.stringify(about)) {
    about = latest;
    drawAbout();
    showView();
  }
  if (view().files) {
    const [state] = await Promise.all([api("/api/ingest"), refreshFiles()]);
    drawIngestion(state);
    return;
  }
  if (view().test) {
    const [state, asked] = await Promise.all([api("/api/ingest"), api("/api/questions")]);
    drawIngestion(state);
    const tests = withHeld(asked.questions, state).filter((q) => q.source === "web");
    drawList($("tests"), tests, (q) => q.id, drawTest);
    $("no-tests").hidden = tests.length > 0;
    return;
  }
  const [state, recent, asked] = await Promise.all([
    api("/api/ingest"), api("/api/files?status=ingested&limit=10"), api("/api/questions"),
  ]);
  drawIngestion(state);
  const questions = withHeld(asked.questions, state);
  drawList($("questions"), questions, (q) => q.id, drawQuestion);
  $("no-questions").hidden = questions.length > 0;
  const count = (status) => questions.filter((q) => q.status === status).length;
  $("load").textContent = `${count("running")} of ${about.concurrent_questions} being answered, `
    + `${count("queued")} waiting (room for ${about.queue_size})`;
  drawList($("recent"), recent.files, (f) => f.path, drawRecent);
  $("no-files").hidden = recent.files.length > 0;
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
$("prompt-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const question = $("prompt").value.trim();
  if (!question || $("send").disabled) return;
  $("send").disabled = true;
  $("prompt-problem").textContent = "";
  try {
    await api("/api/questions", { method: "POST", body: JSON.stringify({ question }) });
    if ($("prompt").value.trim() === question) $("prompt").value = "";
  } catch (error) {
    if (!(error instanceof NeedsToken)) $("prompt-problem").textContent = `Not sent. ${error.message}`;
  }
  $("send").disabled = false;
  poll();
});
$("prompt").addEventListener("keydown", (event) => {
  if (event.key !== "Enter" || event.shiftKey || event.isComposing) return;
  event.preventDefault();
  $("prompt-form").requestSubmit();
});
addEventListener("hashchange", () => { showView(true); if ($("sign-in").hidden) poll(); });
let typing;
$("search").addEventListener("input", () => {
  clearTimeout(typing);
  typing = setTimeout(() => {
    history.replaceState(null, "", filesLink({ ...view(), q: $("search").value.trim(), page: 0 }));
    poll();
  }, 200);
});
$("sort").addEventListener("change", () => {
  history.replaceState(null, "", filesLink({ ...view(), sort: $("sort").value, page: 0 }));
  poll();
});
for (const [id, by] of [["previous", -1], ["next", 1]]) {
  $(id).addEventListener("click", () => { location.hash = filesLink({ ...view(), page: view().page + by }); });
}
document.addEventListener("visibilitychange", () => { if (!document.hidden && $("sign-in").hidden) poll(); });
poll();
