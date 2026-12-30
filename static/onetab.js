// One tab at a time has the film. Two of them would echo, load everything twice, and use up what a
// browser takes in from one server, so that nothing else from here loads in any tab. The one that
// was opened last gets it. When that goes away, the one before carries on.

import { memory } from "/static/common.js";

const tab = String(Math.random()).slice(2);
const holder = () => memory.get("film").replace("!", "");
const insists = () => memory.get("film").slice(-1) === "!";

// `lose` is called when another tab takes the film, and `win` when this one can have it back.
export function createTurn(video, { lose, win }) {
  let state = "";                  // "mine", "waiting" while another tab has it, or nothing

  const onTV = () => Boolean(video.webkitCurrentPlaybackTargetIsWireless || (video.remote && video.remote.state === "connected"));

  function take(insist) { state = "mine"; memory.set("film", tab + (insist ? "!" : "")); }

  function look() {
    const now = holder();
    if (state === "mine" && now && now !== tab) {
      if (onTV() && !insists()) return take();       // it stays on there when something is opened here
      state = "waiting";
      lose();
    } else if (state === "waiting" && !now && !document.hidden) {
      take();
      win();
    }
  }
  window.addEventListener("storage", look);
  document.addEventListener("visibilitychange", look);

  const give = () => { if (state === "mine") memory.set("film", ""); state = ""; };
  let left = "";
  window.addEventListener("pagehide", () => { left = state; give(); });
  window.addEventListener("pageshow", (event) => {         // back with the browser's Back button
    if (!event.persisted || !left) return;
    if (left === "mine" && !holder()) take(); else { state = "waiting"; lose(); look(); }
  });

  return {
    // For the button that says so.
    insist() { take(true); },
    give,
    // May a film start here? Not in a tab that nobody looks at while another one is playing, unless
    // someone has just asked for it.
    ask(wanted) {
      if (state === "" && !wanted && document.hidden && holder()) state = "waiting";
      if (state !== "waiting") take();
      return state === "mine";
    },
    get waiting() { return state === "waiting"; },
  };
}
