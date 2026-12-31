// The conversation beside the film. Messages are plain text: nothing in one can be clicked.
//
// What the server has is shown in its order, each message once, however often it comes in. What is
// written here shows up at once, in grey, until it comes back from there. It is sent until it got
// through, with the same key every time, so that it is still said only once.

import { el, keep, roleName } from "/static/common.js";

const KEPT = 500;                // as many as the server keeps
const PATIENCE = 10000;          // for an answer

const inTime = (work, late) => new Promise((done, fail) => {
  const timer = setTimeout(() => { late(); fail(new Error("No answer.")); }, PATIENCE);
  work.then(done, fail).then(() => clearTimeout(timer));
});
const newKey = () => Array.from(crypto.getRandomValues(new Uint8Array(12)), (n) => n.toString(16).padStart(2, "0")).join("");

// `parts` are the elements on the page. `me()` says who writes here. `send(said, key)` posts a
// message. `actions` gives the buttons for looking after one, or none for someone who may not.
// `missing` is called when an answer or the news of a message does not come, so the line may be dead.
export function createChat(parts, { me, send, actions, missing }) {
  let log = [];                    // messages by their number, and between them notes for this screen
  let mine = [];                   // written here and not back yet: {said, key, there, back}
  let drawn = 0;                   // goes up when every line has to be made again
  let following = true;            // stay at the newest message until the reader scrolls up
  let sending = false;
  let again = () => {};            // cuts the wait before another try short

  const atEnd = () => parts.lines.scrollHeight - parts.lines.scrollTop - parts.lines.clientHeight < 50;
  const toEnd = () => { parts.lines.scrollTop = parts.lines.scrollHeight; parts.newer.hidden = true; };

  function draw() {
    const rows = log.map((one) => ({ key: one.id, looks: one.note ? 0 : drawn, build: () => one.note || lineOf(one) }));
    if (!mine.length && log.every((one) => one.note)) {
      rows.unshift({ key: "hello", looks: 0, build: () => el("li.note", {}, "Say hello. Everything here is deleted when the room closes.") });
    }
    const who = me();
    rows.push(...mine.map((one) => ({ key: one.key, looks: who.name + who.role + who.tint, build: () => {
      const line = lineOf({ ...who, said: one.said });
      line.className = "unsent";
      return line;
    } })));
    keep(parts.lines, rows);
    if (following) toEnd();
  }

  function lineOf(message) {
    const buttons = message.id ? actions(message) : [];
    const name = buttons.length
      ? el("button.by.tint-" + message.tint, { type: "button", onclick: (event) => unfold(event.target, message) }, message.name)
      : el("b.by.tint-" + message.tint, {}, message.name);
    return el("li", {}, name, " ", message.role !== "viewer" && el("small", {}, roleName[message.role] + " "),
      el("span", {}, message.said));
  }

  function unfold(name, message) {
    const item = name.parentNode;
    const open = parts.lines.querySelector(".acts");
    if (open) open.remove();
    if (!open || open.parentNode !== item) item.append(el("div.acts", {}, ...actions(message)));
    if (following) toEnd();
  }

  parts.lines.addEventListener("scroll", () => {
    if (!parts.lines.clientHeight) return;       // hidden, so this says nothing about the reader
    following = atEnd();
    if (following) parts.newer.hidden = true;
  }, { passive: true });
  parts.newer.onclick = () => { following = true; toEnd(); };
  window.addEventListener("resize", () => { if (following) toEnd(); });

  // Sending

  function trouble(words) {
    parts.unsent.textContent = words;
    parts.unsent.hidden = !words;
  }

  // Pressing a button here must not take the field's place, or a phone puts its keyboard away.
  for (const button of [parts.form.querySelector("button"), parts.newer]) {
    if (button) button.addEventListener("pointerdown", (event) => event.preventDefault());
  }

  parts.form.addEventListener("submit", (event) => {
    event.preventDefault();
    const said = parts.words.value.trim();
    if (!said) return;
    parts.words.value = "";
    trouble("");
    mine.push({ said, key: newKey(), there: false, back: () => {} });
    following = true;
    draw();
    deliver();
  });

  async function deliver() {                     // one after the other, so that they stay in order
    if (sending) return;
    sending = true;
    let tries = 0;
    for (let one; (one = mine.find((other) => !other.there));) {
      try {
        // Seeing it come back is as good as an answer.
        await inTime(Promise.race([send(one.said, one.key), new Promise((done) => { one.back = done; })]), missing);
        one.there = true;
        tries = 0;
        trouble("");
        setTimeout(() => { if (mine.indexOf(one) >= 0) missing(); }, 4000);
      } catch (problem) {
        if (mine.indexOf(one) < 0) continue;     // it did get through
        if (problem.status >= 400 && problem.status < 429) {        // refused, and it would be again
          mine = mine.filter((other) => other !== one);
          if (!parts.words.value) parts.words.value = one.said;     // hand it back
          trouble(problem.message);
          draw();
          continue;
        }
        if (tries++ && problem.status !== 429) trouble("Not sent yet. It goes out as soon as the server answers.");
        await new Promise((done) => {
          again = one.back = done;
          setTimeout(done, problem.status === 429 ? 1600 : Math.min(5000, 1000 * tries));
        });
      }
    }
    sending = false;
  }

  // What the server says

  const last = () => (log.length ? log[log.length - 1].id : 0);
  const arrived = (is) => { mine = mine.filter((one) => { if (is(one)) one.back(); return !is(one); }); };
  const chat = {
    reset(messages) {                            // all there is, after every new connection
      log = [...messages, ...log.filter((one) => one.note)].sort((a, b) => a.id - b.id);
      arrived((one) => one.there || messages.some((message) => message.key === one.key));
      draw();
      again();
    },
    redraw() { drawn += 1; draw(); },            // after a change in who may do what
    add(message) {                               // says whether it is news
      arrived((one) => one.key === message.key);
      const isNew = !log.some((one) => one.id === message.id);
      if (isNew) {
        const late = message.id < last();
        log.push(message);
        if (late) log.sort((a, b) => a.id - b.id);
        while (log.length > KEPT) log.shift();
      }
      draw();
      if (isNew && !following) parts.newer.hidden = false;
      return isNew;
    },
    remove(ids) {
      log = log.filter((one) => one.note || ids.indexOf(one.id) < 0);
      draw();
    },
    // Only on this screen. Gives a function that takes it away again.
    note(words, button, kind) {
      const one = { id: last() + 0.001, note: el("li.note" + (kind ? "." + kind : ""), {}, words + " ", button) };
      log.push(one);
      draw();
      if (!following) parts.newer.hidden = false;
      return () => { log = log.filter((other) => other !== one); draw(); };
    },
    shown() { if (following) toEnd(); },
  };
  return chat;
}
