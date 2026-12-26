"""What happens after a result passed: the actions listed under `after_verified` in a workflow.

    create_branch                       a local branch agents/<run> in your repository
    pull_request                        that branch, pushed, with a pull request (needs the GitHub CLI `gh`)
    {server: tickets, tool: create, arguments: {title: "{request}", body: "{summary}"}}    any MCP write tool

An action that changes a record names the read it rests on. The record is read again just before the write, as the same user, and the
write is left out when the record changed. {record_id} and {version} come from that read, never from an agent:
    {server: orders, tool: set_status, arguments: {order_id: "{record_id}", status: shipped, expected_version: "{version}"},
     recheck: {server: orders, tool: get_order, fields: [status]}}       without `fields`, the whole record must be the same

A result that is not verified gets the local branch at most. Nothing is sent anywhere.
"""
from __future__ import annotations

import shutil
import subprocess

from .config import ConfigError
from .gateway import GatewayError, WriteRefused
from .permissions import PermissionToolDown
from .sandbox import SandboxError, git


def after_verified(run) -> None:
    for action in run.flow.get("after_verified") or []:
        title = action if isinstance(action, str) else f"{action.get('server')}, {action.get('tool')}"
        if action != "create_branch" and run.out.status != "verified":
            run.out.not_done.append(f"{title}: it waits for a verified result, and this one is not verified.")
            run.audit.write("action_held", action=str(action), status=run.out.status)
            if action == "pull_request":
                _branch(run, False)
            continue
        try:
            if action in ("create_branch", "pull_request"):
                _branch(run, action == "pull_request")
            elif isinstance(action, dict) and action.get("server") and action.get("tool"):
                _tool(run, action)
            else:
                raise ConfigError(f"The workflow {run.flow['name']} has an unknown action: {action}")
        except WriteRefused as err:                   # known before the write, so nothing happened
            run.out.not_done.append(f"{title}: {err}. Nothing was changed.")
            run.audit.write("action_refused", action=str(action), condition=str(err))
        except (ConfigError, GatewayError, SandboxError, PermissionToolDown) as err:
            # The result itself is good, so it is still returned. Nothing is retried, because the action may have half happened.
            run.out.not_done.append(f"{title}: this did not finish: {err}")
            run.audit.write("action_failed", action=str(action), error=str(err))


def _message(run) -> str:
    summary = (run.out.answer or {}).get("summary", "")
    title = run.prompt.splitlines()[0][:70]
    checks = ", ".join(run.out.passed) or "none"
    return f"{title}\n\n{summary}\n\nRun: {run.out.run_id}\nChecks passed: {checks}\nChecks skipped: {', '.join(run.out.skipped) or 'none'}\n"


def _branch(run, pull_request: bool) -> None:
    if not run.out.patch or run.sandbox.repo is None:
        return
    branch = f"agents/{run.out.run_id}"
    run.sandbox.create_branch(branch, run.out.patch, _message(run))
    run.out.actions.append(f"Created the local branch {branch}. Your checked-out files did not change.")
    run.audit.write("action", action="create_branch", branch=branch)
    if not pull_request:
        return
    gh = shutil.which("gh")
    if not gh:
        raise SandboxError("The GitHub CLI `gh` is not installed, so no pull request was opened.")
    git(run.sandbox.repo, "push", "origin", f"refs/heads/{branch}:refs/heads/{branch}")
    title, body = _message(run).split("\n", 1)
    done = subprocess.run([gh, "pr", "create", "--head", branch, "--title", title, "--body-file", "-"], cwd=run.sandbox.repo,
                          input=body.strip(), capture_output=True, text=True, encoding="utf-8")
    if done.returncode != 0:
        raise SandboxError(f"The branch was pushed, but no pull request was opened: {done.stderr.strip()[:300]}")
    run.out.actions.append(f"Opened a pull request: {done.stdout.strip()}")
    run.audit.write("action", action="pull_request", url=done.stdout.strip())


def _tool(run, action: dict) -> None:
    if run.gateway is None:
        raise GatewayError(f"mcp.yaml has no server named {action['server']}.")
    known: dict = {}
    rule = action.get("recheck")
    if rule:
        reads = _reads(run, rule)
        for read in reads:
            run.gateway.recheck(read, list(rule.get("fields") or []), run.user, run.out.run_id)
        if len(reads) == 1 and len(reads[0].records) == 1:
            known = {"record_id": reads[0].records[0], "version": reads[0].version or ""}
    needs = [n for n in ("record_id", "version") if "{" + n + "}" in str(action.get("arguments")) and not known.get(n)]
    if needs:
        raise WriteRefused(f"{' and '.join(needs)} can only come from one record that the result cites, read with the tool under `recheck`")
    known |= {"request": run.prompt, "summary": (run.out.answer or {}).get("summary", ""), "run_id": run.out.run_id,
             "status": run.out.status, "user": run.user.id}
    arguments = {k: _fill(v, known) for k, v in (action.get("arguments") or {}).items()}
    answer = run.gateway.write_after_verified(action["server"], action["tool"], arguments, run.user, run.out.run_id)
    run.out.actions.append(f"{action['server']}, {action['tool']}: {answer[:300]}")


def _reads(run, rule: dict) -> list:
    """The reads the final answer rests on, from the tool the action names."""
    cited = {i["source"].partition("#")[0] for i in [*run.out.answer["claims"], *run.out.answer["figures"]]}
    reads = [e for s, e in run.gateway.sources.items()
             if s in cited and (e.server, e.tool) == (rule.get("server"), rule.get("tool")) and e.status == "found"]
    if not reads:
        raise WriteRefused(f"the result cites no record that {rule.get('tool')} of {rule.get('server')} read")
    return list({(str(e.arguments), e.text): e for e in reads}.values())


def _fill(value, known: dict):
    if isinstance(value, str):
        for name, text in known.items():
            value = value.replace("{" + name + "}", text)
    return value
