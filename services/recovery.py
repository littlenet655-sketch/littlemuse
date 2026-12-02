"""Scheduled recovery sweep: stale media jobs + abandoned upload sessions.

Runs every 2 hours from Modal (``modal_web.recovery_sweep``) and remains
available manually via ``POST /api/mobile/v2/maintenance/reap-stale-jobs``.

Without a schedule, stuck PROCESSING media jobs and abandoned direct-to-R2
quarantine uploads accumulate until someone remembers to hit the manual
endpoint. Each recovery step is independent: a failure in one is recorded in
the result dict and the others still run, so one broken sweep never starves
the rest.
"""
from __future__ import annotations

from typing import Any


def run_recovery_sweep(stale_job_seconds: int = 300) -> dict[str, Any]:
    """Run all three recovery passes; never let one failure block the others."""
    results: dict[str, Any] = {}

    try:
        from services.media_processor import reap_stale_media_jobs

        results["stale_media_jobs"] = reap_stale_media_jobs(stale_seconds=stale_job_seconds)
    except Exception as exc:
        results["stale_media_jobs"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    try:
        from services.media_processor import reconcile_abandoned_upload_sessions

        results["abandoned_uploads"] = reconcile_abandoned_upload_sessions()
    except Exception as exc:
        results["abandoned_uploads"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    try:
        from services.chat_media import reconcile_abandoned_chat_upload_sessions

        results["abandoned_chat_uploads"] = reconcile_abandoned_chat_upload_sessions()
    except Exception as exc:
        results["abandoned_chat_uploads"] = {
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
        }

    try:
        results["retention"] = prune_old_rows()
    except Exception as exc:
        results["retention"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    return results


# Keeps the Neon free tier (0.5 GB) from filling with expired helper rows.
_RETENTION_SQL = (
    ("feed_sessions", "DELETE FROM feed_sessions WHERE session_id IN (SELECT session_id FROM feed_sessions WHERE expires_at < NOW() - INTERVAL '2 days' LIMIT 2000)"),
    ("content_impressions", "DELETE FROM content_impressions WHERE ctid IN (SELECT ctid FROM content_impressions WHERE shown_at < NOW() - INTERVAL '30 days' LIMIT 5000)"),
    ("recommendation_signals", "DELETE FROM recommendation_signals WHERE ctid IN (SELECT ctid FROM recommendation_signals WHERE created_at < NOW() - INTERVAL '60 days' LIMIT 5000)"),
    ("moderation_signal_cache", "DELETE FROM moderation_signal_cache WHERE ctid IN (SELECT ctid FROM moderation_signal_cache WHERE created_at < NOW() - INTERVAL '90 days' LIMIT 5000)"),
)


def prune_old_rows() -> dict[str, Any]:
    """Delete expired rows in small batches; each table is independent."""
    from database.connection import execute_count as execute

    out: dict[str, Any] = {}
    for name, sql in _RETENTION_SQL:
        try:
            out[name] = execute(sql)
        except Exception as exc:
            out[name] = f"error: {type(exc).__name__}"
    return out
