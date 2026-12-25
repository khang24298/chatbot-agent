# Hồ sơ marketing: Local MCP

**Document version:** v1.1
**Last updated:** 2026-12-25

Đọc file này trước khi viết bất kỳ nội dung nào về Local MCP. Nếu bài viết cần một dữ kiện không có ở đây, hỏi chủ sản phẩm, đừng tự điền.

Nguồn dữ kiện: repo `local-mcp` nhánh `origin/main` (Cargo 1.2.5), `support-agent-docker/kb/`, landing `local-mcp-marketing`. Khi các nguồn lệch nhau, file này theo code.

## 0. Luật dùng câu chữ

### Đang bị khóa: chưa được dùng cho tới khi sửa xong

| Câu đang lưu hành | Vì sao khóa | Viết thay bằng | Điều kiện mở khóa |
|---|---|---|---|
| "Mọi lệnh sửa, xóa hay chạy terminal đều dừng lại chờ bạn bấm duyệt", "đụng file là hỏi" | Local MCP không tự dừng để hỏi; app AI quyết định, dựa trên nhãn của từng tool. Ở v1.2.5 chỉ `delete`, `run_command`, `delegate` mang nhãn nguy hiểm. `write_file`, `patch_file`, `replace_lines`, `copy`, `move` vẫn mang nhãn chỉ đọc (`src/tools/registry.rs`). `docs/WEB-AI-CLIENTS-VI.md` còn ghi Gemini thường chạy luôn không hỏi | "Bạn chọn đúng thư mục AI được phép vào. Các lệnh xóa file hoặc chạy lệnh hệ thống được gắn cờ xác nhận để app AI hỏi lại trước khi chạy." | Sửa nhãn 5 tool ghi rồi thử thật trên từng app AI |
| Bất kỳ câu nào ngụ ý Delegate cũng hỏi duyệt từng bước | Agent chạy nền được gọi với `--dangerously-skip-permissions` (`src/infra/delegate/agy.rs`) | "Giao cả kế hoạch cho agent tự chạy. Chỉ dùng với thư mục đã sao lưu hoặc có git." | Đổi cách chạy của Delegate |
| "Tiết kiệm đến x3 token" | Không tìm thấy số đo nào trong docs. `kb/02-benchmarks.md` cấm nêu mức tiết kiệm chưa kiểm chứng | "AI chỉ đọc đoạn cần xem, không phải nuốt cả file." Hoặc: "Phần mô tả công cụ gửi cho AI gọn hơn bản Free 26% (17,1 KB so với 23,1 KB)." | Có bài đo lại được: cùng tác vụ, Free và Pro, đếm token |
| "Yên tâm 100%, không có chuyện bay acc" | Trái với `product_facts.py`: không hứa 100% | "Local MCP dùng đúng mục kết nối MCP có sẵn trong Cài đặt, không xin mật khẩu, cookie hay OAuth token." | Không mở |
| "Số đo thật 100%" | Thừa, và biến số đo nội bộ thành lời cam đoan | "Đo ngày 19/12/2026 trên cùng một máy, có ghi cách đo." | Không mở |

### Không bao giờ dùng

- "nhất", "duy nhất", "số một" hoặc từ tương đương khi không có tài liệu hợp pháp chứng minh (Luật Quảng cáo, Điều 8).
- Số người dùng, sao GitHub, doanh thu, tên khách hàng, lời khen của khách. Hiện chưa có số nào được công bố.
- "Mã nguồn mở". Repo riêng tư, không có giấy phép mở.
- "An toàn tuyệt đối". Kiểm tra lệnh terminal theo cú pháp không chặn được mọi cách lách.
- "Thay thế Claude Code / Antigravity / Cursor". Sai định vị.
- Giảm giá, gói năm, trọn đời, hoàn tiền, kích hoạt tức thì. Đều không có.
- Khẳng định **có** hoặc **không có** hóa đơn VAT, hợp đồng, SLA. Viết: "cần người phụ trách xác nhận".
- "Nhanh hơn mọi công cụ". Local MCP thua ở `grep` 16 MB và ở đọc 50 dòng cuối file lớn.

### Cần lưu ý khi so sánh với đối thủ

Từ 01/01/2026, so sánh trực tiếp giá, chất lượng hay hiệu quả với sản phẩm cùng loại phải có tài liệu hợp pháp chứng minh (Luật 75/2025/QH15 sửa khoản 10 Điều 8). Chưa rõ benchmark tự đo có đủ hay không. Trong quảng cáo trả tiền, chỉ so Pro với Free. Bảng so với bên thứ ba nên hỏi người rành luật trước khi chạy quảng cáo.

## Product Overview

**One-liner:** Local MCP cho AI bạn đang dùng làm việc với file trên máy tính của bạn, trong đúng thư mục bạn chọn.

**What it does:** Một chương trình chạy trên máy của khách, nối app AI với máy qua chuẩn MCP. AI đọc và sửa file, tìm chữ, chụp màn hình, chạy lệnh terminal trong các thư mục được phép. Dán link một lần vào tài khoản AI, sau đó gọi được máy ở nhà từ điện thoại, miễn là máy đang bật và có mạng.

**Product category:** MCP server cho máy cá nhân. Khách phổ thông không tìm từ này; họ tìm "cho AI đọc file trên máy tính", "điều khiển máy tính bằng Gemini/Claude từ điện thoại".

**Product type:** Phần mềm cài trên máy, có bản miễn phí và bản thuê bao.

**Business model:**

| Gói | Giá | Điểm chính |
|---|---|---|
| Free | 0đ | Link tạm của Cloudflare, đổi mỗi lần tắt mở lại. Không đọc được ảnh |
| Pro | 20.000đ/tháng/máy ($1) | Địa chỉ HTTPS riêng, không đổi. Đọc được ảnh. Nhanh và nhẹ hơn Free. Có Delegate |
| Cài hộ | 100.000đ/máy, một lần ($5) | Khoảng 10 phút, cho cả Free và Pro |

Tháng đầu = số máy × 20.000đ + số máy cần cài hộ × 100.000đ. Mua qua Zalo, Telegram hoặc email, chuyển khoản QR thủ công.

## Target Audience

**Chưa xác nhận.** Tài liệu ghi lập trình viên là nhóm chính, landing lại viết cho dân văn phòng. Chủ sản phẩm chưa biết khách hiện tại nghiêng về nhóm nào. Mỗi bài chỉ viết cho một nhóm.

| Nhóm | Việc họ thuê sản phẩm làm | Mở bài bằng |
|---|---|---|
| A. Người viết code, vibe-coder đang trả tiền cho AI chat | Để AI web đọc và sửa project trên máy, dùng tiếp gói chat đang trả | Copy-paste file vào chat; hết quota giữa chừng |
| B. SEO, marketing, MMO | Đọc nhiều file bài viết và số liệu, xem ảnh chụp màn hình | Lợi hơn copy-paste ở điểm nào |
| C. Văn phòng, không biết code | Tổng hợp hóa đơn, tóm tắt báo cáo, dọn thư mục | "Không biết code có dùng được không" |
| D. Công ty 4–25 máy | Triển khai cho cả phòng | Dữ liệu nội bộ, VAT, hợp đồng. Chuyển người phụ trách |

**Jobs to be done:**
- Để AI làm việc với file mà không phải kéo thả từng cái.
- Lấy tài liệu hoặc xem màn hình máy ở nhà khi đang ở ngoài.
- Giới hạn được AI chỉ thấy thư mục mình chọn.

## Personas

| Persona | Quan tâm | Khó khăn | Lời hứa |
|---|---|---|---|
| Người dùng kỹ thuật | Tốc độ, RAM, cách chặn | Đã có Cursor/Claude Code, sợ thừa | Dùng thêm từ web và điện thoại, không thay công cụ đang có |
| Người dùng văn phòng | Cài có khó không | Sợ tunnel, dòng lệnh | Trình cài đặt tiếng Việt, có video, có cài hộ |
| IT hoặc sếp duyệt | Lộ file, xóa nhầm | Không đọc được mã nguồn | Chỉ mở một thư mục riêng, tắt terminal và chụp màn hình được |

## Problems & Pain Points

**Core problem:** App AI trên web không tự thấy file trên máy, nên khách phải tải lên hoặc dán từng đoạn.

**Why alternatives fall short:**
- Dán tay: chậm, dán cả file dài thì tốn quota.
- MCP filesystem miễn phí: phải tự sửa JSON; bản Official Filesystem chỉ chạy cục bộ, không gọi được từ web hay điện thoại.
- Agent chuyên dụng như Claude Code: mạnh hơn cho code, nhưng là công cụ khác, không phải khung chat khách đang dùng.

**Emotional tension:** Muốn AI làm hộ nhưng sợ nó đọc file mật, xóa nhầm, hoặc làm mất tài khoản.

## Competitive Landscape

Dữ liệu từ bản đo ngày 19/12/2026; kiểm lại trước khi dùng vì đối thủ thay đổi nhanh.

- **Direct:** Desktop Commander v0.3.7, AkiMCP v4.6.0. Cả hai cần Node.js 22+. Cả hai tìm chữ trên 16 MB nhanh hơn Local MCP.
- **Secondary:** Official Filesystem MCP v2.5.0. Miễn phí, nhưng không có terminal, không tìm trong nội dung, chỉ chạy cục bộ.
- **Indirect:** Claude Code, Antigravity, Cursor; hoặc tiếp tục copy-paste.

## Differentiation

**Key differentiators:**
- Một file chạy, không cần cài Node.js (bản Pro).
- Địa chỉ HTTPS riêng có sẵn, không đổi sau khi khởi động lại (bản Pro).
- Trình cài đặt và hỗ trợ bằng tiếng Việt, có người cài hộ.
- Chạy ngầm nhẹ máy (thông số nội bộ ~12 MB RAM chỉ nêu cho nhóm kỹ thuật, không đưa vào bài cho khách phổ thông).

**Lý do mạnh nhất để lên Pro:** link không đổi và đọc được ảnh. Hai điều này khách thấy ngay, dễ hiểu hơn tốc độ tính bằng mili giây.

## Objections

| Khách nói (nguyên văn) | Trả lời |
|---|---|
| "Có bản Free rồi thì trả 20k mỗi tháng làm gì, thấy hơi phí" | Dùng Free nếu bạn chấp nhận dán lại link mỗi lần mở máy và không cần AI xem ảnh. Pro bỏ hai chuyện đó |
| "Trên GitHub đầy MCP filesystem miễn phí" | Đúng, và nếu chỉ dùng trên máy thì chúng đủ. Trả tiền là để có sẵn địa chỉ gọi từ web, điện thoại và có người hỗ trợ |
| "Mình đang dùng Cursor với Claude Code rồi, mua thêm để làm gì nữa?" | Nếu chỉ ngồi máy viết code thì có thể chưa cần. Local MCP có ích khi bạn muốn làm từ chat web hoặc điện thoại |
| "so AI xoa nham file cua minh lam" | Có rủi ro. Chỉ mở một thư mục riêng, sao lưu trước, tắt terminal nếu không cần |
| "noi vao gemini co bi khoa nick ko" | Local MCP kết nối qua tính năng MCP chính thức có sẵn trong app AI, không xin mật khẩu, cookie hay token đăng nhập của bạn |
| "Mình hơi mù công nghệ... sợ làm không nổi" | Bản Free chạy bằng 1 lệnh, có video hướng dẫn đi kèm, và có cài hộ 100.000đ trong khoảng 10 phút |

**Anti-persona:** người cần công cụ chạy khi máy tắt; người cần mã nguồn mở để audit; người dùng Ubuntu 22.04 trở về trước (bản dựng sẵn cần glibc 2.38); người muốn thay Claude Code.

## Switching Dynamics

- **Push:** dán file mỏi tay, hết quota, ra ngoài thì không lấy được file.
- **Pull:** nhắn một câu trong app quen thuộc là xong.
- **Habit:** kéo thả vài file vẫn chịu được.
- **Anxiety:** xóa nhầm, lộ file `.env`, bị khóa tài khoản, cài không nổi.

## Customer Language

Trích từ bộ câu hỏi thử trong `support-agent-docker/evals`. Đây là câu **mô phỏng** khách, không phải lời khách thật, nên dùng để bắt giọng, **không đăng như lời khách**. Thay dần bằng chat thật đã ẩn thông tin cá nhân.

**Về vấn đề:**
- "Anh hay đi công tác, cài trên máy tính ở văn phòng rồi dùng điện thoại điều khiển file được không em?"
- "Lợi hơn copy-paste ở điểm nào?"
- "vay moi lan bat lai may la phai lay link moi ha"
- "Công ty mình có nhiều file tài chính với file .env... lỡ AI đọc hết hoặc xóa nhầm thì sao?"

**Về sản phẩm:** "cái này", "bản free", "gói pro", "cài hộ".

**Words to use:** máy của bạn, thư mục bạn chọn, link, cài hộ, đọc ảnh, gọi máy ở nhà từ điện thoại.
**Words to avoid:** giải pháp, tối ưu hóa, nâng tầm, đột phá, toàn diện, hệ sinh thái, "không chỉ... mà còn".

**Glossary:**

| Thuật ngữ | Nói với khách phổ thông |
|---|---|
| MCP | Chuẩn kết nối mà các app AI hỗ trợ sẵn |
| Allowed Roots | Thư mục bạn cho AI vào |
| Tunnel | Đường nối riêng từ app AI về máy bạn |
| Delegate | Giao cả kế hoạch cho agent trên máy tự chạy |
| Tool | Công cụ. Có 20, thêm Delegate là 21 |
| License Key | Giữ nguyên `License Key` trong hướng dẫn, không gọi trệch là "mã Pro" |
| Tunnel Token | Giữ nguyên `Tunnel Token` trong hướng dẫn, không gọi trệch là "token domain riêng" |

## Brand Values

Đề xuất, chờ chủ sản phẩm duyệt.

**1. Nói cả chỗ mình thua.** Bạn thấy cả bài đo mà đối thủ nhanh hơn.
*Costs us:* mất câu "nhanh nhất".

**2. Dùng thử trước, trả tiền sau.** Bạn tải bản Free về chạy trước khi mua.
*Costs us:* có người dùng Free mãi.

**3. Không đụng tài khoản AI của bạn.** Bạn không phải đưa mật khẩu, cookie hay token.
*Costs us:* phải theo giới hạn từng hãng đặt ra cho MCP.

**4. Chưa chắc thì nói chưa chắc.** Bạn không nghe lời hứa về VAT hay SLA trước khi có người xác nhận.
*Costs us:* chậm chốt đơn công ty.

**Where each one is enforced:**
1. `kb/02-benchmarks.md`, mục Transparent Trade-offs; bảng đo trên landing.
2. Link tải Free công khai trên landing.
3. `kb/00-product-truth.md`, mục Account safety.
4. `app/agent/product_facts.py`, mục Commercial terms.

## Brand Voice

| Thuộc tính | Nghĩa là | Không phải là | Câu mẫu có sẵn |
|---|---|---|---|
| Gần gũi | Nói như chỉ cho bạn bè | Suồng sã, chêm tiếng lóng mọi câu | "Nhắn một câu, máy tính tự làm" |
| Cụ thể | Có việc thật, con số thật | Liệt kê tính năng | "3 file PDF, lười mở từng cái để bấm máy tính" |
| Thẳng | Nói cả nhược điểm | Tự hạ thấp sản phẩm | "Hỏi thẳng đáp thật" |

**Tone by context:**
- Landing, social: xưng "mình", gọi "bạn", câu ngắn, có thể đùa nhẹ.
- Chat bán hàng: xưng "em", gọi "anh/chị", theo cách khách tự xưng.
- Bảo mật, giá, lỗi: bỏ đùa, nói sự thật trước rồi mới tới cách xử lý.
- Tiếng Anh: câu ngắn, giọng bình thường, dẫn về Telegram hoặc email.

**Never use:** xem mục 0.

## Proof Points

Luôn ghi "đo nội bộ" và ngày đo.

| Ý | Bằng chứng được dùng | Nguồn |
|---|---|---|
| Pro nhanh hơn Free | Tìm file 4,0×, tìm chữ 3,1×, kết nối lần đầu 7,2× (trung vị 30 lần, 12/12/2026) | `kb/02-benchmarks.md` §1 |
| Pro nhẹ hơn Free | 12,0 MB so với 135,1 MB RAM | như trên |
| Khởi động nhanh | 5,84 ms, đo bản Pro 1.2.2 ngày 19/12/2026 trên WSL2 | `COMPETITOR-BENCHMARK-RESULTS.md` |
| Rớt mạng tạm thời | License vẫn dùng được 72 giờ | `src/infra/update_checker.rs` |
| Chặn file bí mật | `.env`, `*.pem`, `*.key`, khóa SSH bị chặn mặc định ở tool file | `src/core/sandbox.rs` |
| Phạm vi thư mục | Chỉ thư mục được phép. Chưa cấu hình thì mặc định là cả thư mục Home, nên nhắc khách chọn thư mục riêng | `kb/00-product-truth.md` |

**Câu đúng về riêng tư:** "File nằm trên máy bạn, Local MCP không sao lưu ổ cứng về máy chủ riêng. Phần nội dung AI đọc sẽ đi qua kết nối mã hóa HTTPS tới đúng hãng AI bạn đang dùng." Không viết "dữ liệu không rời khỏi máy".

**Customers / Testimonials:** chưa có. Để trống.

## Trạng thái kết nối theo app AI

Xác nhận thực tế bởi chủ sản phẩm ngày 25/12/2026: **Claude, Gemini và ChatGPT đều dùng được bình thường tại Việt Nam**.

| App | Trạng thái tại Việt Nam | Dùng trong quảng cáo ở Việt Nam |
|---|---|---|
| Gemini | Dùng bình thường tại Việt Nam | Dùng trực tiếp làm ví dụ phổ thông & trên điện thoại |
| ChatGPT | Dùng bình thường tại Việt Nam | Dùng trực tiếp làm ví dụ phổ thông & công việc |
| Claude | Mọi gói (gói Free có 1 connector) | Dùng trực tiếp cho cả nhóm phổ thông lẫn kỹ thuật |
| Cursor, VS Code, Claude Desktop | Chạy cục bộ, không cần tunnel | Được, cho nhóm A |

## Goals

**Business goal:** chưa có con số. Cần chủ sản phẩm điền.
**Conversion action:** tải Free, hoặc bấm đăng ký Pro rồi nhắn Zalo.
**Đo được gì:** landing ghi `click_free`, `download_free_confirm`, `click_pro`, `pro_contact_primary`, `pro_contact_email`, `pro_copy_order`, `click_setup_addon`, theo nút và ngôn ngữ. Chưa ghi khách đến từ kênh nào và chưa nối với đơn đã trả tiền.
**Current metrics:** chưa lấy.

**Kênh liên hệ:** Zalo @khangnguyen81 (Việt), Telegram @khangnguyen81 (Anh), contacts@vietclans.org. Trang: https://local-mcp.vietclans.org

## Việc cần chủ sản phẩm quyết hoặc kiểm tra

1. Sửa câu duyệt trên landing VI/EN, `kb/` và `product_facts.py`, hoặc sửa nhãn 5 tool ghi.
2. ~~Thử Gemini, ChatGPT Plus và Claude trên tài khoản Việt Nam thật.~~ (Đã xác nhận ngày 25/12/2026: Gemini, ChatGPT và Claude đều dùng bình thường tại VN.)
3. ~~Đồng bộ landing bản Free về 1 lệnh.~~ (Đã cập nhật `local-mcp-marketing` VI/EN ngày 25/12/2026.)
4. Chọn nhóm khách chính cho 30 ngày tới.
5. Đo token cho tuyên bố x3, hoặc gỡ hẳn.

## Learnings

| Date | Learning | Evidence | Applies to | Status |
|---|---|---|---|---|
| | | | | |

## Changelog

- v1 (2026-12-25): Bản đầu, soạn từ code, kb, landing và benchmark. Khóa 7 câu quảng cáo chưa đứng vững.
- v1.1 (2026-12-25): Mở khóa trạng thái Gemini và ChatGPT tại Việt Nam theo xác nhận thực tế; đồng bộ bản Free 1 lệnh với landing VI/EN; làm mềm câu duyệt quyền, riêng tư và khóa nick; tách thông số RAM riêng cho nhóm kỹ thuật; thêm `License Key` và `Tunnel Token` vào Glossary.
