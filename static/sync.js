// Keeping one screen in step with the room. No page code here, so it can be tested on its own.

const SEEK_BEYOND = 1.0;   // seconds off: jump
const SETTLING = 0.3;      // the same, just after the host moved: one more jump goes unnoticed
const START_AT = 0.06;     // seconds off: play a little faster or slower for a while
const STOP_AT = 0.02;      // close enough: back to normal speed
const ROUGHLY = 0.4;       // where that does more harm than good, this has to be close enough

// Where the film should be at a moment on the server's clock. At an intermission the position
// stands still for a while: `left` is how many seconds of that remain. `next` says how long until
// the next one, and how long that will last. rooms.py does the same sums.
export function momentAt(state, now) {
  if (!state.playing) return { pos: state.pos, left: 0, next: null };
  let pos = state.pos + Math.max(0, now - state.at) / 1000;
  for (const [start, length] of state.breaks) {
    if (pos < start) return { pos, left: 0, next: { in: start - pos, length } };
    if (pos < start + length) return { pos: start, left: start + length - pos, next: null };
    pos -= length;
  }
  return { pos: Math.min(pos, state.duration), left: 0, next: null };
}

// How fast to play. Getting back in step takes one change of speed and one back, no more, because
// some browsers lose a moment with every change. If one is off again right after that, it is such
// a browser, and gets more slack.
export class Pace {
  constructor() {
    this.slack = START_AT;
    this.reset();
  }

  reset() { this.rate = 1; this.done = -Infinity; }       // the film has stopped, jumped or changed

  // What about being `drift` seconds ahead (or behind, if negative), at `now` seconds? Sets the
  // rate, or says that only a jump will do.
  tooFar(drift, now, settling) {
    const size = Math.abs(drift);
    if (size > (settling ? SETTLING : SEEK_BEYOND)) {
      this.reset();
      return true;
    }
    if (this.rate !== 1) {
      if (size < STOP_AT || (drift > 0) !== (this.rate < 1)) { this.rate = 1; this.done = now; }
    } else if (size > this.slack) {
      if (now - this.done < 3) this.slack = Math.min(ROUGHLY, 2 * this.slack);
      if (size > this.slack) this.rate = 1 - Math.sign(drift) * (size > 0.25 ? 0.1 : 0.05);
    }
    return false;
  }
}

// The server's clock, worked out from request round trips. The fastest trip is the most accurate.
export class Clock {
  constructor(ask, local) {
    this.ask = ask;
    this.local = local || (() => performance.now());
    this.samples = [];
  }

  get ready() { return this.samples.length > 0; }

  async sample() {
    const sent = this.local();
    const server = await this.ask();
    const back = this.local();
    const fresh = { at: back, trip: back - sent, offset: server - (sent + back) / 2 };
    // If the computer slept, its timer may have stopped. Old samples then disagree by more than
    // the round trips can explain, and only the new one is right.
    const best = this.best();
    if (best && Math.abs(best.offset - fresh.offset) > (best.trip + fresh.trip) / 2 + 50) this.samples = [];
    this.samples.push(fresh);
    if (this.samples.length > 12) this.samples.shift();
  }

  forget(age) {                  // two clocks drift apart, a little every minute
    this.samples = this.samples.filter((sample) => this.local() - sample.at < age);
  }

  best() {
    return this.samples.reduce((a, b) => (a && a.trip <= b.trip ? a : b), null);
  }

  now() { return this.local() + this.best().offset; }
}
