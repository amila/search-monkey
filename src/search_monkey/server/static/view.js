"use strict";
// Shows the page of a document that an answer cites. What it says is set as text, never as markup.

const $ = (id) => document.getElementById(id);
const BASE = location.pathname.match(/^\/agents\/[^/]+(?=\/)/)?.[0] || "";
const wanted = new URLSearchParams(location.search);
const path = wanted.get("path") || "";
const q = wanted.get("q") || ""; // the question whose answer led here
let page = Number(wanted.get("page")) || 1;
if (wanted.get("panel")) document.body.classList.add("beside"); // beside an answer, which says what it is

const show = (id, on) => { $(id).hidden = !on; };
const say = (id, text) => { $(id).textContent = text; show(id, Boolean(text)); };

async function get() {
  const token = BASE ? null : sessionStorage.getItem("token");
  const response = await fetch(`${BASE}/api/view?${new URLSearchParams({ path, page, q })}`,
    { headers: token ? { Authorization: `Bearer ${token}` } : {} });
  const reply = await response.json().catch(() => ({}));
  if (response.ok) return reply;
  if (response.status === 401) {
    // Signing in brings them back here. An agent on its own asks for its token instead.
    if (BASE) location.assign(`/auth/sign-in?${new URLSearchParams({ to: location.pathname + location.search })}`);
    else show("token-form", true);
  }
  const old = response.status === 404 && !reply.error?.includes("document");
  throw new Error(old ? "This monkey cannot show documents yet. Whoever runs it has to upgrade it."
    : reply.error || `The server answered with status ${response.status}.`);
}

const plain = (words) => words.replace(/[\s|#*_-]+/g, "").toLowerCase();

// In a Word file, marks the paragraphs of the passage, or of the whole cited part if none was picked out.
function mark(box, passage) {
  const part = plain(passage);
  const found = [...box.querySelectorAll("p, tr")].filter((node) => {
    const words = plain(node.textContent);
    return words.length >= 12 && part.includes(words);
  });
  for (const node of found) node.classList.add("cited");
  return found[0];
}

async function draw(found) {
  document.title = found.title;
  $("title").textContent = found.title;
  $("where").textContent = `${found.name}, ${found.place}`;
  say("note", found.note || "");
  if (/^https?:\/\//.test(found.address || "")) {
    $("source-link").href = found.address;
    show("source", true);
  }
  show("turn", found.kind !== "word" && found.pages > 1);
  $("at").textContent = `${found.page} of ${found.pages}`;
  $("back").disabled = found.page <= 1;
  $("next").disabled = found.page >= found.pages;
  let first;
  show("page", found.kind === "pdf");
  show("word", found.kind === "word");
  show("text", found.kind === "text");
  if (found.kind === "pdf") {
    $("picture").src = `data:image/png;base64,${found.image}`;
    $("picture").alt = found.text || `Page ${found.page}`;
    $("marks").replaceChildren(...found.boxes.map(([left, top, width, height]) => {
      const box = document.createElement("div");
      // Set one by one, which the page's policy allows.
      Object.assign(box.style, { left: `${left * 100}%`, top: `${top * 100}%`, width: `${width * 100}%`, height: `${height * 100}%` });
      return box;
    }));
  } else if (found.kind === "word") {
    const bytes = Uint8Array.from(atob(found.file), (letter) => letter.charCodeAt(0));
    // Alt chunks are web pages inside a Word file, so they are left out.
    await docx.renderAsync(bytes, $("word"), $("word-styles"), { renderAltChunks: false, useBase64URL: true });
    // Links come from the document, and could lead anywhere.
    for (const link of $("word").querySelectorAll("a[href]")) {
      if (/^https?:/i.test(link.getAttribute("href"))) Object.assign(link, { target: "_blank", rel: "noopener noreferrer" });
      else if (!link.getAttribute("href").startsWith("#")) link.removeAttribute("href");
    }
    first = mark($("word"), found.marks.join("\n") || found.text);
  } else {
    $("text").replaceChildren(...found.text.split("\n").flatMap((line, i) => {
      const marked = line.trim() && found.marks.includes(line);
      const node = marked ? document.createElement("mark") : document.createTextNode(line);
      if (marked) node.textContent = line;
      return i ? ["\n", node] : [node];
    }));
    first = $("text").querySelector("mark");
  }
  if (found.kind === "pdf") {
    await $("picture").decode(); // the marks have no place until the picture has its size
    first = $("marks").firstElementChild;
  }
  // A guess, so it says what it is.
  const marked = found.boxes.length || found.marks.length;
  say("guess", marked ? "Highlighted: the lines that best match the answer." : "");
  first?.scrollIntoView({ block: "center" });
}

async function open() {
  say("problem", "");
  try {
    await draw(await get());
  } catch (error) {
    $("title").textContent = "The document cannot be shown";
    say("problem", error.message);
  }
}

function turn(by) {
  page += by;
  wanted.set("page", page);
  history.replaceState(null, "", `${location.pathname}?${wanted}`);
  scrollTo(0, 0);
  open();
}

$("back").onclick = () => turn(-1);
$("next").onclick = () => turn(1);
$("token-form").onsubmit = (event) => {
  event.preventDefault();
  sessionStorage.setItem("token", $("token").value.trim());
  show("token-form", false);
  open();
};
open();
