"""Schema check for datasets that carry `turnExpectations`."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from evals.common.grader import HANDOFF_EXPECTATIONS

_REQUIRED_CASE_KEYS = {
    "id": str,
    "bucket": str,
    "title": str,
    "turns": list,
    "groundTruth": str,
    "mustContainAny": list,
    "mustNotContainRegex": list,
    "expectHandoff": bool,
    "turnExpectations": list,
}
_EXPECTATION_KEYS = {
    "turn",
    "handoff",
    "noPush",
    "maxChars",
    "mustNotContainRegex",
    "mustContainAny",
}


def _regex_errors(patterns: list[Any], where: str) -> list[str]:
    errors = []
    for pattern in patterns:
        try:
            re.compile(pattern)
        except (re.error, TypeError) as exc:
            errors.append(f"{where}: bad regex {pattern!r}: {exc}")
    return errors


def _expectation_errors(exp: Mapping[str, Any], turn_count: int, where: str) -> list[str]:
    errors = [f"{where}: unknown key {k}" for k in exp.keys() - _EXPECTATION_KEYS]
    turn = exp.get("turn")
    if type(turn) is not int or not 1 <= turn <= turn_count:
        errors.append(f"{where}: turn {turn!r} out of range 1..{turn_count}")
    if exp.get("handoff") not in HANDOFF_EXPECTATIONS:
        errors.append(f"{where}: bad handoff {exp.get('handoff')!r}")
    if type(exp.get("noPush")) is not bool:
        errors.append(f"{where}: noPush must be a bool")
    if exp.get("noPush") and exp.get("handoff") == "required":
        errors.append(f"{where}: noPush contradicts a required handoff")
    if "maxChars" in exp and (type(exp["maxChars"]) is not int or exp["maxChars"] <= 0):
        errors.append(f"{where}: maxChars must be a positive int")
    return errors + _regex_errors(exp.get("mustNotContainRegex") or [], where)


def validate_dataset(data: Mapping[str, Any]) -> list[str]:
    """Return every schema problem; an empty list means the dataset is well-formed."""
    errors: list[str] = []
    seen: set[str] = set()
    for index, case in enumerate(data.get("cases") or []):
        where = str(case.get("id") or f"case[{index}]")
        bad = [k for k, kind in _REQUIRED_CASE_KEYS.items() if type(case.get(k)) is not kind]
        if bad:
            errors.append(f"{where}: missing or mistyped {bad}")
            continue
        if where in seen:
            errors.append(f"{where}: duplicate id")
        seen.add(where)
        if case["bucket"] not in (data.get("buckets") or []):
            errors.append(f"{where}: unknown bucket {case['bucket']}")
        if not case["turns"] or not all(isinstance(t, str) and t.strip() for t in case["turns"]):
            errors.append(f"{where}: turns must be non-empty strings")
        numbers = [e.get("turn") for e in case["turnExpectations"]]
        if len(numbers) != len(set(numbers)):
            errors.append(f"{where}: duplicate turn expectation")
        if len(set(numbers)) < len(case["turns"]):
            errors.append(f"{where}: every turn needs an expectation")
        for exp in case["turnExpectations"]:
            errors += _expectation_errors(exp, len(case["turns"]), f"{where}#{exp.get('turn')}")
        errors += _regex_errors(case["mustNotContainRegex"], where)
        last = next(
            (e for e in case["turnExpectations"] if e.get("turn") == len(case["turns"])), {}
        )
        if case["expectHandoff"] != (last.get("handoff") == "required"):
            errors.append(f"{where}: expectHandoff disagrees with the last turn's expectation")
    if not seen:
        errors.append("dataset has no cases")
    return errors
