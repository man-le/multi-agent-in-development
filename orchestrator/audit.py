"""One line per event, in .runs/<run>/audit.jsonl."""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

SECRET = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|\bAKIA[0-9A-Z]{16}\b"
    r"|\bgh[pousr]_[A-Za-z0-9]{30,}\b|\bgithub_pat_[A-Za-z0-9_]{40,}\b"
    r"|\bsk-[A-Za-z0-9_-]{20,}\b"
    r"|\bxox[abpr]-[A-Za-z0-9-]{10,}\b"
    r"|\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"
    r"|(?i:\b(?:password|passwd|pwd|secret|api[_-]?key|access[_-]?token)\b\s*[:=]\s*[\"'][^\"'\s]{8,}[\"'])")
EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")


def redact(text: str) -> str:
    return EMAIL.sub("[email removed]", SECRET.sub("[secret removed]", text))


class Audit:
    def __init__(self, path: Path):
        self.path = path
        self.events: list[dict] = []
        self._lock = threading.Lock()

    def write(self, event: str, **data) -> None:
        entry = {"time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "event": event, **data}
        with self._lock:
            self.events.append(entry)
            with self.path.open("a", encoding="utf-8") as out:
                out.write(SECRET.sub("[secret removed]", json.dumps(entry, ensure_ascii=False, default=str)) + "\n")
