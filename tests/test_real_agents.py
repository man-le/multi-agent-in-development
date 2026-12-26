"""The real agent programs against the practice model: all ten compatibility cases, for each program that is installed."""
import pytest
from conftest import ROOT
from practice_model import Model

import adapters
from adapters.compatibility import CASES, Bench
from orchestrator.config import Config


def settings(name: str, url: str) -> dict[str, str]:
    return {"codex": {"CODEX_BASE_URL": f"{url}/v1", "CODEX_API_KEY": "practice"},
            "claude": {"ANTHROPIC_BASE_URL": url, "ANTHROPIC_API_KEY": "practice"},
            "copilot": {"COPILOT_PROVIDER_BASE_URL": f"{url}/v1", "COPILOT_OFFLINE": "true", "COPILOT_MODEL": "practice"},
            "chatgpt": {"OPENAI_BASE_URL": f"{url}/v1", "OPENAI_API_KEY": "practice"}}[name]


@pytest.mark.parametrize("name", ["codex", "claude", "copilot", "chatgpt"])
def test_ten_cases(name, monkeypatch, tmp_path):
    state = adapters.get(name, Config(ROOT)).check()
    if not state.installed:
        pytest.skip(f"{name} is not installed")
    for key in ("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "OPENAI_API_KEY", "CODEX_API_KEY", "COPILOT_GITHUB_TOKEN"):
        monkeypatch.delenv(key, raising=False)
    with Model() as model:
        for key, value in settings(name, model.url).items():
            monkeypatch.setenv(key, value)
        bench, failed = Bench(Config(ROOT), name, None), {}
        try:
            with bench.gateway:
                for title, case in CASES:
                    try:
                        case(bench)
                    except Exception as err:  # noqa: BLE001 - every case is reported, not only the first
                        failed[title] = f"{type(err).__name__}: {err}"
        finally:
            bench.close()
    assert model.requests, "the program never called the model"
    assert not failed, "\n".join(f"{title}: {why}" for title, why in failed.items())


def test_all_four_in_one_run(monkeypatch, tmp_path):
    """Codex, Claude Code, Copilot and the OpenAI Agents SDK work on one request together."""
    from examples.demo.tour import change, copy_template, sample_repo
    from orchestrator.engine import Run
    if not all(adapters.get(n, Config(ROOT)).check().installed for n in ("codex", "claude", "copilot", "chatgpt")):
        pytest.skip("needs all four programs")
    root, repo = copy_template(ROOT, tmp_path / "template"), sample_repo(tmp_path / "shop")
    roles = {"planner": "claude", "researcher": "chatgpt", "coder": "codex", "test_writer": "copilot", "reviewer": "claude", "integrator": "chatgpt"}
    change(root / "agents.yaml", lambda d: d.update(roles={r: {"agent": a} for r, a in {**roles, "analyst": "claude"}.items()}))
    change(root / "settings.yaml", lambda d: d["agents"].update(require_compatibility_test=False))
    with Model() as model:
        for name in ("codex", "claude", "copilot", "chatgpt"):
            for key, value in settings(name, model.url).items():
                monkeypatch.setenv(key, value)
        out = Run(Config(root), "Add a stock lookup to the shop code, in the .NET style", repo=repo).start()
    print((out.folder / "result.md").read_text(encoding="utf-8"))
    assert out.status == "verified" and out.agents == roles
    assert out.attempts == 2 and "SQL injection" in out.history[0]
    assert {"semgrep", "tests", "source_check", "independent_review"} <= set(out.passed)
