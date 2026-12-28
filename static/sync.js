// Keeping one screen in step with the room. No page code here, so it can be tested on its own.

const SEEK_BEYOND = 1.0;   // seconds off: jump
const SETTLING = 0.3;      // the same, just after the host moved: one more jump goes unnoticed
const START_AT = 0.06;     // seconds off: start nudging the speed
const STOP_AT = 0.02;      // close enough: back to normal speed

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

// What to do about being `drift` seconds ahead (or behind, if negative).
export function correction(drift, nudging, settling) {
  const size = Math.abs(drift);
  if (size > (settling ? SETTLING : SEEK_BEYOND)) return { seek: true, nudging: false, rate: 1 };
  if (size < (nudging ? STOP_AT : START_AT)) return { seek: false, nudging: false, rate: 1 };
  const change = Math.max(-0.1, Math.min(0.1, drift * 0.5));
  return { seek: false, nudging: true, rate: 1 - change };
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
    const fresh = { trip: back - sent, offset: server - (sent + back) / 2 };
    // If the computer slept, its timer may have stopped. Old samples then disagree by more than
    // the round trips can explain, and only the new one is right.
    const best = this.best();
    if (best && Math.abs(best.offset - fresh.offset) > (best.trip + fresh.trip) / 2 + 50) this.samples = [];
    this.samples.push(fresh);
    if (this.samples.length > 12) this.samples.shift();
  }

  best() {
    return this.samples.reduce((a, b) => (a && a.trip <= b.trip ? a : b), null);
  }

  now() { return this.local() + this.best().offset; }
}
