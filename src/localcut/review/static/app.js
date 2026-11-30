// localcut review — no build step, no dependencies.
// Security: every piece of project data is inserted as text (textContent / element properties).
// Never use innerHTML here.

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

// Build an element. attrs: element props, or data-* / aria-* / role / title attributes. children: strings (text) or nodes.
function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2), v);
    else if (k.startsWith("data-") || k.startsWith("aria-") || k === "role" || k === "title") el.setAttribute(k, String(v));
    else el[k] = v;
  }
  for (const c of children.flat()) if (c != null) el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  return el;
}

// DJI_20250101120000_0042_D → 0042; other names unchanged
const shortSrc = (s) => (s.match(/^DJI_\d{14}_(\d{4})_D$/) || [null, s])[1];

const tc = (t) => {
  if (t == null || Number.isNaN(t)) return "–";
  const m = Math.floor(t / 60), s = t - m * 60;
  return `${m}:${s.toFixed(1).padStart(4, "0")}`;
};

async function api(path, opts = {}) {
  const res = await fetch(path, {
    ...opts,
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  if (!res.ok) throw new Error(`${res.status} ${await res.text()}`);
  return res.status === 204 ? null : res.json();
}

function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(toast._id);
  toast._id = setTimeout(() => t.classList.remove("show"), 2200);
}

const state = { project: null, edl: null, feedback: [], review: {}, render: "", current: -1 };
const player = () => $("#player");

// ------------------------------------------------------------------ tabs
const VIEWS = ["review", "verify", "footage", "settings"];
function showView(name) {
  if (!VIEWS.includes(name)) name = "review";
  $$(".tabs [role=tab]").forEach((x) => x.setAttribute("aria-selected", String(x.dataset.view === name)));
  $$(".view").forEach((v) => (v.hidden = v.id !== `view-${name}`));
  if (name !== "review") player().pause();
  if (name === "verify") loadVerify();
  if (name === "footage") loadFootage();
  if (name === "settings") loadSettings();
}
function setupTabs() {
  $$(".tabs [role=tab]").forEach((b) => b.addEventListener("click", () => { location.hash = b.dataset.view; }));
  window.addEventListener("hashchange", () => showView(location.hash.slice(1)));
  $$(".side-tabs [role=tab]").forEach((b) => b.addEventListener("click", () => {
    $$(".side-tabs [role=tab]").forEach((x) => x.setAttribute("aria-selected", String(x === b)));
    $("#side-sheet").hidden = b.dataset.side !== "sheet";
    $("#side-comments").hidden = b.dataset.side !== "comments";
  }));
}

// ------------------------------------------------------------------ review
const fmtSize = (b) => (b > 1e9 ? `${(b / 1e9).toFixed(1)} GB` : `${(b / 1e6).toFixed(0)} MB`);
const resLabel = (r) => (r.height ? `${r.height >= 2160 ? "4K" : r.height + "p"}${r.codec === "hevc" ? " HEVC" : ""}` : "");

function fillRenderSelect(sel, renders, preferred) {
  const label = (r) => [r.delivered ? `★ ${r.name}` : r.name, resLabel(r), fmtSize(r.size), r.delivered ? "in exports/" : "", r.outdated ? "outdated" : ""].filter(Boolean).join("  ·  ");
  const current = renders.filter((r) => r.outdated === false);
  const older = renders.filter((r) => r.outdated !== false);
  const groups = [];
  if (current.length) groups.push(h("optgroup", { label: "Current cut" }, ...current.map((r) => h("option", { value: r.name }, label(r)))));
  if (older.length) groups.push(h("optgroup", { label: "Older versions" }, ...older.map((r) => h("option", { value: r.name }, label(r)))));
  sel.replaceChildren(...groups);
  if (preferred && renders.some((r) => r.name === preferred)) sel.value = preferred;
}

function pickDefaultRender(renders) {
  const fresh = renders.filter((r) => r.outdated === false);
  const pick = (list) => [...list].sort((a, b) => b.mtime - a.mtime).find((r) => r.mode === "draft" && !r.big)
    || [...list].sort((a, b) => b.mtime - a.mtime).find((r) => !r.big) || list[0];
  return (pick(fresh) || pick(renders) || {}).name || "";
}

async function loadRender(name) {
  state.render = name;
  const r = state.project.renders.find((x) => x.name === name);
  const v = player();
  v.src = name ? `/media/render/${encodeURIComponent(name)}` : "";
  if (state.project.has_edl) {
    state.edl = await api(`/api/edl?render=${encodeURIComponent(name)}`);
    renderSheet();
    renderTimeline();
  }
  const note = $("#render-note");
  const bits = [];
  if (r?.outdated) bits.push(h("span", { class: "pill changes_requested" }, "outdated — made from an older cut"));
  else if (r?.outdated === null) bits.push(h("span", { class: "pill" }, "cut sheet may not match (older render)"));
  if (r?.big) bits.push(h("button", { type: "button", class: "ghost", title: "Large 4K / HEVC files can stutter in the browser",
    onclick: () => api("/api/open-render", { method: "POST", body: { name } }).then(() => toast("Opening in QuickTime…")).catch((e) => toast(e.message)) }, "Open in QuickTime ↗"));
  note.replaceChildren(...bits);
  renderComments();
  renderGates();
}

function renderTimeline() {
  const segs = state.edl?.segments || [];
  const total = state.edl?.total || 1;
  const bar = $("#tl-segments");
  bar.replaceChildren(...segs.map((s) => h("button", {
    class: `seg ${s.subs.length ? "dlg" : "broll"}${s.speed !== 1 ? " fast" : ""}`,
    style: "", title: `${s.i + 1}. ${s.label} (${tc(s.t)}, ${s.dur.toFixed(1)} s)`,
    "aria-label": `Segment ${s.i + 1}: ${s.label}`,
    onclick: () => seek(s.t + 0.01),
  })));
  // widths via CSS custom property (no inline style strings from data)
  $$(".seg", bar).forEach((el, i) => el.style.setProperty("--w", `${(segs[i].dur / total) * 100}%`));
  renderMarkers();
}

function renderMarkers() {
  const total = state.edl?.total || 1;
  const box = $("#tl-markers");
  const mine = state.feedback.filter((f) => !state.render || !f.render || f.render === state.render);
  box.replaceChildren(...mine.map((f) => {
    const m = h("button", { class: `marker ${f.status}`, title: `${tc(f.t)} — ${f.text}`, "aria-label": `Comment at ${tc(f.t)}`, onclick: () => seek(f.t) });
    m.style.setProperty("--x", `${(f.t / total) * 100}%`);
    return m;
  }));
}

function renderSheet() {
  const body = $("#sheet tbody");
  const segs = state.edl?.segments || [];
  body.replaceChildren(...segs.map((s) => {
    const subs = s.subs.map((x) => x.zh || x.en).filter(Boolean).join(" / ");
    const fx = [s.speed !== 1 ? `${s.speed}×` : "", s.hold ? `freeze ${s.hold.toFixed(1)}s` : "", s.fit === "blur" ? "vertical" : "", s.mute ? "muted" : ""].filter(Boolean).join(" · ");
    return h("tr", { "data-i": s.i, tabIndex: 0, onclick: () => seek(s.t + 0.01), onkeydown: (e) => { if (e.key === "Enter") seek(s.t + 0.01); } },
      h("td", { class: "num" }, String(s.i + 1)),
      h("td", { class: "mono" }, tc(s.t)),
      h("td", { class: "mono" }, `${s.dur.toFixed(1)}s`),
      h("td", {}, h("div", { class: "label" }, s.label), h("div", { class: "muted small", title: s.source }, `${shortSrc(s.source)} ${s.in.toFixed(1)}–${s.out.toFixed(1)}s${fx ? " · " + fx : ""}`)),
      h("td", { class: subs ? "" : "muted" }, subs || "—"),
    );
  }));
}

function segmentAt(t) {
  const segs = state.edl?.segments || [];
  for (let i = segs.length - 1; i >= 0; i--) if (t >= segs[i].t - 1e-3) return i;
  return -1;
}

function onTime() {
  const t = player().currentTime;
  const total = state.edl?.total || player().duration || 1;
  $("#tl-playhead").style.setProperty("--x", `${Math.min(100, (t / total) * 100)}%`);
  $("#comment-tc").textContent = tc(t);
  const i = segmentAt(t);
  if (i !== state.current) {
    state.current = i;
    $$("#sheet tbody tr").forEach((tr) => tr.classList.toggle("playing", Number(tr.dataset.i) === i));
    $$("#tl-segments .seg").forEach((el, k) => el.classList.toggle("playing", k === i));
    const row = $(`#sheet tbody tr[data-i="${i}"]`);
    if (row && !$("#side-sheet").hidden) row.scrollIntoView({ block: "nearest", behavior: "smooth" });
    const s = state.edl?.segments[i];
    $("#now-playing").textContent = s ? `${i + 1}. ${s.label}` : "";
  }
}

function seek(t) {
  const v = player();
  v.currentTime = Math.max(0, t);
  onTime();
}

function renderComments() {
  const list = $("#comments");
  const items = [...state.feedback].sort((a, b) => a.t - b.t)
    .filter((f) => !state.render || !f.render || f.render === state.render);
  $("#open-count").textContent = String(items.filter((f) => f.status === "open").length);
  renderNextStep();
  if (!items.length) { list.replaceChildren(h("li", { class: "muted empty" }, "No comments yet. Pause anywhere and press C.")); renderMarkers(); return; }
  list.replaceChildren(...items.map((f) => h("li", { class: `comment ${f.status}` },
    h("button", { class: "tc link", onclick: () => seek(f.t), "aria-label": `Jump to ${tc(f.t)}` }, tc(f.t)),
    h("div", { class: "body" },
      h("div", {}, f.text),
      h("div", { class: "muted small" }, [f.segment ? `#${f.segment.i + 1} ${f.segment.label}` : "", f.render, f.status !== "open" ? f.status : ""].filter(Boolean).join(" · ")),
    ),
    h("div", { class: "actions" },
      f.status === "open"
        ? h("button", { class: "ghost", onclick: () => setStatus(f, "done"), title: "Mark done" }, "✓")
        : h("button", { class: "ghost", onclick: () => setStatus(f, "open"), title: "Reopen" }, "↺"),
    ),
  )));
  renderMarkers();
}

async function setStatus(f, status) {
  const updated = await api(`/api/feedback/${encodeURIComponent(f.id)}`, { method: "PATCH", body: { status } });
  Object.assign(f, updated);
  renderComments();
}

async function addComment(e) {
  e.preventDefault();
  const input = $("#comment-text");
  const text = input.value.trim();
  if (!text) return;
  const item = await api("/api/feedback", { method: "POST", body: { t: player().currentTime, text, render: state.render } });
  state.feedback.push(item);
  input.value = "";
  input.blur();
  renderComments();
  toast(`Comment saved at ${tc(item.t)}${item.segment ? ` (#${item.segment.i + 1})` : ""}`);
}

const GATE_LABEL = { plan: "Plan", draft: "Draft", final: "Final" };
function renderGates() {
  const box = $("#gates");
  box.replaceChildren(...Object.keys(GATE_LABEL).map((g) => {
    const cur = state.review[g] || { status: "pending" };
    const status = h("span", { class: `pill ${cur.status}` }, cur.status.replace("_", " "));
    return h("div", { class: "gate" },
      h("div", { class: "gate-title" }, GATE_LABEL[g], status),
      h("div", { class: "muted small" }, cur.at ? `${cur.at}${cur.render ? " · " + cur.render : ""}` : "not reviewed"),
      h("div", { class: "gate-actions" },
        h("button", { class: "ok", onclick: () => setGate(g, "approved") }, "Approve"),
        h("button", { class: "warn", onclick: () => setGate(g, "changes_requested") }, "Request changes"),
      ),
    );
  }));
}

async function setGate(gate, status) {
  const note = status === "changes_requested" ? (prompt("What should change? (optional)") ?? "") : "";
  state.review = await api("/api/review", { method: "POST", body: { gate, status, note, render: state.render } });
  renderGates();
  renderNextStep();
  toast(`${GATE_LABEL[gate]}: ${status.replace("_", " ")}`);
}

function setupKeys() {
  document.addEventListener("keydown", (e) => {
    if (e.target.matches("input, textarea, select") || $("#view-review").hidden) return;
    const v = player();
    const segs = state.edl?.segments || [];
    if (e.key === " ") { e.preventDefault(); v.paused ? v.play() : v.pause(); }
    else if (e.key === "ArrowLeft") { e.preventDefault(); seek(v.currentTime - 1); }
    else if (e.key === "ArrowRight") { e.preventDefault(); seek(v.currentTime + 1); }
    else if (e.key.toLowerCase() === "k" && state.current + 1 < segs.length) seek(segs[state.current + 1].t + 0.01);
    else if (e.key.toLowerCase() === "j" && state.current > 0) seek(segs[state.current - 1].t + 0.01);
    else if (e.key.toLowerCase() === "c") { e.preventDefault(); v.pause(); $("#comment-text").focus(); }
  });
}

// ------------------------------------------------------------------ verify
async function loadVerify() {
  const sel = $("#verify-select");
  if (!sel.options.length) {
    fillRenderSelect(sel, state.project.renders, state.render);
    sel.addEventListener("change", loadVerify);
  }
  const data = await api(`/api/verify/${encodeURIComponent(sel.value)}`);
  const list = $("#report");
  if (!data.report) { list.replaceChildren(h("li", { class: "muted" }, "No report for this render yet.")); $("#verify-images").replaceChildren(); return; }
  list.replaceChildren(...data.report.map((r) => h("li", { class: `lvl-${r.level.toLowerCase()}` }, h("span", { class: "lvl" }, r.level), h("span", {}, r.text))));
  $("#verify-images").replaceChildren(...data.images.map(imgCard));
}

function imgCard(rel) {
  const src = `/media/image/${rel.split("/").map(encodeURIComponent).join("/")}`;
  return h("figure", { class: "card" },
    h("img", { src, alt: rel, loading: "lazy", onclick: () => { $("#lightbox-img").src = src; $("#lightbox").showModal(); } }),
    h("figcaption", { class: "muted small" }, rel.split("/").pop()));
}

// ------------------------------------------------------------------ footage
let footageLoaded = false;
async function loadFootage() {
  if (footageLoaded) return;
  footageLoaded = true;
  const { sheets } = await api("/api/scenes");
  const box = $("#footage");
  const cards = sheets.map((s) => { const c = imgCard(s); c.dataset.name = s.toLowerCase(); return c; });
  box.replaceChildren(...(cards.length ? cards : [h("p", { class: "muted" }, "No contact sheets yet — run `localcut ingest`.")]));
  $("#footage-filter").addEventListener("input", (e) => {
    const q = e.target.value.toLowerCase();
    cards.forEach((c) => (c.hidden = !c.dataset.name.includes(q)));
  });
}

// ------------------------------------------------------------------ settings
async function loadSettings() {
  const data = await api("/api/settings");
  $("#settings-paths").textContent = `User area: ${data.paths.user_area}   ·   Project: ${data.paths.project}`;
  const body = $("#settings tbody");
  const fmt = (v) => (typeof v === "string" ? v : JSON.stringify(v));
  const rows = data.rows.map((r) => h("tr", { "data-k": r.key.toLowerCase() },
    h("td", { class: "mono" }, r.key),
    h("td", { class: "mono value", title: fmt(r.value) }, fmt(r.value)),
    h("td", {}, h("span", { class: `layer ${r.layer.split(" ")[0]}` }, r.layer))));
  body.replaceChildren(...rows);
  $("#settings-filter").oninput = (e) => {
    const q = e.target.value.toLowerCase();
    rows.forEach((tr) => (tr.hidden = !tr.dataset.k.includes(q)));
  };
  $("#prefs").textContent = data.preferences || "(empty)";
  $("#notes").textContent = data.project_notes || "(empty)";
}

// ------------------------------------------------------------------ projects
async function copyText(text) {
  try { await navigator.clipboard.writeText(text); toast("Copied — paste it to your agent"); }
  catch { toast("Copy failed — select the text and copy it manually"); }
}

function agentPrompt(text) {
  return h("div", { class: "prompt" }, h("code", {}, text), h("button", { type: "button", onclick: () => copyText(text) }, "Copy"));
}

async function loadProjects() {
  const { current, projects } = await api("/api/projects");
  const sel = $("#project-select");
  const opts = projects.filter((p) => p.exists).map((p) => h("option", { value: p.edit_dir, title: p.edit_dir },
    `${p.name}${p.open_comments ? `  ·  ${p.open_comments} open comment${p.open_comments > 1 ? "s" : ""}` : ""}`));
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
    if (!st.running) {
      clearInterval(pollTimer);
      onDone(st);
    }
  };
  tick();
  pollTimer = setInterval(tick, 2000);
}

async function startIngest(logEl, onDone) {
  try { await api("/api/ingest", { method: "POST" }); }
  catch (e) { if (!String(e.message).startsWith("409")) { toast(e.message); return; } }
  pollIngest(logEl, onDone);
}

let folderTimer = null;
async function checkFolder() {
  const path = $("#np-path").value.trim();
  const st = $("#np-status");
  const btn = $("#np-create");
  if (!path) { st.textContent = ""; st.className = "folder-status"; btn.disabled = true; return; }
  const info = await api(`/api/folder-info?path=${encodeURIComponent(path)}`);
  if (info.ok && info.is_project) {
    st.textContent = `✓ ${info.videos} videos — this folder is already a project; “Create” will open it (nothing is overwritten).`;
    st.className = "folder-status ok";
  } else if (info.ok) {
    st.textContent = `✓ ${info.videos} video file${info.videos > 1 ? "s" : ""} found`;
    st.className = "folder-status ok";
  } else {
    st.textContent = info.problem;
    st.className = "folder-status bad";
  }
  btn.disabled = !info.ok;
}

async function loadSuggestions() {
  const list = $("#np-suggest");
  const items = await api("/api/folder-suggestions");
  if (!items.length) { list.replaceChildren(h("li", { class: "muted small" }, "No folders with videos found in Movies, Desktop, Downloads, Documents, Developer or Pictures.")); return; }
  list.replaceChildren(...items.map((f) => h("li", {},
    h("button", { type: "button", class: "suggestion", onclick: () => { $("#np-path").value = f.path; checkFolder(); } },
      h("span", { class: "mono" }, f.display),
      h("span", { class: "muted small" }, `${f.videos} video${f.videos > 1 ? "s" : ""}${f.is_project ? " · already a project" : ""}`)))));
}

function setupNewProject() {
  const dlg = $("#new-project");
  $("#np-choose").addEventListener("click", async () => {
    $("#np-choose").disabled = true;
    try {
      const r = await api("/api/pick-folder", { method: "POST" });
      if (!r.cancelled) { $("#np-path").value = r.path; await checkFolder(); }
    } catch (e) { toast(e.message); }
    finally { $("#np-choose").disabled = false; }
  });
  $("#np-path").addEventListener("input", () => { clearTimeout(folderTimer); folderTimer = setTimeout(checkFolder, 350); });
  $("#new-project-btn").addEventListener("click", async () => {
    $("#np-form").hidden = false; $("#np-ingest").hidden = true; $("#np-error").textContent = "";
    const styles = await api("/api/styles");
    $("#np-style").replaceChildren(h("option", { value: "" }, "(none — decide later)"),
      ...styles.map((x) => h("option", { value: x.name }, `${x.name}  (${x.where})`)));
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
      $("#np-form").hidden = true;
      $("#np-ingest").hidden = false;
      $("#np-summary").textContent = `${r.videos} video file${r.videos > 1 ? "s" : ""} found. Project folder: ${r.current}`;
      $("#np-ingest-btn").onclick = () => {
        $("#np-ingest-btn").disabled = true;
        startIngest($("#np-log"), (st) => {
          const next = $("#np-next");
          next.hidden = false;
          next.replaceChildren(st.rc === 0
            ? h("div", {}, h("p", {}, "Ingest finished. Now tell your agent what you want, for example:"),
                agentPrompt(`Plan a 2-minute vlog from the localcut project in ${folder}`))
            : h("p", { class: "error" }, `Ingest failed (exit ${st.rc}). See the log above.`));
        });
      };
    } catch (err) {
      $("#np-error").textContent = String(err.message).replace(/^\d+\s*/, "");
    } finally {
      $("#np-create").disabled = false;
    }
  });
  $("#ingest-btn").addEventListener("click", () => {
    $("#ingest-btn").disabled = true;
    startIngest($("#ingest-log"), (st) => { $("#ingest-btn").disabled = false; toast(st.rc === 0 ? "Ingest finished" : `Ingest failed (exit ${st.rc})`); footageLoaded = false; loadFootage(); });
  });
}

function renderNextStep() {
  const box = $("#next-step");
  if (!state.project) return box.replaceChildren();
  const open = state.feedback.filter((f) => f.status === "open" && (!state.render || !f.render || f.render === state.render)).length;
  const dir = state.project.edit_dir;
  const draft = state.review.draft?.status, final = state.review.final?.status;
  let title, prompt;
  if (!state.project.renders.length) {
    title = "No render yet.";
    prompt = state.project.has_edl ? `Render a draft for ${dir}` : `Plan the cut for ${dir}`;
  } else if (open) {
    title = `${open} open comment${open > 1 ? "s" : ""}. When you're done reviewing, tell your agent:`;
    prompt = `Apply my review comments in ${dir}`;
  } else if (draft === "approved" && final !== "approved") {
    title = "Draft approved. Tell your agent:";
    prompt = `Render the final for ${dir}`;
  } else {
    title = "Watch the render. Press C to comment at any moment, or approve below.";
    prompt = null;
  }
  box.replaceChildren(...[h("div", { class: "next-title" }, "Next step"), h("div", {}, title), prompt && agentPrompt(prompt)].filter(Boolean));
}

// ------------------------------------------------------------------ boot
async function boot() {
  setupTabs();
  setupKeys();
  setupNewProject();
  try {
    const current = await loadProjects();
    if (!current) {
      $("#project-name").textContent = "";
      $("#next-step").replaceChildren(h("div", { class: "next-title" }, "Welcome"),
        h("div", {}, "Choose a project at the top, or create one with “＋ New project”."));
      return;
    }
    state.project = await api("/api/project");
    $("#project-name").textContent = state.project.duration ? `${tc(state.project.duration)} · ${state.project.segments} segments` : "not planned yet";
    [state.feedback, state.review] = await Promise.all([api("/api/feedback"), api("/api/review")]);
    const sel = $("#render-select");
    const def = pickDefaultRender(state.project.renders);
    fillRenderSelect(sel, state.project.renders, def);
    sel.addEventListener("change", () => loadRender(sel.value));
    if (def) await loadRender(def);
    else if (state.project.has_edl) { state.edl = await api("/api/edl"); renderSheet(); renderTimeline(); }
    renderNextStep();
    const v = player();
    v.addEventListener("timeupdate", onTime);
    v.addEventListener("seeked", onTime);
    $("#comment-form").addEventListener("submit", (e) => addComment(e).catch((err) => toast(err.message)));
    if (!state.project.renders.length) toast("No renders yet — run `localcut render --draft`.");
    if (location.hash) showView(location.hash.slice(1));
  } catch (err) {
    toast(`Failed to load project: ${err.message}`);
  }
}

boot();
