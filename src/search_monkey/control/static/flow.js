// The canvas on which people draw a flow: cards for its steps, and lines between them. It knows how to draw, move and join
// them, and nothing of what a step does: control.js tells it that.
"use strict";

const CARD = { width: 196, height: 96, apart: 236, below: 124 };

class Canvas {
  /** node: where it is drawn. about: for a step, { title, note, picture, group, ways: [[name, words], ...], wrong }.
      fits: whether a line may go from one step to another, by what they are. changed: called after someone changed the flow.
      picked: called when a step is chosen, or none. */
  constructor(node, { about, fits, changed, picked }) {
    Object.assign(this, { node, about, fits, changed, picked, steps: [], lines: [], chosen: null, line: null, held: null });
    this.ground = document.createElement("div");
    this.ground.className = "ground";
    this.svg = this.shape("svg");
    this.svg.setAttribute("aria-hidden", "true");
    node.replaceChildren(this.ground);
    node.addEventListener("click", (event) => { if (!this.moved && (event.target === node || event.target === this.ground)) this.choose(null); });
  }

  make(tag, className, ...content) {
    const node = document.createElement(tag);
    node.className = className;
    node.append(...content);
    return node;
  }

  press(title, picture, work, kind) {
    const node = this.make("button", kind);
    node.type = "button";
    if (picture) {
      const [svg, use] = [this.shape("svg", { class: "icon" }), this.shape("use", { href: `#${picture}` })];
      svg.append(use);
      node.append(svg);
    }
    node.append(this.make("span", "", title));
    node.onclick = work;
    return node;
  }

  shape(name, more = {}) {
    const node = document.createElementNS("http://www.w3.org/2000/svg", name);
    for (const [key, value] of Object.entries(more)) node.setAttribute(key, value);
    return node;
  }

  show({ steps, lines }) {
    this.steps = structuredClone(steps);
    this.lines = structuredClone(lines);
    this.chosen = this.line = null;
    this.draw();
  }

  get flow() { return { steps: this.steps, lines: this.lines }; }
  step(id) { return this.steps.find((one) => one.id === id); }
  into(id) { return this.lines.filter((one) => one.to === id); }
  out(id, way) { return this.lines.filter((one) => one.from === id && (way === undefined || one.way === way)); }
  /** Only a start leads to more than one step at once. */
  many(id) { return this.about(this.step(id)).group === "start"; }
  reaches(from, to) { return from === to || this.out(from).some((one) => this.reaches(one.to, to)); }
  mayJoin(from, to) { return from !== to && this.fits(this.step(from), this.step(to)) && !this.reaches(to, from); }
  /** The ways out that lead nowhere yet: [step, way]. */
  loose() { return this.steps.flatMap((one) => this.about(one).ways.filter(([way]) => !this.out(one.id, way).length).map(([way]) => [one, way])); }

  choose(id) {
    this.line = null;
    this.chosen = id;
    this.draw();
    this.picked(this.step(id) ?? null);
  }

  // --- changing the flow

  join(from, way, to) {
    this.lines = this.lines.filter((one) => one.from !== from || one.way !== way || (this.many(from) && one.to !== to));
    if (to) this.lines.push({ from, to, way });
  }

  add(step) {
    let number = 1;
    while (this.step(`${step.kind}-${number}`)) number += 1;
    const made = { x: 24, y: 24, ...step, id: `${step.kind}-${number}` };
    this.steps.push(made);
    return made;
  }

  /** Puts a step between those that lines join. */
  between(lines, step) {
    const [{ to }] = lines;
    for (const line of lines) line.to = step.id;
    const [[way]] = this.about(step).ways;
    this.join(step.id, way, to);
  }

  /** The line under a point, if this step can stand on it. */
  lineAt({ x, y }, step) {
    return this.lines.find((line) => {
      const [a, b] = this.ends(line);
      return line.from !== step.id && line.to !== step.id && Math.hypot((a.x + b.x) / 2 - x, (a.y + b.y) / 2 - y) < 48
        && this.fits(this.step(line.from), step) && this.fits(step, this.step(line.to));
    });
  }

  /** A step that was dropped: between two others if it is on their line, which makes room for it. */
  dropped(step) {
    const line = !this.lines.some((one) => one.from === step.id || one.to === step.id)
      && this.lineAt({ x: step.x + CARD.width / 2, y: step.y + CARD.height / 2 }, step);
    if (!line) return;
    const from = this.step(line.from);
    const after = this.step(line.to);
    const need = from.x + 2 * CARD.apart - after.x;
    if (need > 0) for (const one of this.steps) if (one !== step && this.reaches(after.id, one.id)) one.x += need;
    [step.x, step.y] = [from.x + CARD.apart, Math.round((from.y + after.y) / 2)];
    this.between([line], step);
  }

  remove(id) {
    const [into, onward] = [this.into(id), this.out(id)];
    this.lines = this.lines.filter((one) => one.from !== id && one.to !== id);
    // Those before it go on to what came after, if there is only one such step.
    if (onward.length === 1) for (const one of into) if (this.fits(this.step(one.from), this.step(onward[0].to))) this.join(one.from, one.way, onward[0].to);
    this.steps = this.steps.filter((one) => one.id !== id);
    this.choose(null);
    this.changed();
  }

  /** Columns from left to right, by how far a step is from the beginning. */
  tidy() {
    const column = new Map();
    const far = (step) => {
      if (!column.has(step.id)) column.set(step.id, Math.max({ start: 0, source: 1, middle: 2, storage: 2 }[this.about(step).group], ...this.into(step.id).map((one) => far(this.step(one.from)) + 1)));
      return column.get(step.id);
    };
    this.steps.forEach(far);
    const columns = this.steps.reduce((all, one) => all.set(far(one), [...(all.get(far(one)) ?? []), one]), new Map());
    const most = Math.max(1, ...[...columns.values()].map((some) => some.length));
    for (const [number, some] of [...columns].sort(([a], [b]) => a - b)) {
      const height = (one) => { // what leads to it, and of two ways out the upper one first
        const before = this.into(one.id).map((line) => this.step(line.from).y + this.spot(line) / 100);
        return before.length ? before.reduce((a, b) => a + b) / before.length : one.y;
      };
      const order = some.map((one) => [height(one), one]).sort(([a], [b]) => a - b);
      order.forEach(([, one], i) => { [one.x, one.y] = [24 + number * CARD.apart, Math.round(24 + (i + (most - some.length) / 2) * CARD.below)]; });
    }
  }

  // --- drawing

  /** How far down a card the line leaves it. */
  spot({ from, way }) {
    const { ways } = this.about(this.step(from));
    return ways.length === 1 ? CARD.height / 2 : 30 + 40 * ways.findIndex(([name]) => name === way);
  }

  ends(line) {
    const [a, b] = [this.step(line.from), this.step(line.to)];
    return [{ x: a.x + CARD.width, y: a.y + this.spot(line) }, { x: b.x - 7, y: b.y + CARD.height / 2 }];
  }

  path(a, b) {
    const bend = Math.max(30, Math.abs(b.x - a.x) / 2);
    return `M${a.x} ${a.y}C${a.x + bend} ${a.y} ${b.x - bend} ${b.y} ${b.x} ${b.y}`;
  }

  draw() {
    const focused = this.ground.contains(document.activeElement) && document.activeElement.closest(".step")?.dataset.id;
    this.ground.replaceChildren(this.svg, ...this.steps.map((step) => this.card(step)));
    this.drawLines();
    if (focused) this.cardOf(focused)?.querySelector("button").focus({ preventScroll: true });
  }

  cardOf(id) { return [...this.ground.querySelectorAll(".step")].find((one) => one.dataset.id === id); }

  card(step) {
    const { title, note, picture, group, words, ways, wrong } = this.about(step);
    const node = this.make("div", `step at-${group}${step.id === this.chosen ? " chosen" : ""}`, this.make("span", "note", words));
    const open = this.press(title, picture, () => this.moved || this.choose(step.id), "open");
    open.setAttribute("aria-pressed", String(step.id === this.chosen));
    node.dataset.id = step.id;
    node.append(open, this.make("span", wrong ? "note wrong" : "note", note));
    [node.style.left, node.style.top] = [`${step.x}px`, `${step.y}px`];
    node.onpointerdown = (event) => this.grab(event, step, node);
    for (const [way, text] of ways) {
      const dot = this.make("span", "dot", ...(text ? [this.make("span", "note", text)] : []));
      dot.style.top = `${this.spot({ from: step.id, way })}px`;
      dot.title = "Pull a line from here to the next step";
      dot.onpointerdown = (event) => this.pull(event, step, way);
      node.append(dot);
    }
    return node;
  }

  drawLines(pulled = null) {
    const far = (side, own) => Math.max(...this.steps.map((one) => one[side] + own), 0) + 40;
    const [width, height] = [far("x", CARD.width), far("y", CARD.height)];
    this.ground.style.minWidth = `${width}px`;
    this.ground.style.minHeight = `${height}px`;
    this.svg.replaceChildren(this.arrow());
    this.ground.querySelectorAll(".cut").forEach((one) => one.remove());
    for (const line of this.lines) {
      const [a, b] = this.ends(line);
      const d = this.path(a, b);
      const wide = this.shape("path", { d, class: "wide" });
      wide.onclick = () => { this.line = line; this.chosen = null; this.draw(); this.picked(null); };
      this.svg.append(this.shape("path", { d, class: line === this.line ? "line chosen" : "line", "marker-end": "url(#flow-arrow)" }), wide);
      if (line !== this.line) continue;
      const cut = this.press("×", "", () => { this.lines = this.lines.filter((one) => one !== line); this.line = null; this.draw(); this.changed(); }, "cut");
      cut.setAttribute("aria-label", "Remove this line");
      [cut.style.left, cut.style.top] = [`${(a.x + b.x) / 2 - 16}px`, `${(a.y + b.y) / 2 - 16}px`];
      this.ground.append(cut);
    }
    if (pulled) this.svg.append(this.shape("path", { d: this.path(...pulled), class: "line pulled" }));
  }

  arrow() {
    const [defs, marker] = [this.shape("defs"), this.shape("marker", { id: "flow-arrow", viewBox: "0 0 8 8", refX: 5, refY: 4, markerWidth: 7, markerHeight: 7, orient: "auto" })];
    marker.append(this.shape("path", { d: "M0 0L8 4L0 8z" }));
    defs.append(marker);
    return defs;
  }

  // --- the pointer

  /** Where an event is on the ground. */
  point(event) {
    const { left, top } = this.ground.getBoundingClientRect();
    return { x: event.clientX - left, y: event.clientY - top };
  }

  /** Follows the pointer until it is let go, by moving(point) and then done(point, moved). A cancelled touch moves nothing. */
  follow(event, moving, done) {
    if (event.button || !event.isPrimary) return;
    const from = this.point(event);
    let moved = false;
    const move = (now) => {
      const at = this.point(now);
      moved ||= Math.hypot(at.x - from.x, at.y - from.y) > 4;
      if (moved) moving(at, from);
    };
    const end = (now) => {
      document.removeEventListener("pointermove", move);
      document.removeEventListener("pointerup", end);
      document.removeEventListener("pointercancel", end);
      done(now.type === "pointerup" ? this.point(now) : null, moved);
    };
    document.addEventListener("pointermove", move);
    document.addEventListener("pointerup", end);
    document.addEventListener("pointercancel", end);
  }

  grab(event, step, node) {
    const { x, y } = step;
    this.follow(event, (at, from) => {
      [step.x, step.y] = [Math.max(0, Math.round(x + at.x - from.x)), Math.max(0, Math.round(y + at.y - from.y))];
      [node.style.left, node.style.top] = [`${step.x}px`, `${step.y}px`];
      node.classList.add("held");
      this.drawLines();
    }, (at, moved) => {
      if (!moved) return;
      if (at) this.dropped(step);
      else [step.x, step.y] = [x, y];
      this.draw();
      this.changed();
      this.moved = true; // the click that follows is the end of the move, and opens nothing
      setTimeout(() => { this.moved = false; }, 50);
    });
  }

  pull(event, step, way) {
    event.stopPropagation();
    event.preventDefault();
    const start = { x: step.x + CARD.width, y: step.y + this.spot({ from: step.id, way }) };
    const under = ({ x, y }) => this.steps.find((one) => x > one.x - 24 && x < one.x + CARD.width + 8 && y > one.y - 12 && y < one.y + CARD.height + 12 && this.mayJoin(step.id, one.id));
    this.follow(event, (at) => {
      const to = under(at);
      for (const card of this.ground.querySelectorAll(".step")) card.classList.toggle("target", card.dataset.id === to?.id);
      this.drawLines([start, at]);
    }, (at, moved) => {
      const to = at && moved && under(at);
      if (to) this.join(step.id, way, to.id);
      this.draw();
      if (to) this.changed();
    });
  }
}
