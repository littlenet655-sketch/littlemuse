"""Offline, mock-based tests for the reliability and query-count pass."""
import subprocess
from datetime import datetime
from unittest import mock

import pytest
from flask import Flask
from werkzeug.exceptions import BadRequest


def test_transient_error_classifier():
    from botocore.exceptions import ClientError, EndpointConnectionError
    import psycopg2
    from services.media_processor import _is_transient_error as t

    assert t(ClientError({"Error": {"Code": "500"}}, "GetObject"))
    assert t(EndpointConnectionError(endpoint_url="http://x"))
    assert t(psycopg2.OperationalError("db down"))
    assert t(subprocess.TimeoutExpired("ffmpeg", 5))
    assert t(TimeoutError())
    assert not t(ValueError("bad media"))
    assert not t(RuntimeError("ffmpeg failed"))


def test_controls_cache_ttl_is_short():
    from services import controls
    assert controls._controls_cache_ttl <= 3.0


def test_end_and_log_single_transaction_and_skips_log_when_already_closed():
    from services import usage
    start = datetime(2026, 1, 1, 10, 0, 0)
    end = datetime(2026, 1, 1, 10, 30, 0)
    row = {"child_id": 7, "started_at": start}

    def run(fetched):
        cur = mock.MagicMock()
        cur.fetchone.return_value = fetched
        conn = mock.MagicMock()
        conn.cursor.return_value.__enter__.return_value = cur
        with mock.patch.object(usage, "get_db_connection", return_value=conn):
            result = usage._end_and_log(5, end)
        return result, cur, conn

    ok, cur, conn = run(row)
    assert ok is True
    assert cur.execute.call_count == 2
    assert "ended_at IS NULL" in cur.execute.call_args_list[0][0][0]
    assert "INSERT INTO child_usage_logs" in cur.execute.call_args_list[1][0][0]
    assert cur.execute.call_args_list[1][0][1][4] == 30
    conn.commit.assert_called_once()

    ok, cur, conn = run(None)
    assert ok is False
    assert cur.execute.call_count == 1  # no log insert: another closer won
    conn.commit.assert_called_once()


def test_record_signal_repeated_is_one_execute():
    from services import recommendation_signals as rs
    with mock.patch.object(rs, "execute") as ex:
        assert rs.record_signal_repeated(1, "SOCIAL", 9, "REEL_REPLAY", 20) is True
        assert ex.call_count == 1
        assert ex.call_args[0][1][-1] == 20
        ex.reset_mock()
        rs.record_signal_repeated(1, "SOCIAL", 9, "REEL_REPLAY", 99)
        assert ex.call_args[0][1][-1] == 20  # capped
        ex.reset_mock()
        assert rs.record_signal_repeated(1, "SOCIAL", 9, "REEL_REPLAY", 0) is False
        assert ex.call_count == 0


def test_record_reel_completion_uses_two_writes_for_many_replays():
    from services import recommendation_signals as rs
    with mock.patch.object(rs, "execute") as ex:
        rs.record_reel_completion(1, "SOCIAL", 9, replay_count=20)
        assert ex.call_count == 2


def test_child_id_or_400():
    from services.request_args import child_id_or_400
    kids = [{"user_id": 4}]
    assert child_id_or_400({"child_id": "12"}, kids) == 12
    assert child_id_or_400({}, kids) == 4
    assert child_id_or_400({"child_id": ""}, []) == 0
    with pytest.raises(BadRequest):
        child_id_or_400({"child_id": "abc"}, kids)


def test_comment_error_json_vs_html():
    from uploadPost import routes
    app = Flask(__name__)
    app.secret_key = "t"
    with app.test_request_context("/comment/5/", method="POST", data={"comment": ""}):
        resp = routes._comment_error(5, "empty comment", 400)
        assert resp.status_code == 302
        assert "/post/5/" in resp.headers["Location"]
    with app.test_request_context("/comment/5/", method="POST", headers={"Accept": "application/json"}):
        body, status = routes._comment_error(5, "x", 400, blocked=True)
        assert status == 400
        assert body.get_json()["blocked"] is True
