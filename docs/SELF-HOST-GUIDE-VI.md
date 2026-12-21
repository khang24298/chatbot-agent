# Hướng dẫn Tự Triển Khai (Self-Host) với Docker — Local MCP Support Agent

Tài liệu này hướng dẫn cài đặt, cấu hình, vận hành và sao lưu **Local MCP Support Agent (Python + Docker)** trên VPS/máy chủ riêng mà không phụ thuộc Cloudflare.

## Yêu cầu hệ thống

- Docker Engine >= 24 và Docker Compose v2 (`docker compose version`)
- RAM khuyến nghị: tối thiểu **1 GB** (mặc định ONNX `intfloat/multilingual-e5-small` dùng ~250–400 MB RAM)
- Ổ cứng trống: tối thiểu **2 GB** cho Docker image (đã nhúng sẵn model ONNX ~120 MB) và dữ liệu SQLite `/data`

---

## 1. Triển khai nhanh trong 3 bước

### Bước 1: Chạy script khởi tạo tự động

```bash
chmod +x setup.sh
./setup.sh
```

Script `setup.sh` sẽ tự động:
1. Tạo `.env` từ `.env.example` (nếu chưa có).
2. Sinh ngẫu nhiên các khóa bảo mật mạnh (`ADMIN_API_KEY`, `SESSION_HMAC_SECRET`, `SECRETS_ENCRYPTION_KEY`, `HOT_DATA_WEBHOOK_SECRET`).
3. Build Docker image (tải sẵn model ONNX `intfloat/multilingual-e5-small` vào `/app/.cache/fastembed` để chạy offline $0) và chạy `docker compose up -d`.
4. Chờ `GET /api/health` trả về HTTP 200 và in URL Admin Console, Admin API Key và thẻ `<script>` nhúng Widget.

### Bước 2: Nạp Knowledge Base ban đầu (Local ONNX $0)

```bash
docker compose exec support-agent python scripts/ingest_kb.py
```

### Bước 3: Cấu hình LLM & Nhúng Widget

1. Mở Admin Console tại `http://<VPS_IP>:8000/admin` và đăng nhập bằng `ADMIN_API_KEY` trong `.env`.
2. Vào tab **Overview & Model Fallback** → thêm API key trong **Secret Vault** (mã hóa AES-256-GCM trong SQLite) và cấu hình tuyến model chính + dự phòng.
3. Nhúng Widget vào website của bạn (nhớ thêm domain vào `ALLOWED_ORIGINS` trong `.env`):
   ```html
   <script src="https://support.yourdomain.com/widget.js" defer></script>
   ```

---

## 2. Cấu hình Chi tiết

### 2.1. Cấu hình LLM (OpenAI-compatible / OpenAI / Gemini)

Chỉnh `.env` rồi chạy `docker compose up -d`:

```env
LLM_PROVIDER=openai-compatible
LLM_BASE_URL=https://api.openai.com/v1
LLM_API_KEY=sk-...
LLM_MODEL=gpt-4o-mini
LLM_WIRE_API=chat
```

- Hỗ trợ đầy đủ `openai-compatible` (Chat Completions `/v1/chat/completions` & Responses `/v1/responses`), `openai`, và `gemini` (`GEMINI_API_KEY`).
- Khóa lưu trong **Admin Console → Secret Vault** luôn được ưu tiên cao hơn biến môi trường `.env`.

### 2.2. Cảnh báo Email khi có đánh giá tiêu cực (Resend / SMTP)

Mặc định hệ thống gửi cảnh báo khi người dùng bấm đánh giá `down` (`ADMIN_NOTIFY_ON_RATING=down`, hoặc đổi thành `all`).

**Cách A — Resend API:**
```env
ADMIN_NOTIFY_EMAIL=support@yourdomain.com
RESEND_API_KEY=re_...
NOTIFY_FROM_EMAIL=Support Bot <bot@yourdomain.com>
```

**Cách B — SMTP riêng (fallback tự động khi không có Resend hoặc Resend lỗi):**
```env
ADMIN_NOTIFY_EMAIL=support@yourdomain.com
NOTIFY_FROM_EMAIL=Support Bot <bot@yourdomain.com>
SMTP_HOST=smtp.yourdomain.com
SMTP_PORT=587
SMTP_USER=bot@yourdomain.com
SMTP_PASS=your-smtp-password
SMTP_USE_TLS=true
```

### 2.3. Đồng bộ Knowledge Base tự động từ Google Drive

APScheduler tích hợp sẵn trong container sẽ tự động đồng bộ mỗi `CRON_INTERVAL_MINUTES` (mặc định 15 phút):

```env
GDRIVE_FOLDER_ID=1AbCdEfGhIjKlMnOpQrStUvWxYz
GDRIVE_SERVICE_ACCOUNT_EMAIL=kb-sync@your-project.iam.gserviceaccount.com
GDRIVE_PRIVATE_KEY_PEM="-----BEGIN PRIVATE KEY-----\n...\n-----END PRIVATE KEY-----\n"
```

(Hoặc dùng `GDRIVE_API_KEY` cho thư mục Google Drive chia sẻ công khai chỉ đọc.)

Có thể kích hoạt đồng bộ thủ công bất kỳ lúc nào trong Admin Console hoặc qua API:
```bash
curl -X POST http://127.0.0.1:8000/api/admin/kb/sync \
  -H "Authorization: Bearer $ADMIN_API_KEY"
```

### 2.4. Hot-Data v2 (Bảng giá, Khuyến mãi, Trạng thái Live & Webhook)

- Thêm nguồn dữ liệu sống (Google Sheets, CSV, XLSX, JSON, GitHub raw) trực tiếp trong Admin Console → tab **Knowledge Base** → **Hot-Data Sources**.
- Các nguồn dạng `link` được tự động làm mới theo lịch trình định kỳ.
- Các nguồn dạng `webhook` nhận push realtime tại `POST /api/hot-data/webhook/<source_id>`, xác thực bằng chữ ký HMAC-SHA256 từ `HOT_DATA_WEBHOOK_SECRET` (hỗ trợ `generic`, `google-apps-script`, `github-release`).

### 2.5. Scale nhiều replica với Redis (Tuỳ chọn)

Mặc định chỉ chạy 1 container (`KV_BACKEND=sqlite`). Khi cần scale nhiều instance dùng chung Rate Limit & Exact Cache:

1. Cập nhật `.env`:
   ```env
   KV_BACKEND=redis
   REDIS_URL=redis://redis:6379/0
   ```
2. Khởi chạy kèm profile `redis`:
   ```bash
   docker compose --profile redis up -d
   ```

---

## 3. Sao lưu & Khôi phục SQLite (`/data/support-agent.db`)

Toàn bộ dữ liệu (KB, vector embeddings, Secret Vault, lịch sử hội thoại, Hot-Data, KV cache) nằm trong một file duy nhất `./data/support-agent.db` (chế độ WAL).

### Sao lưu nóng (không cần tắt container)

```bash
docker compose exec support-agent python -c \
  "import sqlite3; src=sqlite3.connect('/data/support-agent.db'); dst=sqlite3.connect('/data/backup.db'); src.backup(dst); dst.close(); src.close()"
cp ./data/backup.db "./backup-$(date +%Y%m%d-%H%M%S).db"
```

### Khôi phục từ bản sao lưu

```bash
docker compose down
cp ./backup-YYYYMMDD-HHMMSS.db ./data/support-agent.db
rm -f ./data/support-agent.db-wal ./data/support-agent.db-shm
docker compose up -d
```

---

## 4. Đổi Model Embedding & Reindex

Khi đổi `EMBEDDING_PROVIDER` hoặc `EMBEDDING_MODEL` làm thay đổi số chiều vector (ví dụ từ `intfloat/multilingual-e5-small` 384-dim sang `intfloat/multilingual-e5-large` 1024-dim hoặc `text-embedding-3-small` 1536-dim), hệ thống sẽ chặn ghi lệch chiều và yêu cầu reindex toàn bộ KB.

### Đổi sang model Local ONNX khác (nhúng sẵn vào image)

1. Cập nhật `.env`:
   ```env
   EMBEDDING_PROVIDER=local
   EMBEDDING_MODEL=intfloat/multilingual-e5-large
   ```
2. Build lại image để pre-download model mới và khởi chạy lại:
   ```bash
   docker compose up -d --build
   ```
3. Chạy reindex:
   ```bash
   curl -X POST http://127.0.0.1:8000/api/admin/kb/reindex \
     -H "Authorization: Bearer $ADMIN_API_KEY"
   ```

### Đổi sang Embedding API (`openai-compatible` hoặc `gemini`)

1. Cập nhật `.env`:
   ```env
   EMBEDDING_PROVIDER=openai-compatible
   EMBEDDING_MODEL=text-embedding-3-small
   EMBEDDING_BASE_URL=https://api.openai.com/v1
   EMBEDDING_API_KEY=sk-...
   ```
2. Khởi chạy lại container (không cần build lại image) và reindex:
   ```bash
   docker compose up -d
   curl -X POST http://127.0.0.1:8000/api/admin/kb/reindex \
     -H "Authorization: Bearer $ADMIN_API_KEY"
   ```

---

## 5. Reverse Proxy (Nginx / Caddy)

Đặt Caddy hoặc Nginx phía trước cổng `127.0.0.1:8000` để cấp HTTPS tự động:

```caddyfile
support.yourdomain.com {
    reverse_proxy 127.0.0.1:8000
}
```
