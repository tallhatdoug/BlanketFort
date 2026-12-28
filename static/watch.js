// Watching alone. The browser's own controls work best across phones, TVs and remotes.

import { addTracks, api } from "/static/common.js";

const video = document.getElementById("video");
const title = document.getElementById("title");
const id = location.hash.slice(1);
const place = "blanketfort-place-" + id;

function remember(value) {
  try {
    if (value === undefined) return Number(localStorage.getItem(place)) || 0;
    if (value) localStorage.setItem(place, value); else localStorage.removeItem(place);
  } catch (blocked) { /* private browsing: start from the beginning next time */ }
  return 0;
}

async function start() {
  const films = (await api("GET", "/api/library")).films;
  const film = films.find((one) => one.id === id);
  if (!film) throw new Error("That film is not on the board any more.");
  title.textContent = film.title;
  document.title = film.title;
  addTracks(video, film.id, film.subs);
  video.addEventListener("loadedmetadata", () => {
    const left = remember();
    if (left > 30 && left < film.duration - 60) video.currentTime = left;
  }, { once: true });
  setInterval(() => { if (!video.paused) remember(Math.floor(video.currentTime)); }, 5000);
  video.addEventListener("ended", () => remember(0));
  video.addEventListener("error", () => { title.textContent = "The video stopped loading. Reload the page to go on."; });
  video.src = "/media/" + film.id + "/video.mp4";
}

start().catch((problem) => {
  if (problem.status === 401) location.href = "/";
  title.textContent = problem.message;
});
window.addEventListener("hashchange", () => location.reload());
