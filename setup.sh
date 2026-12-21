#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

ENV_FILE="${ROOT_DIR}/.env"
ENV_EXAMPLE="${ROOT_DIR}/.env.example"

if ! command -v docker >/dev/null 2>&1; then
  echo "Error: docker is not installed or not in PATH." >&2
  exit 1
fi

if ! docker compose version >/dev/null 2>&1; then
  echo "Error: docker compose plugin is not available." >&2
  exit 1
fi

generate_secret() {
  if command -v openssl >/dev/null 2>&1; then
    openssl rand -hex 32
  elif command -v python3 >/dev/null 2>&1; then
    python3 -c "import secrets; print(secrets.token_hex(32))"
  else
    head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n'
  fi
}

ensure_secret_in_env() {
  local key="$1"
  local current_val=""
  if grep -q "^${key}=" "$ENV_FILE"; then
    current_val="$(grep "^${key}=" "$ENV_FILE" | tail -n 1 | cut -d'=' -f2- | tr -d '\r')"
  fi

  if [[ -z "$current_val" || "$current_val" == replace-with-* ]]; then
    local new_val
    new_val="$(generate_secret)"
    if grep -q "^${key}=" "$ENV_FILE"; then
      sed -i.bak "s|^${key}=.*|${key}=${new_val}|" "$ENV_FILE"
      rm -f "${ENV_FILE}.bak"
    else
      printf '\n%s=%s\n' "$key" "$new_val" >> "$ENV_FILE"
    fi
    echo "[setup] Generated random ${key} in .env"
  fi
}

if [[ ! -f "$ENV_FILE" ]]; then
  if [[ ! -f "$ENV_EXAMPLE" ]]; then
    echo "Error: .env.example not found." >&2
    exit 1
  fi
  cp "$ENV_EXAMPLE" "$ENV_FILE"
  echo "[setup] Created .env from .env.example"
fi

ensure_secret_in_env "ADMIN_API_KEY"
ensure_secret_in_env "SESSION_HMAC_SECRET"
ensure_secret_in_env "SECRETS_ENCRYPTION_KEY"
ensure_secret_in_env "HOT_DATA_WEBHOOK_SECRET"

mkdir -p "${ROOT_DIR}/data"

HOST_PORT="$(grep '^HOST_PORT=' "$ENV_FILE" 2>/dev/null | tail -n 1 | cut -d'=' -f2- | tr -d '\r' || true)"
HOST_PORT="${HOST_PORT:-8000}"

echo "[setup] Building and starting support-agent container..."
docker compose up -d --build

HEALTH_URL="http://127.0.0.1:${HOST_PORT}/api/health"
echo "[setup] Waiting for ${HEALTH_URL} ..."
for i in $(seq 1 40); do
  if curl -fsS "$HEALTH_URL" >/dev/null 2>&1; then
    echo "[setup] Health check OK!"
    break
  fi
  if [[ "$i" -eq 40 ]]; then
    echo "Error: Container did not become healthy in time. Check: docker compose logs support-agent" >&2
    exit 1
  fi
  sleep 2
done

ADMIN_KEY="$(grep '^ADMIN_API_KEY=' "$ENV_FILE" | tail -n 1 | cut -d'=' -f2- | tr -d '\r')"

cat <<EOF

====================================================================
 Local MCP Support Agent (Docker Self-Hosted) is UP!
====================================================================
 Health URL    : ${HEALTH_URL}
 Admin Console : http://127.0.0.1:${HOST_PORT}/admin
 Admin API Key : ${ADMIN_KEY}
 Widget Script : <script src="http://127.0.0.1:${HOST_PORT}/widget.js" defer></script>

 Next steps:
 1. Seed initial Knowledge Base (local ONNX embeddings, \$0 offline):
      docker compose exec support-agent python scripts/ingest_kb.py
 2. Configure your LLM API key either in .env (LLM_API_KEY / OPENAI_API_KEY /
    GEMINI_API_KEY) or directly in the Admin Console -> Overview -> Secret Vault.
====================================================================
EOF
