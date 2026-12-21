-- Initial D1 schema for Local MCP Support Agent (Design Doc §6)

CREATE TABLE IF NOT EXISTS kb_meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS kb_sources (
  source_id TEXT PRIMARY KEY,
  provider TEXT NOT NULL,
  name TEXT NOT NULL,
  mime_type TEXT NOT NULL,
  lang TEXT NOT NULL,
  category TEXT NOT NULL,
  modified_time TEXT,
  content_hash TEXT NOT NULL,
  chunk_count INTEGER NOT NULL DEFAULT 0,
  synced_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS kb_chunks (
  id TEXT PRIMARY KEY,
  source_id TEXT NOT NULL,
  doc_id TEXT NOT NULL,
  lang TEXT NOT NULL,
  category TEXT NOT NULL,
  title TEXT NOT NULL,
  content TEXT NOT NULL,
  content_hash TEXT NOT NULL,
  token_count INTEGER NOT NULL,
  kb_version TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS kb_chunks_fts USING fts5(
  title,
  content,
  content='kb_chunks',
  content_rowid='rowid',
  tokenize='unicode61'
);

CREATE TRIGGER IF NOT EXISTS kb_chunks_ai AFTER INSERT ON kb_chunks BEGIN
  INSERT INTO kb_chunks_fts(rowid, title, content)
  VALUES (new.rowid, new.title, new.content);
END;

CREATE TRIGGER IF NOT EXISTS kb_chunks_ad AFTER DELETE ON kb_chunks BEGIN
  INSERT INTO kb_chunks_fts(kb_chunks_fts, rowid, title, content)
  VALUES ('delete', old.rowid, old.title, old.content);
END;

CREATE TRIGGER IF NOT EXISTS kb_chunks_au AFTER UPDATE ON kb_chunks BEGIN
  INSERT INTO kb_chunks_fts(kb_chunks_fts, rowid, title, content)
  VALUES ('delete', old.rowid, old.title, old.content);
  INSERT INTO kb_chunks_fts(rowid, title, content)
  VALUES (new.rowid, new.title, new.content);
END;

CREATE TABLE IF NOT EXISTS semantic_cache_entries (
  id TEXT PRIMARY KEY,
  kb_version TEXT NOT NULL,
  lang TEXT NOT NULL,
  query_text TEXT NOT NULL,
  answer_text TEXT NOT NULL,
  sources_json TEXT NOT NULL DEFAULT '[]',
  hit_count INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  last_hit_at TEXT,
  expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS handoff_leads (
  id TEXT PRIMARY KEY,
  lang TEXT NOT NULL,
  intent TEXT NOT NULL,
  os TEXT,
  summary TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS daily_usage_metrics (
  day TEXT PRIMARY KEY,
  total_requests INTEGER NOT NULL DEFAULT 0,
  l0_hits INTEGER NOT NULL DEFAULT 0,
  l1_hits INTEGER NOT NULL DEFAULT 0,
  llm_calls INTEGER NOT NULL DEFAULT 0,
  input_tokens INTEGER NOT NULL DEFAULT 0,
  cached_input_tokens INTEGER NOT NULL DEFAULT 0,
  output_tokens INTEGER NOT NULL DEFAULT 0,
  est_cost_usd REAL NOT NULL DEFAULT 0
);

-- Indexes for delta sync, hybrid retrieval, cache lookup, and reporting
CREATE INDEX IF NOT EXISTS idx_kb_sources_provider ON kb_sources(provider);
CREATE INDEX IF NOT EXISTS idx_kb_chunks_source_id ON kb_chunks(source_id);
CREATE INDEX IF NOT EXISTS idx_kb_chunks_lang_category ON kb_chunks(lang, category);
CREATE INDEX IF NOT EXISTS idx_kb_chunks_kb_version ON kb_chunks(kb_version);
CREATE INDEX IF NOT EXISTS idx_semcache_lookup ON semantic_cache_entries(kb_version, lang, expires_at);
CREATE INDEX IF NOT EXISTS idx_handoff_leads_created_at ON handoff_leads(created_at);
