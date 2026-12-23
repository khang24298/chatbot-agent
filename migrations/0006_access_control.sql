-- Migration 0006: document access policies, admin keys with roles, admin audit log.
-- One transaction: a failed run leaves no half-applied columns behind.
BEGIN;

-- Existing documents are what the public bot already serves, so they stay public.
ALTER TABLE kb_sources ADD COLUMN policy_id TEXT NOT NULL DEFAULT 'public';
ALTER TABLE kb_chunks ADD COLUMN policy_id TEXT NOT NULL DEFAULT 'public';

CREATE INDEX IF NOT EXISTS idx_kb_chunks_policy_id ON kb_chunks(policy_id);

-- Vector search excludes entries without a policy_id, so tag the ones written before this.
UPDATE vector_entries
SET metadata_json = json_set(
  CASE WHEN json_valid(metadata_json) THEN metadata_json ELSE '{}' END,
  '$.policy_id', 'public'
)
WHERE namespace = 'kb';

-- Policy of a Drive document that vanished from the folder, so it does not come back public.
CREATE TABLE IF NOT EXISTS kb_retained_policies (
  source_id TEXT PRIMARY KEY,
  policy_id TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS admin_keys (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  role TEXT NOT NULL,
  key_hash TEXT NOT NULL UNIQUE,
  key_prefix TEXT NOT NULL,
  created_at TEXT NOT NULL,
  created_by TEXT NOT NULL,
  last_used_at TEXT,
  revoked_at TEXT
);

CREATE TABLE IF NOT EXISTS admin_audit_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  at TEXT NOT NULL,
  actor_id TEXT NOT NULL,
  actor_name TEXT NOT NULL,
  role TEXT NOT NULL,
  action TEXT NOT NULL,
  target TEXT NOT NULL,
  status INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_admin_audit_log_at ON admin_audit_log(at);

COMMIT;
