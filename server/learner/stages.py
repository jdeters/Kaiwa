"""Grammar stages ("Part 3: Session planner"): where each taught grammar point
is on its way from class to timed speaking.

  taught          marked taught (a lesson or a single point), not yet used
                  right in roleplay. Used as a roleplay writing target only.
  practicing      used right at least once. Writing targets and the partner's
                  lines (reading).
  speaking-ready  `gate_uses` uses right the first time, on at least
                  `gate_days` different days, the last use right. The fluency
                  loop may use it. Drawing `return_corrections` corrections in
                  its last `return_window` fluency uses sends it back to
                  practicing, where it has to pass the gate again.

Points taught before grammar_gate_since start speaking-ready (they were
already in the speaking loop). Timed repetition can lock errors in (Part 1),
so a form needs spaced evidence of accuracy before the fluency loop speeds it
up. The thresholds are the plan's design, untested; the return rule is its
own addition.

Pure: events in, stages out.
"""
from datetime import date

TAUGHT, PRACTICING, READY = "taught", "practicing", "speaking-ready"


def stages(points: dict, roleplay: list, fluency: list, cfg: dict) -> dict:
    """points: {concept: {"taught_at": epoch seconds, "grandfathered": bool}}.
    roleplay: [{item_id, kind (use | error), detail, ts, session_id}].
    fluency: [{concept, ts, corrected: bool}], one per fluency session that
    used the point. Returns {concept: {"stage", "correct", "days", "uses",
    "last_ok", "since" (when it entered this stage), "fluency": [corrected, …]
    (the recent window)}}."""
    st = {c: {"stage": READY if p.get("grandfathered") else TAUGHT, "correct": 0, "days": set(), "uses": 0,
              "last_ok": False, "since": p.get("taught_at") or 0, "fluency": []} for c, p in points.items()}
    events = ([("rp", e["ts"], e) for e in roleplay if e["item_id"] in st and e["kind"] in ("use", "error")]
              + [("fl", f["ts"], f) for f in fluency if f["concept"] in st])
    for src, ts, e in sorted(events, key=lambda x: x[1]):
        cid = e["item_id"] if src == "rp" else e["concept"]
        s = st[cid]
        if ts < (points[cid].get("taught_at") or 0):
            continue                                    # from before it was marked taught
        if src == "rp" and s["stage"] != READY:
            ok = e["kind"] == "use" and not e.get("detail")    # right the first time, no hint
            s["uses"] += 1
            s["last_ok"] = ok
            if ok:
                s["correct"] += 1
                s["days"].add(date.fromtimestamp(ts))
                if s["stage"] == TAUGHT:
                    s.update(stage=PRACTICING, since=ts)
            if (s["correct"] >= cfg["grammar_gate_uses"] and len(s["days"]) >= cfg["grammar_gate_days"]
                    and s["last_ok"]):
                s.update(stage=READY, since=ts, fluency=[])
        elif src == "fl" and s["stage"] == READY:
            s["fluency"] = (s["fluency"] + [bool(e["corrected"])])[-cfg["grammar_return_window"]:]
            if sum(s["fluency"]) >= cfg["grammar_return_corrections"]:
                s.update(stage=PRACTICING, since=ts, correct=0, days=set(), uses=0, last_ok=False, fluency=[])
    return {c: {**s, "days": len(s["days"])} for c, s in st.items()}
