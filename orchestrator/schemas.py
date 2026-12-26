"""The answer format every agent returns. Strict on purpose, so every provider accepts it."""
from __future__ import annotations

import jsonschema


def _object(**properties) -> dict:
    return {"type": "object", "additionalProperties": False, "required": list(properties), "properties": properties}


def _list(item: dict) -> dict:
    return {"type": "array", "items": item}


TEXT = {"type": "string"}
MAYBE = {"type": ["string", "null"]}

RESULT = _object(
    status={"type": "string", "enum": ["done", "no_evidence", "blocked", "error"]},
    summary=TEXT,
    claims=_list(_object(text=TEXT, source=TEXT)),
    figures=_list(_object(metric=TEXT, period=TEXT, value={"type": "number"}, unit=TEXT, source=TEXT)),
    issues=_list(_object(severity={"type": "string", "enum": ["high", "medium", "low"]}, where=TEXT, problem=TEXT,
                         suggestion=TEXT)),
    subtasks_wanted=_list(_object(role=TEXT, task=TEXT, reason=TEXT)),
    blocked_by=MAYBE,
)

PLAN = _object(
    status={"type": "string", "enum": ["done", "blocked", "error"]},
    summary=TEXT,
    subtasks=_list(_object(id=TEXT, role=TEXT, task=TEXT, area=MAYBE, depends_on=_list(TEXT), touches=_list(TEXT),
                           optional={"type": "boolean"})),
    blocked_by=MAYBE,
)


def problem(schema: dict, data) -> str | None:
    """None when the data fits, otherwise the first thing that is wrong."""
    error = jsonschema.exceptions.best_match(jsonschema.Draft202012Validator(schema).iter_errors(data))
    return None if error is None else f"{'/'.join(map(str, error.absolute_path)) or 'answer'}: {error.message[:300]}"
