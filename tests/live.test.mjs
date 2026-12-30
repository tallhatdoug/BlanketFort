// The line that brings news from a room, against a pretend server.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

const source = readFileSync(new URL("../static/live.js", import.meta.url), "utf8");
const { createLive } = await import("data:text/javascript," + encodeURIComponent(source));

const listeners = {};
globalThis.window = { AbortController, addEventListener: (kind, react) => { listeners[kind] = react; } };
globalThis.document = { addEventListener() {} };
const now = Date.now;
let checks = [];
globalThis.setInterval = (work) => { checks.push(work); return 0; };
const soon = (ms = 0) => new Promise((done) => setTimeout(done, ms));

// A server that says what the test tells it to.
function pretend(refuse = () => 0) {
  const lines = [];
  globalThis.fetch = async (address, options) => {
    assert.equal(options.credentials, "omit");
    const status = refuse(address);
    if (status) return { ok: false, status };
    let feed;
    const body = new ReadableStream({ start(control) { feed = control; }, cancel() { line.dropped = true; } });
    const line = { address, dropped: false, say: (bytes) => feed.enqueue(typeof bytes === "string" ? new TextEncoder().encode(bytes) : bytes), end: () => feed.close() };
    if (options.signal) options.signal.addEventListener("abort", () => { line.dropped = true; try { feed.error(new Error("aborted")); } catch (over) { /* it had ended */ } });
    lines.push(line);
    return { ok: true, status: 200, body };
  };
  return lines;
}
const news = (kind, data) => `event: ${kind}\ndata: ${JSON.stringify(data)}\n\n`;

test("news arrives whole and in order, however it was cut up on the way", async () => {
  const lines = pretend(), got = [];
  const live = createLive(() => "/a", { said: (m) => got.push(m), chat: (m) => got.push(m) }, () => {});
  live.listen();
  await soon();
  const bytes = new TextEncoder().encode("retry: 1000\n\n:\n\n" + news("chat", [1, 2]) + news("nobody listens", 0) + news("said", "Grüße 🎬\n\nund mehr") + news("said", 3));
  for (let n = 0; n < bytes.length; n += 3) lines[0].say(bytes.slice(n, n + 3));
  await soon(5);
  assert.deepEqual(got, [[1, 2], "Grüße 🎬\n\nund mehr", 3]);
  live.end();
  assert.ok(lines[0].dropped);
});

test("a dropped line is picked up again, and the old one has no say any more", async () => {
  const lines = pretend(), got = [];
  const live = createLive(() => "/a", { said: (m) => got.push(m) }, () => {});
  live.listen();
  await soon();
  lines[0].say(news("said", 1));
  await soon(5);
  lines[0].end();
  await soon(600);
  assert.equal(lines.length, 2);
  live.listen();                       // and another one, because a message seems to be missing
  await soon();
  assert.equal(lines.length, 3);
  assert.ok(lines[1].dropped);
  lines[2].say(news("said", 2));
  await soon(5);
  assert.deepEqual(got, [1, 2]);
  live.end();
  live.listen();
  await soon(600);
  assert.equal(lines.length, 3);
});

test("a browser that cannot break off a request hangs up as soon as the old line says something", async () => {
  const lines = pretend(), got = [];
  delete window.AbortController;
  const live = createLive(() => "/a", { said: (m) => got.push(m) }, () => {});
  live.listen();
  await soon();
  live.listen();
  await soon();
  for (const line of lines) line.say(news("said", "hello"));
  await soon(5);
  assert.deepEqual([got, lines.map((line) => line.dropped)], [["hello"], [true, false]]);
  live.end();
  window.AbortController = AbortController;
});

test("a refused address is replaced", async () => {
  let address = "/old";
  const lines = pretend((asked) => (asked === "/old" ? 403 : 0));
  const live = createLive(() => address, {}, async () => { address = "/new"; });
  live.listen();
  await soon(700);
  assert.deepEqual(lines.map((line) => line.address), ["/new"]);
  live.end();
});

test("when there is no way back, that is the end of it", async () => {
  let asked = 0;
  pretend(() => { asked += 1; return 404; });
  const live = createLive(() => "/a", {}, async () => { live.end(); });
  live.listen();
  await soon(1200);
  assert.equal(asked, 1);
});

test("a line that has gone quiet is dead, and one bad piece of news is not the end", async () => {
  const lines = pretend(), got = [], thrown = [];
  checks = [];
  const later = globalThis.setTimeout;                  // where a browser would write it into its console
  globalThis.setTimeout = (work, ms) => later(() => { try { work(); } catch (problem) { thrown.push(problem.message); } }, ms);
  const live = createLive(() => "/a", { said(m) { if (m === "bad") throw new Error("could not show it"); got.push(m); } }, () => {});
  live.listen();
  await soon();
  lines[0].say(news("said", "bad") + news("said", "good"));
  await soon(5);
  assert.deepEqual([got, thrown], [["good"], ["could not show it"]]);
  checks.forEach((check) => check());
  assert.equal(lines.length, 1);
  Date.now = () => now() + 26000;                  // the computer slept
  checks.forEach((check) => check());
  Date.now = now;
  await soon();
  assert.equal(lines.length, 2);
  assert.ok(lines[0].dropped);
  live.end();
  globalThis.setTimeout = later;
});
