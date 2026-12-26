---
title: Installation & Troubleshooting Playbooks
lang: bilingual
category: troubleshooting
---

# Installation & Troubleshooting Playbooks

## 0. Video hướng dẫn cài đặt / Installation Tutorial Videos
- **Tiếng Việt:** Video hướng dẫn cài đặt đều đã có sẵn ngay trong **link Google Drive** của **cả bản Miễn phí (Free) lẫn bản Pro**. Bạn chỉ cần truy cập vào thư mục Drive của bản mình đang dùng để xem video và làm theo là được. Nếu trong quá trình cài đặt cần hỗ trợ thêm, cứ nhắn lại để em hỗ trợ qua **Zalo `@khangnguyen81`** (hoặc email `contacts@vietclans.org`).
- **English:** Step-by-step installation tutorial videos are already included inside the **Google Drive folder** for **both the Free and Pro editions**. Simply open the Drive link for your edition to watch and follow along — and if you need any extra help, reach out via **Telegram `@khangnguyen81`** or **`contacts@vietclans.org`**.

## 1. Quick Install Steps (Free & Pro Editions)
1. Open the official **Google Drive** folder for your edition:
   - **Free edition:** `https://drive.google.com/drive/folders/1fnvcxOPQbVxmCTtjX50r3cSphUkPdaoF?usp=sharing` (includes `local-mcp-free-windows.zip`, `local-mcp-free-macos.zip`, `local-mcp-free-linux.tar.gz`, and **installation tutorial videos**).
   - **Pro edition:** Open the private Pro Google Drive link provided after ordering (includes the Pro build and **installation tutorial videos**).
   - Watch the tutorial video inside the Drive folder and follow the steps; if you get stuck or need extra help, just let support know.
2. Extract the archive and run the setup wizard for your OS (`local-mcp-server setup`) to configure Allowed Roots, deny rules, tools, background auto-start, and copy your connection URL.
3. Configure **Allowed Roots** (explicitly pick only the project/document folders AI should access) and review the pre-checked deny rules (`.ssh`, `.aws`, browser data). Optionally disable shell/screenshot tools if not needed.
4. Start the local server and HTTPS tunnel (Pro includes a dedicated high-speed HTTPS domain; Free requires configuring your own tunnel, ~15–30 minutes if familiar).
5. Copy your connection URL (`https://<domain>/?key=<MCP_URL_API_KEY>`) and paste it once into your AI client's official MCP Settings:
   - **Gemini:** Settings → Connected Apps → `+ Add a custom app` → paste URL → keep **No authentication** (key is inside the URL) → Save & Connect. Mention `@Local MCP` in chat.
   - **Claude:** Settings → Custom Connectors (Remote MCP) → add your HTTPS MCP URL.
   - **ChatGPT:** Enable Developer Mode → add Custom MCP server over HTTPS.

## 2. Troubleshooting: `tunnel_failed`
**Symptoms:** AI client cannot reach your PC, timeout, DNS/502 error, or tunnel disconnects.
- Verify the Local MCP process is actually running on your host PC and the PC is awake with internet access.
- Check local port reachability (e.g., `curl http://127.0.0.1:<port>/health` or confirm firewall/antivirus is not blocking local traffic).
- On Free plans using a temporary quick tunnel, restart the tunnel and copy the **new** URL into Gemini/Claude/ChatGPT — quick tunnel URLs rotate after restarts.
- Pro plans include a dedicated stable HTTPS domain that avoids rotating URLs.

## 3. Troubleshooting: `auth_401_403`
**Symptoms:** `HTTP 401 Unauthorized`, `HTTP 403 Forbidden`, or rejected connection.
- Confirm the full URL (`https://<domain>/?key=<MCP_URL_API_KEY>`) was copied without trailing spaces or line breaks.
- If your client uses headers instead of query params, pass `Authorization: Bearer <your-key>`.
- Check if the key was rotated on the server — paste the updated URL into your AI client settings and reconnect.
- Reminder: Local MCP uses `?key=` or `Bearer` token only; never paste your Google/OpenAI/Claude password or OAuth token.

## 4. Troubleshooting: `smartscreen_gatekeeper`
**Symptoms:** Windows SmartScreen ("Windows protected your PC") or macOS Gatekeeper ("cannot be opened because the developer cannot be verified").
- **Windows:** Click **More info** → verify the file came from the official Google Drive link (Free) or direct Pro delivery from Khang → click **Run anyway**.
- **macOS:** Go to **System Settings → Privacy & Security** → click **Open Anyway**, or run `xattr -d com.apple.quarantine <path-to-binary>` if needed. Check **Screen Recording** permission if screenshots return blank.
- Never download Local MCP binaries from unofficial third-party mirrors or random GitHub repos.

## 5. Troubleshooting: `linux_glibc`
**Symptoms:** `GLIBC_2.28 not found` (or `GLIBC_2.38 not found` on older builds) on very old Linux distros (e.g. Ubuntu 18.04, Debian 10, CentOS 7).
- The Linux prebuilt binary (Pro v1.2.7+) requires **`glibc >= 2.28`** (runs on Ubuntu 20.04 LTS+, Debian 11+, RHEL 8+, recent Fedora/Arch, or WSL2).
- Check your version with `ldd --version`.
- Workarounds: update Local MCP to v1.2.7+ (if hitting `GLIBC_2.38` on Ubuntu 20.04/22.04), upgrade the host/WSL distro to Ubuntu 20.04+ / 24.04 LTS, or contact support (Zalo `@khangnguyen81` / Telegram `@khangnguyen81`).

## 6. Troubleshooting: `path_denied`
**Symptoms:** `ACCESS_DENIED` when AI tries to read/list a folder or file.
- Verify the target path is inside your configured **Allowed Roots** (defaults to Home only if unconfigured).
- Check if the path matches the deny list (`.ssh`, `.aws`, browser data, secret files like `.env`).
- Keep sensitive folders out of Allowed Roots intentionally — `ACCESS_DENIED` confirms the boundary is working!
- Security note: secret files are blocked in filesystem tools and lexically inspected in `run_command` (plus symlink/subtree checks on `delete`, `move`, and `copy`). Because lexical shell inspection cannot catch every obfuscated command, disable the shell tool when you want strict filesystem-only isolation.
- Updating Pro: use `local-mcp-server update` (or the Setup UI update button) to verify SHA-256, replace the binary, refresh `.env` while preserving core keys, and restart automatically.
- Active known issues & quick hotfixes: {{hot:known-issues}}

## 7. Troubleshooting: `mobile_sync`
**Symptoms:** `@Local MCP` works on desktop browser but doesn't appear or fails on the phone app.
- Make sure the mobile app (iOS/Android) is signed into the **exact same AI account** where you pasted the MCP URL.
- Force-close and reopen the mobile app (or pull to refresh Connected Apps / Connectors) after adding the URL on web.
- Verify your home/office PC is **powered on, not sleeping, and connected to the internet**.
- In Gemini Mobile, remember to type `@Local MCP` in the prompt to route requests to your PC.

## 8. When to Escalate to Human Support
- Still stuck after trying the steps above, or want done-for-you 10-minute setup (100.000đ / $5 one-time):
  - **Vietnamese:** Zalo `@khangnguyen81`
  - **English:** Telegram `@khangnguyen81` or `contacts@vietclans.org`
