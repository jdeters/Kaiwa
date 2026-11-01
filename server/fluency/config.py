"""The single fluency config: content/fluency.yaml, overridden by data/fluency.yaml."""
import os

import yaml

from ..learner.grammar import CONTENT, ROOT

DEFAULTS_PATH = os.path.join(CONTENT, "fluency.yaml")
OVERRIDES_PATH = os.path.join(ROOT, "data", "fluency.yaml")


def load(overrides_path: str = OVERRIDES_PATH) -> dict:
    with open(DEFAULTS_PATH, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    if os.path.exists(overrides_path):
        with open(overrides_path, encoding="utf-8") as f:
            extra = yaml.safe_load(f) or {}
        unknown = set(extra) - set(cfg)
        if unknown:
            raise ValueError(f"{overrides_path}: unknown keys {sorted(unknown)}")
        cfg.update(extra)
    return cfg
