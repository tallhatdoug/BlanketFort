// What there is to choose from. People in charge put something on. While a vote is open, everyone
// votes, and whatever has votes stands at the top.

import { el, fill, keep, put, runtime, sure } from "/static/common.js";
import { anyOf, createShelf, nameOf } from "/static/shelf.js";

const FIND_FROM = 20;           // with more titles than this, there is a box to find one
const HOWS = [["next", "Next one"], ["random", "Random one"], ["off", "Stop"]];

// `now()` says how things stand: {control, crew, vote, showing, resting, follow, upcoming}.
// `act` does things: {vote(film), poll(open), show(film), next(), follow(how)}.
export function createBallot(root, now, act) {
  let films = null;
  let picked = [];                 // what has votes, in the order it is shown
  let touched = -1e9;              // when somebody last pointed at the list
  let later = 0;

  const heading = el("h2.letters");
  const standing = el("p");
  const go = el("button.do", { type: "button" });
  const poll = el("button", { type: "button", onclick: () => act.poll(!now().vote.open) });
  const more = el("a.also", { href: "/", target: "_blank" }, "Add more");
  const hows = HOWS.map(([how, words]) => el("button.pick-one", { type: "button", value: how, onclick: () => act.follow(how) }, words));
  const after = el("div.after", {}, el("span", {}, "After an episode"), ...hows);
  const find = el("input", { type: "search", placeholder: "Find a title", "aria-label": "Find a title", oninput: draw });
  const top = el("ul.picked");
  const list = el("ul");
  fill(root, el("div.ask", {}, heading, standing, el("div", {}, go, poll, more), after), top, find, list);

  const votes = (n) => (n === 1 ? "1 vote" : n + " votes");
  const title = (id) => { const film = films.find((one) => one.id === id); return film ? film.title : "Something"; };

  // Putting something on while something else is running asks first. In between it does not need to.
  function careful(button, action) {
    sure(button, "Stop what’s on?", action);
    const ask = button.onclick;
    button.onclick = () => (now().resting ? action() : ask());
    return button;
  }
  careful(go, () => (now().showing ? act.next() : act.show(now().upcoming.id)));

  function leaf(film, inShow) {
    const at = now();
    const on = film.id === at.showing && !at.resting;
    return { key: film.id, looks: JSON.stringify([film, at.control, at.vote.open, on, inShow]),
      build: () => el(inShow ? "li.pick.episode" : "li.pick", {},
        inShow && el("span.number", {}, film.number), el("span.letters", {}, inShow ? nameOf(film) : film.title),
        el("span.facts", {}, el("span.long", {}, runtime(film.duration)), el("span.tally"),
          on ? el("span.on", {}, "On now") : at.vote.open && el("button.vote", { type: "button",
            onclick: () => act.vote(now().vote.mine === film.id ? null : film.id) }),
          at.control && !on && careful(el("button.also", { type: "button" }, "Put on"), () => act.show(film.id)))),
      update: (node) => {
        const counts = now().vote.counts || {};
        const all = Object.keys(counts).reduce((sum, id) => sum + counts[id], 0);
        const mine = now().vote.mine === film.id;
        const button = node.querySelector(".vote");
        put(node.querySelector(".tally"), counts[film.id] ? votes(counts[film.id]) : "");
        node.style.setProperty("--share", (all ? Math.round(100 * (counts[film.id] || 0) / all) : 0) + "%");
        if (button) { put(button, mine ? "Your vote" : "Vote"); button.setAttribute("aria-pressed", String(mine)); }
      } };
  }

  const shelf = createShelf(leaf, (some, kind) => now().control && kind === "show" && el("div.acts", {},
    careful(el("button.also", { type: "button" }, "Random episode"), () => {
      act.follow("random").then(() => act.show(anyOf(some()).id));
    })), draw);

  function say(at) {
    if (!films.length) return "Whatever is added to the library shows up here.";
    const ahead = at.vote.open ? Object.keys(at.vote.counts) : [];
    const then = at.showing && !at.resting ? ", and starts when this ends." : ".";
    if (ahead.length > 1 && at.vote.counts[ahead[0]] === at.vote.counts[ahead[1]]) {
      return "It’s a tie. " + title(ahead[0]) + " got there first" + then;
    }
    if (ahead.length) return title(ahead[0]) + " is ahead with " + votes(at.vote.counts[ahead[0]]) + then;
    if (at.vote.open) return "One vote each. You can change yours until it is on.";
    return at.upcoming ? "After this: " + at.upcoming.title + "." : "";
  }

  function draw() {
    if (!films) return;
    const at = now();
    put(heading, !films.length ? "Nothing here yet" : at.showing && !at.resting ? "What’s next?" : "What should we watch?");
    put(standing, say(at));
    go.hidden = !at.control || !at.upcoming;
    if (at.upcoming && go.textContent !== "Stop what’s on?") put(go, at.showing ? "Play it now" : "Put on " + at.upcoming.title);
    poll.hidden = !at.control || !films.length;
    poll.className = at.vote.open || at.upcoming ? "also" : "do";
    put(poll, at.vote.open ? "End the vote" : "Let everyone vote");
    more.hidden = !at.crew;
    after.hidden = !at.control || !at.follow;
    for (const button of hows) button.setAttribute("aria-pressed", String(button.value === at.follow));
    find.hidden = films.length <= FIND_FROM;

    // The order changes when nobody is just about to press something here.
    const order = at.vote.open ? Object.keys(at.vote.counts) : [];
    const calm = performance.now() - touched > 1200;
    clearTimeout(later);
    if (calm || !at.vote.open) picked = order;
    else if (order.join() !== picked.join()) later = setTimeout(draw, 1300);
    const there = films.filter((film) => picked.indexOf(film.id) >= 0);
    keep(top, there.sort((a, b) => picked.indexOf(a.id) - picked.indexOf(b.id)).map((film) => leaf(film, false)));
    keep(list, shelf(films.filter((film) => film.show || there.indexOf(film) < 0), find.hidden ? "" : find.value.trim()));
  }

  for (const kind of ["pointerdown", "pointermove"]) {
    root.addEventListener(kind, () => { touched = performance.now(); }, { passive: true });
  }
  return { draw, set(fresh) { films = fresh; draw(); } };
}
