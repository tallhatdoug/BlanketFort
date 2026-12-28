// The conversation beside the film. Messages are plain text: nothing in one can be clicked.

import { el, fill } from "/static/common.js";

const KEPT = 500;        // as many as the server keeps

export const roleName = { host: "Host", mod: "Moderator", viewer: "" };

// `parts` are the elements on the page. `send` posts a message. `actions` gives the buttons for
// looking after a message, or none for someone who may not.
export function createChat(parts, send, actions) {
  let log = [];
  let following = true;            // stay at the newest message until the reader scrolls up

  const atEnd = () => parts.lines.scrollHeight - parts.lines.scrollTop - parts.lines.clientHeight < 50;
  const toEnd = () => { parts.lines.scrollTop = parts.lines.scrollHeight; parts.newer.hidden = true; };

  function put(node) {
    parts.lines.append(node);
    while (parts.lines.children.length > KEPT) parts.lines.firstChild.remove();
    if (following) toEnd(); else parts.newer.hidden = false;
  }

  function lineOf(message) {
    const buttons = actions(message);
    const name = buttons.length
      ? el("button.by.tint-" + message.tint, { type: "button", onclick: (event) => unfold(event.target, message) }, message.name)
      : el("b.by.tint-" + message.tint, {}, message.name);
    const item = el("li", {}, name, roleName[message.role] && el("small", {}, roleName[message.role]),
      el("span", {}, message.said));
    item.dataset.id = message.id;
    return item;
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

  parts.form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const words = parts.words.value.trim();
    parts.unsent.hidden = true;
    if (!words) return;
    parts.words.value = "";
    try {
      await send(words);
      following = true;
      toEnd();
    } catch (problem) {
      if (!parts.words.value) parts.words.value = words;     // hand it back
      parts.unsent.textContent = problem.message;
      parts.unsent.hidden = false;
    }
  });

  const chat = {
    reset(messages) {
      log = messages;
      fill(parts.lines);
      if (!log.length) chat.note("Say hello. Everything here is deleted when the room closes.");
      for (const message of log) parts.lines.append(lineOf(message));
      if (following) toEnd();
    },
    redraw() { chat.reset(log); },               // after a change in who may do what
    add(message) {
      if (!log.length) fill(parts.lines);
      log.push(message);
      if (log.length > KEPT) log.shift();
      put(lineOf(message));
    },
    remove(ids) {
      log = log.filter((message) => ids.indexOf(message.id) < 0);
      for (const item of Array.from(parts.lines.children)) {
        if (ids.indexOf(Number(item.dataset.id)) >= 0) item.remove();
      }
    },
    note(words, button) {                        // only on this screen
      const item = el("li.note", {}, words + " ", button);
      put(item);
      return item;
    },
    shown() { if (following) toEnd(); },
  };
  return chat;
}
