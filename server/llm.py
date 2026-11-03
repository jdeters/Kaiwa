"""Claude access for Kaiwa: the API key and model settings. Content is
generated and validated in fluency/content.py."""
import os

import anthropic

from .learner.grammar import ROOT

MODELS = ["claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-5-5"]  # first = default


def load_env():
    """Read KEY=value lines from ./.env into the environment (never overriding it)."""
    path = os.path.join(ROOT, ".env")
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.strip().split("=", 1)
                os.environ.setdefault(k, v)


load_env()


def api_key(settings: dict) -> str:
    """Key saved in Settings, else ANTHROPIC_API_KEY from the environment / .env."""
    return (settings.get("api_key_anthropic") or "").strip() or os.environ.get("ANTHROPIC_API_KEY", "")


def model(settings: dict) -> str:
    m = settings.get("claude_model")
    return m if m in MODELS else MODELS[0]


def client(settings: dict) -> anthropic.Anthropic:
    return anthropic.Anthropic(api_key=api_key(settings))


def not_ready_reason(settings: dict) -> str | None:
    if not api_key(settings):
        return "No Anthropic API key — add one in Settings (or ANTHROPIC_API_KEY in .env)"
    return None
