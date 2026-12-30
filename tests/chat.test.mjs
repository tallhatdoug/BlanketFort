// The chat: every message once and in order, whatever goes wrong on the way. With just enough of a
// page to write and read in.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

class Thing {
  constructor(own) { Object.assign(this, { own, inside: [], parentNode: null, hidden: false, value: "", on: {}, className: "" }); }
  addEventListener(kind, react) { this.on[kind] = react; }
  setAttribute() {}
  querySelector() { return null; }
  append(...more) { for (const one of more) this.insertBefore(one instanceof Thing ? one : new Thing(String(one)), null); }
  insertBefore(one, place) {
    if (one.parentNode) one.remove();
    this.inside.splice(place ? this.inside.indexOf(place) : this.inside.length, 0, one);
    one.parentNode = this;
  }
  remove() { this.parentNode.inside.splice(this.parentNode.inside.indexOf(this), 1); this.parentNode = null; }
  get firstChild() { return this.inside[0] || null; }
  get nextSibling() { return this.parentNode.inside[this.parentNode.inside.indexOf(this) + 1] || null; }
  get textContent() { return this.own === undefined ? this.inside.map((one) => one.textContent).join("") : this.own; }
  set textContent(words) { this.own = words; }
}
globalThis.window = { addEventListener() {} };
globalThis.document = { createElement: () => new Thing() };
const later = globalThis.setTimeout;
globalThis.setTimeout = (work, ms) => later(work, ms / 100);          // a hundred times as fast
const soon = (ms = 0) => new Promise((done) => later(done, ms));

const load = (name, change = (source) => source) => "data:text/javascript," +
  encodeURIComponent(change(readFileSync(new URL(`../static/${name}.js`, import.meta.url), "utf8")));
const { createChat } = await import(load("chat", (source) => source.replace("/static/common.js", load("common"))));

// Somebody who writes. `answer(said, key)` is what the server does with it.
function writer(answer) {
  const parts = Object.fromEntries(["lines", "newer", "form", "words", "unsent"].map((name) => [name, new Thing()]));
  const sent = [], calls = { missing: 0 };
  const chat = createChat(parts, {
    me: () => ({ id: "a", name: "Ana", role: "viewer", tint: 1 }),
    send: async (said, key) => { sent.push({ said, key }); return answer(said, key); },
    actions: () => [], missing() { calls.missing += 1; },
  });
  chat.reset([]);
  return {
    chat, parts, sent, calls,
    write(said) { parts.words.value = said; parts.form.on.submit({ preventDefault() {} }); },
    lines: () => parts.lines.inside.map((line) => (line.className === "unsent" ? "~" : "") + line.textContent.replace(/^Ana /, "")),
  };
}
const line = (id, said, key) => ({ id, said, key, by: "a", name: "Ana", role: "viewer", tint: 1 });
const refusal = (status, words = "No.") => Promise.reject(Object.assign(new Error(words), status && { status }));

test("what someone writes is there at once, in grey until the server has it", async () => {
  const ana = writer(() => {});
  ana.write("hello");
  assert.equal(ana.parts.words.value, "");                  // so that Enter pressed twice sends it once
  ana.write("");
  assert.deepEqual(ana.lines(), ["~hello"]);
  await soon();
  ana.chat.add(line(1, "hello", ana.sent[0].key));
  assert.deepEqual(ana.lines(), ["hello"]);
  await soon(60);
  assert.deepEqual([ana.sent.length, ana.calls.missing], [1, 0]);
});

test("the same news twice is one line, and late news goes where it belongs", () => {
  const ana = writer(() => {});
  assert.equal(ana.chat.add(line(1, "one")), true);
  assert.equal(ana.chat.add(line(1, "one")), false);
  ana.chat.add(line(3, "three"));
  ana.chat.add(line(2, "two"));
  assert.deepEqual(ana.lines(), ["one", "two", "three"]);
  ana.chat.reset([line(1, "one"), line(2, "two"), line(3, "three"), line(4, "four")]);       // the line had dropped
  ana.chat.add(line(4, "four"));
  ana.chat.remove([2]);
  assert.deepEqual(ana.lines(), ["one", "three", "four"]);
});

test("a message goes out until it got through, always with the same key", async () => {
  let there = false;
  const ana = writer(() => (there ? undefined : refusal()));
  ana.write("first");
  ana.write("second");
  await soon(60);
  assert.deepEqual([ana.lines(), ana.parts.unsent.hidden], [["~first", "~second"], false]);
  there = true;
  await soon(80);
  const keys = [...new Set(ana.sent.map((one) => one.said + one.key))];
  assert.ok(ana.sent.length > 3 && keys.length === 2 && ana.sent.at(-1).said === "second" && ana.parts.unsent.hidden);
});

test("the answer gets lost, but the message did not", async () => {
  const ana = writer(() => new Promise(() => {}));
  ana.write("one");
  ana.write("two");
  await soon();
  ana.chat.add(line(1, "one", ana.sent[0].key));            // it comes back, so the next one can go
  await soon();
  assert.deepEqual([ana.sent.map((one) => one.said), ana.lines()], [["one", "two"], ["one", "~two"]]);
  await soon(105);                                          // nothing at all in ten seconds
  assert.equal(ana.calls.missing, 1);
  ana.chat.reset([line(1, "one"), line(2, "two", ana.sent[1].key)]);       // so it listens anew, and there it is
  const tries = ana.sent.length;
  await soon(60);
  assert.deepEqual([ana.lines(), ana.sent.length], [["one", "two"], tries]);
});

test("someone too fast has to wait, and someone who may not gets the words back", async () => {
  let n = 0;
  const ana = writer((said) => (said === "bad" ? refusal(403, "You may not.") : ++n === 2 ? refusal(429) : undefined));
  for (const said of ["one", "two", "three"]) ana.write(said);
  await soon(60);
  assert.deepEqual(ana.sent.map((one) => one.said), ["one", "two", "two", "three"]);
  for (const [n, said] of ["one", "two", "three"].entries()) ana.chat.add(line(n + 1, said, ana.sent.find((one) => one.said === said).key));
  ana.write("bad");
  await soon(20);
  assert.deepEqual([ana.lines(), ana.parts.words.value, ana.parts.unsent.textContent], [["one", "two", "three"], "bad", "You may not."]);
});
