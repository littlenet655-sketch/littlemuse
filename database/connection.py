import threading
import os
import time
from collections import Counter
from dotenv import load_dotenv
load_dotenv()

_pool = None
_pool_lock = threading.Lock()
_validation_lock = threading.Lock()
_validation_cache = {}
_pool_metrics = Counter()
_pool_metric_seconds = Counter()
# Neon free-tier hardening: when the project is over quota (or the endpoint is
# disabled) every new connection fails the same way until the quota resets.
# Retrying burns Modal credit and floods logs, so open a short circuit breaker
# and fail fast with a typed error callers can turn into a clean 503.
_QUOTA_BREAKER_SECONDS = max(5.0, float(os.getenv("DB_QUOTA_BREAKER_SECONDS", "60")))
_quota_blocked_until = 0.0
_quota_last_error = ""
_QUOTA_MARKERS = (
    "exceeded the quota",
    "exceeded the data transfer",
    "compute time quota",
    "endpoint has been disabled",
    "endpoint is disabled",
    "project has exceeded",
)
_VALIDATION_INTERVAL_SECONDS = max(
    0.0, float(os.getenv("DB_POOL_VALIDATION_INTERVAL_SECONDS", "30"))
)


def _metric(name, elapsed=None, amount=1):
    with _validation_lock:
        _pool_metrics[name] += amount
        if elapsed is not None:
            _pool_metric_seconds[name] += elapsed


def pool_metrics_snapshot():
    """Return connection-pool timing counters without query parameters or secrets."""
    with _validation_lock:
        counts = dict(_pool_metrics)
        seconds = dict(_pool_metric_seconds)
    return {
        "counts": counts,
        "seconds": seconds,
        "validation_interval_seconds": _VALIDATION_INTERVAL_SECONDS,
    }


def reset_pool_metrics():
    """Reset disposable/test diagnostics and cached validation state."""
    with _validation_lock:
        _pool_metrics.clear()
        _pool_metric_seconds.clear()
        _validation_cache.clear()


def _validation_is_recent(raw_conn):
    if _VALIDATION_INTERVAL_SECONDS <= 0:
        return False
    with _validation_lock:
        entry = _validation_cache.get(id(raw_conn))
        if not entry or entry[0] is not raw_conn:
            return False
        return time.monotonic() - entry[1] < _VALIDATION_INTERVAL_SECONDS


def _remember_validation(raw_conn):
    with _validation_lock:
        _validation_cache[id(raw_conn)] = (raw_conn, time.monotonic())


def _forget_validation(raw_conn):
    with _validation_lock:
        entry = _validation_cache.get(id(raw_conn))
        if entry and entry[0] is raw_conn:
            _validation_cache.pop(id(raw_conn), None)


def _database_url():
    # Config enforces explicit DATABASE_URL for HTTPS/production deployments.
    from config import Config
    return Config.DATABASE_URL


def _database_timezone() -> str:
    """Return a validated IANA timezone for every PostgreSQL session.

    Screen-time accounting uses CURRENT_DATE/NOW() in SQL while quiet hours use
    APP_TIMEZONE in Python. Setting the DB session timezone centrally keeps both
    policies on the same local day boundary instead of silently using the
    provider's default (commonly UTC).
    """
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    raw = (os.getenv("APP_TIMEZONE") or "Asia/Kolkata").strip() or "Asia/Kolkata"
    try:
        ZoneInfo(raw)
    except (ZoneInfoNotFoundError, ValueError):
        return "UTC"
    return raw


def _connect_kwargs() -> dict:
    return {
        "cursor_factory": __import__("psycopg2.extras", fromlist=["RealDictCursor"]).RealDictCursor,
        "options": f"-c timezone={_database_timezone()}",
    }


def _get_pool():
    global _pool
    if _pool is None or _pool.closed:
        with _pool_lock:
            if _pool is None or _pool.closed:
                try:
                    from psycopg2.pool import ThreadedConnectionPool
                    from psycopg2.extras import RealDictCursor
                except ImportError as exc:
                    raise RuntimeError('psycopg2 is required. Install requirements-core.txt') from exc
                started = time.monotonic()
                minconn = max(1, int(os.getenv("DB_POOL_MIN_CONNECTIONS", "2")))
                maxconn = max(minconn, int(os.getenv("DB_POOL_MAX_CONNECTIONS", "20")))
                from psycopg2 import OperationalError as _OpErr
                last_exc = None
                new_pool = None
                for attempt in range(3):
                    try:
                        new_pool = ThreadedConnectionPool(minconn, maxconn, _database_url(), cursor_factory=RealDictCursor, options=f"-c timezone={_database_timezone()}")
                        break
                    except _OpErr as exc:
                        last_exc = exc
                        if is_quota_error(exc):
                            _open_quota_breaker(exc)
                            raise DatabaseQuotaError(f"database quota exceeded: {exc}") from exc
                        # Neon cold start / transient network: short bounded backoff.
                        # A refused connection means nothing is listening, so
                        # retrying only adds delay. Never sleep after the last try.
                        if "refused" in str(exc).lower() or attempt == 2:
                            break
                        time.sleep(0.4 * (attempt + 1))
                if new_pool is None:
                    raise last_exc
                _pool = new_pool
                _metric("pool_creations", time.monotonic() - started)
                _metric("connection_creations", amount=minconn)
    return _pool


def _discard_connection(pool, conn):
    _forget_validation(conn)
    try:pool.putconn(conn, close=True)
    except Exception:
        try:conn.close()
        except Exception:pass
    _metric("connection_discards")


def _connection_is_usable(conn):
    if conn.closed:return False
    try:
        started = time.monotonic()
        conn.rollback()
        with conn.cursor() as cur:cur.execute('SELECT 1')
        conn.rollback()
        _metric("validation_selects", time.monotonic() - started)
        _remember_validation(conn)
        return True
    except Exception:
        _metric("validation_failures")
        return False


class PooledConnectionWrapper:
    def __init__(self, pool, conn):self._pool=pool;self._conn=conn;self._closed=False
    def close(self):
        if self._closed:return
        self._closed=True
        if not self._pool or self._pool.closed:
            try:self._conn.close()
            except Exception:pass
            return
        try:
            started = time.monotonic()
            if self._conn.closed:raise RuntimeError('connection is closed')
            self._conn.rollback()
            _metric("connection_returns", time.monotonic() - started)
        except Exception:_discard_connection(self._pool,self._conn)
        else:self._pool.putconn(self._conn)
    def __getattr__(self,name):return getattr(self._conn,name)
    def __enter__(self):
        self._conn.__enter__()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        try:
            return self._conn.__exit__(exc_type, exc_val, exc_tb)
        finally:
            self.close()


def is_quota_error(exc) -> bool:
    text = str(exc or "").lower()
    return any(marker in text for marker in _QUOTA_MARKERS)


def _open_quota_breaker(exc):
    global _quota_blocked_until, _quota_last_error
    _quota_blocked_until = time.monotonic() + _QUOTA_BREAKER_SECONDS
    _quota_last_error = str(exc).strip().splitlines()[0][:200] if str(exc).strip() else "quota"
    _metric("quota_breaker_opened")


def quota_breaker_state():
    """Non-secret status for health endpoints and crons."""
    remaining = max(0.0, _quota_blocked_until - time.monotonic())
    return {"open": remaining > 0, "retry_after_seconds": int(remaining) + (1 if remaining else 0), "reason": _quota_last_error if remaining else ""}


class PoolExhaustedError(RuntimeError):
    """Raised when the configured connection pool cannot serve a connection.

    Production must never bypass DB_POOL_MAX_CONNECTIONS with an unrestricted
    direct psycopg2 connection when the pool is exhausted or unhealthy.
    """


class DatabaseQuotaError(PoolExhaustedError):
    """The managed database refuses connections because its quota is spent."""


def get_db_connection():
    state = quota_breaker_state()
    if state["open"]:
        _metric("quota_breaker_fast_fails")
        raise DatabaseQuotaError(f"database quota exceeded; retry in {state['retry_after_seconds']}s ({state['reason']})")
    pool = _get_pool()
    maxconn = max(1, int(os.getenv("DB_POOL_MAX_CONNECTIONS", "20")))
    minconn = max(1, int(os.getenv("DB_POOL_MIN_CONNECTIONS", "2")))
    max_attempts = max(minconn + 2, 5)
    last_error: Exception | None = None
    for attempt in range(max_attempts):
        try:
            started = time.monotonic()
            raw_conn = pool.getconn()
        except Exception as exc:
            if last_error is None:
                last_error = exc
            _metric("pool_checkout_failures")
            from psycopg2 import OperationalError
            if is_quota_error(exc):
                _open_quota_breaker(exc)
                raise DatabaseQuotaError(f"database quota exceeded: {exc}") from exc
            if isinstance(exc, OperationalError) and attempt < max_attempts - 1:
                time.sleep(min(0.2 * (attempt + 1), 0.5))
                continue
            break
        _metric("pool_checkouts", time.monotonic() - started)
        if raw_conn.closed:
            _discard_connection(pool, raw_conn)
            continue
        if _validation_is_recent(raw_conn):
            _metric("validation_skips")
            return PooledConnectionWrapper(pool, raw_conn)
        if _connection_is_usable(raw_conn):
            return PooledConnectionWrapper(pool, raw_conn)
        _discard_connection(pool, raw_conn)
        last_error = RuntimeError("pooled database connections failed validation")
        if attempt < max_attempts - 1:
            time.sleep(min(0.15 * (attempt + 1), 0.5))
    detail = f"{type(last_error).__name__}: {last_error}" if last_error else "no usable connection"
    raise PoolExhaustedError(
        f"database connection pool exhausted (DB_POOL_MAX_CONNECTIONS={maxconn}): {detail}"
    ) from last_error


def fetch_one(sql, params=()):
    conn=get_db_connection()
    try:
        started = time.monotonic()
        with conn.cursor() as cur:cur.execute(sql,params);row=cur.fetchone()
        _metric("sql_calls", time.monotonic() - started)
        return row
    finally:conn.close()


def fetch_all(sql, params=()):
    conn=get_db_connection()
    try:
        started = time.monotonic()
        with conn.cursor() as cur:cur.execute(sql,params);rows=cur.fetchall()
        _metric("sql_calls", time.monotonic() - started)
        return rows
    finally:conn.close()


def execute(sql, params=(), returning=False):
    conn=get_db_connection()
    try:
        started = time.monotonic()
        with conn.cursor() as cur:
            cur.execute(sql,params);row=cur.fetchone() if returning else None
        _metric("sql_calls", time.monotonic() - started)
        started = time.monotonic()
        conn.commit()
        _metric("commits", time.monotonic() - started)
        return row
    except Exception:
        started = time.monotonic()
        try:
            conn.rollback()
        finally:
            _metric("rollbacks", time.monotonic() - started)
        raise
    finally:conn.close()


def execute_count(sql, params=()):
    """Execute one mutation and return PostgreSQL's authoritative affected-row count."""
    conn=get_db_connection()
    try:
        started = time.monotonic()
        with conn.cursor() as cur:cur.execute(sql,params);count=cur.rowcount
        _metric("sql_calls", time.monotonic() - started)
        started = time.monotonic()
        conn.commit()
        _metric("commits", time.monotonic() - started)
        return count
    except Exception:
        started = time.monotonic()
        try:
            conn.rollback()
        finally:
            _metric("rollbacks", time.monotonic() - started)
        raise
    finally:conn.close()
