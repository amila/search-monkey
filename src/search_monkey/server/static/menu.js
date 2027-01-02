"use strict";
// The menu of one monkey. Some of its pages are the control plane's and some are its own, but to people they are one place, so
// both draw the menu from this list. The home of the monkey sums up the same sections, in the same order and with the same names.

const MONKEY_MENU = [
  { items: [
    { name: "home", text: "Home", icon: "M4 11l8-7 8 7v9h-5v-6H9v6H4z" },
    { name: "test", text: "Ask", own: true, icon: "M4 5h16v11h-8l-4 4v-4H4zM12 7.5v6M9 10.5h6" },
    { name: "job", text: "Jobs", own: true, icon: "M4 6h6v5H4zM14 13h6v5h-6zM10 8.5h4v7" },
  ] },
  { head: "Set up", what: "What it answers from, how, and for whom. Choose a line to see more or change it.", items: [
    { name: "documents", text: "Documents", operator: true, icon: "M6 3h8l4 4v14H6zM14 3v4h4" },
    { name: "answers", text: "How it answers", operator: true, icon: "M12 4l2.2 5.8L20 12l-5.800 2.200L12 20l-2.200-5.800L4 12l5.800-2.200z" },
    { name: "addons", text: "Add-ons", operator: true, icon: "M9 3v5M15 3v5M6 8h12v3a6 6 0 0 1-12 0zM12 17v4" },
    { name: "access", text: "Who can ask", operator: true, onServer: true, icon: "M12.5 8a3.5 3.5 0 1 1-7 0 3.5 3.5 0 0 1 7 0zM2.5 20c0-4 2.5-6 6.5-6s6.5 2 6.5 6M15.5 4.800a3.5 3.5 0 0 1 0 6.400M18 14.600c2.200.8 3.5 2.600 3.5 5.400" },
    { name: "connect", text: "Connect AI tools", icon: "M8 15.500a3.5 3.5 0 1 1-7 0 3.5 3.5 0 0 1 7 0zM7 13L19 3M15 6.500l3 3M12 9l2 2" },
  ] },
  { head: "Look after it", what: "How it is doing, and what people ask it.", items: [
    { name: "checks", text: "Monitor and improve", operator: true, own: true, icon: "M3 13h4l3-7 4 12 3-5h4" },
    { name: "notes", text: "What it knows", operator: true, own: true, icon: "M5 4h6a2 2 0 0 1 2 2v14a2 2 0 0 0-2-2H5zM19 4h-4a2 2 0 0 0-2 2v14a2 2 0 0 1 2-2h4z" },
    { name: "questions", text: "My questions", forOperators: "Users' questions", own: true, icon: "M4 5h16v11h-8l-4 4v-4H4z" },
    { name: "history", text: "History and logs", operator: true, icon: "M12 4a8 8 0 1 0 0 16 8 8 0 0 0 0-16zM12 8v4l3 2" },
  ] },
];

/** The sections of this monkey that this person has, each with its address. me: what the control plane says of them. */
function monkeyMenu(id, me) {
  const operator = ["operator", "admin"].includes(me?.role);
  const address = ({ name, own }) => (own ? `/agents/${id}/#${name}` : name === "home" ? `/#agent/${id}` : name === "answers" ? `/#edit/${id}` : `/#agent/${id}/${name}`);
  return MONKEY_MENU.map(({ head, what, items }) => ({
    head: operator ? head : undefined, // the few that others have need none
    what,
    items: items.filter((one) => (operator || !one.operator) && !(one.onServer && me?.desktop))
      .map((one) => ({ ...one, text: operator && one.forOperators || one.text, href: address(one) })),
  })).filter((group) => group.items.length);
}

function menuIcon(path) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const line = document.createElementNS("http://www.w3.org/2000/svg", "path");
  svg.setAttribute("class", "icon");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("viewBox", "0 0 24 24");
  line.setAttribute("d", path);
  svg.append(line);
  return svg;
}

/** The groups of the menu. draw: makes the link of one section. */
function menuGroups(groups, draw) {
  return groups.map(({ head, items }) => {
    const group = document.createElement("div");
    group.className = "menu-group";
    if (head) {
      const title = document.createElement("p");
      title.textContent = head;
      group.setAttribute("role", "group");
      group.setAttribute("aria-label", head);
      group.append(title);
    }
    group.append(...items.flatMap(draw));
    return group;
  });
}
