-- Migration 0002: Model Fallback Health, Editable KB Docs, and User Conversations + Feedback

CREATE TABLE IF NOT EXISTS llm_route_health (
  route_key TEXT PRIMARY KEY,
  route_id TEXT NOT NULL,
  modality TEXT NOT NULL,
  provider TEXT NOT NULL,
  model TEXT NOT NULL,
  consecutive_failures INTEGER NOT NULL DEFAULT 0,
  total_ok INTEGER NOT NULL DEFAULT 0,
  total_fail INTEGER NOT NULL DEFAULT 0,
  last_ok_at TEXT,
  last_error_at TEXT,
  last_error_status INTEGER,
  last_error_msg TEXT,
  cooldown_until TEXT,
  updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_llm_route_health_route_id
  ON llm_route_health(route_id);

CREATE TABLE IF NOT EXISTS kb_documents (
  source_id TEXT PRIMARY KEY,
  raw_content TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS conversations (
  session_id TEXT PRIMARY KEY,
  lang TEXT NOT NULL DEFAULT 'vi',
  status TEXT NOT NULL DEFAULT 'open',
  flagged INTEGER NOT NULL DEFAULT 0,
  flag_reason TEXT,
  last_rating TEXT,
  message_count INTEGER NOT NULL DEFAULT 0,
  last_user_message TEXT,
  last_model TEXT,
  last_provider TEXT,
  admin_notes TEXT,
  notified_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_conversations_flagged_updated
  ON conversations(flagged DESC, updated_at DESC);

CREATE INDEX IF NOT EXISTS idx_conversations_status_updated
  ON conversations(status, updated_at DESC);

CREATE TABLE IF NOT EXISTS conversation_messages (
  id TEXT PRIMARY KEY,
  session_id TEXT NOT NULL,
  role TEXT NOT NULL,
  content TEXT NOT NULL,
  has_images INTEGER NOT NULL DEFAULT 0,
  image_count INTEGER NOT NULL DEFAULT 0,
  layer TEXT,
  provider TEXT,
  model TEXT,
  fallback_used INTEGER NOT NULL DEFAULT 0,
  sources_json TEXT,
  tools_used_json TEXT,
  rating TEXT,
  feedback_note TEXT,
  rated_at TEXT,
  created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_conv_messages_session_created
  ON conversation_messages(session_id, created_at ASC);
