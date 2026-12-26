"""Claude Code, through `claude -p`. It gets file tools and the gateway, and no shell or web access."""
from __future__ import annotations

import json
import os

from .base import AgentError, BaseAgent, State, clean_env, failure, find_program, read_json, run_program, version_of, write_private


class Agent(BaseAgent):
    name = "claude"
    program = "claude"

    def check(self) -> State:
        found = find_program(self.program)
        if not found:
            return State(False, False, help="Install it with: npm install -g @anthropic-ai/claude-code")
        signed_in = bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"))
        return State(True, signed_in, version_of(found),
                     "Set ANTHROPIC_API_KEY in .env, or run `claude setup-token` and set CLAUDE_CODE_OAUTH_TOKEN in .env")

    def run(self, job) -> dict:
        built_in = ["Read", "Glob", "Grep"] + (["Edit", "Write"] if job.can_write else [])
        allowed = built_in + (["mcp__gateway"] if job.gateway_url else [])
        servers = {}
        if job.gateway_url:
            servers["gateway"] = {"type": "http", "url": job.gateway_url, "headers": {"Authorization": f"Bearer {job.token}"}}
        mcp = write_private(job.home / "mcp.json", json.dumps({"mcpServers": servers}))
        command = [*self.command(), "-p", "--output-format", "json", "--json-schema", json.dumps(job.schema),
                   "--restricted", "--strict-mcp-config", "--mcp-config", str(mcp), "--tools", ",".join(built_in),
                   "--allowedTools", ",".join(allowed), "--permission-mode", "dontAsk", "--permission-prompts", "none",
                   "--no-session-persistence", "--no-chrome"]
        if job.model:
            command += ["--model", job.model]
        key = os.environ.get("ANTHROPIC_API_KEY")
        env = clean_env(job.home, ANTHROPIC_API_KEY=key, ANTHROPIC_BASE_URL=os.environ.get("ANTHROPIC_BASE_URL"),
                        CLAUDE_CODE_OAUTH_TOKEN=None if key else os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"),
                        CLAUDE_CONFIG_DIR=str(job.home / ".claude"), CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
                        CLAUDE_CODE_DISABLE_AUTO_MEMORY="1", DISABLE_AUTOUPDATER="1", MCP_CONNECTION_NONBLOCKING="0")
        code, out, err = run_program(command, text=job.text, folder=job.folder, env=env, timeout=job.timeout)
        try:
            answer = json.loads(out)
            if isinstance(answer, list):
                answer = next(x for x in reversed(answer) if x.get("type") == "result")
        except (ValueError, StopIteration):
            raise failure("Claude", err or out) from None
        if code != 0 or answer.get("is_error"):
            raise failure("Claude", str(answer.get("result") or answer.get("errors") or answer.get("subtype") or err))
        if isinstance(answer.get("structured_output"), dict):
            return answer["structured_output"]
        if not answer.get("result"):
            raise AgentError("Claude gave no answer.")
        return read_json(answer["result"])
