"""Claude calls shared by content generation: the message call with server-side
refusal fallback, and the always-allowed word list for prompts.

The learner model, not the LLM, decides what's allowed: everything Claude
writes is validated before it's stored (fluency/content.py).
"""
import os

import yaml

from . import grammar

# Server-side refusal fallback is available on Opus/Sonnet, not Haiku.
FALLBACK_MODELS = {"claude-opus-5-5", "claude-sonnet-5-5"}


def create_message(client, model: str, **kwargs):
    """messages.create with server-side refusal fallback where the model supports it."""
    if model in FALLBACK_MODELS:
        resp = client.beta.messages.create(
            model=model, betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs)
    else:
        resp = client.messages.create(model=model, **kwargs)
    if resp.stop_reason == "refusal":
        raise RuntimeError(f"model refused: {getattr(resp, 'stop_details', None)}")
    return resp


def _load_closed() -> list:
    with open(os.path.join(grammar.CONTENT, "closed_class.yaml"), encoding="utf-8") as f:
        return yaml.safe_load(f)["words"]


def _load_suffixes() -> list:
    """Counters and name suffixes, allowed only right after a number or a name."""
    with open(os.path.join(grammar.CONTENT, "closed_class.yaml"), encoding="utf-8") as f:
        return yaml.safe_load(f).get("suffixes") or []
