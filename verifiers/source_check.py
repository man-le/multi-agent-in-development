"""Compares every claim and figure with the record it names. Plain code, no AI.

It runs twice: on each agent's own output before the results are merged, and on the combined result.
It proves that the source exists and has the same numbers, dates, names and IDs. Whether the sentence means the same is for the Reviewer.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from orchestrator import evidence

from . import Check, Finding


def ready(check: Check) -> str | None:
    return None


def run(check: Check) -> list[Finding]:
    found, check.unproven = compare(check.run, check.folder, check.answer, bool(check.patch.strip()), check.name, check.get("fix_role", "integrator"))
    return found


@dataclass
class Source:
    text: str = ""
    records: tuple[str, ...] = ()
    count: int = 0
    kind: str = ""
    problem: str = ""                                   # the agent can correct this
    missing: str = ""                                   # nobody can: the evidence is not there
    citation: str = ""                                  # with the record ID filled in
    arguments: dict = field(default_factory=dict)


def compare(run, folder: Path, answer: dict, has_patch: bool, name: str = "source_check", fix_role: str = "integrator") -> tuple[list[Finding], list[str]]:
    """The findings, and what this check could not prove or disprove. Fills in the record ID where a source has only one."""
    findings, unproven, pool = [], [], []
    values = [f["value"] for f in answer["figures"]]

    def add(where: str, problem: str, missing: bool = False) -> None:
        findings.append(Finding(name, where[:120], problem, fix_role, missing))

    for item in [*answer["claims"], *answer["figures"]]:
        is_figure = "metric" in item
        text = f"{item['metric']} {item['period']}" if is_figure else item["text"]
        source = look_up(run, folder, item["source"].strip(), any_record=is_figure)
        where = item["source"].strip() or "no source"
        if source.missing:
            add(where, f"\"{text[:150]}\": {source.missing}", missing=True)
            continue
        if source.problem:
            add(where, f"\"{text[:150]}\": {source.problem} Use a real source, or remove the claim.")
            continue
        item["source"] = source.citation
        pool.append(source)
        if is_figure:
            if evidence.not_in(repr(item["value"]), source.text, names=False):
                unproven.append(f"{text}: calculated by an agent, and no trusted server recalculated it")
            continue
        wrong = evidence.not_in(text, f"{source.text} {_plain(source.arguments)}", records=source.records, figures=[*values, source.count],
                                names=source.kind != "file", ids=source.kind != "file", small=10 if source.kind == "file" else 0)
        if wrong:
            add(source.citation, f"\"{text[:150]}\": this source does not have {', '.join(wrong[:5])}. Correct the claim, or cite the source that has it.")

    if not has_patch:                                   # the text of a code change is about the change, which has its own checks
        known = " ".join([*(s.text for s in pool), *(_plain(s.arguments) for s in pool), *(f["period"] for f in answer["figures"])])
        loose = evidence.not_in(answer["summary"], known, records=[r for s in pool for r in s.records],
                                figures=[*values, *(s.count for s in pool)], names=False, small=10)
        if loose and (pool or run.has_sources()):
            add("summary", f"No claim backs {', '.join(loose[:8])}. Add a claim or figure with its source, or leave it out.")
        elif loose:
            unproven.append(f"{', '.join(loose[:8])}: no source is plugged in to compare with")
    return findings, unproven


def _plain(arguments: dict) -> str:
    return " ".join(str(v) for v in arguments.values())


def look_up(run, folder: Path, citation: str, any_record: bool = False) -> Source:
    if citation.startswith("tool:"):
        return _tool(run, citation, any_record)
    if citation.startswith("note:"):
        note = next((n for b in run.brains for n in b.notes if n.id == citation[5:]), None)
        if note is None:
            return Source(problem="There is no note with this id.")
        if note.playbook:
            return Source(problem="A note about a past run is not evidence.")
        return Source(note.text, kind="note", citation=citation)
    if citation.startswith("file:"):
        path = citation[5:].replace("\\", "/")
        match = re.fullmatch(r"(.+?)(?::(\d+)(?:-\d+)?)?", path)
        full = (folder / match.group(1)).resolve() if match else None
        if full is None or not full.is_relative_to(folder.resolve()) or not full.is_file():
            return Source(problem="This file does not exist in the project.")
        text = full.read_text(encoding="utf-8", errors="replace")
        if match.group(2) and int(match.group(2)) > len(text.splitlines()):
            return Source(problem="The file has fewer lines.")
        return Source(text, kind="file", citation=citation)
    return Source(problem="The source must start with tool:, note: or file:.")


def _tool(run, citation: str, any_record: bool) -> Source:
    plain, _, named = citation.partition("#")
    found = run.gateway.sources.get(plain) if run.gateway else None
    if found is None:
        return Source(problem="No tool gave an answer with this id.")
    if found.status == "error":
        return Source(missing=f"the tool {found.tool} of {found.server} gave an error, so there is no evidence for this.")
    if found.status == "not_available":
        return Source(missing=f"what {found.tool} of {found.server} was asked for is not available.")
    asked = [r.strip() for r in named.split(",") if r.strip()]
    if not found.records:
        return Source(found.text, (), found.count, "tool", citation=plain, arguments=found.arguments)
    if not asked and (any_record or len(found.records) == 1):
        asked = ["all"] if len(found.records) > 1 else list(found.records)
    if not asked:
        return Source(problem=f"This answer has {len(found.records)} records, and the claim does not say which one. Add #RECORD, or #all.")
    if asked == ["all"]:
        return Source(found.text, found.records, found.count, "tool", citation=f"{plain}#all", arguments=found.arguments)
    unknown = [r for r in asked if r not in found.records]
    if unknown:
        return Source(problem=f"This answer has no record {', '.join(unknown)}.")
    return Source("\n".join(found.parts[r] for r in asked), tuple(asked), 0, "tool", citation=f"{plain}#{','.join(asked)}",
                  arguments=found.arguments if len(found.records) == 1 else {})
