// Who is here, and looking after them. Everyone looks after those below them: the host after
// co-hosts, they after moderators, and they after guests.

import { el, keep, put, roleName, sure } from "/static/common.js";

const conditions = { buffering: "Loading", away: "Not watching", ok: "" };
const RANK = { viewer: 0, mod: 1, cohost: 2, host: 3 };
const ROLES = [["mod", "Make moderator"], ["cohost", "Make co-host"], ["viewer", "Back to guest"]];

export const above = (mine, theirs) => RANK[mine] > RANK[theirs];

// The buttons for one person, given my own role. `change` does the work.
export function personButtons(mine, person, change) {
  if (!above(mine, person.role)) return [];
  const buttons = ROLES.filter(([role]) => mine !== "mod" && role !== person.role && above(mine, role)).map(([role, words]) => {
    const button = el("button.also", { type: "button", onclick: () => change(person.id, role) }, words);
    return role === "cohost" ? sure(button, "Let them add and remove titles?", button.onclick) : button;
  });
  return [...buttons, sure(el("button.also.grave", { type: "button" }, "Remove"), "Remove " + person.name + "?",
    () => change(person.id, "remove"))];
}

export function createPeople(list, change) {
  return (people, me) => keep(list, people.map((person) => ({
    key: person.id, looks: JSON.stringify([person.name, person.role, person.tint, me.role]),
    build: () => el("li", {}, el("b.tint-" + person.tint, {}, person.name),
      person.role !== "viewer" && el("small", {}, roleName[person.role]), person.id === me.you && el("small", {}, "You"),
      el("small.condition"), el("div", {}, ...personButtons(me.role, person, change))),
    update: (node) => put(node.querySelector(".condition"), conditions[person.condition] || ""),
  })));
}
