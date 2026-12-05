"""Tests for fresh-upload-first recommendation and subsequent session shuffling."""
from datetime import datetime, timedelta, timezone

import services.curated_feed as cf


def test_normalize_social_item_exposes_top_level_child_id():
    item = cf.normalize_social_item({
        "post_id": 42,
        "child_id": 86,
        "full_name": "Maya Sharma",
        "media_type": "IMAGE",
        "media_path": "uploads/r2/test.jpg",
    })
    assert item["child_id"] == 86
    assert item["ranking_metadata"]["child_id"] == 86


def test_fresh_unseen_social_upload_comes_first_then_not_pinned_after_served(monkeypatch):
    now = datetime.now(timezone.utc)
    fresh_social = {
        "source_type": "SOCIAL",
        "source_id": 999,
        "post_id": 999,
        "category": "Science & Gardening",
        "created_at": (now - timedelta(minutes=2)).isoformat(),
        "ranking_metadata": {"created_at": (now - timedelta(minutes=2)).isoformat(), "child_id": 10},
    }
    older_social = {
        "source_type": "SOCIAL",
        "source_id": 500,
        "post_id": 500,
        "category": "Art & Creative Hobbies",
        "created_at": (now - timedelta(days=3)).isoformat(),
        "ranking_metadata": {"created_at": (now - timedelta(days=3)).isoformat(), "child_id": 11},
    }
    curated_item = {
        "source_type": "CURATED",
        "source_id": 10,
        "post_id": 10,
        "category": "Nature & Animals",
        "editorial_weight": 5.0,
        "ranking_metadata": {"published_at": (now - timedelta(days=1)).isoformat(), "is_curated": True},
    }

    served_set = set()
    inserted_sessions = []

    monkeypatch.setattr(cf, "_session_source_keys", lambda *a, **kw: set(served_set))
    monkeypatch.setattr(cf, "_served_window_keys", lambda *a, **kw: set(served_set))
    monkeypatch.setattr(cf, "_last_served_map", lambda *a, **kw: {k: now - timedelta(minutes=1) for k in served_set})
    monkeypatch.setattr(cf, "fetch_curated_candidates", lambda *a, **kw: [dict(curated_item)])
    monkeypatch.setattr(cf, "fetch_social_candidates", lambda *a, **kw: [dict(older_social), dict(fresh_social)])

    import services.recommendation as rec
    monkeypatch.setattr(rec, "rank_candidates", lambda cid, rows, shuffle=False: list(rows))
    monkeypatch.setattr(rec, "apply_diversity_and_balance", lambda rows, max_consecutive=2: list(rows))

    def fake_execute(sql, params=(), returning=False):
        if "INSERT INTO feed_sessions" in sql:
            return {"session_id": f"sess-{len(inserted_sessions) + 1}"}
        return None

    monkeypatch.setattr(cf, "execute", fake_execute)

    class FakeCursor:
        def __enter__(self): return self
        def __exit__(self, *a): pass
    class FakeConn:
        def cursor(self): return FakeCursor()
        def commit(self): pass
        def rollback(self): pass
        def close(self): pass

    import psycopg2.extras as pe
    monkeypatch.setattr(cf, "get_db_connection", lambda: FakeConn())
    monkeypatch.setattr(pe, "execute_values", lambda cur, sql, recs: inserted_sessions.append(recs))

    # Session 1: fresh unseen upload MUST be first (index 0)
    _, items1 = cf.get_or_create_feed_session(86, surface="FEED")
    assert items1[0]["source_type"] == "SOCIAL"
    assert items1[0]["source_id"] == 999

    # Mark all Session 1 items as served; next session should NOT have 999 in unseen_social
    for it in items1:
        served_set.add((it["source_type"], int(it["source_id"])))

    # Force a non-zero rotation offset so we prove the exhausted pool rotates
    # and does NOT pin 999 at index 0 on subsequent refreshes.
    monkeypatch.setattr(cf, "_rotation_offset", lambda cid, n: 1)

    # New session with exhausted catalog rotates/shuffles without pinning 999 first forever
    _, items2 = cf.get_or_create_feed_session(86, surface="FEED")
    assert len(items2) == 3
    assert items2[0]["source_id"] != 999
