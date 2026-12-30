-- Migration 0011: Active Learning & Proactive Follow-Up
BEGIN;

-- 1. Proactive tracking columns on conversations
ALTER TABLE conversations ADD COLUMN proactive_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE conversations ADD COLUMN last_proactive_at TEXT;
ALTER TABLE conversations ADD COLUMN last_proactive_for_msg_id TEXT;

-- 2. Learning signals captured from live turns, flags, and user reactions
CREATE TABLE IF NOT EXISTS learning_signals (
  id TEXT PRIMARY KEY,
  session_id TEXT NOT NULL,
  message_id TEXT,
  trigger_message_id TEXT,
  lang TEXT NOT NULL DEFAULT 'vi',
  channel TEXT NOT NULL DEFAULT 'website',
  signal_type TEXT NOT NULL, -- 'flagged' | 'rating_down' | 'implicit_dissatisfied' | 'rating_up' | 'implicit_positive'
  polarity TEXT NOT NULL,    -- 'negative' | 'positive'
  priority INTEGER NOT NULL DEFAULT 1, -- 3=flagged/down, 2=implicit_dissatisfied/up, 1=implicit_positive
  confidence REAL NOT NULL DEFAULT 1.0,
  reason TEXT,
  user_question TEXT,
  assistant_answer TEXT,
  followup_text TEXT,
  decision_json TEXT,
  status TEXT NOT NULL DEFAULT 'new', -- 'new' | 'processed' | 'dismissed'
  judge_reason TEXT,
  proposal_id TEXT,
  created_at TEXT NOT NULL,
  processed_at TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_learning_signals_dedup
  ON learning_signals(session_id, COALESCE(message_id, ''), signal_type);
CREATE INDEX IF NOT EXISTS idx_learning_signals_status_created
  ON learning_signals(status, priority DESC, created_at ASC);

-- 3. Admin-reviewable improvement & reinforcement proposals
CREATE TABLE IF NOT EXISTS learning_proposals (
  id TEXT PRIMARY KEY,
  run_id TEXT,
  kind TEXT NOT NULL,          -- 'fix' | 'reinforce'
  target_type TEXT NOT NULL,   -- 'kb' | 'hot_data' | 'persona' | 'golden_qa'
  target_id TEXT NOT NULL DEFAULT '',
  topic_key TEXT NOT NULL DEFAULT '',
  title TEXT NOT NULL,
  diagnosis TEXT NOT NULL,
  root_cause TEXT,
  confidence REAL NOT NULL DEFAULT 0.7,
  priority TEXT NOT NULL DEFAULT 'medium', -- 'high' | 'medium' | 'low'
  signal_count INTEGER NOT NULL DEFAULT 1,
  evidence_json TEXT NOT NULL DEFAULT '[]',
  proposed_payload_json TEXT NOT NULL,
  admin_edited_payload_json TEXT,
  rollback_snapshot_json TEXT,
  applied_result_json TEXT,
  status TEXT NOT NULL DEFAULT 'pending', -- 'pending' | 'approved' | 'applied' | 'rejected' | 'rolled_back' | 'failed'
  reviewed_by TEXT,
  review_note TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  reviewed_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_learning_proposals_status_kind
  ON learning_proposals(status, kind, created_at DESC);

-- 4. Synthesis cron run audit log
CREATE TABLE IF NOT EXISTS learning_runs (
  id TEXT PRIMARY KEY,
  trigger_source TEXT NOT NULL, -- 'cron' | 'manual'
  status TEXT NOT NULL,         -- 'running' | 'completed' | 'failed'
  signals_scanned INTEGER NOT NULL DEFAULT 0,
  signals_confirmed INTEGER NOT NULL DEFAULT 0,
  signals_dismissed INTEGER NOT NULL DEFAULT 0,
  proposals_created INTEGER NOT NULL DEFAULT 0,
  proposals_merged INTEGER NOT NULL DEFAULT 0,
  error_message TEXT,
  started_at TEXT NOT NULL,
  finished_at TEXT
);

COMMIT;
