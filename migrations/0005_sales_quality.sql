-- Migration 0005: Sales-Quality & Value-Based Routing (mirrors CF 0004_sales_quality.sql)
-- Adds accent-folded Vietnamese FTS5 columns, session lead memory, decision routing telemetry, and golden_qa flywheel.

ALTER TABLE kb_chunks ADD COLUMN title_folded TEXT NOT NULL DEFAULT '';
ALTER TABLE kb_chunks ADD COLUMN content_folded TEXT NOT NULL DEFAULT '';

-- Rebuild kb_chunks_fts with title_folded & content_folded for Vietnamese accent-insensitive BM25
DROP TRIGGER IF EXISTS kb_chunks_ai;
DROP TRIGGER IF EXISTS kb_chunks_ad;
DROP TRIGGER IF EXISTS kb_chunks_au;
DROP TABLE IF EXISTS kb_chunks_fts;

CREATE VIRTUAL TABLE kb_chunks_fts USING fts5(
  title,
  content,
  title_folded,
  content_folded,
  content='kb_chunks',
  content_rowid='rowid',
  tokenize='unicode61'
);

CREATE TRIGGER kb_chunks_ai AFTER INSERT ON kb_chunks BEGIN
  INSERT INTO kb_chunks_fts(rowid, title, content, title_folded, content_folded)
  VALUES (new.rowid, new.title, new.content, new.title_folded, new.content_folded);
END;

CREATE TRIGGER kb_chunks_ad AFTER DELETE ON kb_chunks BEGIN
  INSERT INTO kb_chunks_fts(kb_chunks_fts, rowid, title, content, title_folded, content_folded)
  VALUES ('delete', old.rowid, old.title, old.content, old.title_folded, old.content_folded);
END;

CREATE TRIGGER kb_chunks_au AFTER UPDATE ON kb_chunks BEGIN
  INSERT INTO kb_chunks_fts(kb_chunks_fts, rowid, title, content, title_folded, content_folded)
  VALUES ('delete', old.rowid, old.title, old.content, old.title_folded, old.content_folded);
  INSERT INTO kb_chunks_fts(rowid, title, content, title_folded, content_folded)
  VALUES (new.rowid, new.title, new.content, new.title_folded, new.content_folded);
END;

INSERT INTO kb_chunks_fts(kb_chunks_fts) VALUES('rebuild');

-- Session Lead Slot Memory on conversations
ALTER TABLE conversations ADD COLUMN lead_state_json TEXT;
ALTER TABLE conversations ADD COLUMN sales_stage TEXT;

-- Decision Router & Per-Route Cost Telemetry on conversation_messages
ALTER TABLE conversation_messages ADD COLUMN decision_json TEXT;
ALTER TABLE conversation_messages ADD COLUMN tier_used TEXT;
ALTER TABLE conversation_messages ADD COLUMN est_cost_usd REAL;

-- 1-Click "Teach Bot" Flywheel (Golden Q&A examples)
CREATE TABLE IF NOT EXISTS golden_qa (
  id TEXT PRIMARY KEY,
  lang TEXT NOT NULL DEFAULT 'vi',
  tag TEXT NOT NULL DEFAULT 'general',
  question_text TEXT NOT NULL,
  answer_text TEXT NOT NULL,
  source_message_id TEXT,
  enabled INTEGER NOT NULL DEFAULT 1,
  hit_count INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_golden_qa_lang_enabled
  ON golden_qa(lang, enabled, updated_at DESC);
