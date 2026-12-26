"""Checks on the result. Each file here is one kind of check, named by `module` in verifiers.yaml.

A check has two functions:
    ready(check) -> None | "why it cannot run"        is its tool plugged in?
    run(check) -> list[Finding]                       an empty list means it passed
and raises CheckError when its tool broke. A broken tool is never the same as a failed result.
"""
from __future__ import annotations

import importlib
import os
import shlex
import subprocess
from dataclasses import dataclass, field
from pathlib import Path


class CheckError(Exception):
    """The tool did not work, so nothing is known about the result."""


@dataclass
class Finding:
    check: str
    where: str
    problem: str
    fix_role: str = "integrator"
    missing: bool = False           # the evidence does not exist, so another try cannot help

    def short(self) -> str:
        return f"[{self.check}] {self.where}: {self.problem}" if self.where else f"[{self.check}] {self.problem}"

    def key(self) -> tuple:
        """The same problem on another line is still the same problem."""
        return self.check, self.where.split(":")[0], self.problem[:200]

    def as_dict(self) -> dict:
        return {"check": self.check, "where": self.where, "problem": self.problem, "fix_role": self.fix_role}


@dataclass
class Report:
    passed: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)     # not plugged in
    not_run: list[str] = field(default_factory=list)     # fixed for this request, but nothing checked it
    broken: list[str] = field(default_factory=list)      # plugged in, but no answer
    findings: list[Finding] = field(default_factory=list)
    tools: list[str] = field(default_factory=list)       # checks that really say something about this kind of result


@dataclass
class Check:
    """Everything a check may need."""
    name: str
    settings: dict
    run: object                 # the engine's Run: config, gateway, user, out
    folder: Path                # a fresh copy with the changes in it
    base: str                   # the commit before the changes
    changed: list[str]          # changed files that still exist
    answer: dict
    patch: str
    unproven: list[str] = field(default_factory=list)    # what the check could not prove or disprove

    def get(self, name: str, default=None):
        return self.settings.get(name, default)

    def finding(self, where: str, problem: str) -> Finding:
        return Finding(self.name, where, problem, self.get("fix_role", "integrator"))


def applies(when: str, answer: dict, patch: str, listed: bool) -> bool:
    return {"always": True, "code": bool(patch.strip()), "claims": True,
            "financial": bool(answer["figures"]) or listed}.get(when, False)


JUDGES = ("review", "independent_review")      # done by the Reviewer, after the checks in code


def fixed_checks(flow: dict, prompt: str) -> tuple[str, list[str]]:
    """The risk of a request and the checks it needs. Decided from the settings, before any agent starts."""
    from orchestrator.brains import mentions
    rule = flow.get("risk") or "low"
    if isinstance(rule, dict):
        risk = "high" if any(mentions(prompt, str(w)) for w in rule.get("high_when") or []) else rule.get("default", "low")
    else:
        risk = rule
    listed = flow.get("verify") or []
    return risk, list(listed if isinstance(listed, list) else listed.get(risk) or [])


def run_all(run, report: Report, folder: Path, answer: dict, patch: str) -> None:
    """The checks fixed for this request, plus any check that fits what is in the result."""
    wanted, checks = [n for n in run.checks if n not in JUDGES], run.config.checks
    unproven, recalculated = [], False
    changed = run.sandbox.changed_files(folder)
    names = [*wanted, *(n for n in checks if n not in wanted)]
    for name in names:
        settings = checks.get(name)
        if settings is None:
            report.skipped.append(f"{name}: not plugged in")
            report.not_run.append(name)
            continue
        when, enabled = settings.get("when", "always"), settings.get("enabled", "auto")
        if when not in ("always", "code", "claims", "financial"):
            report.broken.append(f"{name} (verifiers.yaml: `when` must be always, code, claims or financial)")
            continue
        if not applies(when, answer, patch, name in wanted):
            continue                                   # nothing in this result for it to check
        if enabled is False:
            if name in wanted:
                report.skipped.append(f"{name}: switched off")
                report.not_run.append(name)
            continue
        check = Check(name, settings, run, folder, run.sandbox.start, changed, answer, patch)
        try:
            module = importlib.import_module(f"verifiers.{settings.get('module', name)}")
            missing = module.ready(check)
            if missing:
                if enabled is True:
                    raise CheckError(missing)
                report.skipped.append(f"{name}: {missing}")
                if name in wanted:
                    report.not_run.append(name)
                continue
            run.say(f"Check: {name}")
            try:
                found = module.run(check)
            except CheckError as first:            # once more, in case it was a hiccup
                run.audit.write("check_retry", check=name, error=str(first))
                found = module.run(check)
        except (CheckError, ImportError, OSError, ValueError, KeyError, TypeError, AttributeError) as err:
            report.broken.append(f"{name} ({type(err).__name__ + ': ' if not isinstance(err, CheckError) else ''}{err})")
            continue
        report.findings += found
        unproven += check.unproven
        recalculated = recalculated or settings.get("module", name) == "mcp_figures"
        if not found:
            report.passed.append(name)
        kind = settings.get("module", name)
        if when == ("code" if patch.strip() else when) and kind != "data_exposure" and (kind != "source_check" or answer["claims"] or answer["figures"]):
            report.tools.append(name)
    for item in unproven:
        if not (recalculated and "calculated by an agent" in item):
            report.skipped.append(item)
            report.not_run.append("a source for every number")


def command_line(text) -> list[str]:
    """A command from a settings file: a list, or one line of text."""
    if isinstance(text, list):
        return [str(t) for t in text]
    parts = shlex.split(text, posix=os.name != "nt")
    return [p.strip('"') for p in parts]


def execute(command, folder: Path, timeout: int = 1800, env: dict | None = None) -> tuple[int, str]:
    """Run a tool on the work copy. Returns the exit code and everything it printed."""
    from adapters.base import find_program, stop_tree
    parts = command_line(command)
    program = find_program(parts[0])
    if not program:
        raise CheckError(f"{parts[0]} is not installed.")
    hidden = ("ANTHROPIC_", "OPENAI_", "CODEX_", "CLAUDE_CODE_OAUTH", "COPILOT_", "DEVTEMPLATE_", "PERMISSION_TOOL_", "SONAR_", "GITHUB_TOKEN", "GH_TOKEN")
    clean = {k: v for k, v in os.environ.items() if not k.upper().startswith(hidden)}
    options = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
    process = subprocess.Popen([*program, *parts[1:]], cwd=folder, env={**clean, "CI": "1", **(env or {})}, stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", **options)
    try:
        out, _ = process.communicate(timeout=timeout)
        return process.returncode, out
    except subprocess.TimeoutExpired:
        raise CheckError(f"{parts[0]} gave no answer after {timeout} seconds.") from None
    finally:
        stop_tree(process)


def tail(text: str, size: int = 2500) -> str:
    return text.strip()[-size:]
