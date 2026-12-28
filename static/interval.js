// Intermissions: the reminders, the countdowns on the player and by the chat, and the buttons.

import { clockTime } from "/static/common.js";

const REMIND = [300, 60];          // seconds before one starts

const minutes = (seconds) => Math.max(1, Math.round(seconds / 60));

function countdown(seconds) {
  const s = Math.ceil(seconds);
  return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0");
}

function put(node, words) { if (node.textContent !== words) node.textContent = words; }

// `parts` are the elements on the page. `say` puts a line in the chat, on this screen only.
// `act(when, minutes)` asks the server for something. `begins` is called as one starts.
export function createInterval(parts, { say, act, begins }) {
  let before = null;               // seconds until the next one, when last looked
  let left = 0;                    // of the one that is on
  let whole = 0;
  let hush = 0;
  let planned = null;              // the rule that is on: "half", "hour" or null
  let ahead = [];                  // where the ones to come are
  let marked = "";

  function call(words) {           // in the chat, and on the player for whoever hid the chat
    say(words);
    parts.flash.textContent = words;
    parts.flash.hidden = false;
    clearTimeout(hush);
    hush = setTimeout(() => { parts.flash.hidden = true; }, 8000);
  }

  function remind(next) {
    // Someone who joins or presses play in between is not told late. The countdown is there.
    const due = next && REMIND.some((mark) => next.in <= mark && (before === null ? next.in > mark - 3 : before > mark));
    if (due) {
      const n = minutes(next.in);
      call(minutes(next.length) + " minute intermission starts in " + n + (n === 1 ? " minute!" : " minutes!"));
    }
    before = next ? next.in : null;
  }

  // A computer or phone left alone for ten minutes would put its screen to sleep.
  let awake = null;
  let asking = false;
  function stayAwake(wanted) {
    if (awake && awake.released) awake = null;
    if (!wanted && awake) { awake.release(); awake = null; }
    if (!wanted || awake || asking || document.hidden || !navigator.wakeLock) return;
    asking = true;
    navigator.wakeLock.request("screen").then((lock) => { awake = lock; }, () => {}).then(() => { asking = false; });
  }

  // Called several times a second.
  function draw(state, moment) {
    const on = moment.left > 0;
    remind(moment.next);
    if (on && !left) { parts.flash.hidden = true; begins(); }
    if (left > 60 && on && moment.left <= 60) call("The film goes on in 1 minute.");
    left = moment.left;
    whole = on ? Math.max(whole, left) : 0;
    parts.board.hidden = !on;
    put(parts.count, on ? countdown(left) : "");
    parts.board.style.setProperty("--left", (on ? 100 * left / whole : 0) + "%");
    stayAwake(on);

    ahead = state.breaks.map((one) => one[0]).filter((start) => start > moment.pos);
    const next = moment.next;
    const words = on ? "Back in " + countdown(left)
      : next ? "Intermission in " + (next.in > 300 ? minutes(next.in) + " min" : countdown(next.in))
      : ahead.length ? "Intermission at " + clockTime(ahead[0]) : "";
    parts.strip.hidden = !words;
    put(parts.words, words);
    parts.cancel.hidden = on;
    mark(on ? [moment.pos, ...ahead] : ahead, state.duration);
  }

  function mark(places, duration) {
    if (places.join() === marked) return;
    marked = places.join();
    while (parts.marks.firstChild) parts.marks.firstChild.remove();
    for (const place of places) {
      const line = document.createElement("i");
      line.style.setProperty("--where", Math.min(1, place / Math.max(1, duration)));
      parts.marks.append(line);
    }
  }

  // When the server sends news.
  function set(state) {
    planned = state.plan;
    const usual = String((state.rest || 600) / 60);
    if (state.rest && Array.from(parts.length.options).some((one) => one.value === usual)) parts.length.value = usual;
    for (const button of parts.buttons) {
      if (button.dataset.rule) button.setAttribute("aria-pressed", String(button.value === planned));
    }
  }

  function show(open) {
    parts.form.hidden = !open;
    parts.open.setAttribute("aria-expanded", String(open));
  }
  parts.open.onclick = () => show(parts.form.hidden);
  for (const button of parts.buttons) {
    button.onclick = () => {
      act(button.dataset.rule && button.value === planned ? "off" : button.value, Number(parts.length.value));
      show(false);
    };
  }
  parts.length.onchange = () => { if (ahead.length || planned) act("length", Number(parts.length.value)); };
  parts.cancel.onclick = () => act("off");
  parts.more.onclick = () => act("more", 5);

  return { draw, set };
}
