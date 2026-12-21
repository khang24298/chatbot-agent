-- Migration 0003: Hot-Data (Non-Vector Live Context) Sources
-- Stores volatile operational facts (pricing, changelogs, promos, status) in D1
-- without chunking, embedding, or storing in Vectorize.

CREATE TABLE IF NOT EXISTS hot_data_sources (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  input_mode TEXT NOT NULL DEFAULT 'url',
  detected_format TEXT NOT NULL DEFAULT 'text',
  tags_json TEXT NOT NULL DEFAULT '[]',
  lang TEXT NOT NULL DEFAULT 'bilingual',
  inject_mode TEXT NOT NULL DEFAULT 'always',
  trigger_keywords_json TEXT NOT NULL DEFAULT '[]',
  cache_policy TEXT NOT NULL DEFAULT 'versioned',
  source_config_json TEXT NOT NULL DEFAULT '{}',
  priority INTEGER NOT NULL DEFAULT 100,
  max_chars INTEGER NOT NULL DEFAULT 4000,
  refresh_interval_minutes INTEGER NOT NULL DEFAULT 15,
  enabled INTEGER NOT NULL DEFAULT 1,
  cached_content TEXT NOT NULL DEFAULT '',
  content_hash TEXT NOT NULL DEFAULT '',
  row_count INTEGER NOT NULL DEFAULT 0,
  last_checked_at TEXT,
  last_synced_at TEXT,
  last_sync_origin TEXT,
  last_error TEXT,
  last_error_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_hot_data_enabled_priority
  ON hot_data_sources(enabled DESC, priority ASC, id ASC);
