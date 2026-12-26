"""SonarQube. Scans the work copy and waits for the quality gate."""
import os
import re

from adapters.base import find_program

from . import Check, CheckError, Finding, execute, tail


def dotnet_project(check: Check) -> bool:
    return any(f.endswith((".sln", ".slnx", ".csproj")) for f in check.run.sandbox.files() + check.changed)


def ready(check: Check) -> str | None:
    missing = [n for n in ("SONAR_HOST_URL", "SONAR_TOKEN") if not os.environ.get(n)]
    if missing:
        return f"{' and '.join(missing)} not set in .env"
    if dotnet_project(check):
        return None if find_program("dotnet-sonarscanner") else "the .NET scanner is not installed (dotnet tool install --global dotnet-sonarscanner)"
    return None if find_program("sonar-scanner") else "sonar-scanner is not installed"


def run(check: Check) -> list[Finding]:
    url, token = os.environ["SONAR_HOST_URL"], os.environ["SONAR_TOKEN"]
    key = str(check.get("project_key", check.name))
    settings = {"sonar.qualitygate.wait": "true", "sonar.qualitygate.timeout": "600", "sonar.scm.disabled": "true"}
    if check.get("branch_analysis"):
        settings["sonar.branch.name"] = f"agents/{check.run.out.run_id}"
    else:
        # Editions without branch analysis: a project of its own, so unfinished work never lands in your real one.
        key += "-agents"
    env = {"SONAR_HOST_URL": url, "SONAR_TOKEN": token}
    limit = int(check.get("timeout_seconds", 1800))
    if dotnet_project(check):
        begin = ["dotnet-sonarscanner", "begin", f"/k:{key}", f"/d:sonar.host.url={url}", f"/d:sonar.token={token}",
                 *[f"/d:{k}={v}" for k, v in settings.items()]]
        for step in (begin, ["dotnet", "build", "--nologo"]):
            code, out = execute(step, check.folder, limit, env)
            if code != 0:
                if step[1] == "build":
                    return [check.finding("", "The project does not build.\n" + tail(out))]
                raise CheckError(tail(out, 600).replace(token, "[token]"))
        code, out = execute(["dotnet-sonarscanner", "end", f"/d:sonar.token={token}"], check.folder, limit, env)
    else:
        command = ["sonar-scanner", f"-Dsonar.projectKey={key}", "-Dsonar.sources=.", "-Dsonar.exclusions=.agent-job/**,**/node_modules/**",
                   *[f"-D{k}={v}" for k, v in settings.items()]]
        code, out = execute(command, check.folder, limit, env)
    out = out.replace(token, "[token]")
    if re.search(r"QUALITY GATE STATUS: FAILED", out):
        link = re.search(r"View details on (\S+)", out)
        return [check.finding("", "The SonarQube quality gate failed. " + issues(url, token, key, check) + (f" Details: {link.group(1)}" if link else ""))]
    if code != 0 or "QUALITY GATE STATUS: PASSED" not in out:
        raise CheckError(tail(out, 600) or f"exit code {code}")
    return []


def issues(url: str, token: str, key: str, check: Check) -> str:
    """The open issues, so the agent knows what to correct."""
    import json
    import urllib.parse
    import urllib.request
    query = {"componentKeys": key, "resolved": "false", "ps": "30"}
    if check.get("branch_analysis"):
        query["branch"] = f"agents/{check.run.out.run_id}"
    request = urllib.request.Request(f"{url.rstrip('/')}/api/issues/search?{urllib.parse.urlencode(query)}", headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(request, timeout=30) as answer:
            found = json.load(answer)["issues"]
    except (OSError, ValueError, KeyError):
        return "The list of issues could not be read."
    return " ".join(f"{i['component'].split(':', 1)[-1]}:{i.get('line', '')} {i['message']}" for i in found[:30])
