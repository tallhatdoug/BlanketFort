// Watching alone. The browser's own controls work best across phones, TVs and remotes.

import { addTracks, api, memory } from "/static/common.js";
import { createTurn } from "/static/onetab.js";

const COUNTDOWN = 10;            // seconds until the next episode
const $ = (id) => document.getElementById(id);
const video = $("video");
const [first, asked] = location.hash.slice(1).split("+");        // which title, and maybe "random"
const seen = [];                 // what was on here, so that random episodes do not repeat
let film = null;
let counting = 0;
let resume = null;               // {at, playing} of a film that went to another tab

const turn = createTurn(video, {
  lose() {
    if (video.readyState) resume = { at: video.currentTime, playing: !video.paused };
    stop();
    video.removeAttribute("src");
    video.load();
    $("elsewhere").hidden = false;
  },
  win: back,
});

function back() {
  $("elsewhere").hidden = true;
  video.src = film.src;
  if (!resume || resume.playing) video.play().catch(() => {});
}
$("here").onclick = () => { turn.insist(); back(); };

async function start(id) {
  stop();
  film = await api("GET", "/api/media/" + encodeURIComponent(id));
  $("title").textContent = document.title = film.title;
  seen.push(film.id);
  addTracks(video, film.id, film.subs);
  if (turn.ask()) video.src = film.src; else $("elsewhere").hidden = false;
  after().then((then) => { $("after").hidden = !then.in_show; }, () => {});
}

const after = () => api("POST", "/api/media/" + film.id + "/after", { how: $("how").value, seen: seen.slice(-500) });

$("how").value = asked || memory.get("after") || "next";
$("how").onchange = () => { memory.set("after", $("how").value); stop(); };

// Where someone stopped, per title
const place = () => "place-" + film.id;
video.addEventListener("loadedmetadata", () => {
  const left = resume ? resume.at : Number(memory.get(place()));
  if (resume || (left > 30 && left < film.duration - 60)) video.currentTime = left;
  resume = null;
});
setInterval(() => { if (film && !video.paused) memory.set(place(), String(Math.floor(video.currentTime))); }, 5000);
video.addEventListener("error", () => {
  if (film && video.error && !turn.waiting) $("title").textContent = "The video stopped loading. Reload the page to go on.";
});

// Up next

video.addEventListener("ended", () => {
  memory.set(place(), "");
  if (!$("after").hidden && $("how").value !== "off") after().then((then) => { if (then.film) count(then.film); }).catch(trouble);
});

function count(next) {
  let left = COUNTDOWN;
  const go = () => {
    history.replaceState(null, "", "/watch#" + next.id);
    start(next.id).then(() => video.play().catch(() => {}), trouble);
  };
  const tick = () => {
    $("count").textContent = String(left);
    $("upnext").style.setProperty("--left", 100 * left / COUNTDOWN + "%");
    if (left-- <= 0) go();
  };
  stop();
  $("what").textContent = next.title;
  $("upnext").hidden = false;
  $("now").onclick = go;
  counting = setInterval(tick, 1000);
  tick();
}

function stop() {
  clearInterval(counting);
  $("upnext").hidden = true;
}
$("stay").onclick = stop;
video.addEventListener("playing", stop);        // someone went back into it

function trouble(problem) {
  if (problem.status === 401) location.href = "/";
  $("title").textContent = problem.message;
}

start(first).catch(trouble);
window.addEventListener("hashchange", () => location.reload());
