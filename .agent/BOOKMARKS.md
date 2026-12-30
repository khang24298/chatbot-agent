# Bookmarks — support-agent-docker

## 00 - Core Specs and Overview
- `BM-001` | `.agent/OVERVIEW.md` | `L1-L15` | `LOCKED` - Repo purpose, key paths, and hard invariants. *Read when:* cold-starting a session.

## 10 - Active Plans and Working Docs
- `BM-114` | `docs/ACTIVE-LEARNING-DESIGN.md` | `ALL` | `ACTIVE` - Closed-loop Active Learning (Decision+LLM dissatisfaction, flags, likes -> daily synthesis -> Admin approve/edit/apply/rollback for KB/Hot-Data/Persona/Golden Q&A) + Proactive Follow-Up (Widget & Channels). *Read when:* implementing or reviewing Active Learning & Proactive Follow-Up.
- `BM-115` | `docs/ACTIVE-LEARNING-PLAN.md` | `ALL` | `ACTIVE` - 5-phase Docker implementation plan & Verify Gates for Active Learning & Proactive Follow-Up. *Read when:* executing or resuming Active Learning work on support-agent-docker.
- `BM-106` | `docs/RELEASE-PLAN-SMB.md` | `ALL` | `ACTIVE` - Releases 1.1 to 2.0 for small and medium businesses: all bots sell, shared inbox with human takeover, product catalog, channels, admin redesign. *Read when:* starting any new feature.
- `BM-110` | `docs/KB-ARCHITECTURE-DESIGN.md` | `ALL` | `ACTIVE` - 3-Tier Volatility KB architecture (kb/ + kb/support/ + kb-hot/ + delta ingest + push_hot_data.py) for support-agent-docker. *Read when:* porting or updating KB volatility separation.
- `BM-111` | `docs/KB-ARCHITECTURE-PLAN.md` | `ALL` | `ACTIVE` - Phased implementation plan & Verify Gates for 3-Tier KB architecture on support-agent-docker. *Read when:* executing or resuming the KB refactor.
- `BM-112` | `docs/MULTI-CHANNEL-REPLY-DESIGN.md` | `ALL` | `ACTIVE` - Channel-agnostic live admin push reply, human takeover pause, and rich text editor design (ports CF e46b501 + 634b1fd under D-06). *Read when:* building or extending multi-channel admin reply.
- `BM-113` | `docs/MULTI-CHANNEL-REPLY-PLAN.md` | `ALL` | `ACTIVE` - Phased implementation plan & Verify Gates for multi-channel admin reply and takeover. *Read when:* executing or resuming multi-channel reply work.
- `BM-107` | `docs/CHATBOT-CORE-DESIGN.md` | `ALL` | `DRAFT` - Longer-term core design; its first table says what is built. *Read when:* checking the reasons behind the pipeline, access rules or evals.
- `BM-108` | `docs/CHANNELS.md` | `ALL` | `ACTIVE` - Channel adapters, custom agents, knowledge bases. *Read when:* adding a channel.
- `BM-109` | `docs/CHANNEL-PERSONA-PLAN.md` | `ALL` | `ACTIVE` - Persona per channel (built), then Telegram and Messenger design. *Read when:* adding those channels.
- `BM-104` | `docs/SALES-QUALITY-DOCKER-PLAN.md` | `L1-L145` | `LOCKED` - Approved 6-phase upgrade plan porting `local-mcp-support-agent` `1cffaf0..f75ce2b`. *Read when:* implementing or reviewing the upgrade.
- `BM-105` | `docs/SALES-QUALITY-PROMPTS.md` | `L1-L260` | `ARCHIVED` - 6 sequential copy-pasteable per-phase execution prompts with mandatory ruff/pytest/Docker verify gates. *Read when:* executing Phases 1–6 on an external coding agent.
- `BM-100` | `docs/DOCKER-PYTHON-DESIGN.md` | `L1-L165` | `LOCKED` - Approved Cloudflare-to-Python/Docker architecture mapping (with pre-baked `fastembed` ONNX), directory layout, and 1-to-1 test parity matrix. *Read when:* checking baseline subsystem mapping.
- `BM-101` | `docs/DOCKER-PYTHON-PLAN.md` | `L1-L90` | `ARCHIVED` - Completed initial 7-phase implementation plan (commit `4556d29`). *Read when:* auditing initial port scope.
- `BM-102` | `docs/AGENT-PROMPTS.md` | `L1-L192` | `ARCHIVED` - Initial phase handoff prompts. *Read when:* reviewing past handoffs.
- `BM-103` | `docs/SELF-HOST-GUIDE-VI.md` | `ALL` | `ACTIVE` - Vietnamese self-host Docker deployment, configuration, SQLite backup/restore, and embedding reindex guide. *Read when:* updating customer ops docs in Phase 6.

## 20 - Reference and Assets
- `BM-200` | `../support-agent/test/` | `N/A` | `LOCKED` - Read-only reference Vitest suite (17 files) for 1-to-1 parity verification. *Read when:* porting tests in Phases 1–5.
- `BM-201` | `../support-agent/migrations/` | `N/A` | `LOCKED` - Read-only SQLite + FTS5 schema migrations (`0001..0004`). *Read when:* writing `migrations/0005_sales_quality.sql`.
- `BM-202` | `../support-agent/docs/SALES-QUALITY-PLAN.md` | `L1-L125` | `LOCKED` - Reference CF Sales-Quality plan. *Read when:* cross-checking feature parity.

## 90 - Archived and Cold Logs
- None yet.
