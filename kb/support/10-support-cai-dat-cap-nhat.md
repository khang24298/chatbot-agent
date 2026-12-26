---
title: Hỗ trợ kỹ thuật — Cài đặt, khởi động, cập nhật
lang: bilingual
category: support
---

# Hỗ trợ kỹ thuật — Cài đặt, khởi động, cập nhật

## Local MCP hoạt động thế nào (để tìm chỗ hỏng)
Yêu cầu đi qua 5 chặng, hỏng chặng nào thì sửa chặng đó:
1. Server `local-mcp-server` chạy trên máy khách, mặc định ở `http://localhost:8123`.
2. Tunnel (Cloudflare hoặc loại khác) đưa server ra địa chỉ public dạng `https://...`. Chỉ cần cho AI trên web và điện thoại. Ứng dụng trên máy (Claude Desktop, Cursor, VS Code) không cần tunnel.
3. Địa chỉ kết nối có dạng `https://<domain>/?key=<MCP_URL_API_KEY>`, và key phải khớp `MCP_URL_API_KEY` trong `.env`.
4. Ứng dụng AI đã thêm địa chỉ MCP và đã bật app/connector trong khung chat.
5. Thư mục AI muốn mở phải nằm trong `MCP_ALLOWED_ROOTS`.

Máy tính chạy Local MCP phải đang bật, không ngủ và có mạng.

## Bản Free và bản Pro khác nhau khi hỗ trợ
- Hướng dẫn chi tiết dưới đây viết theo bản Pro 1.2.6. Lệnh `local-mcp-server setup`, `update`, `restart` và các lỗi `LICENSE_...` là của bản Pro.
- Bản Free là bản cũ hơn, cài theo video trong thư mục Google Drive của bản Free, khách tự mở tunnel và không có License Key. Bản Free không đọc được ảnh.
- Cách kiểm tra chung cho cả hai bản: `/health`, tunnel, key trong địa chỉ, thư mục cho phép.
- Khách Free cần lệnh cụ thể mà tài liệu không có thì nhờ khách xem video trong thư mục Drive, chưa được nữa thì chuyển người phụ trách.

## Cài lần đầu trên Windows (Pro)
1. Chuột phải file `.zip`, chọn Extract All. Chuyển thư mục chứa `local-mcp-server.exe` thành `C:\local-mcp`. Không chạy trực tiếp trong file zip.
2. Nhấp đúp `C:\local-mcp\local-mcp-server.exe`. Chưa có `.env` thì trình cài đặt tự mở.
3. Làm theo 3 bước trên màn hình: chọn thư mục cho AI dùng; nhập License Key và chọn kiểu tunnel; kiểm tra rồi bấm Enter để chạy.

Kiểm tra trong PowerShell:
`Invoke-RestMethod http://localhost:8123/health`
Thấy `status: ok` là server đã chạy.

## Cài lần đầu trên macOS và Linux (Pro)
1. Giải nén vào thư mục cố định `~/local-mcp`.
2. Cấp quyền chạy và mở:
`cd ~/local-mcp`
`chmod +x local-mcp-server`
`./local-mcp-server`
3. Làm theo 3 bước của trình cài đặt.

Kiểm tra:
`curl http://localhost:8123/health`
Thấy `"status":"ok"` là được.

Chọn đúng gói: Mac M1 trở lên dùng `macos-arm64`, Mac Intel dùng `macos-x64`. Báo `Permission denied` khi chạy là thiếu bước `chmod +x`. Báo `cannot execute binary file` hoặc `Exec format error` là tải nhầm gói cho loại chip khác.

## Mở lại trình cài đặt để đổi cấu hình (Pro)
- Windows: `C:\local-mcp\local-mcp-server.exe setup`
- macOS, Linux: `~/local-mcp/local-mcp-server setup`

Trình cài đặt giữ giá trị cũ và tự sao lưu file cũ thành `.env.bak-<ngày giờ>` cạnh `.env`. Trên bản mới hơn 1.2.6, lệnh này có thể mở một trang cấu hình trong trình duyệt ở `http://127.0.0.1:8000` thay cho màn hình terminal; các mục cần điền vẫn như vậy.

Sửa tay file `.env` cũng được, nhưng phải khởi động lại server thì mới có tác dụng.

## Khởi động lại server (Pro)
- Windows: `C:\local-mcp\local-mcp-server.exe restart`
- macOS, Linux, WSL: `~/local-mcp/local-mcp-server restart`

Ứng dụng AI tự bật server (cấu hình kiểu stdio trong Claude Desktop, Cursor) thì phải thoát hẳn ứng dụng rồi mở lại, lệnh restart không làm thay được.

## Server tắt khi đóng cửa sổ hoặc khởi động lại máy
Server đang chạy trong cửa sổ terminal thì đóng cửa sổ là tắt. Cần cài tự chạy khi mở máy theo mục 5 "Tự chạy khi mở máy" trong file `README-VI.md` đi kèm gói cài:
- Windows: Task Scheduler, tên tác vụ `LocalMCPServer`. Không dùng Windows Service vì sẽ mất tính năng chụp màn hình.
- macOS: LaunchAgent `com.local-mcp.server`.
- Linux: `systemd --user`, tên dịch vụ `local-mcp.service`.

Kiểm tra tác vụ trên Windows:
`Get-ScheduledTask -TaskName "LocalMCPServer" | Get-ScheduledTaskInfo`
`LastTaskResult` là `267009` nghĩa là đang chạy, `267011` là chưa từng chạy. `0` mà không có tiến trình `local-mcp-server` nghĩa là server đã tắt ngay sau khi bật, cần xem log.

## Xem log ở đâu
- Thư mục `logs` cạnh file chạy: file `local-mcp-<ngày>.log`.
- Windows chạy bằng Task Scheduler: `C:\local-mcp\server.err.log` và `C:\local-mcp\server.log`.
`Get-Content "C:\local-mcp\server.err.log" -Tail 30`
- macOS dùng LaunchAgent: `~/local-mcp/server.log`
- Linux dùng systemd: `journalctl --user -u local-mcp.service -n 50`
- Lần khởi động lại do `update` hoặc `restart`: file `restart.log` cạnh file chạy.

Nhờ khách gửi vài dòng cuối hoặc chụp màn hình phần lỗi, và che key trước khi gửi.

## Cập nhật bản mới (Pro)
- Windows: `C:\local-mcp\local-mcp-server.exe update`
- macOS, Linux, WSL: `~/local-mcp/local-mcp-server update`
- Chỉ xem có bản mới không: thêm `--check`. Xem phiên bản đang dùng: `local-mcp-server --version`.

Lệnh tự tải, kiểm tra file, thay bản mới và khởi động lại server.

Kết quả lệnh `update`:
- `Already up to date`: đang dùng bản mới nhất.
- `Server is running version ...`: xong.
- `No running server found`: server đang tắt, bật lại là dùng bản mới.
- `SHA-256 mismatch`: file tải về bị lỗi, bản cũ vẫn giữ nguyên. Chạy lại; vẫn lỗi thì chuyển người phụ trách.
- `license rejected` hoặc `The update server rejected the license`: xem phần lỗi license.
- `MCP_LICENSE_KEY and MCP_URL_API_KEY must both be set`: không tìm thấy `.env` hoặc `.env` thiếu key. Chạy lệnh ngay trong thư mục cài, hoặc thêm `--env-file <đường dẫn .env>`.
- `Restart failed` hoặc `/health did not answer`: đã cập nhật nhưng chưa bật lại được. Bật server lại bằng tay rồi xem log.

## Lỗi xuất hiện sau khi cập nhật (Pro)
- AI báo `Session not found`: mở chat mới. Nếu hay bị lại, thêm dòng `MCP_STATELESS=true` vào `.env` rồi khởi động lại.
- Lệnh `update` và `setup` ghi lại `.env` theo mẫu mới. Key, thư mục, cổng và tunnel được giữ, nhưng dòng tự thêm tay như `MCP_STATELESS`, `MCP_LOG_...`, `MCP_TLS_...` bị bỏ. Mở file `.env.bak-<ngày giờ>` mới nhất để chép lại dòng còn thiếu, rồi khởi động lại.
- macOS: chụp màn hình trắng hoặc lỗi sau cập nhật thì tắt rồi bật lại quyền Screen Recording cho Local MCP.
- Gemini không thấy tool mới: gỡ app trong Connected Apps rồi thêm lại cùng địa chỉ, sau đó mở chat mới.
- Thay đổi mới nhất theo từng bản cập nhật và lỗi nóng gần đây: {{hot:changelog}} {{hot:known-issues}}
