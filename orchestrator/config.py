"""Loads every config file. Files are plain YAML; ${NAME} is filled in from the environment."""
from __future__ import annotations

import os
import re
from pathlib import Path

import yaml


class ConfigError(Exception):
    """A setting is wrong. The message says which file and what to change."""


TOP_LEVEL = Path(__file__).resolve().parent.parent
PICKED_ROLES = ("planner", "reviewer", "integrator")  # started by the workflow, never by the planner


def load_env_file(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            value = value.strip().strip('"').strip("'")
            if value:
                os.environ.setdefault(key.strip(), value)


def read_yaml(path: Path, default=None):
    if not path.exists():
        return default
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as err:
        raise ConfigError(f"{path.name} is not valid YAML: {err}") from err
    return default if data is None else data


def fill_env(value, where: str):
    """Replace ${NAME} in strings. A missing variable is an error, not an empty secret."""
    if isinstance(value, str):
        def one(match):
            name = match.group(1)
            if name not in os.environ:
                raise ConfigError(f"{where} needs the environment variable {name}. Set it in .env.")
            return os.environ[name]
        return re.sub(r"\$\{(\w+)\}", one, value)
    if isinstance(value, dict):
        return {k: fill_env(v, where) for k, v in value.items()}
    if isinstance(value, list):
        return [fill_env(v, where) for v in value]
    return value


def _check_keys(where: str, data: dict, allowed: set[str]) -> None:
    unknown = set(data) - allowed
    if unknown:
        raise ConfigError(f"{where}: unknown setting {', '.join(sorted(map(str, unknown)))}. "
                          f"Known settings: {', '.join(sorted(allowed))}")


BRAIN_KEYS = {"name", "source", "vault", "match", "requires", "exclude_folders", "exclude_tags",
              "mode", "skills", "playbook"}
PLAYBOOK_KEYS = {"folder", "save", "visible_to", "expires_after_days", "owner", "approved_by"}
SERVER_KEYS = {"command", "args", "env", "cwd", "url", "headers", "roles", "tools", "agents", "identity", "timeout_seconds"}


class Config:
    def __init__(self, root: Path | str = TOP_LEVEL):
        self.root = Path(root).resolve()
        load_env_file(self.root / ".env")
        self.settings = read_yaml(self.root / "settings.yaml", {})
        self.agents = read_yaml(self.root / "agents.yaml", {})
        self.servers = (read_yaml(self.root / "mcp.yaml", {}) or {}).get("servers") or {}
        self.checks = (read_yaml(self.root / "verifiers.yaml", {}) or {}).get("checks") or {}
        self.policy_data = read_yaml(self.root / "policies" / "data.yaml", {}) or {}
        self.workflows = {}
        for path in sorted((self.root / "workflows").glob("*.yaml")):
            flow = read_yaml(path, {})
            self.workflows[flow.get("name") or path.stem] = {**flow, "name": flow.get("name") or path.stem}
        self.brains = {}
        for path in sorted((self.root / "brains").glob("*.yaml")):
            self._add_brain(path)
        self._validate()

    # ---- shortcuts
    @property
    def local(self) -> Path:
        path = self.root / ".local"
        path.mkdir(exist_ok=True)
        return path

    @property
    def runs(self) -> Path:
        path = self.root / self.settings.get("runs_folder", ".runs")
        path.mkdir(parents=True, exist_ok=True)
        return path

    def limit(self, name: str, default: int) -> int:
        return int((self.settings.get("limits") or {}).get(name, default))

    def section(self, name: str) -> dict:
        return self.settings.get(name) or {}

    # ---- loading
    def _add_brain(self, path: Path) -> None:
        brain = read_yaml(path, {})
        _check_keys(f"brains/{path.name}", brain, BRAIN_KEYS)
        for key in ("name", "vault", "match"):
            if key not in brain:
                raise ConfigError(f"brains/{path.name} needs `{key}`.")
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", brain["name"]):
            raise ConfigError(f"brains/{path.name}: name may use lowercase letters, digits and hyphens only.")
        if brain["name"] in self.brains:
            raise ConfigError(f"Two brains are named {brain['name']}.")
        if brain.get("source", "obsidian") not in ("obsidian", "markdown"):
            raise ConfigError(f"brains/{path.name}: source must be obsidian or markdown.")
        if brain.get("mode", "read_only") != "read_only":
            raise ConfigError(f"brains/{path.name}: mode must be read_only.")
        vault = Path(os.path.expanduser(fill_env(str(brain["vault"]), f"brains/{path.name}")))
        brain["vault"] = vault if vault.is_absolute() else self.root / vault
        if not brain["vault"].is_dir():
            raise ConfigError(f"brains/{path.name}: the folder {brain['vault']} does not exist.")
        brain.setdefault("exclude_folders", ["Private"])
        brain.setdefault("exclude_tags", ["private"])
        brain["skills"] = {"folder": "Skills", **(brain.get("skills") or {})}
        brain["playbook"] = {"folder": "Playbook", "save": ["verified", "unchecked", "unverified", "failed", "no_evidence", "refused", "blocked"],
                             "visible_to": "same_user", "expires_after_days": 182, **(brain.get("playbook") or {})}
        _check_keys(f"brains/{path.name}, playbook", brain["playbook"], PLAYBOOK_KEYS)
        self.brains[brain["name"]] = brain

    def _validate(self) -> None:
        engine = self.section("permissions").get("engine", "none")
        provider = self.section("sign_in").get("provider", "none")
        if engine not in ("none", "opa", "http"):
            raise ConfigError("settings.yaml: permissions.engine must be none, opa or http.")
        if provider not in ("none", "local", "oidc"):
            raise ConfigError("settings.yaml: sign_in.provider must be none, local or oidc.")
        if engine != "none" and provider == "none":
            raise ConfigError("settings.yaml: permissions need to know who the user is. "
                              "Turn on sign_in (local or oidc), or set permissions.engine to none.")
        roles = self.agents.get("roles") or {}
        for name, flow in self.workflows.items():
            for role in flow.get("agents", []):
                if role not in roles:
                    raise ConfigError(f"workflows/{name}.yaml uses the role {role}, which agents.yaml does not have.")
            self._check_verify(name, flow)
        if self.section("verification").get("when_a_check_did_not_run", "fail") not in ("label", "fail"):
            raise ConfigError("settings.yaml: verification.when_a_check_did_not_run must be label or fail.")
        for name, server in self.servers.items():
            _check_keys(f"mcp.yaml, server {name}", server, SERVER_KEYS)
            if bool(server.get("command")) == bool(server.get("url")):
                raise ConfigError(f"mcp.yaml: server {name} needs either `command` or `url`.")
            if server.get("identity") not in (None, "signed"):
                raise ConfigError(f"mcp.yaml: server {name}: identity must be `signed` or left out.")

    @staticmethod
    def _check_verify(name: str, flow: dict) -> None:
        listed, risk = flow.get("verify") or [], flow.get("risk") or "low"
        if isinstance(listed, dict):
            _check_keys(f"workflows/{name}.yaml, verify", listed, {"low", "high"})
            missing = set(listed.get("low") or []) - set(listed.get("high") or []) - {"review"}
            if missing:
                raise ConfigError(f"workflows/{name}.yaml: verify.high leaves out {', '.join(sorted(missing))}, which verify.low has.")
        if isinstance(risk, dict):
            _check_keys(f"workflows/{name}.yaml, risk", risk, {"default", "high_when"})
            risk = risk.get("default", "low")
        if risk not in ("low", "high"):
            raise ConfigError(f"workflows/{name}.yaml: risk must be low or high.")
        every = listed if isinstance(listed, list) else [*(listed.get("low") or []), *(listed.get("high") or [])]
        if {"review", "independent_review"} & set(every) and "reviewer" not in flow.get("agents", []):
            raise ConfigError(f"workflows/{name}.yaml lists a review, but `agents` has no reviewer.")

    def server(self, name: str) -> dict:
        if name not in self.servers:
            raise ConfigError(f"mcp.yaml has no server named {name}.")
        return fill_env(self.servers[name], f"mcp.yaml, server {name},")
