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
2. Vào tab **Model Fallback** → thêm API key trong **Secret Vault** (mã hóa AES-256-GCM trong SQLite) và cấu hình tuyến model chính + dự phòng.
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

**Dùng gói ChatGPT (`openai-codex`, model `gpt-6-luna`):** không cần API key.

1. Vào `/admin` → **Model Fallback** → **Connect via Device Code**, mở link và nhập mã.
2. Bấm **+ OpenAI Codex (gpt-6-luna)** để thêm route, rồi lưu.
3. Giữ thêm ít nhất một route của nhà cung cấp khác: khi tài khoản ChatGPT bị đăng xuất hoặc hết hạn mức, route đó sẽ trả lời thay.

Token được mã hoá trong SQLite và tự gia hạn. Đổi `SECRETS_ENCRYPTION_KEY` thì phải kết nối lại.

**Mức suy luận (reasoning):** chọn cho từng route trong `/admin`, hoặc đặt `LLM_REASONING_EFFORT` (mặc định `auto`). Mức càng cao càng chậm và tốn hơn. Nhà cung cấp từ chối thiết lập này thì hệ thống tự gọi lại không kèm nó.

**Tìm kiếm web:** thêm `TAVILY_API_KEY` vào `.env` hoặc Secret Vault để bot có công cụ `web_search` (tối đa 2 lần mỗi tin nhắn). Không có key thì bot không có công cụ này. Câu trả lời có tra web không được lưu cache.

**Khi một phần bị lỗi:**

| Phần bị lỗi | Khách nhận được |
|---|---|
| ChatGPT bị đăng xuất, hoặc một nhà cung cấp chết | Route kế tiếp trả lời |
| Tavily chết | Câu trả lời không tra web; lỗi 2 lần liền thì ngừng tra 1 phút |
| Decision model chết | Bộ luật có sẵn; lỗi 3 lần liền thì bỏ qua model 1 phút |
| DNS của một `baseUrl` bị chậm | Cấu hình route đã kiểm tra gần nhất vẫn dùng tiếp, không làm đứng các cuộc chat khác |

Nếu mọi route đều chết thì không còn model nào để trả lời, nên hãy cấu hình ít nhất hai nhà cung cấp.

### 2.2. Cảnh báo cho chủ shop (Resend / SMTP / Webhook)

> **Đặt `ADMIN_NOTIFY_EMAIL` trước tiên.** Để trống thì không có email nào được gửi. Dùng webhook (`NOTIFY_WEBHOOK_URL`) thì không cần. Khi chưa gửi được cảnh báo, `/admin` hiện dòng nhắc màu vàng.
>
> **Nâng cấp từ bản cũ:** mở `.env` kiểm tra. Nếu vẫn là `contacts@vietclans.org` (giá trị mẫu cũ) thì đổi sang email của bạn, vì cảnh báo có kèm tin nhắn của khách.

| Chuyện xảy ra | Gắn cờ trong Conversations | Gửi cảnh báo |
|---|---|---|
| Khách bấm 👎 trên website | Có | Có |
| Khách bấm 👍 trên website | Không | Chỉ khi đặt `ADMIN_NOTIFY_ON_RATING=all` |
| Bot gửi phiếu liên hệ: khách đòi gặp người, phàn nàn, muốn mua, để lại số điện thoại | Không | Có, tối đa 1 lần mỗi giờ cho một cuộc chat và một loại phiếu; có số điện thoại thì luôn gửi |
| Tin mà bot không trả lời hoặc không gửi được, ở website lẫn kênh chat | Có | Chỉ khi tin có số điện thoại |
| Bot nói chưa có thông tin, hoặc khách bực nhưng không đòi gặp người | Không | Không |

Trong mọi trường hợp bot vẫn tiếp tục trả lời. Muốn tự trả lời khách, bạn phải liên hệ ngoài `/admin`.

**Cách A — Resend API:**
```env
ADMIN_NOTIFY_EMAIL=support@yourdomain.com
RESEND_API_KEY=re_...
NOTIFY_FROM_EMAIL=Support Bot <bot@yourdomain.com>
```

**Cách B — SMTP riêng (dùng khi không đặt `RESEND_API_KEY`):**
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
- **Giới hạn:** mỗi nguồn giữ tối đa 200 dòng và 12.000 ký tự (mặc định 80 dòng, 4.000 ký tự). **Phần vượt quá bị cắt và bot không biết là có.** Bảng 500 sản phẩm để mặc định chỉ còn khoảng 67 dòng. Shop nhiều hàng nên chia thành nhiều nguồn nhỏ theo nhóm hàng và xem lại bằng nút Preview.
- Bot lọc trong bảng theo đúng dấu tiếng Việt. Không khớp thì bot nhận cả bảng đã cắt.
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

### 2.6. Chế độ `sales-pro` vs `cost-saver`, Persona Studio, Decision Router & Dạy Bot

Mặc định hệ thống chạy ở chế độ **`cost-saver`** để tương thích ngược và tối ưu chi phí (dùng bộ phân loại `heuristic` 0đ/0ms). Bạn có thể bật **`sales-pro`** bất cứ lúc nào trong `/admin` mà không cần restart container:

- **Persona Studio (tab Persona & Sales):** Tùy chỉnh chế độ (`cost-saver` / `sales-pro`), tên thương hiệu (`brandName`), kiểu xưng hô tiếng Việt (`viRegister`), kịch bản bán hàng (`salesPlaybook`), thông tin liên hệ chuyển nhân viên (`contacts`), hội thoại mẫu (`goldenDialogues`) và quy tắc chặn (`strictGuardrails`) qua UI hoặc `GET/PUT /api/admin/persona`.
- **Decision Router (`heuristic` / `typesafe-jev`):** Cấu hình tại tab **Model Fallback** kèm công cụ **Live Test** (`POST /api/admin/decision-router/test`). Mặc định dùng `heuristic` (0đ/0ms). Để dùng `typesafe-jev` (`jev-1.16.0` qua TypeSafe API hoặc `typesafe/jev-1.16` qua OpenRouter, timeout cứng 650ms tự động fail-open về `heuristic`), thêm vào `.env` (hoặc lưu trong Secret Vault):
  ```env
  TYPESAFE_API_KEY=
  OPENROUTER_API_KEY=
  ```
  Ở chế độ `sales-pro`, `typesafe-jev` còn gợi ý giọng điệu, mức suy luận (cho route để `auto`) và có nên tra web hay không. Model `workers-ai-clef` của bản Cloudflare không có ở đây.
  Kết hợp gắn nhãn `tier` (`fast` / `closer` / `any`) cho từng route model để tự động nâng cấp model mạnh khi gặp câu hỏi chốt đơn hoặc phản đối giá.
- **Golden Q&A ("Dạy Bot"):** Trong tab **Conversations**, bấm **"Dạy Bot / Lưu câu mẫu"** ở bất kỳ tin nhắn nào để lưu làm câu trả lời chuẩn, hoặc quản lý trong tab **Persona & Sales** (`GET/POST/PUT/DELETE /api/admin/golden-qa`). Dữ liệu lưu trong bảng `golden_qa` và vector namespace `golden_qa` (tự động bỏ qua truy vấn vector khi chưa có mẫu).
- **Lead Memory & Owner Lead Alerts:** Hệ thống tự động trích xuất nhu cầu, ngân sách và giai đoạn mua (`lead_state_json`, `sales_stage`) và lưu cùng mỗi lượt chat, trước khi trả lời xong; cảnh báo cho chủ shop được gửi sau đó. **Handoff Guard** tự động tạo phiếu bàn giao khi bot xác nhận đã chuyển nhân viên hoặc khách để lại SĐT / tín hiệu `ready_to_buy`, đồng thời gửi cảnh báo Lead cho chủ shop qua Resend/SMTP/Webhook (chống gửi trùng trong 1 giờ qua KV; luôn gửi ngay khi khách để lại SĐT).
- **Streaming SSE (`POST /api/chat?stream=1`):** Hỗ trợ trả lời theo luồng `text/event-stream` (`event: status` → `event: delta` → `event: done`) giúp giảm độ trễ cảm nhận trên `widget.js` mới (đã tích hợp link bấm được); `POST /api/chat` không có `stream=1` vẫn trả JSON chuẩn như cũ.

---

### 2.7. Phân quyền quản trị & tài liệu nội bộ

**Vai trò.** `ADMIN_API_KEY` trong `.env` vẫn là `owner`, dùng để cài lần đầu và khôi phục. Vào `/admin` → tab **Access** để tạo key riêng cho từng người. Key chỉ hiện **một lần** khi tạo; database chỉ lưu mã băm. Thu hồi (Revoke) có hiệu lực ngay.

| Vai trò | Được làm |
|---|---|
| `owner` | Tất cả, gồm cấu hình model, kho API key, tạo/thu hồi key admin, xem nhật ký |
| `editor` | Tài liệu, bot riêng (xem kênh, không sửa kênh), đồng bộ Drive, Hot-Data, persona, Golden QA, decision router; chỉ xem cấu hình model. Không xem hội thoại |
| `agent` | Xem và cập nhật hội thoại (có số điện thoại khách); chỉ đọc Golden QA |
| `auditor` | Chỉ xem: nhật ký, số liệu, quota. Không xem hội thoại |

Nhật ký ghi lại mọi thao tác ghi (kể cả bị từ chối do thiếu quyền) và mỗi lần mở chi tiết một hội thoại, lưu 180 ngày. Nhật ký không chứa key hay nội dung tin nhắn. Nên phát key riêng cho từng người, vì mọi thao tác bằng `ADMIN_API_KEY` đều hiện chung một tên.

**Kho tài liệu.** Mỗi tài liệu nằm trong một kho (API: `accessPolicy` là mã của kho). Có sẵn **Kho chung** (`public`) và **Chỉ nội bộ** (`internal`); bạn tạo thêm kho trong tab **Knowledge Base Docs**.

- Bot mặc định chỉ đọc **Kho chung**. Kho khác chỉ bot được gán kho đó mới đọc (mục 2.8).
- Kho **Chỉ nội bộ** không bot nào đọc: tài liệu chỉ được lưu lại.
- Tài liệu mới mặc định vào **Kho chung**, kể cả file mới từ Google Drive hoặc nằm ngay trong thư mục `kb/`. File trong `kb/<tên>/` vào kho `<tên>`. Đừng bỏ file nhạy cảm vào thư mục Drive đang đồng bộ: nó công khai cho đến khi bạn đổi quyền.
- Đồng bộ lại, reindex hay nạp lại giữ nguyên quyền đã chọn.
- Golden QA và Hot-Data luôn công khai, đừng đưa thông tin nội bộ vào đó.
- Đổi một tài liệu sang nội bộ không xoá được những câu bot đã trả lời trước đó trong các hội thoại cũ.

---

### 2.8. Bot riêng & kênh chat (Zalo)

Tab **Bots & Channels** quản lý bot nào trả lời trên kênh nào.

**Tạo bot riêng**

1. Bấm **+ Bot mới**, chọn mẫu **Hỗ trợ kỹ thuật Local MCP** hoặc tự viết hướng dẫn.
2. Chọn kho tài liệu bot được đọc. Có thể tạo kho mới ngay tại đó, rồi bấm **Mở kho** để thêm tài liệu hoặc chép từ kho khác (bản chép độc lập với bản gốc).
3. Chọn công cụ và khi nào được chuyển cho người phụ trách, rồi lưu.

Mẫu hỗ trợ kỹ thuật dùng kho `support`, được tạo khi chạy `scripts/ingest_kb.py`. Bot riêng không dùng Golden QA, cách xưng hô và bộ nhớ khách hàng của bot mặc định.

Mỗi bot chỉ đọc được kho đã chọn cho nó. Riêng **Hot-Data dùng chung**: bot nào bật công cụ Hot-Data đều thấy mọi nguồn, nên đừng để dữ liệu riêng của một bot ở đó. Công cụ **Tra cứu web** cần thêm `TAVILY_API_KEY`. Codex và mức reasoning cấu hình ở tab **Model Fallback** và áp dụng cho mọi bot.

**Kết nối Zalo Bot**

1. Trong Zalo, mở **Zalo Bot Manager**, tạo bot và sao chép token.
2. Bấm **+ Thêm kênh**, dán token, chọn bot trả lời, rồi lưu. Token được mã hóa bằng `SECRETS_ENCRYPTION_KEY` và không hiện lại.
3. Bấm **Kết nối webhook** và nhập địa chỉ public. Phải là `https://`, vì Zalo gọi vào `/api/channels/...` trên địa chỉ đó.
4. Nhắn thử cho bot.

Muốn đổi bot trả lời trên website, chọn bot ở dòng **Website**.

**Giọng điệu riêng cho từng kênh**

Một bot có thể trả lời nhiều kênh mà mỗi kênh xưng hô khác nhau, ví dụ gọi "anh/chị" trên website và "bạn" trên Zalo.

1. Ở dòng của kênh, bấm **Giọng điệu riêng**.
2. Chỉ điền ô cần khác. Ô để trống thì theo bot, và tự đổi theo khi bạn sửa bot. Bấm **Về mặc định** để bỏ một ô.
3. Bấm **Lưu giọng điệu**.

Chỉnh được: xưng hô, độ thân mật, emoji, độ dài đoạn, cách chốt, cụm từ cấm thêm, thông tin liên hệ, ghi chú cách viết. Tài liệu, công cụ, giá và quy tắc luôn theo bot. Khi đổi bot của một kênh, giọng điệu riêng được giữ lại, còn bot mới không thấy câu trả lời của bot cũ.

Khung chat website còn ghi cố định thông tin liên hệ của Local MCP ở chân khung, ở thẻ hiện sau khi khách bấm 👎 và khi khung chat gặp lỗi hoặc quá giới hạn. Các chỗ này chưa đổi theo giọng điệu riêng.

**Xem hội thoại.** Tab **Conversations** có bộ lọc kênh, ô tìm tên khách (không cần gõ dấu), và hiện tên khách do kênh cung cấp. Tin mới sẽ mở lại hội thoại đã xử lý. Tin bot chưa trả lời được thì được gắn cờ.

**Lưu ý:** chưa trả lời khách trực tiếp từ `/admin` được, và hội thoại cũ không tự xóa. Đổi `SECRETS_ENCRYPTION_KEY` thì phải nhập lại token của từng kênh. Viết adapter cho kênh khác: xem [CHANNELS.md](CHANNELS.md).

---

## 3. Nâng cấp từ phiên bản cũ

Khi nâng cấp một hệ thống Docker đã có sẵn `/data/support-agent.db`:

1. **Sao lưu SQLite** trước khi nâng cấp (xem Mục 4 bên dưới).
2. **Cập nhật mã nguồn và build lại container:**
   ```bash
   docker compose up -d --build
   ```
   Khi khởi động, ứng dụng **tự chạy mọi migration mới** trong `migrations/`. Riêng `0005_sales_quality.sql` cần làm thêm bước 3 (nó thêm cột `title_folded`/`content_folded` vào `kb_chunks`, dựng lại chỉ mục `kb_chunks_fts`, thêm cột `lead_state_json`/`sales_stage`/`decision_json`/`tier_used`/`est_cost_usd` và tạo bảng `golden_qa`).
3. **Điền `title_folded` và `content_folded` cho dữ liệu KB cũ** để kích hoạt tìm kiếm FTS5 tiếng Việt không dấu (chọn 1 trong 2 cách):
   ```bash
   # Cách A: Nạp lại toàn bộ file Markdown trong kb/
   docker compose exec support-agent python scripts/ingest_kb.py

   # Cách B: Reindex trực tiếp toàn bộ chunk hiện có trong SQLite qua Admin API
   curl -X POST http://127.0.0.1:8000/api/admin/kb/reindex \
     -H "Authorization: Bearer $ADMIN_API_KEY"
   ```

Migration `0006` (quyền tài liệu, key quản trị, nhật ký) và `0007` (kênh chat, bot riêng, kho tài liệu) không cần làm gì thêm. Hội thoại cũ được ghi là kênh **Website**, tài liệu cũ giữ nguyên kho. Chạy lại `ingest_kb.py` (Cách A) nếu muốn có kho `support` cho bot hỗ trợ kỹ thuật.

---

## 4. Sao lưu & Khôi phục SQLite (`/data/support-agent.db`)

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

## 5. Đổi Model Embedding & Reindex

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

## 6. Reverse Proxy (Nginx / Caddy / Cloudflare Tunnel) và `TRUSTED_PROXIES`

> **Bắt buộc:** nếu app chạy sau proxy hoặc tunnel, phải đặt `TRUSTED_PROXIES` trong `.env`. Nếu để trống, mọi khách bị tính là **một** IP và dùng chung một giới hạn (mặc định 15 tin/10 phút), nên khách thật sẽ bị chặn với lỗi 429.

App giới hạn số tin theo IP của khách. Header `X-Forwarded-For`, `CF-Connecting-IP` và `X-Real-IP` chỉ được dùng khi kết nối đến từ IP hoặc dải mạng có trong `TRUSTED_PROXIES`. Các trường hợp khác app dùng IP của kết nối, để không ai giả IP nhằm vượt giới hạn.

| Cách chạy | `TRUSTED_PROXIES` |
|---|---|
| Mở thẳng cổng 8000, không có proxy | Để trống |
| Nginx/Caddy chạy trên máy chủ, app chạy trong Docker | Dải mạng Docker của app |
| `cloudflared` hoặc proxy chạy cùng mạng Docker với app | Dải mạng Docker của app |

### Bước 1: Tìm dải mạng Docker của app

```bash
NET=$(docker inspect -f '{{range $name, $_ := .NetworkSettings.Networks}}{{$name}}{{end}}' local-mcp-support-agent)
docker network inspect "$NET" -f '{{range .IPAM.Config}}{{.Subnet}}{{end}}'
# Ví dụ: 172.18.0.0/16
```

### Bước 2: Sửa `.env`

```env
# Thay bằng dải mạng tìm được ở Bước 1. Nhiều giá trị thì cách nhau bằng dấu phẩy.
TRUSTED_PROXIES=172.18.0.0/16
# Chỉ mở cổng cho chính máy chủ này, để không ai đi vòng qua proxy.
HOST_PORT=127.0.0.1:8000
# Giữ các domain đang có và thêm domain của app.
ALLOWED_ORIGINS=https://yourdomain.com,https://support.yourdomain.com
```

Áp dụng bằng `docker compose up -d`. Sau khi đổi `HOST_PORT` sang dạng này, đừng chạy lại `setup.sh`, vì script chỉ hiểu `HOST_PORT` là một số cổng.

### Bước 3: Cấu hình proxy

**Caddy** (tự thêm `X-Forwarded-For`):

```caddyfile
support.yourdomain.com {
    reverse_proxy 127.0.0.1:8000
}
```

**Nginx** (phải có dòng `X-Forwarded-For`; tắt buffering để streaming hoạt động):

```nginx
server {
    listen 443 ssl;
    server_name support.yourdomain.com;
    # ssl_certificate ...; ssl_certificate_key ...;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_buffering off;
    }
}
```

**Cloudflare Tunnel** chạy cùng Docker Compose. Tạo file `docker-compose.override.yml`:

```yaml
services:
  cloudflared:
    image: cloudflare/cloudflared:latest
    restart: unless-stopped
    command: tunnel --no-autoupdate run --token ${CLOUDFLARE_TUNNEL_TOKEN}
    depends_on:
      - support-agent
```

Thêm `CLOUDFLARE_TUNNEL_TOKEN=...` vào `.env`. Trong trang quản trị Cloudflare, trỏ hostname của tunnel tới `http://support-agent:8000`.

**Cloudflare (đám mây cam) đứng trước Nginx:** thêm cả [các dải IP của Cloudflare](https://www.cloudflare.com/ips/) vào `TRUSTED_PROXIES`. Nếu thiếu, app sẽ tính theo IP của máy chủ Cloudflare thay vì IP của khách.

### Bước 4: Kiểm tra

Gửi một tin nhắn qua widget rồi xem log:

```bash
docker compose logs support-agent | grep TRUSTED_PROXIES
```

Không có dòng nào là đúng. Nếu có cảnh báo `ignoring forwarded-IP headers from <IP>` và `<IP>` là proxy của bạn, hãy thêm IP đó vào `TRUSTED_PROXIES`.

### Không nên làm

- Đặt `TRUSTED_PROXIES=0.0.0.0/0` hoặc biến `FORWARDED_ALLOW_IPS=*` của uvicorn. Cả hai cho phép khách giả IP để vượt giới hạn.
- Đặt `TRUSTED_PROXIES` mà vẫn mở cổng 8000 ra internet. Trên một số cấu hình Docker, kết nối từ ngoài cũng mang IP của mạng Docker và sẽ được tin nhầm.
