"use strict";
// Everything from the server, from agents and from people is set as text, never as markup.

const POLL_MS = 3000;
const ROLES = ["viewer", "operator", "admin"];
const VIEWS = ["agents", "agent-view", "form-view", "access", "models", "provider-view", "folders", "tokens", "alerts", "audit"];
const NEEDS = { "form-view": "operator", access: "operator", models: "operator", "provider-view": "operator", folders: "operator", alerts: "admin", audit: "admin" };
const TABS = { overview: "Overview", documents: "Documents", access: "Access", settings: "Settings", logs: "Logs" };
const $ = (id) => document.getElementById(id);

let me = null;
let agents = [];
let shownAs = null; // the address last shown, to notice arriving at another one
let halted = false; // whether the launcher was last said to be out of reach

// --- small tools

async function api(path, method = "GET", data) {
  const body = data instanceof Blob ? data : data && JSON.stringify(data);
  const response = await fetch(path, { method, body });
  const reply = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw Object.assign(new Error(reply.error || `The server answered with status ${response.status}.`), { status: response.status });
  }
  return reply;
}

function element(tag, className, ...content) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  node.append(...content.map((part) => (part instanceof Node ? part : String(part))));
  return node;
}

function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  svg.setAttribute("class", "icon");
  svg.setAttribute("aria-hidden", "true");
  use.setAttribute("href", `#i-${name}`);
  svg.append(use);
  return svg;
}

function button(text, picture, work, kind = "") {
  const node = element("button", kind, ...(picture ? [icon(picture)] : []), element("span", "", text));
  node.type = "button";
  node.onclick = async () => {
    node.disabled = true;
    await work();
    node.disabled = false;
  };
  return node;
}

function link(text, href, picture, kind = "button") {
  const node = element("a", kind, ...(picture ? [icon(picture)] : []), element("span", "", text));
  node.href = href;
  return node;
}

const atLeast = (role) => ROLES.indexOf(me.role) >= ROLES.indexOf(role);
const number = (value) => value.toLocaleString();
const plural = (count, word) => `${count} ${word}${count === 1 ? "" : "s"}`;
const known = (value) => value ?? "–";
const date = (seconds) => new Date(seconds * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
const size = (bytes) => (bytes < 1e6 ? `${Math.max(1, Math.round(bytes / 1000))} KB` : `${(bytes / 1e6).toFixed(1)} MB`);

function ago(seconds) {
  const past = Math.max(0, Math.round(Date.now() / 1000 - seconds));
  if (past < 35) return "Just now"; // agents report every 10 seconds
  if (past < 60) return "Under a minute ago";
  return past < 3600 ? `${Math.floor(past / 60)} min ago` : date(seconds);
}

/** Draws again only if something changed, so that the focus and open menus stay as they are. */
function paint(node, facts, draw) {
  const version = JSON.stringify(facts);
  if (node.dataset.version === version) return;
  const reachable = () => [...node.querySelectorAll("a, button")];
  const place = reachable().indexOf(document.activeElement);
  const words = document.activeElement?.textContent;
  node.dataset.version = version;
  node.replaceChildren(...draw());
  // Never onto another button, which the next key press would then push.
  const same = place >= 0 && reachable()[place];
  if (same && same.textContent === words) same.focus();
}

function say(node, message) {
  node.textContent = message || "";
  if (node.classList.contains("alert")) node.hidden = !message;
}

/** Runs what someone asked for, and says beside it why it did not work. */
async function attempt(node, work) {
  say(node, "");
  try {
    await work();
    return true;
  } catch (error) {
    if (error.status === 401) signedOut();
    else say(node, error.message);
    return false;
  }
}

function facts(node, pairs) {
  paint(node, pairs, () => pairs.flatMap(([name, value]) => [element("dt", "", name), element("dd", "", value)]));
}

function table(node, heads, rows) {
  const line = (tag, cells) => element("tr", "", ...cells.map((cell) => element(tag, "", cell)));
  node.replaceChildren(element("thead", "", line("th", heads)), element("tbody", "", ...rows.map((row) => line("td", row))));
  node.hidden = !rows.length;
}

function confirmed(title, text, yes) {
  $("confirm-title").textContent = title;
  $("confirm-text").textContent = text;
  $("confirm-yes").textContent = yes;
  const dialog = $("confirm");
  dialog.returnValue = "";
  dialog.showModal();
  $("confirm-no").focus();
  return new Promise((done) => { dialog.onclose = () => done(dialog.returnValue === "yes"); });
}
$("confirm-yes").onclick = () => $("confirm").close("yes");
$("confirm-no").onclick = () => $("confirm").close("");

async function copy(node, text) {
  const before = node.textContent;
  await navigator.clipboard.writeText(text).then(() => { node.textContent = "Copied"; }, () => { node.textContent = "Not copied"; });
  setTimeout(() => { node.textContent = before; }, 1500);
}

// --- agents, in the overview and on their own page

const STATE = { running: "good", starting: "warn", stopping: "warn", crashed: "bad", "not responding": "bad", stopped: "off" };
const HEALTH = { healthy: ["good", "Healthy"], deteriorating: ["warn", "Deteriorating"], poor: ["bad", "Poor"], unknown: ["", "Not checked"] };
const WORK = { checking: "Looking for changes", converting: "Reading", summarising: "Describing", picturing: "Reading pictures in" };

async function order(agent, action) {
  await attempt($("problem"), async () => {
    await api(`/api/agents/${agent.id}/${action}`, "POST");
    await refresh();
  });
}

function orders(agent, all) {
  const shown = [];
  const ask = link("Ask", `/agents/${agent.id}/#test`, "ask", "button primary");
  if (agent.state === "running") shown.push(ask);
  if (!atLeast("operator")) return shown;
  if (["stopped", "crashed"].includes(agent.state)) shown.push(button("Start", "play", () => order(agent, "start"), "primary"));
  if (all && ["running", "not responding"].includes(agent.state)) shown.push(link("Monkey page", `/agents/${agent.id}/`));
  if (agent.newer && !agent.upgrading) shown.push(button("Upgrade", "newer", () => order(agent, "upgrade")));
  if (["running", "not responding"].includes(agent.state)) shown.push(button("Restart", "refresh", () => order(agent, "restart")));
  if (["running", "not responding", "starting"].includes(agent.state)) shown.push(button("Stop", "stop", () => order(agent, "stop")));
  if (all && ["running", "not responding", "starting", "stopping"].includes(agent.state)) {
    shown.push(button("Force stop", "kill", () => order(agent, "kill")));
  }
  if (all && atLeast("admin") && ["stopped", "crashed"].includes(agent.state)) shown.push(button("Delete", "delete", () => remove(agent)));
  return shown;
}

async function remove(agent) {
  if (!await confirmed(`Delete ${agent.name}?`, "Its settings, uploaded documents, check questions and history go too. This cannot be undone. Files in document stores stay.", "Delete the monkey")) return;
  await attempt($("problem"), async () => {
    if (agent.state === "crashed") await api(`/api/agents/${agent.id}/stop`, "POST");
    await api(`/api/agents/${agent.id}`, "DELETE");
    location.hash = "";
  });
}

function healthText({ health }) {
  if (!health) return "–";
  const [kind, word] = HEALTH[health.status];
  return element("span", kind, health.score === null ? word : `${word}, ${health.score}%`);
}

function statusFacts(agent) {
  const { report } = agent;
  const { files, status } = report.ingest || {};
  const asked = report.questions;
  const found = [
    ["Health", healthText(report)],
    ["Documents", files ? `${known(files.ingested)}${files.failed ? `, ${files.failed} failed` : ""}${status !== "idle" && status !== "checking" ? ", reading" : ""}` : "–"],
    ["Questions", asked ? `${known(asked.running)} running, ${known(asked.waiting)} waiting` : "–"],
    ["Tokens today", agent.definition.daily_tokens ? `${number(agent.tokens_today)} of ${number(agent.definition.daily_tokens)}` : number(agent.tokens_today)],
    ["Last contact", agent.heard_at ? ago(agent.heard_at) : "–"],
  ];
  return found.map(([name, value]) => element("div", "", element("dt", "", name), element("dd", "", value)));
}

function troubles(agent) {
  const { ingest = {} } = agent.report;
  const again = agent.error && agent.state === "running" && !agent.error.startsWith("The new version") ? "It is running again. What went wrong before: " : "";
  const found = [again + agent.error, ingest.error, ingest.unsupported];
  if (ingest.missing?.length) found.push(`Cannot be reached at the moment: ${ingest.missing.join(", ")}. What was read before stays.`);
  const { tokens_today: used, definition: { daily_tokens: limit } } = agent;
  if (limit && used >= limit) found.push(`It has used its ${number(limit)} tokens for today, and answers again from 00:00 UTC. Raise the limit in its settings to go on now.`);
  const lines = found.filter(Boolean).map((text) => element("p", "trouble", text));
  if (agent.next_try_at) lines.push(element("p", "warn", `It is started again at ${new Date(agent.next_try_at * 1000).toLocaleTimeString()}.`));
  if (ingest.status in WORK && ingest.status !== "checking") {
    lines.push(element("p", "note", `${WORK[ingest.status]} ${ingest.current}${ingest.total ? `, ${ingest.position} of ${ingest.total}` : ""}`));
  }
  if (agent.upgrading) {
    lines.push(element("p", "note", agent.upgrading === "waiting" ? "It is upgraded when its turn comes."
      : agent.wanted === "running" ? "A new version of Search Monkey is being tried. If it does not work, the earlier one runs again."
        : "It tries the new version of Search Monkey at its next start."));
  } else if (agent.newer) {
    lines.push(element("p", "note", "A newer version of Search Monkey is ready. Upgrading restarts the monkey, and goes back by itself if that fails."));
  }
  if (agent.restart_needed) {
    const note = element("div", "alert", "The saved settings are newer than those it runs with. Restart it to apply them.");
    note.append(element("div", "actions", button("Restart now", "refresh", () => order(agent, "restart"))));
    lines.push(note);
  }
  return lines;
}

const stateText = (agent) => element("span", `state ${STATE[agent.state] || ""}`, agent.state);

function drawCard(agent) {
  const card = element("section", "panel");
  const name = element("h2", "", link(agent.name, `#agent/${agent.id}`, "", ""));
  card.append(element("div", "head", name, stateText(agent), element("div", "actions", ...orders(agent, false))));
  if (agent.description) card.append(element("p", "note", agent.description));
  if (atLeast("operator")) card.append(element("dl", "strip", ...statusFacts(agent)), ...troubles(agent));
  return card;
}

function refreshAgents() {
  const running = agents.filter((agent) => agent.state === "running").length;
  $("summary").textContent = agents.length ? `${running} of ${agents.length} running` : "";
  const seen = agents.map((agent) => ({ ...agent, heard_at: agent.heard_at && ago(agent.heard_at) }));
  paint($("cards"), seen, () => agents.map(drawCard));
  const newer = atLeast("admin") ? agents.filter((agent) => agent.newer && !agent.upgrading).length : 0;
  paint($("all-actions"), newer, () => (newer > 1 ? [button("Upgrade all", "newer", upgradeAll)] : []));
  $("no-agents").hidden = agents.length > 0;
  $("no-agents").textContent = atLeast("operator")
    ? "No monkeys yet. Make one with New monkey, then upload the documents it should answer from."
    : "No monkey is open to your groups yet. Ask an operator for access.";
}

async function upgradeAll() {
  const text = "Each running monkey restarts with the newest version of Search Monkey, one after another. If one does not work with it, that one goes back and the rest are left as they are.";
  if (!await confirmed("Upgrade all monkeys?", text, "Upgrade all")) return;
  await attempt($("problem"), async () => { await api("/api/upgrade", "POST"); await refresh(); });
}

function drawConnect(agent) {
  const address = `${location.origin}/agents/${agent.id}`;
  const protocols = agent.definition?.protocols || ["rest", "mcp"];
  const lines = [];
  if (protocols.includes("rest")) lines.push(["REST", `${address}/api/ask`]);
  if (protocols.includes("mcp")) {
    lines.push(["MCP", `${address}/mcp`]);
    if (me.tools_client_id) {
      lines.push(["Claude Code, signing in", `claude mcp add --transport http ${agent.id} ${address}/mcp --client-id ${me.tools_client_id} --callback-port 8765`]);
    }
    lines.push(["Claude Code, with a token", `claude mcp add --transport http ${agent.id} ${address}/mcp --header "Authorization: Bearer YOUR_TOKEN"`]);
  }
  paint($("connect"), lines, () => lines.flatMap(([name, text]) => {
    const copier = element("button", "copy", "Copy");
    copier.type = "button";
    copier.setAttribute("aria-label", `Copy ${name}`);
    copier.onclick = () => copy(copier, text);
    return [element("dt", "", name), element("dd", "", text, ...(navigator.clipboard ? [copier] : []))];
  }));
}

async function refreshAgent({ id, tab }, arrived) {
  const agent = agents.find((one) => one.id === id);
  if (!agent) {
    $("agent-view").hidden = true;
    return say($("problem"), "There is no such monkey, or you may not use it.");
  }
  $("agent-view").hidden = false;
  document.title = `${agent.name}, Search Monkey`;
  $("agent-name").textContent = agent.name;
  $("agent-description").textContent = agent.description;
  paint($("agent-state"), agent.state, () => [stateText(agent)]);
  paint($("agent-actions"), [agent.state, id, agent.newer, agent.upgrading], () => orders(agent, true));
  drawConnect(agent);
  const operator = atLeast("operator");
  $("agent-tabs").hidden = !operator;
  if (!operator) return;
  paint($("agent-notes"), [agent.error, agent.state, agent.report.ingest, agent.next_try_at, agent.restart_needed,
    agent.newer, agent.upgrading, agent.wanted, agent.definition.daily_tokens, agent.tokens_today], () => troubles(agent));
  paint($("agent-tabs"), [id, tab], () => Object.entries(TABS).map(([name, text]) => {
    const node = link(text, `#agent/${id}/${name}`, "", "");
    if (name === tab) node.setAttribute("aria-current", "page");
    return node;
  }));
  paint($("agent-facts"), [agent.report, agent.heard_at && ago(agent.heard_at), agent.tokens_today, agent.definition.daily_tokens], () => statusFacts(agent));
  if (tab === "overview") await refreshUsage(agent, arrived);
  if (tab === "documents") await refreshDocuments(agent);
  if (tab === "access" && arrived) openAccess(agent);
  if (tab === "settings") await refreshSettings(agent, arrived);
  if (tab === "logs" && arrived) await refreshLogs();
}

async function refreshUsage(agent, arrived) {
  const now = JSON.stringify([agent.id, agent.tokens_today, agent.definition.daily_tokens]);
  if (!arrived && $("usage").dataset.of === now) return;
  const here = location.hash;
  const { days, daily_tokens: limit } = await api(`/api/agents/${agent.id}/usage`);
  if (location.hash !== here) return;
  $("usage").dataset.of = now;
  $("usage-limit").textContent = limit ? `At most ${number(limit)} in a day` : "No daily limit";
  table($("usage"), ["Day (UTC)", "Read", "Written", "Together", "Calls"], days.map((one) => [
    one.day, number(one.input), number(one.output), number(one.input + one.output), number(one.calls)]));
  $("no-usage").hidden = days.length > 0;
}

// --- documents

const inPath = (name) => name.split("/").map(encodeURIComponent).join("/");
const uploads = {}; // by agent and datasource: what is being uploaded, and what went wrong

async function refreshDocuments(agent) {
  const here = location.hash;
  const [{ datasources }, read] = await Promise.all([
    api(`/api/agents/${agent.id}/documents`),
    agent.state === "running" ? api(`/agents/${agent.id}/api/files?limit=200`).catch(() => null) : null,
  ]);
  if (location.hash !== here) return;
  const files = Array.isArray(read?.files) ? read.files : null;
  const about = new Map((files || []).map((file) => [String(file.path), file]));
  const all = files !== null && read.total <= files.length;
  paint($("sources"), [agent.id, datasources, files, uploads], () => datasources.map((source) => drawSource(agent, source, about, all)));
}

const READ = { ingested: ["good", "Ingested"], duplicate: ["", "Same as another"], failed: ["bad", "Failed"] };

function drawSource(agent, source, about, all) {
  const key = `${agent.id}/${source.name}`;
  const panel = element("section", "panel");
  const head = element("div", "head", element("h2", "", source.name));
  panel.append(head);
  if (source.folder) {
    head.append(element("p", "note", `From the document store ${source.folder}`));
    head.append(element("div", "actions", link("See its files", `/agents/${agent.id}/#files`)));
    panel.append(element("p", "note", "The monkey reads these documents where they are kept. They are listed on the monkey's page while it runs."));
    return panel;
  }
  const chooser = element("input");
  chooser.type = "file";
  chooser.accept = ".pdf";
  chooser.multiple = true;
  chooser.hidden = true;
  chooser.onchange = () => send(agent, source, [...chooser.files]);
  const busy = uploads[key]?.now;
  const add = button("Upload PDFs", "upload", () => chooser.click(), "primary");
  add.disabled = Boolean(busy);
  head.append(element("p", "note", plural(source.documents.length, "document")), element("div", "actions", add), chooser);
  panel.ondragover = (event) => { event.preventDefault(); panel.classList.add("over"); };
  panel.ondragleave = () => panel.classList.remove("over");
  panel.ondrop = (event) => {
    event.preventDefault();
    panel.classList.remove("over");
    if (!uploads[key]?.now) send(agent, source, [...event.dataTransfer.files]);
  };
  const status = element("p", "note", busy || "");
  status.setAttribute("role", "status");
  panel.append(status, ...(uploads[key]?.failed || []).map((text) => element("p", "bad", text)));
  if (!source.documents.length) panel.append(element("p", "empty", "Nothing here yet. Upload PDFs, or drop them on this box."));
  for (const file of source.documents) panel.append(drawDocument(agent, source, file, about.get(`${source.name}/${file.name}`), all));
  return panel;
}

function drawDocument(agent, source, file, read, all) {
  const [kind, word] = READ[read?.status] || ["note", all ? "Waiting to be read" : ""];
  const pages = Number.isInteger(read?.page_count) && read.page_count ? plural(read.page_count, "page") : "";
  const drop = button("Delete", "", async () => {
    if (!await confirmed(`Delete ${file.name}?`, "The monkey forgets it. This cannot be undone.", "Delete the document")) return;
    await attempt($("problem"), async () => {
      await api(`/api/agents/${agent.id}/documents/${source.name}/${inPath(file.name)}`, "DELETE");
      await refresh();
    });
  });
  drop.setAttribute("aria-label", `Delete ${file.name}`);
  const row = element("div", "file", element("span", "path", file.name), element("span", kind, word),
    element("span", "number", pages), element("span", "number", size(file.size)), drop);
  if (read?.error) row.append(element("p", "why bad", read.error));
  return row;
}

async function send(agent, source, files) {
  const key = `${agent.id}/${source.name}`;
  const failed = [];
  for (const [i, file] of files.entries()) {
    uploads[key] = { now: `Uploading ${file.name}, ${i + 1} of ${files.length}`, failed };
    await refresh();
    const path = `/api/agents/${agent.id}/documents/${source.name}/${encodeURIComponent(file.name)}`;
    try {
      await api(path, "PUT", file).catch(async (error) => {
        if (error.status !== 409 || !/already/.test(error.message)) throw error;
        const text = "There is a document of this name already. The new file takes its place, and the old one is gone.";
        if (await confirmed(`Replace ${file.name}?`, text, "Replace it")) await api(`${path}?replace=true`, "PUT", file);
      });
    } catch (error) {
      failed.push(`${file.name}: ${error.message}`);
    }
  }
  uploads[key] = { now: "", failed };
  await refresh();
}

// --- access

let opened = null; // the agent whose access is being edited, as it was then

const KINDS_OF_WHO = { access: "Group", people: "Person" }; // by the setting that holds them
const NAMES_OF = { access: "known-groups", people: "known-people" };

/** Offers the groups and people that are known, so that nobody has to remember how they are written. */
async function offerNames() {
  const found = await api("/api/known-names");
  for (const [id, names] of [["known-groups", found.groups], ["known-people", found.people]]) {
    $(id).replaceChildren(...names.map((name) => new Option(name)));
  }
}

function suitName(field, setting) {
  field.setAttribute("list", NAMES_OF[setting]);
  field.placeholder = setting === "access" ? "/HR" : "ana";
}

function sourceTicks(sources, chosen) {
  return element("div", "ticks", ...sources.map((source) => {
    const box = element("input");
    box.type = "checkbox";
    box.value = source;
    box.checked = chosen.includes(source);
    return element("label", "tick", box, ` ${source}`);
  }));
}
const ticked = (node) => [...node.querySelectorAll("input:checked")].map((box) => box.value);

function openAccess(agent) {
  opened = agent;
  say($("access-problem"), "");
  $("groups").replaceChildren(...Object.keys(KINDS_OF_WHO).flatMap((setting) =>
    Object.entries(agent.definition[setting]).map(([who, sources]) => drawWho(setting, who, sources))));
  $("no-groups").hidden = $("groups").children.length > 0;
  attempt($("access-problem"), offerNames);
}

function drawWho(setting, who, chosen) {
  const row = element("li", "group");
  const kind = element("select", "", ...Object.entries(KINDS_OF_WHO).map(([value, text]) => new Option(text, value)));
  kind.value = setting;
  const name = element("input");
  name.value = who;
  name.required = true;
  name.maxLength = 200;
  suitName(name, setting);
  kind.onchange = () => suitName(name, kind.value);
  const drop = button("Remove", "", () => { row.remove(); $("no-groups").hidden = $("groups").children.length > 0; });
  row.append(element("label", "", "Kind", kind), element("label", "", "Name", name),
    element("fieldset", "", element("legend", "", "May ask about"), sourceTicks(opened.definition.datasources, chosen)), drop);
  return row;
}

$("add-group").onclick = () => {
  const { datasources } = opened.definition;
  $("groups").append(drawWho("access", "", datasources.length === 1 ? datasources : []));
  $("no-groups").hidden = true;
  $("groups").lastElementChild.querySelector("input").focus();
};
$("tab-access").onsubmit = async (event) => {
  event.preventDefault();
  say($("access-saved"), "");
  const agent = opened;
  await attempt($("access-problem"), async () => {
    const found = { access: {}, people: {} };
    for (const row of $("groups").children) {
      const rules = found[row.querySelector("select").value];
      const who = row.querySelector("input").value.trim();
      const chosen = ticked(row);
      if (Object.hasOwn(rules, who)) throw new Error(`${who} is there twice.`);
      if (!chosen.length) throw new Error(`Tick at least one datasource for ${who}, or remove the row.`);
      rules[who] = chosen;
    }
    const saved = await api(`/api/agents/${agent.id}/access`, "PUT", { version: agent.version, ...found });
    if (opened === agent) openAccess(saved);
    say($("access-saved"), "Saved.");
    await refresh();
  });
};

// --- access to all agents, by group and person

const mayAsk = (agent, setting, who) => (Object.hasOwn(agent.definition[setting], who) ? agent.definition[setting][who] : []);

function drawGrants(setting, who) {
  $("grants").replaceChildren(...agents.map((agent) => {
    const row = element("fieldset", "grant", element("legend", "", agent.name), sourceTicks(agent.definition.datasources, mayAsk(agent, setting, who)));
    row.dataset.agent = agent.id;
    return row;
  }));
}

function editGrants(setting, who) {
  $("grant-kind").value = setting;
  $("grant-name").value = who;
  suitName($("grant-name"), setting);
  drawGrants(setting, who);
  $("grant-title").textContent = who ? `Change access for ${who}` : "Give access";
  $("grant-cancel").hidden = !who;
}

/** For someone who has access already, their ticks are shown, so that saving takes nothing away unseen. */
function grantNamed() {
  const setting = $("grant-kind").value;
  const who = $("grant-name").value.trim();
  say($("grant-saved"), "");
  suitName($("grant-name"), setting);
  if (who && agents.some((agent) => mayAsk(agent, setting, who).length)) editGrants(setting, who);
  else {
    $("grant-title").textContent = "Give access";
    $("grant-cancel").hidden = true;
  }
}
$("grant-kind").onchange = grantNamed;
$("grant-name").onchange = grantNamed;
$("grant-cancel").onclick = () => { say($("grant-problem"), ""); editGrants("access", ""); };

/** Saves what one group or person may ask, in each agent where that changes. */
async function saveGrants(setting, who, wanted) {
  const done = [];
  try {
    for (const agent of agents) {
      const sources = wanted[agent.id] ?? [];
      if (JSON.stringify([...sources].sort()) === JSON.stringify([...mayAsk(agent, setting, who)].sort())) continue;
      const rules = Object.fromEntries(Object.entries(agent.definition[setting]).filter(([name]) => name !== who));
      if (sources.length) rules[who] = sources;
      await api(`/api/agents/${agent.id}/access`, "PUT", { version: agent.version, [setting]: rules });
      done.push(agent.name);
    }
  } catch (error) {
    if (done.length) error.message += ` This was saved already for ${done.join(", ")}.`;
    throw error;
  } finally {
    await refresh();
  }
}

$("access-form").onsubmit = (event) => {
  event.preventDefault();
  say($("grant-saved"), "");
  attempt($("grant-problem"), async () => {
    const setting = $("grant-kind").value;
    const who = $("grant-name").value.trim();
    const wanted = Object.fromEntries([...$("grants").children].map((row) => [row.dataset.agent, ticked(row)]));
    if (!who) throw new Error("Name a group or a person.");
    if (!Object.values(wanted).some((sources) => sources.length)) {
      throw new Error("Tick at least one datasource. To take access away, use Remove in the list.");
    }
    await saveGrants(setting, who, wanted);
    editGrants("access", "");
    say($("grant-saved"), `Saved for ${who}.`);
  });
};

async function refreshAccess(now, arrived) {
  if (arrived) {
    say($("grant-problem"), "");
    say($("grant-saved"), "");
    editGrants("access", "");
    await offerNames();
  }
  const rows = Object.keys(KINDS_OF_WHO).flatMap((setting) =>
    [...new Set(agents.flatMap((agent) => Object.keys(agent.definition[setting])))].sort().map((who) => ({
      setting, who,
      may: agents.filter((agent) => mayAsk(agent, setting, who).length)
        .map((agent) => [agent.id, agent.name, mayAsk(agent, setting, who), agent.definition.datasources.length]),
    })));
  $("no-access").hidden = rows.length > 0;
  paint($("access-list"), rows, () => {
    if (!rows.length) return [];
    const list = element("table", "");
    table(list, ["Who", "Kind", "May ask", ""], rows.map(({ setting, who, may }) => [
      who, KINDS_OF_WHO[setting],
      element("div", "", ...may.map(([id, name, sources, all]) => element("div", "", link(name, `#agent/${id}/access`, "", ""),
        element("span", "note", ` ${sources.length === all ? "everything" : sources.join(", ")}`)))),
      actions(button("Change", "", () => {
        say($("grant-problem"), "");
        say($("grant-saved"), "");
        editGrants(setting, who);
        $("access-form").scrollIntoView();
        $("grant-name").focus({ preventScroll: true });
      }), button("Remove", "", async () => {
        if (!await confirmed(`Take all access from ${who}?`, `This stops at once for ${may.map(([, name]) => name).join(", ")}, except where another entry here still allows it.`, "Take access away")) return;
        say($("grant-saved"), "");
        if (await attempt($("grant-problem"), () => saveGrants(setting, who, {}))) {
          editGrants("access", "");
          say($("grant-saved"), `Removed ${who}.`);
        }
      })),
    ]));
    return [list];
  });
}

// --- settings, earlier versions and logs

const yes = (value) => (value ? "Yes" : "No");

async function refreshSettings(agent, arrived) {
  const d = agent.definition;
  $("edit-link").href = `#edit/${agent.id}`;
  $("settings-version").textContent = `Version ${agent.version}${agent.running_version ? `, running version ${agent.running_version}` : ""}`;
  facts($("settings"), [
    ["Name in addresses", agent.id],
    ["Provider", d.provider], ["Model", d.model || "The provider's usual one"], ["Thinking", yes(d.think)],
    ["Reads scans with", d.vision_model || "No model"],
    ["Datasources", d.datasources.map((name) => (d.folders[name] ? `${name} (from ${d.folders[name]})` : name)).join(", ")],
    ["How it answers", d.meta_prompt || "No instructions of its own"],
    ["Other programs", d.protocols.map((name) => name.toUpperCase()).join(" and ") || "None"],
    ["Limits", `${d.memory_mb} MB of memory, ${plural(d.cpus, "CPU")}, ${d.daily_tokens ? `${number(d.daily_tokens)} tokens in a day` : "any number of tokens"}`],
    ["Search Monkey built", agent.built ? date(Date.parse(agent.built) / 1000) : "Chosen at its first start"],
    ["Created", `${date(agent.created_at)} by ${agent.created_by}`],
  ]);
  if (!arrived && $("versions").dataset.of === `${agent.id} ${agent.version}`) return;
  const { versions } = await api(`/api/agents/${agent.id}/versions`);
  $("versions").dataset.of = `${agent.id} ${agent.version}`;
  table($("versions"), ["When", "Version", "Who", "What changed", ""], versions.map((one, i) => [
    date(one.created_at), one.version, one.created_by, one.version === 1 ? "Created" : changed(versions[i + 1]?.definition, one.definition),
    one.version === agent.version ? "" : actions(button("Bring back", "", () => bringBack(agent, one)))]));
}

async function bringBack(agent, { version, definition }) {
  const lines = differences(agent.definition, definition).filter(([name]) => !["access", "people"].includes(name));
  if (!lines.length) return say($("versions-problem"), `Version ${version} has the settings of now, apart from who may ask.`);
  const text = lines.map(([name, was, will]) => `${name}: ${was} → ${will}`).join("\n");
  if (!await confirmed(`Bring back version ${version}?`, text, "Bring it back")) return;
  await attempt($("versions-problem"), async () => {
    await api(`/api/agents/${agent.id}/versions/${version}/restore`, "POST", { version: agent.version });
    await refresh();
  });
}

function inWords(value) {
  if (value === null || value === "" || (typeof value === "object" && !Object.keys(value).length)) return "not set";
  if (typeof value === "boolean") return yes(value).toLowerCase();
  if (Array.isArray(value)) return value.join(", ");
  if (typeof value === "object") return Object.entries(value).map(([name, one]) => `${name} (${inWords(one)})`).join(", ");
  const text = typeof value === "number" ? number(value) : value;
  return text.length > 300 ? `${text.slice(0, 300)}…` : text;
}

/** [setting, before, after] of each that is not the same. */
function differences(before, after) {
  return Object.keys(after).filter((name) => JSON.stringify(after[name]) !== JSON.stringify(before[name]))
    .map((name) => [name.replaceAll("_", " "), inWords(before[name] ?? null), inWords(after[name])]);
}

function changed(before, after) {
  if (!before) return ""; // further back than what was sent
  const lines = differences(before, after);
  if (!lines.length) return "Nothing";
  return element("details", "", element("summary", "", lines.map(([name]) => name).join(", ")),
    ...lines.map(([name, was, is]) => element("p", "change", element("strong", "", name), ` ${was} → ${is}`)));
}

async function refreshLogs() {
  const { id } = view();
  await attempt($("logs-problem"), async () => {
    const { logs } = await api(`/api/agents/${id}/logs?lines=300`);
    if (view().id !== id) return;
    $("logs").textContent = logs || "Nothing yet.";
    $("logs").scrollTop = $("logs").scrollHeight;
  });
}
$("refresh-logs").onclick = refreshLogs;

// --- the form for a new agent, and for changing one

const NUMBERS = ["context_tokens", "requests_per_minute", "concurrent_questions", "queue_size", "watch_minutes", "memory_mb", "cpus", "daily_tokens"];
const TEXTS = ["name", "description", "meta_prompt", "provider", "model", "vision_model"];
const NEW = {
  name: "", description: "", meta_prompt: "", datasources: ["documents"], folders: {}, provider: "ollama", model: "",
  context_tokens: null, requests_per_minute: null, think: false, protocols: ["mcp", "rest"], concurrent_questions: null,
  queue_size: 50, watch_minutes: 5, summaries: true, vision_model: "", access: {}, memory_mb: 1024, cpus: 2,
  daily_tokens: null,
};
let editing = null; // the agent as it was when the form was opened, or null for a new one
let providers = [];
let folders = [];

async function openForm({ id }) {
  const here = location.hash;
  [{ providers }, folders] = await Promise.all([api("/api/providers"), allStores()]);
  if (location.hash !== here) return;
  editing = id ? agents.find((agent) => agent.id === id) : null;
  if (id && !editing) return say($("problem"), "There is no such monkey.");
  const d = editing ? editing.definition : NEW;
  $("form-title").textContent = editing ? `Edit ${editing.name}` : "New monkey";
  document.title = `${$("form-title").textContent}, Search Monkey`;
  $("save").textContent = editing ? "Save" : "Create monkey";
  $("save-restart").hidden = editing?.wanted !== "running";
  $("start-now").hidden = Boolean(editing);
  $("cancel").href = editing ? `#agent/${id}/settings` : "#";
  say($("form-problem"), "");
  $("f-provider").replaceChildren(...providers.map((one) => new Option(one.name)));
  for (const name of [...TEXTS, ...NUMBERS]) $(`f-${name}`).value = d[name] ?? "";
  if (!editing && !$("f-provider").value) $("f-provider").selectedIndex = 0;
  $("f-think").checked = d.think;
  $("f-summaries").checked = d.summaries;
  $("f-rest").checked = d.protocols.includes("rest");
  $("f-mcp").checked = d.protocols.includes("mcp");
  $("f-sources").replaceChildren(...d.datasources.map((name) => drawSourceRow(name, d.folders[name])));
  $("f-no-stores").hidden = folders.length > 0;
  $("f-no-stores").replaceChildren("Documents are uploaded after the monkey is created. To have it read a folder, bucket or share instead, ",
    ...(atLeast("admin") ? ["add one under ", link("Document stores", "#folders", "", ""), " first."] : ["ask an administrator to add one under Document stores."]));
  showUsualModel();
  $("form-view").hidden = false;
  if (!editing) $("f-name").focus();
}

function showUsualModel() {
  const usual = providers.find((one) => one.name === $("f-provider").value)?.usual_model;
  $("f-model").placeholder = usual ? `Usual: ${usual}` : "Needed for this provider";
  $("f-model").required = !usual;
}
$("f-provider").onchange = showUsualModel;

function drawSourceRow(name, folder) {
  const row = element("li", "source");
  const field = element("input");
  field.value = name;
  field.required = true;
  field.maxLength = 48;
  field.pattern = "[a-z0-9]([a-z0-9\\-]*[a-z0-9])?";
  field.title = "Small letters, digits and dashes";
  field.dataset.before = name;
  const from = element("select", "", new Option("Uploaded here", ""), ...folders.map((one) => new Option(`${KINDS[one.kind]}: ${one.name}`, one.name)));
  from.value = folder || "";
  row.append(element("label", "", "Name", field), element("label", "", "Documents", from), button("Remove", "", () => row.remove()));
  return row;
}
$("add-source").onclick = () => {
  $("f-sources").append(drawSourceRow("", ""));
  $("f-sources").lastElementChild.querySelector("input").focus();
};

function formData() {
  const data = {};
  for (const name of TEXTS) data[name] = $(`f-${name}`).value.trim();
  for (const name of NUMBERS) data[name] = $(`f-${name}`).value === "" ? null : Number($(`f-${name}`).value);
  data.think = $("f-think").checked;
  data.summaries = $("f-summaries").checked;
  data.protocols = [["mcp", $("f-mcp")], ["rest", $("f-rest")]].filter(([, box]) => box.checked).map(([name]) => name);
  data.datasources = [];
  data.folders = {};
  for (const row of $("f-sources").children) {
    const name = row.querySelector("input").value.trim();
    data.datasources.push(name);
    if (row.querySelector("select").value) data.folders[name] = row.querySelector("select").value;
  }
  if (editing) {
    // Access goes with a datasource that is removed; who is left without any goes too.
    for (const setting of Object.keys(KINDS_OF_WHO)) {
      data[setting] = Object.fromEntries(Object.entries(editing.definition[setting])
        .map(([who, sources]) => [who, sources.filter((source) => data.datasources.includes(source))])
        .filter(([, sources]) => sources.length));
    }
  }
  return data;
}

async function save(restart) {
  if (!$("agent-form").reportValidity()) return;
  $("save").disabled = $("save-restart").disabled = true;
  const good = await attempt($("form-problem"), async () => {
    if (editing) {
      await api(`/api/agents/${editing.id}`, "PUT", { ...formData(), version: editing.version });
      if (restart) await api(`/api/agents/${editing.id}/restart`, "POST");
      location.hash = `#agent/${editing.id}/settings`;
    } else {
      const made = await api("/api/agents", "POST", formData());
      const start = $("f-start").checked;
      location.hash = `#agent/${made.id}/documents`;
      if (start) await api(`/api/agents/${made.id}/start`, "POST").catch((error) => say($("problem"), error.message));
    }
  });
  $("save").disabled = $("save-restart").disabled = false;
  if (!good) scrollTo(0, 0);
}
$("agent-form").onsubmit = (event) => { event.preventDefault(); save(false); };
$("save-restart").onclick = () => save(true);

// --- providers and document stores

const actions = (...nodes) => element("div", "actions", ...nodes);

/** How many agents use a provider, leading to which. One that also reads pictures with it counts once. */
function users(one) {
  const count = new Set(one.used_by.map((use) => use.id)).size;
  return count ? link(plural(count, "monkey"), `#models/${one.name}`, "", "") : element("span", "note", "No monkeys");
}

async function refreshProvider({ id }) {
  const here = location.hash;
  const one = (await api("/api/providers")).providers.find((found) => found.name === id);
  if (location.hash !== here) return;
  $("provider-title").textContent = one ? `Monkeys that use ${id}` : `There is no provider called ${id}`;
  document.title = `${$("provider-title").textContent}, Search Monkey`;
  const rows = (one?.used_by ?? []).map((use) => ({ ...use, agent: agents.find((found) => found.id === use.id) }));
  paint($("provider-agents"), [id, Boolean(one), rows.map((use) => [use, use.agent?.state])], () => {
    if (!rows.length) return [element("p", "empty", one ? "No monkey uses it." : "It may have been deleted.")];
    const list = element("table", "");
    table(list, ["Monkey", "Model", "Used for", "State"], rows.map((use) => [
      link(use.name, `#agent/${use.id}`, "", ""), use.model || "None set", use.for === "pictures" ? "Reading pictures" : "Answering",
      use.agent ? stateText(use.agent) : ""]));
    return [list];
  });
  $("provider-view").hidden = false;
}

async function openModels() {
  const found = (await api("/api/providers")).providers;
  table($("providers"), ["Name", "Kind", "Used by", "Address", "Key", ""], found.map((one) => [
    one.name, one.kind, users(one), one.base_url || "The usual one", one.has_key ? "Kept" : "None",
    atLeast("admin") ? actions(button("Change", "", () => {
      $("provider-name").value = one.name;
      $("provider-kind").value = one.kind;
      $("provider-url").value = one.base_url;
      $("provider-key").value = "";
      $("provider-name").focus();
    }), button("Delete", "", async () => {
      if (!await confirmed(`Delete the provider ${one.name}?`, "Its key is deleted too.", "Delete the provider")) return;
      await attempt($("provider-problem"), async () => { await api(`/api/providers/${one.name}`, "DELETE"); await openModels(); });
    })) : ""]));
}
$("provider-form").onsubmit = (event) => {
  event.preventDefault();
  attempt($("provider-problem"), async () => {
    const key = $("provider-key").value.trim();
    const data = { kind: $("provider-kind").value, base_url: $("provider-url").value.trim(), ...(key && { key }) };
    await api(`/api/providers/${encodeURIComponent($("provider-name").value.trim())}`, "PUT", data);
    $("provider-form").reset();
    await openModels();
  });
};

// For each kind: [setting, label, example, whether it is needed, type].
const STORE_FIELDS = {
  folder: [["path", "Folder on the server", "contracts/2026", true, "text"]],
  s3: [["endpoint", "Address of the storage", "https://s3.example.com", true, "url"], ["bucket", "Bucket", "documents", true, "text"],
    ["prefix", "Folder in the bucket", "All of it", false, "text"], ["region", "Region", "us-east-1", false, "text"],
    ["key_id", "Access key ID", "None, for a public bucket", false, "text"], ["secret_key", "Secret key", "", false, "password"]],
  smb: [["host", "Server", "nas.example.com", true, "text"], ["path", "Share and folder", "documents/contracts", true, "text"],
    ["user", "User", "None, for a share open to guests", false, "text"], ["password", "Password", "", false, "password"],
    ["domain", "Windows domain", "None", false, "text"]],
  nfs: [["host", "Server", "nas.example.com", true, "text"], ["path", "Exported folder", "/export/documents", true, "text"],
    ["version", "NFS version", "", true, ["4", "3"]]],
};
const STORE_NOTES = {
  folder: "",
  s3: "Works with Garage, Cloudflare R2, Backblaze B2, AWS and others. Give it a key that may only read. For Garage the region is usually garage, and for R2 it is auto. Monkeys fetch each PDF once, index it and keep only its text. They never get the key.",
  smb: "Give it a user that may only read. A change here reaches a monkey when it is restarted.",
  nfs: "The share must be exported to the machine that runs the monkeys, and its files readable for everyone or for user 10001. A change here reaches a monkey when it is restarted.",
};
const KINDS = { folder: "Folder on this server", s3: "S3 bucket", smb: "SMB share", nfs: "NFS share" };
let place = ""; // what to say of folders on this server

function drawStoreFields(settings = {}, kept = false) {
  const kind = $("store-kind").value;
  $("store-fields").replaceChildren(...STORE_FIELDS[kind].map(([name, label, example, needed, type]) => {
    const choices = Array.isArray(type);
    const field = element(choices ? "select" : "input", "", ...(choices ? type.map((one) => new Option(one)) : []));
    field.id = `store-${name}`;
    field.required = needed;
    field.value = settings[name] ?? (choices ? type[0] : "");
    if (!choices) {
      field.type = type;
      field.maxLength = 1000;
      field.autocomplete = type === "password" ? "new-password" : "off";
      field.spellcheck = false;
      field.placeholder = type === "password" && kept ? "Leave empty to keep the present one" : example;
      if (kind === "folder") field.setAttribute("list", "folder-choices");
    }
    return element("label", "", label, field);
  }));
  $("store-note").textContent = kind === "folder" ? place : STORE_NOTES[kind];
}
$("store-kind").onchange = () => drawStoreFields();

/** Server folders, buckets and shares, as one list. */
async function allStores() {
  const [{ folders: found }, { stores }] = await Promise.all([api("/api/folders"), api("/api/stores")]);
  return [...found.map((one) => ({ name: one.name, kind: "folder", where: one.path || "All of it", settings: { path: one.path } })), ...stores]
    .sort((one, other) => one.name.localeCompare(other.name));
}

const storeAt = (one) => `/api/${one.kind === "folder" ? "folders" : "stores"}/${encodeURIComponent(one.name)}`;

async function testStore(one) {
  say($("store-done"), "");
  say($("store-problem"), `Testing ${one.name}…`);
  await attempt($("store-problem"), async () => {
    const { said } = await api(`${storeAt(one)}/test`, "POST");
    say($("store-done"), `${one.name}: ${said}`);
  });
  if ($("store-problem").textContent) say($("store-problem"), `${one.name}: ${$("store-problem").textContent}`);
}

async function listStores() {
  const found = await allStores();
  table($("store-list"), ["Name", "Kind", "Where", ""], found.map((one) => [one.name, KINDS[one.kind], one.where,
    atLeast("admin") ? actions(...(one.kind === "folder" ? [] : [button("Test", "", () => testStore(one))]),
      button("Change", "", () => {
        $("store-kind").value = one.kind;
        $("store-name").value = one.name;
        drawStoreFields(one.settings, one.has_secret);
        $("store-fields").querySelector("input").focus();
      }), button("Delete", "", async () => {
        if (!await confirmed(`Stop offering ${one.name}?`, "The documents stay where they are.", "Stop offering it")) return;
        await attempt($("store-problem"), async () => { await api(storeAt(one), "DELETE"); await listStores(); });
      })) : ""]));
  $("no-stores").hidden = found.length > 0;
}

async function openFolders() {
  say($("store-problem"), "");
  say($("store-done"), "");
  await listStores();
  if (!atLeast("admin")) return;
  try {
    const { folders: choices } = await api("/api/folders/browse");
    $("folder-choices").replaceChildren(...choices.map((name) => new Option(name)));
    place = "The path starts from the place set as SERVER_FOLDERS on the server.";
  } catch (error) {
    place = error.message;
  }
  drawStoreFields();
}
$("store-form").onsubmit = (event) => {
  event.preventDefault();
  say($("store-done"), "");
  say($("store-problem"), "");
  attempt($("store-form-problem"), async () => {
    const kind = $("store-kind").value;
    const one = { kind, name: $("store-name").value.trim() };
    const data = kind === "folder" ? {} : { kind };
    for (const [name, , , , type] of STORE_FIELDS[kind]) {
      const value = type === "password" ? $(`store-${name}`).value : $(`store-${name}`).value.trim();
      if (value || type !== "password") data[name] = value;
    }
    await api(storeAt(one), "PUT", data);
    $("store-form").reset();
    $("store-kind").value = kind;
    drawStoreFields();
    await listStores();
    if (kind === "folder") say($("store-done"), `${one.name} is saved.`);
    else await testStore(one);
  });
};

// --- tokens and the audit log

async function openTokens(now, arrived) {
  if (arrived) {
    $("token-role").replaceChildren(...ROLES.slice(0, ROLES.indexOf(me.role) + 1).map((role) => new Option(role)));
    $("token-agents").replaceChildren(...agents.map((agent) => {
      const box = element("input");
      box.type = "checkbox";
      box.value = agent.id;
      return element("label", "tick", box, ` ${agent.name} (${agent.id})`);
    }));
  }
  const { tokens } = await api("/api/tokens");
  table($("token-list"), ["Name", "Role", "Monkeys", "Owner", "Last used", "Expires", ""], tokens.map((one) => [
    one.name, one.role, one.agents ? one.agents.join(", ") : "All", one.owner, one.used_at ? date(one.used_at) : "Never", date(one.expires_at),
    actions(button("Revoke", "", async () => {
      if (!await confirmed(`Revoke ${one.name}?`, "Programs that use it stop working at once.", "Revoke the token")) return;
      await attempt($("token-problem"), async () => { await api(`/api/tokens/${one.id}`, "DELETE"); await openTokens(now); });
    }))]));
  $("no-tokens").hidden = tokens.length > 0;
}
$("token-all").onchange = () => { $("token-agents").hidden = $("token-all").checked; };
$("token-form").onsubmit = (event) => {
  event.preventDefault();
  attempt($("token-problem"), async () => {
    const data = { name: $("token-name").value.trim(), role: $("token-role").value, days: Number($("token-days").value) };
    if (!$("token-all").checked) {
      data.agents = [...$("token-agents").querySelectorAll("input:checked")].map((box) => box.value);
      if (!data.agents.length) throw new Error("Tick at least one monkey.");
    }
    const made = await api("/api/tokens", "POST", data);
    $("token").textContent = made.token;
    $("token-made").hidden = false;
    $("copy-token").hidden = !navigator.clipboard;
    $("token-form").reset();
    $("token-agents").hidden = true;
    scrollTo(0, 0);
    await openTokens();
  });
};
$("copy-token").onclick = () => copy($("copy-token"), $("token").textContent);
$("hide-token").onclick = forgetToken;
function forgetToken() {
  $("token").textContent = "";
  $("token-made").hidden = true;
}

async function openAlerts() {
  const { webhooks } = await api("/api/webhooks");
  table($("webhooks"), ["Name", "Sent to", "Last sent", "Problem", ""], webhooks.map((one) => [
    one.name, one.host, one.sent_at ? date(one.sent_at) : "Never", one.problem || "None",
    actions(button("Send a test", "", async () => {
      say($("webhook-done"), "");
      if (await attempt($("webhook-problem"), () => api(`/api/webhooks/${one.name}/test`, "POST"))) say($("webhook-done"), `${one.name} took the test.`);
      await openAlerts();
    }), button("Delete", "", async () => {
      if (!await confirmed(`Delete the webhook ${one.name}?`, "Nothing more is sent there.", "Delete the webhook")) return;
      await attempt($("webhook-problem"), async () => { await api(`/api/webhooks/${one.name}`, "DELETE"); await openAlerts(); });
    }))]));
  $("no-webhooks").hidden = webhooks.length > 0;
}
$("webhook-form").onsubmit = (event) => {
  event.preventDefault();
  say($("webhook-done"), "");
  attempt($("webhook-problem"), async () => {
    await api(`/api/webhooks/${encodeURIComponent($("webhook-name").value.trim())}`, "PUT", { url: $("webhook-url").value.trim() });
    $("webhook-form").reset();
    await openAlerts();
    say($("webhook-done"), "Saved. Send a test to see that it arrives.");
  });
};

let oldest = 0;
async function openAudit(now, arrived, before = "") {
  const { entries } = await api(`/api/audit?before=${before}`);
  oldest = entries.at(-1)?.id;
  $("older").disabled = entries.length < 200;
  table($("entries"), ["When", "Who", "What", "Monkey", "Details"], entries.map((one) => [
    date(one.time), one.actor, one.action.replace(/\ban agent\b/, "a monkey").replace(/\bagent(s?)\b/, "monkey$1"), one.agent || "", one.detail]));
}
$("older").onclick = () => attempt($("problem"), async () => { await openAudit(null, false, oldest); scrollTo(0, 0); });

// --- views, by the address after the #

function view() {
  const [name, id, tab] = location.hash.slice(1).split("/");
  if (name === "agent" && id) return { name: "agent-view", id, tab: atLeast("operator") && tab in TABS ? tab : "overview" };
  if (name === "new") return { name: "form-view" };
  if (name === "edit" && id) return { name: "form-view", id };
  if (name === "models" && id) return { name: "provider-view", id };
  const found = VIEWS.includes(name) && !name.includes("-") ? name : "agents";
  return { name: found };
}

function showView() {
  const now = view();
  const allowed = !NEEDS[now.name] || atLeast(NEEDS[now.name]);
  if (!allowed) now.name = "agents";
  const arrived = shownAs !== location.hash;
  const first = shownAs === null;
  shownAs = location.hash;
  for (const name of VIEWS) $(name).hidden = name !== now.name || (arrived && ["form-view", "agent-view", "provider-view"].includes(name));
  for (const name of Object.keys(TABS)) $(`tab-${name}`).hidden = name !== now.tab;
  const tab = { "agent-view": "agents", "form-view": "", "provider-view": "models" }[now.name] ?? now.name;
  for (const node of document.querySelectorAll("[data-view]")) {
    if (node.dataset.view === tab) node.setAttribute("aria-current", "page");
    else node.removeAttribute("aria-current");
  }
  if (!arrived) return [now, false];
  say($("problem"), "");
  say($("access-saved"), "");
  forgetToken();
  scrollTo(0, 0);
  const title = $(now.name).querySelector("h1");
  if (!["agent-view", "form-view", "provider-view"].includes(now.name)) document.title = `${title.textContent}, Search Monkey`;
  return [now, true, first ? null : title];
}

const DRAW = { agents: refreshAgents, access: refreshAccess, "agent-view": refreshAgent, "provider-view": refreshProvider };
const OPEN = { "form-view": openForm, models: openModels, folders: openFolders, tokens: openTokens, alerts: openAlerts, audit: openAudit };

function signedOut() {
  $("signed-out").hidden = false;
  $("plane").hidden = true;
  clearTimeout(timer);
  me = null;
}

/** Fetches and draws what is shown. The views in OPEN are read once, on arrival. */
async function refresh() {
  me = await api("/api/me");
  const found = await api("/api/agents");
  agents = found.agents;
  $("user").textContent = me.user;
  $("role").textContent = `Role: ${me.role}`;
  for (const node of document.querySelectorAll("[data-role]")) node.hidden = !atLeast(node.dataset.role);
  $("signed-out").hidden = true;
  $("plane").hidden = false;
  const [now, arrived, title] = showView();
  if (found.problem) say($("problem"), `Monkeys cannot be started or stopped at the moment. ${found.problem}`);
  else if (halted) say($("problem"), "");
  halted = Boolean(found.problem);
  if (DRAW[now.name]) await DRAW[now.name](now, arrived);
  else if (arrived) {
    await OPEN[now.name](now, true).catch((error) => {
      shownAs = null; // so that it is opened at the next try
      throw error;
    });
  }
  if (title && !$(now.name).contains(document.activeElement)) title.focus({ preventScroll: true });
}

let timer;
let lost = false;
async function poll() {
  clearTimeout(timer);
  try {
    if (!document.hidden) {
      await refresh();
      if (lost) say($("problem"), "");
      lost = false;
    }
  } catch (error) {
    if (error.status === 401) return signedOut();
    lost = true;
    say($("problem"), error.status ? error.message : "The control plane does not answer. This page tries again by itself.");
  }
  timer = setTimeout(poll, POLL_MS);
}

$("sign-out").onclick = () => attempt($("problem"), async () => { location.assign((await api("/auth/sign-out", "POST")).go); });
addEventListener("hashchange", () => { if (me) poll(); });
document.addEventListener("visibilitychange", () => { if (!document.hidden && me) poll(); });
poll();
