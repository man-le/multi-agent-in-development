"""OpenAI Codex, through `codex exec`. Codex's own sandbox limits its shell to the work copy, without network."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from .base import AgentError, BaseAgent, State, clean_env, failure, find_program, read_json, run_program, version_of


def toml(value) -> str:
    if isinstance(value, dict):
        return "{" + ", ".join(f"{json.dumps(k)} = {toml(v)}" for k, v in value.items()) + "}"
    return json.dumps(value)      # JSON strings, lists and booleans are also valid TOML


class Agent(BaseAgent):
    name = "codex"
    program = "codex"

    def check(self) -> State:
        found = find_program(self.program)
        if not found:
            return State(False, False, help="Install it with: npm install -g @openai/codex")
        signed_in = bool(os.environ.get("CODEX_API_KEY")) or (self.own_home / "auth.json").exists() or self._local_model()
        return State(True, signed_in, version_of(found), "Run: python run.py sign-in codex   (or set CODEX_API_KEY in .env)")

    @staticmethod
    def _local_model() -> bool:
        return bool(os.environ.get("CODEX_BASE_URL"))

    def _limit_reads(self) -> bool:
        """settings.yaml: agents.codex_limit_reads. auto = on for Linux and macOS, off for Windows."""
        wanted = self.config.section("agents").get("codex_limit_reads", "auto")
        return os.name != "nt" if wanted == "auto" else bool(wanted)

    def _program_folder(self) -> str:
        """Codex starts itself again inside its sandbox, so the sandbox has to see the program."""
        program = Path(self.command()[-1]).resolve()
        return str(next((p for p in program.parents if p.name == "@openai"), program.parent))

    def sign_in(self) -> str:
        subprocess.run([*self.command(), "login", "-c", 'cli_auth_credentials_store="file"'],
                       env={**os.environ, "CODEX_HOME": str(self.own_home)}, check=False)
        return "Codex is signed in." if (self.own_home / "auth.json").exists() else "Codex is not signed in yet."

    def run(self, job) -> dict:
        schema = job.home / "schema.json"
        schema.write_text(json.dumps(job.schema), encoding="utf-8")
        answer = job.home / "answer.json"
        settings = {
            "cli_auth_credentials_store": "file",
            "approval_policy": "never",
            "project_doc_max_bytes": 0,
            "analytics.enabled": False,
        }
        if self._limit_reads():
            # Its shell sees the system's own files and the work copy. Nothing else on this computer, and no network.
            settings |= {"default_permissions": "job", "permissions.job.network.enabled": False,
                         "permissions.job.filesystem": {":minimal": "read", self._program_folder(): "read",
                                                        ":workspace_roots": {".": "write" if job.can_write else "read"}}}
        else:
            settings["sandbox_workspace_write.network_access"] = False
        if job.gateway_url:
            settings |= {"mcp_servers.gateway.url": job.gateway_url,
                         "mcp_servers.gateway.bearer_token_env_var": "DEVTEMPLATE_RUN_TOKEN",
                         "mcp_servers.gateway.required": True,
                         "mcp_servers.gateway.default_tools_approval_mode": "approve",
                         "mcp_servers.gateway.tool_timeout_sec": 120}
        if self._local_model():        # a company gateway or a local model that speaks the OpenAI Responses API
            settings |= {"model_provider": "own", "model_providers.own.name": "own",
                         "model_providers.own.base_url": os.environ["CODEX_BASE_URL"],
                         "model_providers.own.env_key": "CODEX_API_KEY", "model_providers.own.wire_api": "responses"}
        command = [*self.command(), "exec", "--json", "--ephemeral", "--ignore-user-config", "--skip-git-repo-check", "--color", "never",
                   "--no-subagents", "--web-search", "disabled",
                   "--output-schema", str(schema), "-o", str(answer), "-C", str(job.folder)]
        if not self._limit_reads():
            command += ["--sandbox", "workspace-write" if job.can_write else "read-only"]
        for key, value in settings.items():
            command += ["-c", f"{key}={toml(value)}"]
        if job.model:
            command += ["-m", job.model]
        env = clean_env(job.home, CODEX_HOME=str(self.own_home), CODEX_API_KEY=os.environ.get("CODEX_API_KEY"),
                        DEVTEMPLATE_RUN_TOKEN=job.token)
        code, out, err = run_program([*command, "-"], text=job.text, folder=job.folder, env=env, timeout=job.timeout)
        problems = [e for e in map(_event, out.splitlines()) if e]
        if code != 0:
            raise failure("Codex", "\n".join(problems) or err or out)
        if not answer.exists():
            raise AgentError("Codex gave no answer. " + " ".join(problems)[:500])
        return read_json(answer.read_text(encoding="utf-8"))


def _event(line: str) -> str | None:
    try:
        event = json.loads(line)
    except ValueError:
        return None
    if event.get("type") == "error":
        return str(event.get("message"))
    if event.get("type") == "turn.failed":
        return str((event.get("error") or {}).get("message"))
    return None
