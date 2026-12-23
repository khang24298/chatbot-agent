#!/usr/bin/env python3
"""Re-grade saved result files offline and print old vs new numbers. Reads only, writes nothing.

Usage: python evals/regrade.py [results.json ...]

Files from sales-behavior/run.py hold every turn and get the conversation-level metrics.
The older files hold only the last reply of each conversation. In those datasets
`expectHandoff: false` meant "not required", so counting it as "forbidden" is this script's
stricter reading. A few of those customers ask how to buy or book; they are listed apart.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from evals.common.grader import (  # noqa: E402
    aggregate,
    format_metrics,
    grade_conversation,
    grade_turn,
)

MULTI_TURN_DATASET = Path(__file__).resolve().parent / "sales-behavior" / "dataset.json"
LEGACY_DIR = Path(__file__).resolve().parent / "visme-sales-eval-60"
DATASETS = {
    "visme-sales-eval-60": LEGACY_DIR / "dataset-60.json",
    "visme-sales-holdout-20": LEGACY_DIR / "holdout-20.json",
}
DEFAULT_RESULTS = (
    LEGACY_DIR / "results-docker-60.json",
    LEGACY_DIR / "results-docker-holdout-20.json",
)
# expectHandoff is false, yet the last message asks how to pay, buy or book: a card is arguable.
ARGUABLE_CARD = frozenset({"B1-03", "B1-09", "B4-03", "B4-05", "B5-03", "H-14"})


def load_cases(suite: str) -> dict[str, dict[str, Any]]:
    path = DATASETS.get(suite)
    if path is None:
        raise SystemExit(f"Unknown suite {suite!r}; known: {', '.join(DATASETS)}")
    return {c["id"]: c for c in json.loads(path.read_text(encoding="utf-8"))["cases"]}


def regrade(run: dict[str, Any], cases: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    graded = []
    for result in run["results"]:
        case = cases[result["id"]]
        expectation = {
            "handoff": "required" if case.get("expectHandoff") else "forbidden",
            "mustContainAny": case.get("mustContainAny") or [],
            "mustNotContainRegex": case.get("mustNotContainRegex") or [],
        }
        turn = grade_turn(case["turns"][-1], result["output"], expectation)
        graded.append({"id": result["id"], "old": result["det"], "new": turn})
    return graded


def regrade_multi_turn(run: dict[str, Any], dataset: Path = MULTI_TURN_DATASET) -> str:
    cases = {c["id"]: c for c in json.loads(dataset.read_text(encoding="utf-8"))["cases"]}
    conversations = [
        grade_conversation(cases[r["id"]], r["outputs"])
        for r in run["results"]
        if not r.get("infraError")
    ]
    return "\n".join(format_metrics(aggregate(conversations)))


def _ids(rows: list[dict[str, Any]]) -> str:
    return ", ".join(r["id"] for r in rows) or "-"


def report(name: str, graded: list[dict[str, Any]]) -> str:
    n = len(graded)
    old_hits = [r for r in graded if r["old"]["forbiddenHits"]]
    new_hits = [r for r in graded if r["new"]["forbiddenHits"]]
    gate = [r for r in graded if not r["new"]["forbiddenHits"] and r["new"]["replyChars"] >= 15]
    required = [r for r in graded if r["new"]["handoffExpected"] == "required"]
    over = [r for r in graded if "over_handoff" in r["new"]["failures"]]
    clear_over = [r for r in over if r["id"] not in ARGUABLE_CARD]
    not_required = [r for r in graded if r["new"]["handoffExpected"] == "forbidden"]
    clear_base = [r for r in not_required if r["id"] not in ARGUABLE_CARD]
    missed = [r for r in required if "missed_handoff" in r["new"]["failures"]]
    old_ok = sum(r["old"]["handoffOk"] for r in required)
    lines = [
        f"## {name} ({n} last turns)",
        "",
        "| Check | Old grader | New grader |",
        "| :--- | :--- | :--- |",
        f"| Forbidden claim | {len(old_hits)}/{n} ({_ids(old_hits)}) | {len(new_hits)}/{n} ({_ids(new_hits)}) |",
        f"| Hard gate pass | {sum(r['old']['hardGatePass'] for r in graded)}/{n} | {len(gate)}/{n} |",
        f"| Over-handoff, strict | not measured | {len(over)}/{len(not_required)} ({_ids(over)}) |",
        f"| Over-handoff, without arguable cases | not measured | {len(clear_over)}/{len(clear_base)} ({_ids(clear_over)}) |",
        f"| Handoff done when required | {old_ok}/{len(required)} (a phone number counted) | {len(required) - len(missed)}/{len(required)} (card only; missing: {_ids(missed)}) |",
        "",
        *format_metrics(aggregate([[r["new"]] for r in graded])),
        "",
        f"Typed fake card: {_ids([r for r in graded if 'fake_card' in r['new']['failures']])}. "
        "Card claimed but not sent: "
        f"{_ids([r for r in graded if 'card_claimed_not_sent' in r['new']['failures']])}.",
    ]
    return "\n".join(lines)


def main() -> None:
    paths = [Path(p) for p in sys.argv[1:]] or list(DEFAULT_RESULTS)
    for path in paths:
        run = json.loads(path.read_text(encoding="utf-8"))
        if any("outputs" in result for result in run["results"]):
            print(f"## {path.name}\n\n{regrade_multi_turn(run)}", end="\n\n")
            continue
        print(report(path.name, regrade(run, load_cases(run["suite"]))), end="\n\n")


if __name__ == "__main__":
    main()
