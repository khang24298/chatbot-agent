---
title: Câu hỏi thường gặp (FAQ Tiếng Việt)
lang: vi
category: faq
---

# FAQ — Câu hỏi thường gặp về Local MCP (Tiếng Việt)

## Local MCP là gì và hoạt động ra sao?
Local MCP là cầu nối chuẩn **MCP (Model Context Protocol)** chạy ngay trên máy tính của bạn. Bạn kết nối link HTTPS riêng (có API key) vào Gemini, ChatGPT, Claude, Perplexity, Cursor, VS Code Copilot, Windsurf hoặc Antigravity. Khi bạn nhắn trong khung chat, AI gọi về máy bạn qua đường hầm HTTPS mã hóa để đọc/sửa file, tìm chữ (`grep`), chụp màn hình hoặc chạy lệnh terminal (bao gồm giải nén qua terminal) trong đúng thư mục bạn cho phép (**Allowed Roots**).

Điểm lợi chính: AI chỉ đọc đúng đoạn cần xem thay vì bạn copy-paste nguyên file dài lên chat, giúp đỡ đốt token/quota hơn.

## Local MCP giúp được gì cho công việc của tôi?
AI làm việc thẳng với file trên máy, không phải tải lên hay chép dán từng đoạn. Ví dụ theo từng việc:
- **Văn phòng, kế toán:** tìm một hợp đồng hay con số trong cả thư mục, tóm tắt nhiều file chữ hoặc CSV, đổi tên và sắp xếp file hàng loạt. Đọc ảnh hóa đơn, ảnh chụp thì cần bản Pro. File Excel, Word, PDF chưa đọc trực tiếp được: xuất ra CSV hoặc file chữ trước, hoặc để AI thử chuyển đổi bằng lệnh terminal nếu máy có công cụ phù hợp như Python.
- **Marketing, SEO, nội dung:** đọc cả thư mục bài viết để rà lỗi, giữ giọng thống nhất, viết lại hàng loạt tiêu đề và mô tả rồi lưu thẳng vào file.
- **Lập trình:** đọc dự án, tìm chỗ gây lỗi, sửa nhiều file một lượt, chạy lệnh kiểm tra. Bản Pro giao được việc dài cho agent chạy nền.
- **Hay đi ngoài:** từ điện thoại hỏi nội dung file đang nằm ở máy nhà hoặc máy công ty, miễn là máy đó đang bật và có mạng.

Cách biết có hợp hay không: tải bản Free, chọn một thư mục thật và nhờ AI làm đúng một việc đang phải làm tay.

## Dùng Local MCP có bị khóa tài khoản (ban acc) không?
Local MCP được xây dựng hoàn toàn theo **tiêu chuẩn mở MCP (Model Context Protocol)** — chính các nhà cung cấp AI lớn (Google Gemini, Anthropic Claude, OpenAI ChatGPT, Perplexity, Cursor, VS Code Copilot...) đã hỗ trợ và cho phép chính thức trong chính sách cũng như phần Cài đặt của họ (**Gemini Connected Apps**, **Claude Custom Connectors**, **ChatGPT Developer Mode**).

Local MCP kết nối đúng cửa MCP chính thức đó, **không** xin mật khẩu, cookie hay OAuth token tài khoản AI, **không** dùng extension lậu hay can thiệp DOM. Bản thân việc kết nối và sử dụng Local MCP là hợp lệ theo chuẩn của hãng — bạn chỉ cần **không sử dụng MCP sai cách** (không lạm dụng spam tự động quá mức hoặc dùng vào các hành vi vi phạm điều khoản của nền tảng AI).

## Bản Free khác bản Pro chỗ nào? Nên chọn gói nào?
- **Bản Free (0đ):** Tải chính thức từ Google Drive (`https://drive.google.com/drive/folders/1fnvcxOPQbVxmCTtjX50r3cSphUkPdaoF?usp=sharing`), gồm bản Windows, macOS và Linux. Phù hợp để **dùng thử trước**. Nhược điểm: tốc độ chậm hơn (bản cũ), hạn chế tính năng, **không đọc được ảnh**, **không có sẵn domain HTTPS siêu tốc**, cần tự cài và tự mở tunnel (~15–30 phút nếu quen).
- **Bản Pro (20.000đ/tháng/máy):** Bản hiện tại tối ưu tốc độ **nhanh hơn 3–5 lần**, nhẹ máy (~12 MB RAM theo đo nội bộ Rust vs Node của Local MCP), có sẵn **domain HTTPS siêu tốc cấp riêng**, **hỗ trợ đọc ảnh**, quản lý chạy ngầm mượt, cập nhật tính năng liên tục (1 lệnh giữ nguyên cấu hình `.env`), khóa bảo mật cả file lẫn lệnh terminal, và **Delegate** giao việc dài cho agent chạy nền tiết kiệm đến **x3 token**.
  - *Danh sách tính năng Pro hiện hành & cập nhật mới nhất:* {{hot:features}} {{hot:changelog}}
- **Dịch vụ hỗ trợ setup riêng (100.000đ/máy, trả 1 lần):** Áp dụng độc lập cho **cả Free lẫn Pro**, cài đặt A–Z tầm 10 phút.

## Local MCP Pro có gói năm không? Giá gói năm bao nhiêu?
Có. **Pro theo năm: 200.000đ/năm/máy**, trả một lần, dùng **13 tháng** (12 tháng cộng 1 tháng tặng) và **tặng kèm gói Skill Memory**. Trả theo tháng đủ 13 tháng hết 260.000đ, nên gói năm lợi 60.000đ. Gói tháng vẫn là 20.000đ/tháng/máy.

Gói Skill Memory gồm hai hệ: System 1 phản xạ nhanh, System 2 nhớ lâu và nghĩ sâu (giữ tài liệu dài hạn, suy luận kỹ cho việc khó). Gói này chỉ tặng khi mua gói năm và được gửi thủ công sau khi thanh toán.

## Tính năng Delegate (giao việc cho Agent chạy ngầm) hoạt động ra sao? Sao lại tiết kiệm đến x3 token?
Delegate là tính năng **chỉ có ở bản Pro**. Thay vì để Gemini Web hoặc app điện thoại tự gọi từng thao tác lẻ và nhồi toàn bộ log vào khung chat (rất tốn token), bạn chốt file kế hoạch rồi giao thẳng cho agent cục bộ trên máy tự thực hiện nền.

- Bot tự theo dõi tiến độ (`status`), dừng lại hỏi bạn khi cần xác nhận (`needs_input` → trả lời qua `reply`), và có thể tiếp tục/xem lại log ngay cả khi mở cuộc chat mới.
- **Cần biết trước khi bật:** Delegate tắt sẵn. Khi bật, agent chạy không hỏi duyệt từng bước và **không bị giới hạn bởi Allowed Roots hay danh sách chặn** của Local MCP. Chỉ nên bật trên dự án có sao lưu hoặc dùng git, khi bạn chấp nhận điều đó.
- Kết hợp với tối ưu đầu ra siêu gọn (đọc gộp nhiều file theo dòng, sửa nhiều file 1 lượt, tự cắt gọn log dài), lượng token tiêu thụ trên chat web giảm đến **x3 lần** so với cách dùng cũ. Danh sách các agent hỗ trợ xem tại {{hot:features}}.

## Mua gói Pro và thanh toán như thế nào? Có kích hoạt tự động không?
Hiện tại **chưa có thanh toán tự động hay kích hoạt tức thì**. Link tải bản Pro không công khai. Để đăng ký Pro (20k/tháng/máy, hoặc 200k/năm/máy dùng 13 tháng) hoặc đặt hỗ trợ setup (100k/máy một lần), bạn nhắn **Telegram `@khangnguyen81`** (hoặc email `contacts@vietclans.org`), thanh toán qua **QR thủ công**.

## Tải bản Free ở đâu? Có link GitHub không?
Link tải chính thức duy nhất của bản Free là thư mục **Google Drive**: `https://drive.google.com/drive/folders/1fnvcxOPQbVxmCTtjX50r3cSphUkPdaoF?usp=sharing`.

Repo mã nguồn của Local MCP là **private** và không có giấy phép mã nguồn mở (không phải open source), nên không dùng GitHub làm link tải công khai.

## Có video hướng dẫn cài đặt không?
Có ạ. **Video hướng dẫn cài đặt đều đã có sẵn trong link Google Drive của cả bản Miễn phí (Free) lẫn bản Pro rồi.**

Bạn chỉ cần truy cập vào link Drive tương ứng (bản Free: `https://drive.google.com/drive/folders/1fnvcxOPQbVxmCTtjX50r3cSphUkPdaoF?usp=sharing`; bản Pro: link Drive riêng nhận sau khi đăng ký) để xem video và làm theo là được. Nếu cần hỗ trợ thêm trong quá trình cài, bạn cứ báo lại để em hỗ trợ qua **Telegram `@khangnguyen81`** hoặc `contacts@vietclans.org` (hoặc đặt dịch vụ hỗ trợ setup riêng 100.000đ/máy nếu muốn cài A–Z).

## Có dùng được trên điện thoại không?
Được. Bạn chỉ cần dán link Local MCP (`https://<domain>/?key=<MCP_URL_API_KEY>`) **một lần** vào tài khoản AI trên web (ví dụ Gemini hoặc Claude), nó sẽ tự đồng bộ sang app điện thoại iOS/Android dùng cùng tài khoản đó. Điều kiện: máy tính cài Local MCP ở nhà hoặc công ty phải **đang bật và có mạng**.

## Chỉ dùng AI trên chính máy này thì có cần tunnel hay domain không?
**Không cần.** Ứng dụng AI cài trên cùng máy và hỗ trợ MCP kiểu **stdio** (Claude Desktop, Claude Code, Cursor, VS Code, Windsurf, Gemini CLI, LM Studio...) tự bật Local MCP và nối thẳng: không cần link, tunnel, domain hay mở cổng mạng. Cả bản Free và Pro đều dùng được cách này.

- **Không dùng được cách nối thẳng:** Gemini web, ChatGPT web, Claude web và app điện thoại. Các AI này gọi từ máy chủ của hãng nên vẫn cần địa chỉ HTTPS.
- **Tốc độ:** đọc file nhỏ nhanh hơn HTTP một chút, tìm kiếm và chạy lệnh thì tương đương.
- **Dữ liệu:** nội dung AI đọc vẫn được gửi tới hãng AI bạn đang dùng, trừ khi bạn chạy model ngay trên máy.
- **License Pro:** vẫn cần mạng để kiểm tra, mất mạng thì dùng tiếp tối đa 72 giờ.
- Có thể dùng cả hai cách cùng lúc: nối thẳng cho ứng dụng trên máy, link HTTPS cho web và điện thoại.

## File cá nhân có an toàn không? AI có hỏi trước khi sửa/xóa/chạy lệnh không?
- File gốc nằm trên máy bạn, không upload cả ổ cứng lên server trung gian.
- Local MCP chỉ mở **Allowed Roots** bạn chọn (mặc định là thư mục Home nếu chưa cấu hình). Wizard có tick sẵn chặn `.ssh`, `.aws`, dữ liệu trình duyệt (bạn có thể bỏ tick).
- **Lưu ý bảo mật quan trọng:** File secret bị chặn ở các tool file (ghi, xóa, di chuyển, sao chép) và từ **v1.2.5** lệnh terminal cũng được kiểm tra cú pháp theo Allowed Roots, danh sách chặn và file bí mật. Tuy nhiên, kiểm tra theo cú pháp lệnh không thể đảm bảo chặn mọi cách lách lệnh phức tạp — nếu không cần shell hoặc chụp màn hình, bạn nên tắt bớt tool đó để cách ly chặt nhất.
- **Hỏi duyệt trước khi sửa, xóa file hoặc chạy lệnh:** do **ứng dụng AI bạn dùng quyết định**, tùy cài đặt của ứng dụng đó; bản thân Local MCP không có bước hỏi duyệt riêng. Xóa file và chạy lệnh terminal được gắn nhãn có rủi ro nên ứng dụng thường hỏi, còn tạo và sửa file thường chạy luôn. Để yên tâm: chỉ mở thư mục cần dùng, sao lưu file quan trọng (hoặc dùng git), và tắt chạy lệnh nếu không cần.

## Local MCP có thay thế được Antigravity hay Claude Code không?
Không. Local MCP giúp AI web/app (Gemini, ChatGPT, Claude...) có "tay chân" để thao tác file trên máy bạn, rất tiện khi đi xa hoặc muốn tận dụng gói chat web đang trả tiền. Nó **không** thay thế các agent harness chuyên dụng như Antigravity hay Claude Code — mà ở bản Pro (v1.2.5), tính năng **Delegate** cho phép AI web **giao việc trực tiếp** cho Antigravity chạy ngầm trên máy bạn.

## Có bao nhiêu người dùng / sao GitHub rồi?
Hiện chưa có số liệu công khai về số lượng người dùng, sao GitHub hay doanh thu. Local MCP không tự bịa số liệu thống kê hay testimonial.

## Khi mất mạng tạm thời thì bản Pro có dừng ngay không?
Với bản prebuilt có license guard, nếu mất kết nối tạm thời máy vẫn dùng tiếp được trong **72 giờ** offline grace. (Tất nhiên để AI trên web gọi từ xa về máy thì máy vẫn cần có internet.)
