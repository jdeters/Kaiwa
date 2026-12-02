/* Kaiwa — the daily session: warm-up → plan → tell it three times → summary.
   The server runs the state machine (server/fluency/session.py); this renders
   whichever phase it's in. Recording starts the moment a prompt ends, so voice
   onset in the recording is the response time. */
"use strict";

const flu = {
  sid: null, v: null, epoch: 0,   // epoch: bumped on every render, so stale async steps stop
  mic: null, rec: null, audio: null, timers: [], offs: [],   // offs: listeners to remove on re-render
  warm: 0, warmEnd: null, warmMarks: [], pending: [],
};
const FLU_STEPS = [["warmup", "Warm-up"], ["plan", "Plan"], ["tell1", "Tell it"], ["feedback", "Feedback"],
                   ["tell23", "Tell it again ×2"], ["baseline", "In English"]];
/* the step a state is on (the deliveries are split around the feedback) */
const fluStep = st => st.phase === "deliver" ? (st.delivered === 0 ? "tell1" : "tell23") : st.phase;
const fluStepAvailable = (st, step) => step.startsWith("tell") ? st.available.includes("deliver")
  : st.available.includes(step);
const FLU_SUMMARY = [   // [key, label, unit, digits]
  ["median_latency_ms", "Response time", "s", 1],
  ["mid_clause_pauses_per_min", "Mid-clause pauses", "/min", 1],
  ["articulation_rate", "Articulation rate", "morae/s", 2],
  ["filled", "Time used", "", 0],
];
const fluApi = (path, body) => api.post(`/api/fluency/sessions/${flu.sid}/${path}`, body);
const fluLoading = msg => `<div class="scene-card loading">${icon("loader", "spin")} ${esc(msg)}</div>`;
const fluJa = (tokens, text) => tokens && tokens.length ? renderTokens(tokens) : esc(text || "");
const nowS = () => Date.now() / 1000;

function renderTokens(tokens) {
  return tokens.map(t => t.ruby.map(seg =>
    seg.r ? `<ruby>${esc(seg.t)}<rt>${esc(seg.r)}</rt></ruby>` : esc(seg.t)).join("")).join("");
}

$("#card-fluency").addEventListener("click", () => fluStart("daily"));
$("#card-probe").addEventListener("click", () => fluStart("probe"));
$("#flu-back").addEventListener("click", () => show(planReturn()));
$("#flu-skip").addEventListener("click", () => fluAct("skip"));
$("#flu-abort").addEventListener("click", () => { if (confirm("End this session now?")) fluAct("abort"); });
$("#flu-furigana").addEventListener("change", e => $("#flu-body").classList.toggle("no-furigana", !e.target.checked));

async function fluStart(kind = "daily", reuse = false) {
  show("fluency");
  const resume = flu.sid && flu.v && flu.v.kind === kind && !["done", "aborted"].includes(flu.v.state.phase);
  $("#flu-body").innerHTML = fluLoading(resume ? "Picking up where you left off…" : "Checking what you know…");
  flu.micBlocked = !(await fluMicOpen());
  let v;
  if (resume) v = await api.get(`/api/fluency/sessions/${flu.sid}`);
  else {
    const r = await fetch(`/api/fluency/sessions?kind=${kind}${reuse ? "&reuse=true" : ""}`, { method: "POST" });
    v = await r.json();
    if (!r.ok) { $("#flu-body").innerHTML = `<div class="scene-card">⚠️ ${esc(v.error || "Couldn't start")}</div>`; return; }
    Object.assign(flu, { sid: v.session_id, warm: 0, warmEnd: null, warmMarks: [], pending: [] });
  }
  $("#flu-furigana").checked = state.settings.furigana !== false;
  $("#flu-body").classList.toggle("no-furigana", !$("#flu-furigana").checked);
  fluRender(v);
}

/* leaving the view: stop whatever is playing or recording; the session waits */
function fluLeave() {
  flu.epoch++;
  fluHalt();
  fluMicClose();
}

function fluHalt() {
  flu.timers.forEach(clearInterval);
  flu.offs.forEach(off => off());
  flu.timers = [];
  flu.offs = [];
  if (flu.audio) { flu.audio.pause(); flu.audio = null; }
  if (flu.rec) { const r = flu.rec; flu.rec = null; r.resolve(null); }
}

async function fluAct(action) {
  fluHalt();
  const v = await fluApi("action", { action });
  if (v.error) return;
  fluRender(v);
}

/* ------------------------------------------------------------- rendering */
function fluRender(v) {
  flu.v = v;
  flu.epoch++;
  fluHalt();
  const st = v.state, ph = st.phase, done = ["done", "aborted"].includes(ph);
  const order = FLU_STEPS.map(s => s[0]), now = fluStep(st);
  // a progress check shows only its own steps; daily practice shows the unavailable ones struck out
  const shown = ([p]) => v.kind === "probe" ? fluStepAvailable(st, p) && p !== "tell23"
    : p !== "baseline" && (p !== "feedback" || st.deliveries > 1);
  const rp = v.plan.task === "roleplay";
  const labels = rp ? { tell1: "Run 1", tell23: "Runs 2–3" } : {};
  $("#flu-steps").innerHTML = FLU_STEPS.filter(shown).map(([p, label]) => {
    label = labels[p] || label;
    const cls = p === now ? "now" : !fluStepAvailable(st, p) ? "off" : done || order.indexOf(p) < order.indexOf(now) ? "past" : "";
    return `<span class="${cls}">${label}</span>`;
  }).join("");
  $("#flu-skip").classList.toggle("hidden", done);
  $("#flu-abort").classList.toggle("hidden", done);
  const notes = [];
  if (v.plan.warning) notes.push(v.plan.warning);
  if (flu.micBlocked) notes.push("Microphone blocked: allow it in the browser, then start again. The warm-up still works without it.");
  st.degraded.forEach(d => notes.push(d.detail));
  $("#flu-notice").innerHTML = notes.map(n => `<div class="notice">${icon("info")} ${esc(n)}</div>`).join("");
  ({ warmup: fluWarmup, plan: rp ? fluGoal : fluPlan, deliver: rp ? fluRun : fluDeliver, feedback: fluFeedback,
     baseline: fluDeliver }[ph] || fluSummary)(v);
}

/* resolves on one of the keys or a tap on el */
function fluPress(el, keys) {
  return new Promise(resolve => {
    const off = () => { document.removeEventListener("keydown", key); el.removeEventListener("click", done); };
    const done = () => { off(); resolve(); };
    const key = e => { if (keys.includes(e.key)) { e.preventDefault(); done(); } };
    document.addEventListener("keydown", key);
    el.addEventListener("click", done);
    flu.offs.push(off);
  });
}

/* resolves true / false from the Got it / Missed buttons or the 1 / 2 keys */
function fluMark() {
  return new Promise(resolve => {
    const off = () => document.removeEventListener("keydown", key);
    const pick = ok => { off(); resolve(ok); };
    const key = e => { if (e.key === "1") pick(true); if (e.key === "2") pick(false); };
    document.addEventListener("keydown", key);
    flu.offs.push(off);
    $("#flu-yes").addEventListener("click", () => pick(true));
    $("#flu-no").addEventListener("click", () => pick(false));
  });
}

function fluSay(text, speed = 1.0) {
  return new Promise((resolve, reject) => {
    const a = new Audio(`/api/tts?text=${encodeURIComponent(text)}&voice=${encodeURIComponent(state.settings.voice || "")}&speed=${speed}`);
    flu.audio = a;
    a.onended = () => resolve();
    a.onerror = () => reject(new Error("tts"));
    a.play().catch(reject);
  });
}

/* --------------------------------------------------------------- warm-up */
function fluWarmup(v) {
  const ep = flu.epoch, cfg = v.config, queue = v.plan.warmup;
  flu.warmEnd ||= performance.now() + cfg.warmup_s * 1000;
  $("#flu-body").innerHTML = `
    <div class="flu-card">
      <div class="flu-top"><span>${icon("timer")} <b id="flu-clock"></b></span>
        <span class="sub">Say it in Japanese, out loud, then press <kbd>→</kbd>.</span></div>
      <div id="flu-cue"></div>
      <div id="flu-result" class="flu-result"></div>
    </div>`;
  const clock = () => {
    const left = Math.max(0, flu.warmEnd - performance.now());
    $("#flu-clock").textContent = `${Math.floor(left / 60000)}:${String(Math.floor(left / 1000) % 60).padStart(2, "0")}`;
    return left;
  };
  clock();
  flu.timers.push(setInterval(clock, 250));

  const next = async () => {
    if (ep !== flu.epoch) return;
    if (clock() <= 0 || flu.warm >= queue.length) return fluWarmupDone(ep);
    const index = flu.warm, w = queue[index];
    $("#flu-cue").innerHTML = `<div class="flu-prompt">${esc(w.cue)}</div>`;
    $("#flu-result").innerHTML = `<span class="rec-dot"></span> <span id="flu-status">${flu.micBlocked ? "say it" : "listening…"}</span>
      <button class="btn small" id="flu-next">Answer <kbd>→</kbd></button>`;
    const promptEnd = nowS();
    const pressed = fluPress($("#flu-next"), ["ArrowRight"]);
    let rec = null;
    if (!flu.micBlocked) {
      let moved = false;
      pressed.then(() => { moved = true; fluRecStop(); });
      rec = await fluRecord({ limitS: cfg.warmup_response_s });
      if (ep !== flu.epoch) return;
      if (!moved) $("#flu-status").textContent = "time's up — press";
    }
    await pressed;
    if (ep !== flu.epoch) return;
    // the model: heard and seen, then your own mark
    $("#flu-cue").innerHTML += `<div class="flu-answer">${fluJa(w.tokens, w.answer)}</div>`;
    $("#flu-result").innerHTML = `<button class="btn" id="flu-yes">${icon("check")} Got it <kbd>1</kbd></button>
      <button class="btn" id="flu-no">${icon("x")} Missed <kbd>2</kbd></button>`;
    if (v.plan.tts) fluSay(w.answer).catch(() => {});
    const ok = await fluMark();
    if (ep !== flu.epoch) return;
    flu.warm++;
    flu.warmMarks.push(ok);
    const fd = new FormData();
    fd.append("index", index);
    fd.append("prompt_end", promptEnd + (rec ? rec.offsetS : 0));
    fd.append("marked_ok", ok);
    if (rec) fd.append("audio", new Blob([rec.wav], { type: "audio/wav" }), "a.wav");
    flu.pending.push(fetch(`/api/fluency/sessions/${flu.sid}/warmup`, { method: "POST", body: fd })
      .then(x => x.json()).then(r => {
        // you got it, but nothing was heard: the microphone isn't picking you up (muted, or the wrong one)
        if (ok && rec && r && r.onset_ms == null && !$("#flu-mic-warn")) $("#flu-notice").insertAdjacentHTML("beforeend",
          `<div class="notice" id="flu-mic-warn">${icon("mic")} No speech heard in that answer. Is your microphone on? Watch the meter at the top.</div>`);
      }).catch(() => {}));
    next();
  };
  next();
}

async function fluWarmupDone(ep) {
  flu.timers.forEach(clearInterval);
  flu.timers = [];
  $("#flu-body").innerHTML = fluLoading("Saving your answers…");
  await Promise.allSettled(flu.pending);
  if (ep !== flu.epoch) return;
  const got = flu.warmMarks.filter(Boolean).length;
  $("#flu-body").innerHTML = `<div class="flu-card">
    <div class="flu-top"><b>Warm-up: ${got} of ${flu.warmMarks.length}</b></div>
    <p class="sub">Missed ones come back sooner; slow ones too.</p>
    <div class="flu-controls"><button class="btn primary" id="flu-go">Continue</button></div></div>`;
  $("#flu-go").addEventListener("click", () => fluAct("complete"));
}

/* ------------------------------------------------------------------ plan */
function fluPlan(v) {
  const ep = flu.epoch, p = v.plan.passage, cfg = v.config;
  const end = performance.now() + cfg.plan_s * 1000;
  $("#flu-body").innerHTML = `<div class="flu-card">
    <div class="flu-top"><b>${esc(p.title || "Today's story")}</b><span>${icon("timer")} <b id="flu-clock"></b></span></div>
    <p class="sub">Read it and listen. You'll tell it ${v.kind === "probe" ? "once" : "three times"} in your own words,
      with only the notes on the right.</p>
    <div class="flu-lines">${p.lines.map((l, k) =>
      `<div class="flu-line" data-k="${k}">${fluJa(l.tokens, l.japanese)}${l.cue ? `<span class="flu-cue-note">${esc(l.cue)}</span>` : ""}</div>`).join("")}</div>
    <div class="flu-controls">
      <button class="btn" id="flu-play">${icon("volume-2")} Play again</button>
      <button class="btn primary" id="flu-go">I'm ready</button>
    </div></div>`;
  const clock = () => {
    const left = Math.max(0, end - performance.now());
    $("#flu-clock").textContent = `0:${String(Math.ceil(left / 1000)).padStart(2, "0")}`;
    if (left <= 0) fluAct("complete");
  };
  clock();
  flu.timers.push(setInterval(clock, 250));
  const play = async () => {
    if (!v.plan.tts) return;
    try {
      for (let k = 0; k < p.lines.length; k++) {
        if (ep !== flu.epoch) return;
        $$(".flu-line").forEach(el => el.classList.toggle("now", +el.dataset.k === k));
        await fluSay(p.lines[k].japanese);
      }
    } catch { /* no voice: the text is there */ }
    $$(".flu-line").forEach(el => el.classList.remove("now"));
  };
  $("#flu-play").addEventListener("click", play);
  $("#flu-go").addEventListener("click", () => fluAct("complete"));
  play();
}

/* -------------------------------------------------------------- delivery */
function fluDeliver(v) {
  const ep = flu.epoch, st = v.state, n = st.delivered + 1, limit = v.delivery_limit;
  const listeners = v.plan.listeners || [];
  const who = listeners[(n - 1) % Math.max(listeners.length, 1)] || "your listener";
  // the outline: what to say, so the effort goes into saying it (stories from before cues have none)
  const cues = (v.plan.passage?.lines || []).map(l => l.cue).filter(Boolean);
  const english = st.phase === "baseline", check = v.kind === "probe";
  const title = english ? "Now tell the same story in English" : `Tell ${esc(who)} the story`;
  const hint = english ? "At your normal pace. This is measured once, so your own speaking style isn't counted against your Japanese."
    : check ? "A progress check on a story you haven't practised: no clock, no feedback. Speak as you naturally would."
    : n === 1 ? "In your own words. Keep going; don't stop to fix mistakes."
    : "Same story, new listener, less time. Keep it moving.";
  $("#flu-body").innerHTML = `<div class="flu-card flu-deliver">
    <div class="flu-listener l${(n - 1) % 3}"><span>${esc(english ? "E" : who[0] || "?")}</span></div>
    <div class="flu-top"><b>${title}</b><span class="sub">${icon("timer")} ${limit ? `${Math.round(limit)} seconds` : "no time limit"}</span></div>
    <p class="sub">${hint}</p>
    ${cues.length ? `<ol class="flu-outline">${cues.map(c => `<li>${esc(c)}</li>`).join("")}</ol>` : ""}
    <div class="flu-bar"><div id="flu-bar"></div></div>
    <div class="flu-controls">
      <button class="btn primary" id="flu-go">${icon("mic")} Start</button>
      <button class="btn hidden" id="flu-stop">Done</button>
    </div>
    <div id="flu-result"></div></div>`;
  if (flu.micBlocked) {
    $("#flu-go").disabled = true;
    $("#flu-result").innerHTML = `<p class="sub">Telling needs the microphone.</p>`;
    return;
  }
  $("#flu-stop").addEventListener("click", fluRecStop);
  $("#flu-go").addEventListener("click", async () => {
    $("#flu-go").classList.add("hidden");
    $("#flu-stop").classList.remove("hidden");
    const rec = await fluRecord({ limitS: limit || 600,
      onTick: ms => { if (limit) $("#flu-bar").style.width = `${Math.min(100, ms / limit / 10)}%`; } });
    if (ep !== flu.epoch || !rec) return;
    $("#flu-stop").classList.add("hidden");
    $("#flu-result").innerHTML = fluLoading("Measuring…");
    const fd = new FormData();
    fd.append("audio", new Blob([rec.wav], { type: "audio/wav" }), "a.wav");
    const r = await fetch(`/api/fluency/sessions/${flu.sid}/delivery`, { method: "POST", body: fd }).then(x => x.json());
    if (ep !== flu.epoch) return;
    const used = r.metrics && r.metrics.filled != null ? `${Math.round(r.metrics.filled * 100)}% of the time used` : "Recorded";
    const silent = r.metrics && !r.metrics.speaking_time_s;
    const nextLabel = english ? "Finish"
      : check ? (st.available.includes("baseline") ? "Now in English" : "Finish")
      : n === 1 && st.deliveries > 1 && st.available.includes("feedback") ? "Feedback"
      : n < st.deliveries ? "Next listener" : "See how it went";
    $("#flu-result").innerHTML = (silent ? `<p class="flu-warn">${icon("mic")} No speech in that recording. Check the mic meter at the top.</p>`
      : `<p class="sub">${used}.</p>`) +
      `<button class="btn primary" id="flu-next">${nextLabel}</button>`;
    $("#flu-next").addEventListener("click", () => fluAct("complete"));
  });
}

/* ------------------------------------------------------- guided role-play */
/* The goal card: the situation, the outcome to reach, and a note per turn.
   Planning happens once, before run 1. */
function fluGoal(v) {
  const p = v.plan.passage, m = p.meta || {}, cfg = v.config;
  const end = performance.now() + cfg.plan_s * 1000;
  $("#flu-body").innerHTML = `<div class="flu-card">
    <div class="flu-top"><b>${esc(p.title || "Today's role-play")}</b><span>${icon("timer")} <b id="flu-clock"></b></span></div>
    <p class="sub">${esc(m.setting || "")}${m.partner ? ` · They: ${esc(m.partner)}` : ""}${m.you ? ` · You: ${esc(m.you)}` : ""}</p>
    <div class="flu-goal">${esc(m.goal || "")}</div>
    <p class="sub">They speak first; answer each line aloud. Your notes, one per turn:</p>
    <ol class="flu-outline">${p.turns.map(t => `<li>${esc(t.cue)}</li>`).join("")}</ol>
    <div class="flu-controls"><button class="btn primary" id="flu-go">I'm ready</button></div></div>`;
  const clock = () => {
    const left = Math.max(0, end - performance.now());
    $("#flu-clock").textContent = `0:${String(Math.ceil(left / 1000)).padStart(2, "0")}`;
    if (left <= 0) fluAct("complete");
  };
  clock();
  flu.timers.push(setInterval(clock, 250));
  $("#flu-go").addEventListener("click", () => fluAct("complete"));
}

/* One run: the partner speaks, you answer aloud (→ when done), turn by turn.
   Response time runs from the end of their line to your first sound. */
function fluRun(v) {
  const ep = flu.epoch, st = v.state, run = st.delivered + 1, p = v.plan.passage, cfg = v.config;
  const who = (p.meta && p.meta.partner) || "Partner";
  $("#flu-body").innerHTML = `<div class="flu-card">
    <div class="flu-top"><b>Run ${run} of ${st.deliveries}</b><span class="sub">${esc(p.meta?.goal || "")}</span></div>
    <div id="flu-chat" class="flu-chat"></div>
    <div id="flu-result" class="flu-result"></div></div>`;
  if (flu.micBlocked) {
    $("#flu-result").innerHTML = `<p class="sub">A role-play needs the microphone.</p>`;
    return;
  }
  const pending = [];
  const go = async () => {
    for (let k = 0; k < p.turns.length; k++) {
      if (ep !== flu.epoch) return;
      const t = p.turns[k];
      $("#flu-chat").insertAdjacentHTML("beforeend",
        `<div class="flu-line partner"><b>${esc(who)}</b> ${fluJa(t.tokens, t.partner)}</div>`);
      $("#flu-result").innerHTML = `<span class="sub">${icon("volume-2")} listening…</span>`;
      if (v.plan.tts) { try { await fluSay(t.partner); } catch { /* no voice: read it */ } }
      if (ep !== flu.epoch) return;
      $("#flu-result").innerHTML = `<span class="rec-dot"></span> <span id="flu-status">your turn: <b>${esc(t.cue)}</b></span>
        <button class="btn small" id="flu-next">Done <kbd>→</kbd></button>`;
      const promptEnd = nowS();
      let moved = false;
      const pressed = fluPress($("#flu-next"), ["ArrowRight"]);
      pressed.then(() => { moved = true; fluRecStop(); });
      const rec = await fluRecord({ limitS: cfg.roleplay_answer_s });
      if (ep !== flu.epoch || !rec) return;
      if (!moved) { $("#flu-status").textContent = "time's up — press"; await pressed; }
      if (ep !== flu.epoch) return;
      $("#flu-chat").insertAdjacentHTML("beforeend", `<div class="flu-line you"><b>You</b> <span class="sub">(answered)</span></div>`);
      const fd = new FormData();
      fd.append("idx", k);
      fd.append("prompt_end", promptEnd + rec.offsetS);
      fd.append("audio", new Blob([rec.wav], { type: "audio/wav" }), "a.wav");
      pending.push(fetch(`/api/fluency/sessions/${flu.sid}/turn`, { method: "POST", body: fd }).then(x => x.json()).catch(() => ({})));
    }
    $("#flu-result").innerHTML = fluLoading("Measuring…");
    const rs = await Promise.all(pending);
    if (ep !== flu.epoch) return;
    const lat = rs.map(r => r.latency_ms).filter(x => x != null).sort((a, b) => a - b);
    const med = lat.length ? (lat[Math.floor(lat.length / 2)] / 1000).toFixed(1) : null;
    const next = run === 1 && st.deliveries > 1 && st.available.includes("feedback") ? "Feedback"
      : run < st.deliveries ? "Next run" : "See how it went";
    $("#flu-result").innerHTML = `<p class="sub">${med ? `Typical response time: <b>${med} s</b>.` : "No answers heard."}
      ${lat.length < p.turns.length ? ` ${p.turns.length - lat.length} answer(s) had no speech: check the mic meter.` : ""}</p>
      <button class="btn primary" id="flu-go">${next}</button>`;
    $("#flu-go").addEventListener("click", () => fluAct("complete"));
  };
  go();
}

/* run 1 in feedback: each partner line, then what you said and how fast */
function fluTurnsTranscript(r) {
  return `<div class="flu-chat">${r.turns.map(t => `<div class="flu-line partner">${fluJa(t.partner_tokens, t.partner)}</div>
      <div class="flu-line you"><b>You</b> ${t.said != null ? esc(t.said || "…") : `<span class="sub">(not clear enough to show)</span>`}
        ${t.latency_ms != null ? `<span class="flu-pause">${(t.latency_ms / 1000).toFixed(1)}s</span>` : ""}</div>`).join("")}</div>
    <p class="sub">The small number is how long you took to start answering.</p>`;
}

/* -------------------------------------------------------------- feedback */
/* After telling 1 only: the transcript with pauses marked, then at most two
   targets, each a prompt first (hear yourself, try again), the model after. */
async function fluFeedback(v) {
  const ep = flu.epoch;
  $("#flu-body").innerHTML = fluLoading("Looking at your first telling…");
  const r = await api.get(`/api/fluency/sessions/${flu.sid}/feedback`);
  if (ep !== flu.epoch) return;
  if (r.error) { $("#flu-body").innerHTML = `<div class="scene-card">⚠️ ${esc(r.error)}</div>`; return; }
  const pausesAfter = {};
  r.pauses.forEach(p => { if (p.after != null) pausesAfter[p.after] = p; });
  const mark = p => `<span class="flu-pause ${p.location === "mid" ? "mid" : ""}" title="${p.location === "mid"
    ? "a pause inside a clause" : "a pause between clauses"}">${(p.ms / 1000).toFixed(1)}s</span>`;
  const transcript = r.turns ? fluTurnsTranscript(r) : r.words.length
    ? `<p class="flu-transcript">${r.words.map((w, k) => esc(w) + (pausesAfter[k] ? mark(pausesAfter[k]) : "")).join("")}</p>
       <p class="sub">Highlighted: pauses inside a clause, where a word or the next piece of the sentence didn't
         come. Pauses between sentences are normal planning.</p>`
    : `<p class="sub">The recording wasn't clear enough to correct anything, so here's your timing only:
         ${r.pause_count} pauses${r.mid_clause_pauses_per_min != null ? `, ${(+r.mid_clause_pauses_per_min).toFixed(1)} inside clauses per minute` : ""}.</p>`;
  const note = { none: r.turns ? "Nothing that needs fixing. Run it again and keep it moving."
                         : "Nothing that needs fixing. Tell it again and keep it moving.",
                 llm_down: "Corrections aren't available right now (no connection to Claude).",
                 unsure: "" }[r.status] ?? "";
  $("#flu-body").innerHTML = `<div class="flu-card">
    <div class="flu-top"><b>${r.turns ? "Your first run" : "Your first telling"}</b></div>
    ${transcript}
    <div id="flu-targets">${note ? `<p>${esc(note)}</p>` : ""}</div>
    <div class="flu-controls"><button class="btn primary ${r.targets.length ? "hidden" : ""}" id="flu-go">Tell it again</button></div></div>`;
  $("#flu-go").addEventListener("click", () => fluAct("complete"));

  for (let k = 0; k < r.targets.length; k++) {
    if (ep !== flu.epoch) return;
    const t = r.targets[k];
    $("#flu-targets").innerHTML = `<div class="flu-target">
      <div class="flu-kind">${k + 1} of ${r.targets.length}</div>
      <div class="flu-prompt">${esc(t.cue)}</div>
      <p class="sub">You said: 「${esc(t.said)}」</p>
      <div class="flu-controls">
        ${t.clip ? `<button class="btn" id="flu-hear">${icon("volume-2")} Hear yourself</button>` : ""}
        <button class="btn primary" id="flu-try">Say it again, then <kbd>→</kbd></button>
      </div>
      <div id="flu-model"></div></div>`;
    if (t.clip) {
      const url = `/api/fluency/sessions/${flu.sid}/clip?start=${t.clip.start}&end=${t.clip.end}` +
        (t.turn != null ? `&turn=${t.turn}` : "");
      $("#flu-hear").addEventListener("click", () => { const a = new Audio(url); flu.audio = a; a.play().catch(() => {}); });
    }
    await fluPress($("#flu-try"), ["ArrowRight"]);
    if (ep !== flu.epoch) return;
    $("#flu-try").classList.add("hidden");
    $("#flu-model").innerHTML = `<div class="flu-answer">${fluJa(t.model_tokens, t.model)}</div>
      <p class="sub">${esc(t.english)}${t.why ? ` · ${esc(t.why)}` : ""}</p>
      <p class="sub">Was this a real mistake?
        <button class="btn small" id="flu-yes">${icon("check")} Yes <kbd>1</kbd></button>
        <button class="btn small" id="flu-no">${icon("x")} No, misheard or fine <kbd>2</kbd></button></p>`;
    if (v.plan.tts) fluSay(t.model).catch(() => {});
    const right = await fluMark();
    if (ep !== flu.epoch) return;
    fluApi(`feedback/${k}`, { right });
  }
  if (r.targets.length) {
    $("#flu-targets").innerHTML = `<p>${r.turns ? "That's it. Run it again: same goal, keep it moving."
      : "That's it. Tell it again, new listener, less time."}</p>`;
    $("#flu-go").classList.remove("hidden");
  }
}

/* --------------------------------------------------------------- summary */
function fluSummary(v) {
  fluMicClose();
  if (v.kind === "probe") return fluCheckSummary(v);
  const s = v.summary || {}, ds = s.deliveries || [], w = s.warmup || {}, fd = s.first_delivery_s;
  const f = (x, d, k) => x == null ? "–" : k === "filled" ? `${Math.round(x * 100)}%` : (+x).toFixed(d);
  $("#flu-body").innerHTML = `<div class="flu-card">
    <div class="flu-top"><b>${s.outcome === "aborted" ? "Session ended" : "Session complete"}</b></div>
    ${w.answers ? `<p>Warm-up: <b>${w.got} of ${w.answers}</b></p>` : ""}
    ${ds.length ? `<table class="flu-metrics"><tr><th></th>${ds.map(d => `<th>${v.plan.task === "roleplay" ? "Run" : "Telling"} ${d.n}</th>`).join("")}</tr>` +
      FLU_SUMMARY.filter(([k]) => ds.some(x => x[k] != null)).map(([k, l, u, d]) => `<tr><td>${l}${u ? ` (${u})` : ""}</td>${ds.map(x =>
        `<td>${f(k === "median_latency_ms" && x[k] != null ? x[k] / 1000 : x[k], d, k)}</td>`).join("")}</tr>`).join("") +
      `</table><p class="sub">Practice gains within one session, not progress: progress is measured on stories you haven't practised.
        Fewer mid-clause pauses and a higher articulation rate are better.</p>` : ""}
    ${fd && fd.after !== fd.before ? `<p class="sub">Next time the first telling gets ${Math.round(fd.after)} seconds (was ${Math.round(fd.before)}).</p>` : ""}
    <div class="flu-controls">${fluNextButton()}</div></div>`;
  $("#flu-home").addEventListener("click", () => { flu.sid = null; show(planReturn()); });
}

/* after a session's part: back to the guide (in a session) or Home */
const fluNextButton = () => planActive()
  ? `<button class="btn primary" id="flu-home">${icon("send-horizontal")} Continue the session</button>`
  : `<button class="btn primary" id="flu-home">Home</button>`;

/* a progress check: its one telling is a point on the progress chart */
function fluCheckSummary(v) {
  const s = v.summary || {}, d = (s.deliveries || []).find(x => x.n === 1);
  const f = (x, k) => x == null ? "–" : (+x).toFixed(k);
  $("#flu-body").innerHTML = `<div class="flu-card">
    <div class="flu-top"><b>${s.outcome === "aborted" ? "Progress check ended" : "Progress check done"}</b></div>
    ${d ? `<p>Mid-clause pauses: <b>${f(d.mid_clause_pauses_per_min, 1)}</b> per minute ·
      Articulation rate: <b>${f(d.articulation_rate, 2)}</b> morae/s</p>
      <p class="sub">This is a point on your progress chart. The next check is in 14 days.</p>` : ""}
    <div class="flu-controls">${fluNextButton()}
      <button class="btn" id="flu-progress">See progress</button></div></div>`;
  $("#flu-home").addEventListener("click", () => { flu.sid = null; show(planReturn()); });
  $("#flu-progress").addEventListener("click", () => { flu.sid = null; show("progress"); });
}

/* ------------------------------------------------------------ recording */
async function fluMicOpen() {
  if (flu.mic) return true;
  try {
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
    const ctx = new AudioContext();
    const src = ctx.createMediaStreamSource(stream);
    // 4096-sample blocks; a recording's true start is worked out in fluRecProcess
    const proc = ctx.createScriptProcessor(4096, 1, 1);
    proc.onaudioprocess = ev => fluRecProcess(new Float32Array(ev.inputBuffer.getChannelData(0)));
    src.connect(proc); proc.connect(ctx.destination);
    flu.mic = { stream, ctx, proc, rate: ctx.sampleRate };
    return true;
  } catch { return false; }
}

function fluMicClose() {
  if (!flu.mic) return;
  try {
    flu.mic.proc.disconnect();
    flu.mic.stream.getTracks().forEach(t => t.stop());
    flu.mic.ctx.close();
  } catch { /* already closed */ }
  flu.mic = null;
  fluMeter(0, false);
}

/* the mic meter in the header: you can see it's hearing you */
function fluMeter(rms, recording) {
  const db = rms > 0 ? 20 * Math.log10(rms) : -100;                 // −60 dB … 0 dB → 0 … 100%
  document.querySelectorAll(".flu-level").forEach(el => {          // the session's and the extras' meters
    el.classList.toggle("rec", recording);
    el.firstElementChild.style.width = `${Math.max(0, Math.min(100, (db + 60) / 60 * 100))}%`;
  });
}

/* record from now until fluRecStop() or the hard limit; resolves with
   {wav (16 kHz), offsetS}, or null if cancelled. offsetS: where the recording
   really starts relative to now (audio arrives in blocks). */
function fluRecord({ limitS, onTick = null }) {
  if (flu.mic && flu.mic.ctx.state === "suspended") flu.mic.ctx.resume();
  return new Promise(resolve => {
    flu.rec = { chunks: [], t0: performance.now(), limitMs: limitS * 1000, onTick, resolve };
  });
}

function fluRecProcess(buf) {
  const m = flu.mic, r = flu.rec;
  let sum = 0;
  for (let i = 0; i < buf.length; i++) sum += buf[i] * buf[i];
  fluMeter(Math.sqrt(sum / buf.length), !!r);
  if (!r) return;
  const ms = (buf.length / m.rate) * 1000;
  if (!r.chunks.length) r.startAt = performance.now() - ms;          // this block began one block ago
  r.chunks.push(buf);
  const elapsed = performance.now() - r.t0;
  if (r.onTick) r.onTick(elapsed);
  if (elapsed >= r.limitMs) fluRecStop();            // the hard limit: recording stops here
}

function fluRecStop() {
  const r = flu.rec;
  if (!r || !flu.mic) return;
  flu.rec = null;
  r.resolve(r.chunks.length ? { wav: encodeWav(r.chunks, flu.mic.rate), offsetS: (r.startAt - r.t0) / 1000 } : null);
}

function encodeWav(chunks, inRate) {
  const len = chunks.reduce((a, c) => a + c.length, 0);
  const input = new Float32Array(len);
  let off = 0;
  chunks.forEach(c => { input.set(c, off); off += c.length; });
  const outRate = 16000, ratio = inRate / outRate, outLen = Math.floor(len / ratio);   // downsample to 16 kHz
  const pcm = new Int16Array(outLen);
  for (let i = 0; i < outLen; i++) pcm[i] = Math.max(-1, Math.min(1, input[Math.floor(i * ratio)])) * 0x7fff;
  const buf = new ArrayBuffer(44 + pcm.length * 2), dv = new DataView(buf);
  const ws = (o, s) => { for (let i = 0; i < s.length; i++) dv.setUint8(o + i, s.charCodeAt(i)); };
  ws(0, "RIFF"); dv.setUint32(4, 36 + pcm.length * 2, true); ws(8, "WAVE");
  ws(12, "fmt "); dv.setUint32(16, 16, true); dv.setUint16(20, 1, true);
  dv.setUint16(22, 1, true); dv.setUint32(24, outRate, true);
  dv.setUint32(28, outRate * 2, true); dv.setUint16(32, 2, true); dv.setUint16(34, 16, true);
  ws(36, "data"); dv.setUint32(40, pcm.length * 2, true);
  new Int16Array(buf, 44).set(pcm);
  return buf;
}
