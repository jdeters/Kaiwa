"""How a conversation's practice targets went (✓ / ~ / · in the session report).

Choosing targets is the fluency scheduler's job (server/fluency/scheduler.py,
R5: speed and consistency). The interval scheduler that used to live here was
recall-probability scheduling, which fluency practice doesn't use.
"""


def report(targets: list, session_obs) -> list:
    """How each target went in a session. session_obs: (kind, item, outcome) rows."""
    seen: dict = {}
    for kind, item, outcome in session_obs:
        seen.setdefault((kind, item), set()).add(outcome)
    out = []
    for t in targets:
        outcomes = seen.get((t["kind"], t["item"]), set())
        result = ("hit" if "independent" in outcomes else
                  "tried" if "error" in outcomes else
                  "assisted" if outcomes & {"echo", "hint"} else "missed")
        out.append({**t, "result": result})
    return out
