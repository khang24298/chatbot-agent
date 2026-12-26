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
- **Pro (20,000đ / $1 per month per device):** Current optimized build (**3–5× faster** vs. Free, ~12 MB RAM in internal Local MCP Rust-vs-Node measurements), **dedicated high-speed HTTPS domain included**, **image reading support**, smooth background management, full file + terminal sandbox checks, 1-command safe updates preserving `.env` keys, and Pro-only **Delegate** + up to **3× token savings**.
  - *Live Pro feature matrix & latest releases:* {{hot:features}} {{hot:changelog}}
- **Done-for-you Setup Add-on (100,000đ / $5 per device, one-time):** Available independently for **both Free and Pro** (~10 minutes).

## Is there a yearly Pro plan? How much is it?
Yes. **Pro yearly is 200,000 VND ($10) per year per device**, paid once, for **13 months of use** (12 months plus 1 free), with the **Skill Memory pack included free**. Paying monthly for 13 months would cost $13, so you save $3. Pro monthly stays at $1 per month per device.

The Skill Memory pack has two systems: System 1 responds fast, System 2 keeps long-term documents and reasons through hard tasks. It comes with the yearly plan only and is sent manually after payment.

## How does Delegate work, and how does it save up to 3× tokens?
Delegate is a **Pro-only** feature. Instead of keeping every tool step and large log inside your Gemini Web or mobile chat context, you hand off a written plan file to a local coding agent running in the background on your machine.

- **Know this before turning it on:** Delegate is off by default. Once enabled, the background agent runs **without asking for approval at each step** and is **not limited by Local MCP's Allowed Roots or deny list**. Use it on a project you have backed up or committed to Git, and read the plan before handing it off.
- The assistant polls milestone progress (`status`), asks you when the agent needs input (`needs_input` → `reply`), and can resume or check logs across chats.
- Combined with compact tool outputs (batched ranged reads, multi-file patches, smart log trimming), this cuts web chat token burn by **up to 3×**. See supported agents in {{hot:features}}.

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
Yes. Paste the MCP URL (`https://<domain>/?key=<MCP_URL_API_KEY>`) **once** into your AI account on the web (e.g., Gemini or Claude), and it syncs automatically to the iOS/Android mobile app signed into the **same account**. Your host computer must remain **powered on and connected to the internet**.

## Do I need a tunnel or domain if I only use AI on this computer?
**No.** AI apps installed on the same computer that support MCP over **stdio** (Claude Desktop, Claude Code, Cursor, VS Code, Windsurf, Gemini CLI, LM Studio...) start Local MCP themselves and connect directly: no link, tunnel, domain or open network port. This works on both Free and Pro.

- **Cannot use the direct connection:** Gemini web, ChatGPT web, Claude web and phone apps. They call from the provider's servers, so they still need an HTTPS address.
- **Speed:** small file reads are slightly faster than over HTTP; searches and commands take about the same time.
- **Data:** what the AI reads is still sent to your AI provider, unless you run a model on your own machine.
- **Pro license:** still needs internet for checks, with up to 72 hours offline.
- You can use both at once: direct for apps on the computer, the HTTPS link for web and phone.

## Are my files safe? Does it ask for approval before editing or running terminal commands?
- Your files remain on your machine; Local MCP does not bulk-upload your drive to any relay server.
- Access is restricted to **Allowed Roots** (defaults to Home if unconfigured). The wizard pre-checks deny rules for `.ssh`, `.aws`, and browser data (which you can uncheck).
- **Important caveat:** Secret files are blocked across filesystem tools and (since **v1.2.5**) lexically inspected inside `run_command`. However, lexical shell inspection cannot guarantee blocking every obfuscated or indirect command — disable shell and screenshot tools if you want strict filesystem-only isolation.
- **Approval before file changes and terminal commands:** this is **decided by the AI app you use** and its settings; Local MCP has no approval step of its own. Deleting files and running terminal commands are labelled as risky, so apps usually ask first, while creating and editing files usually runs without asking. To stay safe, open only the folders you need, back up important files (or use git), and turn off the shell if you don't need it.

## Does Local MCP replace Antigravity or Claude Code?
No. Local MCP gives web/mobile AI chats "hands" on your local computer; it does **not** replace dedicated agent harnesses like Antigravity or Claude Code. On Pro (`v1.2.5`), **Delegate** lets web/mobile chats **hand off** multi-step tasks directly to Antigravity running in the background on your PC.

## How many users or GitHub stars does Local MCP have?
There are currently no public user counts, GitHub star counts, or revenue figures disclosed, and we do not fabricate testimonials or statistics.

## What about Linux requirements and offline grace?
- Linux prebuilt binaries (Pro v1.2.7+) require **`glibc >= 2.28`** (Ubuntu 20.04 LTS+, Debian 11+, RHEL 8+, or WSL2).
- Screenshot capture depends on OS and permissions; macOS releases are optional in the build pipeline.
- The prebuilt license guard allows up to **72 hours** of offline grace during temporary outages.

## What can Local MCP actually do for my work?
It depends on what you do by hand today. Tasks people can try right away:
- **Office files:** "Read the CSV exports in this folder and list every row where the total does not match." Text and CSV files are read directly. Excel, Word and PDF files are not: export them to CSV or text first, or let the AI try to convert them with a terminal command if the computer has a tool such as Python. Photographed invoices need Pro, because Free cannot read images.
- **Code:** "Find where the login error comes from, explain it, then fix it and run the tests."
- **Content and SEO:** "Read these 20 articles and list the ones without a meta description."
- **Tidying up:** "Look through my Downloads folder and suggest how to sort it. Do not move anything yet."

Start with one real task on a copy of your files, using the Free plan. If the task runs in a desktop app such as Claude Desktop or Cursor, you do not need a tunnel or a domain.
