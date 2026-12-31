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

// Catching up by jumping. A jump is aimed ahead of the room, at where the room will be by the time
// this device can go on, and the film waits there until the room arrives. How long a jump takes
// is learned on the way: it depends on the line far more than on the device.
const MOST = 10;           // seconds ahead, at most
const AMPLE = 3;           // with so many seconds loaded where the room is, it can go straight there
const within = (seconds) => Math.min(8, Math.max(0.2, seconds));

export class Lead {
  constructor() {
    this.cost = { near: 0.08, far: 0.5 };    // seconds a jump takes: within what is loaded, and beyond it
    this.tries = 0;          // jumps in a row that brought nothing
    this.reserve = 0;        // seconds loaded on top, on a line that is slower than the film
    this.lag = 0;            // seconds between telling a video to play and seeing it move
    this.going = -Infinity;  // when the film last got going after a jump, and when it last ran dry
    this.dry = -Infinity;
  }

  ahead(kind) {
    if (kind === "near") return this.cost.near;
    return Math.min(MOST, 1.25 * this.cost.far * 2 ** this.tries + this.reserve);
  }

  // After a jump beyond what was loaded, the film could go on after `took` seconds: before the
  // room was there, the moment it was, or only after it had passed.
  early(took) { this.cost.far = within((this.cost.far + took) / 2); this.tries = 0; }
  onTime() { this.cost.far = within(0.9 * this.cost.far); this.tries = 0; }
  late(took) {                               // step by step: it may have been a gap in the line
    this.cost.far = within(Math.min(Math.max(this.cost.far, took), 2 * this.cost.far + 1));
    this.tries = 0;
  }
  missed() { this.tries += 1; }              // nothing came at all, so the next one aims further
  near(took) { this.cost.near = Math.min(2, (this.cost.near + Math.max(0, took)) / 2); }

  wentOn(now) { this.going = now; }
  // After waiting for the room it set off this far ahead of it, or behind if negative.
  setOff(drift) { this.lag = Math.min(0.3, Math.max(0, this.lag - drift / 2)); }

  // The film ran dry while it played. Soon after catching up, that means the line brings less
  // than the film needs. Loading more before going on makes it stop less often, if for longer.
  // One stop long after is just a gap in the line, and a minute without any means the line is fine.
  ranDry(now) {
    if (now - this.going < 30) this.reserve = Math.min(8, Math.max(2, 2 * this.reserve));
    this.dry = now;
  }
  settle(now) { if (now - this.dry > 60) this.reserve = 0; }

  // The film is ready after `took` seconds, and the room is still `left` seconds away. If a new
  // jump gets there much sooner, that is how long a jump takes now.
  tooLong(left, took) {
    if (left - this.reserve <= 2 + took) return false;
    this.cost.far = within(took);
    return true;
  }
}

// What to do with the video while the room plays. Told every quarter of a second what it sees
// (all in seconds), it answers {jump, hold, rate, soon}: where to jump to, if anywhere; whether to
// stand still; how fast to play; and when to ask again, if sooner than usual. It only stands still
// once it could play, because not every browser loads a film that is paused.
export class Chase {
  constructor() {
    this.pace = new Pace();
    this.lead = new Lead();
    this.reset();
  }

  reset() {                  // the film stopped, changed, or the host moved it
    this.pace.reset();
    this.jumped = -Infinity; // when it last jumped,
    this.to = null;          // where to, until it has gone on from there,
    this.kind = "near";      // which kind of jump that was, and how far ahead it aimed
    this.aimed = 0;
    this.holding = false;    // it is to wait there for the room
    this.took = null;        // how long it took until it could play there, if it could before the room came
    this.was = null;         // where the video was a moment ago, when that was, and whether it moves
    this.seen = -Infinity;
    this.moving = false;
    this.caught = false;     // it has been in step since the last jump
    this.freed = false;      // it was told to play when the room came, and has not moved yet
  }

  // now: the time. target: where the room is. at: where the video is. ready: it could play on from
  // there, as far as the browser says. loaded(t): whether that part is here already. settling: the
  // host just did something. end: how long the film is.
  step({ now, target, at, ready, loaded, settling, end }) {
    const drift = at - target;
    if (now - this.seen >= 0.2) {
      this.moving = this.was !== null && Math.abs(at - this.was) > 0.001;
      this.was = at;
      this.seen = now;
    }
    if (this.holding) {
      if (Math.abs(at - this.to) < 1 && drift > 0.02 + this.lead.lag && drift <= MOST + 1) {
        if (this.took === null) {
          if (!ready && at - this.to < 0.01) return { rate: 1 };       // still on its way there
          this.took = now - this.jumped;
          this.lead.early(this.took);
        }
        if (this.lead.tooLong(drift, this.took)) return this.go(now, target, "far", end);
        const left = drift - this.lead.lag;  // a video takes a moment to set off, so it is told that much sooner
        return { hold: true, rate: 1, soon: left < 0.26 ? left : 0 };
      }
      this.holding = false;                  // the room is here
      if (this.took !== null) {
        this.lead.wentOn(now);
        this.to = null;
        this.freed = true;
      }
    }
    if (!this.moving) {                      // it stands still, for want of film
      if (-drift <= SEEK_BEYOND) return { rate: this.pace.rate };
      const kind = loaded(target + AMPLE) ? "near" : "far";
      if (this.to === null) {
        if (now - this.jumped > 1) return this.go(now, target, kind, end);
      } else if (now - this.jumped > 2 * this.aimed + 2) {
        // The room has long passed where it jumped to. What is on its way is for the past.
        this.lead.missed();
        return this.go(now, target, kind, end);
      }
      return { rate: this.pace.rate };
    }
    if (this.to !== null && at - this.to >= 0.02) {      // it goes on after a jump
      const took = now - this.jumped - (at - this.to);
      if (this.kind === "near") this.lead.near(took);
      else if (took > this.aimed + 0.3) this.lead.late(took);
      else this.lead.onTime();
      this.lead.wentOn(now);
      this.to = null;
    }
    if (this.freed) {
      if (Math.abs(drift) < 0.5) this.lead.setOff(drift);
      this.freed = false;
    }
    if (Math.abs(drift) < 0.3) this.caught = true;
    if (this.pace.tooFar(drift, now, settling) && now - this.jumped > 1) {
      return this.go(now, target, drift > 0 || loaded(target + AMPLE) ? "near" : "far", end);
    }
    return { rate: this.pace.rate };
  }

  go(now, target, kind, end) {
    this.lead.settle(now);
    if (kind === "far" && this.caught) this.lead.ranDry(now);      // it fell behind all by itself
    this.pace.reset();
    this.jumped = now;
    this.kind = kind;
    this.aimed = this.lead.ahead(kind);
    this.to = Math.min(target + this.aimed, end);
    this.took = null;
    this.caught = this.freed = false;
    this.was = this.to;                      // being put somewhere is not moving
    this.seen = now;
    this.moving = false;
    this.holding = kind === "far";
    return { jump: this.to, rate: 1 };
  }
}

// The server's clock, worked out from request round trips. An answer can be wrong by half its trip,
// and by what two clocks drift apart afterwards. The one that can be trusted most is kept: a quick
// answer from minutes ago says more than a slow one from just now. That matters on a line that is
// busy with the film, where answers wait in a queue behind it.
const DRIFT = 0.0002;      // 0.2 ms for every second

export class Clock {
  constructor(ask, local) {
    this.ask = ask;
    this.local = local || (() => performance.now());
    this.kept = null;
  }

  get ready() { return this.kept !== null; }

  doubt(sample) { return sample.trip / 2 + (this.local() - sample.at) * DRIFT; }

  async sample() {
    const sent = this.local();
    const server = await this.ask();
    const back = this.local();
    const fresh = { at: back, trip: back - sent, offset: server - (sent + back) / 2 };
    const kept = this.kept;
    // If the two disagree by more than their doubts explain, the computer slept and its timer
    // stood still, or a clock was set. Then only the new one is right.
    const apart = kept && Math.abs(kept.offset - fresh.offset) > this.doubt(kept) + this.doubt(fresh) + 50;
    if (!kept || apart || this.doubt(fresh) <= this.doubt(kept)) this.kept = fresh;
  }

  now() { return this.local() + this.kept.offset; }
}
