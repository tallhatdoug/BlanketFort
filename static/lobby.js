// The front of house: codes, the library, downloads, rooms and sharing.

import { api, bytes, copy, el, fill, go, keep, once, put, roleName, runtime, sure, trackName } from "/static/common.js";
import { createPicker } from "/static/picker.js";
import { anyOf, createShelf, matches, nameOf } from "/static/shelf.js";

const main = document.getElementById("main");
const facts = document.getElementById("facts");
const say = document.getElementById("say");
let me = null;
let openFilm = null;            // id of the title that is unfolded
let timer = 0;

function complain(problem) {
  say.textContent = problem ? problem.message : "";
  say.hidden = !problem;
}

// Does something, and shows what went wrong if it did.
async function attempt(work, event) {
  complain(null);
  try { await work(event); } catch (problem) { complain(problem); }
}

// The same for a button. Pressed again before it is done, it does nothing.
function act(work) {
  const run = once((event) => attempt(work, event));
  return (event) => {
    if (event && event.preventDefault) event.preventDefault();
    return run(event);
  };
}

async function start() {
  me = await api("GET", "/api/me");
  const code = location.hash.slice(1);
  if (code) history.replaceState(null, "", "/");
  if (code && me.role !== "host") return door(code);
  if (me.role === "host" || me.role === "cohost") return crew();
  if (me.role) return guest();
  door("");
}

// The door. One box for every code, and the server says what a code is for.

function door(code) {
  clearTimeout(timer);
  const wrong = el("p.wrong", { role: "alert" });
  const field = el("input.code", { type: "text", id: "code", value: code, autocomplete: "off",
    autocapitalize: "characters", spellcheck: false, maxLength: 200 });
  const hide = () => {            // only the host's code is this long, and nobody should read it off the screen
    const kind = field.value.split("#").pop().replace(/[^0-9a-z]/gi, "").length > 16 ? "password" : "text";
    if (field.type === kind) return;
    field.type = kind;
    field.focus();
    field.setSelectionRange(field.value.length, field.value.length);
  };
  field.oninput = hide;
  const enter = once(async () => {
    wrong.textContent = "";
    try {
      const got = await api("POST", "/api/enter", { code: field.value });
      if (got.room) await go("/room#" + got.code);
      else if (got.joined === false) welcome(field.value);
      else location.reload();
    } catch (problem) { wrong.textContent = problem.message; }
  });
  fill(main, el("div.door", {},
    el("h1.letters", {}, "Paste your code"),
    el("form.field", { onsubmit: (event) => { event.preventDefault(); enter(); } },
      el("label", { for: "code" }, "From your invitation, or from the end of setup if this is your server"), field,
      el("button.do", { type: "submit" }, "Enter"), wrong)));
  if (code) enter(); else field.focus();
}

function welcome(code) {
  const wrong = el("p.wrong", { role: "alert" });
  const name = el("input", { type: "text", id: "name", maxLength: 24, autocomplete: "nickname" });
  const enter = once(async () => {
    if (!name.value.trim()) { wrong.textContent = "Type a name first."; return; }
    try {
      await api("POST", "/api/enter", { code, name: name.value });
      location.reload();
    } catch (problem) { wrong.textContent = problem.message; }
  });
  fill(main, el("div.door", {},
    el("h1.letters", {}, "You’re invited as a co-host"),
    el("form.field", { onsubmit: (event) => { event.preventDefault(); enter(); } },
      el("label", { for: "name" }, "Your name, as others will see it"), name,
    el("p.hint", {}, "You can add and remove titles and open rooms from this browser."),
    el("button.do", { type: "submit" }, "Go in"), wrong)));
  name.focus();
}

// The library

const board = el("ul");
const inCharge = () => me.role === "host" || me.role === "cohost";

function filmRow(film, inShow) {
  const open = openFilm === film.id;
  return { key: film.id, looks: JSON.stringify([film, open, inShow]), build: () => {
    const line = el("button.line", { type: "button", "aria-expanded": String(open), onclick: () => {
      openFilm = open ? null : film.id;
      redraw();
      const now = document.getElementById("t-" + film.id);
      if (now) now.focus();
    } }, inShow && el("span.number", {}, film.number), el("span.letters", {}, inShow ? nameOf(film) : film.title),
    el("span.time", {}, runtime(film.duration)));
    line.id = "t-" + film.id;
    return el(inShow ? "li.episode" : "li.rail", {}, line, open && details(film));
  } };
}

function details(film) {
  const link = el("button.also", { type: "button" }, "Copy raw stream link");
  link.onclick = act(async () => {
    const made = await api("POST", "/api/media/" + film.id + "/link", { hours: 12 });
    await copy(link, location.origin + made.path);
  });
  const room = el("button.also", { type: "button", onclick: act(async () => {
    await go("/room#" + (await api("POST", "/api/rooms", { media: film.id })).code);
  }) }, "Watch together");
  const names = film.subs.map(trackName).join(", ");
  const subs = !names ? "" : names === "Subtitles" ? " With subtitles." : " Subtitles: " + names + ".";
  return el("div.inside", {},
    el("img", { src: "/media/" + film.id + "/poster.jpg", alt: "", width: 640,
                height: Math.round(640 * film.height / Math.max(1, film.width)) }),
    el("div", {},
      el("button.do", { type: "button", onclick: () => { location.href = "/watch#" + film.id; } }, "Watch"),
      inCharge() && room,
      inCharge() && el("button.also", { type: "button", onclick: (event) => rename(event.target, film.title,
        (title) => api("POST", "/api/media/" + film.id + "/rename", { title })) }, "Rename"),
      inCharge() && sure(el("button.also.grave", { type: "button" }, "Remove"), "Remove for good?",
        act(async () => { await api("POST", "/api/media/" + film.id + "/remove"); await refresh(); })),
      el("p", {}, film.width + " by " + film.height + ", " + bytes(film.size) + ". To watch it, a connection has to bring "
        + (film.size * 8 / Math.max(1, film.duration) / 1e6).toFixed(1) + " Mbit/s." + subs),
      el("p.raw", {}, link, " Only for a player like VLC, mpv or a TV. It works for 12 hours, for anyone who has it." +
        (inCharge() ? " To invite people, use Watch together." : ""))));
}

// The buttons for a whole show, and at the end of a season for that.
function showActions(some, kind, name) {
  const ids = () => some().map((film) => film.id);
  const remove = (words) => sure(el("button.also.grave", { type: "button" }, words), "Remove for good?", act(async () => {
    await api("POST", "/api/shows/remove", { ids: ids() });
    await refresh();
  }));
  if (kind === "season") return inCharge() && el("div.acts", {}, remove("Remove " + name.toLowerCase()));
  return el("div.acts", {},
    el("button.also", { type: "button", onclick: () => { location.href = "/watch#" + anyOf(some()).id + "+random"; } }, "Random episode"),
    inCharge() && el("button.also", { type: "button", onclick: (event) => rename(event.target, some()[0].show,
      (name) => api("POST", "/api/shows/rename", { ids: ids(), name })) }, "Rename"),
    inCharge() && remove("Remove show"));
}

const shelf = createShelf(filmRow, showActions, () => redraw());

function rename(button, before, save) {
  const field = el("input", { type: "text", value: before, "aria-label": "New name", maxLength: 200 });
  const form = el("form.copy", { onsubmit: act(async (event) => {
    event.preventDefault();
    await save(field.value);
    form.remove();
    await refresh();
  }) }, field, el("button.also", { type: "submit" }, "Save"));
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
      entry.picker.fits(shown.queue.disk.left);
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
    else continue;              // converting: what is in it is listed instead
    items.push(row);
  }
  const waiting = queue.media.filter((m) => m.state === "waiting");
  if (!waiting.length) unfolded = false;
  const folded = unfolded || waiting.length < 4 ? [] : waiting.slice(1);
  for (const m of queue.media.filter((one) => folded.indexOf(one) < 0)) {
    items.push({ name: m.title, done: m.state === "failed" ? 0 : 1, converted: m.progress,
      failed: m.state === "failed", remove: "/api/media/" + m.id + "/remove",
      news: m.state === "failed" ? m.error
        : m.state === "waiting" ? m.error || "Downloaded and checked. Next in line to be made playable"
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

const find = el("input", { type: "search", placeholder: "Find a title", "aria-label": "Find a title", oninput: () => redraw() });
const FIND_FROM = 20;            // with more titles than this, there is a box to find one

function redraw() {
  find.hidden = shown.films.length <= FIND_FROM;
  const words = find.hidden ? "" : find.value.trim();
  const arriving = shown.queue ? arrivals(shown.queue) : [];
  const rows = arriving.filter((item) => matches(item.name, words)).map((item) => ({
    key: item.remove, looks: String(item.failed) + item.choosing,
    build: () => arrivingRow(item), update: (node) => updateArriving(node, item) }));
  document.title = arriving.some((item) => item.choosing) ? "Choose what to download" : "Blanketfort";
  for (const id of Array.from(pickers.keys())) {
    if (!shown.queue.torrents.some((t) => t.id === id)) pickers.delete(id);
    else if (pickers.get(id).picker) pickers.get(id).picker.fits(shown.queue.disk.left);
  }
  rows.push(...shelf(shown.films, words));
  board.className = rows.length > 7 ? "board many" : "board";
  if (!rows.length) {
    rows.push({ key: "empty", looks: String(Boolean(words)), build: () => el("li.empty", {},
      el("h1.letters", {}, words ? "No such title" : "Nothing showing"),
      el("p", {}, words ? "Nothing in the library has these words in its title." : inCharge()
        ? "Add a magnet link above. The title goes up here straight away and fills in as it arrives."
        : "Nothing has been added yet. This page updates by itself.")) });
  }
  keep(board, rows);
}

const roomsList = el("ul");
const roomsArea = el("section.rooms", { hidden: true },
  el("div.start", {},
    el("div", {}, el("h2", {}, "Watch together"),
      el("p", {}, "One link for everyone, with a chat beside the picture. Pick what to watch, or let them vote.")),
    el("button.do", { type: "button", onclick: act(async () => {
      await go("/room#" + (await api("POST", "/api/rooms", {})).code);
    }) }, "Open a room")), roomsList);

function redrawRooms() {
  roomsArea.hidden = !shown.rooms.length && !shown.films.length;      // nothing to watch yet
  keep(roomsList, shown.rooms.map((room) => ({ key: room.id, looks: room.code,
    build: () => {
      const link = el("button.also", { type: "button" }, "Copy link");
      link.onclick = () => copy(link, location.origin + "/room#" + room.code);
      return el("li", {}, el("span"), el("span", {},
        el("button.also", { type: "button", onclick: () => { location.href = "/room#" + room.code; } }, "Go in"),
        link,
        sure(el("button.also.grave", { type: "button" }, "Close room"), "Close it for everyone?",
          act(async () => { await api("POST", "/api/rooms/" + room.id + "/close"); await refresh(); }))));
    },
    update: (node) => put(node.firstChild, (room.name || room.title || "Screening room") + ", " + people(room.people) +
      (room.name && room.title && room.name !== room.title ? ", showing " + room.title : "")),
  })));
}

const sharingList = el("ul");
const sharingArea = el("section.people", { hidden: true }, el("h2", {}, "Invite people"), sharingList);

function redrawSharing() {
  const open = shown.sharing.public;
  const row = (key, looks, say, button) => ({ key, looks: String(looks), build: () => el("li", {}, say(), button()) });
  const after = (work) => act(async () => { await work(); shown.sharing = await api("GET", "/api/sharing"); redrawSharing(); });
  const inviting = (words, cohost) => {
    const button = el("button.also", { type: "button" }, words);
    button.onclick = act(async () => {
      await copy(button, location.origin + "/#" + (await api("POST", "/api/invites", { cohost })).code);
    });
    return button;
  };
  sharingArea.hidden = false;
  keep(sharingList, [
    row("invite", "", () => el("span", {}, "An invite link lets someone browse the library and watch anything in it, whenever they like."),
      () => inviting("Copy a new invite link", false)),
    row("cohost", "", () => el("span", {}, "A co-host link also lets them add and remove titles and open rooms. It works once, for one person."),
      () => inviting("Copy a co-host link", true)),
    ...shown.sharing.cohosts.map((one) => row(one.id, one.name, () => el("span", {}, el("b", {}, one.name), " is a co-host."),
      () => sure(el("button.also.grave", { type: "button" }, "Take that back"), "No longer a co-host?",
        after(() => api("POST", "/api/cohosts/remove", { id: one.id }))))),
    row("public", open, () => el("span", {}, open ? "Anyone who has the address can browse and watch without a code."
      : "Without a code or invite, visitors see nothing."),
      () => el("button.also", { type: "button", onclick: after(() => api("POST", "/api/public", { on: !open })) },
        open ? "Require codes again" : "Open to everyone")),
    row("end", "", () => el("span", {}, "End library access for every guest, and every raw stream link, at once."),
      () => sure(el("button.also.grave", { type: "button" }, "End all invites"), "End them all?",
        after(() => api("POST", "/api/invites/revoke")))),
  ]);
}

const out = act(async () => { await api("POST", "/api/logout"); location.reload(); });

function showFacts(queue) {
  const vpn = queue && queue.vpn;
  const row = (key, looks, build) => ({ key, looks: String(looks), build });
  keep(facts, [
    vpn && row("vpn", vpn.up + vpn.place, () => el(vpn.up ? "span" : "span.bad", {}, vpn.up ? "Downloads go through " + vpn.place
      : "VPN is down, so downloads are paused")),
    queue && row("room", bytes(queue.disk.left / 2), () => el("span", {}, "Room for about " + bytes(queue.disk.left / 2) + " more")),
    row("role", me.role, () => el("b.role", {}, roleName[me.role])),
    row("out", me.role, () => {
      const leave = el("button.also", { type: "button", onclick: out }, "Sign out");
      return me.role === "viewer" ? el("button.also", { type: "button", onclick: () => door("") }, "Enter a code")
        : me.role === "cohost" ? sure(leave, "You need a new link to come back. Sure?", out) : leave;
    }),
  ].filter(Boolean));
}

let latest = 0;                  // goes up with every refresh. What an older one brings is out of date
let lost = false;                // the last one failed
async function refresh() {
  clearTimeout(timer);
  const mine = ++latest;
  const wanted = [api("GET", "/api/library")];
  if (inCharge()) wanted.push(api("GET", "/api/queue"), api("GET", "/api/rooms"));
  if (me.role === "host") wanted.push(api("GET", "/api/sharing"));
  let busy = false;
  try {
    const got = await Promise.all(wanted);
    if (mine !== latest) return;
    if (lost) { lost = false; complain(null); }
    shown.films = got[0].films;
    if (inCharge()) {
      shown.queue = got[1];
      shown.rooms = got[2].rooms;
      busy = arrivals(got[1]).some((item) => !item.failed && !item.choosing);
      showFacts(got[1]);
      redrawRooms();
      if (got[3]) { shown.sharing = got[3]; redrawSharing(); }
    }
    redraw();
  } catch (problem) {
    if (problem.status === 401) return location.reload();
    if (mine !== latest) return;
    lost = true;
    complain(problem);
  }
  timer = setTimeout(refresh, busy || lost ? 2000 : 12000);
}

async function guest() {
  showFacts();
  fill(main, el("div.find", {}, find), board);
  await refresh();
}

async function crew() {
  const link = el("input", { type: "text", id: "link", autocomplete: "off", spellcheck: false,
    placeholder: "magnet:? or https://….torrent" });
  const add = async () => {
    const wanted = link.value.trim();
    if (!wanted) return;
    link.value = "";                         // ready for the next one
    try { await api("POST", "/api/torrents", { link: wanted }); } catch (problem) {
      if (!link.value) link.value = wanted;
      throw problem;
    }
    await refresh();
  };
  const addFiles = async (files) => {
    for (const file of Array.from(files)) await api("POST", "/api/torrents", file);
    await refresh();
  };
  const picker = el("input", { type: "file", multiple: true, accept: ".torrent,application/x-bittorrent",
    onchange: act(async () => { await addFiles(picker.files); picker.value = ""; }) });
  fill(main,
    el("section.add", {},
      el("form", { onsubmit: (event) => { event.preventDefault(); attempt(add); } }, link, el("button.do", { type: "submit" }, "Add")),
      el("label", {}, picker, el("span.also", {}, "Choose .torrent files"), "or drop them anywhere on this page")),
    roomsArea, el("div.find", {}, find), board, sharingArea);
  link.setAttribute("aria-label", "Magnet link or .torrent address");

  document.addEventListener("dragover", (event) => { event.preventDefault(); document.body.classList.add("dropping"); });
  document.addEventListener("dragleave", () => document.body.classList.remove("dropping"));
  document.addEventListener("drop", (event) => {
    event.preventDefault();
    document.body.classList.remove("dropping");
    const files = Array.from(event.dataTransfer.files);
    const dropped = event.dataTransfer.getData("text/plain");
    attempt(async () => {
      if (files.length) await addFiles(files);
      else if (dropped) { await api("POST", "/api/torrents", { link: dropped }); await refresh(); }
    });
  });
  await refresh();
}

window.addEventListener("pageshow", (event) => { if (event.persisted) location.reload(); });      // back with the Back button
start().catch(complain);
