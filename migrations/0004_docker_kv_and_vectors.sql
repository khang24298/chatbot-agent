-- Migration 0004: Docker Self-Hosted KV Store and Vector Store Tables
-- Replaces Cloudflare KV (EXACT_CACHE_KV, RATE_LIMIT_KV) and Vectorize (kb, semcache)

CREATE TABLE IF NOT EXISTS kv_entries (
  namespace TEXT NOT NULL,
  key TEXT NOT NULL,
  value TEXT NOT NULL,
  expires_at INTEGER,
  updated_at INTEGER NOT NULL,
  PRIMARY KEY (namespace, key)
);

CREATE INDEX IF NOT EXISTS idx_kv_entries_expires_at
  ON kv_entries(expires_at)
  WHERE expires_at IS NOT NULL;

CREATE TABLE IF NOT EXISTS vector_entries (
  namespace TEXT NOT NULL,
  id TEXT NOT NULL,
  dim INTEGER NOT NULL,
  vector BLOB NOT NULL,
  metadata_json TEXT NOT NULL DEFAULT '{}',
  updated_at TEXT NOT NULL,
  PRIMARY KEY (namespace, id)
);

CREATE INDEX IF NOT EXISTS idx_vector_entries_namespace
  ON vector_entries(namespace);
