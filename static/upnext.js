// What comes after this: a countdown on the player once it is over, and before that a word about
// it beside the chat while the credits roll.

import { put } from "/static/common.js";

const CREDITS = 180;               // seconds before the end

// `parts` are the elements on the page. `tell` says whether the word about it is wanted now.
export function createUpNext(tell, parts) {
  let whole = 0;

  // Called several times a second. `now` is the time on the server's clock.
  return function draw(state, moment, now) {
    const left = state.starts ? Math.max(0, (state.starts - now) / 1000) : 0;
    whole = state.starts ? Math.max(whole, left) : 0;
    parts.board.hidden = !state.starts;
    if (state.starts) {
      put(parts.title, state.upcoming.title);
      put(parts.count, String(Math.ceil(left)));
      parts.board.style.setProperty("--left", 100 * left / whole + "%");
    }
    const rest = state.duration - moment.pos;
    const soon = tell() && state.upcoming && !moment.left && state.media && rest > 0 && rest < CREDITS;
    parts.strip.hidden = !soon;
    if (soon) put(parts.words, "Next: " + state.upcoming.title);
  };
}
