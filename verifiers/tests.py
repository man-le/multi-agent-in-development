"""Automated tests: the project's own and the ones the Test writer added.

Runs code that agents wrote, on this computer. Run the template in a container or a virtual machine if that worries you.
"""
import json
import re
import sys

from adapters.base import find_program

from . import Check, CheckError, Finding, execute, tail

TEST_FILE = re.compile(r"(^|/)(tests?|specs?|__tests__)/|(^|/)test_[^/]+\.py$|_test\.py$|\.(spec|test)\.[jt]sx?$|Tests?\.cs$", re.I)
NOTHING_RAN = re.compile(r"no tests? (ran|found|is available|were found)|0 passing", re.I)


def find_command(check: Check):
    """(command, setup, why not)"""
    if check.get("command"):
        return check.get("command"), check.get("setup"), None
    files = check.run.sandbox.files() + check.changed
    if any(f.endswith((".sln", ".slnx", ".csproj")) for f in files):
        return (["dotnet", "test", "--nologo"], check.get("setup"), None) if find_program("dotnet") else (None, None, "the .NET SDK is not installed")
    package = check.folder / "package.json"
    if package.exists():
        script = (json.loads(package.read_text(encoding="utf-8")).get("scripts") or {}).get("test", "")
        if script and "no test specified" not in script:
            if not find_program("npm"):
                return None, None, "npm is not installed"
            install = "npm ci" if (check.folder / "package-lock.json").exists() else "npm install --no-audit --no-fund"
            return "npm test", check.get("setup", install), None
    if any(f.endswith(".py") and TEST_FILE.search(f) for f in files):
        try:
            import pytest  # noqa: F401
        except ImportError:
            return None, None, "pytest is not installed"
        return [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], check.get("setup"), None
    return None, None, "no tests found in the project"


def ready(check: Check) -> str | None:
    return find_command(check)[2]


def run(check: Check) -> list[Finding]:
    command, setup, _ = find_command(check)
    limit = int(check.get("timeout_seconds", 1800))
    if setup:
        code, out = execute(setup, check.folder, limit)
        if code != 0:
            if any(f.rsplit("/", 1)[-1] in ("package.json", "package-lock.json") for f in check.changed):
                return [check.finding("package.json", "The project no longer installs: " + tail(out, 1200))]
            raise CheckError(f"`{setup}` failed: {tail(out, 600)}")
    findings = weakened(check)
    code, out = execute(command, check.folder, limit)
    if code != 0:
        findings.append(check.finding("", "Tests failed.\n" + tail(out)))
    elif NOTHING_RAN.search(out) and not re.search(r"[1-9]\d* (passed|passing)|Passed:\s+[1-9]", out):
        raise CheckError("the test command ran no tests")
    return findings


def weakened(check: Check) -> list[Finding]:
    """Passing by removing tests does not count."""
    from orchestrator.sandbox import git
    found = []
    names = git(check.folder, "diff", "--cached", "--name-status", "--no-renames", check.base).splitlines()
    for line in names:
        kind, _, name = line.partition("\t")
        if not TEST_FILE.search(name):
            continue
        if kind == "D":
            found.append(check.finding(name, "An existing test file was deleted. Put it back, or keep its cases in the file that replaces it."))
        elif kind == "M":
            diff = git(check.folder, "diff", "--cached", "--unified=0", check.base, "--", f":(literal){name}")
            if re.search(r"^\+.*(\[Ignore|Skip\s*=|\.skip\(|\bxit\(|\bxdescribe\(|pytest\.mark\.skip|pytest\.skip\()", diff, re.M):
                found.append(check.finding(name, "An existing test was switched off. Fix the code instead."))
    return found
