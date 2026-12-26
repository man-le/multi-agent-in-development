"""Who the user is. Comes from sign-in only, never from the prompt or from an agent."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from dataclasses import dataclass, field

import jwt
import yaml

from .config import Config, ConfigError, read_yaml


class SignInError(Exception):
    pass


@dataclass(frozen=True)
class User:
    id: str
    permissions: tuple[str, ...] = ()
    verified: bool = False

    def as_input(self) -> dict:
        return {"id": self.id, "permissions": list(self.permissions), "verified": self.verified}


@dataclass
class SignIn:
    config: Config
    _keys: object = field(default=None)

    def user(self, token: str | None) -> User:
        provider = self.config.section("sign_in").get("provider", "none")
        if provider == "none":
            return User("local")
        if not token:
            raise SignInError("Sign-in is on. Set DEVTEMPLATE_TOKEN to your sign-in token.")
        return self._local(token) if provider == "local" else self._oidc(token)

    def _local(self, token: str) -> User:
        given = hashlib.sha256(token.encode()).hexdigest()
        users = (read_yaml(self.config.root / "users.yaml", {}) or {}).get("users") or {}
        for name, entry in users.items():
            if hmac.compare_digest(given, str(entry.get("token_sha256", ""))):
                return User(name, tuple(entry.get("permissions") or ()), True)
        raise SignInError("This sign-in token is not known.")

    def _oidc(self, token: str) -> User:
        cfg = self.config.section("sign_in")
        for key in ("issuer", "audience"):
            if not cfg.get(key):
                raise ConfigError(f"settings.yaml: sign_in.{key} is needed for oidc.")
        try:
            if self._keys is None:
                url = cfg.get("jwks_url") or _discover_jwks(cfg["issuer"])
                self._keys = jwt.PyJWKClient(url)
            key = self._keys.get_signing_key_from_jwt(token)
            claims = jwt.decode(token, key.key, algorithms=["RS256", "ES256", "PS256"], audience=cfg["audience"],
                                issuer=cfg["issuer"], options={"require": ["exp", "sub"]})
        except (jwt.PyJWTError, OSError, ValueError, KeyError) as err:
            raise SignInError(f"Sign-in failed: {err}") from err
        found = claims.get(cfg.get("permissions_claim", "permissions")) or []
        if isinstance(found, str):
            found = found.split()
        return User(str(claims["sub"]), tuple(found), True)


def _discover_jwks(issuer: str) -> str:
    import json
    import urllib.request
    with urllib.request.urlopen(issuer.rstrip("/") + "/.well-known/openid-configuration", timeout=10) as answer:
        return json.load(answer)["jwks_uri"]


def add_user(config: Config, name: str, permissions: list[str]) -> str:
    """Create or replace a local user. Returns the token, which is shown once and stored only as a hash."""
    path = config.root / "users.yaml"
    data = read_yaml(path, {}) or {}
    token = secrets.token_urlsafe(32)
    data.setdefault("users", {})[name] = {"permissions": permissions,
                                          "token_sha256": hashlib.sha256(token.encode()).hexdigest()}
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return token


# ---- signed identity for your own MCP servers

def server_key(config: Config, server: str) -> str:
    """A separate secret per server, so one server cannot reuse a token at another."""
    path = config.local / "identity.key"
    if not path.exists():
        path.write_text(secrets.token_hex(32), encoding="utf-8")
        try:
            path.chmod(0o600)
        except OSError:
            pass
    return hmac.new(path.read_text(encoding="utf-8").encode(), server.encode(), hashlib.sha256).hexdigest()


def identity_token(config: Config, server: str, user: User, run_id: str) -> str:
    now = int(time.time())
    return jwt.encode({"sub": user.id, "permissions": list(user.permissions), "aud": server, "run": run_id,
                       "iss": "devtemplate", "iat": now, "exp": now + 120}, server_key(config, server), algorithm="HS256")
