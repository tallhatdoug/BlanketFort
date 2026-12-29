// Shared helpers. Written in 2018-era JavaScript so browsers built into older TVs can run it.

export async function api(method, path, body) {
  const options = { method, credentials: "same-origin", headers: {} };
  if (body instanceof Blob) {
    options.headers["Content-Type"] = "application/x-bittorrent";
    options.body = body;
  } else if (method !== "GET") {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body || {});
  }
  let response, data = {};
  try {
    response = await fetch(path, options);
  } catch (offline) {
    throw new Error("The server did not answer. Check your connection and try again.");
  }
  try { data = await response.json(); } catch (notJson) { /* nginx error pages are not JSON */ }
  if (!response.ok) {
    const problem = new Error(data.error || (response.status === 429
      ? "Too many tries at once. Wait a moment."
      : "The server had a problem (" + response.status + "). Try again."));
    problem.status = response.status;
    throw problem;
  }
  return data;
}

// el("button.do", {onclick: f}, "Play") builds elements without ever parsing HTML text.
export function el(kind, props, ...children) {
  const parts = kind.split(".");
  const node = document.createElement(parts[0]);
  if (parts.length > 1) node.className = parts.slice(1).join(" ");
  for (const name of Object.keys(props || {})) {
    if (name in node && !name.startsWith("aria-")) node[name] = props[name];
    else node.setAttribute(name, props[name]);
  }
  for (const child of children) {
    if (child !== null && child !== undefined && child !== false) node.append(child);
  }
  return node;
}

export function fill(parent, ...children) {
  while (parent.firstChild) parent.removeChild(parent.firstChild);
  for (const child of children) if (child) parent.append(child);
}

// Brings a list on the page in line with `rows`: [{key, looks, build, update}]. Only a row that
// looks different is built again, so nothing vanishes under a finger or while someone types.
const kept = new WeakMap();
export function keep(list, rows) {
  const before = kept.get(list) || new Map();
  const now = new Map();
  rows.forEach((row, place) => {
    let entry = before.get(row.key);
    if (!entry || entry.looks !== row.looks) entry = { looks: row.looks, node: row.build() };
    if (row.update) row.update(entry.node);
    now.set(row.key, entry);
    if (list.children[place] !== entry.node) list.insertBefore(entry.node, list.children[place] || null);
  });
  while (list.children.length > rows.length) list.lastChild.remove();
  kept.set(list, now);
}

export const memory = {          // private browsing may refuse storage, which only costs some retyping
  get(key) { try { return localStorage.getItem("blanketfort-" + key) || ""; } catch (refused) { return ""; } },
  set(key, value) {
    try {
      if (value) localStorage.setItem("blanketfort-" + key, value); else localStorage.removeItem("blanketfort-" + key);
    } catch (refused) { /* fine */ }
  },
};

export const roleName = { host: "Host", cohost: "Co-host", mod: "Moderator", viewer: "Guest" };

export function put(node, words) { if (node.textContent !== words) node.textContent = words; }

export function runtime(seconds) {              // 2:01 on the board means two hours and a minute
  const minutes = Math.max(1, Math.round(seconds / 60));
  return Math.floor(minutes / 60) + ":" + String(minutes % 60).padStart(2, "0");
}

export function clockTime(seconds) {            // 1:02:03 while watching
  const s = Math.max(0, Math.floor(seconds));
  const tail = String(Math.floor(s / 60) % 60).padStart(2, "0") + ":" + String(s % 60).padStart(2, "0");
  return Math.floor(s / 3600) + ":" + tail;
}

export function bytes(n) {
  if (n >= 1e9) return (n / 1e9).toFixed(1) + " GB";
  if (n >= 1e6) return Math.round(n / 1e6) + " MB";
  return Math.max(1, Math.round(n / 1e3)) + " KB";
}

export const trackName = (track) => track.label || "Subtitles " + (track.n + 1);

// Copies text, or shows it ready to copy by hand if the browser refuses.
export async function copy(button, text) {
  const before = button.dataset.label || button.textContent;
  button.dataset.label = before;
  try {
    await navigator.clipboard.writeText(text);
    button.textContent = "Copied";
    setTimeout(() => { button.textContent = before; }, 2500);
  } catch (refused) {
    const next = button.parentNode.querySelector(".copy");
    if (next) next.remove();
    const field = el("input", { type: "text", value: text, readOnly: true, "aria-label": "Link to copy" });
    button.parentNode.append(el("div.copy", {}, field));
    field.select();
  }
}

// A destructive button asks once more, in place, before it acts.
export function sure(button, question, action) {
  let before = "";
  let armed = 0;
  button.onclick = () => {
    if (!armed) {
      before = button.textContent;
      button.textContent = question;
      armed = setTimeout(() => { armed = 0; button.textContent = before; }, 4000);
      return;
    }
    clearTimeout(armed);
    armed = 0;
    button.textContent = before;
    action();
  };
  return button;
}

export function addTracks(video, media, subs) {
  for (const old of Array.from(video.querySelectorAll("track"))) old.remove();
  for (const sub of subs || []) {
    video.append(el("track", { kind: "subtitles", label: trackName(sub), srclang: sub.lang || "und",
      src: "/media/" + media + "/sub-" + sub.n + ".vtt" }));
  }
}
