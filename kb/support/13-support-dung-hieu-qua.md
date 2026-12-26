---
title: Hỗ trợ kỹ thuật — Dùng Local MCP hiệu quả sau khi cài
lang: bilingual
category: support
---

# Hỗ trợ kỹ thuật — Dùng Local MCP hiệu quả sau khi cài

## Câu đầu tiên nên thử khi vừa kết nối xong
Mục đích là để khách thấy AI làm được việc thật trên máy mình ngay. Trước khi gõ, bật Local MCP trong khung chat:
- Gemini: gõ `@` rồi chọn app vừa đặt tên.
- ChatGPT, Claude: bật app hoặc connector từ nút `+`. Mỗi cuộc chat mới phải bật lại.
- Claude Desktop, Cursor, VS Code nối trực tiếp: không cần bật gì thêm, chỉ cần đã khởi động lại ứng dụng.

Câu mẫu, thay tên thư mục cho đúng máy khách:
- Thử kết nối: "Liệt kê các file trong thư mục Projects của tôi".
- Văn phòng: "Trong thư mục BaoCao, tìm các file có chữ 'quý 4', tóm tắt mỗi file 2 dòng".
- Lập trình: "Xem cây thư mục dự án này, cho biết nó chạy thế nào và file nào là điểm bắt đầu. Chưa sửa gì".
AI liệt kê đúng tên file có thật trên máy là đã chạy. AI trả lời chung chung thì nó chưa gọi Local MCP: kiểm tra lại bước bật app.

## Mẹo giúp AI trả lời nhanh, đúng và đỡ tốn token
- Chỉ mở đúng thư mục đang làm trong `MCP_ALLOWED_ROOTS`. Thư mục hẹp thì AI tìm nhanh hơn, ít lẫn, và an toàn hơn.
- Nói rõ đường dẫn và việc cần làm: "Đọc D:\DuAn\bang-gia.csv, tìm dòng sai định dạng ngày" tốt hơn "xem giúp file này".
- Loại file: Local MCP đọc thẳng file chữ (txt, md, csv, code); bản Pro đọc thêm ảnh PNG, JPEG, GIF, WebP. Excel, Word, PDF không có công cụ đọc riêng: xuất ra CSV hoặc file chữ trước, hoặc bảo AI thử chuyển đổi bằng lệnh terminal nếu máy có công cụ như Python.
- File dài: bảo AI tìm từ khóa trước rồi chỉ đọc đoạn quanh đó, thay vì đọc cả file.
- Việc cần nhiều file: nói luôn danh sách file trong một câu để AI đọc gộp một lượt. Bản Pro đọc gộp được tối đa 20 file và sửa tối đa 50 file mỗi lượt.
- Bảo AI nêu kế hoạch trước, đồng ý rồi mới cho sửa. Thêm câu "chưa sửa gì, chỉ nói sẽ làm gì".
- Xong một việc thì mở chat mới cho việc khác. Chat dài phải mang theo cả lịch sử nên vừa chậm vừa tốn.
- Trước khi cho AI sửa nhiều file: sao lưu, hoặc dùng git để quay lại được.
- Lệnh chạy lâu hơn 30 giây: bảo AI chạy ở chế độ nền.

## Tối ưu Claude Desktop với Local MCP
1. Nối trực tiếp kiểu stdio, không qua tunnel: ít chặng nên ít hỏng, địa chỉ không đổi. Mẫu cấu hình nằm ở tài liệu "Tunnel và kết nối ứng dụng AI".
2. Có `--env-file` trong cấu hình, nếu không danh sách thư mục cho phép quay về cả thư mục Home.
3. Thu hẹp `MCP_ALLOWED_ROOTS` về thư mục đang làm, rồi thoát hẳn và mở lại Claude Desktop.
4. Mỗi việc một cuộc chat, nêu rõ đường dẫn, bảo Claude nêu kế hoạch trước khi sửa.

## Dùng từ điện thoại
Thêm app một lần trên web rồi dùng cùng tài khoản trên điện thoại. Hợp với việc: hỏi nhanh nội dung một file ở nhà, nhờ tìm tài liệu, xem kết quả một việc đang chạy. Máy tính phải đang bật, không ngủ và có mạng, nên tắt chế độ tự ngủ khi cần dùng từ xa.

## Delegate: giao việc dài cho agent chạy nền (chỉ bản Pro, tắt sẵn)
Hợp với việc lập trình nhiều bước: bàn kế hoạch với AI trên web, lưu thành file kế hoạch trong dự án, rồi bảo AI giao file đó cho agent trên máy làm tiếp.
- Cần cài và đăng nhập sẵn agent (ví dụ `agy`) trên máy, rồi bật trong trình cài đặt `setup`.
- Bật xong phải khởi động lại server, và để ứng dụng AI nhận tool mới: Gemini thì gỡ app rồi thêm lại cùng địa chỉ.
- Kiểm tra: bảo AI "gọi delegate với action check".
- Nói rõ với khách trước khi bật: agent chạy không hỏi duyệt từng bước và KHÔNG bị giới hạn bởi `MCP_ALLOWED_ROOTS` hay `MCP_DENY_PATHS`. Chỉ bật khi khách hiểu và chấp nhận điều đó, trên dự án có sao lưu hoặc dùng git.
- Danh sách agent và tính năng mới nhất: {{hot:features}}
