"""Any command. Exit 0 = pass, 1 = fail, anything else = the tool broke."""
from adapters.base import find_program

from . import Check, CheckError, Finding, command_line, execute, tail


def ready(check: Check) -> str | None:
    if not check.get("command"):
        return "verifiers.yaml has no `command` for it"
    program = command_line(check.get("command"))[0]
    return None if find_program(program) else f"{program} is not installed"


def run(check: Check) -> list[Finding]:
    code, out = execute(check.get("command"), check.folder, int(check.get("timeout_seconds", 1800)))
    if code == 0:
        return []
    if code in check.get("fail_codes", [1]):
        return [check.finding("", tail(out) or "The command reported a failure.")]
    raise CheckError(f"exit code {code}: {tail(out, 600)}")
