/* Kaiwa — fluency session (R6): warm-up → listen → questions → retell ×3 → talk.
   The server runs the state machine (server/fluency/session.py); this renders
   whichever phase it's in. Latency: recording starts the moment a prompt ends
   (text shown, audio finished), so voice onset in the recording is the latency. */
"use strict";

const flu = {
  sid: null, v: null, epoch: 0,   // epoch: bumped on every render, so stale async steps stop
  mic: null, rec: null, audio: null, timers: [], offs: [],   // offs: listeners to remove on re-render
  drill: 0, order: null, warmupEnd: null, question: 0, lastReply: null,   // order: drill queue → plan index
  results: [], pending: [],      // warm-up results, shown together when it ends
};
const FLU_PHASES = [["warmup", "Warm-up"], ["listening", "Listen"], ["comprehension", "Questions"],
                    ["retell", "Retell"], ["exchange", "Talk"]];
const FLU_METRICS = [   // [key, label, unit, digits]
  ["speech_rate", "Speech rate", " morae/s", 2],
  ["mean_length_of_run", "Mean run", " morae", 1],
  ["silent_pause_count", "Silent pauses", "", 0],
];
const nowS = () => Date.now() / 1000;
const fluApi = (path, body) => api.post(`/api/fluency/sessions/${flu.sid}/${path}`, body);
const fluLoading = msg => `<div class="scene-card loading">${icon("loader", "spin")} ${esc(msg)}</div>`;
/* Japanese with furigana (display tokens from the server), or plain text */
const fluJa = (tokens, text) => tokens && tokens.length ? renderTokens(tokens) : esc(text || "");
/* a recording with no speech in it: say so, with the level, instead of "wrong" */
function fluMicWarning(a) {
  if (!a || a.speech_s > 0) return "";
  return `<span class="flu-warn">${icon("mic")} No speech in that recording (peak ${a.peak_db ?? "–"} dB). Check the mic meter at the top.</span>`;
}

$("#card-fluency").addEventListener("click", fluStart);
$("#flu-back").addEventListener("click", () => show("home"));
$("#flu-skip").addEventListener("click", () => fluAct("skip"));
$("#flu-abort").addEventListener("click", () => { if (confirm("End this session now?")) fluAct("abort"); });
$("#flu-furigana").addEventListener("change", e => $("#flu-body").classList.toggle("no-furigana", !e.target.checked));

async function fluStart() {
  if (state.session) return guardActiveSession(fluStart);   // a chat is open: report or discard it first
  show("fluency");
  const resume = flu.sid && flu.v && !["done", "aborted"].includes(flu.v.state.phase);
  $("#flu-body").innerHTML = fluLoading(resume ? "Picking up where you left off…" : "Picking what to practice…");
  const micOk = await fluMicOpen();
  let v;
  if (resume) v = await api.get(`/api/fluency/sessions/${flu.sid}`);
  else {
    const r = await fetch("/api/fluency/sessions", { method: "POST" });
    v = await r.json();
    if (!r.ok) { $("#flu-body").innerHTML = `<div class="scene-card">⚠️ ${esc(v.error || "Couldn't start")}</div>`; return; }
    Object.assign(flu, { sid: v.session_id, drill: 0, order: null, warmupEnd: null, question: 0, lastReply: null,
                         results: [], pending: [] });
  }
  flu.micBlocked = !micOk;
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
  const ph = v.state.phase, done = ["done", "aborted"].includes(ph);
  $("#flu-steps").innerHTML = FLU_PHASES.map(([p, label]) => {
    const cls = p === ph ? "now" : !v.state.available.includes(p) ? "off"
      : FLU_PHASES.findIndex(x => x[0] === p) < FLU_PHASES.findIndex(x => x[0] === ph) || done ? "past" : "";
    return `<span class="${cls}">${label}</span>`;
  }).join("");
  $("#flu-skip").classList.toggle("hidden", done);
  $("#flu-abort").classList.toggle("hidden", done);
  const notes = [];
  if (v.plan.warning) notes.push(v.plan.warning);
  if (flu.micBlocked) notes.push("Microphone blocked — answers are self-checked, and retelling needs the mic.");
  v.state.degraded.forEach(d => notes.push(`${d.subsystem.toUpperCase()}: ${d.detail}`));
  $("#flu-notice").innerHTML = notes.map(n => `<div class="notice">${icon("info")} ${esc(n)}</div>`).join("");
  const phase = { warmup: fluWarmup, listening: fluListen, comprehension: fluQuestions,
                  retell: fluRetell, exchange: fluExchange }[ph];
  phase ? phase(v) : fluSummary(v);
}

/* while the scene is being written in the background, keep the plan fresh */
function fluPollPlan(onReady) {
  const ep = flu.epoch;
  const t = setInterval(async () => {
    const v = await api.get(`/api/fluency/sessions/${flu.sid}`);
    if (ep !== flu.epoch) return clearInterval(t);
    flu.v.plan = v.plan;
    if (v.plan.ready) { clearInterval(t); onReady(v); }
  }, 2500);
  flu.timers.push(t);
}

/* --------------------------------------------------------------- warm-up */
function fluWarmup(v) {
  const ep = flu.epoch, cfg = v.config;
  flu.warmupEnd ||= performance.now() + cfg.warmup_s * 1000;
  $("#flu-body").innerHTML = `
    <div class="flu-card">
      <div class="flu-top"><span>${icon("timer")} <b id="flu-clock"></b></span>
        <span class="sub">Say the Japanese, out loud, as fast as you can.</span></div>
      <div id="flu-cue" class="flu-cue"></div>
      <div id="flu-result" class="flu-result"></div>
    </div>`;
  const clock = () => {
    const left = Math.max(0, flu.warmupEnd - performance.now());
    $("#flu-clock").textContent = `${Math.floor(left / 60000)}:${String(Math.floor(left / 1000) % 60).padStart(2, "0")}`;
    return left;
  };
  clock();
  flu.timers.push(setInterval(clock, 250));
  flu.order ||= v.plan.drills.map((_, k) => k);
  if (!v.plan.ready) fluPollPlan(nv => {        // grammar drills arrive with the scene: work them in soon
    const have = new Set(flu.order);
    const fresh = nv.plan.drills.map((_, k) => k).filter(k => !have.has(k));
    fresh.forEach((k, j) => flu.order.splice(flu.drill + 1 + 2 * j, 0, k));   // every other prompt
  });
  const spoken = v.plan.asr && !flu.micBlocked;

  const next = async () => {
    if (ep !== flu.epoch) return;
    if (clock() <= 0 || flu.drill >= flu.order.length) return fluWarmupDone(ep);
    const index = flu.order[flu.drill], d = flu.v.plan.drills[index];
    $("#flu-cue").innerHTML = `<div class="flu-kind">${d.kind === "grammar" ? esc(d.label) : "word"}</div>
      <div class="flu-prompt">${esc(d.cue)}</div>`;
    $("#flu-result").innerHTML = spoken
      ? `<span class="rec-dot"></span> <span id="flu-status">listening… say it, then press</span>
         <button class="btn small" id="flu-nextw">Next <kbd>→</kbd></button>`
      : `<span class="sub">Say it aloud, then press <kbd>→</kbd> or tap here.</span>`;
    const promptEnd = nowS();
    const fd = new FormData();
    fd.append("index", index);
    fd.append("prompt_end", promptEnd);
    const post = () => fetch(`/api/fluency/sessions/${flu.sid}/drill`, { method: "POST", body: fd }).then(x => x.json());
    if (spoken) {
      // you move on: → ends the recording (or the time limit does, and → still moves on)
      let moved = false;
      const pressed = fluPress($("#flu-nextw"), ["ArrowRight"]);
      pressed.then(() => { moved = true; fluRecStop(); });
      const rec = await fluRecord({ limitS: cfg.drill_response_s });
      if (ep !== flu.epoch || !rec) return;
      if (!moved) $("#flu-status").textContent = "time's up — press";
      flu.drill++;
      fd.set("prompt_end", promptEnd + rec.offsetS);
      fd.append("audio", new Blob([rec.wav], { type: "audio/wav" }), "a.wav");
      // recognition takes a moment: the next prompt comes at once; results are shown at the end
      flu.pending.push(post().then(r => {
        if (r.asr_failed) {                        // self-checked from here on
          if (ep === flu.epoch) { flu.v.plan.asr = false; fluRender(flu.v); }
          return;
        }
        flu.results.push(r);
      }));
      await pressed;
      if (ep !== flu.epoch) return;
      next();
    } else {
      await fluPress($("#flu-result"), ["ArrowRight", " ", "Enter"]);
      if (ep !== flu.epoch) return;
      fd.append("onset_s", nowS() - promptEnd);
      fd.append("correct", await fluSelfCheck(d));
      if (ep !== flu.epoch) return;
      flu.drill++;
      flu.results.push(await post());
      if (ep !== flu.epoch) return;
      next();
    }
  };
  next();
}

/* the warm-up is over: every result in one table, then on to the scene */
async function fluWarmupDone(ep) {
  flu.timers.forEach(clearInterval);       // the clock and plan polling belong to the drill screen
  flu.timers = [];
  const total = flu.pending.length;
  const progress = () => {
    const done = flu.results.length;
    $("#flu-body").innerHTML = fluLoading(`Checking your answers… ${Math.min(done, total)} of ${total}`);
  };
  progress();
  flu.timers.push(setInterval(progress, 500));
  await Promise.allSettled(flu.pending);   // a failed request mustn't hold the screen
  if (ep !== flu.epoch) return;
  flu.timers.forEach(clearInterval);
  flu.timers = [];
  const rs = flu.results;
  const right = rs.filter(r => r.correct).length;
  const lat = rs.filter(r => r.correct).map(r => r.latency_ms).sort((a, b) => a - b);
  const median = lat.length ? lat[Math.floor(lat.length / 2)] / 1000 : null;
  const row = r => {
    const heard = r.transcript == null ? "<span class='sub'>self-checked</span>"
      : r.heard ? esc(r.transcript || "…") : fluMicWarning(r.audio) || "<span class='sub'>no answer</span>";
    return `<tr><td>${esc(r.cue || "")}</td><td>${fluJa(r.answer_tokens, r.answer)}</td><td>${heard}</td>
      <td class="${r.correct ? "good" : "miss"}">${icon(r.correct ? "check" : "x")}</td>
      <td>${r.heard === false ? "–" : (r.latency_ms / 1000).toFixed(2) + " s"}</td></tr>`;
  };
  $("#flu-body").innerHTML = `<div class="flu-card">
    <div class="flu-top"><b>Warm-up: ${right} of ${rs.length}</b>
      <span class="sub">${median == null ? "" : `median ${median.toFixed(2)} s when right`}</span></div>
    <table class="flu-metrics flu-drills"><tr><th>Cue</th><th>Answer</th><th>Heard</th><th></th><th>Time</th></tr>
      ${rs.map(row).join("")}</table>
    <div class="flu-controls"><button class="btn primary" id="flu-next">Continue</button></div></div>`;
  $("#flu-next").addEventListener("click", () => fluAct("complete"));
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

function fluSelfCheck(d) {
  return new Promise(resolve => {
    $("#flu-result").innerHTML = `<span class="flu-answer">${fluJa(d.answer_tokens, d.answer)}</span>
      <button class="btn small" id="flu-yes">${icon("check")} Got it</button>
      <button class="btn small" id="flu-no">${icon("x")} Missed</button>`;
    $("#flu-yes").addEventListener("click", () => resolve(true));
    $("#flu-no").addEventListener("click", () => resolve(false));
  });
}

/* ------------------------------------------------------------- listening */
function fluListen(v) {
  if (!v.plan.ready) {
    $("#flu-body").innerHTML = fluLoading("Writing your scene…");
    return fluPollPlan(async () => fluRender(await api.get(`/api/fluency/sessions/${flu.sid}`)));
  }
  const ep = flu.epoch, sc = v.plan.scene;
  fluApi("present");                       // exposures: logged once, server-side
  const lines = sc.lines.map((l, k) => `<div class="flu-line" data-k="${k}"><b>${esc(l.speaker)}</b> ${fluJa(l.tokens, l.japanese)}</div>`).join("");
  const shownText = v.config.scene_text_shown;
  if (v.plan.listen_mode === "text") {     // no voice engine: read it instead
    $("#flu-body").innerHTML = `<div class="flu-card">
      <div class="flu-top"><b>${esc(sc.title || "")}</b><span class="sub">Read it once, at a comfortable pace.</span></div>
      <div class="flu-lines">${lines}</div>
      <button class="btn primary" id="flu-next">Done reading</button></div>`;
    const shown = nowS();
    $("#flu-next").addEventListener("click", async () => {
      await fluApi("read", { displayed_ts: shown, done_ts: nowS() });
      fluAct("complete");
    });
    return;
  }
  $("#flu-body").innerHTML = `<div class="flu-card">
    <div class="flu-top"><b>${esc(sc.title || "")}</b><span class="sub">${icon("volume-2")} ${v.playback_rate.toFixed(2)}× speed</span></div>
    <p class="sub">Listen for what happens.</p>
    <div class="flu-controls">
      <button class="btn primary" id="flu-play">${icon("volume-2")} Play</button>
      <label class="mini-toggle"><input type="checkbox" id="flu-reveal" ${shownText ? "checked" : ""}><span>Show text</span></label>
      <button class="btn" id="flu-next" disabled>Continue</button>
    </div>
    <div class="flu-lines ${shownText ? "" : "hidden"}" id="flu-lines">${lines}</div></div>`;
  $("#flu-reveal").addEventListener("change", e => $("#flu-lines").classList.toggle("hidden", !e.target.checked));
  $("#flu-next").addEventListener("click", () => fluAct("complete"));
  $("#flu-play").addEventListener("click", async () => {
    $("#flu-play").disabled = true;
    try {
      for (let k = 0; k < sc.lines.length; k++) {
        if (ep !== flu.epoch) return;
        $$(".flu-line").forEach(el => el.classList.toggle("now", +el.dataset.k === k));
        const l = sc.lines[k];
        await fluSay(l.japanese, v.plan.voices[l.speaker], v.playback_rate);
      }
    } catch {
      if (ep !== flu.epoch) return;
      return fluRender(await fluApi("failure", { subsystem: "tts", detail: "the scene audio didn't play" }));
    }
    $$(".flu-line").forEach(el => el.classList.remove("now"));
    $("#flu-play").disabled = false;
    $("#flu-play").innerHTML = `${icon("volume-2")} Play again`;
    $("#flu-next").disabled = false;
    $("#flu-next").classList.add("primary");
  });
}

function fluSay(text, voice, speed) {
  return new Promise((resolve, reject) => {
    const a = new Audio(`/api/tts?text=${encodeURIComponent(text)}&voice=${encodeURIComponent(voice || "")}&speed=${speed}`);
    flu.audio = a;
    a.onended = () => resolve();
    a.onerror = () => reject(new Error("tts"));
    a.play().catch(reject);
  });
}

/* --------------------------------------------------------- comprehension */
function fluQuestions(v) {
  const ep = flu.epoch, qs = v.plan.questions;
  if (flu.question >= qs.length) return fluAct("complete");
  const q = qs[flu.question];
  $("#flu-body").innerHTML = `<div class="flu-card">
    <div class="flu-top"><b>Question ${flu.question + 1} of ${qs.length}</b><span class="sub">Answer as fast as you can.</span></div>
    <div class="flu-prompt">${fluJa(q.question_tokens, q.question)}</div>
    <div class="flu-options">${q.options.map((o, k) =>
      `<button class="btn flu-opt" data-k="${k}"><kbd>${k + 1}</kbd> <span>${fluJa(q.option_tokens?.[k], o)}</span></button>`).join("")}</div></div>`;
  const shown = nowS();
  let answered = false;
  const choose = async k => {
    if (answered) return;
    answered = true;
    const r = await fluApi("answer", { index: flu.question, choice: k, prompt_end: shown, onset: nowS() });
    if (ep !== flu.epoch) return;
    $$(".flu-opt").forEach(b => {
      b.disabled = true;
      if (+b.dataset.k === r.answer) b.classList.add("right");
      else if (+b.dataset.k === k) b.classList.add("wrong");
    });
    flu.question++;
    setTimeout(() => { if (ep === flu.epoch) { fluHalt(); fluQuestions(flu.v); } }, 1100);
  };
  const key = e => { const k = +e.key - 1; if (k >= 0 && k < q.options.length) choose(k); };
  document.addEventListener("keydown", key);
  flu.offs.push(() => document.removeEventListener("keydown", key));
  $$(".flu-opt").forEach(b => b.addEventListener("click", () => choose(+b.dataset.k)));
}

/* ---------------------------------------------------------------- retell */
function fluRetell(v) {
  const ep = flu.epoch, n = v.state.retell + 1, total = v.config.retell_limits_s.length, limit = v.retell_limit;
  $("#flu-body").innerHTML = `<div class="flu-card">
    <div class="flu-top"><b>Retell ${n} of ${total}</b><span class="sub">${icon("timer")} ${limit} seconds</span></div>
    <p>Tell what happened in <b>${esc(v.plan.scene?.title || "the scene")}</b>, in Japanese, in your own words.
      ${n > 1 ? "Same story again — less time, so keep it moving." : "Keep talking; don't stop to fix mistakes."}</p>
    <div class="flu-bar"><div id="flu-bar"></div></div>
    <div class="flu-controls">
      <button class="btn primary" id="flu-go">${icon("mic")} Start</button>
      <button class="btn hidden" id="flu-stop">Done</button>
    </div>
    <div id="flu-result"></div></div>`;
  if (flu.micBlocked) {
    $("#flu-go").disabled = true;
    $("#flu-result").innerHTML = `<p class="sub">Retelling needs the microphone — skip this part, or allow the mic and start again.</p>`;
    return;
  }
  $("#flu-stop").addEventListener("click", fluRecStop);
  $("#flu-go").addEventListener("click", async () => {
    $("#flu-go").classList.add("hidden");
    $("#flu-stop").classList.remove("hidden");
    const promptEnd = nowS();
    const rec = await fluRecord({ limitS: limit, onTick: ms => { $("#flu-bar").style.width = `${Math.min(100, ms / limit / 10)}%`; } });
    if (ep !== flu.epoch || !rec) return;
    $("#flu-stop").classList.add("hidden");
    $("#flu-result").innerHTML = fluLoading("Measuring…");
    const fd = new FormData();
    fd.append("prompt_end", promptEnd + rec.offsetS);
    fd.append("audio", new Blob([rec.wav], { type: "audio/wav" }), "a.wav");
    const r = await fetch(`/api/fluency/sessions/${flu.sid}/retell`, { method: "POST", body: fd }).then(x => x.json());
    if (ep !== flu.epoch) return;
    $("#flu-result").innerHTML = (fluMicWarning(r.audio) ? `<p>${fluMicWarning(r.audio)}</p>`
      : r.metrics ? fluMetricsHTML(r.metrics, r.previous)
      : `<p class="sub">No measurements this time (speech recognition unavailable).</p>`) +
      (r.transcript ? `<p class="flu-heard">Heard: ${esc(r.transcript)}</p>` : "") +
      `<button class="btn primary" id="flu-next">${n < total ? "Next retell" : "Continue"}</button>`;
    $("#flu-next").addEventListener("click", () => fluAct("complete"));
  });
}

function fluMetricsHTML(m, prev) {
  const f = (x, d) => x == null ? "–" : (+x).toFixed(d);
  return `<table class="flu-metrics">${FLU_METRICS.map(([k, label, unit, d]) =>
    `<tr><td>${label}</td><td>${prev ? `${f(prev[k], d)} → ` : ""}<b>${f(m[k], d)}</b>${unit}</td></tr>`).join("")}</table>`;
}

/* -------------------------------------------------------------- exchange */
async function fluExchange(v) {
  const ep = flu.epoch, ex = v.plan.exchange, cfg = v.config;
  const log = v.plan.exchange_log || [];
  const prompt = v.state.turn === 0 ? ex.question : (flu.lastReply || (log.length ? log[log.length - 1][1] : ex.question));
  const promptTokens = v.state.turn === 0 ? ex.tokens : prompt === flu.lastReply ? flu.lastReplyTokens : null;
  $("#flu-body").innerHTML = `<div class="flu-card">
    <div class="flu-top"><b>Talk with ${esc(ex.speaker)}</b><span class="sub">Turn ${v.state.turn + 1} of ${cfg.exchange_turns}</span></div>
    <div class="flu-line"><b>${esc(ex.speaker)}</b> <span id="flu-q" class="hidden">${promptTokens ? renderTokens(promptTokens) : esc(prompt)}</span>
      <label class="mini-toggle"><input type="checkbox" id="flu-reveal"><span>Show text</span></label></div>
    <div id="flu-result" class="flu-result"></div>
    <div class="flu-controls"><button class="btn hidden" id="flu-stop">Done</button></div></div>`;
  $("#flu-reveal").addEventListener("change", e => $("#flu-q").classList.toggle("hidden", !e.target.checked));
  $("#flu-stop").addEventListener("click", fluRecStop);
  try { await fluSay(prompt, v.plan.voices[ex.speaker], v.playback_rate); }
  catch {
    if (ep !== flu.epoch) return;
    $("#flu-q").classList.remove("hidden");     // couldn't hear it: read it
    fluApi("failure", { subsystem: "tts", detail: "the exchange audio didn't play" });
  }
  if (ep !== flu.epoch) return;
  if (flu.micBlocked) {
    $("#flu-result").innerHTML = `<p class="sub">Answering needs the microphone.</p>`;
    return;
  }
  $("#flu-result").innerHTML = `<span class="rec-dot"></span> your turn…`;
  $("#flu-stop").classList.remove("hidden");
  const promptEnd = nowS();
  const rec = await fluRecord({ limitS: cfg.exchange_answer_limit_s, endOnSilenceMs: 1500 });
  if (ep !== flu.epoch || !rec) return;
  $("#flu-stop").classList.add("hidden");
  $("#flu-result").innerHTML = fluLoading("…");
  const fd = new FormData();
  fd.append("prompt_end", promptEnd + rec.offsetS);
  fd.append("audio", new Blob([rec.wav], { type: "audio/wav" }), "a.wav");
  const r = await fetch(`/api/fluency/sessions/${flu.sid}/exchange`, { method: "POST", body: fd }).then(x => x.json());
  if (ep !== flu.epoch) return;
  if (r.error) { $("#flu-result").innerHTML = `<p class="sub">⚠️ ${esc(r.error)}</p>`; return; }
  flu.lastReply = r.reply;
  flu.lastReplyTokens = r.reply_tokens;
  $("#flu-result").innerHTML = `<div class="flu-line"><b>You</b> ${esc(r.transcript || "…")}</div>
    ${fluMicWarning(r.audio)}
    ${r.metrics && !fluMicWarning(r.audio) ? fluMetricsHTML(r.metrics, r.previous) : ""}
    ${r.last ? `<div class="flu-line"><b>${esc(r.speaker)}</b> ${fluJa(r.reply_tokens, r.reply)}</div>` : ""}
    <button class="btn primary" id="flu-next">${r.last ? "Finish" : "Continue"}</button>`;
  $("#flu-next").addEventListener("click", () => fluAct("complete"));
  if (r.last && r.reply) fluSay(r.reply, v.plan.voices[r.speaker], v.playback_rate).catch(() => {});
}

/* --------------------------------------------------------------- summary */
function fluSummary(v) {
  fluMicClose();
  const s = v.summary || {};
  const pr = s.playback_rate || {};
  const acc = s.comprehension_accuracy;
  const retells = (s.retells || []).map((m, k) =>
    `<tr><td>Retell ${k + 1}</td>${FLU_METRICS.map(([key, , , d]) => `<td>${m[key] == null ? "–" : (+m[key]).toFixed(d)}</td>`).join("")}</tr>`).join("");
  $("#flu-body").innerHTML = `<div class="flu-card">
    <div class="flu-top"><b>${s.outcome === "aborted" ? "Session ended" : "Session complete"}</b></div>
    <p>Comprehension: <b>${acc == null ? "–" : Math.round(acc * 100) + "%"}</b> ·
       Listening speed: <b>${(pr.before ?? v.playback_rate).toFixed(2)}× → ${(pr.after ?? v.playback_rate).toFixed(2)}×</b></p>
    ${retells ? `<table class="flu-metrics"><tr><th></th>${FLU_METRICS.map(([, l, u]) => `<th>${l}${u ? ` (${u.trim()})` : ""}</th>`).join("")}</tr>${retells}</table>` : ""}
    <div class="flu-controls"><button class="btn" id="flu-home">Home</button>
      <button class="btn primary" id="flu-again">Another session</button></div></div>`;
  $("#flu-home").addEventListener("click", () => show("home"));
  $("#flu-again").addEventListener("click", () => { flu.sid = null; fluStart(); });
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
    // the same capture as chat dictation (4096-sample blocks); the start offset is corrected in fluRecProcess
    const proc = ctx.createScriptProcessor(4096, 1, 1);
    proc.onaudioprocess = ev => fluRecProcess(new Float32Array(ev.inputBuffer.getChannelData(0)));
    src.connect(proc); proc.connect(ctx.destination);
    flu.mic = { stream, ctx, proc, rate: ctx.sampleRate, floor: 0.01 };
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
  const el = $("#flu-level");
  el.classList.toggle("rec", recording);
  const db = rms > 0 ? 20 * Math.log10(rms) : -100;                 // −60 dB … 0 dB → 0 … 100%
  el.firstElementChild.style.width = `${Math.max(0, Math.min(100, (db + 60) / 60 * 100))}%`;
}

/* record from now until fluRecStop(), the hard limit, or (endOnSilenceMs) a
   pause after speech; resolves with {wav (16 kHz), offsetS}, or null if
   cancelled. offsetS: where the recording really starts relative to now
   (audio arrives in blocks), to add to the prompt-end time. */
function fluRecord({ limitS, endOnSilenceMs = 0, onTick = null }) {
  if (flu.mic && flu.mic.ctx.state === "suspended") flu.mic.ctx.resume();
  return new Promise(resolve => {
    flu.rec = { chunks: [], t0: performance.now(), voiced: 0, started: false, silence: 0,
                limitMs: limitS * 1000, endOnSilenceMs, onTick, resolve };
  });
}

function fluRecProcess(buf) {
  const m = flu.mic, r = flu.rec;
  let sum = 0;
  for (let i = 0; i < buf.length; i++) sum += buf[i] * buf[i];
  const rms = Math.sqrt(sum / buf.length);
  fluMeter(rms, !!r);
  if (!r) { m.floor = Math.min(0.02, m.floor * 0.95 + rms * 0.05); return; }   // learn the room's noise
  const ms = (buf.length / m.rate) * 1000;
  if (!r.chunks.length) r.startAt = performance.now() - ms;          // this block began one block ago
  r.chunks.push(buf);
  if (!r.started) {
    r.voiced = rms > Math.max(m.floor * 3, 0.012) ? r.voiced + ms : 0;
    if (r.voiced >= 150) r.started = true;
  } else if (r.endOnSilenceMs) {
    r.silence = rms < Math.max(m.floor * 2.5, 0.01) ? r.silence + ms : 0;
    if (r.silence >= r.endOnSilenceMs) return fluRecStop();
  }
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
