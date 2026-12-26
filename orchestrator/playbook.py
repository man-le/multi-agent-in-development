"""The playbook of a brain: one note per run. A new note is `pending`, and no agent sees it until a person approves it.

The state is in the note itself, so you can read it in Obsidian:
    review: pending | approved | withdrawn       owner, approved_by, expires, sources
An approved note that is edited afterwards needs approval again.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
from pathlib import Path

import yaml

from .audit import redact
from .brains import split_note
from .config import Config, ConfigError

OUTCOMES = ("verified", "unchecked", "unverified", "failed", "no_evidence", "refused", "blocked")


def fingerprint(body: str) -> str:
    return hashlib.sha256("\n".join(line.rstrip() for line in body.strip().splitlines()).encode()).hexdigest()


def state(text: str) -> str:
    """pending | approved | changed | expired | withdrawn"""
    head, body = split_note(text)
    if head.get("review") != "approved":
        return "withdrawn" if head.get("review") == "withdrawn" else "pending"
    if head.get("approved_text") != fingerprint(body):
        return "changed"
    return "approved" if head.get("owner") and str(head.get("expires", "")) >= dt.date.today().isoformat() else "expired"


def write(path: Path, head: dict, body: str) -> None:
    path.write_text("---\n" + yaml.safe_dump(head, sort_keys=False, allow_unicode=True) + "---\n" + body, encoding="utf-8")


def save(config: Config, name: str, entry: dict) -> Path | None:
    """Add one pending note. Only the orchestrator calls this."""
    brain = config.brains[name]
    rules = brain["playbook"]
    if entry["outcome"] not in rules["save"]:
        return None
    today = dt.date.today()
    head = {"type": "playbook", "review": "pending", "owner": rules.get("owner"), "expires": None, "task": entry["task"],
            "outcome": entry["outcome"], "user": entry["user"], "date": today.isoformat(), "attempts": entry["attempts"],
            "run": entry["run"], "sources": entry["sources"][:50]}
    lines = [f"# {redact(entry['prompt'])[:100]}".replace("\n", " "), "",
             f"**Asked for:** {redact(entry['prompt'])[:1000]}", "",
             f"**Result:** {redact(entry['summary'])[:1500]}", ""]
    for title, items in (("What failed first", entry["failed_first"]), ("Still open", entry["open"])):
        if items:
            lines += [f"**{title}:**", *[f"- {redact(x)[:300]}" for x in items[:10]], ""]
    lines += [f"**Full result:** {entry['folder']}", "", "**Your corrections:** (add notes here, then approve)", ""]
    folder = brain["vault"] / rules["folder"]
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{today.isoformat()}-{entry['run']}.md"
    write(path, head, "\n".join(lines))
    return path


# ---- what a person does

def notes(config: Config, name: str | None = None) -> list[tuple[str, Path, str]]:
    """(brain, file, state) of every note, oldest first."""
    if name and name not in config.brains:
        raise ConfigError(f"There is no brain named {name}.")
    found = []
    for brain in [name] if name else config.brains:
        folder = config.brains[brain]["vault"] / config.brains[brain]["playbook"]["folder"]
        found += [(brain, p, state(p.read_text(encoding="utf-8", errors="replace"))) for p in sorted(folder.glob("*.md"))]
    return found


def _find(config: Config, name: str, note: str) -> tuple[Path, dict, str]:
    wanted = note.removesuffix(".md")
    match = [p for _, p, _ in notes(config, name) if p.stem == wanted or p.stem.endswith(wanted)]
    if len(match) != 1:
        raise ConfigError(f"{'No' if not match else 'More than one'} playbook note of {name} fits {note}. List them with: python run.py playbook")
    head, body = split_note(match[0].read_text(encoding="utf-8"))
    if head.get("__unreadable__") or not head:
        raise ConfigError(f"The header of {match[0].name} is not valid YAML. Correct it first.")
    return match[0], head, body


def approve(config: Config, name: str, note: str, by: str, owner: str | None = None, days: int | None = None) -> Path:
    path, head, body = _find(config, name, note)
    rules = config.brains[name]["playbook"]
    if rules.get("approved_by") and by not in rules["approved_by"]:
        raise ConfigError(f"{by} may not approve playbook notes for {name}. Allowed: {', '.join(rules['approved_by'])}")
    expires = dt.date.today() + dt.timedelta(days=int(days or rules["expires_after_days"]))
    head |= {"review": "approved", "owner": owner or head.get("owner") or by, "approved_by": by,
             "approved_on": dt.date.today().isoformat(), "expires": expires.isoformat(), "approved_text": fingerprint(body)}
    write(path, head, body)
    return path


def withdraw(config: Config, name: str, note: str, by: str) -> tuple[Path, list[str]]:
    """Roll back: no later run sees the note. Also returns the runs that did see it, so a person can look at them again."""
    path, head, body = _find(config, name, note)
    head |= {"review": "withdrawn", "withdrawn_by": by, "withdrawn_on": dt.date.today().isoformat()}
    write(path, head, body)
    note_id = f"{name}:{path.relative_to(config.brains[name]['vault']).as_posix()}"
    used = []
    for log in sorted(config.runs.glob("*/audit.jsonl")):
        for line in log.read_text(encoding="utf-8").splitlines():
            if note_id in line and note_id in (json.loads(line).get("notes") or []):
                used.append(log.parent.name)
                break
    return path, used
