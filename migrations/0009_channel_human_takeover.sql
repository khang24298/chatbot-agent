-- Migration 0009: Human takeover / AI pause state for all channel conversations.
-- When bot_paused_until is an ISO-8601 UTC timestamp in the future, the channel
-- worker records incoming customer messages for the admin console without running
-- the LLM or sending an automated reply.
ALTER TABLE channel_contacts ADD COLUMN bot_paused_until TEXT;
