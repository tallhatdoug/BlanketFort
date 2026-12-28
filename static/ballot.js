// The films to choose from. People in charge put one on. While a vote is open, everyone votes.

import { el, fill, runtime, sure } from "/static/common.js";

// `now()` says how things stand: {control, vote, showing, resting}.
// `act` does things: {vote(film), poll(open), show(film)}.
export function createBallot(root, now, act) {
  let films = null;
  let built = "";
  let rows = new Map();           // film id -> its elements, so a new count never moves a button
  let heading, standing, winner;

  const title = (id) => { const film = films.find((one) => one.id === id); return film ? film.title : "A film"; };
  const votes = (n) => (n === 1 ? "1 vote" : n + " votes");

  function leaders(counts) {
    const most = Math.max(0, ...Object.keys(counts).map((id) => counts[id]));
    return { most, ids: most ? Object.keys(counts).filter((id) => counts[id] === most) : [] };
  }

  // Changing the film while one is running asks first. Between films it does not need to.
  function showButton(look, words, film) {
    const button = el("button." + look, { type: "button" }, words);
    sure(button, "Stop this film?", () => act.show(film()));
    const careful = button.onclick;
    button.onclick = () => (now().resting ? act.show(film()) : careful());
    return button;
  }

  function row(film, at) {
    const parts = { tally: el("span.tally"), vote: null, node: null };
    if (at.vote.open) {
      parts.vote = el("button.vote", { type: "button", onclick: () => act.vote(now().vote.mine === film.id ? null : film.id) });
    }
    const show = !at.control ? null : film.id === at.showing && !at.resting ? el("span.on", {}, "On now")
      : showButton("also", "Show", () => film.id);
    parts.node = el("li.pick", {},
      el("span.letters", {}, film.title),
      el("span.facts", {}, el("span.long", {}, runtime(film.duration)), parts.tally, parts.vote, show));
    return parts;
  }

  function build(at) {
    rows = new Map(films.map((film) => [film.id, row(film, at)]));
    heading = el("h2.letters", {}, at.vote.open ? (at.showing && !at.resting ? "What’s next?" : "What should we watch?")
      : films.length ? "Pick a film" : "No films yet");
    standing = el("p", {});
    winner = at.control && at.vote.open ? showButton("do", "", () => leaders(now().vote.counts).ids[0]) : null;
    fill(root, el("div.ask", {}, heading, standing,
      at.control && films.length > 0 && el("div", {}, winner,
        at.vote.open ? el("button.also", { type: "button", onclick: () => act.poll(false) }, "End the vote")
          : el("button.do", { type: "button", onclick: () => act.poll(true) }, "Let everyone vote"))),
      el("ul", {}, ...Array.from(rows.values()).map((parts) => parts.node)));
  }

  function draw() {
    if (!films) return;
    const at = now();
    const shape = JSON.stringify([films, at.control, at.vote.open, at.showing, at.resting]);
    if (shape !== built) { built = shape; build(at); }
    if (!at.vote.open) {
      standing.textContent = films.length ? "" : "They show up here as soon as they are ready.";
      return;
    }
    const counts = at.vote.counts;
    const total = Object.keys(counts).reduce((sum, id) => sum + counts[id], 0);
    rows.forEach((parts, id) => {
      const count = counts[id] || 0;
      const mine = at.vote.mine === id;
      parts.tally.textContent = count ? votes(count) : "";
      parts.node.style.setProperty("--share", (total ? Math.round(100 * count / total) : 0) + "%");
      parts.vote.textContent = mine ? "Your vote" : "Vote";
      parts.vote.setAttribute("aria-pressed", String(mine));
    });
    const lead = leaders(counts);
    standing.textContent = !lead.most ? "One vote each. You can change yours until a film is picked."
      : lead.ids.length === 1 ? title(lead.ids[0]) + " is ahead with " + votes(lead.most) + "."
      : lead.ids.length === 2 ? "It’s a tie between " + title(lead.ids[0]) + " and " + title(lead.ids[1]) + "."
      : "It’s a tie between " + lead.ids.length + " films.";
    if (winner) {
      winner.hidden = lead.ids.length !== 1;
      if (lead.ids.length === 1 && winner.textContent !== "Stop this film?") winner.textContent = "Show " + title(lead.ids[0]);
    }
  }

  return { draw, set(list) { films = list; draw(); } };
}
