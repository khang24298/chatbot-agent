-- Migration 0010: per-agent configs (model/retrieval/persona), KB vector namespace,
-- hot-data policy authorization, and chat roles with per-channel user overrides.
BEGIN;

-- 1. Chat Roles (distinct from Admin RBAC roles: owner/editor/agent/auditor).
CREATE TABLE IF NOT EXISTS chat_roles (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  is_system INTEGER NOT NULL DEFAULT 0,
  kb_access_mode TEXT NOT NULL DEFAULT 'allowlist',
  tools_mode TEXT NOT NULL DEFAULT 'inherit_agent',
  allowed_tools_json TEXT NOT NULL DEFAULT '[]',
  handoff_rule TEXT NOT NULL DEFAULT 'inherit',
  preferred_tier TEXT NOT NULL DEFAULT 'inherit',
  allowed_route_ids_json TEXT NOT NULL DEFAULT '[]',
  rate_limit_per_10_min INTEGER,
  rate_limit_per_day INTEGER,
  can_use_cache INTEGER NOT NULL DEFAULT 1,
  instructions TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chat_role_knowledge_bases (
  role_id TEXT NOT NULL REFERENCES chat_roles(id) ON DELETE CASCADE,
  kb_id TEXT NOT NULL REFERENCES knowledge_bases(id),
  PRIMARY KEY (role_id, kb_id)
);

-- Seed default 'guest' role (backward compatible: all_agent_kbs; admin can switch to allowlist).
INSERT OR IGNORE INTO chat_roles (
  id, name, description, is_system, kb_access_mode, tools_mode, handoff_rule, created_at, updated_at
) VALUES (
  'guest',
  'Khách (Mặc định)',
  'Quyền mặc định cho người dùng chưa được gán vai trò riêng trên kênh.',
  1,
  'all_agent_kbs',
  'inherit_agent',
  'inherit',
  strftime('%Y-%m-%dT%H:%M:%fZ', 'now'),
  strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
);

-- 2. Per-channel user role overrides (keyed by connection_id + external user_id).
CREATE TABLE IF NOT EXISTS channel_user_roles (
  connection_id TEXT NOT NULL REFERENCES channel_connections(id) ON DELETE CASCADE,
  user_id TEXT NOT NULL,
  role_id TEXT NOT NULL REFERENCES chat_roles(id),
  display_name TEXT,
  note TEXT NOT NULL DEFAULT '',
  updated_by TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (connection_id, user_id)
);

CREATE INDEX IF NOT EXISTS idx_channel_user_roles_role ON channel_user_roles(role_id);

-- 3. Default role per channel connection (Website, Zalo, Telegram, Messenger...).
-- SQLite forbids REFERENCES on ALTER TABLE ADD COLUMN with a non-NULL default;
-- referential integrity is enforced by the store layer (chat_roles).
ALTER TABLE channel_connections
  ADD COLUMN default_role_id TEXT NOT NULL DEFAULT 'guest';

-- 4. Per-agent model routing, retrieval, and persona override configs.
ALTER TABLE agents ADD COLUMN model_config_json TEXT NOT NULL DEFAULT '{}';
ALTER TABLE agents ADD COLUMN retrieval_config_json TEXT NOT NULL DEFAULT '{}';
ALTER TABLE agents ADD COLUMN persona_json TEXT NOT NULL DEFAULT '{}';

-- 5. Optional vector namespace and embedding model at the Knowledge Base level.
ALTER TABLE knowledge_bases ADD COLUMN vector_namespace TEXT NOT NULL DEFAULT 'kb';
ALTER TABLE knowledge_bases ADD COLUMN embedding_model TEXT;

-- 6. Hot-data authorization sharing policy_id with knowledge_bases.
-- SQLite forbids REFERENCES on ALTER TABLE ADD COLUMN with a non-NULL default;
-- referential integrity is enforced by the store layer (knowledge_bases).
ALTER TABLE hot_data_sources
  ADD COLUMN policy_id TEXT NOT NULL DEFAULT 'public';

CREATE INDEX IF NOT EXISTS idx_hot_data_policy_id ON hot_data_sources(policy_id);

-- 7. External user tracking and policy-scoped conversation history isolation.
ALTER TABLE conversations ADD COLUMN external_user_id TEXT;
ALTER TABLE conversations ADD COLUMN last_role_id TEXT;

CREATE INDEX IF NOT EXISTS idx_conversations_conn_user
  ON conversations(connection_id, external_user_id);

ALTER TABLE conversation_messages ADD COLUMN role_id TEXT;
ALTER TABLE conversation_messages ADD COLUMN policy_scope TEXT;

COMMIT;
