---
title: Local MCP Benchmarks & Methodology
lang: bilingual
category: benchmark
---

# Benchmarks & Methodology (Always Attribute Context)

## 1. Internal Benchmark: Rust Build (Pro) vs. Legacy Node Build (Free)
**Important attribution:** Per internal Local MCP measurement comparing Local MCP's **Rust build** against Local MCP's **older Node build** (NOT against third-party competitors). Measured on WSL2 over Streamable HTTP, 30-run median (2026-12-12):

| Test | Rust Build (Pro) | Legacy Node Build | Ratio / Delta |
| --- | :---: | :---: | :---: |
| `find_files` | **3.14 ms** | 12.63 ms | **4.0× faster** |
| `grep` | **3.90 ms** | 12.00 ms | **3.1× faster** |
| Cold connect | **43.9 ms** | 316.4 ms | **7.2× faster** |
| RAM usage | **12.0 MB** | 135.1 MB | **11.3× lighter** |
| Tool description payload sent to AI | **17.1 KB** | 23.1 KB | **26% smaller** |

When quoting these numbers, always label them clearly as **internal Local MCP measurements** ("theo đo nội bộ của Local MCP" / "per Local MCP internal benchmarks").

## 2. Head-to-Head 4-Way Comparison (2026-12-19)
**Environment:** WSL2 Ubuntu 24.04 LTS (`Linux 6.6.87.2-microsoft-standard-WSL2`, ext4), Node.js `v26.6.0`, MCP `stdio` JSON-RPC 2.0.
**Corpus:** 2,000 files / 16 MB (`20 folders × 100 .ts files`), 10 MB log (~120,000 lines), 1 MB file, 4 KB file, 16 KB edit file, 10-file batch read.
**Versions tested:**
- Local MCP Pro (Rust `1.2.2`, `11.4 MB` single binary, 0 runtime dependencies)
- AkiMCP `v4.6.0` (Node.js)
- Desktop Commander `v0.3.7` (Node.js)
- Official Filesystem MCP `v2.5.0` (Node.js)

### Startup, Memory & Tool Schema Overhead
| Metric | Local MCP Pro | AkiMCP v4.6.0 | Desktop Commander v0.3.7 | Official Filesystem v2.5.0 |
| --- | :---: | :---: | :---: | :---: |
| Cold start (`initialize` + `tools/list`, p50, N=10) | **5.84 ms** (p95: 10.02) | 324.34 ms (55.5×) | 394.49 ms (67.5×) | 151.67 ms (26.0×) |
| Idle RSS RAM | **7.5 MB** | 94.4 MB (12.6×) | 110.9 MB (14.8×) | 90.7 MB (12.1×) |
| Peak HWM RAM | **16.9 MB** | 163.1 MB (9.6×) | 287.8 MB (17.0×) | 181.3 MB (10.7×) |
| Schema + instructions payload | **18.0 KB** (20 tools) | 27.3 KB (+3.9 KB rule-gate) | 53.0 KB (25 tools) | 21.9 KB (18 tools, no Shell/Grep) |

### Task Execution Latency (Warm MCP `stdio`, median p50 ms)
| Task | Local MCP Pro | AkiMCP v4.6.0 | Desktop Commander v0.3.7 | Official Filesystem v2.5.0 |
| --- | :---: | :---: | :---: | :---: |
| Read 4 KB file | **0.31 ms** | 2.23 ms | 1.85 ms | 0.75 ms |
| Read 1 MB file | **4.69 ms** | 11.88 ms | 14.24 ms | 19.41 ms |
| Tail 50 lines of 10 MB log | 2.27 ms | 2.37 ms | 78.72 ms | **0.86 ms** |
| Write 16 KB file | **0.72 ms** | 3.70 ms | 1.39 ms | 1.32 ms |
| Patch 16 KB file | **0.60 ms** | 3.71 ms | 2.75 ms | 2.02 ms |
| Find files (2,000-file tree) | **2.33 ms** | 15.74 ms | 8.67 ms | 17.66 ms |
| `grep` (2,000 files / 16 MB) | 18.78 ms | 14.11 ms (GNU grep) | **8.49 ms** (ripgrep) | Not supported |
| Terminal `uname -a` | **3.48 ms** | 5.02 ms | 14.64 ms | Not supported |
| Batch read 10 files | **0.69 ms** | 10.29 ms | 8.19 ms | 3.08 ms |
| 20 concurrent reads | **2.81 ms** | 19.20 ms | 20.42 ms | 6.42 ms |

### Transparent Trade-offs
- **Desktop Commander** is faster at 16 MB `grep` (`8.49 ms` vs `18.78 ms`) because it shells out to bundled `ripgrep`, but its tool schema is nearly 3× heavier (`53.0 KB`) and tailing a 10 MB log took `78.72 ms`.
- **AkiMCP** is faster at 16 MB `grep` (`14.11 ms` via GNU grep) and requires an extra rule-gate step before write/exec calls.
- **Official Filesystem** is faster at 50-line tail (`0.86 ms`) because it skips total line counting, but lacks `grep`, shell execution, and remote HTTPS/tunnel support for web/mobile AI.
- Never claim "faster than every tool in every benchmark" or unverified end-to-end token savings percentages beyond the measured tool-schema sizes above.
