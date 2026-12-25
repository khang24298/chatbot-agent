# Thiết kế: một agent trên nhiều kênh, ghi đè persona theo kênh, thêm Telegram và Messenger

- **Ngày:** 2026-12-25
- **Trạng thái:** giai đoạn 1 (kế thừa persona) đã xong, migration `0008`. Các giai đoạn sau theo [RELEASE-PLAN-SMB.md](RELEASE-PLAN-SMB.md)
- **Khác với thiết kế:** thay cho `agent_changed_at`, mỗi tin nhắn lưu `agent_id`; các cột `account_id`, `account_name` để giai đoạn 2; API trả `inherited` và `override`, không trả `effective`
- **Nền:** [CHANNELS.md](CHANNELS.md) (adapter, hàng đợi, worker, migration `0007`)

## 1. Các rule và hiện trạng

| Rule | Hiện trạng | Việc cần làm |
|---|---|---|
| R1. Mỗi kênh chỉ chạy 1 agent | Đã có: `channel_connections.agent_id` là một cột, không phải bảng nối | Bịt 2 lỗ hổng ở mục 2 |
| R2. Một agent chạy nhiều kênh | Đã có: nhiều kênh trỏ được tới cùng `agent_id`; agent đang dùng thì không xoá được | Không |
| R3. Kênh được ghi đè một phần persona, phần còn lại kế thừa | **Chưa có** | Mục 3 và 4 |
| Kênh Telegram, Messenger | **Chưa có**, mới có Zalo Bot | Mục 5 |

Trong tài liệu này, "kênh" là một **connection**: một tài khoản bot hoặc một Fanpage. Hai Fanpage là hai kênh, có thể dùng hai agent khác nhau.

## 2. R1: hai chỗ vẫn có thể lẫn persona

**a) Một tài khoản thật được khai báo hai lần.** Hiện có thể tạo hai kênh với cùng một token và gán hai agent. Database vẫn hợp lệ, nhưng kênh nào kết nối webhook sau sẽ giành hết tin.

- Adapter có thêm `identify(ctx) -> AccountInfo(id, name)`: Telegram dùng `getMe`, Messenger dùng `GET /me` với Page token.
- Khi bấm "Kết nối webhook": gọi `identify` **trước**, lưu `account_id`, rồi mới đăng ký webhook. Trùng thì từ chối: "Tài khoản này đang được kênh X dùng".
- Database chặn bằng `UNIQUE (adapter, account_id)`. Đổi token thì xoá `account_id` và trạng thái đã kết nối, phải kết nối lại.

**b) Đổi agent khi khách đang chat.** Agent mới nhận lịch sử 24 giờ, trong đó có câu trả lời của agent cũ, nên dễ bắt chước giọng và thông tin cũ.

- Lưu `agent_changed_at` khi `agent_id` thay đổi. Lịch sử đưa vào model chỉ lấy từ `max(now - 24h, agent_changed_at)`, áp dụng cho cả website.
- Admin vẫn thấy đủ hội thoại. Thông tin đã biết về khách (lead state) vẫn giữ.
- Mỗi tin chỉ đọc cấu hình kênh một lần khi bắt đầu xử lý, nên không có câu trả lời nửa agent cũ, nửa agent mới.

## 3. R3: mô hình kế thừa

```
Agent (gốc)                       Kênh (chỉ lưu phần khác)
  persona / instructions     +      persona_override_json
  knowledge base, tools             { "viRegister": { "userPronoun": "bạn" } }
  sự thật sản phẩm, guardrail                    |
            \____________________________________/
                             v
                  persona hiệu lực của kênh
```

Kênh chỉ lưu trường đã ghi đè. Sửa agent gốc thì mọi kênh nhận ngay, trừ trường kênh đã ghi đè. Bấm "Về mặc định" là xoá trường đó khỏi JSON.

### Được và không được ghi đè

| Ghi đè được | Khoá theo agent | Lý do khoá |
|---|---|---|
| Xưng hô (`botPronoun`, `userPronoun`) | Knowledge base | Đúng rule: tránh lẫn KB |
| Độ ấm áp, emoji | Tools, luật chuyển người phụ trách | Là khả năng, không phải giọng điệu |
| Số dòng tối đa mỗi đoạn | Guardrail | An toàn phải giống nhau ở mọi kênh |
| Phong cách chốt (`closingStyle`) | Bảng sản phẩm, giá | Hai kênh báo hai giá là lỗi nặng |
| Thông tin liên hệ và liên hệ ưu tiên | Tên thương hiệu, bối cảnh | Khác thương hiệu thì tạo agent khác |
| Lời chào, ghi chú cách viết (tối đa 1.000 ký tự) | Chế độ `cost-saver` / `sales-pro`, instructions | |
| Cụm từ cấm: chỉ **thêm**, không bớt | Hội thoại mẫu | Xem rủi ro ở mục 7 |

Model `ChannelPersonaOverride` dùng Pydantic với `extra="forbid"`: gửi `knowledgeBaseIds` hay `strictGuardrails` sẽ bị trả 400, không bị bỏ qua âm thầm.

### Ghi đè được áp dụng ở đâu

Repo có ba kiểu prompt, và chỉ một kiểu dùng persona có cấu trúc:

| Agent của kênh | Cách áp dụng |
|---|---|
| Bot mặc định, `sales-pro` | Trộn vào `AgentPersonaConfig` trước khi dựng prompt, nên prompt không có hai chỉ dẫn trái nhau |
| Bot mặc định, `cost-saver` | Prompt hiện **bỏ qua hoàn toàn** persona, nên phải nối thêm khối "Điều chỉnh cho kênh này" |
| Agent tự tạo (instructions tự do) | Nối cùng khối đó, đặt sau instructions và trước "Quy tắc của hệ thống" |

Khối này ghi rõ: ưu tiên hơn phần trên về xưng hô và cách viết, không vượt quy tắc hệ thống. `reply_notes` của adapter hiện chỉ tới được agent tự tạo; sẽ đưa vào đây để bot mặc định cũng nhận được.

## 4. Thay đổi trong code

### Một điểm phân giải duy nhất

```python
@dataclass(frozen=True, slots=True)
class ResolvedBot:
    profile: AgentProfile | None      # None = bot mặc định
    principal: Principal              # KB được đọc, chỉ lấy từ agent
    persona: AgentPersonaConfig       # đã trộn; version tính lại từ nội dung đã trộn
    channel_notes: str                # khối nối thêm, có thể rỗng

async def resolve_bot(db, connection, *, session_id, reply_notes="") -> ResolvedBot
```

Worker và `/api/chat` đều gọi hàm này thay cho `resolve_agent`. `SupportAgentInput` nhận thêm `persona` và `channel_notes`. Agent loop vẫn không biết tên kênh nào (giữ D-06).

### Những chỗ dễ sót

1. **Cache câu trả lời.** `resolve_answer_cache_version` tự đọc persona gốc. Nếu không sửa, câu trả lời cache của website (gọi "anh/chị", số Zalo gốc) sẽ được gửi nguyên cho khách Messenger. Hàm này phải nhận version của persona **hiệu lực** cộng `channel_notes`. Kênh không ghi đè gì và không có ghi chú vẫn dùng chung cache như cũ.
2. **Xoá cache khi khách chấm "không hữu ích"** (`purge_caches_on_negative_feedback`) phải dùng cùng version đó, nếu không sẽ xoá hụt.
3. **Khoá prompt cache** của nhà cung cấp phải tính cả `channel_notes`.
4. **Câu viết cứng.** `_NOTICES` trong `worker.py`, `build_fallback_answer` và `build_budget_degraded_answer` ghi cứng cách xưng hô và số Zalo. Chuyển sang lấy từ persona hiệu lực.
5. **Thẻ liên hệ** đang cố định tiếng Việt là Zalo, tiếng Anh là Telegram. Thêm `primaryContact` (`zalo`, `telegram`, `email`); để trống thì giữ như cũ. Tiêu đề thẻ có chữ "qua Zalo" cũng phải đổi theo.
6. **Verifier** nhận persona hiệu lực, để số liên hệ riêng của kênh không bị coi là bịa.

### Migration `0008_channel_persona.sql`

```sql
ALTER TABLE channel_connections ADD COLUMN persona_override_json TEXT NOT NULL DEFAULT '{}';
ALTER TABLE channel_connections ADD COLUMN agent_changed_at TEXT;
ALTER TABLE channel_connections ADD COLUMN account_id TEXT;
ALTER TABLE channel_connections ADD COLUMN account_name TEXT;
CREATE UNIQUE INDEX idx_channel_connections_account
  ON channel_connections(adapter, account_id) WHERE account_id IS NOT NULL;
```

Kênh cũ có `{}` nên trả lời y như trước. Các cột cho quảng cáo và người thật nằm ở migration riêng của giai đoạn 3 và 4.

### API và giao diện

- `GET /api/admin/channels/{id}/persona` trả `base`, `override`, `effective`. `PUT` lưu phần ghi đè, cần quyền `persona:write`, có ghi audit.
- Là endpoint riêng vì hai lý do: ô chọn nhanh "Bot trả lời" gửi `PUT` cả kênh nên có thể xoá mất phần ghi đè; và role `editor` được sửa persona nhưng không có `channels:write` (quyền này giữ token).
- Tab **Bots & Channels**: mỗi kênh có nút "Giọng điệu riêng". Từng trường hiện giá trị kế thừa làm chữ mờ, nhãn "Kế thừa" hoặc "Riêng", nút "Về mặc định". Ô chọn agent hiện các kênh khác cũng đang dùng agent đó.
- Đổi agent của kênh thì giữ phần ghi đè (nó mô tả kênh), nhưng hỏi lại và liệt kê các trường đang ghi đè.

## 5. Hai adapter mới

| | Telegram | Messenger |
|---|---|---|
| Thông tin cần nhập | Bot token | Page access token, App ID, App Secret |
| Xác thực webhook | Header `X-Telegram-Bot-Api-Secret-Token` | `X-Hub-Signature-256`: HMAC-SHA256 của body thô với App Secret |
| Kết nối tự động | `getMe`, rồi `setWebhook` với `allowed_updates=["message"]` | `GET /me`, `POST /{app}/subscriptions`, `POST /{page}/subscribed_apps` |
| ID chống trùng | `update_id` (`message_id` chỉ duy nhất trong một chat) | `mid` |
| Độ dài tin | 4.096 | Dưới 2.000, đặt 1.900 |
| Ảnh | `file_id` → `getFile` → tải; URL chứa token nên không được lọt vào lỗi | URL trong tin |
| Tên khách | Có trong tin | Gọi User Profile API, cần Meta duyệt quyền; không có thì để trống |
| Giới hạn chính | Khách phải nhắn trước | Trả lời trong 24 giờ; webhook phải trả 200 trong 5 giây |
| Cần duyệt | Không | **App Review** để có Advanced Access `pages_messaging` |

Phần khung cần mở rộng, đều có giá trị mặc định nên Zalo không phải sửa: `identify()`, `fetch_display_name()`, `ChannelSendError.retry_after`, và sự kiện "bắt đầu chat" (Telegram `/start`, Messenger Get Started). Sự kiện này gửi lời chào của kênh, không gọi model.

### Messenger: nhiều Fanpage dùng chung một Meta app

Meta chỉ cho một callback URL mỗi app, còn webhook của ta là mỗi kênh một địa chỉ. Kết nối Fanpage thứ hai sẽ làm Fanpage đầu mất tin. Tạo app riêng cho từng Fanpage thì mỗi app phải xin duyệt riêng.

Giải pháp: địa chỉ theo app, `/api/channels/app/{app_id}/webhook`. Hệ thống kiểm chữ ký bằng App Secret của app, rồi dùng `entry[].id` (Page ID) để tìm kênh qua `account_id`. Page chưa khai báo hoặc đang tắt thì bỏ qua và vẫn trả 200, vì lỗi kéo dài khiến Meta ngắt webhook. R1 vẫn đúng: mỗi Page ID thuộc đúng một kênh, một agent.

## 6. Cho bán hàng và quảng cáo

**Nguồn khách.** Lưu nguồn của lần đầu và lần gần nhất: `ref`, `ad_id`, tiêu đề quảng cáo.

- Messenger: đối tượng `referral` từ quảng cáo Click-to-Messenger hoặc link `m.me?ref=`.
- Telegram: `t.me/<bot>?start=<mã>`, tối đa 64 ký tự `A-Z a-z 0-9 _ -`.
- Hiện trong Conversations (có bộ lọc) và trong email báo lead. Tiêu đề quảng cáo được đưa cho agent dưới dạng dữ liệu, không phải chỉ dẫn, để bot biết khách đang hỏi món nào.

**Người thật vào trả lời.** Nhân viên trả lời trong hộp thư Fanpage mà bot vẫn trả lời thì khách thấy hai giọng: đây cũng là xung đột persona.

- Nhận `message_echoes`. Echo có `app_id` khác app của ta là do người gửi: lưu vào hội thoại và tạm dừng bot ở chat đó 12 giờ.
- Kiểm tra lại ngay trước khi gửi, vì nhân viên có thể trả lời lúc model đang viết.
- Conversations có nút "Tạm dừng bot" và "Bật lại", dùng được cho mọi kênh.

## 7. Rủi ro

| Rủi ro | Xử lý |
|---|---|
| Hội thoại mẫu và Golden Q&A viết "anh/chị", kênh lại gọi "bạn": model có thể theo mẫu | Prompt ghi rõ mẫu chỉ tham khảo nội dung. Đo bằng `evals/sales-behavior`; nếu vẫn lẫn mới cho ghi đè hội thoại mẫu |
| **Agent tự tạo không có bộ máy bán hàng** (điều phối lượt, nhớ lead, Golden Q&A, chuốt giọng): code chỉ chạy các phần này cho bot mặc định | Kênh bán hàng dùng **bot mặc định**. Muốn nhiều agent bán hàng khác thương hiệu thì cần giai đoạn 5 |
| Quảng cáo kéo nhiều khách, dùng hết `DAILY_TOKEN_BUDGET` chung và làm website ngừng trả lời bằng AI | Thêm hạn mức theo kênh ở giai đoạn 3 |
| Chỉ xử lý 5 chat cùng lúc, trong khi chính sách Meta yêu cầu bot phản hồi trong 30 giây | Cho cấu hình `MAX_CONCURRENT_CHATS`, đo thời gian chờ trước khi chạy quảng cáo |
| Khách gửi 3 tin ngắn liền nhau, bot trả lời 3 lần | Chờ 2–3 giây rồi gộp tin, ở giai đoạn 5 |
| App Review của Meta bị chậm hoặc từ chối | Nộp sớm; Telegram không phụ thuộc. Trước khi duyệt chỉ thử được với người có vai trò trong app |

## 8. Lộ trình

Mỗi giai đoạn dùng được ngay và không phụ thuộc giai đoạn sau.

| # | Nội dung | Xong khi |
|---|---|---|
| 1 | **Kế thừa persona**: migration, `resolve_bot`, cache, câu viết cứng, API, giao diện; `agent_changed_at` | Hai kênh cùng agent xưng hô khác nhau, cùng KB; sửa agent gốc thì cả hai đổi theo; câu cache không lẫn giữa hai kênh; kênh `{}` cho prompt giống từng byte như hiện tại (trừ `reply_notes`) |
| 2 | **Telegram** và `identify` chống trùng tài khoản | Bot thật trả lời chữ và ảnh; nhập trùng token bị từ chối; token không xuất hiện trong log hay lỗi |
| 3 | **Messenger**, nhiều Fanpage một app, nguồn quảng cáo, hạn mức token theo kênh | Hai Fanpage cùng app, hai agent, không lẫn tin; chữ ký sai bị từ chối; hội thoại hiện đúng `ad_id` |
| 4 | **Người thật vào trả lời** | Nhân viên trả lời thì bot im ở chat đó, chat khác vẫn chạy |
| 5 | Tuỳ chọn: bộ máy bán hàng cho agent tự tạo; gộp tin nhắn liền nhau | Quyết định sau khi có số liệu thật |

Trong lúc làm giai đoạn 1 và 2 nên tạo Meta app và nộp App Review.

### Test bắt buộc

- Gửi `knowledgeBaseIds`, `strictGuardrails`, `productFactsVi` trong phần ghi đè: trả 400.
- Cùng một câu hỏi đầu tiên trên website và trên kênh có ghi đè: không dùng chung cache.
- Đổi agent giữa cuộc chat: prompt lượt sau không chứa câu trả lời của agent cũ.
- Ô chọn nhanh agent không làm mất phần ghi đè.
- Thông báo quá giới hạn và câu dự phòng dùng đúng xưng hô và liên hệ của kênh.

## 9. Cần kiểm tra trên tài khoản thật

- `referral` có nằm trong tin nhắn đầu tiên và postback của Messenger hay không (mới đọc tài liệu của sự kiện `messaging_referrals`).
- Trả lời tự động có sẵn của Fanpage có tạo echo giống người thật hay không. Nếu có, bot sẽ bị dừng nhầm.
- `getMe` của Zalo Bot trả trường ID nào. Chưa rõ thì Zalo chưa được chống trùng tài khoản.

## Nguồn

- Telegram: [Bot API](https://core.telegram.org/bots/api), [Deep linking](https://core.telegram.org/bots/features)
- Meta: [Webhooks](https://developers.facebook.com/documentation/business-messaging/messenger-platform/webhooks.md), [App subscriptions](https://developers.facebook.com/docs/graph-api/reference/app/subscriptions), [Page subscribed_apps](https://developers.facebook.com/docs/graph-api/reference/page/subscribed_apps/), [Send API](https://developers.facebook.com/docs/messenger-platform/reference/send-api), [Chính sách](https://developers.facebook.com/documentation/business-messaging/messenger-platform/policy.md), [message_echoes](https://developers.facebook.com/documentation/business-messaging/messenger-platform/reference/webhook-events/message-echoes), [messaging_referrals](https://developers.facebook.com/documentation/business-messaging/messenger-platform/reference/webhook-events/messaging_referrals), [User Profile API](https://developers.facebook.com/documentation/business-messaging/messenger-platform/identity/user-profile.md)
