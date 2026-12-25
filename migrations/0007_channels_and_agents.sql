-- Migration 0007: chat channels through adapters, custom agents, and their knowledge bases.
-- One transaction: a failed run leaves no half-applied columns behind.
BEGIN;

-- A knowledge base is a document policy: kb_sources/kb_chunks/vectors.policy_id holds its id.
CREATE TABLE IF NOT EXISTS knowledge_bases (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

INSERT OR IGNORE INTO knowledge_bases (id, name, description, created_at, updated_at) VALUES
  ('public', 'Kho chung (website)', 'Tài liệu bot mặc định trên website đọc.',
   strftime('%Y-%m-%dT%H:%M:%fZ', 'now'), strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  ('internal', 'Chỉ nội bộ', 'Không bot nào đọc.',
   strftime('%Y-%m-%dT%H:%M:%fZ', 'now'), strftime('%Y-%m-%dT%H:%M:%fZ', 'now'));

CREATE TABLE IF NOT EXISTS agents (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  instructions TEXT NOT NULL,
  tools_json TEXT NOT NULL DEFAULT '[]',
  handoff_rule TEXT NOT NULL DEFAULT 'always',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_knowledge_bases (
  agent_id TEXT NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
  kb_id TEXT NOT NULL REFERENCES knowledge_bases(id),
  PRIMARY KEY (agent_id, kb_id)
);

-- One row per bot account on a channel. agent_id NULL = the default bot (Persona & Sales).
CREATE TABLE IF NOT EXISTS channel_connections (
  id TEXT PRIMARY KEY,
  adapter TEXT NOT NULL,
  name TEXT NOT NULL,
  agent_id TEXT REFERENCES agents(id),
  enabled INTEGER NOT NULL DEFAULT 1,
  -- Encrypted with the vault key, including the webhook secret.
  credentials_json TEXT NOT NULL DEFAULT '{}',
  -- First message of every chat; empty = the built-in text.
  disclosure TEXT NOT NULL DEFAULT '',
  -- Address customers' channels reach us at, for the webhook and for links in alerts.
  public_url TEXT,
  webhook_connected_at TEXT,
  -- No sending before this time: the channel said its quota is used up.
  paused_until TEXT,
  -- Month (YYYY-MM) in which the owner was told about the quota.
  quota_alerted_month TEXT,
  last_message_at TEXT,
  last_error TEXT,
  last_error_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

INSERT OR IGNORE INTO channel_connections (id, adapter, name, created_at, updated_at) VALUES
  ('website', 'website', 'Website',
   strftime('%Y-%m-%dT%H:%M:%fZ', 'now'), strftime('%Y-%m-%dT%H:%M:%fZ', 'now'));

-- Durable queue of incoming messages. The unique key drops messages a channel delivers twice.
--   waiting:    queued, or due for another try
--   processing: the agent is running; runs again if the process stopped
--   sending:    set just before the reply goes out; never runs again
--   done:       finished, payload cleared
CREATE TABLE IF NOT EXISTS channel_inbox (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  connection_id TEXT NOT NULL REFERENCES channel_connections(id) ON DELETE CASCADE,
  message_id TEXT NOT NULL,
  chat_id TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'waiting',
  runs INTEGER NOT NULL DEFAULT 0,
  -- Unix ms. run_after delays a retry; lease_until marks a processing row as alive.
  run_after INTEGER NOT NULL DEFAULT 0,
  lease_until INTEGER NOT NULL DEFAULT 0,
  received_at INTEGER NOT NULL,
  UNIQUE (connection_id, message_id)
);

CREATE INDEX IF NOT EXISTS idx_channel_inbox_open
  ON channel_inbox(connection_id, chat_id, id) WHERE status <> 'done';
CREATE INDEX IF NOT EXISTS idx_channel_inbox_received ON channel_inbox(received_at);

CREATE TABLE IF NOT EXISTS channel_contacts (
  connection_id TEXT NOT NULL REFERENCES channel_connections(id) ON DELETE CASCADE,
  chat_id TEXT NOT NULL,
  -- When the AI and data notice reached the customer.
  disclosed_at TEXT,
  -- When the customer was last told they are over the rate limit.
  limit_notice_at TEXT,
  PRIMARY KEY (connection_id, chat_id)
);

-- Everything recorded before this migration came from the website widget.
ALTER TABLE conversations ADD COLUMN channel TEXT NOT NULL DEFAULT 'website';
ALTER TABLE conversations ADD COLUMN connection_id TEXT NOT NULL DEFAULT 'website';
ALTER TABLE conversations ADD COLUMN customer_name TEXT;
-- Accent-free lower-case name, for the admin search.
ALTER TABLE conversations ADD COLUMN customer_search TEXT;
ALTER TABLE conversations ADD COLUMN agent_id TEXT;

CREATE INDEX IF NOT EXISTS idx_conversations_connection_updated
  ON conversations(connection_id, updated_at DESC);

COMMIT;
