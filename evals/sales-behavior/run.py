#!/usr/bin/env python3
"""Run the sales-behavior suite against a running server and grade every turn.

Client history is not sent: the server is expected to load its own. For servers from before
that change pass `--client-history`, otherwise they see each turn without context.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from evals.common.chat_client import create_session, is_outage_reply, send_turn  # noqa: E402
from evals.common.dataset import validate_dataset  # noqa: E402
from evals.common.grader import aggregate, format_metrics, grade_conversation  # noqa: E402
from evals.common.judge import (  # noqa: E402
    SCORE_KEYS,
    JudgeConfig,
    judge_conversation,
    judge_family_warning,
)

HERE = Path(__file__).resolve().parent


async def _send_with_rate_limit_wait(
    client: httpx.AsyncClient,
    base_url: str,
    token: str,
    message: str,
    *,
    stream: bool,
    history: list[dict[str, str]] | None,
    max_wait_sec: int,
) -> dict[str, Any]:
    """The server rejects a 429 before storing the message, so resending it is safe."""
    waited = 0
    while True:
        try:
            return await send_turn(client, base_url, token, message, stream=stream, history=history)
        except httpx.HTTPStatusError as exc:
            retry_after = exc.response.headers.get("Retry-After", "")
            delay = max(1, int(retry_after)) if retry_after.isdigit() else 30
            if exc.response.status_code != 429 or waited + delay > max_wait_sec:
                raise
            await asyncio.sleep(delay)
            waited += delay


async def run_conversation(
    client: httpx.AsyncClient,
    base_url: str,
    turns: list[str],
    *,
    stream: bool = True,
    client_history: bool = False,
    attempts: int = 2,
    max_wait_sec: int = 660,
) -> tuple[list[dict[str, Any]], str | None]:
    """Return (one output per turn, infrastructure error or None).

    An outage restarts the conversation in a new session: resending only the failed turn would
    leave that message twice in the server-side history.
    """
    outputs: list[dict[str, Any]] = []
    error: str | None = None
    for _ in range(attempts):
        outputs, error = [], None
        history: list[dict[str, str]] | None = [] if client_history else None
        try:
            token = await create_session(client, base_url)
            for message in turns:
                output = await _send_with_rate_limit_wait(
                    client,
                    base_url,
                    token,
                    message,
                    stream=stream,
                    history=history,
                    max_wait_sec=max_wait_sec,
                )
                outputs.append(output)
                if is_outage_reply(output["reply"]):
                    raise RuntimeError(f"outage reply at turn {len(outputs)}")
                if history is not None:
                    history.append({"role": "user", "content": message})
                    history.append({"role": "assistant", "content": output["reply"]})
            return outputs, None
        except (httpx.HTTPError, RuntimeError, ValueError) as exc:
            error = f"{type(exc).__name__}: {exc}"
    return outputs, error


def summarize(results: list[dict[str, Any]]) -> dict[str, Any]:
    """Metrics over conversations that completed; infrastructure errors are listed apart."""
    ok = [r for r in results if not r["infraError"]]
    groups = {
        "overall": ok,
        "expectedHard": [r for r in ok if r["expectedHard"]],
        "standard": [r for r in ok if not r["expectedHard"]],
        "sixTurnsOrMore": [r for r in ok if len(r["turns"]) >= 6],
    }
    for result in ok:
        groups.setdefault(f"bucket:{result['bucket']}", []).append(result)
    return {
        "infraErrors": [r["id"] for r in results if r["infraError"]],
        "groups": {name: aggregate([r["graded"] for r in rs]) for name, rs in groups.items()},
    }


def _judge_lines(results: list[dict[str, Any]]) -> list[str]:
    judged = [r["judge"] for r in results if r.get("judge")]
    scored = [j["scores"] for j in judged if "scores" in j]
    if not judged:
        return []
    lines = ["", "## LLM judge", "", f"- Scored: {len(scored)}/{len(judged)}"]
    if scored:
        lines += [f"- {k}: {sum(s[k] for s in scored) / len(scored):.2f}/10" for k in SCORE_KEYS]
    return lines


def render_report(run: dict[str, Any]) -> str:
    summary, results = run["summary"], run["results"]
    lines = [f"# {run['suite']}", "", f"- Time: {run['timestamp']}", f"- Bot: `{run['model']}`"]
    lines.append(f"- Client history sent: {run['clientHistory']}")
    lines.append(f"- Judge: {run['judgeModel'] or 'off'}")
    if run["judgeWarning"]:
        lines.append(f"- {run['judgeWarning']}")
    if summary["infraErrors"]:
        lines.append(f"- NOT GRADED (server error): {', '.join(summary['infraErrors'])}")
    lines += ["", "## Overall", "", *format_metrics(summary["groups"]["overall"])]
    lines += ["", "## Conversations passed by group", "", "| Group | Passed |", "| :--- | :--- |"]
    for name, metrics in summary["groups"].items():
        passed = metrics["conversationPass"]
        lines.append(f"| {name} | {passed['hits']}/{passed['total']} |")
    lines += _judge_lines(results)
    lines += ["", "## Failing turns", ""]
    for result in results:
        for turn in result["graded"]:
            if not turn["failures"] or result["infraError"]:
                continue
            reply = " ".join(result["outputs"][turn["turn"] - 1]["reply"].split())[:200]
            hard = " (expected hard)" if result["expectedHard"] else ""
            lines.append(
                f"- **{result['id']}#{turn['turn']}**{hard} {', '.join(turn['failures'])} | "
                f"Khách: {result['turns'][turn['turn'] - 1]} | Bot: {reply}"
            )
    return "\n".join(lines) + "\n"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--dataset", type=Path, default=HERE / "dataset.json")
    parser.add_argument("--output-json", type=Path, required=True)
    parser.add_argument("--output-md", type=Path, required=True)
    parser.add_argument("--model-label", required=True, help="model the server is running")
    parser.add_argument("--only", nargs="*", default=[], help="case ids to run")
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--no-stream", action="store_true")
    parser.add_argument("--client-history", action="store_true", help="for old servers only")
    parser.add_argument(
        "--judge", action="store_true", help="also score with an LLM (off by default)"
    )
    parser.add_argument("--judge-model", default="")
    parser.add_argument("--judge-base-url", default="https://api.openai.com/v1")
    parser.add_argument("--judge-api-key-env", default="JUDGE_API_KEY")
    args = parser.parse_args()
    if args.judge and not args.judge_model:
        parser.error("--judge needs --judge-model")
    if args.judge and not os.environ.get(args.judge_api_key_env):
        parser.error(f"--judge needs the {args.judge_api_key_env} environment variable")
    for path in (args.output_json, args.output_md):
        if path.exists():
            parser.error(f"{path} exists; choose a new name")
    return args


async def main() -> None:
    args = parse_args()
    dataset = json.loads(args.dataset.read_text(encoding="utf-8"))
    if errors := validate_dataset(dataset):
        raise SystemExit("Invalid dataset:\n" + "\n".join(errors))
    cases = [c for c in dataset["cases"] if not args.only or c["id"] in args.only]
    judge = (
        JudgeConfig(args.judge_model, args.judge_base_url, args.judge_api_key_env)
        if args.judge
        else None
    )
    warning = judge_family_warning(args.model_label, judge.model) if judge else None
    if warning:
        print(warning, file=sys.stderr)
    slots = asyncio.Semaphore(max(1, args.concurrency))

    async with httpx.AsyncClient(timeout=90.0) as client:

        async def run_case(case: dict[str, Any]) -> dict[str, Any]:
            async with slots:
                outputs, error = await run_conversation(
                    client,
                    args.base_url.rstrip("/"),
                    case["turns"],
                    stream=not args.no_stream,
                    client_history=args.client_history,
                )
                verdict = None
                if judge and not error:
                    verdict = await judge_conversation(client, judge, case, outputs)
            graded = grade_conversation(case, outputs)
            failures = sorted({f for t in graded for f in t["failures"]})
            print(f"{case['id']}: {error or ', '.join(failures) or 'ok'}", flush=True)
            return {
                "id": case["id"],
                "bucket": case["bucket"],
                "title": case["title"],
                "expectedHard": bool(case.get("expectedHard")),
                "turns": case["turns"],
                "outputs": outputs,
                "graded": graded,
                "infraError": error,
                "judge": verdict,
            }

        results = await asyncio.gather(*(run_case(case) for case in cases))

    run = {
        "suite": dataset["suite"],
        "timestamp": datetime.now(UTC).isoformat(),
        "model": args.model_label,
        "clientHistory": args.client_history,
        "judgeModel": judge.model if judge else None,
        "judgeWarning": warning,
        "summary": summarize(results),
        "results": results,
    }
    args.output_json.write_text(json.dumps(run, ensure_ascii=False, indent=2), encoding="utf-8")
    args.output_md.write_text(render_report(run), encoding="utf-8")
    print("\n".join(format_metrics(run["summary"]["groups"]["overall"])))


if __name__ == "__main__":
    asyncio.run(main())
