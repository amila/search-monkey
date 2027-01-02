"use strict";
// Everything from documents, questions and the model is set as text, never as markup.

const POLL_MS = 2000;
const $ = (id) => document.getElementById(id);
let about = null;
// A control plane serves this page too, at /agents/<id>/. It knows who is signed in, by its cookie.
const BASE = location.pathname.match(/^\/agents\/[^/]+(?=\/)/)?.[0] || "";

class NeedsToken extends Error {}

async function api(path, options = {}) {
  const token = BASE ? null : sessionStorage.getItem("token");
  // So that the monkey knows what today is, and the time, where the person is.
  const headers = { "X-Time-Zone": Intl.DateTimeFormat().resolvedOptions().timeZone || "", ...(token ? { Authorization: `Bearer ${token}` } : {}) };
  const response = await fetch(BASE + path, { ...options, headers });
  if (response.status === 401) {
    const { error } = await response.json().catch(() => ({}));
    throw new NeedsToken(error ? `That token was not accepted. ${error}` : "That token was not accepted.");
  }
  if (!response.ok) {
    const reply = await response.json().catch(() => ({}));
    // Known, but with no role here: another token may have one.
    if (response.status === 403 && path === "/api/agent" && !BASE) throw new NeedsToken(reply.error);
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

// Models mark key figures as **bold**; every second part was between the asterisks.
const rich = (text) => text.split(/\*\*(\S(?:.*?\S)?)\*\*/).map((part, i) => (i % 2 ? element("strong", "", part) : part));

// The cited page in the viewer. Agents of earlier versions have none, and their citations stay text.
function citationLink(text, { path, page }, q) {
  if (!about?.open_documents || !path) return text;
  const link = element("a", "", text);
  // With its opener, so that the new tab has the token that was typed in this one.
  Object.assign(link, { href: `${BASE}/view?${new URLSearchParams({ path, page, q })}`, target: "_blank", rel: "opener" });
  link.dataset.cite = `${path}|${page}`;
  return link;
}

// An answer, with each citation in its text, such as [Handbook, p. 3], as a link to that page.
function answerText(text, citations, q) {
  const cited = new Map(citations.map((c) => [`[${c.label}, ${c.place}]`, c]));
  const linked = (piece) => piece.split(/(\[[^\[\]]+\])/).map((one) => (cited.has(one) ? citationLink(one, cited.get(one), q) : one));
  return rich(text).flatMap((part) => {
    if (typeof part === "string") return linked(part);
    part.replaceChildren(...linked(part.textContent));
    return part;
  });
}

// What answers cite: a page of a PDF, a slide, or a part of a file that has no pages.
const unit = (path) => (/\.pptx$/i.test(path) ? "slide" : /\.(docx|html?|md|markdown|txt)$/i.test(path) ? "part" : "page");
const range = (path, start, end) => (start === end ? `${unit(path)} ${start}` : `${unit(path)}s ${start} to ${end}`);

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

// What a tool of an add-on was asked, in the words that it was given.
const askedFor = (args) => Object.values(args).filter((value) => ["string", "number"].includes(typeof value)).join(", ").slice(0, 200);

// What went wrong on the way, and when it was tried again.
const went = ({ said, wait }, waiting = false) => (!wait ? said : waiting ? `${said}. Trying again in ${duration(wait)}` : `${said}. Tried again after ${duration(wait)}`);

function step(call) {
  const { name, args, path, add_on: addOn } = call;
  if (name === "trouble") return went(call, true);
  if (addOn) return `Looked in ${addOn}${askedFor(args) ? ` for “${askedFor(args)}”` : ""}`;
  const which = path || `document ${args.doc_id}`;
  const where = args.doc_id ? ` in ${which}` : "";
  if (name === "search") {
    const exact = String(args.exact).toLowerCase() === "true";
    return `${exact ? "Looked for the exact text" : "Searched for"} “${args.query}”${where}`;
  }
  if (name === "read_pages") {
    return `Read ${range(path || "", args.start, args.end)} of ${which}`;
  }
  return name === "list_docs" ? "Listed the documents" : name;
}

const places = (pages) => {
  const byPath = new Map();
  for (const [path, page] of pages) byPath.set(path, [...(byPath.get(path) || []), page]);
  return [...byPath].map(([path, numbers]) =>
    `${path || "a document"}, ${unit(path || "")}${numbers.length > 1 ? "s" : ""} ${numbers.sort((a, b) => a - b).join(", ")}`).join("; ");
};

// Each search and page read, in order, with when it began and what it gave.
// `holding` has the pages known to hold the answer, as [path, page].
function drawTrace(calls, seconds, holding = []) {
  const held = new Set(holding.map(String));
  const timed = calls.some((call) => call.at !== undefined); // not in older checks
  const list = element("ol", timed ? "trace" : "trace untimed");
  const row = (at, verb, tone, ...what) => {
    const item = element("li");
    const text = element("div", "what");
    text.append(...what);
    if (timed) item.append(element("span", "at", `${at.toFixed(1)} s`));
    item.append(element("span", `verb ${tone}`, verb), text);
    list.append(item);
  };
  for (const call of calls) {
    const { name, args, path } = call;
    const where = path || (args.doc_id ? `document ${args.doc_id}` : "");
    const what = [];
    let verb = name;
    if (name === "trouble") {
      what.push(element("p", "", went(call, !seconds && call === calls.at(-1))));
      if (call.detail) what.push(element("p", "note", call.detail));
      row(call.at, call.wait ? "Waited" : call.bad ? "Problem" : "Note", call.bad ? "warn" : "", ...what);
      continue;
    }
    if (call.add_on) {
      verb = "Looked up";
      what.push(element("p", "", `${askedFor(args) ? `“${askedFor(args)}”, ` : ""}in the add-on ${call.add_on}`));
    } else if (name === "search") {
      verb = "Searched";
      const exact = String(args.exact).toLowerCase() === "true";
      what.push(element("p", "", `“${args.query}”${exact ? ", the exact text" : ""}${where ? `, in ${where}` : ""}`));
      if (call.found) {
        const holds = call.found.filter((p) => held.has(String(p)));
        what.push(element("p", "note", call.found.length ? `Found ${places(call.found)}` : "Found nothing"));
        if (holds.length) what.push(element("p", "holds", `Holds the answer: ${places(holds)}`));
      }
    } else if (name === "read_pages") {
      verb = "Read";
      what.push(element("p", "", `${where}, ${range(where, args.start, args.end)}`));
      const holds = holding.filter(([p, page]) => p === path && page >= args.start && page <= args.end);
      if (holds.length && !call.failed) what.push(element("p", "holds", `Holds the answer: ${places(holds)}`));
    } else if (name === "list_docs") {
      verb = "Listed";
      what.push(element("p", "", "the documents"));
    }
    if (call.failed) what.push(element("p", "bad", call.why ? `This step failed: ${call.why}` : "This step failed"));
    row(call.at, verb, "", ...what);
  }
  if (seconds && timed) row(seconds, "Finished", "");
  return list;
}

const SOURCES = { web: "This page", rest: "REST", mcp: "MCP", cli: "Command line" };

function outcome(question) {
  switch (question.status) {
    case "queued": return ["", "Waiting"];
    case "running": return ["good", "Answering"];
    case "failed": return ["bad", "Failed"];
  }
  if (question.warnings.length) return ["bad", "Answered with a warning"];
  return question.not_found ? ["", "Not in the documents"] : ["good", "Answered"];
}

/** What went wrong, where people look for the answer: what happened, what to do about it, and what the service said, folded away.
 * Every problem that stands in place of something looks like this. tone: bad if there is nothing else, warn if something is missing. */
function problemBox(tone, { title, text, detail, said = "Details" }, actions = []) {
  const box = element("div", `problem-box ${tone}`);
  box.setAttribute("role", "group");
  box.setAttribute("aria-label", title);
  box.append(element("p", "title", title));
  if (text) box.append(element("p", "", text));
  if (actions.length) box.append(bar(...actions));
  if (detail) {
    const more = element("details");
    more.append(element("summary", "", said), element("p", "note", detail));
    box.append(more);
  }
  return box;
}

/** Instead of an answer. Only those who can put it right get a button for it, the others a message to pass on. */
function drawFailure(question, talk) {
  const { kind, title, text, detail, fix, search } = question.problem
    ?? { title: "This question was not answered", text: "Ask it again.", detail: question.error }; // of an earlier version
  const again = button("Ask again", async () => {
    again.disabled = true;
    try {
      await askQuestion(question.question, question.follows?.id);
    } catch (error) {
      if (!(error instanceof NeedsToken)) again.after(element("p", "bad", `Not sent. ${error.message}`));
      again.disabled = false;
    }
    await poll();
  }, !fix || !about.manage ? "primary" : "");
  const actions = talk ? [again] : [];
  if (fix && !about.manage) {
    const copy = button("Copy a message for them", async () => {
      await navigator.clipboard.writeText(`${about.name} cannot answer: ${title}. ${detail}`);
      copy.textContent = "Copied";
    });
    if (navigator.clipboard) actions.push(copy); // browsers have none without https
    return problemBox("bad", { title: "This monkey cannot answer right now", text: `${title}. This is not about your question. Whoever runs this monkey has to put it right.` }, actions);
  }
  if (fix && BASE) {
    const edit = `/#edit/${BASE.split("/").pop()}`;
    const [words, href] = { key: ["Change the key", "/#models"], "used up": ["Open Model providers", "/#models"], tokens: ["Change the limit", edit] }[kind]
      ?? ["Choose another model", search ? `${edit}/search` : edit];
    const put = buttonTo(href, words);
    put.classList.add("primary");
    actions.unshift(put);
  }
  return problemBox("bad", { title, text, detail }, actions);
}

/** What was missing when it answered, so that the answer may be worse than usual. */
function drawHindrances(question) {
  const calls = question.tool_calls;
  const answered = new Set(calls.filter((call) => call.add_on && !call.failed).map((call) => call.add_on));
  const lost = [...new Set(calls.filter((call) => call.add_on && call.failed && !answered.has(call.add_on)).map((call) => `It could not look in ${call.add_on}`))];
  const found = [...lost, ...calls.filter((call) => call.matters).map((call) => call.said)];
  if (!found.length) return null;
  return problemBox("warn", { title: "Something was missing for this answer", text: `${found.join(". ")}. Ask again if the answer does not look right.` });
}

// talk: it is shown among the others of its conversation, so what the monkey did is folded away.
function drawQuestion(question, old, { open = false, talk = false } = {}) {
  const item = element("li", question.status);
  const details = element("details");
  details.open = old ? old.querySelector("details").open : open;
  const summary = element("summary");
  summary.append(element("p", "asked", question.question));
  const meta = element("p", "meta");
  meta.append(element("span", ...outcome(question)));
  meta.append(element("span", "", SOURCES[question.source] || "Unknown"));
  if (question.feedback && !talk) meta.append(element("span", question.feedback.right ? "good" : "bad", question.feedback.right ? "Marked right" : "Marked wrong"));
  if (question.asked_by && about.manage) meta.append(element("span", "", question.asked_by));
  meta.append(element("span", "", time(question.asked_at)));
  if (question.finished_at) meta.append(element("span", "", duration(question.seconds)));
  if (question.tokens) meta.append(element("span", "", `${question.tokens.toLocaleString()} tokens`));
  summary.append(meta);
  if (question.status === "running" && question.tool_calls.length) {
    summary.append(element("p", "meta", step(question.tool_calls.at(-1))));
  }

  const body = element("div", "body");
  if (question.follows && !talk) body.append(element("p", "note", `A follow-up question, asked after “${question.follows.question}”`));
  let answer = null;
  if (question.answer) {
    answer = element("p", "answer");
    answer.append(...answerText(question.answer, question.citations, question.id));
    body.append(answer);
  }
  if (question.error) body.append(drawFailure(question, talk));
  const last = question.status === "running" && question.tool_calls.at(-1);
  if (last?.wait) body.append(problemBox("plain", { title: last.said, text: `Trying again in ${duration(last.wait)}. You do not need to do anything.` }));
  const missing = question.status === "done" && drawHindrances(question);
  if (missing) body.append(missing);
  if (question.feedback?.text && !talk) body.append(element("p", "note", `It should have said: ${question.feedback.text}`));
  for (const warning of question.warnings) body.append(element("p", "bad", warning));
  const list = (title, lines) => {
    if (!lines.length) return;
    const entries = element("ul");
    entries.append(...lines.map((line) => { const entry = element("li"); entry.append(line); return entry; }));
    body.append(element("h3", "", title), entries);
  };
  const cited = new Map(question.citations.map((c) =>
    [`${c.path || c.label}, ${(c.place || "").replace(/^p\. /, "page ") || `page ${c.page}`}${c.verified ? "" : " (not read by the agent)"}`, c]));
  const addOns = question.add_ons ?? []; // answers from before there were any have none
  if (talk && (cited.size || addOns.length)) body.insertBefore(sourceCards([...cited.values()], question.id, answer, addOns), answer);
  else list("Where the answer is from", [...cited].map(([text, citation]) => {
    const { address } = citation;
    const line = element("span");
    line.append(citationLink(text, citation, question.id));
    if (/^https?:\/\//.test(address || "")) {
      const link = element("a", "", address);
      Object.assign(link, { href: address, target: "_blank", rel: "noopener noreferrer" });
      line.append(". ", link);
    }
    return line;
  }).concat(addOns.map((title) => `The add-on ${title}`)));
  if (question.skills?.length) body.append(element("p", "note", `It followed the skill ${question.skills.map((name) => `“${name}”`).join(" and ")}.`));
  if (question.tool_calls.length) {
    const trace = drawTrace(question.tool_calls, question.finished_at && question.seconds);
    if (talk && question.finished_at) {
      const did = element("details", "did");
      const wrong = question.tool_calls.filter((call) => call.failed || call.bad).length;
      did.append(element("summary", "", wrong ? `What the monkey did, and ${plural(wrong, "problem")} on the way` : "What the monkey did"), trace);
      body.append(did);
    } else body.append(element("h3", "", "What the monkey did"), trace);
  }
  if (!body.children.length) body.append(element("p", "", "No steps yet."));
  details.append(summary, body);
  item.append(details);
  return item;
}

// Above an answer in a conversation: a card for each page it cites. The text then names each by its number.
function sourceCards(citations, q, answer, addOns = []) {
  const box = element("div", "sources");
  box.setAttribute("role", "group");
  box.setAttribute("aria-label", "Where the answer is from");
  const numbers = new Map();
  for (const citation of citations) {
    const { path, label, place, page, verified, address } = citation;
    const number = numbers.size + 1;
    if (path) numbers.set(`${path}|${page}`, number);
    const card = element("div", "source");
    const what = element("span");
    const where = (place || "").replace(/^p\. /, "page ") || `page ${page}`;
    what.append(citationLink((path || label).split("/").at(-1), citation, q), element("span", "note", verified ? where : `${where}, not read by the agent`));
    if (/^https?:\/\//.test(address || "")) {
      const link = element("a", "note", address);
      Object.assign(link, { href: address, target: "_blank", rel: "noopener noreferrer" });
      what.append(link);
    }
    card.append(element("span", "number-of", String(number)), what);
    box.append(card);
  }
  for (const title of addOns) { // the text names it, as there is no page to open
    const card = element("div", "source");
    const what = element("span");
    what.append(title, element("span", "note", "Add-on, looked up for this answer"));
    card.append(what);
    box.append(card);
  }
  for (const link of answer?.querySelectorAll("a[data-cite]") || []) {
    const number = numbers.get(link.dataset.cite);
    if (!number) continue;
    link.title = link.textContent.slice(1, -1);
    link.setAttribute("aria-label", `Source ${number}: ${link.title}`);
    link.textContent = number;
    link.className = "number-of";
  }
  return box;
}

// A cited page opens beside the answer where there is room, and in a tab of its own where there is not.
function showPage(address, name) {
  $("doc-frame").src = `${address}&panel=1`;
  $("doc-tab").href = address;
  $("doc-title").textContent = name;
  $("doc-panel").hidden = false;
  $("agent").classList.add("reading");
}

function closePage() {
  if ($("doc-panel").hidden) return;
  $("doc-panel").hidden = true;
  $("agent").classList.remove("reading");
  $("doc-frame").removeAttribute("src");
}

$("test").addEventListener("click", (event) => {
  const link = event.target.closest("a[data-cite]");
  if (!link || event.button || event.metaKey || event.ctrlKey || event.shiftKey || innerWidth < 1100) return;
  event.preventDefault();
  showPage(link.href, link.dataset.cite.split("|")[0].split("/").at(-1));
});
$("doc-close").addEventListener("click", closePage);
addEventListener("keydown", (event) => { if (event.key === "Escape") closePage(); });

// Under an answer of one's own: was it right, and if not, what should it have said.
function drawRating({ id, feedback, not_found: missing, skill_suggested: suggested }) {
  const box = element("div", "rating");
  const send = async (right, text) => {
    try {
      await api(`/api/questions/${id}/feedback`, { method: "POST", body: JSON.stringify({ right, text }) });
      await poll();
    } catch (error) {
      if (error instanceof NeedsToken) poll();
      else problemLine.textContent = error.message;
    }
  };
  const problemLine = element("p", "bad");
  problemLine.setAttribute("role", "alert");
  const form = element("form", "form");
  form.hidden = true;
  const text = element("textarea");
  Object.assign(text, { rows: 2, maxLength: 2000, value: feedback?.text || "" });
  const label = element("label", "", "What should it have said? (optional)");
  label.append(text);
  form.append(label, element("p", "note", "Say it in your own words. Whoever runs the monkey sees this and can use it to make its answers better."),
    bar(element("button", "primary", "Send"), button("Cancel", () => { form.hidden = true; })));
  form.addEventListener("submit", (event) => { event.preventDefault(); send(false, text.value); });
  const asks = bar(element("span", "note", feedback ? (feedback.right ? "You marked this as right." : "You marked this as wrong.") : "Was this answer right?"),
    button("Yes", () => send(true, ""), "small"), button("No", () => { form.hidden = false; text.focus(); }, "small"));
  asks.className = "actions rate";
  box.append(asks, form, problemLine);
  if (suggested) box.append(element("p", "good", "Thank you. Whoever runs this monkey can look at it as a skill."));
  else if (about.skills && feedback?.right && !missing) {
    const offer = element("div", "offer");
    const yes = button("Suggest as a skill", async () => {
      yes.disabled = true;
      problemLine.textContent = "";
      try {
        await api(`/api/questions/${id}/skill`, { method: "POST" });
        await poll();
      } catch (error) {
        yes.disabled = false;
        if (error instanceof NeedsToken) poll();
        else problemLine.textContent = error.message;
      }
    });
    offer.append(element("h3", "", "Should it always do it this way?"),
      element("p", "note", "The monkey can turn how it found this answer into a skill, and use it for questions like yours. Whoever runs the monkey sees your question and decides."), bar(yes));
    box.append(offer);
  }
  return box;
}

function drawTurn({ first, ...question }, old) {
  const item = drawQuestion(question, old, { open: true, talk: true });
  if (about.feedback && question.status === "done") item.querySelector(".body").append(drawRating(question));
  // Later ones mean something only here, and here they would follow their own answer. One that failed left none.
  if (question.finished_at && (first || question.status === "failed")) {
    const again = element("button", "again", "Edit and ask again");
    again.type = "button";
    again.addEventListener("click", () => {
      $("prompt").value = question.question;
      if (first) location.hash = address("test"); // as a new conversation
      $("prompt").focus();
      $("prompt").scrollIntoView({ block: "center" });
    });
    item.querySelector(".body").append(bar(again));
  }
  return item;
}

// An earlier conversation, by its first question.
function drawTalk({ id, question, count, at }) {
  const item = element("li");
  const link = element("a", "asked", question);
  link.href = talkLink(id);
  const meta = element("p", "meta");
  if (count > 1) meta.append(element("span", "", plural(count, "question")));
  meta.append(element("span", "", time(at)));
  item.append(link, meta);
  return item;
}

const RESULTS = {
  added: "Read", updated: "Read again after a change", reindexed: "Index rebuilt",
  duplicate: "Duplicate, skipped", failed: "Failed", removed: "Removed", stopped: "Ingestion stopped",
};

function drawEvent(entry) {
  const bad = entry.event === "failed" || entry.event === "stopped";
  const item = element("li");
  if (entry.path) item.append(element("p", "path", entry.path));
  const meta = element("p", "meta");
  meta.append(element("span", bad ? "bad" : "", RESULTS[entry.event] || entry.event));
  if (entry.pages) meta.append(element("span", "", plural(entry.pages, unit(entry.path || ""))));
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
  meta.append(element("span", "", plural(file.page_count, unit(file.path))), element("span", "", time(file.updated_at)));
  link.append(meta);
  item.append(link);
  return item;
}

const STATUSES = { ingested: ["good", "Learned"], unlearned: ["warn", "Not learned yet"], now: ["warn", "Learning now"], waiting: ["note", "Waiting"], duplicate: ["", "Duplicate"], failed: ["bad", "Failed"] };

/** The steps of a file, as told to people: title, and a line under it. */
const STEP_TEXT = {
  read: ["Read the file", ({ pages, seconds }, part) => `${plural(pages, part)}${seconds ? `, took ${plural(Math.max(1, Math.round(seconds)), "second")}` : ""}`],
  meaning: ["Learn the meaning, so that it can be found", ({ state, done, pages, problem }, part) => problem ?? (state === "done" ? plural(pages, part) : done === undefined ? "" : `${done} of ${plural(pages, part)} learned`)],
  describe: ["Describe it, with a title and a short summary", () => ""],
  pictures: ["Read the pictures in it", ({ done, pictures }) => (pictures === undefined ? "" : pictures ? `${done} of ${plural(pictures, "picture")} read` : "It has no pictures to read")],
};
const STEP_MARKS = { done: ["✓", "Done"], now: ["●", "Being done now"], waiting: ["○", "Still to do"] };

function drawStep(step, part) {
  const [title, about] = STEP_TEXT[step.name];
  const [mark, said] = STEP_MARKS[step.state];
  const item = element("li", step.state);
  const sign = element("span", "sign", mark);
  sign.title = said;
  sign.setAttribute("aria-label", said);
  const text = element("div");
  const started = step.since && Math.round((Date.now() - new Date(step.since)) / 60000);
  const line = [about(step, part), started ? `Started ${plural(started, "minute")} ago` : ""].filter(Boolean).join(". ");
  text.append(element("p", "", title));
  if (line) text.append(element("p", step.problem ? "bad" : "note", line));
  const [done, all] = [step.done, step.pictures ?? step.pages];
  if (step.state !== "done" && done !== undefined && all) {
    const meter = element("progress");
    meter.max = all;
    meter.value = done;
    meter.setAttribute("aria-label", title);
    text.append(meter);
  }
  item.append(sign, text);
  return item;
}

/** What has been done to a file and what has not. Nothing is shown once all of it is done. */
async function drawSteps(path, into) {
  const { steps } = await api(`/api/files/steps?${new URLSearchParams({ path })}`);
  const version = JSON.stringify([steps, Math.floor(Date.now() / 60000)]);
  if (into.dataset.version === version) return;
  into.dataset.version = version;
  if (steps.every((step) => step.state === "done")) return into.replaceChildren();
  const list = element("ol", "steps-done");
  list.append(...steps.map((step) => drawStep(step, unit(path))));
  into.replaceChildren(element("p", "note", "What is still being done to this file. This updates by itself."), list);
}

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
  const status = file.doing ?? (file.learned === false ? "unlearned" : file.status);
  summary.append(element("span", STATUSES[status]?.[0], STATUSES[status]?.[1] || status));
  summary.append(element("span", "number", file.page_count ? plural(file.page_count, unit(file.path)) : ""));
  summary.append(element("span", "number", fileSize(file.size)));
  summary.append(element("span", "when-seen", time(file.updated_at)));

  const body = element("div", "body");
  // What is still to be done to it, filled in while it is open. What was there stays until the next answer.
  const steps = old?.querySelector(".file-steps") ?? element("div", "file-steps");
  if (file.status === "ingested") {
    body.append(steps);
    details.ontoggle = () => { if (details.open) drawSteps(file.path, steps).catch(() => {}); };
  }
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

// Each view has an address, such as #files?q=...&status=..., so links and Back work.
const PAGE = 50;
const VIEWS = ["overview", "runs", "checks", "try", "questions", "files", "learned", "notes", "test", "job"];
const PARTS = ["overview", "runs", "try", "learned"]; // of Monitor and improve, in the menu under a control plane
const FOR_ALL = ["test", "questions", "learned", "job"]; // the rest is for those who manage the agent
const WITHIN = { compare: "runs", question: "checks", pair: "checks", drafts: "checks", improvement: "checks" }; // views without a link of their own in the header

function view() {
  const [name, query] = location.hash.slice(1).split("?");
  const given = new URLSearchParams(query);
  const none = name === "learned" && about?.search === "words";
  const known = !none && (VIEWS.includes(name) || Object.hasOwn(WITHIN, name)) ? name : "overview";
  return {
    name: about && !about.manage && !FOR_ALL.includes(known) ? "test" : known,
    before: given.get("before") || "",
    after: given.get("after") || "",
    run: given.get("run") || "",
    question: given.get("question") || "",
    of: given.get("of") || "",
    doc: given.get("doc") || "",
    talk: given.get("talk") || "",
    start: given.get("start") || "",
    skill: given.get("skill") || "",
    wrong: given.get("wrong") === "true",
    tab: given.get("tab") || "",
    ask: given.get("ask") || "",
    q: given.get("q") || "",
    status: given.get("status") || "",
    sort: given.get("sort") || "newest",
    page: Math.max(0, parseInt(given.get("page"), 10) || 0),
  };
}

function address(name, values = {}) {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(values)) {
    if (value && !(key === "sort" && value === "newest")) query.set(key, value);
  }
  return query.size ? `#${name}?${query}` : `#${name}`;
}

const filesLink = ({ q, status, sort, page }) => address("files", { q, status, sort, page });
const questionLink = (question, page) => address("question", { question, page });
const pairLink = (question) => address("pair", { of: question });
const compareLink = (before, after) => address("compare", { before, after });
const talkLink = (talk) => address("test", { talk }); // by the id of its first question
const learnedLink = ({ q, doc, page }) => address("learned", { q, doc, page });
const runLink = (run, question) => address("runs", { run, question });

let shownAs = null; // the address last shown, to notice arriving at another one

function showView() {
  if (location.hash === "#tune") history.replaceState(history.state, "", improveLink()); // from before there was a tab for it
  const now = view();
  const arrived = shownAs !== location.hash;
  shownAs = location.hash;
  for (const name of [...VIEWS, ...Object.keys(WITHIN)]) $(name).hidden = name !== now.name;
  const tab = now.name === "drafts" && now.skill ? "notes" : WITHIN[now.name] || now.name;
  const links = [...document.querySelectorAll("[data-view], [data-also]")];
  links.forEach((link) => {
    if (link.dataset.view === tab || link.dataset.also === tab) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  });
  // The parts of Monitor and improve are in the menu only while one of them is open. Who cannot open it keeps What it learned in sight.
  $("nav").classList.toggle("folded", Boolean(about?.manage) && !["checks", ...PARTS].includes(tab));
  $("run-list").hidden = Boolean(now.run);
  $("run-page").hidden = !now.run;
  $("learned-all").hidden = Boolean(now.doc);
  $("learned-one").hidden = !now.doc;
  $("tip").hidden = true;
  if (now.name === "job" && arrived && now.of && now.run) openRan(now);
  else if (now.name === "job" && (arrived || !$("job-list").children.length && !now.run)) showJobs();
  if (about) document.title = (now.name === "overview" ? "" : `${links.find((link) => link.dataset.view === tab).textContent}, `) + about.name;
  if (now.name === "files") {
    $("browser").hidden = now.status === "activity";
    $("activity").hidden = now.status !== "activity";
    if ($("search").value.trim() !== now.q) $("search").value = now.q;
    $("sort").value = now.sort;
  }
  if (now.name === "questions" && $("question-search").value.trim() !== now.q) $("question-search").value = now.q;
  if (now.name === "learned" && !now.doc && $("learned-search").value.trim() !== now.q) $("learned-search").value = now.q;
  if (!arrived) return;
  closePage();
  lastTurn = null; // until that of this conversation is known
  scrollTo(0, 0);
  setText("saved", now.name === "checks" ? news.text : "");
  $("saved").hidden = !$("saved").textContent;
  just = news.question;
  if (now.name === "drafts") {
    draftShown = null;
    $("drafts-crumb").replaceChildren(...now.skill ? [linkTo("#notes", "What it knows"), element("span", "note", " › Test a skill")]
      : [linkTo("#checks", "Monitor and improve"), element("span", "note", " › Draft questions")]);
  }
  setText("draft-news", now.name === "drafts" ? news.text : "");
  $("draft-news").hidden = !$("draft-news").textContent;
  news = {};
  setText("tell-saved", "");
  if (now.name === "test") $("prompt").focus({ preventScroll: true });
  else $(now.run ? "run-page" : now.doc ? "learned-one" : now.name).querySelector("h1").focus({ preventScroll: true });
}

function setText(id, text = "") {
  if ($(id).textContent !== text) $(id).textContent = text;
}

// Beside a button's icon.
function setLabel(button, text) {
  const label = button.querySelector("span");
  if (label.textContent !== text) label.textContent = text;
}

function problem(id, text) {
  setText(id, text || "");
  $(id).hidden = !text;
}

// Older and newer, or previous and next.
function drawPager(id, total, now, link) {
  const [back, words, on] = $(id).children;
  $(id).hidden = total <= PAGE;
  words.textContent = `${now.page * PAGE + 1} to ${Math.min(total, (now.page + 1) * PAGE)} of ${total}`;
  back.disabled = !now.page;
  on.disabled = (now.page + 1) * PAGE >= total;
  back.onclick = () => { location.hash = link(now.page - 1); };
  on.onclick = () => { location.hash = link(now.page + 1); };
}

/** Tabs that lead to addresses. They keep their nodes, so that the focus stays. */
function drawLinks(id, links) {
  const node = $(id);
  while (node.children.length > links.length) node.lastElementChild.remove();
  while (node.children.length < links.length) node.append(element("a"));
  links.forEach(([href, text, current], i) => {
    const link = node.children[i];
    if (link.textContent !== text) link.textContent = text;
    link.href = href;
    if (current) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  });
}

function drawTabs(now, counts) {
  const all = Object.values(counts).reduce((sum, n) => sum + n, 0);
  const tabs = [["", `All (${all})`], ["ingested", `Read (${counts.ingested || 0})`],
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

async function refreshFiles(now) {
  const activity = now.status === "activity";
  const query = new URLSearchParams({
    q: now.q, status: activity ? "" : now.status, sort: now.sort, limit: PAGE, offset: now.page * PAGE,
  });
  const [found, log] = await Promise.all([
    api(`/api/files?${query}`), activity ? api("/api/ingest/log?limit=200") : null,
  ]);
  if (location.hash !== shownAs) return; // an answer to an earlier search
  drawTabs(now, found.counts);
  if (activity) {
    drawList($("activity"), log.entries, (e) => `${e.time} ${e.event} ${e.path || ""}`, drawEvent);
    return;
  }
  if (!found.files.length && found.total && now.page) { // the last page has gone
    location.replace(filesLink({ ...now, page: Math.ceil(found.total / PAGE) - 1 }));
    return;
  }
  drawList($("file-list"), found.files, (f) => f.path, drawFile);
  for (const item of $("file-list").children) {
    const into = item.querySelector("details[open] .file-steps");
    if (into) drawSteps(item.dataset.key, into).catch(() => {}); // such as a file that has just gone
  }
  setText("shown", found.total ? plural(found.total, "file") : now.q ? "No files match this search." : "No files here.");
  drawPager("files-pager", found.total, now, (page) => filesLink({ ...now, page }));
}

function statusText(state) {
  const progress = state.total ? `, ${state.position} of ${state.total}` : "";
  switch (state.status) {
    case "checking": return "Checking the folders for changes";
    case "converting": return `Reading ${state.current}${progress}`;
    case "embedding": return `Learning the meaning of ${state.current}${progress}`;
    case "designing": return `Working out how to cut up the pages: ${state.current}${progress}`;
    case "summarising": return `Describing ${state.current}${progress}`;
    case "picturing": return `Reading pictures in ${state.current}${progress}`;
  }
  if (state.error) return "Ingestion needs attention";
  return state.next_check_at ? `Up to date, next look at ${time(state.next_check_at)}` : "Up to date, folder watching is off";
}

function drawIngestion(state) {
  const working = ["converting", "embedding", "summarising", "picturing", "designing"].includes(state.status);
  setText("state", working ? "Learning" : "Ready to ask");
  $("state").classList.toggle("busy", Boolean(working));
  const text = statusText(state);
  for (const node of document.querySelectorAll(".ingest-status")) if (node.textContent !== text) node.textContent = text;
  for (const bar of document.querySelectorAll(".ingest-progress")) {
    bar.hidden = !working || !state.total;
    if (state.total) bar.value = (state.position - 1) / state.total;
  }
  for (const button of document.querySelectorAll(".rescan")) {
    button.disabled = state.rescan_requested;
    setLabel(button, state.rescan_requested ? "Re-scan requested" : "Re-scan folders");
  }
  const problems = [];
  // Of the search model, one sentence of its own, last, so that the link to change it follows it.
  if (state.error && !(state.meaning_error && state.error.includes(state.meaning_error))) problems.push(state.error);
  if (state.missing.length) problems.push(`Folder not found: ${state.missing.join(", ")}. Its documents are kept.`);
  if (state.unsupported) problems.push(state.unsupported);
  if (state.meaning_error) problems.push(`The search model is not working: ${state.meaning_error}`);
  problem("problem", problems.join(" "));
  if (state.meaning_error && BASE && about?.manage) {
    const other = element("a", "", "Choose another search model");
    other.href = `/#edit/${BASE.split("/").pop()}/search`;
    $("problem").append(" ", other);
  }
  const { ingested, duplicate, failed } = state.files;
  const line = element("p");
  const { unlearned } = state.files;
  line.append(`${ingested - (unlearned || 0)} learned, ${unlearned ? `${unlearned} not learned yet, ` : ""}${plural(duplicate, "duplicate")}, `);
  if (failed) {
    const link = element("a", "", `${failed} failed`);
    link.href = filesLink({ status: "failed" });
    line.append(link);
  } else line.append("0 failed");
  if ($("counts").innerHTML !== line.innerHTML) $("counts").replaceChildren(...line.childNodes);
}

function factList(node, facts) {
  const version = JSON.stringify(facts);
  if (node.dataset.version === version) return;
  node.dataset.version = version;
  node.replaceChildren(...facts.flatMap(([k, v]) => [element("dt", "", k), element("dd", "", v)]));
}

async function copyText(button, text) {
  await navigator.clipboard.writeText(text).then(() => { button.textContent = "Copied"; }, () => { button.textContent = "Not copied"; });
  setTimeout(() => { button.textContent = "Copy"; }, 1500);
}

function drawAbout() {
  $("nav").hidden = false;
  $("name").textContent = about.name;
  $("description").textContent = about.description;
  const facts = [];
  if (about.protocols.includes("rest")) facts.push(["REST", `${location.origin}${BASE}/api/ask`]);
  if (about.protocols.includes("mcp")) facts.push(["MCP", `${location.origin}${BASE}/mcp`]);
  facts.push(["Model", `${about.model} (${about.provider})`]);
  if (about.user) facts.push(["Signed in as", BASE ? about.user : `${about.user} (${about.roles.join(", ")})`]);
  for (const link of document.querySelectorAll("[data-view]")) {
    link.hidden = !about.manage && !FOR_ALL.includes(link.dataset.view) || link.dataset.view === "learned" && about.search === "words" || link.dataset.view === "job" && !about.recipes;
  }
  const asked = about.manage ? "Users' questions" : "My questions";
  setLabel(document.querySelector("nav [data-view=questions]"), asked);
  showSuggested(about.suggested_notes);
  if (about.marked_wrong) setLabel(document.querySelector("nav [data-view=questions]"), `${asked} (${about.marked_wrong})`);
  $("wrong-line").hidden = !about.feedback;
  document.querySelector("#questions h1").textContent = asked;
  setText("questions-what", about.manage ? "What people asked this monkey, and what it answered. Read them to see what people need, and where it falls short."
    : "What you asked this monkey, and what it answered.");
  const names = about.datasources.map((source) => source.name).join(", ");
  setText("who", about.user ? `Signed in as ${about.user}. Answers come from: ${names}.` : "");
  problem("access-problem", about.access_error);
  problem("health-note", !about.manage && about.health?.message);
  const folders = about.datasources.map((source) => source.path);
  facts.push(BASE ? ["Datasources", names] : [folders.length === 1 ? "Folder" : "Folders", folders.join("\n") || "None set"]);
  $("facts").replaceChildren(...facts.map(([name, value]) => {
    const fact = element("div");
    const text = element("dd", "", value);
    const label = element("dt", "", name);
    fact.append(label, text);
    const address = value.startsWith("http");
    if (address) fact.className = "address";
    if (address && navigator.clipboard) { // only there on this machine or over TLS
      const copy = element("button", "copy", "Copy");
      copy.type = "button";
      copy.setAttribute("aria-label", `Copy the ${name} address`);
      copy.addEventListener("click", () => copyText(copy, value));
      label.append(copy);
    }
    return fact;
  }));
}

async function refresh() {
  const latest = await api("/api/agent");
  if (JSON.stringify(latest) !== JSON.stringify(about)) {
    about = latest;
    drawAbout();
  }
  if (leaving()) return; // the person is asked first
  const opened = shownAs === null;
  if (opened) shownAs = location.hash; // opened here: leave the focus alone
  showView();
  if (about.manage) {
    const [state, found] = await Promise.all([api("/api/ingest"), api("/api/checks")]);
    drawIngestion(state);
    checks = found;
    drawChecking(found);
  } else {
    checks = null;
    setText("state", "Ready to ask");
    $("state").classList.remove("busy");
  }
  $("agent").hidden = false; // shown before drawing, so that charts know their width
  const now = view();
  if (opened && BASE && now.name === "test") $("prompt").focus(); // from the control plane's Ask button
  if (opened && BASE && now.name === "test" && now.ask) { // the first question, from the control plane's first start
    history.replaceState(history.state, "", address("test"));
    shownAs = location.hash;
    $("prompt").value = now.ask;
    $("prompt-form").requestSubmit();
  }
  const refreshByView = {
    job: () => {}, overview: refreshOverview, runs: refreshRuns, checks: refreshPairs,
    questions: refreshQuestions, files: refreshFiles, learned: refreshLearned, notes: refreshNotes, test: refreshTests, try: refreshTry, compare: refreshCompare, question: refreshQuestion, pair: refreshPair, drafts: refreshDrafts, improvement: refreshImprovement,
  };
  const refreshHandler = Object.hasOwn(refreshByView, now.name) ? refreshByView[now.name] : null;
  if (typeof refreshHandler === "function") {
    await refreshHandler(now);
  } else {
    await refreshOverview(now);
  }
}

// --- what it knows about its subject

const showSuggested = (count) => setLabel(document.querySelector("nav [data-view=notes]"), count ? `What it knows (${count})` : "What it knows");

let fixing = null; // the id of the note that is being changed

async function changeNotes(path, method, data) {
  setText("notes-problem");
  setText("notes-saved");
  try {
    await drawNotes(await api(`/api/notes${path}`, { method, ...(data && { body: JSON.stringify(data) }) }));
    return true;
  } catch (error) {
    if (error instanceof NeedsToken) poll();
    else setText("notes-problem", error.message);
    return false;
  }
}

function button(text, work, className = "") {
  const node = element("button", className, text);
  node.type = "button";
  node.addEventListener("click", work);
  return node;
}

function noteForm(note, done, save) {
  const form = element("form", "form");
  const text = element("textarea");
  Object.assign(text, { value: note.text, rows: 3, maxLength: 300, required: true });
  const label = element("label", "", "Change this note");
  label.append(text);
  form.append(label, bar(element("button", "primary", done), button("Cancel", () => { fixing = null; poll(); })));
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const before = fixing;
    fixing = null;
    if (!await save(text.value)) fixing = before; // what was typed stays
  });
  return form;
}

const editButton = (note, list) => button("Edit", async () => { fixing = note.id; await poll(); $(list).querySelector("textarea")?.focus(); });
const pageOf = (note) => `${note.path}, ${note.place.replace(/^p\. /, "page ")}`;

function drawSuggestion({ note, editable, open }) {
  const item = element("li");
  const words = element("div");
  const why = element("p", "meta");
  why.append(element("span", "", note.wrong ? "From an answer marked wrong" : "From the question"), linkTo(questionLink(note.asked), note.question));
  if (note.path) why.append(element("span", "", `Answered from ${pageOf(note)}`));
  words.append(element("p", "asked", note.text), why);
  const approve = (text) => changeNotes(`/suggestions/${note.id}`, "POST", text === undefined ? {} : { text });
  if (open) {
    item.append(noteForm(note, "Approve note", approve), why);
    return item;
  }
  item.append(words);
  if (editable) item.append(bar(button("Approve", () => approve()), editButton(note, "suggested-list"),
    button("Dismiss", () => changeNotes(`/suggestions/${note.id}`, "DELETE"))));
  return item;
}

function drawNote({ note, editable, many, open }) {
  const item = element("li");
  const words = element("div");
  const meta = element("p", "meta");
  meta.append(element("span", "", note.by === "monkey" ? "Written by the monkey" : note.approved ? `Suggested by the monkey, approved by ${note.who || "a person"}` : note.who ? `Written by ${note.who}` : "Written by a person"));
  if (note.path) meta.append(element("span", "", `From ${pageOf(note)}`));
  else if (many) meta.append(element("span", "", `About ${note.source}`));
  if (open) {
    item.append(noteForm(note, "Save note", (text) => changeNotes(`/${note.id}`, "PUT", { text })));
    return item;
  }
  words.append(element("p", "asked", note.text), meta);
  item.append(words);
  if (editable) item.append(bar(
    editButton(note, "note-list"),
    button("Delete", () => {
      if (confirm(`Delete this note? The monkey does not write it again.\n\n${note.text}`)) changeNotes(`/${note.id}`, "DELETE");
    }, "danger")));
  return item;
}

const skillLink = (id) => address("notes", { skill: id });
const testLink = (id) => address("drafts", { skill: id });
const helps = (sources) => `Helps people who may ask about ${sources.join(" and ")}`;

async function changeSkills(path, method, data) {
  const state = await api(`/api/skills${path}`, { method, ...(data && { body: JSON.stringify(data) }) });
  setText("notes-saved");
  return state;
}

async function dropSkill(id, line = "notes-problem") {
  setText(line);
  try {
    const state = await changeSkills(id, "DELETE");
    if (view().skill) location.hash = address("notes");
    else await drawNotes(state);
  } catch (error) {
    if (error instanceof NeedsToken) poll();
    else setText(line, error.message);
  }
}

function drawSkillDraft({ draft, editable }) {
  const item = element("li");
  const words = element("div");
  const why = element("p", "meta");
  const name = element("p", "asked", draft.name || "The monkey could not write this one");
  name.append(" ", element("span", "chip", "Skill"));
  why.append(element("span", "", draft.wrong ? "From an answer marked wrong" : draft.who ? `Suggested by ${draft.who} from a good answer` : "Suggested from a good answer"),
    element("span", "", draft.question), element("span", "", time(draft.at)));
  words.append(name, why);
  item.append(words);
  if (editable) {
    const review = linkTo(skillLink(draft.id), "Review");
    review.className = "button primary";
    item.append(bar(review, button("Dismiss", () => dropSkill(`/drafts/${draft.id}`))));
  }
  return item;
}

function drawSkill({ skill, editable, many, score }) {
  const item = element("li");
  const words = element("div");
  const meta = element("p", "meta");
  meta.append(element("span", "", skill.proved ? `Found by the monkey and proven on test questions, ${skill.who ? `applied by ${skill.who}` : "not read by a person yet"}` : skill.approved ? `Suggested by the monkey, approved by ${skill.who || "a person"}` : `Written by ${skill.who || "a person"}`));
  if (many) meta.append(element("span", "", helps(skill.sources)));
  words.append(element("p", "asked", skill.name), element("p", "", skill.when), meta);
  if (!skill.fits) words.append(element("p", "bad", "Not used: there is no room for so many skills. Shorten or delete some."));
  const how = element("p", "meta");
  if (score.questions) how.append(linkTo(score.run ? address("runs", { run: score.run }) : skillLink(skill.id), inWords(score)));
  else how.append(element("span", "", "Not tested yet"), ...(editable ? [linkTo(testLink(skill.id), "Draft test questions")] : []));
  words.append(how);
  item.append(words);
  if (editable) {
    const edit = linkTo(skillLink(skill.id), "Edit");
    edit.className = "button";
    item.append(bar(edit, button("Delete", () => {
      if (confirm(`Delete this skill? The monkey stops using it. Questions that test it stay.\n\n${skill.name}`)) dropSkill(`/${skill.id}`);
    }, "danger")));
  }
  return item;
}

let skillShown = null; // what the form holds: kept while someone types, as the page is drawn again every few seconds

// One skill: a draft to review, one in use to change, or a new one.
function drawSkillPage(state, id, pairs) {
  const draft = state.skill_drafts.find((one) => one.id === id);
  const old = state.skills.find((one) => one.id === id);
  const fresh = id === "new";
  const own = pairs.filter((pair) => pair.skill === id);
  $("skill-tests").hidden = !old;
  $("no-skill-pairs").hidden = own.length > 0;
  $("skill-tests").classList.toggle("untested", !own.length);
  $("skill-draft").hidden = $("skill-add-pair").hidden = !state.editable;
  $("skill-draft").href = testLink(id);
  $("skill-add-pair").href = address("pair", { skill: id });
  setText("skill-score", own.length ? inWords(skillScore(pairs, id)) : "");
  setText("skill-next", own.length ? progress(checks) : "");
  drawList($("skill-pairs"), own, (q) => q.question, drawPair);
  const there = Boolean(draft || old || fresh) && state.editable;
  $("skill-gone").hidden = there || skillShown?.saving;
  $("skill-form").hidden = !there;
  const title = draft ? "Review a skill" : old ? "Edit a skill" : "Teach it a skill";
  setText("skill-heading", title);
  setText("skill-crumb", `› ${title}`);
  setText("skill-what", draft ? "Check that the steps are right before the monkey uses them. You can change anything here."
    : "Write down how to do something, as you would for a new colleague. The monkey follows it when a question fits.");
  if (!there || skillShown?.id === id) return;
  setText("notes-saved");
  skillShown = { id, path: draft ? `/drafts/${id}` : fresh ? "" : `/${id}`, method: old ? "PUT" : "POST" };
  const given = draft || old || { name: "", when: "", steps: "" };
  for (const key of ["name", "when", "steps"]) $(`skill-${key}`).value = given[key];
  $("skill-sure").checked = false;
  $("skill-save").textContent = draft ? "Approve" : "Save skill";
  $("skill-dismiss").hidden = !draft;
  setText("skill-problem", draft && !draft.name ? "The monkey could not write a skill from this answer. You can write it here, or dismiss it." : "");
  $("skill-from").hidden = !draft;
  if (draft) {
    const said = (label, text) => { const line = element("p"); line.append(element("strong", "", `${label} `), text); return line; };
    $("skill-origin").replaceChildren(said("Asked:", linkTo(address("questions", { q: draft.question }), draft.question)), said("It answered:", draft.answer),
      ...(draft.correction ? [said("It should have said:", draft.correction)] : []),
      ...(draft.path ? [element("p", "note", `Answered from ${pageOf(draft)}`)] : []));
  }
  const choose = fresh && state.sources.length > 1;
  setText("skill-who", choose ? "Tick the documents that the skill is about. It helps only people who may ask about all that you tick."
    : draft ? "Worked out from the documents that were read for the answer." : "It follows the documents that it is about.");
  $("skill-sources").replaceChildren(...choose ? state.sources.map((name) => {
    const line = element("label", "tick");
    const box = element("input");
    Object.assign(box, { type: "checkbox", value: name, checked: true });
    line.append(box, ` ${name}`);
    return line;
  }) : [element("p", "", `People who may ask about ${(given.sources || state.sources).join(" and ")}. Nobody else gets its help or sees that it exists.`)]);
}

$("skill-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const shown = skillShown;
  const data = Object.fromEntries(["name", "when", "steps"].map((key) => [key, $(`skill-${key}`).value]));
  if (shown.id === "new") {
    const boxes = [...$("skill-sources").querySelectorAll("input")];
    data.sources = boxes.length ? boxes.filter((box) => box.checked).map((box) => box.value) : about.datasources.map((one) => one.name);
  }
  const words = $("skill-save").textContent;
  $("skill-save").disabled = $("skill-dismiss").disabled = true;
  $("skill-save").textContent = "Saving…";
  shown.saving = true;
  setText("skill-problem");
  try {
    const state = await changeSkills(shown.path, shown.method, data);
    const made = shown.method === "POST" && state.on && checks?.editable && state.skills.at(-1);
    if (made) { // the next step is to see whether it works
      checks = await api("/api/checks");
      news = { text: `Saved. The monkey uses “${data.name}” from the next question on.` };
      location.hash = testLink(made.id);
      return;
    }
    location.hash = address("notes");
    setText("notes-saved", state.on ? `Saved. The monkey uses “${data.name}” from the next question on.` : `Saved “${data.name}”. The monkey uses it once you turn on skills and notes below.`);
  } catch (error) {
    if (error instanceof NeedsToken) poll();
    else setText("skill-problem", error.message);
  } finally {
    shown.saving = false;
    $("skill-save").disabled = $("skill-dismiss").disabled = false;
    $("skill-save").textContent = words;
  }
});
$("skill-dismiss").addEventListener("click", () => dropSkill(skillShown.path, "skill-problem"));
$("skill-new").href = skillLink("new");

async function drawNotes(state) {
  const now = view();
  const pairs = checks?.skills ? await pairsWithResults(checks) : [];
  if (view().name !== "notes" || view().skill !== now.skill) return;
  const known = Boolean(state.skills); // an earlier version has none
  const one = known && now.skill;
  $("notes-all").hidden = Boolean(one);
  $("skill-page").hidden = !one;
  if (one) return drawSkillPage(state, one, pairs);
  skillShown = null;
  const facts = !known || now.tab === "facts";
  $("notes-tabs").hidden = !known;
  $("skills-part").hidden = facts;
  $("facts-part").hidden = !facts;
  const { skills = [], skill_drafts: drafts = [] } = state;
  if (known) drawLinks("notes-tabs", [[address("notes"), `How to do things (${skills.length})`, !facts],
    [address("notes", { tab: "facts" }), `Facts about the subject (${state.notes.length})`, facts]]);
  setText("skills-count", skills.length ? plural(skills.length, "skill") : "");
  $("skill-new").hidden = !state.editable;
  const many = state.sources.length > 1;
  drawList($("skill-list"), skills.map((skill) => ({ skill, editable: state.editable, many, score: skillScore(pairs, skill.id) })), ({ skill }) => skill.id, drawSkill);
  $("no-skills").hidden = skills.length > 0;
  drawList($("draft-skills"), drafts.map((draft) => ({ draft, editable: state.editable })), ({ draft }) => draft.id, drawSkillDraft);
  const { notes, sources, editable, test, testing, written } = state;
  drawNow("notes-now", known ? `${plural(notes.length, "note")} and ${plural(skills.length, "skill")}` : plural(notes.length, "note"),
    state.about ? `What it is for: ${state.about}` : "Nobody has said yet what this monkey is for. Say it under How it answers, and it can write better notes.",
    about.suggested_notes ? `${about.suggested_notes} waiting for you.` : "");
  setText("notes-count", notes.length ? plural(notes.length, "note") : "");
  $("note-new").hidden = !editable;
  $("note-source-line").hidden = sources.length < 2;
  if ($("note-source").children.length !== sources.length) $("note-source").replaceChildren(...sources.map((name) => element("option", "", name)));
  const failed = Object.entries(written).filter(([, one]) => one.error).map(([name, one]) => `${name}: ${one.error}`);
  const last = Object.values(written).map((one) => one.at).sort().at(-1);
  setText("notes-written", failed.join(" ") || (last && notes.length ? `Last written ${time(last)}.` : ""));
  drawList($("note-list"), notes.map((note) => ({ note, editable, many: sources.length > 1, open: fixing === note.id })), ({ note }) => note.id, drawNote);
  $("no-notes").hidden = notes.length > 0;
  setText("no-notes", !state.automatic ? "This monkey is set not to describe its documents, so it writes no notes either. You can add your own."
    : last ? "It found nothing worth noting in its documents. You can add your own." : "None yet. The monkey writes them once it has learned its documents.");

  const suggested = state.suggestions || []; // an earlier version has none
  const waiting = suggested.length + drafts.length;
  $("suggested").hidden = !state.suggestions || !state.automatic && !waiting;
  setText("suggested-count", waiting ? `${waiting} to decide on` : "");
  drawList($("suggested-list"), suggested.map((note) => ({ note, editable, open: fixing === note.id })), ({ note }) => note.id, drawSuggestion);
  $("no-suggested").hidden = waiting > 0;
  setText("no-suggested", state.on ? "Nothing now. It comes when people say whether an answer was right, or a few questions took the monkey more than one search."
    : "Nothing now. The monkey suggests skills and notes only while it uses them when answering.");
  showSuggested(waiting);

  $("notes-on").checked = state.on;
  $("notes-on").disabled = !editable || Boolean(testing);
  $("notes-test").hidden = !editable || Boolean(testing);
  $("notes-test").disabled = Boolean(state.missing) || !notes.length && !skills.length;
  $("notes-stop").hidden = !testing;
  $("notes-stop").disabled = Boolean(testing?.stopping);
  setText("notes-missing", (notes.length || skills.length) && !testing ? state.missing : "");
  const done = !testing && test?.status === "done";
  $("notes-compare").hidden = !done;
  if (done) $("notes-compare").href = compareLink(test.before, test.after);
  setText("notes-verdict", testing ? `Asking the test questions ${testing.step} the skills and notes. This can take a while, and you can close this page.`
    : done ? `${test.with > test.without ? "They help" : test.with < test.without ? "They got in the way" : "They made no difference"}: ${test.without} of ${test.questions} right without them, ${test.with} with them.`
      + (test.better + test.worse && test.could_be_chance ? " This could be chance." : "")
      : test?.error ? `No result. ${test.error}` : "Not tested yet.");
}

async function refreshNotes() {
  let state;
  try {
    state = await api("/api/notes");
  } catch (error) {
    if (!error.message.endsWith(": 404")) throw error;
    $("notes-parts").hidden = true;
    return setText("notes-problem", "This monkey runs an earlier version, which keeps no notes. Upgrade it first.");
  }
  await readNotesLog();
  if (location.hash === shownAs) await drawNotes(state);
}

$("wrong-only").addEventListener("change", () => { location.hash = address("questions", { q: view().q, wrong: $("wrong-only").checked || "" }); });
$("note-new").addEventListener("click", () => { $("note-form").hidden = false; $("note-text").focus(); });
$("note-cancel").addEventListener("click", () => { $("note-form").hidden = true; $("note-text").value = ""; });
$("note-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!await changeNotes("", "POST", { source: $("note-source").value, text: $("note-text").value })) return;
  $("note-text").value = "";
  $("note-form").hidden = true;
});
$("notes-on").addEventListener("change", () => changeNotes("", "PUT", { on: $("notes-on").checked }));
$("notes-test").addEventListener("click", async () => {
  if (await changeNotes("/test", "POST") !== false) expect("weighing", "#notes");
});
$("notes-stop").addEventListener("click", () => changeNotes("/test/stop", "POST"));

let sending = false;
let lastTurn = null; // of the conversation on the page, which the next question follows

/** Conversations by the id of their first question, with the one of the latest question first. */
function conversations(questions) {
  const byId = new Map(questions.map((q) => [q.id, q]));
  const talks = new Map();
  for (const question of questions) {
    let first = question;
    while (byId.has(first.follows?.id)) first = byId.get(first.follows.id);
    talks.set(first.id, [question, ...(talks.get(first.id) || [])]);
  }
  return talks;
}

async function refreshTests(now) {
  const { questions } = await api("/api/questions?limit=200&mine=true");
  if (location.hash !== shownAs) return;
  const talks = conversations(questions.filter((q) => q.source === "web"));
  const turns = talks.get(now.talk) || [];
  talks.delete(now.talk);
  drawList($("tests"), turns.map((q, i) => ({ ...q, first: i === 0 })), (q) => q.id, drawTurn);
  drawList($("talks"), [...talks].slice(0, PAGE).map(([id, asked]) =>
    ({ id, question: asked[0].question, count: asked.length, at: asked.at(-1).asked_at })), (talk) => talk.id, drawTalk);
  $("past").hidden = !talks.size;
  problem("talk-gone", now.talk && !turns.length && "This conversation is not here any more. A question that you ask now starts a new one.");

  lastTurn = about.follow_ups && turns.at(-1) || null;
  const waiting = Boolean(lastTurn && !lastTurn.finished_at);
  $("send").disabled = sending || waiting;
  $("new-talk").hidden = !lastTurn;
  $("test").classList.toggle("talking", turns.length > 0);
  setText("ask-title", turns.length ? "Ask a question" : `Ask ${about.name}`);
  setText("past-title", turns.length ? "Earlier conversations" : "Carry on where you left off");
  $("prompt").placeholder = turns.length ? "Ask a follow-up question…" : "Ask your question…";
  const examples = turns.length ? [] : about.examples || [];
  $("examples").hidden = !examples.length;
  if ($("examples").dataset.of !== JSON.stringify(examples)) {
    $("examples").dataset.of = JSON.stringify(examples);
    $("examples").replaceChildren(...examples.map((text) => button(text, () => {
      if ($("send").disabled) return;
      $("prompt").value = text;
      $("prompt-form").requestSubmit();
    })));
  }
  setText("prompt-label", lastTurn ? "Follow-up question" : "Question");
  setText("prompt-help", !about.follow_ups ? "Enter sends it, Shift+Enter starts a new line. This monkey runs an earlier version of Search Monkey, so it answers each question on its own, without the ones before it."
    : waiting ? "The monkey is answering. You can ask a follow-up question after that."
      : lastTurn ? "The monkey remembers this conversation, so “And the year before?” is enough. To ask about something else, start a new conversation."
        : "Enter sends it, Shift+Enter starts a new line. After the answer, you can ask follow-up questions.");
}

async function refreshQuestions(now) {
  const query = new URLSearchParams({ q: now.q, limit: PAGE, offset: now.page * PAGE, wrong: now.wrong });
  $("wrong-only").checked = now.wrong;
  const { questions, total } = await api(`/api/questions?${query}`);
  if (location.hash !== shownAs) return;
  const editable = Boolean(checks?.editable);
  drawList($("all-questions"), questions.map((q) => ({ ...q, editable })), (q) => q.id, drawKept);
  if (!now.q && !now.wrong) {
    drawNow("questions-now", total ? plural(total, "question") : "No questions yet", total ? "The newest are first." : "They appear here once somebody asks.",
      about.marked_wrong ? `${plural(about.marked_wrong, "answer")} marked wrong.` : "");
  }
  setText("questions-shown", total ? plural(total, "question") : now.q || now.wrong ? "No questions match." : "No questions yet.");
  drawPager("questions-pager", total, now, (page) => address("questions", { q: now.q, wrong: now.wrong || "", page }));
}

// --- what an agent that searches by meaning has learned

const LOOK_AGAIN_MS = 30000; // these replies are large, and seldom change
const CUTS = { passages: "Passages of about 1,200 characters", sentences: "Whole sentences, as many as fit in a passage", pages: "Whole pages", custom: "In a way made for these documents" };
const looked = new Map(); // by path, the last reply and when it came

async function lookAt(path) {
  const last = looked.get(path);
  if (last && Date.now() - last.at < LOOK_AGAIN_MS) return last.found;
  const found = await api(path);
  looked.clear(); // only the one on the page is kept
  looked.set(path, { found, at: Date.now() });
  return found;
}

async function refreshLearned(now) {
  const where = now.doc ? "one-problem" : "learned-problem";
  $("learned-parts").hidden = !about.search;
  if (!about.search) return setText(where, "This monkey runs an earlier version of Search Monkey. Upgrade it on its page in the control plane to see what it learned.");
  let found;
  try {
    const query = new URLSearchParams({ limit: PAGE, offset: now.page * PAGE });
    found = await lookAt(now.doc ? `/api/learned/${encodeURIComponent(now.doc)}?${query}` : "/api/learned");
  } catch (error) {
    if (error instanceof NeedsToken || error instanceof TypeError) throw error; // the page says so by itself
    if (location.hash !== shownAs) return;
    if (now.doc) for (const id of ["one-title", "one-counts", "one-empty"]) setText(id, "");
    if (now.doc) $("one-pieces").replaceChildren();
    return setText(where, error.message);
  }
  if (location.hash !== shownAs) return;
  setText(where, "");
  if (now.doc) drawLearnedFrom(found, now);
  else drawLearned(found, now);
}

function drawLearned({ documents, pieces, numbers, model, provider, chunks }, now) {
  const words = now.q.toLowerCase().split(/\s+/).filter(Boolean);
  const matching = documents.filter((doc) => words.every((word) => `${doc.path} ${doc.title}`.toLowerCase().includes(word)));
  setText("learned-counts", `${pieces.toLocaleString()} ${pieces === 1 ? "piece" : "pieces"} from ${plural(documents.length, "document")}`);
  drawList($("learned-list"), matching.slice(now.page * PAGE, (now.page + 1) * PAGE), (doc) => doc.doc_id, drawLearnedDocument);
  setText("no-learned", documents.length ? "No documents match this search." : "Nothing yet. Pieces appear here once the monkey has read its documents.");
  $("no-learned").hidden = matching.length > 0;
  drawPager("learned-pager", matching.length, now, (page) => learnedLink({ q: now.q, page }));
  factList($("learned-facts"), [
    ["Embedding model", `${model} (${provider})`], ["Cut into", CUTS[chunks] || chunks],
    ["Numbers for each piece", numbers ? numbers.toLocaleString() : "None yet"], ["Kept in", "LanceDB, in the monkey's own folder"],
  ]);
}

function drawLearnedDocument({ doc_id: doc, title, path, pages, pieces, waiting }) {
  const item = element("li", "line");
  const name = element("div");
  name.append(linkTo(learnedLink({ doc }), title), element("p", "under", path));
  const meta = element("p", "meta");
  if (waiting) meta.append(element("span", "warn", `${plural(waiting, unit(path))} still to learn`));
  else if (!pieces) meta.append(element("span", "bad", "No text found in it"));
  meta.append(element("span", "", plural(pages, unit(path))), element("span", "", `${pieces.toLocaleString()} ${pieces === 1 ? "piece" : "pieces"}`));
  item.append(name, meta);
  return item;
}

function drawPiece({ place, text, title, doc_id: doc }) {
  const item = element("li");
  const meta = element("p", "meta");
  if (title) meta.append(linkTo(learnedLink({ doc }), title));
  meta.append(element("span", "", place.replace(/^p\. /, "page ")));
  item.append(meta, element("p", "piece", text));
  return item;
}

function drawLearnedFrom({ title, path, total, empty, waiting, pieces }, now) {
  setText("one-title", title);
  setText("one-counts", `${path}: ${total.toLocaleString()} ${total === 1 ? "piece" : "pieces"}${waiting ? `, and ${plural(waiting, unit(path))} still to learn` : ""}`);
  const some = empty.slice(0, 20).join(", ") + (empty.length > 20 ? " and more" : "");
  setText("one-empty", empty.length ? `No text on ${unit(path)}${empty.length === 1 ? "" : "s"} ${some}, so nothing on ${empty.length === 1 ? "it" : "them"} can be found. A scan or a picture can be the reason.` : "");
  $("one-empty").hidden = !empty.length;
  $("one-pieces").hidden = !pieces.length;
  drawList($("one-pieces"), pieces.map((piece, i) => ({ ...piece, at: now.page * PAGE + i })), (piece) => piece.at, drawPiece);
  drawPager("one-pager", total, now, (page) => learnedLink({ doc: now.doc, page }));
}

function drawKept(question, old) {
  const item = drawQuestion(question, old);
  if (question.editable && question.feedback?.right === false && !question.feedback.done) {
    const actions = bar(button("Add a note", () => { location.hash = address("notes", { tab: "facts" }); $("note-new").click(); }),
      button("Done with this", async () => { await api(`/api/questions/${question.id}/done`, { method: "POST" }); await poll(); }));
    item.querySelector(".body").append(actions);
  }
  if (question.editable && question.finished_at && !question.follows) { // test questions are asked alone
    const button = element("button", "", "Add to test questions");
    button.type = "button";
    button.addEventListener("click", () => {
      answered = { question: question.question, answer: question.answer, correction: question.feedback?.right === false ? question.feedback.text : "" };
      location.hash = address("pair", { start: question.question });
    });
    item.querySelector(".body").prepend(bar(button));
  }
  return item;
}

// How the test questions went.
const HEALTH = {
  healthy: ["good", "Healthy"], deteriorating: ["warn", "Deteriorating"],
  poor: ["bad", "Poor"], unknown: ["", "Not checked yet"],
};
const runDetails = new Map(); // a finished check never changes
let checks = null;
let answered = null; // the user's question that a test question is made from, with the monkey's answer
let editing = null; // { at, version, questions, index, origin, was } from when the form was opened
let news = {}; // { text, question }: what was just done, to say in the list
let just = null; // the question that was just saved

function progress(state) {
  const { running } = state;
  if (running) {
    return running.waiting ? "A check is waiting for users' questions or new files to finish"
      : `${running.trial ? "Trial" : "Checking"}, question ${Math.max(1, running.position)} of ${running.total}`;
  }
  if (state.requested) return "Starting";
  if (state.next_run_at) return `${state.skipped_at ? `Nothing had changed ${time(state.skipped_at)}, so no check. ` : ""}Next ${state.only_after_changes ? "look for changes" : "check"} ${time(state.next_run_at)}`;
  return state.every === "off" ? "No scheduled checks" : "Checks start once there are questions";
}

function drawChecking(state) {
  problem("check-problem", state.error);
  const busy = Boolean(state.running || state.requested);
  for (const button of document.querySelectorAll(".run-now")) {
    button.hidden = !state.questions.length;
    button.disabled = busy;
    setLabel(button, state.running?.trial ? "Trial running" : busy ? "Checking" : "Run now");
  }
}

async function detailsOf(id) {
  if (!runDetails.has(id)) runDetails.set(id, await api(`/api/checks/runs/${encodeURIComponent(id)}`));
  return runDetails.get(id);
}

const lastFinished = (state) => state.runs.find((r) => r.outcome === "finished");

// Each question with how it went in the check that the health comes from.
async function pairsWithResults(state) {
  const last = lastFinished(state);
  const results = last ? (await detailsOf(last.id)).results : [];
  return state.questions.map((pair) => {
    const result = results.find((r) => r.question === pair.question);
    // A result says nothing about an expected answer that was changed after it.
    const same = result && result.answerable === !pair.not_in_documents
      && (pair.not_in_documents || result.expected === pair.expected);
    return { ...pair, editable: state.editable, run: last?.id, result: same ? result : null };
  });
}

function checkOutcome(result) {
  if (!result) return ["", "Not checked yet"];
  if (result.correct) return ["good", "Right"];
  return ["bad", result.error === "It was not asked." ? "Not asked" : result.error ? "Failed" : "Wrong"];
}

// How a skill did: right, of those asked, of all questions that test it.
function skillScore(pairs, id) {
  const own = pairs.filter((pair) => pair.skill === id), asked = own.filter((pair) => pair.result);
  return { questions: own.length, asked: asked.length, right: asked.filter((pair) => pair.result.correct).length, run: asked[0]?.run };
}

const inWords = ({ right, asked, questions }) => (asked ? `${right} of ${plural(asked, "test question")} right` : `${plural(questions, "test question")}, not checked yet`);

// What a result says of the skill that its question tests.
function skillChip(result) {
  return result?.skill ? [element("span", "chip", `Tests the skill “${result.skill.name}”`)] : [];
}

function skillNote({ skill, answer }) {
  if (!skill || !answer) return "";
  return !skill.used ? `This question tests the skill “${skill.name}”, which the monkey was not using in this run.`
    : skill.followed ? `It followed the skill “${skill.name}”, which this question tests.`
      : `It did not say that it followed the skill “${skill.name}”, which this question tests. If that happens often, say more clearly when to use the skill.`;
}

const svg = (tag, attributes, text) => {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  if (text !== undefined) node.textContent = text;
  return node;
};

function drawGauge({ health, healthy, deteriorating }) {
  const [tone, word] = HEALTH[health.status];
  const version = JSON.stringify([health, healthy, deteriorating]);
  if ($("gauge").dataset.version === version) return;
  $("gauge").dataset.version = version;
  const score = health.score === null ? "–" : `${health.score}%`;
  const drawing = svg("svg", { viewBox: "0 0 160 156", role: "img", class: tone,
    "aria-label": health.score === null ? word : `${word}, ${score} correct` });
  const round = 2 * Math.PI * 58;
  drawing.append(svg("circle", { class: "dots", cx: 80, cy: 78, r: 72 }), svg("circle", { class: "track", cx: 80, cy: 78, r: 58 }));
  if (health.total) {
    drawing.append(svg("circle", { class: "arc", cx: 80, cy: 78, r: 58, transform: "rotate(-90 80 78)",
      "stroke-dasharray": `${(round * health.correct) / health.total} ${round}` }));
  }
  for (const limit of [healthy, deteriorating]) {
    drawing.append(svg("line", { x1: 80, x2: 80, y1: 11, y2: 27, transform: `rotate(${limit * 3.6} 80 78)` }));
  }
  drawing.append(svg("text", { x: 80, y: 88 }, score));
  $("gauge").replaceChildren(drawing);
  $("health-word").className = `verdict ${tone}`;
  setText("health-word", word);
  setText("health-detail", health.score === null ? "" : `${health.correct} of ${health.total} right`);
  setText("health-limits", `Healthy from ${healthy}%, deteriorating from ${deteriorating}%`);
}

function tip(link, text) {
  const show = () => {
    const box = link.getBoundingClientRect();
    setText("tip", text);
    $("tip").hidden = false;
    const left = Math.min(Math.max(8, box.left + box.width / 2 - $("tip").offsetWidth / 2), innerWidth - $("tip").offsetWidth - 8);
    $("tip").style.left = `${left + scrollX}px`;
    $("tip").style.top = `${box.bottom + scrollY + 6}px`;
  };
  for (const come of ["pointerenter", "focus"]) link.addEventListener(come, show);
  for (const leave of ["pointerleave", "blur", "click"]) link.addEventListener(leave, () => { $("tip").hidden = true; });
}

// One square for each question, crossed when it went wrong.
function drawCell(pair) {
  const [tone, word] = checkOutcome(pair.result);
  const item = element("li");
  const link = element("a", pair.result ? tone : "unknown", tone === "bad" ? "×" : "");
  link.href = pair.result ? runLink(pair.run, pair.result.id) : "#checks";
  link.setAttribute("aria-label", `${word}: ${pair.question}`);
  tip(link, `${word}: ${pair.question}`);
  item.append(link);
  return item;
}

function drawRow(pair) {
  const { result } = pair;
  const item = element("li", "row");
  const cell = (label, content, className = "clip") => {
    const node = element("p", className);
    if (label) node.append(element("span", "label", `${label} `));
    node.append(...(typeof content === "string" ? rich(content) : [content]));
    item.append(node);
  };
  if (result) {
    const link = element("a", "", pair.question);
    link.href = runLink(pair.run, result.id);
    cell("", link);
  } else cell("", pair.question);
  cell("Expected", pair.not_in_documents ? "Not in the documents" : pair.expected);
  cell("Answered", result ? result.answer || result.error : "–");
  cell("", ...checkOutcome(result).reverse());
  return item;
}

const ROWS = 5;

async function refreshOverview() {
  const state = checks;
  const [pairs, recent, asked] = await Promise.all([
    pairsWithResults(state), api("/api/files?status=ingested&limit=5"), api("/api/questions?limit=5"),
  ]);
  if (location.hash !== shownAs) return;
  drawGauge(state);
  const last = lastFinished(state);
  setText("last-title", last ? `Last check, ${time(last.finished_at)}` : "Last check");
  const how = pairs.map((p) => checkOutcome(p.result)[1]);
  const right = how.filter((w) => w === "Right").length, none = how.filter((w) => w === "Not checked yet").length;
  setText("last-counts", pairs.length ? [`${right} right`, `${pairs.length - right - none} wrong`,
    none && `${none} not checked yet`].filter(Boolean).join(", ") : "");
  drawList($("cells"), pairs, (p) => p.question, drawCell);
  $("no-cells").hidden = pairs.length > 0;
  const skilled = Object.entries(state.skills || {}).map(([id, name]) => [name, skillScore(pairs, id)]).filter(([, score]) => score.asked);
  problem("skills-tested", skilled.length ? `Skills: ${skilled.map(([name, { right, asked }]) => `${name}, ${right} of ${asked} right`).join("; ")}.` : "");
  setText("no-cells", "One square for each test question will show here.");
  setText("next-check", progress(state));
  $("no-trend").hidden = drawChart($("trend"), state, "", 170);

  // Wrong ones first: they are what needs a look.
  const rank = ({ result }) => (!result ? 1 : result.correct ? 2 : 0);
  const top = [...pairs].sort((a, b) => rank(a) - rank(b)).slice(0, ROWS);
  drawList($("top-pairs"), top, (p) => p.question, drawRow);
  $("pair-heads").hidden = $("all-pairs").hidden = !pairs.length;
  $("no-top-pairs").hidden = pairs.length > 0;
  $("first-pair").hidden = !state.editable;
  $("to-improve").hidden = !about.improvements;
  setText("to-improve", `${plural(about.improvements || 0, "improvement")} ${about.improvements === 1 ? "waits" : "wait"} for you`);
  $("first-drafts").hidden = !state.editable || pairs.length > 0;
  setLabel($("all-pairs"), state.editable ? `See and edit all ${pairs.length}` : `See all ${pairs.length}`);

  drawList($("recent-questions"), asked.questions, (q) => q.id, drawQuestion);
  $("no-questions").hidden = asked.total > 0;
  setText("load", `${asked.running} of ${about.concurrent_questions} being answered, ${asked.waiting} waiting`);
  drawList($("recent"), recent.files, (f) => f.path, drawRecent);
  $("no-files").hidden = recent.files.length > 0;
}

// Returns whether there was enough to draw.
function drawChart(box, state, chosen, height) {
  const runs = state.runs.filter((r) => r.outcome === "finished").reverse();
  box.hidden = runs.length < 2; // one point is no history
  if (box.hidden) return false;
  const width = Math.max(240, box.clientWidth);
  const version = JSON.stringify([runs, chosen, width, state.healthy, state.deteriorating]);
  if (box.dataset.version === version) return true;
  const focused = box.contains(document.activeElement);
  box.dataset.version = version;

  const left = 46, right = 14, top = 18, bottom = 24;
  const x = (i) => left + (i * (width - left - right)) / (runs.length - 1);
  const y = (score) => top + ((100 - score) * (height - top - bottom)) / 100;
  const chart = svg("svg", { width, height, role: "group", "aria-label": "Score by check, oldest first" });
  const label = (text, at, down, anchor) => chart.append(svg("text", { x: at, y: down, "text-anchor": anchor }, text));
  for (const score of [0, 100]) {
    chart.append(svg("line", { class: "grid", x1: left, x2: width - right, y1: y(score), y2: y(score) }));
    label(`${score}%`, left - 8, y(score) + 4, "end");
  }
  for (const score of [state.healthy, state.deteriorating]) {
    chart.append(svg("line", { class: "limit", x1: left, x2: width - right, y1: y(score), y2: y(score) }));
  }
  // Where the model, prompt, settings or documents changed.
  let free = 0;
  runs.forEach((run, i) => {
    if (!i || run.setup === runs[i - 1].setup) return;
    const at = (x(i - 1) + x(i)) / 2, words = `Setup ${run.setup}`;
    chart.append(svg("line", { class: "change", x1: at, x2: at, y1: top - 4, y2: y(0) }));
    const from = Math.min(at + 4, width - words.length * 7.5);
    if (from < free) return; // no room for the words
    label(words, from, 11, "start");
    free = from + words.length * 7.5 + 8;
  });
  chart.append(svg("polyline", { class: "line", points: runs.map((r, i) => `${x(i)},${y(100 * r.correct / r.total)}`).join(" ") }));
  runs.forEach((run, i) => {
    const px = x(i), py = y(100 * run.correct / run.total);
    const text = `${run.name || time(run.started_at)}: ${run.score}%, ${run.correct} of ${run.total} right, setup ${run.setup}`;
    const link = svg("a", { href: runLink(run.id), "aria-label": text });
    link.append(svg("circle", { class: "hit", cx: px, cy: py, r: 13 }), svg("rect", { class: "dot", x: px - 5, y: py - 5, width: 10, height: 10 }));
    tip(link, text);
    chart.append(link);
  });
  label(time(runs[0].started_at), left, height - 5, "start");
  label(time(runs.at(-1).started_at), width - right, height - 5, "end");
  box.replaceChildren(chart);
  if (focused) chart.querySelector("a:last-of-type")?.focus();
  return true;
}

function scoreText(run) {
  if (run.outcome === "running") return "Checking";
  if (run.outcome !== "finished") return "Did not finish";
  return `${run.score}%, ${run.correct} of ${run.total} right`;
}

function drawRun(run, old, middle = ["Setup", run.setup ? String(run.setup) : "–"]) {
  const item = element("li");
  const open = run.outcome !== "running";
  const row = element(open ? "a" : "div", "run");
  if (open) row.href = runLink(run.id);
  const cell = (label, text, className) => {
    const node = element("span", className);
    node.append(element("span", "label", label ? `${label} ` : ""), text);
    row.append(node);
  };
  cell("", (run.name ? `${run.name}, ` : "") + time(run.started_at) + (run.trial && middle[0] === "Setup" ? ", trial" : ""), "when");
  cell("", scoreText(run), run.status ? HEALTH[run.status][0] : "");
  cell(...middle);
  cell("Each question", run.avg_seconds === null ? "–" : `${run.avg_seconds} s`);
  cell("Tokens each", run.avg_tokens === null ? "–" : Math.round(run.avg_tokens).toLocaleString());
  item.append(row);
  return item;
}

async function refreshRuns(now) {
  if (now.run) return refreshRun(now);
  const state = checks;
  const { runs, total } = await api(`/api/checks/runs?limit=${PAGE}&offset=${now.page * PAGE}`);
  if (location.hash !== shownAs) return;
  setText("run-progress", progress(state));
  $("compare-link").hidden = total < 2;
  $("history").hidden = state.runs.filter((r) => r.outcome === "finished").length < 2;
  drawChart($("chart"), state, "", 220);
  drawList($("all-runs"), runs, (r) => r.id, drawRun);
  $("no-runs").hidden = total > 0;
  setText("no-runs", state.questions.length ? "No checks yet. Run one now, or wait for the schedule."
    : "Nothing to check yet. Add test questions first.");
  drawPager("runs-pager", total, now, (page) => address("runs", { page }));
}

const NAMES = {
  think: "Thinking", num_ctx: "Context", max_tool_calls: "Most steps", keywords: "Extra search terms", pictures: "Pictures read by", search: "Searches by",
};

function drawSetup(run) {
  const setup = run.setup_details;
  const nodes = [heading(setup ? `Setup ${setup.id}` : "Setup"), element("p", "note what", "The model, prompt, settings and documents that the monkey had for this run.")];
  if (!setup) nodes.push(element("p", "empty", "The check ended before the monkey was asked anything."));
  else {
    const { settings, documents } = setup;
    const facts = [["Model", `${settings.model} (${settings.provider})`]];
    for (const [key, name] of Object.entries(NAMES)) {
      const value = settings[key];
      if (value === "" || value === undefined || value === null) continue;
      facts.push([name, value === true ? "On" : value === false ? "Off"
        : key === "num_ctx" ? `${value.toLocaleString()} tokens` : String(value)]);
    }
    const list = element("dl", "facts");
    factList(list, facts);
    nodes.push(list);
    for (const [title, text] of [["Your prompt", setup.instructions], ["Built-in prompt", setup.prompt],
      [plural(documents.length, "document"), documents.map((d) => d.path).join("\n")]]) {
      if (!text) continue;
      const details = element("details");
      details.append(element("summary", "", title), element("pre", "kept", text));
      nodes.push(details);
    }
  }
  $("setup").replaceChildren(...nodes);
}

function drawChanges(run) {
  const { changes } = run;
  const title = run.trial ? "Against the live monkey" : "Since the check before";
  const nodes = [changes ? heading(title, buttonTo(compareLink(changes.previous, run.id), "Compare the two")) : heading(title),
    element("p", "note what", "Which answers got better or worse, and what was changed in between.")];
  if (!changes) {
    nodes.push(element("p", "empty", run.outcome === "finished" ? "There is no earlier check of the live monkey to compare with." : "It did not finish."));
    return $("changes").replaceChildren(...nodes);
  }
  const groups = [["right_right", "stayed right"], ["right_wrong", "went from right to wrong", "bad"],
    ["wrong_right", "went from wrong to right", "good"], ["wrong_wrong", "stayed wrong"],
    ["added", "added"], ["removed", "removed"]];
  const table = element("dl", "groups");
  for (const [key, text, tone] of groups) {
    const found = changes[key];
    if (!found.length && (key === "added" || key === "removed")) continue;
    const words = element("dd");
    words.append(element("p", found.length ? tone : "", text));
    if (tone) {
      for (const q of found) words.append(element("p", "named", q.question + (q.expected_changed ? " (its expected answer was changed)" : "")));
    }
    table.append(element("dt", "", String(found.length)), words);
  }
  nodes.push(table, element("p", "note", changes.conditions.length
    ? `Also different since then: ${changes.conditions.join(", ")}.`
    : "The model, prompt and documents are the same as then."));
  $("changes").replaceChildren(...nodes);
}

// Where it went wrong, going by the pages that hold the answer.
function pageNote({ sources, pages_read: read = [], steps = [] }) {
  if (!sources?.length || !steps.some((s) => s.at !== undefined)) return "";
  const holding = sources.flatMap((s) => s.pages.map((page) => [s.path, page]));
  const seen = new Set(read.map(String));
  const unread = holding.filter((p) => !seen.has(String(p)));
  if (!unread.length) return "It read every page that holds the answer.";
  const found = new Set(steps.flatMap((s) => s.found || []).map(String));
  const passed = unread.filter((p) => found.has(String(p)));
  if (passed.length) return `Its searches found ${places(passed)}, which holds the answer, but it did not read that.`;
  return `It did not find or read ${places(unread)}, which holds the answer.`;
}

// The answer, why it was marked so, and what the agent did.
function answerParts(result) {
  const parts = [];
  const part = (title, text, tone) => {
    if (!text) return;
    const words = element("p", `answer ${tone || ""}`);
    words.append(...rich(text));
    parts.push(element("h3", "", title), words);
  };
  part("Answered", result.answer);
  part("Error", result.error, "bad");
  const cause = result.cause && result.cause[0].toUpperCase() + result.cause.slice(1);
  part("Skill", skillNote(result));
  part(result.correct ? "Why it was marked right" : "Why it was marked wrong", [cause, result.judge_reason].filter(Boolean).join(". "));
  if (result.steps?.length) {
    const holding = (result.sources || []).flatMap((s) => s.pages.map((page) => [s.path, page]));
    parts.push(element("h3", "", "What the monkey did"), drawTrace(result.steps, result.seconds, holding));
    const note = pageNote(result);
    if (note) parts.push(element("p", "", note));
  } else if (result.steps && result.answer) {
    parts.push(element("h3", "", "What the monkey did"), element("p", "", "It answered without searching or reading anything."));
  }
  return parts;
}

const expectedText = (result) => (result.answerable ? result.expected : "Not in the documents");

// The buttons of a section or an opened answer go at its top.
function bar(...buttons) {
  const node = element("div", "actions");
  node.append(...buttons);
  return node;
}

function heading(title, ...buttons) {
  const node = element("div", "head");
  node.append(element("h2", "", title));
  if (buttons.length) node.append(bar(...buttons));
  return node;
}

function buttonTo(href, text) {
  const link = linkTo(href, text);
  link.className = "button";
  return link;
}

function linkTo(href, text) {
  const link = element("a", "", text);
  link.href = href;
  return link;
}

function drawAnswer(result, old) {
  const item = element("li");
  const details = element("details");
  details.open = old ? old.querySelector("details").open : view().question === result.id;
  const summary = element("summary");
  const meta = element("p", "meta");
  meta.append(element("span", ...checkOutcome(result)), ...skillChip(result));
  if (result.seconds) meta.append(element("span", "", duration(result.seconds)));
  if (result.tokens) meta.append(element("span", "", `${result.tokens.toLocaleString()} tokens`));
  summary.append(element("p", "asked", result.question), meta);
  const body = element("div", "body");
  body.append(bar(buttonTo(questionLink(result.id), "See it in every check")), element("h3", "", "Expected"), element("p", "answer", expectedText(result)), ...answerParts(result));
  details.append(summary, body);
  item.append(details);
  return item;
}

function drawRunSkills({ results }) {
  const names = [...new Set(results.map((r) => r.skill?.name).filter(Boolean))].sort();
  $("run-skills").hidden = !names.length;
  $("run-skill-list").replaceChildren(...names.map((name) => {
    const own = results.filter((r) => r.skill?.name === name);
    const right = own.filter((r) => r.correct).length, followed = own.filter((r) => r.skill.followed).length;
    const item = element("li");
    item.append(element("strong", "", name), element("span", right === own.length ? "good" : "bad", `${right} of ${own.length} right`),
      element("span", "note", own.some((r) => r.skill.used) ? `It said that it followed the skill for ${followed} of ${own.length}` : "Not in use in this run"));
    return item;
  }));
}

async function refreshRun(now) {
  const page = $("run-page");
  let run;
  try {
    run = await detailsOf(now.run);
  } catch (error) {
    if (error instanceof NeedsToken || error instanceof TypeError) throw error;
    run = null;
  }
  if (location.hash !== shownAs) return;
  const version = JSON.stringify([run, now.question, checks.healthy, checks.deteriorating, checks.editable]);
  if (page.dataset.version === version) return;
  const same = page.dataset.run === now.run;
  page.dataset.version = version;
  page.dataset.run = now.run;
  for (const part of [...page.children].slice(2)) part.hidden = !run;
  if (!run) return setText("run-title", "This check is not here, or has not ended yet");
  const started = new Date(run.started_at).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
  setText("run-title", run.name ? `${run.name}, ${started}` : `${run.trial ? "Trial" : "Check"} of ${started}`);
  const finished = run.outcome === "finished";
  const share = finished ? (100 * run.correct) / run.total : 0;
  const [tone, word] = HEALTH[!finished ? "unknown" : share >= checks.healthy ? "healthy" : share >= checks.deteriorating ? "deteriorating" : "poor"];
  $("run-verdict").className = `verdict ${tone}`;
  $("keep").hidden = !run.agent_lines || !finished;
  setText("agent-lines", run.agent_lines || "");
  setText("run-verdict", finished ? `${run.trial ? "Trial, not counted in the health" : word}, ${Math.floor(share)}%, ${run.correct} of ${run.total} right` : "Did not finish");
  setText("run-note", run.note);
  const { search } = run;
  problem("run-search", finished && search && `Searching found the page with the answer for ${search.found} of ${plural(search.questions, "question")} whose pages are known, as the first result for ${search.first}.`);
  problem("run-error", run.error && `${run.trial ? "This trial did not finish." : "This check did not finish, so it does not count."} ${run.error}`);
  $("describe").hidden = !checks.editable;
  if (!same) {
    $("describe").open = false;
    $("describe-name").value = run.name;
    $("describe-note").value = run.note;
    $("describe-problem").textContent = "";
  }
  drawRunSkills(run);
  drawChanges(run);
  drawSetup(run);
  const answers = [...run.results].sort((a, b) => a.correct - b.correct);
  drawList($("answers"), answers, (r) => `${run.id} ${r.id}`, drawAnswer);
  if (now.question) {
    const chosen = [...$("answers").children].find((n) => n.dataset.key === `${run.id} ${now.question}`);
    if (chosen) {
      chosen.querySelector("details").open = true;
      chosen.scrollIntoView({ block: "center" });
      chosen.querySelector("summary").focus({ preventScroll: true });
    }
  }
}

$("describe-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const id = view().run;
  $("describe-problem").textContent = "";
  try {
    const body = JSON.stringify({ name: $("describe-name").value, note: $("describe-note").value });
    await api(`/api/checks/runs/${encodeURIComponent(id)}`, { method: "PUT", body });
    runDetails.delete(id);
    comparisons.clear();
    $("describe").open = false;
    poll();
  } catch (error) {
    $("describe-problem").textContent = `Not saved. ${error.message}`;
  }
});

// Two runs beside each other.
const comparisons = new Map(); // finished checks never change
const runLabel = (run) => `${run.name ? `${run.name}, ` : ""}${time(run.started_at)}, ${run.score ?? Math.floor((100 * run.correct) / run.total)}%, setup ${run.setup}${run.trial ? ", trial" : ""}`;

async function refreshCompare(now) {
  const { runs } = await api("/api/checks/runs?limit=200");
  if (location.hash !== shownAs) return;
  const finished = runs.filter((r) => r.outcome === "finished");
  const after = now.after || finished[0]?.id || "";
  const before = now.before || (finished.find((r) => r.id !== after && !r.trial) || finished.find((r) => r.id !== after))?.id || "";
  let found = null, failed = finished.length < 2 ? "Two finished checks are needed to compare." : "";
  if (!failed) {
    const key = `${before} ${after}`;
    try {
      if (!comparisons.has(key)) comparisons.set(key, await api(`/api/checks/compare?${new URLSearchParams({ before, after })}`));
      found = comparisons.get(key);
    } catch (error) {
      if (error instanceof NeedsToken || error instanceof TypeError) throw error;
      failed = "One of these checks is not here any more. Choose another.";
    }
    if (location.hash !== shownAs) return;
  }
  problem("compare-problem", failed);
  $("compare-found").hidden = !found;
  const listed = [...finished];
  for (const run of found ? [found.before, found.after] : []) {
    if (!listed.some((r) => r.id === run.id)) listed.push(run); // older than those listed
  }
  for (const [id, chosen] of [["compare-before", before], ["compare-after", after]]) {
    const version = JSON.stringify([listed, chosen]);
    if ($(id).dataset.version === version || document.activeElement === $(id)) continue;
    $(id).dataset.version = version;
    $(id).replaceChildren(...listed.map((run) => new Option(runLabel(run), run.id)));
    $(id).value = chosen;
  }
  if (found) drawComparison(found);
}

function drawComparison(found) {
  const page = $("compare-found");
  const version = JSON.stringify(found);
  if (page.dataset.version === version) return;
  page.dataset.version = version;
  const { questions, worse, better, totals } = found;
  const more = better - worse;
  setText("compare-verdict", !questions.length ? "These two share no questions, so they cannot be compared."
    : found.before.id === found.after.id ? "This is the same check twice."
      : more ? `The second got ${Math.abs(more)} ${more > 0 ? "more" : "fewer"} right, of the ${plural(questions.length, "question")} they share.`
        : `Both got the same number right, of the ${plural(questions.length, "question")} they share.`);
  $("compare-verdict").className = `verdict ${more > 0 ? "good" : more < 0 ? "bad" : ""}`;
  setText("compare-chance", !more ? ""
    : found.could_be_chance ? "This could be chance: the same monkey asked twice can differ this much. More test questions, or running both again, would tell."
      : "This is more than chance would usually give.");
  const number = (value, unit) => (value === null ? "–" : `${Math.round(value * 10) / 10}${unit}`);
  const share = (n) => (questions.length ? `${Math.floor((100 * n) / questions.length)}%, ${n} of ${questions.length}` : "–");
  const rows = [["", "Before", "After"],
    ["Right", share(totals.before.correct), share(totals.after.correct)],
    ["Each question", number(totals.before.avg_seconds, " s"), number(totals.after.avg_seconds, " s")],
    ["Tokens each", ...[totals.before, totals.after].map((t) => (t.avg_tokens === null ? "–" : Math.round(t.avg_tokens).toLocaleString()))]];
  $("totals").replaceChildren(...rows.map((cells, r) => {
    const row = element("tr");
    row.append(...cells.map((text, c) => {
      const cell = element(r && c ? "td" : "th", "", text);
      if (!(r && c) && text) cell.scope = r ? "row" : "col";
      return cell;
    }));
    return row;
  }));
  $("left-out").replaceChildren(...(found.left_out.length ? [element("h3", "", "Left out")] : []),
    ...found.left_out.map((q) => element("p", "named", `${q.question} (${q.why})`)));
  drawSetupChanges(found);
  const changed = questions.filter((q) => q.before.correct !== q.after.correct);
  const same = questions.filter((q) => q.before.correct === q.after.correct);
  setText("flipped-title", changed.length ? `${plural(changed.length, "answer")} went from right to wrong or back` : "No answer went from right to wrong or back");
  const keyed = (q) => `${found.before.id} ${found.after.id} ${q.id}`;
  drawList($("flipped"), changed, keyed, drawTwo);
  drawList($("unchanged"), same, keyed, drawTwo);
  $("same-answers").hidden = !same.length;
  $("same-answers").querySelector("summary").textContent = `${plural(same.length, "question")} with the same result`;
}

function drawTwo(q, old) {
  const item = element("li");
  const details = element("details");
  details.open = Boolean(old?.querySelector("details").open);
  const summary = element("summary");
  const meta = element("p", "meta");
  const [toneBefore, wordBefore] = checkOutcome(q.before), [toneAfter, wordAfter] = checkOutcome(q.after);
  meta.append(element("span", toneBefore, `Before: ${wordBefore}`), element("span", toneAfter, `After: ${wordAfter}`));
  summary.append(element("p", "asked", q.question), meta);
  const body = element("div", "body");
  body.append(bar(buttonTo(questionLink(q.id), "See it in every check")), element("h3", "", "Expected"), element("p", "answer", expectedText(q)));
  const both = element("div", "pair");
  for (const [title, tone, result] of [["Before", toneBefore, q.before], ["After", toneAfter, q.after]]) {
    const side = element("section");
    side.append(element("h3", tone, `${title}: ${checkOutcome(result)[1]}`), ...answerParts(result));
    both.append(side);
  }
  body.append(both);
  details.append(summary, body);
  item.append(details);
  return item;
}

const settingText = (value) => (value === true ? "on" : value === false ? "off" : value === null || value === "" ? "none" : String(value));

// Removed and added words, with long stretches that stayed the same cut short.
function drawWords(parts) {
  const box = element("pre", "kept");
  parts.forEach(([kind, text], i) => {
    if (kind !== "same") return box.append(element(kind === "added" ? "ins" : "del", "", text));
    const lead = i ? 80 : 0, tail = i < parts.length - 1 ? 80 : 0;
    if (text.length <= lead + tail + 40) return box.append(text);
    if (lead) box.append(text.slice(0, lead));
    box.append(element("span", "skip", " … "));
    if (tail) box.append(text.slice(-tail));
  });
  return box;
}

function drawSetupChanges({ before, after, setup }) {
  const nodes = [heading("What was different", buttonTo(runLink(before.id), "Open first run"), buttonTo(runLink(after.id), "Open second run")),
    element("p", "note what", "The settings and documents that were changed between the two runs.")];
  if (setup.settings.length) {
    const table = element("table");
    for (const { name, before: was, after: now } of setup.settings) {
      const row = element("tr");
      const label = element("th", "", { model: "Model", provider: "Provider", code_sha: "search-monkey itself", ...NAMES }[name] || name);
      label.scope = "row";
      row.append(label, ...(name === "code_sha" ? [element("td", "", "another version"), element("td")]
        : [element("td", "", settingText(was)), element("td", "", settingText(now))]));
      table.append(row);
    }
    nodes.push(table);
  }
  for (const [title, words] of [["Your prompt", setup.instructions], ["Built-in prompt", setup.prompt]]) {
    if (words) nodes.push(element("h3", "", title), drawWords(words));
  }
  for (const [kind, paths] of Object.entries(setup.documents)) {
    if (paths.length) nodes.push(element("h3", "", `${plural(paths.length, "document")} ${kind}`), element("pre", "kept", paths.join("\n")));
  }
  if (nodes.length === 1) nodes.push(element("p", "empty", "Nothing: the model, prompt, settings and documents are the same."));
  $("setup-changes").replaceChildren(...nodes);
}

// A run with another model or prompt, which the live agent does not notice.
let tryingFrom = null; // the live model and prompt that the form was filled from

function fillTrial(live) {
  tryingFrom = JSON.stringify(live);
  $("try-model").value = live.model;
  $("try-prompt").value = live.instructions;
  $("try-problem").textContent = "";
}

async function refreshTry(now) {
  const state = checks;
  const { runs, total } = await api(`/api/checks/runs?trials=only&limit=${PAGE}&offset=${now.page * PAGE}`);
  if (location.hash !== shownAs) return;
  const { live, running } = state;
  const count = state.questions.length;
  if (tryingFrom !== JSON.stringify(live)) fillTrial(live);
  problem("try-closed", !state.editable ? "Changes from this page are turned off, trials too. Set server.page_edits in the monkey's file to allow them."
    : count ? "" : "Add test questions first: a trial asks those.");
  const busy = Boolean(running || state.requested);
  $("try-form").hidden = !state.editable || !count;
  $("start-trial").disabled = busy;
  setLabel($("start-trial"), busy && !running?.trial ? "A check is running" : "Start trial");
  setText("try-provider", `Now ${live.model}. The provider stays ${live.provider}.`);
  setText("try-cost", live.provider === "ollama"
    ? `Asks ${plural(count, "question")}. Another model must be installed in Ollama already, and answers to users may be slower meanwhile.`
    : `Asks ${plural(count, "question")}, with several model calls for each, from the same quota as users' questions.`);
  $("try-running").hidden = !running?.trial;
  if (running?.trial) {
    setText("try-progress", state.stopping ? "Stopping after this question" : `${progress(state)}, with ${running.model}`);
    $("try-bar").value = Math.max(0, running.position - 1) / running.total;
    $("stop-trial").disabled = state.stopping;
    $("stop-trial").hidden = !state.editable;
  }
  drawList($("trials"), runs, (r) => r.id, (run, old) => drawRun(run, old, ["Model", run.model]));
  $("no-trials").hidden = total > 0;
  drawPager("trials-pager", total, now, (page) => address("try", { page }));
}

$("try-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if ($("start-trial").disabled) return;
  $("start-trial").disabled = true;
  $("try-problem").textContent = "";
  try {
    const body = JSON.stringify({ model: $("try-model").value, meta_prompt: $("try-prompt").value });
    const was = await mark("trying");
    checks = await api("/api/checks/try", { method: "POST", body });
    expect("trying", "#try", { was });
  } catch (error) {
    $("try-problem").textContent = `Not started. ${error.message}`;
  }
  poll();
});
$("reset-trial").addEventListener("click", () => fillTrial(checks.live));
$("stop-trial").addEventListener("click", async () => {
  try {
    checks = await api("/api/checks/try/stop", { method: "POST" });
  } catch (error) {
    $("try-problem").textContent = error.message;
  }
  poll();
});
$("copy-lines").hidden = !navigator.clipboard;
$("copy-lines").addEventListener("click", () => copyText($("copy-lines"), $("agent-lines").textContent));

function chooseRuns(before, after) {
  if (before && after) location.hash = compareLink(before, after);
}
for (const id of ["compare-before", "compare-after"]) {
  $(id).addEventListener("change", () => chooseRuns($("compare-before").value, $("compare-after").value));
}
$("compare-swap").addEventListener("click", () => chooseRuns($("compare-after").value, $("compare-before").value));

// One test question in every run it was part of.
async function refreshQuestion(now) {
  const page = $("question");
  let found = null;
  try {
    found = await api(`/api/checks/questions/${encodeURIComponent(now.question)}?limit=${PAGE}&offset=${now.page * PAGE}`);
  } catch (error) {
    if (error instanceof NeedsToken || error instanceof TypeError) throw error;
  }
  if (location.hash !== shownAs) return;
  for (const part of [...page.children].slice(2)) part.hidden = !found;
  if (!found?.results.length) return setText("question-title", "No finished check has this question");
  const text = found.results[0].question;
  const there = checks?.editable && checks.questions.some((pair) => pair.question === text);
  $("question-tabs").hidden = !there;
  drawLinks("question-tabs", [[questionLink(now.question), "How it went", true], [pairLink(text), "Edit"]]);
  const { results, total, correct } = found;
  setText("question-title", results[0].question);
  setText("question-verdict", `Right in ${correct} of ${plural(total, "check")}`);
  drawList($("question-cells"), [...results].reverse(), (r) => r.run.id, drawQuestionCell);
  setText("question-note", "Oldest first. A mark on the left edge shows where the setup changed. Trials are not included.");
  const entries = results.map((r, i) => ({ ...r, newSetup: Boolean(results[i + 1]) && results[i + 1].run.setup !== r.run.setup }));
  const cells = [...$("question-cells").children];
  entries.forEach((r, i) => cells[cells.length - 1 - i].classList.toggle("new-setup", r.newSetup));
  drawList($("question-results"), entries, (r) => `${now.question} ${r.run.id}`, drawInRun);
  drawPager("question-pager", total, now, (to) => questionLink(now.question, to));
}

function drawQuestionCell(result) {
  const [tone, word] = checkOutcome(result);
  const item = element("li");
  const link = linkTo(runLink(result.run.id, result.id), tone === "bad" ? "×" : "");
  link.className = tone;
  const text = `${word}, ${result.run.name || time(result.run.started_at)}, setup ${result.run.setup}`;
  link.setAttribute("aria-label", text);
  tip(link, text);
  item.append(link);
  return item;
}

function drawInRun(result, old) {
  const item = element("li");
  const details = element("details");
  details.open = Boolean(old?.querySelector("details").open);
  const summary = element("summary");
  const meta = element("p", "meta");
  meta.append(element("span", ...checkOutcome(result)), element("span", "", `Setup ${result.run.setup}${result.newSetup ? ", changed here" : ""}`),
    element("span", "", result.run.model), ...skillChip(result));
  if (result.seconds) meta.append(element("span", "", duration(result.seconds)));
  if (result.tokens) meta.append(element("span", "", `${result.tokens.toLocaleString()} tokens`));
  summary.append(element("p", "asked", result.run.name ? `${result.run.name}, ${time(result.run.started_at)}` : time(result.run.started_at)), meta);
  const body = element("div", "body");
  body.append(bar(buttonTo(runLink(result.run.id, result.id), "Open this run")), element("h3", "", "Expected"), element("p", "answer", expectedText(result)), ...answerParts(result));
  details.append(summary, body);
  item.append(details);
  return item;
}

const DAYS = { off: "Off", day: "Every day" };

function schedule({ every, at, only_after_changes: changed }) {
  if (every === "off") return "Off";
  const interval = /^(\d+)\s*([mhd])$/.exec(every);
  const when = interval ? `Every ${plural(Number(interval[1]), { m: "minute", h: "hour", d: "day" }[interval[2]])}`
    : `${DAYS[every] || `Every ${every[0].toUpperCase()}${every.slice(1)}`} at ${at}`;
  return changed ? `${when}, only if something changed` : when;
}

const sourceLines = (sources) => sources.map((s) => `${s.path}: ${s.pages.join(", ")}`).join("\n");

function drawPair(pair) {
  const item = element("li");
  const text = element("div");
  const line = (label, value) => {
    const node = element("p", "answer");
    node.append(element("span", "label", `${label} `), ...rich(value));
    text.append(node);
  };
  const asked = element("p", "asked");
  if (pair.editable) asked.append(linkTo(pairLink(pair.question), pair.question));
  else asked.textContent = pair.question;
  text.append(asked);
  line("Expected", pair.not_in_documents ? "Not in the documents" : pair.expected);
  if (pair.result && !pair.result.correct && pair.result.answer) line("Answered", pair.result.answer);
  if (pair.sources.length) text.append(element("p", "note", sourceLines(pair.sources)));
  const [tone, word] = checkOutcome(pair.result);
  const how = element(pair.result ? "a" : "span", tone, word);
  if (pair.result) how.href = questionLink(pair.result.id);
  const skill = checks?.skills?.[pair.skill];
  const own = pair.origin === "agent";
  const outcome = element("p", "meta");
  outcome.append(how, ...(own ? [element("span", "chip", "Added by the monkey, read by nobody yet")] : []), ...(skill ? [element("span", "chip", `Tests the skill “${skill}”`)] : []));
  text.append(outcome);
  item.append(text);
  if (pair.editable) {
    const more = element("span", "more", "›");
    more.setAttribute("aria-hidden", "true");
    item.append(more);
    item.className = "opens";
    item.addEventListener("click", (event) => {
      if (!event.target.closest("a") && !String(getSelection())) location.hash = pairLink(pair.question);
    });
  }
  return item;
}

let whyShown = false;
const tested = (every, changed = false) => ({ every, only_after_changes: changed });

// What the file says stays a choice, if it is none of the usual.
function drawEvery(state) {
  const now = JSON.stringify(tested(state.every, state.only_after_changes && state.every !== "off"));
  const choices = [tested("day"), tested("day", true), tested("monday"), tested("off")].map((choice) => JSON.stringify(choice));
  if (!choices.includes(now)) choices.unshift(now);
  $("test-every").replaceChildren(...choices.map((value) => {
    const choice = JSON.parse(value);
    const option = element("option", "", choice.every === "off" ? "Only when I choose Run now" : schedule({ ...choice, at: state.at }));
    option.value = value;
    return option;
  }));
  $("test-every").value = now;
}

async function refreshPairs(now = view()) {
  const state = checks;
  const pairs = await pairsWithResults(state);
  if (state !== checks || location.hash !== shownAs) return; // something newer was drawn meanwhile
  const { score, correct, total, checked_at: when } = state.health;
  drawNow("checks-now", score === null ? "Not tested yet" : `${correct} of ${plural(total, "test question")} right`,
    score === null ? "A test shows whether its answers are right." : `Tested ${time(when)}.`,
    score !== null && correct < total ? `${plural(total - correct, "answer")} wrong.` : "");
  factList($("check-facts"), [["Now", progress(state)],
    ["Healthy", `${state.healthy}% or more`], ["Deteriorating", `${state.deteriorating}% or more`],
    ["Keep runs", state.keep_runs === "all" ? "All" : plural(parseInt(state.keep_runs, 10), "day")],
    ["Where they are from", origins(state.origins)], ["Set in", state.file]]);
  if (!pairs.length && !whyShown) $("why").open = true; // for someone who begins; later it is there to look up
  whyShown = true;
  $("not-testing").hidden = !state.editable || !pairs.length || state.every !== "off";
  $("test-every").disabled = !state.editable;
  if (document.activeElement !== $("test-every")) drawEvery(state);
  $("tell-users").disabled = !state.editable;
  if (document.activeElement !== $("tell-users")) $("tell-users").value = state.tell_users;
  drawList($("pair-list"), pairs, (q) => q.question, drawPair);
  $("no-pairs").hidden = pairs.length > 0;
  for (const node of $("pair-list").children) node.classList.toggle("just", node.dataset.key === just);
  $("add-pair").hidden = $("to-drafts").hidden = !state.editable;
  $("to-drafts").classList.toggle("primary", !pairs.length); // the easy way to begin
  $("add-pair").classList.toggle("primary", pairs.length > 0);
  const improving = now.tab === "improvements", timing = now.tab === "schedule";
  $("checks-list").hidden = timing || improving;
  $("checks-schedule").hidden = !timing;
  $("checks-improve").hidden = !improving;
  drawCheckTabs(now.tab, about.improvements);
  if (improving) { // that has a main button of its own
    for (const id of ["add-pair", "to-drafts"]) $(id).classList.remove("primary");
    await refreshImprovements(now);
  }
  setText("pairs-note", state.editable ? "Changes count from the next check."
    : "Changes from this page are turned off. Edit the file named above, or set server.page_edits in the monkey's file.");
}

function drawCheckTabs(tab, waiting) {
  drawLinks("checks-tabs", [["#checks", `Questions (${checks.questions.length})`, !["schedule", "improvements"].includes(tab)],
    [improveLink(), waiting ? `Improvements (${waiting})` : "Improvements", tab === "improvements"],
    [address("checks", { tab: "schedule" }), "When and how", tab === "schedule"]]);
}

const origins = ({ user, drafted, written, agent }) => [user && `${user} really asked by users`, drafted && `${drafted} drafted by a model`,
  written && `${written} written by hand`, agent && `${agent} added by the monkey itself`].filter(Boolean).join(", ") || "None yet";

// Drafts, decided on one at a time beside the pages they are from.
const DRAFT_KINDS = {
  user: "A question that somebody asked", page: "A question about one page", two: "A question about two documents",
  missing: "A question that the documents do not answer", skill: "A question for this skill",
};
let draftShown = null; // the draft on the page, which is not drawn again while someone changes it

/** How many questions to write: a few to pick from, one already picked. The button says the number. */
function offerCounts(counts, usual) {
  $("draft-counts").replaceChildren(...counts.map((count) => {
    const pick = element("input");
    pick.type = "radio";
    pick.name = "draft-count";
    pick.value = count;
    pick.checked = count === usual;
    pick.addEventListener("change", sayCount);
    const label = element("label");
    label.append(pick, element("span", "", String(count)));
    return label;
  }));
  sayCount();
}

const pickedCount = () => Number($("draft-counts").querySelector(":checked").value);
const sayCount = () => setText("write-drafts", `Write ${pickedCount()} questions`);

const tests = (skill) => checks?.questions.filter((pair) => pair.skill === skill).length || 0;

async function refreshDrafts() {
  const state = await api("/api/checks/drafts");
  if (location.hash !== shownAs) return;
  await drawDrafts(state);
}

async function drawDrafts(state) {
  const { running, counts } = state;
  const skill = view().skill, name = checks?.skills?.[skill];
  const drafts = skill ? state.drafts.filter((d) => d.skill === skill) : state.drafts;
  const offered = skill ? "skill" : "all";
  if ($("draft-counts").dataset.for !== offered) {
    $("draft-counts").dataset.for = offered;
    offerCounts(skill ? [3, 5, 10, 20] : [10, 20, 40], skill ? 5 : 40);
  }
  setText("drafts-title", skill ? "Test a skill" : "Draft questions");
  setText("drafts-skill-name", name ?? "");
  $("drafts-skill-name").hidden = !skill || !name;
  $("drafts-what").hidden = Boolean(skill);
  $("drafts-skill-what").hidden = !skill;
  $("drafts-leave").hidden = !skill || Boolean(running);
  setText("drafts-leave", drafts.length || tests(skill) ? "Back to the skill" : "Not now");
  $("drafts-leave").href = tests(skill) || drafts.length ? skillLink(skill) : "#notes";
  problem("drafts-problem", !state.editable ? "Changes from this page are turned off, drafts too. Set server.page_edits in the monkey's file to allow them." : state.error);
  $("draft-form").hidden = !state.editable;
  $("write-drafts").hidden = $("draft-count").hidden = Boolean(running);
  $("stop-drafts").hidden = !running;
  const now = running && (running.waiting ? `Written ${running.written} of ${running.wanted}, waiting for users' questions or a check to finish`
    : `Writing, ${running.written} of ${running.wanted} done`);
  if (skill) setText("drafts-state", [now, drafts.length && `${drafts.length} to decide`, tests(skill) && `${plural(tests(skill), "question")} ${tests(skill) > 1 ? "test" : "tests"} this skill`].filter(Boolean).join(". "));
  else setText("drafts-state", [now, counts.open + counts.good + counts.dropped > 0 && `${counts.open} to decide, ${counts.good} good, ${counts.dropped} dropped`].filter(Boolean).join(". "));
  $("draft").hidden = !drafts.length;
  if (!drafts.length) { draftShown = null; return; }
  if (drafts.some((d) => d.id === draftShown?.id)) return;
  const draft = await api(`/api/checks/drafts/${encodeURIComponent(drafts[0].id)}`);
  draftShown = draft;
  const tested = checks?.skills?.[draft.skill];
  setText("draft-title", draft.kind === "skill" && tested && !skill ? `A question for the skill “${tested}”` : DRAFT_KINDS[draft.kind]);
  setText("draft-problem", "");
  const words = [element("h3", "", "Question"), element("p", "asked", draft.question), element("h3", "", "Expected answer"),
    element("p", "answer", draft.sources.length ? draft.expected : "Not found: the documents do not say")];
  if (draft.not_on_pages.length) words.push(element("p", "warn", `Check this: ${draft.not_on_pages.join(", ")} ${draft.not_on_pages.length > 1 ? "are" : "is"} not on the page. It may be calculated, or wrong.`));
  if (draft.given) words.push(element("h3", "", "What the monkey answered then"), element("p", "answer", draft.given));
  $("draft-words").replaceChildren(...words);
  $("draft-pages").replaceChildren(...(draft.sources.length ? [] : [element("p", "note", draft.pages.length ? "These pages come closest. If one of them has the answer, fix the question or drop it." : "No page has any of these words.")]),
    ...draft.pages.map(drawDraftPage));
  $("draft-pages").querySelectorAll("mark").forEach((mark) => { const box = mark.closest(".page-text"); box.scrollTop = mark.offsetTop - box.offsetTop - 60; });
  $("fix-question").value = draft.question;
  $("fix-expected").value = draft.expected;
  $("fix-missing").checked = !draft.sources.length;
  $("fix-sources").value = sourceLines(draft.sources.map((s) => ({ path: s.path, pages: [s.page] })));
  fixDraft(false);
}

function drawDraftPage({ path, page, text, quote }) {
  const box = element("div");
  box.append(element("h3", "", `${path}, ${unit(path)} ${page}`));
  if (text === null) box.append(element("p", "note", "This page is not here any more."));
  else {
    const body = element("div", "page-text");
    body.tabIndex = 0; // so that it scrolls with the keyboard
    body.setAttribute("role", "region");
    body.setAttribute("aria-label", `Text of ${path}, ${unit(path)} ${page}`);
    const [start, end] = whereIs(quote, text);
    body.append(text.slice(0, start), ...(end > start ? [element("mark", "", text.slice(start, end))] : []), text.slice(end));
    box.append(body);
  }
  return box;
}

// Letters and digits alone are compared, as the server does when it checks the quote.
function whereIs(quote, text) {
  const places = [];
  let letters = "";
  for (let i = 0; i < text.length; i += 1) {
    if (/[\p{L}\p{N}]/u.test(text[i])) { places.push(i); letters += text[i].toLowerCase()[0]; }
  }
  const wanted = [...(quote || "")].filter((c) => /[\p{L}\p{N}]/u.test(c)).map((c) => c.toLowerCase()[0]).join("");
  const at = wanted ? letters.indexOf(wanted) : -1;
  return at < 0 ? [0, 0] : [places[at], places[at + wanted.length - 1] + 1];
}

function fixDraft(on) {
  $("draft-fields").hidden = !on;
  $("draft-words").hidden = $("draft-help").hidden = on;
  $("draft-fix").hidden = on;
  $("draft-good").textContent = on ? "Save as good" : "Good";
  $("fix-answer").hidden = $("fix-missing").checked;
  if (on) $("fix-question").focus();
}

async function decide(decision) {
  const buttons = ["draft-good", "draft-drop"].map($);
  if (!draftShown || buttons[0].disabled) return;
  buttons.forEach((button) => { button.disabled = true; });
  setText("draft-problem", "");
  try {
    const body = { decision };
    if (decision === "good" && !$("draft-fields").hidden) {
      const missing = $("fix-missing").checked;
      Object.assign(body, { question: $("fix-question").value, not_in_documents: missing },
        missing ? {} : { expected: $("fix-expected").value, sources: readSources($("fix-sources").value) });
    }
    const state = await api(`/api/checks/drafts/${encodeURIComponent(draftShown.id)}`, { method: "POST", body: JSON.stringify(body) });
    if (decision === "good") checks = await api("/api/checks");
    await drawDrafts(state);
    if (!$("draft").hidden) $("draft-good").focus({ preventScroll: true });
  } catch (error) {
    setText("draft-problem", `Not saved. ${error.message}`);
  }
  buttons.forEach((button) => { button.disabled = false; });
}

$("draft-good").addEventListener("click", () => decide("good"));
$("draft-drop").addEventListener("click", () => decide("drop"));
$("draft-fix").addEventListener("click", () => fixDraft(true));
$("fix-missing").addEventListener("change", () => { $("fix-answer").hidden = $("fix-missing").checked; });
$("draft-fields").addEventListener("submit", (event) => { event.preventDefault(); decide("good"); });
/** People started this. If they are elsewhere when it is done, a notice leads back: see notify.js. */
const expect = (kind, link, more = {}) => notify.expect(kind, { name: about.name, base: BASE, link: `${BASE}/${link}`, ...more });
const mark = (kind) => notify.mark(kind, { base: BASE });
// Only this page knows which job is open.
notify.showing = ({ kind, base, job }) => kind === "job" && base === BASE && view().name === "job" && !$("job-run").hidden && $("job-title").textContent === job;

async function changeDrafting(path, body) {
  try {
    await drawDrafts(await api(path, { method: "POST", body: JSON.stringify(body) }));
    if (body.count) expect("drafting", address("drafts", { skill: body.skill }));
  } catch (error) {
    problem("drafts-problem", error.message);
  }
}
$("draft-form").addEventListener("submit", (event) => {
  event.preventDefault();
  changeDrafting("/api/checks/drafts", { count: pickedCount(), ...(view().skill && { skill: view().skill }) });
});
$("stop-drafts").addEventListener("click", () => changeDrafting("/api/checks/drafts/stop", {}));

const percent = (value) => `${Math.abs(value)}% ${value < 0 ? "fewer" : "more"}`;
// What to do about wrong answers that another way of searching does not help.
const ADVICE = {
  not_found: "Most often the page with the answer was never found. See whether the document is there and was read, under Files.",
  not_opened: "Most often the right page was found but not opened. A stronger AI model may choose better: see Try a change.",
  misread: "Most often it read the right page and still answered wrongly. A stronger AI model may help: see Try a change. Or the expected answer is wrong.",
  invented: "Most often it answered although the documents do not say. A clearer prompt or a stronger AI model may help: see Try a change.",
  other: "Say which pages hold the answers of your test questions, and tuning can tell you more.",
};

// Only what is new is fetched, since a tuning can have many hundred lines.
function follower(path, id) {
  let known = { started: null, count: 0 };
  return async () => {
    let found;
    try {
      found = await api(`${path}?after=${known.count}`);
    } catch (error) {
      if (error.message.endsWith(": 404")) return; // a monkey of an earlier version, which kept no log
      throw error;
    }
    const again = found.started_at !== known.started;
    if (again && known.count) found = await api(path); // another one has begun
    const list = $(id);
    const atEnd = again || list.scrollHeight - list.scrollTop - list.clientHeight < 40; // else someone reads further up
    if (again) list.replaceChildren();
    // Another call may have added some of these meanwhile.
    const added = found.entries.slice(Math.max(0, list.children.length - (found.total - found.entries.length)));
    list.append(...added.map(drawLogged));
    known = { started: found.started_at, count: list.children.length };
    list.parentElement.hidden = !known.count;
    if (atEnd && (added.length || again)) list.scrollTop = list.scrollHeight;
  };
}
const readLookLog = follower("/api/improvements/log", "look-log");
const readNotesLog = follower("/api/notes/test/log", "notes-log");

function drawLogged({ at, text, tone, question, id, run }) {
  const item = element("li", tone === "step" ? "begins" : "");
  const words = element("div");
  words.append(element("p", tone === "step" ? "" : tone, text));
  if (question) {
    const link = linkTo(runLink(run, id), question);
    const line = element("p", "named");
    line.append(link);
    words.append(line);
  }
  const when = element("time", "", new Date(at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" }));
  when.dateTime = at;
  item.append(when, words);
  return item;
}

// --- improvements: three steps in their order, what waits, and what was tried

const improveLink = (page) => address("checks", { tab: "improvements", page });
const attemptLink = (id) => address("improvement", { of: id });
const TRIED = { // by status: tone and word
  running: ["", "Under way"], waiting: ["warn", "Waits for you"], applied: ["good", "In use"], none: ["", "Not used"], done: ["", "Done"],
  dismissed: ["", "Dismissed"], replaced: ["", "Out of date"], undone: ["warn", "Taken back"], failed: ["bad", "No result"], stopped: ["", "Stopped"],
};
const numbers = ({ correct, total }) => `${correct} of ${total} right`;
const share = ({ correct, total }) => correct / total;

/** What the press does is said on the button until the answer is there, and it cannot be pressed twice. */
async function press(node, words, line, work) {
  const text = node.textContent;
  node.disabled = true;
  node.textContent = words;
  problem(line);
  try {
    return await work();
  } catch (error) {
    if (error instanceof NeedsToken) poll();
    else problem(line, error.message);
  } finally {
    node.textContent = text;
    node.disabled = false;
  }
}

const decideOn = (id, decision) => api(`/api/improvements/${encodeURIComponent(id)}`, { method: "POST", body: JSON.stringify({ decision }) });
const DECISIONS = { apply: ["Apply", "Applying…"], dismiss: ["Dismiss", "Dismissing…"], undo: ["Go back", "Going back…"] };
function decideButton(id, decision, className = "") {
  const [text, words] = DECISIONS[decision];
  const node = button(text, () => press(node, words, "improve-problem", async () => drawImprovements(await decideOn(id, decision), view())), className);
  return node;
}

async function refreshImprovements(now) {
  let state;
  try {
    state = await api("/api/improvements");
  } catch (error) {
    if (!error.message.endsWith(": 404")) throw error;
    for (const part of [...$("checks-improve").children]) part.hidden = part.id !== "improve-problem";
    return problem("improve-problem", "This monkey runs an earlier version, which cannot improve itself. Upgrade it first.");
  }
  await readLookLog();
  if (now.page) Object.assign(state, await api(`/api/improvements/past?limit=${PAGE}&offset=${now.page * PAGE}`).then(({ attempts, total }) => ({ past: attempts, total })));
  if (location.hash === shownAs) drawImprovements(state, now);
}

function drawImprovements(state, now) {
  const { missing, running, editable, approved, needed, drafts, first, now: score, own, estimate, looked, mode, causes, used_up: usedUp } = state;
  const asking = checks?.running, measuring = Boolean(!running && (asking && !asking.trial || checks?.requested && !asking));
  const at = missing || "improve";
  for (const step of ["questions", "measure", "improve"]) {
    $(`step-${step}`).classList.toggle("now", step === at);
    $(`step-${step}`).classList.toggle("later", step === "improve" ? Boolean(missing) : step === "measure" && missing === "questions");
  }
  const say = (id, text, tone = "note") => { setText(id, text); $(id).className = tone; };
  const done = missing !== "questions";
  say("questions-state", done ? `Done: ${approved} approved` : `You are here: ${approved} of ${needed} approved`, done ? "good" : "warn");
  $("improve-drafts").hidden = !editable;
  $("improve-drafts").textContent = drafts ? `Read ${plural(drafts, "draft")}` : "Draft questions";
  $("improve-drafts").classList.toggle("primary", !done);
  setText("questions-more", usedUp ? `The same questions have proven many changes, and a question that is used again and again proves less each time. About ${2 * usedUp} new ones would help.` : "");

  say("measure-state", measuring ? "Measuring" : first ? "Done" : done ? "You are here" : "After step 1", first && !measuring ? "good" : done ? "warn" : "note");
  $("measure").disabled = !done || Boolean(asking || checks?.requested || running);
  $("measure").textContent = measuring ? "Measuring…" : first ? "Measure again" : "Measure now";
  $("measure").classList.toggle("primary", missing === "measure");
  $("measure-bar").hidden = !measuring;
  if (measuring && asking) $("measure-bar").value = Math.max(0, asking.position - 1) / asking.total;
  else $("measure-bar").removeAttribute("value");
  const moved = first && score && score.run !== first.run;
  setText("measure-score", !first ? "" : moved ? `Now ${numbers(score)}. The first time it was ${numbers(first)}.` : `${numbers(first)}. This first score stays here, to see what comes of it.`);
  const risen = own?.first && share(own.now) > share(own.first) && moved && share(score) <= share(first);
  setText("measure-own", own ? `Questions that the monkey added by itself count apart: ${numbers(own.now)}.${risen ? " Only these have risen, which says little. Trust the score of yours." : ""}` : "");
  const list = element("dl", "groups");
  for (const { count, text } of causes) list.append(element("dt", "", String(count)), element("dd", "", text));
  const top = [...causes].sort((a, b) => b.count - a.count)[0];
  const see = score && linkTo(runLink(score.run), "See every answer");
  $("measure-causes").replaceChildren(...first && causes.length ? [element("h3", "", "Why answers were wrong"), list, element("p", "note", ADVICE[top.cause])] : [], ...first && see ? [see] : []);

  const words = { off: "Off", ask: "On: it asks you first", self: "On: it improves by itself" };
  say("improve-state", missing === "questions" ? "After steps 1 and 2" : missing ? "After step 2" : running ? "Looking" : words[mode], missing || mode === "off" && !running ? "note" : "good");
  for (const choice of $("improve-modes").querySelectorAll("input")) {
    if (!choosing) choice.checked = choice.value === mode;
    choice.disabled = Boolean(missing) || !editable || choosing;
  }
  $("look").hidden = Boolean(running);
  $("look").disabled = Boolean(missing) || !editable;
  $("look-stop").hidden = !running || !editable;
  $("look-stop").disabled = Boolean(running?.stopping);
  $("looking").hidden = !running;
  if (running) {
    setText("look-step", running.stopping ? "Stopping after this question"
      : `${running.step}${running.waiting || asking?.waiting ? ", waiting for users' questions or new files to finish" : asking ? `, question ${Math.max(1, asking.position)} of ${asking.total}` : ""}`);
    if (asking) $("look-bar").value = Math.max(0, asking.position - 1) / asking.total;
    else $("look-bar").removeAttribute("value");
  }
  setText("look-last", looked && !running ? `Last looked ${time(looked.at)}. ${looked.result}` : "");
  const takes = [estimate.tokens && `${estimate.tokens.toLocaleString()} tokens`, estimate.seconds && duration(estimate.seconds)].filter(Boolean);
  setText("look-cost", !editable ? "Changes from this page are turned off. Set server.page_edits in the monkey's file to allow them."
    : missing || running ? "" : `One look asks up to ${plural(estimate.questions, "question")}${takes.length ? `, which takes up to ${takes.join(" and ")}` : ""}. Most take far less.`);

  $("improve-waiting").hidden = !state.waiting.length;
  drawList($("waiting-list"), state.waiting.map((one, i) => ({ one, editable, busy: Boolean(running), main: !i })), ({ one }) => one.id, drawWaiting);
  $("improve-gaps").hidden = !state.gaps.length;
  drawList($("gap-list"), state.gaps.map((gap) => ({ gap, editable })), ({ gap }) => gap.questions.map((one) => one.id).join(" "), drawGap);
  $("improve-past").hidden = !state.total;
  drawList($("past-list"), state.past, (one) => one.id, drawTried);
  drawPager("past-pager", state.total, now, improveLink);
  drawCheckTabs("improvements", state.waiting.length);
}

const proven = ({ before, after, questions, better, worse }) => `${before} → ${after} of ${questions} right. ${better ? `${better} got better` : "None got better"}, ${worse || "none"} got worse.`;

function drawWaiting({ one, editable, busy, main }) {
  const item = element("li");
  const words = element("div");
  const name = element("p", "asked");
  const drafted = one.kind === "questions";
  name.append(drafted ? one.title : linkTo(attemptLink(one.id), one.title));
  words.append(name, element("p", "", drafted ? one.result : proven(one.proof)));
  const doubt = one.proof?.could_be_chance ? "This could be chance. You can try it and go back later." : one.proof?.weaker ? "It was asked twice. The proof is weaker than for a way of searching, since the skill was made from one of these questions." : "";
  if (doubt) words.append(element("p", "note", doubt));
  const meta = element("p", "meta");
  meta.append(element("span", "", time(one.at)), element("span", "", one.why.join("; ")));
  words.append(meta);
  item.append(words);
  const buttons = [];
  if (drafted && editable) {
    const read = buttonTo("#drafts", "Read them");
    read.classList.toggle("primary", main); // one gold button on a page
    buttons.push(read);
  } else if (editable) {
    const apply = decideButton(one.id, "apply", main ? "primary" : "");
    apply.disabled = busy; // a change now would spoil what it compares
    buttons.push(apply);
  }
  if (!drafted) buttons.push(buttonTo(attemptLink(one.id), "See the proof"));
  if (editable) buttons.push(decideButton(one.id, "dismiss"));
  item.append(bar(...buttons));
  return item;
}

function drawGap({ gap, editable }) {
  const item = element("li");
  const words = element("div");
  const count = gap.questions.length;
  words.append(element("p", "asked", gap.topic), element("p", "note", count > 1 ? `Asked ${count} times, and the monkey found no answer.` : "Asked once, and the monkey found no answer."));
  const more = element("details");
  more.append(element("summary", "", "What was asked"), ...gap.questions.map(({ question }) => {
    const line = element("p");
    line.append(linkTo(address("questions", { q: question }), question));
    return line;
  }));
  words.append(more);
  item.append(words);
  if (editable) {
    const node = button("Dealt with", () => press(node, "Saving…", "improve-problem", async () => drawImprovements(
      await api("/api/improvements/gaps", { method: "POST", body: JSON.stringify({ questions: gap.questions.map((one) => one.id) }) }), view())));
    item.append(bar(node));
  }
  return item;
}

const byWhom = ({ who, by_itself: itself }) => (itself ? "by the monkey itself" : who ? `by ${who}` : "by a person");

// In one line, what came of it.
function cameOf(one) {
  if (one.status === "undone" && one.undone) return `Taken back ${byWhom(one.undone)}. ${one.undone.why}`;
  if (one.error) return one.error;
  if (one.status === "applied" && one.later?.questions) return `Since then ${one.later.before} → ${one.later.after} of ${one.later.questions} right.`;
  return one.result || (one.proof ? proven(one.proof) : "");
}

function drawTried(one) {
  const item = element("li");
  const words = element("div");
  const name = element("p", "asked");
  name.append(linkTo(attemptLink(one.id), one.title));
  const meta = element("p", "meta");
  const [tone, word] = TRIED[one.status];
  meta.append(element("span", tone, word), element("span", "", time(one.at)), ...one.decided ? [element("span", "", `Decided ${byWhom(one.decided)}`)] : []);
  words.append(name, meta);
  if (cameOf(one)) words.append(element("p", "note", cameOf(one)));
  item.append(words);
  if (one.can_undo) item.append(bar(decideButton(one.id, "undo")));
  return item;
}

async function refreshImprovement(now) {
  let one;
  try {
    one = await api(`/api/improvements/${encodeURIComponent(now.of)}`);
  } catch (error) {
    if (error instanceof NeedsToken || error instanceof TypeError) throw error;
  }
  if (location.hash !== shownAs) return;
  for (const part of [...$("improvement").children].slice(3)) part.hidden = !one;
  for (const name of ["apply", "dismiss", "undo"]) $(`tried-${name}`).hidden = true;
  if (!one) return setText("tried-title", "This is not here any more");
  drawImprovement(one);
}

function table(heads, rows) {
  const node = element("table");
  for (const [n, cells] of [heads, ...rows].entries()) {
    const row = element("tr");
    row.append(...cells.map((text, i) => {
      const cell = element(n && i ? "td" : "th", "", text);
      if (!(n && i)) cell.scope = n ? "row" : "col";
      return cell;
    }));
    node.append(row);
  }
  return node;
}

function drawImprovement(one) {
  const { status, kind, proof, report, change, decided, undone, later } = one;
  const waits = status === "waiting" && kind !== "questions" && checks?.editable;
  $("tried-apply").hidden = $("tried-dismiss").hidden = !waits;
  $("tried-undo").hidden = !one.can_undo || !checks?.editable;
  const version = JSON.stringify(one);
  if ($("improvement").dataset.version === version) return;
  $("improvement").dataset.version = version;
  setText("tried-title", one.title);
  const [tone, word] = TRIED[status];
  $("tried-verdict").className = `verdict ${tone}`;
  setText("tried-verdict", word);
  const words = [];
  const add = (text, tone = "") => text && words.push(element("p", tone, text));
  add(cameOf(one));
  if (proof?.could_be_chance) add("This could be chance: the same monkey asked twice can differ this much. You can try it and go back later. More test questions would make it surer.", "warn");
  if (proof?.weaker) add("A question counts only if it changed both times. The proof is weaker than for a way of searching, since the skill was made from one of these questions.", "note");
  if (report?.proof && report.verdict !== "none") add(`The ${plural(report.proof.questions, "question")} that decided were held back until the end, so the result is not just made to fit.`, "note");
  if (report?.cost) {
    const costs = [report.cost.avg_tokens && `${percent(report.cost.avg_tokens)} tokens`, report.cost.avg_seconds && `${percent(report.cost.avg_seconds)} time`].filter(Boolean);
    add(costs.length ? `Each question takes ${costs.join(" and ")}.` : "Each question costs about the same.", "note");
  }
  const most = status === "none" && [...report?.causes || []].sort((a, b) => b.count - a.count)[0];
  if (most) add(ADVICE[most.cause], "note");
  $("tried-words").replaceChildren(...words);

  const changes = [];
  if (one.new) {
    changes.push(element("h3", "", "New skill"), element("p", "asked", one.new.name), element("h3", "", "When to use it"), element("p", "", one.new.when), element("h3", "", "Steps"), element("p", "answer", one.new.steps));
  } else if (change) changes.push(element("h3", "", "Before"), element("p", "", change.before), element("h3", "", "With it"), element("p", "", change.after));
  if (one.added) changes.push(element("h3", "", "Added"), ...one.added.map((question) => {
    const line = element("p");
    line.append(linkTo(pairLink(question), question));
    return line;
  }));
  $("tried-change").hidden = !changes.length;
  $("tried-changes").replaceChildren(...changes);

  const found = [];
  if (proof) found.push(element("p", "", proven(proof)));
  if (report?.causes?.length) {
    const list = element("dl", "groups");
    for (const { count, text } of report.causes) list.append(element("dt", "", String(count)), element("dd", "", text));
    found.push(element("h3", "", `Why ${report.wrong} of ${plural(report.practised, "answer")} were wrong`), list);
  }
  if (report?.tried?.length) {
    found.push(element("h3", "", "Ways of searching that were tried"), table(["Way", "Found the page with the answer"],
      report.tried.map((t) => [t.text + (t.present ? " (as then)" : ""), `${t.found} of ${t.questions}`])));
  }
  if (report?.confirmed?.length) {
    found.push(element("h3", "", "The best of them, with full answers"), table(["Way", "Right before", "Right after"],
      report.confirmed.map((c) => [c.text, `${c.before} of ${c.questions}`, `${c.after} of ${c.questions}`])));
  }
  $("tried-proof").hidden = !found.length;
  $("tried-found").replaceChildren(...found);
  const compared = (runs, text) => buttonTo(compareLink(...runs), text);
  $("tried-runs").replaceChildren(...proof ? [compared(proof.runs, "See the answers"), ...proof.again ? [compared([proof.runs[0], proof.again], "The second time")] : []] : []);

  factList($("tried-facts"), [["Why it looked", one.why.join("; ")], ["Began", time(one.at)],
    one.by_hand && ["Asked for", one.asked_by ? `by ${one.asked_by}` : "by a person"],
    one.question && ["Made from", one.question], one.seconds && ["Took", duration(one.seconds)], one.tokens && ["Tokens", one.tokens.toLocaleString()],
    decided && [status === "dismissed" ? "Dismissed" : "Applied", `${byWhom(decided)}, ${time(decided.at)}`],
    later?.questions && ["Checked since", `${later.before} → ${later.after} of ${later.questions} right, ${later.better} better and ${later.worse} worse`],
    undone && ["Taken back", `${byWhom(undone)}, ${time(undone.at)}`]].filter(Boolean));
  $("tried-logged").hidden = !one.log?.length;
  $("tried-log").replaceChildren(...(one.log || []).map(drawLogged));
}

for (const decision of ["apply", "dismiss", "undo"]) {
  $(`tried-${decision}`).addEventListener("click", () => press($(`tried-${decision}`), DECISIONS[decision][1], "tried-problem", async () => {
    await decideOn(view().of, decision);
    await refreshImprovement(view());
  }));
}
$("measure").addEventListener("click", async () => {
  await press($("measure"), "Measuring…", "improve-problem", async () => {
    const was = await mark("testing");
    checks = await api("/api/checks/run", { method: "POST" });
    expect("testing", improveLink(), { was });
  });
  poll();
});
$("look").addEventListener("click", async () => {
  await press($("look"), "Starting…", "improve-problem", async () => {
    drawImprovements(await api("/api/improvements", { method: "POST" }), view());
    expect("improving", improveLink());
  });
  poll();
});
$("look-stop").addEventListener("click", () => press($("look-stop"), "Stopping…", "improve-problem",
  async () => drawImprovements(await api("/api/improvements/stop", { method: "POST" }), view())));
let choosing = false; // while it is being saved, so that what was chosen stays
$("improve-modes").addEventListener("change", async (event) => {
  choosing = true;
  problem("improve-problem");
  let state;
  try {
    state = await api("/api/improvements", { method: "PUT", body: JSON.stringify({ mode: event.target.value }) });
  } catch (error) {
    problem("improve-problem", `Not saved. ${error.message}`);
  }
  choosing = false;
  if (state) drawImprovements(state, view());
  else poll();
});

async function saveChecks(version, changes) {
  checks = await api("/api/checks", { method: "PUT", body: JSON.stringify({ version, ...changes }) });
  drawChecking(checks);
}

/** The page of one test question, or of a new one. What is typed stays while the rest is fetched again. */
async function refreshPair(now) {
  if (editing?.at === location.hash || view().name !== "pair") return;
  editing = null;
  const state = checks;
  const index = now.of ? state.questions.findIndex((pair) => pair.question === now.of) : -1;
  const closed = !state.editable ? "Changes from this page are turned off. Edit the checks file, or set server.page_edits in the monkey's file."
    : now.of && index < 0 ? "There is no such test question. It may have been changed or deleted." : "";
  problem("pair-closed", closed);
  $("pair-form").hidden = Boolean(closed);
  setText("pair-crumb", now.of ? "› Edit" : "› Add");
  if (closed) return;
  const pair = state.questions[index] || { question: now.start, expected: "", not_in_documents: false, sources: [] };
  setText("pair-title", index < 0 ? "Add a test question" : "Edit the test question");
  $("pair-question").value = pair.question;
  $("pair-expected").value = pair.expected;
  $("pair-missing").checked = pair.not_in_documents;
  $("pair-sources").value = sourceLines(pair.sources);
  const named = Object.entries(state.skills || {});
  $("pair-skills").hidden = !named.length;
  $("pair-skill").replaceChildren(new Option("None", ""), ...named.map(([id, name]) => new Option(name, id)));
  const tested = index < 0 ? now.skill : pair.skill;
  $("pair-skill").value = state.skills?.[tested] ? tested : "";
  // Shown, not filled in: the agent's own answer may be the mistake to catch.
  const from = now.start && answered?.question === now.start ? answered : null;
  setText("pair-given", from ? `The monkey answered: ${from.answer}${from.correction ? ` It should have said: ${from.correction}` : ""}` : "");
  if (from?.correction && index < 0) $("pair-expected").value = from.correction; // to check before saving
  setText("pair-problem", "");
  $("pair-away").hidden = $("pair-tabs").hidden = index < 0;
  $("pair-tabs").replaceChildren();
  showAnswerFields();
  const origin = index < 0 ? (now.start && answered?.question === now.start ? "user" : "") : pair.origin;
  editing = { at: location.hash, version: state.version, questions: state.questions, index, origin, was: held() };
  tellUnsaved();
  if (index < 0) return $(now.start ? "pair-expected" : "pair-question").focus();
  $("pair-title").focus({ preventScroll: true });
  const opened = editing;
  const last = lastFinished(state);
  const result = last && (await detailsOf(last.id)).results.find((one) => one.question === pair.question);
  if (editing !== opened) return;
  drawLinks("pair-tabs", [...(result ? [[questionLink(result.id), "How it went"]] : []), [editing.at, "Edit", true]]);
}

const held = () => JSON.stringify([...$("pair-form").querySelectorAll("textarea, input, select")].map((field) => (field.type === "checkbox" ? field.checked : field.value)));
const unsaved = () => Boolean(editing) && held() !== editing.was;
const leaving = () => unsaved() && location.hash !== editing.at;
const tellUnsaved = () => { $("pair-unsaved").hidden = !unsaved(); };

/** Back to the list, which says what was done. */
function closePair(text, question) {
  editing = null;
  news = { text, question };
  location.hash = "#checks";
}

function showAnswerFields() {
  $("pair-answer").hidden = $("pair-missing").checked;
  $("pair-expected").required = !$("pair-missing").checked;
}

function readSources(text) {
  return text.split("\n").map((line) => line.trim()).filter(Boolean).map((line) => {
    const match = /^(.+):\s*(\d+(?:\s*,\s*\d+)*)$/.exec(line);
    if (!match) throw new Error(`Write the pages as "docs/leave.pdf: 1, 3", not "${line}".`);
    return { path: match[1].trim(), pages: match[2].split(",").map(Number) };
  });
}

$("delete-pair").addEventListener("click", async () => {
  const { version, questions, index } = editing;
  if (!confirm(`Delete this test question?\n\n${questions[index].question}`)) return;
  try {
    await saveChecks(version, { questions: questions.filter((_, i) => i !== index) });
    closePair("The question is deleted.");
  } catch (error) {
    setText("pair-problem", `Not deleted. ${error.message}`);
  }
});
$("cancel-pair").addEventListener("click", (event) => {
  if (!event.ctrlKey && !event.metaKey && !event.shiftKey) editing = null; // a clear enough answer
});
$("pair-form").addEventListener("input", tellUnsaved);
$("pair-missing").addEventListener("change", showAnswerFields);
$("pair-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!editing || $("save-pair").disabled) return;
  $("save-pair").disabled = true;
  $("pair-problem").textContent = "";
  try {
    const missing = $("pair-missing").checked;
    const pair = missing
      ? { question: $("pair-question").value, not_in_documents: true }
      : { question: $("pair-question").value, expected: $("pair-expected").value, sources: readSources($("pair-sources").value) };
    pair.origin = editing.origin === "agent" ? "drafted" : editing.origin; // a person has read it now
    if ($("pair-skill").value) pair.skill = $("pair-skill").value;
    const questions = [...editing.questions];
    if (editing.index < 0) questions.push(pair);
    else questions[editing.index] = pair;
    await saveChecks(editing.version, { questions });
    // The server trims what was typed, so the list knows the question as it came back.
    closePair("Saved. It counts from the next check.", checks.questions.at(editing.index)?.question);
  } catch (error) {
    $("pair-problem").textContent = `Not saved. ${error.message}`;
  }
  $("save-pair").disabled = false;
});
$("test-every").addEventListener("change", async () => {
  $("tell-problem").textContent = "";
  setText("tell-saved", "");
  try {
    await saveChecks(checks.version, JSON.parse($("test-every").value));
    news = {}; // it may have named another schedule
    $("saved").hidden = true;
    setText("tell-saved", "Saved.");
  } catch (error) {
    $("tell-problem").textContent = `Not saved. ${error.message}`;
    drawEvery(checks);
  }
});
for (const [id, changed] of [["test-daily", false], ["test-changes", true]]) $(id).addEventListener("click", async () => {
  $("daily-problem").textContent = "";
  try {
    await saveChecks(checks.version, tested("day", changed));
    news = { text: `Saved. From now on, the monkey is tested ${schedule(checks).toLowerCase()}.` };
    setText("saved", news.text);
    $("saved").hidden = false;
    await refreshPairs();
  } catch (error) {
    $("daily-problem").textContent = `Not saved. ${error.message}`;
  }
});
$("tell-users").addEventListener("change", async () => {
  $("tell-problem").textContent = "";
  setText("tell-saved", "");
  const before = checks.version;
  try {
    await saveChecks(before, { tell_users: $("tell-users").value });
    setText("tell-saved", "Saved.");
  } catch (error) {
    $("tell-problem").textContent = `Not saved. ${error.message}`;
    $("tell-users").value = checks.tell_users;
  }
});
for (const button of document.querySelectorAll(".run-now")) {
  button.addEventListener("click", async () => {
    let failed = "";
    button.disabled = true;
    try {
      const was = await mark("testing");
      await api("/api/checks/run", { method: "POST" });
      expect("testing", "#runs", { was });
    } catch (error) {
      failed = error.message;
    }
    for (const node of document.querySelectorAll(".run-problem")) node.textContent = failed;
    poll();
  });
}
addEventListener("resize", () => {
  if (!checks) return;
  if (view().name === "overview") drawChart($("trend"), checks, "", 170);
  if (view().name === "runs" && !view().run) drawChart($("chart"), checks, "", 220);
});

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
    if (error instanceof NeedsToken && BASE) return location.assign("/"); // where one signs in
    if (error instanceof NeedsToken) {
      if (sessionStorage.getItem("token")) $("sign-in-problem").textContent = error.message;
      sessionStorage.removeItem("token");
      $("agent").hidden = true;
      $("sign-in").hidden = false;
      $("token").focus();
      return; // carry on once a token is given
    }
    console.error(error);
    if (BASE) {
      setText("offline", `${error.message} This page tries again by itself.`);
      $("agent").hidden = false;
    }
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
for (const button of document.querySelectorAll(".rescan")) {
  button.addEventListener("click", async () => {
    button.disabled = true;
    try {
      const was = await mark("learning");
      await api("/api/ingest", { method: "POST" });
      expect("learning", "#files", { was });
    } catch (error) {
      console.error(error);
    }
    poll();
  });
}
/** Asks, as the next question of the conversation on the page if it follows one. */
async function askQuestion(question, follows) {
  const at = location.hash;
  const { id } = await api("/api/questions", { method: "POST", body: JSON.stringify({ question, follows }) });
  expect("answering", follows ? at : talkLink(id), { id });
  if (!follows && location.hash === at) {
    history.replaceState(history.state, "", talkLink(id));
    shownAs = location.hash; // still in the same place: the focus stays in the field
  }
}

$("prompt-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const question = $("prompt").value.trim();
  if (!question || $("send").disabled) return;
  $("send").disabled = sending = true;
  $("prompt-problem").textContent = "";
  try {
    await askQuestion(question, lastTurn?.id);
    if ($("prompt").value.trim() === question) $("prompt").value = "";
  } catch (error) {
    if (!(error instanceof NeedsToken)) $("prompt-problem").textContent = `Not sent. ${error.message}`;
  }
  $("send").disabled = sending = false;
  await poll();
  if (location.hash === shownAs && view().name === "test") $("prompt-form").scrollIntoView({ block: "nearest" });
});
$("closest-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const query = $("closest-query").value.trim();
  if (!query || $("closest-go").disabled) return;
  $("closest-go").disabled = true;
  setText("closest-problem", "");
  setText("closest-shown", "Searching…");
  $("closest").replaceChildren();
  try {
    const { pieces, waiting } = await api("/api/learned/search", { method: "POST", body: JSON.stringify({ query }) });
    setText("closest-shown", (pieces.length ? "The best piece of each of the closest pages, closest first. There are always some, even if none has the answer." : "There are no pieces to search yet.")
      + (waiting ? ` ${plural(waiting, "document")} could not be searched in full yet.` : ""));
    $("closest").replaceChildren(...pieces.map(drawPiece));
  } catch (error) {
    setText("closest-shown", "");
    setText("closest-problem", error.message);
  }
  $("closest-go").disabled = false;
});
$("prompt").addEventListener("keydown", (event) => {
  if (event.key !== "Enter" || event.shiftKey || event.isComposing) return;
  event.preventDefault();
  $("prompt-form").requestSubmit();
});
// The places in the browser's history are numbered, to know which way leads back to what is not saved.
let historyAt = history.state?.at ?? 0;
if (history.state?.at === undefined) history.replaceState({ at: historyAt }, "");
addEventListener("beforeunload", (event) => { if (unsaved()) event.preventDefault(); });

// Jobs: the recipes of this agent. One view at a time: the list, one job being used, or one being made.
let checking = false;
let documentsOfJobs = [];
let draft = null; // the job that is being made or edited
let edited = ""; // its id, if it was saved before
function showPart(part) {
  for (const id of ["job-home", "job-run", "job-make"]) $(id).hidden = id !== part;
  setText("job-problem");
}

function jobButton(text, press) {
  const made = element("button", "", text);
  made.type = "button";
  made.addEventListener("click", async () => {
    made.disabled = true;
    try {
      await press();
    } catch (error) {
      setText("job-problem", error.message);
    }
    made.disabled = false;
  });
  return made;
}

async function showJobs() {
  showPart("job-home");
  $("job-add").hidden = $("job-own").hidden = $("job-new").hidden = !about.manage;
  try {
    const { recipes } = await api("/api/recipes");
    const head = element("tr");
    head.append(...["Name", "What it is for", "It cannot", ""].map((text) => element("th", "", text)));
    const heading = element("thead"), body = element("tbody");
    heading.append(head);
    body.append(...recipes.map(drawJob));
    $("job-list").replaceChildren(...(recipes.length ? [heading, body] : []));
    $("no-jobs").hidden = recipes.length > 0;
  } catch (error) {
    setText("job-problem", error.message);
  }
}

function drawJob(job) {
  const row = element("tr");
  const actions = element("div", "actions");
  actions.append(jobButton("Use", () => openJob(job)));
  if (about.manage && !job.builtin) actions.append(jobButton("Edit", () => build(job)));
  if (about.manage) actions.append(jobButton("Save as a file", () => saveJob(job)));
  if (about.manage && !job.builtin) {
    actions.append(jobButton("Remove", async () => {
      if (!confirm(`Remove the job "${job.title}"? Save it as a file first to keep it.`)) return;
      await api(`/api/recipes/${job.id}`, { method: "DELETE" });
      await showJobs();
    }));
  }
  for (const [head, content] of [["Name", element("strong", "", job.title)], ["What it is for", job.summary],
    ["It cannot", element("span", "note", job.limits)], ["", actions]]) {
    const cell = element("td");
    if (head) cell.dataset.head = head;
    cell.append(content);
    row.append(cell);
  }
  return row;
}

async function saveJob(job) {
  const file = await api(`/api/recipes/${job.id}`);
  const link = element("a", "");
  link.href = URL.createObjectURL(new Blob([JSON.stringify(file, null, 1)], { type: "application/json" }));
  link.download = `${job.id}.recipe.json`;
  link.click();
  URL.revokeObjectURL(link.href);
}

async function openJob(job) {
  const { documents } = await api("/api/documents");
  documentsOfJobs = documents.map(({ path }) => path);
  showPart("job-run");
  setText("job-title", job.title);
  setText("job-about", `${job.summary} Steps: ${job.steps.join(", ")}. It cannot: ${job.limits}`);
  setText("job-state", documentsOfJobs.length ? "" : "The monkey has not read any documents yet. Open this job again when it has.");
  $("job-findings").replaceChildren();
  const fields = inputFields(job.inputs, "job-input");
  const run = element("button", "primary", "Run");
  $("job-form").replaceChildren(...fields, run);
  $("job-form").dataset.job = job.id;
  run.disabled = checking;
  $("job-title").focus();
}

// Draws any result of a recipe: its fields, and under each quote whether it is on the page.
function drawFields(found, into) {
  for (const [name, value] of Object.entries(found)) {
    if (["quote", "page", "path", "proven"].includes(name)) continue;
    for (const one of Array.isArray(value) ? value : [value]) {
      if (one && typeof one === "object") {
        const inner = element("div", "");
        drawFields(one, inner);
        into.append(element("h3", "", name), inner);
      } else into.append(element("p", "", `${name}: ${one}`));
    }
  }
  if ("proven" in found) {
    into.append(element("p", "note", found.proven
      ? `"${found.quote}" (${found.path}, ${unit(found.path)} ${found.page})`
      : "No quote was found on the page. Check this one yourself."));
  }
}

function drawFinding(found) {
  const item = element("li", "panel");
  if (found && typeof found === "object") drawFields(found, item);
  else item.append(element("p", "", String(found)));
  return item;
}

// What a job asks for, as form fields.
function inputFields(inputs, prefix) {
  return inputs.flatMap(({ name, title, kind }) => {
    let input;
    if (kind === "text") input = element("input", "");
    else {
      input = element("select", "");
      input.multiple = kind === "documents";
      const none = input.multiple ? [] : [new Option("Choose a document", "")];
      input.append(...none, ...documentsOfJobs.map((path) => new Option(path, path)));
    }
    input.name = name;
    input.required = true;
    return labelled(kind === "documents" ? `${title} (choose one or more)` : title, input, `${prefix}-${name}`);
  });
}

function givenBy(form) {
  const given = {};
  for (const input of form.querySelectorAll("[name]")) {
    given[input.name] = input.multiple ? [...input.selectedOptions].map((one) => one.value) : input.value;
  }
  return given;
}

function drawRan(run, state, list) {
  setText(state, run.error || `Done. ${plural(run.results.length, "result")}. Check them yourself.`);
  $(list).replaceChildren(...run.results.map(drawFinding));
}

/** What a job found, for someone who was elsewhere when it was done. */
async function openRan({ of, run: id }) {
  try {
    const job = (await api("/api/recipes")).recipes.find((one) => one.id === of);
    if (!job) throw new Error("This job is not here any more.");
    await openJob(job);
    const run = await api(`/api/recipe-runs/${encodeURIComponent(id)}`);
    for (const input of $("job-form").querySelectorAll("[name]")) {
      const given = [run.given[input.name]].flat();
      if (input.multiple) for (const one of input.options) one.selected = given.includes(one.value);
      else input.value = given[0] ?? "";
    }
    drawRan(run, "job-state", "job-findings");
  } catch (error) {
    if ($("job-run").hidden) await showJobs();
    setText("job-problem", error.message);
  }
}

// Starts a run and shows how it goes, for as long as the same view is open.
async function follow(path, body, shown, state, list, started) {
  checking = true;
  $(list).replaceChildren();
  setText(state, "Starting");
  try {
    let run = await api(path, { method: "POST", body: JSON.stringify(body) });
    started?.(run);
    while (run.status === "running") {
      if (shown()) setText(state, `Working. ${run.progress}. ${started ? "You can leave this page. A notice tells you when it is done." : "Keep this page open."}`);
      await new Promise((resume) => setTimeout(resume, POLL_MS));
      run = await api(`/api/recipe-runs/${run.id}`);
    }
    if (shown()) drawRan(run, state, list);
  } catch (error) {
    if (shown()) setText(state, error.message);
  }
  checking = false;
}

$("job-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (checking) return;
  const form = $("job-form");
  const shown = form.dataset.job;
  const title = $("job-title").textContent;
  form.querySelector("button").disabled = true;
  await follow(`/api/recipes/${shown}/runs`, givenBy(form), () => form.dataset.job === shown, "job-state", "job-findings",
    ({ id }) => expect("job", address("job", { of: shown, run: id }), { id, job: title }));
  const run = form.querySelector("button");
  if (run) run.disabled = false;
});

for (const back of document.querySelectorAll(".job-back")) back.addEventListener("click", showJobs);

$("job-file").addEventListener("change", async () => {
  const file = $("job-file").files[0];
  if (!file) return;
  setText("job-problem");
  $("job-file").disabled = true;
  try {
    await api("/api/recipes", { method: "POST", body: await file.text() });
    await showJobs();
  } catch (error) {
    setText("job-problem", error.message);
  }
  $("job-file").value = "";
  $("job-file").disabled = false;
});

// The builder: a canvas of boxes, those people give and the steps, joined by lines to what each step reads.
const KINDS = [["document", "One document"], ["documents", "Several documents"], ["text", "Some text"]];
const GIVES = [
  ["fields", "A few facts that I name"],
  ["list", "A list of points"],
  ["verdict", "Whether something is met, and why"],
];
const BLOCKS = [
  { name: "A document", box: { kind: "input", label: "Document", holds: "document" } },
  { name: "Several documents", box: { kind: "input", label: "Documents", holds: "documents" } },
  { name: "Some text", box: { kind: "input", label: "Text", holds: "text" } },
  { name: "Read", box: { kind: "step", does: "Read", todo: "Pull these facts from the document.", gives: "fields", fields: ["Answer"] } },
  { name: "List", box: { kind: "step", does: "List the points", gives: "list", fields: [],
    todo: "List every point, one item for each, said so that it can be understood alone." } },
  { name: "Check", box: { kind: "step", does: "Check", gives: "verdict", fields: [],
    todo: "Judge whether the document keeps the point. Say \"cannot tell\" if it does not show it." } },
  { name: "Summarise", box: { kind: "step", does: "Summarise", todo: "Say what matters most.", gives: "fields", fields: ["Summary"] } },
];
const NEW_JOB = {
  title: "", summary: "", limits: "", inputs: [{ label: "Document", kind: "document" }],
  steps: [{ does: "Read", todo: "Pull these facts from the document.", uses: ["i0"], each: null, gives: "fields", fields: ["Answer"] }],
};

function labelled(text, input, id) {
  const label = element("label", "", text);
  input.id = id;
  label.htmlFor = id;
  return [label, input];
}

function choice(options, value) {
  const select = element("select", "");
  select.append(...options.map(([key, text]) => new Option(text, key)));
  select.value = value;
  return select;
}

function textBox(value, rows) {
  const box = element(rows ? "textarea" : "input", "");
  if (rows) box.rows = rows;
  box.value = value;
  return box;
}

// Several steps can read one box, so every box may have several lines out of it.
class JobCanvas extends Canvas {
  many() { return true; }
}

const reads = (box) => jobCanvas.into(box.id).map((line) => jobCanvas.step(line.from));
// Whether a box holds several things, so that a step can be repeated for each.
const several = (box) => (box.kind === "input" ? box.holds === "documents" : box.gives === "list" || Boolean(box.each));

// What a box still needs, in words, or nothing.
function missing(box) {
  if (box.kind === "input") return box.label.trim() ? "" : "Give it a name";
  if (!box.does.trim()) return "Give it a name";
  if (!box.todo.trim()) return "Say what to do";
  if (!reads(box).length) return "Pull a line to it";
  return box.gives === "fields" && !box.fields.length ? "Name what it gives back" : "";
}

const jobCanvas = new JobCanvas($("job-canvas"), {
  about: (box) => {
    const wrong = missing(box);
    const over = box.kind === "step" && jobCanvas.step(box.each);
    const what = box.kind === "input" ? KINDS.find(([key]) => key === box.holds)[1]
      : over ? `Once for each in ${over.kind === "input" ? over.label : over.does}`
        : jobCanvas.out(box.id).length ? "" : "People see this";
    return {
      title: (box.kind === "input" ? box.label : box.does) || "No name", picture: "",
      group: box.kind === "input" ? "start" : "source", words: box.kind === "input" ? "People give" : "Step",
      ways: [["", ""]], note: wrong || what, wrong: Boolean(wrong),
    };
  },
  fits: (from, to) => to.kind === "step",
  changed: () => { drawPanel(); drawHint(); },
  picked: () => drawPanel(),
});

// What to do next, as on the page of a connector.
function drawHint() {
  const [inputs, steps] = inOrder();
  const unfinished = [...inputs, ...steps].find(missing);
  setText("job-hint", !inputs.length ? "Next: add what people give it. Click A document, or drag it onto the canvas."
    : !steps.length ? "Next: add what the monkey should do. Click Read, List, Check or Summarise."
      : unfinished ? `Next: ${unfinished.label || unfinished.does || "the new box"}. ${missing(unfinished)}.`
        : !draft.title.trim() ? "Next: give the job a name, at the top."
          : !draft.summary.trim() || !draft.limits.trim() ? "Next: click an empty part of the canvas, and say what the job is for and cannot do."
            : "Ready. Try it below, then save it.");
}

function redraw() {
  jobCanvas.draw();
  drawTry();
  drawHint();
}

function addBox(box, at) {
  const count = jobCanvas.steps.length;
  const place = at ? { x: Math.max(0, Math.round(at.x - CARD.width / 2)), y: Math.max(0, Math.round(at.y - CARD.height / 2)) }
    : { x: 24 + (box.kind === "step" ? CARD.apart : 0), y: 24 + count * 40 };
  const made = jobCanvas.add({ ...structuredClone(box), ...place });
  jobCanvas.choose(made.id);
  drawTry();
  drawHint();
}

// The settings of the box that is picked, or of the job when none is.
function drawPanel() {
  const panel = $("make-panel");
  const box = jobCanvas.step(jobCanvas.chosen);
  const field = (title, input, id, save) => {
    input.addEventListener("input", () => { save(input.value); redraw(); });
    return labelled(title, input, id);
  };
  const about = (text) => element("p", "note what", text);
  if (!box) {
    panel.replaceChildren(element("h2", "", "About the job"), about("What others read before they use it. Click a box in the flow, and its settings show here."),
      ...field("What is it for?", textBox(draft.summary, 2), "make-summary", (value) => { draft.summary = value; }),
      ...field("What can it not do?", textBox(draft.limits, 2), "make-limits", (value) => { draft.limits = value; }));
    return;
  }
  const parts = [];
  if (box.kind === "input") {
    const holds = choice(KINDS, box.holds);
    holds.addEventListener("change", () => { box.holds = holds.value; redraw(); });
    parts.push(element("h2", "", "What people give"), about("They choose it each time they use the job."),
      ...field("What it is called", textBox(box.label), "make-label", (value) => { box.label = value; }),
      ...labelled("What it is", holds, "make-holds"));
  } else {
    const gives = choice(GIVES, box.gives);
    const facts = element("div", "form");
    facts.append(...field("The facts, one on each line", textBox(box.fields.join("\n"), 3), "make-fields",
      (value) => { box.fields = value.split("\n").map((one) => one.trim()).filter(Boolean); }));
    facts.hidden = box.gives !== "fields";
    gives.addEventListener("change", () => { box.gives = gives.value; facts.hidden = box.gives !== "fields"; redraw(); });
    const many = reads(box).filter(several);
    if (!many.some((one) => one.id === box.each)) box.each = null;
    const often = choice([["", "Once"], ...many.map((one) => [one.id, `Once for each in: ${one.kind === "input" ? one.label : one.does}`])], box.each || "");
    often.addEventListener("change", () => { box.each = often.value || null; redraw(); });
    parts.push(element("h2", "", "Step"), about("It reads the boxes that have a line to it."),
      ...field("What is it called?", textBox(box.does), "make-does", (value) => { box.does = value; }),
      ...field("What should the monkey do?", textBox(box.todo, 4), "make-todo", (value) => { box.todo = value; }),
      ...labelled("What it gives back", gives, "make-gives"), facts, ...labelled("How often", often, "make-often"));
  }
  parts.push(jobButton("Remove this box", async () => { jobCanvas.remove(box.id); redraw(); }));
  panel.replaceChildren(...parts);
}

// Inputs from the top down, and steps so that each comes after what it reads.
function inOrder() {
  const place = (a, b) => a.y - b.y || a.x - b.x;
  const inputs = jobCanvas.steps.filter((box) => box.kind === "input").sort(place);
  const steps = [];
  const waiting = jobCanvas.steps.filter((box) => box.kind === "step").sort((a, b) => a.x - b.x || a.y - b.y);
  while (waiting.length) {
    const next = waiting.findIndex((box) => reads(box).every((one) => one.kind === "input" || steps.includes(one)));
    steps.push(...waiting.splice(next, 1));
  }
  return [inputs, steps];
}

// The canvas as a draft, finished or not.
function asIs() {
  const [inputs, steps] = inOrder();
  const keys = new Map([...inputs.map((box, i) => [box.id, `i${i}`]), ...steps.map((box, i) => [box.id, `s${i}`])]);
  return {
    title: draft.title, summary: draft.summary, limits: draft.limits,
    inputs: inputs.map((box) => ({ label: box.label, kind: box.holds })),
    steps: steps.map((box) => ({
      does: box.does, todo: box.todo, uses: reads(box).map((one) => keys.get(one.id)), each: keys.get(box.each) ?? null,
      gives: box.gives, fields: box.gives === "fields" ? box.fields : [],
    })),
    layout: Object.fromEntries([...inputs, ...steps].map((box) => [keys.get(box.id), [box.x, box.y]])),
  };
}

// The canvas as the draft that is saved. Throws what is still missing, in words.
function asDraft() {
  const [inputs, steps] = inOrder();
  for (const [key, what] of [["title", "a name"], ["summary", "what it is for"], ["limits", "what it cannot do"]]) {
    if (!draft[key].trim()) throw new Error(`Give the job ${what}. Click an empty part of the canvas to see the job.`);
  }
  if (!inputs.length || !steps.length) throw new Error("A job needs something that people give, and a step.");
  const unfinished = [...inputs, ...steps].find(missing);
  if (unfinished) throw new Error(`${unfinished.label ?? unfinished.does}: ${missing(unfinished)}.`);
  if (steps.filter((box) => !jobCanvas.out(box.id).length).length > 1) {
    throw new Error("Only one step can have no line going on: that one is what people see.");
  }
  return asIs();
}

function putOnJobCanvas(from) {
  const boxes = [
    ...from.inputs.map((one, i) => ({ id: `i${i}`, kind: "input", label: one.label, holds: one.kind })),
    ...from.steps.map((one, i) => ({ id: `s${i}`, kind: "step", does: one.does, todo: one.todo, gives: one.gives, fields: one.fields, each: one.each })),
  ];
  for (const box of boxes) [box.x, box.y] = from.layout?.[box.id] ?? [24, 24];
  const lines = from.steps.flatMap((one, i) => one.uses.map((use) => ({ from: use, to: `s${i}`, way: "" })));
  jobCanvas.show({ steps: boxes, lines });
  if (!from.layout) {
    jobCanvas.tidy();
    jobCanvas.draw();
  }
  $("make-name").value = draft.title;
  drawPanel();
  drawTry();
  drawHint();
}

// The fields to try the job with follow the boxes that people give. What was chosen stays.
function drawTry() {
  const chosen = givenBy($("make-try"));
  const inputs = inOrder()[0].map((box) => ({ name: box.id, title: box.label, kind: box.holds }));
  $("make-try").replaceChildren(...inputFields(inputs, "make-try"));
  for (const input of $("make-try").querySelectorAll("[name]")) {
    const was = [chosen[input.name] ?? []].flat();
    if (input.multiple) for (const option of input.options) option.selected = was.includes(option.value);
    else if (was.length) input.value = was[0];
  }
}

// Say what you want: a model writes the job, or changes the one on the canvas.
let drawingJob = 0; // counts up, so that a reply that nobody waits for any more is dropped
let beforeJob = null; // what was on the canvas
let startedAs = ""; // the canvas of a new job as it opens, to tell whether there is anything of theirs on it

function jobDrawingBusy(busy) {
  for (const id of ["job-draw", "job-say", "make-run", "make-save"]) $(id).disabled = busy;
  $("job-draw").textContent = busy ? "Writing\u2026" : "Send";
  $("job-stop").hidden = !busy;
  for (const id of ["job-shelf", "job-canvas", "make-panel", "make-name", "job-tidy"]) $(id).inert = busy;
}

function clearJobChat() {
  drawingJob += 1;
  beforeJob = null;
  jobDrawingBusy(false);
  $("job-undo").hidden = true;
  $("job-say").value = "";
  $("job-say").placeholder = edited ? "Such as: also say which page each point is on" : "Such as: compare a new lease with our rules, rule by rule";
  $("job-said").replaceChildren();
}

function tellJob(text, kind = "") {
  $("job-said").append(element("p", kind, text));
}

$("job-draw").onclick = async () => {
  const description = $("job-say").value.trim();
  if (!description) return tellJob("Say first what the job should do.");
  const mine = drawingJob += 1;
  const was = asIs();
  tellJob(description, "you");
  jobDrawingBusy(true);
  tellJob("Writing your job. This can take a minute or two.", "note");
  const waiting = $("job-said").lastElementChild;
  try {
    const { draft: made, cannot } = await api("/api/recipe-drafts", {
      method: "POST", body: JSON.stringify({ description, ...((edited || JSON.stringify(was) !== startedAs) && { draft: was }) }),
    });
    if (mine !== drawingJob) return;
    beforeJob = was;
    draft = made;
    putOnJobCanvas(made);
    $("job-undo").hidden = false;
    $("job-say").value = "";
    tellJob("Done. Models make mistakes, so check each box and try the job before you save it.");
    if (cannot) tellJob(`Left out: ${cannot}`, "bad");
  } catch (error) {
    if (mine === drawingJob) tellJob(error.message, "bad");
  }
  if (mine !== drawingJob) return;
  waiting.remove();
  jobDrawingBusy(false);
};
$("job-stop").onclick = () => {
  drawingJob += 1;
  jobDrawingBusy(false);
  tellJob("Stopped. Nothing was changed.");
};
$("job-say").onkeydown = (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    $("job-draw").click();
  }
};
$("job-undo").onclick = () => {
  draft = beforeJob;
  putOnJobCanvas(beforeJob);
  beforeJob = null;
  $("job-undo").hidden = true;
  tellJob("Undone. The job is as it was before.");
};

async function build(job) {
  edited = "";
  draft = structuredClone(NEW_JOB);
  if (job) {
    const file = await api(`/api/recipes/${job.id}`);
    if (!file.draft) throw new Error("This job was written by hand, so it can only be changed in its file.");
    edited = job.id;
    draft = file.draft;
  }
  const { documents } = await api("/api/documents");
  documentsOfJobs = documents.map(({ path }) => path);
  showPart("job-make");
  setText("make-title", edited ? `Change "${draft.title}"` : "New job");
  setText("make-crumb", edited ? `› ${draft.title}` : "› New");
  setText("make-state");
  $("make-results").replaceChildren();
  $("make-try").replaceChildren();
  putOnJobCanvas(draft);
  startedAs = JSON.stringify(asIs());
  clearJobChat();
}

$("job-shelf").append(...[["People give", "input"], ["Steps", "step"]].map(([title, kind]) => {
  const shelf = element("div", "shelf");
  shelf.append(element("h3", "", title), ...BLOCKS.filter(({ box }) => box.kind === kind).map(({ name, box }) => {
    const made = element("button", "part", name);
    made.type = "button";
    made.draggable = true;
    made.ondragstart = (event) => event.dataTransfer.setData("text/plain", name);
    made.onclick = () => addBox(box);
    return made;
  }));
  return shelf;
}));
$("job-tidy").onclick = () => {
  jobCanvas.tidy();
  jobCanvas.draw();
};
$("make-name").oninput = () => { draft.title = $("make-name").value; drawHint(); };
$("make-panel").addEventListener("input", drawHint);
$("job-canvas").ondragover = (event) => event.preventDefault();
$("job-canvas").ondrop = (event) => {
  event.preventDefault();
  const block = BLOCKS.find(({ name }) => name === event.dataTransfer.getData("text/plain"));
  if (block) addBox(block.box, jobCanvas.point(event));
};
$("make-panel").onsubmit = (event) => event.preventDefault();

$("make-run").onclick = async () => {
  if (checking) return setText("make-state", "Another job is running. Try again when it has ended.");
  let tried;
  try {
    tried = asDraft();
  } catch (error) {
    return setText("job-problem", error.message);
  }
  setText("job-problem");
  // The draft names what people give by its place.
  const chosen = givenBy($("make-try"));
  const given = Object.fromEntries(inOrder()[0].map((box, i) => [`i${i}`, chosen[box.id]]));
  $("make-run").disabled = true;
  await follow("/api/recipe-drafts/runs", { draft: tried, given }, () => !$("job-make").hidden, "make-state", "make-results");
  $("make-run").disabled = false;
};

$("make-save").onclick = async () => {
  setText("job-problem");
  $("make-save").disabled = true;
  try {
    await api("/api/recipes", { method: "POST", body: JSON.stringify({ draft: asDraft(), replaces: edited }) });
    await showJobs();
  } catch (error) {
    setText("job-problem", error.message);
    $("job-problem").scrollIntoView({ block: "nearest" });
  }
  $("make-save").disabled = false;
};

$("job-new").addEventListener("click", () => build().catch((error) => setText("job-problem", error.message)));
$("job-file-add").onclick = () => $("job-file").click();

addEventListener("hashchange", () => {
  if (history.state?.at === undefined) history.replaceState({ at: historyAt + 1 }, "");
  if (leaving()) {
    if (!confirm("Leave without saving?\n\nWhat you changed on this page is not saved.")) return history.go(historyAt - history.state.at);
    editing = null;
  }
  historyAt = history.state.at;
  if (editing?.at !== location.hash) {
    editing = null;
    $("pair-form").hidden = true; // until it holds the right question
  }
  if (!$("sign-in").hidden) return;
  showView();
  poll();
});
let typing;
for (const [id, link] of [
  ["search", (q) => filesLink({ ...view(), q, page: 0 })], ["question-search", (q) => address("questions", { q, wrong: view().wrong || "" })],
  ["learned-search", (q) => learnedLink({ q })],
]) {
  $(id).addEventListener("input", () => {
    clearTimeout(typing);
    typing = setTimeout(() => {
      history.replaceState(history.state, "", link($(id).value.trim()));
      shownAs = location.hash; // still in the same place: the focus stays in the field
      poll();
    }, 200);
  });
}
$("sort").addEventListener("change", () => {
  history.replaceState(history.state, "", filesLink({ ...view(), sort: $("sort").value, page: 0 }));
  shownAs = location.hash;
  poll();
});
document.addEventListener("visibilitychange", () => { if (!document.hidden && $("sign-in").hidden) poll(); });
/** Under a control plane, this page and those where the monkey is set up are one to the person: all have the menu in menu.js. */
async function useMonkeyMenu() {
  const me = await fetch("/api/me").then((response) => (response.ok ? response.json() : null)).catch(() => null); // the page works without it
  const id = BASE.split("/").pop();
  const view = (name) => document.querySelector(`[data-view=${name}]`);
  const below = PARTS.map(view);
  for (const node of below) node.classList.add("under");
  setLabel(view("overview"), "Health");
  const groups = monkeyMenu(id, me);
  const operates = groups.some(({ items }) => items.some(({ name }) => name === "checks"));
  const nodes = menuGroups(groups, ({ name, text, icon, href, own }) => {
    const node = own ? view(name) : element("a");
    node.className = "";
    if (!own) node.href = href;
    if (name === "documents") node.dataset.also = "files"; // what it read is a page of that section
    node.replaceChildren(menuIcon(icon), element("span", "", text));
    return name === "checks" ? [node, ...below] : [node];
  });
  if (!operates) nodes.at(-1).append(view("learned"));
  const rest = [...document.querySelectorAll("header [data-view]")];
  for (const node of rest) node.classList.add("gone"); // such as Files, which is a page of Documents here
  $("nav").replaceChildren(...nodes, ...rest);
  $("files-crumb").hidden = !operates;
  $("files-crumb").querySelector("a").href = `/#agent/${id}/documents`;
  $("all-agents").hidden = false;
  $("all-agents").textContent = "‹ All monkeys";
  document.querySelector(".brand .mark").hidden = true;
  $("agent").classList.add("plane");
}

/** What a section begins with: how it is now, in a line or two. Sections of the control plane have the same. */
function drawNow(id, value, note = "", warn = "") {
  const text = element("p", "note", note);
  if (warn) text.append(note ? " " : "", element("strong", "warn", warn));
  const panel = element("section", "panel now");
  panel.append(element("h2", "", value), text);
  if ($(id).innerHTML !== panel.outerHTML) $(id).replaceChildren(panel);
}

if (BASE) {
  $("nav").hidden = true; // until it is known what this person may see
  $("no-files").textContent = "Nothing read yet. Upload documents on this monkey's page in the control plane.";
  $("keep-how").textContent = "Put these in the monkey's settings in the control plane, and restart the monkey.";
}
(BASE ? useMonkeyMenu() : Promise.resolve()).then(poll);
