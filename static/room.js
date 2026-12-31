// Watching together. The server says where the film is; this page keeps the video there.

import { addTracks, api, clockTime, copy, el, fill, memory, once, put, read, roleName, sure, trackName } from "/static/common.js";
import { createBallot } from "/static/ballot.js";
import { createChat } from "/static/chat.js";
import { createInterval } from "/static/interval.js";
import { fitToKeyboard } from "/static/keyboard.js";
import { createLive } from "/static/live.js";
import { createTurn } from "/static/onetab.js";
import { above, createPeople, personButtons } from "/static/people.js";
import { Chase, Clock, momentAt } from "/static/sync.js";
import { createTV } from "/static/tv.js";
import { createUpNext } from "/static/upnext.js";

const $ = (id) => document.getElementById(id);
const video = $("video");
const hall = $("hall");
const clock = new Clock(async () => (await read("/api/time")).now);
const narrow = window.matchMedia("(max-width: 620px), (max-width: 1000px) and (orientation: portrait)");

let code = location.hash.slice(1);
let seated = false;     // came back through a link that has changed since, so there is no name to give
let room = null;        // {id, name, you, role, code, reads}. The last is where to read what goes on
let tab = 0;            // this tab's number there
let joined = 0;         // when someone pressed Join here
let state = null;       // {media, duration, playing, pos, at, breaks, plan, rest, follow, upcoming, starts} from the server
let interval = false;   // an intermission is on
let vote = { open: false };
let title = "";         // of the film that is on
let finished = false;   // the film has run to its end
let ended = 0;          // when that was noticed
let answered = false;   // and whether the server has said what follows
let everyone = [];      // who is here
let loaded = null;      // id of the film in the video element
const chase = new Chase();     // keeps the video where the room is. sync.js says how
let slow = 1.5;         // seconds a jump takes on a TV. Learned as it goes along
let jumped = 0;         // when it last jumped, and where to
let jumpedTo = null;
let changed = 0;        // when the host last did something
let wasAt = 0;          // where the video was a moment ago
let starved = false;    // it stands still until more of it arrives. Asking the browser is not enough:
                        // WebKit on Linux says so of a big file even while it plays
let waiting = false;    // it stands ahead of the room until the room is there,
let loading = false;    // or is still getting there
let stuckSince = 0;
let warned = null;      // the film about which the connection has been called too slow
let strict = false;     // this browser has refused to play without a press of a button
let pressed = 0;        // when Play was last pressed here
let wrong = "";         // the last thing that went wrong in here, for whoever asks
let needs = 0;          // Mbit/s it takes to watch the film that is on
let told = "ok";
let blocked = false;    // the browser wants a tap before it plays sound
let dragging = false;
let over = false;

const canControl = () => room.role !== "viewer";
const isCrew = () => room.role === "host" || room.role === "cohost";
const resting = () => !state || !state.media || (finished && !state.starts);     // nothing runs, and nothing is about to

// Joining

async function arrive() {
  if (!code) { location.href = "/"; return; }
  let found;
  try {
    found = await api("POST", "/api/enter", { code });
  } catch (problem) {
    // The host may have changed the link since. People already inside keep their place.
    const known = memory.get("room-" + code);
    if (problem.status !== 404 || !known) throw problem;
    found = { room: known, title: (await api("GET", "/api/rooms/" + known)).name };
    seated = true;
  }
  if (!found.room) { location.href = "/"; return; }    // a library invite, not a room
  room = { id: found.room };
  $("welcome").textContent = document.title = found.title;
  $("who").hidden = seated;
  $("join").hidden = false;
  $("name").value = found.you || memory.get("name");
  if (!$("name").value) $("name").focus();
  setClock().catch(() => {});          // while they type
}

async function setClock() { for (let i = 0; i < 5; i++) await clock.sample(); }

const join = once(async () => {
  $("wrong").textContent = "";
  const name = $("name").value.trim();
  if (!seated && !name) { $("wrong").textContent = "Type a name first."; return; }
  $("enter").disabled = true;
  $("enter").textContent = "Joining…";
  try {
    if (!seated) {
      await api("POST", "/api/enter", { code, name });
      memory.set("name", name);
      memory.set("room-" + code, room.id);
    }
    room = await api("GET", "/api/rooms/" + room.id);
    if (!clock.ready) await clock.sample();
  } catch (problem) {
    $("wrong").textContent = problem.message;
    $("enter").disabled = false;
    $("enter").textContent = "Join room";
    return;
  }
  document.body.className = "dark";
  $("frame").hidden = $("door").hidden = true;
  hall.hidden = false;
  joined = performance.now();
  showRoom();
  live.listen();
  setClock().catch(() => {});
  setInterval(follow, 250);
  setInterval(() => clock.sample().catch(() => {}), 20000);
  setInterval(() => { if (choosing()) freshFilms(); }, 20000);
});

$("join").addEventListener("submit", (event) => {
  event.preventDefault();
  if (!hall.hidden) return;
  // This tap is what lets the browser play sound later, so touch the video while it counts.
  video.play().catch(() => {});
  video.pause();
  join();
});

// Hearing from the server

// The address where this page reads is good for a day or so, and only for who this browser was then.
async function renew() {
  room = await api("GET", path(""));
  showRoom();
}

async function look(what) {
  try { return await read(room.reads + what); } catch (problem) {
    if (problem.status !== 403) throw problem;
    await renew();
    return read(room.reads + what);
  }
}

const live = createLive(() => room.reads + "/events", {
  async state(fresh) {
    const first = !state;
    // The same film at the same place is news about something else, and nothing to start over for.
    const now = clock.ready ? clock.now() : 0;
    const where = (one) => [one.media, one.playing, Math.round(momentAt(one, now).pos * 10)].join();
    if (first || where(state) !== where(fresh)) chase.reset();
    state = fresh;
    changed = performance.now();
    if (state.media !== loaded) {
      finished = false;
      if (state.media && narrow.matches && shown === "films") open("chat");       // the choice has been made
      await load(state.media);
    }
    intermission.set(state);
    follow();
    arrange();
    if (first && narrow.matches && !state.media && mayChoose()) open("films");
  },
  roster(people) {
    everyone = people;
    $("peopleTab").textContent = "People " + people.length;
    showPeople(people, room);
  },
  async you(you) {
    if (you.tab !== tab) { tab = you.tab; told = "ok"; }        // a new connection, about which nothing was told yet
    if (you.role === room.role) return;
    const before = room.role;
    room = await look("");
    showRoom();
    const now = { mod: "You’re a moderator now. You can play, pause, pick what’s on and remove guests.",
      cohost: "You’re a co-host now. You can also add and remove titles and open rooms, in the library." }[room.role];
    chat.note(now || "You’re no longer a " + roleName[before].toLowerCase() + ".",
      room.role === "cohost" && el("a.also", { href: "/", target: "_blank" }, "Go there"));
  },
  vote(fresh) {
    const opened = fresh.open && !vote.open;
    vote = fresh;
    if (opened) callToVote();
    if (!vote.open) voteOver();
    arrange();
  },
  chat(messages) { chat.reset(messages); },
  said(message) {
    if (chat.add(message) && message.by !== room.you && !(shown === "chat" && sideOpen())) { unread += 1; showTabs(); }
  },
  unsaid(ids) { chat.remove(ids); },
  link(fresh) {
    room.code = code = fresh.code;
    memory.set("room-" + code, room.id);
    history.replaceState(null, "", "/room#" + code);
    showRoom();
  },
  ended(end) { finish(end.reason === "removed" ? "You were removed from this room" : "The host closed this room"); },
}, async () => {
  try { await renew(); } catch (problem) {
    if (problem.status === 404) finish("This room has closed");
    else if (problem.status === 401 || problem.status === 403) finish("You’re not in this room any more");
    else throw problem;
  }
});

function finish(words) {
  over = true;
  live.end();
  video.pause();
  turn.give();
  hall.className = "hall over";
  notice(words);
}

// The film

const turn = createTurn(video, {
  lose() { unload(); tell(); },
  win() { load(loaded); },
});

function unload() {
  video.removeAttribute("src");
  video.load();
}

async function load(media) {
  const wanted = performance.now() - joined < 5000;       // or else it just happens to begin
  loaded = media;
  chase.reset();
  waiting = loading = false;
  if (!media) {
    unload();
    turn.give();
    showFilm(null);
    return;
  }
  let film = null;
  try { film = (await look("/film")).film; } catch (problem) {
    setTimeout(() => { if (loaded === media && !over) load(media); }, 2000);
    return;
  }
  if (loaded !== media || !film || over) return;
  addTracks(video, media, film.subs);
  video.poster = "/media/" + media + "/poster.jpg";
  if (turn.ask(wanted)) video.src = film.src; else unload();
  needs = film.needs;
  showFilm(film);
}

// Connections drop, and the address of a film is only good for a day or so. Get a new one and
// carry on, waiting longer each time it does not help.
let failures = 0;
function again() {
  setTimeout(() => { if (video.error && loaded && !over) load(loaded).catch(again); }, Math.min(30, 2 ** failures++) * 1000);
}
video.addEventListener("error", again);
video.addEventListener("playing", () => { failures = 0; });
// It may have got somewhere ahead of the room, and is to stand still there. See to that at once.
for (const kind of ["playing", "canplay"]) video.addEventListener(kind, () => { if (loading && !waiting) follow(); });

// A TV says where it is only about once a second, and takes a while over every jump. So with a TV,
// being roughly right is good enough, and trying to be exact would make it stutter.
const tv = createTV(video, $("tv"), {
  changed: () => { normalSpeed(); jumpedTo = null; jumped = performance.now(); },
  none: () => trouble(new Error("No TV was found on this network.")),
});
const drifted = (gap, slack) => (tv.on ? Math.abs(gap) > 3 && (changed > jumped || performance.now() - jumped > 8000)
  : Math.abs(gap) > slack);

// Staying in step

function jump(to) {
  jumped = performance.now();
  jumpedTo = to;
  video.currentTime = to;
}

function isLoaded(time) {
  for (let i = 0; i < video.buffered.length; i++) {
    if (video.buffered.start(i) <= time && time < video.buffered.end(i)) return true;
  }
  return false;
}

// On a TV: aim a little ahead of the room, by as much as the jump itself will take. Once it is
// moving again, compare how far it got with how long it took.
function catchUpOnTV(target) { jump(Math.min(target + slow, state.duration)); }

function learnFromTV() {
  if (jumpedTo === null || video.currentTime - jumpedTo < 0.02) return;
  const lost = (performance.now() - jumped) / 1000 - (video.currentTime - jumpedTo) / video.playbackRate;
  slow = 0.5 * slow + 0.5 * Math.min(6, Math.max(0, lost));
  jumpedTo = null;
}

function setSpeed(rate) { if (Math.abs(video.playbackRate - rate) > 0.001) video.playbackRate = rate; }
function normalSpeed() { chase.reset(); waiting = loading = false; setSpeed(1); }

function start() {
  const attempt = video.play();
  if (attempt) {
    attempt.then(() => { blocked = false; }, (refusal) => {
      blocked = refusal.name === "NotAllowedError";
      if (blocked) strict = true;
    });
  }
}

// Four times a second, and whenever there is news. Whatever goes wrong in here must not stop the
// next time, or a film would play on with nobody at the controls.
function follow() {
  try { obey(); } catch (problem) { mishap(problem); }
}

function mishap(problem) {
  const words = String((problem && problem.stack) || problem).slice(0, 600);
  if (words !== wrong) console.error(problem);
  wrong = words;
}

function obey() {
  if (!state || over || !clock.ready) return;
  // An add-on that asks before it lets a film play may put another element in this one's place.
  if (!video.isConnected && Date.now() - Number(memory.get("replaced")) > 60000) {
    memory.set("replaced", String(Date.now()));
    return location.reload();
  }
  const now = clock.now();
  const moment = momentAt(state, now);
  const target = moment.pos;
  starved = video.readyState < 3 && video.currentTime === wasAt;
  wasAt = video.currentTime;
  if (interval !== moment.left > 0) { interval = moment.left > 0; changed = performance.now(); }
  const soon = moment.left || (moment.next ? moment.next.in : 0);
  if (soon > 0 && soon < 0.26) setTimeout(follow, soon * 1000 + 1);       // on the dot, on every screen
  try {                 // what is shown is one thing, what plays another
    showTime(target);
    intermission.draw(state, moment);
    upNext(state, moment, now);
    report();
  } catch (problem) { mishap(problem); }
  // At the end, wait a moment for the server to say when the next one starts, if there is one.
  if (!state.media || target < state.duration - 0.25) { ended = 0; answered = false; } else if (!ended) ended = performance.now();
  if (state.starts) answered = true;
  const done = ended > 0 && (!state.upcoming || answered || performance.now() - ended > 1500);
  if (done !== finished) { finished = done; arrange(); }
  if (turn.waiting) return tell();
  if (!state.media) return;
  const stopped = !state.playing || interval || target >= state.duration;
  // Someone who has just pressed Play here is a moment ahead of the news that it plays.
  if (stopped && !video.paused && performance.now() - pressed > 1500) video.pause();
  if (video.readyState === 0) return;

  if (stopped) {
    normalSpeed();
    jumpedTo = null;
    if (!video.seeking && drifted(video.currentTime - target, 0.05)) jump(target);
    return tell();
  }
  const wait = state.at - now;          // a start is announced slightly before it happens
  if (wait > 15) {
    if (!video.seeking && drifted(video.currentTime - state.pos, 0.05)) {
      video.pause();                    // go there now and use the wait to load
      jump(state.pos);
      jumpedTo = null;
    }
    if (wait < 260) setTimeout(follow, wait);
    return tell();
  }
  if (tv.on) {
    if (video.paused && !blocked) start();
    tell();
    if (video.seeking || starved) return;
    learnFromTV();
    if (drifted(video.currentTime - target)) catchUpOnTV(target);
    return;
  }
  // Until someone taps, it cannot play, and there is nowhere to keep up with.
  if (blocked) {
    waiting = loading = false;
    return tell();
  }
  const todo = chase.step({
    now: performance.now() / 1000, target, at: video.currentTime, loaded: isLoaded,
    ready: !video.seeking && video.readyState > 2, settling: performance.now() - changed < 6000, end: state.duration,
  });
  if (todo.jump !== undefined) jump(todo.jump);
  waiting = Boolean(todo.hold) && !strict;      // where only a press starts a film, it is not stopped for a moment
  if (waiting) {
    if (!video.paused) video.pause();
    if (todo.soon) setTimeout(follow, todo.soon * 1000 + 1);      // on the dot
  } else if (video.paused) start();
  loading = chase.holding;
  setSpeed(todo.rate);
  tell();
  if (chase.lead.reserve >= 4 && warned !== loaded) {
    warned = loaded;
    chat.note("Your connection is slower than this one needs" + (needs ? ", which is " + needs + " Mbit/s" : "")
      + ". It will stop to load every now and then.");
  }
}

function tell() {
  if (over) return;
  if (interval || state.starts) notice("");
  else if (!state.media) notice(choosing() ? "" : "Waiting for the host to pick something");
  else if (finished) notice(choosing() ? "" : "The end");
  else if (turn.waiting) offer("Playing in another tab ", "Watch here", () => { turn.insist(); load(loaded); });
  else if (blocked && state.playing) offer("", "Tap to join with sound", () => { blocked = false; start(); });
  else if (state.playing) notice(stuckSince && performance.now() - stuckSince > 1500 ? "Loading" : "");
  else if (state.pos > 0.5) notice("Paused");
  else notice(canControl() ? "Press play when everyone is here" : "Starting soon");
}

function notice(words) {
  if ($("notice").textContent !== words) $("notice").textContent = words;
}

function offer(words, button, action) {
  if ($("notice").textContent !== words + button) fill($("notice"), words, el("button.do", { type: "button", onclick: action }, button));
}

// Lets the host see who is stuck, without waiting for them to say so.
function report() {
  const running = state.playing && !interval;
  const stuck = running && state.media && (loading || (!video.paused && starved));
  if (!stuck) stuckSince = 0; else if (!stuckSince) stuckSince = performance.now();
  const condition = turn.waiting || (document.hidden && video.paused && running) ? "away"
    : stuckSince && performance.now() - stuckSince > 1000 ? "buffering" : "ok";
  if (condition === told || !tab) return;
  told = condition;
  api("POST", path("/condition"), { condition, tab }).catch(() => { told = ""; });
}

document.addEventListener("visibilitychange", () => {
  if (document.hidden || !room) return;
  chase.reset();                        // it fell behind because nobody looked, not for want of film
  if (clock.ready) clock.sample().then(follow, () => {});
});

// Controls

const control = (action) => telling(api("POST", path("/control"), action));

const here = () => momentAt(state, clock.now()).pos;
function toggle() {
  const play = !(state.playing && !interval);
  blocked = false;
  // Some browsers only let a film start from the press of a button itself. For whoever presses, this is it.
  if (play && state.media && video.readyState > 0 && video.paused && !turn.waiting && !tv.on && here() < state.duration - 1) {
    pressed = performance.now();
    start();
  }
  control({ do: play ? "play" : "pause" });
}
$("play").onclick = $("resume").onclick = toggle;
// Says which one, so that pressing twice, or two people at once, do not skip one.
const playNext = () => control({ do: "next", media: state.upcoming && state.upcoming.id });
$("upNow").onclick = playNext;
$("upStay").onclick = () => control({ do: "stay" });
$("upVote").onclick = () => open("films");
sure($("skip"), "Skip the rest?", playNext);
$("back").onclick = () => control({ do: "seek", to: here() - 10 });
$("ahead").onclick = () => control({ do: "seek", to: here() + 10 });
$("seek").oninput = () => { dragging = true; showTime(Number($("seek").value)); };
$("seek").onchange = () => { dragging = false; control({ do: "seek", to: Number($("seek").value) }); };
$("volume").oninput = () => { video.volume = Number($("volume").value); video.muted = false; };
$("mute").onclick = () => { video.muted = !video.muted; };
// The strictest setting of some browsers turns off pictures like the one on this button. Then it gets words.
const drawn = typeof SVGElement === "function" && document.createElementNS("http://www.w3.org/2000/svg", "svg") instanceof SVGElement;
function showSound() {
  $("mute").setAttribute("aria-pressed", String(video.muted));
  if (drawn) return;
  $("mute").className = "mute worded";
  put($("mute"), video.muted ? "Unmute" : "Mute");
}
video.onvolumechange = showSound;
showSound();
$("subs").onchange = () => {
  const picked = $("subs").selectedOptions[0];
  memory.set("subtitles", Number($("subs").value) < 0 ? "" : picked.textContent);    // for the next one
  showSubtitles();
};

function showSubtitles() {
  const wanted = Number($("subs").value);
  Array.from(video.textTracks).forEach((track, n) => { track.mode = n === wanted ? "showing" : "disabled"; });
}

function fullScreen() {
  const stage = narrow.matches ? $("stage") : hall;     // with room to spare, the chat can come along
  if (document.fullscreenElement || document.webkitFullscreenElement) {
    (document.exitFullscreen || document.webkitExitFullscreen).call(document);
  } else if (stage.requestFullscreen) stage.requestFullscreen();
  else if (stage.webkitRequestFullscreen) stage.webkitRequestFullscreen();
  else if (video.webkitEnterFullscreen) video.webkitEnterFullscreen();    // iPhone
}
$("full").onclick = fullScreen;
video.ondblclick = fullScreen;

document.addEventListener("keydown", (event) => {
  if (!room || $("hall").hidden || event.ctrlKey || event.metaKey || event.altKey) return;
  if (event.target === $("words") || event.target.tagName === "SELECT") return;      // typing
  if (/^(INPUT|BUTTON|A)$/.test(event.target.tagName) && !/^[fmc]$/.test(event.key)) return;
  const keys = { f: fullScreen, m: $("mute").onclick, c: $("fold").onclick };
  if (canControl()) Object.assign(keys, { " ": toggle, k: toggle, ArrowLeft: $("back").onclick, ArrowRight: $("ahead").onclick });
  if (keys[event.key]) { event.preventDefault(); keys[event.key](); }
});

let still = 0;
function stir() {
  $("stage").classList.remove("idle");
  clearTimeout(still);
  still = setTimeout(() => $("stage").classList.add("idle"), 2600);
}
["mousemove", "touchstart", "keydown"].forEach((kind) => document.addEventListener(kind, stir, { passive: true }));

const intermission = createInterval(
  { board: $("interval"), count: $("count"), flash: $("flash"), marks: $("marks"), more: $("more"),
    strip: $("next"), words: $("nextWords"), cancel: $("cancel"),
    open: $("breaks"), form: $("plan"), length: $("rest"), buttons: Array.from($("plan").querySelectorAll("button")) },
  {
    say: (words) => chat.note(words, null, "call"),
    act: (when, minutes) => telling(api("POST", path("/break"), { when, minutes }).then((fresh) => {
      if ((when === "half" || when === "hour") && !fresh.breaks.length) {
        chat.note(fresh.media ? "There is none left to come in this one. It counts from the next one on."
          : "Whatever lasts an hour or more will have an intermission.");
      }
    })),
    // An iPhone's own full screen shows nothing but the picture, so it would seem stuck.
    begins: () => { if (video.webkitDisplayingFullscreen && video.webkitExitFullscreen) video.webkitExitFullscreen(); },
  });

const upNext = createUpNext(() => shown !== "films", { board: $("upnext"), title: $("upTitle"), count: $("upCount"), strip: $("soon"), words: $("soonWords") });

// The side: chat, library and people

let shown = "chat";
let unread = 0;
const sideOpen = () => !hall.classList.contains("folded");
const panels = ["chat", "films", "people"];

function showTabs() {
  if (shown === "chat" && sideOpen()) unread = 0;
  for (const name of panels) {
    $(name + "Panel").hidden = name !== shown;
    $(name + "Tab").setAttribute("aria-current", String(name === shown));
  }
  $("chatTab").textContent = unread ? "Chat " + unread : "Chat";
  $("fold").textContent = sideOpen() ? "Hide chat" : unread ? "Show chat (" + unread + ")" : "Show chat";
}

function open(name) {
  shown = name;
  hall.classList.remove("folded");
  showTabs();
  if (name === "chat") chat.shown();
  if (name === "films") freshFilms();
}
for (const name of panels) $(name + "Tab").onclick = () => open(name);
$("fold").onclick = () => {
  if (narrow.matches) return;                // there the chat has its own half of the screen
  if (sideOpen()) hall.classList.add("folded"); else open(shown);
  showTabs();
};

const path = (rest) => "/api/rooms/" + room.id + rest;

let hush = 0;
function trouble(problem) {
  $("trouble").textContent = problem.message;
  $("trouble").hidden = false;
  clearTimeout(hush);
  hush = setTimeout(() => { $("trouble").hidden = true; }, 6000);
}
const telling = (work) => work.catch(trouble);

const changePerson = (id, what) => telling(api("POST", path("/members/" + id), { do: what }));

const showPeople = createPeople($("people"), changePerson);

const chat = createChat({ lines: $("lines"), newer: $("newer"), form: $("say"), words: $("words"), unsent: $("unsent") }, {
  me: () => everyone.find((one) => one.id === room.you) || { name: memory.get("name"), role: room.role, tint: 0 },
  send: (say, key) => api("POST", path("/chat"), { say, key }),
  missing: () => live.listen(),
  actions: (message) => {
    const mine = message.by === room.you;
    const person = everyone.find((one) => one.id === message.by) || { id: message.by, name: message.name, role: message.role };
    const buttons = mine ? [] : personButtons(room.role, person, changePerson);
    if (canControl() && (mine || above(room.role, message.role))) {
      buttons.push(el("button.also", { type: "button",
        onclick: () => telling(api("POST", path("/unsay"), { line: message.id })) }, "Delete message"));
    }
    return buttons;
  },
});

// Choosing what to watch. With nothing on, the list takes the empty stage. While something runs,
// and on small screens, it is a tab beside the chat.

const mayChoose = () => canControl() || vote.open;
const choosing = () => hall.classList.contains("choosing") || (shown === "films" && sideOpen());

const ballot = createBallot($("ballot"),
  () => ({ control: canControl(), crew: isCrew(), vote, showing: state && state.media, resting: resting(),
           follow: state && state.follow, upcoming: state && state.upcoming }),
  {
    vote: (film) => telling(api("POST", path("/vote"), { film }).then((fresh) => { vote = fresh; ballot.draw(); })),
    poll: (wanted) => telling(api("POST", path("/poll"), { open: wanted })),
    show: (film) => control({ do: "load", media: film }),
    next: playNext,
    follow: (how) => control({ do: "follow", how }),
  });

function freshFilms() {
  if (mayChoose()) telling(look("/films").then((got) => ballot.set(got.films)));
}

function arrange() {
  if (!state || over) return;
  const onStage = resting() && mayChoose() && !narrow.matches;
  const before = choosing();
  if (onStage && $("ballot").parentNode !== $("stage")) $("stage").insertBefore($("ballot"), $("desk"));
  if (!onStage && $("ballot").parentNode === $("stage")) $("filmsPanel").append($("ballot"));
  if (narrow.matches) $("tabs").append($("role")); else $("top").insertBefore($("role"), $("top").firstChild);
  hall.classList.toggle("choosing", onStage);
  hall.classList.toggle("nofilm", !state.media);
  hall.classList.toggle("asking", vote.open);
  $("filmsTab").hidden = onStage || !mayChoose();
  $("upVote").hidden = !vote.open;
  if (shown === "films" && $("filmsTab").hidden) shown = "chat";
  showTabs();
  if (choosing() && !before) freshFilms();
  ballot.draw();
  tell();
}
narrow.addListener(arrange);

let voteOver = () => {};        // takes away the word about it
function callToVote() {
  if (narrow.matches && resting() && !$("words").value) open("films");
  const button = el("button.also", { type: "button", onclick: () => open("films") }, "Vote");
  voteOver();
  voteOver = chat.note("There’s a vote on what to watch" + (resting() ? "." : " next."), resting() && !narrow.matches ? null : button);
}

fitToKeyboard(hall, () => chat.shown());

// Showing things

function showTime(seconds) {
  if (!dragging && state) {
    $("seek").max = Math.max(1, state.duration);
    $("seek").value = seconds;
  }
  const whole = state ? Math.max(1, state.duration) : 1;
  $("seek").style.setProperty("--at", Math.min(100, 100 * Number($("seek").value) / whole) + "%");
  $("clock").textContent = state && state.media ? clockTime(dragging ? Number($("seek").value) : seconds) : "";
  $("whole").textContent = state && state.media ? " / " + clockTime(state.duration) : "";
  $("play").textContent = state && state.playing && !interval ? "Pause" : "Play";
  $("play").disabled = $("back").disabled = $("ahead").disabled = !(state && state.media);
}

function showFilm(film) {
  title = film ? film.title : "";
  $("showing").textContent = document.title = title || room.name;
  const subs = film ? film.subs : [];
  $("subs").hidden = !subs.length;
  fill($("subs"), el("option", { value: "-1" }, "Subtitles off"),
    ...subs.map((sub, n) => el("option", { value: String(n) }, trackName(sub))));
  const usual = subs.findIndex((sub) => trackName(sub) === memory.get("subtitles"));
  $("subs").value = String(usual);
  showSubtitles();
}

// What someone may do here decides which controls exist for them.
function showRoom() {
  hall.classList.toggle("guest", !canControl());
  put($("role"), roleName[room.role]);
  $("showing").textContent = title || room.name;
  $("seek").disabled = !canControl();
  $("invite").onclick = () => copy($("invite"), location.origin + "/room#" + room.code);
  fill($("closing"), isCrew() && el("p", {}, "Moderators can play, pause, pick what’s on and remove guests." +
      (room.role === "host" ? " Co-hosts can also add and remove titles and open their own rooms." : "")),
    canControl() && el("p", {}, "To join from a TV with a web browser, open ", el("b", {}, location.host), " there and type ",
      el("b", {}, room.code.slice(0, 4) + " " + room.code.slice(4)), "."),
    isCrew() && sure(el("button.also", { type: "button" }, "Change the link"), "The old link stops working. Change it?",
      () => telling(api("POST", path("/link")).then(() => chat.note("The link has changed. People already here can stay.")))),
    isCrew() && sure(el("button.also.grave", { type: "button" }, "Close room"), "Close it for everyone?",
      () => telling(api("POST", path("/close")).then(() => { location.href = "/"; }))));
  chat.redraw();
  showPeople(everyone, room);
  arrange();
}

arrive().catch((problem) => {
  $("welcome").textContent = "That link didn’t work";
  $("wrong").textContent = problem.message;
});
window.addEventListener("hashchange", () => { if (location.hash.slice(1) !== code) location.reload(); });     // another room's link

// With ?see in the address, the page says what it knows. For a browser that does something nobody
// can explain from afar: a picture of this says more than a description.
if (/[?&]see\b/.test(location.search)) {
  const board = el("pre.see");
  document.body.append(board);
  const n = (number) => (typeof number === "number" ? Math.round(number * 100) / 100 : number);
  setInterval(() => {
    const lines = [navigator.userAgent.replace(/^Mozilla\/5\.0 /, "")];
    try {
      let ahead = 0;
      for (let i = 0; i < video.buffered.length; i++) {
        if (video.buffered.start(i) <= video.currentTime && video.currentTime < video.buffered.end(i)) ahead = video.buffered.end(i) - video.currentTime;
      }
      const moment = state && clock.ready ? momentAt(state, clock.now()) : {};
      const kept = clock.kept || {};
      lines.push(
        "video " + (video.paused ? "paused" : "plays") + " at " + n(video.currentTime) + " ready " + video.readyState + " net " + video.networkState
          + " rate " + video.playbackRate + " loaded " + n(ahead) + " s ahead" + (video.isConnected ? "" : " NOT ON THE PAGE")
          + (video.error ? " error " + video.error.code + " " + video.error.message : ""),
        "room " + (state ? (state.playing ? "plays" : "paused") + " at " + n(moment.pos) + (state.media ? "" : " nothing on") : "not heard from")
          + (interval ? " intermission" : "") + (over ? " over" : ""),
        "clock " + (clock.ready ? "off by " + n(kept.offset) + " ms, answer took " + n(kept.trip) + " ms, " + n((performance.now() - kept.at) / 1000) + " s ago" : "not set"),
        "chase " + (chase.holding ? "waits at " + n(chase.to) : chase.to === null ? "in step" : "jumped to " + n(chase.to))
          + " jump takes " + n(chase.lead.cost.far) + " reserve " + chase.lead.reserve + " lag " + n(chase.lead.lag) + " pace " + chase.pace.rate + " slack " + n(chase.pace.slack),
        "flags " + [blocked && "blocked", strict && "strict", turn.waiting && "other tab", tv.on && "tv", loading && "loading", waiting && "waiting",
          document.hidden && "hidden", told && "told " + told].filter(Boolean).join(", "),
      );
    } catch (problem) { lines.push("cannot tell: " + problem); }
    if (wrong) lines.push("went wrong: " + wrong);
    put(board, lines.join("\n"));
  }, 500);
}
