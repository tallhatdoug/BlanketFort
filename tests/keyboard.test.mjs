// A phone's keyboard and the room, with a pretend phone.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

const load = (name, change = (source) => source) => "data:text/javascript," +
  encodeURIComponent(change(readFileSync(new URL(`../static/${name}.js`, import.meta.url), "utf8")));
const { fitToKeyboard } = await import(load("keyboard", (source) => source.replace("/static/common.js", load("common"))));
const later = globalThis.setTimeout;
globalThis.setTimeout = (work, ms) => later(work, ms / 50);            // fifty times as fast
const soon = (ms) => new Promise((done) => later(done, ms / 50));

// A phone 393 wide whose page is 660 high. `safari` leaves the page that high when its keyboard comes.
function phone({ safari = true, kept = {} } = {}) {
  const listeners = {}, classes = new Set(), view = new EventTarget(), field = { matches: () => true };
  const hall = {
    style: { height: "", transform: "" }, on: {},
    classList: { add: (name) => classes.add(name), remove: (name) => classes.delete(name) },
    addEventListener(kind, react) { listeners[kind] = react; },
  };
  Object.assign(view, { height: 660, scale: 1, offsetTop: 0 });
  let scrolled = 0, drawn = 0;
  globalThis.localStorage = { getItem: (key) => kept[key] || null, setItem(key, value) { kept[key] = value; }, removeItem(key) { delete kept[key]; } };
  globalThis.document = { documentElement: { clientHeight: 660 } };
  globalThis.window = {
    visualViewport: view, innerWidth: 393, innerHeight: 660, scrollY: 0, CSS: { supports: () => safari },
    matchMedia: () => ({ matches: true }), scrollTo() { scrolled += 1; view.offsetTop = 0; },
  };
  fitToKeyboard(hall, () => { drawn += 1; });
  return {
    hall, kept,
    tap() { listeners.focusin({ target: field }); },
    leave() { listeners.focusout({ target: field }); },
    keyboard(left) { view.height = left; view.dispatchEvent(new Event("resize")); },
    push(by) { view.offsetTop = by; view.dispatchEvent(new Event("scroll")); },
    is: () => [hall.style.height, classes.has("typing")],
    counts: () => ({ scrolled, drawn }),
  };
}

test("the room shrinks when the field is tapped, not when the keyboard has pushed the page", async () => {
  const one = phone();
  one.tap();
  assert.deepEqual(one.is(), ["389px", true]);          // the film and a few messages: 393 * 9 / 16 + 168
  one.keyboard(425);
  assert.deepEqual([one.is(), one.kept["blanketfort-keyboard-tall"]], [["425px", true], "425"]);
  await soon(1500);
  assert.deepEqual(one.is(), ["425px", true]);
  one.leave();
  one.tap();                                             // a message was sent with the button
  await soon(300);
  assert.deepEqual(one.is(), ["425px", true]);
  one.leave();
  await soon(300);
  one.keyboard(660);
  assert.deepEqual(one.is(), ["", false]);
  const again = phone({ kept: one.kept });
  again.tap();
  assert.deepEqual(again.is(), ["425px", true]);         // it knows by now
});

test("without a keyboard on the screen it is as it was, and is not tried again", async () => {
  const one = phone();
  one.tap();
  await soon(1500);
  assert.deepEqual([one.is(), one.kept["blanketfort-keyboard-tall"]], [["", true], "none"]);
  one.leave();
  await soon(300);
  one.tap();
  assert.deepEqual(one.is(), ["", true]);
  one.keyboard(425);                                     // it has one after all
  assert.deepEqual([one.is(), one.kept["blanketfort-keyboard-tall"]], [["425px", true], "425"]);
});

test("where the browser makes the page smaller itself, the room keeps out of it", () => {
  const one = phone({ safari: false });
  one.tap();
  assert.deepEqual(one.is(), ["", true]);
});

test("a page that was pushed goes back, and the room follows where it cannot", () => {
  const one = phone();
  one.tap();
  one.keyboard(425);
  one.push(140);
  assert.deepEqual([one.counts().scrolled > 0, one.hall.style.transform], [true, ""]);
  window.scrollTo = () => {};
  one.push(140);
  assert.equal(one.hall.style.transform, "translateY(140px)");
  one.push(0);
  assert.equal(one.hall.style.transform, "");
});
