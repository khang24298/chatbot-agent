---
title: Local MCP Benchmarks & Methodology
lang: bilingual
category: benchmark
---

# Benchmarks & Methodology (Always Attribute Context)

## 1. Internal Benchmark: Rust Build (Pro) vs. Legacy Node Build (Free)
**Important attribution:** Per internal Local MCP measurement comparing Local MCP's **Rust build (Pro)** against Local MCP's **older Node build (Free)** (NOT against third-party competitors). Measured on WSL2 over Streamable HTTP, 30-run median (2026-12-12):

| Test | Rust Build (Pro) | Legacy Node Build | Ratio / Delta |
| --- | :---: | :---: | :---: |
| `find_files` | **3.14 ms** | 12.63 ms | **4.0× faster** |
| `grep` | **3.90 ms** | 12.00 ms | **3.1× faster** |
| Cold connect | **43.9 ms** | 316.4 ms | **7.2× faster** |
| RAM usage | **12.0 MB** | 135.1 MB | **11.3× lighter** |
| Tool description payload sent to AI | **17.1 KB** | 23.1 KB | **26% smaller** |

When quoting these numbers, always label them clearly as **internal Local MCP measurements** ("theo đo nội bộ của Local MCP" / "per Local MCP internal benchmarks").

## 2. Full-Suite Benchmark vs. Alternatives (2026-12-26)
**Environment & Fairness Protocol:** Measured on **2026-12-26** on WSL2 Ubuntu 24.04.1 LTS (Node.js `v26.6.0`). AI Agent runs used `agy 1.6.4` · `gemini-helium-medium` (`effort=medium`, `reps=1`). All 4 MCP servers ran in **pure MCP mode** (builtin tools disabled in `agy`), sharing one neutral system prompt and identical project copies, keeping 100% of pass/fail/invalid runs transparent. `agy Builtin` ran alongside as the reference baseline.

**Versions tested:**
- **Local MCP `v1.2.7` + Zero-Mem Lite** (native binary, 20 tools) & **Local MCP `v1.2.7` Core** (19 tools)
- **AkiMCP `4.7.0`** (Node.js, 26 tools)
- **Desktop Commander `0.3.9`** (Node.js, 25 tools)
- **Official Filesystem `2.5.0`** (Node.js, 18 tools, no `grep` or shell)

### Key Takeaways for Customer Replies (Money/Quota & Waiting Time)
- **Tiết kiệm tiền & Quota (Token):** Trên 6 bài lập trình AI Agent thực tế, Local MCP `v1.2.7` đạt **6/6** chỉ với **900.1K token** — thấp hơn **38%** so với `agy Builtin` (`1.45M`), thấp hơn **63%** so với `AkiMCP` (`2.44M`), và thấp hơn cả `Desktop Commander` (`967.6K`) lẫn `Filesystem` (`1.51M`, chỉ đạt 4/6). Khi bật tùy chọn **Zero-Mem Lite (`--profile memory-only`)**, 3 phiên đa bước 5 lượt giảm thêm **-35.8% token** (`582.8K` vs `907.8K` builtin; cao nhất `-54.8%`). Schema gửi AI gọn (`14.9–16.5 KB`, bằng ~1/3 Desktop Commander `53.5 KB`).
- **Tiết kiệm thời gian chờ & RAM:** Hoàn thành trọn 3 phiên đa bước trong **152.6 giây** — nhanh hơn **3.5× – 6.2×** so với `agy Builtin` (`535.2s`), `Desktop Commander` (`632.2s`) và `AkiMCP` (`947.1s`). Thao tác file trực tiếp dưới `0.5 ms` (`patch` `0.30 ms`, đọc/liệt kê `0.3–0.4 ms`), khởi động `62.9–77.5 ms` (nhanh hơn `2.2–3.5×` MCP Node.js). RAM rảnh chỉ **9.1–11.4 MB** (`21.7–28.8 MB` tải nặng) — nhẹ hơn **8–17×** so với các MCP Node.js (`94–192 MB` rảnh).

### 2.1. Pure MCP Server Latency (stdio, 30 runs/op, 500 Python files + 12 MB log, p50 / p95 ms)
Zero-Mem Lite pre-indexed the full `local-mcp` repo (23 docs + 121 commits → 24 episodes, 455 turns, 3,350 entities, 9,720 edges) in **446.5 ms**.

| Metric | local-mcp + Zero-Mem | local-mcp Core | AkiMCP 4.7.0 | Desktop Commander 0.3.9 | Filesystem 2.5.0 |
| --- | :---: | :---: | :---: | :---: | :---: |
| Tool count (`tools/list`) | 20 | 19 | 26 | 25 | 18 |
| Schema size | **16,534 B** (~4.1K tok) | **14,928 B** (~3.7K tok) | 25,220 B (~6.3K tok) | 53,512 B (~13.4K tok) | 22,403 B (~5.6K tok) |
| Cold start → `initialize` | **77.46** / 110.49 ms | **62.94** / 81.41 ms | 171.09 / 175.89 ms | 274.11 / 298.32 ms | 225.75 / 260.06 ms |
| `list_dir` | **0.42** / 0.61 ms | **0.33** / 0.44 ms | 3.79 / 5.13 ms | 3.96 / 8.61 ms | 0.73 / 1.08 ms |
| Read small file (`package.json`) | **0.38** / 0.51 ms | **0.33** / 0.59 ms | 1.23 / 1.50 ms | 7.68 / 11.09 ms | 0.82 / 1.09 ms |
| Read first 30 lines (large file) | **0.41** / 0.64 ms | **0.31** / 0.51 ms | 1.23 / 1.42 ms | 8.59 / 9.39 ms | 0.94 / 1.30 ms |
| `file_info` | **0.34** / 0.48 ms | **0.31** / 0.35 ms | 1.00 / 1.18 ms | 5.09 / 7.42 ms | 0.66 / 0.86 ms |
| Find 500 `*.py` files | **1.24** / 1.39 ms | **1.14** / 1.33 ms | 7.27 / 8.16 ms | 11.85 / 13.86 ms | 6.84 / 8.32 ms |
| `grep` with match (500 files + 12 MB log) | 13.83 / 14.80 ms | 13.33 / 14.33 ms | 15.30 / 16.16 ms | **12.03** / 13.70 ms | Not supported |
| `grep` no-match | 13.37 / 14.37 ms | 13.25 / 14.19 ms | **8.27** / 8.73 ms | 15.54 / 17.12 ms | Not supported |
| `write_file` | **0.45** / 0.58 ms | **0.41** / 0.48 ms | 3.00 / 4.74 ms | 7.87 / 8.59 ms | 1.12 / 1.55 ms |
| `patch` / `edit` | **0.30** / 0.38 ms | **0.28** / 0.35 ms | 2.87 / 4.01 ms | 16.54 / 20.65 ms | 1.59 / 2.25 ms |
| Shell (`echo hi` / `git --version`*) | 4.91 / 8.38 ms | 6.49 / 7.73 ms | **4.54** / 6.52 ms | 11.95 / 14.96 ms | Not supported |
| Zero-Mem Lite `memory(recall)` | **4.03** / 5.05 ms | — | Not supported | Not supported | Not supported |
| Stress burst (8 parallel + 10 reads) | **128.8 ms** | **122.3 ms** | 144.4 ms | 454.0 ms | 126.0 ms |

*Note:* AkiMCP requires a rule-gate `receipt` before write/edit/shell and blocks `echo` by default, so its shell check used `git --version`. Filesystem 2.5.0 lacks `grep` and shell.

### 2.2. RAM Usage (Idle & Peak Load — `/proc/<pid>` full process tree)
| Configuration | Idle RSS (MB) | Idle PSS (MB) | Peak RSS (MB) | Post-Load 5s RSS (MB) | Ratio vs local-mcp+ZeroMem (Idle / Peak) |
| --- | :---: | :---: | :---: | :---: | :---: |
| **local-mcp (v1.2.7 + Zero-Mem Lite)** | **11.38** | 9.76 | **28.82** | 28.82 | 1.00× / 1.00× |
| **local-mcp (v1.2.7 Core)** | **9.13** | 7.88 | **21.66** | 21.66 | 0.80× / 0.75× |
| AkiMCP 4.7.0 (Node.js) | 94.33 | 61.18 | 123.13 | 122.00 | 8.29× / 4.27× |
| Desktop Commander 0.3.9 (Node.js) | 191.70 | 152.62 | 267.35 | 267.41 | 16.85× / 9.28× |
| Filesystem 2.5.0 (Node.js) | 104.32 | 66.88 | 125.78 | 125.78 | 9.17× / 4.36× |

### 2.3. AI Agent Coding & Log Investigation Suite (`agy 1.6.4` · `gemini-helium-medium`, 6 tasks)
| Configuration | Pass / Total | Roundtrips | Tool Calls (Err) | Total Tokens | Tokens / Pass | Wall (s) | Tool (s) |
| --- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **local-mcp (v1.2.7 + Zero-Mem)** | **6/6** | 42 | 100 (1) | **900,125** | **150,021** | 510.8 | 31.2 |
| agy Builtin (no MCP) | 7/7 | 65 | 147 (0) | 1,453,696 | 207,671 | 748.4 | 45.7 |
| AkiMCP 4.7.0 | 7/7 | 84 | 220 (12) | 2,443,308 | 349,044 | 371.9 | 85.3 |
| Desktop Commander 0.3.9 | 6/6 | 45 | 78 (0) | 967,555 | 161,259 | 222.1 | 30.8 |
| Filesystem 2.5.0 | 4/6 | 51 | 288 (0) | 1,507,095 | 376,774 | 281.4 | 70.9 |

*(On the extra long task `dai-1-lien-tuc`, local-mcp, Desktop Commander, and Filesystem were marked `invalid` because the model called out-of-scope harness tools; excluded from the 6/6 tally. Filesystem failed `kho-1` and `kho-2`.)*

### 2.4. Multi-Turn Sessions (3 five-turn sessions, 50 cross-referenced keys)
- **Neutral `profile full` (no tool hint):** `local-mcp` 3/3 pass in **656,134 tok / 152.6s** (after `instructions` + `memory` description optimization: **636,627 tok, -3.0% / 154.1s**) vs `agy Builtin` 757,012 tok / 535.2s, `AkiMCP` 828,291 tok / 947.1s, `Desktop Commander` **590,593 tok** / 632.2s, `Filesystem` 864,469 tok / 360.0s.
- **Separate Zero-Mem Lite paired run (`--profile memory-only`, median of 2 reps):** **582,794 tok** vs `agy Builtin` **907,772 tok** (**-35.8% total tokens**, up to **-54.8%** on `security_and_monetization_session`; cache read `-39.3%`, wall time `115.9s` vs `116.5s`). Always disclose this was a separate `--profile memory-only` run, never conflated with neutral `profile full`.
- **Technical note on `agy 1.6.4`:** `agy`'s lazy-loading hides both `initialize.instructions` and MCP tool `description`s, so `profile full` on `agy` needs an agent/skill rule or `--profile memory-only` to trigger Zero-Mem automatically; clients that load full MCP instructions (Claude Desktop, Claude Code, Cursor, ChatGPT, Gemini Web) receive them directly.

### Transparent Trade-offs & Sample Answers
- **Desktop Commander** is faster at matched `grep` (`12.03 ms` vs `13.83 ms`), finished the 6-task coding suite in lower wall time (`222.1s`), and used fewer tokens in the neutral 3-session multi-turn test (`590.6K` vs `656.1K`), though its schema is ~3× larger (`53.5 KB`) and idle RAM is `191.7 MB`.
- **AkiMCP** is faster at no-match `grep` (`8.27 ms`) and shell check (`4.54 ms`), but used `2.44M` tokens with 12 tool errors across the coding suite.
- **Official Filesystem** is lightweight on stress burst (`126.0 ms`) but lacks `grep`, shell execution, and remote HTTPS/tunnel support for web/mobile AI, and failed 2/6 coding tasks.
- Never claim "faster than every tool in every benchmark" or "saves 3× tokens".

**Câu trả lời mẫu (VI):** "Theo đo ngày 26/12/2026 trên cùng một máy (WSL2 Ubuntu, `agy 1.6.4`), Local MCP v1.2.7 đạt 6/6 bài lập trình AI Agent với 900.1K token — thấp hơn 38% so với agy Builtin (1.45M) và 63% so với AkiMCP (2.44M); xong 3 phiên đa bước trong 152.6 giây (nhanh hơn 3.5–6.2×) và chỉ ăn 9.1–11.4 MB RAM lúc rảnh. Nếu bật thêm Zero-Mem Lite (`--profile memory-only`), đợt đo riêng ghi nhận giảm thêm 35.8% token trên phiên 5 bước. Bù lại, Desktop Commander tìm chữ có match nhanh hơn một chút (12.03 vs 13.83 ms) và ít token hơn ở phiên multi-turn trung tính. Mức thực tế của bạn có thể khác tùy ứng dụng AI và tác vụ ạ."
**Sample answer (EN):** "In our Dec 26, 2026 benchmark on the same machine (WSL2 Ubuntu, `agy 1.6.4`), Local MCP v1.2.7 passed 6/6 AI Agent coding tasks in 900.1K tokens — 38% lower than agy Builtin (1.45M) and 63% lower than AkiMCP (2.44M) — finished 3 multi-turn sessions in 152.6s (3.5–6.2× faster), and used 9.1–11.4 MB idle RAM. In a separate Zero-Mem Lite (`--profile memory-only`) run, 5-turn sessions used 35.8% fewer tokens than builtin. Trade-offs: Desktop Commander was faster on matched grep (12.03 vs 13.83 ms) and used fewer tokens in neutral multi-turn sessions. Your real-world results will vary by AI client and task."

## 3. Mức dùng token giữa các phiên bản / Token use between versions (đo nội bộ, 2026-12-25)
**Trạng thái / Status:** Các cải tiến tối ưu schema & output này đã được phát hành từ **v1.2.7**.

So sánh **v1.2.7 với bản Local MCP trước đó**: cùng AI, cùng 5 việc lập trình nhỏ, mỗi việc chạy 5 lần, mọi lần đều hoàn thành đúng.

| Ứng dụng và model | Token so với bản trước | Chi phí AI ước tính |
| --- | :---: | :---: |
| Claude Code, Claude Sonnet 5.6 | **giảm khoảng 37%** (khoảng 26% nếu bỏ một việc dao động mạnh) | giảm khoảng 31% |
| Antigravity, Gemini Helium Medium | **giảm khoảng 7%** | chưa tính |

**Nhờ đâu:** mô tả công cụ gửi cho AI gọn hơn (từ 20,0 KB còn 13,2–16,5 KB), kết quả liệt kê thư mục và lệnh terminal ngắn hơn, và AI ít phải gọi lại vì sai tham số.

**Khi trả lời / When quoting:**
- Luôn nói rõ: đo nội bộ, so với **bản Local MCP trước**, và kết quả tùy ứng dụng cùng loại việc (nêu cả khoảng 7–37%, không chỉ nêu số cao nhất).
- Chưa đo trên Gemini Web, ChatGPT và Claude Web, nên không áp phần trăm này trực tiếp cho các ứng dụng đó.
- Khách hỏi về câu "tiết kiệm đến x3 token": trang web và tài liệu cũ **từng ghi** như vậy, nay đã thay bằng số đo thực tế (7–37% giữa các bản Local MCP và kết quả đo 26/12/2026 ở mục 2) vì con số cũ chưa có phép đo. Không nói là chưa từng ghi.

## 4. Nghiên cứu độc lập về token của AI agent / Independent research
Dùng để giải thích **vì sao** nên giữ dữ liệu gửi cho AI thật gọn. Hai bài này **không** thử nghiệm Local MCP, nên không dùng làm bằng chứng cho phần trăm ở mục 2 hoặc 3.
- **"How Do AI Agents Spend Your Money?"** (Bai và cộng sự, 2026, https://arxiv.org/abs/2604.22750): với agent lập trình, phần lớn token là dữ liệu **gửi vào** cho AI, không phải câu trả lời AI viết ra. Cùng một việc, lần tốn nhất thường gấp khoảng 2 lần lần ít nhất, nên con số của mỗi người sẽ khác nhau.
- **"The Complexity Trap"** (Lindenbauer và cộng sự, 2025, https://arxiv.org/abs/2508.21433): thử với SWE-agent, lược bớt kết quả công cụ cũ khỏi cuộc chat giúp giảm khoảng một nửa chi phí so với để nguyên ở phần lớn model được thử, và tỷ lệ giải được bài ngang với cách nhờ AI tóm tắt lại. Đây là kỹ thuật phía ứng dụng AI, không phải tính năng của Local MCP.

**Câu trả lời mẫu (VI):** "Nghiên cứu về AI agent cho thấy phần lớn token nằm ở dữ liệu gửi vào cho AI (Bai và cộng sự, 2026, arXiv 2604.22750). Vì vậy Local MCP tập trung trả kết quả gọn và để AI chỉ đọc đoạn cần."
