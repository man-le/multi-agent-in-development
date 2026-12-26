"""What a tool answered, and whether a claim matches it. Plain code, no AI.

A server can describe its answer with an `evidence` object in its JSON:

    {"evidence": {"status": "found", "record_id": "1001", "version": 3}, "order": {...}}

status is found, not_available or error. `not_available` covers both "does not exist" and "not for you", so it gives nothing away.
For servers that do not send it, the status comes from the answer itself, and `record` in mcp.yaml names the field that holds the record ID.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import dataclass, field

STATUSES = ("found", "not_available", "error")
EMPTY = ("", "[]", "{}", "null", "none")


@dataclass
class Evidence:
    source: str                  # tool:<job>-<number>
    job: str
    server: str
    tool: str
    status: str
    text: str
    arguments: dict = field(default_factory=dict)
    records: tuple[str, ...] = ()
    version: str | None = None
    values: dict = field(default_factory=dict)     # the plain fields of the answer, for the recheck before a write
    parts: dict = field(default_factory=dict)      # record ID -> the part of the answer about that record
    count: int = 0                                 # how many rows a list has


def read(text: str, is_error: bool, record_field: str | None = None, arguments: dict | None = None) -> dict:
    """Everything `Evidence` holds about the content of one tool answer."""
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    told = data.get("evidence") if isinstance(data, dict) and isinstance(data.get("evidence"), dict) else {}
    if is_error:
        status = "not_available" if "PERMISSION_DENIED" in text[:200] else "error"
    elif told.get("status") in STATUSES:
        status = told["status"]
    else:
        status = "not_available" if text.strip().lower() in EMPTY else "found"
    parts = {str(told["record_id"]): text} if told.get("record_id") not in (None, "") else {}
    if record_field:
        found = {str(record): json.dumps(part, ensure_ascii=False) for record, part in _with_field(data, record_field)}
        parts |= found or {str(v): text for k, v in (arguments or {}).items() if k == record_field}
    values = _plain({k: v for k, v in data.items() if k != "evidence"}) if isinstance(data, dict) else {}
    version = told.get("version", values.get("version"))
    lists = [data] if isinstance(data, list) else [v for v in data.values() if isinstance(v, list)] if isinstance(data, dict) else []
    if status != "found":
        parts = {}
    return {"status": status, "records": tuple(parts), "parts": parts, "version": None if version is None else str(version),
            "values": values, "count": len(lists[0]) if len(lists) == 1 else 0}


def _with_field(data, name: str):
    """Every object in the answer that has the field, with the field's value."""
    if isinstance(data, dict):
        if isinstance(data.get(name), (str, int)):
            yield data[name], data
        for value in data.values():
            yield from _with_field(value, name)
    elif isinstance(data, list):
        for item in data:
            yield from _with_field(item, name)


def _plain(data: dict) -> dict:
    found = {}
    for key, value in data.items():
        if isinstance(value, dict):
            found |= {k: v for k, v in _plain(value).items() if k not in found}
        elif not isinstance(value, list):
            found[key] = value
    return found


# ---- does a sentence match its source

MONTHS = {name: number for number, names in enumerate(
    ("jan january", "feb february", "mar march", "apr april", "may", "jun june", "jul july", "aug august", "sep sept september",
     "oct october", "nov november", "dec december"), 1) for name in names.split()}
_MONTH = "(" + "|".join(sorted(MONTHS, key=len, reverse=True)) + r")\.?"
ISO = re.compile(r"\b(\d{4})-(\d{2})(?:-(\d{2}))?\b")
DAY_FIRST = re.compile(r"\b(?:(\d{1,2})(?:st|nd|rd|th)? )?" + _MONTH + r",? (\d{4})\b", re.I)
MONTH_FIRST = re.compile(r"\b" + _MONTH + r" (\d{1,2})(?:st|nd|rd|th)?,? (\d{4})\b", re.I)
SLASHES = re.compile(r"\b(\d{1,2})[/.](\d{1,2})[/.](\d{4})\b")
RECORD = re.compile(r"(?<![\w.,])(?=[\w-]*\d)(?=[\w-]*[A-Za-z])[A-Za-z0-9]+(?:[-_][A-Za-z0-9]+)*\b")
NUMBER = re.compile(r"(?<![\w.,])-?\d(?:[\d.,]*\d)?(?=(?:k|m|bn)\b|[.,]?(?:\W|$))", re.I)
SCALE = re.compile(r"\s?(k|thousand|million|m|billion|bn)\b", re.I)
SCALES = {"k": 1e3, "thousand": 1e3, "million": 1e6, "m": 1e6, "billion": 1e9, "bn": 1e9}
NAME = re.compile(r"\b[A-Z][\w'’&]+(?: (?:[A-Z][\w'’&]+))+")


def dates(text: str) -> tuple[set[tuple], str]:
    """The dates in a text as (year, month, day or 0), and the text without them."""
    found: set[tuple] = set()

    def keep(year, month, day=0) -> bool:
        try:
            dt.date(int(year), int(month), int(day or 1))
        except ValueError:
            return False
        found.add((int(year), int(month), int(day or 0)))
        return True

    def slashes(match) -> str:
        first, second, year = match.groups()          # both orders are used, and both are looked for
        return " " if keep(year, second, first) | keep(year, first, second) else match.group(0)
    text = ISO.sub(lambda m: " " if keep(*m.groups()) else m.group(0), text)
    text = MONTH_FIRST.sub(lambda m: " " if keep(m[3], MONTHS[m[1].lower()], m[2]) else m.group(0), text)
    text = DAY_FIRST.sub(lambda m: " " if keep(m[3], MONTHS[m[2].lower()], m[1]) else m.group(0), text)
    return found, SLASHES.sub(slashes, text)


def _values(token: str) -> list[tuple[float, int]]:
    """How a number can be read, with the decimals it shows: 1,250.50 and 1.250,50 are the same amount."""
    readings = []
    for thousands, point in ((",", "."), (".", ",")):
        plain = token.replace(thousands, "")
        if plain.count(point) > 1 or (thousands in token and not re.fullmatch(rf"-?\d{{1,3}}(?:\{thousands}\d{{3}})+(?:\{point}\d+)?", token)):
            continue
        whole, _, rest = plain.partition(point)
        readings.append((float(f"{whole}.{rest or 0}"), len(rest)))
    return readings


def numbers(text: str) -> list[tuple[str, list[tuple[float, int]]]]:
    found = []
    for match in NUMBER.finditer(text):
        scale = SCALE.match(text, match.end())
        size = SCALES[scale.group(1).lower()] if scale else 1
        found.append((match.group(0), [(value * size, decimals - len(str(int(size))) + 1) for value, decimals in _values(match.group(0))]))
    return found


def _same(claimed: list[tuple[float, int]], real: list[tuple[float, int]]) -> bool:
    """Equal, or the real number rounded to what the claim shows."""
    return any(abs(round(r, d) - c) < 1e-6 or abs(round(abs(r), d) - abs(c)) < 1e-6 and c >= 0 > r for c, d in claimed for r, _ in real)


def not_in(text: str, source: str, *, records=(), figures=(), names: bool = True, ids: bool = True, small: float = 0) -> list[str]:
    """The dates, record IDs, numbers and names in `text` that `source` does not have.

    figures: values the answer itself lists under `figures`, which have a check of their own. ids: check words such as PO-77. small: whole numbers up to this are not checked.
    """
    missing = []
    asked, rest = dates(text)
    have, other = dates(source)
    for year, month, day in sorted(asked):
        if not any(y == year and m == month and (not day or d == day) for y, m, d in have) and not (day and (year, day, month) in asked & have):
            missing.append(f"{year}-{month:02d}" + (f"-{day:02d}" if day else ""))
    low = source.lower()
    known = {str(r).lower() for r in records}
    for token in dict.fromkeys(RECORD.findall(rest)) if ids else ():
        if token.lower() not in known and not re.search(r"(?<!\w)" + re.escape(token.lower()) + r"(?!\w)", low) and not re.fullmatch(r"\d+(?:st|nd|rd|th|k|m|bn|x|s|h|ms)", token.lower()):
            missing.append(token)
    rest = RECORD.sub(lambda m: " " if not re.fullmatch(r"\d+(?:k|m|bn)", m.group(0).lower()) else m.group(0), rest)
    real = [v for _, v in numbers(RECORD.sub(" ", other))] + [[(float(y), 0)] for y, _, _ in have] + [[(float(f), 6)] for f in figures]
    # A date can hide numbers that a source writes on their own, such as an order number that looks like one.
    real += [v for _, v in numbers(source)] + [v for r in records for _, v in numbers(str(r))]
    for token, value in numbers(rest):
        if value and not (abs(value[0][0]) <= small and value[0][1] <= 0) and not any(_same(value, r) for r in real):
            missing.append(token)
    if names:
        for match in NAME.finditer(rest):
            parts = match.group(0).split()
            if match.start() == 0 or rest[:match.start()].rstrip()[-1:] in ".:!?":
                parts = parts[1:]                 # the first word of a sentence has a capital anyway
            if len(parts) > 1 and not all(re.search(r"(?<!\w)" + re.escape(p.lower()) + r"(?!\w)", low) for p in parts):
                missing.append(" ".join(parts))
    return list(dict.fromkeys(missing))
