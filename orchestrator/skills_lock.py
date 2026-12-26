"""Skill approval. A skill loads only when its files match the version a person approved."""
from __future__ import annotations

import hashlib
import time
from pathlib import Path

import yaml

from .config import Config, ConfigError, read_yaml


def fingerprint(folder: Path) -> str:
    """Hash of every file in the skill. Windows and Unix line endings give the same hash."""
    total = hashlib.sha256()
    for path in sorted(p for p in folder.rglob("*") if p.is_file() and "__pycache__" not in p.parts):
        total.update(path.relative_to(folder).as_posix().encode() + b"\0")
        total.update(path.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return total.hexdigest()


def approved(config: Config, key: str, folder: Path) -> bool:
    entry = (read_yaml(config.root / "skills.lock.yaml", {}) or {}).get(key) or {}
    return entry.get("sha256") == fingerprint(folder)


def approve(config: Config, key: str, folder: Path, by: str) -> None:
    path = config.root / "skills.lock.yaml"
    data = read_yaml(path, {}) or {}
    data[key] = {"sha256": fingerprint(folder), "approved_by": by, "date": time.strftime("%Y-%m-%d")}
    path.write_text("# Approved skill versions. Written by `python run.py approve-skills`.\n"
                    + yaml.safe_dump(data), encoding="utf-8")


def approve_brain(config: Config, brain_name: str, by: str, only: str | None = None) -> list[str]:
    if brain_name not in config.brains:
        raise ConfigError(f"There is no brain named {brain_name}.")
    brain = config.brains[brain_name]
    allowed = brain["skills"].get("approved_by")
    if allowed and by not in allowed:
        raise ConfigError(f"{by} may not approve skills for {brain_name}. Allowed: {', '.join(allowed)}")
    done = []
    for folder in skill_folders(brain):
        if only in (None, folder.name):
            approve(config, f"{brain_name}/{folder.name}", folder, by)
            done.append(folder.name)
    return done


def skill_folders(brain: dict) -> list[Path]:
    base = brain["vault"] / brain["skills"]["folder"]
    return sorted(p.parent for p in base.glob("*/SKILL.md")) if base.is_dir() else []
