---
title: Local MCP Product Truth & Security Model
lang: bilingual
category: general
---

# Local MCP — Product Truth & Core Overview

## What is Local MCP?
Local MCP (`https://local-mcp.vietclans.org`) is a local bridge implementing the **Model Context Protocol (MCP)** that runs directly on the user's computer.

It lets **Gemini (Web & Mobile App)**, **ChatGPT (Developer Mode)**, **Claude (Web, Desktop, Mobile)**, **Perplexity**, **Cursor**, **VS Code Copilot**, **Windsurf**, and **Antigravity** read/write files, search text (`grep`), take screenshots, and run terminal commands (including archive extraction via terminal) inside user-selected **Allowed Roots**, over an encrypted HTTPS tunnel protected by a private key.

- **Core value:** Reduces token/quota burn because AI reads only the needed file slice instead of pasting entire files into chat.
- **Remote access condition:** The host computer (home or office PC) must stay powered on and connected to the internet. Paste the MCP URL once into your AI account and it syncs to the mobile app on the same account.
- **Honest positioning:** Local MCP gives web/app AI "hands" on your local machine; it does **not** replace dedicated agent harnesses such as Antigravity or Claude Code.
- **Primary audience:** Vibe-coders and developers first; also useful for Marketing, MMO, SEO, and office document workflows (used properly within each AI provider's policies).

## Supported Platforms & Version
- **Host operating systems:** Windows native (no Visual C++ Redistributable required), macOS, Linux (prebuilt Pro v1.2.7+ requires `glibc >= 2.28`: Ubuntu 20.04+, Debian 11+, RHEL 8+), and WSL.
- **Current confirmed release baseline:** `v1.2.7` published across platforms (per `local-mcp` tag `v1.2.7`, 2026-12-25). Always call `get_latest_release` for live release status and asset details.
- **Platform caveats:**
  - Linux prebuilt binary (v1.2.7+) requires `glibc >= 2.28` (older builds required `2.38`).
  - Screenshot capture depends on OS and screen-recording permissions.
  - macOS release builds are optional in the release pipeline.
- **Tools count:** 18 core MCP tools (file read/write, directory listing, search/grep, screenshots, terminal execution), plus 1 optional Pro tool (`delegate` — 19 total when enabled), and optional `MCP_TOOL_PROFILE` (`full`, 7-tool `lite`, `readonly`). Archive extraction (zip/tar) runs through the terminal tool, not a standalone archive tool.

- **Live releases & current features:** Always read live release history and current feature details from Hot-Data: {{hot:changelog}} {{hot:features}}

## Security Model & Honest Guardrails
- **Allowed Roots:** AI can only access folders explicitly allowed by the user (defaults to the user's Home directory if unconfigured).
- **Deny List:** The setup wizard pre-checks deny rules for `.ssh`, `.aws`, and browser profile data (users can uncheck them) and auto-denies `MCP_DATA_DIR`.
- **Secret files caveat:** Secret files are blocked across filesystem tools and (since `v1.2.5`) lexically inspected in `run_command`; **however, lexical shell inspection cannot guarantee blocking every obfuscated or indirect command**. Users who want stricter isolation should disable shell and screenshot tools.
- **Approval before file changes and terminal commands:** Local MCP **has no approval step of its own; the AI app decides whether to ask**, based on its settings and the tool labels (checked in the `v1.2.6` code on 2026-12-24). `delete`, `run_command` and `delegate` are labelled destructive, so apps usually ask; creating and editing files is not, so it usually runs without asking. Users should limit Allowed Roots, keep backups, and disable the shell if they don't need it. Do not promise absolute safety.
- **Delegate runs outside the sandbox:** `delegate` is off by default. Once enabled, the local agent runs without per-step approval and is **not** bound by `MCP_ALLOWED_ROOTS` or `MCP_DENY_PATHS`. Always say so when a customer asks about Delegate together with file safety; recommend it only for projects with backups or git.
- **Two ways to connect:** (1) an HTTPS address for AI on the web and phones; (2) **stdio** for AI apps on the same computer, with no tunnel, domain or network port. Both Free and Pro support stdio (`--stdio`, together with `--env-file`). Web and phone AI cannot use stdio.
- **Default connection URL:** `https://<domain>/?key=<MCP_URL_API_KEY>`.
- **Authentication:** Requests use `?key=` or `Bearer` token authentication. Wrong keys receive `HTTP 401` / `403`. Logs redact secret values.
- **Offline license grace:** The prebuilt license guard allows up to **72 hours** of offline use if internet drops temporarily.
- **Account safety:** Local MCP is built on the official **Model Context Protocol (MCP)** standard that major AI providers (Google Gemini, Anthropic Claude, OpenAI ChatGPT, Perplexity, Cursor, VS Code Copilot) officially support and allow in their policies and built-in Settings (Gemini Connected Apps, Claude Custom Connectors, ChatGPT Developer Mode). It never asks for AI account passwords, browser cookies, or OAuth tokens, and uses no rogue browser extensions or DOM hacking. Using Local MCP is compliant with provider standards — simply avoid misusing MCP (such as abusive automation or violating provider terms).
- **Not open source:** The source repository is private with no public open-source license. Do not share GitHub as a public download URL.

## Official Links & Support Channels
- **Free edition download (Google Drive only):** `https://drive.google.com/drive/folders/1fnvcxOPQbVxmCTtjX50r3cSphUkPdaoF?usp=sharing`
  - Includes: `local-mcp-free-windows.zip`, `local-mcp-free-macos.zip`, `local-mcp-free-linux.tar.gz`, and **installation tutorial videos**.
- **Pro edition download:** Private Google Drive folder (not public; provided after ordering), which also includes **installation tutorial videos**. Contact support if you need extra setup help.
- **Vietnamese support & orders (Zalo):** `@khangnguyen81`
- **English support & orders (Telegram):** `@khangnguyen81`
- **Email:** `contacts@vietclans.org`
- **Public metrics policy:** There are currently no public user counts, GitHub star counts, or revenue/testimonial figures disclosed. Do not invent numbers.
