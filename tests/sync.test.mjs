// Staying in step with a room. Run with: node --test tests/*.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

const source = readFileSync(new URL("../static/sync.js", import.meta.url), "utf8");
const { Chase, Clock, Pace, momentAt } = await import("data:text/javascript," + encodeURIComponent(source));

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

// A device whose clock is `offset` ms behind the server's and drifts, on a line whose answers take
// `trip()` ms, most of it on the way back, as behind a film that fills the line.
function device(offset, trip, drift = 0) {
  let local = 5000;
  const truth = () => local + offset + local * drift;
  const clock = new Clock(async () => { const whole = trip(); local += whole * 0.1; const server = truth(); local += whole * 0.9; return server; }, () => local);
  return { clock, wait(ms) { local += ms; }, error: () => Math.abs(clock.now() - truth()) };
}

test("on a line that is busy with the film, a quick answer from before counts for more than slow ones", async () => {
  let slow = false;
  const phone = device(-3600000, () => (slow ? 800 + 1200 * Math.random() : 60));
  for (let i = 0; i < 5; i++) await phone.clock.sample();
  slow = true;                                        // the film starts, and fills the line
  for (let i = 0; i < 30; i++) { phone.wait(20000); await phone.clock.sample(); assert.ok(phone.error() < 30, `${i}: ${phone.error()}`); }
});

test("a quick answer is not kept for ever, because clocks drift apart", async () => {
  let n = 0;
  const phone = device(250, () => (n++ ? 200 : 40), 0.0001);          // the first answer is quick, all later ones not
  for (let i = 0; i < 180; i++) { await phone.clock.sample(); phone.wait(20000); assert.ok(phone.error() < 190, `${i}: ${phone.error()}`); }
  assert.ok(phone.clock.kept.at > 5000 + 3000000);
});

test("a phone that slept gets its clock right again, even from a slow answer", async () => {
  let slow = false;
  const phone = device(0, () => (slow ? 900 : 40));
  await phone.clock.sample();
  phone.clock.local = ((awake) => () => awake() - 600000)(phone.clock.local);       // its timer stood still for ten minutes
  slow = true;
  await phone.clock.sample();
  assert.ok(Math.abs(phone.clock.now() - phone.clock.local() - 600000) < 400);
});

test("a computer that slept gets its clock right again on the next sample", async () => {
  let local = 0, offset = 5_000_000;
  const clock = new Clock(async () => { local += 10; const s = local + offset; local += 10; return s; }, () => local);
  await clock.sample();
  offset += 3_600_000;                               // an hour passed while the timer stood still
  await clock.sample();
  assert.ok(Math.abs(clock.now() - (local + offset)) <= 10);
});

// A video element on a line that brings `rate(t)` seconds of film every second, in a room that
// has been playing for a while. After a jump beyond what is loaded it needs `before` seconds of
// film first, from the last full picture on. `knows` is whether it says when it is ready, which
// WebKit on Linux does not: there it shows by playing. Returns what happened, second by second.
// `slow` is how many seconds it takes to set off once it is told to play.
function ride({ rate, seconds, before = 1, knows = true, seeks = [], most = 20, tick = 0.25, slow = 0 }) {
  const chase = new Chase(), log = [];
  let at = 0, from = 0, to = 0, need = 0, held = false, playing = false, speed = 1, jumps = 0, shift = 0, freed = 0;
  const has = (t) => t >= from && t < to;
  for (let now = 0; now < seconds; now += tick) {
    if (seeks.some((when) => Math.abs(when - now) < tick / 2)) { shift += 300; chase.reset(); }     // the host moves the film
    const target = 1000 + now + shift;
    const able = need <= 0 && to - at > (playing ? 0.05 : 0.5);         // once dry, it waits for half a second of film
    const todo = chase.step({ now, target, at, ready: knows && able, loaded: has, settling: false, end: 1e6 });
    if (todo.jump !== undefined) {
      jumps += 1;
      if (!has(todo.jump)) { from = to = todo.jump; need = before; }
      at = todo.jump;
    }
    if (held && !todo.hold) freed = now;
    held = Boolean(todo.hold);
    speed = todo.rate;
    let arriving = rate(now) * tick;                                    // then a quarter of a second passes
    if (need > 0) { const used = Math.min(need, arriving); need -= used; arriving -= used; }
    if (need <= 0) to = Math.min(to + arriving, at + most);
    const can = need <= 0 && to - at > (playing ? 0.05 : 0.5);
    // A browser that knows it can play says so, and the page asks again at once.
    if (can && knows && chase.holding && !held) held = Boolean(chase.step({ now: now + tick / 2, target: target + tick / 2, at, ready: true, loaded: has, settling: false, end: 1e6 }).hold);
    playing = !held && can && now + tick - freed >= slow;
    if (playing) at = Math.min(to, at + tick * speed);
    log.push({ now, off: at - (target + tick), playing, jumps });
  }
  const share = (from, test) => { const rows = log.filter((row) => row.now >= from); return rows.filter(test).length / rows.length; };
  let stops = 0;                 // times it stood still after at least a second of film
  log.forEach((row, n) => { if (n > 4 && !row.playing && log.slice(n - 4, n).every((earlier) => earlier.playing)) stops += 1; });
  return { log, jumps, stops, lead: chase.lead, inStep: (from) => share(from, (row) => row.playing && Math.abs(row.off) < 0.3) };
}

test("on a good line, someone who joins is in step after one jump, and stays there", () => {
  for (const knows of [true, false]) {
    const { jumps, stops, inStep, log } = ride({ rate: () => 5, seconds: 120, knows });
    assert.ok(log[8].playing && inStep(2) > 0.99, `in step ${inStep(2)}`);
    assert.deepEqual([jumps, stops], [1, 0]);
  }
});

test("when the host moves the film, everyone starts again together, whatever their line", () => {
  for (const knows of [true, false]) {
    for (const speed of [1.5, 5, 20]) {
      const { jumps, inStep, lead } = ride({ rate: () => speed, seconds: 200, knows, seeks: [20, 40, 60, 80, 100, 120, 140, 160] });
      assert.ok(jumps <= 12 && inStep(165) > 0.9, `${speed}: ${jumps} jumps, in step ${inStep(165)}`);
      assert.ok(lead.ahead("far") < 2.5, `${speed}: aims ${lead.ahead("far")} ahead`);
    }
  }
});

test("a video that takes a moment to set off is told to play that much sooner", () => {
  const seeks = [10, 20, 30, 40, 50, 60];
  const { log } = ride({ rate: () => 5, seconds: 70, tick: 0.02, slow: 0.12, seeks });
  const off = (second) => Math.abs(log.find((row) => row.now > second && row.playing).off);     // as it sets off again
  assert.ok(off(0) > 0.08 && off(60) < 0.03, `${off(0)}, then ${off(60)}`);
});

test("on a line that only just suffices, it settles and then plays through", () => {
  const { jumps, stops, inStep } = ride({ rate: () => 1.25, seconds: 180 });
  assert.ok(jumps <= 4 && stops <= 3 && inStep(15) > 0.97, `${jumps} jumps, ${stops} stops, in step ${inStep(15)}`);
});

test("on a line slower than the film, it stops seldom and for longer, not all the time", () => {
  for (const [speed, share, most] of [[0.9, 0.7, 12], [0.75, 0.6, 12], [0.5, 0.35, 20]]) {
    const { stops, inStep } = ride({ rate: () => speed, seconds: 300 });
    assert.ok(inStep(30) > share && stops <= most, `${speed}: in step ${inStep(30)}, ${stops} stops`);
  }
});

test("after a gap in the line it is back at once, and does not load more than usual from then on", () => {
  const { inStep, lead, log } = ride({ rate: (now) => (now > 60 && now < 100 ? 0 : 5), seconds: 200 });
  assert.ok(log.filter((row) => row.now > 101).every((row) => row.playing) && inStep(110) > 0.99, `in step ${inStep(110)}`);
  assert.ok(lead.ahead("far") < 3, `aims ${lead.ahead("far")} ahead`);
  assert.ok(log.filter((row) => row.now > 60 && row.now < 100).pop().jumps - log.find((row) => row.now > 60).jumps <= 6);
  assert.deepEqual([lead.reserve, lead.tries], [0, 0]);
});

test("when a slow line gets better, it is treated as a good one again", () => {
  const { log, lead } = ride({ rate: (now) => (now < 150 ? 0.5 : 5), seconds: 400, seeks: [300, 350] });
  const wait = (second) => log.find((row) => row.now > second && row.playing).now - second;
  assert.ok(wait(300) < 3 && wait(350) < 1.5, `${wait(300)} s, then ${wait(350)} s`);
  assert.deepEqual([lead.reserve, lead.ahead("far") < 1], [0, true]);
});

test("on a line that brings next to nothing, it does not jump about", () => {
  const { jumps } = ride({ rate: () => 0.1, seconds: 300 });
  assert.ok(jumps < 40, `${jumps} jumps`);
});
