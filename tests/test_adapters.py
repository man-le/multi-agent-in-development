import sys
import time

import pytest

from adapters.base import AgentError, clean_env, find_program, read_json, read_npm_shim, run_program
from adapters.chatgpt import Files


def test_agents_do_not_see_other_keys(tmp_path, monkeypatch):
    monkeypatch.setenv("SONAR_TOKEN", "x")
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    env = clean_env(tmp_path, CODEX_API_KEY="mine")
    assert "SONAR_TOKEN" not in env and "OPENAI_API_KEY" not in env and env["CODEX_API_KEY"] == "mine"
    assert "127.0.0.1" in env["NO_PROXY"] and env["HOME"] == str(tmp_path)


def test_time_limit_also_ends_helpers(tmp_path):
    mark = tmp_path / "mark"
    child = f"import time, pathlib; time.sleep(3); pathlib.Path({str(mark)!r}).write_text('alive')"
    code = f"import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', {child!r}]); time.sleep(60)"
    with pytest.raises(AgentError) as err:
        run_program([sys.executable, "-c", code], text="", folder=tmp_path, env=clean_env(tmp_path), timeout=1)
    assert err.value.kind == "timeout"
    time.sleep(3.5)
    assert not mark.exists()


def test_json_in_any_wrapping():
    for text in ('{"status": "done"}', 'Here it is:\n```json\n{"status": "done"}\n```', 'Sure {"status": "done"} bye {x}'):
        assert read_json(text) == {"status": "done"}
    with pytest.raises(AgentError):
        read_json("no")


def test_windows_npm_command_files(tmp_path):
    """npm's .cmd files are read, not run, because they break long arguments."""
    js = tmp_path / "node_modules/@openai/codex/bin/codex.js"
    exe = tmp_path / "node_modules/@anthropic-ai/claude-code/bin/claude.exe"
    for file in (js, exe):
        file.parent.mkdir(parents=True)
        file.write_text("")
    (tmp_path / "node.exe").write_text("")
    shim = tmp_path / "codex.cmd"
    shim.write_text('@ECHO off\nIF EXIST "%dp0%\\node.exe" (\n  SET "_prog=%dp0%\\node.exe"\n)\n'
                    'endLocal & goto #_undefined_# 2>NUL || title %COMSPEC% & "%_prog%"  "%dp0%\\node_modules\\@openai\\codex\\bin\\codex.js" %*\n')
    assert read_npm_shim(shim) == [str(tmp_path / "node.exe"), str(js)]
    shim.write_text('@ECHO off\n"%dp0%\\node_modules\\@anthropic-ai\\claude-code\\bin\\claude.exe"   %*\n')
    assert read_npm_shim(shim) == [str(exe)]


def test_programs_next_to_python_are_found():
    assert find_program("no-such-program") is None


def test_file_tools_stay_inside(tmp_path):
    (tmp_path / "in").mkdir()
    (tmp_path / "out.txt").write_text("secret")
    files = Files(tmp_path / "in")
    files.write_file("src/a.py", "one\r\ntwo\r\n")
    assert files.replace_in_file("src/a.py", "one\ntwo", "1\n2") == "Saved."
    assert (tmp_path / "in/src/a.py").read_bytes() == b"1\r\n2\r\n"
    assert files.search_files("^2$", "*.py") == "src/a.py:2: 2"
    for path in ("../out.txt", str(tmp_path / "out.txt"), ".git/config"):
        with pytest.raises(ValueError):
            files.read_file(path)
