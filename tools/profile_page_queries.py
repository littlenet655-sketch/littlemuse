"""Count database round trips per page for a child session (read-mostly).

Usage: DATABASE_URL=... python tools/profile_page_queries.py CHILD_ID /path1/ /path2/
Sets the session directly (no password). Heartbeat/usage rows may be written.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from database.connection import pool_metrics_snapshot, reset_pool_metrics, fetch_one  # noqa: E402
from app import create_app  # noqa: E402


def _install_sql_logger(bucket):
    from psycopg2.extras import RealDictCursor
    orig = RealDictCursor.execute

    def execute(self, query, vars=None):
        text = query.decode() if isinstance(query, bytes) else str(query)
        bucket.append(" ".join(text.split())[:110])
        return orig(self, query, vars)

    RealDictCursor.execute = execute


def main(child_id, paths):
    import os
    from collections import Counter
    bucket = []
    if os.getenv("PROFILE_SQL"):
        _install_sql_logger(bucket)
    app = create_app()
    row = fetch_one("SELECT session_version FROM users WHERE user_id=%s AND role='CHILD'", (child_id,)) or {}
    client = app.test_client()
    with client.session_transaction() as s:
        s.update({"user_id": child_id, "role": "CHILD", "session_version": row.get("session_version") or 1})
    for path in paths:
        reset_pool_metrics()
        import time
        t = time.perf_counter()
        r = client.get(path)
        ms = (time.perf_counter() - t) * 1000
        c = pool_metrics_snapshot()["counts"]
        if bucket:
            for q, n in Counter(bucket).most_common(12):
                print(f"      {n:3d}x {q}")
            bucket.clear()
        print(f"{r.status_code} {path:34s} {ms:7.0f} ms  checkouts={c.get('pool_checkouts',0):3d} sql_helper_calls={c.get('sql_calls',0):3d} commits={c.get('commits',0)}")


if __name__ == "__main__":
    main(int(sys.argv[1]), sys.argv[2:])
