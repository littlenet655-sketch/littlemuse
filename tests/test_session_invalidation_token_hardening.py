"""Offline tests: session_version check, token-flow hardening, OTP table flag."""
from unittest.mock import MagicMock, patch

from flask import Flask, session

import decorators
from auth import service


def _app():
    app = Flask(__name__)
    app.secret_key = "t"

    @app.route("/x/")
    @decorators.login_required
    def x():
        return "ok"

    return app


def _get(app, sess, db_row):
    with patch.object(decorators, "fetch_one", return_value=db_row) as fo:
        with app.test_client() as c:
            with c.session_transaction() as s:
                s.update(sess)
            r = c.get("/x/")
            return r, fo, c


def test_stale_session_version_is_rejected():
    row = {"account_status": "ACTIVE", "role": "PARENT", "session_version": 3}
    r, fo, _ = _get(_app(), {"user_id": 1, "role": "PARENT", "session_version": 2}, row)
    assert r.status_code == 302 and "login" in r.headers["Location"]
    assert fo.call_count == 1


def test_matching_session_version_passes():
    row = {"account_status": "ACTIVE", "role": "PARENT", "session_version": 3}
    r, _, _ = _get(_app(), {"user_id": 1, "role": "PARENT", "session_version": 3}, row)
    assert r.status_code == 200


def test_legacy_session_without_version_still_works():
    row = {"account_status": "ACTIVE", "role": "PARENT", "session_version": 9}
    r, _, _ = _get(_app(), {"user_id": 1, "role": "PARENT"}, row)
    assert r.status_code == 200


def test_unusable_token_map_rows():
    base = {"approval_token": "a", "approval_status": "AWAITING_PARENT_APPROVAL"}
    assert not service._token_map_unusable(dict(base), "v")
    assert service._token_map_unusable({**base, "is_token_used": True}, "v")
    assert service._token_map_unusable({**base, "approved": True}, "v")
    assert service._token_map_unusable({**base, "approval_status": "REJECTED"}, "v")
    assert service._token_map_unusable({**base, "approval_token_expired": True}, "a")
    assert not service._token_map_unusable({**base, "approval_token_expired": True}, "v")


def test_process_parent_verification_refuses_rejected_token():
    data = {"approval_token": "a", "approval_status": "REJECTED", "parent_email": "p@x.com"}
    with patch.object(service, "get_parent_verification_data", return_value=data):
        res = service.process_parent_verification("a", {"parent_name": "P", "consent": "1"})
    assert res["success"] is False


def test_auto_approve_requires_pending_child():
    data = {
        "child_id": 5, "parent_email": "p@x.com", "parent_name": "P",
        "approval_token": "a", "approval_status": "AWAITING_PARENT_APPROVAL",
        "child_name": "C", "child_username": "c", "child_age": 8,
    }
    cur = MagicMock()
    cur.fetchone.side_effect = [{"user_id": 9, "account_status": "ACTIVE"}]
    cur.rowcount = 0
    conn = MagicMock()
    conn.cursor.return_value = cur
    with patch.object(service, "get_parent_verification_data", return_value=data), \
            patch.object(service, "get_db_connection", return_value=conn):
        res = service.process_parent_verification(
            "v", {"parent_name": "P", "consent": "1", "auto_approve": "1"})
    assert res["success"] is False
    conn.rollback.assert_called()
    sqls = [c.args[0] for c in cur.execute.call_args_list]
    assert any("account_status = 'PENDING_APPROVAL'" in q for q in sqls)


def test_otp_ensure_table_skipped_in_production(monkeypatch):
    from auth import parent_email_otp as o
    monkeypatch.setenv("LITTLENET_ENV", "production")
    monkeypatch.setattr(o, "_TABLE_READY", False)
    with patch.object(o, "get_db_connection") as g:
        o._ensure_table()
    g.assert_not_called()


def test_otp_ensure_table_runs_once(monkeypatch):
    from auth import parent_email_otp as o
    monkeypatch.setenv("LITTLENET_ENV", "development")
    monkeypatch.setattr(o, "_TABLE_READY", False)
    with patch.object(o, "get_db_connection", return_value=MagicMock()) as g:
        o._ensure_table()
        o._ensure_table()
    assert g.call_count == 1
