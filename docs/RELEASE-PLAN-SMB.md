# Kế hoạch phát hành: Support Agent cho doanh nghiệp vừa và nhỏ

- **Trạng thái:** đã chốt Q1–Q3. Mục 3 (dọn nền) đã xong. Bản 1.1 trở đi chưa viết code.
- **Ngày:** 2026-12-25
- **Đối chiếu với:** `main` ở commit `2bc73c6`; mục 3 làm trên nhánh `chore/foundation-cleanup`
- **Tài liệu nền:** [CHANNELS.md](CHANNELS.md), [CHATBOT-CORE-DESIGN.md](CHATBOT-CORE-DESIGN.md)

## 1. Tóm tắt

Phần lõi đã tốt: tìm tài liệu tiếng Việt, model dự phòng, hàng đợi tin nhắn không mất tin, phân quyền. Nhưng **một shop khác Local MCP chưa dùng được**, vì năm lý do:

1. Sản phẩm còn gắn chặt với Local MCP: widget, phiếu liên hệ, email cảnh báo, hai công cụ.
2. Chỉ bot mặc định biết bán hàng. Bot tự tạo không nhớ khách, không điều phối lượt chat, không dùng câu mẫu.
3. Bảng giá lớn bị cắt mà không báo.
4. Người thật không trả lời được từ `/admin`. Bot không tự biết mình đang làm khách bực.
5. Kênh ngoài website chỉ có Zalo Bot, mà gói miễn phí chỉ cho khoảng 50 người dùng mỗi bot.

Kế hoạch có bốn bản phát hành:

| Bản | Tên | Shop dùng được gì |
|---|---|---|
| **1.1** | Nền và Hộp thư | Bot mang thương hiệu của shop trên website. Bot tự báo khi trả lời kém, nhân viên vào trả lời thay ngay |
| **1.2** | Sản phẩm sống | Giá, tồn kho, khuyến mãi đúng tới từng mã hàng, cho shop vài nghìn sản phẩm |
| **1.3** | Đa kênh | Messenger, Zalo OA, Telegram chung một hộp thư |
| **2.0** | Mở bán | Tự cài theo hướng dẫn từng bước, cập nhật và sao lưu bằng nút bấm |

**Vì sao Hộp thư đi trước kênh mới:** đó là lưới an toàn. Mở thêm kênh khi chưa có người đỡ thì lỗi của bot chỉ đến với nhiều khách hơn.

## 2. Nhu cầu và hiện trạng

| Nhu cầu | Đã có | Còn thiếu |
|---|---|---|
| **Nhiều bot** | Tạo nhiều bot, mỗi bot có hướng dẫn, công cụ, kho tài liệu riêng (`app/custom_agents/`) | Bộ máy bán hàng chỉ chạy khi `profile is None`, tức là bot mặc định (`app/agent/loop.py`) |
| **Nhiều giọng (persona)** | Một persona chung; mỗi kênh chỉnh riêng được xưng hô, giọng điệu, liên hệ | Persona riêng cho từng bot |
| **Nhiều kênh** | Website, Zalo Bot; khung adapter, mỗi kênh một file | Messenger, Zalo OA, Telegram |
| **Giá, tồn, khuyến mãi** | Đọc link, CSV, XLSX, JSON, Google Sheet, webhook | Danh mục theo mã hàng, thời hạn khuyến mãi, cảnh báo dữ liệu cũ, dữ liệu riêng từng bot |
| **Admin dễ dùng** | Đủ chức năng | Lẫn Anh và Việt, đầy thuật ngữ, tab đầu tiên là cấu hình model |
| **Người thật can thiệp** | Gắn cờ khi 👎 hoặc gửi lỗi; email khi có phiếu liên hệ | Trả lời từ `/admin`, tạm dừng bot, tự nhận ra khách bực, báo qua kênh nhân viên đang mở |

### Đã đo trong lần rà soát này

- **Bảng giá 500 sản phẩm** (CSV mẫu): cấu hình mặc định còn 67 dòng, cấu hình tối đa còn 200. Hỏi mã `SP400` thì bot nhận về bảng không có mã đó, nên có thể trả lời là shop không bán.
- **Lọc theo tên cần gõ đúng dấu:** "áo thun cổ tròn mẫu 7" tìm được, "ao thun co tron mau 7" thì không.
- **Khách bực mà bộ luật từ khóa không nhận ra:** 5 trên 9 câu thử bị xếp vào "khác", ví dụ "bot trả lời gì kỳ vậy", "mình hỏi 3 lần rồi mà vẫn không trả lời đúng", "ủa sao lúc nãy nói 200k giờ 250k". Đây là lớp dự phòng khi model phân loại lỗi hoặc tắt; chưa đo với model thật.

## 3. Việc phải dọn trước

**Đã xong ngày 2026-12-25.** Cột giữa mô tả lỗi lúc phát hiện.

| # | Vấn đề | Cách xử lý |
|---|---|---|
| T1 | `feat/channel-persona` **chưa merge được**: `public.py` gọi `_website_bot`, `loop.py` gọi `official_contacts`, cả hai không có trong file; worker truyền `reply_notes` cho hàm đã bỏ tham số này. Hơn 70 test hỏng, `test_channels.py` bị treo | Hoàn thiện theo thiết kế có sẵn, đủ test rồi mới merge |
| T2 | `ADMIN_NOTIFY_EMAIL` mặc định là `contacts@vietclans.org`. Shop quên đổi thì **tin nhắn khách của họ gửi sang ta** | Bỏ mặc định. Chưa đặt thì không gửi, và `/admin` nhắc |
| T3 | `ADMIN_NOTIFY_ON_RATING=all` không có tác dụng: đọc vào cấu hình nhưng không nơi nào dùng | Nối vào `record_message_feedback`, thêm test |
| T4 | Trên website, model lỗi hết thì hội thoại không được gắn cờ. Trên kênh chat thì có | Dùng chung một đường ghi nhận lỗi |
| T5 | Nguồn của widget nằm ở repo Cloudflare, ở đây chỉ có file đã build. Hộp thư cần widget nhận được tin của nhân viên | Nguồn ở `widget/`, CI kiểm tra file build khớp nguồn. Image khi chạy vẫn không cần Node.js |
| T6 | Chưa có CI | GitHub Actions: ruff, pytest, build image cho mỗi PR |
| T7 | Phần sửa về "hỏi duyệt" trong `kb/`, `product_facts.py`, `evals/` chưa commit | Commit riêng, trước khi mở nhánh mới |

## 4. Bản 1.1: Nền và Hộp thư

### 4.1 Bot nào cũng là bot thật

Bỏ sự phân biệt giữa "bot mặc định" và "bot tự tạo":

- Mỗi bot có **vai trò** (Bán hàng, Hỗ trợ, Tự viết), persona, kho tài liệu và công cụ riêng. Bot mặc định trở thành dòng đầu tiên trong danh sách.
- Bộ máy bán hàng bật theo vai trò, không theo `profile is None`.
- Kênh ghi đè xưng hô, lời chào, liên hệ, theo thiết kế ở nhánh `feat/channel-persona`.
- Câu mẫu (Golden Q&A) và dữ liệu sống gắn với từng bot, mặc định dùng chung.

**Gỡ Local MCP khỏi sản phẩm:** chuyển kiến thức, công cụ `diagnose_setup`, `get_latest_release` và bảng giá vào một "gói mẫu Local MCP". Bản cài mới bắt đầu trống, chọn mẫu theo ngành: thời trang, mỹ phẩm, điện máy, dịch vụ, phần mềm. Tiêu đề phiếu liên hệ, chữ trên widget và email lấy từ tên thương hiệu.

### 4.2 Bot tự biết khi nào cần người

Mỗi hội thoại có một mức chú ý. Hai lớp cùng chấm; lớp nào báo nặng hơn thì lấy lớp đó.

| Lớp | Tín hiệu | Mức |
|---|---|---|
| **Luật** (code, luôn chạy) | Khách đòi gặp người, phàn nàn, dọa bóc phốt | Đỏ |
| | Khách bấm 👎 hoặc chấm 1–2 sao | Đỏ |
| | Model lỗi hết, tin không gửi được | Đỏ |
| | Bộ soát bắt được giá hoặc lời hứa sai | Đỏ, câu đó không được gửi |
| | Bot nói "chưa có thông tin" | Vàng; hai lần liền là Đỏ |
| | Khách hỏi lại gần y câu cũ | Vàng |
| **Decision model** | Khách đang bực, câu trước của bot lạc đề hoặc cứng nhắc, khách sắp bỏ đi | Điểm 0–1, có ngưỡng Vàng và Đỏ |

- Câu hỏi cho decision model là: *"Đọc tin mới của khách và câu trước của bot. Câu trước có làm hỏng cuộc chat không?"* Như vậy phát hiện được **trước khi** bot trả lời tiếp.
- Ghép vào lượt gọi có sẵn (`advice_questions()` của Jev và bước hiểu ý của model nhỏ), nên không thêm lượt gọi model.
- Decision model lỗi hoặc chậm thì lớp luật vẫn chạy. Bổ sung các câu ở mục 2 vào bộ luật.
- Mỗi lần gắn cờ phải ghi **lý do bằng tiếng Việt**: "Khách hỏi lại lần 3 về phí ship".
- Nhân viên bấm "Báo nhầm" được. Dữ liệu này dùng để chỉnh ngưỡng.

### 4.3 Chuyện gì xảy ra khi có cờ

```
Bot đang trả lời ──Vàng──> Bot vẫn trả lời, giọng dịu hơn, hiện trong Hộp thư
       │
       └──Đỏ──> Bot gửi 1 câu xin chờ rồi dừng ──> Báo nhân viên
                          │                              │
            Quá hạn, chưa ai nhận                 Nhân viên trả lời
                          │                              │
        Báo lại, xin số điện thoại,            Bot im trong chat này
        hẹn giờ gọi lại                                  │
                                         "Trả lại cho bot" hoặc sau 12 giờ
```

- **Không để khách chờ vô hạn.** Hạn chờ mặc định 5 phút trong giờ làm việc. Ngoài giờ, bot nói thật là mấy giờ có người và xin số điện thoại.
- **Không trả lời chồng nhau.** Kiểm tra trạng thái lần nữa ngay trước khi gửi, vì nhân viên có thể vào lúc model đang viết.
- **Một người giữ một cuộc chat.** Có tên người đang xử lý; người khác muốn vào phải bấm "Nhận thay".
- **Bot soạn nháp** cho nhân viên, chỉ gửi khi người bấm.
- **Khi trả lại cho bot**, khách được báo lại là đang nói chuyện với trợ lý tự động. Meta yêu cầu điều này ở nơi luật có quy định.
- Nhân viên xử lý xong thì có nút **"Dạy bot câu này"**.

**Nơi báo:** Hộp thư (âm thanh, số đếm), nhóm Telegram của nhân viên, email, webhook. Nút trong tin báo mở đúng cuộc chat. Một cuộc chat chỉ báo lại khi nặng hơn hoặc quá hạn. Số điện thoại khách không đưa vào nhóm chat, trừ khi chủ shop bật.

**Khách chấm điểm:** website giữ 👍 👎, và hỏi 1–5 sao khi cuộc chat kết thúc. Telegram và Messenger dùng nút bấm. Mỗi cuộc chat hỏi tối đa một lần.

### 4.4 Thay đổi kỹ thuật chính

| Phần | Việc |
|---|---|
| Migration `0009` | Persona và vai trò cho bảng `agents`; chuyển persona hiện tại thành bot đầu tiên |
| Migration `0010` | `conversations`: `control_mode`, `assigned_to`, `human_until`, `attention_level`, `attention_reason`. Bảng `conversation_events` ghi ai nhận, ai trả, cờ nào |
| `app/attention/` (mới) | Chấm mức chú ý, thuần logic, test riêng được |
| `ChannelWorker`, `POST /api/chat` | Hỏi `control_mode` trước khi gọi model và trước khi gửi |
| Gửi tin của nhân viên | Đi qua cùng adapter và cùng quy tắc không gửi trùng |
| Widget | Nhận tin mới của nhân viên, hiện tên người trả lời |
| Đăng nhập | Email và mật khẩu cho nhân viên, thay cho dán key. `ADMIN_API_KEY` giữ để khôi phục |

### 4.5 Xong khi

- [ ] Dựng bot cho một shop thời trang giả định, **không sửa code**; không còn chữ "Local MCP" trong prompt, widget, phiếu và email.
- [ ] Bộ thử 200 lượt chat gán nhãn tay: bắt được ít nhất 90% lượt Đỏ, báo nhầm tối đa 20%. Hai số này là đề xuất, chỉnh sau lần đo đầu.
- [ ] Nhân viên trả lời lúc model đang viết: khách chỉ nhận câu của nhân viên.
- [ ] Khởi động lại giữa chừng: trạng thái "người đang trả lời" vẫn giữ.
- [ ] Từ lúc gắn cờ Đỏ tới lúc có tin báo: dưới 10 giây.
- [ ] Chạy thật trên website Local MCP ít nhất hai tuần.

## 5. Bản 1.2: Sản phẩm sống

Hiện bảng giá là **một đoạn chữ** đưa vào prompt. Cần đổi thành **dữ liệu có cấu trúc** để tra từng mã.

- **Danh mục:** mã hàng, tên, nhóm, biến thể (màu, size), giá, giá sale, tồn kho, link, ảnh. Tìm không dấu, chịu gõ tắt, dùng lại `app/rag/vietnamese.py`.
- **Khuyến mãi:** áp cho hàng nào, từ ngày nào tới ngày nào, điều kiện, có cộng dồn không. Hết hạn thì tự ngừng.
- **Công cụ cho bot:** `search_products`, `check_stock`, `get_promotions`, `quote_total`. **Tiền do code tính, model không tự cộng.**
- **Dữ liệu cũ:** mỗi nguồn có hạn dùng, ví dụ tồn kho 30 phút, giá 24 giờ. Quá hạn thì bot nói cần kiểm tra lại, và Hộp thư có việc cho nhân viên.
- **Đưa dữ liệu vào:** kéo thả Excel, dán link Google Sheet, webhook. Màn hình ghép cột tự đoán "Giá bán" là giá và cho xem trước 5 dòng. Dòng lỗi được liệt kê, **không bao giờ cắt âm thầm**.
- **Hot-Data cũ** giữ cho thông báo ngắn. Nguồn dạng bảng được gợi ý chuyển sang danh mục.
- **Nối phần mềm bán hàng** (KiotViet, Sapo, Haravan, Nhanh.vn): chỉ khảo sát API ở bản này. Làm cái nào trước tùy shop thử nghiệm đang dùng.

**Xong khi**

- [ ] 5.000 mã hàng: hỏi 100 mã ngẫu nhiên, có dấu và không dấu, đúng giá và tồn kho cả 100.
- [ ] Khuyến mãi hết hạn lúc 0 giờ thì câu trả lời sau đó không còn nhắc.
- [ ] Bộ soát ở chế độ chặn (`VERIFIER_MODE=enforce`) là mặc định cho bản cài mới, sau khi đo tỉ lệ chặn nhầm.
- [ ] 3–5 shop dùng thử thật. Đây là lúc bắt đầu **beta**.

## 6. Bản 1.3: Đa kênh

| Kênh | Vì sao | Điều kiện và giới hạn |
|---|---|---|
| **Telegram** | Dễ nhất, dùng để kiểm chứng khung | Không cần duyệt. Khách Việt ít mua hàng ở đây, nhưng hợp để báo cho nhân viên nên phần gửi tin làm từ bản 1.1 |
| **Messenger** | Shop bán qua Fanpage | Phải qua App Review của Meta. Bot tự động phải phản hồi trong 30 giây; trả lời trong 24 giờ, người thật có thêm khung 7 ngày riêng [1] |
| **Zalo OA** | Kênh Zalo cho shop thật | API từ gói Tăng trưởng, khoảng 2.500.000đ/năm; miễn phí trong 48 giờ từ tin cuối của khách, API cho gửi tới 7 ngày [2] |
| Zalo Bot (đang có) | Để dùng thử | Gói Basic: 50 người dùng mỗi bot, 3.000 tin mỗi tháng [3]. Không quảng bá là kênh bán hàng chính |

Giá và hạn mức Zalo lấy từ bài viết bên thứ ba. Phải xem lại trên trang của Zalo trước khi công bố.

- Nhân viên trả lời thẳng trong hộp thư Fanpage thì bot cũng phải im. Sự kiện `message_echoes` có `app_id`; tin gửi từ hộp thư Page mang một ID cố định [4]. Cần thử xem trả lời tự động của Page có mang cùng ID không.
- Khách gửi 3 tin ngắn liền nhau thì gộp lại, trả lời một lần.
- Hạn mức token theo từng kênh, để quảng cáo trên Fanpage không làm website ngừng trả lời. Hiện cả hệ thống dùng chung `DAILY_TOKEN_BUDGET`.
- Số chat xử lý cùng lúc (đang cố định là 5) thành cấu hình được, và đo thời gian chờ so với mốc 30 giây.
- Chi tiết kỹ thuật Telegram, Messenger: `docs/CHANNEL-PERSONA-PLAN.md` trên nhánh `feat/channel-persona`.

**Nộp App Review ngay từ bản 1.1**, vì thời gian duyệt nằm ngoài tầm kiểm soát.

**Xong khi**

- [ ] Hai Fanpage, hai bot, không lẫn tin. Chữ ký webhook sai bị từ chối.
- [ ] Nhân viên trả lời ở Fanpage thì bot im ở chat đó, các chat khác vẫn chạy.
- [ ] 50 khách nhắn cùng lúc: không mất tin, không trả lời trùng.

## 7. Bản 2.0: Mở bán

- **Cài đặt:** image dựng sẵn trên registry, không phải build trên máy khách. Lần đầu mở `/admin` có trình hướng dẫn: tên shop → ngành hàng → khóa AI (có nút thử) → tài liệu và sản phẩm → nhúng website → chat thử.
- **HTTPS sẵn:** profile Caddy trong Docker Compose, tự cấu hình `TRUSTED_PROXIES`. Phần này hiện là chỗ khó nhất trong hướng dẫn cài.
- **Cập nhật:** báo có bản mới, tự sao lưu trước khi nâng cấp, quay lại được.
- **Sao lưu:** hằng ngày, tải về được, có nút khôi phục.
- **Dữ liệu cá nhân:** thời hạn lưu hội thoại, xóa hoặc xuất dữ liệu của một khách. Hiện hội thoại không tự xóa.
- **Chi phí:** hiện số tiền AI ước tính hôm nay và tháng này, kèm mức trần.
- **Thương mại:** giấy phép, giá, chỗ tải, chính sách hỗ trợ.

**Pháp lý, cần luật sư xác nhận:**

- Luật Bảo vệ dữ liệu cá nhân 91/2025/QH15 có hiệu lực từ 1/1/2026. Doanh nghiệp nhỏ được hoãn một số nghĩa vụ trong 5 năm [5]; chưa xác nhận việc hoãn có gồm yêu cầu xóa dữ liệu của khách không.
- Luật Trí tuệ nhân tạo 134/2025/QH15 có hiệu lực từ 1/3/2026; theo các bài phân tích, chatbot phải cho người dùng biết họ đang nói với máy [6]. Kênh chat đã có câu báo ở tin đầu.

**Xong khi:** một người biết Docker nhưng chưa từng thấy sản phẩm tự cài xong từ đầu, chỉ đọc hướng dẫn. Chủ shop tự hoàn thành trình hướng dẫn mà không cần hỏi.

## 8. Trang quản trị

Không viết lại một lần. Bản 1.1 dựng khung mới cùng Hộp thư, rồi mỗi bản chuyển thêm màn hình của mình. `app/admin/ui.py` đang là một chuỗi HTML hơn 3.000 dòng, nên tách thành file tĩnh trước.

### Menu mới

| Mục | Trả lời câu hỏi | Thay cho | Bản |
|---|---|---|---|
| **Hôm nay** | Có gì cần tôi xử lý? Bot làm được bao nhiêu? | (chưa có) | 1.1 |
| **Hộp thư** | Ai đang chờ? Tôi trả lời ở đâu? | Conversations | 1.1 |
| **Bot** | Bot nói năng thế nào, biết những gì? Có khung chat thử bên cạnh | Persona & Sales, Bots & Channels | 1.1 |
| **Sản phẩm & khuyến mãi** | Giá và tồn kho có đúng không, cập nhật lúc nào? | Hot-Data | 1.2 |
| **Tài liệu** | Bot học từ đâu? | Knowledge Base Docs | 1.2 |
| **Kênh** | Bot đang trực ở đâu, có kênh nào hỏng? | Bots & Channels | 1.3 |
| **Cài đặt** | Nhân viên, thông báo, khóa AI, sao lưu. Model và định tuyến nằm trong "Nâng cao" | Model Fallback, Access | 2.0 |

### Hộp thư

Ba cột: danh sách, cuộc chat, thông tin khách.

- Danh sách xếp theo mức gấp, mỗi dòng có lý do: *"Lan, Messenger, chờ 3 phút: hỏi lại lần 3 về phí ship"*.
- Cuộc chat phân biệt rõ khách, bot, nhân viên. Trên ô nhập luôn ghi **"Bot đang trả lời"** hoặc **"Bạn đang trả lời, bot đã dừng"**. Bắt đầu gõ là nhận cuộc chat.
- Cột phải: nhu cầu, số điện thoại, sản phẩm đã hỏi, ghi chú.
- Dùng tốt trên điện thoại, vì chủ shop ít khi ngồi trước máy tính.

### Nguyên tắc

1. **Toàn tiếng Việt, không thuật ngữ.** Chữ tiếng Anh để ở một file ngôn ngữ riêng.
2. **Mặc định chạy được.** Người mới chỉ cần nhập tên shop, tài liệu và khóa AI.
3. **Thử trước khi lưu:** sửa giọng bot thì thấy ngay câu trả lời mẫu, cũ và mới cạnh nhau.
4. **Báo lỗi kèm cách sửa:** "Google Sheet chưa mở quyền xem. Mở Chia sẻ, chọn Bất kỳ ai có đường liên kết", không phải "HTTP 403".
5. **Hoàn tác được** với giọng bot, tài liệu và giá.
6. Tương phản đạt WCAG AA, dùng được bằng bàn phím, không dùng màu làm dấu hiệu duy nhất.

| Đang ghi | Đổi thành |
|---|---|
| Model Fallback | AI dự phòng |
| Knowledge Base Docs | Tài liệu |
| Hot-Data, inject mode | Dữ liệu cập nhật liên tục, "Khi nào bot dùng" |
| Golden Q&A | Câu trả lời mẫu |
| `cost-saver` / `sales-pro` | Tiết kiệm / Bán hàng |
| Resolve, Flagged | Xong, Cần người |

**Cổng kiểm tra cho mỗi bản:** 5 người không làm kỹ thuật làm 5 việc (trả lời một khách đang bực, đổi giá một món, đổi cách xưng hô, thêm tài liệu, xem hôm nay có bao nhiêu khách). Ít nhất 4 trên 5 người tự làm được từng việc.

## 9. Thứ tự và phụ thuộc

```
Dọn nền (mục 3)
  ├─ Bot nào cũng là bot thật (4.1) ─────┐
  ├─ Widget về repo (T5) ─> Hộp thư (4.3) ├─> 1.1 ─> Danh mục (5) ─> 1.2 ─> 1.3 ─> 2.0
  ├─ Mức chú ý (4.2) ────────────────────┘             (beta)
  └─ Nộp Meta App Review ······················································> 1.3
```

Mỗi bản cập nhật từ bản trước bằng migration tự chạy, và có công tắc để tắt tính năng mới. Kế hoạch chưa có ngày: cần biết ai làm và mấy người trước khi ghi lịch.

**Không làm trong bốn bản này:** nhiều công ty chung một database, bot nội bộ cho nhân viên và SSO, gọi điện, tự tạo đơn và thu tiền, TikTok và Shopee.

## 10. Rủi ro

| Rủi ro | Xử lý |
|---|---|
| Báo quá nhiều, nhân viên tắt thông báo | Vàng không gửi thông báo. Theo dõi tỉ lệ "Báo nhầm" từng tuần, chỉnh ngưỡng |
| Báo Đỏ mà không có ai trực | Hạn chờ, giờ làm việc, xin số điện thoại, báo lại |
| Gộp bot mặc định vào bảng chung làm đổi cách bot đang trả lời | So prompt trước và sau từng byte; chạy lại `evals/sales-behavior` và bộ 60 câu |
| Kho ngoài báo sai tồn | Hiện thời điểm cập nhật, hạn dùng theo nguồn, bot không cam kết giữ hàng |
| Meta từ chối hoặc duyệt chậm | Zalo OA và Telegram không phụ thuộc Meta |
| Một tiến trình SQLite không đủ cho shop đông | Đo 50 chat cùng lúc ở bản 1.3. Mỗi shop một bản cài nên tải không cộng dồn |

## 11. Đo sau khi phát hành

- Tỉ lệ cuộc chat bot tự xử lý xong mà không bị 👎.
- Thời gian từ cờ Đỏ tới câu trả lời đầu tiên của người.
- Tỉ lệ "Báo nhầm", và số cuộc chat bị 👎 mà không có cờ trước đó (bỏ sót).
- Số khách để lại liên hệ. Chi phí AI trên mỗi cuộc chat.

Số liệu nằm trên máy chủ của shop, không gửi về ta.

## 12. Quyết định

**Đã chốt ngày 2026-12-25**

| # | Câu hỏi | Quyết định |
|---|---|---|
| Q1 | Còn giữ repo này giống bản Cloudflare 100% không? | **Dừng.** Vẫn giữ hợp đồng HTTP mà widget đang dùng; sửa lỗi chung thì port thủ công |
| Q2 | Mỗi shop một bản cài, hay một hệ thống cho nhiều shop? | **Mỗi shop một bản cài** |
| Q3 | Cờ Đỏ thì bot dừng hẳn hay vẫn trả lời? | **Dừng sau một câu xin chờ**, shop đổi được |

**Còn mở**

| # | Câu hỏi | Đề xuất | Chặn |
|---|---|---|---|
| Q4 | Ai cài cho shop không rành kỹ thuật? | Bắt đầu với **agency và người làm web**, kèm dịch vụ cài hộ | Beta |
| Q5 | Messenger hay Zalo OA trước? | **Messenger**, trừ khi shop thử nghiệm bán chủ yếu qua Zalo | 1.3 |
| Q6 | Giá, giấy phép, chỗ tải? | Chốt sau beta | 2.0 |

## Nguồn

1. Meta, [Messenger Platform policy](https://developers.facebook.com/documentation/business-messaging/messenger-platform/policy.md)
2. QUASA (bên thứ ba), [Chọn gói Zalo OA khi API chỉ mở từ Tăng trưởng](https://quasa.io/vi/media/chon-goi-zalo-oa-the-nao-khi-api-chi-mo-tu-tang-truong)
3. SSD Nodes (bên thứ ba), [Zalo bot trong n8n](https://www.ssdnodes.com/learn/lang/vi/zalo-bot-in-n8n-bot-token-oa-or-qr-login). Zalo cũng yêu cầu báo cho khách biết đang nói với phần mềm tự động: [Điều khoản Zalo Bot](https://bot.zaloplatforms.com/docs/terms/)
4. Meta, [message_echoes](https://developers.facebook.com/documentation/business-messaging/messenger-platform/webhooks/webhook-events/message-echoes)
5. VCCI, [Lưu ý về Luật Bảo vệ dữ liệu cá nhân](https://www.vcci.com.vn/tin-tuc/luat-bao-ve-du-lieu-ca-nhan-luu-y-ve-hanh-lang-phap-ly-moi-cho-doanh-nghiep) (chỉ đọc qua trích dẫn tìm kiếm)
6. Luật Minh Khuê, [Gắn nhãn nội dung AI từ 1/3/2026](https://luatminhkhue.vn/quy-dinh-bat-buoc-gan-nhan-minh-bach-cho-noi-dung-tao-bang-ai-tu-1-3-2026.aspx) (chỉ đọc qua trích dẫn tìm kiếm)
