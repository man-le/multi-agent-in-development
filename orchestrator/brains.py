"""Brains: notes, skills and a playbook, one Markdown (Obsidian) folder per area."""
from __future__ import annotations

import fnmatch
import math
import os
import re
import shutil
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from . import skills_lock
from .config import Config, ConfigError

WORD = re.compile(r"[\w#+.]*[\w#+]", re.UNICODE)
COMMON = set("a an and are as at be by for from has have in is it its of on or that the this to was we with you".split())


def words(text: str) -> list[str]:
    return [w for w in (m.lower().strip(".") for m in WORD.findall(text)) if w and w not in COMMON]


def mentions(text: str, term: str) -> bool:
    """Whole-term match, so `api` does not match `capital` and `.net` still works."""
    return re.search(r"(?<!\w)" + re.escape(term.lower()) + r"(?!\w)", text.lower()) is not None


def split_note(text: str) -> tuple[dict, str]:
    match = re.match(r"\ufeff?---\r?\n(.*?)\r?\n---\r?\n?(.*)", text, re.S)
    if not match:
        return {}, text
    try:
        head = yaml.safe_load(match.group(1))
    except yaml.YAMLError:
        # An unreadable header may hide a `private` tag, so the caller must leave this note out.
        return {"__unreadable__": True}, match.group(2)
    return (head if isinstance(head, dict) else {}), match.group(2)


def tags_of(head: dict, body: str) -> set[str]:
    listed = head.get("tags") or head.get("tag") or []
    if isinstance(listed, str):
        listed = re.split(r"[,\s]+", listed)
    inline = re.findall(r"(?:^|\s)#([\w/-]+)", body)
    return {str(t).lstrip("#").lower() for t in [*listed, *inline] if t}


@dataclass
class Note:
    brain: str
    path: str           # inside the brain, with /
    text: str
    playbook: bool = False

    @property
    def id(self) -> str:
        return f"{self.brain}:{self.path}"


@dataclass
class Skill:
    name: str
    description: str
    text: str
    folder: Path        # the frozen copy
    roles: list[str] | None = None


@dataclass
class Loaded:
    """One brain, frozen for one run."""
    name: str
    always: bool
    notes: list[Note] = field(default_factory=list)
    skills: list[Skill] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)
    private_lines: set[str] = field(default_factory=set)


def pick(config: Config, prompt: str, repo_files: list[str], asked: list[str] | None) -> list[str]:
    """Named brains win. Otherwise match on keywords and file types. `match: always` is always in."""
    for name in asked or []:
        if name not in config.brains:
            raise ConfigError(f"There is no brain named {name}. Known: {', '.join(config.brains) or 'none'}")
    names = {file.rsplit("/", 1)[-1] for file in repo_files}
    chosen = []
    for name, brain in config.brains.items():
        rule = brain["match"]
        if rule == "always":
            chosen.append(name)
        elif asked is not None:
            if name in asked:
                chosen.append(name)
        else:
            by_word = any(mentions(prompt, str(k)) for k in rule.get("keywords", []))
            by_file = any(fnmatch.filter(names, pattern) for pattern in rule.get("files", []))
            if by_word or by_file:
                chosen.append(name)
    return chosen


def load(config: Config, name: str, user_id: str, folder: Path) -> Loaded:
    """Copy what this user's agents may see into `folder`. Nothing is read from the vault after this."""
    brain = config.brains[name]
    vault: Path = brain["vault"]
    loaded = Loaded(name, brain["match"] == "always")
    skills_dir, playbook_dir = brain["skills"]["folder"], brain["playbook"]["folder"]
    hidden = {f.lower() for f in brain["exclude_folders"]}
    private_tags = {t.lower() for t in brain["exclude_tags"]}
    waiting = 0
    from .playbook import state

    for where, dirs, files in os.walk(vault, followlinks=False):
        here = Path(where)
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and not (here / d).is_symlink())
        for file in sorted(files):
            path = here / file
            if not file.lower().endswith(".md") or path.is_symlink():
                continue
            rel = path.relative_to(vault)
            if rel.parts[0] == skills_dir:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            head, body = split_note(text)
            in_hidden = any(part.lower() in hidden for part in rel.parts[:-1])
            if in_hidden or head.get("__unreadable__") or tags_of(head, body) & private_tags:
                loaded.private_lines.update(l.strip() for l in body.splitlines() if len(l.strip()) >= 30)
                if head.get("__unreadable__") and not in_hidden:
                    loaded.notices.append(f"{name}: left out {rel.as_posix()}, because its header is not valid YAML.")
                continue
            is_playbook = rel.parts[0] == playbook_dir
            if is_playbook and brain["playbook"]["visible_to"] == "same_user" and str(head.get("user")) != user_id:
                continue
            if is_playbook and (now := state(text)) != "approved":      # only what a person reviewed is reused
                waiting += now in ("pending", "changed")
                continue
            note = Note(name, rel.as_posix(), text, is_playbook)
            copy = folder / name / "notes" / rel
            copy.parent.mkdir(parents=True, exist_ok=True)
            copy.write_text(text, encoding="utf-8")
            loaded.notes.append(note)

    if waiting:
        loaded.notices.append(f"{waiting} playbook note(s) of {name} wait for review and were not used. See: python run.py playbook")
    roles = brain["skills"].get("roles")
    for source in skills_lock.skill_folders(brain):
        key = f"{name}/{source.name}"
        if not skills_lock.approved(config, key, source):
            loaded.notices.append(f"Skill {key} was skipped: this version is not approved. "
                                  f"Approve it with: python run.py approve-skills {name} --by YOUR-NAME")
            continue
        head, body = split_note((source / "SKILL.md").read_text(encoding="utf-8"))
        copy = folder / name / "skills" / f"{name}-{source.name}"
        shutil.copytree(source, copy, symlinks=False)
        only = [r for r, listed in roles.items() if source.name in (listed or [])] if roles else None
        loaded.skills.append(Skill(f"{name}-{source.name}", str(head.get("description", "")), body.strip(), copy, only))
    return loaded


def for_area(brains: list[Loaded], area: str | None) -> list[Loaded]:
    """The brains one subtask gets: the common ones plus its own area, or all when no area is given."""
    own = [b for b in brains if b.name == area]
    if not own:
        return brains
    return [b for b in brains if b.always and b.name != area] + own


def search(notes: list[Note], query: str, limit: int = 5) -> list[tuple[float, Note]]:
    """Plain word ranking (BM25)."""
    asked = set(words(query))
    if not notes or not asked:
        return []
    counted = [Counter(words(n.path + " " + n.text)) for n in notes]
    lengths = [sum(c.values()) or 1 for c in counted]
    average = sum(lengths) / len(lengths)
    scored = []
    for note, count, length in zip(notes, counted, lengths):
        score = 0.0
        for word in asked:
            if count[word]:
                having = sum(1 for c in counted if c[word])
                rarity = math.log(1 + (len(notes) - having + 0.5) / (having + 0.5))
                score += rarity * count[word] * 2.2 / (count[word] + 1.2 * (0.25 + 0.75 * length / average))
        if score > 0:
            scored.append((score, note))
    return sorted(scored, key=lambda pair: -pair[0])[:limit]


def brief(brains: list[Loaded], prompt: str, limit: int = 6000) -> tuple[str, list[str]]:
    """The notes most relevant to the prompt, cut to size, and the ids that were used."""
    found = search([n for b in brains for n in b.notes], prompt, 6)
    parts, used, room = [], [], limit
    for _, note in found:
        head, body = split_note(note.text)
        label = f"### Note {note.id}"
        if note.playbook:
            label += f" (past run, outcome: {head.get('outcome', 'unknown')}, not a source)"
        piece = f"{label}\n{body.strip()[:1500]}\n"
        if len(piece) > room:
            break
        parts.append(piece)
        used.append(note.id)
        room -= len(piece)
    return "\n".join(parts), used
