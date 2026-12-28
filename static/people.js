// Who is here, and looking after them. Moderators look after viewers, the host after everyone.

import { el, sure } from "/static/common.js";
import { roleName } from "/static/chat.js";

const conditions = { buffering: "Loading", away: "Not watching", ok: "" };

// The buttons for one person, given my own role. `change` does the work.
export function personButtons(mine, person, change) {
  if (mine === "viewer" || person.role === "host" || (mine === "mod" && person.role !== "viewer")) return [];
  const buttons = [sure(el("button.also.grave", { type: "button" }, "Remove"), "Remove " + person.name + "?",
    () => change(person.id, "remove"))];
  if (mine === "host") {
    buttons.unshift(el("button.also", { type: "button",
      onclick: () => change(person.id, person.role === "mod" ? "viewer" : "mod") },
      person.role === "mod" ? "Stop being moderator" : "Make moderator"));
  }
  return buttons;
}

// Rows stay put when something else changes, so a button never vanishes under a finger.
export function createPeople(list, change) {
  let rows = new Map();
  return (people, me) => {
    const next = new Map();
    people.forEach((person, place) => {
      const looks = JSON.stringify([person.name, person.role, me.role]);
      let row = rows.get(person.id);
      if (!row || row.looks !== looks) {
        const condition = el("small");
        row = { looks, condition, node: el("li", {},
          el("b.tint-" + person.tint, {}, person.name),
          roleName[person.role] && el("small", {}, roleName[person.role]),
          person.id === me.you && el("small", {}, "You"), condition,
          el("div", {}, ...personButtons(me.role, person, change))) };
      }
      row.condition.textContent = conditions[person.condition] || "";
      next.set(person.id, row);
      if (list.children[place] !== row.node) list.insertBefore(row.node, list.children[place] || null);
    });
    while (list.children.length > people.length) list.lastChild.remove();
    rows = next;
  };
}
