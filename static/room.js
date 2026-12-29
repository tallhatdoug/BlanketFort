// Watching together. The server says where the film is; this page keeps the video there.

import { addTracks, api, clockTime, copy, el, fill, memory, put, roleName, sure, trackName } from "/static/common.js";
import { createBallot } from "/static/ballot.js";
import { createChat } from "/static/chat.js";
import { createInterval } from "/static/interval.js";
import { above, createPeople, personButtons } from "/static/people.js";
import { Clock, correction, momentAt } from "/static/sync.js";
import { createTV } from "/static/tv.js";
import { createUpNext } from "/static/upnext.js";

const $ = (id) => document.getElementById(id);
const video = $("video");
const hall = $("hall");
const clock = new Clock(async () => (await api("GET", "/api/time")).now);
const narrow = window.matchMedia("(max-width: 620px), (max-width: 1000px) and (orientation: portrait)");

let code = location.hash.slice(1);
let seated = false;     // came back through a link that has changed since, so there is no name to give
let room = null;        // {id, name, you, role, code}
let state = null;       // {media, duration, playing, pos, at, breaks, plan, rest, follow, upcoming, starts} from the server
let interval = false;   // an intermission is on
let vote = { open: false };
let title = "";         // of the film that is on
let finished = false;   // the film has run to its end
let ended = 0;          // when that was noticed
let answered = false;   // and whether the server has said what follows
let everyone = [];      // who is here
let loaded = null;      // id of the film in the video element
let nudging = false;
const cost = { near: 0.08, far: 0.3, tv: 1.5 };   // seconds lost by jumping within what is loaded,
                                        // beyond it, or on a TV. Learned as this device goes along
let jumped = 0;         // when it last jumped, where to, and which kind
let jumpedTo = null;
let kind = "near";
let changed = 0;        // when the host last did something
let stuckSince = 0;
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
}

$("join").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("wrong").textContent = "";
  // This tap is what lets the browser play sound later, so touch the video while it counts.
  video.play().catch(() => {});
  video.pause();
  const name = $("name").value.trim();
  if (!seated && !name) { $("wrong").textContent = "Type a name first."; return; }
  try {
    if (!seated) {
      await api("POST", "/api/enter", { code, name });
      memory.set("name", name);
      memory.set("room-" + code, room.id);
    }
    room = await api("GET", "/api/rooms/" + room.id);
    for (let i = 0; i < 5; i++) await clock.sample();
  } catch (problem) { $("wrong").textContent = problem.message; return; }
  document.body.className = "dark";
  $("frame").hidden = $("door").hidden = true;
  hall.hidden = false;
  showRoom();
  listen();
  setInterval(follow, 250);
  setInterval(() => clock.sample().catch(() => {}), 20000);
  setInterval(() => { if (choosing()) freshFilms(); }, 20000);
});

// Hearing from the server

function listen() {
  const events = new EventSource("/api/rooms/" + room.id + "/events");
  const on = (kind, react) => events.addEventListener(kind, (event) => react(JSON.parse(event.data)));
  on("state", async (fresh) => {
    const first = !state;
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
  });
  on("roster", (people) => {
    everyone = people;
    $("peopleTab").textContent = "People " + people.length;
    showPeople(people, room);
  });
  on("you", async (you) => {
    if (you.role === room.role) return;
    const before = room.role;
    room = await api("GET", "/api/rooms/" + room.id);
    showRoom();
    const now = { mod: "You’re a moderator now. You can play, pause, pick what’s on and remove guests.",
      cohost: "You’re a co-host now. You can also add and remove titles and open rooms, in the library." }[room.role];
    chat.note(now || "You’re no longer a " + roleName[before].toLowerCase() + ".",
      room.role === "cohost" && el("a.also", { href: "/", target: "_blank" }, "Go there"));
  });
  on("vote", (fresh) => {
    const opened = fresh.open && !vote.open;
    vote = fresh;
    if (opened) callToVote();
    if (!vote.open && voteNote) voteNote.remove();
    arrange();
  });
  on("chat", (messages) => chat.reset(messages));
  on("said", (message) => {
    chat.add(message);
    if (message.by !== room.you && !(shown === "chat" && sideOpen())) { unread += 1; showTabs(); }
  });
  on("unsaid", (ids) => chat.remove(ids));
  on("link", (fresh) => {
    room.code = code = fresh.code;
    memory.set("room-" + code, room.id);
    history.replaceState(null, "", "/room#" + code);
    showRoom();
  });
  on("ended", (end) => {
    over = true;
    events.close();
    video.pause();
    hall.className = "hall over";
    notice(end.reason === "removed" ? "You were removed from this room" : "The host closed this room");
  });
  events.onerror = () => { if (!over && events.readyState === EventSource.CLOSED) setTimeout(listen, 3000); };
}

async function load(media) {
  loaded = media;
  nudging = false;
  if (!media) {
    video.removeAttribute("src");
    video.load();
    showFilm(null);
    return;
  }
  const film = (await api("GET", "/api/rooms/" + room.id + "/film")).film;
  if (loaded !== media || !film) return;
  addTracks(video, media, film.subs);
  video.poster = "/media/" + media + "/poster.jpg";
  video.src = film.src;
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

// A TV says where it is only about once a second, and takes a while over every jump. So with a TV,
// being roughly right is good enough, and trying to be exact would make it stutter.
const tv = createTV(video, $("tv"), {
  changed: () => { video.playbackRate = 1; nudging = false; jumpedTo = null; jumped = performance.now(); },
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

// Aim a little ahead of the room, by as much as the jump itself will take.
function catchUp(target) {
  kind = tv.on ? "tv" : isLoaded(target + 0.5) ? "near" : "far";
  jump(Math.min(target + cost[kind], state.duration));
}

// Once the video is moving again, compare how far it got with how long it took.
function learnFromJump() {
  if (jumpedTo === null || video.currentTime - jumpedTo < 0.02) return;
  const lost = (performance.now() - jumped) / 1000 - (video.currentTime - jumpedTo) / video.playbackRate;
  cost[kind] = 0.5 * cost[kind] + 0.5 * Math.min(tv.on ? 6 : 2, Math.max(0, lost));
  jumpedTo = null;
}

function start() {
  const attempt = video.play();
  if (attempt) attempt.then(() => { blocked = false; }, (refusal) => { blocked = refusal.name === "NotAllowedError"; });
}

function follow() {
  if (!state || over || !clock.ready) return;
  const now = clock.now();
  const moment = momentAt(state, now);
  const target = moment.pos;
  if (interval !== moment.left > 0) { interval = moment.left > 0; changed = performance.now(); }
  const soon = moment.left || (moment.next ? moment.next.in : 0);
  if (soon > 0 && soon < 0.26) setTimeout(follow, soon * 1000 + 1);       // on the dot, on every screen
  showTime(target);
  intermission.draw(state, moment);
  upNext(state, moment, now);
  report();
  // At the end, wait a moment for the server to say when the next one starts, if there is one.
  if (!state.media || target < state.duration - 0.25) { ended = 0; answered = false; } else if (!ended) ended = performance.now();
  if (state.starts) answered = true;
  const done = ended > 0 && (!state.upcoming || answered || performance.now() - ended > 1500);
  if (done !== finished) { finished = done; arrange(); }
  if (!state.media || video.readyState === 0) return;

  if (!state.playing || interval || target >= state.duration) {
    if (!video.paused) video.pause();
    video.playbackRate = 1;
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
  if (video.paused && !blocked) start();
  tell();
  if (video.seeking || video.readyState < 3) return;
  learnFromJump();
  if (tv.on) {
    if (drifted(video.currentTime - target)) catchUp(target);
    return;
  }
  const fix = correction(video.currentTime - target, nudging, performance.now() - changed < 6000);
  nudging = fix.nudging;
  if (video.playbackRate !== fix.rate) video.playbackRate = fix.rate;
  if (fix.seek && performance.now() - jumped > 1000) catchUp(target);
}

function tell() {
  if (over) return;
  if (interval || state.starts) notice("");
  else if (!state.media) notice(choosing() ? "" : "Waiting for the host to pick something");
  else if (finished) notice(choosing() ? "" : "The end");
  else if (blocked && state.playing) {
    if (!$("notice").querySelector("button")) {
      fill($("notice"), el("button.do", { type: "button", onclick: () => { blocked = false; start(); } },
        "Tap to join with sound"));
    }
  } else if (state.playing) notice("");
  else if (state.pos > 0.5) notice("Paused");
  else notice(canControl() ? "Press play when everyone is here" : "Starting soon");
}

function notice(words) {
  if ($("notice").textContent !== words) $("notice").textContent = words;
}

// Lets the host see who is stuck, without waiting for them to say so.
function report() {
  const running = state.playing && !interval;
  const stuck = running && state.media && !video.paused && video.readyState < 3;
  if (!stuck) stuckSince = 0; else if (!stuckSince) stuckSince = performance.now();
  const condition = document.hidden && video.paused && running ? "away"
    : stuckSince && performance.now() - stuckSince > 1000 ? "buffering" : "ok";
  if (condition === told) return;
  told = condition;
  api("POST", "/api/rooms/" + room.id + "/condition", { condition }).catch(() => { told = ""; });
}

document.addEventListener("visibilitychange", () => {
  if (!document.hidden && room && clock.ready) clock.sample().then(follow, () => {});
});

// Controls

const control = (action) => telling(api("POST", path("/control"), action));

const here = () => momentAt(state, clock.now()).pos;
const toggle = () => { blocked = false; control({ do: state.playing && !interval ? "pause" : "play" }); };
$("play").onclick = $("resume").onclick = toggle;
$("upNow").onclick = () => control({ do: "next" });
$("upStay").onclick = () => control({ do: "stay" });
$("upVote").onclick = () => open("films");
sure($("skip"), "Skip the rest?", () => control({ do: "next" }));
$("back").onclick = () => control({ do: "seek", to: here() - 10 });
$("ahead").onclick = () => control({ do: "seek", to: here() + 10 });
$("seek").oninput = () => { dragging = true; showTime(Number($("seek").value)); };
$("seek").onchange = () => { dragging = false; control({ do: "seek", to: Number($("seek").value) }); };
$("volume").oninput = () => { video.volume = Number($("volume").value); video.muted = false; };
$("mute").onclick = () => { video.muted = !video.muted; };
video.onvolumechange = () => $("mute").setAttribute("aria-pressed", String(video.muted));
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
    say: (words) => chat.note(words).classList.add("call"),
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

const chat = createChat(
  { lines: $("lines"), newer: $("newer"), form: $("say"), words: $("words"), unsent: $("unsent") },
  (words) => api("POST", path("/chat"), { say: words }),
  (message) => {
    const mine = message.by === room.you;
    const person = everyone.find((one) => one.id === message.by) || { id: message.by, name: message.name, role: message.role };
    const buttons = mine ? [] : personButtons(room.role, person, changePerson);
    if (canControl() && (mine || above(room.role, message.role))) {
      buttons.push(el("button.also", { type: "button",
        onclick: () => telling(api("POST", path("/unsay"), { line: message.id })) }, "Delete message"));
    }
    return buttons;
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
    next: () => control({ do: "next" }),
    follow: (how) => control({ do: "follow", how }),
  });

function freshFilms() {
  if (mayChoose()) telling(api("GET", path("/films")).then((got) => ballot.set(got.films)));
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

let voteNote = null;
function callToVote() {
  if (narrow.matches && resting() && !$("words").value) open("films");
  const button = el("button.also", { type: "button", onclick: () => open("films") }, "Vote");
  voteNote = chat.note("There’s a vote on what to watch" + (resting() ? "." : " next."), resting() && !narrow.matches ? null : button);
}

// A phone's keyboard covers the lower half of the page. This keeps the film and the last few
// messages in what is left.
if (window.visualViewport) {
  window.visualViewport.addEventListener("resize", () => {
    const view = window.visualViewport;
    const covered = document.documentElement.clientHeight - view.height > 120 && view.scale < 1.05;
    hall.style.height = narrow.matches && covered ? view.height + "px" : "";
    if (narrow.matches && covered) window.scrollTo(0, 0);
    chat.shown();
  });
}
$("words").addEventListener("focus", () => hall.classList.add("typing"));
$("words").addEventListener("blur", () => hall.classList.remove("typing"));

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
      () => api("POST", path("/close")).then(() => { location.href = "/"; })));
  chat.redraw();
  showPeople(everyone, room);
  arrange();
}

arrive().catch((problem) => {
  $("welcome").textContent = "That link didn’t work";
  $("wrong").textContent = problem.message;
});
window.addEventListener("hashchange", () => { if (location.hash.slice(1) !== code) location.reload(); });
