"""A stand-in for a real agent. It follows a script, so the workflow can be tried without any account.

DEVTEMPLATE_STANDIN names a YAML file. Each role has a list of steps, and each time the role is asked it takes the next one:

    coder:
      - when: "part of the task"        # optional: only for tasks with this text
        call: [{tool: orders_get_order, arguments: {order_id: "1001"}}]
        write: {src/app.py: "text"}     # null deletes the file
        answer: {summary: "Text", claims: [{text: "Text", source: "{source1}"}]}

{source1} is the source id of the first tool call, {text1} what it answered. The last step repeats.
"""
from __future__ import annotations

import asyncio
import os
import re
import threading
from collections import Counter
from pathlib import Path

import yaml

from .base import AgentError, BaseAgent, State


class Agent(BaseAgent):
    name = "standin"
    turns: Counter = Counter()
    lock = threading.Lock()

    def check(self) -> State:
        return State(True, bool(os.environ.get("DEVTEMPLATE_STANDIN")), "1", "Set DEVTEMPLATE_STANDIN to a script file")

    def run(self, job) -> dict:
        path = os.environ["DEVTEMPLATE_STANDIN"]
        steps = (yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}).get(job.role) or []
        task = job.text.split("# The user's request", 1)[-1]
        group = next((s.get("when") for s in steps if s.get("when") and s["when"] in task), None)
        steps = [s for s in steps if s.get("when") == group]
        with self.lock:
            turn = self.turns[path, job.role, group]
            self.turns[path, job.role, group] += 1
        step = steps[min(turn, len(steps) - 1)] if steps else {}
        if step.get("fail"):
            raise AgentError(step["fail"], step.get("kind", "failed"))
        known = asyncio.run(self._call(job, step.get("call") or []))
        for name, text in (step.get("write") or {}).items():
            file = job.folder / name
            if text is None:
                file.unlink()
                continue
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(text, encoding="utf-8", newline="")
        return self._answer(job, _fill(step.get("answer") or {}, known))

    @staticmethod
    async def _call(job, calls: list[dict]) -> dict[str, str]:
        if not calls or not job.gateway_url:
            return {}
        import httpx2
        from mcp import Client
        from mcp.client.streamable_http import streamable_http_client
        known = {}
        http = httpx2.AsyncClient(headers={"Authorization": f"Bearer {job.token}"}, timeout=120)
        async with Client(streamable_http_client(job.gateway_url, http_client=http)) as client:
            for number, call in enumerate(calls, 1):
                result = await client.call_tool(call["tool"], call.get("arguments") or {})
                text = "\n".join(getattr(b, "text", "") for b in result.content)
                source = re.match(r"\[source: ([^\]]+?)\]", text)
                known[f"source{number}"] = source.group(1) if source else "none"
                known[f"text{number}"] = text
        return known

    @staticmethod
    def _answer(job, given: dict) -> dict:
        blank = {"status": "done", "summary": "The stand-in agent did this step.", "blocked_by": None}
        if "subtasks" in job.schema["properties"]:
            first = next(r for r in ("coder", "analyst", "researcher") if f"- {r}:" in job.text)
            task = {"id": "work", "role": first, "task": "Do what the user asked.", "area": None, "depends_on": [], "touches": [], "optional": False}
            given = {**given, "subtasks": [{**task, **s} for s in given.get("subtasks", [task])]}
        else:
            blank |= {"claims": [], "figures": [], "issues": [], "subtasks_wanted": []}
        return {**blank, **given}


def _fill(value, known: dict):
    if isinstance(value, str):
        for name, text in known.items():
            value = value.replace("{" + name + "}", text)
        return value
    if isinstance(value, dict):
        return {k: _fill(v, known) for k, v in value.items()}
    return [_fill(v, known) for v in value] if isinstance(value, list) else value
