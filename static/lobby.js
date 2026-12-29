// The front of house: codes and sign-in, the board of films, downloads, rooms and sharing.

import { api, bytes, copy, el, fill, runtime, sure, trackName } from "/static/common.js";
import { createPicker } from "/static/picker.js";

const main = document.getElementById("main");
const facts = document.getElementById("facts");
const say = document.getElementById("say");
let me = null;
let openFilm = null;            // id of the row that is unfolded
let timer = 0;

function complain(problem) {
  say.textContent = problem ? problem.message : "";
  say.hidden = !problem;
}

// Runs an action from a button, and shows what went wrong if it did.
function act(work) {
  return async (event) => {
    if (event && event.preventDefault) event.preventDefault();
    complain(null);
    try { await work(event); } catch (problem) { complain(problem); }
  };
}

async function start() {
  me = await api("GET", "/api/me");
  const code = location.hash.slice(1);
  if (code && !me.admin) {
    history.replaceState(null, "", "/");
    return door(code);
  }
  if (me.admin) return host();
  if (me.library) return guest();
  door("");
}

// The door

function door(code) {
  const wrong = el("p.wrong", { role: "alert" });
  const field = el("input.code", { type: "text", id: "code", value: code, autocomplete: "off",
    autocapitalize: "characters", spellcheck: false, maxLength: 40 });
  const enter = async (event) => {
    if (event) event.preventDefault();
    wrong.textContent = "";
    try {
      const got = await api("POST", "/api/enter", { code: field.value });
      if (got.room) location.href = "/room#" + field.value.toUpperCase().replace(/[^0-9A-Z]/g, "");
      else location.reload();
    } catch (problem) { wrong.textContent = problem.message; }
  };
  const phrase = el("input", { type: "password", id: "phrase", autocomplete: "current-password" });
  const denied = el("p.wrong", { role: "alert" });
  const signIn = async (event) => {
    event.preventDefault();
    denied.textContent = "";
    try {
      await api("POST", "/api/login", { passphrase: phrase.value });
      location.reload();
    } catch (problem) { denied.textContent = problem.message; }
  };
  fill(main, el("div.door", {},
    el("h1.letters", {}, "What’s your code?"),
    el("form.field", { onsubmit: enter },
      el("label", { for: "code" }, "Code"), field,
      el("p.hint", {}, "Letters and numbers from whoever invited you. Dashes don’t matter."),
      el("button.do", { type: "submit" }, "Enter"), wrong),
    el("details.other", {},
      el("summary", {}, "I’m the host"),
      el("form.field", { onsubmit: signIn },
        el("label", { for: "phrase" }, "Passphrase"), phrase,
        el("p.hint", {}, "The installer showed it. To get a new one, run: sudo fort passphrase"),
        el("button.do", { type: "submit" }, "Sign in"), denied))));
  if (code) enter(); else field.focus();
}

// The board

function filmRow(film, isHost) {
  const open = openFilm === film.id;
  const line = el("button.line", { type: "button", "aria-expanded": String(open), onclick: () => {
    openFilm = open ? null : film.id;
    redraw();
    kept.get(film.id).node.querySelector(".line").focus();
  } }, el("span.letters", {}, film.title), el("span.time", {}, runtime(film.duration)));
  if (!open) return el("li.rail", {}, line);

  const link = el("button.also", { type: "button" }, "Copy stream link");
  link.onclick = act(async () => {
    const made = await api("POST", "/api/media/" + film.id + "/link", { hours: 12 });
    await copy(link, location.origin + made.path);
  });
  const room = el("button.also", { type: "button", onclick: act(async () => {
    const made = await api("POST", "/api/rooms", { media: film.id });
    location.href = "/room#" + made.code;
  }) }, "Watch together");
  const names = film.subs.map(trackName).join(", ");
  const subs = !names ? "" : names === "Subtitles" ? " With subtitles." : " Subtitles: " + names + ".";
  const about = film.width + " by " + film.height + ", " + bytes(film.size) + "." + subs;
  return el("li.rail", {}, line, el("div.inside", {},
    el("img", { src: "/media/" + film.id + "/poster.jpg", alt: "", width: 640,
                height: Math.round(640 * film.height / Math.max(1, film.width)) }),
    el("div", {},
      el("button.do", { type: "button", onclick: () => { location.href = "/watch#" + film.id; } }, "Watch"),
      isHost && room, link,
      isHost && el("button.also", { type: "button", onclick: (event) => rename(film, event.target) }, "Rename"),
      isHost && sure(el("button.also.grave", { type: "button" }, "Remove"), "Remove for good?",
        act(async () => { await api("POST", "/api/media/" + film.id + "/remove"); await refresh(); })),
      el("p", {}, about),
      el("p", {}, "The stream link opens in mpv, VLC or a TV for 12 hours, for anyone who has it."))));
}

function rename(film, button) {
  const field = el("input", { type: "text", value: film.title, "aria-label": "New title", maxLength: 200 });
  const form = el("form.copy", { onsubmit: act(async (event) => {
    event.preventDefault();
    await api("POST", "/api/media/" + film.id + "/rename", { title: field.value });
    form.remove();
    await refresh();
  }) }, field, el("button.also", { type: "submit" }, "Save title"));
  const open = button.parentNode.querySelector(".copy");
  if (open) open.remove();
  button.parentNode.append(form);
  field.select();
}

function arrivingRow(item) {
  return el("li.rail.arriving" + (item.failed ? ".failed" : ""), {},
    el("div.line", {}, el("span.letters", {})),
    el("div.news", {}, el("span", {}), item.rest
      ? el("button.also", { type: "button", onclick: () => { unfolded = true; redraw(); } }, "Show them")
      : sure(el("button.also", { type: "button" }, item.failed ? "Dismiss" : "Stop"),
        item.failed ? "Dismiss it?" : "Stop and delete?",
        act(async () => { await api("POST", item.remove); await refresh(); }))),
    item.choosing && pickerFor(item.choosing));
}

const pickers = new Map();       // torrent id -> its list. Kept, so that ticks survive an update

function pickerFor(id) {
  if (!pickers.has(id)) {
    const entry = { place: el("div"), picker: null };
    pickers.set(id, entry);
    api("GET", "/api/torrents/" + id + "/files").then((got) => {
      entry.picker = createPicker(got.files, act(async (files) => {
        await api("POST", "/api/torrents/" + id + "/pick", { files });
        await refresh();
      }));
      entry.picker.fits(shown.queue.disk.room);
      entry.place.append(entry.picker.node);
    }).catch((problem) => { pickers.delete(id); complain(problem); });
  }
  return pickers.get(id).place;
}

function updateArriving(node, item) {
  const letters = node.querySelector(".letters");
  letters.textContent = item.name;
  letters.style.setProperty("--in", Math.round(item.done * 100) + "%");
  node.style.setProperty("--ready", Math.round((item.converted || 0) * 100) + "%");
  node.querySelector(".news span").textContent = item.news;
  node.classList.toggle("wrong", Boolean(item.wrong));
}

const people = (n) => (n === 1 ? "1 person" : n + " people");

function left(seconds) {
  const minutes = Math.round(seconds / 60);
  if (minutes < 1) return ", under a minute left";
  return ", about " + (minutes < 90 ? minutes + " min left" : (minutes / 60).toFixed(1) + " hours left");
}
const downloadLeft = (t) => (t.rate ? left((t.size - t.done) / t.rate) : "");
// The first moments say little about the rest, so there is no guess until some of it is done.
const convertLeft = (m) => (m.progress > 0.01 && m.seconds > 10 ? left(m.seconds / m.progress - m.seconds) : "");

// One list of things on their way, whatever stage each has reached.
function arrivals(queue) {
  const items = [];
  for (const t of queue.torrents) {
    const row = { name: t.name || "New torrent", done: 0, failed: t.state === "failed",
                  remove: "/api/torrents/" + t.id + "/remove" };
    if (t.state === "queued") row.news = "Waiting for a free download slot";
    else if (t.state === "finding") {
      row.news = t.peers ? "Asking " + people(t.peers) + " what is in it" : "Looking for people who share this";
      if (t.seconds > 300) row.news += " (" + Math.round(t.seconds / 60) + " min so far)";
    } else if (t.state === "choosing") {
      row.choosing = t.id;
      row.news = t.error || t.videos + " videos. Choose what to download.";
      row.wrong = Boolean(t.error);
    } else if (t.state === "starting") row.news = "Starting";
    else if (t.state === "downloading") {
      row.done = t.size ? t.done / t.size : 0;
      row.news = Math.floor(row.done * 100) + "%, " + bytes(t.rate) + "/s from " +
        people(t.peers) + downloadLeft(t);
    } else if (t.state === "failed") row.news = t.error;
    else continue;              // converting: its films are listed instead
    items.push(row);
  }
  const waiting = queue.media.filter((m) => m.state === "waiting");
  if (!waiting.length) unfolded = false;
  const folded = unfolded || waiting.length < 4 ? [] : waiting.slice(1);
  for (const m of queue.media.filter((one) => folded.indexOf(one) < 0)) {
    items.push({ name: m.title, done: m.state === "failed" ? 0 : 1, converted: m.progress,
      failed: m.state === "failed", remove: "/api/media/" + m.id + "/remove",
      news: m.state === "failed" ? m.error
        : m.state === "waiting" ? "Downloaded and checked. Next in line to be made playable"
        : m.progress >= 1 ? "Finishing"
        : "Making it playable, " + Math.floor(m.progress * 100) + "%" + convertLeft(m) });
  }
  if (folded.length) {
    items.push({ name: folded.length + " more", done: 1, converted: 0, failed: false, rest: true, remove: "rest",
      news: "Downloaded and checked. They follow one by one" });
  }
  return items;
}

let unfolded = false;            // whether everything that waits is shown, or only the next one
let shown = { films: [], queue: null, rooms: [], sharing: null };
const board = el("ul");
const roomsArea = el("div");
const sharingArea = el("div");

let kept = new Map();            // rows already on the board, so an update never disturbs the others

function redraw() {
  const rows = [];
  const arriving = shown.queue ? arrivals(shown.queue) : [];
  for (const item of arriving) {
    rows.push({ key: item.remove, looks: String(item.failed) + item.choosing, build: () => arrivingRow(item),
                update: (node) => updateArriving(node, item) });
  }
  document.title = arriving.some((item) => item.choosing) ? "Choose what to download" : "Blanketfort";
  for (const id of Array.from(pickers.keys())) {
    if (!shown.queue.torrents.some((t) => t.id === id)) pickers.delete(id);
    else if (pickers.get(id).picker) pickers.get(id).picker.fits(shown.queue.disk.room);
  }
  for (const film of shown.films) {
    rows.push({ key: film.id, looks: JSON.stringify([film, openFilm === film.id]),
                build: () => filmRow(film, me.admin) });
  }
  board.className = rows.length > 7 ? "many" : "";
  if (!rows.length) {
    rows.push({ key: "empty", looks: "", build: () => el("li.empty", {},
      el("h1.letters", {}, "Nothing showing"),
      el("p", {}, me.admin
        ? "Add a magnet link above. The title goes up here straight away and fills in as the film arrives."
        : "The host has not added any films yet. This page updates by itself.")) });
  }
  const next = new Map();
  rows.forEach((row, index) => {
    let entry = kept.get(row.key);
    if (!entry || entry.looks !== row.looks) entry = { looks: row.looks, node: row.build() };
    if (row.update) row.update(entry.node);
    next.set(row.key, entry);
    if (board.children[index] !== entry.node) board.insertBefore(entry.node, board.children[index] || null);
  });
  while (board.children.length > rows.length) board.lastChild.remove();
  kept = next;
}

function redrawRooms() {
  if (!shown.rooms.length && !shown.films.length) return fill(roomsArea);     // nothing to watch yet
  fill(roomsArea, el("section.rooms", {},
    el("div.start", {},
      el("div", {}, el("h2", {}, "Watch together"),
        el("p", {}, "One link for everyone, with a chat beside the film. Pick what to watch, or let them vote.")),
      el("button.do", { type: "button", onclick: act(async () => {
        location.href = "/room#" + (await api("POST", "/api/rooms", {})).code;
      }) }, "Open a room")),
    el("ul", {}, ...shown.rooms.map((room) => {
      const link = el("button.also", { type: "button" }, "Copy link");
      link.onclick = () => copy(link, location.origin + "/room#" + room.code);
      return el("li", {},
        el("span", {}, (room.name || room.title || "Screening room") + ", " + people(room.people) +
          (room.name && room.title && room.name !== room.title ? ", showing " + room.title : "")),
        el("span", {},
          el("button.also", { type: "button", onclick: () => { location.href = "/room#" + room.code; } }, "Go in"),
          link,
          sure(el("button.also.grave", { type: "button" }, "Close room"), "Close it for everyone?",
            act(async () => { await api("POST", "/api/rooms/" + room.id + "/close"); await refresh(); }))));
    }))));
}

function redrawSharing() {
  const invite = el("button.also", { type: "button" }, "Copy a new invite link");
  invite.onclick = act(async () => {
    const made = await api("POST", "/api/invites", {});
    await copy(invite, location.origin + "/#" + made.code);
    shown.sharing.invites.push(made);
  });
  const open = shown.sharing.public;
  const count = shown.sharing.invites.length;
  fill(sharingArea, el("section.people", {}, el("h2", {}, "Let people browse alone"),
    el("ul", {},
      el("li", {}, el("span", {}, "An invite link lets someone browse the board and watch anything on it, whenever they like."), invite),
      el("li", {}, el("span", {}, open ? "Anyone who has the address can browse and watch without a code."
        : "Without a code or invite, visitors see nothing."),
        el("button.also", { type: "button", onclick: act(async () => {
          await api("POST", "/api/public", { on: !open });
          shown.sharing.public = !open;
          redrawSharing();
        }) }, open ? "Require codes again" : "Open to everyone")),
      count > 0 && el("li", {}, el("span", {}, "End library access for every guest, and every stream link, at once."),
        sure(el("button.also.grave", { type: "button" }, "End all invites"), "End them all?", act(async () => {
          await api("POST", "/api/invites/revoke");
          shown.sharing.invites = [];
          redrawSharing();
        }))))));
}

function showFacts(queue) {
  const vpn = queue.vpn;
  fill(facts,
    vpn && el(vpn.up ? "span" : "span.bad", {}, vpn.up ? "Downloads go through " + vpn.place
      : "VPN is down, so downloads are paused"),
    el("span", {}, bytes(queue.disk.free) + " free"),
    el("button.also", { type: "button", onclick: act(async () => {
      await api("POST", "/api/logout"); location.reload(); }) }, "Sign out"));
}

async function refresh() {
  clearTimeout(timer);
  const wanted = [api("GET", "/api/library")];
  if (me.admin) wanted.push(api("GET", "/api/queue"), api("GET", "/api/rooms"));
  let busy = false;
  try {
    const got = await Promise.all(wanted);
    shown.films = got[0].films;
    if (me.admin) {
      shown.queue = got[1];
      shown.rooms = got[2].rooms;
      busy = arrivals(got[1]).some((item) => !item.failed && !item.choosing);
      showFacts(got[1]);
      if (!roomsArea.contains(document.activeElement)) redrawRooms();
    }
    redraw();
  } catch (problem) {
    if (problem.status === 401) return location.reload();
    complain(problem);
  }
  timer = setTimeout(refresh, busy ? 2000 : 12000);
}

async function guest() {
  fill(main, board);
  await refresh();
}

async function host() {
  const link = el("input", { type: "text", id: "link", autocomplete: "off", spellcheck: false,
    placeholder: "magnet:? or https://….torrent" });
  const add = act(async (event) => {
    if (!link.value.trim()) return;
    await api("POST", "/api/torrents", { link: link.value });
    link.value = "";
    await refresh();
  });
  const addFile = async (file) => { await api("POST", "/api/torrents", file); await refresh(); };
  const picker = el("input", { type: "file", accept: ".torrent,application/x-bittorrent",
    onchange: act(async () => { await addFile(picker.files[0]); picker.value = ""; }) });
  fill(main,
    el("section.add", {},
      el("form", { onsubmit: add }, link, el("button.do", { type: "submit" }, "Add film")),
      el("label", {}, picker, el("span.also", {}, "Choose a .torrent file"), "or drop one anywhere on this page")),
    roomsArea, board, sharingArea);
  link.setAttribute("aria-label", "Magnet link or .torrent address");

  document.addEventListener("dragover", (event) => { event.preventDefault(); document.body.classList.add("dropping"); });
  document.addEventListener("dragleave", () => document.body.classList.remove("dropping"));
  document.addEventListener("drop", act(async (event) => {
    document.body.classList.remove("dropping");
    const file = event.dataTransfer.files[0];
    const dropped = event.dataTransfer.getData("text/plain");
    if (file) await addFile(file);
    else if (dropped) { await api("POST", "/api/torrents", { link: dropped }); await refresh(); }
  }));
  shown.sharing = await api("GET", "/api/sharing");
  redrawSharing();
  await refresh();
}

start().catch(complain);
