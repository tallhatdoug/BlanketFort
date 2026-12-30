// Staying in step with a room. Run with: node --test tests/*.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

const source = readFileSync(new URL("../static/sync.js", import.meta.url), "utf8");
const { Clock, Pace, momentAt } = await import("data:text/javascript," + encodeURIComponent(source));

test("the browser and the server agree on where the film is", () => {      // test_units.py reads the same file
  for (const { why, state, now, pos, left, next } of JSON.parse(readFileSync(new URL("moments.json", import.meta.url)))) {
    const moment = momentAt(state, now);
    assert.equal(moment.pos, pos, why);
    assert.equal(moment.left, left, why);
    if (next) assert.equal(moment.next.in, next, why);
  }
});

test("small drift is ignored, medium drift changes speed, large drift jumps", () => {
  const rate = (drift, settling) => { const pace = new Pace(); return pace.tooFar(drift, 0, settling) ? "jump" : pace.rate; };
  assert.equal(rate(0.05), 1);
  assert.ok(rate(0.1) < 1);                         // ahead: slow down
  assert.ok(rate(-0.1) > 1);                        // behind: speed up
  assert.equal(rate(3), "jump");
  assert.notEqual(rate(0.5), "jump");
  assert.equal(rate(0.5, true), "jump");            // just after the host jumped
  assert.ok(Math.abs(rate(0.99) - 1) < 0.11);
});

// Someone who starts `drift` seconds off, in a browser that loses `cost` seconds with every change
// of speed. Says how far off they are each time the page looks, and how often speed changed.
function watch(drift, cost, seconds, every = 0.25) {
  const pace = new Pace(), gaps = [];
  let changes = 0, speed = 1;
  for (let now = 0; now < seconds; now += every) {
    assert.equal(pace.tooFar(drift, now), false);
    if (pace.rate !== speed) { speed = pace.rate; changes += 1; drift -= cost; }
    drift += (speed - 1) * every;
    gaps.push(Math.abs(drift));
  }
  return { gaps, changes, speed };
}

test("a viewer half a second off is back in step within ten seconds, with two changes of speed", () => {
  for (const start of [0.5, -0.5, 0.2, -0.2, 0.07]) {
    const { gaps, changes, speed } = watch(start, 0, 60);
    assert.ok(gaps.slice(40).every((gap) => gap < 0.03), `${start}: ${gaps[40]}`);
    assert.deepEqual([changes, speed], [2, 1]);
  }
});

test("a tab in the background, which looks only once a second, does not run past", () => {
  for (const start of [0.53, -0.47, 0.21]) {
    const { gaps, speed } = watch(start, 0, 60, 1);
    assert.ok(gaps.slice(12).every((gap) => gap < 0.13) && speed === 1, `${start}: ${gaps}`);
  }
});

test("a browser that loses a moment with every change of speed is left alone after a while", () => {
  for (const cost of [0.05, 0.1, 0.2, 0.3]) {
    for (const start of [0.5, -0.5]) {
      const { gaps, changes, speed } = watch(start, cost, 120);
      assert.ok(gaps.slice(160).every((gap) => gap < 0.41), `${cost}: ${Math.max(...gaps.slice(160))}`);
      assert.ok(changes <= 10 && speed === 1, `${cost}: ${changes} changes`);
    }
  }
});

test("the clock is right to within half the fastest round trip, even on a poor connection", async () => {
  let local = 0;
  const trueOffset = 1_700_000_000_000;
  const trips = [[180, 20], [40, 300], [30, 34], [400, 40], [90, 90]];
  let n = 0;
  const clock = new Clock(async () => {
    const [out, back] = trips[n++ % trips.length];
    local += out;
    const server = local + trueOffset;
    local += back;
    return server;
  }, () => local);
  for (let i = 0; i < 5; i++) await clock.sample();
  assert.ok(Math.abs(clock.now() - (local + trueOffset)) <= 32);
});

test("a computer that slept gets its clock right again on the next sample", async () => {
  let local = 0, offset = 5_000_000;
  const clock = new Clock(async () => { local += 10; const s = local + offset; local += 10; return s; }, () => local);
  await clock.sample();
  offset += 3_600_000;                               // an hour passed while the timer stood still
  await clock.sample();
  assert.ok(Math.abs(clock.now() - (local + offset)) <= 10);
});
