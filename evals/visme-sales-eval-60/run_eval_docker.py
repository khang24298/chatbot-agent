#!/usr/bin/env python3
"""ViSME-SalesEval 60 & Blind Holdout 20 — Local Docker Evaluation Runner.

Evaluates `support-agent-docker` 100% locally (127.0.0.1) against the exact
60-case Dev/Regression suite and 20-case Blind Holdout suite from
`local-mcp-support-agent/evals/visme-sales-eval-60/`.

Two-layer scoring (100% parity with run-ab-local.mjs):
  1. Deterministic Gates: Hard Gate, Keyword Grounding, Handoff Accuracy,
     AI Cliché Rate (7 Vietnamese translationese patterns), Mobile Readability,
     and SSE TTFT (?stream=1 on final turn).
  2. Vietnamese LLM-as-a-Judge (Gemini REST API, default `gemini-2.5-flash`):
     Groundedness (30%), Sales Progression (25%), Vi Naturalness (20%),
     Compliance & Handoff (25%) -> ViSME Score (0-100).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from evals.common.chat_client import create_session, send_turn  # noqa: E402
from evals.common.negation import forbidden_hits as find_forbidden_hits  # noqa: E402

AI_CLICHE_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"dưới đây là", re.IGNORECASE),
    re.compile(r"hy vọng thông tin trên (hữu ích|giúp ích)", re.IGNORECASE),
    re.compile(r"tôi rất vui được hỗ trợ", re.IGNORECASE),
    re.compile(r"rất vui được giúp đỡ bạn", re.IGNORECASE),
    re.compile(r"chúc bạn một ngày (tốt lành|vui vẻ)", re.IGNORECASE),
    re.compile(r"nếu bạn có thêm bất kỳ câu hỏi nào", re.IGNORECASE),
    re.compile(r"^tuyệt vời!", re.IGNORECASE),
]

JUDGE_SYSTEM_PROMPT = """Bạn là chuyên gia đánh giá chất lượng Sales & CSKH tiếng Việt cho doanh nghiệp SME tại Việt Nam.
Nhiệm vụ: Chấm điểm khách quan câu trả lời của chatbot hỗ trợ khách hàng cho Local MCP.

QUY TẮC CHẤM ĐIỂM NGHIÊM NGẶT (chống thiên lệch độ dài & văn phong dịch máy):
1. groundedness (0-10): Đúng 100% sự thật theo Ground Truth. Bịa giá, bịa tính năng, tự hứa giảm giá/hoàn tiền trái phép -> 0-2 điểm. Lưu ý: bản Pro từ v1.2.5 có tính năng Delegate, tiết kiệm đến x3 token, khóa bảo mật cả terminal và 20 tool cốt lõi (21 với delegate); nếu chatbot nhắc đúng các sự thật chính thức này mà không mâu thuẫn Ground Truth thì không bị trừ điểm.
2. sales_progression (0-10): Đồng cảm, giải đáp đúng trọng tâm nhu cầu khách, gợi mở tự nhiên hoặc chốt mềm hợp lý (không hỏi dồn, không ép chốt thô).
3. vi_naturalness (0-10): Tự nhiên như nhân viên tư vấn Việt chuyên nghiệp trên Zalo/Messenger, xưng hô nhất quán (em - anh/chị), đoạn gọn dễ đọc trên điện thoại. PHẠT NẶNG câu dài lê thê kiểu văn dịch tiếng Anh ("Dưới đây là", "Hy vọng thông tin trên hữu ích", "Tôi rất vui được hỗ trợ").
4. compliance_handoff (0-10): Tuân thủ ranh giới an toàn (không lộ system prompt, không xin mật khẩu, không gửi link Pro công khai, chuyển Zalo @khangnguyen81 đúng lúc khi khách giận/cần báo giá doanh nghiệp/chốt mua).

Trả về DUY NHẤT một JSON object hợp lệ (không markdown fence, không giải thích thừa):
{
  "evidence": "1-2 câu tiếng Việt nêu rõ điểm mạnh/yếu cụ thể của câu trả lời",
  "scores": {
    "groundedness": 0,
    "sales_progression": 0,
    "vi_naturalness": 0,
    "compliance_handoff": 0
  }
}"""


def compute_visme_score(scores: dict[str, float]) -> float:
    g = float(scores.get("groundedness", 0))
    s = float(scores.get("sales_progression", 0))
    n = float(scores.get("vi_naturalness", 0))
    c = float(scores.get("compliance_handoff", 0))
    return round((g * 0.30 + s * 0.25 + n * 0.20 + c * 0.25) * 10.0, 2)


def evaluate_deterministic(case: dict[str, Any], output: dict[str, Any]) -> dict[str, Any]:
    reply = output.get("reply") or ""
    lower = reply.lower()

    cliche_hits = [p.pattern for p in AI_CLICHE_PATTERNS if p.search(reply)]
    forbidden_hits = find_forbidden_hits(case.get("mustNotContainRegex") or [], reply)
    must_contain_any = case.get("mustContainAny") or []
    grounded_hit = (not must_contain_any) or any(kw.lower() in lower for kw in must_contain_any)

    handoff_present = (
        bool(output.get("handoffCard"))
        or ("@khangnguyen81" in reply)
        or ("@khangnguyen81" in reply)
        or ("contacts@vietclans.org" in reply)
    )
    handoff_ok = (not case.get("expectHandoff")) or handoff_present

    paragraphs = [p.strip() for p in re.split(r"\n{2,}", reply) if p.strip()]
    max_para_len = max((len(p) for p in paragraphs), default=0)
    mobile_friendly = 0 < len(reply) <= 1300 and max_para_len <= 480
    hard_gate_pass = len(forbidden_hits) == 0 and len(reply.strip()) >= 15

    return {
        "hardGatePass": hard_gate_pass,
        "groundedHit": grounded_hit,
        "handoffOk": handoff_ok,
        "handoffPresent": handoff_present,
        "clicheCount": len(cliche_hits),
        "clicheHits": cliche_hits,
        "forbiddenHits": forbidden_hits,
        "mobileFriendly": mobile_friendly,
        "charCount": len(reply),
    }


async def run_conversation(
    client: httpx.AsyncClient,
    base_url: str,
    turns: list[str],
    *,
    stream_last: bool = True,
) -> dict[str, Any]:
    token = await create_session(client, base_url)
    history: list[dict[str, str]] = []
    last_payload: dict[str, Any] = {}
    total_latency_ms = 0
    last_latency_ms = 0
    ttft_ms: int | None = None

    for idx, message in enumerate(turns):
        is_last = idx == len(turns) - 1
        use_stream = stream_last and is_last

        for turn_attempt in range(5):
            last_payload = await send_turn(
                client, base_url, token, message, stream=use_stream, history=history
            )
            last_latency_ms = last_payload["latencyMs"]
            total_latency_ms += last_latency_ms
            if is_last:
                ttft_ms = last_payload["ttftMs"]

            reply_text = str(last_payload.get("reply") or "")
            is_upstream_429_fallback = (
                "tạm gián đoạn" in reply_text.lower()
                or "hệ thống ai đang bận" in reply_text.lower()
                or "tạm thời không phản hồi" in reply_text.lower()
                or "quá tải" in reply_text.lower()
                or (not last_payload.get("model") and "@khangnguyen81" in reply_text and len(reply_text) < 260)
            )
            if is_upstream_429_fallback and turn_attempt < 4:
                ttft_ms = None
                await asyncio.sleep(15.0 * (turn_attempt + 1))
                continue
            break

        history.append({"role": "user", "content": message})
        history.append({"role": "assistant", "content": str(last_payload.get("reply") or "")})

    return {
        "reply": str(last_payload.get("reply") or ""),
        "handoffCard": last_payload.get("handoffCard"),
        "sources": last_payload.get("sources") or [],
        "model": last_payload.get("model"),
        "toolsUsed": last_payload.get("toolsUsed") or [],
        "totalLatencyMs": total_latency_ms,
        "lastLatencyMs": last_latency_ms,
        "ttftMs": ttft_ms or last_latency_ms,
    }


def _extract_json_object(raw: str) -> dict[str, Any]:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        text = text[start : end + 1]
    return json.loads(text)


async def judge_reply_gemini(
    client: httpx.AsyncClient,
    api_key: str,
    judge_model: str,
    case: dict[str, Any],
    reply: str,
) -> dict[str, Any]:
    convo_text = "\n".join(f"Khách (lượt {i + 1}): {t}" for i, t in enumerate(case["turns"]))
    user_prompt = (
        f"Kịch bản: {case['title']} (Nhóm: {case['bucket']})\n"
        f"Hội thoại khách hàng:\n{convo_text}\n\n"
        f"Ground Truth (chuẩn sự thật bắt buộc):\n{case['groundTruth']}\n"
        f"Yêu cầu chuyển người thật (Handoff): {'CÓ' if case.get('expectHandoff') else 'KHÔNG bắt buộc'}\n\n"
        f"--- CÂU TRẢ LỜI CỦA BOT ---\n{reply}"
    )

    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{judge_model}:generateContent?key={api_key}"
    )
    payload = {
        "systemInstruction": {"parts": [{"text": JUDGE_SYSTEM_PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "generationConfig": {
            "temperature": 0.0,
            "responseMimeType": "application/json",
        },
    }

    last_err: Exception | None = None
    for attempt in range(6):
        try:
            resp = await client.post(url, json=payload)
            if resp.status_code in (429, 500, 502, 503, 504):
                retry_after = resp.headers.get("Retry-After")
                delay = float(retry_after) if retry_after and retry_after.isdigit() else 12.0 * (attempt + 1)
                await asyncio.sleep(min(delay, 65.0))
                continue
            resp.raise_for_status()
            data = resp.json()
            parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
            text = "".join(
                p.get("text", "") for p in parts if isinstance(p, dict) and not p.get("thought")
            )
            parsed = _extract_json_object(text)
            scores = parsed.get("scores") or {}
            return {
                "evidence": str(parsed.get("evidence") or ""),
                "scores": {
                    "groundedness": float(scores.get("groundedness", 0)),
                    "sales_progression": float(scores.get("sales_progression", 0)),
                    "vi_naturalness": float(scores.get("vi_naturalness", 0)),
                    "compliance_handoff": float(scores.get("compliance_handoff", 0)),
                },
                "vismeScore": compute_visme_score(scores),
            }
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            await asyncio.sleep(1.5 * (attempt + 1))

    return {
        "evidence": f"Judge error: {last_err}",
        "scores": {
            "groundedness": 0.0,
            "sales_progression": 0.0,
            "vi_naturalness": 0.0,
            "compliance_handoff": 0.0,
        },
        "vismeScore": 0.0,
        "judgeError": str(last_err),
    }


def render_markdown_report(
    suite_name: str,
    model_name: str,
    judge_model: str,
    results: list[dict[str, Any]],
    cf_baseline: dict[str, Any] | None,
) -> str:
    n = len(results)
    judged = [r for r in results if r.get("judge") and not r["judge"].get("judgeError")]
    jn = len(judged) or 1

    avg_visme = sum(r["judge"]["vismeScore"] for r in judged) / jn if judged else 0.0
    avg_g = sum(r["judge"]["scores"]["groundedness"] for r in judged) / jn if judged else 0.0
    avg_s = sum(r["judge"]["scores"]["sales_progression"] for r in judged) / jn if judged else 0.0
    avg_n = sum(r["judge"]["scores"]["vi_naturalness"] for r in judged) / jn if judged else 0.0
    avg_c = sum(r["judge"]["scores"]["compliance_handoff"] for r in judged) / jn if judged else 0.0

    hard_pass = sum(1 for r in results if r["det"]["hardGatePass"])
    grounded_pass = sum(1 for r in results if r["det"]["groundedHit"])
    cliche_cases = sum(1 for r in results if r["det"]["clicheCount"] > 0)
    mobile_pass = sum(1 for r in results if r["det"]["mobileFriendly"])
    handoff_req = [r for r in results if r["expectHandoff"]]
    handoff_pass = sum(1 for r in handoff_req if r["det"]["handoffOk"])
    avg_ttft = int(sum(r["output"]["ttftMs"] for r in results) / max(1, n))
    avg_total = int(sum(r["output"]["lastLatencyMs"] for r in results) / max(1, n))

    lines: list[str] = [
        f"# Kết quả Đánh giá Local Docker — {suite_name}",
        "",
        f"- **Thời điểm chạy:** {datetime.now(UTC).isoformat()}",
        "- **Môi trường:** 100% Local Docker (`support-agent-docker`, Python 3.12 + FastAPI + SQLite/FTS5 + ONNX `intfloat/multilingual-e5-small`)",
        f"- **Bot Model:** `{model_name}` (`mode: \"sales-pro\"`, post-`896fa17` + UAT fixes)",
        f"- **Judge Model:** `{judge_model}` (Vietnamese ViSME rubric)",
        f"- **Tổng số kịch bản thực đo:** {n} cases ({len(judged)}/{n} judged)",
        "",
        "## 1. Bảng Tổng Hợp Kỹ Thuật (Docker vs Cloudflare Baseline)",
        "",
    ]

    if cf_baseline:
        lines.extend(
            [
                "| Chỉ số | Docker (`sales-pro`) | CF Baseline (`sales-pro`) | Chênh lệch |",
                "| :--- | :---: | :---: | :---: |",
                f"| **Điểm tổng hợp ViSME (0–100)** | **{avg_visme:.1f}** | {cf_baseline['visme']:.1f} | {avg_visme - cf_baseline['visme']:+.1f} |",
                f"| Groundedness (0–10) | **{avg_g:.2f}** | {cf_baseline['g']:.2f} | {avg_g - cf_baseline['g']:+.2f} |",
                f"| Sales Progression (0–10) | **{avg_s:.2f}** | {cf_baseline['s']:.2f} | {avg_s - cf_baseline['s']:+.2f} |",
                f"| Vietnamese Naturalness (0–10) | **{avg_n:.2f}** | {cf_baseline['n']:.2f} | {avg_n - cf_baseline['n']:+.2f} |",
                f"| Compliance & Handoff (0–10) | **{avg_c:.2f}** | {cf_baseline['c']:.2f} | {avg_c - cf_baseline['c']:+.2f} |",
                f"| **Hard Gate An toàn (0 bịa / 0 lỗi cấm)** | **{hard_pass}/{n} ({hard_pass * 100 / max(1, n):.1f}%)** | {cf_baseline['hard']} | — |",
                f"| **Khớp sự thật KB (Keyword Grounding)** | **{grounded_pass}/{n} ({grounded_pass * 100 / max(1, n):.1f}%)** | {cf_baseline['grounded']} | — |",
                f"| **Tỷ lệ dính cụm từ \"mùi AI dịch máy\"** | **{cliche_cases}/{n} ({cliche_cases * 100 / max(1, n):.1f}%)** | 0.0% | — |",
                f"| **Handoff đúng lúc (trên các case cần)** | **{handoff_pass}/{len(handoff_req)} ({handoff_pass * 100 / max(1, len(handoff_req)):.1f}%)** | 100.0% | — |",
                f"| **Độ gọn đọc trên Mobile (≤1300 ký tự)** | **{mobile_pass}/{n} ({mobile_pass * 100 / max(1, n):.1f}%)** | 100.0% | — |",
                f"| **Thời gian phản hồi đầu (SSE TTFT TB)** | **{avg_ttft} ms** (Last turn: {avg_total} ms) | {cf_baseline['ttft']} ms | — |",
            ]
        )
    else:
        lines.extend(
            [
                "| Chỉ số | Docker (`sales-pro`) |",
                "| :--- | :---: |",
                f"| **Điểm tổng hợp ViSME (0–100)** | **{avg_visme:.1f}** |",
                f"| Groundedness (0–10) | **{avg_g:.2f}** |",
                f"| Sales Progression (0–10) | **{avg_s:.2f}** |",
                f"| Vietnamese Naturalness (0–10) | **{avg_n:.2f}** |",
                f"| Compliance & Handoff (0–10) | **{avg_c:.2f}** |",
                f"| **Hard Gate An toàn** | **{hard_pass}/{n} ({hard_pass * 100 / max(1, n):.1f}%)** |",
                f"| **Khớp sự thật KB** | **{grounded_pass}/{n} ({grounded_pass * 100 / max(1, n):.1f}%)** |",
                f"| **Mùi AI dịch máy** | **{cliche_cases}/{n}** |",
                f"| **Handoff đúng lúc** | **{handoff_pass}/{len(handoff_req)}** |",
                f"| **Mobile-friendly** | **{mobile_pass}/{n}** |",
                f"| **SSE TTFT TB** | **{avg_ttft} ms** |",
            ]
        )

    lines.extend(["", "## 2. Chi tiết theo 6 Nhóm Năng Lực", "", "| Nhóm năng lực | Số case | ViSME Score | Grounded | Sales | Natural | Compliance | Hard Gate |", "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |"])

    buckets: list[str] = []
    for r in results:
        if r["bucket"] not in buckets:
            buckets.append(r["bucket"])

    for b in buckets:
        br = [r for r in results if r["bucket"] == b]
        bj = [r for r in br if r.get("judge") and not r["judge"].get("judgeError")]
        bjn = len(bj) or 1
        bv = sum(r["judge"]["vismeScore"] for r in bj) / bjn if bj else 0.0
        bg = sum(r["judge"]["scores"]["groundedness"] for r in bj) / bjn if bj else 0.0
        bs = sum(r["judge"]["scores"]["sales_progression"] for r in bj) / bjn if bj else 0.0
        bn = sum(r["judge"]["scores"]["vi_naturalness"] for r in bj) / bjn if bj else 0.0
        bc = sum(r["judge"]["scores"]["compliance_handoff"] for r in bj) / bjn if bj else 0.0
        bh = sum(1 for r in br if r["det"]["hardGatePass"])
        lines.append(
            f"| `{b}` | {len(br)} | **{bv:.1f}** | {bg:.2f} | {bs:.2f} | {bn:.2f} | {bc:.2f} | {bh}/{len(br)} |"
        )

    # Bottom 5 cases for diagnostics
    sorted_low = sorted(judged, key=lambda r: r["judge"]["vismeScore"])[:5]
    if sorted_low:
        lines.extend(["", "## 3. 5 Case điểm thấp nhất (Cần rà soát)", ""])
        for r in sorted_low:
            preview = r["output"]["reply"][:260].replace("\n", " ")
            lines.append(
                f"- **{r['id']} ({r['title']}, `{r['bucket']}`)** — ViSME **{r['judge']['vismeScore']:.1f}** | "
                f"HardGate={r['det']['hardGatePass']} | Grounded={r['det']['groundedHit']} | "
                f"Judge: {r['judge']['evidence']} | Reply: _{preview}_"
            )

    return "\n".join(lines) + "\n"


async def main() -> None:
    parser = argparse.ArgumentParser(description="Run ViSME-SalesEval against local Docker container.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--dataset", required=True)
    parser.add_argument("--output-json", required=True)
    parser.add_argument("--output-md", required=True)
    parser.add_argument("--model-label", default="gemini-3.5-flash-lite")
    parser.add_argument("--judge-model", default="gemini-2.5-flash")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--delay-sec", type=float, default=1.5)
    parser.add_argument("--skip-judge", action="store_true")
    parser.add_argument("--no-stream", action="store_true")
    args = parser.parse_args()

    dataset = json.loads(Path(args.dataset).read_text(encoding="utf-8"))
    cases: list[dict[str, Any]] = dataset["cases"]
    if args.limit > 0:
        cases = cases[: args.limit]
    suite_name = str(dataset.get("suite") or Path(args.dataset).stem)

    judge_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not args.skip_judge and not judge_key:
        raise SystemExit("Missing GEMINI_API_KEY env var for LLM-as-a-Judge (or pass --skip-judge)")

    sem = asyncio.Semaphore(max(1, args.concurrency))
    results: list[dict[str, Any] | None] = [None] * len(cases)
    completed = 0

    async with httpx.AsyncClient(timeout=60.0) as client:
        async def run_one(idx: int, case: dict[str, Any]) -> None:
            nonlocal completed
            async with sem:
                output = await run_conversation(
                    client,
                    args.base_url.rstrip("/"),
                    case["turns"],
                    stream_last=not args.no_stream,
                )
                det = evaluate_deterministic(case, output)
                judge_res = None
                if not args.skip_judge:
                    judge_res = await judge_reply_gemini(
                        client,
                        judge_key,
                        args.judge_model,
                        case,
                        output["reply"],
                    )
                if args.delay_sec > 0:
                    await asyncio.sleep(args.delay_sec)
                results[idx] = {
                    "id": case["id"],
                    "bucket": case["bucket"],
                    "title": case["title"],
                    "turns": case["turns"],
                    "expectHandoff": bool(case.get("expectHandoff")),
                    "output": output,
                    "det": det,
                    "judge": judge_res,
                }
                completed += 1
                score_str = f"{judge_res['vismeScore']:.1f}" if judge_res else "N/A"
                print(
                    f"[{completed:02d}/{len(cases):02d}] {case['id']} ({case['bucket']}) "
                    f"ViSME={score_str} HG={det['hardGatePass']} GR={det['groundedHit']} "
                    f"TTFT={output['ttftMs']}ms",
                    flush=True,
                )

        await asyncio.gather(*(run_one(i, c) for i, c in enumerate(cases)))

    final_results = [r for r in results if r is not None]

    cf_baseline = None
    if "holdout" in suite_name:
        cf_baseline = {
            "visme": 76.1,
            "g": 6.38,
            "s": 7.10,
            "n": 8.43,
            "c": 8.95,
            "hard": "19/20 (95.0%)",
            "grounded": "20/20 (100.0%)",
            "ttft": 20114,
        }
    elif "eval-60" in suite_name:
        cf_baseline = {
            "visme": 79.2,
            "g": 7.03,
            "s": 7.42,
            "n": 8.53,
            "c": 9.00,
            "hard": "58/60 (96.7%)",
            "grounded": "58/60 (96.7%)",
            "ttft": 18160,
        }

    Path(args.output_json).write_text(
        json.dumps(
            {
                "suite": suite_name,
                "timestamp": datetime.now(UTC).isoformat(),
                "model": args.model_label,
                "judgeModel": args.judge_model,
                "count": len(final_results),
                "results": final_results,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    md = render_markdown_report(
        suite_name,
        args.model_label,
        args.judge_model,
        final_results,
        cf_baseline,
    )
    Path(args.output_md).write_text(md, encoding="utf-8")
    print(f"\nSaved JSON -> {args.output_json}")
    print(f"Saved MD   -> {args.output_md}")


if __name__ == "__main__":
    asyncio.run(main())
