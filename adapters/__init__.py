"""One file per agent product. Any file here with a class named Agent is available in agents.yaml."""
from __future__ import annotations

import importlib

from pathlib import Path

NOT_AGENTS = {"__init__", "base", "compatibility"}


def names() -> list[str]:
    return sorted(p.stem for p in Path(__file__).parent.glob("*.py") if p.stem not in NOT_AGENTS)


def get(name: str, config):
    if name not in names():
        from orchestrator.config import ConfigError
        raise ConfigError(f"There is no agent named {name}. Known: {', '.join(names())}")
    return importlib.import_module(f"adapters.{name}").Agent(config)
