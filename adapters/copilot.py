"""GitHub Copilot CLI. It gets file tools and the gateway, and no shell or web access.

Copilot has no option for a fixed answer format, so the format is asked for in the job and checked here.
"""
from __future__ import annotations

import json
import os

from orchestrator import schemas

from .base import AgentError, BaseAgent, State, clean_env, failure, find_program, read_json, run_program, version_of, write_private

READ_TOOLS = ["view", "glob", "grep", "rg"]
WRITE_TOOLS = ["create", "edit", "apply_patch"]


class Agent(BaseAgent):
    name = "copilot"
    program = "copilot"

    def check(self) -> State:
        found = find_program(self.program)
        if not found:
            return State(False, False, help="Install it with: npm install -g @github/copilot")
        signed_in = bool(os.environ.get("COPILOT_GITHUB_TOKEN") or os.environ.get("COPILOT_PROVIDER_BASE_URL"))
        return State(True, signed_in, version_of(found, clean_env(self.own_home, COPILOT_HOME=str(self.own_home))),
                     "Set COPILOT_GITHUB_TOKEN in .env to a fine-grained GitHub token with the \"Copilot Requests\" permission")

    def run(self, job) -> dict:
        servers = {}
        if job.gateway_url:
            servers["gateway"] = {"type": "http", "url": job.gateway_url, "tools": ["*"],
                                  "headers": {"Authorization": f"Bearer {job.token}"}}
        config = write_private(job.home / "mcp.json", json.dumps({"mcpServers": servers}))
        tools = READ_TOOLS + (WRITE_TOOLS if job.can_write else []) + [f"gateway-{t}" for t in job.tools]
        command = [*self.command(), "--output-format", "json", "--stream", "off", "--no-color", "--no-ask-user", "--no-auto-update",
                   "--no-custom-instructions", "--disable-builtin-mcps", "--disallow-temp-dir", "--trust-folder",
                   "--additional-mcp-config", "@" + str(config), f"--available-tools={','.join(tools)}",
                   "--deny-tool=shell", "--deny-tool=url", "--deny-tool=memory"]
        if job.gateway_url:
            command.append("--allow-tool=gateway")
        command.append("--allow-tool=write" if job.can_write else "--deny-tool=write")
        if job.model:
            command += ["--model", job.model]
        passed = {k: v for k, v in os.environ.items() if k.startswith("COPILOT_PROVIDER_") or k in ("COPILOT_MODEL", "COPILOT_OFFLINE")}
        env = clean_env(job.home, COPILOT_HOME=str(job.home / ".copilot"), COPILOT_GITHUB_TOKEN=os.environ.get("COPILOT_GITHUB_TOKEN"),
                        COPILOT_AUTO_UPDATE="false", **passed)
        text = job.text
        for attempt in (1, 2):
            data, fault = self._ask(command, text, job, env)
            if fault is None:
                return data
            text = f"{job.text}\n\n# Your last answer was not usable\n\n{fault}\n\nAnswer again with one JSON object that fits the schema."
        raise AgentError(f"Copilot did not keep to the answer format: {fault}")

    @staticmethod
    def _ask(command: list[str], text: str, job, env: dict) -> tuple[dict, str | None]:
        code, out, err = run_program(command, text=text, folder=job.folder, env=env, timeout=job.timeout)
        messages, problems = [], []
        for line in out.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            data = event.get("data") or {}
            if event.get("type") == "assistant.message" and data.get("content"):
                messages.append(data["content"])
            elif "error" in str(event.get("type")):
                problems.append(str(data.get("message") or data))
        if code != 0 or not messages:
            raise failure("Copilot", "\n".join(problems) or err or out)
        try:
            data = read_json(messages[-1])
        except AgentError as fault:
            return {}, str(fault)
        return data, schemas.problem(job.schema, data)
