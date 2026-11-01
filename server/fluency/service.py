"""Fluency glue: builds scenes from the learner's eligible material and keeps
the generation log (server/db.py)."""
import random

from .. import db
from ..learner import service as learner
from . import config, scene

# Placeholder settings until the recurring cast and settings arrive (R7).
DEFAULT_SETTINGS = ["a café near the office", "a train station", "home, in the evening",
                    "a small shop", "the office, at lunch"]


def make_scene(client, model: str, setting: str | None = None, cast: list = (),
               rng: random.Random | None = None, targets: list | None = None) -> dict | None:
    """A validated scene (R2) for the current eligible material, stored for reuse.
    Returns None only if generation and every cached scene fail."""
    rng = rng or random.Random()
    profile, cfg = learner.eligible(), config.load()
    concepts = learner._cache["concepts"]
    targets = targets if targets is not None else scene.select_targets(profile, cfg, rng, db.fluency_events())
    draft = scene.claude_drafter(client, model, scene.scene_system_prompt(profile, concepts))
    entries = []
    out = scene.generate_scene(draft, profile, targets, cfg, setting=setting or rng.choice(DEFAULT_SETTINGS),
                               cast=list(cast), concepts=concepts, cached=db.cached_scenes(),
                               log=entries.append)
    if out and out["status"] != "fallback":
        out["id"] = db.add_scene(out)
    for e in entries:
        db.log_generation({**e, "scene_id": (out or {}).get("id")})
    return out
