// The library as a list. A show is one entry, however much there is of it, and unfolds into its
// seasons and episodes. The server has put them in order, one show after another.

import { el, keep, put } from "/static/common.js";

const episodes = (n, what) => n + (what === "Extras" ? " video" : " episode") + (n === 1 ? "" : "s");
const aside = (film) => film.season === "Specials" || film.season === "Extras";
const regular = (films) => (films.every(aside) ? films : films.filter((film) => !aside(film)));

export const anyOf = (films) => regular(films)[Math.floor(Math.random() * regular(films).length)];

export function nameOf(film) {                   // within its show
  if (!film.number) return film.name || film.title;
  return film.name || (/^\d{4}$/.test(film.season) ? "" : "Episode " + film.number);
}

export function matches(title, words) {
  const text = title.toLowerCase();
  return words.toLowerCase().split(/\s+/).every((word) => text.indexOf(word) >= 0);
}

function runs(films, by) {
  const found = [];
  for (const film of films) {
    const last = found[found.length - 1];
    if (film[by] && last && last.name === film[by]) last.films.push(film);
    else found.push({ name: film[by], films: [film] });
  }
  return found;
}

// `leaf(film, inShow)` gives the row for one title. `actions(films, kind, name)` gives the buttons
// for a whole show or season; `films` is a function, because a show can grow while its buttons are
// there. `changed` is called when something was unfolded.
export function createShelf(leaf, actions, changed) {
  const open = new Set();
  const inside = new Map();       // what is in each show and season now

  function folder(kind, key, name, films, words, rows, forced) {
    inside.set(key, films);
    return { key, looks: name,
      build: () => el("li." + kind, {},
        el("button.line", { type: "button", onclick: () => {
          if (!open.delete(key)) open.add(key);
          changed();
        } }, el("span.letters", {}, name), el("span.time")),
        el("div.within", {}, kind === "show" && actions(() => inside.get(key), kind, name), el("ul"),
          kind === "season" && actions(() => inside.get(key), kind, name))),
      update: (node) => {
        const on = forced || open.has(key);
        put(node.firstChild.lastChild, words);
        node.firstChild.setAttribute("aria-expanded", String(on));
        node.lastChild.hidden = !on;
        keep(node.lastChild.querySelector("ul"), on ? rows() : []);
      } };
  }

  function show(name, films, forced) {
    const seasons = runs(films, "season");
    const usual = runs(regular(films), "season");
    const list = (some) => () => some.map((film) => leaf(film, true));
    return folder("show", name, name, films,
      usual.length > 1 ? usual.length + " seasons" : episodes(regular(films).length),
      seasons.length === 1 ? list(films) : () => seasons.map((season) => folder("season", name + "\n" + season.name,
        season.name, season.films, episodes(season.films.length, season.name), list(season.films), forced)), forced);
  }

  // With `words`, only what has them in its title. A match on an episode unfolds its show.
  return (films, words) => runs(words ? films.filter((film) => matches(film.title, words)) : films, "show")
    .map((entry) => (entry.films.length === 1 ? leaf(entry.films[0], false)
      : show(entry.name, entry.films, Boolean(words) && !matches(entry.name, words))));
}
