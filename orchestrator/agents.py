"""Chooses the agent for a role and gets a usable answer from it."""
from __future__ import annotations

import json
import shutil
import threading
from pathlib import Path
from typing import Callable

import adapters
from adapters.base import AgentError, State

from . import jobs, schemas
from .audit import Audit
from .config import Config, ConfigError


def test_record(config: Config) -> dict:
    path = config.local / "compatibility.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def record_key(name: str, version: str, model: str | None) -> str:
    return f"{name} | {version} | {model or 'default model'}"


class Agents:
    def __init__(self, config: Config, audit: Audit):
        self.config, self.audit = config, audit
        self.roles = config.agents.get("roles") or {}
        self.prefer = config.agents.get("prefer") or []
        self.used: dict[str, str] = {}          # role -> agent, for the report
        self.models: dict[str, tuple] = {}      # role -> (agent, model), to tell whether two roles are the same AI
        self._states: dict[str, State] = {}
        self._lock = threading.Lock()

    # ---- which agent
    def state(self, name: str) -> State:
        with self._lock:
            if name not in self._states:
                self._states[name] = adapters.get(name, self.config).check()
            return self._states[name]

    def why_not(self, name: str, model: str | None) -> str | None:
        """None when the agent can be used, otherwise what is missing."""
        state = self.state(name)
        if not state.installed:
            return f"{name} is not installed. {state.help}"
        if not state.signed_in:
            return f"{name} is not signed in. {state.help}"
        if self.config.section("agents").get("require_compatibility_test", True) and name != "standin":
            record = test_record(self.config).get(record_key(name, state.version, model))
            if not record or not record.get("passed"):
                extra = f" --model {model}" if model else ""
                return f"{name} ({state.version}) has not passed the compatibility test. Run: python run.py test-agent {name}{extra}"
        return None

    def candidates(self, role: str, avoid: set[tuple] = frozenset()) -> list[str]:
        """The agents to try for a role, best first. An AI in `avoid` comes last."""
        rule = self.roles.get(role) or {}
        wanted, model = rule.get("agent", "auto"), rule.get("model")
        if wanted != "auto":
            problem = self.why_not(wanted, model)
            if problem:
                raise ConfigError(f"The role {role} uses {wanted}, but {problem}")
            ready = [wanted]
        else:
            problems = {name: self.why_not(name, model) for name in self.prefer}
            ready = [name for name, problem in problems.items() if problem is None]
            if not ready:
                raise ConfigError(f"No agent is ready for the role {role}:\n" + "\n".join(f"  - {p}" for p in problems.values()))
            other = self.used.get(rule.get("different_from", ""))
            ready.sort(key=lambda name: ((name, model) in avoid, name == other))     # otherwise keeps the order
        fallback = rule.get("fallback")
        if fallback and fallback not in ready and self.why_not(fallback, None) is None:
            ready.append(fallback)
        return ready

    # ---- one answer
    def ask(self, *, role: str, job_id: str, schema: dict, make: Callable[[str], tuple[jobs.Job, Callable[[], None]]],
            check: Callable[[dict], str | None] = lambda data: None, avoid: set[tuple] = frozenset()) -> tuple[dict, jobs.Job]:
        """`make` prepares a fresh job, so a failed try leaves nothing behind for the next one."""
        rule = self.roles.get(role) or {}
        last: AgentError | None = None
        for position, name in enumerate(self.candidates(role, avoid)):
            agent = adapters.get(name, self.config)
            feedback = ""
            for attempt in (1, 2):
                job, done = make(feedback)
                job.model = rule.get("model") if name == rule.get("agent") or position == 0 else None
                self.audit.write("agent_start", job=job_id, role=role, agent=name, attempt=attempt)
                try:
                    data = agent.run(job)
                    fault = schemas.problem(schema, data) or check(data)
                    if fault is None:
                        self.used[role] = name
                        self.models[role] = (name, job.model)
                        self.audit.write("agent_done", job=job_id, role=role, agent=name, status=data["status"],
                                         summary=data["summary"][:2000])
                        return data, job
                    last = AgentError(f"{name} gave an answer that cannot be used: {fault}")
                    feedback = f"Your last answer could not be used: {fault}"
                except AgentError as err:
                    last, feedback = err, ""
                except Exception as err:  # noqa: BLE001 - a mistake in one adapter must not take the run down
                    last, feedback = AgentError(f"{name} failed: {type(err).__name__}: {err}"), ""
                finally:
                    done()
                self.audit.write("agent_failed", job=job_id, role=role, agent=name, attempt=attempt, kind=last.kind, error=str(last))
                if last.kind in ("sign_in", "limit", "not_installed"):
                    break                     # trying again now would give the same answer
        raise last


def fresh_home(folder: Path) -> Path:
    if folder.exists():
        shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True, exist_ok=True)
    return folder
