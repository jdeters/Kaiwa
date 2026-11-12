/* Kaiwa — client app: navigation, home, progress, settings. The session itself is fluency.js. */
"use strict";

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const api = {
  get: (u) => fetch(u).then(r => r.json()),
  post: (u, b) => fetch(u, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b || {}) }).then(r => r.json()),
  put: (u, b) => fetch(u, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b || {}) }).then(r => r.json()),
};
const icon = (n, cls = "") => `<svg class="icon ${cls}"><use href="/static/icons.svg#${n}"/></svg>`;
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const state = { profile: null, settings: {} };

/* ============================================================ navigation */
function show(view) {
  $$(".view").forEach(v => v.classList.add("hidden"));
  $(`#view-${view}`).classList.remove("hidden");
  $$(".nav-btn").forEach(b => b.classList.toggle("active", b.dataset.view === view));
  if (view !== "fluency" && typeof fluLeave === "function") fluLeave();
  if (view !== "chat" && typeof rpLeave === "function") rpLeave();
  if (view === "home") loadHome();
  if (view === "progress") loadProgress();
  if (view === "settings") loadSettings();
}
$$(".nav-btn").forEach(b => b.addEventListener("click", () => show(b.dataset.view)));

/* =============================================================== startup */
async function boot() {
  state.profile = await api.get("/api/profile");
  state.settings = state.profile.settings;
  updateHealth();
  setInterval(updateHealth, 20000);
  if (!state.profile.name) $("#onboard-modal").classList.remove("hidden");
  loadHome();
}

async function updateHealth() {
  try {
    const h = await api.get("/api/health");
    const dot = ok => `<span class="${ok ? "ok" : "bad"}">●</span>`;
    $("#health").innerHTML =
      `${dot(h.claude)} Claude ${h.model.replace("claude-", "")}<br>` +
      `${dot(h.learner.available)} ${h.learner.available ? `${h.learner.grammar} grammar points` : "no learner profile"}<br>` +
      `${dot(h.whisper)} ${h.whisper ? "whisper" : "no speech model"} (voice in)<br>` +
      `${dot(h.voicevox || h.aivis)} ${[h.aivis && "Aivis", h.voicevox && "VOICEVOX"].filter(Boolean).join(" + ") || "no voice engine"} (voice out)`;
    updateSetupBanner(h);
  } catch { $("#health").innerHTML = `<span class="bad">●</span> server offline`; }
}

/* what's missing before you can practice: a learner profile and an API key */
function updateSetupBanner(h) {
  const missing = [];
  if (!h.learner.available) missing.push(
    `No learner profile yet. Open Anki (with AnkiConnect), then <button class="btn small" id="banner-sync">Build it from Anki</button> <span id="banner-sync-msg"></span>`);
  if (!h.claude) missing.push("No Anthropic API key — add one in Settings (or ANTHROPIC_API_KEY in .env). Practice material is made with it, ahead of time.");
  const b = $("#setup-banner");
  b.classList.toggle("hidden", !missing.length);
  b.innerHTML = missing.map(m => `${icon("shield-alert")} ${m}`).join("<br>");
  const btn = $("#banner-sync");
  if (btn) btn.addEventListener("click", () => ankiSync($("#banner-sync-msg")));
}

$("#ob-start").addEventListener("click", async () => {
  const name = $("#ob-name").value.trim() || "friend";
  state.profile = await api.put("/api/profile", { name });
  $("#onboard-modal").classList.add("hidden");
  loadHome();
});

/* ================================================================== home */
const FLU_METRIC_LABELS = {   // [label, unit, digits]
  mid_clause_pauses_per_min: ["Mid-clause pauses", "/min", 1],
  articulation_rate: ["Articulation rate", " morae/s", 2],
};

async function loadHome() {
  const p = state.profile || await api.get("/api/profile");
  const hour = new Date().getHours();
  const greet = hour < 11 ? "おはよう" : hour < 18 ? "こんにちは" : "こんばんは";
  $("#greeting").textContent = `${greet}、${p.name || ""}さん！`;
  const s = await api.get("/api/fluency/stock").catch(() => null);
  $("#home-stock").innerHTML = !s ? "" : s.warning ? `${icon("info")} ${esc(s.warning)}`
    : `${s.passages} stories ready · warm-up sentences for ${s.sentence_items} items`;
}

/* ============================================================== progress */
async function loadProgress() {
  const rows = await api.get("/api/fluency/sessions").catch(() => []);
  const f = (v, d) => v == null ? "–" : (+v).toFixed(d);
  const cell = (ds, k, d) => ds.length ? `${f(ds[0][k], d)} → ${f(ds[ds.length - 1][k], d)}` : "–";
  $("#progress-sessions").innerHTML = !rows.length ? `<p class="sub">No sessions yet.</p>` :
    `<table class="flu-metrics"><tr><th>Date</th><th>Story</th><th>Warm-up</th>` +
    Object.values(FLU_METRIC_LABELS).map(([l, u]) => `<th>${l} (${u.trim()}), 1st → last</th>`).join("") + `</tr>` +
    rows.map(r => {
      const s = r.summary || {}, ds = s.deliveries || [], w = s.warmup || {};
      return `<tr><td>${new Date(r.started_at * 1000).toLocaleDateString()}</td><td>${esc(r.title || "–")}</td>
        <td>${w.answers ? `${w.got}/${w.answers}` : "–"}</td>` +
        Object.entries(FLU_METRIC_LABELS).map(([k, [, , d]]) => `<td>${cell(ds, k, d)}</td>`).join("") + `</tr>`;
    }).join("") + `</table>`;
}

/* ============================================================== settings */
async function loadSettings() {
  const p = await api.get("/api/profile");
  state.profile = p; state.settings = p.settings;
  $("#set-name").value = p.name || "";
  renderAISettings(); // async

  const v = await api.get("/api/voices");
  const cur = p.settings.voice || v.default;
  $("#set-voice").innerHTML = v.voices.map(x =>
    `<option value="${x.id}" ${x.id === cur ? "selected" : ""}>${x.label} (${x.engine})</option>`).join("");
  $("#aivis-hint").classList.toggle("hidden", v.voices.some(x => x.engine === "AivisSpeech"));

  $("#set-intonation").value = p.settings.intonation ?? 1.0;
  $("#intonation-val").textContent = `${$("#set-intonation").value}×`;
  $("#set-clips").checked = !!p.settings.keep_calibration_clips;
  renderLearnerStatus(); // async
  loadGrammar();         // async

  renderPhoneSetup(); // async, fills its own card
  renderBackupStatus();
}

async function renderLearnerStatus() {
  const l = await api.get("/api/learner").catch(() => null);
  if (!l) return;
  showLearnerStatus(l);
}
function showLearnerStatus(l) {
  const ago = l.built_at ? ` · updated ${new Date(l.built_at * 1000).toLocaleString()}` : "";
  $("#learner-status").textContent = !l.available ? l.reason
    : `${(l.textbooks || []).map(b => `${b.short} lessons ${lessonRanges(b.lessons)}`).join(" + ") || "no lessons chosen"}` +
      ` · ${l.grammar} grammar points · ${l.words} words · ${l.kanji} kanji words${ago}`;
}

/* [1,2,3,5,7,8] → "1–3, 5, 7–8" */
function lessonRanges(ns) {
  const out = [];
  [...ns].sort((a, b) => a - b).forEach(n => {
    const last = out[out.length - 1];
    if (last && n === last[1] + 1) last[1] = n; else out.push([n, n]);
  });
  return out.map(([a, b]) => a === b ? `${a}` : `${a}–${b}`).join(", ") || "none";
}

/* Grammar: the app's own grammar points; textbooks map their lessons onto them.
   Lessons studied (in any book) unlock their points; single points can be turned on or off. */
const grammarState = { books: [], lessons: {}, on: new Set(), off: new Set(), categories: [] };
async function loadGrammar() {
  const g = await api.get("/api/learner/grammar").catch(() => null);
  if (!g) return;
  Object.assign(grammarState, {
    books: g.books, categories: g.categories, on: new Set(g.on), off: new Set(g.off),
    lessons: Object.fromEntries(g.books.map(b => [b.id, new Set(b.lessons)])) });
  renderGrammar();
}
// on by default: some book you use teaches it in a lesson you've studied
function grammarDefault(c) { return c.taught.some(t => grammarState.lessons[t.book]?.has(t.lesson)); }
let grammarView = "list";
function renderGrammar() { grammarView === "graph" ? renderGrammarGraph() : renderGrammarList(); }
function renderGrammarList() {
  const st = grammarState;
  $("#g-books").innerHTML = st.books.map(b => {
    const mine = st.lessons[b.id];
    return `<div class="g-book"><div class="g-head">${esc(b.title)}</div><div class="lesson-grid">` +
      Array.from({ length: b.lessons_total || 0 }, (_, i) => i + 1).map(n =>
        `<label class="lesson-chip ${mine.has(n) ? "on" : ""}"><input type="checkbox" data-book="${b.id}"
          data-lesson="${n}" ${mine.has(n) ? "checked" : ""}>${n}</label>`).join("") + `</div></div>`;
  }).join("");
  $("#g-points").innerHTML = st.categories.map(cat =>
    `<div class="g-group"><div class="g-head">${esc(cat.name)}</div>` + cat.concepts.map(c => {
      const dflt = grammarDefault(c);
      const on = st.on.has(c.id) || (dflt && !st.off.has(c.id));
      const changed = st.on.has(c.id) || st.off.has(c.id);
      const where = c.taught.map(t =>
        `<span class="g-tag ${st.lessons[t.book]?.has(t.lesson) ? "on" : ""}">${esc(t.short)} ${t.lesson}</span>`).join("");
      return `<label class="g-point"><input type="checkbox" data-concept="${c.id}" ${on ? "checked" : ""}>
        <span><b>${esc(c.name)}</b> ${where}${changed ? ' <span class="g-changed">changed</span>' : ""}
        <span class="g-gloss">${esc(c.gloss)}${c.example ? ` ${esc(c.example)}` : ""}</span></span></label>`;
    }).join("") + `</div>`).join("");
}
/* the same data as a bipartite graph: lessons (each book's column) ↔ grammar points */
function renderGrammarGraph() {
  const st = grammarState, wrap = $("#g-graph .gg-wrap");
  const sides = [[], []];
  st.books.forEach((b, i) => sides[i % 2].push(b));      // a second book gets the other side
  const lessonCol = (books, side) => `<div class="gg-col gg-${side}">` + books.map(b =>
    `<div class="gg-book"><div class="gg-head">${esc(b.short)}</div>` +
    Array.from({ length: b.lessons_total || 0 }, (_, i) => i + 1).map(n =>
      `<button type="button" class="gg-node gg-lesson ${st.lessons[b.id].has(n) ? "on" : ""}" data-book="${b.id}"
        data-lesson="${n}" data-key="${b.id}:${n}" title="${esc(b.title)}, lesson ${n}">${n}</button>`).join("") +
    `</div>`).join("") + `</div>`;
  const concepts = `<div class="gg-col gg-mid">` + st.categories.map(cat =>
    `<div class="gg-head">${esc(cat.name)}</div>` + cat.concepts.map(c => {
      const on = st.on.has(c.id) || (grammarDefault(c) && !st.off.has(c.id));
      const changed = st.on.has(c.id) || st.off.has(c.id);
      return `<button type="button" class="gg-node gg-concept ${on ? "on" : ""} ${changed ? "changed" : ""}"
        data-concept="${c.id}" title="${esc(c.gloss)}${c.example ? " " + esc(c.example) : ""}">${esc(c.name)}</button>`;
    }).join("")).join("") + `</div>`;
  wrap.innerHTML = `<svg class="gg-edges"></svg><div class="gg-cols ${sides[1].length ? "three" : "two"}">` +
    lessonCol(sides[0], "left") + concepts + (sides[1].length ? lessonCol(sides[1], "right") : "") + `</div>`;
  requestAnimationFrame(drawGrammarEdges);
}
function drawGrammarEdges() {
  const wrap = $("#g-graph .gg-wrap"), svg = wrap.querySelector(".gg-edges");
  if (!svg || grammarView !== "graph") return;
  const box = wrap.getBoundingClientRect();
  svg.setAttribute("width", wrap.scrollWidth); svg.setAttribute("height", wrap.scrollHeight);
  const paths = [];
  grammarState.categories.forEach(cat => cat.concepts.forEach(c => c.taught.forEach(t => {
    const a = wrap.querySelector(`.gg-lesson[data-key="${t.book}:${t.lesson}"]`);
    const b = wrap.querySelector(`.gg-concept[data-concept="${c.id}"]`);
    if (!a || !b) return;
    const ra = a.getBoundingClientRect(), rb = b.getBoundingClientRect();
    const left = a.closest(".gg-left") !== null;
    const x1 = (left ? ra.right : ra.left) - box.left, y1 = ra.top + ra.height / 2 - box.top;
    const x2 = (left ? rb.left : rb.right) - box.left, y2 = rb.top + rb.height / 2 - box.top;
    const mx = (x1 + x2) / 2;
    const on = grammarState.lessons[t.book]?.has(t.lesson);
    paths.push(`<path class="${on ? "on" : ""}" data-key="${t.book}:${t.lesson}" data-concept="${c.id}"
      d="M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}"/>`);
  })));
  svg.innerHTML = paths.join("");
  svg.classList.remove("tracing");   // redrawn lines start untraced
}
$("#g-view").addEventListener("click", e => {
  const v = e.target.dataset.view;
  if (!v) return;
  grammarView = v;
  $("#g-view").querySelectorAll("button").forEach(b => b.classList.toggle("on", b.dataset.view === v));
  $("#g-list").classList.toggle("hidden", v !== "list");
  $("#g-graph").classList.toggle("hidden", v !== "graph");
  renderGrammar();
});
$("#g-graph").addEventListener("click", e => {
  const node = e.target.closest(".gg-node");
  if (!node) return;
  const st = grammarState;
  if (node.dataset.book) {
    const ls = st.lessons[node.dataset.book], n = +node.dataset.lesson;
    ls.has(n) ? ls.delete(n) : ls.add(n);
  } else {
    const id = node.dataset.concept, c = st.categories.flatMap(cat => cat.concepts).find(x => x.id === id);
    const wasOn = node.classList.contains("on");
    st.on.delete(id); st.off.delete(id);
    if (!wasOn !== grammarDefault(c)) (!wasOn ? st.on : st.off).add(id);
  }
  renderGrammar();
});
// hover a node: its lines stand out, the rest fade
$("#g-graph").addEventListener("mouseover", e => {
  const node = e.target.closest(".gg-node"), svg = $("#g-graph .gg-edges");
  if (!svg) return;
  svg.classList.toggle("tracing", !!node);
  svg.querySelectorAll("path").forEach(p => p.classList.toggle("hl", !!node &&
    (node.dataset.key ? p.dataset.key === node.dataset.key : p.dataset.concept === node.dataset.concept)));
});
window.addEventListener("resize", () => { if (grammarView === "graph") drawGrammarEdges(); });

$("#g-books").addEventListener("change", e => {
  const { book, lesson } = e.target.dataset;
  if (!book) return;
  e.target.checked ? grammarState.lessons[book].add(+lesson) : grammarState.lessons[book].delete(+lesson);
  renderGrammar();
});
$("#g-points").addEventListener("change", e => {
  const id = e.target.dataset.concept;
  if (!id) return;
  const st = grammarState, c = st.categories.flatMap(cat => cat.concepts).find(x => x.id === id);
  st.on.delete(id); st.off.delete(id);          // back to what the lessons say…
  if (e.target.checked !== grammarDefault(c)) (e.target.checked ? st.on : st.off).add(id);   // …unless overridden
  renderGrammar();
});
$("#g-save").addEventListener("click", async () => {
  const st = grammarState, msg = $("#g-msg");
  msg.textContent = "Saving…";
  const textbooks = Object.fromEntries(Object.entries(st.lessons).map(([b, ls]) => [b, [...ls]]));
  const r = await api.post("/api/learner/grammar", { textbooks, on: [...st.on], off: [...st.off] })
    .catch(e => ({ error: e.message }));
  if (r.error) { msg.textContent = r.error; return; }
  msg.textContent = r.words_stale
    ? "Saved ✓ — grammar is updated. Open Anki and press Update from Anki to bring in the lessons' words."
    : "Saved ✓";
  showLearnerStatus(r);
  updateHealth(); loadGrammar();
});

/* re-import vocabulary from Anki */
async function ankiSync(msgEl) {
  msgEl.textContent = "Reading your Anki decks…";
  const r = await api.post("/api/learner/build", {}).catch(e => ({ error: e.message }));
  if (r.error) { msgEl.textContent = r.error; return false; }
  const gaps = r.reading_gaps || [];   // card readings the app mishandles: worth a bug report
  msgEl.textContent = gaps.length ? `Updated ✓ — ${gaps.length} reading issue${gaps.length > 1 ? "s" : ""}: ${gaps.join("; ")}`
                                  : "Updated ✓";
  showLearnerStatus(r);
  updateHealth();
  return true;
}
$("#anki-sync").addEventListener("click", () => ankiSync($("#anki-sync-msg")));

async function renderAISettings() {
  const a = await api.get("/api/ai");
  $("#set-model").innerHTML = a.models.map(m =>
    `<option ${m === a.model ? "selected" : ""}>${m}</option>`).join("");
  $("#set-apikey").value = "";
  $("#set-apikey").placeholder = a.key_saved ? "•••••• saved — paste to replace"
    : a.has_key ? "using ANTHROPIC_API_KEY from .env" : "Paste your Anthropic API key";
}

async function renderBackupStatus() {
  const b = await api.get("/api/backup/status").catch(() => null);
  if (!b) return;
  $("#set-backup-freq").value = b.freq;
  $("#backup-status").textContent =
    `Backups go to ${b.dir}` +
    (b.last ? ` — last backup: ${new Date(b.last * 1000).toLocaleString()}` : " — no backup yet");
}
$("#backup-now").addEventListener("click", async () => {
  const r = await api.post("/api/backup/now", {});
  if (r.error) { $("#backup-status").textContent = r.error; return; }
  renderBackupStatus();
});
$("#import-btn").addEventListener("click", () => $("#import-file").click());
$("#import-file").addEventListener("change", async () => {
  const f = $("#import-file").files[0];
  if (!f) return;
  if (!confirm("Importing replaces ALL current data (a safety copy is kept). Continue?")) return;
  const fd = new FormData();
  fd.append("file", f);
  const resp = await fetch("/api/backup/import", { method: "POST", body: fd });
  const r = await resp.json();
  if (r.error) { $("#backup-status").textContent = r.error; return; }
  location.reload(); // everything just changed
});
$("#reset-data").addEventListener("click", async () => {
  if (!confirm("Delete ALL data — profile, speaking cards, sessions and content stock?")) return;
  if (!confirm("Really sure? This wipes everything back to a fresh install.\n(A safety copy is kept next to the database.)")) return;
  const r = await api.post("/api/reset", {});
  if (r.error) { $("#backup-status").textContent = r.error; return; }
  location.reload(); // fresh db → onboarding starts over
});

async function renderPhoneSetup() {
  const box = $("#phone-setup");
  const t = await api.get("/api/setup/phone").catch(() => null);
  if (!t) { box.innerHTML = `<p class="sub">Couldn't check phone status.</p>`; return; }
  if (t.url) {
    const qr = qrcode(0, "M");
    qr.addData(t.url);
    qr.make();
    box.innerHTML = `
      <p class="sub">Install <b>Tailscale</b> on your phone, sign in with the <b>same account</b> as this computer, then scan:</p>
      <div class="qr-wrap">${qr.createSvgTag({ cellSize: 4, margin: 2 })}</div>
      <p class="sub"><a href="${esc(t.url)}" target="_blank" rel="noopener">${esc(t.url)}</a></p>
      <p class="sub">Add it to your home screen for an app-like experience.</p>`;
  } else if (t.installed) {
    box.innerHTML = `
      <p class="sub">Tailscale is installed but not connected.</p>
      <p class="sub">1. Open the Tailscale app on this computer and sign in.<br>
      2. Restart Kaiwa (run.sh) so the secure phone link starts.<br>
      3. Come back here for your QR code.</p>`;
  } else {
    box.innerHTML = `
      <p class="sub">Kaiwa runs on this computer — your phone connects to it as a remote screen.
      The free <b>Tailscale</b> app makes that connection secure from anywhere:</p>
      <p class="sub">1. <a href="https://tailscale.com/download" target="_blank" rel="noopener">Install Tailscale ↗</a> on this computer and sign in.<br>
      2. Install it on your phone and sign in with the same account.<br>
      3. Restart Kaiwa (run.sh), then come back here for your QR code.</p>`;
  }
}
$("#set-intonation").addEventListener("input", () => $("#intonation-val").textContent = `${$("#set-intonation").value}×`);
/* voice preview: speak a sample with the currently selected (unsaved) voice + sliders */
let previewAudio = null;
$("#voice-preview").addEventListener("click", () => {
  const btn = $("#voice-preview");
  if (previewAudio) { previewAudio.pause(); previewAudio = null; }
  const v = $("#set-voice").value;
  const s = 1.0;
  const i = parseFloat($("#set-intonation").value) || 1.0;
  btn.innerHTML = icon("loader", "spin");
  const reset = () => { btn.innerHTML = icon("volume-2"); };
  previewAudio = new Audio(`/api/tts?text=${encodeURIComponent("こんにちは、カイワです。よろしくお願いします！")}&speed=${s}&intonation=${i}&voice=${encodeURIComponent(v)}`);
  previewAudio.addEventListener("playing", reset);
  previewAudio.addEventListener("error", reset);
  previewAudio.play().catch(reset);
});
$("#save-settings").addEventListener("click", async () => {
  await api.put("/api/profile", {
    name: $("#set-name").value.trim(),
  });
  const patch = {
    claude_model: $("#set-model").value,
    voice: $("#set-voice").value,
    intonation: parseFloat($("#set-intonation").value),
    keep_calibration_clips: $("#set-clips").checked,
  };
  patch.backup_freq = $("#set-backup-freq").value;
  const keyVal = $("#set-apikey").value.trim();
  if (keyVal) patch.api_key_anthropic = keyVal;  // only send a key when the user typed one
  state.settings = await api.post("/api/settings", patch);
  state.profile = await api.get("/api/profile");
  renderAISettings();
  updateHealth();
  $("#settings-saved").classList.remove("hidden");
  setTimeout(() => $("#settings-saved").classList.add("hidden"), 1800);
});

boot();
