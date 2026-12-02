-- migrate:up
-- Free-tier performance pass: indexes for queries that were full table scans.
CREATE INDEX IF NOT EXISTS idx_feed_session_items_src
  ON feed_session_items(source_type, source_id);
CREATE INDEX IF NOT EXISTS idx_feed_sessions_child_surface
  ON feed_sessions(child_id, surface);
CREATE INDEX IF NOT EXISTS idx_feed_sessions_expires
  ON feed_sessions(expires_at);
CREATE INDEX IF NOT EXISTS idx_chat_upload_sessions_pending_exp
  ON chat_upload_sessions(expires_at) WHERE status IN ('PENDING','EXPIRED');
CREATE INDEX IF NOT EXISTS idx_upload_sessions_pending_exp
  ON upload_sessions(expires_at) WHERE status IN ('PENDING','EXPIRED');
CREATE INDEX IF NOT EXISTS idx_usage_sessions_child_seen
  ON child_usage_sessions(child_id, last_seen_at DESC);
CREATE INDEX IF NOT EXISTS idx_moderation_events_child_created
  ON moderation_events(child_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_reports_target_created
  ON reports(target_type, target_id, created_at);
CREATE INDEX IF NOT EXISTS idx_content_impressions_child_shown
  ON content_impressions(child_id, shown_at DESC);

-- migrate:down
DROP INDEX IF EXISTS idx_content_impressions_child_shown;
DROP INDEX IF EXISTS idx_reports_target_created;
DROP INDEX IF EXISTS idx_moderation_events_child_created;
DROP INDEX IF EXISTS idx_usage_sessions_child_seen;
DROP INDEX IF EXISTS idx_upload_sessions_pending_exp;
DROP INDEX IF EXISTS idx_chat_upload_sessions_pending_exp;
DROP INDEX IF EXISTS idx_feed_sessions_expires;
DROP INDEX IF EXISTS idx_feed_sessions_child_surface;
DROP INDEX IF EXISTS idx_feed_session_items_src;
