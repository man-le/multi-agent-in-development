"""Writes result.md and changes.patch, and the text shown at the end of a run."""
from __future__ import annotations

TITLES = {
    "verified": "Done and verified. The result passed every check that is fixed for this kind of request.",
    "unchecked": "Done, but NOT VERIFIED. Read it before you use it.",
    "unverified": "Finished, but NOT VERIFIED. A check that is plugged in did not work.",
    "failed": "Failed. The result did not pass, so do not rely on it.",
    "no_evidence": "Stopped. There is not enough evidence to answer.",
    "refused": "Refused. The request was not started.",
    "blocked": "Stopped. Something is missing.",
    "stopped": "Stopped before a result was ready.",
}


def _list(title: str, items: list[str]) -> str:
    return f"\n## {title}\n\n" + "\n".join(f"- {i}" for i in items) + "\n" if items else ""


def text(out, prompt: str) -> str:
    parts = [f"# {TITLES[out.status]}\n"]
    if out.message:
        parts.append(f"\n{out.message}\n")
    if out.answer:
        parts.append(f"\n## Result\n\n{out.answer['summary']}\n")
        parts.append(_list("Figures", [f"{f['metric']}, {f['period']}: {f['value']:,} {f['unit']} ({f['source']})" for f in out.answer["figures"]]))
        parts.append(_list("Sources", [f"{c['text']} ({c['source']})" for c in out.answer["claims"]]))
    if out.patch:
        from .engine import changed
        parts.append(_list("Changed files (changes.patch)", changed(out.patch)))
    parts.append(_list("Done after verification", out.actions))
    parts.append(_list("Not done", out.not_done))
    parts.append(_list("Problems found", [f.short() for f in out.findings]))
    parts.append(_list("No permission", out.refusals))
    parts.append(_list("Checks that passed", out.passed))
    parts.append(_list("Checks that were skipped", out.skipped))
    parts.append(_list("Corrected along the way", [h.splitlines()[0] for h in out.history]))
    parts.append(_list("Good to know", out.notices))
    who = ", ".join(f"{role}: {agent}" for role, agent in out.agents.items()) or "none"
    parts.append(f"\n## This run\n\n- Request: {prompt}\n- Workflow: {out.workflow or 'none'}\n- Risk: {out.risk or 'not decided'}\n- Checks fixed before planning: {', '.join(out.required) or 'none'}\n- Tries used: {out.attempts}\n"
                 f"- Agents: {who}\n- Brains: {', '.join(out.brains) or 'none'}\n- Folder: {out.folder}\n")
    return "".join(parts)


def save(out, prompt: str) -> None:
    (out.folder / "result.md").write_text(text(out, prompt), encoding="utf-8")
    if out.patch:
        (out.folder / "changes.patch").write_text(out.patch, encoding="utf-8", errors="surrogateescape", newline="")
