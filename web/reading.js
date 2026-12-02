/* Kaiwa — reading stories, and the reading & writing check (ROLEPLAY.md).
   A story read here is the next one you retell in the speaking session. The
   check, every 14 days, is the only place reading and writing progress is
   judged: an unseen story against the clock (then questions and kanji
   readings), and a few minutes of unaided writing. Uses roleplay.js's word
   taps (rpTokens, rpTap) and its learned-kanji table (rpIme). */
"use strict";

const rd = { story: null, probe: null, clock: null, deadline: 0, cands: [] };

$("#card-story").addEventListener("click", rdStory);
$("#card-rwcheck").addEventListener("click", rdCheck);
$("#st-back").addEventListener("click", () => show("home"));
$("#rw-back").addEventListener("click", () => { if (rdBusyCheck()) return; rdStopClock(); show(planReturn()); });
$("#st-furigana").addEventListener("change", e => {
  $("#st-body").classList.toggle("rp-all-furigana", e.target.checked);
  api.post("/api/settings", { roleplay_furigana_all: e.target.checked });
  state.settings.roleplay_furigana_all = e.target.checked;
});

/* ---------------------------------------------------------------- home */
async function rdHome() {
  const s = await api.get("/api/roleplay/probes").catch(() => null);
  if (!s) return;
  const st = s.status;
  const plan = typeof planState !== "undefined" ? planState : null;
  const allowed = plan ? plan.probe === "reading" : true;     // the planner alternates the checks
  const due = !allowed ? [] : [st.reading.due && st.stock > 0 && "reading", st.writing.due && "writing"].filter(Boolean);
  $("#card-rwcheck").classList.toggle("hidden", !due.length);
  $("#rwcheck-text").textContent = due.length === 2
    ? "Due now: read an unseen story against the clock and answer a few questions, then write for 5 minutes on your own. About 10 minutes."
    : due[0] === "reading" ? "Due now: read an unseen story against the clock, then answer a few questions. About 5 minutes."
    : "Due now: write for 5 minutes on a prompt, with no hints.";
}

/* the lines of a story, tappable like roleplay lines */
function rdLines(lines, url, withActions = true) {
  return lines.map((l, k) => `<div class="rd-line" data-k="${k}">${rpTokens(l.tokens)}` +
    (withActions ? `<div class="msg-actions"><button data-act="play">${icon("volume-2")} Play</button>` +
      `<button data-act="en">${icon("languages")} English</button></div>` +
      `<div class="rd-en hidden">${esc(l.english)}</div>` : "") + `</div>`).join("");
}
function rdWire(scope, lines, url, allFurigana) {
  $$(".tok", scope).forEach(t => t.addEventListener("click", e => rpTap(e, t, t.closest(".rd-line"), url, allFurigana())));
  $$(".rd-line", scope).forEach(row => {
    const l = lines[+row.dataset.k];
    $$("button", row).forEach(b => b.addEventListener("click", () => {
      if (b.dataset.act === "play") rpSay(l.speak, 1.0);
      else $(".rd-en", row).classList.toggle("hidden");
    }));
  });
}

/* ---------------------------------------------------------------- a story */
async function rdStory() {
  show("story");
  $("#st-furigana").checked = state.settings.roleplay_furigana_all !== false;
  $("#st-body").classList.toggle("rp-all-furigana", $("#st-furigana").checked);
  $("#st-body").innerHTML = `${icon("loader", "spin")} Finding your next story…`;
  const r = await api.get("/api/roleplay/story").catch(() => ({ error: "offline" }));
  if (r.error) { $("#st-body").textContent = "⚠️ " + r.error; return; }
  if (!r.story) {
    $("#st-body").innerHTML = `<p>${r.read_waiting ? `You've read ${r.read_waiting === 1 ? "the next story" :
      `the next ${r.read_waiting} stories`}: retell ${r.read_waiting === 1 ? "it" : "them"} in your speaking sessions first.`
      : "No story in stock right now. New ones are made in the background when Claude is reachable."}</p>`;
    return;
  }
  const s = rd.story = r.story;
  $("#st-title").textContent = s.title;
  $("#st-body").innerHTML = rdLines(s.lines) +
    `<div class="rd-actions"><button class="btn small" id="st-all">${icon("volume-2")} Play it all</button>` +
    `<button class="btn primary" id="st-done">${icon("check")} Done reading</button></div>`;
  rdWire($("#st-body"), s.lines, `/api/roleplay/story/${s.id}/lookup`, () => $("#st-furigana").checked);
  $("#st-all").addEventListener("click", () => rpSay(s.lines.map(l => l.speak).join(""), 1.0));
  $("#st-done").addEventListener("click", async () => {
    const out = await api.post(`/api/roleplay/story/${s.id}/done`).catch(() => ({}));
    rpLeave();
    $("#st-body").innerHTML = `<p>${icon("check")} Read. It's the next story in your speaking session: you'll tell it
      from an outline, three times.</p>${out.read_waiting > 1 ? `<p class="sub">${out.read_waiting} read stories are waiting to be retold.</p>` : ""}
      <div class="rd-actions"><button class="btn small" id="st-back2">Home</button></div>`;
    $("#st-back2").addEventListener("click", () => show("home"));
  });
}

/* ---------------------------------------------------------------- the check */
const rdBusyCheck = () => rd.probe && rd.probe.open && !confirm("Leave the check? It won't count.");

async function rdCheck() {
  const s = await api.get("/api/roleplay/probes").catch(() => null);
  if (!s) return;
  show("rwcheck");
  rd.todo = [s.status.reading.due && s.status.stock > 0 && "reading", s.status.writing.due && "writing"].filter(Boolean);
  rdNext();
}
function rdNext() {
  const kind = (rd.todo || []).shift();
  if (kind === "reading") return rdReading();
  if (kind === "writing") return rdWritingIntro();
  rd.probe = null;
  $("#rw-sub").textContent = "";
  $("#rw-body").innerHTML = `<p>${icon("check")} Check done. Your results are on the Progress page.</p>
    <div class="rd-actions"><button class="btn primary" id="rw-next-step">${planActive()
      ? `${icon("send-horizontal")} Continue the session` : "Home"}</button>
      <button class="btn small" id="rw-prog">Progress</button></div>`;
  api.post("/api/plan/finish", { kind: "probe:reading" }).then(v => { if (v && !v.error) planState = v; }).catch(() => {});
  $("#rw-next-step").addEventListener("click", () => show(planReturn()));
  $("#rw-prog").addEventListener("click", () => show("progress"));
}

function rdStartClock(seconds, onEnd) {
  rdStopClock();
  const t0 = Date.now();
  rd.clock = setInterval(() => {
    const el = (Date.now() - t0) / 1000, left = seconds ? Math.max(0, seconds - el) : el;
    const m = Math.floor(left / 60), sec = Math.floor(left % 60);
    $("#rw-clock").textContent = `${m}:${String(sec).padStart(2, "0")}`;
    if (seconds && left <= 0) { rdStopClock(); onEnd && onEnd(); }
  }, 250);
}
function rdStopClock() { clearInterval(rd.clock); rd.clock = null; $("#rw-clock").textContent = ""; }

/* reading: intro → the story, timed → questions and kanji → results */
function rdReading() {
  $("#rw-title").textContent = "Reading check";
  $("#rw-sub").textContent = "An unseen story";
  $("#rw-body").innerHTML = `<p>Read a story you haven't seen, at your normal pace, for the meaning. The clock runs
    while you read; press <b>Done reading</b> when you've understood it. Then a few questions in English, and the readings
    of some of its words. Furigana is hidden on words you know; tapping a word counts as a look-up.</p>
    <div class="rd-actions"><button class="btn primary" id="rw-go">Start reading</button></div>`;
  $("#rw-go").addEventListener("click", async () => {
    const r = await api.post("/api/roleplay/probes/reading").catch(() => ({ error: "offline" }));
    if (r.error) { $("#rw-body").textContent = "⚠️ " + r.error; return; }
    rd.probe = { id: r.probe_id, open: true };
    $("#rw-body").innerHTML = `<h3>${esc(r.title)}</h3>` + rdLines(r.lines, null, false) +
      `<div class="rd-actions"><button class="btn primary" id="rw-read">${icon("check")} Done reading</button></div>`;
    rdWire($("#rw-body"), r.lines, `/api/roleplay/probes/${r.probe_id}/lookup`, () => false);
    rdStartClock(0);
    $("#rw-read").addEventListener("click", rdQuestions);
  });
}

async function rdQuestions() {
  rdStopClock();
  const id = rd.probe.id;
  const q = await api.post(`/api/roleplay/probes/${id}/reading/done`).catch(() => ({ error: "offline" }));
  if (q.error) { $("#rw-body").textContent = "⚠️ " + q.error; return; }
  $("#rw-body").innerHTML = `<p class="sub">Answer from what you read (the story is hidden now).</p>` +
    q.questions.map((x, k) => `<div class="rd-q"><b>${k + 1}. ${esc(x.question)}</b>` +
      x.options.map((o, i) => `<label><input type="radio" name="q${k}" value="${i}"> ${esc(o)}</label>`).join("") + `</div>`).join("") +
    (q.kanji.length ? `<p><b>How are these read?</b> Type the reading (romaji turns into kana).</p>` +
      q.kanji.map((w, k) => `<div class="rd-kanji"><span>${esc(w)}</span><input data-k="${k}" autocomplete="off"></div>`).join("") : "") +
    `<div class="rd-actions"><button class="btn primary" id="rw-answer">Check my answers</button></div>`;
  $$(".rd-kanji input", $("#rw-body")).forEach(i => wanakana.bind(i, { IMEMode: true }));
  $("#rw-answer").addEventListener("click", async () => {
    const chosen = q.questions.map((_, k) => { const c = $(`input[name="q${k}"]:checked`); return c ? +c.value : null; });
    const readings = $$(".rd-kanji input", $("#rw-body")).map(i => wanakana.toKana(i.value.trim()));
    const r = await api.post(`/api/roleplay/probes/${id}/reading/answers`, { chosen, readings }).catch(() => ({ error: "offline" }));
    if (r.error) { $("#rw-body").textContent = "⚠️ " + r.error; return; }
    rd.probe.open = false;
    const x = r.result, pct = v => v == null ? "–" : `${Math.round(v * 100)}%`;
    $("#rw-body").innerHTML = `<h3>Reading</h3>
      <p><b>${x.chars_per_min == null ? "–" : Math.round(x.chars_per_min)}</b> characters a minute (${x.chars} in ${Math.round(x.seconds)} s) ·
        understood <b>${pct(x.comprehension)}</b> · kanji readings <b>${pct(x.kanji_readings)}</b> · ${x.lookups} look-ups</p>` +
      r.questions.map(a => `<div class="${a.right ? "rd-ok" : "rd-bad"}">${a.right ? "✓" : "✗"} ${esc(a.question)}</div>` +
        (a.right ? "" : `<div class="sub">It was: ${esc(a.answer)}</div>`)).join("") +
      r.kanji.map(k => `<div>${k.right ? `<span class="rd-ok">✓</span>` : `<span class="rd-bad">✗</span>`} ${esc(k.word)}: ${esc(k.reading)}` +
        (k.right ? "" : ` <span class="sub">(you typed ${esc(k.typed || "nothing")})</span>`) + `</div>`).join("") +
      `<div class="rd-actions"><button class="btn primary" id="rw-next">Next</button></div>`;
    $("#rw-next").addEventListener("click", rdNext);
  });
}

/* writing: the prompt → timed, unaided writing → results and corrections */
function rdWritingIntro() {
  $("#rw-title").textContent = "Writing check";
  $("#rw-sub").textContent = "On your own";
  $("#rw-body").innerHTML = `<p>Write as much as you can about a prompt, in Japanese, for 5 minutes. No hints. Type
    romaji and it turns into kana; kanji you've learned are suggested above the box (Tab takes the first). It's checked
    when the time is up, or when you finish early.</p>
    <div class="rd-actions"><button class="btn primary" id="rw-go">Show the prompt and start</button></div>`;
  $("#rw-go").addEventListener("click", rdWriting);
}

async function rdWriting() {
  const r = await api.post("/api/roleplay/probes/writing").catch(() => ({ error: "offline" }));
  if (r.error) { $("#rw-body").textContent = "⚠️ " + r.error; return; }
  rd.probe = { id: r.probe_id, open: true };
  if (typeof rpLoadIme === "function" && !Object.keys(rpIme).length) await rpLoadIme();
  $("#rw-body").innerHTML = `<p><b>${esc(r.prompt)}</b></p>
    <div id="rw-kanji" class="kanji-bar rd-kanjibar hidden"></div>
    <textarea id="rw-text" autocomplete="off" autocapitalize="off" spellcheck="false"></textarea>
    <div class="rd-actions"><button class="btn primary" id="rw-submit">I'm done</button></div>`;
  const ta = $("#rw-text");
  wanakana.bind(ta, { IMEMode: true });
  ["input", "click", "keyup"].forEach(ev => ta.addEventListener(ev, () => setTimeout(rdKanjiBar)));
  ta.addEventListener("keydown", e => { if (e.key === "Tab" && rd.cands.length) { e.preventDefault(); rdAcceptKanji(rd.cands[0]); } });
  $("#rw-kanji").addEventListener("mousedown", e => e.preventDefault());
  $("#rw-kanji").addEventListener("click", e => { const b = e.target.closest("button"); if (b) rdAcceptKanji(rd.cands[+b.dataset.i]); });
  ta.focus();
  rdStartClock(r.seconds, rdSubmitWriting);
  $("#rw-submit").addEventListener("click", rdSubmitWriting);
}

/* learned-kanji suggestions for the writing box (the table roleplay.js loads) */
function rdKanjiBar() {
  const ta = $("#rw-text"), bar = $("#rw-kanji");
  if (!ta || !bar) return;
  rd.cands = [];
  const run = (ta.value.slice(0, ta.selectionStart).match(/[ぁ-ゖー]+$/) || [""])[0];
  for (let n = Math.min(run.length, rpImeMax); n >= 1; n--) {
    const kana = run.slice(-n);
    (rpIme[kana] || []).forEach(kanji => rd.cands.push({ kana, kanji }));
  }
  rd.cands = rd.cands.slice(0, 8);
  bar.classList.toggle("hidden", !rd.cands.length);
  bar.innerHTML = rd.cands.map((c, i) => `<button type="button" data-i="${i}">${esc(c.kanji)}<small>${esc(c.kana)}</small></button>`).join("");
}
function rdAcceptKanji(c) {
  const ta = $("#rw-text"), pos = ta.selectionStart, start = pos - c.kana.length;
  ta.value = ta.value.slice(0, start) + c.kanji + ta.value.slice(pos);
  ta.setSelectionRange(start + c.kanji.length, start + c.kanji.length);
  ta.focus();
  rdKanjiBar();
}

async function rdSubmitWriting() {
  if (!rd.probe || !rd.probe.open || rd.probe.sending) return;
  rd.probe.sending = true;
  rdStopClock();
  const text = wanakana.toKana($("#rw-text").value);
  $("#rw-body").innerHTML = `${icon("loader", "spin")} Checking your writing…`;
  const r = await api.post(`/api/roleplay/probes/${rd.probe.id}/writing`, { text }).catch(() => ({ error: "offline" }));
  rd.probe.open = false;
  if (r.error) { $("#rw-body").textContent = "⚠️ " + r.error; return; }
  const x = r.result;
  $("#rw-body").innerHTML = `<h3>Writing</h3>
    <p><b>${x.chars}</b> characters (${x.chars_per_min == null ? "–" : Math.round(x.chars_per_min)} a minute) · ${x.sentences} sentences ·
      ${x.known_words} different known words · ${x.kanji} kanji ·
      ${x.errors == null ? "couldn't be checked" : `<b>${x.errors}</b> mistake${x.errors === 1 ? "" : "s"} (${x.errors_per_100 ?? 0} per 100 characters)`}</p>
    <p class="rp-was">${esc(text)}</p>
    ${r.answers.length ? `<div class="correction fix">${rpAnswers(r.answers)}${r.corrected ? `<div class="rp-corrected">${esc(r.corrected)}</div>` : ""}</div>` : ""}
    <div class="rd-actions"><button class="btn primary" id="rw-next">Next</button></div>`;
  $("#rw-next").addEventListener("click", rdNext);
}

/* ---------------------------------------------------------------- progress */
async function rdProgress() {
  const s = await api.get("/api/roleplay/probes").catch(() => null);
  const saved = await api.get("/api/roleplay/saved").catch(() => ({ words: [] }));
  if (!s) return;
  const reading = s.results.filter(r => r.kind === "reading"), writing = s.results.filter(r => r.kind === "writing");
  const pts = (rows, key, scale = 1) => rows.map(r => ({ date: r.date, y: r[key] == null ? null : r[key] * scale, title: r.title }));
  const pct = v => v == null ? "–" : `${Math.round(v * 100)}%`, f = v => v ?? "–";
  const st = s.status, next = k => st[k].due ? "due now (on Home)" : `next on ${fmtDate(st[k].due_at)}`;
  const c = s.stats;
  $("#progress-rw").innerHTML = `
    <p class="sub">Reading check: ${reading.length} done, ${next("reading")} · writing check: ${writing.length} done, ${next("writing")}.</p>
    ${reading.length || writing.length ? `<div class="charts">
      ${lineChart({ title: "Reading speed", unit: "characters/min", better: "higher", points: pts(reading, "chars_per_min") })}
      ${lineChart({ title: "Understood", unit: "% of questions", better: "higher", points: pts(reading, "comprehension", 100), digits: 0 })}
      ${lineChart({ title: "Writing", unit: "characters/min", better: "higher", points: pts(writing, "chars_per_min") })}
      ${lineChart({ title: "Writing mistakes", unit: "per 100 characters", better: "lower", points: pts(writing, "errors_per_100") })}
    </div>
    <table class="flu-metrics"><tr><th>Date</th><th>Check</th><th>Speed (chars/min)</th><th>Understood</th>
      <th>Kanji readings</th><th>Mistakes /100</th><th>Known words</th></tr>
      ${s.results.map(r => `<tr><td>${fmtDate(r.date)}</td><td>${r.kind}: ${esc(r.title || "")}</td><td>${r.chars_per_min == null ? "–" : Math.round(r.chars_per_min)}</td>
        <td>${r.kind === "reading" ? pct(r.comprehension) : "–"}</td><td>${r.kind === "reading" ? pct(r.kanji_readings) : "–"}</td>
        <td>${r.kind === "writing" ? f(r.errors_per_100) : "–"}</td><td>${r.kind === "writing" ? f(r.known_words) : "–"}</td></tr>`).join("")}
    </table>` : ""}
    <p class="sub"><b>Typed roleplay's own accuracy.</b> Corrections you judged: ${c.corrections_judged}
      ${c.corrections_judged ? `(${pct(c.corrections_right)} right)` : "(say yes or no under a revealed correction)"} ·
      ${planState?.teacher?.checked ? `your teacher disagreed with ${planState.teacher.disagreed} of ${planState.teacher.checked}
        (${pct(planState.teacher.rate)})${planState.teacher.suggestions ? ", so corrections show as suggestions" : ""} ·` : ""}
      partner lines: ${c.partner_lines}, first draft accepted ${pct(c.partner_first_draft)}, flagged by the editor
      ${pct(c.partner_editor_flagged)}, fallback lines ${pct(c.partner_salvaged)} · replies marked ${pct(c.marked_rate)},
      with a hint ${pct(c.hint_rate)}.</p>
    <p class="sub"><b>Saved words:</b> ${saved.words.length} waiting for Anki.
      ${saved.words.length ? `<a class="btn small" href="/api/roleplay/saved/export" download>Download for Anki</a>
        (Anki: File → Import; Kaiwa never writes to Anki itself)` : "Save a word from its pop-up while reading."}</p>`;
}
