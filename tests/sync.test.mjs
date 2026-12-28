// Run with: node --test tests/sync.test.mjs    (only needed if you change static/sync.js)
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

const source = readFileSync(new URL("../static/sync.js", import.meta.url), "utf8");
const { Clock, correction, positionAt } = await import("data:text/javascript," + encodeURIComponent(source));

test("position follows the server's clock and stops at the end", () => {
  const state = { playing: true, pos: 10, at: 1000, duration: 60 };
  assert.equal(positionAt(state, 500), 10);
  assert.equal(positionAt(state, 6000), 15);
  assert.equal(positionAt(state, 1e9), 60);
  assert.equal(positionAt({ ...state, playing: false }, 6000), 10);
});

test("small drift is ignored, medium drift changes speed, large drift jumps", () => {
  assert.deepEqual(correction(0.05, false), { seek: false, nudging: false, rate: 1 });
  assert.ok(correction(0.3, false).rate < 1);       // ahead: slow down
  assert.ok(correction(-0.3, false).rate > 1);      // behind: speed up
  assert.ok(correction(0.05, true).nudging);        // once started, keep going until close
  assert.equal(correction(3, false).seek, true);
  assert.equal(correction(0.5, false, false).seek, false);
  assert.equal(correction(0.5, false, true).seek, true);   // just after the host jumped
  assert.ok(Math.abs(correction(0.99, false).rate - 1) <= 0.1);
});

test("a viewer half a second off is back in step within ten seconds", () => {
  for (const start of [0.5, -0.5]) {
    let drift = start, nudging = false, seconds = 0;
    while (Math.abs(drift) > 0.03 && seconds < 60) {
      const fix = correction(drift, nudging);
      nudging = fix.nudging;
      drift += (fix.rate - 1) * 0.25;
      seconds += 0.25;
    }
    assert.ok(seconds < 10.5, `${start}: ${seconds}s`);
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
