/* Kaiwa — the weekly routine (Part 3; server/week.py): Home's "This week"
   card, and the class-prep note with the teacher's check of Kaiwa's corrections. */
"use strict";

let wkState = null;

const WK_STEPS = {
  class: () => "Class today.",
  set_lesson: () => "After class: choose the new lesson in Settings → Grammar (it records today's date).",
  teacher_log: () => `In <a href="#" data-wk="note">Notes for class</a>, mark any correction your teacher disagreed with.`,
  anki_only: () => "Anki only today, no new cards. Nothing in Kaiwa.",
  fluency: s => `Today's session (about ${s.minutes} min).`,
  fluency_or_rest: s => `Today's session (about ${s.minutes} min), or a day off.`,
  roleplay: s => s.second ? "Then a typed roleplay with the same grammar in a new situation (about 15 min)."
                           : "Then a typed roleplay on the new chapter (about 15 min).",
  check_or_fluency: () => "",   // filled in from w.check
  prep_note: () => `Then look over your <a href="#" data-wk="note">notes for class</a>.`,
};

async function wkHome() {
  const w = await api.get("/api/week").catch(() => null);
  wkState = w;
  const el = $("#card-week");
  if (!w) { el.innerHTML = ""; return null; }
  const gate = w.gate.length ? `<p class="sub">New grammar, written right ${w.gate_uses} times before it's spoken:
      ${w.gate.map(g => `<span class="wk-chip ${g.passed ? "ok" : ""}" title="lesson ${g.lesson}">${esc(g.label)}
        ${g.passed ? "✓" : `${Math.min(g.correct, w.gate_uses)}/${w.gate_uses}`}</span>`).join(" ")}</p>` : "";
  const anki = w.anki.due == null ? "" : w.anki.over
    ? `<p class="wk-warn">${icon("info")} Anki: ${w.anki.due} reviews due, over your ${w.anki.cap}. Hold off importing saved words.</p>`
    : `<p class="sub">Anki: ${w.anki.due} reviews due today.</p>`;
  const pool = `<p class="sub">Speaking set: ${w.speaking_set.words} words, ${w.speaking_set.grammar} grammar points.</p>`;
  if (w.class_weekday == null) {
    el.innerHTML = gate || anki ? `<div class="wk-body">${gate}${anki}
      <p class="sub">Set your class day in Settings to plan each day around class.</p></div>` : "";
    return w;
  }
  const head = w.role === "class" ? `${w.class_day}: class day`
    : w.role === "off" ? "An Anki-only day"
    : `Practice day ${w.n} of ${w.of} after ${w.class_day}'s class`;
  const check = w.check === "speaking"
    ? "A progress check is due: the speaking check below, instead of today's session or after it."
    : w.check === "reading"
    ? "A progress check is due: the reading and writing check below, after today's session."
    : "";
  const steps = w.plan.map(s => s.do === "check_or_fluency" ? check : WK_STEPS[s.do](s)).filter(Boolean);
  el.innerHTML = `<div class="wk-body"><h3>${esc(head)}</h3>
    <ol class="wk-steps">${steps.map(t => `<li>${t}</li>`).join("")}</ol>${gate}${anki}${pool}
    <p class="sub"><a href="#" data-wk="note">Notes for class</a></p></div>`;
  return w;
}

document.addEventListener("click", e => {
  const a = e.target.closest("[data-wk=note]");
  if (!a) return;
  e.preventDefault();
  show("note");
});
$("#note-back").addEventListener("click", () => show("home"));

async function wkNote() {
  const body = $("#note-body");
  body.innerHTML = `<p class="sub">Loading…</p>`;
  const n = await api.get("/api/week/note").catch(() => null);
  if (!n) { body.innerHTML = "<p>Couldn't load the notes.</p>"; return; }
  const ex = e => e.right ? `「${esc(e.wrong)}」 → 「${esc(e.right)}」` : `「${esc(e.wrong)}」`;
  const t = n.teacher;
  const errors = n.errors.length
    ? `<ol>${n.errors.map(e => `<li><b>${esc(e.category)}</b> (${e.count}×), latest: ${ex(e.example)}` +
        (e.example.explanation ? `<br><span class="sub">${esc(e.example.explanation)}</span>` : "") + "</li>").join("")}</ol>`
    : `<p class="sub">No mistakes logged this week.</p>`;
  const failing = n.failing_grammar.length
    ? `<ul>${n.failing_grammar.map(g => `<li>${esc(g.label)} (lesson ${g.lesson}): ` + (g.uses
        ? `${g.correct} right first time of ${g.uses} uses${!g.last_ok ? ", the last one wrong" : ""}`
        : "not used in roleplay yet") + "</li>").join("")}</ul>
       <p class="sub">Each needs ${n.gate_uses} uses right the first time, the last one included, before the speaking
         loop uses it. If most are still short by class, the chapter needs another roleplay, or the bar is too high.</p>`
    : `<p class="sub">Nothing waiting: all new grammar has passed.</p>`;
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
    <p class="sub">Since ${fmtDate(n.since)}. Take this to class.</p>
    <h3>Your most frequent mistakes</h3>${errors}
    <h3>Grammar that hasn't passed yet</h3>${failing}
    <h3>A question for your teacher</h3>
    <p>${n.question ? esc(n.question) : `<span class="sub">Nothing stood out this week.</span>`}</p>
    <h3>Did your teacher agree with Kaiwa?</h3>
    <p class="sub">After class, mark the corrections your teacher looked at. It's how Kaiwa's corrections get checked. ${trust}</p>
    ${rows ? `<div class="wk-corrections">${rows}</div>` : `<p class="sub">No corrections this week.</p>`}`;
  $$(".wk-teacher button", body).forEach(b => b.addEventListener("click", async () => {
    const row = b.closest(".fixline"), on = b.classList.contains("on");
    await api.post("/api/week/teacher", { message_id: +row.dataset.m, attempt: +row.dataset.a,
                                          index: +row.dataset.i, verdict: on ? null : b.dataset.v });
    wkNote();
  }));
}
