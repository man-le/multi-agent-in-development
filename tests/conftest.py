"""Whole runs with a scripted agent. Everything else is the real thing: gateway, git, MCP servers, checks."""
import copy
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import adapters  # noqa: E402
from adapters.base import BaseAgent, State  # noqa: E402
from examples.demo.tour import change, copy_template, sample_repo  # noqa: E402
from orchestrator.config import Config  # noqa: E402
from orchestrator.engine import Run  # noqa: E402

BLANK = {"status": "done", "summary": "ok", "claims": [], "figures": [], "issues": [], "subtasks_wanted": [], "blocked_by": None}

FAKE_KEY = "AKIA" + "ABCDEFGHIJKLMNOP"        # not a key. Split, so secret scanners do not report it


def task(id, role="coder", **more):
    return {"id": id, "role": role, "task": f"do {id}", "area": None, "depends_on": [], "touches": [], "optional": False, **more}


class World:
    """A copy of the template, and a function that plays every agent."""

    def __init__(self, folder: Path, monkeypatch):
        self.root = copy_template(ROOT, folder / "template")
        self.repo = sample_repo(folder / "shop")
        self.jobs, self.plan, self.script = [], [task("work")], {}
        self.monkeypatch = monkeypatch
        # Most tests look at one part, so a missing check only gets a label here. test_reliability.py tests the default, which is `fail`.
        self.edit("settings.yaml", lambda d: d["verification"].update(when_a_check_did_not_run="label"))
        world = self

        class Fake(BaseAgent):
            def __init__(self, config, name):
                super().__init__(config)
                self.name = name

            def check(self):
                return State(True, True, "1")

            def run(self, job):
                world.jobs.append((self.name, job))
                if job.role in world.script:
                    turn = sum(j.role == job.role for _, j in world.jobs) - 1
                    steps = world.script[job.role]
                    step = steps if callable(steps) else steps[min(turn, len(steps) - 1)]
                    answer = step(job) if callable(step) else step
                elif job.role == "planner":
                    answer = {"subtasks": copy.deepcopy(world.plan)}
                else:
                    answer = {}
                if job.role == "planner":
                    return {"status": "done", "summary": "", "blocked_by": None, **answer}
                return {**BLANK, **(answer or {})}

        monkeypatch.setattr(adapters, "get", lambda name, config: Fake(config, name))

    def edit(self, file, function):
        change(self.root / file, function)

    def only_checks(self, *names):
        """These checks and no others, plugged in and fixed for every workflow."""
        self.edit("verifiers.yaml", lambda d: d.update(checks={n: d["checks"][n] for n in names}))
        for flow in ("coding", "general", "financial-analysis"):
            self.edit(f"workflows/{flow}.yaml", lambda d: d.update(verify=[*names, "review"]))

    def passing_check(self):
        """One check that always passes, so a code change ends as verified."""
        self.edit("verifiers.yaml", lambda d: d.update(checks={**d["checks"], "lint": {
            "module": "command", "enabled": True, "when": "code", "command": "git --version"}}))

    def run(self, prompt="Fix the bug in the code", repo=True, **options):
        self.out = Run(Config(self.root), prompt, repo=self.repo if repo else None, **options).start()
        self.events = [json.loads(line) for line in (self.out.folder / "audit.jsonl").read_text(encoding="utf-8").splitlines()]
        return self.out

    def texts(self, role):
        return [job.text for _, job in self.jobs if job.role == role]


@pytest.fixture
def world(tmp_path, monkeypatch):
    for name in ("SONAR_HOST_URL", "SONAR_TOKEN", "DEVTEMPLATE_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    return World(tmp_path, monkeypatch)


def write(name, text, **answer):
    """An agent step that writes one file."""
    def step(job):
        path = job.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="")
        return answer
    return step


def call(job, tool, **arguments):
    """Call a tool the way a real agent does: over HTTP, with the job's token."""
    import asyncio
    import httpx2
    from mcp import Client
    from mcp.client.streamable_http import streamable_http_client

    async def go():
        http = httpx2.AsyncClient(headers={"Authorization": f"Bearer {job.token}"}, timeout=60)
        async with Client(streamable_http_client(job.gateway_url, http_client=http)) as client:
            names = [t.name for t in (await client.list_tools()).tools]
            result = await client.call_tool(tool, arguments)
            return names, result.is_error, result.content[0].text
    return asyncio.run(go())


def script_file(folder: Path, name: str, code: str) -> Path:
    """A small program on the PATH, for Windows and Unix."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.py").write_text(code, encoding="utf-8")
    if os.name == "nt":
        (folder / f"{name}.cmd").write_text(f'@"{sys.executable}" "{folder / (name + ".py")}" %*\n')
    else:
        path = folder / name
        path.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{folder / (name + ".py")}" "$@"\n')
        path.chmod(0o755)
    return folder


