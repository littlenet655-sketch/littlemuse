"""Offline test: Neon quota errors open a circuit breaker and fail fast."""
import pytest

from database import connection as c


class _Quota(Exception):
    pass


def test_quota_message_detected_and_breaker_fails_fast(monkeypatch):
    msg = 'connection failed: ERROR: Your account or project has exceeded the quota. Upgrade your plan'
    assert c.is_quota_error(Exception(msg))
    assert not c.is_quota_error(Exception("timeout expired"))

    monkeypatch.setattr(c, "_quota_blocked_until", 0.0)
    c._open_quota_breaker(Exception(msg))
    try:
        state = c.quota_breaker_state()
        assert state["open"] and state["retry_after_seconds"] >= 1
        # Must raise before touching the pool or the network.
        monkeypatch.setattr(c, "_get_pool", lambda: pytest.fail("pool must not be used"))
        with pytest.raises(c.DatabaseQuotaError):
            c.get_db_connection()
        assert issubclass(c.DatabaseQuotaError, c.PoolExhaustedError)
    finally:
        c._quota_blocked_until = 0.0
