"""OpenAI models (ChatGPT) through the OpenAI Agents SDK. It gets file tools and the gateway, and no shell.

A ChatGPT subscription has no program interface, so this needs an OpenAI API key.
"""
from __future__ import annotations

import asyncio
import fnmatch
import os
import re
from pathlib import Path

from .base import AgentError, BaseAgent, State, failure, read_json

MAX_TEXT = 60_000


class Agent(BaseAgent):
    name = "chatgpt"

    def check(self) -> State:
        try:
            import agents
            from importlib.metadata import version
            assert agents.Agent
        except ImportError:
            return State(False, False, help="Install it with: pip install -r requirements-chatgpt.txt")
        return State(True, bool(os.environ.get("OPENAI_API_KEY")), f"openai-agents {version('openai-agents')}",
                     "Set OPENAI_API_KEY in .env")

    def run(self, job) -> dict:
        try:
            return asyncio.run(asyncio.wait_for(self._run(job), job.timeout))
        except (TimeoutError, asyncio.TimeoutError):
            raise AgentError(f"No answer after {job.timeout} seconds.", "timeout") from None
        except ImportError as err:
            raise AgentError(f"The OpenAI Agents SDK is not installed: {err}", "not_installed") from err
        except AgentError:
            raise
        except Exception as err:  # noqa: BLE001 - the SDK raises many kinds
            raise failure("ChatGPT", f"{type(err).__name__}: {err}") from err

    async def _run(self, job) -> dict:
        import agents
        from agents.agent_output import AgentOutputSchemaBase
        from agents.mcp import MCPServerStreamableHttp
        from agents.models.openai_provider import OpenAIProvider
        from openai import AsyncOpenAI

        class Answer(AgentOutputSchemaBase):
            def is_plain_text(self): return False
            def name(self): return "result"
            def json_schema(self): return job.schema
            def is_strict_json_schema(self): return True
            def validate_json(self, json_str): return read_json(json_str)

        files = Files(job.folder)
        tools = [agents.function_tool(f) for f in (files.list_files, files.read_file, files.search_files)]
        if job.can_write:
            tools += [agents.function_tool(f) for f in (files.write_file, files.replace_in_file, files.delete_file)]
        servers = []
        if job.gateway_url:
            servers.append(MCPServerStreamableHttp({"url": job.gateway_url, "headers": {"Authorization": f"Bearer {job.token}"}},
                                                   name="gateway", client_session_timeout_seconds=120))
        client = AsyncOpenAI()          # one per job, because every job has its own event loop
        try:
            for server in servers:
                await server.connect()
            agent = agents.Agent(name=job.role, tools=tools, mcp_servers=servers, output_type=Answer(),
                                 **({"model": job.model} if job.model else {}))
            result = await agents.Runner.run(agent, job.text, max_turns=80,
                                              run_config=agents.RunConfig(tracing_disabled=True, model_provider=OpenAIProvider(openai_client=client)))
            return result.final_output
        finally:
            for server in servers:
                await server.cleanup()
            await client.close()


class Files:
    """File tools that stay inside the work copy."""

    def __init__(self, root: Path):
        self.root = root.resolve()

    def _path(self, path: str, writing: bool = False) -> Path:
        full = (self.root / path).resolve()
        if not full.is_relative_to(self.root):
            raise ValueError("That path is outside the work copy.")
        parts = {p.lower() for p in full.relative_to(self.root).parts}
        if ".git" in parts or (writing and ".agent-job" in parts):
            raise ValueError("That folder is not available.")
        return full

    def list_files(self, pattern: str = "*") -> str:
        """List files in the work copy. pattern is a glob such as src/**/*.cs or *.ts."""
        found = []
        for where, folders, names in os.walk(self.root):
            folders[:] = [f for f in folders if f not in (".git", "node_modules", "bin", "obj", "__pycache__")]
            for name in names:
                rel = (Path(where) / name).relative_to(self.root).as_posix()
                if fnmatch.fnmatch(rel, pattern) or fnmatch.fnmatch(name, pattern):
                    found.append(rel)
        return "\n".join(sorted(found)[:1000]) or "No files match."

    def read_file(self, path: str, first_line: int = 1, line_count: int = 2000) -> str:
        """Read a text file. Lines are counted from 1."""
        lines = self._path(path).read_text(encoding="utf-8", errors="replace").splitlines()
        return "\n".join(lines[max(first_line - 1, 0):][:line_count])[:MAX_TEXT]

    def search_files(self, regex: str, pattern: str = "*") -> str:
        """Find lines that match a regular expression, in files that match a glob."""
        wanted, found = re.compile(regex), []
        names = self.list_files(pattern)
        for rel in [] if names.startswith("No files") else names.splitlines():
            try:
                for number, line in enumerate(self._path(rel).read_text(encoding="utf-8").splitlines(), 1):
                    if wanted.search(line):
                        found.append(f"{rel}:{number}: {line[:300]}")
            except (OSError, UnicodeDecodeError, ValueError):
                continue
            if len(found) > 200:
                break
        return "\n".join(found[:200]) or "No lines match."

    def write_file(self, path: str, text: str) -> str:
        """Create a file, or replace all of its text."""
        full = self._path(path, True)
        full.parent.mkdir(parents=True, exist_ok=True)
        with full.open("w", encoding="utf-8", newline="") as out:
            out.write(text)
        return "Saved."

    def replace_in_file(self, path: str, old: str, new: str) -> str:
        """Replace one piece of text that occurs exactly once in the file."""
        full = self._path(path, True)
        with full.open(encoding="utf-8", newline="") as source:
            text = source.read()
        if "\r\n" in text:           # the file has Windows line endings, the model writes plain ones
            old, new = (x.replace("\r\n", "\n").replace("\n", "\r\n") for x in (old, new))
        if text.count(old) != 1:
            return f"Nothing changed: the old text occurs {text.count(old)} times. It must occur once."
        with full.open("w", encoding="utf-8", newline="") as out:
            out.write(text.replace(old, new))
        return "Saved."

    def delete_file(self, path: str) -> str:
        """Delete one file."""
        self._path(path, True).unlink()
        return "Deleted."
