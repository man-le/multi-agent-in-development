"""The one command of this template.

    python run.py doctor                              what is plugged in, and what is missing
    python run.py demo                                a tour with a stand-in agent, no accounts needed
    python run.py run "Add search to orders" --repo ../shop
    python run.py run "..." --brain dotnet --brain angular --workflow coding
    python run.py sign-in codex                       sign in to an agent for this template
    python run.py test-agent claude [--model NAME]    ten cases an agent must pass first
    python run.py tools                               tools your MCP servers offer
    python run.py approve-skills dotnet --by NAME     approve the skills in a brain (or: pstack)
    python run.py playbook [--brain NAME]             notes from past runs, and which wait for review
    python run.py playbook approve dotnet NOTE --by NAME [--owner NAME] [--days 90]
    python run.py playbook withdraw dotnet NOTE --by NAME
    python run.py add-user NAME --permission run:coding
    python run.py install-semgrep                     the security check, in an environment of its own
    python run.py install-opa                         the permission tool for permissions.engine: opa
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

if sys.version_info < (3, 11):
    sys.exit("This template needs Python 3.11 or newer.")
try:
    import httpx2, jsonschema, jwt, mcp, uvicorn, yaml  # noqa: E401, F401
except ImportError as err:
    sys.exit(f"A package is missing ({err.name}). Run: python -m pip install -r requirements.txt")

import adapters  # noqa: E402
from orchestrator import skills_lock  # noqa: E402
from orchestrator.config import Config, ConfigError  # noqa: E402


def say(text: str) -> None:
    print(text, flush=True)


def cmd_run(config: Config, args) -> int:
    from orchestrator.engine import Run
    from orchestrator.report import text
    prompt = sys.stdin.read() if args.prompt == "-" else args.prompt
    repo = Path(args.repo).resolve() if args.repo else None
    if repo and not repo.is_dir():
        raise ConfigError(f"The folder {repo} does not exist.")
    out = Run(config, prompt, repo=repo, brains=args.brain, workflow=args.workflow, token=os.environ.get("DEVTEMPLATE_TOKEN"),
              say=lambda line: print(f"  {line}", file=sys.stderr, flush=True)).start()
    say(text(out, prompt))
    return {"verified": 0, "unchecked": 0, "unverified": 3, "failed": 1}.get(out.status, 2)


def cmd_doctor(config: Config, args) -> int:
    from orchestrator.agents import Agents
    from orchestrator.audit import Audit
    from orchestrator.permissions import opa_path
    import shutil
    say("Settings: OK\n")
    say("Agents")
    agents = Agents(config, Audit(config.local / "doctor.jsonl"))
    for name in dict.fromkeys([*agents.prefer, *(r.get("agent") for r in agents.roles.values() if r.get("agent", "auto") != "auto")]):
        problem = agents.why_not(name, None)
        say(f"  {'READY  ' if problem is None else 'not yet'}  {name}" + ("" if problem is None else f"\n             {problem}"))
    say("\nLayers")
    sign_in, engine = config.section("sign_in").get("provider", "none"), config.section("permissions").get("engine", "none")
    say(f"  Sign-in:      {'not plugged in, everyone is the user `local`' if sign_in == 'none' else sign_in}")
    say(f"  Permissions:  {'not plugged in, every request goes through' if engine == 'none' else engine}"
        + ("  (OPA is missing. Run: python run.py install-opa)" if engine == "opa" and not opa_path(config) else ""))
    say(f"  MCP servers:  {', '.join(config.servers) or 'not plugged in'}")
    say(f"  Brains:       {', '.join(config.brains) or 'not plugged in'}")
    say("\nChecks")
    for name, check in config.checks.items():
        say(f"  {name}: {check_state(name, check)}")
    say(f"\nGit: {'installed' if shutil.which('git') else 'MISSING. Install git first.'}")
    for name, brain in config.brains.items():
        waiting = [f.name for f in skills_lock.skill_folders(brain) if not skills_lock.approved(config, f"{name}/{f.name}", f)]
        if waiting:
            say(f"Skills in {name} that wait for approval: {', '.join(waiting)}")
    from orchestrator import playbook
    waiting = [n for n in playbook.notes(config) if n[2] in ("pending", "changed")]
    if waiting:
        say(f"Playbook notes that wait for review: {len(waiting)} (python run.py playbook)")
    say("\nFixed checks per workflow (a result is verified only when all of them ran and passed)")
    for name, flow in config.workflows.items():
        listed = flow.get("verify") or []
        for risk, checks in (listed.items() if isinstance(listed, dict) else [("every risk", listed)]):
            say(f"  {name}, {risk}: {', '.join(checks) or 'none'}")
    return 0


def check_state(name: str, check: dict) -> str:
    from adapters.base import find_program
    if check.get("enabled") is False:
        return "off"
    needs = {"semgrep": "semgrep"}.get(check.get("module", name))
    if needs and not find_program(needs):
        return "skipped, Semgrep is not installed (python run.py install-semgrep)"
    if check.get("module", name) == "sonarqube" and not (os.environ.get("SONAR_HOST_URL") and os.environ.get("SONAR_TOKEN")):
        return "skipped, SONAR_HOST_URL and SONAR_TOKEN are not set in .env"
    if check.get("module", name) == "tests":
        return "on, for projects with dotnet, npm or pytest tests"
    return "on"


def cmd_sign_in(config: Config, args) -> int:
    say(adapters.get(args.agent, config).sign_in())
    return 0


def cmd_test_agent(config: Config, args) -> int:
    from adapters.compatibility import test_agent
    names = [n for n in adapters.names() if n != "standin"] if args.agent == "all" else [args.agent]
    return 0 if all([test_agent(config, n, args.model, say) for n in names]) else 1


def cmd_tools(config: Config, args) -> int:
    from orchestrator.audit import Audit
    from orchestrator.gateway import Gateway
    from orchestrator.permissions import Permissions
    if not config.servers:
        say("mcp.yaml has no servers.")
        return 0
    with Gateway(config, Permissions(config), Audit(config.local / "doctor.jsonl")) as gateway:
        for tool in gateway.tools.values():
            say(f"{tool.name}\n    {'writes, held back until the result is verified' if tool.writes else 'reads'}"
                f" | needs: {tool.requires or 'no permission'} | roles: {', '.join(tool.roles)}")
        hidden = [n for n, s in config.servers.items() if s.get("agents") is False]
        if hidden:
            say(f"Only for verification, hidden from agents: {', '.join(hidden)}")
    return 0


def cmd_approve(config: Config, args) -> int:
    if args.brain == "pstack":
        from orchestrator.jobs import PSTACK
        skills_lock.approve(config, "orchestrator/pstack", PSTACK / "pinned", args.by)
        done = ["pstack"]
    else:
        done = skills_lock.approve_brain(config, args.brain, args.by, args.skill)
    say(f"Approved: {', '.join(done) or 'nothing found'}")
    return 0


def cmd_playbook(config: Config, args) -> int:
    from orchestrator import playbook
    if args.action == "list":
        found = playbook.notes(config, args.brain or args.in_brain)
        for brain, path, state in found:
            say(f"{state:<10} {brain}  {path.stem}")
        say("" if found else "There are no playbook notes yet.")
        return 0
    if not (args.in_brain and args.note and args.by):
        raise ConfigError(f"Use: python run.py playbook {args.action} BRAIN NOTE --by YOUR-NAME")
    if args.action == "approve":
        path = playbook.approve(config, args.in_brain, args.note, args.by, args.owner, args.days)
        say(f"Approved: {path.stem}. Later runs can use it until it expires.")
        return 0
    path, used = playbook.withdraw(config, args.in_brain, args.note, args.by)
    say(f"Withdrawn: {path.stem}. No later run will use it.")
    say(f"Runs that used it: {', '.join(used) or 'none'}")
    return 0


def cmd_add_user(config: Config, args) -> int:
    from orchestrator.identity import add_user
    token = add_user(config, args.name, args.permission or [])
    say(f"Added {args.name}. This token is shown once. Put it in that person's .env:\nDEVTEMPLATE_TOKEN={token}")
    return 0


def cmd_install_opa(config: Config, args) -> int:
    from orchestrator.permissions import install_opa
    say(f"Installed {install_opa(config)}")
    return 0


def cmd_install_semgrep(config: Config, args) -> int:
    """In its own environment, because Semgrep and this template need different versions of the same packages."""
    import subprocess
    import venv
    folder = config.local / "semgrep"
    venv.create(folder, with_pip=True, clear=True)
    python = folder / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    subprocess.run([str(python), "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "semgrep"], check=True)
    say("Installed Semgrep " + subprocess.run([str(python), "-c", "from importlib.metadata import version; print(version('semgrep'))"],
                                              capture_output=True, text=True, check=True).stdout.strip())
    return 0


def cmd_demo(config: Config, args) -> int:
    from examples.demo.tour import tour
    return tour(config, say)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", default=None, help="another folder with settings.yaml, agents.yaml and so on")
    commands = parser.add_subparsers(dest="command", required=True)

    def add(name: str, function, *arguments) -> None:
        sub = commands.add_parser(name)
        for flags, options in arguments:
            sub.add_argument(*flags, **options)
        sub.set_defaults(function=function)

    add("run", cmd_run, (["prompt"], {"help": "the request, or - to read it from standard input"}), (["--repo"], {"help": "the git repository to work on"}),
        (["--brain"], {"action": "append", "help": "use this brain (repeat for more)"}), (["--workflow"], {}))
    add("doctor", cmd_doctor)
    add("demo", cmd_demo)
    add("sign-in", cmd_sign_in, (["agent"], {}))
    add("test-agent", cmd_test_agent, (["agent"], {"help": "a name, or all"}), (["--model"], {}))
    add("tools", cmd_tools)
    add("approve-skills", cmd_approve, (["brain"], {}), (["--by"], {"required": True}), (["--skill"], {}))
    add("playbook", cmd_playbook, (["action"], {"nargs": "?", "default": "list", "choices": ["list", "approve", "withdraw"]}),
        (["in_brain"], {"nargs": "?", "metavar": "brain"}), (["note"], {"nargs": "?"}), (["--brain"], {}), (["--by"], {}), (["--owner"], {}),
        (["--days"], {"type": int}))
    add("add-user", cmd_add_user, (["name"], {}), (["--permission"], {"action": "append"}))
    add("install-opa", cmd_install_opa)
    add("install-semgrep", cmd_install_semgrep)
    args = parser.parse_args()
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")      # Windows consoles
    try:
        return args.function(Config(args.config) if args.config else Config(), args)
    except ConfigError as err:
        say(f"Settings problem: {err}")
        return 2
    except KeyboardInterrupt:
        say("Stopped.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
