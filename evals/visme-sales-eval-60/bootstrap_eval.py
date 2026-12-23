#!/usr/bin/env python3
"""Bootstrap the isolated local Docker eval container: Secret Vault, Model Route, sales-pro Persona."""

from __future__ import annotations

import http.client
import json
import os


def req(method: str, path: str, body: dict | None, admin_key: str) -> tuple[int, dict]:
    conn = http.client.HTTPConnection("127.0.0.1", 8000, timeout=30)
    headers = {"Authorization": f"Bearer {admin_key}", "Content-Type": "application/json"}
    data = json.dumps(body).encode("utf-8") if body is not None else None
    conn.request(method, path, body=data, headers=headers)
    resp = conn.getresponse()
    raw = resp.read().decode("utf-8", errors="replace")
    conn.close()
    return resp.status, json.loads(raw) if raw.strip().startswith("{") else {"raw": raw}


def main() -> None:
    admin_key = os.environ["EVAL_ADMIN_KEY"]
    api_key = os.environ["GEMINI_API_KEY"].strip()
    model = os.environ.get("EVAL_BOT_MODEL", "gemini-3.5-flash-lite").strip()

    s, d = req("PUT", "/api/admin/keys/GEMINI_API_KEY", {"value": api_key}, admin_key)
    assert s == 200, f"Vault PUT failed: {s} {d}"

    s, d = req(
        "PUT",
        "/api/admin/models",
        {
            "routes": [
                {
                    "id": "gemini-eval-route",
                    "provider": "gemini",
                    "model": model,
                    "apiKeyEnv": "GEMINI_API_KEY",
                    "enabled": True,
                    "supportsVision": True,
                    "supportsTools": True,
                    "tier": "any",
                }
            ]
        },
        admin_key,
    )
    assert s == 200, f"Models PUT failed: {s} {d}"

    s, d = req("GET", "/api/admin/persona", None, admin_key)
    assert s == 200, f"Persona GET failed: {s} {d}"
    persona = d["persona"]
    payload = {k: v for k, v in persona.items() if k != "version"}
    payload["mode"] = "sales-pro"
    s, d = req("PUT", "/api/admin/persona", payload, admin_key)
    assert s == 200, f"Persona PUT failed: {s} {d}"

    s, d = req(
        "POST",
        "/api/admin/models/test",
        {"routeId": "gemini-eval-route", "modality": "text"},
        admin_key,
    )
    assert s == 200 and d.get("ok"), f"Probe failed: {s} {d}"
    print(f"Bootstrapped eval container: model={model} mode=sales-pro probeLatencyMs={d.get('latencyMs')}")


if __name__ == "__main__":
    main()
