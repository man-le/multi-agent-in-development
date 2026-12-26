"""Semgrep on the changed files. Only problems that the change added count."""
import json
import os
from collections import Counter

from adapters.base import find_program

from . import Check, CheckError, Finding, execute, tail


def ready(check: Check) -> str | None:
    return None if find_program("semgrep") else "Semgrep is not installed (python run.py install-semgrep)"


def configs(check: Check) -> list[str]:
    root = check.run.config.root
    return [str(root / c) if (root / c).exists() else c for c in check.get("configs", ["verifiers/semgrep-rules.yaml"])]


def scan(check: Check, files: list[str]) -> list[dict]:
    command = ["semgrep", "scan", "--json", "--quiet", "--metrics", "off", "--disable-version-check", "--no-git-ignore", "--disable-nosem"]
    for config in configs(check):
        command += ["--config", config]
    output = check.folder.parent / f"{check.folder.name}-semgrep.json"
    code, out = execute([*command, "--output", str(output), "--", *files], check.folder, int(check.get("timeout_seconds", 900)),
                        {"SEMGREP_SEND_METRICS": "off", "PYTHONUTF8": "1", **({"SEMGREP_APP_TOKEN": os.environ["SEMGREP_APP_TOKEN"]} if os.environ.get("SEMGREP_APP_TOKEN") else {})})
    if code not in (0, 1) or not output.exists():
        raise CheckError(f"exit code {code}: {tail(out, 600)}")
    data = json.loads(output.read_text(encoding="utf-8"))
    output.unlink()
    serious = [e for e in data.get("errors", []) if e.get("level") == "error"]
    if serious:
        raise CheckError(str(serious[0].get("message"))[:600])
    return data["results"]


def run(check: Check) -> list[Finding]:
    if not check.changed:
        return []
    blocking = set(check.get("blocking", ["ERROR", "HIGH", "CRITICAL"]))

    def kinds(results):
        return Counter((r["path"].replace("\\", "/"), r["check_id"], r["extra"].get("lines", "").strip()) for r in results)

    after = [r for r in scan(check, check.changed) if r["extra"]["severity"] in blocking]
    if not after:
        return []
    # The same files before the change, so old problems are not blamed on it.
    before_folder = check.run.sandbox.copy(f"{check.folder.name}-before")
    old_files = [f for f in check.changed if (before_folder / f).exists()]
    before = kinds(scan(Check(**{**check.__dict__, "folder": before_folder}), old_files)) if old_files else Counter()
    found = []
    for result in after:
        key = next(iter(kinds([result])))
        if before[key] > 0:
            before[key] -= 1
            continue
        found.append(check.finding(f"{key[0]}:{result['start']['line']}", f"{result['extra']['message'].strip()} ({result['check_id'].rsplit('.', 1)[-1]})"))
    return found
