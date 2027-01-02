"use strict";
// Everything from the server, from agents and from people is set as text, never as markup.

const POLL_MS = 3000;
const ROLES = ["viewer", "operator", "admin"];
const VIEWS = ["welcome", "agents", "guide", "agent-view", "form-view", "people", "person-view", "group-view", "company", "service-view", "access", "access-view", "models", "provider-view",
  "connectors", "connector-view", "folders", "store-view", "tokens", "token-view", "addons", "addon-view", "alerts", "webhook-view", "audit"];
const LATER = VIEWS.filter((name) => name.includes("-")); // shown once what they show is there
// The view of one thing: the list it is in, which is marked in the menu.
const WITHIN = { welcome: "", "agent-view": "agents", "form-view": "", "person-view": "people", "group-view": "people", "service-view": "company", "access-view": "access",
  "provider-view": "models", "store-view": "folders", "connector-view": "connectors", "token-view": "tokens", "webhook-view": "alerts", "addon-view": "addons" };
const NEEDS = { welcome: "operator", people: "admin", "person-view": "admin", "group-view": "admin", company: "admin", "service-view": "admin", "form-view": "operator", access: "operator", "access-view": "operator", models: "admin", "provider-view": "admin",
  connectors: "operator", "connector-view": "operator", folders: "operator", "store-view": "operator", alerts: "admin", "webhook-view": "admin", addons: "admin", "addon-view": "admin", audit: "admin" };
// Addresses: #people/ana is one of a list, #add-person a new one. The tabs of a list have addresses of their own.
const ONE_OF = { people: "person-view", groups: "group-view", "company-sign-in": "service-view", models: "provider-view", connectors: "connector-view", folders: "store-view", alerts: "webhook-view", addons: "addon-view" };
const ADDING = { "add-person": "person-view", "add-service": "service-view", "add-access": "access-view", "add-provider": "provider-view",
  "add-connector": "connector-view", "add-store": "store-view", "add-webhook": "webhook-view", "add-token": "token-view" };
const LISTS_OF = {
  people: { everyone: "#people", groups: "#groups", missing: "#without-account" },
  company: { services: "#company-sign-in" },
  access: { access: "#access", people: "#access-people" },
};
// The tabs of one thing, such as #people/ana/access.
const PARTS = {
  "person-view": { about: "Role and groups", access: "May ask", account: "Account" },
  "group-view": { people: "People", access: "May ask", manage: "Rename or delete" },
  "provider-view": { settings: "Settings", monkeys: "Monkeys" },
  "store-view": { settings: "Settings", monkeys: "Monkeys" },
};
let partCounts = {}; // how many there are behind a tab
// The parts of the page of one monkey. documents, access, addons and connect are panels at the side of its home.
const TABS = { home: "Home", documents: "Documents", access: "Who can ask", addons: "Add-ons", connect: "Connect AI tools", history: "History and logs" };
const EARLIER_TABS = { overview: "home", settings: "history", logs: "history" };
const $ = (id) => document.getElementById(id);

let me = null;
let agents = [];
let shownAs = null; // the address last shown, to notice arriving at another one
let started = false;
let halted = false; // whether the launcher was last said to be out of reach

// --- small tools

async function api(path, method = "GET", data) {
  const body = data instanceof Blob ? data : data && JSON.stringify(data);
  const response = await fetch(path, { method, body })
    .catch(() => { throw Object.assign(new Error("The control plane does not answer."), { away: true }); });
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

// --- while people wait: docs/contributing/design.md says when to use which

const DOING = { // what a button says while its work goes on; the others keep their words
  Start: "Starting…", "Start again": "Starting…", "Collect now": "Starting…", Stop: "Stopping…", "Force stop": "Stopping…", Restart: "Restarting…", "Restart now": "Restarting…",
  Upgrade: "Upgrading…", "Upgrade all": "Upgrading…", Delete: "Deleting…", Remove: "Removing…", Revoke: "Revoking…", Block: "Blocking…", Unblock: "Unblocking…",
  Save: "Saving…", "Save and restart": "Saving…", "Save and test": "Saving…", "Create token": "Creating…", Test: "Testing…", "Send a test": "Sending…", "Check now": "Checking…", "Check for updates": "Checking…", Undo: "Undoing…",
};
let pressed = null; // the button that was pressed last, until its work begins
document.addEventListener("click", ({ target }) => {
  const node = target.closest?.("button");
  if (!node?.closest("#confirm, #busy")) pressed = node ?? null;
}, true);

/** Locks the form of the button that was pressed, or the buttons beside it, and lets the button say what it does. Gives what ends that. */
function hold() {
  const node = pressed;
  pressed = null;
  if (!node?.isConnected) return null;
  const around = node.closest("form, dialog") ?? node.closest(".actions, .file, .line, tr") ?? node;
  const words = node.querySelector("span") ?? node;
  const before = words.textContent;
  const doing = DOING[before] ?? before;
  around.inert = true;
  const soon = setTimeout(() => { // what is done at once does not flicker
    if (words.textContent === before) words.textContent = doing;
    node.setAttribute("aria-busy", "true");
    around.classList.add("held");
  }, 200);
  return () => {
    clearTimeout(soon);
    if (words.textContent === doing) words.textContent = before;
    node.removeAttribute("aria-busy");
    around.classList.remove("held");
    around.inert = false;
    if (document.activeElement === document.body && node.offsetParent) node.focus({ preventScroll: true });
  };
}

const SLOW = { title: "Still working on it", text: "This takes longer than usual. Please keep this page open." };
let waited = null; // what the small window tells about, while it is open
const arriving = []; // work that is done and leads to another page, which is not shown yet
const letGo = () => { for (const one of arriving.splice(0)) uncover(one); };

/** Runs work that people wait for. The button that was pressed is held. With about, a small window over the page says what goes on, and nothing else can
    be pressed. Without it, the window comes only if the work turns out to be slow.
    about: its title, and a text on what happens and how long that can take. What work is given, tell(), changes any of it, and also has:
    steps, with at for the one that is going on, and far: [how many are done, of how many].
    stop: what to do when Stop is pressed, where nothing is saved yet. It must see to it that the result is dropped. The window goes, unless it answers "wait".
    leave: the same for Go on without waiting, where all is saved, and the page says itself how the rest went. */
async function waitFor(about, work) {
  const free = hold();
  const mine = { place: shownPlace, since: Date.now(), about: about ?? SLOW, free };
  const open = () => {
    if (waited || mine.over || mine.place !== shownPlace) return; // one at a time: work inside other work is part of it
    waited = mine;
    drawWaited();
    $("busy").showModal(); // locks the page at once, and is seen a moment later
    mine.clock = setInterval(drawSeconds, 1000);
  };
  const slow = about ? open() : free && setTimeout(open, 2000);
  const tell = (more) => {
    if (mine.over) return;
    mine.about = mine.about === SLOW ? more : { ...mine.about, ...more };
    if (waited === mine) drawWaited();
    else open();
  };
  try {
    return await work(tell);
  } finally {
    clearTimeout(slow);
    if (!me || mine.place === placeOf(view())) uncover(mine);
    else arriving.push(mine); // until the next page is there, the same button could be pressed again
  }
}

/** Closes the window and lets the page go, also if the work itself goes on. */
function uncover(one) {
  if (one.over) return;
  one.over = true;
  clearInterval(one.clock);
  if (waited === one) {
    waited = null;
    $("busy").close();
  }
  one.free?.();
}

function drawWaited() {
  const { title, text = "", steps = [], at = 0, far, stop, leave } = waited.about;
  $("busy-title").textContent = title;
  $("busy").classList.toggle("in-steps", steps.length > 0);
  $("busy-text").textContent = text;
  $("busy-steps").replaceChildren(...steps.map((step, i) => {
    const node = element("li", i < at ? "done" : "", ...(i < at ? [icon("tick")] : []), step);
    if (i === at) node.setAttribute("aria-current", "step");
    return node;
  }));
  $("busy-far").hidden = !far;
  if (far) Object.assign($("busy-far"), { max: far[1], value: far[0] });
  $("busy-end").hidden = !stop && !leave;
  $("busy-end").textContent = leave ? "Go on without waiting" : "Stop";
  drawSeconds();
}

function drawSeconds() {
  const seconds = Math.floor((Date.now() - waited.since) / 1000);
  $("busy-seconds").textContent = seconds < 1 ? "" : `${seconds < 120 ? plural(seconds, "second") : `${Math.floor(seconds / 60)} minutes`} so far`;
}
$("busy-end").onclick = () => {
  const one = waited;
  if (one && (one.about.leave ?? one.about.stop)() !== "wait") uncover(one);
};
$("busy").oncancel = (event) => {
  event.preventDefault();
  if (!$("busy-end").hidden) $("busy-end").click();
};
$("busy").onclose = () => { if (waited && !$("busy").open) $("busy").showModal(); }; // browsers let a second Escape through

/** Runs what someone asked for, as waitFor() does, and says in node why it did not work. */
async function attempt(node, work, about) {
  say(node, "");
  try {
    await waitFor(about, work);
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

/** Tabs keep their nodes, so that the focus stays on them. tabs: [address, text]. */
function drawTabs(node, current, tabs) {
  while (node.children.length > tabs.length) node.lastElementChild.remove();
  while (node.children.length < tabs.length) node.append(element("a"));
  tabs.forEach(([href, text], i) => {
    const tab = node.children[i];
    if (tab.textContent !== text) tab.textContent = text;
    tab.href = href;
    if (href === current) tab.setAttribute("aria-current", "page");
    else tab.removeAttribute("aria-current");
  });
}

/** A list of things. With an href, a row opens that thing's page. key says which one was just changed. */
function drawRows(node, heads, rows) {
  const opens = rows.some((row) => row.href);
  node.replaceChildren(
    element("thead", "", element("tr", "", ...heads.map((head) => element("th", "", head)), ...(opens ? [element("th")] : []))),
    element("tbody", "", ...rows.map(({ key, href, cells }) => {
      const row = element("tr", [href && "opens", key !== undefined && key === just && "just"].filter(Boolean).join(" "));
      row.append(...cells.map((cell, i) => {
        const content = i === 0 && href ? link(cell, href, "", "name") : cell;
        const place = content === "" ? element("td") : element("td", "", content);
        if (heads[i]) place.dataset.head = heads[i];
        return place;
      }));
      if (!href) return row;
      const more = element("td", "more", "›");
      more.setAttribute("aria-hidden", "true");
      row.append(more);
      row.onclick = (event) => { if (!event.target.closest("a, button") && !String(getSelection())) location.hash = href; };
      return row;
    })));
  node.hidden = !rows.length;
}

/** The kinds of a thing to choose from, as boxes. kinds: name to [title, note, ...]. */
const drawKinds = (id, kinds, chosen, changed) => $(id).replaceChildren(...kindTiles(id, kinds, chosen, changed));
function kindTiles(id, kinds, chosen, changed) {
  return Object.entries(kinds).map(([name, [title, note]]) => {
    const box = element("input");
    box.type = "radio";
    box.name = id;
    box.value = name;
    box.checked = name === chosen;
    box.onchange = changed;
    return element("label", "kind", box, element("strong", "", title), element("span", "note", note));
  });
}
const chosenKind = (id) => $(id).querySelector("input:checked").value;

const inARow = (names) => (names.length > 1 ? `${names.slice(0, -1).join(", ")} and ${names.at(-1)}` : names.join(""));

// --- guided flows: setting up something new, one question at a time

/** Leads through a form step by step, and sums up in the last one. docs/contributing/design.md says when to use it, and how it behaves.
    name: what the ids of its parts in the page begin with: -steps, -chosen, -more, -moves, -back, -next and -problem.
    steps: for each, its short name and the panels with its question.
    tabs: the same for changing the thing later. Without them, a change shows the panels in change, all at once.
    finer: panels with usual values, in the last step once someone asks for them. opens: whether to show them unasked.
    hides: the panels that make no sense with what was chosen. skips: the steps and tabs of which that is true.
    checks: for a step, what the browser cannot tell: [the field, what is wrong with it, or ""].
    tries: for a step, what has to work before it goes on, such as a connection: given a function that says whether people still wait for it,
    it answers true, or says itself what is wrong. tells: for the same step, what the small window says meanwhile. says: what Next says on a step, or "" where the choice itself leads on.
    lines: the summary: [what, its value, the step that asks for it, or what to do to change it].
    yes: what the last button says, or "" where there is nothing to press yet. then: the name of what comes after it, if the page shows that as a last step. */
function guided(form, name, { steps, tabs, change = [], finer = [], opens = () => false, hides = () => [], skips = () => [], checks = {}, tries = {}, tells = {}, says = {}, then, lines, yes }) {
  const at = (part) => $(`${name}-${part}`);
  const panels = new Set([...Object.values({ ...steps }), ...Object.values({ ...tabs })].flatMap((one) => one.slice(1)).concat(change, finer));
  const moving = form.querySelectorAll(".head button, .moves button");
  let adding = true;
  let shown = Object.keys(steps)[0];
  let more = false;
  let busy = false;
  let trying = ""; // the step that is being tried
  let turn = 0; // of saving, and of opening the form: what an earlier one still waits for is no longer about what is shown
  let faulted = null; // the field that a check found wrong
  const parts = () => Object.fromEntries(Object.entries((adding ? steps : tabs) ?? {}).filter(([one]) => !skips().includes(one)));
  const beside = (way) => Object.keys(parts())[Object.keys(parts()).indexOf(shown) + way];
  const isLast = (step) => adding && step === Object.keys(steps).at(-1);
  const inStep = (step) => [...parts()[step].slice(1), ...(isLast(step) ? finer : [])];

  function show(step) {
    if (trying) stopTrying(); // nobody waits for it any more
    shown = step;
    const names = Object.keys(parts());
    const place = names.indexOf(step);
    const here = parts()[step].slice(1).concat(isLast(step) && more ? finer : []);
    const without = hides();
    for (const id of panels) $(id).hidden = !here.includes(id) || without.includes(id);
    at("steps").replaceChildren(...names.map((one, i) => {
      const mark = button(adding ? `${i + 1}. ${parts()[one][0]}` : parts()[one][0], "", () => { show(one); at("steps").querySelector("[aria-current]").focus(); });
      mark.disabled = adding && i > place; // the steps before can be gone back to
      if (i === place) mark.setAttribute("aria-current", "step");
      return element("li", adding && i <= place ? "done" : "", mark);
    }), ...(adding && then ? [element("li", "", Object.assign(button(`${names.length + 1}. ${then}`, "", () => {}), { disabled: true }))] : []));
    at("back").hidden = place === 0;
    at("next").textContent = isLast(step) ? yes() : says[step] ?? "Next";
    at("next").hidden = !at("next").textContent;
    if (finer.length) {
      at("more").textContent = more ? "Hide the other settings" : "Show the other settings";
      at("more").setAttribute("aria-expanded", String(more));
    }
    if (isLast(step) && lines) drawChosen();
  }

  function drawChosen() {
    at("chosen").replaceChildren(...lines().map(([what, value, how]) => {
      if (!how) return element("div", "line", element("span", "", element("span", "note", what), element("br"), value));
      const node = button("Change", "", typeof how === "string" ? () => goTo(how) : how);
      node.setAttribute("aria-label", `Change: ${what}`);
      return element("div", "line", element("span", "", element("span", "note", what), element("br"), value), node);
    }));
  }

  /** Another step, with the focus on what it asks. */
  function goTo(step) {
    say(at("problem"), "");
    if (isLast(step)) more ||= opens();
    show(step);
    scrollTo(0, 0);
    const first = inStep(step).flatMap((id) => [...$(id).querySelectorAll("input:checked, input:not([type=radio]), select, textarea, button")])
      .find((node) => node.offsetParent && !node.disabled);
    (first ?? at("next")).focus();
  }

  /** Goes to the first thing that is not right in these steps, or in all, and says what is wrong. */
  function right(names = Object.keys(parts())) {
    faulted?.setCustomValidity("");
    faulted = null;
    say(at("problem"), "");
    const wrongIn = (fields) => fields.find((field) => field.willValidate && !field.checkValidity());
    if (!names.length) { // a change with everything in sight
      const wrong = wrongIn([...form.elements]);
      wrong?.reportValidity();
      return !wrong;
    }
    for (const step of names) {
      let wrong = wrongIn([...form.elements].filter((field) => inStep(step).some((id) => $(id).contains(field))));
      const [field, why] = (!wrong && checks[step]?.()) || [];
      if (!wrong && !why) continue;
      if (wrong && finer.some((id) => $(id).contains(wrong))) more = true;
      if (step !== shown || wrong?.offsetParent === null) show(step);
      if (field?.offsetParent) {
        field.setCustomValidity(why);
        faulted = wrong = field;
      }
      if (wrong) wrong.reportValidity();
      else {
        say(at("problem"), why);
        scrollTo(0, 0);
      }
      return false;
    }
    return true;
  }

  function lock(shut) {
    busy = shut;
    for (const node of moving) node.disabled = shut;
  }

  function stopTrying() {
    for (const id of parts()[trying]?.slice(1) ?? []) $(id).inert = false;
    trying = "";
    turn += 1;
    say(at("doing"), "");
    lock(false);
  }

  async function tryOut() {
    if (busy) return;
    const mine = turn += 1;
    trying = shown;
    say(at("doing"), "");
    lock(true);
    for (const id of parts()[shown].slice(1)) $(id).inert = true; // what is tried is what is saved later
    const stop = () => {
      stopTrying();
      say(at("doing"), "Stopped. Nothing was saved, and what you filled in is still there.");
    };
    const good = await waitFor({ ...tells[shown](), stop }, () => tries[shown](() => mine === turn));
    if (mine !== turn) return;
    stopTrying();
    if (good) goTo(beside(1));
  }

  at("back").onclick = () => goTo(beside(-1));
  if (finer.length) at("more").onclick = () => { more = !more; show(shown); };

  return {
    right,
    /** When the form is opened. For a change there are tabs, or no steps at all. */
    start(isNew) {
      if (trying) stopTrying();
      turn += 1;
      lock(false); // it may still be waiting for the thing that was open before
      adding = isNew;
      more = false;
      form.classList.toggle("guided", adding);
      for (const node of form.querySelectorAll(".save button")) node.hidden = adding;
      at("moves").hidden = !adding;
      at("steps").hidden = !adding && !tabs;
      if (adding || tabs) show(Object.keys(parts())[0]);
      else for (const id of panels) $(id).hidden = !change.includes(id);
    },
    /** After a choice that changes what is shown, or what the summary says. While the form is being filled in, that can wait. */
    redraw() {
      if (form.offsetParent && (adding || tabs)) show(shown);
    },
    /** Shows the finer settings, with the focus on one of them. */
    openMore(id) {
      more = true;
      show(shown);
      $(id).scrollIntoView({ block: "center" });
      $(id).focus({ preventScroll: true });
    },
    /** When the form is sent: goes on to the next step, or says that there is none left and all is right. */
    done() {
      if (!adding || isLast(shown)) return right();
      if (!right([shown])) return false;
      if (tries[shown]) tryOut();
      else goTo(beside(1));
      return false;
    },
    next: () => goTo(beside(1)),
    to: goTo,
    /** Saves, once at a time. If work goes on after that, such as with a test, it calls saved() in between: from then on people can leave
        without being asked, and change and save more. about is what the small window says, and tell() changes it: see waitFor(). saved(true) is for a form that was just filled in with what was saved. here() says whether what was saved is still what is shown. */
    async run(work, about) {
      if (busy) return;
      const mine = turn += 1;
      const place = shownPlace;
      const sent = held(form);
      const here = () => mine === turn && place === shownPlace;
      const saved = (asItIs = false) => {
        if (!here()) return;
        watched = { form, was: asItIs ? held(form) : sent, said: "Saved. Testing…" };
        if (!adding) lock(false); // something new is not there twice
        tellUnsaved();
      };
      lock(true);
      if (watched) watched.said = "Saving…";
      tellUnsaved();
      const good = await attempt(at("problem"), async (tell) => {
        try {
          await work({ here, saved, tell });
        } catch (error) {
          if (here() || error.status === 401) throw error;
        }
      }, about);
      if (!here()) return;
      lock(false);
      if (watched) watched.said = "";
      tellUnsaved();
      if (!good) scrollTo(0, 0);
    },
  };
}

// --- what is not saved yet

let watched = null; // the form that is open, what it held when it was last saved, and what is said beside Save while it is being saved or tested
let asking = false; // whether someone is being asked if they want to leave it
let historyAt = history.state?.at ?? 0; // where in the browser's history this page is
if (history.state?.at === undefined) history.replaceState({ at: historyAt }, "");

/** Numbers the places in the browser's history, to know which way leads back. */
function numberPlace() {
  if (history.state?.at === undefined) history.replaceState({ at: historyAt + 1 }, "");
}

const held = (form) => JSON.stringify([...form.querySelectorAll("input:not([type=search], [data-found]), select, textarea")]
  .map((field) => (["checkbox", "radio"].includes(field.type) ? field.checked : field.value)));
const unsaved = () => Boolean(watched) && held(watched.form) !== watched.was;
const leaving = () => unsaved() && placeOf(view()) !== shownPlace;

function watch(form) {
  watched = { form, was: held(form) };
  tellUnsaved();
}
/** Says beside the Save button how things are: not saved yet, being saved, or saved and being tested. */
function tellUnsaved() {
  const saving = watched?.said === "Saving…";
  const text = unsaved() && !saving ? "Not saved yet" : watched?.said ?? "";
  for (const node of document.querySelectorAll(".unsaved")) {
    const says = watched?.form.contains(node) ? text : "";
    node.hidden = !says;
    node.classList.toggle("good", Boolean(says) && !saving && !unsaved());
    if (node.textContent !== says) node.textContent = says;
  }
}
/** Says what a test after saving found: in the view that comes next, or in node if something was changed meanwhile, which would be lost. */
function tested(node, address, said, replace = false) {
  if (!unsaved()) return go(address, said, replace);
  node.className = said.bad ? "bad" : "good";
  say(node, `${said.text} What you changed since then is not saved yet.`);
}
for (const kind of ["input", "change", "click"]) document.addEventListener(kind, () => setTimeout(tellUnsaved));
document.addEventListener("click", (event) => {
  const plain = !event.button && !event.ctrlKey && !event.metaKey && !event.shiftKey;
  if (plain && event.target.closest("a.cancel")) watched = null; // Cancel is a clear enough answer
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && event.target.type === "search") event.preventDefault(); // it finds, and does not save
});

// --- what was just done, said in the view that comes next

let news = null; // { text, bad, key, act: [label, work], password, token }
let just = null; // the key of the row that was changed

/** Leaves for another address, or opens this one again, and says there what was done. */
function go(address, said = null, replace = false) {
  watched = null;
  news = said;
  if (location.hash === address) {
    shownAs = null;
    poll();
  } else if (replace) {
    history.replaceState(history.state, "", address); // so that Back does not lead to a form that is done with
    poll();
  } else location.hash = address;
}

function showNews({ name }) {
  const said = news;
  news = null;
  just = said?.key ?? null;
  forgetToken();
  forgetPassword();
  const { text, bad, act } = said ?? {};
  const after = $(name).querySelector(".tabs:not([hidden])") ?? $(name).querySelector(".head");
  if (said) after.after($("password-made"), $("token-made"));
  $("saved").hidden = !text;
  $("saved").className = bad ? "bad" : "";
  $("saved-text").textContent = text ?? "";
  $("saved-act").replaceChildren(...(act ? [button(act[0], "", async () => {
    const here = shownPlace;
    await attempt($("problem"), async () => {
      const next = await act[1]();
      if (here === shownPlace) go(location.hash, next);
    });
  })] : []));
  if (said?.password) showPassword(said.password);
  if (said?.token) showToken(said.token);
}

/** Asks for one word or two in a small window, which stays open until work has done it. */
function small({ title, label, value = "", note, yes, work }) {
  $("small-title").textContent = title;
  $("small-label").textContent = label;
  $("small-field").value = value;
  $("small-note").textContent = note;
  $("small-yes").textContent = yes;
  say($("small-problem"), "");
  $("small-form").onsubmit = async (event) => {
    event.preventDefault();
    if ($("small-yes").disabled) return;
    $("small-yes").disabled = true;
    if (await work($("small-field").value.trim())) $("small").close();
    $("small-yes").disabled = false;
  };
  $("small").showModal();
  $("small-field").select();
}
$("small-no").onclick = () => $("small").close();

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
const stateName = (agent) => (agent.state === "running" ? "Ready to ask" : agent.state[0].toUpperCase() + agent.state.slice(1));
const WORK = { checking: "Looking for changes", converting: "Reading", embedding: "Learning the meaning of", summarising: "Describing", picturing: "Reading pictures in", designing: "Working out how to cut up the pages:" };

/** Tells people when this monkey has learned its documents, if they are elsewhere by then. more: what notify.expect() takes besides. */
const expectLearning = ({ id, name }, more = {}) => notify.expect("learning", { name, base: `/agents/${id}`, link: `/#agent/${id}/documents`, ...more });

async function order(agent, action) {
  await attempt($("problem"), async () => {
    await api(`/api/agents/${agent.id}/${action}`, "POST");
    if (["start", "restart", "upgrade"].includes(action)) expectLearning(agent, { start: true });
    await refresh();
  });
}

const mayAskIt = (agent) => !agent.may_ask || agent.may_ask.length > 0;
const runs = (agent) => ["running", "not responding"].includes(agent.state);

/** What runs it, on its own page. */
function orders(agent) {
  const shown = [];
  if (!atLeast("operator")) return shown;
  if (["stopped", "crashed"].includes(agent.state)) shown.push(button("Start", "play", () => order(agent, "start"), "primary"));
  if (agent.newer && !agent.upgrading) shown.push(button("Upgrade", "newer", () => order(agent, "upgrade")));
  if (runs(agent)) shown.push(button("Restart", "refresh", () => order(agent, "restart")));
  if (runs(agent) || agent.state === "starting") shown.push(button("Stop", "stop", () => order(agent, "stop")));
  if (runs(agent) || ["starting", "stopping"].includes(agent.state)) shown.push(button("Force stop", "kill", () => order(agent, "kill")));
  return shown;
}

/** For those who run monkeys. Their role alone does not let them ask. */
async function giveMyself(agent) {
  const text = "You can then ask it about all its documents, and read what others asked. This is logged, and the administrators are told.";
  if (!await confirmed(`Give yourself access to ${agent.name}?`, text, "Give me access")) return;
  await attempt($("problem"), async () => {
    const people = { ...agent.definition.people, [me.user]: agent.definition.datasources };
    await api(`/api/agents/${agent.id}/access`, "PUT", { version: agent.version, people });
    await refresh();
  });
}

const DID = {
  "give themselves access": (one) => [" gave themselves access to ", one.name ? link(one.name, `#agent/${one.agent}/access`, "", "") : one.agent, `: ${one.detail}`],
  "give themselves a connector": (one) => [" gave themselves access to the connector ", one.detail],
  "reset password": (one) => [` reset the password of ${one.detail}`],
  "reset two-step verification": (one) => [` reset the two-step verification of ${one.detail}`],
};
/** What others did to get at documents. Each administrator sees it until they say so. */
function drawNotices(notices = []) {
  $("notices").hidden = !notices.length;
  paint($("notices"), notices, () => [
    ...notices.map((one) => element("p", "", element("strong", "", one.actor), ...DID[one.action](one), ` on ${date(one.time)}.`)),
    element("div", "actions", button("Seen", "", () => attempt($("problem"), async () => {
      drawNotices((await api("/api/notices", "PUT", { upto: notices[0].id })).notices);
    })), link("Audit log", "#audit", "", "button"))]);
}

/** Everything that goes with a monkey, and what does not. */
function whatGoes({ datasources, folders: from, search }) {
  const stores = [...new Set(Object.values(from))];
  return [
    "You are about to delete everything this monkey has:",
    ...(datasources.some((name) => !from[name]) ? ["• The documents that were uploaded to it"] : []),
    `• What it made from its documents to search them: ${search !== "words" ? "the text of the pages and all embeddings" : "the text of the pages and the index"}`,
    "• All questions people asked it, with the answers",
    "• Its test questions and their results",
    "• Its settings, the earlier versions of them, and who may ask it",
    "",
    `This cannot be undone.${stores.length ? ` The files in ${stores.join(", ")} are not deleted.` : ""}`,
  ].join("\n");
}

/** Asks for the monkey's name to be typed, since nothing brings a deleted one back. */
function doomed(agent) {
  const dialog = $("doom");
  $("doom-title").textContent = `Delete ${agent.name} for good?`;
  $("doom-text").textContent = `${whatGoes(agent.definition)}${agent.state === "stopped" ? "" : "\n\nThe monkey is stopped first."}`;
  $("doom-ask").replaceChildren("Type ", element("strong", "", agent.name), " to confirm");
  const typed = () => $("doom-name").value.trim().toLowerCase() === agent.name.trim().toLowerCase();
  $("doom-name").value = "";
  $("doom-yes").disabled = true;
  $("doom-name").oninput = () => { $("doom-yes").disabled = !typed(); };
  dialog.returnValue = "";
  $("doom-form").onsubmit = (event) => {
    event.preventDefault();
    if (typed()) dialog.close("yes");
  };
  dialog.showModal();
  $("doom-name").focus();
  return new Promise((done) => { dialog.onclose = () => done(dialog.returnValue === "yes"); });
}
$("doom-no").onclick = () => $("doom").close("");

async function remove(agent) {
  if (!await doomed(agent)) return;
  const path = `/api/agents/${agent.id}`;
  await attempt($("problem"), async () => {
    if (agent.state !== "stopped") {
      await api(`${path}/stop`, "POST");
      // It stops on its own time, and can only be deleted when it has.
      for (let i = 0; (await api(path)).state !== "stopped"; i += 1) {
        if (i === 90) throw new Error(`${agent.name} did not stop, so it was not deleted. Try again in a moment.`);
        await new Promise((done) => { setTimeout(done, 1000); });
      }
    }
    await api(path, "DELETE");
    location.hash = "";
  }, { title: `Deleting ${agent.name}`, text: "It is stopped first, if it runs. This can take a minute." });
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
    ["Documents", files ? `${known(files.ingested)}${files.unlearned ? `, ${files.unlearned} not learned yet` : ""}${files.failed ? `, ${files.failed} failed` : ""}${status in WORK && status !== "checking" ? ", learning" : ""}` : "–"],
    ["Questions", asked ? `${known(asked.running)} running, ${known(asked.waiting)} waiting` : "–"],
    ["Tokens today", agent.definition.daily_tokens ? `${number(agent.tokens_today)} of ${number(agent.definition.daily_tokens)}` : number(agent.tokens_today)],
    ["Last contact", agent.heard_at ? ago(agent.heard_at) : "–"],
  ];
  return found.map(([name, value]) => element("div", "", element("dt", "", name), element("dd", "", value)));
}

function troubles(agent) {
  const { ingest = {} } = agent.report;
  const again = agent.error && agent.state === "running" && !agent.error.startsWith("The new version") ? "It is running again. What went wrong before: " : "";
  // Of the model that search by meaning needs, its own page says more, with what can be done.
  const found = [again + agent.error, ingest.meaning_error ? "" : ingest.error, ingest.unsupported];
  if (ingest.missing?.length) found.push(`Cannot be reached at the moment: ${ingest.missing.join(", ")}. What was read before stays.`);
  const { tokens_today: used, definition: { daily_tokens: limit } } = agent;
  if (limit && used >= limit) found.push(`It has used its ${number(limit)} tokens for today, and answers again from 00:00 UTC. Raise the limit in its settings to go on now.`);
  const lines = found.filter(Boolean).map((text) => element("p", "trouble", text));
  if (ingest.meaning_error) {
    const note = element("p", "trouble", "The model that searches by meaning is not working. ");
    note.append(link("See what can be done", `#agent/${agent.id}`, "", ""));
    if (!location.hash.startsWith(`#agent/${agent.id}`)) lines.push(note);
  }
  if (agent.next_try_at) lines.push(element("p", "warn", `It is started again at ${new Date(agent.next_try_at * 1000).toLocaleTimeString()}.`));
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

const stateText = (agent) => element("span", `state ${STATE[agent.state] || ""}`, stateName(agent));

// --- the model that search by meaning needs: whether it is there, and getting it

let finder = null; // what was last heard of it: { id, at, error, said }

async function refreshSearchModel(agent) {
  const panel = $("agent-model");
  const error = agent.report.ingest?.meaning_error || "";
  if (agent.definition.search === "words") return void (panel.hidden = true);
  if (finder?.id !== agent.id) panel.hidden = true; // not that of the monkey seen before
  const stale = !finder || finder.id !== agent.id || finder.error !== error || finder.said.download?.state === "running" || Date.now() - finder.at > 20000;
  if (stale) {
    const here = location.hash;
    const said = await api(`/api/agents/${agent.id}/search-model`).catch(() => null);
    if (!said || location.hash !== here) return;
    finder = { id: agent.id, at: Date.now(), error, said };
  }
  drawSearchModel(agent, finder.said, error);
}

function drawSearchModel(agent, { model, missing, unreachable, download }, error) {
  const panel = $("agent-model");
  const busy = download?.state === "running";
  const failed = download?.state === "failed" && missing ? download.said : "";
  panel.hidden = !(busy || missing || unreachable || error);
  paint(panel, [agent.id, model, missing, unreachable, download, error], () => {
    const other = link("Choose another model", `#edit/${agent.id}/search`, "", "button");
    const head = (text) => element("div", "head", element("h2", "", text));
    const what = element("p", "note what", `This monkey searches by meaning with the model ${model}. Until that model works, it cannot answer from its documents.`);
    if (busy) {
      const bar = element("progress", "far");
      if (download.total) Object.assign(bar, { max: download.total, value: download.done });
      bar.setAttribute("aria-label", "How far the download is");
      return [head(`Downloading ${model}`), what, bar,
        element("p", "note", `${download.total ? `${size(download.done)} of ${size(download.total)}. ` : ""}You can leave this page. The monkey starts learning when it is there.`)];
    }
    if (missing) {
      const get = button("Download it", "", () => attempt($("problem"), async () => {
        await api(`/api/agents/${agent.id}/search-model`, "POST");
        finder = null;
        await refresh();
      }), "primary");
      return [head("The search model is not here yet"), what,
        ...(failed ? [element("p", "bad", failed)] : []), element("div", "actions", get, other)];
    }
    if (unreachable) {
      return [head("The search model cannot be reached"), what,
        element("p", "trouble", "Ollama, which runs the model, does not answer. Start it, or choose another model."), element("div", "actions", other)];
    }
    return [head("The search model is not working"), what, element("p", "trouble", error), element("div", "actions", other)];
  });
}

// --- learning: what a monkey does with its documents before it can answer from them

/** What it is busy with, or null if it is not learning. */
function learningNow({ state, report }) {
  const { ingest } = report || {};
  return state === "running" && ingest && ingest.status in WORK && ingest.status !== "checking" ? ingest : null;
}
/** "38 of 120", or nothing while that is not known. */
const howFar = ({ position, total }) => (position && total ? `${number(position)} of ${number(total)}` : "");

/** Beside its state. */
function learningBadge(agent) {
  const now = learningNow(agent);
  if (!now) return [];
  const far = howFar(now);
  return [element("span", "learning", far ? `Learning, ${far}` : "Learning")];
}

function learningBar({ position, total }, off = "") {
  if (!position || !total) return [];
  const bar = element("progress", `far ${off}`);
  bar.max = total;
  bar.value = position - 1; // the one at hand is not done yet
  bar.setAttribute("aria-label", "How far it has learned");
  return [bar];
}

/** What it can answer meanwhile, by what it is busy with. */
function canAnswer({ status }, search) {
  if (status === "converting" && search !== "words") return "Next it learns what the pages mean. Only then can it answer from them.";
  if (status === "summarising") return "You can ask it already. This step helps it to pick the right document.";
  if (status === "picturing") return "You can ask it already. This step adds what the pictures show.";
  if (status === "designing") return "You can ask it already. This step looks for a better way to search these documents.";
  return "You can ask it already, but it only knows what it has learned so far.";
}

/** How far it is, and that it may be stopped. For one that was stopped halfway: what it has, and how to go on. */
function drawLearning(agent) {
  const now = learningNow(agent);
  if (now) {
    const unit = now.status === "picturing" ? " pages with pictures" : now.status === "designing" ? "" : " documents";
    const far = howFar(now);
    const stopping = now.status === "designing" ? "If you stop it, only this step starts over." : "You can stop it at any time. It carries on from here when you start it again.";
    return [
      ...learningBar(now),
      element("div", "sub", element("p", "", element("strong", "", WORK[now.status]), ` ${now.current}`), element("p", "note", far && far + unit)),
      element("p", "note", `${canAnswer(now, agent.definition.search)} ${stopping}`),
    ];
  }
  const was = agent.state === "stopped" && agent.learning;
  if (!was) return [];
  const done = was.position > 1 && was.total ? `${number(was.position - 1)} of ${number(was.total)}` : "";
  const did = { converting: "read", embedding: "learned the meaning of", summarising: "described" }[was.status];
  return [
    ...learningBar(was, "off"),
    element("p", "", element("strong", "", "Stopped while learning."),
      ` ${done && did ? `It has ${did} ${done} documents and keeps them.` : "What it has learned is kept."} Start it to carry on.`),
  ];
}

function drawCard(agent) {
  const card = element("section", "panel");
  const name = element("h2", "", link(agent.name, `#agent/${agent.id}`, "", ""));
  const disc = element("div", `disc ${agent.state === "running" ? "" : "off"}`, agent.name.trim().charAt(0).toUpperCase());
  disc.setAttribute("aria-hidden", "true");
  card.append(disc, element("div", "head", name, stateText(agent), ...learningBadge(agent), element("div", "actions", link("Open", `#agent/${agent.id}`, "", "button"))));
  if (agent.description) card.append(element("p", "note", agent.description));
  if (atLeast("operator")) {
    const learning = drawLearning(agent);
    card.append(...(learning.length ? learning : [element("dl", "strip", ...statusFacts(agent))]), ...troubles(agent));
  }
  return card;
}

function refreshAgents(now, arrived) {
  const running = agents.filter((agent) => agent.state === "running").length;
  $("summary").textContent = agents.length ? `${running} of ${agents.length} running` : "";
  const seen = agents.map((agent) => ({ ...agent, heard_at: agent.heard_at && ago(agent.heard_at) }));
  paint($("cards"), seen, () => agents.map(drawCard));
  const newer = atLeast("admin") ? agents.filter((agent) => agent.newer && !agent.upgrading).length : 0;
  paint($("all-actions"), newer, () => (newer > 1 ? [button("Upgrade all", "newer", upgradeAll)] : []));
  const begins = !me.setup.monkeys && (atLeast("operator") || !me.setup.ai);
  $("begin").hidden = !begins;
  if (begins) drawBegin($("begin"), arrived);
  $("no-agents").hidden = begins || agents.length > 0;
  $("no-agents").textContent = atLeast("operator") ? "No monkey is open to you." : "No monkey is open to your groups yet. Ask an operator for access.";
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

/** The menu of one monkey, in place of that of Search Monkey. Its own pages, served by the monkey, have the same: see menu.js. */
function drawMonkeyNav(agent, tab) {
  paint($("monkey-nav"), [agent.id, agent.name, agent.state, tab, me.role, mayAskIt(agent)], () => [
    link("‹ All monkeys", "#", "", "back"),
    element("p", "monkey-name", agent.name),
    element("p", "", element("span", `status-pill ${STATE[agent.state] || ""}`, stateName(agent))),
    ...menuGroups(monkeyMenu(agent.id, me), (one) => {
      const closed = one.own && whyClosed(agent, one.name);
      const node = element(closed ? "span" : "a", closed ? "off" : "", menuIcon(one.icon), element("span", "", one.text));
      if (closed) node.title = closed;
      else node.href = one.href;
      if (one.name === tab) node.setAttribute("aria-current", "page");
      return [node];
    }),
  ]);
}

/** Why one of the monkey's own pages cannot be opened now, or "". */
function whyClosed(agent, name) {
  if (!runs(agent)) return "Start the monkey to open this";
  return name === "test" && !mayAskIt(agent) ? "You have no access to its documents" : "";
}

/** How each section is now: what it is, a line on it, and what needs a look. Its page begins with this, and the home lists them all. */
const NOW = {
  documents(agent, given = more.id === agent.id ? more.given : undefined) {
    const d = agent.definition;
    const files = agent.report.ingest?.files;
    const places = [...new Set(d.datasources.map((name) => d.folders[name] ?? ""))];
    const kept = places.filter(Boolean);
    const from = [places.includes("") && "Uploaded here", kept.length && `${places.includes("") ? "and from" : "From"} ${inARow(kept)}`].filter(Boolean).join(", ") + ".";
    // What was uploaded is known here at once. What is elsewhere, only the monkey has counted.
    const count = given !== undefined && !kept.length ? given : files && (files.ingested ?? 0) + (files.failed ?? 0) + (files.duplicate ?? 0);
    if (count === 0 && (kept.length || given !== undefined)) return ["No documents yet", kept.length ? from : "", "It cannot answer before it has some."];
    return [!count ? plural(places.length, "place") : plural(count, "document"), from,
      [files?.failed && `${number(files.failed)} could not be read.`, files?.unlearned && `${number(files.unlearned)} not learned yet.`].filter(Boolean).join(" ")];
  },
  answers({ definition: d, restart_needed: waits }) {
    return [d.meta_prompt || "With no instructions of its own",
      `${d.model || "The provider's usual model"}, from ${d.provider}. It searches by ${{ words: "words", meaning: "meaning", both: "words and meaning" }[d.search]}.`,
      waits ? "Restart the monkey to use the latest changes." : ""];
  },
  addons: ({ definition: d }) => (d.add_ons.length ? [inARow(d.add_ons.map(addOnTitle)), "It can look things up there while it answers.", ""] : ["No add-ons", "It answers from its documents only.", ""]),
  access({ definition: d }) {
    const who = [...Object.keys(d.access), ...Object.keys(d.people)];
    return who.length ? [inARow(who), "Nobody else gets answers from it.", ""] : ["Nobody yet", "Add a group or person, so that they can ask it.", ""];
  },
  connect: () => ["Claude Code and other AI tools", "They can ask this monkey too, and so can a script.", ""],
  checks({ report: { health } }) {
    if (!health || health.score === null) return ["Not tested yet", "Test questions show whether its answers are right.", ""];
    return [health.total ? `${health.correct} of ${plural(health.total, "test question")} right` : `${health.score}% right`, `Tested ${date(Date.parse(health.checked_at) / 1000)}.`,
      health.status === "healthy" ? "" : `${HEALTH[health.status][1]}.`];
  },
  notes() {
    const { notes, skills = [] } = more.notes ?? {};
    return [notes ? `${plural(notes.length, "note")} and ${plural(skills.length, "skill")}` : "Notes and skills", "What it learned about your subject.",
      more.agent?.suggested_notes ? `${more.agent.suggested_notes} waiting for you.` : ""];
  },
  questions() {
    const total = more.questions?.total;
    return [total === undefined ? "What people asked" : total ? plural(total, "question") : "No questions yet", "With the answers it gave.",
      more.agent?.marked_wrong ? `${plural(more.agent.marked_wrong, "answer")} marked wrong.` : ""];
  },
  history: (agent) => [`Version ${agent.version}`, `Made ${date(agent.created_at)} by ${agent.created_by}. Shows each change, and can bring back an earlier version.`, ""],
};
let more = {}; // what the home says of a monkey that is asked for when it opens: how many documents were given, and the replies to ASKS
const ASKS = { agent: "agent", notes: "notes", questions: "questions?limit=1" };

async function askMore(agent) {
  if (more.id !== agent.id) more = { id: agent.id };
  const asks = agent.state === "running" && agent.may_ask.length ? Object.entries(ASKS) : [];
  const [kept, ...found] = await Promise.all([api(`/api/agents/${agent.id}/documents`).catch(() => undefined),
    ...asks.map(async ([name, path]) => [name, await api(`/agents/${agent.id}/api/${path}`).catch(() => undefined)])]);
  more = { id: agent.id, given: kept?.datasources.reduce((sum, source) => sum + source.documents.length, 0), ...Object.fromEntries(found) };
}

/** What the page of a section begins with. The monkey's own pages have the same: drawNow() in app.js. */
function nowPanel(value, note, warning = "", ...act) {
  return element("section", "panel now", element("div", "head", element("div", "", element("h2", "", value),
    element("p", "note", note, ...(warning ? [" ", element("strong", "warn", warning)] : []))), ...(act.length ? [element("div", "actions", ...act)] : [])));
}
function drawNow(name, agent, ...act) {
  const said = NOW[name](agent);
  paint($(`${name === "answers" ? "form" : name}-now`), [agent.id, said], () => [nowPanel(...said, ...act)]);
}

/** The home lists the sections of the menu, each with how it is now. A line leads to its section, which is where it is changed. */
function homeCards(agent) {
  return monkeyMenu(agent.id, me).filter((group) => group.head).map(({ head, what, items }) => element("section", "panel",
    element("div", "head", element("h2", "", head)), element("p", "note what", what), ...items.map((one) => drawSection(agent, one))));
}

function drawSection(agent, { name, text, icon: path, href, own }) {
  const closed = own ? whyClosed(agent, name) : "";
  const [value, note, warning] = closed ? [closed, "", ""] : NOW[name](agent);
  const row = element(closed ? "div" : "a", "setting section", menuIcon(path), element("h3", "", text),
    element("div", "", element("p", "value", value), element("p", "note", note, ...(warning ? [" ", element("strong", "warn", warning)] : []))));
  if (closed) return row;
  const arrow = element("span", "more", "›");
  arrow.setAttribute("aria-hidden", "true");
  row.append(arrow);
  row.href = href;
  return row;
}

function drawHome(agent) {
  const mine = mayAskIt(agent);
  $("ask-box").hidden = agent.state !== "running" || !mine;
  paint($("ask-not"), [agent.id, agent.state, mine], () => {
    if (!mine) return [element("p", "panel", "You have no access to its documents. ", ...(atLeast("operator") ? [button("Give me access", "", () => giveMyself(agent))] : []))];
    if (agent.state === "running") return [];
    return [element("p", "panel", element("strong", "", `This monkey is ${agent.state}.`), " You can ask it questions once it is running.")];
  });
  paint($("home-cards"), [agent.id, agent.state, agent.definition ?? null, agent.report?.ingest?.files ?? null, agent.report?.health ?? null, agent.version, agent.restart_needed, addOns, more], () => homeCards(agent));
}

$("ask-box").onsubmit = (event) => {
  event.preventDefault();
  location.assign(`/agents/${view().id}/#test?${new URLSearchParams({ ask: $("ask-text").value.trim() })}`);
};

async function refreshAgent({ id, tab }, arrived) {
  const agent = agents.find((one) => one.id === id);
  if (!agent) {
    $("agent-view").hidden = true;
    return say($("problem"), "There is no such monkey, or you may not use it.");
  }
  $("agent-view").hidden = false;
  document.title = `${tab === "home" ? "" : `${TABS[tab]}, `}${agent.name}, Search Monkey`;
  $("agent-view").dataset.tab = tab;
  $("agent-name").textContent = tab === "home" ? agent.name : TABS[tab];
  $("agent-description").textContent = agent.description;
  const badge = learningBadge(agent);
  paint($("agent-state"), [agent.state, badge[0]?.textContent], () => [stateText(agent), ...badge]);
  paint($("agent-actions"), [agent.state, id, agent.newer, agent.upgrading], () => orders(agent));
  $("change-places").href = `#edit/${id}/sources`;
  drawMonkeyNav(agent, tab);
  drawConnect(agent);
  if (arrived && atLeast("operator")) ({ add_ons: addOns } = await api("/api/add-ons"));
  if (arrived) {
    Object.assign(looking, { q: "", status: "", most: FILES_STEP });
    $("files-search").value = "";
  }
  drawNow("connect", agent);
  drawHome(agent);
  $("delete-agent").onclick = () => remove(agent);
  const operator = atLeast("operator");
  if (!operator) return;
  paint($("agent-notes"), [agent.error, agent.state, agent.report.ingest, agent.next_try_at, agent.restart_needed,
    agent.newer, agent.upgrading, agent.wanted, agent.definition.daily_tokens, agent.tokens_today], () => troubles(agent));
  const learning = drawLearning(agent);
  $("agent-learning").hidden = !learning.length;
  paint($("learning"), [agent.state, agent.report.ingest, agent.learning, agent.definition.search], () => learning);
  await refreshSearchModel(agent);
  if (tab === "home" && arrived) {
    const here = location.hash;
    await askMore(agent);
    if (location.hash !== here) return;
    drawHome(agent);
  }
  for (const name of ["access", "addons", "history"]) if (tab === name) drawNow(name, agent);
  if (tab === "documents") await refreshDocuments(agent);
  if (tab === "access" && arrived) openAccess(agent);
  if (tab === "addons" && arrived) openUse(agent);
  if (tab !== "history") return;
  paint($("agent-facts"), [agent.report, agent.heard_at && ago(agent.heard_at), agent.tokens_today, agent.definition.daily_tokens], () => statusFacts(agent));
  await refreshUsage(agent, arrived);
  await refreshSettings(agent, arrived);
  if (arrived) await refreshLogs();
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
const FILES_STEP = 50;
const looking = { q: "", status: "", most: FILES_STEP }; // which of its files are shown
const FILES_SHOWN = [["", "All"], ["ingested", "Read"], ["failed", "Could not be read"], ["duplicate", "Same as another"]];

/** Leads to the pieces, on the monkey's own page. They are document text, so they need access. */
function drawLearnedPanel(agent) {
  $("learned-panel").hidden = agent.definition.search === "words";
  const off = agent.state !== "running" ? "You can look at them while the monkey is running." : agent.may_ask.length ? ""
    : "They show what is in the documents, so you need access to those first. See Who can ask.";
  $("learned-off").textContent = off;
  $("learned-off").hidden = !off;
  paint($("learned-actions"), [agent.id, off], () => (off ? [] : [link("See what it learned", `/agents/${agent.id}/#learned`)]));
}

async function refreshDocuments(agent) {
  drawLearnedPanel(agent);
  const here = location.hash;
  const { q, status } = looking;
  const open = !agent.not_yours.length; // only who may ask about all of it can search in it, and read it
  const query = new URLSearchParams({ limit: 200, status, q: open ? q : "" });
  const [{ datasources }, read] = await Promise.all([
    api(`/api/agents/${agent.id}/documents`),
    agent.state === "running" ? api(`/agents/${agent.id}/api/files?${query}`).catch(() => null) : null,
  ]);
  if (location.hash !== here || q !== looking.q || status !== looking.status) return;
  const files = Array.isArray(read?.files) ? read.files : null;
  const places = datasources.filter((source) => !source.folder);
  const only = places.length === 1 ? places[0] : null; // the one place that an upload can go to
  const given = places.reduce((sum, source) => sum + source.documents.length, 0);
  const [value, note, warning] = NOW.documents(agent, given);
  paint($("documents-now"), [agent.id, value, note, warning, only, uploads], () => [nowPanel(value, note, warning, ...(only ? uploader(agent, only, "primary") : []))]);
  paint($("uploading"), [agent.id, uploads], () => places.flatMap((source) => {
    const { now, failed = [] } = uploads[`${agent.id}/${source.name}`] ?? {};
    return [...(now ? [element("p", "note", now)] : []), ...failed.map((text) => element("p", "bad", text))];
  }));
  droppable($("files-panel"), agent, only);
  const rows = filesShown(agent, datasources, files, files !== null && read.total <= files.length);
  const counts = read?.counts;
  $("files-kinds").hidden = !counts;
  paint($("files-kinds"), [agent.id, counts, status], () => FILES_SHOWN.filter(([kind]) => !kind || kind === status || counts?.[kind]).map(([kind, text]) => {
    const node = button(`${text} ${number(kind ? counts?.[kind] ?? 0 : Object.values(counts ?? {}).reduce((sum, one) => sum + one, 0))}`, "", () => look({ status: kind }));
    node.setAttribute("aria-pressed", String(kind === status));
    return node;
  }));
  paint($("files-list"), [agent.id, rows, looking, open], () => (rows.length ? rows.slice(0, looking.most).map((row) => drawDocument(agent, row, open))
    : [element("p", "empty", q || status ? "No files match."
      : only ? "Nothing here yet. Upload documents, or drop them on this box: PDF, Word, PowerPoint, web pages, Markdown or text."
        : files ? "Nothing here yet." : "The files are listed here while the monkey is running.")]));
  $("files-more").hidden = rows.length <= looking.most;
  $("files-log").hidden = !(open && agent.state === "running");
  $("files-log").href = `/agents/${agent.id}/#files`;
  const held = files !== null && !q && !status && read.total <= files.length ? files : null;
  paint($("places"), [agent.id, datasources, held?.length, uploads], () => datasources.map((source) => drawPlace(agent, source, held, only)));
}

/** All files to list: those that were uploaded, also before the monkey has seen them, and those it read elsewhere. What needs a look is first. */
function filesShown(agent, datasources, files, all) {
  const words = looking.q.toLowerCase().split(/\s+/).filter(Boolean);
  const fits = (path) => words.every((word) => path.toLowerCase().includes(word));
  const now = learningNow(agent);
  const open = !agent.not_yours.length;
  const from = Object.fromEntries(datasources.map((source) => [source.name, source]));
  const several = datasources.filter((source) => !source.folder).length > 1;
  const where = (name) => from[name]?.folder ?? (several || !from[name] ? name : "Uploaded here");
  const uploaded = new Map(datasources.flatMap((source) => (source.folder ? [] : source.documents.map((file) => [`${source.name}/${file.name}`, { source, file }]))));
  const gone = (path) => !from[path.split("/")[0]]?.folder && !uploaded.has(path); // deleted, and the monkey has not noticed yet
  const rows = (files ?? []).filter((file) => !gone(file.path) && (open || fits(file.path))).map((read) => {
    const [source] = read.path.split("/");
    const own = uploaded.get(read.path);
    uploaded.delete(read.path);
    const kind = read.learned === false ? (now?.current === read.path ? "learning" : "unlearned") : read.status;
    return { source, name: read.path.slice(source.length + 1), from: where(source), kind, pages: read.page_count, size: read.size ?? own?.file.size, error: read.error, mine: Boolean(own) };
  });
  if (!looking.status) {
    for (const [path, { source, file }] of uploaded) {
      if (fits(path)) rows.push({ source: source.name, name: file.name, from: where(source.name), kind: all ? "waiting" : "", size: file.size, mine: true });
    }
  }
  const first = ({ kind }) => (kind === "failed" ? 0 : kind === "ingested" || kind === "duplicate" ? 2 : 1);
  return rows.sort((one, other) => first(one) - first(other));
}

function look(change) {
  Object.assign(looking, { most: FILES_STEP }, change);
  return attempt($("problem"), refresh);
}
let lookSoon;
$("files-search").oninput = () => {
  clearTimeout(lookSoon);
  lookSoon = setTimeout(() => look({ q: $("files-search").value.trim() }), 250);
};
$("files-more").onclick = () => look({ most: looking.most + FILES_STEP });

/** A button to add documents to one place. */
function uploader(agent, source, kind = "") {
  const chooser = element("input");
  chooser.type = "file";
  chooser.accept = ".pdf,.docx,.doc,.pptx,.html,.htm,.md,.markdown,.txt";
  chooser.multiple = true;
  chooser.hidden = true;
  chooser.onchange = () => send(agent, source, [...chooser.files]);
  const add = button("Upload documents", "upload", () => chooser.click(), kind);
  add.disabled = Boolean(uploads[`${agent.id}/${source.name}`]?.now);
  return [add, chooser];
}

/** Lets people drop documents on a box. source: where they go, or null if nowhere. */
function droppable(node, agent, source) {
  node.ondragover = source && ((event) => { event.preventDefault(); node.classList.add("over"); });
  node.ondragleave = () => node.classList.remove("over");
  node.ondrop = source && ((event) => {
    event.preventDefault();
    node.classList.remove("over");
    if (!uploads[`${agent.id}/${source.name}`]?.now) send(agent, source, [...event.dataTransfer.files]);
  });
}

function drawPlace(agent, source, files, only) {
  const count = source.folder ? files?.filter((file) => file.path.startsWith(`${source.name}/`)).length : source.documents.length;
  const many = count === undefined ? "" : plural(count, "document");
  const title = source.folder ?? (only ? "Uploaded here" : source.name);
  const note = source.folder ? `${many ? `${many}, read` : "Read"} where they are kept` : `${many}${only ? "" : ", uploaded here"}`;
  const row = element("div", "reads", element("div", "", element("h3", "", title), element("p", "note", note)),
    ...(source.folder || only ? [] : [element("div", "actions", ...uploader(agent, source))]));
  if (!source.folder) droppable(row, agent, source);
  return row;
}

const READ = { ingested: ["good", "Learned"], unlearned: ["warn", "Not learned yet"], learning: ["warn", "Learning now"], waiting: ["note", "Waiting to be read"], duplicate: ["", "Same as another"], failed: ["bad", "Could not be read"] };
// What answers cite: a page of a PDF, a slide, or a part of a file that has no pages.
const unit = (name) => (/\.pptx$/i.test(name) ? "slide" : /\.pdf$/i.test(name) ? "page" : "part");

function drawDocument(agent, { source, name, from, kind, pages, size: bytes, error, mine }, open) {
  const [tone, word] = READ[kind] ?? ["", ""];
  const readable = open && agent.state === "running" && ["ingested", "unlearned", "learning"].includes(kind);
  const title = element("span", "path", name);
  if (readable) {
    const page = link(name, `/agents/${agent.id}/view?${new URLSearchParams({ path: `${source}/${name}`, page: 1 })}`, "", "");
    Object.assign(page, { target: "_blank", rel: "opener" });
    title.replaceChildren(page);
  }
  const row = element("div", "file", title, element("span", "note", from), element("span", tone, word),
    element("span", "number", Number.isInteger(pages) && pages ? plural(pages, unit(name)) : ""), element("span", "number", Number.isFinite(bytes) ? size(bytes) : ""));
  if (mine) {
    const drop = button("Delete", "", async () => {
      if (!await confirmed(`Delete ${name}?`, "The monkey forgets it. This cannot be undone.", "Delete the document")) return;
      await attempt($("problem"), async () => {
        await api(`/api/agents/${agent.id}/documents/${source}/${inPath(name)}`, "DELETE");
        await refresh();
      });
    });
    drop.setAttribute("aria-label", `Delete ${name}`);
    row.append(drop);
  }
  if (error) row.append(element("p", "why bad", error));
  return row;
}

async function send(agent, source, files) {
  const key = `${agent.id}/${source.name}`;
  const failed = [];
  if (!files.length) return;
  const text = "Keep Search Monkey open until they are all there. The monkey reads them after that.";
  await waitFor({ title: `Adding ${plural(files.length, "document")}`, text, leave: () => {} }, (tell) => sendAll(agent, source, files, key, failed, tell));
}

async function sendAll(agent, source, files, key, failed, tell) {
  const before = notify.mark("learning", { base: `/agents/${agent.id}` });
  for (const [i, file] of files.entries()) {
    uploads[key] = { now: `Uploading ${file.name}, ${i + 1} of ${files.length}`, failed };
    tell({ text: `${file.name}, ${i + 1} of ${files.length}. Keep Search Monkey open until they are all there.`, far: [i, files.length] });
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
  if (failed.length < files.length && agents.some(({ id, state }) => id === agent.id && ["running", "starting"].includes(state))) expectLearning(agent, { was: await before });
  if (failed.length && view().id !== agent.id) notify.tell({ title: `${plural(failed.length, "document")} could not be added to ${agent.name}`, text: "", link: `/#agent/${agent.id}/documents`, bad: true });
  await refresh();
}

// --- access

let opened = null; // the agent whose access is being edited, as it was then

const KINDS_OF_WHO = { access: "Group", people: "Person" }; // by the setting that holds them
let names = null; // the groups and people that can be given access, by setting, once they are fetched

/** Fetches the groups and people that administrators keep. Access is only given to those. */
async function offerNames() {
  const { groups, company, people } = await api("/api/known-names");
  names = { access: groups, company, people };
  for (const field of document.querySelectorAll("select[data-names]")) offer(field, field.dataset.names);
}

/** Fills a list to choose from. A name that has access but is not kept any more stays in it, so that it can be seen and removed. */
function offer(field, setting, chosen = field.value) {
  const some = names?.[setting] ?? [];
  const none = names && !some.length ? (setting === "access" ? "No groups yet" : "Nobody yet") : "Choose…";
  const gone = chosen && !some.includes(chosen);
  field.dataset.names = setting;
  field.replaceChildren(new Option(none, ""), ...(gone ? [new Option(names ? `${chosen} (${setting === "access" ? "no such group" : "no account"})` : chosen, chosen)] : []),
    ...some.map((name) => new Option(setting === "access" && names.company.includes(name) ? `${name} (from your company)` : name, name)));
  field.value = chosen;
}

/** Where the names to choose from are kept, for whoever misses one. */
function tellWhere(node) {
  node.hidden = !me.accounts;
  node.replaceChildren(...(atLeast("admin") ? ["Is a group or person missing? Add them under ", link("People", "#groups", "", ""), " first, or choose a group of your company under ", link("Company sign-in", "#company-sign-in", "", ""), "."]
    : ["Is a group or person missing? Ask an administrator to add them first."]));
}

/** Groups are written without a slash in front. */
const groupName = (text) => text.replace(/\/{2,}/g, "/").replace(/^[/\s]+|[/\s]+$/g, "");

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
  tellWhere($("access-where"));
  const before = agent.may_ask.length ? agent.not_yours.filter((source) => !agent.definition.datasources.includes(source)) : [];
  $("access-before").hidden = !before.length;
  $("access-before").textContent = `This monkey once had ${before.join(" and ")}, which you were not given. It keeps what people asked then, so you see only your own questions. To see everyone's, add it again under Documents and give yourself access to it here.`;
  attempt($("access-problem"), offerNames);
  watch($("tab-access"));
}

function drawWho(setting, who, chosen) {
  const row = element("li", "group");
  const kind = element("select", "", ...Object.entries(KINDS_OF_WHO).map(([value, text]) => new Option(text, value)));
  kind.value = setting;
  const name = element("select", "who");
  name.required = true;
  offer(name, setting, who);
  kind.onchange = () => offer(name, kind.value, "");
  const drop = button("Remove", "", () => { row.remove(); $("no-groups").hidden = $("groups").children.length > 0; });
  row.append(element("label", "", "Kind", kind), element("label", "", "Name", name),
    element("fieldset", "", element("legend", "", "May ask about"), sourceTicks(opened.definition.datasources, chosen)), drop);
  return row;
}

$("add-group").onclick = () => {
  const { datasources } = opened.definition;
  $("groups").append(drawWho(names && !names.access.length ? "people" : "access", "", datasources.length === 1 ? datasources : []));
  $("no-groups").hidden = true;
  $("groups").lastElementChild.querySelector(".who").focus();
};
$("tab-access").onsubmit = async (event) => {
  event.preventDefault();
  say($("access-saved"), "");
  const agent = opened;
  await attempt($("access-problem"), async () => {
    const found = { access: {}, people: {} };
    for (const row of $("groups").children) {
      const setting = row.querySelector("select").value;
      const rules = found[setting];
      const who = row.querySelector(".who").value;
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
const accessAddress = (setting, who) => `#access/${setting === "access" ? "group" : "person"}/${encodeURIComponent(who)}`;
const accessList = (setting) => (setting === "access" ? "#access" : "#access-people");
const same = (some, others) => JSON.stringify([...some].sort()) === JSON.stringify([...others].sort());

function refreshAccess({ tab: setting }) {
  const who = (one) => [...new Set(agents.flatMap((agent) => Object.keys(agent.definition[one])))].sort();
  drawTabs($("access-tabs"), accessList(setting), [["#access", `Groups (${who("access").length})`], ["#access-people", `People (${who("people").length})`]]);
  const rows = who(setting).map((name) => ({
    name,
    may: agents.filter((agent) => mayAsk(agent, setting, name).length)
      .map((agent) => [agent.name, mayAsk(agent, setting, name), agent.definition.datasources.length]),
  }));
  $("no-access").hidden = rows.length > 0;
  $("no-access").textContent = setting === "access" ? "No group was given access yet." : "No single person was given access yet. They may have it through a group.";
  paint($("access-list"), [setting, rows, just], () => {
    if (!rows.length) return [];
    const node = element("table", "list");
    drawRows(node, [KINDS_OF_WHO[setting], "May ask"], rows.map(({ name, may }) => ({
      key: name, href: accessAddress(setting, name),
      cells: [name, may.map(([agent, sources, all]) => `${agent} (${sources.length === all ? "everything" : sources.join(", ")})`).join(", ")],
    })));
    return [node];
  });
}

let grant = null; // whose access is being changed, and what it was when the page was opened

const accessFlow = guided($("access-form"), "grant", {
  steps: { who: ["Who", "grant-who"], what: ["Monkeys", "grant-monkeys"], check: ["Give access", "grant-check"] },
  change: ["grant-monkeys", "grant-now"],
  checks: {
    who: () => [$("grant-name"), grantNamed() ? `${$("grant-name").value} has access already. Open their page to change it.` : ""],
    what: () => [null, grantChanges().length ? "" : "Tick at least one datasource."],
  },
  lines: () => [[KINDS_OF_WHO[$("grant-kind").value], $("grant-name").value, "who"],
    ["May ask", grantChanges().map(({ id, will }) => {
      const { name, definition } = agents.find((agent) => agent.id === id);
      return `${name} (${will.length === definition.datasources.length ? "everything" : will.join(", ")})`;
    }).join(", "), "what"]],
  yes: () => "Give access",
});

function openGrant({ setting, id }) {
  if (id !== undefined && setting === "access") id = groupName(id); // a link from when they had a slash
  const adding = id === undefined;
  grant = { setting: setting ?? "access", who: id ?? "", adding, members: null, before: {} };
  for (const agent of agents) grant.before[agent.id] = adding ? [] : mayAsk(agent, setting, id);
  const had = Object.values(grant.before).some((sources) => sources.length);
  $("grant-title").textContent = adding ? "Give access" : `What ${id} may ask`;
  $("grant-crumb").textContent = adding ? "› Give access" : `› ${KINDS_OF_WHO[setting]} › ${id}`;
  $("grant-about").textContent = adding ? "" : KINDS_OF_WHO[setting];
  $("grant-list").href = $("grant-cancel").href = accessList(grant.setting);
  $("grant-kind").value = grant.setting;
  offer($("grant-name"), grant.setting, grant.who);
  tellWhere($("grant-where"));
  $("grant-there").replaceChildren();
  $("grant-away").hidden = !had;
  $("grant-away-text").textContent = `Take all access from ${grant.who}`;
  $("grant-find").value = "";
  say($("grant-problem"), "");
  $("grants").replaceChildren(...(agents.length ? agents.map((agent) => {
    const row = element("div", "grant", element("div", "", element("strong", "", agent.name), element("br"), element("span", "note")), sourceTicks(agent.definition.datasources, grant.before[agent.id]));
    row.dataset.agent = agent.id;
    row.setAttribute("role", "group");
    row.setAttribute("aria-label", agent.name);
    return row;
  }) : [element("p", "empty", "There are no monkeys yet.")]));
  drawChanges();
  accessFlow.start(adding);
  watch($("access-form"));
  if (adding) attempt($("grant-problem"), offerNames);
  else if (setting === "access" && me.accounts && atLeast("admin")) countMembers(id);
  return adding ? $("grant-name") : undefined;
}

/** Who is in the group. Only administrators may know, and the page does without if it cannot be told. */
async function countMembers(path) {
  const here = grant;
  const found = await api("/api/people").catch(() => null);
  if (!found || grant !== here) return;
  grant.members = found.people.filter((one) => one.groups.includes(path)).map((one) => one.user);
  $("grant-about").replaceChildren("Group, ", link(grant.members.length === 1 ? "1 person" : `${grant.members.length} people`, groupAddress(path), "", ""));
  drawChanges();
}

const wantedNow = () => Object.fromEntries([...$("grants").querySelectorAll(".grant")].map((row) => [row.dataset.agent, ticked(row)]));

/** Each agent whose access is no longer as it was. */
function grantChanges() {
  const wanted = wantedNow();
  return Object.keys(wanted).filter((id) => !same(wanted[id], grant.before[id]))
    .map((id) => ({ id, was: grant.before[id], will: wanted[id] }));
}

function drawChanges() {
  for (const row of $("grants").querySelectorAll(".grant")) {
    const [some, all] = [ticked(row).length, row.querySelectorAll("input").length];
    const word = row.querySelector("strong ~ span");
    word.className = some === all ? "good" : some ? "warn" : "note";
    word.textContent = some === all ? "Everything" : some ? `${some} of ${all} datasources` : "Nothing";
  }
  const changes = grantChanges();
  paint($("grant-changes"), [changes, grant.members], () => {
    if (!changes.length) return [element("p", "note", "Nothing yet.")];
    const lines = changes.map(({ id, was, will }) => {
      const [more, less] = [will.filter((one) => !was.includes(one)), was.filter((one) => !will.includes(one))];
      const line = element("p", "", element("strong", "", `${$("grants").querySelector(`[data-agent="${id}"] strong`).textContent}: `));
      if (more.length) line.append(element("span", "good", `adds ${more.join(", ")}`));
      if (more.length && less.length) line.append("; ");
      if (less.length) line.append(element("span", "bad", `takes away ${less.join(", ")}`));
      return line;
    });
    const { members } = grant;
    const whom = !members?.length ? "" : members.length > 5 ? ` to its ${members.length} people` : ` to ${inARow(members)}`;
    return [...lines, element("p", "note", `Applies at once${whom}.`)];
  });
}
$("grants").onchange = drawChanges;
$("grant-find").oninput = () => {
  const wanted = $("grant-find").value.trim().toLowerCase();
  for (const row of $("grants").querySelectorAll(".grant")) row.hidden = !row.querySelector("strong").textContent.toLowerCase().includes(wanted);
};

/** Adding is not changing: whoever has access already has a page of their own. */
function grantNamed() {
  const setting = $("grant-kind").value;
  const who = $("grant-name").value;
  $("grant-list").href = $("grant-cancel").href = accessList(setting);
  const there = who && agents.some((agent) => mayAsk(agent, setting, who).length);
  $("grant-there").replaceChildren(...(there ? [`${who} has access already. `, link("Change it", accessAddress(setting, who), "", ""), " instead."] : []));
  return there;
}
$("grant-kind").onchange = () => {
  offer($("grant-name"), $("grant-kind").value, "");
  grantNamed();
};
$("grant-name").onchange = grantNamed;

/** Saves what one group or person may ask, for the agents named. What was saved is told to done. */
async function saveGrants(setting, who, wanted, done = () => {}) {
  const names = [];
  try {
    for (const [id, sources] of Object.entries(wanted)) {
      const agent = agents.find((one) => one.id === id);
      if (!agent || same(sources, mayAsk(agent, setting, who))) continue;
      const rules = Object.fromEntries(Object.entries(agent.definition[setting]).filter(([name]) => name !== who));
      if (sources.length) rules[who] = sources;
      await api(`/api/agents/${id}/access`, "PUT", { version: agent.version, [setting]: rules });
      names.push(agent.name);
      done(id);
    }
  } catch (error) {
    if (names.length) error.message += ` This was saved already for ${names.join(", ")}.`;
    throw error;
  } finally {
    await refresh();
  }
}

/** Puts back what was there, from the message in the list. */
const undoGrants = (setting, who, before) => ["Undo", async () => {
  await saveGrants(setting, who, before);
  return { text: `Undone. ${who} may ask what they could before.`, key: who };
}];

$("access-form").onsubmit = (event) => {
  event.preventDefault();
  if (!accessFlow.done()) return;
  accessFlow.run(async () => {
    const { adding, before } = grant;
    const setting = adding ? $("grant-kind").value : grant.setting;
    const who = adding ? $("grant-name").value : grant.who;
    if (!Object.values(wantedNow()).some((sources) => sources.length)) {
      throw new Error($("grant-away").hidden ? "Tick at least one datasource." : "Nothing is ticked. To take everything away, use Take access away below.");
    }
    const changes = grantChanges();
    const old = Object.fromEntries(changes.map(({ id, was }) => [id, was]));
    await saveGrants(setting, who, Object.fromEntries(changes.map(({ id, will }) => [id, will])), (id) => {
      before[id] = changes.find((one) => one.id === id).will; // so that trying again goes on from here
    });
    go(accessList(setting), { text: changes.length ? `Saved. What ${who} may ask is changed.` : `Nothing was changed for ${who}.`, key: who,
      act: changes.length ? undoGrants(setting, who, old) : null });
  });
};
$("grant-delete").onclick = async () => {
  const { setting, who } = grant;
  const had = agents.filter((agent) => mayAsk(agent, setting, who).length);
  if (!await confirmed(`Take all access from ${who}?`, `This stops at once for ${had.map((agent) => agent.name).join(", ")}, except where another entry still allows it.`, "Take access away")) return;
  const old = Object.fromEntries(had.map((agent) => [agent.id, mayAsk(agent, setting, who)]));
  await attempt($("grant-problem"), async () => {
    await saveGrants(setting, who, Object.fromEntries(had.map((agent) => [agent.id, []])));
    go(accessList(setting), { text: `${who} has no access of their own any more.`, act: undoGrants(setting, who, old) });
  });
};

// --- people, groups, and services to sign in with

const ROLE_WORDS = { viewer: "Viewer", operator: "Operator", admin: "Administrator" };
const A_ROLE = { viewer: "is now a Viewer", operator: "is now an Operator", admin: "is now an Administrator" };
const ROLE_NOTES = {
  viewer: "Viewers ask the monkeys that they or their groups were given.",
  operator: "Operators also create and manage monkeys. To ask one, they need access like anyone else.",
  admin: "Administrators also look after people, models and document stores. To ask a monkey, they need access like anyone else.",
  "": "Without a role, someone cannot come in.",
};
const SERVICES = {
  microsoft: ["Microsoft Entra ID", "Work accounts at Microsoft, with the groups of your company.", "microsoft", "Microsoft", ""],
  google: ["Google", "Google accounts.", "google", "Google", "In the Google Cloud console, make an OAuth client of the kind Web application with the return address below. Without a domain, anyone with a Google account can knock, but nobody comes in without a role from you."],
  openid: ["Another", "With OpenID Connect.", "company", "Company account", "Register a confidential client there, for the authorization code flow, with the return address below. User names from there begin with the name you choose here, so that nobody can take the name of someone else."],
};
let folk = null; // people, groups, those missing, and services
let person = null; // whose page is open; null for someone new
let service = null;

async function loadPeople() {
  const [found, { services, return_address: returnAddress }] = await Promise.all([api("/api/people"), api("/api/sign-in-services")]);
  return { ...found, services, returnAddress };
}

/** Until there is an administrator with an account, only links from the server let one in. */
const alone = () => me.user === "local" && !folk.people.some((one) => one.role === "admin" && !one.blocked);

async function openPeople({ tab }) {
  drawPeople(tab);
  const here = shownPlace;
  const found = await loadPeople();
  if (here !== shownPlace) return false;
  folk = found;
  drawPeople(tab);
}

function drawPeople(tab) {
  const { people = [], groups = [], missing = { people: [], groups: [] } } = folk ?? {};
  const count = (some) => (folk ? ` (${some})` : "");
  drawTabs($("people-tabs"), LISTS_OF.people[tab], [["#people", `Everyone${count(people.length)}`], ["#groups", `Groups${count(groups.length)}`],
    ["#without-account", `Without an account${count(missing.people.length + missing.groups.length)}`]]);
  for (const name of Object.keys(LISTS_OF.people)) $(`people-${name}`).hidden = name !== tab;
  $("people-find").hidden = tab !== "everyone";
  paint($("people-actions"), tab, () => ({
    everyone: [link("Add someone", "#add-person", "plus", "button primary")],
    groups: [button("Add a group", "plus", newGroup, "primary")],
  }[tab] ?? []));
  say($("group-problem"), "");
  if (!folk) return;
  say($("first-person"), alone() ? "You came in with a link that works once. Add yourself here as an administrator, then sign out and sign in with your new account." : "");
  drawEveryone();
  drawRows($("group-list"), ["Group", "People", "May ask"], groups.map((group) => ({
    key: group.path, href: groupAddress(group.path),
    cells: [group.company ? element("span", "with-badge", group.path, element("span", "badge", group.company.from)) : group.path, number(group.members + (group.company?.waiting.length ?? 0)), agents.filter((agent) => mayAsk(agent, "access", group.path).length).map((agent) => agent.name).join(", ") || "Nothing yet"] })));
  $("no-groups-yet").hidden = groups.length > 0;
  drawRows($("missing-list"), ["Name", "Kind", ""], [
    ...missing.groups.map((path) => ({ cells: [path, "Group", actions(...(!path.includes("/") ? [button("Add this group", "", () => addGroup(path, $("group-problem")))] : []))] })),
    ...missing.people.map((user) => ({ cells: [user, "Person", actions(link("Add an account", `#add-person/${encodeURIComponent(user)}`))] })),
  ]);
  $("no-missing").hidden = missing.people.length + missing.groups.length > 0;
}

function drawEveryone() {
  const wanted = $("people-find").value.trim().toLowerCase();
  const shown = folk.people.filter((one) => [one.user, one.name, ...one.groups].join(" ").toLowerCase().includes(wanted));
  drawRows($("people-list"), ["User name", "Name", "Role", "Groups", "Signs in with"], shown.map((one) => ({
    key: one.user, href: `#people/${encodeURIComponent(one.user)}`,
    cells: [one.user, one.name || "–", one.blocked ? element("span", "bad", "Blocked") : ROLE_WORDS[one.role] ?? element("span", "warn", "None yet"),
      one.groups.join(", ") || "–", one.from ?? "Password"] })));
  $("no-people").hidden = shown.length > 0;
  $("no-people").textContent = folk.people.length ? "Nobody like that." : "Nobody has an account yet.";
}
$("people-find").oninput = () => { if (folk) drawEveryone(); };

// One person

async function openPerson({ id, start = "" }) {
  const here = shownPlace;
  const found = await loadPeople();
  if (here !== shownPlace) return false;
  folk = found;
  const one = id === undefined ? null : folk.people.find((some) => some.user === id);
  if (one === undefined) return say($("problem"), `There is no account called ${id}. It may have been removed.`), false;
  person = one;
  const self = one?.user === me.user;
  $("person-title").textContent = one ? one.name || one.user : "Add someone";
  $("person-crumb").textContent = `› ${one ? one.user : "Add"}`;
  $("person-state").className = one ? `state ${one.blocked ? "bad" : one.role ? "good" : "off"}` : "";
  $("person-state").textContent = !one ? "" : one.blocked ? "Blocked" : one.role ? "Can sign in" : "Has no role yet";
  $("person-save").textContent = one ? "Save" : "Add";
  $("person-save").disabled = $("person-given").disabled = self;
  $("person-self").hidden = !self;
  $("person-names").hidden = $("person-names-note").hidden = Boolean(one);
  $("person-user").disabled = $("person-name").disabled = Boolean(one);
  $("person-user").value = one?.user ?? start;
  $("person-name").value = "";
  $("person-role").value = one ? one.role ?? "" : alone() ? "admin" : "viewer";
  const decided = folk.groups.filter((group) => group.company);
  $("person-company").hidden = !decided.length;
  $("person-company").textContent = `${inARow([...new Set(decided.map((group) => group.company.from))])} decides who is in ${inARow(decided.map((group) => group.path))}.`;
  $("person-groups").replaceChildren(folk.groups.length ? sourceTicks(folk.groups.map((group) => group.path), one?.groups ?? [])
    : element("p", "note", "There are none yet. Add one under ", link("Groups", "#groups", "", ""), "."));
  for (const box of $("person-groups").querySelectorAll("input")) box.disabled = decided.some((group) => group.path === box.value);
  showRole();
  say($("person-problem"), "");
  drawAccount();
  watch($("person-form"));
  return one ? undefined : $(start ? "person-name" : "person-user");
}

const showRole = () => { $("person-role-note").textContent = ROLE_NOTES[$("person-role").value]; };
$("person-role").onchange = showRole;

/** What someone may ask, and by which way. */
function drawMayAsk() {
  if (!person) return;
  const { user, role, groups } = person;
  const ways = agents.flatMap((agent) => [
    ...groups.map((group) => [mayAsk(agent, "access", group), `through the group ${group}`]), [mayAsk(agent, "people", user), `given to ${user}`],
  ].filter(([sources]) => sources.length).map(([sources, way]) => ({ id: agent.id, name: agent.name, way, what: sources.length === agent.definition.datasources.length ? "everything" : sources.join(", ") })));
  partCounts.access = new Set(ways.map((one) => one.id)).size;
  $("person-change-access").href = accessAddress("people", user);
  $("person-all").textContent = role === "admin" || role === "operator" ? `As an ${ROLE_WORDS[role].toLowerCase()}, ${user} runs every monkey, and can ask these:` : "";
  paint($("person-may"), [user, ways], () => (ways.length ? ways.map(({ id, name, what, way }) => element("div", "line",
    element("span", "", link(name, `#agent/${id}/access`, "", ""), element("br"), element("span", "note", what)), element("span", "note", way)))
    : [element("p", "empty", "Nothing yet, neither by themselves nor through a group.")]));
}

function drawAccount() {
  if (!person) return;
  const one = person;
  const line = (title, note, node) => element("div", "line", element("span", "", title, element("br"), element("span", "note", note)), ...(node ? [node] : []));
  $("person-signing").replaceChildren(...(one.from ? [line(`Signs in with ${one.from}`, "Their password and two-step verification are looked after there.")] : [
    line("Password", "Gives them a temporary one. The present one stops working.", button("New password", "", newPassword)),
    line("Two-step verification", "For someone who lost their phone. They can set it up again.", button("Reset", "", forgetTwoStep))]));
  $("person-away").hidden = one.user === me.user;
  $("person-taking").replaceChildren(
    one.blocked ? line("Unblock", "They can sign in again. API tokens stay revoked.", button("Unblock", "", () => personOrder("unblock", `${one.user} can sign in again. API tokens stay revoked.`)))
      : line("Block", "Keeps the account. They cannot sign in, and their API tokens are revoked.", button("Block", "", block, "danger")),
    line("Remove", "Deletes the account for good, with its API tokens and personal access.", button("Remove", "", removePerson, "danger")));
}

function showPassword({ user, password }) {
  $("password-title").textContent = `Temporary password for ${user}`;
  $("password").textContent = password;
  $("copy-password").hidden = !navigator.clipboard;
  $("password-made").hidden = false;
}
function forgetPassword() {
  $("password").textContent = "";
  $("password-made").hidden = true;
}
$("copy-password").onclick = () => copy($("copy-password"), $("password").textContent);
$("hide-password").onclick = forgetPassword;

/** What changed for someone, in words. */
function standing(user, before, now) {
  const said = [];
  if (now.role !== before.role) said.push(A_ROLE[now.role] ?? "has no role any more");
  if (!same(now.groups, before.groups)) said.push(now.groups.length ? `is in ${inARow(now.groups)}` : "is in no group");
  return said.length ? `${user} ${said.join(" and ")}. It counts from now on.` : `Nothing was changed for ${user}.`;
}

$("person-form").onsubmit = (event) => {
  event.preventDefault();
  if ($("person-save").disabled) return;
  attempt($("person-problem"), async () => {
    const given = { role: $("person-role").value || null, groups: ticked($("person-groups")) };
    const one = person;
    if (!one) {
      const made = await api("/api/people", "POST", { user: $("person-user").value.trim(), name: $("person-name").value.trim(), ...given });
      return go("#people", { text: `${made.user} has an account now.`, key: made.user, password: made });
    }
    const before = { role: one.role, groups: one.groups };
    await api(`/api/people/${one.id}`, "PUT", given);
    const changed = given.role !== before.role || !same(given.groups, before.groups);
    go("#people", { text: `${changed ? "Saved. " : ""}${standing(one.user, before, given)}`, key: one.user, act: changed ? ["Undo", async () => {
      await api(`/api/people/${one.id}`, "PUT", before);
      return { text: `Undone. ${standing(one.user, given, before)}`, key: one.user };
    }] : null });
  });
};

/** Something done at once would lose what is not saved yet. */
function savedFirst(problem) {
  if (unsaved()) say(problem, "Save or cancel your changes first.");
  return !unsaved();
}

/** Something done to the person whose page is open, with what to say once it is. */
async function personOrder(what, text, method = "POST") {
  if (!savedFirst($("person-problem"))) return;
  const one = person;
  await attempt($("person-problem"), async () => {
    const made = await api(`/api/people/${one.id}${what ? `/${what}` : ""}`, method);
    go(what ? location.hash : "#people", { text, password: made.password && made });
  });
}

async function newPassword() {
  if (!savedFirst($("person-problem"))) return;
  if (!await confirmed(`Make a new password for ${person.user}?`, "The present one stops working, and they are signed out everywhere.", "Make a new password")) return;
  await personOrder("new-password", `${person.user} has a new password.`);
}
async function forgetTwoStep() {
  if (!savedFirst($("person-problem"))) return;
  if (!await confirmed(`Reset two-step verification for ${person.user}?`, "Their password alone lets them in until they set it up again. Be sure that it is really them who asks.", "Reset it")) return;
  await personOrder("forget-two-step", `${person.user} can set up two-step verification again.`);
}
async function block() {
  if (!savedFirst($("person-problem"))) return;
  if (!await confirmed(`Block ${person.user}?`, "They are signed out at once and cannot come back until you unblock them. Their API tokens are revoked for good.", "Block")) return;
  await personOrder("block", `${person.user} is blocked.`);
}
async function removePerson() {
  if (!savedFirst($("person-problem"))) return;
  const again = person.from ? `\n\nWhoever can sign in with ${person.from} can come back as someone new. To keep them out, block them instead.` : "";
  if (!await confirmed(`Remove ${person.user}?`, `Their account, API tokens and personal access go. This cannot be undone.${again}`, "Remove")) return;
  await personOrder("", `${person.user} is removed.`, "DELETE");
}

// Groups

const groupAddress = (path) => `#groups/${encodeURIComponent(path)}`;
let group = null; // whose page is open, with the services that decide who is in it

async function openGroup({ id }) {
  const here = shownPlace;
  const found = await loadPeople();
  // Only the page of a service says which groups it fills.
  const filling = await Promise.all(found.services.filter((one) => one.kind !== "google").map((one) => api(`/api/sign-in-services/${one.name}`)));
  if (here !== shownPlace) return false;
  folk = found;
  const one = folk.groups.find((some) => some.path === id);
  if (!one) return say($("problem"), `There is no group called ${id}. It may have been renamed or deleted.`), false;
  const from = folk.services.find((some) => some.directory?.groups.some(({ path }) => path === id));
  group = { ...one, decidedBy: from?.label, filledBy: from ? [from.label] : filling.filter((some) => some.groups.some(({ ours }) => ours === id)).map((some) => some.label) };
  $("group-title").textContent = id;
  $("group-crumb").textContent = `› ${id}`;
  $("group-find").value = "";
  drawMembers();
  partCounts.people = one.members + (one.company?.waiting.length ?? 0);
  say($("group-view-problem"), "");
  $("group-change-access").hidden = id.startsWith("/"); // made in Keycloak; it would read as another
  $("group-change-access").href = accessAddress("access", id);
  const line = (title, note, node) => element("div", "line", element("span", "", title, element("br"), element("span", "note", note)), node);
  $("group-naming").replaceChildren(line(id, "Everyone in it keeps their access when the name changes.", button("Rename", "", () => renameGroup(one))));
  $("group-deleting").replaceChildren(from ? line("Stop using this group", `It comes from ${from.label}. Take it off the list there, and it goes here too, with its access.`, link("Change the list", `#company-sign-in/${from.name}`))
    : line("Delete this group", "People in it keep their accounts, but lose the access that the group gave them.", button("Delete", "", () => removeGroup(one), "danger")));
  watch($("group-form"));
}

/** Everyone with an account, those in the group first. */
function drawMembers() {
  const isIn = (one) => one.groups.includes(group.path);
  const theirs = (one) => group.filledBy.includes(one.from);
  const everyone = [...folk.people].sort((a, b) => isIn(b) - isIn(a));
  const waiting = (group.company?.waiting ?? []).slice(0, 500).map(({ user, name }) => {
    const box = element("input");
    box.type = "checkbox";
    box.checked = box.disabled = true;
    return element("label", "tick", box, ` ${name || user || "Someone without a name"} `, element("span", "note", [name && user, "has not been here yet"].filter(Boolean).join(", ")));
  });
  $("group-members").replaceChildren(...everyone.map((one) => {
    const box = element("input");
    box.type = "checkbox";
    box.value = one.id;
    box.checked = isIn(one);
    box.disabled = one.user === me.user || theirs(one) || (Boolean(group.decidedBy) && !isIn(one));
    const about = [one.name && one.user, one.user === me.user && "you", theirs(one) && `decided by ${one.from}`, one.blocked && "blocked"].filter(Boolean).join(", ");
    return element("label", "tick", box, ` ${one.name || one.user}`, ...(about ? [" ", element("span", "note", about)] : []));
  }), ...waiting);
  $("group-nobody").hidden = everyone.length + waiting.length > 0;
  $("group-find").hidden = !everyone.length && !waiting.length;
  $("group-members-what").textContent = group.decidedBy ? "The people in this group can ask whatever the group may ask." : "Tick everyone who belongs to this group. They can then ask whatever the group may ask.";
  $("group-self").hidden = !everyone.some((one) => one.user === me.user);
  $("group-filled").hidden = !group.filledBy.length;
  $("group-filled").textContent = group.decidedBy ? `${group.decidedBy} decides who is in this group, so add people and take them out there. Search Monkey looks every 15 minutes, and when someone signs in.` : `${inARow(group.filledBy)} also decides who is in this group. For people who sign in that way, it is looked at again at each sign-in, so change it there.`;
}
$("group-find").oninput = () => {
  const wanted = $("group-find").value.trim().toLowerCase();
  for (const row of $("group-members").children) row.hidden = !row.textContent.toLowerCase().includes(wanted);
};

/** What the group may ask, drawn again as monkeys change. */
function drawGroupMayAsk() {
  if (!group) return;
  const may = agents.filter((agent) => mayAsk(agent, "access", group.path).length)
    .map((agent) => ({ id: agent.id, name: agent.name, some: mayAsk(agent, "access", group.path), all: agent.definition.datasources.length }));
  partCounts.access = may.length;
  paint($("group-may"), [group.path, may], () => (may.length ? may.map(({ id, name, some, all }) => element("div", "line",
    element("span", "", link(name, `#agent/${id}/access`, "", ""), element("br"), element("span", "note", some.length === all ? "everything" : some.join(", ")))))
    : [element("p", "empty", "Nothing yet. Choose Change access to give this group its first monkey.")]));
}

$("group-form").onsubmit = (event) => {
  event.preventDefault();
  attempt($("group-view-problem"), async () => {
    const { id, path } = group;
    const was = folk.people.filter((one) => one.groups.includes(path)).map((one) => one.id);
    const boxes = [...$("group-members").querySelectorAll("input:not(:disabled)")];
    const add = boxes.filter((box) => box.checked && !was.includes(box.value)).map((box) => box.value);
    const remove = boxes.filter((box) => !box.checked && was.includes(box.value)).map((box) => box.value);
    if (!add.length && !remove.length) return go("#groups", { text: `Nothing was changed for ${path}.`, key: path });
    const change = (more, less) => api(`/api/groups/${id}/members`, "PUT", { add: more, remove: less });
    await change(add, remove);
    const named = (ids) => (ids.length > 5 ? `${ids.length} people` : inARow(ids.map((one) => folk.people.find((some) => some.id === one).user)));
    const said = [add.length && `${named(add)} added`, remove.length && `${named(remove)} taken out`].filter(Boolean).join(", ");
    go("#groups", { text: `Saved for ${path}: ${said}. It counts from now on.`, key: path, act: ["Undo", async () => {
      await change(remove, add);
      return { text: `Undone. ${path} has the people it had before.`, key: path };
    }] });
  });
};

const addGroup = (name, problem) => attempt(problem, async () => {
  const { path } = await api("/api/groups", "POST", { name });
  go(groupAddress(path), { text: `The group ${path} is there now. Next, tick who belongs to it.` });
});
const newGroup = () => small({ title: "Add a group", label: "Name", note: "A group is a set of people, such as a team, that you give access to all at once. Next, you choose who is in it.", yes: "Add group", work: (name) => addGroup(name, $("small-problem")) });

const renameGroup = (group) => savedFirst($("group-view-problem")) && small({
  title: `Rename ${group.path}`, label: "New name", value: group.path.split("/").at(-1), yes: "Rename",
  note: `Only the name changes. ${group.members === 1 ? "The person in it keeps their access." : `Its ${group.members} people keep their access.`}`,
  work: (name) => attempt($("small-problem"), async () => {
    const { path } = await api(`/api/groups/${group.id}`, "PUT", { name });
    go(groupAddress(path), { text: `${group.path} is called ${path} now. Access follows the new name.` }, true);
  }),
});

async function removeGroup(group) {
  if (!savedFirst($("group-view-problem"))) return;
  if (!await confirmed(`Delete the group ${group.path}?`, `${group.members === 1 ? "One person is" : `${group.members} people are`} in it. They keep their accounts, but lose the access that the group gave them. This cannot be undone.`, "Delete the group")) return;
  await attempt($("group-view-problem"), async () => {
    await api(`/api/groups/${group.id}`, "DELETE");
    go("#groups", { text: `The group ${group.path} is deleted.` });
  });
}

// Company sign-in: the services, and the groups that come from them

async function openCompany() {
  const here = shownPlace;
  const found = await api("/api/sign-in-services");
  if (here !== shownPlace) return false;
  drawCompany(found.services);
}

function drawCompany(services) {
  $("no-services").hidden = services.length > 0;
  $("service-list").replaceChildren(...services.map(drawService));
}

function drawService(one) {
  const { directory } = one;
  const line = (what, value, node) => element("div", "line", element("span", "", element("span", "note", what), element("br"), value), ...(node ? [node] : []));
  const state = !one.is_on ? ["off", "Off"] : directory?.problem ? ["warn", "On, but its groups need a look"] : ["good", "On"];
  const change = link("Change", `#company-sign-in/${encodeURIComponent(one.name)}`);
  const groups = element("table", "list");
  if (directory) {
    drawRows(groups, ["Group", "People", "May ask"], directory.groups.map((group) => ({ key: group.path, href: groupAddress(group.path),
      cells: [group.path === group.name ? group.path : `${group.path}, there called ${group.name}`, number(group.members.length),
        agents.filter((agent) => mayAsk(agent, "access", group.path).length).map((agent) => agent.name).join(", ") || "Nothing yet"] })));
  }
  const about = element("section", "panel", element("div", "head", element("h2", "", one.label), element("p", `state ${state[0]}`, state[1]), actions(change)),
    element("p", "note what", !one.is_on ? "Nobody can come in with it now. Groups and access are kept for when you turn it on again."
      : directory ? "People sign in with their work account, and their groups come along." : "People sign in with the account that they have there."),
    ...(one.is_on && directory?.problem ? [element("p", "trouble", `${directory.problem} The last known groups count for 24 hours.`)] : []),
    line("Kind", SERVICES[one.kind][0]),
    ...(!directory ? [] : [
      line("Who may come in", directory.enter ? "Everyone in the groups below, as viewers" : "Whoever you give a role, under People"),
      line("Groups last read", directory.good_at ? `${ago(directory.good_at)}.${one.is_on ? " It looks every 15 minutes." : ""}` : "Not yet", one.is_on && button("Check now", "", () => checkNow(one))),
      ...(directory.ends ? [line("The client secret ends", new Date(`${directory.ends}T12:00`).toLocaleDateString([], { dateStyle: "medium" }))] : [])]),
    line(one.is_on ? "Turn it off" : "Turn it on", one.is_on ? "Everyone who came in with it is signed out." : "The button is on the sign-in page again.",
      button(one.is_on ? "Turn off" : "Turn on", "", () => turnService(one), one.is_on ? "danger" : "primary")));
  if (!directory) return about;
  return element("div", "", about, element("section", "panel", element("div", "head", element("h2", "", "Groups from there")),
    element("p", "note what", "Of the groups of your company, only these can be chosen when you give access. Open one to see who is in it."), groups,
    ...(directory.groups.length ? [] : [element("p", "empty", "None yet. Choose Change to pick some.")]),
    actions(link("Give access", "#add-access"))));
}

async function checkNow(one) {
  await attempt($("company-problem"), async () => {
    const { problem } = await api(`/api/sign-in-services/${encodeURIComponent(one.name)}/look`, "POST");
    go("#company-sign-in", problem ? { text: problem, bad: true } : { text: `The groups of ${one.label} are up to date.` });
  }, { title: `Reading the groups of ${one.label}`, text: "Search Monkey is looking for people who joined or left them." });
}

async function turnService(one) {
  if (one.is_on && !await confirmed(`Turn off ${one.label}?`, "Everyone who came in with it is signed out, and cannot come back until you turn it on. Their API tokens are revoked for good. Accounts, groups and access stay.", "Turn it off")) return;
  await attempt($("company-problem"), async () => {
    await api(`/api/sign-in-services/${encodeURIComponent(one.name)}/turn`, "POST", { on: !one.is_on });
    go("#company-sign-in", { text: `${one.label} is ${one.is_on ? "off" : "on again"}.` });
  });
}

const readsGroups = () => chosenKind("service-kind") === "microsoft" && $("service-reads").checked;
const chosenGroups = new Map(); // of the company, by their ID there, with their names

const serviceFlow = guided($("service-form"), "service", {
  steps: { kind: ["Service", "service-kinds"], connection: ["Connect", "service-connection"], groups: ["Groups", "service-company"], people: ["People", "service-people"], check: ["Turn on", "service-check"] },
  tabs: { connection: ["Connection", "service-connection"], groups: ["Groups", "service-company"], people: ["People", "service-people"] },
  skips: () => [readsGroups() ? "people" : "groups"],
  checks: { connection() {
    const name = $("service-name").value.trim();
    return [$("service-name"), !service && folk.services.some((one) => one.name === name) ? `There is a service called ${name} already. Choose another name in addresses.` : ""];
  } },
  tries: { async connection(waiting) {
    if (!readsGroups()) return true;
    return attempt($("service-problem"), async () => {
      try {
        await api(serviceAt("test"), "POST", connection());
        await findGroups("");
      } catch (error) {
        if (waiting()) throw error;
      }
    });
  } },
  tells: { connection: () => ({ title: "Connecting to Microsoft", text: "Search Monkey is trying what you filled in, and looking for your groups. Nothing is saved yet." }) },
  lines() {
    const kind = chosenKind("service-kind");
    const own = { microsoft: ["Directory (tenant) ID", "tenant"], google: ["Only this domain", "domain"], openid: ["Issuer", "issuer"] }[kind];
    return [["Service", SERVICES[kind][0], "kind"],
      [own[0], $(`service-${own[1]}`).value.trim() || "Any", "connection"],
      [kind === "microsoft" ? "Application (client) ID" : "Client ID", connection().client_id, "connection"],
      ["Name on the button", $("service-label").value.trim() || $("service-name").value.trim(), "connection"],
      ...(readsGroups() ? [["Groups", inARow([...chosenGroups.values()]) || "None", "groups"],
        ["Who may come in", $("service-enter").checked && chosenGroups.size ? "Everyone in these groups, as viewers" : "Whoever you give a role, under People", "groups"]]
        : [["New people begin as", $("service-role").selectedOptions[0].textContent, "people"],
          ...(kind === "google" ? [] : [["Connected groups", $("service-groups").children.length || "None", "people"]])])];
  },
  yes: () => "Turn it on",
});

const serviceAt = (what) => `/api/sign-in-services/${encodeURIComponent($("service-name").value.trim())}/${what}`;
/** What it takes to reach the service, as it is filled in now. */
function connection() {
  const kind = chosenKind("service-kind");
  const own = { microsoft: "tenant", google: "domain", openid: "issuer" }[kind];
  const [id, secret] = kind === "microsoft" ? ["app", "value"] : ["id", "secret"];
  return { kind, [own]: $(`service-${own}`).value.trim(), client_id: $(`service-${id}`).value.trim(), client_secret: $(`service-${secret}`).value };
}

function showReturn() {
  for (const node of document.querySelectorAll(".service-return")) node.textContent = folk.returnAddress.replace("NAME", $("service-name").value.trim() || "…");
}

function suitService() {
  const kind = chosenKind("service-kind");
  for (const node of document.querySelectorAll("#service-form [data-kind]")) {
    const shown = node.dataset.kind.split(" ").includes(kind);
    node.hidden = !shown;
    for (const field of node.querySelectorAll("input, select")) field.disabled = !shown;
  }
  const [title, , name, label, note] = SERVICES[kind];
  if (!service) {
    const taken = (one) => folk.services.some((some) => some.name === one);
    let free = name;
    for (let i = 2; taken(free); i += 1) free = `${name}-${i}`; // such as a second company at Microsoft
    $("service-name").value = free;
    $("service-label").value = label;
  }
  $("service-issuer").required = true;
  $("service-name-label").hidden = Boolean(service) || kind !== "openid"; // where user names begin with it
  $("service-reads").disabled ||= Boolean(service?.directory); // it is removed as a whole
  $("service-kind-title").textContent = title;
  $("service-note").textContent = note;
  showReturn();
  suitReading();
}

/** Without the groups there is less to do at Microsoft, and another step to follow. */
function suitReading() {
  const kept = service && !(readsGroups() && !service.directory); // to read groups, the secret is needed here too
  for (const id of ["service-secret", "service-value"]) {
    $(id).required = !kept;
    $(id).placeholder = kept ? "Empty: it stays" : "";
  }
  for (const node of document.querySelectorAll("#service-form .with-directory")) node.hidden = !readsGroups();
}
$("service-reads").onchange = () => {
  suitReading();
  serviceFlow.redraw();
};

async function openService({ id }) {
  const here = shownPlace;
  const [found, one] = await Promise.all([loadPeople(), id === undefined ? null : api(`/api/sign-in-services/${encodeURIComponent(id)}`).catch((error) => {
    if (error.status !== 404) throw error;
  })]);
  if (here !== shownPlace) return false;
  folk = found;
  if (one === undefined) return say($("problem"), `There is no service called ${id}. It may have been removed.`), false;
  service = one;
  $("service-form").reset();
  $("service-title").textContent = one ? `Change ${one.label}` : "Connect a service";
  $("service-crumb").textContent = `› ${one ? one.label : "Connect"}`;
  $("service-reads").checked = !one || Boolean(one.directory);
  drawKinds("service-kind", SERVICES, one?.kind ?? "microsoft", suitService);
  $("service-away").hidden = !one;
  suitService();
  if (one) {
    for (const [name, value] of [["name", one.name], ["label", one.label], ["tenant", one.tenant], ["issuer", one.issuer], ["domain", one.domain], ["id", one.client_id], ["app", one.client_id],
      ["role", one.role ?? ""], ["ends", one.directory?.ends ?? ""]]) $(`service-${name}`).value = value;
    showReturn();
  }
  $("service-enter").checked = one?.directory?.enter ?? true;
  chosenGroups.clear();
  // Groups that were connected by hand, by their ID, go on as they are.
  for (const [key, name] of one?.directory ? one.directory.groups.map((group) => [group.id, group.name]) : (one?.kind === "microsoft" ? one.groups : []).map(({ theirs, ours }) => [theirs.toLowerCase(), ours])) chosenGroups.set(key, name);
  foundGroups = [];
  say($("service-more"), "");
  drawGroupsFound();
  $("service-groups").replaceChildren(...(one?.groups ?? []).map(drawMapped));
  say($("service-problem"), "");
  serviceFlow.start(!one);
  watch($("service-form"));
  if (one?.directory) searchGroups();
}
$("service-name").oninput = showReturn;
for (const node of document.querySelectorAll(".service-copy")) node.onclick = () => copy(node, node.parentElement.querySelector("code").textContent);

// Which groups of the company to use here

let foundGroups = [];
let searches = 0;

async function findGroups(text) {
  const mine = searches += 1;
  const { groups } = await api(serviceAt("find"), "POST", { ...connection(), find: text });
  if (mine !== searches) return;
  foundGroups = groups;
  $("service-more").className = "note";
  say($("service-more"), groups.length === 50 ? "These are the first 50. Type a part of the name to find others." : groups.length ? "" : "No group has a name like that.");
  drawGroupsFound();
}

async function searchGroups() {
  const here = shownPlace;
  try {
    await findGroups($("service-find").value.trim());
  } catch (error) {
    if (error.status === 401) return signedOut();
    if (here !== shownPlace) return;
    $("service-more").className = "bad";
    say($("service-more"), error.message);
  }
}
let typing;
$("service-find").oninput = () => {
  clearTimeout(typing);
  typing = setTimeout(searchGroups, 300);
};

/** Those that were ticked, and then the others that were found. */
function drawGroupsFound() {
  $("service-ticked").value = [...chosenGroups.keys()].sort().join(" ");
  const others = foundGroups.filter((one) => !chosenGroups.has(one.id));
  const rows = [...[...chosenGroups].map(([id, name]) => ({ id, name, about: "" })), ...others];
  $("service-found").replaceChildren(...rows.map(({ id, name, about }) => {
    const box = element("input");
    box.type = "checkbox";
    box.dataset.found = id;
    box.checked = chosenGroups.has(id);
    box.onchange = () => { // it stays where it is until the next search, so that nothing jumps
      if (box.checked) chosenGroups.set(id, name);
      else chosenGroups.delete(id);
      $("service-ticked").value = [...chosenGroups.keys()].sort().join(" ");
    };
    return element("label", "tick", box, ` ${name}`, ...(about ? [" ", element("span", "note", about)] : []));
  }));
}

function drawMapped({ theirs = "", ours = "" }) {
  const name = element("input");
  name.value = theirs;
  name.required = true;
  const choice = element("select", "", ...folk.groups.map((group) => new Option(group.path)));
  choice.value = ours;
  const row = element("li", "mapped", element("label", "", "Group there", name), element("label", "", "Group here", choice), button("Remove", "", () => row.remove()));
  return row;
}
$("service-add-group").onclick = () => {
  if (!folk.groups.length) return say($("service-problem"), "There is no group here yet. Add one under People first.");
  $("service-groups").append(drawMapped({ ours: folk.groups[0].path }));
  $("service-groups").lastElementChild.querySelector("input").focus();
};
$("service-form").onsubmit = async (event) => {
  event.preventDefault();
  if (!serviceFlow.done()) return;
  const reads = readsGroups();
  const dropped = reads ? (service?.directory?.groups ?? []).filter((group) => !chosenGroups.has(group.id)) : [];
  if (dropped.length) {
    const lost = agents.filter((agent) => dropped.some(({ path }) => mayAsk(agent, "access", path).length)).map((agent) => agent.name);
    if (!await confirmed(`Stop using ${inARow(dropped.map((group) => group.path))}?`, `${dropped.length === 1 ? "The group is" : "The groups are"} deleted here, with the access given to ${dropped.length === 1 ? "it" : "them"}${lost.length ? `, which is to ${inARow(lost)}` : ""}. Nothing changes at ${service.label}.`, "Stop using")) return;
  }
  serviceFlow.run(async () => {
    const name = $("service-name").value.trim();
    const given = { ...connection(), label: $("service-label").value.trim() };
    if (reads) Object.assign(given, { company_groups: [...chosenGroups.keys()], enter: $("service-enter").checked, ends: $("service-ends").value });
    else {
      given.role = $("service-role").value || null;
      if (given.kind !== "google") given.groups = [...$("service-groups").children].map((row) => ({ theirs: row.querySelector("input").value.trim(), ours: row.querySelector("select").value }));
    }
    const saved = await api(`/api/sign-in-services/${encodeURIComponent(name)}`, "PUT", given);
    go("#company-sign-in", { text: `Saved. ${service ? "" : `${saved.label} is on the sign-in page now. Try it in a private window: whether the return address is right shows only there.`}` });
  });
};
$("service-delete").onclick = async () => {
  const one = service;
  if (!await confirmed(`Remove ${one.label}?`, `People can no longer sign in with it, are signed out, and their API tokens are revoked. Their accounts stay, and need a password from you to be used.${one.directory ? " The groups from there stay with their access, but without those people." : ""}`, "Remove the service")) return;
  await attempt($("service-problem"), async () => {
    await api(`/api/sign-in-services/${encodeURIComponent(one.name)}`, "DELETE");
    go("#company-sign-in", { text: `${one.label} is removed.` });
  });
};

// --- settings, earlier versions and logs

const yes = (value) => (value ? "Yes" : "No");

async function refreshSettings(agent, arrived) {
  const d = agent.definition;
  $("edit-link").href = `#edit/${agent.id}`;
  $("settings-version").textContent = `Version ${agent.version}${agent.running_version ? `, running version ${agent.running_version}` : ""}`;
  facts($("settings"), [
    ["Name in addresses", agent.id],
    ["Searches", d.search !== "words" ? `${SEARCHES[d.search][0]}, with ${d.embedding_model || "the usual model"} of ${d.embedding_provider}` : "By words"],
    ...(d.search !== "words" ? [["Cuts pages into", CHUNKS[d.chunks][0]]] : []),
    ...(d.rerank_provider ? [
      ["Re-sorts results", `With ${d.rerank_model} of ${d.rerank_provider}`]] : []),
    ["Provider", d.provider], ["Model", d.model || "The provider's usual one"], ["Thinking", yes(d.think)],
    ["Reads scans with", d.vision_model || "No model"],
    ["Datasources", d.datasources.map((name) => (d.folders[name] ? `${name} (from ${d.folders[name]})` : name)).join(", ")],
    ["How it answers", d.meta_prompt || "No instructions of its own"],
    ["Other programs", d.protocols.map((name) => name.toUpperCase()).join(" and ") || "None"],
    ["Limits", `${me.desktop ? "" : `${d.memory_mb} MB of memory, ${plural(d.cpus, "CPU")}, `}${d.daily_tokens ? `${number(d.daily_tokens)} tokens in a day` : "any number of tokens"}`],
    ...(me.desktop ? [] : [["Search Monkey built", agent.built ? date(Date.parse(agent.built) / 1000) : "Chosen at its first start"]]),
    ["Created", `${date(agent.created_at)} by ${agent.created_by}`],
  ]);
  if (arrived) $("chunking-panel").hidden = true;
  await refreshChunking(agent);
  if (!arrived && $("versions").dataset.of === `${agent.id} ${agent.version}`) return;
  const { versions } = await api(`/api/agents/${agent.id}/versions`);
  $("versions").dataset.of = `${agent.id} ${agent.version}`;
  table($("versions"), ["When", "Version", "Who", "What changed", ""], versions.map((one, i) => [
    date(one.created_at), one.version, one.created_by, one.version === 1 ? "Created" : changed(versions[i + 1]?.definition, one.definition),
    one.version === agent.version ? "" : actions(button("Bring back", "", () => bringBack(agent, one)))]));
}

const RANK = (rank) => (rank ? `${rank}.` : "Not in 10");

/** What the monkey worked out for its documents. All of it comes from the monkey, and is shown as text. */
async function refreshChunking(agent) {
  const d = agent.definition;
  const shown = d.search !== "words" && d.chunks === "custom" && agent.state === "running" && !agent.not_yours.length; // it shows questions about the documents
  const found = shown && await api(`/agents/${agent.id}/api/chunking`).catch(() => null);
  $("chunking-panel").hidden = !found || found.chunks !== "custom";
  if ($("chunking-panel").hidden || view().id !== agent.id) return;
  const { design, requested, error } = found;
  const working = agent.report?.ingest?.status === "designing";
  $("design-again").disabled = working || requested;
  say($("chunking-problem"), error || "");
  paint($("chunking"), [design, working, requested], () => drawDesign(design, working || requested));
}

function drawDesign(design, working) {
  const lines = [];
  if (working) lines.push(element("p", "note", "It is being worked out now. Questions are answered meanwhile."));
  if (!design) return [...lines, element("p", "note", "Not worked out yet. It starts once documents have been read. Until then, pages are cut into passages.")];
  if (design.next) lines.push(element("p", "note", "The new way was chosen. It is used once all documents have been cut up that way."));
  const way = design.next || design.use;
  if (design.note) return [...lines, element("p", "", design.note), element("p", "note", `In use: ${way.recipe ? "the way from before" : CHUNKS[way.chunks][0].toLowerCase()}.`)];
  const { usual, custom, held_back: total } = design;
  lines.push(element("p", "", way.recipe ? custom.description : `${CHUNKS[way.chunks][0]}. No way of its own did better.`));
  if (way.recipe && custom.reason) lines.push(element("p", "note", `The model's reason: ${custom.reason}`));
  if (design.verdict === "maybe") lines.push(element("p", "note", "It did a little better, but that could be chance."));
  const scores = element("table");
  table(scores, [`Of ${total} questions it had not seen`, "Right page first", "In the first 5", "Pieces"],
    [["Its best own way", custom], [usual.name, usual]].map(([name, one]) => [name, one.first, one.in_five, number(one.pieces)]));
  const asked = element("table");
  table(asked, ["Question", "Its page", "Own way", usual.name], design.questions.filter((one) => one.held_back)
    .map((one) => [one.question, `${one.path}, p. ${one.page}`, RANK(one.custom_rank), RANK(one.usual_rank)]));
  return [...lines, scores,
    element("p", "note", `Worked out ${date(Date.parse(design.finished_at) / 1000)} from ${plural(design.pages, "page")} of ${plural(design.documents.length, "document")}. The model wrote the questions, so real ones may go differently.`),
    element("details", "", element("summary", "", "The questions"), asked)];
}

$("design-again").onclick = async () => {
  const { id } = view();
  const { name } = agents.find((one) => one.id === id);
  if (!await confirmed("Work it out again?", "The model reads samples of the documents of now. If it finds another way, all documents are embedded again.", "Work it out")) return;
  await attempt($("chunking-problem"), async () => { await api(`/agents/${id}/api/chunking`, "POST"); expectLearning({ id, name }, { was: await notify.mark("learning", { base: `/agents/${id}` }) }); await refresh(); });
};

const beginsLater = (agent) => (agent.wanted === "running" ? "This begins when you next restart the monkey." : "This begins when you next start the monkey.");

/** What to say before a change that has all documents embedded again, or null if this one does not.
    when: a sentence on when that begins. */
function embedsAgain(before, after, when) {
  if (before.search === "words" || after.search === "words") return null;
  const kind = (name) => providers.find((one) => one.name === name)?.kind ?? name; // the agent knows only the kind
  const model = before.embedding_model !== after.embedding_model || kind(before.embedding_provider) !== kind(after.embedding_provider);
  if (!model && before.chunks === after.chunks) return null;
  const what = model ? `The embedding model turns your documents into numbers, called embeddings, that the monkey searches. Those made with ${before.embedding_model} are deleted, and all documents are embedded again with ${after.embedding_model}.`
    : "The monkey searches numbers made from the pieces of your documents, called embeddings. Those it has are deleted, and all documents are cut up and embedded again.";
  return [model ? "Change the embedding model?" : "Change how pages are cut up?",
    `${what}\n\n${when} Until the first documents are done, the monkey cannot answer. A few hundred pages can take minutes, and thousands can take hours. A provider that charges for its models charges for this too.`];
}

async function bringBack(agent, { version, definition }) {
  const lines = differences(agent.definition, definition).filter(([name]) => !["access", "people"].includes(name));
  if (!lines.length) return say($("versions-problem"), `Version ${version} has the settings of now, apart from who may ask.`);
  const text = lines.map(([name, was, will]) => `${name}: ${was} → ${will}`).join("\n");
  ({ providers } = await api("/api/providers").catch(() => ({ providers: [] })));
  const warning = embedsAgain(agent.definition, definition, beginsLater(agent));
  if (!await confirmed(`Bring back version ${version}?`, warning ? `${text}\n\n${warning[1]}` : text, "Bring it back")) return;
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
const TEXTS = ["name", "description", "meta_prompt", "provider", "model", "vision_model", "embedding_provider", "embedding_model", "rerank_provider", "rerank_model"];
const NEW = {
  name: "", description: "", meta_prompt: "", datasources: ["documents"], folders: {}, provider: "ollama", model: "",
  context_tokens: null, requests_per_minute: null, think: false, protocols: ["mcp", "rest"], concurrent_questions: null,
  queue_size: 50, watch_minutes: 5, summaries: true, vision_model: "", access: {}, memory_mb: 1024, cpus: 2,
  daily_tokens: null, search: "words", embedding_provider: "ollama", embedding_model: "", chunks: "passages",
  rerank_provider: "", rerank_model: "",
};
const SEARCHES = {
  words: ["By words", "Finds the exact words of a question. Best for names, codes and numbers. Like: “What does invoice 4471 say?”"],
  meaning: ["By meaning", "Finds pages that say the same in other words. Best for policies and manuals. Like: “Can I work from home?”"],
  both: ["Words and meaning", "Does both at once, so it misses the least. Each search is a little slower."],
};
const CHUNKS = {
  passages: ["Passages", "About 1,200 characters each, a little of it shared with the next. A good start for most documents."],
  sentences: ["Whole sentences", "As long as passages, but never cut within a sentence. For policies, manuals and other running text."],
  pages: ["Whole pages", "One piece for each page, so the fewest calls to the embedding model. For slides and short pages. Can miss a detail on a full page."],
  custom: ["Made for your documents", "A model reads some of them, tries ways of its own and uses what finds the most. Until then, passages. Takes many calls to both models."],
};
const WHERE = {
  upload: ["I will upload them", "You add them right after these steps: PDF, Word, PowerPoint, web pages, Markdown or text."],
  connector: ["From a connector", "Collected from a website or a list of links, and kept up to date."],
  store: ["They are in a shared place", "The monkey reads a folder, a bucket or a service such as SharePoint, which an administrator set up."],
};
const agentFlow = guided($("agent-form"), "form", {
  steps: { name: ["Name", "part-name"], where: ["Documents", "part-where"], search: ["Search", "part-search"], check: ["Create", "part-check"] },
  tabs: { model: ["Answers", "part-model"], search: ["Search", "part-search", "part-finer"], name: ["Name", "part-name"], sources: ["Documents", "part-sources"], limits: ["Limits", "part-limits"] },
  finer: ["part-finer", "part-model", "part-limits"],
  // Where its documents are is changed from its Documents, and the rest under How it answers.
  skips: () => (!editing ? [] : view().tab === "sources" ? ["model", "search", "name", "limits"] : ["sources"]),
  hides: () => (chosenKind("f-search") !== "words" || $("f-rerank_provider").options.length > 1 ? [] : ["part-finer"]),
  checks: { where: () => [null, chosenKind("f-where") === "folder" && !wherefrom() ? "Choose a folder, or choose to upload." : chosenKind("f-where") === "connector" && !$("f-connector").value ? "There is no connector yet. Set one up first, or choose another place." : ""],
    search: () => [null, chosenKind("f-search") !== "words" && !$("f-embedding_provider").options.length
    ? "This way of searching needs an embedding model, and no provider here has one. Choose By words, or have an administrator add one under Model providers." : ""] },
  lines() {
    const from = folders.find((one) => one.name === wherefrom());
    const model = $("f-model").value;
    return [["Name", $("f-name").value.trim(), "name"],
      ["Documents", from ? placeName(from) : "You upload them next", "where"],
      ["Search", SEARCHES[chosenKind("f-search")][0], "search"],
      ["Model that answers", model ? `${model}, from ${$("f-provider").value}` : "Not chosen yet", () => agentFlow.openMore("f-provider")]];
  },
  yes: () => "Create monkey",
});
let editing = null; // the agent as it was when the form was opened, or null for a new one
let providers = [];
let folders = [];

const placeName = (one) => (one.service ? `${one.title}: ${one.name}` : `${KINDS[one.kind]}: ${one.title ?? one.name}`);
/** The store or connector that is chosen for a new monkey, or "" for uploads. */
const wherefrom = () => ({ folder: chosenFolders.f?.name, store: $("f-store").value, connector: $("f-connector").value })[chosenKind("f-where")] ?? "";

let draft = null; // a new monkey that was left to set up a connector: what was filled in

const draftFields = () => [...$("agent-form").querySelectorAll("input[id]:not([type=radio], [type=file]), textarea[id], select[id]")];
$("f-connector-note").querySelector("a").addEventListener("click", () => {
  if (editing) return; // a change is asked about, as always
  draft = { kinds: Object.fromEntries(["f-where", "f-search", "f-chunks"].map((id) => [id, chosenKind(id)])), folder: chosenFolders.f,
    values: Object.fromEntries(draftFields().map((field) => [field.id, field.type === "checkbox" ? field.checked : field.value])) };
  watched = null; // it is kept, so there is nothing to ask about
});

/** Fills in again what was there. connector: the one that was set up meanwhile, if any. */
function fillDraft(connector) {
  const { kinds, values, folder } = draft;
  draft = null;
  const put = () => {
    for (const field of draftFields()) {
      if (!(field.id in values)) continue;
      if (field.type === "checkbox") field.checked = values[field.id];
      else field.value = values[field.id];
    }
  };
  put(); // the providers first, since they say which models there are
  drawFinders("embedding", values["f-embedding_model"]);
  drawFinders("rerank", values["f-rerank_model"]);
  drawAnswerers(values["f-model"]);
  put();
  if (folder) chosenFolders.f = folder;
  for (const [id, kind] of Object.entries(kinds)) $(id).querySelector(`[value="${id === "f-where" && connector ? "connector" : kind}"]`).checked = true;
  if (connector) $("f-connector").value = connector;
  suitSearch();
  suitWhere();
  agentFlow.to("where");
}

async function openForm({ id, start, tab }) {
  $("f-folder-path").hidden = $("f-source-folder-path").hidden = Boolean(me.picks_folders);
  delete chosenFolders.f;
  $("f-folder-chosen").textContent = "";
  const here = shownPlace;
  [{ providers }, folders] = await Promise.all([api("/api/providers"), allPlaces()]);
  if (here !== shownPlace) return false;
  editing = id ? agents.find((agent) => agent.id === id) : null;
  if (id && !editing) return say($("problem"), "There is no such monkey."), false;
  const d = editing ? editing.definition : NEW;
  const sources = tab === "sources";
  $("form-title").textContent = sources ? "Places it reads" : editing ? "How it answers" : "New monkey";
  $("form-what").textContent = sources ? "Add a place with documents, or remove one that it should no longer read."
    : editing ? "The instructions, the AI model and the way it searches. Each tab holds one part of it, and Save keeps them all."
    : `Build a knowledge agent from your own documents, ${me.desktop ? "and ask it anything about them" : "for others to ask"}. Four short steps, and it is ready.`;
  $("save").hidden = !editing;
  $("save-restart").hidden = editing?.wanted !== "running";
  $("f-start").checked = true;
  $("cancel").href = sources ? `#agent/${id}/documents` : editing ? `#agent/${id}` : "#";
  $("form-now").hidden = !editing || sources;
  say($("form-problem"), "");
  $("f-provider").replaceChildren(...providers.map((one) => new Option(one.name)));
  const finders = providers.filter((one) => one.embedding_models.length);
  $("f-embedding_provider").replaceChildren(...finders.map((one) => new Option(one.name)));
  $("f-rerank_provider").replaceChildren(new Option("None", ""), ...providers.filter((one) => one.rerank_models.length).map((one) => new Option(one.name)));
  for (const name of [...TEXTS, ...NUMBERS]) $(`f-${name}`).value = d[name] ?? "";
  if (!$("f-embedding_provider").value) $("f-embedding_provider").selectedIndex = 0;
  drawFinders("embedding", d.embedding_model);
  drawFinders("rerank", d.rerank_model);
  drawKinds("f-search", SEARCHES, d.search, suitSearch);
  drawKinds("f-chunks", CHUNKS, d.chunks);
  suitSearch();
  if (!editing && (freshProvider || me.setup.provider)) $("f-provider").value = freshProvider || me.setup.provider;
  if (!editing && !$("f-provider").value) $("f-provider").selectedIndex = 0;
  $("f-think").checked = d.think;
  $("f-read-pictures").checked = Boolean(d.vision_model);
  suitPictures();
  $("f-summaries").checked = d.summaries;
  $("f-rest").checked = d.protocols.includes("rest");
  $("f-mcp").checked = d.protocols.includes("mcp");
  $("f-sources").replaceChildren(...d.datasources.map((name) => drawSourceRow(name, d.folders[name])));
  const [collected, others] = [true, false].map((of) => folders.filter((one) => (one.kind === "connector") === of));
  const stores = me.desktop ? others.filter((one) => one.kind !== "folder") : others; // its own folders are chosen afresh
  const given = [[collected, "connector"], [stores, "store"]].find(([ones]) => ones.some((one) => one.name === start))?.[1];
  drawKinds("f-where", me.desktop ? WHERE_HERE : WHERE, given ?? "upload", suitWhere);
  $("f-where").querySelector("[value=store]").disabled = !stores.length;
  $("f-store").replaceChildren(...stores.map((one) => new Option(placeName(one), one.name)));
  $("f-connector").replaceChildren(...collected.map((one) => new Option(one.title, one.name)));
  if (given) $(`f-${given}`).value = start;
  $("f-no-stores").hidden = stores.length > 0;
  $("f-no-stores").replaceChildren(me.desktop ? "No service is added yet. " : "No shared place is set up yet. ",
    ...(atLeast("admin") ? ["To use one, add it under ", link("Document stores", "#add-store", "", ""), " first."] : ["An administrator can add one under Document stores."]));
  if (!editing) suitWhere();
  drawAnswerers(d.model);
  agentFlow.start(!editing);
  if (editing && tab) agentFlow.to(tab);
  watch($("agent-form"));
  if (draft && !editing) return void fillDraft(collected.some((one) => one.name === start) ? start : "");
  return editing ? undefined : $("f-name");
}

function suitWhere() {
  const kind = chosenKind("f-where");
  $("f-store-label").hidden = kind !== "store";
  $("f-folder").hidden = kind !== "folder";
  $("f-connector-label").hidden = kind !== "connector" || !$("f-connector").options.length;
  $("f-connector-note").hidden = kind !== "connector";
  const from = kind === "store" && folders.find((one) => one.name === $("f-store").value);
  $("f-store-note").hidden = !from?.service;
  if (from?.service) $("f-store-note").textContent = `It reads all of ${from.where}. Everyone who may ask this monkey can get answers from all of that, also people who may not open it themselves.`;
  $("f-sources").replaceChildren(drawSourceRow("documents", wherefrom())); // what is sent
}
$("f-store").onchange = $("f-connector").onchange = suitWhere;

// --- a folder of this computer, for the app

const WHERE_HERE = {
  upload: WHERE.upload,
  folder: ["A folder on this computer", "The monkey reads the files where they are, and picks up new and changed ones by itself. Nothing is copied or changed."],
  connector: WHERE.connector,
  store: ["From a service", "Such as SharePoint or Google Drive, once you have added it under Document stores."],
};
const chosenFolders = {}; // of the two forms that choose one: { name, path }

function tellFolder(form, name) {
  const found = chosenFolders[form]?.name === name ? chosenFolders[form] : folders.find((one) => one.name === name);
  $(`${form}-folder-chosen`).textContent = found ? found.path ?? found.where : "";
}
/** Asks for a folder, with the computer's own window where it has one, and remembers what was chosen. */
function wireFolder(form, chosen) {
  $(`${form}-folder-choose`).onclick = () => attempt($(form === "welcome" ? "welcome-problem" : "form-problem"), async () => {
    const path = me.picks_folders ? undefined : $(`${form}-folder-path`).value.trim();
    if (path === "") return;
    const found = await api("/api/this-folder", "POST", path ? { path } : {});
    if (!found.name) return;
    chosenFolders[form] = found;
    chosen(found);
    tellFolder(form, found.name);
  }, me.picks_folders ? { title: "Choose a folder", text: "Your computer has opened a window for that. If you do not see it, it may be behind this one." } : undefined);
}
/** Makes a folder that was just chosen one of the places that a datasource can be. */
function knowFolder({ name, path }) {
  if (folders.some((one) => one.name === name)) return;
  folders.push({ name, kind: "folder", title: path, where: path, path });
  for (const from of $("f-sources").querySelectorAll("select")) from.append(new Option(placeName(folders.at(-1)), name));
}
wireFolder("f", (found) => {
  knowFolder(found);
  suitWhere();
});
wireFolder("f-source", (found) => { // when a monkey is changed
  knowFolder(found);
  addSource(found);
});
/** A folder is read beside what the monkey reads already, never instead of it: in the row just added for it, or in one of its own. */
function addSource({ name: place, path }) {
  const rows = [...$("f-sources").children];
  if (rows.some((row) => row.querySelector("select").value === place)) return;
  const taken = new Set([...rows.map((row) => row.querySelector("input").value.trim()), ...editing.definition.datasources]);
  const base = path.split(/[\\/]/).filter(Boolean).at(-1)?.toLowerCase().replace(/[^a-z0-9]+/g, "-").slice(0, 44).replace(/^-+|-+$/g, "") || "folder";
  let name = base;
  for (let number = 2; taken.has(name); number++) name = `${base}-${number}`;
  const added = rows.find((row) => !row.querySelector("input").dataset.before && !row.querySelector("select").value);
  if (!added) return void $("f-sources").append(drawSourceRow(name, place));
  added.querySelector("input").value ||= name;
  added.querySelector("select").value = place;
}
wireFolder("welcome", () => { firstFiles = []; drawFiles(); }); // those in the folder take their place

/** The answering models of the chosen provider, and the one that the monkey has, if its list has it no more. */
function drawAnswerers(chosen = "") {
  const from = $("f-provider").value;
  const offered = providers.find((one) => one.name === from)?.answer_models ?? [];
  const models = chosen && !offered.includes(chosen) ? [...offered, chosen] : offered;
  $("f-model").replaceChildren(...models.map((name) => new Option(name)));
  if (chosen) $("f-model").value = chosen;
  $("f-model-note").textContent = models.length ? `Another one can be added by an administrator, under Model providers › ${from}.`
    : `${from} has no answering models in its list yet. An administrator can add some under Model providers › ${from}.`;
  agentFlow.redraw();
}
$("f-provider").onchange = () => drawAnswerers();

// It reads scans well, and charts of lines or of several series of bars. It is small enough for a machine without a graphics card.
const READER = "hf.co/PaddlePaddle/PaddleOCR-VL-1.8-GGUF";
function suitPictures() {
  const on = $("f-read-pictures").checked;
  $("f-vision_model-label").hidden = !on;
  $("f-pictures-note").textContent = on
    ? `Ollama needs the model first, about 2 GB: ollama pull ${$("f-vision_model").value}. Check numbers read from charts against the page.`
    : "Without this, text in scanned pages and values in charts cannot be found.";
}
$("f-read-pictures").onchange = () => { $("f-vision_model").value = $("f-read-pictures").checked ? READER : ""; suitPictures(); };
$("f-vision_model").oninput = () => suitPictures();

function suitSearch() {
  const byMeaning = chosenKind("f-search") !== "words";
  $("f-meaning-finer").hidden = !byMeaning;
  $("f-embedding_provider").required = byMeaning; // empty if no provider has such models
  const finder = providers.find((one) => one.name === $("f-embedding_provider").value);
  const model = $("f-embedding_model").value;
  $("f-embedding-note").textContent = !byMeaning ? "Needs nothing else."
    : !finder ? "No provider here has embedding models. An administrator can add some under Model providers."
    : finder.kind === "ollama" ? `Ollama runs ${model}. If it does not have it yet, you can download it from the monkey's page. Your documents stay on that machine.`
      : `The text of your documents is sent to ${finder.name}.`;
  $("f-search-change").hidden = !editing || !byMeaning;
  agentFlow.redraw();
  const sorter = $("f-rerank_provider").value;
  $("f-rerank_model-label").hidden = !sorter;
  $("f-rerank-note").textContent = sorter ? `The question and the text of the pages it found are sent to ${sorter}.`
    : $("f-rerank_provider").options.length > 1 ? ""
      : "No provider here has reranking models. An administrator can add Cohere, or a server of your own, under Model providers. Ollama has none.";
}
/** The models of the chosen provider; what is embedding or rerank. */
function drawFinders(what, chosen = "") {
  const models = providers.find((one) => one.name === $(`f-${what}_provider`).value)?.[`${what}_models`] ?? [];
  $(`f-${what}_model`).replaceChildren(...models.map((name) => new Option(name)));
  if (models.includes(chosen)) $(`f-${what}_model`).value = chosen;
}
for (const what of ["embedding", "rerank"]) $(`f-${what}_provider`).onchange = () => { drawFinders(what); suitSearch(); };
$("f-embedding_model").onchange = suitSearch;

function drawSourceRow(name, folder) {
  const row = element("li", "source");
  const field = element("input");
  field.value = name;
  field.required = true;
  field.maxLength = 48;
  field.pattern = "[a-z0-9]([a-z0-9\\-]*[a-z0-9])?";
  field.title = "Small letters, digits and dashes";
  field.dataset.before = name;
  const from = element("select", "", new Option("Uploaded here", ""), ...folders.map((one) => new Option(placeName(one), one.name)),
    ...(folder && !folders.some((one) => one.name === folder) ? [new Option(`${folder} (not shared with you)`, folder)] : []));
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
  data.search = chosenKind("f-search");
  data.chunks = chosenKind("f-chunks");
  data.embedding_provider ||= "ollama"; // it is not used by words, and none may be there to choose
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

/** Whether it reads other places than before. A monkey that runs is then restarted, or it would go on reading the old ones. */
const movesDocuments = (before, after) => !same(before.datasources, after.datasources)
  || !same(...[before, after].map(({ folders: from }) => Object.entries(from).map((one) => one.join("=")).sort()));

async function save(restart) {
  const warning = editing && embedsAgain(editing.definition, formData(), restart ? "This begins at once." : beginsLater(editing));
  if (warning && !await confirmed(...warning, restart ? "Delete, save and restart" : "Delete and save")) return;
  const name = $("f-name").value.trim();
  await agentFlow.run(async ({ tell }) => {
    if (editing) {
      const data = formData();
      const sources = view().tab === "sources";
      const saved = await api(`/api/agents/${editing.id}`, "PUT", { ...data, version: editing.version });
      let waits = saved.restart_needed;
      if (restart || (editing.wanted === "running" && movesDocuments(editing.definition, data))) {
        await api(`/api/agents/${editing.id}/restart`, "POST");
        expectLearning({ id: editing.id, name }, { start: true });
        waits = false;
      }
      go(sources ? `#agent/${editing.id}/documents` : `#edit/${editing.id}`, { text: waits ? "Saved. Restart the monkey to use the changes." : "Saved." });
    } else {
      const made = await api("/api/agents", "POST", formData());
      const start = $("f-start").checked;
      let problem = null;
      if (start) {
        tell({ at: 1 });
        await api(`/api/agents/${made.id}/start`, "POST").then(() => expectLearning({ id: made.id, name }, { start: true }))
          .catch((error) => { problem = { text: error.message, bad: true }; });
      }
      go(`#agent/${made.id}/documents`, problem);
    }
  }, editing ? { title: `Saving ${name}`, text: restart ? "It restarts after that." : "" }
    : { title: `Making ${name}`, steps: ["Make the monkey", ...($("f-start").checked ? ["Start it"] : [])] });
}
$("agent-form").onsubmit = (event) => {
  event.preventDefault();
  if (agentFlow.done()) save(false);
};
$("save").onclick = () => { if (agentFlow.right()) save(false); };
$("save-restart").onclick = () => { if (agentFlow.right()) save(true); };
$("f-model").onchange = agentFlow.redraw;

// --- add-ons: services that monkeys look things up in

let addOns = []; // those that an administrator turned on. Administrators get all there are
let addOn = null; // the one that is open
const addOnTitle = (name) => addOns.find((one) => one.name === name)?.title ?? name;
const addOnAt = (name, what = "") => `/api/add-ons/${encodeURIComponent(name)}${what}`;
const WANTS = { account: "Needs an account there", key: "Needs a key from there", none: "No account needed" };

function addOnLogo({ logo, title }) {
  if (logo) return logoOf({ kind: logo, title });
  const node = element("span", "logo", title.slice(0, 1));
  node.setAttribute("aria-hidden", "true");
  return node;
}

/** A tick with a title and a line on what it means. */
function choice({ value, title, note, on, off = false }) {
  const box = element("input");
  Object.assign(box, { type: "checkbox", value, checked: on, disabled: off });
  return element("label", "choice", box, element("span", "", element("strong", "", title), element("span", "note", note)));
}

async function openAddOns() {
  const found = await api("/api/add-ons");
  addOns = found.add_ons;
  $("addons-address").hidden = found.can_sign_in;
  const on = addOns.filter((one) => one.on);
  $("addons-on").hidden = !on.length;
  drawRows($("addon-list"), ["Name", "What monkeys look up", "State", "Used by"], on.map((one) => ({ key: one.name, href: `#addons/${one.name}`,
    cells: [one.title, one.text, element("span", `state ${one.problem ? "bad" : "good"}`, one.problem ? "Needs attention" : "On"), monkeys(one.used_by.length)] })));
  $("addon-find").value = "";
  drawAddOns();
}

/** What can still be turned on, or what of it fits the words typed. */
function drawAddOns() {
  const words = $("addon-find").value.toLowerCase().split(/\s+/).filter(Boolean);
  const left = addOns.filter((one) => !one.on && words.every((word) => `${one.title} ${one.text} ${one.kind}`.toLowerCase().includes(word)));
  $("addon-cards").replaceChildren(...[...new Set(left.map((one) => one.kind))].flatMap((kind) => [element("h3", "", kind),
    element("div", "addons", ...left.filter((one) => one.kind === kind).map((one) => {
      const act = button("Turn on", "", () => offerAddOn(one));
      act.setAttribute("aria-label", `Turn on ${one.title}`);
      return element("article", "addon", element("h4", "", addOnLogo(one), one.title), element("p", "", one.text),
        element("div", "", element("span", "note", WANTS[one.need]), act));
    }))]));
  $("addon-none").hidden = left.length > 0 || !words.length;
}
$("addon-find").oninput = drawAddOns;

/** Asks before an add-on is turned on, and for its key. Also to replace the key or the account of one that is on. */
function offerAddOn(one) {
  const { title, need, on } = one;
  $("addon-window-title").textContent = on ? (need === "key" ? `Enter another key for ${title}` : `Sign in to ${title} again`) : `Turn on ${title}`;
  $("addon-window-text").textContent = on ? "What monkeys may look up there stays as it is." : `${one.text} Once it is on, you can choose it in any monkey.`;
  facts($("addon-window-facts"), [
    ["Who runs it", one.site],
    ["What monkeys can do", "Look things up. They cannot add, change or delete anything there."],
    ["What leaves here", `The words a monkey searches for, which can come from a question or a document. They go to ${title}.`],
    ...(need === "none" ? [] : [["Who sees what", `Everyone who can ask a monkey with this add-on can get answers from all that the ${need} sees. Use one that sees only what they may see.`]]),
  ]);
  $("addon-window-key").hidden = need !== "key";
  $("addon-key-label").textContent = `Your key from ${title}`;
  $("addon-key").value = "";
  $("addon-key").required = need === "key";
  $("addon-key-help").href = one.key_help || "";
  $("addon-window-untried").textContent = one.tried || on ? "" : `Nobody has tried ${title} with Search Monkey yet, so try a question with it before others use it.`;
  $("addon-yes").textContent = need === "account" ? `Sign in to ${title}` : on ? "Save key" : "Turn on";
  say($("addon-window-problem"), "");
  $("addon-on").onsubmit = async (event) => {
    event.preventDefault();
    await attempt($("addon-window-problem"), async () => {
      if (need === "account") return void location.assign((await api(addOnAt(one.name, "/sign-in"), "POST")).go);
      await api(addOnAt(one.name), "PUT", need === "key" ? { key: $("addon-key").value.trim() } : {});
      $("addon-window").close();
      go(`#addons/${one.name}`, { text: on ? "The new key works." : `${title} is on. To use it, open a monkey, and choose Add-ons in its menu.`, key: one.name });
    }, { title: `Connecting to ${title}`, text: need === "account" ? `The page of ${title} opens next. Say there that Search Monkey may look things up.` : "Search Monkey asks it what monkeys can look up there." });
  };
  $("addon-window").showModal();
}
$("addon-no").onclick = () => $("addon-window").close();

async function openAddOn({ id }) {
  ({ add_ons: addOns } = await api("/api/add-ons"));
  addOn = addOns.find((one) => one.name === id && one.on);
  if (!addOn) return say($("problem"), "This add-on is not on."), false;
  const { title, need, tools, used_by: users } = addOn;
  $("addon-crumb").textContent = `› ${title}`;
  $("addon-title").textContent = title;
  say($("addon-problem"), addOn.problem);
  $("addon-again").hidden = need === "none";
  $("addon-again").textContent = need === "key" ? "Enter another key" : "Sign in again";
  facts($("addon-facts"), [["Run by", addOn.site], ["Used by", inARow(users.map((one) => one.name)) || "No monkey yet. Open a monkey, and choose Add-ons in its menu."],
    ["Last used", addOn.used_at ? date(addOn.used_at) : "Never"], ["Turned on by", addOn.added_by]]);
  const says = { yes: "Changes things there, so monkeys cannot use it. ", unsaid: `${title} does not say whether this changes anything there. Tick it only if you are sure that it does not. `, no: "" };
  $("addon-tools").replaceChildren(...["no", "unsaid", "yes"].flatMap((kind) => tools.filter((tool) => tool.changes === kind))
    .map((tool) => choice({ value: tool.name, title: tool.title, note: `${says[tool.changes]}${tool.about.split(/(?<=[.!?:])\s/)[0].slice(0, 200)}`, on: tool.on, off: tool.changes === "yes" })));
  watch($("addon-form"));
}
$("addon-again").onclick = () => offerAddOn(addOn);
$("addon-look").onclick = () => attempt($("addon-problem"), async () => {
  const before = addOn.tools.map((tool) => tool.name);
  const found = await api(addOnAt(addOn.name), "PUT", {});
  const fresh = found.tools.filter((tool) => !before.includes(tool.name)).length;
  go(location.hash, { text: fresh ? `Found ${plural(fresh, "new thing")}. Tick what monkeys may use.` : "Nothing is new." });
}, { title: `Asking ${addOn.title}`, text: "Search Monkey asks it what monkeys can look up there." });
$("addon-form").onsubmit = (event) => {
  event.preventDefault();
  attempt($("addon-problem"), async () => {
    await api(addOnAt(addOn.name), "PUT", { tools: ticked($("addon-tools")) });
    go(location.hash, { text: "Saved. It counts from the next question on." });
  });
};
$("addon-off").onclick = async () => {
  const { name, title, used_by: users } = addOn;
  const who = users.length ? `${inARow(users.map((one) => one.name))} can no longer look anything up there. ` : "";
  if (!await confirmed(`Turn off ${title}?`, `${who}The key or sign-in is deleted here. Monkeys that have it chosen use it again if you turn it on again.`, "Turn off")) return;
  await attempt($("addon-problem"), async () => {
    await api(addOnAt(name), "DELETE");
    go("#addons", { text: `${title} is off.` }, true);
  }, { title: `Turning off ${title}` });
};

/** The add-ons of one monkey. One that was turned off for all stays ticked, and can be taken out. */
function openUse(agent) {
  opened = agent;
  const chosen = agent.definition.add_ons;
  const offered = addOns.filter((one) => one.on || chosen.includes(one.name));
  const gone = chosen.filter((name) => !offered.some((one) => one.name === name));
  say($("use-problem"), "");
  $("use-old").hidden = !agent.newer;
  $("use-list").replaceChildren(...offered.map((one) => choice({ value: one.name, title: one.title, note: `${one.on ? "" : "Turned off by an administrator. "}${one.text}`, on: chosen.includes(one.name) })),
    ...gone.map((name) => choice({ value: name, title: name, note: "Turned off by an administrator.", on: true })),
    ...(offered.length + gone.length ? [] : [element("p", "empty", "No add-on is turned on yet.")]));
  $("use-save").hidden = !offered.length && !gone.length;
  $("use-more").replaceChildren(...(atLeast("admin") ? ["Turn it on under ", link("Add-ons", "#addons", "", ""), " first."] : ["An administrator can turn on more."]));
  tellUse();
  watch($("tab-addons"));
}
function tellUse() {
  const own = ticked($("use-list")).filter((name) => ["account", "key"].includes(addOns.find((one) => one.name === name)?.need)).map(addOnTitle);
  $("use-who").hidden = !own.length;
  $("use-who").textContent = `Everyone who can ask this monkey can get answers from what the account in ${inARow(own)} sees.`;
}
$("use-list").onchange = tellUse;
$("tab-addons").onsubmit = (event) => {
  event.preventDefault();
  attempt($("use-problem"), async () => {
    await api(`/api/agents/${opened.id}`, "PUT", { add_ons: ticked($("use-list")), version: opened.version });
    go(`#agent/${opened.id}/addons`, { text: "The add-ons are saved. They count from the next question on." });
  });
};

// --- providers and document stores

const actions = (...nodes) => element("div", "actions", ...nodes);

/** Which monkeys use a provider or a store, on its own page. Drawn again as their state changes. */
function drawUsers(node, heads, rows) {
  partCounts.monkeys = new Set(rows.map(({ id }) => id)).size;
  const seen = rows.map((one) => ({ ...one, state: agents.find((agent) => agent.id === one.id)?.state }));
  paint(node, seen, () => {
    if (!seen.length) return [element("p", "empty", "No monkey uses it.")];
    const list = element("table", "list");
    drawRows(list, ["Monkey", ...heads, "State"], seen.map(({ id, name, cells, state }) => ({
      href: `#agent/${id}`, cells: [name, ...cells, state ? stateText({ state }) : ""] })));
    return [element("p", "note what", "The monkeys that would be affected by a change here."), list];
  });
}

const monkeys = (count) => (count ? plural(count, "monkey") : element("span", "note", "No monkeys"));

const PROVIDER_KINDS = { ollama: "Ollama", gemini: "Google Gemini", openai: "Another service", anthropic: "Claude", cohere: "Cohere" };
const NO_LIMIT = "It answered our test question. Your monkeys can use it now.";
const MONEY = (who, yours) => ["plain", `You pay ${who} for what you use`, `You put money on your account first, and each answer takes a little of it.${yours ? ` A ${yours} subscription does not include this.` : ""}`];
const OWN_KEY = (who) => `${who} shows it only once, so copy it before you close the window.`;
/** Who can run the models. group: where it stands on the page. about and badge: what people read before they pick. address: for those that speak
    OpenAI's language; hosts: how their providers are known again. todo: what to do there, step by step, in the order of the page: title, text, press (a button to look
    for), link and beware. The last step asks for the key, with its own text. notice: what it costs. warning: what it must not be used for.
    lost: what to do if the page looks different. Nobody here has walked through all of these, so lost says what to look for. */
const VENDORS = {
  ollama: { kind: "ollama", title: "Ollama", group: "own", badge: ["Free", "good"] },
  gemini: {
    kind: "gemini", title: "Google Gemini", short: "Gemini", group: "free", badge: ["Free to start", "good"], about: "Some models are free. You need a Google account, and no payment card.",
    heading: "Get a free key from Google", what: "Google's AI", minutes: "two",
    notice: ["good", "Some models are free", "Google lets you use models such as Gemini 3.8 Flash at no cost, up to a limit. That is enough to try out a monkey. No payment card is needed."],
    todo: [{ title: "Open Google AI Studio", link: ["Open Google AI Studio", "https://aistudio.google.com/apikey"], text: "Sign in with a Google account, such as the one you use for Gmail. You must be 18 or older. The first time, Google asks you to accept its terms." },
      { title: "Create the key", press: "Create API key", text: "Press it. If it asks for a project, take the one it offers. If there is a key in the list already, you can use that one." }],
    warning: ["Not for private documents", "On the free plan, Google may use what you send to improve its products, and people there may read it. For private documents use Ollama, or turn on payment at Google."],
    lost: "No button to create a key? A work or school account may not be allowed to. Use a personal Google account, or ask the person who looks after your accounts.",
    limit: "If you reach the free limit",
  },
  cohere: {
    kind: "cohere", title: "Cohere", group: "free", badge: ["Free to try", "good"], about: "A free key for trying things out. Not for business use.",
    heading: "Get a free key from Cohere", what: "Cohere's AI", minutes: "two",
    notice: ["good", "Free to try", "Every new account gets a free trial key: 1,000 requests a month, and up to 20 a minute for answers. One question to a monkey can take several. No payment card is needed."],
    todo: [{ title: "Open Cohere, and sign up", link: ["Open Cohere", "https://dashboard.cohere.com/api-keys"], text: "Sign up with Google, GitHub or your email address." },
      { title: "Find your key", press: "API Keys", text: "It is in the menu on the left. A key marked Trial is there already, so you need not make one." }],
    last: "Copy the trial key, and paste it here",
    warning: ["Only for trying out", "Cohere does not allow a trial key for business use. For that, ask for a production key on the same page, which you pay for, and paste it here instead."],
    lost: "The button beside the key copies it. If you see no key, press the button to make a new trial key.", limit: "If you reach the free limit",
  },
  claude: {
    kind: "anthropic", title: "Claude", group: "paid", badge: ["Paid"], about: "By Anthropic.", heading: "Get a key for Claude", what: "Claude", minutes: "five",
    notice: MONEY("Anthropic", "Claude"),
    todo: [{ title: "Open the Claude Console", link: ["Open the Claude Console", "https://platform.claude.com"], text: "Sign up with your email address or Google account. This is another page than the Claude chat." },
      { title: "Put some money on the account", press: "Add funds", text: "Enter a payment card. You can also set the most it may cost in a month, which we suggest." },
      { title: "Create the key", press: "Get API key", text: "If it asks where you will use it, pick Somewhere else. Name it Search Monkey.", beware: ["Look at the line Expires", "It may say 30 days. Your monkeys stop answering on that day, so pick a later one."] }],
    once: "Claude shows it only once, so copy it before you press Done.",
    lost: "Anthropic may have moved a button since we wrote this. Look for API keys in the menu, and for Billing to add money.",
  },
  openai: {
    kind: "openai", hosts: ["api.openai.com"], title: "OpenAI", group: "paid", badge: ["Paid"], about: "The company behind ChatGPT.", heading: "Get a key from OpenAI", what: "OpenAI's models", minutes: "five",
    notice: MONEY("OpenAI", "ChatGPT"),
    todo: [{ title: "Open the OpenAI platform", link: ["Open the OpenAI platform", "https://platform.openai.com"], text: "Sign up, or sign in with the account you use for ChatGPT." },
      { title: "Put some money on the account", press: "Add credits", text: "Enter a payment card. It takes at least 5 US dollars. You can also set the most it may cost in a month, which we suggest." },
      { title: "Create the key", press: "API Keys", text: "It is in the menu on the left. Then press Create new secret key, and name it Search Monkey.", beware: ["Look at the line Expiration", "Your monkeys stop answering on that day, so pick a late one."] }],
    once: OWN_KEY("OpenAI"), lost: "OpenAI may have moved a button since we wrote this. Look for API keys in the menu, and for Billing to add money.",
  },
  mistral: {
    kind: "openai", address: "https://api.mistral.ai/v1", hosts: ["api.mistral.ai"], title: "Mistral", group: "more", badge: ["Free to try", "good"], about: "A company in France. Free to try, with a phone number.",
    heading: "Get a key from Mistral", what: "Mistral's AI", minutes: "three",
    notice: ["good", "Free to try", "Mistral has a free plan called Experiment, with a limit. You need a phone number, and no payment card."],
    todo: [{ title: "Open Mistral's page, and sign up", link: ["Open Mistral", "https://console.mistral.ai"], text: "If it asks for a plan, pick Experiment, which is free. Mistral sends a code to your phone." },
      { title: "Create the key", press: "API Keys", text: "It is in the menu. Then press New key, and name it Search Monkey.", beware: ["Look at the line Expiration", "Your monkeys stop answering on that day, so pick a late one."] }],
    once: OWN_KEY("Mistral"), warning: ["Not for private documents", "On the free plan, Mistral may use what you send to train its models. For private documents use Ollama, or a paid plan."],
    lost: "Mistral may have moved a button since we wrote this. Look for API keys in the menu, and for Subscription to pick the free plan.", limit: "If you reach the free limit",
  },
  openrouter: {
    kind: "openai", address: "https://openrouter.ai/api/v1", hosts: ["openrouter.ai"], title: "OpenRouter", group: "more", badge: ["Free to try", "good"], about: "One key for the models of many companies. Some are free, for a few questions a day.",
    heading: "Get a key from OpenRouter", what: "the models of many companies", minutes: "two",
    notice: ["good", "Some models are free", "You get 50 free requests a day, and one question to a monkey can take several. We begin with its free models. With money on your account you can add others later."],
    todo: [{ title: "Open OpenRouter, and sign up", link: ["Open OpenRouter", "https://openrouter.ai"], text: "Sign up with Google, GitHub or your email address." },
      { title: "Create the key", press: "Keys", text: "It is in the menu of your account. Then make a new key, and name it Search Monkey." }],
    once: OWN_KEY("OpenRouter"), warning: ["Not for private documents", "OpenRouter passes on what you send to other companies, and some that run free models keep it and may train on it."],
    lost: "OpenRouter may have moved a button since we wrote this. Look for Keys in the settings of your account.", limit: "If you reach the free limit",
  },
  deepseek: {
    kind: "openai", address: "https://api.deepseek.com", hosts: ["api.deepseek.com"], title: "DeepSeek", group: "more", badge: ["Paid"], about: "A company in China.",
    heading: "Get a key from DeepSeek", what: "DeepSeek's AI", minutes: "five", notice: MONEY("DeepSeek"),
    todo: [{ title: "Open the DeepSeek platform", link: ["Open the DeepSeek platform", "https://platform.deepseek.com/api_keys"], text: "Sign up, or sign in." },
      { title: "Put some money on the account", press: "Top up", text: "It is in the menu." }, { title: "Create the key", press: "API keys", text: "Then make a new key, and name it Search Monkey." }],
    once: OWN_KEY("DeepSeek"), lost: "DeepSeek may have moved a button since we wrote this. Look for API keys in the menu, and for Billing or Top up to add money.",
  },
  grok: {
    kind: "openai", address: "https://api.grok.com/v1", hosts: ["api.grok.com", "api.x.ai"], title: "Grok", group: "more", badge: ["Paid"], about: "By xAI.",
    heading: "Get a key for Grok", what: "Grok", minutes: "five", notice: MONEY("xAI"),
    todo: [{ title: "Open the xAI console", link: ["Open the xAI console", "https://console.x.ai"], text: "Sign up, or sign in." },
      { title: "Put some money on the account", press: "Billing", text: "It is in the menu. Add a payment card, and buy credits." }, { title: "Create the key", press: "API Keys", text: "Then make a new key, and name it Search Monkey." }],
    once: OWN_KEY("xAI"), lost: "xAI may have moved a button since we wrote this. Look for API Keys in the menu, and for Billing to add money.",
  },
  azure: {
    kind: "openai", hosts: [".openai.azure.com", ".services.ai.azure.com"], title: "Azure OpenAI", group: "more", badge: ["Paid"], about: "OpenAI's models in your company's Microsoft account. Ask your IT team for the key.",
    heading: "Connect Azure OpenAI", intro: "Your IT team set this up in your company's Microsoft account. Ask them for the three things below.", pays: true,
    asks: ["address", "model"], where: ["Address", "https://our-company.openai.azure.com", "Microsoft calls it the endpoint."], model: "Microsoft calls it the deployment name.",
    lost: "The IT team finds these in the Azure portal, on the page of the Azure OpenAI resource, under Keys and Endpoint. The model is under Deployments.",
  },
  other: {
    kind: "openai", title: "Something else", group: "more", about: "Another company, or a server of your own. You need its address.",
    heading: "Connect something else", intro: "For a company that is not in our list, or a model server of your own. It must work like OpenAI's, which most do. Its help pages call this OpenAI-compatible.",
    asks: ["name", "address"], where: ["Its address", "https://api.example.com/v1", "Its help pages call it the base URL. It often ends in /v1."],
  },
};
for (const [id, one] of Object.entries(VENDORS)) one.id = id;
const SHELVES = {
  own: ["On your own computer", "Free, and your documents never leave it. Answers take longer."],
  free: ["Online, with a free plan", "Quick to start. You get a key from the company, and we show you how. Your questions, and the pages it reads, are sent to it."],
  paid: ["Online, paid", "You pay the company for what you use. You need a payment card. Your questions, and the pages it reads, are sent to it."],
};
let provider = null; // whose page is open; null for a new one
let vendor = null; // who was picked for a new one
let allProviders = [];
let ownChoice = null; // the provider and model for Search Monkey's own work, if someone chose them
let freshProvider = ""; // added just now: the next monkey begins with it
const providerKind = () => provider?.kind ?? vendor?.kind ?? "gemini";

const hostOf = (address) => { try { return new URL(address).hostname; } catch { return ""; } };
/** Who runs the models of a provider, as far as its kind and address tell. */
function vendorOf({ kind, base_url: address }) {
  if (kind !== "openai") return Object.values(VENDORS).find((one) => one.kind === kind);
  const host = hostOf(address || "https://api.openai.com");
  if (host.startsWith("api.cohere.")) return VENDORS.cohere; // from the first start of earlier versions
  return Object.values(VENDORS).find((one) => one.hosts?.some((some) => (some.startsWith(".") ? host.endsWith(some) : host === some)))
    ?? { id: "other", kind, title: PROVIDER_KINDS.openai };
}
const vendorLogo = ({ id, title }) => (id === "other" ? element("span", "logo", icon("web")) : logoOf({ kind: id, title }));

const inShort = (models) => (models.length > 1 ? `${models[0]} and ${models.length - 1} more` : models[0] ?? element("span", "note", "None"));

async function openModels() {
  const { providers: found, own_model: own } = await api("/api/providers");
  drawOwn(found, own);
  drawRows($("providers"), ["Name", "Runs the models", "Answers questions", "Finds pages by meaning", "Used by"], found.map((one) => ({
    key: one.name, href: `#models/${one.name}`,
    cells: [one.name, element("span", "with-logo", vendorLogo(vendorOf(one)), vendorOf(one).title), inShort(one.answer_models), inShort(one.embedding_models), monkeys(new Set(one.used_by.map((use) => use.id)).size)] })));
}

const providerFlow = guided($("provider-form"), "provider", {
  steps: { kind: ["Pick", "provider-kinds"], setup: ["Set up", "provider-setup"] },
  then: "Ready",
  change: ["provider-connection", "provider-models"],
  says: { kind: "" },
  yes: () => (!vendor ? "" : vendor.kind === "ollama" ? ollama.yes : vendor.id === "other" && !choosing() ? "Connect" : `Add ${vendor.id === "other" ? "it" : vendor.short ?? vendor.title}`),
});

/** For the page of one that is there. */
function suitProvider() {
  const kind = provider.kind;
  $("provider-kind-title").textContent = vendorOf(provider).title;
  for (const what of Object.keys(MODELS)) $(`provider-${what}`).hidden = !MODELS[what].known[kind];
  $("provider-key-label").hidden = $("provider-key-note").hidden = kind === "ollama";
  $("provider-key").disabled = kind === "ollama";
  $("provider-key").placeholder = provider.has_key ? "Empty: it stays" : "";
  showAddress(kind === "ollama" || Boolean($("provider-url").value));
  $("provider-url").required = kind === "ollama";
  $("provider-url").placeholder = kind === "ollama" ? "http://192.168.1.60:11434" : "The provider's usual one";
}

// --- adding one: who, then what to do there, then it is ready

function drawVendors() {
  const card = (one) => {
    const there = allProviders.some((some) => vendorOf(some) === one && (one.kind !== "ollama" || some.used_by.length));
    const node = button("", "", () => pickVendor(one), "place");
    const [words, tone] = there ? ["Added", ""] : one.badge ?? [];
    node.replaceChildren(vendorLogo(one), element("span", "", element("span", "pair", element("strong", "", one.title), ...(words ? [element("span", `badge ${tone ?? ""}`, words)] : [])),
      element("span", "note", one.about ?? `A free program that runs the AI on ${hereIs()}. We look whether you have it, and help you to get it.`)));
    return node;
  };
  const of = (group) => element("div", "places roomy", ...Object.values(VENDORS).filter((one) => one.group === group).sort((a, b) => a.title.localeCompare(b.title)).map(card)); // by name: we favor none
  $("provider-places").replaceChildren(...Object.entries(SHELVES).flatMap(([group, [title, text]]) => [
    element("h3", "", group === "own" && !isHere() ? "On your own server" : title), element("p", "note", text), of(group)]));
  $("provider-others").replaceChildren(of("more"));
}
const isHere = () => me.desktop || ["localhost", "127.0.0.1", "[::1]"].includes(location.hostname);
const hereIs = () => (isHere() ? "this computer" : "the computer that runs Search Monkey");

function pickVendor(one, focus = true) {
  if (one !== vendor || one.kind === "ollama") { // else what was typed there is kept
    vendor = one;
    looked = null;
    setUp = {};
    drawSetUp();
  }
  if (focus) providerFlow.next();
  else providerFlow.to("setup");
  if (!one.asks) { // the steps come first, and not the field below them
    scrollTo(0, 0);
    $("provider-setup-title").focus({ preventScroll: true });
  }
  watch($("provider-form")); // nothing is typed yet
}

/** A box beside the steps. kind: good, warn or plain. */
const tipBox = ([kind, title, text]) => element("div", `hint-box ${kind}`, element("strong", "", title), element("p", "", text));
function outLink([title, address], kind = "button") {
  const node = link(title, address, kind ? "web" : "", kind);
  node.target = "_blank";
  node.rel = "noreferrer";
  node.append(" (new tab)");
  return node;
}
function field(name, label, { hint = "", type = "text", ...more } = {}) {
  const node = element("input");
  Object.assign(node, { id: `new-${name}`, type, autocomplete: type === "password" ? "new-password" : "off", spellcheck: false, maxLength: 2000, ...more });
  setUp[name] = node;
  return element("label", "", label, node, element("span", "note", hint));
}
let setUp = {}; // the fields of the set-up that is open
let looked = null; // what the last check of a key found: { sent, found }
const choosing = () => Boolean(setUp.model) && vendor?.id === "other";

function drawSetUp() {
  clearTimeout(ollama.timer);
  ollama.turn += 1;
  $("provider-mark").replaceChildren(vendorLogo(vendor));
  say($("provider-failed"), "");
  say($("provider-doing"), "");
  if (vendor.kind === "ollama") {
    ollama.byHand = false;
    return setTimeout(lookForOllama); // once the step is shown
  }
  const { heading, intro, what, minutes, notice, todo = [], once, last, warning, lost, asks = [], where } = vendor;
  const who = vendor.short ?? vendor.title;
  $("provider-setup-title").textContent = heading;
  $("provider-setup-what").textContent = intro ?? `A key is like a password that lets Search Monkey use ${what} for you. Getting one takes about ${minutes} minutes. You do it on their page, which opens in a new tab.`;
  const said = element("span", "key-said note");
  said.setAttribute("role", "status");
  const keyField = field("key", vendor.id === "other" ? "Its key" : `Your ${who} key`, { type: "password", placeholder: "Paste it here", required: vendor.id !== "other" });
  keyField.lastChild.replaceWith(said);
  setUp.key.oninput = () => keySoon();
  setUp.said = said;
  tellKey("");
  const safe = element("p", "note", "Kept encrypted, and never shown again. Monkeys never get it.");
  const steps = [...todo.map(({ title, text, press, link: away, beware }) => [title, away && element("p", "", outLink(away)),
    press && element("p", "note", "Look for ", element("span", "looks", press)), element("p", "", text), beware && tipBox(["warn", ...beware])]),
  ...(todo.length ? [[last ?? "Copy the key, and paste it here", once && element("p", "", once), keyField, safe]] : [])];
  const plainFields = todo.length ? [] : [
    ...(asks.includes("name") ? [field("name", "What should we call it?", { placeholder: "Our model server", required: true, maxLength: 60, hint: "The name you see when you choose a model." })] : []),
    field("address", where[0], { type: "url", placeholder: where[1], required: true, hint: where[2] }), keyField, safe,
    ...(asks.includes("model") ? [field("model", "Name of the model there", { required: true, maxLength: 200, hint: vendor.model })] : []),
    ...(vendor.id === "other" ? [tipBox(["plain", "We look up its models for you", "Once it is connected, you pick one from a list."])] : [])];
  if (setUp.address) setUp.address.oninput = () => { looked = null; dropChoice(); if (setUp.key.value) keySoon(); };
  $("provider-setup-body").replaceChildren(...[
    notice && tipBox(notice),
    steps.length && element("ol", "todo", ...steps.map(([title, ...parts]) => element("li", "", element("div", "", element("h3", "", title), ...parts.filter(Boolean))))),
    plainFields.length && element("div", "plain-fields", ...plainFields),
    element("div", "pick-model"),
    warning && tipBox(["warn", ...warning]),
    lost && element("details", "", element("summary", "", "Something looks different?"), element("p", "note", lost)),
  ].filter(Boolean));
}

// --- the key, which is checked as soon as it is pasted

const KEY_WORDS = {
  "": () => (vendor.id === "other" ? "Leave this empty if your own server needs none." : "We check it as soon as you paste it."),
  wait: () => `Asking ${vendor.short ?? vendor.title} whether the key works…`, ok: () => "The key works.",
  odd: () => "This looks like the address of a page, or a sentence, and not like a key. Copy the long row of letters and digits.",
  bad: () => `${vendor.id === "other" ? "The server" : vendor.short ?? vendor.title} does not know this key. Copy it once more, all of it, and paste it here.`,
};
function tellKey(how, words) {
  setUp.said.className = `key-said ${{ ok: "good", odd: "bad", bad: "bad" }[how] ?? "note"}${how === "wait" ? " learning" : ""}`;
  setUp.said.textContent = words ?? KEY_WORDS[how]();
  setUp.key.setAttribute("aria-invalid", String(["odd", "bad"].includes(how)));
}
const isOdd = (key) => /:\/\/|\s/.test(key);
/** What is sent to check and to save. For Azure the address has a part that nobody should have to know. */
function sentToCheck() {
  let url = setUp.address ? setUp.address.value.trim().replace(/\/+$/, "") : vendor.address ?? "";
  if (vendor.id === "azure" && hostOf(url)) url = `${new URL(url).origin}/openai/v1`;
  return { kind: vendor.kind, base_url: url, key: setUp.key.value.trim() };
}
let keyTurn = 0;
function keySoon() {
  const turn = keyTurn += 1;
  looked = null;
  dropChoice();
  const key = setUp.key.value.trim();
  tellKey(key && isOdd(key) ? "odd" : "");
  if (!key || isOdd(key) || (setUp.address && !setUp.address.checkValidity())) return;
  setTimeout(() => { if (turn === keyTurn && setUp.key.isConnected) checkKey(); }, 500);
}
/** Whether the key works, as the company says. It is asked once for the same key. */
async function checkKey() {
  const sent = sentToCheck();
  const same = JSON.stringify(sent);
  if (looked?.same === same) return looked.found;
  const turn = keyTurn += 1;
  const mine = setUp;
  if (sent.key) tellKey("wait");
  let found = null;
  try {
    found = await api("/api/provider-check", "POST", sent);
    if (turn !== keyTurn || mine !== setUp) return null;
    looked = { same, found };
    if (found.works) tellKey(sent.key ? "ok" : "");
    else if (sent.key) tellKey("bad");
    else tellKey("bad", "This server needs a key.");
  } catch (error) {
    if (turn !== keyTurn || mine !== setUp) return null;
    if (error.status === 401) return signedOut(), null;
    tellKey("odd", `The key could not be checked. ${error.message}`);
  }
  return found;
}

/** Which model answers, where we cannot know that one suits. */
function drawChoice(found) {
  const able = found.models.filter((one) => one.for === "answers").map((one) => one.name);
  const node = element(able.length ? "select" : "input", "", ...able.map((name) => new Option(name)));
  node.id = "new-model";
  node.required = true;
  if (!able.length) Object.assign(node, { maxLength: 200, autocomplete: "off", spellcheck: false });
  setUp.model = node;
  $("provider-setup-body").querySelector(".pick-model").replaceChildren(element("h3", "", "Which model should write the answers?"),
    element("label", "", "Model", node, element("span", "note", able.length ? "If you are not sure, take a large one that its help pages suggest for chat. You can change it later."
      : "This server does not say which models it has. Type the name of one, as its help pages write it.")));
  providerFlow.redraw();
  node.focus();
}
function dropChoice() {
  if (vendor.asks?.includes("model") || !setUp.model) return;
  delete setUp.model;
  $("provider-setup-body").querySelector(".pick-model").replaceChildren();
  providerFlow.redraw();
}

/** A name for the new provider: that of the company, or what people called it. */
function nameForNew() {
  const words = setUp.name?.value ?? vendor.id;
  const name = words.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/[^a-z0-9]+/g, "-").slice(0, 40).replace(/^-|-$/g, "") || "models";
  const taken = (one) => allProviders.some((some) => some.name === one);
  let free = name;
  for (let i = 2; taken(free); i += 1) free = `${name}-${i}`;
  return free;
}

async function addProvider() {
  if (isOdd(setUp.key.value.trim())) return tellKey("odd"), setUp.key.focus();
  const one = vendor;
  await providerFlow.run(async ({ here, saved, tell }) => {
    const found = await checkKey();
    if (!here() || !found) return;
    if (!found.works) return setUp.key.focus();
    if (!setUp.model && one.kind === "openai" && !found.suited?.answer.length) return drawChoice(found);
    const sent = sentToCheck();
    const name = nameForNew();
    const data = { kind: sent.kind, base_url: sent.base_url, ...(sent.key && { key: sent.key }) };
    if (one.kind === "openai") {
      const finds = found.suited?.embedding ?? found.models.filter((some) => some.for === "search").map((some) => some.name).slice(0, 10);
      data.answer_models = setUp.model ? [setUp.model.value.trim()] : found.suited.answer;
      if (one.id !== "openai") data.embedding_models = one.id === "azure" ? [] : finds; // those of OpenAI itself are known
      if (one.id === "other") data.rerank_models = found.models.filter((some) => some.for === "rerank").map((some) => some.name).slice(0, 10);
    }
    const now = await api(`/api/providers/${encodeURIComponent(name)}`, "PUT", data);
    allProviders = [...allProviders, now];
    if (here()) saved();
    await testNew(now, { here, tell });
  }, { title: one.id === "other" ? "Connecting" : `Adding ${one.short ?? one.title}`, text: "Search Monkey reaches out to it, and asks the model a short question, to see that it answers." });
}

/** Asks the model of a new provider a question, and leads on. It is saved by now, so its page is where anything is put right. */
async function testNew(now, { here, tell = () => {} }) {
  const [model] = now.answer_models;
  const place = `#models/${encodeURIComponent(now.name)}`;
  tell(testOf(model, () => go(place, { text: `${now.name} is saved. Press Test beside a model to see that it answers.` }, true)));
  try {
    await askModel(now.name, "answer", model);
    if (here()) return showProviderReady(now);
    notify.tell({ title: `${now.name} works`, text: "Its default model answered.", link: `/${place}` });
  } catch (error) {
    if (error.status === 401) throw error;
    if (here()) go(place, { text: `${now.name} is saved, but its default model, ${model}, did not answer. ${error.message}`, bad: true }, true);
    else notify.tell({ title: `${now.name} did not answer`, text: "It is saved. Press Test beside a model to see why.", link: `/${place}`, bad: true });
  }
}

const niceModel = (name) => ({ "qwen3.5:9b": "Qwen 3.5, 9B", "qwen3.5:4b": "Qwen 3.5, 4B" }[name] ?? name);
function factLine(good, title, text, more = null, at = "") {
  const mark = element("span", `mark ${good}`, ...(good === "good" ? [icon("tick")] : []));
  return element("li", at, mark, element("div", "", element("strong", "", title), element("p", "note", text)), ...(more ? [more] : []));
}

function showProviderReady(now) {
  const who = vendorOf(now);
  const place = `#models/${encodeURIComponent(now.name)}`;
  const change = (what) => { const node = link("Change", place, "", ""); node.setAttribute("aria-label", `Change: ${what}`); return node; };
  watched = null;
  freshProvider = now.name;
  $("provider-setup-body").replaceChildren(); // the key goes from the page
  $("provider-form").hidden = true;
  $("provider-ready").hidden = false;
  $("provider-ready-steps").replaceChildren(...["Pick", "Set up", "Ready"].map((name, i) => {
    const node = button(`${i + 1}. ${name}`, "", () => {});
    node.disabled = true;
    if (i === 2) node.setAttribute("aria-current", "step");
    return element("li", "done", node);
  }));
  $("provider-ready-mark").replaceChildren(vendorLogo(who));
  const { guide } = view();
  if (guide) {
    drawGuideHead("provider-guide", 1, "Your AI is ready", "Now make your first monkey.");
    if (me.first_run && now.kind !== "ollama") firstRun({ where: "online", provider: now.name }).catch(() => {}); // stops a download that nobody waits for
  }
  Object.assign($("provider-ready-next"), { textContent: guide ? "Make your first monkey" : "Make a monkey", href: guide ? "#welcome/monkey" : "#new" });
  $("provider-ready-title").textContent = `${who.id === "other" ? now.name : who.title} is ready`;
  $("provider-ready-what").textContent = NO_LIMIT;
  $("provider-ready-facts").replaceChildren(...[
    factLine("good", "Writes the answers", niceModel(now.answer_models[0]), change("writes the answers")),
    now.embedding_models.length && now.kind !== "ollama" && factLine("good", "Finds pages by meaning", now.embedding_models[0], change("finds pages by meaning")),
    now.kind === "ollama" && factLine("good", "Private", `Questions and documents stay ${isHere() && ollama.ours ? "on this computer" : `between Search Monkey and ${hostOf(now.base_url)}`}.`),
    now.kind === "ollama" && ollama.ours && factLine("good", "Starts by itself", "With Search Monkey, so you need not think of it."),
    who.limit && factLine("good", who.limit, "The monkey says so. Wait until the next day, or pay the company for more."),
  ].filter(Boolean));
  scrollTo(0, 0);
  $("provider-ready-title").focus();
}

// --- Ollama: look whether it is there, and get it if not

const ollama = { turn: 0, timer: 0, yes: "", address: "", ours: false, act: null, seen: null, byHand: false };
const OLLAMA_EVERY = { looking: 4000, getting: 1500 };

function drawOllama(title, what, ...parts) {
  $("provider-setup-title").textContent = title;
  $("provider-setup-what").textContent = what;
  $("provider-setup-body").replaceChildren(...parts.flat().filter(Boolean));
  watch($("provider-form")); // nothing of it is typed
}
/** What the main button does now, if there is one. */
function ollamaDoes(yes, act) {
  Object.assign(ollama, { yes, act });
  providerFlow.redraw();
}
const spaceNeeded = (offer) => Math.ceil(offer.size_gb + 1.5); // the program takes some too
function computerFacts({ memory_gb: memory, free_gb: free, offers: [offer] }) {
  if (memory === undefined) return [];
  return [factLine(offer ? "good" : "bad", "Memory", offer ? `${memory} GB. Enough for the model we suggest.` : `${memory} GB. A model that answers well needs at least 8 GB.`),
    ...(offer ? [factLine(free >= spaceNeeded(offer) ? "good" : "bad", "Free space", `${number(free)} GB. It needs about ${spaceNeeded(offer)} GB.${free >= spaceNeeded(offer) ? "" : " Delete something large first."}`)] : [])];
}

async function lookForOllama(quiet = false) {
  const turn = ollama.turn += 1;
  const place = shownPlace;
  const mine = () => turn === ollama.turn && place === shownPlace && !$("provider-setup").hidden;
  if (!quiet) {
    ollamaDoes("", null);
    drawOllama("Looking for Ollama", `Ollama is a free program that runs the AI on ${hereIs()}. We check whether you have it already.`,
      element("ul", "facts-list", factLine("wait", "Ollama", "Looking for it…")));
  }
  let seen;
  try {
    seen = await api("/api/ollama");
  } catch (error) {
    if (!mine()) return;
    if (error.status === 401) return signedOut();
    if (!quiet) drawOllama("Ollama could not be looked for", error.message, element("p", "", button("Try again", "refresh", () => lookForOllama())));
    else ollama.timer = setTimeout(() => lookForOllama(quiet), OLLAMA_EVERY.looking);
    return;
  }
  if (!mine()) return;
  ollama.seen = seen;
  const state = seen.doing?.state;
  if (["getting", "paused", "failed"].includes(state) && !(state === "failed" && seen.found && quiet !== "getting")) return drawGetting(seen.doing);
  if (quiet === "getting") return finishOllama(); // it was on its way, and is here
  if (seen.found) return drawThere(seen.found);
  if (seen.installs && !ollama.byHand) return drawInstall(seen);
  drawByHand(quiet);
}

function drawInstall(seen) {
  const [offer] = seen.offers;
  const fits = offer && seen.free_gb >= spaceNeeded(offer);
  drawOllama(seen.program ? `Ollama is on ${hereIs()}, but it is not running` : `Ollama is not on ${hereIs()} yet`,
    `It is a free program that runs the AI here, so your documents never leave. We can ${seen.program ? "start it" : "install it"} and set it up for you.`,
    element("ul", "facts-list", ...computerFacts(seen), factLine("todo", "Ollama", seen.program ? "Installed, but not running." : "Not installed.")),
    offer ? element("div", "hint-box plain", element("strong", "", "When you press the button, we"), element("ol", "", element("li", "", seen.program ? "start Ollama," : "get Ollama from its makers, and start it,"),
      element("li", "", `download an AI model that suits this computer, unless it is there: ${niceModel(offer.model)}, ${offer.size_gb} GB,`), element("li", "", "ask it a test question, to see that it works.")),
    element("p", "note", "It can take from 10 minutes to an hour, depending on your internet. You can do other things meanwhile.")) : tipBox(["warn", "Choose an online service instead", "Go back, and pick a company that runs the AI for you. Some have a free plan, and they need nothing from this computer."]),
    offer && element("p", "", button("I would rather install it myself", "", () => { ollama.byHand = true; lookForOllama(true); }, "plain")), elsewhere());
  ollamaDoes(fits ? (seen.program ? "Start Ollama" : "Install Ollama") : "", () => getOllama(offer.model));
}

function drawThere({ address, models }) {
  const able = models.filter((one) => one.for === "answers").map((one) => one.name);
  const offers = ollama.seen.offers.filter((one) => !able.includes(one.model));
  const sizes = Object.fromEntries(ollama.seen.offers.map((one) => [one.model, one]));
  const kinds = { ...Object.fromEntries(able.map((name) => [name, [niceModel(name), name in sizes ? "Suggested. Installed." : "Installed."]])),
    ...Object.fromEntries(offers.map((one) => [one.model, [niceModel(one.model), `Downloads ${one.size_gb} GB. For a computer with ${one.memory_gb} GB of memory or more.`]])) };
  const first = ollama.seen.offers.find((one) => able.includes(one.model))?.model ?? able[0] ?? offers[0]?.model;
  const finds = models.find((one) => one.for === "search");
  drawOllama("You have Ollama already", `It is running, and answers at ${address}. ${able.length ? "We found the models below. Nothing has to be installed." : "It has no model that writes answers yet, so we download one for you."}`,
    first ? element("fieldset", "", element("legend", "", "Which one should write the answers?"), Object.assign(element("div", "kinds"), { id: "ollama-model" })) : element("p", "", "It has no model yet, and this computer has too little memory for those we suggest."),
    finds && element("ul", "facts-list", factLine("good", "Finds pages by meaning", `${finds.name} is installed too.`)), elsewhere());
  if (!first) return ollamaDoes("", null);
  const button = () => ollamaDoes(able.includes(chosenKind("ollama-model")) ? "Use this model" : "Download and use it", () => getOllama(chosenKind("ollama-model"), address));
  drawKinds("ollama-model", kinds, first, button);
  button();
}

function drawByHand(quiet) {
  ollamaDoes("", null);
  if (quiet !== "waiting") {
    const windows = navigator.userAgent.includes("Windows");
    drawOllama("Install Ollama in three steps", `${ollama.seen.installs ? "" : "Search Monkey runs in a closed space of its own, and cannot install programs for you. "}This takes a few minutes, and we do the rest.`,
      element("ol", "todo", ...[
        ["Download Ollama", element("p", "", outLink(["Download Ollama", "https://ollama.com/download"])), element("p", "", `It is free, and you need no account. Do this on ${hereIs()}.`)],
        ["Open the file you downloaded", element("p", "", windows ? "Follow what it says. Ollama then runs by itself." : "On a Mac, drag Ollama into Applications, then open it from there. If your computer asks whether to open it, say yes."),
          element("details", "", element("summary", "", "It runs Linux?"), element("p", "note", "Use the line that the download page shows. Then let Ollama be reached from other programs: set OLLAMA_HOST=0.0.0.0 for it, and start it again."))],
        ["Come back here", element("p", "", "There is nothing to press. We notice when Ollama runs, and then help you to choose a model.")],
      ].map(([title, ...parts]) => element("li", "", element("div", "", element("h3", "", title), ...parts)))),
      element("ul", "facts-list", factLine("wait", "Waiting for Ollama", "We look for it every few seconds.")),
      !ollama.seen.installs && element("p", "note", "Do you look after this Search Monkey? It can also bring its own Ollama: run ", element("code", "", "./monkey up --with-ollama"), " there. On a Mac its answers are then much slower."), elsewhere());
  }
  ollama.timer = setTimeout(() => lookForOllama("waiting"), OLLAMA_EVERY.looking);
}

/** For an Ollama on another computer. */
function elsewhere() {
  const at = element("input");
  Object.assign(at, { id: "ollama-address", type: "text", autocomplete: "off", spellcheck: false, placeholder: "http://192.168.1.60:11434" });
  const said = element("p", "bad");
  said.setAttribute("role", "alert");
  const go = button("Look there", "", async () => {
    let address = at.value.trim().replace(/\/+$/, "");
    if (!address) return at.focus();
    if (!/^https?:\/\//.test(address)) address = `http://${address}${/:\d+$/.test(address) ? "" : ":11434"}`;
    say(said, "");
    const turn = ollama.turn += 1; // the page stops looking by itself
    clearTimeout(ollama.timer);
    try {
      const { models } = await api("/api/provider-check", "POST", { kind: "ollama", base_url: address });
      if (turn === ollama.turn && at.isConnected) drawThere({ address, models });
    } catch (error) {
      if (error.status === 401) return signedOut();
      if (turn !== ollama.turn || !at.isConnected) return;
      say(said, `There is no Ollama at ${address}. ${error.message}`);
      if (ollama.byHand || !ollama.seen.installs) ollama.timer = setTimeout(() => lookForOllama("waiting"), OLLAMA_EVERY.looking);
    }
  });
  at.onkeydown = (event) => { if (event.key === "Enter") { event.preventDefault(); go.click(); } };
  return element("details", "elsewhere", element("summary", "", "Is Ollama on another computer?"),
    element("label", "", "Its address", at, element("span", "note", "The computer must let others reach its Ollama.")), element("p", "", go), said);
}

/** Adds it, and gets what is missing. */
async function getOllama(model, address = "") {
  ollama.address = address;
  await providerFlow.run(async ({ here, saved }) => {
    const { provider: name, doing } = await api("/api/ollama", "POST", { model, ...(address && { base_url: address }) });
    if (!here()) return;
    saved(true);
    freshProvider = name;
    ollama.ours = ollama.seen.installs && (!address || ["127.0.0.1", "localhost"].includes(hostOf(address)));
    if (doing && doing.state !== "done") {
      notify.expect("fetching", { name, link: `/#models/${encodeURIComponent(name)}` });
      return drawGetting(doing);
    }
    await finishOllama(name);
  }, { title: "Setting up Ollama" });
}

function drawGetting(doing) {
  const { state, done, total, said, model, pauses } = doing;
  const program = said === "program";
  const far = Object.assign(element("progress", "far"), total ? { max: total, value: done } : {});
  far.setAttribute("aria-label", "Download");
  const words = state === "failed" ? said : `${state === "paused" ? "Paused. " : ""}${total ? `${gigabytes(done)} of ${gigabytes(total)} GB` : "Starting…"}`;
  const again = async (work) => { await attempt($("provider-failed"), work); lookForOllama("getting"); };
  const act = state === "failed" ? button("Try again", "refresh", () => again(() => (pauses ? firstRun({ pause: false }) : api("/api/ollama", "POST", { model, ...(ollama.address && { base_url: ollama.address }) }))))
    : pauses && button(state === "paused" ? "Go on" : "Pause", "", () => again(() => firstRun({ pause: state !== "paused" })));
  const row = factLine(state === "failed" ? "bad" : state === "paused" ? "todo" : "wait", program ? "Getting Ollama" : `Downloading the AI model, ${niceModel(model)}`, words, act || null);
  if (state !== "failed") row.querySelector("div").append(far);
  ollama.ours = pauses;
  const held = document.activeElement?.closest?.("#provider-setup-body button")?.textContent;
  ollamaDoes("", null);
  drawOllama("Setting up Ollama", "You can leave this page. We tell you when it is ready.",
    element("ul", "facts-list", ...(program ? [] : [factLine("good", "Ollama runs", ollama.ours ? "On this computer." : "Search Monkey can reach it.")]), row, factLine("todo", "Ask it a test question", "We do this by ourselves, once the model is here.")),
    element("div", "hint-box plain", element("strong", "", "Make your first monkey meanwhile"), element("p", "", "Add its documents now. It can answer as soon as the model is here. "), link("Make a monkey", "#new", "", "")));
  if (held) $("provider-setup-body").querySelector(".facts-list button")?.focus();
  clearTimeout(ollama.timer);
  if (state === "getting") ollama.timer = setTimeout(() => lookForOllama("getting"), OLLAMA_EVERY.getting);
}

/** The model is here. */
async function finishOllama(name = ollama.seen.doing?.provider) {
  const place = shownPlace;
  const here = () => place === shownPlace;
  drawOllama("Setting up Ollama", "Almost there. The first question can take a few minutes, as the model has to be loaded.",
    element("ul", "facts-list", factLine("good", "Ollama runs", "And the model is there."), factLine("wait", "Ask it a test question", "To see that it answers.")));
  ollamaDoes("", null);
  const { providers: found } = await api("/api/providers");
  const now = found.find((one) => one.name === name);
  if (here() && now) await testNew(now, { here });
}

// The three lists on the page. known: the usual models of each kind that can have any; ask: what they are for, as the API says it.

/** The model that Search Monkey uses itself. An empty value is the usual one. */
function drawOwn(found, { chosen, usual }) {
  const value = (provider, model) => JSON.stringify({ provider, model });
  const able = found.filter((one) => one.answer_models.length);
  $("own-model").replaceChildren(new Option(usual ? `The usual one (${usual.model}, from ${usual.provider})` : "None yet. Add a provider first.", value(null, null)),
    ...able.map((one) => {
      const group = element("optgroup", "", ...one.answer_models.map((model) => new Option(model, value(one.name, model))));
      group.label = one.name;
      return group;
    }));
  $("own-model").value = chosen ? value(chosen.provider, chosen.model) : value(null, null);
  $("own-model").disabled = !atLeast("admin") || !able.length;
  $("own-save").disabled = !able.length;
  say($("own-problem"), "");
  say($("own-said"), "");
  watch($("own-form"));
}
let ownTurn = 0; // the last time it was saved, since another choice may be saved while one is tested
$("own-form").onsubmit = async (event) => {
  event.preventDefault();
  const mine = ownTurn += 1;
  const place = shownPlace;
  const here = () => mine === ownTurn && place === shownPlace;
  const said = $("own-said");
  const sent = JSON.parse($("own-model").value);
  $("own-save").disabled = $("own-model").disabled = true;
  say(said, "");
  await attempt($("own-problem"), async (tell) => {
    const { chosen, usual } = await api("/api/own-model", "PUT", sent);
    if (!here()) return;
    watch($("own-form"));
    $("own-save").disabled = $("own-model").disabled = false;
    const { provider: name, model } = chosen ?? usual;
    said.className = "note";
    say(said, `Saved. Testing ${model}…`);
    tell(testOf(model));
    try {
      const answer = await askModel(name, "answer", model);
      if (!here()) return;
      said.className = "good";
      say(said, `Saved. ${answer}`);
    } catch (error) {
      if (error.status === 401) throw error;
      if (!here()) return;
      said.className = "bad";
      say(said, `Saved, but ${model} did not answer. ${error.message}`);
    }
  }, { title: "Saving your choice" });
  if (here()) $("own-save").disabled = $("own-model").disabled = false;
};

const MODELS = {
  answer: { known: {}, ask: "answers" },
  embedding: { known: {}, ask: "search" },
  rerank: { known: {}, ask: "rerank" },
};
let installed = null; // what the Ollama has, or null if that is not known
const plainName = (model) => model.replace(/:latest$/, "");
const modelsOf = (what) => [...$(`${what}-models`).querySelectorAll("input")].map((field) => field.value);

/** Draws one list. The first is the default. Each name is in a hidden field, so that a change counts as not saved. */
function drawModels(what, names) {
  const kind = providerKind();
  const usual = MODELS[what].known[kind] ?? [];
  const change = (next) => drawModels(what, next);
  const lacks = (name) => installed && !installed.some((one) => one.name === plainName(name));
  const isOwn = (name) => what === "answer" && Boolean(provider) && ownChoice?.provider === provider.name && ownChoice.model === name;
  const inUse = (name) => isOwn(name) || provider?.used_by.some((use) => use.for === MODELS[what].ask && use.model === name);
  $(`${what}-models`).replaceChildren(...names.map((name, i) => {
    const kept = element("input");
    Object.assign(kept, { type: "hidden", value: name });
    const users = new Set((provider?.used_by ?? []).filter((use) => use.for === MODELS[what].ask && use.model === name).map((use) => use.id)).size;
    const said = element("p", "said");
    said.setAttribute("role", "status");
    const named = (node) => { node.setAttribute("aria-label", `${node.textContent}: ${name}`); return node; };
    const remove = named(button("Remove", "", () => change(names.filter((one) => one !== name))));
    if (users) remove.title = `${plural(users, "monkey")} use it. Give them another model first.`;
    const missing = lacks(name);
    const unkept = Boolean(provider) && !(provider[`${what}_models`] ?? []).includes(name);
    if (unkept) say(said, "Not saved yet. Press Save and test, or Make default, to keep it.");
    const row = element("li", "model", kept,
      element("div", "", element("strong", "", name), ...(i === 0 ? [element("span", "badge", "Default")] : []),
        ...(missing ? [element("span", "badge warn", "Not installed")] : []),
        ...(users ? [element("span", "note", `Used by ${plural(users, "monkey")}`)] : []),
        ...(isOwn(name) ? [element("span", "note", "Used for Search Monkey's own work")] : [])),
      actions(...(i ? [named(button("Make default", "", () => makeDefault(what, [name, ...names.filter((one) => one !== name)])))] : []),
        ...(provider ? [named(button("Test", "", () => testModel(what, name, said)))] : []), remove),
      said);
    return row;
  }));
  $(`${what}-none`).hidden = names.length > 0;
  const ready = (installed ?? []).filter((one) => one.for === MODELS[what].ask && !names.some((name) => plainName(name) === one.name));
  $(`${what}-installed`).replaceChildren(...(ready.length ? [element("span", "note", "Installed and not in the list:"),
    ...ready.map((one) => button(one.name, "plus", () => change([...modelsOf(what), one.name])))] : []));
  const absent = names.filter(lacks);
  const only = [...names.filter((name) => !lacks(name) || inUse(name)), ...ready.map((one) => one.name)];
  $(`${what}-absent`).replaceChildren(...(absent.length ? [
    element("p", "note", "A model has to be installed before a monkey can use it. On the machine of this Ollama, run: ", element("code", "", `ollama pull ${absent[0]}`)),
    ...(only.length && JSON.stringify(only) !== JSON.stringify(names) ? [button("List only what is installed", "", () => change(only))] : [])] : []));
  $(`${what}-known`).hidden = !usual.length || JSON.stringify(usual) === JSON.stringify(names);
  providerFlow.redraw();
}
let makingDefault = false;
/** For a provider that is there, this is saved at once, and what happens is said under the model. */
async function makeDefault(what, names) {
  if (makingDefault) return;
  drawModels(what, names);
  if (!provider) return; // a new one is saved at the end of its steps
  const [name] = names;
  const said = () => $(`${what}-models`).querySelector(".said"); // of the first, which this one is now
  const tell = (kind, text) => { said().className = `said ${kind}`; say(said(), text); };
  if ($("provider-key").value || $("provider-url").value.trim() !== provider.base_url) return tell("bad", "Press Save and test to keep this, with the new key or address.");
  const one = provider;
  makingDefault = true;
  tell("", "Saving…");
  try {
    const kind = providerKind();
    const lists = Object.fromEntries(Object.keys(MODELS).map((each) => [`${each}_models`, MODELS[each].known[kind] ? modelsOf(each) : []]));
    const now = await api(`/api/providers/${encodeURIComponent(one.name)}`, "PUT", { kind, base_url: one.base_url, ...lists });
    if (provider !== one) return;
    provider = now;
    for (const each of Object.keys(MODELS)) drawModels(each, modelsOf(each));
    watch($("provider-form"));
    const done = `Saved. New monkeys now get ${name}. Monkeys you already have keep their model: choose Edit on a monkey to change it.`;
    tell("", `${done} Testing it…`);
    try {
      await waitFor(testOf(name), () => askModel(one.name, what, name));
      if (provider === now) tell("good", `${done} It answered.`);
    } catch (error) {
      if (error.status === 401) return signedOut();
      if (provider === now) tell("bad", `Saved, but ${name} did not answer. ${error.message}`);
    }
  } catch (error) {
    if (error.status === 401) return signedOut();
    if (provider === one) tell("bad", `Not saved. ${error.message}`);
  } finally {
    makingDefault = false;
  }
}
/** Adds what was typed, also if someone saves without pressing Add. */
function addTyped(what) {
  const name = $(`${what}-new`).value.trim();
  $(`${what}-new`).value = "";
  if (name && !modelsOf(what).includes(name)) drawModels(what, [...modelsOf(what), name]);
}
for (const what of Object.keys(MODELS)) {
  $(`${what}-add`).onclick = () => { addTyped(what); $(`${what}-new`).focus(); };
  $(`${what}-new`).onkeydown = (event) => {
    if (event.key !== "Enter") return;
    event.preventDefault(); // it adds, and does not save
    addTyped(what);
  };
  $(`${what}-known`).onclick = () => drawModels(what, MODELS[what].known[providerKind()]);
}

/** What the small window says while a model is tested. What was saved is safe, so nobody has to wait for it. */
const testOf = (model, leave = () => {}) => ({ title: `Testing ${model}`, leave,
  text: "It is saved. Search Monkey now asks the model a short question, to see that it answers. A model on your own machine may have to be loaded first, which can take a few minutes." });
const askModel = async (name, what, model) => (await api(`/api/providers/${encodeURIComponent(name)}/test`, "POST", { model, for: MODELS[what].ask })).said;

/** The list need not be saved for this, but the key and address must be. */
async function testModel(what, model, said) {
  if ($("provider-key").value || $("provider-url").value.trim() !== provider.base_url) return say(said, "Save the key and address first.");
  said.className = "said";
  say(said, "Testing it…");
  try {
    say(said, await waitFor({ ...testOf(model), text: "Search Monkey asks it a short question, to see that it answers. A model on your own machine may have to be loaded first, which can take a few minutes." },
      () => askModel(provider.name, what, model)));
    said.className = "said good";
  } catch (error) {
    if (error.status === 401) return signedOut();
    said.className = "said bad";
    say(said, error.message);
  }
}

/** Asks an Ollama what it has. The page is there already, as this can take a while. */
async function askInstalled() {
  const one = provider;
  const said = $("provider-reached");
  said.className = "note";
  say(said, "Looking for the models on it…");
  try {
    const { models } = await api(`/api/providers/${encodeURIComponent(one.name)}/installed`);
    if (provider !== one) return;
    installed = models;
    said.className = "good";
    say(said, `Connected. ${plural(models.length, "model")} installed.`);
    for (const what of Object.keys(MODELS)) drawModels(what, modelsOf(what));
  } catch (error) {
    if (provider !== one) return;
    if (error.status === 401) return signedOut();
    said.className = "bad";
    say(said, error.message);
  }
}

function showAddress(shown) {
  $("provider-url-label").hidden = !shown;
  $("provider-other").hidden = shown;
}
$("provider-other").onclick = () => { showAddress(true); $("provider-url").focus(); };

async function openProvider({ id, start, guide }) {
  if (guide) drawGuideHead("provider-guide", 0, "Choose an AI", "The first of two steps before you can ask.");
  const here = shownPlace;
  const { providers: found, ...lists } = await api("/api/providers");
  if (here !== shownPlace) return false;
  allProviders = found;
  for (const what of Object.keys(MODELS)) MODELS[what].known = lists[`known_${what}_models`];
  const one = id === undefined ? null : found.find((some) => some.name === id);
  if (one === undefined) return say($("problem"), `There is no provider called ${id}. It may have been deleted.`), false;
  provider = one;
  vendor = null;
  ownChoice = lists.own_model.chosen;
  installed = null;
  ollama.turn += 1;
  $("provider-form").reset();
  $("provider-form").hidden = false;
  $("provider-ready").hidden = true;
  $("provider-title").textContent = one ? one.name : "Add a model provider";
  $("provider-crumb").textContent = `› ${one ? one.name : "Add"}`;
  $("provider-about").textContent = one ? vendorOf(one).title : "";
  $("provider-away").hidden = !one;
  $("provider-url").value = one?.base_url ?? "";
  say($("provider-problem"), "");
  say($("provider-reached"), "");
  say($("provider-doing"), "");
  if (one) {
    suitProvider();
    for (const what of Object.keys(MODELS)) drawModels(what, one[`${what}_models`] ?? []);
  } else {
    $("provider-setup-body").replaceChildren();
    $("provider-more").open = false;
    drawVendors();
  }
  drawProviderUsers();
  providerFlow.start(!one);
  watch($("provider-form"));
  if (!one && Object.hasOwn(VENDORS, start ?? "")) pickVendor(VENDORS[start], false);
  if (one?.kind === "ollama" && atLeast("admin")) askInstalled();
}

const drawProviderUsers = () => drawUsers($("provider-view-monkeys"), ["Model", "Used for"], (provider?.used_by ?? []).map((use) => ({
  id: use.id, name: use.name, cells: [use.model || "None set", { pictures: "Reading pictures", search: "Finding pages by meaning", rerank: "Putting the best pages first" }[use.for] ?? "Answering"] })));

$("provider-form").onsubmit = async (event) => {
  event.preventDefault();
  if (!providerFlow.done()) return;
  if (!provider) return vendor?.kind === "ollama" ? ollama.act?.() : vendor && addProvider();
  const { kind, name } = provider;
  for (const what of Object.keys(MODELS)) if (MODELS[what].known[kind]) addTyped(what);
  await providerFlow.run(async ({ here, saved, tell }) => {
    const one = provider;
    const [key, url] = [$("provider-key").value.trim(), $("provider-url").value.trim()];
    if (one.has_key && !key && kind !== "ollama" && url.replace(/\/+$/, "") !== one.base_url) throw new Error("With another address, enter the key again too, so that it only goes where you mean it to.");
    const lists = Object.fromEntries(Object.keys(MODELS).map((what) => [`${what}_models`, MODELS[what].known[kind] ? modelsOf(what) : []]));
    const now = await api(`/api/providers/${encodeURIComponent(name)}`, "PUT", { kind, base_url: url, ...lists, ...(key && { key }) });
    if (!here()) return;
    saved();
    provider = now;
    if (!unsaved()) { // what it holds now is what the server has
      $("provider-key").value = "";
      $("provider-key").placeholder = now.has_key ? "Empty: it stays" : "";
      $("provider-url").value = now.base_url;
      saved(true);
    }
    const what = Object.keys(MODELS).find((some) => lists[`${some}_models`].length);
    const said = $("provider-reached");
    if (!what) return tested(said, "#models", { text: `${name} is saved. It has no models yet, so monkeys cannot use it. Open it to add some.`, key: name });
    const model = lists[`${what}_models`][0];
    said.className = "note";
    say(said, `Saved. Testing ${model}…`);
    tell(testOf(model));
    try {
      const answer = await askModel(name, what, model);
      if (here()) tested(said, "#models", { text: `${name} is saved. ${answer}`, key: name });
      else notify.tell({ title: `${name} works`, text: "Its default model answered.", link: `/#models/${encodeURIComponent(name)}` });
    } catch (error) {
      if (error.status === 401) throw error;
      // It has a page of its own by now, where everything typed is still there.
      if (here()) tested(said, `#models/${name}`, { text: `${name} is saved, but its default model, ${model}, did not answer. ${error.message}`, bad: true }, true);
      else notify.tell({ title: `${name} did not answer`, text: "It is saved. Press Test beside a model to see why.", link: `/#models/${encodeURIComponent(name)}`, bad: true });
    }
  }, { title: `Saving ${name}` });
};
$("provider-delete").onclick = async () => {
  const { name } = provider;
  if (!await confirmed(`Delete the provider ${name}?`, "Its key is deleted too.", "Delete the provider")) return;
  await attempt($("provider-problem"), async () => {
    await api(`/api/providers/${encodeURIComponent(name)}`, "DELETE");
    go("#models", { text: `${name} is deleted.` });
  });
};

const KINDS = { folder: "Folder on this server", s3: "S3 storage", smb: "Windows or NAS share", nfs: "Linux share (NFS)", connector: "Connector" };
const S3_FOR_CONNECTORS = "To let connectors put documents here, add a second key that may also write.";
/** Places that are no service. They are described like the services, which the server tells about: see search_monkey_connectors/services.py.
    later: a question that is only asked on the page of the store, once it is there. */
const PLACES = {
  folder: { also: "disk directory docker", help: "", fields: [{ name: "path", label: "Folder", example: "contracts/2026" }],
    steps: [{ title: "Which folder?", fields: ["path"] }] },
  s3: { also: "amazon aws garage cloudflare r2 backblaze b2 minio bucket", usual: true, called: "bucket",
    help: `Give it a key that may only read. Monkeys fetch each document once, index it and keep only its text. They never get the key. ${S3_FOR_CONNECTORS} Leave it out otherwise.`,
    fields: [{ name: "bucket", label: "Bucket", example: "documents" }, { name: "endpoint", label: "Address of the storage", example: "https://s3.example.com", type: "url" },
      { name: "region", label: "Region", hint: "For Garage it is usually garage, and for Cloudflare R2 it is auto.", example: "us-east-1", free: true },
      { name: "prefix", label: "Folder in the bucket", example: "All of it", free: true },
      { name: "key_id", label: "Access key ID", example: "None, for a public bucket", free: true }, { name: "secret_key", label: "Secret key", secret: true, free: true },
      { name: "write_key_id", label: "For connectors: ID of a key that may write", example: "None: connectors cannot put documents here", free: true, later: true },
      { name: "write_secret_key", label: "For connectors: its secret key", secret: true, free: true, later: true }],
    steps: [{ title: "Which bucket?", text: "The page of the bucket shows its name and address, at Amazon, Cloudflare, Backblaze, or in your own Garage.", fields: ["bucket", "endpoint", "region"] },
      { title: "Let Search Monkey in", text: "Make a key that may only list and read this bucket. Leave both empty if everyone may read it.", fields: ["key_id", "secret_key"] }] },
  smb: { also: "smb samba network drive synology qnap", called: "path", help: "Give it a user that may only read. A change here reaches a monkey when it is restarted.",
    fields: [{ name: "host", label: "Server", example: "nas.example.com" }, { name: "path", label: "Share and folder", example: "documents/contracts" },
      { name: "user", label: "User", example: "None, for a share open to guests", free: true }, { name: "password", label: "Password", secret: true, free: true },
      { name: "domain", label: "Windows domain", example: "None", free: true }],
    steps: [{ title: "Which share?", text: "What people type to open it. In \\\\nas\\documents, nas is the server and documents the share.", fields: ["host", "path"] },
      { title: "Let Search Monkey in", text: "Best with an account that may only read. Leave all of it empty if guests may open the share.", fields: ["user", "password", "domain"] }] },
  nfs: { also: "network nas export unix", called: "path",
    help: "The share must be exported to the machine that runs the monkeys, and its files readable for everyone or for user 10001. A change here reaches a monkey when it is restarted.",
    fields: [{ name: "host", label: "Server", example: "nas.example.com" }, { name: "path", label: "Exported folder", example: "/export/documents" },
      { name: "version", label: "NFS version", choices: { 4: "4", 3: "3, for older servers" }, usual: "4" }],
    steps: [{ title: "Have the folder exported", text: "Whoever runs that server exports the folder to the machine that runs Search Monkey. Its files must be readable for everyone, or for user 10001.", fields: [] },
      { title: "Which share?", text: "They can also tell you these.", fields: ["host", "path", "version"] }] },
};
for (const [kind, one] of Object.entries(PLACES)) Object.assign(one, { kind, title: KINDS[kind], tried: true });
let folderNote = ""; // what to say of folders on this server
let store = null; // whose page is open; null for a new one
let allTheStores = [];
let picked = null; // the place that is being added, from PLACES or serviceKinds
let attaches = true; // whether monkeys here can read folders of the server, and shares

// Services that monkeys and connectors read, such as SharePoint. The server says which there are, and what each asks for.
let serviceKinds = {};
const placeKind = () => (store ? (store.service ? serviceKinds : PLACES)[store.kind] : picked);
/** The service whose page is open, or that was picked for a new one; undefined: it is a folder, bucket or share. */
const serviceKind = () => (placeKind()?.service ? placeKind() : undefined);
const kindName = (one) => (one.service ? one.title : KINDS[one.kind]);
const askedFields = () => placeKind().fields.filter((field) => store || !field.later);
const asked = (name) => $(`ask-${name}`); // drawn by drawAsked()
const fieldValue = ({ name, secret, long }) => (secret && !long ? asked(name).value : asked(name).value.trim());
const mayBeNear = () => Boolean(placeKind().own && asked("near").checked);
/** What was filled in, as the server takes it. */
function givenAnswers() {
  const { kind, service } = placeKind();
  const data = kind === "folder" ? {} : { kind, ...(service ? { near: mayBeNear() } : {}) };
  for (const field of askedFields()) if (fieldValue(field) || !field.secret) data[field.name] = fieldValue(field);
  return data;
}

const storeFlow = guided($("store-form"), "store", {
  steps: { kind: ["Place", "store-kinds"], where: ["Connect", "store-connect"], check: ["Check and add", "store-check", "store-fillers"] },
  change: ["store-where"],
  hides: () => (serviceKind() && me?.accounts ? [] : ["store-fillers"]),
  says: { kind: "", where: "Connect and look inside" },
  tries: { where: tryPlace },
  tells: { where: () => ({ title: `Connecting to ${picked.title}`, text: `Search Monkey is looking inside, to show you what it finds.${picked.service ? " This can take a minute." : ""}` }) },
  checks: { check() {
    const name = $("store-name").value.trim();
    return [$("store-name"), allTheStores.some((one) => one.name === name) ? `There is a store called ${name} already. Choose another name.` : ""];
  } },
  yes: () => "Add store",
});

const FILLERS = { all: ["Everyone who sets up monkeys or connectors", "Operators and administrators."], some: ["Only some groups", "And administrators."] };
const writeKey = () => asked("write_key_id");
/** Which groups may put documents in a bucket. A new one is open to all who set up connectors, until someone chooses here. */
function drawFillers() {
  const service = Boolean(serviceKind());
  const shown = me.accounts && atLeast("admin") && (service || (store?.kind === "s3" && writeKey()?.value.trim())); // not there until its fields are drawn
  $("store-fillers-title").textContent = service ? "Who may use it?" : "Who may put documents here";
  $("store-fillers-what").textContent = service ? `Those who may choose it when they set up a monkey or a connector, and with it all that its key can read. They never see the key.${store ? " What uses it already goes on." : ""}`
    : "Those who may choose this bucket when they set up a connector. Connectors that use it already go on.";
  if (store) $("store-fillers").hidden = !shown;
  $("store-groups").hidden = $("store-no-groups").hidden = true;
  if (!shown || chosenKind("store-filled-by") !== "some") return;
  $("store-groups").hidden = false;
  $("store-no-groups").hidden = $("store-groups").children.length > 0;
}

/** One question of a place. settings: what is saved of it. */
function drawAsked(field, settings = {}) {
  const { name, label, hint, choices, secret } = field;
  const several = field.long || field.several;
  const node = element(choices ? "select" : several ? "textarea" : "input", "", ...(choices ? Object.entries(choices).map(([one, text]) => new Option(text, one)) : []));
  node.id = `ask-${name}`;
  node.value = settings[name] || field.usual || "";
  node.required = !field.free && !(secret && store);
  if (!choices) {
    if (several) node.rows = field.long ? 6 : 3;
    else node.type = secret ? "password" : field.type ?? "text";
    node.maxLength = field.long ? 20000 : several ? 4000 : 1000;
    node.autocomplete = secret ? "new-password" : "off";
    node.spellcheck = false;
    const kept = store && secret && (store.service || (name === "write_secret_key" ? store.for_connectors : store.has_secret));
    node.placeholder = kept ? "Empty: it stays" : field.example ?? "";
    if (store?.kind === "folder" || picked?.kind === "folder") node.setAttribute("list", "folder-choices");
  }
  const box = element("label", several ? "wide" : "", field.free ? `${label} (optional)` : label, node);
  if (hint) box.append(element("span", "note", hint));
  return box;
}
function drawNear() {
  const box = element("input");
  box.id = "ask-near";
  box.type = "checkbox";
  box.checked = Boolean(store?.near);
  return element("label", "tick", box, " ", element("span", "", "It is in our own network, and not on the internet", element("br"),
    element("span", "note", "Tick this only for a server that you know. Connectors are otherwise kept out of your network.")));
}
const untried = ({ title, tried }) => (tried ? "" : `Nobody has tried ${title} with a real account yet, so look closely at what is found.`);

/** The page of a store that is there: all of its questions at once. */
function drawStoreFields() {
  const place = placeKind();
  $("store-kind-title").textContent = place.title;
  $("store-save").textContent = store.kind === "folder" ? "Save" : "Save and test";
  $("store-test").hidden = store.kind === "folder" && !store.service;
  $("store-fields").replaceChildren(...askedFields().map((field) => drawAsked(field, store.settings)), ...(place.own ? [drawNear()] : []));
  $("store-help").textContent = place.kind === "folder" ? folderNote : place.help;
  $("store-note").textContent = untried(place);
}

/** The logo of a place, or the letters its name begins with if there is none in logos/. */
const logoOf = ({ kind, title }) => {
  const picture = element("img");
  picture.alt = "";
  picture.draggable = false; // the button around it may be
  picture.onerror = () => picture.replaceWith(title.slice(0, 2));
  picture.src = `/static/logos/${kind}.svg`;
  const node = element("span", "logo", picture);
  node.setAttribute("aria-hidden", "true");
  return node;
};

/** The places to pick from, or those that fit what is typed. A click on one goes straight on. */
function drawPlaces() {
  const own = Object.values(PLACES).filter((one) => attaches || one.kind === "s3");
  const services = Object.values(serviceKinds).filter((one) => one.kind !== "s3"); // which S3 storage leads to
  const words = $("store-find").value.toLowerCase().split(/\s+/).filter(Boolean);
  const shelves = [["Used most", (one) => one.usual], ["More places with files", (one) => one.group === "files" && one.kind !== "sftp"],
    ["More places with pages and messages", (one) => one.group === "pages"], ["Your own servers and storage", () => true]];
  let left = [...services, ...own].filter((one) => words.every((word) => `${one.title} ${one.also ?? ""} ${one.about ?? ""}`.toLowerCase().includes(word)));
  $("store-kind").replaceChildren(...shelves.flatMap(([title, fits]) => {
    const here = left.filter(fits);
    left = left.filter((one) => !here.includes(one));
    return here.length ? [element("h3", "", title), element("div", "places", ...here.map((one) => {
      const node = button(one.title, "", () => pickPlace(one), "place");
      node.prepend(logoOf(one));
      return node;
    }))] : [];
  }));
  $("store-none").hidden = $("store-kind").children.length > 0;
  $("store-no-shares").hidden = attaches;
}
$("store-find").oninput = drawPlaces;
$("store-find").onkeydown = (event) => { if (event.key === "Enter" && $("store-find").value.trim()) $("store-kind").querySelector("button")?.click(); };

function pickPlace(one) {
  if (one !== picked) { // else what was typed there is kept
    picked = one;
    tried = null;
    drawToDo();
    drawFillers();
    watch($("store-form")); // nothing is typed yet
  }
  storeFlow.next();
}

/** What to do at the place, step by step, with each question where its answer is found. */
function drawToDo() {
  const { title, steps, kind, service, own } = picked;
  $("store-mark").replaceChildren(logoOf(picked));
  $("store-connect-title").textContent = `Connect ${title}`;
  say($("store-failed"), "");
  const inSteps = new Set(steps.flatMap((one) => one.fields));
  const rest = askedFields().filter(({ name }) => !inSteps.has(name));
  $("store-setup").replaceChildren(...steps.map((step, i) => {
    const copier = step.copy && navigator.clipboard ? button("Copy", "", () => copy(copier.lastChild, step.copy)) : null;
    const away = step.link && link(step.link.title, step.link.address, "", "");
    if (away) {
      away.target = "_blank";
      away.rel = "noreferrer";
      away.append(" (new tab)");
    }
    const fields = step.fields.map((name) => drawAsked(picked.fields.find((field) => field.name === name)));
    const part = i === 0 && rest.length ? element("details", "", element("summary", "", "Only want a part of it?"), element("div", "pairs hinted", ...rest.map((field) => drawAsked(field)))) : null;
    return element("li", "", element("div", "", ...[element("h3", "", step.title), element("p", "note", step.text ?? folderNote), away && element("p", "", away),
      step.copy && element("p", "exactly", element("code", "", step.copy), ...(copier ? [copier] : [])),
      fields.length && element("div", "pairs hinted", ...fields), part, i === 0 && own && drawNear()].filter(Boolean)));
  }));
  $("store-untried").textContent = untried(picked);
  $("store-ask").hidden = !navigator.clipboard;
  const other = kind === "s3" && serviceKinds.s3;
  $("store-other").hidden = !other;
  $("store-other").replaceChildren(...(!other ? [] : service ? ["Should monkeys answer from this bucket directly? ", button(`Use ${KINDS.s3}`, "", () => swapPlace(PLACES.s3), "plain")]
    : ["Only want a connector to collect from this bucket, and keep copies elsewhere? ", button("Add it for connectors", "", () => swapPlace(other), "plain")]));
}
function swapPlace(one) {
  picked = null;
  storeFlow.start(true);
  pickPlace(one);
}

/** The steps as a message, for whoever looks after the place. */
function stepsAsText() {
  const { title, steps, fields } = picked;
  return [`Please help me connect Search Monkey to ${title}. It lets people here ask questions about the documents, and it only reads.`,
    ...steps.map((step, i) => [`${i + 1}. ${step.title}`, step.text ?? folderNote, step.link?.address, step.copy,
      step.fields.length && `Send me: ${step.fields.map((name) => fields.find((field) => field.name === name).label).join(", ")}`].filter(Boolean).join("\n")),
    "Please send keys and passwords in a safe way, such as a password manager, and not by email."].join("\n\n");
}
$("store-ask-copy").onclick = () => copy($("store-ask-copy"), stepsAsText());

let suggested = ""; // the name that was filled in for them
let tried = null; // what was tried last with success: { data, found }
/** Looks into the place before it is added, and shows what is there. Nothing is saved. */
async function tryPlace(here) {
  const { kind, service, title } = picked;
  const given = givenAnswers();
  const data = JSON.stringify(given);
  say($("store-failed"), "");
  if (tried?.data === data) return true;
  try {
    let { id, found } = await api("/api/trials", "POST", service ? { service: given } : kind === "folder" ? { folder: given.path } : { store: given });
    if (id) found = await foundBy(id, here);
    if (!here()) return false;
    tried = { data, found };
    drawTried(found);
    return true;
  } catch (error) {
    if (!here()) return false;
    if (error.status === 401) return signedOut(), false;
    $("store-failed").replaceChildren(element("strong", "", `${title} could not be opened.`), ` ${error.message.replace(/\.$/, "")}. What you filled in is still there.`);
    $("store-failed").hidden = false;
    $("store-failed").scrollIntoView({ block: "center" });
    return false;
  }
}

function drawTried({ count, more, first = [], top }) {
  const total = count === undefined ? "" : `${more ? "At least " : ""}${plural(count, "document")}`;
  $("store-check-title").textContent = `It works. ${count ? `${total} found` : count === 0 ? "There are no documents in it yet" : top === undefined ? "The folder is there" : `${plural(top, "file or folder").replace(/file or folders$/, "files and folders")} at its top`}`;
  $("store-check-what").textContent = count ? "Do these look like the right ones?"
    : count === 0 ? "You can add it now, and put documents there later. If you expected some, go back and check that Search Monkey may read them."
      : "You can add it now. Monkeys read the documents in it.";
  const rest = count - first.length;
  $("store-samples").hidden = !first.length;
  $("store-samples").replaceChildren(...first.map(({ name }) => element("li", "", name)), ...(rest > 0 ? [element("li", "note", `and ${more ? "at least " : ""}${number(rest)} more`)] : []));
  if (["", suggested].includes($("store-name").value)) $("store-name").value = suggested = freeName();
}

/** A name for the new store, after the site, bucket or folder that it is. */
function freeName() {
  const { kind, called } = picked;
  const said = called || kind === "folder" ? asked(called ?? "path").value : "";
  const text = said.replace(/^\w+:\/\/[^/]*/, "").replace(/[?#].*$/, "").split(/[/\\]/).filter(Boolean).at(-1)
    ?? said.replace(/^\w+:\/\//, "").split(".")[0];
  const plain = (words) => words.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/[^a-z0-9]+/g, "-").slice(0, 44).replace(/^-|-$/g, "");
  const name = plain(text || "") || plain(kind);
  const taken = (one) => allTheStores.some((other) => other.name === one);
  let free = name;
  for (let i = 2; taken(free); i += 1) free = `${name}-${i}`;
  return free;
}

/** The last page of adding one: what to do with it now. */
function showReady(name) {
  $("store-form").hidden = true;
  $("store-ready").hidden = false;
  $("store-ready-mark").replaceChildren(logoOf(picked));
  $("store-ready-title").textContent = `${name} is ready`;
  const connectorsOnly = picked.service && picked.kind === "s3";
  $("store-ready-what").textContent = connectorsOnly ? "Connectors can now collect documents from it."
    : "Any monkey can now answer from its documents. New and changed ones are picked up by themselves.";
  $("store-ready-act").replaceChildren(...(connectorsOnly ? [link("Set up a connector", "#add-connector", "", "button primary")] : [link("Make a monkey from it", `#new/${encodeURIComponent(name)}`, "", "button primary")]),
    link("Back to Document stores", "#folders", ""));
  scrollTo(0, 0);
  $("store-ready-title").focus();
}

// --- connectors: the board on which people put together where documents come from, how often, and where they go

const EVERY = { hour: "Every hour", day: "Every day", week: "Every week", month: "Every month" };
const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const zoneHere = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
// For each kind of step: its group, name and picture, what it is for, and what a new one begins with.
const STEPS = {
  timed: ["start", "On a schedule", "clock", "Starts by itself, and looks for new, changed and deleted documents.", () => ({ every: "week", at: "03:00", day: 0, zone: zoneHere })],
  called: ["start", "When another system calls", "call", "Gives you a private address. Another system, such as a script or an automation tool, calls it when there is something new.", () => ({})],
  asked: ["start", "When I ask", "play", "Collects once, and again whenever you press Collect now.", () => ({})],
  website: ["source", "Website", "web", "Follows the links of a website, and collects its pages and the documents they lead to.", () => ({ address: "" })],
  links: ["source", "List of links", "links", "Collects exactly the pages and files you name, and nothing else.", () => ({ addresses: [] })],
  service: ["source", "Service", "service", "Collects all documents of a service that an administrator has set up, such as SharePoint or Slack.", () => ({ service: "", folder: "" })],
  keep: ["middle", "Keep only some", "keep", "Lets the documents through that fit, and leaves out all others.", () => ({ kinds: [], words: "" })],
  sort: ["middle", "Choose a path", "sort", "Sends the documents that fit one way, and all others the other way.", () => ({ kinds: [], words: "" })],
  markdown: ["middle", "Convert to Markdown", "markdown", "Turns PDFs, Word, PowerPoint and web pages into Markdown, a simple kind of text. It also reads scanned documents, and keeps complicated tables in order.", () => ({})],
  storage: ["storage", "", "store", "", () => ({ store: "", pattern: USUAL_NAME, same: "number", second: "" })],
};
const GROUPS = { start: ["Start", "Start"], source: ["Source", "Source"], middle: ["In between", "In between"], storage: ["Your storage", "Storage"] };
const ONWARD = { start: ["source"], source: ["middle", "storage"], middle: ["middle", "storage"], storage: [] };
const WAYS = { sort: [["fits", "fit"], ["others", "others"]], storage: [] };
const DOCUMENTS = { pdf: "PDF", word: "Word", slides: "PowerPoint", pages: "Web pages", text: "Text and Markdown" };
const USUAL_NAME = "{site}/{folder}/{name}";
const NAME_PARTS = { year: "Year", month: "Month", day: "Day", site: "Site", folder: "Folder at the source", title: "Title", name: "Original name", number: "Number" };
const NAME_CHANGES = { upper: (text) => text.toUpperCase(), lower: (text) => text.toLowerCase(), short: (text) => (text.length > 40 ? text.slice(0, 41).replace(/ [^ ]*$/, "").slice(0, 40) : text) };
const SAME = { number: "Add a number, and keep both", pattern: "Use another pattern for the second one", replace: "Keep only the newer one", skip: "Keep only the first one", stop: "Stop, and save nothing" };
const CONNECTOR_STATE = { good: ["good", "Up to date"], look: ["bad", "Needs a look"], collecting: ["warn", "Collecting"], waiting: ["warn", "Waiting its turn"], stopped: ["off", "Stopped"], new: ["", "New"] };
const FILE_KINDS = { ".html": "web page", ".pdf": "PDF", ".docx": "Word document", ".doc": "Word document", ".pptx": "PowerPoint file", ".md": "Markdown file", ".txt": "text file" };
let connectors = []; // those that this person can open
let othersConnectors = []; // of which an administrator only knows that they are there
let canConvert = false; // whether this server has what turns documents into Markdown
let connectorPlaces = []; // buckets that connectors may put documents in
let connectorServices = []; // services that this person's connectors may collect from
let connector = null; // whose page is open; null for a new one
let dragged = null;
let lookingAt = 0; // which look the page waits for

const connectorState = (one) => element("span", `state ${CONNECTOR_STATE[one.state][0]}`, CONNECTOR_STATE[one.state][1]);
const LEFT = "@"; // the store of a storage step that keeps no copy
const storeTitle = (name) => (name === LEFT ? "Leave where they are" : name ? `Bucket “${name}”` : "Search Monkey");
const addresses = (text) => text.split(/\s+/).filter(Boolean);
const fileKind = (kind, count = 1) => `${FILE_KINDS[kind] ?? `${kind.slice(1).toUpperCase()} file`}${count === 1 ? "" : "s"}`;
const sourcesOf = ({ flow }) => flow.steps.filter((one) => STEPS[one.kind][0] === "source");
const startOf = ({ flow }) => flow.steps.find((one) => STEPS[one.kind][0] === "start");
/** When it starts, in short. */
const startText = ({ kind, every, at, day }) => ({ asked: "Only when asked", called: "When its address is called" }[kind]
  ?? `${every === "week" && at ? `Every ${DAYS[day]}` : EVERY[every]}${every === "month" && at ? ` on day ${day}` : ""}${at && every !== "hour" ? ` at ${at}` : ""}`);
/** The monkeys that answer from it, which only those who look after it are told. */
const usedByText = ({ used_by }) => (!used_by ? "" : used_by.length ? inARow(used_by) : "No monkey yet");
const serviceText = ({ service, folder }) => `${service}${folder ? `/${folder}` : ""}`;
const cameFrom = (one) => sourcesOf(one).map((source) => (source.kind === "service" ? serviceText(source) : source.kind === "website" ? source.address.replace(/^https?:\/\//, "") : plural(source.addresses.length, "link"))).join(", ");

function keepConnectors(found) {
  connectors = found.connectors.filter((one) => one.open);
  othersConnectors = found.connectors.filter((one) => !one.open);
  connectorPlaces = found.places;
  connectorServices = found.services;
  canConvert = found.converts;
}

/** Stops a connector, or starts it again. */
const stopConnector = async (one, problem, done) => {
  if (!one.stopped && !await confirmed(`Stop ${one.title}?`, "It collects nothing until it is started again. What it has collected stays, and monkeys can still answer from it.", "Stop it")) return;
  await attempt(problem, async () => { await done(await api(`/api/connectors/${encodeURIComponent(one.name)}/stopped`, "PUT", { stopped: !one.stopped })); });
};

function drawOthers() {
  paint($("others-list"), othersConnectors.map((one) => [one.name, one.title, one.owner, one.state]), () => {
    const list = element("table");
    drawRows(list, ["Name", "Owner", "State", ""], othersConnectors.map((one) => ({ key: one.name, cells: [one.title, one.owner || "Nobody any more", connectorState(one), actions(
      button(one.stopped ? "Start again" : "Stop", "", () => stopConnector(one, $("others-problem"), followConnectors)),
      button("Give me access", "", async () => {
        if (!await confirmed(`Give yourself access to ${one.title}?`, "You can then see what it collects, change it, and build monkeys on its documents. This is logged, and the other administrators are told.", "Give me access")) return;
        await attempt($("others-problem"), async () => {
          await api(`/api/connectors/${encodeURIComponent(one.name)}/open`, "POST");
          go(`#connectors/${encodeURIComponent(one.name)}`);
        });
      }))] })));
    return [...list.children];
  });
  $("others-connectors").hidden = !othersConnectors.length;
}

function drawConnectors() {
  paint($("connector-list"), connectors.map((one) => [one.name, one.title, cameFrom(one), one.documents, startOf(one), one.state, one.last_at, one.used_by, one.changes]), () => {
    const list = element("table");
    drawRows(list, ["Name", "From", "Documents", "Looks for changes", "Used by", "State", ""], connectors.map((one) => ({
      key: one.name, href: `#connectors/${encodeURIComponent(one.name)}`,
      cells: [one.title, cameFrom(one), number(one.documents), startText(startOf(one)), usedByText(one), connectorState(one),
        actions(link(one.changes ? "Edit" : "Open", `#connectors/${encodeURIComponent(one.name)}`, one.changes ? "edit" : ""))] })));
    return [...list.children];
  });
  $("connector-list").hidden = !connectors.length;
  $("no-connectors").hidden = connectors.length > 0;
  drawOthers();
}

async function openConnectors() {
  say($("others-problem"), "");
  keepConnectors(await api("/api/connectors"));
  drawConnectors();
}

/** They change by themselves, so the list and the page of one are asked for again. */
let following = false;
async function followConnectors() {
  if (following) return;
  following = true;
  try {
    const here = shownPlace;
    const found = await api("/api/connectors");
    if (here !== shownPlace) return;
    keepConnectors(found);
    if (view().name === "connectors") return drawConnectors();
    connector = connector && (connectors.find((one) => one.name === connector.name) ?? connector);
    drawConnectorNow();
  } catch (error) {
    if (error.status === 401) signedOut(); // anything else, the next poll says
  } finally {
    following = false;
  }
}

async function openConnector({ id }) {
  const here = shownPlace;
  const found = await api("/api/connectors");
  if (here !== shownPlace) return false;
  keepConnectors(found);
  const one = id === undefined ? null : connectors.find((some) => some.name === id);
  if (one === undefined) return say($("problem"), othersConnectors.some((some) => some.name === id) ? "This connector is not shared with you. You can give yourself access under Connectors."
    : `There is no connector called ${id}, or it is not shared with you.`), false;
  connector = one;
  lookingAt += 1;
  $("connector-title").textContent = one ? one.title : "New connector";
  $("connector-crumb").textContent = `› ${one ? one.title : "New"}`;
  const may = !one || one.changes;
  $("connector-what").textContent = one ? `What this connector collects, and how it is doing. ${may ? "Change its flow, then press Save." : "You can build monkeys on it. Only its owner, and those they let change it, can change it."}`
    : `A connector brings documents in from somewhere else and keeps them up to date. Click where they come from, such as a website. The rest is already there, and you can add as many steps as you need.${me.accounts ? " Only you can use it until you share it." : ""}`;
  for (const [node, shown] of [["connector-now", one], ["connector-save", one && may], ["connector-away", one?.decides], ["connector-share", one && me.accounts], ["connector-begin", !one], ["connector-describe", false]]) $(node).hidden = !shown;
  $("connector-form").querySelector(".cancel").hidden = !one || !one.changes;
  $("connector-name").value = one?.title ?? "";
  $("connector-name").readOnly = !may;
  $("connector-studio").inert = !may;
  $("canvas-tidy").hidden = !may;
  $("connector-may").checked = false;
  $("connector-draft").hidden = !(draft && !one);
  const buckets = (one?.stores ?? []).filter((store) => store && store !== LEFT).map(storeTitle);
  $("connector-goes").textContent = buckets.length ? `The documents that it put in ${inARow(buckets)} stay there. Everyone who may build a monkey on a whole bucket can then use them.` : "The documents that it collected are deleted too. This cannot be done while monkeys use it.";
  say($("connector-problem"), "");
  drawLibrary();
  offerDrawing();
  canvas.show(one ? one.flow : { steps: [{ id: "start", kind: "timed", ...STEPS.timed[4](), x: 24, y: 24 }, { id: "storage", kind: "storage", ...STEPS.storage[4](), x: 24 + 2 * CARD.apart, y: 24 }], lines: [] });
  drawStep(null);
  const [from, more] = canvas.steps.filter((step) => groupOf(step) === "source");
  if (from && !more) canvas.choose(from.id); // the box that people most often change
  drawHint();
  $("connector-state").hidden = !one;
  if (one) drawConnectorNow();
  if (one && me.accounts) drawShared();
  $("connector-used").hidden = !one?.used_by;
  if (one?.used_by) $("connector-used").textContent = `Used by: ${usedByText(one)}`;
  drawAddress();
  watch($("connector-form"));
}

/** The address that starts it, which is only known here right after it was made. */
function drawAddress(made = "") {
  $("connector-address").hidden = !connector?.changes || startOf(connector).kind !== "called";
  const has = connector?.has_address;
  $("address-now").textContent = made ? "Copy it now. It is not shown again." : has ? "It has an address, which was shown when it was made. If nobody has it any more, or someone has it who should not, make a new one." : "It has no address yet, so nothing can call it.";
  $("address-made").hidden = !made;
  $("address-text").textContent = made;
  $("address-try").textContent = made ? `curl -X POST ${made}` : "";
  $("address-copy").hidden = !made || !navigator.clipboard;
  $("address-new").textContent = has ? "Make a new address" : "Make the address";
  $("address-new").classList.toggle("primary", !has);
}
$("address-copy").onclick = () => copy($("address-copy"), $("address-text").textContent);
$("address-new").onclick = async () => {
  const one = connector;
  if (one.has_address && !await confirmed("Make a new address?", "The one from before stops working at once. Whatever calls it needs the new one.", "Make a new one")) return;
  await attempt($("connector-problem"), async () => {
    const { address } = await api(`/api/connectors/${encodeURIComponent(one.name)}/address`, "POST");
    if (connector?.name !== one.name) return;
    connector.has_address = true;
    drawAddress(address);
  });
};

function drawShared() {
  const { owner, groups, people, editor_groups, editor_people, decides } = connector;
  $("connector-owner").textContent = `Owner: ${owner === me.user ? "you" : owner || "nobody any more"}.${decides ? "" : " Only the owner and administrators decide who can use it."}`;
  $("connector-add").hidden = !decides;
  const rows = [...groups.map((who) => sharedRow("access", who)), ...people.map((who) => sharedRow("people", who)),
    ...editor_groups.map((who) => sharedRow("access", who, "change")), ...editor_people.map((who) => sharedRow("people", who, "change"))];
  $("connector-shared").replaceChildren(...rows);
  $("connector-alone").hidden = rows.length > 0;
  $("connector-names").hidden = true;
  if (!decides) return;
  tellWhere($("connector-names"));
  attempt($("connector-problem"), offerNames);
}

function sharedRow(setting, who, may = "use") {
  const row = element("li", "source");
  const kind = element("select", "", ...Object.entries(KINDS_OF_WHO).map(([value, text]) => new Option(text, value)));
  const name = element("select", "who");
  const level = element("select", "", new Option("Use it in monkeys", "use"), new Option("Use and change it", "change"));
  kind.value = setting;
  level.value = may;
  level.className = "may";
  name.required = true;
  offer(name, setting, who);
  kind.onchange = () => offer(name, kind.value, "");
  row.append(element("label", "", "Kind", kind), element("label", "", "Name", name), element("label", "", "They can", level));
  if (connector.decides) row.append(button("Remove", "", () => { row.remove(); $("connector-alone").hidden = $("connector-shared").children.length > 0; }));
  else kind.disabled = name.disabled = level.disabled = true;
  return row;
}
$("connector-add").onclick = () => {
  $("connector-shared").append(sharedRow(names && !names.access.length ? "people" : "access", ""));
  $("connector-alone").hidden = true;
  $("connector-shared").lastElementChild.querySelector(".who").focus();
};

/** The groups and people that are chosen now. */
function sharedWith() {
  const found = { groups: [], people: [], editor_groups: [], editor_people: [] };
  const seen = new Set();
  for (const row of $("connector-shared").children) {
    const who = row.querySelector(".who").value;
    const kind = row.querySelector("select").value === "access" ? "groups" : "people";
    if (!who) throw new Error("Choose who to share it with, or remove the empty row.");
    if (seen.has(`${kind} ${who}`)) throw new Error(`${who} is there twice.`);
    seen.add(`${kind} ${who}`);
    found[row.querySelector(".may").value === "change" ? `editor_${kind}` : kind].push(who);
  }
  return found;
}

/** How the last run went, or how far this one is. */
function drawConnectorNow() {
  if (!connector) return;
  const one = connector;
  paint($("connector-state"), [one.name, one.state], () => [connectorState(one)]);
  const busy = one.state === "collecting" || one.state === "waiting";
  const kept = one.stopped === "admin" && !atLeast("admin"); // stopped, for others to start
  const { done = 0, total } = one.progress ?? {};
  $("connector-now-title").textContent = one.state === "collecting" && one.progress?.converts ? `Converting to Markdown: ${number(done)} of ${plural(total, "document")}`
    : one.state === "collecting" ? `Collecting: ${total ? `${number(done)} of ${plural(total, "document")}` : `${plural(done, "document")} so far`}`
    : one.state === "waiting" ? "It starts in a moment" : one.state === "look" ? (one.documents ? "The last run had a problem" : "The last run did not work") : one.stores.every((store) => store === LEFT) ? `${plural(one.documents, "document")}, left where ${one.documents === 1 ? "it is" : "they are"}`
    : one.documents === 1 ? "1 document is here" : `${number(one.documents)} documents are here`;
  paint($("connector-about"), [one.state, one.stopped, one.note, one.last, one.last_at, one.next_at, one.documents, done, total, one.progress?.converts, one.progress?.now, Math.floor(Date.now() / 60000)], () => {
    const { last } = one;
    const shown = [];
    if (busy) {
      const { now, since } = one.progress ?? {};
      const minutes = since ? Math.floor((Date.now() / 1000 - since) / 60) : 0;
      if (now || since) shown.push(element("p", "note", [now && `Reading ${now.replace(/^https?:\/\//, "")}`, since && `Running for ${minutes < 1 ? "less than a minute" : plural(minutes, "minute")}`].filter(Boolean).join(" · ")));
    }
    if (busy) shown.push(element("p", "", element("strong", "", "You can leave this page. "), `${{ asked: "It collects once.", called: "It collects again whenever its address is called." }[startOf(one).kind] ?? `New and changed documents arrive by themselves, ${EVERY[startOf(one).every].toLowerCase()}.`}`));
    if (busy) {
      const bar = element("progress", "far");
      if (total) [bar.max, bar.value] = [total, done]; // else it only moves
      bar.setAttribute("aria-label", one.progress?.converts ? "Documents converted" : "Documents collected");
      if (one.progress?.converts) shown.push(element("p", "note", "This takes about ten seconds for each page. The documents are in the storage when all of them are done."));
      shown.push(bar);
    }
    if (one.stopped) shown.push(element("p", "note", `It is stopped${one.stopped === "admin" ? " by an administrator" : ""}, and collects nothing until ${kept ? "an administrator starts it again" : "it is started again"}. Monkeys can still answer from what is here.`));
    if (!busy) {
      if (one.note) shown.push(element("p", "trouble", one.note));
      if (one.state === "look") shown.push(element("p", "", `${one.documents ? `${plural(one.documents, "document")} ${one.documents === 1 ? "is" : "are"} here. ` : ""}To put it right, change the flow below, or say what to change, then press Save.${one.stopped ? "" : " To try again as it is, press Collect now."}`));
      const more = last.added === undefined ? "" : ` ${number(last.added)} new, ${number(last.changed)} changed, ${number(last.removed)} removed.`;
      if (one.last_at) shown.push(element("p", "note", `Last looked: ${ago(one.last_at)}.${more}${one.next_at && !one.stopped ? ` It looks again on ${date(one.next_at)}.` : ""}`));
      if (last.later) shown.push(element("p", "note", `There was no time to convert ${plural(last.later, "document")}. The next time does those.`));
      if (last.filtered) shown.push(element("p", "note", `${plural(last.filtered, "document")} did not fit the steps on the way.`));
      shown.push(...leftOut(last.left_out), ...failures(last), ...failures({ failed: last.clashed, failures: last.clashes }, "left out, because another document has the name"));
    }
    const buttons = [];
    if (one.documents) buttons.push(link("Create a monkey from these", `#new/${encodeURIComponent(one.name)}`, "", "button primary"));
    if (!busy && !one.stopped && one.changes) buttons.push(button("Collect now", "refresh", () => collectNow({})));
    if (!kept && (one.changes || atLeast("admin"))) buttons.push(button(one.stopped ? "Start again" : "Stop", "", () => stopConnector(one, $("connector-problem"), (now) => { connector = now; drawConnectorNow(); })));
    if (!busy && !one.stopped && last.held && one.changes) buttons.push(button(`Remove the ${number(last.held)} that are gone`, "", async () => {
      if (await confirmed("Remove them?", `The site no longer has ${number(last.held)} documents. They are removed here too, and monkeys forget them.`, "Remove them")) await collectNow({ remove: true });
    }));
    return [...shown, element("div", "actions", ...buttons)];
  });
}

function leftOut(counts = {}) {
  const some = Object.entries(counts).map(([kind, count]) => (kind.startsWith(".") ? `${number(count)} ${kind.slice(1).toUpperCase()}` : `${number(count)} ${kind}`));
  return some.length ? [element("p", "note", `Left out, because monkeys cannot read them: ${inARow(some)}.`)] : [];
}

function failures({ failed = {}, failures: count = 0 }, what = "could not be read") {
  const rows = Object.entries(failed);
  if (!rows.length) return [];
  const box = element("details", "", element("summary", "", `${number(count)} ${what}`));
  box.append(element("ul", "", ...rows.map(([address, why]) => element("li", "", address, element("br"), element("span", "note", why)))));
  return [box];
}

/** was: when it last collected, before this. */
const expectDocuments = ({ name, title }, was = null) => notify.expect("collecting", { id: name, name: title, was, link: `/#connectors/${encodeURIComponent(name)}` });

const collectNow = (body) => attempt($("connector-problem"), async () => {
  const was = connector.last_at ?? null;
  connector = await api(`/api/connectors/${encodeURIComponent(connector.name)}/collect`, "POST", body);
  expectDocuments(connector, was);
  drawConnectorNow();
});

// --- a flow that a model draws from a description

let drawingNow = 0; // counts up, so that a reply that nobody waits for any more is dropped
let beforeDrawing = null; // what was on the canvas

async function offerDrawing() {
  const mine = drawingNow += 1;
  beforeDrawing = null;
  $("describe-text").value = "";
  $("describe-text").placeholder = connector ? "Such as: check every day, and leave out web pages" : "Such as: every night, get the PDFs from www.example.com/planning";
  $("describe-back").hidden = true;
  $("describe-said").replaceChildren();
  // Without a model, there is nothing to offer, and the steps are there anyway.
  const { provider, model } = await api("/api/drawings").catch(() => ({}));
  if (mine !== drawingNow || !provider) return;
  $("describe-what").textContent = `A model draws or changes the flow, and you check it before anything ${connector ? "is saved" : "starts"}. ${provider} (${model}) reads what you write, the flow and the names of your storage, but no documents.`;
  $("connector-describe").hidden = false;
}

const addressesOf = (flow) => flow.steps.filter((one) => one.kind === "website").map((one) => one.address);

$("describe-draw").onclick = async () => {
  const description = $("describe-text").value.trim();
  const turn = element("div", "turn");
  const tell = (text, kind = "") => turn.append(element("p", kind, text));
  $("describe-said").append(turn);
  if (!description) return tell("Say first what it should do.");
  const mine = drawingNow += 1;
  tell(description, "you");
  const stop = () => {
    drawingNow += 1;
    tell("Stopped. Nothing was changed.");
  };
  const was = { flow: structuredClone(canvas.flow), title: $("connector-name").value };
  const there = canvas.steps.some((one) => groupOf(one) === "source");
  try {
    const { title, flow, cannot } = await waitFor({ title: there ? "Changing your flow" : "Drawing your flow", text: "A model reads what you wrote and chooses the steps. This takes from a few seconds to a minute or two.", stop },
      () => api("/api/drawings", "POST", { description, zone: zoneHere, ...(there && { flow: was.flow }) }));
    if (mine !== drawingNow) return;
    beforeDrawing = was;
    putOnCanvas(flow);
    if (title && !connector && !was.title) $("connector-name").value = title;
    $("describe-back").hidden = false;
    $("describe-text").value = "";
    tell(`Done. Models make mistakes, so check each box. ${connector ? "Press Save to keep it." : "Nothing has started yet."}`);
    if (cannot) tell(`Left out: ${cannot}`, "trouble");
  } catch (error) {
    if (error.status === 401) return signedOut();
    if (mine === drawingNow) tell(error.message, "trouble");
    return;
  }
  await checkDrawn(mine, turn, addressesOf(was.flow));
};
$("describe-text").onkeydown = (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    $("describe-draw").click();
  }
};
$("describe-back").onclick = () => {
  putOnCanvas(beforeDrawing.flow, false);
  $("connector-name").value = beforeDrawing.title;
  beforeDrawing = null;
  $("describe-back").hidden = true;
  $("describe-said").append(element("div", "turn", element("p", "", "Undone. The flow is as it was before.")));
};

/** Looks at each website of a drawn flow, so that people see whether it works. Nothing is collected. */
async function checkDrawn(mine, turn, known) {
  for (const site of canvas.steps.filter((one) => one.kind === "website" && isReady(one) && !known.includes(one.address))) {
    if (mine !== drawingNow) return;
    const about = element("div", "", element("p", "note", `Checking ${site.address}:`));
    const stop = () => {
      drawingNow += 1;
      about.append(element("p", "", "Stopped. The flow is drawn, but was not checked."));
    };
    try {
      turn.append(about);
      const found = await waitFor({ title: "Checking the website", text: `Search Monkey is looking at what is at ${site.address}. Nothing is collected. This can take a minute.`, stop },
        () => seek(site.id, () => mine === drawingNow));
      if (mine === drawingNow) about.append(...drawFound(found));
    } catch (error) {
      if (error.status === 401) return signedOut();
      if (mine === drawingNow) about.append(element("p", "trouble", error.message));
    }
  }
}

/** What a source of the flow on the canvas has. null if wanted() says that nobody waits for it any more. */
async function seek(source, wanted) {
  const { id } = await api("/api/looks", "POST", { flow: canvas.flow, source });
  let found = null;
  while (!found && wanted() && me) {
    await new Promise((done) => { setTimeout(done, 1500); });
    if (wanted()) ({ found } = await api(`/api/looks/${id}`));
  }
  return found;
}
function putOnCanvas(flow, tidy = true) {
  canvas.show(flow);
  if (tidy) canvas.tidy();
  canvas.draw();
  drawStep(null);
  drawHint();
}

// --- the flow

const groupOf = (step) => STEPS[step.kind][0];
const waysOf = (step) => WAYS[step.kind] ?? [["", ""]];
const isReady = (step) => !troubleOf(step);
/** What a step still needs, or "". */
function troubleOf({ kind, ...step }) {
  if (kind === "website") return step.address.trim() ? "" : "Enter the address of the website.";
  if (kind === "service") return step.service ? "" : "Choose the service.";
  if (kind === "links") return step.addresses.length ? "" : "Enter the links.";
  if (kind === "markdown") return canConvert ? "" : "This server cannot convert yet. Whoever runs it can add that with ./monkey up --with-converter.";
  if (kind === "keep" || kind === "sort") return step.kinds.length || step.words.replace(/[\s,;]/g, "") ? "" : "Say which documents fit.";
  return kind === "storage" ? wrongName(step.pattern) || (step.same === "pattern" ? wrongName(step.second) : "") : "";
}
const serviceTitle = (name) => { const one = connectorServices.find((some) => some.name === name); return one ? `${one.title} “${name}”` : name ? `Service “${name}”` : STEPS.service[1]; };
const stepTitle = (step) => (groupOf(step) === "storage" ? (step.store === LEFT ? "Left where they are" : step.store ? "Saved in a bucket" : "Saved here") : step.kind === "service" ? serviceTitle(step.service) : STEPS[step.kind][1]);
function stepNote(step) {
  if (!isReady(step)) return groupOf(step) === "storage" ? "Look at the name of the files" : step.kind === "markdown" ? "Not on this server yet" : "Not set up yet";
  if (groupOf(step) === "start") return startText(step);
  if (groupOf(step) === "storage") return step.store === LEFT ? "Nothing is copied" : step.store ? `“${step.store}”` : `On this ${me.desktop ? "computer" : "server"}`;
  if (step.kind === "website") return step.address.trim().replace(/^https?:\/\//, "");
  if (step.kind === "markdown") return "Also scanned documents";
  if (step.kind === "service") return step.folder.trim() || connectorServices.find((one) => one.name === step.service)?.where || "All of it";
  if (step.kind === "links") return plural(step.addresses.length, "link");
  return [step.kinds.map((kind) => DOCUMENTS[kind]).join(", "), step.words.trim()].filter(Boolean).join(": ");
}

const canvas = new Canvas($("canvas"), {
  about: (step) => ({ title: stepTitle(step), note: stepNote(step), picture: STEPS[step.kind][2], group: groupOf(step), words: GROUPS[groupOf(step)][1], ways: waysOf(step), wrong: !isReady(step) }),
  fits: (from, to) => ONWARD[groupOf(from)].includes(groupOf(to)),
  changed: () => { drawStep(canvas.step(canvas.chosen) ?? null); drawHint(); },
  picked: (step) => { drawStep(step); drawHint(); },
});
$("canvas-tidy").onclick = () => { canvas.tidy(); canvas.draw(); drawHint(); };

const OFFERED = { sharepoint: "SharePoint", google_drive: "Google Drive", sftp: "SFTP", slack: "Slack" }; // shown to add, until added
let wantedPlace = null; // the service that was clicked, for the form that adds it

function drawLibrary() {
  const tiles = (group) => (group === "storage" ? ["", LEFT, ...connectorPlaces].map((store) => ({ kind: "storage", title: storeTitle(store), more: { store } }))
    : Object.keys(STEPS).filter((kind) => STEPS[kind][0] === group && kind !== "service").map((kind) => ({ kind, title: STEPS[kind][1] }))
      .concat(group === "source" ? connectorServices.map(({ name }) => ({ kind: "service", title: serviceTitle(name), more: { service: name } })) : []));
  // Administrators see what could be added, beside what is there. A click goes to adding it.
  const offer = (title, kind) => {
    const node = button(title, "", () => { wantedPlace = kind; go("#add-store"); }, "part offer");
    if (kind) node.prepend(logoOf({ kind, title: title.slice(2) }));
    return node;
  };
  const more = atLeast("admin")
    ? [...Object.entries(OFFERED).filter(([kind]) => !connectorServices.some((one) => one.kind === kind)).map(([kind, title]) => offer(`+ ${title}`, kind)),
      offer("More services…")]
    : connectorServices.length ? [] : [element("p", "note", "An administrator can add services here, such as SharePoint or Slack.")];
  $("library").replaceChildren(...Object.entries(GROUPS).map(([group, [title]]) => element("div", "shelf", element("h3", "", title), ...tiles(group).map((tile) => {
    const service = connectorServices.find(({ name }) => name === tile.more?.service);
    const node = button(tile.title, service ? "" : STEPS[tile.kind][2], () => addStep(tile), service ? "part with-logo" : "part");
    if (service) node.prepend(logoOf(service));
    node.draggable = true;
    node.ondragstart = (event) => { dragged = tile; event.dataTransfer.setData("text/plain", tile.title); event.dataTransfer.effectAllowed = "copy"; };
    node.ondragend = () => { dragged = null; $("canvas").classList.remove("over"); };
    return node;
  }), ...(group === "source" ? more : []))));
}

/** at: where it was dropped. A click puts it where it most likely belongs. */
function addStep({ kind, more = {} }, at = null) {
  const group = STEPS[kind][0];
  const { steps } = canvas;
  const fresh = { kind, ...STEPS[kind][4](), ...more };
  const of = (one) => steps.filter((step) => groupOf(step) === one);
  const [start] = of("start");
  const only = of("storage").length === 1 ? of("storage")[0] : null;
  if (group === "start" && start) { // there is one, so this takes its place
    for (const key of Object.keys(start)) if (!["id", "x", "y"].includes(key)) delete start[key];
    Object.assign(start, fresh);
    return settled(start);
  }
  if (group === "storage" && !at && only && !canvas.loose().some(([step]) => groupOf(step) !== "start")) {
    only.store = more.store;
    return settled(only);
  }
  const before = canvas.step(canvas.chosen);
  const step = canvas.add({ ...fresh, ...(at && { x: Math.max(0, Math.round(at.x - CARD.width / 2)), y: Math.max(0, Math.round(at.y - CARD.height / 2)) }) });
  const ways = () => canvas.loose().filter(([one]) => one !== step && ONWARD[groupOf(one)].includes(group));
  if (at) canvas.dropped(step);
  if (group === "start") for (const one of of("source")) canvas.join(step.id, "", one.id);
  else if (group === "source") {
    if (start) canvas.join(start.id, "", step.id);
    const other = steps.find((one) => groupOf(one) === "source" && one !== step && canvas.out(one.id).length);
    const next = other ? canvas.out(other.id)[0].to : (steps.find((one) => ["middle", "storage"].includes(groupOf(one)) && !canvas.into(one.id).length) ?? only)?.id;
    if (next && canvas.mayJoin(step.id, next)) canvas.join(step.id, "", next);
  } else if (!canvas.into(step.id).length) {
    if (group === "middle" && !at) {
      // After the step that is open, or else in front of the storage.
      const lines = before && canvas.out(before.id).length && groupOf(before) !== "start" ? canvas.out(before.id).slice(0, 1) : only ? canvas.into(only.id) : [];
      if (lines.length) canvas.between(lines, step);
    }
    if (!canvas.into(step.id).length && ways().length) canvas.join(ways()[0][0].id, ways()[0][1], step.id);
  }
  if (!at) canvas.tidy();
  settled(step);
}

function settled(step) {
  canvas.choose(step.id);
  canvas.cardOf(step.id).scrollIntoView({ block: "nearest", inline: "nearest" });
  $("part-fields").querySelector("input, textarea, select")?.focus();
}

$("canvas").ondragover = (event) => {
  if (!dragged) return;
  event.preventDefault();
  $("canvas").classList.add("over");
};
$("canvas").ondragleave = (event) => { if (!$("canvas").contains(event.relatedTarget)) $("canvas").classList.remove("over"); };
$("canvas").ondrop = (event) => {
  event.preventDefault();
  $("canvas").classList.remove("over");
  if (dragged) addStep(dragged, canvas.point(event));
  dragged = null;
};

// --- the settings of a step

const labelled = (text, field) => element("label", "", text, field);
function chooser(options, value, changed) {
  const field = element("select", "", ...Object.entries(options).map(([one, text]) => new Option(text, one)));
  field.value = value;
  field.onchange = () => changed(field.value);
  return field;
}
function typed(tag, value, placeholder, changed) {
  const field = element(tag);
  Object.assign(field, { value, placeholder, spellcheck: false, autocomplete: "off" });
  field.oninput = () => changed(field.value);
  return field;
}

/** The settings of the step that was clicked; null: none. */
function drawStep(step) {
  lookingAt += 1;
  $("connector-part").hidden = !step;
  $("connector-pick").hidden = Boolean(step);
  $("part-look").hidden = !step || groupOf(step) !== "source";
  forgetLook();
  if (!step) return $("part-fields").replaceChildren();
  const storage = groupOf(step) === "storage";
  $("part-title").textContent = stepTitle(step);
  $("part-what").textContent = !storage ? STEPS[step.kind][3] : step.store === LEFT
    ? "The files stay at their source and no copy is kept. A monkey reads each one once to learn it, and fetches it again when someone opens it. If the source is away, people see the text the monkey read."
    : step.store
    ? "A bucket that an administrator opened for connectors. The documents get a folder of their own in it, and monkeys read them from there."
    : `Keeps a copy of the documents on this ${me.desktop ? "computer" : "server"}. To use them, make a monkey from this connector. It works as it is; change the names of the files if you like.`;
  // The card says what the settings are, so it is drawn again while someone types.
  const set = (more, again = false) => {
    Object.assign(step, more);
    canvas.draw();
    drawHint();
    if (again) drawStep(step);
  };
  const fields = { timed: timedFields, called: calledFields, website: sourceFields, links: sourceFields, service: serviceFields, keep: fitFields, sort: fitFields, markdown: convertFields, storage: storageFields }[step.kind]?.(step, set) ?? [];
  $("part-fields").replaceChildren(...fields, ...onwardFields(step));
}
$("part-remove").onclick = () => { canvas.remove(canvas.chosen); drawHint(); };

function timedFields(step, set) {
  const time = typed("input", step.at, "", (at) => set({ at }));
  time.type = "time";
  const day = step.every === "week" ? labelled("On", chooser(Object.fromEntries(DAYS.map((name, i) => [i, name])), step.day ?? 0, (value) => set({ day: Number(value) })))
    : labelled("On day", chooser(Object.fromEntries(Array.from({ length: 28 }, (_, i) => [i + 1, i + 1])), step.day ?? 1, (value) => set({ day: Number(value) })));
  return [element("div", "pairs", labelled("How often", chooser(EVERY, step.every, (every) => set({ every, day: every === "week" ? 0 : every === "month" ? 1 : null }, true))),
    ...(step.every === "week" || step.every === "month" ? [day] : []), ...(step.every === "hour" ? [] : [labelled("At", time)])),
  element("p", "note", `It also collects as soon as you set it up.${step.every === "hour" ? "" : ` Times are those of ${step.zone.replaceAll("_", " ")}.${step.at ? "" : " Without a time, it starts so long after the last run."}`}`)];
}

function calledFields() {
  const now = connector && startOf(connector).kind === "called";
  return [element("p", "note", now ? "Its address is further down on this page." : `You get the address on this page once ${connector ? "this is saved" : "it is set up"}. It also collects as soon as you set it up.`)];
}

function sourceFields(step, set) {
  const website = step.kind === "website";
  const field = typed(website ? "input" : "textarea", website ? step.address : step.addresses.join("\n"), website ? "https://www.example.com/planning" : "https://www.example.com/budget.pdf",
    (text) => { set(website ? { address: text } : { addresses: addresses(text) }); lookingAt += 1; forgetLook(); });
  if (!website) field.rows = 5;
  field.onkeydown = (event) => { if (website && event.key === "Enter") { event.preventDefault(); $("look").click(); } };
  return [labelled(website ? "Address" : "Links, one on each line", field),
    element("p", "note", website ? "Only pages below this address are collected, and the documents they lead to on the same site."
      : "Links to pages work too. Only that page is then collected, and not what it leads to.")];
}

function serviceFields(step, set) {
  const one = connectorServices.find(({ name }) => name === step.service);
  const names = Object.fromEntries([...(step.service && !one ? [step.service] : []), ...connectorServices.map(({ name }) => name)].map((name) => [name, serviceTitle(name)]));
  const again = () => { lookingAt += 1; forgetLook(); };
  return [labelled("Service", chooser(names, step.service, (service) => set({ service, folder: "" }, true))),
    ...(one?.folders || step.folder ? [labelled("Only this folder (optional)", typed("input", step.folder, "Reports/2026", (folder) => { set({ folder }); again(); }))] : []),
    element("p", "note", one ? `It collects from: ${one.where}. Folders below come too, and only documents that monkeys can read. ${one.folders ? "" : "What is collected there is chosen where the service was added. "}`
      : "This service is not open to you. The flow still works, but you cannot choose another folder in it.")];
}

function fitFields(step, set) {
  const ticks = element("div", "ticks", ...Object.entries(DOCUMENTS).map(([kind, text]) => {
    const box = element("input");
    Object.assign(box, { type: "checkbox", checked: step.kinds.includes(kind) });
    box.onchange = () => set({ kinds: Object.keys(DOCUMENTS).filter((one) => (one === kind ? box.checked : step.kinds.includes(one))) });
    return element("label", "tick", box, ` ${text}`);
  }));
  return [element("fieldset", "", element("legend", "", "Documents that fit are of one of these kinds"), ticks),
    labelled("And their name, title or folder has one of these words (optional)", typed("input", step.words, "housing, homes", (words) => set({ words }))),
    element("p", "note", "Without a tick, every kind fits. Words also find longer ones that begin with them: house finds houses.")];
}

function convertFields() {
  return [element("p", canConvert ? "note" : "trouble", canConvert
    ? "Use it for scanned documents and for complicated tables. Monkeys read ordinary documents just as well without it. It is slow: count on about ten seconds for each page, the first time only. Only the Markdown is kept, not the original. Text and Markdown files pass through as they are."
    : "This server cannot convert yet. Whoever runs it can add that with ./monkey up --with-converter. It takes a few GB of disk, and 4 GB of memory while it works.")];
}

function storageFields(step, set) {
  if (step.store === LEFT) return [element("p", "note", "Nothing to set up. The files keep the names and folders they have.")];
  const converted = canvas.steps.some((one) => one.kind === "markdown");
  const example = element("p", "note example");
  const show = () => {
    const wrong = wrongName(step.pattern) || (step.same === "pattern" && wrongName(step.second));
    example.className = wrong ? "bad" : "note example";
    example.textContent = wrong || `For example: ${exampleName(step.pattern)}${step.same === "pattern" ? `, and for the second one: ${exampleName(step.second)}` : ""}`;
  };
  const patternField = (label, key) => {
    const field = typed("input", step[key], USUAL_NAME, (text) => { set({ [key]: text }); show(); });
    field.className = "pattern";
    const add = element("div", "pieces", ...Object.entries(NAME_PARTS).map(([part, text]) => button(text, "", () => {
      const at = field.selectionStart ?? field.value.length;
      field.setRangeText(`{${part}}`, at, field.selectionEnd ?? at, "end");
      field.oninput();
      field.focus();
    })));
    return [labelled(label, field), add];
  };
  show();
  return [...(converted ? [element("p", "note", "Markdown is a new file, so it is saved here. The originals are not copied; they stay at their source.")] : []), ...patternField("How files are named", "pattern"),
    element("p", "note", "Click a part to put it in. A slash makes a folder. Your own words can stand between the parts, and {title|upper}, {title|lower} or {title|short} change a part."),
    labelled("If two documents get the same name", chooser(SAME, step.same, (same) => set({ same, second: same === "pattern" ? step.second || "{folder}-{name}" : "" }, true))),
    ...(step.same === "pattern" ? [...patternField("Name of the second one", "second"), element("p", "note", "If that name is taken too, it gets a number.")] : []), example,
    element("p", "note", "A new version of a document always takes the place of its older one. After a change of the names, all documents are collected again.")];
}

/** The lines, for those who do not pull them on the canvas. */
function onwardFields(step) {
  const to = canvas.steps.filter((one) => canvas.mayJoin(step.id, one.id));
  const name = (one) => `${stepTitle(one)}${isReady(one) && groupOf(one) !== "start" ? `: ${stepNote(one)}` : ""}`;
  if (groupOf(step) === "start" || !to.length) return [];
  return [element("div", "pairs", ...waysOf(step).map(([way, text]) => labelled(text ? `Those that ${text === "fit" ? "fit" : "do not fit"} go on to` : "Goes on to",
    chooser({ "": "Nowhere yet", ...Object.fromEntries(to.map((one) => [one.id, name(one)])) }, canvas.out(step.id, way)[0]?.to ?? "", (id) => { canvas.join(step.id, way, id); canvas.draw(); drawHint(); }))))];
}

// --- names of files. What is used is made by flow.py of the connectors; this only shows an example, and what is wrong.

function wrongName(pattern) {
  const parts = [...pattern.matchAll(/\{([^{}]*)\}/g)].map(([, inside]) => inside.split("|").map((one) => one.trim()));
  const unknown = parts.find(([part, ...changes]) => !Object.hasOwn(NAME_PARTS, part) || changes.some((one) => !Object.hasOwn(NAME_CHANGES, one)));
  if (unknown) return `{${unknown.join("|")}} is not a part of a name. Click one of the parts below it.`;
  if (/[{}]/.test(pattern.replace(/\{[^{}]*\}/g, ""))) return "A part is in curly brackets, such as {title}.";
  return parts.length ? "" : "Put in at least one part, such as {title}, or all files would have the same name.";
}

function exampleName(pattern) {
  const now = new Date();
  const [service] = canvas.steps.filter((one) => one.kind === "service");
  const [address] = canvas.steps.flatMap((one) => (one.kind === "website" ? one.address : one.addresses?.[0]) || []);
  const site = service?.service || (address ?? "").trim().replace(/^https?:\/\//, "").split("/")[0].replace(/^www\./, "") || "example.com";
  const two = (value) => String(value).padStart(2, "0");
  const sample = { year: now.getFullYear(), month: two(now.getMonth() + 1), day: two(now.getDate()), site, folder: "planning/2026", title: "Rules for new houses", name: "houses", number: "001" };
  const name = pattern.replace(/\{([^{}]*)\}/g, (_, inside) => {
    const [part, ...changes] = inside.split("|").map((one) => one.trim());
    return changes.reduce((text, one) => NAME_CHANGES[one](text), String(sample[part]));
  });
  return `${name.split("/").map((one) => one.trim()).filter(Boolean).join("/")}.pdf`;
}

// --- whether it is ready

/** What is missing, or "" if it can begin. */
function missingPart() {
  const { steps } = canvas;
  const of = (group) => steps.filter((one) => groupOf(one) === group);
  if (!of("start").length) return "Next: choose how it should start.";
  if (!of("source").length) return "Next: choose where to get documents from. Click Website, or drag it onto the canvas.";
  if (!of("storage").length) return "Next: choose where to keep the documents.";
  const unready = steps.find((one) => !isReady(one));
  if (unready) return `Next: click “${stepTitle(unready)}”. ${troubleOf(unready)}`;
  const lost = of("middle").filter((one) => one.kind === "markdown").some((one) => of("storage").some((end) => end.store === LEFT && canvas.reaches(one.id, end.id)));
  if (lost) return "Next: Markdown files are new, so they need a storage. Draw their line to another one than “Left where they are”.";
  const [loose] = canvas.loose();
  if (loose) return `Next: draw a line from “${stepTitle(loose[0])}”${loose[1] ? `, for those that ${loose[1] === "fits" ? "fit" : "do not fit"},` : ""} to the next step.`;
  const alone = steps.find((one) => groupOf(one) !== "start" && !canvas.into(one.id).length);
  if (alone) return `Next: draw a line to “${stepTitle(alone)}”, or remove it.`;
  return !connector && !$("connector-may").checked ? "Next: at the bottom, confirm that you're allowed to use these documents." : "";
}

function drawHint() {
  const missing = missingPart();
  $("connector-held").value = JSON.stringify(canvas.flow);
  $("connector-hint").textContent = missing || (connector ? "" : "Ready.");
  $("connector-start").disabled = Boolean(missing);
  const places = [...new Set(canvas.steps.filter((one) => groupOf(one) === "storage").map(({ store }) => (store === LEFT ? "" : store ? `to the bucket “${store}”` : `to this ${me.desktop ? "computer" : "server"}`)))];
  const copies = places.filter(Boolean);
  $("connector-where").textContent = !places.length ? "" : `${copies.length ? `The documents will be copied ${inARow(copies)}${places.length > copies.length ? ", or left where they are" : ""}` : "Nothing is copied"}. Then you can make a monkey from them.`;
  const [source] = canvas.steps.filter((one) => groupOf(one) === "source");
  $("connector-name").placeholder = source && isReady(source) ? (source.kind === "service" ? serviceText(source) : source.address ?? source.addresses[0]).trim().replace(/^https?:\/\/(www\.)?/, "") : "Such as Town planning";
}
$("connector-may").onchange = drawHint;

function forgetLook() {
  $("look").textContent = "See what is there";
  $("look-found").replaceChildren();
}

$("look").onclick = async () => {
  const source = canvas.step(canvas.chosen);
  if (!source || !isReady(source)) return say($("look-found"), troubleOf(source ?? { kind: "links", addresses: [] }));
  const mine = lookingAt += 1;
  $("look-found").replaceChildren();
  const stop = () => {
    lookingAt += 1;
    say($("look-found"), "Stopped. Nothing was collected.");
  };
  try {
    const found = await waitFor({ title: "Looking for documents", text: "Search Monkey is looking at what is there. Nothing is collected yet. This can take a minute.", stop },
      () => seek(source.id, () => mine === lookingAt));
    if (mine === lookingAt) $("look-found").replaceChildren(...drawFound(found));
  } catch (error) {
    if (error.status === 401) return signedOut();
    if (mine === lookingAt) say($("look-found"), error.message);
  }
  if (mine !== lookingAt) return;
  $("look").textContent = "Look again";
};

function drawFound(found) {
  if (found.problem) return [element("p", "trouble", found.problem)];
  const { count, more, kinds, first, failed } = found;
  if (!count) return [element("p", "trouble", Object.values(failed)[0] ? `${Object.values(failed)[0]}.` : "There are no documents that monkeys can read."), ...leftOut(found.left_out)];
  const goes = ({ saved, store }) => (saved === undefined ? "" : store === null ? "left out by a step on the way" : store === LEFT ? "left where it is" : `saved as ${saved}${Object.keys(found.stores).length > 1 ? ` in ${storeTitle(store)}` : ""}`);
  const some = Object.entries(kinds).map(([kind, many]) => `${number(many)} ${fileKind(kind, many)}`);
  return [
    element("p", "", element("strong", "", `We found ${more ? "at least " : ""}${plural(count, "document")}: ${inARow(some)}.${count > first.length ? " The first ones:" : ""}`)),
    element("ul", "found", ...first.map((one) => element("li", "", one.name, " ", element("span", "note", [fileKind(one.kind), goes(one)].filter(Boolean).join(", "))))),
    ...(found.filtered ? [element("p", "note", `The steps on the way would leave out ${plural(found.filtered, "document")} of these.`)] : []),
    ...(found.clashes ? [element("p", "trouble", `${plural(found.clashes, "document")} would get a name that another one has. What happens then is set in the storage step.`)] : []),
    ...leftOut(found.left_out), ...failures(found),
    element("p", "note", "Nothing is collected yet. If this is not what you expected, change this step.")];
}

$("connector-form").onsubmit = async (event) => {
  event.preventDefault();
  const missing = missingPart();
  if (missing) return say($("connector-problem"), connector ? missing.replace("Next: ", "Not saved yet: ") : "");
  const data = { title: $("connector-name").value.trim(), flow: canvas.flow };
  const go_ = $(connector ? "connector-save" : "connector-start");
  if (go_.disabled) return;
  go_.disabled = true;
  await attempt($("connector-problem"), async () => {
    const shared = connector?.decides && me.accounts ? sharedWith() : null;
    const one = connector ? await api(`/api/connectors/${encodeURIComponent(connector.name)}`, "PUT", data) : await api("/api/connectors", "POST", data);
    if (shared && Object.keys(shared).some((what) => !same(shared[what], connector[what]))) {
      const now = await api(`/api/connectors/${encodeURIComponent(connector.name)}/access`, "PUT", shared);
      if (!now.open) return go("#connectors", { text: `${one.title} is saved, and no longer shared with you.` });
    }
    if (!connector) expectDocuments(one);
    if (!connector && draft) return go(`#new/${encodeURIComponent(one.name)}`, { text: `${one.title} is set up, and collects its first documents now. Your monkey is as you left it.` });
    go(`#connectors/${one.name}`, { text: connector ? `${one.title} is saved.` : `${one.title} is set up, and collects its first documents now.`, key: one.name }, !connector);
  });
  go_.disabled = false;
};
$("connector-delete").onclick = async () => {
  const one = connector;
  if (!await confirmed(`Delete ${one.title}?`, $("connector-goes").textContent, "Delete it")) return;
  await attempt($("connector-problem"), async () => {
    await api(`/api/connectors/${encodeURIComponent(one.name)}`, "DELETE");
    go("#connectors", { text: `${one.title} is deleted.` });
  });
};

/** Server folders, buckets, shares and services, as one list. */
async function allStores() {
  const [{ folders: found }, { stores, attaches: able }, { services, kinds = [] }] = await Promise.all([api("/api/folders"), api("/api/stores"), api("/api/services")]);
  serviceKinds = Object.fromEntries(kinds.map((one) => [one.kind, { ...one, service: true }]));
  attaches = able !== false;
  return [...found.map((one) => ({ name: one.name, kind: "folder", where: one.path || "All of it", settings: { path: one.path } })), ...stores, ...services.map((one) => ({ ...one, service: true }))]
    .sort((one, other) => one.name.localeCompare(other.name));
}

/** What a datasource can be instead of uploads. */
async function allPlaces() {
  const [stores, { connectors: found }] = await Promise.all([allStores(), api("/api/connectors")]);
  return [...found.filter((one) => one.open).map((one) => ({ name: one.name, title: one.title, kind: "connector" })), ...stores];
}

const storeAt = (one) => `/api/${one.service ? "services" : one.kind === "folder" ? "folders" : "stores"}/${encodeURIComponent(one.name)}`;
const usersOfStore = (name) => agents.map((agent) => ({
  id: agent.id, name: agent.name, cells: [Object.entries(agent.definition.folders).filter(([, from]) => from === name).map(([source]) => source).join(", ")] }))
  .filter(({ cells: [sources] }) => sources);

const usersOfService = (name) => connectors.filter((one) => sourcesOf(one).some(({ service }) => service === name));
const usedBy = (count, collecting) => (collecting ? [count && plural(count, "monkey"), plural(collecting, "connector")].filter(Boolean).join(", ") : monkeys(count));

async function openFolders() {
  const [found, collecting] = await Promise.all([allStores(), api("/api/connectors")]);
  keepConnectors(collecting);
  drawRows($("store-list"), ["Name", "Kind", "Where", "Used by"], found.map((one) => ({
    key: one.name, href: `#folders/${one.name}`, cells: [one.name, element("span", "with-logo", logoOf({ kind: one.kind, title: kindName(one) }), kindName(one)), one.where, usedBy(usersOfStore(one.name).length, one.service ? usersOfService(one.name).length : 0)] })));
  $("no-stores").hidden = found.length > 0;
}

async function openStore({ id }) {
  const here = shownPlace;
  const [found, choices] = await Promise.all([allStores(), atLeast("admin") ? api("/api/folders/browse").catch((error) => error) : { folders: [] }]);
  if (here !== shownPlace) return false;
  allTheStores = found;
  const one = id === undefined ? null : found.find((some) => some.name === id);
  if (one === undefined) return say($("problem"), `There is no store called ${id}. It may have been taken off the list.`), false;
  store = one;
  $("folder-choices").replaceChildren(...(choices.folders ?? []).map((name) => new Option(name)));
  folderNote = choices instanceof Error ? choices.message : "Choose one from the list, or type its path. These are the folders that whoever runs the server lets Search Monkey offer.";
  $("store-title").textContent = one ? one.name : "Add a document store";
  $("store-crumb").textContent = `› ${one ? one.name : "Add"}`;
  $("store-about").textContent = one ? `${kindName(one)}, ${one.where}` : "";
  $("store-form").hidden = false;
  $("store-ready").hidden = true;
  picked = tried = null;
  $("store-setup").replaceChildren();
  $("store-fields").replaceChildren();
  $("store-find").value = "";
  $("store-name").disabled = Boolean(one);
  $("store-name").value = "";
  $("store-away").hidden = !one;
  drawKinds("store-filled-by", FILLERS, (one?.service ? one.groups : one?.connector_groups) ? "some" : "all", () => { drawFillers(); storeFlow.redraw(); });
  if (!one) drawPlaces();
  else if (atLeast("admin")) drawStoreFields();
  say($("store-problem"), "");
  $("store-said").className = "bad";
  say($("store-said"), one?.problem ? `At the last try it could not be read. ${one.problem.replace(/\.$/, "")}.` : "");
  say($("store-doing"), "");
  testing = null;
  $("store-test").disabled = false;
  drawStoreUsers();
  $("store-groups").replaceChildren();
  if ((!one || one.service || one.kind === "s3") && me.accounts && atLeast("admin")) {
    // A folder or bucket can be added without them, so that one does not wait for the accounts.
    const { groups } = await api("/api/known-names").catch((error) => { if (one || error.status === 401) throw error; return { groups: [] }; });
    if (here !== shownPlace) return false;
    const chosen = (one?.service ? one.groups : one?.connector_groups) ?? [];
    $("store-groups").replaceChildren(...sourceTicks([...new Set([...groups, ...chosen])], chosen).children);
    if (one?.kind === "s3" && !one.service) writeKey().oninput = drawFillers;
  }
  storeFlow.start(!one);
  if (!one && serviceKinds[wantedPlace]) pickPlace(serviceKinds[wantedPlace]);
  wantedPlace = null;
  drawFillers();
  watch($("store-form"));
}

const drawStoreUsers = () => drawUsers($("store-view-monkeys"), ["As datasource"], store ? usersOfStore(store.name) : []);

/** What a look found, once it is done. Raises why nothing could be read. */
async function foundBy(id, awaited = () => true) {
  let found = null;
  while (!found && me && awaited()) {
    await new Promise((done) => { setTimeout(done, 1500); });
    if (awaited()) ({ found } = await api(`/api/looks/${id}`));
  }
  const why = found?.problem ?? (found?.count ? "" : Object.values(found?.failed ?? {})[0]);
  if (why) throw new Error(`${why.replace(/\.$/, "")}.`);
  return found;
}

/** What a look at all of a service finds, as a sentence. */
async function lookAt({ name }) {
  const { id } = await api("/api/looks", "POST", { flow: { steps: [{ id: "source", kind: "service", service: name, folder: "" }], lines: [] }, source: "source" });
  const found = await foundBy(id);
  return `It can be read. Documents in it: ${found.more ? "at least " : ""}${number(found.count)}`;
}

let testing = null; // the last test of a store, which is the one that the page tells about
const testOfStore = (one) => ({ title: `Testing ${one.name}`, text: `Search Monkey is connecting to it and looking inside.${one.service ? " This can take a minute." : ""}`, leave: () => {} });
async function testStore(one) {
  const mine = testing = {};
  const said = $("store-said");
  said.className = "note";
  say(said, `Testing ${one.name}…`);
  try {
    return one.service ? await lookAt(one) : (await api(`${storeAt(one)}/test`, "POST")).said;
  } finally {
    if (mine === testing) say(said, "");
  }
}
$("store-test").onclick = async () => {
  if (!savedFirst($("store-problem"))) return;
  $("store-test").disabled = true;
  const going = waitFor(testOfStore(store), () => testStore(store));
  const mine = testing;
  const [said, error] = await going.then((text) => [text], (problem) => [null, problem]);
  if (error?.status === 401) return signedOut();
  if (mine !== testing) return; // it was saved or another was opened, and that says how it is
  $("store-said").className = error ? "bad" : "good";
  say($("store-said"), error ? error.message : said);
  $("store-test").disabled = false;
};
$("store-form").onsubmit = async (event) => {
  event.preventDefault();
  if (!storeFlow.done()) return;
  const chosenName = store?.name ?? $("store-name").value.trim();
  await storeFlow.run(async ({ here, saved, tell }) => {
    const service = Boolean(serviceKind());
    const { kind } = placeKind();
    const one = { kind, service, name: store ? store.name : $("store-name").value.trim() };
    const data = givenAnswers();
    const some = chosenKind("store-filled-by") === "some";
    const groups = some ? ticked($("store-groups")) : null;
    if (service) data.groups = me.accounts ? groups : null;
    else if (!$("store-fillers").hidden) data.connector_groups = groups;
    if (!$("store-fillers").hidden && groups?.length === 0) throw new Error(`Tick at least one group that may ${service ? "use it" : "put documents here"}, or choose everyone.`);
    await api(storeAt(one), "PUT", data);
    if (!here()) return;
    if (!store) { // it was tried just before
      saved();
      return showReady(one.name);
    }
    if (kind === "folder") return go("#folders", { text: `${one.name} is saved.`, key: one.name });
    saved();
    const node = $("store-said");
    $("store-test").disabled = true; // it is being tested already
    const about = testOfStore(one);
    tell({ ...about, text: `It is saved. ${about.text}` });
    try {
      const said = await testStore(one);
      if (here()) tested(node, "#folders", { text: `${one.name} is saved. ${said}`, key: one.name });
      else notify.tell({ title: `${one.name} works`, text: "Its documents can be read.", link: `/#folders/${encodeURIComponent(one.name)}` });
    } catch (error) {
      if (error.status === 401) throw error;
      if (here()) tested(node, `#folders/${one.name}`, { text: `${one.name} is saved, but it cannot be read yet. ${error.message}`, bad: true }, true);
      else notify.tell({ title: `${one.name} cannot be read yet`, text: "It is saved. Press Test now to see why.", link: `/#folders/${encodeURIComponent(one.name)}`, bad: true });
    }
    if (here()) $("store-test").disabled = false;
  }, { title: `Saving ${chosenName}` });
};
$("store-delete").onclick = async () => {
  const one = store;
  if (!await confirmed(`Stop offering ${one.name}?`, "The documents stay where they are.", "Stop offering it")) return;
  await attempt($("store-problem"), async () => {
    await api(storeAt(one), "DELETE");
    go("#folders", { text: `${one.name} is no longer offered.` });
  });
};

// --- tokens and the audit log

async function openTokens() {
  const { tokens } = await api("/api/tokens");
  drawRows($("token-list"), ["Name", "Role", "Monkeys", "Owner", "Last used", "Expires", ""], tokens.map((one) => ({ key: one.id, cells: [
    one.name, one.role, one.agents ? one.agents.join(", ") : "All", one.owner, one.used_at ? date(one.used_at) : "Never", date(one.expires_at),
    actions(button("Revoke", "", async () => {
      if (!await confirmed(`Revoke ${one.name}?`, "Programs that use it stop working at once.", "Revoke the token")) return;
      await attempt($("token-list-problem"), async () => {
        await api(`/api/tokens/${one.id}`, "DELETE");
        go("#tokens", { text: `${one.name} is revoked.` });
      });
    }, "danger"))] })));
  $("no-tokens").hidden = tokens.length > 0;
}

function openToken() {
  $("token-form").reset();
  $("token-role").replaceChildren(...ROLES.slice(0, ROLES.indexOf(me.role) + 1).map((role) => new Option(role)));
  $("token-agents").replaceChildren(...agents.map((agent) => {
    const box = element("input");
    box.type = "checkbox";
    box.value = agent.id;
    return element("label", "tick", box, ` ${agent.name} (${agent.id})`);
  }));
  $("token-agents").hidden = true;
  say($("token-problem"), "");
  watch($("token-form"));
  return $("token-name");
}
$("token-all").onchange = () => { $("token-agents").hidden = $("token-all").checked; };
$("token-form").onsubmit = (event) => {
  event.preventDefault();
  attempt($("token-problem"), async () => {
    const data = { name: $("token-name").value.trim(), role: $("token-role").value, days: Number($("token-days").value) };
    if (!$("token-all").checked) {
      data.agents = ticked($("token-agents"));
      if (!data.agents.length) throw new Error("Tick at least one monkey.");
    }
    const made = await api("/api/tokens", "POST", data);
    go("#tokens", { key: made.id, token: made.token });
  });
};
$("copy-token").onclick = () => copy($("copy-token"), $("token").textContent);
$("hide-token").onclick = forgetToken;
function showToken(token) {
  $("token").textContent = token;
  $("token-made").hidden = false;
  $("copy-token").hidden = !navigator.clipboard;
}
function forgetToken() {
  $("token").textContent = "";
  $("token-made").hidden = true;
}

let webhook = null; // whose page is open; null for a new one
let allWebhooks = [];

async function openAlerts() {
  const { webhooks } = await api("/api/webhooks");
  drawRows($("webhooks"), ["Name", "Sent to", "Last sent", "Problem"], webhooks.map((one) => ({
    key: one.name, href: `#alerts/${one.name}`, cells: [one.name, one.host, one.sent_at ? date(one.sent_at) : "Never", one.problem ? element("span", "bad", one.problem) : "None"] })));
  $("no-webhooks").hidden = webhooks.length > 0;
}

const showWebhook = () => facts($("webhook-facts"), [["Sent to", webhook.host], ["Last sent", webhook.sent_at ? date(webhook.sent_at) : "Never"], ["Problem", webhook.problem || "None"]]);

async function openWebhook({ id }) {
  const here = shownPlace;
  const { webhooks } = await api("/api/webhooks");
  if (here !== shownPlace) return false;
  allWebhooks = webhooks;
  const one = id === undefined ? null : webhooks.find((some) => some.name === id);
  if (one === undefined) return say($("problem"), `There is no webhook called ${id}. It may have been deleted.`), false;
  webhook = one;
  $("webhook-form").reset();
  $("webhook-title").textContent = one ? one.name : "Add a webhook";
  $("webhook-crumb").textContent = `› ${one ? one.name : "Add"}`;
  $("webhook-where").textContent = one ? "Send to another address" : "Where to send";
  $("webhook-name-label").hidden = $("webhook-name").disabled = Boolean(one);
  $("webhook-now").hidden = $("webhook-away").hidden = !one;
  if (one) showWebhook();
  say($("webhook-problem"), "");
  say($("webhook-said"), "");
  watch($("webhook-form"));
  return one ? undefined : $("webhook-name");
}

const testWebhook = async (name) => {
  await api(`/api/webhooks/${encodeURIComponent(name)}/test`, "POST");
  return `${name} took the test. Look whether it arrived.`;
};
$("webhook-test").onclick = async () => {
  const here = shownPlace;
  $("webhook-test").disabled = true;
  say($("webhook-said"), "");
  await attempt($("webhook-problem"), async () => {
    const said = await testWebhook(webhook.name);
    $("webhook-said").className = "good";
    say($("webhook-said"), said);
  });
  $("webhook-test").disabled = false;
  const now = (await api("/api/webhooks").catch(() => null))?.webhooks.find((one) => one.name === webhook?.name);
  if (now && here === shownPlace) {
    webhook = now;
    showWebhook();
  }
};
$("webhook-form").onsubmit = (event) => {
  event.preventDefault();
  attempt($("webhook-problem"), async () => {
    const name = webhook ? webhook.name : $("webhook-name").value.trim();
    if (!webhook && allWebhooks.some((one) => one.name === name)) throw new Error(`There is a webhook called ${name} already. Choose another name.`);
    await api(`/api/webhooks/${encodeURIComponent(name)}`, "PUT", { url: $("webhook-url").value.trim() });
    go("#alerts", { text: `${name} is saved. Send a test to see that it arrives.`, key: name, act: ["Send a test", async () => ({ text: await testWebhook(name), key: name })] });
  });
};
$("webhook-delete").onclick = async () => {
  const { name } = webhook;
  if (!await confirmed(`Delete the webhook ${name}?`, "Nothing more is sent there.", "Delete the webhook")) return;
  await attempt($("webhook-problem"), async () => {
    await api(`/api/webhooks/${encodeURIComponent(name)}`, "DELETE");
    go("#alerts", { text: `${name} is deleted.` });
  });
};

let oldest = 0;
async function openAudit(now, before = "") {
  const { entries } = await api(`/api/audit?before=${before}`);
  oldest = entries.at(-1)?.id;
  $("older").disabled = entries.length < 200;
  table($("entries"), ["When", "Who", "What", "Monkey", "Details"], entries.map((one) => [
    date(one.time), one.actor, one.action.replace(/\ban agent\b/, "a monkey").replace(/\bagent(s?)\b/, "monkey$1"), one.agent || "", one.detail]));
}
$("older").onclick = () => attempt($("problem"), async () => { await openAudit(null, oldest); scrollTo(0, 0); });

// --- views, by the address after the #

function part(text) {
  try {
    return decodeURIComponent(text);
  } catch {
    return text; // typed by hand
  }
}

function view() {
  const [name, id, tab] = location.hash.slice(1).replace(/^sign-in-services\b/, "company-sign-in").split("/").map(part);
  const found = (() => {
    if (name === "welcome" && id === "ai") return { name: "provider-view", guide: true, tab: "settings" }; // the page of Model providers, within the guide
    if (name === "welcome") return { name: "welcome", id: id || "start", tab };
    if (name === "agent" && id) {
      const asked = EARLIER_TABS[tab] ?? tab;
      return { name: "agent-view", id, tab: Object.hasOwn(TABS, asked) && (atLeast("operator") || asked === "connect") ? asked : "home" };
    }
    if (name === "new") return { name: "form-view", start: id }; // from this connector or store
    if (name === "edit" && id) return { name: "form-view", id, tab };
    if (name === "access" && ["group", "person"].includes(id) && tab) return { name: "access-view", setting: id === "group" ? "access" : "people", id: tab };
    if (Object.hasOwn(ADDING, name)) return { name: ADDING[name], start: id, tab: Object.keys(PARTS[ADDING[name]] ?? {})[0] };
    if (Object.hasOwn(ONE_OF, name) && id) {
      const parts = Object.keys(PARTS[ONE_OF[name]] ?? {});
      return { name: ONE_OF[name], id, tab: !parts.length ? undefined : !atLeast("admin") ? "monkeys" : parts.includes(tab) ? tab : parts[0] };
    }
    for (const [list, tabs] of Object.entries(LISTS_OF)) {
      const shown = Object.keys(tabs).find((one) => tabs[one] === `#${name}`);
      if (shown) return { name: list, tab: shown };
    }
    return { name: VIEWS.includes(name) && !name.includes("-") ? name : "agents" };
  })();
  const needs = found.name in PARTS && found.id === undefined ? "admin" : NEEDS[found.name]; // operators only look at a store
  const hasPeople = me.accounts || !["people", "company"].includes(WITHIN[found.name] ?? found.name);
  const onServer = me.desktop && (["access"].includes(WITHIN[found.name] ?? found.name) || found.tab === "access");
  return hasPeople && !onServer && (!needs || atLeast(needs)) ? found : { name: "agents" };
}

/** What makes two addresses the same place. The tabs of one person or provider are parts of one form. */
const placeOf = ({ tab, ...now }) => JSON.stringify([now.name, now.guide, now.setting, now.id, now.start, now.name in PARTS ? "" : tab]);
let shownPlace = null;
const titleOf = ({ name, guide }) => (guide ? $("provider-guide-title") : [...$(name).querySelectorAll("h1")].find((one) => !one.closest("#provider-guide")));

/** Shows the part of a person, provider or store that the address names. */
function showParts(now) {
  const parts = PARTS[now.name];
  if (!parts) return;
  const base = `#${Object.keys(ONE_OF).find((name) => ONE_OF[name] === now.name)}/${encodeURIComponent(now.id)}`;
  const names = Object.keys(parts);
  const address = (name) => (name === names[0] ? base : `${base}/${name}`);
  for (const name of names) $(`${now.name}-${name}`).hidden = name !== now.tab;
  $(`${now.name}-tabs`).hidden = now.id === undefined || !atLeast("admin");
  drawTabs($(`${now.name}-tabs`), address(now.tab), names.map((name) => [address(name), name in partCounts ? `${parts[name]} (${partCounts[name]})` : parts[name]]));
  // Save is for the first part, but stays in sight while something is not saved.
  $(now.name).querySelector(".save").hidden = now.tab !== names[0] && !unsaved();
}

function showView() {
  if (leaving()) return null; // the person is asked first
  const now = view();
  const arrived = shownAs !== location.hash;
  const elsewhere = shownPlace !== placeOf(now) || shownAs === null;
  const first = !started;
  started = true;
  shownAs = location.hash;
  shownPlace = placeOf(now);
  if (!["connector-view", "form-view"].includes(now.name)) draft = null; // gone somewhere else
  letGo();
  if (waited && waited.place !== shownPlace) uncover(waited); // it told about the page before
  $("plane").classList.toggle("welcoming", now.name === "welcome" || Boolean(now.guide));
  $("provider-guide").hidden = !now.guide;
  const changing = now.name === "form-view" && Boolean(now.id); // two of the pages of a monkey
  for (const name of VIEWS) {
    $(name).hidden = name !== now.name || (arrived && elsewhere && LATER.includes(name));
  }
  for (const name of Object.keys(TABS)) $(`tab-${name}`).hidden = name !== now.tab;
  // The page of one monkey has its own menu.
  const monkey = (changing || now.name === "agent-view") && agents.some((one) => one.id === now.id);
  $("monkey-nav").hidden = !monkey;
  $("nav").hidden = monkey;
  $("plane").querySelector(".brand").hidden = monkey;
  $("new-link").hidden = monkey || !atLeast("operator") || !me.setup.monkeys; // the guide on that page leads to the first
  const current = WITHIN[now.name] ?? now.name;
  for (const node of document.querySelectorAll("[data-view]")) {
    if (node.dataset.view === current) node.setAttribute("aria-current", "page");
    else node.removeAttribute("aria-current");
  }
  if (!arrived || !elsewhere) return [now, false];
  watched = null;
  tellUnsaved();
  say($("problem"), "");
  say($("access-saved"), "");
  showNews(now);
  scrollTo(0, 0);
  const title = titleOf(now);
  if (!LATER.includes(now.name)) document.title = `${title.textContent}, Search Monkey`;
  return [now, true, first ? null : title];
}

const DRAW = { welcome: refreshWelcome, agents: refreshAgents, guide: refreshGuide, access: refreshAccess, "agent-view": refreshAgent };
const OPEN = {
  "form-view": openForm, people: openPeople, company: openCompany, "person-view": openPerson, "group-view": openGroup, "service-view": openService, "access-view": openGrant,
  models: openModels, "provider-view": openProvider, connectors: openConnectors, "connector-view": openConnector, folders: openFolders, "store-view": openStore,
  tokens: openTokens, "token-view": openToken, alerts: openAlerts, "webhook-view": openWebhook, audit: openAudit, addons: openAddOns, "addon-view": openAddOn,
};
const LIVE = { "person-view": drawMayAsk, "group-view": drawGroupMayAsk, "provider-view": drawProviderUsers, "store-view": drawStoreUsers,
  connectors: followConnectors, "connector-view": followConnectors }; // drawn again as agents change

function signedOut() {
  watched = null;
  $("signed-out").hidden = false;
  $("plane").hidden = true;
  clearTimeout(timer);
  me = null;
}

/** Fetches and draws what is shown. The views in OPEN are read once, on arrival. */
async function refresh() {
  const [who, found] = [await api("/api/me"), await api("/api/agents")];
  me = who;
  agents = found.agents;
  notify.of(me.user);
  $("user").textContent = me.user;
  $("role").textContent = `Role: ${me.role}`;
  for (const node of document.querySelectorAll("[data-role]")) node.hidden = !atLeast(node.dataset.role);
  $("people-link").hidden = $("company-link").hidden = !me.accounts || !atLeast("admin");
  for (const node of document.querySelectorAll(".with-accounts")) node.hidden = !me.accounts;
  // What only makes sense with a server and other people.
  if (me.desktop) for (const node of document.querySelectorAll(".on-server")) node.hidden = true;
  if (me.desktop) {
    KINDS.folder = "Folder on this computer";
    $("f-source-folder").hidden = false;
    $("store-no-shares").textContent = "Folders are chosen when you make a monkey. Network shares need Search Monkey on a server.";
  }
  for (const group of $("nav").children) group.hidden = !group.querySelector("a:not([hidden])"); // no heading without anything below it
  drawNotices(me.notices);
  drawModel();
  drawUpdate();
  drawVersion();
  $("signed-out").hidden = true;
  $("plane").hidden = false;
  // With nothing set up, the front page is the guide, until someone wants to look around.
  if (!me.setup.ai && !me.setup.monkeys && atLeast("admin") && !location.hash.slice(1) && !sessionStorage.getItem("looked-around")) history.replaceState(history.state, "", "#welcome");
  const shown = showView();
  if (!shown) return;
  const [now, arrived, title] = shown;
  const trouble = [found.problem && `Monkeys cannot be started or stopped at the moment. ${found.problem}`, me.problem].filter(Boolean).join(" ");
  if (trouble) say($("problem"), trouble);
  else if (halted) say($("problem"), "");
  halted = Boolean(trouble);
  let focus = title;
  const changed = now.name === "form-view" && agents.find((one) => one.id === now.id);
  if (changed) {
    drawMonkeyNav(changed, now.tab === "sources" ? "documents" : "answers");
    drawNow("answers", changed);
  }
  if (DRAW[now.name]) await DRAW[now.name](now, arrived);
  else if (arrived) {
    partCounts = {};
    const here = shownPlace;
    try {
      const opened = await OPEN[now.name](now);
      if (here !== shownPlace || opened === false) return;
      if (opened instanceof Element) focus = opened;
    } catch (error) {
      if (here !== shownPlace) return;
      shownAs = null; // so that it is opened at the next try
      throw error;
    }
    $(now.name).hidden = false;
    document.title = `${titleOf(now).textContent}, Search Monkey`;
  }
  LIVE[now.name]?.();
  if (now.name in PARTS && placeOf(view()) === shownPlace) showParts(view());
  if (focus && (focus !== title || !$(now.name).contains(document.activeElement))) focus.focus({ preventScroll: true });
}

let timer;
let lost = false;
async function poll() {
  clearTimeout(timer);
  try {
    if (!document.hidden && !asking) {
      await refresh();
      tellOfUpdate();
      if (lost) say($("problem"), "");
      lost = false;
    }
  } catch (error) {
    letGo();
    if (error.status === 401) return signedOut();
    lost = true;
    if (!error.status && !error.away) console.error(error);
    say($("problem"), error.status ? error.message : error.away ? `${error.message} This page tries again by itself.`
      : "This page has a fault and cannot be shown. The control plane itself answers. Load the page again, and if it stays like this, please report it.");
  }
  timer = setTimeout(poll, POLL_MS);
}

// --- leaving with something that is not saved

addEventListener("hashchange", async () => {
  if (!me) return;
  numberPlace();
  if (asking) return;
  if (leaving()) {
    asking = true;
    const leave = await confirmed("Leave without saving?", "What you changed on this page is not saved.", "Leave");
    asking = false;
    if (leave) watched = null;
    else if (leaving()) return history.go(historyAt - history.state.at); // comes back here as another hashchange
  }
  historyAt = history.state.at;
  poll();
});
addEventListener("beforeunload", (event) => { if (unsaved()) event.preventDefault(); });

$("sign-out").onclick = () => attempt($("problem"), async () => {
  const { go: to } = await api("/auth/sign-out", "POST");
  notify.clear();
  location.assign(to);
});
// --- the guide: an AI, the first monkey, the first question. And Getting started, which shows it again

const gigabytes = (bytes) => (bytes / 1e9).toFixed(1);
const firstRun = (data) => api("/api/first-run", "POST", data);

const HOW_TO_UPDATE = "https://amila.github.io/search-monkey/";

/** At the end of the menu: which version this is. Administrators can look for a newer one. */
function drawVersion() {
  $("version").hidden = !me.version;
  $("version-is").textContent = `Version ${me.version}`;
  $("version-look").hidden = !atLeast("admin");
  const quiet = me.update && !me.desktop; // whoever runs a server plans its updates, so nothing there presses for one
  $("version-how").hidden = !quiet;
  $("version-how").href = `${HOW_TO_UPDATE}deploy/maintenance/`;
  if (quiet) $("version-said").textContent = `Version ${me.update.version} is out.`;
}
$("version-look").onclick = async () => {
  await attempt($("version-said"), lookForUpdate);
  $("menu-end").scrollIntoView({ block: "end" }); // a long menu scrolls
};
async function lookForUpdate() {
  const { newer, ready } = await api("/api/update/look", "POST", {});
  say($("version-said"), !newer ? "You have the newest version."
    : ready ? `Version ${newer} is out.`
    : `Version ${newer} is out, but its app is not there yet. Try again later.`);
  if (!ready) return;
  await refresh();
  offerUpdate();
}

const TOLD = "search-monkey-told-version"; // the version that the window told about, so that it opens by itself only once

/** On one's own computer: says in a window of its own that there is a newer version. Closed with Later, the bar above the page stays. */
function offerUpdate() {
  if (!me.update || !me.desktop || $("update-window").open) return;
  try { localStorage.setItem(TOLD, me.update.version); } catch { /* it tells again next time */ }
  $("update-window").showModal();
}
/** Without being asked, it never covers something that people are in the middle of. */
function tellOfUpdate() {
  let told = toldNow;
  try { told = localStorage.getItem(TOLD) ?? told; } catch { /* as above */ }
  const typing = document.activeElement?.matches("input, textarea, select");
  if (!me.update || !me.desktop || me.update.state !== "idle" || told === me.update.version || typing || waited || unsaved()
    || view().name === "welcome" || document.querySelector("dialog[open]")) return;
  toldNow = me.update.version;
  offerUpdate();
}
let toldNow = null;
$("update-later").onclick = () => $("update-window").close();

/** A newer version on one's own computer, above every page and in the window. Only the app can put it in place by itself. */
function drawUpdate() {
  const found = me.desktop && me.update;
  $("update-bar").hidden = !found;
  if (!found) return $("update-window").close();
  const { version, itself, state, done, total, said } = found;
  const getting = state === "getting" || state === "closing";
  $("update-said").textContent = state === "failed" ? said
    : state === "closing" ? "Search Monkey closes and opens again in a moment."
    : getting ? `Getting version ${version}${total ? `: ${Math.round(done / 1e6)} of ${Math.round(total / 1e6)} MB` : ""}. Search Monkey then closes and opens again.`
    : itself ? `A new version of Search Monkey is ready: ${version}. Your monkeys and documents stay.`
    : `A new version of Search Monkey is out: ${version}. It is installed by hand. Your monkeys and documents stay.`;
  $("update-how").hidden = itself;
  $("update-how").href = `${HOW_TO_UPDATE}get-started/this-computer/#a-newer-version-from-the-source`;
  for (const far of [$("update-far"), $("update-window-far")]) {
    far.hidden = !getting;
    if (state === "getting" && total) Object.assign(far, { max: total, value: done });
    else far.removeAttribute("value");
  }
  $("update-now").hidden = getting || !itself;
  $("update-now").textContent = state === "failed" ? "Try again" : "Update now";
  $("update-now").onclick = () => startUpdate($("problem"));

  $("update-title").textContent = state === "failed" ? "Oops, that one slipped" : getting ? "Swinging over to the new version…" : "Ooh-ooh! A fresh Search Monkey!";
  $("update-text").textContent = state === "failed" || getting ? $("update-said").textContent
    : `Version ${version} is ripe and ready to pick. You have ${me.version}. Your monkeys and documents stay right where they are.`;
  $("update-by-hand").hidden = itself;
  $("update-help").href = $("update-how").href;
  $("update-yes").hidden = getting;
  if (itself) $("update-yes").textContent = $("update-now").textContent;
  else if (!$("update-yes").textContent) $("update-yes").textContent = "Copy the command";
  $("update-yes").onclick = itself ? () => startUpdate($("update-problem")) : () => copy($("update-yes"), $("update-command").textContent);
  $("update-later").hidden = state === "closing";
  $("update-later").textContent = getting ? "Go on without waiting" : "Later";
}

const startUpdate = (problem) => attempt(problem, async () => {
  await api("/api/update", "POST", {});
  await refresh();
});

/** The download of the model, above every page until it is here. */
function drawModel() {
  const first = me.first_run;
  const { state, done, total, said } = first?.download ?? {};
  const shown = first?.runs && ["getting", "paused", "failed"].includes(state) && !(view().name === "provider-view" && vendor?.kind === "ollama"); // which shows it itself
  $("model-bar").hidden = !shown;
  if (!shown) return;
  const what = said === "program" ? "Getting the program that runs the model" : "Getting the AI model";
  const far = total ? `${gigabytes(done)} of ${gigabytes(total)} GB` : "starting";
  $("model-said").textContent = state === "failed" ? said : `${state === "paused" ? "Paused" : what}: ${far}`;
  $("model-far").hidden = state === "failed";
  if (total) Object.assign($("model-far"), { max: total, value: done });
  else $("model-far").removeAttribute("value");
  $("model-pause").textContent = { getting: "Pause", paused: "Go on", failed: "Try again" }[state];
  $("model-pause").onclick = () => attempt($("problem"), async () => {
    await firstRun({ pause: state === "getting" });
    poll();
  });
}

const GUIDE = ["Choose an AI", "Make a monkey", "Ask it"];
const EXAMPLES = ["staff-handbook.md", "travel-costs.md"]; // of a library that is made up, in static/examples
const IDEAS = { any: ["What are these documents about?", "What are the most important points?"], examples: ["How many days of leave do I get?", "How much may a hotel cost?"] };
let firstFiles = [];
let firstIdeas = IDEAS.any;
let firstQuestion = ""; // asked before the monkey could answer
let nearby = null; // what there is on this computer or server: an Ollama with its models, memory and free space

/** The top of a page of the guide: which step this is, and what it is for. */
function drawGuideHead(at, step, title, what) {
  $(`${at}-title`).textContent = title;
  $(`${at}-what`).textContent = what;
  $(`${at}-steps`).hidden = step === null;
  $(`${at}-steps`).replaceChildren(...GUIDE.map((name, i) => {
    const mark = button(`${i + 1}. ${name}`, "", () => {});
    mark.disabled = true;
    if (i === step) mark.setAttribute("aria-current", "step");
    return element("li", i <= step ? "done" : "", mark);
  }));
}

for (const node of document.querySelectorAll(".around")) {
  node.onclick = () => { sessionStorage.setItem("looked-around", "yes"); go("#"); };
}

/** One step, as a panel. how: now (the one to do, with a gold edge), later or done. */
const rung = (number, how, title, state, what, acts = [], more = "") => element("li", `panel ${how === "done" ? "" : how}`,
  element("div", "head", element("h2", "", Object.assign(element("span", "rung", number), { ariaHidden: "true" }), title),
    element("p", { now: "warn", later: "note", done: "good" }[how], state), actions(...acts)),
  element("p", "what", ...what), ...(more ? [element("p", "note", more)] : []));
function ladder(...rungs) {
  const node = element("ol", "ladder", ...rungs);
  node.setAttribute("aria-label", "The steps");
  return node;
}

const FIRST_MONKEY = "Give it a name and some documents. Then ask it anything about them.";
const AI_IS = "The AI reads your documents and writes the answers.";
const problemHere = () => (view().name === "welcome" ? $("welcome-problem") : $("problem"));
const TRYING_AI = { text: "We ask it a test question, to see that it works. It may have to be loaded first, which can take a few minutes.", title: "Trying the AI" };

/** Uses the Ollama that is there already, if it answers. */
const useNearby = (address, model) => attempt(problemHere(), async () => {
  const { provider: name } = await api("/api/ollama", "POST", { model, base_url: address });
  await askModel(name, "answer", model);
  freshProvider = name;
  go("#welcome/monkey");
}, TRYING_AI);
const getAI = () => attempt(problemHere(), async () => {
  await firstRun({ where: "here" });
  freshProvider = "ollama";
  go("#welcome/monkey");
}, { title: "Starting the download" });

/** The first step, for what there is: an AI that runs already, a computer that can run one, or neither. With a box above the steps. */
function firstStep() {
  const choose = (words, kind = "button") => link(words, "#welcome/ai", "", kind);
  const able = (nearby?.found?.models ?? []).filter((one) => one.for === "answers").map((one) => one.name);
  if (able.length) {
    const model = nearby.offers.find((one) => able.includes(one.model))?.model ?? able[0];
    return [tipBox(["good", "Your AI is here already", `We found Ollama, a free program that runs the AI on ${hereIs()}, with the model ${niceModel(model)}. Your documents stay there.`]),
      rung(1, "now", "Use the AI we found", "You are here", ["Nothing to install, and no key. We ask it a test question, to see that it works."],
        [choose("Choose another"), button("Use Ollama", "", () => useNearby(nearby.found.address, model), "primary")])];
  }
  const box = tipBox(["plain", "Nothing is set up yet", "That is normal at the first start. A monkey needs an AI to work with, so connect one first. Then you can make your first monkey."]);
  const provider = element("strong", "", "model provider");
  const { model, size_gb: size, memory_gb: memory } = me.first_run ?? {};
  const space = nearby?.free_gb ?? Infinity;
  const fits = model && space >= spaceNeeded({ size_gb: size });
  if (fits) {
    // The smaller model was right less often than the larger one when both were tried.
    const smaller = model === "qwen3.5:4b" ? " This computer gets a smaller AI, which makes more mistakes: check its answers against the page they name." : "";
    return [box, rung(1, "now", "Get the AI", "You are here", [`${AI_IS} This computer is strong enough to run one itself. It is free, and nothing leaves this computer.`],
      [choose("Choose another"), button("Download and go on", "", getAI, "primary")], `Downloads ${size} GB, once. You can make your monkey meanwhile.${smaller}`)];
  }
  const minutes = "Takes 2 to 5 minutes. We show each step.";
  if (me.first_run) {
    const why = model ? `This computer has ${number(space)} GB of free space, and an AI needs about ${spaceNeeded({ size_gb: size })} GB.` : `This computer has ${memory} GB of memory, which is too little to run a good one.`;
    return [box, rung(1, "now", "Choose an online AI", "You are here", [`${AI_IS} ${why} So connect a service that runs it online, called a `, provider, ". Some have a free plan."],
      [choose("Choose an AI", "button primary")], `${minutes} Your questions, and the pages it reads, are sent to the company you choose.`)];
  }
  return [box, rung(1, "now", "Choose an AI", "You are here", [`${AI_IS} Search Monkey does not come with one, so you connect it to a service that has one, called a `, provider, ". Some are free."],
    [choose("Choose an AI", "button primary")], minutes)];
}

const onItsWay = () => Boolean(me.first_run?.runs) && me.first_run.where !== "online" && me.first_run.download.state !== "done";

/** What to do while there is no monkey yet: on the welcome page, and in place of the empty list of monkeys. */
function drawBegin(node, arrived) {
  const draw = () => paint(node, [me.setup.ai, me.role, onItsWay(), nearby], () => {
    if (!me.setup.ai && !atLeast("admin")) return [notReady()];
    if (!me.setup.ai) {
      const [box, first] = firstStep();
      const downloads = first.querySelector("h2").textContent.endsWith("Get the AI");
      return [box, ladder(first, rung(2, "later", "Make your first monkey", downloads ? "As soon as the download starts" : "After step 1", [FIRST_MONKEY]))];
    }
    return [ladder(rung(1, "done", "Choose an AI", onItsWay() ? "On its way" : "Done", [AI_IS], atLeast("admin") ? [link("Change", "#models", "")] : []),
      rung(2, "now", "Make your first monkey", "You are here", [FIRST_MONKEY], [link("Make your first monkey", "#welcome/monkey", "", "button primary")]))];
  });
  draw();
  if (arrived && !me.setup.ai && atLeast("admin")) {
    api("/api/ollama").then((found) => {
      nearby = found;
      if (node.offsetParent && !me.setup.ai) draw();
    }).catch(() => {}); // then it can be chosen by hand
  }
}

/** For those who cannot connect an AI themselves. */
function notReady() {
  const message = "Search Monkey needs a model provider before we can make monkeys. When you sign in, it shows you how.";
  const copier = button("Copy the message", "", () => copy(copier.lastChild, message), "primary");
  const node = element("section", "panel", element("div", "head", element("h2", "", "Search Monkey is not ready yet"), actions(...(navigator.clipboard ? [copier] : []))),
    element("p", "what", "It needs an AI to work with, and only an administrator can connect one. You can send them this message. The page changes by itself when it is ready."),
    tipBox(["plain", "Message to your administrator", message]));
  return node;
}

/** Getting started, in the menu: the same steps, with how far each is. */
function refreshGuide() {
  const { ai, monkeys: any, providers } = me.setup;
  const count = agents.length;
  paint($("guide-steps"), [me.setup, me.role, count, agents[0]?.id], () => {
    const admin = atLeast("admin");
    const runsIt = atLeast("operator");
    return [ladder(
      rung(1, ai ? "done" : "now", "Choose an AI", !ai ? "To do first" : providers ? `Done: ${plural(providers, "provider")}` : "Done",
        [`${AI_IS} The service it comes from is called a `, element("strong", "", "model provider"), ".", ...(admin ? [] : [" An administrator connects it."])],
        !admin ? [] : [ai ? link("Add another", "#add-provider", "") : link("Choose an AI", "#welcome", "", "button primary")]),
      rung(2, any ? "done" : ai ? "now" : "later", "Make a monkey", any ? (count ? `Done: ${plural(count, "monkey")}` : "Done") : ai ? "To do next" : "After step 1",
        ["A monkey knows one set of documents and answers questions from them. Make one for each subject.", ...(runsIt ? [] : [" An operator makes them."])],
        !runsIt ? [] : any ? [link("Make another", "#new", "")] : ai ? [link("Make your first monkey", "#welcome/monkey", "", "button primary")] : []),
      rung(3, count ? "done" : "later", "Ask it", count ? "Whenever you like" : "After step 2", ["Ask in your own words. Each answer names the page it came from, so you can check it."],
        count ? [link("Ask a monkey", count === 1 ? `#agent/${agents[0].id}` : "#", "")] : []))];
  });
}

function openWelcome({ id: step, tab }) {
  const agent = agents.find((one) => one.id === tab);
  if (!["start", "monkey", "ask"].includes(step) || (step === "monkey" && !me.setup.ai)) return go(atLeast("admin") ? "#welcome" : "#", null, true), false;
  if (step === "start" && (!atLeast("admin") || me.setup.monkeys)) return go("#guide", null, true), false; // it is set up
  if (step === "ask" && !agent) return go("#", null, true), false;
  for (const name of ["start", "monkey", "ask", "end"]) $(`welcome-${name}`).hidden = name !== step && !(name === "end" && step === "ask");
  $("welcome-around").hidden = step === "ask";
  say($("welcome-problem"), "");
  if (step === "start") drawGuideHead("welcome", null, "Welcome to Search Monkey", "Here you make monkeys. A monkey knows your documents, answers questions about them, and names the page each answer came from.");
  if (step === "monkey") {
    drawGuideHead("welcome", 1, "Make your first monkey", "A monkey reads your documents and answers questions about them.");
    delete chosenFolders.welcome;
    $("welcome-folder-chosen").textContent = "";
    $("welcome-folder").hidden = !me.desktop;
    $("welcome-folder-path").hidden = Boolean(me.picks_folders);
  }
  if (step === "ask") {
    drawGuideHead("welcome", 2, "Ask your first question", "");
    $("welcome-asks").textContent = `Ask ${agent.name}`;
    $("welcome-question").value = firstQuestion = "";
    $("welcome-question").placeholder = firstIdeas[0];
    $("welcome-ideas").replaceChildren(...firstIdeas.map((text) => button(text, "", () => { $("welcome-question").value = text; $("welcome-question").focus(); })));
    $("welcome-send").disabled = false;
  }
  return $("welcome-title");
}

function drawFiles() {
  $("welcome-chosen").replaceChildren(...firstFiles.map((file) => {
    const remove = button("Remove", "", () => { firstFiles = firstFiles.filter((one) => one !== file); drawFiles(); });
    remove.setAttribute("aria-label", `Remove ${file.name}`);
    return element("li", "line", element("span", "", file.name, " ", element("span", "note", `(${size(file.size)})`)), remove);
  }));
}
function takeFiles(files) {
  firstFiles = [...firstFiles.filter((one) => !files.some((file) => file.name === one.name)), ...files];
  firstIdeas = firstFiles.every((file) => EXAMPLES.includes(file.name)) ? IDEAS.examples : IDEAS.any;
  delete chosenFolders.welcome; // either of the two
  $("welcome-folder-chosen").textContent = "";
  drawFiles();
}
$("welcome-choose").onclick = () => $("welcome-files").click();
$("welcome-files").onchange = () => { takeFiles([...$("welcome-files").files]); $("welcome-files").value = ""; };
$("welcome-drop").ondragover = (event) => { event.preventDefault(); $("welcome-drop").classList.add("over"); };
$("welcome-drop").ondragleave = () => $("welcome-drop").classList.remove("over");
$("welcome-drop").ondrop = (event) => {
  event.preventDefault();
  $("welcome-drop").classList.remove("over");
  takeFiles([...event.dataTransfer.files]);
};
$("welcome-examples").onclick = () => attempt($("welcome-problem"), async () => {
  const files = await Promise.all(EXAMPLES.map(async (name) => {
    const found = await fetch(`/static/examples/${name}`).catch(() => null);
    if (!found?.ok) throw new Error("The example documents could not be fetched. Try again, or add a document of your own.");
    return new File([await found.blob()], name);
  }));
  takeFiles(files);
  $("welcome-name").value ||= "Example library";
});

$("welcome-monkey").onsubmit = (event) => {
  event.preventDefault();
  const folder = chosenFolders.welcome;
  if (!firstFiles.length && !folder) return say($("welcome-problem"), "Add at least one document for it to read, or choose a folder.");
  say($("welcome-problem"), "");
  $("welcome-make").disabled = true;
  const files = folder ? [] : firstFiles; // those in a folder are read where they are
  const steps = ["Make the monkey", ...(files.length ? ["Add your documents"] : []), "Start it"];
  const many = files.length;
  let stopped = false;
  const stop = () => {
    stopped = true;
    waited.about.stop = undefined;
    $("busy-text").textContent = "Stopping after this document…";
    $("busy-end").hidden = true;
    return "wait";
  };
  return attempt($("welcome-problem"), async (tell) => {
    const { providers: found } = await api("/api/providers");
    const from = found.find((one) => one.name === freshProvider) ?? found.find((one) => one.name === me.setup.provider);
    if (!from) throw new Error("There is no AI to work with yet. Choose one first.");
    const made = await api("/api/agents", "POST", { ...NEW, name: $("welcome-name").value.trim(), provider: from.name, model: from.answer_models[0] ?? "",
      ...(me.accounts && { people: { [me.user]: ["documents"] } }), // or whoever made it could not ask it
      ...(folder ? { folders: { documents: folder.name } } : {}) });
    const failed = [];
    let sent = 0;
    for (const file of files) {
      if (stopped) break;
      tell({ at: 1, text: `${file.name}, ${sent + 1} of ${many}`, far: [sent, many], stop });
      sent += 1;
      await api(`/api/agents/${made.id}/documents/documents/${encodeURIComponent(file.name)}`, "PUT", file)
        .catch((error) => failed.push(`${file.name}: ${error.message}`));
    }
    tell({ at: steps.length - 1, text: "", far: null, stop: undefined });
    await api(`/api/agents/${made.id}/start`, "POST");
    expectLearning({ id: made.id, name: $("welcome-name").value.trim() }, { start: true });
    firstFiles = [];
    drawFiles();
    await refresh();
    // A file that was refused is said where it can be added again.
    if (stopped && sent < many) failed.push(`Stopped after ${sent} of ${many} documents. You can add the others here.`);
    if (failed.length) go(`#agent/${made.id}/documents`, { text: failed.join(" "), bad: true });
    else go(`#welcome/ask/${made.id}`);
  }, { title: `Making ${$("welcome-name").value.trim()}`, steps }).finally(() => { $("welcome-make").disabled = false; });
};

$("welcome-ask").onsubmit = (event) => {
  event.preventDefault();
  firstQuestion = $("welcome-question").value.trim();
  $("welcome-send").disabled = Boolean(firstQuestion);
  poll();
};

/** Says whether it can be asked yet, and takes a question that waited to the monkey's own page. */
function refreshWelcome(now, arrived) {
  const { id: step, tab } = now;
  if (arrived) openWelcome(now)?.focus();
  if (step === "start" && !me.setup.monkeys && atLeast("admin")) drawBegin($("welcome-start"), arrived);
  if (step !== "ask") return;
  const agent = agents.find((one) => one.id === tab);
  if (!agent) return;
  const coming = onItsWay();
  const ready = !coming && agent.state === "running" && !learningNow(agent);
  $("welcome-what").textContent = ready ? `${agent.name} has read your documents.`
    : coming ? `${agent.name} can answer as soon as the AI is here. Ask now, and we keep your question.` : `${agent.name} is reading your documents. Ask now, and we keep your question.`;
  if (agent.error) say($("welcome-problem"), agent.error);
  $("welcome-send").textContent = ready ? "Ask" : "Ask when ready";
  $("welcome-waiting").textContent = !ready && firstQuestion ? "Your question is sent as soon as it is ready. Keep this page open." : "";
  paint($("welcome-end"), [ready, Boolean(firstQuestion), agent.name], () => {
    if (!ready && firstQuestion) return [];
    const box = ready ? tipBox(["good", "Search Monkey is set up", "To see this guide again, press Getting started in the menu."])
      : tipBox(["plain", "You need not wait here", `You can look around, or do something else. We tell you when ${agent.name} has read your documents.`]);
    box.append(element("p", "", link(ready ? "Go to your monkeys" : "Look around", "#", "", "")));
    return [box];
  });
  if (ready && firstQuestion) location.assign(`/agents/${agent.id}/#test?${new URLSearchParams({ ask: firstQuestion })}`);
}

document.addEventListener("visibilitychange", () => { if (!document.hidden && me) poll(); });
poll();
