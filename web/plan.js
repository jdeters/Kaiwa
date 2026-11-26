/* Kaiwa — the session planner (Part 3: Session planner; server/planner.py):
   Home's session card (short or full, planned from what you've done), and the
   prep note for a class or tutor, with the teacher's check of Kaiwa's corrections. */
"use strict";

let planState = null;

const STAGE_LABEL = { "taught": "taught", "practicing": "practicing", "speaking-ready": "ready to speak" };

function planStepText(st) {
  if (st.do === "fluency") return st.reuse ? "Speaking: retell a story you've told before"
    : `Speaking session${st.optional ? ", if you have time" : ""}`;
  if (st.do === "probe") return st.kind === "speaking" ? "Progress check: speaking" : "Progress check: reading and writing";
  if (st.do === "roleplay") return st.review || !st.focus?.length ? "Typed roleplay: review"
    : `Typed roleplay on ${esc(st.focus.slice(0, 2).join(", "))}${st.focus.length > 2 ? "…" : ""}`;
  return st.do;
}

function planRun(st) {
  if (st.do === "fluency") fluStart("daily", !!st.reuse);
  else if (st.do === "roleplay") rpStart();
  else if (st.do === "probe" && st.kind === "speaking") fluStart("probe");
  else if (st.do === "probe") rdCheck();
}

async function planHome() {
  const w = await api.get("/api/plan").catch(() => null);
  planState = w;
  const el = $("#card-plan");
  if (!w) { el.innerHTML = ""; return null; }
  const r = w.rolling;
  const rolling = `<p class="sub">Last ${r.days} days: ${r.fluency} speaking session${r.fluency === 1 ? "" : "s"}
    (aim for ${r.fluency_min})${r.backlog ? `, ${r.roleplay} roleplay${r.roleplay === 1 ? "" : "s"}` : ""}.</p>`;
  const stages = w.stages.length ? `<p class="sub">New grammar (${w.gate.uses} right first time on ${w.gate.days}+ days to speak it):
      ${w.stages.map(g => `<span class="wk-chip ${g.stage === "speaking-ready" ? "ok" : ""}"
        title="${g.lesson ? `lesson ${g.lesson}: ` : ""}${STAGE_LABEL[g.stage]}">${esc(g.label)}
        ${g.stage === "speaking-ready" ? "✓" : `${Math.min(g.correct, w.gate.uses)}/${w.gate.uses}`}</span>`).join(" ")}</p>` : "";
  const anki = w.anki.due == null ? "" : w.anki.over
    ? `<p class="wk-warn">${icon("info")} Anki: ${w.anki.due} reviews due, over your ${w.anki.cap}. Hold off importing saved words.</p>`
    : `<p class="sub">Anki: ${w.anki.due} reviews due today.</p>`;
  const foot = `${stages}${rolling}${anki}<p class="sub">Speaking set: ${w.speaking_set.words} words,
    ${w.speaking_set.grammar} grammar points · <a href="#" data-plan="note">Notes for class</a></p>`;
  const cur = w.current && !w.current.finished ? w.current : null;
  if (cur) {
    const next = cur.steps.findIndex(s => !s.done);
    el.innerHTML = `<div class="wk-body"><h3>Session in progress <small class="sub">${cur.length}</small></h3>
      <ol class="wk-steps">${cur.steps.map((s, k) => `<li class="${s.done ? "done" : ""}">${s.done ? "✓ " : ""}${planStepText(s)}</li>`).join("")}</ol>
      <div class="flu-controls"><button class="btn primary" id="plan-next">${icon("play")} ${planStepText(cur.steps[next])}</button></div>
      ${foot}</div>`;
    $("#plan-next").addEventListener("click", () => planRun(cur.steps[next]));
    return w;
  }
  const opt = (len, mins) => {
    const p = w[len];
    return `<button class="plan-opt ${w.suggest_short && len === "short" ? "suggested" : ""}" data-len="${len}">
      <b>${len === "short" ? "Short" : "Full"}</b> <small class="sub">about ${mins} min</small>
      <span>${p.steps.map(planStepText).join(", then ")}</span></button>`;
  };
  const why = [...new Set([...w.short.why, ...w.full.why])];
  const done = w.current && w.current.finished;
  el.innerHTML = `<div class="wk-body"><h3>${done ? "Session done ✓" : "Today's session"}</h3>
    ${done ? `<p class="sub">Nice work. Another session is here if you want one.</p>` : ""}
    ${w.rest_today ? `<p class="sub">Today is one of your rest days (Anki only). A session is still here if you want one.</p>` : ""}
    <div class="plan-opts">${opt("short", 12)}${opt("full", 25)}</div>
    ${why.map(t => `<p class="sub">${esc(t)}</p>`).join("")}
    ${w.suggest_short ? `<p class="sub">A short one keeps you on track for ${r.fluency_min} speaking sessions a week.</p>` : ""}
    ${foot}</div>`;
  $$(".plan-opt", el).forEach(b => b.addEventListener("click", async () => {
    const v = await api.post("/api/plan/start", { length: b.dataset.len });
    planState = v;
    if (v.current) planRun(v.current.steps[0]);
  }));
  return w;
}

document.addEventListener("click", e => {
  const a = e.target.closest("[data-plan=note]");
  if (!a) return;
  e.preventDefault();
  show("note");
});
$("#note-back").addEventListener("click", () => show("home"));

async function planNote(fresh = false) {
  const body = $("#note-body");
  body.innerHTML = `<p class="sub">Loading…</p>`;
  const n = await (fresh ? api.post("/api/plan/note/new") : api.get("/api/plan/note")).catch(() => null);
  if (!n) { body.innerHTML = "<p>Couldn't load the notes.</p>"; return; }
  const ex = e => e.right ? `「${esc(e.wrong)}」 → 「${esc(e.right)}」` : `「${esc(e.wrong)}」`;
  const t = n.teacher;
  const errors = n.errors.length
    ? `<ol>${n.errors.map(e => `<li><b>${esc(e.category)}</b> (${e.count}×), latest: ${ex(e.example)}` +
        (e.example.explanation ? `<br><span class="sub">${esc(e.example.explanation)}</span>` : "") + "</li>").join("")}</ol>`
    : `<p class="sub">No mistakes logged since the last note.</p>`;
  const stuck = n.stuck.length
    ? `<ul>${n.stuck.map(g => `<li>${esc(g.label)}${g.lesson ? ` (lesson ${g.lesson})` : ""}: ${STAGE_LABEL[g.stage]}, ` + (g.uses
        ? `${g.correct} right first time of ${g.uses} uses${!g.last_ok ? ", the last one wrong" : ""}`
        : "not used in roleplay yet") + "</li>").join("")}</ul>
       <p class="sub">Each needs ${n.gate.uses} uses right the first time, on ${n.gate.days} or more days, the last one
         included, before the speaking session uses it.</p>`
    : `<p class="sub">Nothing waiting: all your grammar is ready to speak.</p>`;
  const trust = t.checked
    ? `So far your teacher disagreed with ${t.disagreed} of ${t.checked} (${Math.round(t.rate * 100)}%).` +
      (t.suggestions ? " Corrections are shown as suggestions, because your teacher often disagreed." : "")
    : "None checked yet.";
  const rows = n.corrections.map(c => `
      <div class="fixline" data-m="${c.message_id}" data-a="${c.attempt}" data-i="${c.index}">
        ${ex(c)} <small class="sub">${esc(c.category)}</small>
        <span class="wk-teacher">
          <button data-v="agree" class="${c.teacher === "agree" ? "on" : ""}">teacher agreed</button>
          <button data-v="disagree" class="${c.teacher === "disagree" ? "on" : ""}">teacher disagreed</button>
        </span></div>`).join("");
  body.innerHTML = `
    <p class="sub">${n.since ? `Since ${fmtDate(n.since)}.` : "Everything so far."} Take this to your class or tutor.</p>
    <h3>Your most frequent mistakes</h3>${errors}
    <h3>Grammar still on its way</h3>${stuck}
    <h3>A question for your teacher</h3>
    <p>${n.question ? esc(n.question) : `<span class="sub">Nothing stood out.</span>`}</p>
    <h3>Did your teacher agree with Kaiwa?</h3>
    <p class="sub">After class, mark the corrections your teacher looked at. It's how Kaiwa's corrections get checked. ${trust}</p>
    ${rows ? `<div class="wk-corrections">${rows}</div>` : `<p class="sub">No corrections since the last note.</p>`}
    <div class="flu-controls"><button class="btn" id="note-new">Start a new note from today</button></div>`;
  $$(".wk-teacher button", body).forEach(b => b.addEventListener("click", async () => {
    const row = b.closest(".fixline"), on = b.classList.contains("on");
    await api.post("/api/plan/teacher", { message_id: +row.dataset.m, attempt: +row.dataset.a,
                                          index: +row.dataset.i, verdict: on ? null : b.dataset.v });
    planNote();
  }));
  $("#note-new").addEventListener("click", () => planNote(true));
}
