/* Kaiwa — optional extras, never graded (the North Star: short supplements to
   the core loop): shadowing a practised story, and a six-session pitch-accent
   module (perception first, then your contour beside the model's).
   Recording reuses the session's recorder (fluency.js). */
"use strict";

const ex = { epoch: 0, audio: null, url: null };
const EX_KIND_ORDER = ["heiban", "atamadaka", "nakadaka", "odaka"];

$("#card-shadow").addEventListener("click", () => exOpen("shadow"));
$("#card-accent").addEventListener("click", () => exOpen("accent"));
$("#ex-back").addEventListener("click", () => show("home"));

async function exOpen(which) {
  show("extras");
  ex.epoch++;
  $("#ex-title").textContent = which === "shadow" ? "Shadowing" : "Pitch accent";
  $("#ex-body").innerHTML = fluLoading("Getting ready…");
  flu.micBlocked = !(await fluMicOpen());
  which === "shadow" ? exShadowList() : exAccentHome();
}

function exPlay(url) {
  return new Promise(resolve => {
    if (ex.audio) ex.audio.pause();
    ex.audio = new Audio(url);
    ex.audio.onended = resolve;
    ex.audio.onerror = resolve;
    ex.audio.play().catch(resolve);
  });
}

/* record until → (or the button), at most limitS; resolves with a Blob URL and
   the wav, or null when a recording is already running (the click that stops
   it reaches the button's own handler too) */
async function exRecord(button, limitS) {
  if (flu.rec) return null;
  const pressed = fluPress(button, ["ArrowRight"]);
  pressed.then(fluRecStop);
  const rec = await fluRecord({ limitS });
  if (!rec) return null;
  if (ex.url) URL.revokeObjectURL(ex.url);
  ex.url = URL.createObjectURL(new Blob([rec.wav], { type: "audio/wav" }));
  return { url: ex.url, wav: rec.wav };
}

/* ------------------------------------------------------------- shadowing */
async function exShadowList() {
  const r = await api.get("/api/fluency/extras/shadow");
  $("#ex-body").innerHTML = `<p class="sub">Pick a story you've practised. Play a line, then say it along with the
      model or right after it. Record yourself to hear the difference; nothing is kept.</p>` +
    (r.stories.length ? `<div class="ex-list">${r.stories.map((s, k) =>
        `<button class="btn" data-k="${k}">${esc(s.title || "Story")}</button>`).join("")}</div>`
      : `<p>No practised stories yet: do a daily session first.</p>`);
  $$("#ex-body [data-k]").forEach(b => b.addEventListener("click", () => exShadow(r.stories[+b.dataset.k], 0)));
}

function exShadow(story, k) {
  const ep = ++ex.epoch, line = story.lines[k], voice = encodeURIComponent(state.settings.voice || "");
  const tts = speed => `/api/tts?text=${encodeURIComponent(line.japanese)}&voice=${voice}&speed=${speed}`;
  $("#ex-body").innerHTML = `<div class="flu-top"><b>${esc(story.title)}</b><span class="sub">line ${k + 1} of ${story.lines.length}</span></div>
    <div class="flu-prompt">${fluJa(line.tokens, line.japanese)}</div>
    <p class="sub">${esc(line.english)}</p>
    <div class="flu-controls">
      <button class="btn primary" id="ex-play">${icon("volume-2")} Play</button>
      <button class="btn" id="ex-slow">${icon("volume-2")} Slower</button>
      <button class="btn" id="ex-rec" ${flu.micBlocked ? "disabled" : ""}>${icon("mic")} Record yourself</button>
      <button class="btn hidden" id="ex-compare">Model, then you</button>
    </div>
    <div class="flu-controls"><button class="btn small" id="ex-prev" ${k ? "" : "disabled"}>← Previous line</button>
      <button class="btn small" id="ex-next">${k + 1 < story.lines.length ? "Next line →" : "Back to stories"}</button></div>`;
  let mine = null;
  $("#ex-play").addEventListener("click", () => exPlay(tts(1.0)));
  $("#ex-slow").addEventListener("click", () => exPlay(tts(0.8)));
  $("#ex-rec").addEventListener("click", async () => {
    if (flu.rec) return;                                   // this click is the one that stops it
    const b = $("#ex-rec");
    b.innerHTML = `<span class="rec-dot"></span> Recording: press <kbd>→</kbd> or here to stop`;
    const got = await exRecord(b, 15);
    if (ep !== ex.epoch || !got) return;
    mine = got.url;
    b.innerHTML = `${icon("mic")} Record again`;
    $("#ex-compare").classList.remove("hidden");
  });
  $("#ex-compare").addEventListener("click", async () => { await exPlay(tts(1.0)); if (mine) await exPlay(mine); });
  $("#ex-prev").addEventListener("click", () => exShadow(story, k - 1));
  $("#ex-next").addEventListener("click", () => k + 1 < story.lines.length ? exShadow(story, k + 1) : exShadowList());
  exPlay(tts(1.0));
}

/* ---------------------------------------------------------- pitch accent */
async function exAccentHome() {
  const st = await api.get("/api/fluency/extras/accent");
  const next = Math.min(st.done + 1, st.of);
  $("#ex-body").innerHTML = `<p>Session <b>${st.done < st.of ? next : st.of}</b> of ${st.of}${st.done >= st.of ? " (done: repeat any time)" : ""}.</p>
    <p class="sub">First you hear known words and pick where the pitch is high; then you say a few and see your pitch
      beside the model's. Expect no visible payoff in the first month. Model words are used only when two dictionaries
      and the model voice agree on their accent (${st.words_verified} of ${st.words_checked} checked so far).</p>
    ${st.sessions.length ? `<table class="flu-metrics"><tr><th>Session</th><th>Heard right</th></tr>${st.sessions.map(s =>
      `<tr><td>${s.n} · ${fmtDate(s.date)}</td><td>${s.right} of ${s.heard}</td></tr>`).join("")}</table>` : ""}
    <div class="flu-controls"><button class="btn primary" id="ex-start" ${st.voice_up ? "" : "disabled"}>Start</button>
      ${st.voice_up ? "" : `<span class="sub">Needs VOICEVOX running for the model voice.</span>`}</div>`;
  $("#ex-start").addEventListener("click", exAccentStart);
}

/* dots over the morae (and the particle, hollow): high up, low down */
function exPattern(morae, pat, word) {
  const n = pat.length, W = 28 * n + 8, y = h => h === "H" ? 10 : 30;
  const pts = pat.map((h, k) => [16 + k * 28, y(h)]);
  const line = pts.map(([x, yy], k) => `${k ? "L" : "M"}${x} ${yy}`).join("");
  return `<svg class="ex-pattern" viewBox="0 0 ${W} 40" width="${W}" height="40" role="img" aria-label="${pat.join("")}">
    <path d="${line}"/>${pts.map(([x, yy], k) => `<circle cx="${x}" cy="${yy}" r="5" class="${k === n - 1 ? "particle" : ""}"/>`).join("")}
  </svg>`;
}

async function exAccentStart() {
  $("#ex-body").innerHTML = fluLoading("Choosing words (the first time, checking their accent takes a minute)…");
  const r = await fetch("/api/fluency/extras/accent", { method: "POST" });
  const s = await r.json();
  if (!r.ok) { $("#ex-body").innerHTML = `<p>⚠️ ${esc(s.error)}</p>`; return; }
  exPerception(s, 0, 0);
}

function exModelUrl(s, word) {
  return `/api/fluency/extras/accent/model?word=${encodeURIComponent(word)}&speaker=${s.speaker}`;
}

function exPerception(s, k, right) {
  const ep = ++ex.epoch;
  if (k >= s.perception.length) return exProduction(s, 0, right);
  const it = s.perception[k];
  $("#ex-body").innerHTML = `<div class="flu-top"><b>Listen: where is it high?</b><span class="sub">${k + 1} of ${s.perception.length}</span></div>
    <div class="flu-prompt">${fluJa(it.tokens, it.word)}<span class="sub">${esc(s.carrier)}</span></div>
    <div class="flu-controls"><button class="btn" id="ex-play">${icon("volume-2")} Play again</button></div>
    <div class="ex-options">${it.options.map((o, j) => `<button class="btn ex-opt" data-j="${j}">
      ${exPattern(it.morae, o.pattern)}<span>${esc(o.name)} <kbd>${j + 1}</kbd></span></button>`).join("")}</div>
    <div id="ex-result"></div>`;
  $("#ex-play").addEventListener("click", () => exPlay(exModelUrl(s, it.word)));
  exPlay(exModelUrl(s, it.word));
  let done = false;
  const choose = async j => {
    if (done) return;
    done = true;
    const res = await api.post(`/api/fluency/extras/accent/${s.id}/answer`, { index: k, kind: it.options[j].kind });
    if (ep !== ex.epoch) return;
    $$(".ex-opt").forEach(b => {
      const o = it.options[+b.dataset.j];
      b.disabled = true;
      b.classList.toggle("right", o.kind === res.right);
      b.classList.toggle("wrong", +b.dataset.j === j && !res.correct);
    });
    $("#ex-result").innerHTML = `<button class="btn primary" id="ex-next">Next <kbd>→</kbd></button>`;
    await fluPress($("#ex-next"), ["ArrowRight", "Enter"]);
    if (ep === ex.epoch) exPerception(s, k + 1, right + (res.correct ? 1 : 0));
  };
  const key = e => { const j = +e.key - 1; if (j >= 0 && j < it.options.length) choose(j); };
  document.addEventListener("keydown", key);
  flu.offs.push(() => document.removeEventListener("keydown", key));
  $$(".ex-opt").forEach(b => b.addEventListener("click", () => { document.removeEventListener("keydown", key); choose(+b.dataset.j); }));
}

/* your contour beside the model's: the same scale (semitones from each voice's
   own middle), time stretched to the same length; never scored */
function exContours(model, mine) {
  const W = 480, H = 160, P = 24;
  const series = [[model, "model", "Model"], [mine, "mine", "You"]].filter(([c]) => c && c.length);
  if (!series.length) return "";
  const path = c => {
    const end = c.at(-1)[0] || 1;
    // a new stroke after a gap in voicing: no line drawn across silence
    return c.map(([t, st], k) => `${k && t - c[k - 1][0] < 0.06 ? "L" : "M"}${(P + t / end * (W - 2 * P)).toFixed(1)} ${(H / 2 - Math.max(-10, Math.min(10, st)) * (H / 2 - P) / 10).toFixed(1)}`).join("");
  };
  return `<figure class="chart ex-contour"><figcaption><b>Pitch</b> <span class="sub">higher is higher · not scored</span></figcaption>
    <svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Your pitch beside the model's">
      <line class="axis" x1="${P}" x2="${W - P}" y1="${H / 2}" y2="${H / 2}"/>
      ${series.map(([c, cls]) => `<path class="series ${cls}" d="${path(c)}"/>`).join("")}
    </svg>
    <div class="ex-legend">${series.map(([, cls, label]) => `<span class="${cls}">${label}</span>`).join("")}</div></figure>`;
}

async function exProduction(s, k, right) {
  const ep = ++ex.epoch;
  if (k >= s.production.length) {
    const st = await api.post(`/api/fluency/extras/accent/${s.id}/finish`, {});
    $("#ex-body").innerHTML = `<p>Session done. You heard <b>${right} of ${s.perception.length}</b> right.</p>
      <p class="sub">${st.done} of ${st.of} sessions done.</p>
      <div class="flu-controls"><button class="btn" id="ex-home">Home</button></div>`;
    $("#ex-home").addEventListener("click", () => show("home"));
    return;
  }
  const it = s.production[k];
  const model = await api.get(`/api/fluency/extras/accent/model/contour?word=${encodeURIComponent(it.word)}&speaker=${s.speaker}`);
  if (ep !== ex.epoch) return;
  $("#ex-body").innerHTML = `<div class="flu-top"><b>Say it: ${esc(it.word)}${esc(s.carrier)}</b><span class="sub">${k + 1} of ${s.production.length}</span></div>
    <div class="flu-prompt">${fluJa(it.tokens, it.word)}<span class="sub">${esc(s.carrier)}</span></div>
    ${exPattern(it.morae, it.pattern)}
    <div class="flu-controls"><button class="btn" id="ex-play">${icon("volume-2")} Model</button>
      <button class="btn primary" id="ex-rec" ${flu.micBlocked ? "disabled" : ""}>${icon("mic")} Say it</button>
      <button class="btn hidden" id="ex-mine">${icon("volume-2")} You</button>
      <button class="btn" id="ex-next">Next →</button></div>
    <div id="ex-chart">${exContours(model.contour, null)}</div>`;
  let mine = null;
  $("#ex-play").addEventListener("click", () => exPlay(exModelUrl(s, it.word)));
  $("#ex-mine").addEventListener("click", () => mine && exPlay(mine));
  $("#ex-rec").addEventListener("click", async () => {
    if (flu.rec) return;                                   // this click is the one that stops it
    const b = $("#ex-rec");
    b.innerHTML = `<span class="rec-dot"></span> Recording: press <kbd>→</kbd> or here to stop`;
    const got = await exRecord(b, 6);
    if (ep !== ex.epoch || !got) return;
    mine = got.url;
    b.innerHTML = `${icon("mic")} Say it again`;
    $("#ex-mine").classList.remove("hidden");
    const fd = new FormData();
    fd.append("audio", new Blob([got.wav], { type: "audio/wav" }), "a.wav");
    const r = await fetch("/api/fluency/extras/accent/contour", { method: "POST", body: fd }).then(x => x.json());
    if (ep === ex.epoch) $("#ex-chart").innerHTML = exContours(model.contour, r.contour);
  });
  $("#ex-next").addEventListener("click", () => exProduction(s, k + 1, right));
  exPlay(exModelUrl(s, it.word));
}
