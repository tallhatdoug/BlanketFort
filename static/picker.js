// Choosing what to get out of a torrent, before anything is downloaded.

import { bytes, el } from "/static/common.js";

const FOLD_FROM = 40;        // with more videos than this, seasons start folded

const videos = (n) => (n === 1 ? "1 video" : n + " videos");
const total = (rows) => rows.reduce((sum, row) => sum + row.file.size, 0);

// Disk space it takes at most: every playable copy, and the originals of the two that are being
// made playable. disk.py does the same sum.
export function need(files) {
  const sizes = files.map((file) => file.size).sort((a, b) => b - a);
  return files.reduce((sum, file) => sum + Math.max(file.size, file.kept), 0) + (sizes[0] || 0) + (sizes[1] || 0);
}

// `files` is [{n, label, group, size, kept, extra}]. `send` is given the numbers of the chosen
// ones. Tell `fits` how many bytes are left on the disk.
export function createPicker(files, send) {
  let left = Infinity;
  const rows = files.map((file) => {
    const box = el("input", { type: "checkbox", checked: !file.extra, onchange: update });
    return { file, box, node: el("li", {}, el("label", {}, box, el("span.what", {}, file.label),
      el("span.size", {}, bytes(file.size)))) };
  });
  const names = files.map((file) => file.group).filter((name, n, all) => all.indexOf(name) === n);
  const groups = names.map((name) => {
    const inside = rows.filter((row) => row.file.group === name);
    const list = el("ul", {}, ...inside.map((row) => row.node));
    if (!name && inside.length === 1) return { inside, node: list };        // the film itself needs no heading
    const box = el("input", { type: "checkbox", onchange: () => {
      for (const row of inside) row.box.checked = box.checked;
      update();
    } });
    const count = el("span.size");
    const fold = el("button.also", { type: "button", onclick: () => show(list.hidden) });
    const show = (open) => {
      list.hidden = !open;
      fold.textContent = open ? "Hide" : "Show";
      fold.setAttribute("aria-expanded", String(open));
      fold.setAttribute("aria-label", fold.textContent + " " + (name || "all videos"));
    };
    show(names.length === 1 || files.length <= FOLD_FROM);
    return { inside, box, count, node: el("section", {}, el("div.group", {},
      el("label", {}, box, el("b.what", {}, name || (names.length === 1 ? "All" : "Videos")), count),
      files.length > FOLD_FROM && names.length > 1 && fold), list) };
  });
  const tick = (wanted) => () => { for (const row of rows) row.box.checked = wanted; update(); };
  const quick = groups.length > 2 && el("div", {},
    el("button.also", { type: "button", onclick: tick(true) }, "All"),
    el("button.also", { type: "button", onclick: tick(false) }, "None"));
  const go = el("button.do", { type: "submit" });
  const trouble = el("p", { role: "status" });

  function update() {
    const picked = rows.filter((row) => row.box.checked);
    for (const group of groups) {
      if (!group.box) continue;
      const some = group.inside.filter((row) => row.box.checked);
      group.box.checked = some.length === group.inside.length;
      group.box.indeterminate = some.length > 0 && some.length < group.inside.length;
      group.count.textContent = some.length + " of " + group.inside.length + (some.length ? ", " + bytes(total(some)) : "");
    }
    const wanted = need(picked.map((row) => row.file));
    go.textContent = picked.length ? "Download " + videos(picked.length) + ", " + bytes(total(picked)) : "Download";
    go.disabled = !picked.length || wanted > left;
    const words = wanted <= left ? "" : "That is too much for this server. It needs " + bytes(wanted) +
      " while it is made playable, and " + bytes(left) + " is left.";
    if (trouble.textContent !== words) trouble.textContent = words;
  }
  update();
  const node = el("form.picker", { onsubmit: (event) => {
    event.preventDefault();
    send(rows.filter((row) => row.box.checked).map((row) => row.file.n));
  } }, quick, ...groups.map((group) => group.node), el("div.total", {}, go, trouble));
  return { node, fits(bytesLeft) { left = bytesLeft; update(); } };
}
