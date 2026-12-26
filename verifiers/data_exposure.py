"""Nothing secret or private leaves in the result: keys, passwords, and text from notes the user marked private."""
from orchestrator.audit import SECRET

from . import Check, Finding


def ready(check: Check) -> str | None:
    return None


def run(check: Check) -> list[Finding]:
    found, name = [], ""
    places = [("the answer", text) for text in answer_texts(check.answer)]
    for line in check.patch.splitlines():
        if line.startswith("+++ "):
            name = line[6:]
        elif line.startswith("+"):
            places.append((name, line[1:]))
    private = {l for brain in check.run.brains for l in brain.private_lines}
    for where, text in places:
        if SECRET.search(text):
            found.append(check.finding(where, "This contains a key, token or password. Remove it. Read it from the environment instead."))
        if any(line in text for line in private):
            found.append(check.finding(where, "This contains text from a note the user marked private. Remove it."))
    return list({(f.where, f.problem): f for f in found}.values())


def answer_texts(value) -> list[str]:
    if isinstance(value, str):
        return value.splitlines()
    if isinstance(value, dict):
        value = list(value.values())
    return [t for v in value for t in answer_texts(v)] if isinstance(value, list) else []
