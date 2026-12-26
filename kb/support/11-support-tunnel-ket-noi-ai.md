---
title: Hỗ trợ kỹ thuật — Tunnel và kết nối ứng dụng AI
lang: bilingual
category: support
---

# Hỗ trợ kỹ thuật — Tunnel và kết nối ứng dụng AI

## Tìm chỗ hỏng bằng hai lần kiểm tra /health
1. Trên máy chạy Local MCP, mở trình duyệt: `http://localhost:8123/health`
2. Từ máy hoặc điện thoại bất kỳ: `https://<địa chỉ public>/health`

- Bước 1 không trả lời: server chưa chạy hoặc chạy ở cổng khác. Bật lại server, xem cổng in ra lúc khởi động.
- Bước 1 được, bước 2 lỗi: hỏng ở tunnel.
- Cả hai đều được mà AI không kết nối: sai key trong địa chỉ hoặc sai cấu hình trong ứng dụng AI.

`/health` không cần key nên khách gửi kết quả được, miễn là không gửi kèm địa chỉ có `?key=`.

## Địa chỉ public báo lỗi 502, 530 hoặc 1033 (Cloudflare)
- Lỗi 1033 hoặc 530: tunnel không chạy hoặc chưa nối được với Cloudflare. Bật lại tunnel.
- Lỗi 502: tunnel đang chạy nhưng không gọi được server trên máy. Kiểm tra `http://localhost:8123/health`; server tắt thì bật lại.
- 502 mà server vẫn chạy: có thể server đang ở cổng khác. Khi cổng 8123 bận, trình cài đặt tự chọn cổng 8124 trở lên, trong khi địa chỉ cố định của bản Pro trỏ về 8123. Xem dòng `PORT` trong `.env`. Nếu khác 8123, cách sửa là đưa server về 8123: tắt chương trình đang chiếm cổng 8123, sửa thành `PORT=8123`, khởi động lại server. Chạy lại `setup`, dán lại token hay cài lại tunnel KHÔNG sửa được lỗi này, vì cổng mà địa chỉ cố định trỏ tới do người bán cấu hình. Khách bắt buộc phải dùng cổng khác thì chuyển người phụ trách.

## Cài hoặc bật lại tunnel cố định của bản Pro
Cần Tunnel Token do người bán gửi (chuỗi bắt đầu bằng `eyJ`). Có hai cách, dùng một cách là đủ:
- Trong trình cài đặt, bước 2, chọn tunnel cố định và dán token. Khi đó tunnel chạy cùng server, log có dòng `Cloudflare Named Tunnel connected!`.
- Dùng script đi kèm gói cài, tunnel thành dịch vụ chạy nền:
  - Windows: nhấp đúp `install-cloudflare-tunnel.cmd`, bấm Yes khi hỏi quyền Administrator.
  - macOS: nhấp đúp `install-cloudflare-tunnel.command`.
  - Linux, WSL: `cd ~/local-mcp && ./install-cloudflare-tunnel.sh`

Kiểm tra dịch vụ tunnel cài bằng script:
- Windows: `Get-Service cloudflared`
- macOS: `sudo launchctl list | grep cloudflared`. Cột đầu là dấu `-` nghĩa là dịch vụ đã dừng dù vẫn hiện tên.
- Linux: `systemctl status cloudflared`

WSL chưa bật systemd thì cách đơn giản là chạy script bản Windows, tunnel vẫn gọi được server trong WSL qua `localhost:8123`.

Token hỏng, mất token hoặc cần đổi địa chỉ public: chuyển người phụ trách.

## Tunnel tạm (quick tunnel): hôm qua được, hôm nay không
Địa chỉ dạng `https://....trycloudflare.com` là tạm thời và đổi sau mỗi lần chạy lại tunnel. Lấy địa chỉ mới trong cửa sổ server hoặc log, ở dòng `Link dán vào AI Web`, rồi thay trong cài đặt của ứng dụng AI. Muốn địa chỉ không đổi thì dùng tunnel cố định: tên miền riêng trên Cloudflare, tên miền tĩnh của ngrok, hoặc địa chỉ đi kèm bản Pro.

## Địa chỉ kết nối dán vào ứng dụng AI
Mặc định: `https://<domain>/?key=<MCP_URL_API_KEY>`
Trên chính máy chạy Local MCP: `http://localhost:8123/?key=<MCP_URL_API_KEY>`
- Chọn No authentication / None, vì key đã nằm trong địa chỉ. Không điền ô OAuth.
- Dán cả địa chỉ, không thừa khoảng trắng hay xuống dòng. Không dùng `/sse`.
- Địa chỉ dạng cũ có `/mcp?key=` vẫn chạy, khách đang dùng được thì không cần đổi.
- Dùng `MCP_URL_API_KEY`, không phải `MCP_API_KEY`.

Xem lại key trên máy khách (khách tự xem, không gửi qua chat):
- Windows, trong thư mục cài: `Select-String '^MCP_URL_API_KEY=' .env`
- macOS, Linux: `grep '^MCP_URL_API_KEY=' .env`

## Gemini trên web và điện thoại
1. Mở `gemini.google.com` trên trình duyệt máy tính, vào Settings, Connected Apps. Không thấy thì mở Personal Intelligence trước.
2. Ở Custom apps, chọn Add a custom app, đặt tên và dán địa chỉ MCP.
3. Trong khung chat gõ `@` rồi chọn tên app vừa đặt.

Không thêm được hoặc app không phản hồi:
- Phải là tài khoản Google cá nhân, không phải tài khoản công ty hay trường học.
- Phải bật Keep Activity. Tắt mục này thì app tùy chỉnh ngừng hoạt động mà không báo.
- Tính năng có thể chưa mở ở một số nước hoặc độ tuổi.

Điện thoại không thấy app: thêm app trên web trước, dùng cùng tài khoản, đóng hẳn ứng dụng rồi mở lại.

Developer Mode của Gemini: Gemini cũng có Developer Mode, ở `gemini.google.com/devmode`, khác với Developer mode của ChatGPT. Thêm app bình thường qua Connected Apps thì không cần tới nó. Nó có nút Sync schema để Gemini đọc lại danh sách tool sau khi cập nhật Local MCP, thay cho cách gỡ app rồi thêm lại. Tính năng được mở dần nên tài khoản này có mà tài khoản khác chưa thấy là bình thường.

## ChatGPT
Cần gói trả phí có Developer mode.
1. Settings, Apps, Advanced settings, bật Developer mode.
2. Create app, dán địa chỉ MCP, chọn No authentication, tích ô tin cậy ứng dụng.
3. Trong mỗi cuộc chat phải bật app từ nút `+`. Chỉ bật trong Settings là chưa đủ.

## Claude trên web, desktop và điện thoại (connector)
1. Settings (hoặc Customize), Connectors, Add custom connector.
2. Dán địa chỉ MCP, để trống các ô OAuth.
3. Trong khung chat bật connector từ nút `+`.

Claude gọi từ máy chủ của họ nên phải dùng địa chỉ public `https://`, không dùng `localhost`. Gói Free của Claude chỉ thêm được một connector tùy chỉnh. Tài khoản Team/Enterprise phải nhờ Owner thêm.

## Claude Desktop chạy trực tiếp trên máy (stdio), không cần tunnel
Mẫu cho bản Pro trên Windows, bản Free xem mục dưới. Mở Settings, Developer, Edit Config, thêm vào `claude_desktop_config.json`:
`{"mcpServers":{"local-filesystem":{"command":"C:\\local-mcp\\local-mcp-server.exe","args":["--stdio","--env-file","C:\\local-mcp\\.env"]}}}`
macOS, Linux: đổi thành đường dẫn đầy đủ như `/Users/ten/local-mcp/local-mcp-server`, không dùng `~`.
- Thiếu `--env-file` hoặc sai đường dẫn `.env` thì server không đọc được License Key và báo `LICENSE_MISSING`; danh sách thư mục cho phép cũng quay về mặc định là cả thư mục Home.
- Trên Windows, mỗi dấu `\` trong file JSON phải viết thành `\\`.
- Sửa xong phải thoát hẳn Claude Desktop rồi mở lại.
- Log của Claude Desktop: Windows `%APPDATA%\Claude\logs`, macOS `~/Library/Logs/Claude`.

## Ứng dụng khác chạy trực tiếp trên máy (stdio)
Cùng lệnh và tham số như Claude Desktop ở trên, chỉ khác file cấu hình:
- Claude Code: `claude mcp add local-mcp -- <đường dẫn local-mcp-server> --stdio --env-file <đường dẫn .env>`
- Cursor: file `~/.cursor/mcp.json`, khóa `mcpServers`, trường `command` và `args`.
- VS Code: file `.vscode/mcp.json`, khóa `servers`, thêm `"type": "stdio"`.
- Gemini CLI: file `~/.gemini/settings.json`, khóa `mcpServers`, trường `command` và `args`.
Ứng dụng tự bật và tắt Local MCP, không cần chạy server trước. Gemini web, ChatGPT web, Claude web và app điện thoại không dùng được cách này.

## Bản Free nối trực tiếp (stdio)
Cần Node.js 20.12 trở lên. `command` là `node`, `args` lần lượt là: đường dẫn đầy đủ tới `app/server.mjs` trong thư mục bản Free, `--stdio`, `--env-file`, đường dẫn đầy đủ tới `.env`.
- `start.ps1` và `start.sh` luôn chạy HTTP. Tùy chọn `--local-only` chỉ tắt tunnel, không chuyển sang stdio.
- Luôn kèm `--env-file`. Thiếu nó thì danh sách thư mục nhạy cảm bị chặn (`MCP_DENY_PATHS`) không được áp dụng.

## Cursor, VS Code, Antigravity, Claude Code qua localhost
Server đang chạy thì dùng địa chỉ `http://localhost:8123/?key=<MCP_URL_API_KEY>`, không cần header. Muốn để key ngoài địa chỉ thì dùng `http://localhost:8123/` với header `Authorization: Bearer <MCP_API_KEY>`; hai key này khác nhau. Tên trường khác nhau theo ứng dụng, sai tên là ứng dụng không nhận:
- Cursor: file `~/.cursor/mcp.json`, trong `mcpServers`, trường `url`. Khởi động lại Cursor.
- VS Code: file `.vscode/mcp.json`, khóa ngoài cùng là `servers` (không phải `mcpServers`), có `"type": "http"` và `url`.
- Antigravity: file `~/.gemini/config/mcp_config.json`, trường `serverUrl`.
- Gemini CLI: file `~/.gemini/settings.json`, trường `httpUrl`.
- Claude Code: `claude mcp add --transport http local-fs "http://localhost:8123/?key=<MCP_URL_API_KEY>"`

## AI hỏi quyền liên tục hoặc không hỏi quyền
Việc hiện hộp hỏi Allow là do ứng dụng AI quyết định, dựa trên nhãn của từng tool. Ở bản 1.2.6, xóa file, chạy lệnh và giao việc cho agent được đánh dấu là có rủi ro nên ứng dụng thường hỏi. Đọc, tạo và sửa file thường chạy luôn không hỏi.
- Không có cấu hình nào của Local MCP tắt được hộp hỏi của Gemini hay ChatGPT.
- Gemini vẫn hỏi theo nhãn cũ sau khi cập nhật: gỡ app rồi thêm lại cùng địa chỉ, mở chat mới.
- Khách lo AI sửa nhầm: chỉ cho phép đúng thư mục cần dùng, sao lưu hoặc dùng git, và có thể đặt `MCP_ENABLE_SHELL=false` để tắt chạy lệnh.
