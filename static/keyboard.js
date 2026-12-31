// A phone's keyboard covers the lower half of the page. Most browsers then make the page smaller.
// Safari does not: it pushes the page up until the field shows, film and all, and lets it drop
// back later. So here the room shrinks to what can still be seen the moment someone taps a field,
// before the keyboard is up. The field is then in sight already, and nothing has to move.
// How much the keyboard leaves is remembered from last time.

import { memory } from "/static/common.js";

const FIELDS = "input[type=text], input[type=search]";

export function fitToKeyboard(hall, changed) {
  const view = window.visualViewport;
  if (!view) return;
  const full = () => document.documentElement.clientHeight;
  const covered = () => full() - view.height > 120 && view.scale < 1.05;
  const touch = window.matchMedia("(pointer: coarse)");
  // Only Safari on a phone or tablet knows this property, and only there the page stays as tall as it was.
  const pushes = Boolean(window.CSS && window.CSS.supports("-webkit-touch-callout", "none"));
  const where = () => "keyboard-" + (window.innerWidth > window.innerHeight ? "wide" : "tall");
  let typing = false;
  let guessed = 0;       // waiting to see whether a keyboard comes at all
  let leaving = 0;

  // The page itself never scrolls. Whatever pushed it, it goes back, and if it cannot, the room
  // goes to where the page is looked at.
  function stay() {
    if (view.scale >= 1.05) return;
    if (window.scrollY || view.offsetTop) window.scrollTo(0, 0);
    const down = typing && view.offsetTop > 1 ? "translateY(" + Math.round(view.offsetTop) + "px)" : "";
    if (hall.style.transform !== down) hall.style.transform = down;
  }

  function fit(height) {
    const wanted = height ? Math.round(height) + "px" : "";
    if (hall.style.height !== wanted) {
      hall.style.height = wanted;
      changed();
    }
    stay();
  }

  function look() {
    if (typing && covered()) {
      clearTimeout(guessed);
      guessed = 0;
      memory.set(where(), String(Math.round(view.height)));
      fit(view.height);
    } else if (!guessed) fit(0);
  }

  view.addEventListener("resize", look);
  view.addEventListener("scroll", stay);

  hall.addEventListener("focusin", (event) => {
    if (!event.target.matches(FIELDS) || !touch.matches) return;
    clearTimeout(leaving);
    if (typing) return;
    typing = true;
    hall.classList.add("typing");
    changed();
    if (covered()) return look();
    const last = memory.get(where());
    const known = Number(last);
    // Not known yet: room for the film and a few messages, if a keyboard can leave that much.
    const film = Math.min(window.innerWidth * 0.5625 + 168, full() - 255);
    const guess = known > 150 && known < full() - 120 ? known : pushes && last !== "none" ? Math.max(full() - 330, film) : 0;
    if (!guess) return;
    fit(guess);
    guessed = setTimeout(() => {          // no keyboard came: it has keys of its own
      guessed = 0;
      if (!covered()) memory.set(where(), "none");
      look();
    }, 1200);
  });

  hall.addEventListener("focusout", (event) => {
    if (!event.target.matches(FIELDS)) return;
    // Sending a message is no reason to put the keyboard away. If the field is back at once, nothing happened.
    leaving = setTimeout(() => {
      typing = false;
      hall.classList.remove("typing");
      clearTimeout(guessed);
      guessed = 0;
      fit(0);
      changed();                        // what was hidden for the keyboard is back, and takes room
      setTimeout(stay, 400);            // some versions of Safari leave the page pushed up
    }, 100);
  });
}
