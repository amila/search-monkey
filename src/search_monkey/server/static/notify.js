"use strict";
/* Tells people that work they started is done, if they are no longer on the page where it goes on. Used by the control plane's
   page and by that of an agent. docs/contributing/design.md says when to use it.

   What is waited for and what was not seen yet are kept in the browser, so that it goes on from page to page, and after the
   browser was closed. Only names are kept and no text from documents. Everything is set as text, never as markup. */
const notify = (() => {
  const PLACE = "search-monkey-notices";
  const EVERY = 5000, LATER = 15000; // between two looks: in the first ten minutes, and after that
  const LONGEST = 3 * 24 * 3600e3; // what never ends is forgotten
  const SETTLED = 20000; // a monkey that did nothing for so long after a start has nothing to learn
  const $ = (id) => document.getElementById(id);
  const plural = (count, word) => `${count.toLocaleString()} ${word}${count === 1 ? "" : "s"}`;

  // --- what is kept

  const empty = () => ({ user: null, waiting: {}, notices: [] });
  let held = empty(); // if the browser keeps nothing, it lasts as long as the page
  function read() {
    try {
      held = { ...empty(), ...JSON.parse(localStorage.getItem(PLACE)) };
    } catch { /* not allowed, or not ours */ }
    return held;
  }
  function change(work) {
    const all = read();
    work(all);
    held = all;
    try {
      localStorage.setItem(PLACE, JSON.stringify(all));
    } catch { /* see above */ }
    draw();
  }

  // --- kinds of work
  // url: where it says how it is. done: what to tell, null while it goes on, or "forget". on: the views of the agent's page where
  // people see it for themselves. was: what was so before the work began, where that is needed to know the new from the old.

  const monkeyOf = (base) => base.split("/")[2];
  const tested = ({ name, base }, run) => (run.outcome === "finished"
    ? { title: `${name} has answered its test questions`, text: `${run.correct} of ${run.total} right.`, link: `${base}/#runs?run=${encodeURIComponent(run.id)}` }
    : { title: `The test of ${name} ended early`, text: "There is no result.", bad: true });
  const KINDS = {
    learning: {
      url: ({ base }) => `${base}/api/ingest`,
      on: ["files"],
      mark: ({ finished_at: at }) => at,
      done(item, { status, finished_at: at, error, watch_minutes: every = 0, files = {} }) {
        if (status !== "idle") {
          if (status !== "checking") item.worked = true;
          return null;
        }
        const fresh = item.worked || (at && at !== item.was);
        if (!fresh) {
          item.idle ??= Date.now();
          const idle = Date.now() - item.idle;
          if (!item.start) return idle > Math.max(15, every + 2) * 60e3 ? "forget" : null; // it looked, and found nothing new
          if (idle < SETTLED) return null;
          return { title: `${item.name} is running`, text: files.ingested === 0 ? "It has no documents yet. Add some, and it learns them." : "You can ask it now." };
        }
        const some = files.ingested === undefined ? "" : `It knows ${plural(files.ingested + (files.duplicate ?? 0), "document")}. `;
        if (files.failed || error) return { title: `${item.name} is done learning, with a problem`, text: files.failed ? `${some}${plural(files.failed, "document")} could not be read.` : `${some}You can ask it, but something went wrong on the way.`, bad: true };
        return { title: `${item.name} has learned its documents`, text: `${some}You can ask it now.` };
      },
    },
    testing: {
      url: ({ base }) => `${base}/api/checks/runs?trials=false&limit=1`,
      on: ["overview", "checks", "runs"],
      mark: ({ runs }) => runs[0]?.id ?? "",
      done: (item, { runs: [run] }) => (!run || run.id === item.was || run.outcome === "running" ? null : tested(item, run)),
    },
    trying: {
      url: ({ base }) => `${base}/api/checks/runs?trials=true&limit=1`,
      on: ["try", "runs"],
      mark: ({ runs }) => runs[0]?.id ?? "",
      done: (item, { runs: [run] }) => (!run || run.id === item.was || run.outcome === "running" ? null
        : { ...tested(item, run), title: run.outcome === "finished" ? `Your change to ${item.name} was tried` : `Trying your change to ${item.name} ended early` }),
    },
    improving: {
      url: ({ base }) => `${base}/api/improvements`,
      on: ["checks"],
      done({ name }, { running, waiting, past }) {
        if (running) return null;
        if (waiting.length) return { title: `${name} has found ${plural(waiting.length, "improvement")}`, text: "Nothing changes until you choose Apply." };
        if (["failed", "stopped"].includes(past[0]?.status)) return { title: `${name} stopped looking for improvements`, text: "There is no result.", bad: true };
        return { title: `${name} has looked for improvements`, text: past[0]?.status === "applied" ? "It has improved. See what changed." : "Nothing did better, so nothing was changed." };
      },
    },
    drafting: {
      url: ({ base }) => `${base}/api/checks/drafts`,
      on: ["drafts"],
      done({ name }, { running, error, drafts }) {
        if (running) return null;
        const text = drafts.length ? `${plural(drafts.length, "question")} to look through.` : "None came out of it.";
        return { title: error ? `Drafting questions for ${name} ended early` : `Test questions for ${name} are drafted`, text, bad: Boolean(error) };
      },
    },
    weighing: {
      url: ({ base }) => `${base}/api/notes`,
      on: ["notes"],
      done({ name }, { testing, test }) {
        if (testing) return null;
        if (test?.status !== "done") return { title: `The test of what ${name} knows ended without a result`, text: "Its skills and notes are as they were.", bad: true };
        return { title: `What ${name} knows was tested`, text: `${test.with} of ${test.questions} right with its skills and notes, ${test.without} without them.` };
      },
    },
    answering: {
      url: ({ base, id }) => `${base}/api/questions/${encodeURIComponent(id)}`,
      done: ({ name }, { finished_at: at, status }) => (!at ? null
        : status === "done" ? { title: `${name} has answered your question`, text: "" } : { title: `${name} could not answer your question`, text: "You can ask it again.", bad: true }),
    },
    job: {
      url: ({ base, id }) => `${base}/api/recipe-runs/${encodeURIComponent(id)}`,
      done: ({ name, job }, { status, results }) => (status === "running" ? null
        : status === "done" ? { title: `${job} is done`, text: `${name} has ${plural(results.length, "result")} for you.` } : { title: `${job} did not work`, text: `${name} says why.`, bad: true }),
    },
    // The model of an Ollama that someone added.
    fetching: {
      url: () => "/api/ollama",
      done(item, { doing }) {
        if (!doing) return "forget";
        if (["getting", "paused"].includes(doing.state)) return null;
        return doing.state === "done" ? { title: "Ollama is ready", text: "The AI model is here. Your monkeys can use it now." }
          : { title: "The AI model could not be downloaded", text: doing.said, link: "/#add-provider/ollama", bad: true };
      },
    },
    collecting: {
      url: () => "/api/connectors",
      done({ id, name, was }, { connectors }) {
        const one = connectors.find((some) => some.name === id);
        if (!one || one.state === "stopped") return "forget";
        if (["collecting", "waiting"].includes(one.state) || (one.last_at ?? null) === was) return null;
        if (one.state === "look") return { title: `${name} had a problem`, text: "Not everything could be collected.", bad: true };
        const { added = 0, changed = 0 } = one.last ?? {};
        return { title: `${name} has collected its documents`, text: added || changed ? `${added.toLocaleString()} new and ${changed.toLocaleString()} changed.` : "Nothing is new." };
      },
    },
  };

  // --- where people are

  const page = () => location.pathname + location.search + location.hash;
  /** Whether people see this for themselves. A page may know more: see showing. */
  function here(notice) {
    const { kind, base, link, stay } = notice;
    if (document.hidden || stay) return false;
    if (page() === link || api.showing(notice)) return true;
    const [name, id, last] = location.hash.slice(1).split("?")[0].split("/");
    if (kind === "fetching") return location.pathname === "/" && name === "add-provider";
    if (kind === "collecting") return location.pathname === "/" && name === "connectors" && !id;
    if (base === undefined) return false;
    if (kind === "learning" && location.pathname === "/") return (name === "agent" ? id : name === "welcome" && id === "ask" ? last : null) === monkeyOf(base);
    return location.pathname === `${base}/` && Boolean(KINDS[kind]?.on?.includes(name || "overview"));
  }

  // --- looking how it goes

  async function get(url) {
    const token = url.startsWith("/agents/") ? null : sessionStorage.getItem("token"); // of an agent that runs by itself
    const response = await fetch(url, { headers: token ? { Authorization: `Bearer ${token}` } : {} });
    if (!response.ok) throw Object.assign(new Error(), { status: response.status });
    return response.json();
  }

  /** The agent does not say. The control plane knows whether that is for good. */
  async function unheard(item, status) {
    if (status === 403 || status === 404) return "forget";
    if (!item.base) return null;
    const { state } = await get(`/api/agents/${monkeyOf(item.base)}`);
    if (state === "stopped") return "forget"; // by a person, who knows
    return state === "crashed" ? { title: `${item.name} stopped working`, text: "What it was doing is not done.", link: `/#agent/${monkeyOf(item.base)}`, bad: true } : null;
  }

  async function look(item) {
    try {
      return KINDS[item.kind].done(item, await get(KINDS[item.kind].url(item)));
    } catch (error) {
      if (error.status === 401 || !("status" in error)) throw error;
      return unheard(item, error.status);
    }
  }

  let timer, looking = false;
  async function round() {
    clearTimeout(timer);
    if (looking) return;
    looking = true;
    let wait = EVERY;
    try {
      for (const [key, item] of Object.entries(read().waiting)) {
        const old = Date.now() - item.since;
        if (old > 600e3 && Date.now() - (item.looked ?? 0) < LATER) continue;
        const found = old > LONGEST || !Object.hasOwn(KINDS, item.kind) ? "forget" : await look(item);
        change((all) => {
          if (all.waiting[key]?.since !== item.since) return; // begun anew meanwhile, or told by another tab
          if (!found) {
            all.waiting[key] = { ...item, looked: Date.now() };
            return;
          }
          delete all.waiting[key];
          if (found !== "forget") add(all, { ...item, ...found, key });
        });
      }
    } catch {
      wait = LATER; // signed out, or nobody answers: later
    }
    looking = false;
    plan(wait);
  }
  function plan(wait) {
    clearTimeout(timer);
    if (Object.keys(read().waiting).length) timer = setTimeout(round, wait);
  }

  function add(all, { key, kind, base, id, job, link, title, text, bad = false, stay = false }) {
    all.notices = all.notices.filter((one) => one.key !== key);
    const notice = { key, kind, base, id, job, link, title, text, bad, stay, at: Date.now() };
    if (!here(notice)) all.notices.push(notice);
  }

  // --- what people see

  function element(tag, className, ...content) {
    const node = document.createElement(tag);
    node.className = className;
    node.append(...content);
    return node;
  }
  function press(text, work) {
    const node = element("button", "", text);
    node.type = "button";
    node.onclick = work;
    return node;
  }
  const close = (key) => change((all) => { all.notices = all.notices.filter((one) => one.key !== key); });

  function card({ key, link, title, text, bad, stay }) {
    const node = element("li", bad ? "notice bad" : "notice");
    const words = element("div", "", element("strong", "", title), ...(text ? [element("p", "", text)] : []));
    const go = element("a", "button", bad ? "See what happened" : "Show me");
    go.href = link;
    if (stay) go.onclick = () => close(key); // the others go once people are there
    const end = press("Close", () => {
      close(key);
      ($("notices-list").querySelector("button") ?? document.querySelector("main:not([hidden]) h1"))?.focus({ preventScroll: true });
    });
    for (const one of [go, end]) one.setAttribute("aria-label", `${one.textContent}: ${title}`);
    node.append(words, element("div", "actions", go, end));
    return node;
  }

  const drawn = new Map(); // by key, so that what is there keeps its place and the focus
  function draw() {
    const box = $("notices-box");
    if (!box) return;
    const seen = held.notices.filter(here);
    if (seen.length) return change((all) => { all.notices = all.notices.filter((one) => !here(one)); });
    const now = new Map(held.notices.map((one) => [`${one.key} ${one.at}`, one]));
    for (const [id, node] of drawn) {
      if (now.has(id)) continue;
      node.remove();
      drawn.delete(id);
    }
    for (const [id, notice] of now) {
      if (drawn.has(id)) continue;
      drawn.set(id, card(notice));
      $("notices-list").prepend(drawn.get(id)); // the newest first
    }
    $("notices-all").hidden = drawn.size < 2;
  }

  function begin() {
    const list = element("ul", "");
    list.id = "notices-list";
    list.setAttribute("aria-live", "polite"); // read out as they come
    const all = press("Close all", () => change((kept) => { kept.notices = []; }));
    all.id = "notices-all";
    const box = element("section", "", all, list);
    box.id = "notices-box";
    box.setAttribute("aria-label", "Work that is done");
    document.body.append(box);
    // What the page itself says was done, such as "Saved", is a notice in the same corner.
    for (const said of document.querySelectorAll("[data-said]")) {
      const close = press("×", () => { said.hidden = true; });
      close.className = "close";
      close.setAttribute("aria-label", "Close");
      box.prepend(element("div", "said", said, close));
    }
    read();
    draw();
    addEventListener("hashchange", () => draw());
    document.addEventListener("visibilitychange", () => draw());
    addEventListener("storage", ({ key }) => { // another tab
      if (key !== PLACE && key !== null) return;
      if (key === null) held = empty();
      read();
      draw();
      plan(EVERY);
    });
    plan(0);
  }

  const api = {
    /** How it is before the work begins, for expect(). It never fails, since the work matters more. */
    mark: async (kind, item) => {
      try {
        return KINDS[kind].mark(await get(KINDS[kind].url(item)));
      } catch {
        return null;
      }
    },
    /** Someone started this, and wants to know when it is done. item: name, which the notice says, link, where it leads, base, the
        address of the agent's page ("" if it runs by itself), id where there can be several, and was, from mark(). */
    expect(kind, item) {
      const key = [kind, item.base ?? "", ["answering", "collecting"].includes(kind) ? item.id : ""].join(" ");
      change((all) => {
        const before = kind === "learning" ? all.waiting[key] : null; // more documents, while it learns the others
        all.waiting[key] = { ...item, kind, since: Date.now(), ...(before && { was: before.was, worked: before.worked, start: before.start || item.start }) };
        all.notices = all.notices.filter((one) => one.key !== key);
      });
      plan(EVERY);
    },
    /** Something that the page itself waited for is done, and people went on: { title, text, link, bad }. It stays until they close or follow
        it, since the page that it leads to does not say how it went. */
    tell: (notice) => change((all) => add(all, { ...notice, stay: true, key: `told ${notice.link}` })),
    /** Who is signed in. What was kept for someone else is dropped. */
    of(user) {
      if (read().user !== user) change((all) => Object.assign(all, all.user === null ? { user } : { ...empty(), user }));
    },
    /** Signed out: nobody else is to read it. */
    clear: () => change((all) => Object.assign(all, empty())),
    /** A page sets this if it knows better whether people see something for themselves. */
    showing: () => false,
  };
  begin();
  return api;
})();
