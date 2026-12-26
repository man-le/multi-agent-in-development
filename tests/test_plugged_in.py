"""Sign-in, permissions, MCP servers and brains."""
import http.server
import json
import threading
import time
from pathlib import Path

import jwt
import pytest
from conftest import FAKE_KEY, ROOT, call, task, write

from examples.demo.tour import plug_everything_in
from orchestrator import brains, playbook, skills_lock
from orchestrator.config import Config
from orchestrator.identity import add_user, identity_token, server_key
from orchestrator.permissions import opa_path

OPA = opa_path(Config(ROOT))
needs_opa = pytest.mark.skipif(not OPA, reason="run `python run.py install-opa` first")


@pytest.fixture
def tickets(world, tmp_path):
    """A server with a write tool. Returns the file it writes."""
    file = tmp_path / "ticket.txt"
    world.edit("mcp.yaml", lambda d: d.update(servers={"tickets": {
        "command": "python", "args": [str(Path(__file__).with_name("tickets_server.py"))], "env": {"TICKETS_FILE": str(file)}}}))
    world.edit("workflows/coding.yaml", lambda d: d.update(after_verified=[
        {"server": "tickets", "tool": "create_ticket", "arguments": {"title": "{request}"}}]))
    world.only_checks("data_exposure")
    return file


# ---- MCP

def test_writes_wait_for_verification(world, tickets):
    seen = {}

    def coder(job):
        seen["names"], seen["refused"], seen["text"] = call(job, "tickets_create_ticket", title="too early")
        assert not tickets.exists()
        seen["read"] = call(job, "tickets_find_ticket", text="x")
        return write("new.py", "x = 1\n")(job)
    world.script["coder"] = [coder]
    world.passing_check()
    out = world.run("Fix the bug")
    assert "tickets_create_ticket" not in seen["names"] and seen["refused"] and "REFUSED" in seen["text"]
    assert not seen["read"][1] and seen["read"][2].startswith("[source: tool:")
    assert tickets.read_text() == "Fix the bug" and any("Ticket 1" in a for a in out.actions)


def test_no_write_when_the_result_failed(world, tickets):
    world.script["coder"] = [write("k.py", f"K = '{FAKE_KEY}'\n")]
    assert world.run().status == "failed" and not tickets.exists()


def test_a_token_ends_with_its_job(world, tickets):
    old = []
    world.script["coder"] = [lambda job: old.append(job) or write("new.py", "x = 1\n")(job)]

    def reviewer(job):
        job.token, mine = old[0].token, job.token
        with pytest.raises(BaseException):
            call(job, "tickets_find_ticket", text="x")
        job.token = mine
    world.script["reviewer"] = [reviewer]
    assert world.run().status == "unchecked"


def test_a_broken_server_stops_the_run(world):
    world.edit("mcp.yaml", lambda d: d.update(servers={"gone": {"command": "python", "args": ["no-such-file.py"]}}))
    out = world.run()
    assert out.status == "stopped" and "gone" in out.message and not world.jobs


def test_a_misspelled_tool_is_reported(world, tickets):
    world.edit("mcp.yaml", lambda d: d["servers"]["tickets"].update(tools={"create_tickt": {"writes": True}}))
    out = world.run()
    assert out.status == "stopped" and "create_tickt" in out.message


def test_roles_limit_tools(world, tickets):
    world.edit("mcp.yaml", lambda d: d["servers"]["tickets"].update(roles=["researcher"]))
    seen = []
    world.script["coder"] = [lambda job: seen.append(call(job, "tickets_find_ticket", text="x")) or write("a.py", "1\n")(job)]
    world.run()
    names, refused, text = seen[0]
    assert "tickets_find_ticket" not in names and refused and "not available to you" in text


def test_identity_tokens_are_for_one_server(world):
    from orchestrator.identity import User
    config = Config(world.root)
    token = identity_token(config, "orders", User("alice", ("a",), True), "r")
    assert jwt.decode(token, server_key(config, "orders"), algorithms=["HS256"], audience="orders")["sub"] == "alice"
    with pytest.raises(jwt.PyJWTError):
        jwt.decode(token, server_key(config, "ledger"), algorithms=["HS256"], audience="ledger")


# ---- sign-in and permissions

@needs_opa
def test_missing_permission_is_told_to_the_user(world):
    people = plug_everything_in(world.root, OPA)
    out = world.run("What was our profit?", token=people["bob"])
    assert out.status == "refused" and "run:finance" in out.message and not world.jobs


@needs_opa
def test_missing_tool_permission(world):
    people = plug_everything_in(world.root, OPA)
    seen = []

    def coder(job):
        seen.append(call(job, "orders_get_order", order_id="1001"))
        return {"status": "blocked", "blocked_by": "order 1001"}
    world.script["coder"] = [coder]
    out = world.run(token=people["bob"])
    assert out.status == "blocked" and "orders:read" in out.refusals[0]
    assert "orders:read" not in seen[0][2]                 # the agent is not told which permission is missing


def test_a_permission_tool_that_is_down_lets_nothing_through(world):
    token = add_user(Config(world.root), "alice", ["run:coding"])
    world.edit("settings.yaml", lambda d: d.update(sign_in={"provider": "local"}, permissions={"engine": "http", "url": "http://127.0.0.1:9/decide"}))
    out = world.run(token=token)
    assert out.status == "stopped" and "nothing was let through" in out.message and not world.jobs


def test_a_permission_tool_that_goes_down_midway_stops_the_run(world, tickets):
    """The first question is answered. Later ones are not."""
    asked = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            question = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["input"]
            asked.append(question["question"])
            self.send_response(200 if question["question"] == "prompt" else 500)
            self.end_headers()
            self.wfile.write(b'{"allow": true}')

        def log_message(self, *_):
            pass
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    token = add_user(Config(world.root), "alice", [])
    world.edit("settings.yaml", lambda d: d.update(sign_in={"provider": "local"}, permissions={"engine": "http", "url": f"http://127.0.0.1:{server.server_port}"}))
    world.script["coder"] = [lambda job: call(job, "tickets_find_ticket", text="x") and None]
    out = world.run(token=token)
    server.shutdown()
    assert out.status == "stopped" and "tools" in asked and not tickets.exists()


def test_permissions_need_sign_in(world):
    from orchestrator.config import ConfigError
    world.edit("settings.yaml", lambda d: d.update(permissions={"engine": "opa"}))
    with pytest.raises(ConfigError, match="sign_in"):
        Config(world.root)


def test_company_sign_in(world):
    """OpenID Connect, with a key server on this computer."""
    from cryptography.hazmat.primitives.asymmetric import rsa
    from orchestrator.identity import SignIn, SignInError
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    keys = json.dumps({"keys": [{**json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key())), "kid": "1", "use": "sig", "alg": "RS256"}]}).encode()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(keys if self.path == "/keys" else json.dumps({"jwks_uri": f"{issuer}/keys"}).encode())

        def log_message(self, *_):
            pass
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    issuer = f"http://127.0.0.1:{server.server_port}"
    world.edit("settings.yaml", lambda d: d.update(sign_in={"provider": "oidc", "issuer": issuer, "audience": "devtemplate"}))
    sign_in = SignIn(Config(world.root))

    def token(**changes):
        claims = {"sub": "kim", "iss": issuer, "aud": "devtemplate", "exp": time.time() + 60, "permissions": ["run:coding"], **changes}
        return jwt.encode(claims, key, algorithm="RS256", headers={"kid": "1"})
    user = sign_in.user(token())
    assert (user.id, user.permissions, user.verified) == ("kim", ("run:coding",), True)
    for bad in (token(aud="other"), token(exp=time.time() - 60), token(iss="http://evil"), None, "x"):
        with pytest.raises(SignInError):
            sign_in.user(bad)
    server.shutdown()


# ---- brains

def test_brains_match_and_reach_the_agents(world):
    world.plan = [task("api", area="dotnet"), task("page", area="angular")]
    world.script["coder"] = lambda job: write(f"{job.id}.txt", "1\n")(job)
    out = world.run("Add search to the .NET endpoint and the Angular page")
    assert out.brains == ["angular", "common", "dotnet"]
    api, page = (next(t for t in world.texts("coder") if f"do {x}\n" in t) for x in ("api", "page"))
    assert "dotnet-add-list-filter" in api and "angular-add-search-box" not in api
    assert "angular-add-search-box" in page and "dotnet-add-list-filter" not in page


def test_an_edited_skill_waits_for_approval(world):
    skill = world.root / "vault/DotNet/Skills/add-list-filter/SKILL.md"
    skill.write_text(skill.read_text(encoding="utf-8") + "\nNew line.\n", encoding="utf-8")
    out = world.run("Fix the .NET code")
    assert not any("dotnet-add-list-filter" in t for t in world.texts("planner"))
    assert any("not approved" in n for n in out.notices)
    skills_lock.approve_brain(Config(world.root), "dotnet", "me")
    world.jobs.clear()
    world.run("Fix the .NET code")
    assert "New line." in world.texts("planner")[0]


def test_changed_pstack_stops_coding(world, monkeypatch, tmp_path):
    import shutil
    from orchestrator import jobs
    shutil.copytree(jobs.PSTACK, tmp_path / "pstack")
    (tmp_path / "pstack/pinned/unslop/SKILL.md").write_text("changed", encoding="utf-8")
    monkeypatch.setattr(jobs, "PSTACK", tmp_path / "pstack")
    out = world.run()
    assert out.status == "stopped" and "pstack" in out.message and not world.jobs


def test_private_notes_stay_home(world):
    vault = world.root / "vault/Common"
    (vault / "Private").mkdir()
    (vault / "Private/a.md").write_text("The secret project is called Bluebird internally.", encoding="utf-8")
    (vault / "b.md").write_text("---\ntags: [private]\n---\nThe second secret project is called Redwing.", encoding="utf-8")
    (vault / "c.md").write_text("---\ntags: [oops\n---\nThe third secret project is called Greenfinch.", encoding="utf-8")
    loaded = brains.load(Config(world.root), "common", "local", world.root / "frozen")
    assert [n.path for n in loaded.notes] == ["Conventions.md"]
    world.script["coder"] = [write("a.py", "# The secret project is called Bluebird internally.\n")]
    assert world.run().status == "failed"


def test_playbook_is_written_and_found_by_the_same_user_only(world):
    world.script["coder"] = [write("a.py", "a = 1\n", summary="Added the zebra filter")]
    world.run("Fix the zebra bug in the .NET code")
    entry = next((world.root / "vault/DotNet/Playbook").glob("*.md"))
    assert "Added the zebra filter" in entry.read_text(encoding="utf-8")
    world.jobs.clear()
    out = world.run("Fix another zebra bug in the .NET code")
    assert "Added the zebra filter" not in world.texts("planner")[0]          # it waits for review
    assert any("wait for review" in n for n in out.notices)
    playbook.approve(Config(world.root), "dotnet", entry.stem, by="kim")
    world.jobs.clear()
    world.run("Fix another zebra bug in the .NET code")
    assert "Added the zebra filter" in world.texts("planner")[0]
    other = brains.load(Config(world.root), "dotnet", "someone-else", world.root / "frozen")
    assert not [n for n in other.notes if n.playbook]


def test_brain_search_tool(world):
    seen = []
    world.script["coder"] = [lambda job: seen.append(call(job, "brain_search", query="CancellationToken parameters")) or write(
        "a.py", "1\n", claims=[{"text": "SQL uses parameters", "source": "note:dotnet:Conventions/Data-access.md"}])(job)]
    out = world.run("Fix the .NET code")
    assert "note:dotnet:Conventions/Data-access.md" in seen[0][2] and "source_check" in out.passed


@needs_opa
def test_brain_permission(world):
    people = plug_everything_in(world.root, OPA)
    world.edit("brains/dotnet.yaml", lambda d: d.update(requires="brain:dotnet"))
    out = world.run("Fix the .NET code", token=people["bob"])
    assert "dotnet" not in out.brains and any("brain:dotnet" in n for n in out.notices)


def test_the_example_files_are_valid(world, monkeypatch):
    import shutil
    for name in ("GITHUB_TOKEN", "TICKETS_TOKEN"):
        monkeypatch.setenv(name, "x")
    shutil.copy(ROOT / "examples/mcp.yaml", world.root / "mcp.yaml")
    config = Config(world.root)
    assert all(config.server(name) for name in config.servers)
