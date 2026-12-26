"""Asks the permission tool. No tool configured means yes; a broken tool means stop."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from .config import Config
from .identity import User


class PermissionToolDown(Exception):
    """The permission tool is configured but gave no answer. The run must stop."""


@dataclass(frozen=True)
class Decision:
    allow: bool
    reason: str = "ok"
    missing: str | None = None


NO_TOOL = Decision(True, "no_permission_tool")


def opa_path(config: Config) -> str | None:
    local = config.local / "bin" / ("opa.exe" if os.name == "nt" else "opa")
    return str(local) if local.exists() else shutil.which("opa")


class Permissions:
    def __init__(self, config: Config):
        self.config = config
        self.engine = config.section("permissions").get("engine", "none")

    @property
    def on(self) -> bool:
        return self.engine != "none"

    # ---- the two questions
    def may_run(self, user: User, workflow: str, prompt: str) -> Decision:
        needed = (self.config.policy_data.get("workflow_permissions") or {}).get(workflow)
        return self._ask("prompt", {"kind": "run", "user": user.as_input(), "workflow": workflow,
                                    "prompt": prompt, "requires": needed})

    def may_use_brain(self, user: User, brain: dict) -> Decision:
        return self._ask("prompt", {"kind": "brain", "user": user.as_input(), "brain": brain["name"],
                                    "requires": brain.get("requires")})

    def may_call(self, user: User, role: str, role_tools: list[str], tool: str, requires: str | None,
                 writes: bool, verified: bool, arguments: dict, run_id: str) -> Decision:
        return self._ask("tools", {"user": user.as_input(), "agent": role, "role_tools": role_tools, "tool": tool,
                                   "requires": requires, "writes": writes, "arguments": arguments,
                                   "run": {"id": run_id, "verified": verified}})

    # ---- engines
    def _ask(self, package: str, question: dict) -> Decision:
        if not self.on:
            return NO_TOOL
        answer = self._opa(package, question) if self.engine == "opa" else self._http(package, question)
        if not isinstance(answer, dict) or not isinstance(answer.get("allow"), bool):
            raise PermissionToolDown("The permission tool gave an answer without a yes or no.")
        return Decision(answer["allow"], str(answer.get("reason", "")), answer.get("missing"))

    def _opa(self, package: str, question: dict):
        binary = opa_path(self.config)
        if not binary:
            raise PermissionToolDown("OPA is not installed. Run: python run.py install-opa")
        folder = Path(self.config.root) / "policies"
        command = [binary, "eval", "--format", "json", "--stdin-input", "--data", str(folder / "prompt.rego"),
                   "--data", str(folder / "tools.rego"), "--data", str(folder / "data.yaml"),
                   f"data.gateway.{package}.decision"]
        try:
            done = subprocess.run(command, input=json.dumps(question), capture_output=True, text=True,
                                  encoding="utf-8", timeout=20)
            if done.returncode != 0:
                raise PermissionToolDown(f"OPA failed: {(done.stderr or done.stdout).strip()[:400]}")
            return json.loads(done.stdout)["result"][0]["expressions"][0]["value"]
        except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, IndexError) as err:
            raise PermissionToolDown(f"OPA gave no usable answer: {err}") from err

    def _http(self, package: str, question: dict):
        cfg = self.config.section("permissions")
        body = json.dumps({"input": {**question, "question": package}}).encode()
        request = urllib.request.Request(cfg["url"], body, {"Content-Type": "application/json"})
        if os.environ.get("PERMISSION_TOOL_TOKEN"):
            request.add_header("Authorization", "Bearer " + os.environ["PERMISSION_TOOL_TOKEN"])
        try:
            with urllib.request.urlopen(request, timeout=20) as answer:
                data = json.load(answer)
        except (urllib.error.URLError, OSError, ValueError) as err:
            raise PermissionToolDown(f"The permission tool at {cfg['url']} did not answer: {err}") from err
        return data.get("result", data) if isinstance(data, dict) else data


def install_opa(config: Config, version: str = "v1.23.3") -> Path:
    """Download OPA for this computer from its GitHub release and check its published checksum."""
    import hashlib
    import platform
    system = {"Windows": "windows", "Darwin": "darwin", "Linux": "linux"}[platform.system()]
    arm = platform.machine().lower() in ("arm64", "aarch64")
    name = {"windows": "opa_windows_amd64.exe", "darwin": f"opa_darwin_{'arm64_static' if arm else 'amd64'}",
            "linux": f"opa_linux_{'arm64' if arm else 'amd64'}_static"}[system]
    base = f"https://github.com/open-policy-agent/opa/releases/download/{version}/{name}"
    with urllib.request.urlopen(base + ".sha256", timeout=60) as answer:
        expected = answer.read().decode().split()[0]
    with urllib.request.urlopen(base, timeout=300) as answer:
        data = answer.read()
    if hashlib.sha256(data).hexdigest() != expected:
        raise PermissionToolDown("The OPA download does not match its checksum. Nothing was installed.")
    target = config.local / "bin" / ("opa.exe" if system == "windows" else "opa")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    target.chmod(0o755)
    return target
