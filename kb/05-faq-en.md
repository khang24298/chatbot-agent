---
title: Frequently Asked Questions (English FAQ)
lang: en
category: faq
---

# FAQ — Frequently Asked Questions (English)

## What is Local MCP and how does it work?
Local MCP is a local bridge built on the open **Model Context Protocol (MCP)** that runs directly on your computer. You connect a keyed HTTPS URL into **Gemini (Web & App)**, **ChatGPT (Developer Mode)**, **Claude (Web, Desktop, Mobile)**, **Perplexity**, **Cursor**, **VS Code Copilot**, **Windsurf**, or **Antigravity**. When you prompt your AI in chat, it calls your machine over an encrypted HTTPS tunnel to read/write files, search text (`grep`), take screenshots, and run terminal commands (including archive extraction via terminal) strictly within your configured **Allowed Roots**.

Core benefit: AI reads only the slice it needs instead of you copy-pasting entire files into chat, helping reduce token and quota burn.

## Could using Local MCP get my AI account banned?
Local MCP is built strictly on the open **Model Context Protocol (MCP)** standard, which major AI providers (Google Gemini, Anthropic Claude, OpenAI ChatGPT, Perplexity, Cursor, VS Code Copilot, and more) officially support and permit under their policies and built-in Settings (**Gemini Connected Apps**, **Claude Custom Connectors**, **ChatGPT Developer Mode**).

Local MCP connects through that official MCP door — it **never** asks for your AI account password, browser cookies, or OAuth tokens, and it does **not** use rogue browser extensions or DOM scraping. Using Local MCP itself is fully aligned with provider standards; simply **do not misuse MCP** (avoid abusive automation/spam or actions that violate your AI provider's terms of service).

## What is the difference between Free and Pro?
- **Free ($0):** Official download from Google Drive (`https://drive.google.com/drive/folders/1fnvcxOPQbVxmCTtjX50r3cSphUkPdaoF?usp=sharing`) with Windows, macOS, and Linux builds. Great for trying Local MCP first. Caveats: older standard build, slower, limited features, **no image reading**, **no dedicated high-speed HTTPS domain**, and requires self-setup of the HTTPS tunnel (~15–30 minutes if familiar).
- **Pro (20,000đ / $1 per month per device):** Current optimized build (**3–5× faster** vs. Free, ~12 MB RAM in internal Local MCP Rust-vs-Node measurements), **dedicated high-speed HTTPS domain included**, **image reading support**, smooth background management, continuous feature updates, and token-saving prompt guidance. Starting with **v1.2.5**, Pro also includes:
  - **Delegate (Pro-only — 🔥 HOT):** Hand off multi-step written plans from Gemini Web or mobile directly to a local coding agent (`agy` / Antigravity) running in the background on your PC, with milestone updates, multi-turn Q&A (`needs_input`), and crash recovery.
  - **Up to 3× token savings:** Compact numbered outputs, batched ranged reads (up to 20 files), multi-file patching in one turn (up to 50 files, partial apply), smart head+tail output trimming, and self-healing error hints.
  - **Full file & terminal sandbox lock:** Enforces Allowed Roots, deny list, and secret-file blocking across read, write, copy, move, delete, and lexical shell-command checks.
  - **1-command update with automatic `.env` refresh** (backs up old `.env`) plus a streamlined 3-step Vietnamese-default Pro setup TUI.
- **Done-for-you Setup Add-on (100,000đ / $5 per device, one-time):** Available independently for **both Free and Pro** (~10 minutes).

## Is there a yearly Pro plan? How much is it?
Yes. **Pro yearly is 200,000 VND ($10) per year per device**, paid once, for **13 months of use** (12 months plus 1 free), with the **Skill Memory pack included free**. Paying monthly for 13 months would cost $13, so you save $3. Pro monthly stays at $1 per month per device.

The Skill Memory pack has two systems: System 1 responds fast, System 2 keeps long-term documents and reasons through hard tasks. It comes with the yearly plan only and is sent manually after payment.

## How does Delegate work, and how does it save up to 3× tokens?
Delegate is a **Pro-only** feature introduced in **v1.2.5**. Instead of keeping every tool step and large log inside your Gemini Web or mobile chat context, you hand off a written plan file to a local coding agent (`agy` / Antigravity) running in the background on your machine.

- The assistant polls milestone progress (`status`), asks you when the agent needs input (`needs_input` → `reply`), and can resume or check logs across chats.
- Combined with v1.2.5's compact outputs (batched ranged reads, multi-file patches, smart log trimming), this cuts web chat token burn by **up to 3×**.

## How do I purchase Pro or book setup? Is activation instant?
There is **no automated checkout or instant activation flow yet**, and there is **no public download link for Pro**. To order Pro or book the 10-minute setup service:
- **Telegram (English):** `@khangnguyen81`
- **Email:** `contacts@vietclans.org`
- **Zalo (Vietnamese):** `@khangnguyen81`

Payment is handled manually via QR transfer after contacting support.

## Where do I download Local MCP? Is it open source on GitHub?
The **only** official public download link is the **Google Drive** Free folder: `https://drive.google.com/drive/folders/1fnvcxOPQbVxmCTtjX50r3cSphUkPdaoF?usp=sharing`.

Local MCP is **not** open source — the GitHub repository is private with no open-source license, so GitHub is never used as a public download URL.

## Are there installation tutorial videos?
Yes. **Installation tutorial videos are already included inside the Google Drive folder for both the Free and Pro editions.**

Simply open your edition's Google Drive link (Free: `https://drive.google.com/drive/folders/1fnvcxOPQbVxmCTtjX50r3cSphUkPdaoF?usp=sharing`; Pro: the private Drive link provided after ordering) to watch the video and follow along. If you need any extra help while setting up, just let us know via **Telegram `@khangnguyen81`** or **`contacts@vietclans.org`** (or book the optional 100,000đ / $5 done-for-you setup service).

## Can I use it from my phone?
Yes. Paste the MCP URL **once** into your AI account on the web (e.g., Gemini or Claude), and it syncs automatically to the iOS/Android mobile app signed into the **same account**. Your host computer must remain **powered on and connected to the internet**.

## Are my files safe? Does it ask for approval before editing or running terminal commands?
- Your files remain on your machine; Local MCP does not bulk-upload your drive to any relay server.
- Access is restricted to **Allowed Roots** (defaults to Home if unconfigured). The wizard pre-checks deny rules for `.ssh`, `.aws`, and browser data (which you can uncheck).
- **Important caveat:** Secret files are blocked across filesystem tools and (since **v1.2.5**) lexically inspected inside `run_command`. However, lexical shell inspection cannot guarantee blocking every obfuscated or indirect command — disable shell and screenshot tools if you want strict filesystem-only isolation.
- **Approval before file changes and terminal commands:** this is **decided by the AI app you use** and its settings; Local MCP has no approval step of its own. Deleting files and running terminal commands are labelled as risky, so apps usually ask first, while creating and editing files usually runs without asking. To lower the risk, open only the folders you need, back up important files (or use git), and turn off the shell if you don't need it.

## Does Local MCP replace Antigravity or Claude Code?
No. Local MCP gives web/mobile AI chats "hands" on your local computer; it does **not** replace dedicated agent harnesses like Antigravity or Claude Code. On Pro (`v1.2.5`), **Delegate** lets web/mobile chats **hand off** multi-step tasks directly to Antigravity running in the background on your PC.

## How many users or GitHub stars does Local MCP have?
There are currently no public user counts, GitHub star counts, or revenue figures disclosed, and we do not fabricate testimonials or statistics.

## What about Linux requirements and offline grace?
- Linux prebuilt binaries require **`glibc >= 2.38`** (e.g., Ubuntu 24.04 LTS / WSL2).
- Screenshot capture depends on OS and permissions; macOS releases are optional in the build pipeline.
- The prebuilt license guard allows up to **72 hours** of offline grace during temporary outages.
