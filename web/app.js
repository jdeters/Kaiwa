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
  if (view !== "extras" && typeof ex !== "undefined" && ex.audio) { ex.audio.pause(); ex.audio = null; }
  if (view !== "chat" && typeof rpLeave === "function") rpLeave();
  if (view !== "rwcheck" && typeof rdStopClock === "function") rdStopClock();   // a check left is a check dropped
  if (view === "home") loadHome();
  if (view === "progress") loadProgress();
  if (view === "calibration") loadCalibration();
  else if (cal.audio) { cal.audio.pause(); cal.audio = null; }
  if (view === "settings") loadSettings();
  if (view === "note" && typeof wkNote === "function") wkNote();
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
  const wk = typeof wkHome === "function" ? await wkHome() : null;    // week.js: the day's plan (first: it decides the checks)
  if (typeof rdHome === "function") rdHome();     // reading.js: stories and the reading & writing check
  $("#home-stock").innerHTML = !s ? "" : s.warning ? `${icon("info")} ${esc(s.warning)}`
    : `${s.passages} stories ready · warm-up sentences for ${s.sentence_items} items`;
  const t = await api.get("/api/fluency/task").catch(() => null);
  if (t) $("#task-text").textContent = t.task === "roleplay"
    ? "A 2-minute spoken warm-up, then a guided role-play: read the goal, then do it three times out loud." +
      (t.auto ? ` Role-plays for ${t.days_left} more day${t.days_left === 1 ? "" : "s"}, then stories.` : "")
    : "A 2-minute spoken warm-up, then one short story: read it once, and tell it three times to three listeners, " +
      "each time with less time." + (t.auto ? ` Stories for ${t.days_left} more day${t.days_left === 1 ? "" : "s"}, then role-plays.` : "");
  api.get("/api/fluency/extras/accent").then(a => {
    $("#accent-progress").textContent = a.done >= a.of ? `${a.of} of ${a.of} done` : `${a.done} of ${a.of}`;
  }).catch(() => {});
  const pr = await api.get("/api/fluency/progress").catch(() => null);
  // with a weekly plan, the progress checks share practice day 4 and alternate (Part 3)
  const due = pr && pr.status.due && pr.status.stock > 0 && (!wk || wk.class_weekday == null || wk.check === "speaking");
  $("#card-probe").classList.toggle("hidden", !due);
  if (due && !pr.status.count) $("#probe-text").textContent = "Your first one: a story you haven't practised, told once " +
    "with no clock and no feedback, then once in English. It's the starting point of your progress chart.";
}

/* ============================================================== progress */
const fmtDate = t => new Date(t * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric" });

/* one measure over the progress checks: a small line chart, one series (its
   title names it), recessive axes, hover for values; ref = a dashed reference line */
function lineChart({ title, unit, better, points, ref = null, digits = 1 }) {
  const W = 320, H = 150, L = 36, R = 12, T = 12, B = 26;
  const ys = points.map(p => p.y).concat(ref ? [ref.y] : []).filter(y => y != null);
  if (!ys.length) return "";
  let lo = Math.min(...ys), hi = Math.max(...ys);
  const pad = (hi - lo) * 0.15 || Math.max(Math.abs(hi) * 0.15, 0.5);
  lo = Math.max(0, lo - pad); hi += pad;
  const X = i => points.length < 2 ? (L + W - R) / 2 : L + i * (W - L - R) / (points.length - 1);
  const Y = y => T + (hi - y) * (H - T - B) / (hi - lo);
  const f = y => (+y).toFixed(digits);
  const pts = points.map((p, i) => p.y == null ? null : [X(i), Y(p.y), p]).filter(Boolean);
  const line = pts.map(([x, y], i) => `${i ? "L" : "M"}${x.toFixed(1)} ${y.toFixed(1)}`).join("");
  return `<figure class="chart"><figcaption><b>${esc(title)}</b> <span class="sub">${esc(unit)} · ${better} is better</span></figcaption>
    <svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(title)}">
      <line class="axis" x1="${L}" x2="${W - R}" y1="${H - B}" y2="${H - B}"/>
      <text class="tick" x="${L - 6}" y="${Y(hi) + 4}" text-anchor="end">${f(hi)}</text>
      <text class="tick" x="${L - 6}" y="${Y(lo) + 4}" text-anchor="end">${f(lo)}</text>
      ${points.length ? `<text class="tick" x="${X(0)}" y="${H - 8}" text-anchor="${points.length < 2 ? "middle" : "start"}">${fmtDate(points[0].date)}</text>` : ""}
      ${points.length > 1 ? `<text class="tick" x="${X(points.length - 1)}" y="${H - 8}" text-anchor="end">${fmtDate(points.at(-1).date)}</text>` : ""}
      ${ref ? `<line class="ref" x1="${L}" x2="${W - R}" y1="${Y(ref.y)}" y2="${Y(ref.y)}"/>
        <text class="tick" x="${W - R}" y="${Y(ref.y) - 4}" text-anchor="end">${esc(ref.label)} ${f(ref.y)}</text>` : ""}
      <path class="series" d="${line}"/>
      ${pts.map(([x, y]) => `<circle class="dot" cx="${x}" cy="${y}" r="4"/>`).join("")}
      ${pts.map(([x, y, p]) => `<circle class="hit" cx="${x}" cy="${y}" r="12"
        data-tip="${esc(fmtDate(p.date))}: ${f(p.y)} ${esc(unit)}${p.title ? " · " + esc(p.title) : ""}"/>`).join("")}
    </svg></figure>`;
}

/* hover: one tooltip for every chart */
document.addEventListener("mouseover", e => {
  const tip = $("#chart-tip");
  const hit = e.target.closest && e.target.closest(".hit");
  if (!hit) { tip.classList.add("hidden"); return; }
  const r = hit.getBoundingClientRect();
  tip.textContent = hit.dataset.tip;
  tip.style.left = `${r.left + r.width / 2}px`;
  tip.style.top = `${r.top - 8}px`;
  tip.classList.remove("hidden");
});

async function loadProgress() {
  const t = await api.get("/api/fluency/task").catch(() => null);
  if (t) $("#task-text").textContent = t.task === "roleplay"
    ? "A 2-minute spoken warm-up, then a guided role-play: read the goal, then do it three times out loud." +
      (t.auto ? ` Role-plays for ${t.days_left} more day${t.days_left === 1 ? "" : "s"}, then stories.` : "")
    : "A 2-minute spoken warm-up, then one short story: read it once, and tell it three times to three listeners, " +
      "each time with less time." + (t.auto ? ` Stories for ${t.days_left} more day${t.days_left === 1 ? "" : "s"}, then role-plays.` : "");
  const pr = await api.get("/api/fluency/progress").catch(() => null);
  if (pr) renderProgress(pr);
  if (typeof rdProgress === "function") rdProgress();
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

function renderProgress(pr) {
  const pts = key => pr.probes.map(p => ({ date: p.date, y: p[key], title: p.title }));
  const st = pr.status, b = pr.baseline, cal = pr.calibration;
  const next = st.due ? "A progress check is due now (on Home)." : `Next check: ${fmtDate(st.due_at)}.`;
  const f = (v, d) => v == null ? "–" : (+v).toFixed(d);
  $("#progress-checks").innerHTML = !pr.probes.length
    ? `<p>No progress check yet. ${st.stock ? "Your first is waiting on Home." : "The first one will appear on Home once an unseen story is ready."}</p>`
    : `<p class="sub">${pr.probes.length} check${pr.probes.length > 1 ? "s" : ""}. ${next}
         ${pr.probes.length < 2 ? "One point so far: a trend needs at least a few." : ""}</p>
       <div class="charts">
         ${lineChart({ title: "Mid-clause pauses", unit: "per minute", better: "lower", points: pts("mid_clause_pauses_per_min") })}
         ${lineChart({ title: "Articulation rate", unit: "morae/s", better: "higher", points: pts("articulation_rate"), digits: 2 })}
         ${lineChart({ title: "All pauses", unit: "per minute", better: "lower", points: pts("pauses_per_min"),
                       ref: b && b.pauses_per_min != null ? { y: b.pauses_per_min, label: "your English" } : null })}
       </div>
       ${cal.location_trusted ? "" : `<p class="sub">Mid-clause pauses depend on where the recognizer puts each pause; treat
         that chart as provisional until the pause check below agrees.</p>`}
       <table class="flu-metrics"><tr><th>Date</th><th>Story</th><th>Mid-clause pauses/min</th><th>Articulation (morae/s)</th>
         <th>All pauses/min</th><th>Mean pause (ms)</th></tr>
         ${pr.probes.map(p => `<tr><td>${fmtDate(p.date)}</td><td>${esc(p.title || "–")}</td><td>${f(p.mid_clause_pauses_per_min, 1)}</td>
           <td>${f(p.articulation_rate, 2)}</td><td>${f(p.pauses_per_min, 1)}</td><td>${f(p.mean_pause_ms, 0)}</td></tr>`).join("")}
         ${b ? `<tr class="sub"><td>English</td><td>(baseline)</td><td>–</td><td>–</td><td>${f(b.pauses_per_min, 1)}</td>
           <td>${f(b.mean_pause_ms, 0)}</td></tr>` : ""}
       </table>`;
  const pct = v => v == null ? "–" : `${Math.round(v * 100)}%`;
  $("#progress-trust").innerHTML = `<p class="sub">The pauses are found automatically. Before trusting the trends, check
      ${cal.target} of your recordings by ear: ${cal.clips} checked so far.</p>
    ${cal.clips ? `<p>Pauses found that were real: <b>${pct(cal.precision)}</b> · real pauses it found: <b>${pct(cal.recall)}</b>
      · placed right (mid-clause or between): <b>${pct(cal.location_agreement)}</b></p>
      <p class="sub">${cal.pauses_trusted ? "Pause counts: trusted." : "Pause counts: not trusted yet."}
        ${cal.location_trusted ? "Pause placement: trusted." : "Pause placement: not trusted yet."}</p>` : ""}
    <div class="flu-controls"><button class="btn" id="open-cal">Check recordings</button>
      ${state.settings.keep_calibration_clips ? "" : `<span class="sub">Recordings are only kept if you turn that on in Settings.</span>`}</div>`;
  $("#open-cal").addEventListener("click", () => show("calibration"));
}

/* ============================================================ calibration */
/* Your ear against the pause finder: confirm or reject each detected pause,
   say where it fell, and click the waveform where it missed one. */
const cal = { clip: null, marks: [], missed: [], audio: null, raf: null };
$("#cal-back").addEventListener("click", () => show("progress"));

async function loadCalibration() {
  if (cal.audio) { cal.audio.pause(); cal.audio = null; }
  const r = await api.get("/api/fluency/calibration");
  const rows = r.clips;
  $("#cal-body").innerHTML = `<p class="sub">Each recording shows where the app found pauses. Listen, then for each one say
      whether it was really a pause and whether it fell inside a clause or between sentences. Click the waveform where
      you hear a pause it missed. ${r.report.clips} of ${r.report.target} checked.</p>` +
    (rows.length ? `<table class="flu-metrics"><tr><th>Recording</th><th>Pauses found</th><th></th></tr>` +
      rows.map(c => `<tr><td>${fmtDate(c.ts)} · telling ${c.n}</td><td>${c.pauses}</td>
        <td><button class="btn small" data-cal="${c.delivery_id}">${c.checked ? "Check again" : "Check"}</button></td></tr>`).join("") + `</table>`
      : `<p>No recordings kept yet. Turn on "Keep up to 20 delivery recordings" in Settings; the next tellings are kept.</p>`);
  $$("[data-cal]").forEach(b => b.addEventListener("click", () => openClip(+b.dataset.cal)));
}

async function openClip(id) {
  const c = await api.get(`/api/fluency/calibration/${id}`);
  cal.clip = c;
  cal.marks = c.pauses.map((p, k) => c.saved?.pauses?.[k] || { real: true, location: p.location || "mid" });
  cal.missed = (c.saved?.missed || []).map(m => ({ ...m }));
  cal.audio = new Audio(`/api/fluency/calibration/${id}/audio`);
  $("#cal-body").innerHTML = `<div class="flu-top"><b>${c.transcript ? esc(c.transcript) : "Recording"}</b></div>
    <div class="cal-wave" id="cal-wave"></div>
    <div class="flu-controls"><button class="btn" id="cal-play">${icon("volume-2")} Play all</button>
      <span class="sub">Click the waveform where you hear a pause it missed; click a red mark to remove it.</span></div>
    <div id="cal-list"></div>
    <div class="flu-controls"><button class="btn" id="cal-list-back">Back</button>
      <button class="btn primary" id="cal-save">Save</button><span id="cal-msg" class="sub"></span></div>`;
  $("#cal-play").addEventListener("click", () => playFrom(0, c.duration));
  $("#cal-list-back").addEventListener("click", loadCalibration);
  $("#cal-save").addEventListener("click", async () => {
    const r = await api.post(`/api/fluency/calibration/${id}`, { pauses: cal.marks, missed: cal.missed });
    $("#cal-msg").textContent = r.error ? r.error : "Saved ✓";
  });
  drawClip();
}

function playFrom(a, b) {
  const au = cal.audio;
  au.currentTime = Math.max(0, a);
  au.play().catch(() => {});
  cancelAnimationFrame(cal.raf);
  const tick = () => {
    const head = $("#cal-head");
    if (head) head.setAttribute("x1", au.currentTime / cal.clip.duration * 1000), head.setAttribute("x2", au.currentTime / cal.clip.duration * 1000);
    if (au.currentTime >= b) au.pause();
    if (!au.paused) cal.raf = requestAnimationFrame(tick);
  };
  tick();
}

function drawClip() {
  const c = cal.clip, W = 1000, H = 120, x = t => t / c.duration * W, n = c.envelope.length;
  const bars = c.envelope.map((v, i) => `<rect class="env" x="${i * W / n}" y="${H / 2 - v * H / 2}" width="${Math.max(W / n - 0.5, 0.5)}" height="${Math.max(v * H, 1)}"/>`).join("");
  const regions = c.pauses.map((p, k) => { const m = cal.marks[k];
    return `<rect class="pause ${m.real ? m.location : "no"}" data-k="${k}" x="${x(p.start)}" y="0" width="${Math.max(x(p.end) - x(p.start), 3)}" height="${H}"><title>pause ${k + 1}</title></rect>`; }).join("");
  const missed = cal.missed.map((m, k) => `<line class="missed" data-m="${k}" x1="${x(m.at)}" x2="${x(m.at)}" y1="0" y2="${H}"/>`).join("");
  $("#cal-wave").innerHTML = `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">${bars}${regions}${missed}
    <line id="cal-head" class="head" x1="0" x2="0" y1="0" y2="${H}"/></svg>`;
  $("#cal-wave svg").addEventListener("click", e => {
    if (e.target.dataset.m != null) { cal.missed.splice(+e.target.dataset.m, 1); return drawClip(); }
    if (e.target.dataset.k != null) { const k = +e.target.dataset.k; return playFrom(c.pauses[k].start - 1, c.pauses[k].end + 1); }
    const r = e.currentTarget.getBoundingClientRect();
    cal.missed.push({ at: +((e.clientX - r.left) / r.width * c.duration).toFixed(2) });
    drawClip();
  });
  const opt = (k, v, label) => `<label><input type="radio" name="p${k}" value="${v}"
    ${(v === "no" ? !cal.marks[k].real : cal.marks[k].real && cal.marks[k].location === v) ? "checked" : ""}> ${label}</label>`;
  $("#cal-list").innerHTML = c.pauses.length ? `<table class="flu-metrics"><tr><th>Pause</th><th></th><th>What it really was</th></tr>` +
    c.pauses.map((p, k) => `<tr><td>${k + 1}. ${(p.ms / 1000).toFixed(1)}s${p.before ? ` after 「${esc(p.before)}」` : ""}</td>
      <td><button class="btn small" data-play="${k}">${icon("volume-2")}</button></td>
      <td class="cal-opts">${opt(k, "mid", "inside a clause")} ${opt(k, "boundary", "between sentences/clauses")} ${opt(k, "no", "not a pause")}</td></tr>`).join("") + `</table>`
    : `<p class="sub">No pauses found in this recording.</p>`;
  $$("[data-play]").forEach(b => b.addEventListener("click", () => { const p = c.pauses[+b.dataset.play]; playFrom(p.start - 1, p.end + 1); }));
  $$("#cal-list input").forEach(i => i.addEventListener("change", () => {
    const k = +i.name.slice(1);
    cal.marks[k] = i.value === "no" ? { real: false, location: cal.marks[k].location } : { real: true, location: i.value };
    drawClip();
  }));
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
  $("#set-task").value = p.settings.task_type || "auto";
  $("#set-class-day").value = p.settings.class_weekday ?? "";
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
    task_type: $("#set-task").value,
    class_weekday: $("#set-class-day").value === "" ? null : +$("#set-class-day").value,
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
