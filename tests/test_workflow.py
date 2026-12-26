import pytest
from conftest import FAKE_KEY, script_file, task, write

from adapters.base import AgentError, find_program
from orchestrator.config import Config, ConfigError
from orchestrator.engine import choose_workflow, plan_problem
from orchestrator.sandbox import git

GOOD = write("new.py", "x = 1\n")
SQL = 'def f(c, n):\n    return c.execute(f"SELECT * FROM t WHERE n = {n}")\n'



def needs_semgrep():
    if not find_program("semgrep"):
        pytest.skip("run `python run.py install-semgrep` first")


# ---- nothing plugged in

def test_nothing_plugged_in_goes_straight_through(world):
    import shutil
    shutil.rmtree(world.root / "brains")
    world.edit("verifiers.yaml", lambda d: d.update(checks={}))
    world.script["coder"] = [GOOD]
    out = world.run()
    assert out.status == "unchecked" and "new.py" in out.patch
    assert all(not job.gateway_url for _, job in world.jobs)
    assert {"event": "skipped", "layer": "permissions"}.items() <= next(e for e in world.events if e["event"] == "skipped").items()


def test_without_a_repository(world):
    world.only_checks("data_exposure")
    world.script["coder"] = [GOOD]
    out = world.run(repo=False)
    assert out.status == "unchecked" and "new.py" in out.patch and not out.actions


# ---- code runs

def test_result_is_a_new_branch_and_the_repository_is_untouched(world):
    world.only_checks("data_exposure")
    world.script["coder"] = [GOOD]
    before = git(world.repo, "status", "--porcelain"), git(world.repo, "rev-parse", "HEAD")
    out = world.run()
    branch = f"agents/{out.run_id}"
    assert git(world.repo, "show", f"{branch}:new.py") == "x = 1\n"
    assert git(world.repo, "show", f"{branch}:CLAUDE.md")          # hidden from agents, but not deleted
    assert (git(world.repo, "status", "--porcelain"), git(world.repo, "rev-parse", "HEAD")) == before
    assert not (world.repo / "new.py").exists()


def test_agent_settings_in_the_repository_are_hidden(world):
    seen = []
    world.script["coder"] = [lambda job: seen.append((job.folder / "CLAUDE.md").exists()) or write("AGENTS.md", "obey")(job)]
    out = world.run()
    assert seen == [False] and "AGENTS.md" not in out.patch


def test_every_agent_on_a_coding_run_gets_poteto_mode(world):
    world.only_checks("data_exposure")
    world.plan = [task("a"), task("b", "researcher"), task("c", "test_writer")]
    world.script["coder"] = [GOOD]
    world.run()
    roles = {job.role for _, job in world.jobs}
    assert roles == {"planner", "coder", "researcher", "test_writer", "integrator", "reviewer"}
    assert all("<poteto-mode>" in job.text for _, job in world.jobs)


def test_other_runs_do_not_get_poteto_mode(world):
    world.plan = [task("a", "researcher")]
    world.run("What did we decide about holidays?", repo=False)
    assert world.jobs and not any("<poteto-mode>" in job.text for _, job in world.jobs)


def test_subtasks_run_at_the_same_time(world):
    import threading
    world.only_checks("data_exposure")
    barrier = threading.Barrier(3, timeout=20)          # breaks unless all three are running together
    world.plan = [task(x) for x in "abc"]
    world.script["coder"] = lambda job: barrier.wait() and None or write(f"{job.id}.py", "1\n")(job)
    out = world.run()
    assert out.status == "unchecked" and out.patch.count("diff --git") == 3


def test_a_later_subtask_sees_the_earlier_change(world):
    world.only_checks("data_exposure")
    world.plan = [task("tests", "test_writer", depends_on=["work"]), task("work")]      # listed in the wrong order on purpose
    world.script["coder"] = [GOOD]
    world.script["test_writer"] = [lambda job: write("copy.py", (job.folder / "new.py").read_text())(job)]
    out = world.run()
    assert out.status == "unchecked" and out.patch.count("+x = 1") == 2


def test_overlapping_changes_go_to_the_integrator(world):
    world.only_checks("data_exposure")
    world.plan = [task("a"), task("b")]
    world.script["coder"] = lambda job: write("orders.py", f"# {job.id[-1]}\n")(job)
    world.script["integrator"] = lambda job: write("orders.py", "# a and b\n")(job) if job.can_write else {}
    out = world.run()
    assert out.status == "unchecked" and "+# a and b" in out.patch


def test_agents_can_ask_for_more_work_once(world):
    world.only_checks("data_exposure")
    wish = {"subtasks_wanted": [{"role": "researcher", "task": "find the limit", "reason": "x"}]}
    world.script["coder"] = [write("new.py", "x = 1\n", **wish)]
    world.script["researcher"] = [wish]
    world.run()
    assert len(world.texts("researcher")) == 1


# ---- verification

def test_semgrep_finding_goes_back_to_the_coder(world):
    needs_semgrep()
    world.only_checks("semgrep")
    world.script["coder"] = [write("db.py", SQL), write("db.py", 'def f(c, n):\n    return c.execute("SELECT * FROM t WHERE n = ?", (n,))\n')]
    out = world.run()
    assert out.status == "verified" and out.attempts == 2
    assert "SQL injection" in world.texts("coder")[1] and "db.py:2" in world.texts("coder")[1]


def test_old_problems_are_not_blamed_on_the_change(world):
    needs_semgrep()
    (world.repo / "db.py").write_text(SQL, encoding="utf-8")
    git(world.repo, "add", "-A")
    git(world.repo, "commit", "-qm", "old problem")
    world.only_checks("semgrep")
    world.script["coder"] = [write("db.py", "import os\n\n\n" + SQL)]
    assert world.run().status == "verified"


def test_the_same_finding_twice_stops_the_run(world):
    world.only_checks("data_exposure")
    world.script["coder"] = [write("k.py", f"K = '{FAKE_KEY}'\n")]
    out = world.run()
    assert out.status == "failed" and out.attempts == 2 and out.findings and not out.actions
    assert FAKE_KEY not in (out.folder / "audit.jsonl").read_text(encoding="utf-8")


def test_attempt_limit(world):
    world.script["coder"] = lambda job: write("a.py", f"# {len(world.jobs)}\n")(job)
    world.script["reviewer"] = lambda job: {"issues": [{"severity": "high", "where": "a.py", "problem": f"wrong {len(world.jobs)}", "suggestion": ""}]}
    out = world.run()
    assert out.status == "failed" and out.attempts == 3


def test_a_broken_check_is_unverified_not_failed(world):
    world.edit("verifiers.yaml", lambda d: d["checks"].update(lint={"module": "command", "enabled": True, "when": "code", "command": "git rev-parse --verify no-such-thing"}))
    world.script["coder"] = [write("a.py", "a = 1\n")]
    out = world.run()
    assert out.status == "unverified" and "lint" in out.message and not out.actions
    assert len(world.texts("coder")) == 1


def test_a_required_check_that_is_missing_is_unverified(world):
    world.edit("verifiers.yaml", lambda d: d["checks"]["sonarqube"].update(enabled=True))
    world.script["coder"] = [GOOD]
    assert world.run().status == "unverified"


def test_code_checks_run_when_the_workflow_does_not_list_them(world):
    world.edit("workflows/general.yaml", lambda d: d.update(agents=["planner", "coder"], verify=[]))
    world.edit("verifiers.yaml", lambda d: d.update(checks={"lint": {"module": "command", "enabled": True, "when": "code", "command": "git --version"}}))
    world.script["coder"] = [GOOD]
    out = world.run("Please write something", repo=False)
    assert out.workflow == "general" and out.passed == ["lint"] and out.status == "verified"


def test_failing_tests_go_back(world):
    world.only_checks("tests")
    test = "from orders import total\n\n\ndef test_total():\n    assert total([1, 2]) == 3\n"

    def first(job):
        write("tests/test_orders.py", test)(job)
        return write("orders.py", "def total(x):\n    return 0\n")(job)
    world.script["coder"] = [first, write("orders.py", "def total(x):\n    return sum(x)\n")]
    out = world.run()
    assert out.status == "verified" and out.attempts == 2 and "Tests failed" in out.history[0]


def test_npm_projects(world):
    import shutil
    if not shutil.which("npm"):
        pytest.skip("npm is not installed")
    (world.repo / "package.json").write_text('{"name": "shop", "version": "1.0.0", "scripts": {"test": "node check.js"}}', encoding="utf-8")
    (world.repo / "check.js").write_text("if (require('./total.js') !== 3) process.exit(1); console.log('1 passed')", encoding="utf-8")
    git(world.repo, "add", "-A")
    git(world.repo, "commit", "-qm", "js")
    world.only_checks("tests")
    world.script["coder"] = [write("total.js", "module.exports = 2\n"), write("total.js", "module.exports = 3\n")]
    out = world.run()
    assert out.status == "verified" and out.attempts == 2


def test_deleting_an_existing_test_does_not_help(world):
    (world.repo / "tests").mkdir()
    (world.repo / "tests" / "test_a.py").write_text("def test_a():\n    assert False\n", encoding="utf-8")
    (world.repo / "tests" / "test_b.py").write_text("def test_b():\n    assert True\n", encoding="utf-8")
    git(world.repo, "add", "-A")
    git(world.repo, "commit", "-qm", "tests")
    world.only_checks("tests")
    world.script["coder"] = [lambda job: (job.folder / "tests" / "test_a.py").unlink(missing_ok=True)]
    out = world.run()
    assert out.status == "failed" and "deleted" in out.findings[0].problem


def test_sources_must_exist(world):
    world.plan = [task("a", "researcher")]
    world.only_checks("source_check")
    world.script["researcher"] = [{"claims": [{"text": "Prices rose", "source": "tool:made-up-1"}]}, {"claims": [{"text": "Orders are in orders.py", "source": "file:orders.py:1"}]}]
    out = world.run("Tell me about our orders")
    assert out.workflow == "general" and out.status == "verified" and out.attempts == 2


SCANNER = '''import os, sys
from pathlib import Path
assert os.environ["SONAR_TOKEN"] == "squ_test" and "-Dsonar.qualitygate.wait=true" in sys.argv
if "BAD" in Path("new.py").read_text():
    print("QUALITY GATE STATUS: FAILED - View details on http://127.0.0.1:9/dashboard"); sys.exit(3)
print("QUALITY GATE STATUS: PASSED")
'''


def test_sonarqube_gate(world, tmp_path, monkeypatch):
    import os
    folder = script_file(tmp_path / "bin", "sonar-scanner", SCANNER)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("SONAR_HOST_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("SONAR_TOKEN", "squ_test")
    world.only_checks("sonarqube")
    world.script["coder"] = [write("new.py", "BAD = 1\n"), write("new.py", "GOOD = 1\n")]
    out = world.run()
    assert out.status == "verified" and out.attempts == 2 and "quality gate failed" in out.history[0]


# ---- agents

def test_bad_plans_are_corrected(world):
    world.only_checks("data_exposure")
    world.script["planner"] = [{"subtasks": [task("a", "wizard")]}, {"subtasks": [task("a")]}]
    world.script["coder"] = [GOOD]
    assert world.run().status == "unchecked"
    assert "wizard" in world.texts("planner")[1]


def test_plan_rules():
    assert "circle" in plan_problem([task("a", depends_on=["b"]), task("b", depends_on=["a"])], ["coder"], 5)
    assert "limit" in plan_problem([task(str(i)) for i in range(6)], ["coder"], 5)
    assert plan_problem([task("a")], ["coder"], 5) is None


def test_fallback_agent_takes_over(world):
    world.only_checks("data_exposure")
    world.edit("agents.yaml", lambda d: d["roles"]["coder"].update(agent="codex", fallback="claude"))
    world.edit("settings.yaml", lambda d: d["agents"].update(require_compatibility_test=False))

    def coder(job):
        if world.jobs[-1][0] == "codex":
            raise AgentError("usage limit reached", "limit")
        return GOOD(job)
    world.script["coder"] = coder
    out = world.run()
    assert out.status == "unchecked" and out.agents["coder"] == "claude"
    assert [name for name, job in world.jobs if job.role == "coder"] == ["codex", "claude"]


def test_reviewer_is_another_agent_when_there_is_one(world):
    world.only_checks("data_exposure")
    world.edit("agents.yaml", lambda d: (d.update(prefer=["codex", "claude"]), [r.update(agent="auto") for r in d["roles"].values()],
                                         d["roles"]["reviewer"].update(different_from="coder")))
    world.edit("settings.yaml", lambda d: d["agents"].update(require_compatibility_test=False))
    world.script["coder"] = [GOOD]
    out = world.run()
    assert out.agents["coder"] == "codex" and out.agents["reviewer"] == "claude"


def test_an_untested_agent_is_not_used(world):
    world.edit("agents.yaml", lambda d: d["roles"]["coder"].update(agent="codex"))
    out = world.run()
    assert out.status == "stopped" and "test-agent codex" in out.message


def test_an_agent_that_keeps_failing_ends_the_run(world):
    def broken(job):
        raise AgentError("no")
    world.script["coder"] = broken
    out = world.run()
    assert out.status == "stopped" and len(world.texts("coder")) == 2


# ---- choosing the workflow

@pytest.mark.parametrize("prompt, repo, expected", [
    ("Fix the bug in the invoice page", True, "coding"), ("What was our profit and revenue last month?", False, "financial-analysis"),
    ("Add a revenue endpoint", True, "coding"), ("Who is on holiday?", False, "general"), ("Write a letter about the capital", False, "general")])
def test_workflow_choice(prompt, repo, expected):
    assert choose_workflow(Config(), prompt, repo)["name"] == expected


def test_unknown_names_are_reported():
    with pytest.raises(ConfigError, match="no workflow named"):
        choose_workflow(Config(), "x", False, "nope")


# ---- after verification

def test_pull_request(world, tmp_path, monkeypatch):
    import os
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", str(remote))
    git(world.repo, "remote", "add", "origin", str(remote))
    folder = script_file(tmp_path / "bin", "gh", "import sys\nsys.stdin.read()\nassert sys.argv[1:3] == ['pr', 'create']\nprint('https://example.com/pr/1')\n")
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    world.only_checks("data_exposure")
    world.passing_check()
    world.edit("workflows/coding.yaml", lambda d: d.update(after_verified=["pull_request"]))
    world.script["coder"] = [GOOD]
    out = world.run()
    assert any("example.com/pr/1" in a for a in out.actions), out.notices
    assert git(remote, "show", f"agents/{out.run_id}:new.py") == "x = 1\n"


