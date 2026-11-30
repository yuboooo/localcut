// localcut — review app. No build step, no dependencies.
// Security: every piece of project data is inserted as text (textContent / element properties). Never innerHTML.
//
// The screen shows one film at a time: versions (chips) → player → the story (one card per shot, drag to
// reorder, drag to the bin to remove) → ONE next action → notes for the agent. Mechanical steps (render,
// check, export) run here as background jobs; creative changes go to the agent as notes.

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2), v);
    else if (k.startsWith("data-") || k.startsWith("aria-") || k === "role" || k === "title" || k === "draggable") el.setAttribute(k, String(v));
    else el[k] = v;
  }
  for (const c of children.flat()) if (c != null && c !== false) el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  return el;
}

const tc = (t) => {
  if (t == null || Number.isNaN(t)) return "–";
  const m = Math.floor(t / 60), s = Math.floor(t - m * 60);
  return `${m}:${String(s).padStart(2, "0")}`;
};
const secs = (d) => (d < 10 ? `${d.toFixed(1)} s` : `${Math.round(d)} s`);
const plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;
const imgUrl = (rel) => `/media/image/${rel.split("/").map(encodeURIComponent).join("/")}`;

async function api(path, opts = {}) {
  const res = await fetch(path, {
    ...opts,
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  if (!res.ok) {
    let msg = await res.text();
    try { msg = JSON.parse(msg).detail || msg; } catch { /* plain text */ }
    throw new Error(msg || `${res.status}`);
  }
  return res.status === 204 ? null : res.json();
}

function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(toast._id);
  toast._id = setTimeout(() => t.classList.remove("show"), 2600);
}

async function copyText(text) {
  try { await navigator.clipboard.writeText(text); toast("Copied — paste it to your agent"); }
  catch { toast("Copy failed — select the text and copy it"); }
}
const agentPrompt = (text) => h("div", { class: "prompt" }, h("code", {}, text),
  h("button", { type: "button", class: "ghost", onclick: () => copyText(text) }, "Copy"));

const state = {
  project: null, cut: null, render: "", edl: null, order: [], feedback: [], job: null, lastJob: null,
  current: -1, drag: null,
};
const player = () => $("#player");
const renderInfo = () => state.project?.renders.find((r) => r.name === state.render) || null;
const cutsWithRenders = () => {
  const names = new Set([...(state.project?.cuts || []), ...(state.project?.renders || []).map((r) => r.cut)]);
  return [...names];
};
const rendersOf = (cut) => (state.project?.renders || []).filter((r) => r.cut === cut).sort((a, b) => a.nomusic - b.nomusic || b.version - a.version);
const segById = (i) => state.edl?.segments[i];
const openNotes = () => state.feedback.filter((f) => f.status === "open" && (!f.render || f.render === state.render));

// ------------------------------------------------------------------ versions
function versionLabel(r) {
  return `${r.mode === "final" ? "Final" : "Draft"} ${r.version}${r.nomusic ? " · no music" : ""}`;
}

function renderVersions() {
  const nav = $("#versions");
  const cuts = cutsWithRenders();
  const parts = [];
  if (cuts.length > 1) {
    parts.push(h("div", { class: "cuts", role: "tablist", "aria-label": "Version of the film" },
      ...cuts.map((c) => h("button", { type: "button", role: "tab", "aria-selected": String(c === state.cut),
        onclick: () => selectCut(c) }, c))));
  }
  const list = rendersOf(state.cut);
  parts.push(h("div", { class: "chips" }, ...list.map((r) => h("button", {
    type: "button",
    class: `chip ${r.mode}${r.name === state.render ? " on" : ""}${r.outdated ? " old" : ""}${r.delivered ? " star" : ""}`,
    title: `${r.name}${r.outdated ? " — older version: the story changed since" : ""}${r.delivered ? " — exported" : ""}`,
    onclick: () => selectRender(r.name),
  }, r.delivered ? "★ " : "", versionLabel(r))),
  list.length ? null : h("span", { class: "muted small" }, "No videos yet")));
  nav.replaceChildren(...parts);
}

async function selectCut(cut) {
  state.cut = cut;
  history.replaceState(null, "", `#${encodeURIComponent(cut)}`);
  const list = rendersOf(cut);
  const pick = list.find((r) => !r.outdated && !r.nomusic) || list[0];
  await selectRender(pick ? pick.name : "");
}

async function selectRender(name) {
  state.render = name;
  const v = player();
  v.hidden = !name;
  $("#empty").hidden = !!name;
  if (name) v.src = `/media/render/${encodeURIComponent(name)}`;
  else { v.removeAttribute("src"); $("#empty").textContent = "No video for this version yet."; }
  try {
    state.edl = await api(name ? `/api/edl?render=${encodeURIComponent(name)}` : `/api/edl`);
  } catch { state.edl = null; }
  state.order = (state.edl?.segments || []).map((s) => s.i);
  const r = renderInfo();
  if (r?.big) toast("Large 4K file — if it stutters, use “Open in QuickTime” below.");
  renderAll();
}

// ------------------------------------------------------------------ story strip
const dirty = () => {
  const n = state.edl?.segments.length || 0;
  return state.order.length !== n || state.order.some((v, k) => v !== k);
};
const canEdit = () => !!state.edl?.editable && !state.job?.running;

function renderStrip() {
  const strip = $("#strip");
  const notes = openNotes();
  strip.classList.toggle("editable", canEdit());
  $("#story-hint").textContent = !state.edl ? "" : canEdit()
    ? "Drag shots to change the order · drag one to the bin to remove it · click to jump to it"
    : state.edl.editable === false && state.render
      ? "This is an older version — open the newest one to rearrange shots."
      : "Click a shot to jump to it.";
  strip.replaceChildren(...state.order.map((i, pos) => {
    const s = segById(i);
    const n = notes.filter((f) => f.segment && f.segment.i === i).length;
    const moved = i !== pos;
    const card = h("li", {
      class: `shot${s.subs.length ? " talk" : ""}${i === state.current ? " now" : ""}${moved ? " moved" : ""}`,
      draggable: canEdit(), "data-i": i, tabIndex: 0,
      title: `${s.label || s.source} · ${secs(s.dur)}${s.subs.length ? " · dialogue" : ""}`,
      onclick: () => seek(s.t + 0.01),
      onkeydown: (e) => {
        if (e.key === "Enter") seek(s.t + 0.01);
        if (canEdit() && (e.key === "Delete" || e.key === "Backspace")) { e.preventDefault(); removeShot(i); }
        if (canEdit() && e.altKey && (e.key === "ArrowLeft" || e.key === "ArrowRight")) { e.preventDefault(); nudge(i, e.key === "ArrowLeft" ? -1 : 1); }
      },
    },
    s.thumb ? h("img", { src: imgUrl(s.thumb), alt: "", loading: "lazy", draggable: false }) : h("div", { class: "noimg" }, s.source),
    h("div", { class: "cap" }, h("span", { class: "lbl" }, s.label || s.source), h("span", { class: "dur" }, secs(s.dur))),
    h("div", { class: "badges" }, s.speed !== 1 ? h("span", {}, `${s.speed}×`) : null, s.subs.length ? h("span", { title: "dialogue" }, "💬") : null,
      n ? h("span", { class: "note-badge" }, `✎ ${n}`) : null),
    canEdit() ? h("button", { type: "button", class: "x", title: "Remove this shot", "aria-label": "Remove this shot",
      onclick: (e) => { e.stopPropagation(); removeShot(i); } }, "×") : null);
    card.addEventListener("dragstart", (e) => onDragStart(e, i));
    card.addEventListener("dragend", onDragEnd);
    return card;
  }));
  renderDots();
}

function removeShot(i) {
  if (state.order.length <= 1) return toast("A film needs at least one shot");
  state.order = state.order.filter((x) => x !== i);
  renderStrip(); renderAction();
}
function nudge(i, d) {
  const p = state.order.indexOf(i), q = p + d;
  if (q < 0 || q >= state.order.length) return;
  [state.order[p], state.order[q]] = [state.order[q], state.order[p]];
  renderStrip(); renderAction();
  $(`.shot[data-i="${i}"]`)?.focus();
}

function onDragStart(e, i) {
  if (!canEdit()) return e.preventDefault();
  state.drag = i;
  e.dataTransfer.effectAllowed = "move";
  e.dataTransfer.setData("text/plain", String(i));
  $("#bin").hidden = false;
  requestAnimationFrame(() => e.target.classList.add("dragging"));
}
function onDragEnd() {
  state.drag = null;
  $("#bin").hidden = true;
  $("#bin").classList.remove("over");
  $$(".shot").forEach((c) => c.classList.remove("dragging", "before", "after"));
}
function dropTarget(e) {
  const cards = $$(".shot").filter((c) => Number(c.dataset.i) !== state.drag);
  let best = null;
  for (const c of cards) {
    const r = c.getBoundingClientRect();
    if (e.clientY < r.top - 40 || e.clientY > r.bottom + 40) continue;
    const mid = r.left + r.width / 2;
    const d = Math.abs(e.clientX - mid);
    if (!best || d < best.d) best = { c, d, after: e.clientX > mid };
  }
  return best;
}
function setupDnD() {
  const strip = $("#strip");
  strip.addEventListener("dragover", (e) => {
    if (state.drag == null) return;
    e.preventDefault();
    $$(".shot").forEach((c) => c.classList.remove("before", "after"));
    const t = dropTarget(e);
    if (t) t.c.classList.add(t.after ? "after" : "before");
  });
  strip.addEventListener("drop", (e) => {
    if (state.drag == null) return;
    e.preventDefault();
    const t = dropTarget(e);
    if (!t) return;
    const target = Number(t.c.dataset.i);
    const rest = state.order.filter((x) => x !== state.drag);
    rest.splice(rest.indexOf(target) + (t.after ? 1 : 0), 0, state.drag);
    state.order = rest;
    onDragEnd(); renderStrip(); renderAction();
  });
  const bin = $("#bin");
  bin.addEventListener("dragover", (e) => { if (state.drag != null) { e.preventDefault(); bin.classList.add("over"); } });
  bin.addEventListener("dragleave", () => bin.classList.remove("over"));
  bin.addEventListener("drop", (e) => {
    e.preventDefault();
    const i = state.drag;
    onDragEnd();
    if (i != null) removeShot(i);
  });
}

async function saveStory() {
  try {
    await api("/api/cut/reorder", { method: "POST", body: { cut: state.edl.cut, order: state.order, expect: state.edl.segments.length } });
    await startJob("draft");
  } catch (e) { toast(e.message); }
}

// ------------------------------------------------------------------ playback
function seek(t) { const v = player(); v.currentTime = Math.max(0, t); v.play().catch(() => {}); }

function onTime() {
  const t = player().currentTime;
  const total = state.edl?.total || player().duration || 1;
  $("#progress-fill").style.setProperty("--p", `${Math.min(100, (t / total) * 100)}%`);
  const segs = state.edl?.segments || [];
  let cur = -1;
  for (const s of segs) if (t >= s.t && t < s.t + s.dur) { cur = s.i; break; }
  if (cur !== state.current) {
    state.current = cur;
    $$(".shot").forEach((c) => c.classList.toggle("now", Number(c.dataset.i) === cur));
    const el = $(`.shot[data-i="${cur}"]`);
    if (el && !state.drag) el.scrollIntoView({ block: "nearest", inline: "nearest", behavior: "smooth" });
  }
  $("#note-tc").textContent = tc(t);
}

function renderDots() {
  const total = state.edl?.total || player().duration || 1;
  $("#dots").replaceChildren(...openNotes().map((f) => {
    const d = h("button", { type: "button", class: "dot", title: `${tc(f.t)} — ${f.text}`, onclick: () => seek(f.t) });
    d.style.setProperty("--x", `${(f.t / total) * 100}%`);
    return d;
  }));
}

function setupPlayer() {
  const v = player();
  v.addEventListener("timeupdate", onTime);
  v.addEventListener("seeked", onTime);
  $("#progress").addEventListener("click", (e) => {
    if (e.target.classList.contains("dot")) return;
    const r = e.currentTarget.getBoundingClientRect();
    seek(((e.clientX - r.left) / r.width) * (state.edl?.total || v.duration || 0));
  });
  document.addEventListener("keydown", (e) => {
    if (e.target.matches("input, textarea, select") || document.querySelector("dialog[open]")) return;
    if (e.key === " ") { e.preventDefault(); v.paused ? v.play() : v.pause(); }
    else if (e.key === "ArrowLeft" && !e.altKey) { e.preventDefault(); seek(v.currentTime - 2); }
    else if (e.key === "ArrowRight" && !e.altKey) { e.preventDefault(); seek(v.currentTime + 2); }
    else if (e.key.toLowerCase() === "c" || e.key.toLowerCase() === "n") { e.preventDefault(); openNoteForm(); }
  });
}

// ------------------------------------------------------------------ notes
function openNoteForm() {
  if (!state.render) return;
  player().pause();
  $("#note-form").hidden = false;
  $("#note-tc").textContent = tc(player().currentTime);
  $("#note-text").focus();
}
function setupNotes() {
  $("#note-cancel").addEventListener("click", () => { $("#note-form").hidden = true; $("#note-text").value = ""; });
  $("#note-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = $("#note-text").value.trim();
    if (!text) return;
    try {
      const item = await api("/api/feedback", { method: "POST", body: { t: player().currentTime, text, render: state.render } });
      state.feedback.push(item);
      $("#note-text").value = "";
      $("#note-form").hidden = true;
      renderAll();
      toast("Note saved");
    } catch (err) { toast(err.message); }
  });
}
async function setNote(id, status) {
  const it = await api(`/api/feedback/${id}`, { method: "PATCH", body: { status } });
  state.feedback = state.feedback.map((f) => (f.id === id ? it : f));
  renderAll();
}
function renderNotes() {
  const mine = state.feedback.filter((f) => !f.render || f.render === state.render).sort((a, b) => a.t - b.t);
  const open = mine.filter((f) => f.status === "open");
  const closed = mine.length - open.length;
  $("#note-list").replaceChildren(...[...open.map((f) => h("li", {},
    h("button", { type: "button", class: "tc", title: "Jump here", onclick: () => seek(f.t) }, tc(f.t)),
    h("span", { class: "txt" }, f.text),
    h("button", { type: "button", class: "ghost small", title: "Mark as done", onclick: () => setNote(f.id, "done") }, "Done"),
    h("button", { type: "button", class: "ghost small", title: "Delete this note", onclick: () => setNote(f.id, "wontfix") }, "×"))),
  closed ? h("li", { class: "muted small" }, `${plural(closed, "note")} done`) : null].filter(Boolean));
}

// ------------------------------------------------------------------ the one next action
function checkBadge(r) {
  if (!r.check) return h("span", { class: "badge" }, "not checked yet");
  const { fail, warn } = r.check;
  return h("button", { type: "button", class: `badge link ${fail ? "bad" : "good"}`, onclick: () => openCheck(r.name) },
    fail ? `⚠ ${plural(fail, "problem")} found` : `✓ checked${warn ? ` · ${warn} to listen to` : ""}`);
}

function renderAction() {
  const box = $("#action");
  const P = state.project;
  const dir = P?.edit_dir;
  const r = renderInfo();
  const line = (...k) => h("div", { class: "line" }, ...k);
  const btns = (...k) => h("div", { class: "btns" }, ...k.filter(Boolean));
  const btn = (label, onclick, cls = "") => h("button", { type: "button", class: cls, onclick }, label);
  const noteBtn = r ? btn("✎ Add a note", openNoteForm, "ghost") : null;
  let out;

  if (!P) {
    out = [line(h("b", {}, "Welcome."), " Pick a project at the top, or create one with “＋ New project”.")];
  } else if (state.job?.running) {
    const j = state.job;
    const what = { draft: "Making a new draft", final: "Making the final (full quality — often 10–30 min)", export: "Exporting", check: "Checking" }[j.kind] || "Working";
    out = [line(h("span", { class: "spin", "aria-hidden": "true" }), h("b", {}, what), h("span", { class: "muted" }, ` · step ${j.step} of ${j.steps.length}: ${j.steps[j.step - 1] || ""} · ${tc(j.elapsed)}`)),
      h("p", { class: "muted small" }, "You can close this page — it keeps going."),
      h("pre", { class: "log" }, (j.tail || []).slice(-3).join("\n"))];
  } else if (state.lastJob && state.lastJob.rc) {
    const j = state.lastJob;
    out = [line(h("b", { class: "bad" }, "That didn't work."), " Ask your agent to look at it:"),
      h("pre", { class: "log" }, (j.tail || []).slice(-6).join("\n")),
      agentPrompt(`The ${j.kind} step failed in the localcut review app for ${dir} — please check work/job.log and fix it`),
      btns(btn("Dismiss", () => { state.lastJob = null; renderAction(); }, "ghost"))];
  } else if (!P.renders.length && !P.has_edl) {
    out = [line(h("b", {}, "Nothing planned yet."), " Tell your agent what film you want, for example:"),
      agentPrompt(`Plan a 2-minute video from the localcut project in ${dir}`)];
  } else if (!r) {
    out = [line(h("b", {}, "No video for this version yet.")), btns(btn("▶ Make a draft", () => startJob("draft"), "primary"))];
  } else if (dirty()) {
    const n = state.edl.segments.length, removed = n - state.order.length;
    const moved = state.order.filter((v, k) => v !== k).length;
    out = [line(h("b", {}, "You changed the story"), h("span", { class: "muted" },
      ` · ${[moved && plural(moved, "shot") + " moved", removed && plural(removed, "shot") + " removed"].filter(Boolean).join(", ")}`)),
      btns(btn("Save & make a new draft", saveStory, "primary"),
        btn("Undo", () => { state.order = state.edl.segments.map((s) => s.i); renderStrip(); renderAction(); }, "ghost"))];
  } else if (r.outdated) {
    const newest = rendersOf(r.cut).find((x) => !x.outdated);
    out = [line(h("b", {}, `${versionLabel(r)} is an older version.`), h("span", { class: "muted" }, " The story has changed since.")),
      btns(newest ? btn(`Watch the newest (${versionLabel(newest)})`, () => selectRender(newest.name), "primary") : btn("▶ Make a new draft", () => startJob("draft"), "primary"), noteBtn)];
  } else if (openNotes().length) {
    const n = openNotes().length;
    out = [line(h("b", {}, `${plural(n, "note")} for your agent.`), h("span", { class: "muted" }, " It makes the changes and a new draft.")),
      agentPrompt(`Apply my review notes in ${dir}`), btns(noteBtn)];
  } else if (r.delivered) {
    out = [line(h("b", {}, `★ ${versionLabel(r)} is exported`), h("span", { class: "muted" }, " — this is your finished video.")),
      btns(btn("Show in Finder", () => reveal(r.name, true), "primary"), btn("Open in QuickTime", () => openQT(r.name), "ghost"))];
  } else if (r.mode === "draft") {
    out = [line(h("b", {}, versionLabel(r)), h("span", { class: "muted" }, ` · ${tc(state.edl?.total)} · `), checkBadge(r)),
      h("p", { class: "muted small" }, "Watch it. Something to change? Pause and add a note, or drag shots in the strip above."),
      btns(btn("👍 Looks good — make the final", () => startJob("final", r.name), "primary"), noteBtn)];
  } else if (r.check?.fail) {
    out = [line(h("b", {}, versionLabel(r)), " · ", checkBadge(r)),
      agentPrompt(`Fix the problems localcut found in ${r.name} (${dir})`), btns(noteBtn)];
  } else if (!r.check) {
    out = [line(h("b", {}, versionLabel(r)), " · ", checkBadge(r)),
      btns(btn("Check it", () => startJob("check", r.name), "primary"), noteBtn)];
  } else {
    out = [line(h("b", {}, versionLabel(r)), h("span", { class: "muted" }, ` · ${r.height >= 2160 ? "4K" : (r.height || "") + "p"} · `), checkBadge(r)),
      h("p", { class: "muted small" }, "Happy with it? Export puts it in the exports folder with a DaVinci Resolve timeline."),
      btns(btn("✓ Approve & export", () => startJob("export", r.name), "primary"), btn("Open in QuickTime", () => openQT(r.name), "ghost"), noteBtn)];
  }
  box.replaceChildren(...out);
}

// ------------------------------------------------------------------ jobs
let jobTimer = null;
async function startJob(action, render = "") {
  try {
    state.lastJob = null;
    state.job = await api("/api/job", { method: "POST", body: { action, cut: state.cut, render } });
    renderAll();
    pollJob();
  } catch (e) { toast(e.message); }
}
function pollJob() {
  clearInterval(jobTimer);
  jobTimer = setInterval(async () => {
    const j = await api("/api/job").catch(() => null);
    if (!j) return;
    state.job = j;
    if (!j.running) {
      clearInterval(jobTimer);
      state.lastJob = j;
      state.job = null;
      await reloadProject();
      if (j.rc === 0) {
        state.lastJob = null;
        toast({ draft: "New draft ready", final: "Final ready", export: "Exported", check: "Checked" }[j.kind] || "Done");
        const newest = rendersOf(state.cut)[0];
        if (j.kind !== "export" && newest) await selectRender(newest.name);
      }
    }
    renderAction();
  }, 2000);
}
async function reloadProject() {
  state.project = await api("/api/project");
  state.feedback = await api("/api/feedback");
  renderVersions();
  renderAction();
}

// ------------------------------------------------------------------ small actions
const reveal = (name) => api("/api/reveal", { method: "POST", body: { name } }).catch((e) => toast(e.message));
const openQT = (name) => api("/api/open-render", { method: "POST", body: { name } }).then(() => toast("Opening in QuickTime…")).catch((e) => toast(e.message));

async function openCheck(name) {
  const data = await api(`/api/verify/${encodeURIComponent(name)}`);
  $("#report").replaceChildren(...(data.report || []).map((r) => h("li", { class: `lvl-${r.level.toLowerCase()}` },
    h("span", { class: "lvl" }, { OK: "✓", WARN: "listen", FAIL: "problem", INFO: "i" }[r.level] || r.level), h("span", {}, r.text))));
  $("#check-images").replaceChildren(...data.images.map(imgCard));
  $("#check-dlg").showModal();
}
function imgCard(rel) {
  const src = imgUrl(rel);
  return h("figure", { class: "card" },
    h("img", { src, alt: rel, loading: "lazy", onclick: () => { $("#lightbox-img").src = src; $("#lightbox").showModal(); } }),
    h("figcaption", { class: "muted small" }, rel.split("/").pop()));
}

// ------------------------------------------------------------------ footage & settings
let footageLoaded = false;
async function loadFootage() {
  if (footageLoaded) return;
  footageLoaded = true;
  const { sheets } = await api("/api/scenes");
  const cards = sheets.map((s) => { const c = imgCard(s); c.dataset.name = s.toLowerCase(); return c; });
  $("#footage").replaceChildren(...(cards.length ? cards : [h("p", { class: "muted" }, "No footage scanned yet.")]));
  $("#footage-filter").oninput = (e) => { const q = e.target.value.toLowerCase(); cards.forEach((c) => (c.hidden = !c.dataset.name.includes(q))); };
}
async function loadSettings() {
  const data = await api("/api/settings");
  $("#settings-paths").textContent = `Your settings: ${data.paths.user_area}   ·   This project: ${data.paths.project}`;
  const fmt = (v) => (typeof v === "string" ? v : JSON.stringify(v));
  const rows = data.rows.map((r) => h("tr", { "data-k": r.key.toLowerCase() },
    h("td", { class: "mono" }, r.key), h("td", { class: "mono value", title: fmt(r.value) }, fmt(r.value)),
    h("td", {}, h("span", { class: `layer ${r.layer.split(" ")[0]}` }, r.layer))));
  $("#settings tbody").replaceChildren(...rows);
  $("#settings-filter").oninput = (e) => { const q = e.target.value.toLowerCase(); rows.forEach((tr) => (tr.hidden = !tr.dataset.k.includes(q))); };
  $("#prefs").textContent = data.preferences || "(empty)";
  $("#proj-notes").textContent = data.project_notes || "(empty)";
}
function setupDialogs() {
  $("#footage-btn").addEventListener("click", () => { player().pause(); $("#footage-dlg").showModal(); loadFootage(); });
  $("#settings-btn").addEventListener("click", () => { player().pause(); $("#settings-dlg").showModal(); loadSettings(); });
  $("#ingest-btn").addEventListener("click", () => {
    $("#ingest-btn").disabled = true;
    startIngest($("#ingest-log"), (st) => { $("#ingest-btn").disabled = false; toast(st.rc === 0 ? "Footage scanned" : `Scan failed (exit ${st.rc})`); footageLoaded = false; loadFootage(); });
  });
}

// ------------------------------------------------------------------ projects
async function loadProjects() {
  const { current, projects } = await api("/api/projects");
  const sel = $("#project-select");
  const opts = projects.filter((p) => p.exists).map((p) => h("option", { value: p.edit_dir, title: p.edit_dir }, p.name));
  if (!current) opts.unshift(h("option", { value: "" }, "— choose a project —"));
  sel.replaceChildren(...opts);
  sel.value = current || "";
  sel.onchange = async () => {
    if (!sel.value) return;
    await api("/api/projects/select", { method: "POST", body: { edit_dir: sel.value } });
    location.reload();
  };
  return current;
}

let pollTimer = null;
function pollIngest(logEl, onDone) {
  clearInterval(pollTimer);
  logEl.hidden = false;
  const tick = async () => {
    const st = await api("/api/ingest");
    logEl.textContent = (st.tail || []).join("\n") || "starting…";
    if (!st.running) { clearInterval(pollTimer); onDone(st); }
  };
  tick();
  pollTimer = setInterval(tick, 2000);
}
async function startIngest(logEl, onDone) {
  try { await api("/api/ingest", { method: "POST" }); }
  catch (e) { if (!String(e.message).includes("already running")) { toast(e.message); return; } }
  pollIngest(logEl, onDone);
}

let folderTimer = null;
async function checkFolder() {
  const path = $("#np-path").value.trim();
  const st = $("#np-status"), btn = $("#np-create");
  if (!path) { st.textContent = ""; st.className = "folder-status"; btn.disabled = true; return; }
  const info = await api(`/api/folder-info?path=${encodeURIComponent(path)}`);
  st.textContent = info.ok ? (info.is_project ? `✓ ${plural(info.videos, "video")} — already a project; “Create” opens it.` : `✓ ${plural(info.videos, "video")} found`) : info.problem;
  st.className = `folder-status ${info.ok ? "ok" : "bad"}`;
  btn.disabled = !info.ok;
}
async function loadSuggestions() {
  const list = $("#np-suggest");
  const items = await api("/api/folder-suggestions");
  if (!items.length) { list.replaceChildren(h("li", { class: "muted small" }, "No folders with videos found.")); return; }
  list.replaceChildren(...items.map((f) => h("li", {},
    h("button", { type: "button", class: "suggestion", onclick: () => { $("#np-path").value = f.path; checkFolder(); } },
      h("span", { class: "mono" }, f.display), h("span", { class: "muted small" }, `${plural(f.videos, "video")}${f.is_project ? " · already a project" : ""}`)))));
}
function setupNewProject() {
  const dlg = $("#new-project");
  $("#np-choose").addEventListener("click", async () => {
    $("#np-choose").disabled = true;
    try { const r = await api("/api/pick-folder", { method: "POST" }); if (!r.cancelled) { $("#np-path").value = r.path; await checkFolder(); } }
    catch (e) { toast(e.message); } finally { $("#np-choose").disabled = false; }
  });
  $("#np-path").addEventListener("input", () => { clearTimeout(folderTimer); folderTimer = setTimeout(checkFolder, 350); });
  $("#new-project-btn").addEventListener("click", async () => {
    $("#np-form").hidden = false; $("#np-ingest").hidden = true; $("#np-error").textContent = "";
    const styles = await api("/api/styles");
    $("#np-style").replaceChildren(h("option", { value: "" }, "(none — decide later)"), ...styles.map((x) => h("option", { value: x.name }, x.name)));
    $("#np-path").value = "";
    checkFolder();
    dlg.showModal();
    loadSuggestions().catch(() => {});
  });
  $("#np-cancel").addEventListener("click", () => dlg.close());
  $("#np-close").addEventListener("click", () => { dlg.close(); location.reload(); });
  $("#np-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("#np-error").textContent = "";
    $("#np-create").disabled = true;
    try {
      const folder = $("#np-path").value.trim();
      const r = await api("/api/projects/new", { method: "POST", body: { footage_dir: folder, style: $("#np-style").value } });
      $("#np-form").hidden = true; $("#np-ingest").hidden = false;
      $("#np-summary").textContent = `${plural(r.videos, "video")} found.`;
      $("#np-ingest-btn").onclick = () => {
        $("#np-ingest-btn").disabled = true;
        startIngest($("#np-log"), (st) => {
          const next = $("#np-next");
          next.hidden = false;
          next.replaceChildren(st.rc === 0
            ? h("div", {}, h("p", {}, "Done. Now tell your agent what you want, for example:"), agentPrompt(`Plan a 2-minute vlog from the localcut project in ${folder}`))
            : h("p", { class: "error" }, `That didn't work (exit ${st.rc}). See the log above.`));
        });
      };
    } catch (err) { $("#np-error").textContent = err.message; }
    finally { $("#np-create").disabled = false; }
  });
}

// ------------------------------------------------------------------ boot
function renderAll() { renderVersions(); renderStrip(); renderNotes(); renderAction(); }

async function boot() {
  setupPlayer(); setupDnD(); setupNotes(); setupDialogs(); setupNewProject();
  try {
    const current = await loadProjects();
    if (!current) { renderAction(); $("#main").classList.add("blank"); return; }
    state.project = await api("/api/project");
    state.feedback = await api("/api/feedback");
    const j = await api("/api/job");
    if (j.running) { state.job = j; pollJob(); }
    // open the film the user last worked on: the cut of the newest render, else the first cut
    const newest = [...state.project.renders].sort((a, b) => b.mtime - a.mtime)[0];
    const wanted = decodeURIComponent(location.hash.slice(1));
    state.cut = cutsWithRenders().includes(wanted) ? wanted : (newest?.cut || cutsWithRenders()[0] || "main");
    await selectCut(state.cut);
  } catch (err) {
    toast(`Could not load the project: ${err.message}`);
  }
}

boot();
