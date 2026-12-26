"""Asks a trusted MCP server to recalculate every figure. The agents cannot reach that server."""
import json

from orchestrator.gateway import GatewayError, answer_text

from . import Check, CheckError, Finding


def ready(check: Check) -> str | None:
    server = check.get("server")
    if server not in check.run.config.servers:
        return f"mcp.yaml has no server named {server}"
    if check.run.config.servers[server].get("agents") is not False:
        raise CheckError(f"mcp.yaml: server {server} needs `agents: false`, otherwise the agents can use the server that checks them")
    return None


def run(check: Check) -> list[Finding]:
    figures = check.answer["figures"]
    if not figures:
        return [check.finding("figures", "The result lists no figures, so there is nothing to compare. Put every number from the answer in `figures`.")]
    found = []
    for figure in figures:
        arguments = {k: v.format(**figure) if isinstance(v, str) else v for k, v in check.get("arguments").items()}
        where = f"{figure['metric']} {figure['period']}"
        try:
            result = check.run.gateway.ask_trusted(check.get("server"), check.get("tool"), arguments, check.run.user, check.run.out.run_id)
        except (GatewayError, TimeoutError) as err:
            raise CheckError(str(err)) from err
        text = answer_text(result)
        if result.is_error:
            # The server works but does not know this figure, so the agent has to name it differently or leave it out.
            found.append(check.finding(where, f"The trusted server has no value for this figure: {text[:300]}"))
            continue
        try:
            trusted = float(json.loads(text)[check.get("value", "value")])
        except (ValueError, KeyError, TypeError) as err:
            raise CheckError(f"the trusted server's answer has no number in `{check.get('value', 'value')}`: {text[:200]}") from err
        if abs(trusted - figure["value"]) > float(check.get("tolerance", 0.01)):
            # The right number is not given away, so the agent has to work it out again.
            found.append(check.finding(where, f"The value {figure['value']} does not match the trusted calculation. Work it out again from the source data."))
    return found
