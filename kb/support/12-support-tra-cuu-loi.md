---
title: Hỗ trợ kỹ thuật — Tra cứu thông báo lỗi
lang: bilingual
category: support
---

# Hỗ trợ kỹ thuật — Tra cứu thông báo lỗi

## Lỗi 401, 403 khi kết nối
- `401 Missing Authorization header or key parameter`: địa chỉ bị mất phần `?key=...`. Dán lại cả địa chỉ, đúng dạng `https://<domain>/?key=<MCP_URL_API_KEY>`. Có ứng dụng tự cắt phần sau dấu `?`, khi đó cần ứng dụng cho nhập header `Authorization: Bearer`.
- `403 Invalid API key`: có key nhưng sai. AI trên web dùng `MCP_URL_API_KEY` trong địa chỉ; ứng dụng gửi header dùng `MCP_API_KEY`. Hai key này khác nhau và hay bị nhầm. Kiểm tra thừa khoảng trắng, và khởi động lại server nếu vừa đổi `.env`.

## Lỗi 404 Session not found
Server vừa khởi động lại nên phiên cũ hết hiệu lực. Mở chat mới. Hay bị lại thì thêm `MCP_STATELESS=true` vào `.env` rồi khởi động lại server. Lỗi quay lại sau khi cập nhật thường do dòng này bị bỏ khi `.env` được ghi lại, chỉ cần thêm lại.

## Lỗi license (chỉ bản Pro)
AI báo `LICENSE_REVOKED` thì xem mã đi kèm để biết nguyên nhân:
- `LICENSE_MISSING`: `.env` thiếu `MCP_LICENSE_KEY` hoặc `MCP_URL_API_KEY`, đang đặt `MCP_NO_AUTH=true`, hoặc cấu hình Claude Desktop thiếu `--env-file`. Chạy lại `setup` để nhập, rồi khởi động lại.
- `LICENSE_INVALID`: License Key sai. Kiểm tra dán thừa hoặc thiếu ký tự.
- `LICENSE_UNVERIFIED`: chưa xác thực được lần nào, hoặc hơn 72 giờ không kết nối được máy chủ license. Kiểm tra mạng, VPN, tường lửa. Có mạng lại là tự chạy tiếp.
- `LICENSE_KEY_MISMATCH`: `MCP_URL_API_KEY` khác key đã đăng ký, thường do đổi key, tạo key mới khi cài lại, hoặc chuyển máy. Khôi phục key cũ từ file `.env.bak-<ngày giờ>` rồi khởi động lại. Không còn key cũ hoặc đổi máy thì chuyển người phụ trách để reset liên kết.
- `LICENSE_EXPIRED` hoặc đi kèm `LICENSE_REVOKED`: chuyển người phụ trách để gia hạn hoặc mở lại.

Sau khi được gia hạn hoặc mở lại, chạy lệnh `restart` để kiểm tra lại ngay.

## Lỗi UPDATE_REQUIRED (Pro)
Có bản cập nhật bắt buộc, mọi thao tác của AI bị chặn cho tới khi cập nhật. Khách phải tự chạy lệnh `update` trong terminal, không nhờ AI chạy được.

## Lỗi ACCESS_DENIED
Thư mục không nằm trong `MCP_ALLOWED_ROOTS`, hoặc nằm trong `MCP_DENY_PATHS`, hoặc là file bí mật (`.env`, `*.pem`, `*.key`, khóa SSH). Thêm đúng thư mục cần dùng qua `setup` hoặc sửa `.env`, rồi khởi động lại. File bí mật bị chặn là có chủ ý.
- Trên WSL, ổ Windows có dạng `/mnt/c/Users/...`. Server chạy trong WSL thì khai báo theo dạng đó.
- Ứng dụng AI mở nhầm đường dẫn không tồn tại sẽ báo `NOT_FOUND`, khác với `ACCESS_DENIED`.

## Cấu hình .env không có tác dụng
1. Đã khởi động lại server chưa? Sửa `.env` xong phải khởi động lại.
2. Lúc khởi động có dòng `Failed to load '.env'` không? Có nghĩa là một dòng viết sai, từ dòng đó trở đi bị bỏ qua. Hay gặp khi sửa tay đường dẫn Windows. Đặt danh sách thư mục trong dấu nháy đơn:
`MCP_ALLOWED_ROOTS='C:\Users\ten\Projects,D:\TaiLieu'`
3. Sau khi chạy, nhìn mục Allowed Roots trong cửa sổ server xem đúng thư mục mong muốn chưa. Nếu hiện cả thư mục người dùng trong khi không khai báo vậy thì `.env` đang bị đọc lỗi, cần sửa ngay vì danh sách chặn cũng không được áp dụng.

## DISABLED, DEPENDENCY_MISSING, UNSUPPORTED_ON_PLATFORM, PRIVILEGE_REQUIRED
- `DISABLED`: tính năng đang tắt. Chạy lệnh cần `MCP_ENABLE_SHELL=true`, chụp màn hình cần `MCP_ENABLE_SCREENSHOT=true`, rồi khởi động lại.
- `DEPENDENCY_MISSING`: máy thiếu một chương trình. Đọc phần gợi ý trong lỗi để biết tên cần cài.
- `UNSUPPORTED_ON_PLATFORM`: hệ điều hành này không có tính năng đó.
- `PRIVILEGE_REQUIRED`: cần quyền quản trị cho thao tác đó.

## Lệnh bị ngắt: Command timed out after 30000ms
Lệnh chạy quá 30 giây thì bị ngắt. Nhờ AI chạy lệnh dài ở chế độ nền, hoặc tăng `MCP_COMMAND_TIMEOUT` (tính bằng mili giây) trong `.env` rồi khởi động lại.
Trên Windows, lệnh gọi `wsl`, `ssh`, `cmd` hay `python` có thể làm lệnh kế tiếp bị treo tới khi hết giờ. Thử chạy lại lệnh đó.

## Lệnh báo command not found dù máy đã cài (macOS, Linux)
Hay gặp khi server tự chạy lúc mở máy, vì khi đó server không có đủ biến `PATH` như trong terminal (ví dụ `brew`, `node`, `python3`). Cách kiểm tra: tắt dịch vụ, chạy `./local-mcp-server` trong terminal rồi thử lại. Nếu chạy được thì đúng là lỗi này; tạm thời nhờ AI gọi bằng đường dẫn đầy đủ, ví dụ `/opt/homebrew/bin/node`.

## Chụp màn hình lỗi hoặc ra ảnh trắng
- Windows: server phải chạy trong phiên đăng nhập, không chạy như Windows Service và máy không đang khóa màn hình.
- macOS: vào System Settings, Privacy & Security, Screen Recording, cấp quyền cho ứng dụng đã mở server rồi khởi động lại server. Sau khi cập nhật có thể phải cấp lại.
- Linux: lỗi `No graphical session` là do server chạy ngoài phiên màn hình (SSH hoặc dịch vụ). Bật server từ màn hình desktop. Wayland cần `grim`, `gnome-screenshot` hoặc `spectacle`; X11 cần `maim` hoặc `scrot`.

## Cổng 8123 đã bị chiếm
Thường là một server Local MCP khác đang chạy. Tắt nó rồi bật lại:
- Windows: `Stop-Process -Name local-mcp-server`
- macOS, Linux: `pkill local-mcp-server`

## Windows hoặc macOS chặn file chạy
- "Windows protected your PC": bấm More info, rồi Run anyway. Chỉ làm khi file lấy từ thư mục Drive chính thức.
- "Smart App Control blocked an app", hoặc tác vụ tự chạy không lên mà log trống: Windows không có nút bỏ qua cho từng ứng dụng. Chuyển người phụ trách, không khuyên khách tắt Smart App Control.
- macOS "cannot be opened": vào System Settings, Privacy & Security, bấm Open Anyway; hoặc chạy `xattr -dr com.apple.quarantine ~/local-mcp`. Từ macOS 15, cách chuột phải rồi Open không còn dùng được.

## Linux báo GLIBC_2.28 hoặc GLIBC_2.38/2.39 not found
Từ bản Pro v1.2.7, bản Linux đã hạ yêu cầu xuống **glibc >= 2.28** (chạy được từ Ubuntu 20.04, Debian 11, RHEL 8 trở lên). Nếu đang dùng bản cũ báo `GLIBC_2.38`/`2.39` trên Ubuntu 20.04/22.04 hoặc Debian 12, hãy tải/cập nhật lên v1.2.7+. Nếu máy quá cũ (Ubuntu 18.04, Debian 10, Alpine, `ldd --version` dưới 2.28): nâng hệ điều hành, dùng WSL Ubuntu 20.04+/24.04, hoặc dùng bản Windows.

## Thông tin cần có khi chuyển người phụ trách
Hệ điều hành và phiên bản; bản Free hay Pro và kết quả `local-mcp-server --version`; ứng dụng AI; lỗi nguyên văn; kết quả `/health` ở máy và ở địa chỉ public; những cách đã thử. Không bao giờ cần License Key, file `.env` hay địa chỉ có `?key=`.

## Lỗi nóng và cách xử lý tạm mới nhất
{{hot:known-issues}}
