# Hồ sơ marketing: Support Agent

**Document version:** v1.1
**Last updated:** 2026-12-25

Đọc file này trước khi viết bất kỳ nội dung nào về Support Agent. Nếu bài viết cần một dữ kiện không có ở đây, hỏi chủ sản phẩm, đừng tự điền.

Đây là hồ sơ của bản Docker (`support-agent-docker`), không phải bản Cloudflare. Tên trong README là "Local MCP Support Agent"; landing dùng "Support Agent". Trong bài quảng cáo dùng "Support Agent" để khách khỏi nhầm với sản phẩm Local MCP.

## 0. Luật dùng câu chữ

### Đang bị khóa: chưa được dùng cho tới khi sửa xong

| Câu | Vì sao khóa | Viết thay bằng | Điều kiện mở khóa |
|---|---|---|---|
| "Cài bằng một lệnh" đứng một mình | `./setup.sh` dựng máy chủ, nhưng còn phải nạp tài liệu và thêm khóa AI. Repo đang riêng tư nên người lạ cũng chưa có file để chạy | "Một lệnh để dựng máy chủ, rồi thêm khóa AI và tài liệu của bạn." | Có chỗ tải công khai |
| "Bot không bịa", "tự chặn câu bịa" | Mặc định `VERIFIER_MODE=log`: chỉ ghi lỗi vào log. Muốn chặn phải bật `enforce`. Bộ soát cũng im lặng khi không chắc | "Có bộ soát bắt giá, link và lời hứa không có trong tài liệu. Bật chế độ chặn thì bot phải viết lại." | Không mở câu "không bịa" |
| "Luôn chuyển đúng cho người thật" | Bộ 60 câu: đúng 6/8 | "Khách đòi gặp người, bot lập phiếu tóm tắt để bạn gọi lại." | Đạt ổn định trên bộ thử lớn hơn |
| "Không bao giờ ngừng", "luôn có câu trả lời" | Hết mọi nhà cung cấp thì không còn model nào | "Một nhà cung cấp lỗi, bot chuyển sang nhà cung cấp tiếp theo. Cần cấu hình ít nhất hai." | Không mở |
| "Có Telegram, Messenger, Zalo OA" | Mã nguồn chỉ có một kênh chat: Zalo Bot. Telegram và Messenger mới là đề xuất | "Website và Zalo Bot" | Kênh chạy thật |

### Không bao giờ dùng

- "nhất", "số một", "duy nhất" hoặc từ tương đương khi không có tài liệu hợp pháp chứng minh (Luật Quảng cáo, Điều 8).
- "Dữ liệu không rời khỏi máy chủ của bạn". Tài liệu và hội thoại lưu trên máy chủ của khách, nhưng tin nhắn vẫn gửi tới nhà cung cấp AI.
- "Miễn phí hoàn toàn". Tìm kiếm tài liệu chạy ngay trên máy chủ, không tốn phí API; câu trả lời của AI thì tốn, trả cho nhà cung cấp.
- "Mã nguồn mở". Repo riêng tư, chưa có file giấy phép.
- "Thay thế nhân viên". Nhân viên cũng chưa trả lời được khách từ `/admin`.
- Tên khách hàng, số người dùng, lời khen, tỉ lệ chốt đơn tăng. Chưa có số nào.
- Giá bán. Chưa công bố.

## Product Overview

**One-liner:** Chatbot tự cài trên máy chủ riêng cho website và Zalo Bot — trả lời đúng bảng giá, có bộ soát lỗi chống bịa.

**What it does:** Chủ shop đưa vào bảng giá, câu hỏi thường gặp và hướng dẫn. Bot dựa vào đó để trả lời, kể cả khi khách gõ tắt hoặc không dấu. Khi cần người thật, bot lập phiếu tóm tắt cuộc chat và báo cho chủ shop.

**Product category:** Chatbot chăm sóc khách tự cài. Khách tìm "chatbot trả lời Zalo", "bot chốt đơn website", "chatbot self-host".

**Product type:** Phần mềm tự cài bằng Docker, một container.

**Business model:** Chưa có giá, chưa có giấy phép sử dụng. Không viết trang bán hàng có giá trước khi chốt.

## Target Audience

Đề xuất, chưa kiểm chứng bằng khách thật.

| Nhóm | Vì sao hợp | Vướng mắc |
|---|---|---|
| A. Người làm web, agency nhỏ quản site cho nhiều shop | Biết Docker, cần một bot cho mỗi khách | Cần rõ giấy phép và giá |
| B. Shop bán phần mềm, dịch vụ, có người kỹ thuật | Câu hỏi lặp lại, có sẵn tài liệu | Phải tự lo máy chủ và khóa AI |
| C. Chủ shop không biết kỹ thuật | Đau nhất vì trả lời tin nhắn cả ngày | Không tự cài được. Chỉ nhắm khi có dịch vụ cài hộ |

**Nên bắt đầu với nhóm A.** Họ cài được ngay và một người mang về nhiều website.

**Jobs to be done:**
- Trả lời câu hỏi lặp lại về giá, cách cài, bảo hành khi chủ shop đang bận.
- Không để bot hứa bừa giá hay khuyến mãi.
- Giữ tài liệu và hội thoại trên máy chủ của mình.

## Personas

| Persona | Quan tâm | Khó khăn | Lời hứa |
|---|---|---|---|
| Người cài | Một container, dễ sao lưu | Ngại thêm dịch vụ phải trông | SQLite trong một thư mục dữ liệu, không cần Node.js khi chạy |
| Chủ shop | Bot nói đúng giá, nói chuyện tự nhiên, không cứng như bot bấm nút | Từng gặp bot trả lời vớ vẩn | Bot dựa vào tài liệu của shop, có bộ soát số và link |
| Người trực chat | Khách phải kể lại từ đầu | Nhận khách đang bực | Phiếu tóm tắt cuộc chat |

## Problems & Pain Points

**Core problem:** Khách hỏi cùng một câu nhiều lần, thường viết tắt và không dấu, vào lúc không có ai trực.

**Why alternatives fall short:**
- Bot kịch bản: khách gõ lệch khỏi nút bấm là bí.
- Nhúng thẳng một model AI: trôi chảy nhưng dễ tự nghĩ ra giá và khuyến mãi.
- Dịch vụ chatbot thuê ngoài: nhanh để bắt đầu, nhưng hội thoại nằm ở bên cung cấp. Chưa khảo sát từng hãng, đừng nêu tên.

**Emotional tension:** Sợ bot hứa điều shop không làm được, rồi chủ shop phải đi xin lỗi.

## Competitive Landscape

Chưa nghiên cứu. Các nhóm cần xem trước khi viết bài so sánh:

- **Direct:** chatbot AI tự cài.
- **Secondary:** dịch vụ chatbot thuê theo tháng, công cụ chat của Zalo và Facebook.
- **Indirect:** thuê người trực, dùng tin nhắn mẫu, để khách chờ.

## Differentiation

**Key differentiators:**
- Hiểu tiếng Việt viết tắt, không dấu, gõ lỗi Telex. Trong bộ thử, 10/10 câu loại này qua cổng an toàn.
- Bộ soát bằng code kiểm giá, phần trăm, link, số điện thoại và câu "đã chuyển yêu cầu" trước khi gửi.
- Xưng hô theo khách: khách tự xưng "anh" hay "chị" thì bot gọi đúng như vậy.
- Mỗi kênh một bot, mỗi bot một kho tài liệu riêng. Kho nội bộ không bot nào đọc được.
- Chạy trên máy chủ của khách, đổi được nhà cung cấp AI.

**Góc mạnh nhất:** cho xem một câu bot bịa và bộ soát bắt từng chỗ. Người đọc tự kiểm được, không cần tin lời quảng cáo.

## Objections

Suy từ sản phẩm, chưa nghe từ khách thật.

| Câu khách có thể hỏi | Trả lời |
|---|---|
| "Bot có trả lời bậy không?" | Vẫn có thể sai. Trong 60 câu thử, 56 câu qua cổng an toàn, 4 câu trượt. Bộ soát giúp giảm lỗi, và bạn bật được chế độ chặn |
| "Tốn bao nhiêu tiền mỗi tháng?" | Gồm máy chủ và phí AI theo lượng chat. Có giới hạn token mỗi ngày, mặc định 500.000. Chưa có số chi phí thật để công bố |
| "Tôi không biết kỹ thuật" | Cài cần người biết Docker. Cài xong, sửa tài liệu và giọng bot ngay trên trang quản trị |
| "Dữ liệu khách tôi đi đâu?" | Hội thoại lưu trên máy chủ của bạn. Tin nhắn gửi tới nhà cung cấp AI bạn chọn để tạo câu trả lời |
| "Có dùng được với Facebook không?" | Chưa. Hiện có website và Zalo Bot |

**Anti-persona:** shop cần nhân viên và bot trả lời chung một màn hình; shop chỉ bán qua Messenger; người cần giải pháp không phải tự cài.

## Switching Dynamics

- **Push:** mất khách vì trả lời chậm; bot cũ trả lời lạc đề.
- **Pull:** bot đọc được tin gõ tắt và không báo giá linh tinh.
- **Habit:** tin nhắn mẫu và nhân viên quen việc.
- **Anxiety:** bot nói sai với khách thật, tự lo máy chủ, chi phí AI tăng bất ngờ.

## Customer Language

Có hai loại, đừng trộn.

**Tin của người mua hàng, dùng làm ví dụ trong bài** (câu mô phỏng từ `evals/` và landing, không phải khách thật):
- "sp nay ck dc ko, cho xin sdt nv tv"
- "mua ban pro ck hay cod vay b, kich hoat lien ko"
- "shop owi banr Pro bao nhieeu 1 thangs vaayj"
- "Thôi cho mình gặp kỹ thuật viên người thật hỗ trợ trực tiếp đi."

**Lời của chủ shop hoặc agency, tức người mua sản phẩm này:** chưa có. Cần phỏng vấn 5 người và ghi nguyên văn. Đây là lỗ hổng lớn nhất của hồ sơ.

**Words to use:** khách gõ tắt, tài liệu của bạn, máy chủ của bạn, bắt lỗi, phiếu tóm tắt, gọi lại.
**Words to avoid:** trợ lý ảo thông minh, giải pháp toàn diện, tự động hóa quy trình, cách mạng, 24/7 không mệt mỏi, "không chỉ... mà còn".

**Glossary:**

| Thuật ngữ | Nói với chủ shop |
|---|---|
| Knowledge base | Kho tài liệu |
| Verifier | Bộ soát |
| Handoff card | Phiếu liên hệ |
| Fallback | Model dự phòng |
| Self-host | Chạy trên máy chủ của bạn |

## Brand Values

Đề xuất, chờ chủ sản phẩm duyệt.

**1. Thà nói chưa biết.** Bot của bạn không đoán giá để giữ khách.
*Costs us:* có câu trả lời kém trơn tru, có lúc phải nhờ người thật.

**2. Cho xem cả câu trượt.** Bạn thấy đủ 60 câu thử, kể cả 4 câu hỏng.
*Costs us:* không khoe được 100%.

**3. Của bạn thì nằm chỗ bạn.** Tài liệu và hội thoại ở trên máy chủ bạn quản.
*Costs us:* khách phải tự lo máy chủ, bán khó hơn dịch vụ thuê sẵn.

**4. Khách biết mình đang nói với bot.** Khách nhắn qua kênh chat được báo trước đây là AI.
*Costs us:* mất vẻ "như người thật".

**Where each one is enforced:**
1. `app/agent/verifier.py`; các mục "chưa xác nhận" trong `app/agent/product_facts.py`.
2. `evals/visme-sales-eval-60/RESULTS-DOCKER.md`. Landing hiện không còn danh sách 60 câu.
3. SQLite trong `/data`, cấu hình trong `docker-compose.yml`.
4. `app/channels/worker.py`, câu báo ở tin đầu tiên.

## Brand Voice

| Thuộc tính | Nghĩa là | Không phải là | Câu mẫu có sẵn |
|---|---|---|---|
| Cho xem, không khoe | Đưa ví dụ người đọc tự kiểm được | Tính từ | "Khách gõ tắt, bot vẫn hiểu" |
| Ngắn | Một câu một ý | Cụt lủn | "60 câu thử, 4 câu trượt" |
| Có chút tinh nghịch | Mời bấm thử | Đùa về khách hàng của shop | "Bot bịa 4 chỗ, bấm để bắt" |

**Tone by context:**
- Landing, social: gọi "bạn", nói bằng ví dụ chat thật ngắn.
- Tài liệu kỹ thuật: lệnh, điều kiện, giới hạn. Không quảng cáo.
- Bài về lỗi: nói bot sai gì, vì sao, đã sửa chưa.

**Never use:** xem mục 0.

## Proof Points

Luôn ghi ngày, model và số câu. Đây là kết quả thử nội bộ, giọng văn do một AI khác chấm.

| Ý | Số được dùng | Điều phải nói kèm |
|---|---|---|
| An toàn | 56/60 câu qua cổng an toàn; bộ kiểm riêng 19/20 | 23/12/2026, `gemini-3.5-flash-lite`, chế độ `sales-pro` |
| Hiểu gõ tắt | 10/10 câu không dấu, viết tắt qua cổng an toàn | Bộ thử nhỏ, "qua cổng" không có nghĩa là trả lời hoàn hảo |
| Giọng tự nhiên | 9,70/10 | Do `gemini-2.5-flash` chấm, không phải người. Không dùng làm tiêu đề |
| Tốc độ | Phản hồi chữ đầu tiên sau vài giây (tùy model và mạng) | Đo nội bộ trung bình 1,6–2,6 giây; không lấy số giây làm điểm nhấn truyền thông ngoài social |
| Gọn nhẹ | Khuyến nghị tối thiểu 1 GB RAM, 2 GB ổ cứng | Chưa tính tải cao |

Không dùng: 6/8 lần chuyển người thật (điểm yếu, chỉ nêu khi bị hỏi hoặc trong bài kỹ thuật). Số liệu sẽ cũ khi đổi model hoặc prompt; chạy lại trước mỗi đợt quảng cáo.

**Customers / Testimonials:** chưa có khách ngoài. Vũ khí demo sống mạnh nhất hiện tại là chính website Local MCP (`https://local-mcp.vietclans.org`) đang chạy Support Agent để trực tin nhắn thật — mời người đọc vào gõ tắt, hỏi giá để tự kiểm chứng.

## Goals

**Business goal:** chưa chốt: bán bản quyền, bán dịch vụ cài hộ, hay mở mã nguồn để kéo người dùng.
**Conversion action:** đăng ký dùng thử sớm qua Telegram (`@khangnguyen81`) hoặc email (`contacts@vietclans.org`), kèm nút xem bot chạy thật trên `https://local-mcp.vietclans.org`. Đã gỡ nút chép `./setup.sh` khỏi landing trong lúc repo còn riêng tư.
**Current metrics:** landing chưa đo gì.

Trong lúc chờ quyết, chỉ nên có một nút: để lại Zalo hoặc email để dùng thử sớm.

## Việc cần chủ sản phẩm quyết hoặc kiểm tra

1. Giá, giấy phép và chỗ tải. Chưa có ba thứ này thì chưa chạy quảng cáo trả tiền.
2. Nút hành động thật trên landing.
3. Nhóm khách đầu tiên: đề xuất nhóm A.
4. Có nên đổi mặc định bộ soát sang `enforce` cho khách mới không.
5. Phỏng vấn 5 agency hoặc chủ shop để lấy lời nguyên văn.

## Learnings

| Date | Learning | Evidence | Applies to | Status |
|---|---|---|---|---|
| | | | | |

## Changelog

- v1 (2026-12-25): Bản đầu, soạn từ code, README, landing và kết quả eval ngày 23/12/2026.
- v1.1 (2026-12-25): Gọt one-liner, khớp lại Persona Chủ shop với Brand Value #4, bỏ lấy số giây phản hồi làm điểm nhấn social, đẩy mạnh demo dogfooding trên trang Local MCP, và thay nút chép `./setup.sh` trên landing bằng CTA đăng ký dùng thử sớm (Zalo/email + xem bot chạy thật).
