"""What every agent adapter shares. To add an agent, copy one of the files next to this one.

An adapter has a `name`, a `check()` and a `run(job)`. `run` returns the agent's JSON answer as a dict,
or raises AgentError. It must honour the job: its folder, its tools, its time limit, and no other tools.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


class AgentError(Exception):
    """kind: not_installed | sign_in | limit | timeout | failed"""

    def __init__(self, message: str, kind: str = "failed"):
        super().__init__(message)
        self.kind = kind


@dataclass
class State:
    installed: bool
    signed_in: bool
    version: str = ""
    help: str = ""          # what to do when it is not ready

    @property
    def ready(self) -> bool:
        return self.installed and self.signed_in


# An agent program sees these variables and nothing else from your environment, so your other keys stay out of its reach.
PASSED_ON = ("PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMDATA",
             "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS", "OS", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL", "TERM",
             "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "ALL_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR", "NODE_EXTRA_CA_CERTS",
             "REQUESTS_CA_BUNDLE", "CLAUDE_CODE_GIT_BASH_PATH")


def clean_env(home: Path, **extra: str | None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k.upper() in PASSED_ON}
    folders = {"HOME": home, "USERPROFILE": home, "APPDATA": home / "AppData" / "Roaming", "LOCALAPPDATA": home / "AppData" / "Local"}
    for name, folder in folders.items():
        if name in ("HOME", "USERPROFILE") or os.name == "nt":
            folder.mkdir(parents=True, exist_ok=True)
            env[name] = str(folder)
    # The gateway is on this computer, so it must not go through a company proxy.
    local = "127.0.0.1,localhost"
    env["NO_PROXY"] = env["no_proxy"] = ",".join(x for x in (env.get("NO_PROXY") or env.get("no_proxy"), local) if x)
    env.update({k: v for k, v in extra.items() if v})
    return env


def find_program(name: str) -> list[str] | None:
    """The command to start a program. On Windows, npm installs a .cmd file that breaks long arguments, so this goes past it."""
    # Also: Semgrep in its own environment (python run.py install-semgrep), and tools installed next to this Python.
    own = Path(__file__).resolve().parent.parent / ".local" / "semgrep" / ("Scripts" if os.name == "nt" else "bin")
    places = [str(own)] if name == "semgrep" else []
    found = next((f for p in [*places, None, str(Path(sys.executable).parent)] if (f := shutil.which(name, path=p))), None)
    if not found:
        return None
    path = Path(found)
    if path.suffix.lower() in (".cmd", ".bat"):
        return read_npm_shim(path) or [found]
    return [found]


def read_npm_shim(path: Path) -> list[str] | None:
    targets = re.findall(r'"%(?:~dp0|dp0%)\\?([^"%]+)"', path.read_text(encoding="utf-8", errors="replace"))
    for target in targets:
        real = path.parent.joinpath(*target.replace("\\", "/").split("/"))
        if real.name.lower() == "node.exe" or not real.exists():
            continue
        if real.suffix.lower() == ".exe":
            return [str(real)]
        node = path.parent / "node.exe"
        program = str(node) if node.exists() else shutil.which("node")
        return [program, str(real)] if program else None
    return None


def version_of(command: list[str], env: dict | None = None) -> str:
    try:
        done = subprocess.run([*command, "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=60, env=env, stdin=subprocess.DEVNULL)
        return done.stdout.strip().splitlines()[0][:80] if done.returncode == 0 and done.stdout.strip() else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def run_program(command: list[str], *, text: str, folder: Path, env: dict, timeout: int) -> tuple[int, str, str]:
    """Run to the end, or stop the program and everything it started when time is up."""
    options = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
    try:
        process = subprocess.Popen(command, cwd=folder, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", **options)
    except OSError as err:
        raise AgentError(f"{command[0]} did not start: {err}", "not_installed") from err
    try:
        out, err = process.communicate(text, timeout=timeout)
        return process.returncode, out, err
    except subprocess.TimeoutExpired:
        raise AgentError(f"No answer after {timeout} seconds.", "timeout") from None
    finally:
        stop_tree(process)


def stop_tree(process: subprocess.Popen) -> None:
    """Also ends helpers that the program left behind."""
    try:
        if os.name == "nt":
            if process.poll() is None:
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True, timeout=30)
        else:
            os.killpg(process.pid, signal.SIGKILL)
    except (OSError, subprocess.TimeoutExpired):
        pass
    if process.poll() is None:
        process.kill()
    try:
        process.communicate(timeout=10)
    except (ValueError, OSError, subprocess.TimeoutExpired):
        pass


SIGN_IN = re.compile(r"\b401\b|unauthori[sz]ed|authentication|not logged in|invalid api key|sign in|log ?in", re.I)
LIMIT = re.compile(r"\b429\b|rate.?limit|quota|usage limit|insufficient.*(credit|balance)", re.I)


def failure(product: str, detail: str) -> AgentError:
    from orchestrator.audit import redact
    detail = redact(detail.strip())[-1200:] or "no message"
    kind = "limit" if LIMIT.search(detail) else "sign_in" if SIGN_IN.search(detail) else "failed"
    return AgentError(f"{product} failed: {detail}", kind)


def read_json(text: str) -> dict:
    """The JSON object in an answer, with or without a code fence or a sentence around it."""
    text = (text or "").strip()
    fenced = re.findall(r"```(?:json)?\s*\n(.*?)```", text, re.S)
    for piece in [text, *reversed(fenced)]:
        try:
            data = json.loads(piece)
            if isinstance(data, dict):
                return data
        except ValueError:
            pass
    decoder, best = json.JSONDecoder(), None
    for match in re.finditer(r"\{", text):
        try:
            data, end = decoder.raw_decode(text, match.start())
        except ValueError:
            continue
        if isinstance(data, dict) and "status" in data and (best is None or end - match.start() > best[1]):
            best = (data, end - match.start())
    if best:
        return best[0]
    raise AgentError("The answer was not a JSON object: " + text[:300])


def write_private(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return path


class BaseAgent:
    name = ""
    program = ""

    def __init__(self, config):
        self.config = config

    @property
    def own_home(self) -> Path:
        """Where this agent keeps its sign-in for the template, apart from your own settings for it."""
        path = self.config.local / "agents" / self.name
        path.mkdir(parents=True, exist_ok=True)
        return path

    def command(self) -> list[str]:
        found = find_program(self.program)
        if not found:
            raise AgentError(f"{self.program} is not installed.", "not_installed")
        return found

    def check(self) -> State:
        raise NotImplementedError

    def run(self, job) -> dict:
        raise NotImplementedError

    def sign_in(self) -> str:
        """Start the product's own sign-in, or say what to do."""
        return self.check().help or "Nothing to do."
