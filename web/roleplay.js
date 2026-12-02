/* Kaiwa — typed roleplay: reading and writing (ROLEPLAY.md).
   Your writing comes first: a reply with mistakes comes back marked (where and
   what kind) for you to fix; the answer appears only after your retry, or when
   you ask for it. A hint needs something you've written, and is one word. */
"use strict";

const rp = { sid: null, busy: false, repair: null, hinted: false, kana: true, audio: null, ended: false };
const RP_JA = /[぀-ヿ㐀-鿿]/;

$("#card-roleplay").addEventListener("click", rpStart);
$("#rp-back").addEventListener("click", () => show(planReturn()));
/* furigana: on everything by default; off, it's hidden on words you know
   (try the reading, then tap to check) */
$("#rp-furigana").addEventListener("change", e => {
  $("#messages").classList.toggle("rp-all-furigana", e.target.checked);
  api.post("/api/settings", { roleplay_furigana_all: e.target.checked });
  state.settings.roleplay_furigana_all = e.target.checked;
  const h = $(".rp-howto-text"); if (h) h.textContent = rpHowto();
});
const rpHowto = () => $("#rp-furigana").checked
  ? "Tap a word for its English. Turn off “all ふりがな” to hide furigana on words you know and test your reading."
  : "Furigana is hidden on words you know: read them yourself, tap a word to check its reading, and tap again for its English.";

/* speak each partner line aloud as it arrives (and the latest one, when turned on) */
$("#rp-autoplay").addEventListener("change", e => {
  api.post("/api/settings", { roleplay_autoplay: e.target.checked });
  state.settings.roleplay_autoplay = e.target.checked;
  if (e.target.checked && rp.lastSpeak) rpSay(rp.lastSpeak, 1.0);
  if (!e.target.checked) rpLeave();
});
$("#rp-end").addEventListener("click", rpEnd);

function rpLeave() {
  if (rp.audio) { rp.audio.pause(); rp.audio = null; }
  const g = $("#rp-gloss"); if (g) g.classList.add("hidden");
}

const rpScroll = () => { const m = $("#messages"); m.scrollTop = m.scrollHeight; };
function rpMsg(role) {
  const div = document.createElement("div");
  div.className = `msg ${role}`;
  div.innerHTML = `<div class="who">${role === "ai" ? "相手 Partner" : "You"}</div><div class="bubble"></div>`;
  $("#messages").appendChild(div);
  rpScroll();
  return div;
}
function rpComposer(on) {
  rp.busy = !on;
  $("#chat-input").disabled = !on || rp.ended;
  $("#send-btn").disabled = !on || rp.ended;
  rpHintState();
  if (on && !rp.ended) $("#chat-input").focus();
}

async function rpStart() {
  if (rp.sid && !rp.ended) { show("chat"); return; }   // pick up the open scene
  Object.assign(rp, { sid: null, repair: null, hinted: false, ended: false });
  show("chat");
  rpSetKana(state.settings.romaji_input !== false);
  rpLoadIme();
  $("#rp-furigana").checked = state.settings.roleplay_furigana_all !== false;
  $("#messages").classList.toggle("rp-all-furigana", $("#rp-furigana").checked);
  $("#rp-autoplay").checked = !!state.settings.roleplay_autoplay;
  rp.lastSpeak = "";
  $("#rp-title").textContent = "Typed roleplay";
  $("#rp-sub").textContent = "";
  $("#hints").classList.add("hidden");
  $("#messages").innerHTML = `<div class="scene-card loading">${icon("loader", "spin")} Designing a scene around what you know…</div>`;
  rpComposer(false);
  const r = await fetch("/api/roleplay/sessions", { method: "POST" });
  const v = await r.json().catch(() => ({}));
  if (!r.ok) { $("#messages").innerHTML = `<div class="scene-card">⚠️ ${esc(v.error || "Couldn't start")}</div>`; return; }
  rp.sid = v.session_id;
  const s = v.scene;
  $("#rp-title").textContent = s.title;
  $("#rp-sub").textContent = s.setting;
  const grammar = (v.grammar_targets || []).map(g => `<div class="g-target"><b>${esc(g.label)}</b>: ${esc(g.meaning)}</div>`).join("");
  $("#messages").innerHTML = `<div class="scene-card">
    <div class="scene-head">${icon("target")} ${esc(s.title)}</div>
    <p>${esc(s.intro)}</p>
    <div class="scene-roles"><span><b>You:</b> ${esc(s.user_role)}</span><span><b>Them:</b> ${esc(s.ai_role)}</span></div>
    ${grammar ? `<div class="scene-grammar"><div class="scene-sub">${icon("target")} Grammar to use</div>${grammar}</div>` : ""}
    <p class="sub rp-howto"><span class="rp-howto-text">${esc(rpHowto())}</span>${v.warning ? `<br>${icon("info")} ${esc(v.warning)}` : ""}</p>
  </div>`;
  rpPartner();
}

async function rpPartner() {
  rpComposer(false);
  const div = rpMsg("ai"), bubble = $(".bubble", div);
  bubble.innerHTML = `<span class="typing"><span></span><span></span><span></span></span>`;
  const r = await fetch(`/api/roleplay/sessions/${rp.sid}/partner`, { method: "POST" });
  const m = await r.json().catch(() => ({}));
  if (!r.ok) {
    bubble.innerHTML = `⚠️ ${esc(m.error || "No reply")} <button class="btn small">Try again</button>`;
    $("button", bubble).addEventListener("click", () => { div.remove(); rpPartner(); });
    return;
  }
  bubble.innerHTML = rpTokens(m.tokens) + `<div class="trans-line hidden">${esc(m.english || "(no translation)")}</div>`;
  $$(".tok", bubble).forEach(t => t.addEventListener("click",
    e => rpTap(e, t, bubble, `/api/roleplay/messages/${m.id}/lookup`, $("#messages").classList.contains("rp-all-furigana"))));
  const acts = document.createElement("div");
  acts.className = "msg-actions";
  acts.innerHTML = `<button>${icon("volume-2")} Play</button><button>${icon("turtle")} Slow</button>` +
                   `<button>${icon("languages")} English</button>`;
  const [play, slow, en] = $$("button", acts);
  play.addEventListener("click", () => rpSay(m.speak, 1.0));
  slow.addEventListener("click", () => rpSay(m.speak, 0.7));
  en.addEventListener("click", () => { $(".trans-line", bubble).classList.toggle("hidden"); rpScroll(); });
  div.appendChild(acts);
  rpScroll();
  rp.lastSpeak = m.speak;
  if ($("#rp-autoplay").checked) rpSay(m.speak, 1.0);
  if (m.scene_over) return rpEnd();          // the partner closed the scene: say so, and offer what's next
  rpComposer(true);
}

/* a partner line: words are tappable; known ones (with an item) start with their furigana hidden */
function rpTokens(tokens) {
  return tokens.map(t => {
    const ruby = t.ruby.map(seg => seg.r ? `<ruby>${esc(seg.t)}<rt>${esc(seg.r)}</rt></ruby>` : esc(seg.t)).join("");
    if (!t.word) return ruby;
    const known = t.item != null;
    return `<span class="tok${known ? " rp-known" : ""}" data-s="${esc(t.surface)}"` +
      (known ? ` data-item="${esc(t.item)}" data-w="${t.w}"` : "") + `>${ruby}</span>`;
  }).join("");
}

/* first tap on a known word: its reading (all its pieces, 土曜 + 日); the next tap,
   or a tap on any other word: its English. Both are logged as lookups, never Anki grades. */
/* scope: the line or story the word is in (its pieces reveal together);
   url: where the tap is logged and the gloss comes from */
async function rpTap(e, tok, scope, url, allFurigana) {
  e.stopPropagation();
  const item = tok.dataset.item || "";
  if (item && !allFurigana && tok.classList.contains("rp-known")) {
    $$(`.tok[data-w="${tok.dataset.w}"]`, scope).forEach(x => x.classList.remove("rp-known"));
    api.post(url, { kind: "reading", item });
    return;
  }
  rpGloss(tok, "…");
  const r = await api.post(url, { kind: "meaning", item, surface: tok.dataset.s }).catch(() => ({}));
  rpGloss(tok, r.meaning ? r : "(no meaning found)");
}
/* the gloss pop-up: a word's English, with Save (for Anki) */
function rpGloss(tok, r) {
  let pop = $("#rp-gloss");
  if (!pop) {
    pop = document.createElement("div");
    pop.id = "rp-gloss";
    pop.className = "rp-gloss";
    document.body.appendChild(pop);
    document.addEventListener("click", () => pop.classList.add("hidden"));
    pop.addEventListener("click", e => e.stopPropagation());
  }
  if (typeof r === "string") pop.textContent = r;
  else {
    pop.innerHTML = `<span>${esc(r.meaning)}</span> <button class="rp-save" title="Save it for an Anki import file">` +
      `${icon("layers")} Save</button>`;
    $(".rp-save", pop).addEventListener("click", async ev => {
      const b = ev.currentTarget;
      const out = await api.post("/api/roleplay/saved", r).catch(() => ({}));
      b.outerHTML = out.saved ? `<small>saved (${out.count} waiting for Anki)</small>` : "<small>already saved</small>";
    });
  }
  pop.classList.remove("hidden");
  const b = tok.getBoundingClientRect();
  pop.style.left = `${Math.max(8, Math.min(b.left, window.innerWidth - 260))}px`;
  pop.style.top = `${b.bottom + 6}px`;
}

function rpSay(text, speed) {
  rpLeave();
  const v = encodeURIComponent(state.settings.voice || "");
  rp.audio = new Audio(`/api/tts?text=${encodeURIComponent(text)}&speed=${speed}&voice=${v}`);
  rp.audio.play().catch(() => {});
}

/* the learner's text with marked stretches underlined, each labelled with its kind */
function rpMarked(text, marks) {
  const placed = marks.filter(m => m.start != null).sort((a, b) => a.start - b.start);
  let out = "", pos = 0;
  for (const m of placed) {
    out += esc(text.slice(pos, m.start)) +
      `<span class="rp-mark" title="${esc(m.label)}">${esc(text.slice(m.start, m.end))}</span>`;
    pos = m.end;
  }
  return out + esc(text.slice(pos));
}
const rpKinds = marks => marks.map(m => `<li>${m.start == null ? "Somewhere: " : ""}<b>${esc(m.label)}</b></li>`).join("");

/* revealed corrections; with mid, each asks whether it was a real mistake
   (how often the checker is right is one of the plan's open questions) */
function rpAnswers(list, mid) {
  // when your teacher often disagreed with Kaiwa, corrections are shown as suggestions (Part 3)
  const sug = typeof planState !== "undefined" && planState?.teacher?.suggestions;
  return list.map(e => `<div class="fixline">${icon("pencil")} ${sug ? `<small class="sub">Suggestion:</small> ` : ""}<span class="wrong">${esc(e.wrong)}</span> → ` +
    `<span class="right">${esc(e.right)}</span> <small class="sub">${esc(e.label)}</small>` +
    `<br><span class="why">${esc(e.explanation || "")}</span>` +
    (mid ? ` <span class="rp-verdict" data-m="${mid}" data-a="${e.attempt}" data-i="${e.index}">Right?` +
      ` <button data-v="1">yes</button><button data-v="0">no</button></span>` : "") + `</div>`).join("");
}
document.addEventListener("click", async e => {
  const b = e.target.closest(".rp-verdict button");
  if (!b) return;
  const v = b.parentElement;
  await api.post(`/api/roleplay/messages/${v.dataset.m}/verdict`,
                 { attempt: +v.dataset.a, index: +v.dataset.i, right: b.dataset.v === "1" }).catch(() => {});
  v.innerHTML = b.dataset.v === "1" ? "✓ noted" : "✗ noted: not a real mistake";
});

async function rpSubmit() {
  if (rp.busy || rp.ended || !rp.sid) return;
  const inp = $("#chat-input");
  let text = inp.value.trim();
  if (rp.kana) text = wanakana.toKana(text);   // finish a trailing "n" → ん
  if (!text) return;
  inp.value = "";
  rpUpdateKanjiBar();
  $("#hints").classList.add("hidden");
  rpComposer(false);
  if (rp.repair) return rpRetry(text);

  const div = rpMsg("user"), bubble = $(".bubble", div);
  bubble.textContent = text;
  const note = document.createElement("div");
  note.className = "correction";
  note.innerHTML = `${icon("loader", "spin")} checking…`;
  div.appendChild(note);
  rpScroll();
  const r = await api.post(`/api/roleplay/sessions/${rp.sid}/write`, { text, hinted: rp.hinted }).catch(() => ({ error: "offline" }));
  rp.hinted = false;
  if (r.error) { note.className = "correction fix"; note.textContent = "⚠️ " + r.error; rpComposer(true); return; }
  if (r.ok) {
    note.className = "correction good";
    note.innerHTML = r.unchecked ? `${icon("info")} Couldn't be checked this time.` : `${icon("check")} No mistakes found.`;
    return rpPartner();
  }
  // marked: where and what kind, no answer yet; your text goes back in the box to fix
  bubble.innerHTML = rpMarked(text, r.marks);
  note.className = "correction fix";
  note.innerHTML = `Something to fix (${r.marks.length}):<ul class="rp-kinds">${rpKinds(r.marks)}</ul>` +
    `<div class="rp-repair-btns"><span class="sub">Fix it in the box and send.</span> <button class="btn small">Show me the answer</button></div>`;
  $("button", note).addEventListener("click", rpReveal);
  rp.repair = { id: r.id, div, note };
  inp.value = text;
  inp.placeholder = "Fix the marked parts and send";
  rpComposer(true);
}

async function rpRetry(text) {
  const { id, div, note } = rp.repair;
  $(".bubble", div).textContent = text;
  note.innerHTML = `${icon("loader", "spin")} checking your fix…`;
  const r = await api.post(`/api/roleplay/messages/${id}/retry`, { text, hinted: rp.hinted }).catch(() => ({ error: "offline" }));
  rp.hinted = false;
  if (r.error) { note.textContent = "⚠️ " + r.error; rp.repair = null; return rpPartner(); }
  if (r.marks && r.marks.length) $(".bubble", div).innerHTML = rpMarked(text, r.marks);
  note.className = `correction ${r.fixed ? "good" : "fix"}`;
  note.innerHTML = r.fixed
    ? `${icon("check")} Fixed.<div class="rp-was">${rpAnswers(r.first, id)}</div>`
    : `Still to fix:${rpAnswers(r.errors, id)}` + (r.corrected ? `<div class="rp-corrected">${esc(r.corrected)}</div>` : "");
  rpAfterRepair();
}

async function rpReveal() {
  if (!rp.repair) return;
  const { id, note } = rp.repair;
  rpComposer(false);
  const r = await api.post(`/api/roleplay/messages/${id}/reveal`).catch(() => ({ error: "offline" }));
  if (r.error) { note.textContent = "⚠️ " + r.error; return rpComposer(true); }
  note.innerHTML = rpAnswers(r.first, id) + (r.corrected ? `<div class="rp-corrected">${esc(r.corrected)}</div>` : "");
  rpAfterRepair();
}

function rpAfterRepair() {
  rp.repair = null;
  $("#chat-input").value = "";
  $("#chat-input").placeholder = rp.kana ? "Type romaji → かな" : "Type in Japanese";
  rpScroll();
  rpPartner();
}

/* hints: only after an attempt, and one word */
function rpHintState() {
  const has = RP_JA.test(rp.kana ? wanakana.toKana($("#chat-input").value) : $("#chat-input").value);
  $("#hint-btn").disabled = rp.busy || rp.ended || !has;
}
$("#hint-btn").addEventListener("click", async () => {
  const inp = $("#chat-input");
  const attempt = rp.kana ? wanakana.toKana(inp.value) : inp.value;
  const h = $("#hints");
  h.classList.remove("hidden");
  h.innerHTML = `<div class="hint-card">${icon("lightbulb")} thinking…</div>`;
  const r = await api.post(`/api/roleplay/sessions/${rp.sid}/hint`, { attempt }).catch(() => ({ error: "offline" }));
  rp.hinted = rp.hinted || !!r.word;
  h.innerHTML = `<div class="hint-card">${icon("lightbulb")} ${r.error ? esc(r.error)
    : `${r.word ? `<b>${esc(r.word)}</b> · ` : ""}${esc(r.pointer || "")}`}</div>` +
    `<button class="hint-close" title="Close">${icon("x")}</button>`;
  $(".hint-close", h).addEventListener("click", () => h.classList.add("hidden"));
  inp.focus();
});

async function rpEnd() {
  if (!rp.sid || rp.ended) return show(planReturn());
  rp.ended = true;
  rpComposer(false);
  const r = await api.post(`/api/roleplay/sessions/${rp.sid}/end`).catch(() => ({}));
  const div = document.createElement("div");
  div.className = "scene-card";
  div.innerHTML = `<div class="scene-head">${icon("check")} Scene complete</div>` +
    `<p>${r.replies || 0} replies written · ${r.clean_first_time || 0} with nothing to fix · ` +
    `${r.fixed_on_retry || 0} of ${r.marked || 0} marked ones fixed by you · ${r.hints || 0} with a hint · ` +
    `${r.looked_up || 0} words looked up</p>` +
    `<div class="rp-repair-btns">` + (planActive()
      ? `<button class="btn small primary" data-go="session">${icon("send-horizontal")} Continue the session</button>`
      : `<button class="btn small primary" data-go="home">Home</button>`) +
    `<button class="btn small" data-go="new">Another scene (extra practice)</button></div>`;
  $$("button", div).forEach(b => b.addEventListener("click", () => {
    if (b.dataset.go === "new") rpStart();
    else show(planReturn());
  }));
  $("#messages").appendChild(div);
  rpScroll();
}

/* composer: romaji → kana (WanaKana), learned-kanji suggestions */
$("#send-btn").addEventListener("click", rpSubmit);
$("#chat-input").addEventListener("keydown", e => {
  if (e.key === "Tab" && rpCands.length) { e.preventDefault(); rpAcceptKanji(rpCands[0]); return; }
  if (e.key === "Enter" && !e.isComposing) rpSubmit();
});
function rpSetKana(on) {
  const inp = $("#chat-input"), btn = $("#kana-btn");
  if (on && !rp.kanaBound) { wanakana.bind(inp, { IMEMode: true }); rp.kanaBound = true; }
  if (!on && rp.kanaBound) { wanakana.unbind(inp); rp.kanaBound = false; }
  rp.kana = on;
  btn.textContent = on ? "あ" : "A";
  btn.classList.toggle("on", on);
  btn.title = on ? "Typing romaji → kana (click to use your own Japanese keyboard)" : "Your own keyboard (click for romaji → kana)";
  inp.placeholder = on ? "Type romaji → かな   nn = ん · - = ー · CAPS = カタカナ" : "Type in Japanese";
}
$("#kana-btn").addEventListener("click", () => {
  rpSetKana(!rp.kana);
  api.post("/api/settings", { romaji_input: rp.kana });
  state.settings.romaji_input = rp.kana;
  rpUpdateKanjiBar();
  $("#chat-input").focus();
});

/* kana → kanji: only kanji you've learned, so choosing the right one is recall
   practice (the check marks a wrong one as "kanji: same sound, different word") */
let rpIme = {}, rpImeMax = 0, rpCands = [];
async function rpLoadIme() {
  const r = await api.get("/api/ime").catch(() => null);
  rpIme = (r && r.table) || {};
  rpImeMax = Math.max(0, ...Object.keys(rpIme).map(k => k.length));
}
function rpUpdateKanjiBar() {
  const inp = $("#chat-input"), bar = $("#kanji-bar");
  rpCands = [];
  if (rp.kana) {
    const run = (inp.value.slice(0, inp.selectionStart).match(/[ぁ-ゖー]+$/) || [""])[0];
    for (let n = Math.min(run.length, rpImeMax); n >= 1; n--) {
      const kana = run.slice(-n);
      (rpIme[kana] || []).forEach(kanji => rpCands.push({ kana, kanji }));
    }
  }
  rpCands = rpCands.slice(0, 8);
  bar.classList.toggle("hidden", !rpCands.length);
  bar.innerHTML = rpCands.map((c, i) => `<button type="button" data-i="${i}">${esc(c.kanji)}<small>${esc(c.kana)}</small></button>`).join("");
}
function rpAcceptKanji(c) {
  const inp = $("#chat-input"), pos = inp.selectionStart, start = pos - c.kana.length;
  inp.value = inp.value.slice(0, start) + c.kanji + inp.value.slice(pos);
  inp.setSelectionRange(start + c.kanji.length, start + c.kanji.length);
  inp.focus();
  rpUpdateKanjiBar();
}
$("#kanji-bar").addEventListener("mousedown", e => e.preventDefault());
$("#kanji-bar").addEventListener("click", e => {
  const b = e.target.closest("button");
  if (b) rpAcceptKanji(rpCands[+b.dataset.i]);
});
["input", "click", "keyup"].forEach(ev =>
  $("#chat-input").addEventListener(ev, () => setTimeout(() => { rpUpdateKanjiBar(); rpHintState(); })));
