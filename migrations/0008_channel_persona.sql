-- Migration 0008: persona settings per channel, and which agent wrote each message.
BEGIN;

-- Only what differs from the agent (ChannelPersonaOverride); '{}' = everything is inherited.
ALTER TABLE channel_connections ADD COLUMN persona_override_json TEXT NOT NULL DEFAULT '{}';

-- NULL = the default bot. An agent only sees its own part of a chat as context.
ALTER TABLE conversation_messages ADD COLUMN agent_id TEXT;
UPDATE conversation_messages
SET agent_id = (SELECT c.agent_id FROM conversations c
                WHERE c.session_id = conversation_messages.session_id);

COMMIT;
