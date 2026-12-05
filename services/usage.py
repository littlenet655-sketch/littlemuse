from datetime import datetime,time,date
import json
import time as _time
from database.connection import fetch_one,fetch_all,execute,get_db_connection
from services.demo_accounts import is_demo_unlimited


def _end_and_log(session_id, end_at):
    """Close one open session and write its usage log in one transaction.

    The UPDATE only matches a still-open row, so a concurrent close cannot
    log the same minutes twice. Returns True if this call closed the session.
    """
    conn=get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                'UPDATE child_usage_sessions SET ended_at=%s WHERE usage_session_id=%s AND ended_at IS NULL RETURNING *',
                (end_at,session_id),
            )
            row=cur.fetchone()
            if row:
                mins=max(0,int((end_at-row['started_at']).total_seconds()/60))
                cur.execute(
                    'INSERT INTO child_usage_logs(child_id,usage_date,login_time,logout_time,duration_minutes) VALUES(%s,%s,%s,%s,%s)',
                    (row['child_id'],row['started_at'].date(),row['started_at'],end_at,mins),
                )
        conn.commit()
        return bool(row)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _finalize_open(child_id):
    rows=fetch_all('SELECT * FROM child_usage_sessions WHERE child_id=%s AND ended_at IS NULL',(child_id,))
    for row in rows:
        end_at=row['last_seen_at'] or row['started_at'];_end_and_log(row['usage_session_id'],end_at)


def start_session(child_id):
    """Atomically replace any open usage session with exactly one new session.

    A transaction-scoped advisory lock prevents simultaneous logins from both
    observing "no open session" and creating two live sessions that would
    double-count screen time.
    """
    conn=get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(%s, %s)", (842102, int(child_id)))
            cur.execute(
                "SELECT * FROM child_usage_sessions WHERE child_id=%s AND ended_at IS NULL FOR UPDATE",
                (child_id,),
            )
            rows=cur.fetchall()
            for row in rows:
                cur.execute("SELECT LOCALTIMESTAMP AS now")
                now=cur.fetchone()['now']
                end_at=row['last_seen_at'] or row['started_at']
                if end_at > now:
                    end_at=now
                mins=max(0,int((end_at-row['started_at']).total_seconds()/60))
                cur.execute(
                    "UPDATE child_usage_sessions SET ended_at=%s WHERE usage_session_id=%s",
                    (end_at,row['usage_session_id']),
                )
                cur.execute(
                    "INSERT INTO child_usage_logs(child_id,usage_date,login_time,logout_time,duration_minutes) VALUES(%s,%s,%s,%s,%s)",
                    (row['child_id'],row['started_at'].date(),row['started_at'],end_at,mins),
                )
            cur.execute(
                "INSERT INTO child_usage_sessions(child_id) VALUES(%s) RETURNING usage_session_id,session_key,started_at",
                (child_id,),
            )
            created=cur.fetchone()
        conn.commit()
        return created
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


HEARTBEAT_WRITE_INTERVAL_SECONDS = 20


def heartbeat(session_key):
    """Mark the usage session alive.

    Neon free-tier hardening: one round trip (row + DB clock) instead of three,
    and the UPDATE is skipped when last_seen_at is already fresh. Screen-time
    accuracy stays within HEARTBEAT_WRITE_INTERVAL_SECONDS.
    """
    row=fetch_one('SELECT *, LOCALTIMESTAMP AS db_now FROM child_usage_sessions WHERE session_key=%s AND ended_at IS NULL',(session_key,))
    if not row:return None
    now=row['db_now']
    if row['started_at'].date()<now.date():
        midnight=datetime.combine(now.date(),time.min)
        conn=get_db_connection()
        try:
            with conn.cursor() as cur:
                # Guard on the old started_at so a concurrent rollover/close logs the span once.
                cur.execute(
                    'UPDATE child_usage_sessions SET started_at=%s,last_seen_at=%s WHERE usage_session_id=%s AND ended_at IS NULL AND started_at=%s',
                    (midnight,now,row['usage_session_id'],row['started_at']),
                )
                if cur.rowcount:
                    mins=max(0,int((midnight-row['started_at']).total_seconds()/60))
                    cur.execute(
                        'INSERT INTO child_usage_logs(child_id,usage_date,login_time,logout_time,duration_minutes) VALUES(%s,%s,%s,%s,%s)',
                        (row['child_id'],row['started_at'].date(),row['started_at'],midnight,mins),
                    )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return True
    last=row.get('last_seen_at')
    if last is not None and 0<=(now-last).total_seconds()<HEARTBEAT_WRITE_INTERVAL_SECONDS:
        return True
    execute('UPDATE child_usage_sessions SET last_seen_at=%s WHERE usage_session_id=%s',(now,row['usage_session_id']))
    return True


def close_session(session_key):
    heartbeat(session_key);row=fetch_one('SELECT * FROM child_usage_sessions WHERE session_key=%s AND ended_at IS NULL',(session_key,))
    if not row:return
    end_at=row['last_seen_at'] or row['started_at'];_end_and_log(row['usage_session_id'],end_at)


def seconds_today(child_id):
    """Return aggregate elapsed seconds before rounding to display minutes.

    Summing timestamps instead of per-session integer minutes prevents repeated
    short sessions (for example 59 seconds each) from disappearing completely.
    """
    logged=fetch_one('''SELECT COALESCE(SUM(GREATEST(EXTRACT(EPOCH FROM (logout_time-login_time)),0)),0) total
        FROM child_usage_logs WHERE child_id=%s AND usage_date=CURRENT_DATE''',(child_id,))['total']
    active=fetch_one("""SELECT COALESCE(SUM(GREATEST(EXTRACT(EPOCH FROM (last_seen_at-started_at)),0)),0) total
        FROM child_usage_sessions WHERE child_id=%s AND ended_at IS NULL AND started_at::date=CURRENT_DATE""",(child_id,))['total']
    return max(0.0,float(logged or 0)+float(active or 0))


def minutes_today(child_id):
    return int(seconds_today(child_id)/60.0)


def _notice_once(child_id, activity_type, parent_type, message, remaining):
    seen=fetch_one('SELECT 1 FROM activity_logs WHERE child_id=%s AND activity_type=%s AND created_at::date=CURRENT_DATE LIMIT 1',(child_id,activity_type))
    if seen:return
    execute('INSERT INTO activity_logs(child_id,activity_type,activity_data) VALUES(%s,%s,%s::jsonb)',(child_id,activity_type,json.dumps({'remaining_minutes':remaining})))
    execute('''INSERT INTO parent_notifications(parent_id,child_id,notification_type,notification_message,target_url)
               SELECT pcm.parent_id,%s,%s,%s,'/parent/time-limit/?child_id='||%s
               FROM parent_child_map pcm
               JOIN users p ON p.user_id=pcm.parent_id
               WHERE pcm.child_id=%s
                 AND pcm.parent_id IS NOT NULL
                 AND pcm.approved=TRUE
                 AND pcm.approval_status='APPROVED'
                 AND p.role='PARENT'
                 AND p.account_status='ACTIVE' ''',(child_id,parent_type,message,child_id,child_id))


_LOCK_CACHE_TTL_SECONDS = 10.0
_lock_cache = {}


def invalidate_lock_cache(child_id=None):
    """Drop cached limit/usage after a parent changes limits or bonus."""
    if child_id is None:
        _lock_cache.clear()
    else:
        _lock_cache.pop(int(child_id), None)


def _limit_and_used(child_id):
    """Limit row + minutes used, cached ~10s per child inside web requests only.

    Every child page view calls lock_state; without this it costs 3 Neon
    queries per request. Outside a request (tests, workers) it never caches.
    """
    try:
        from flask import has_request_context
        cacheable = has_request_context() and _LOCK_CACHE_TTL_SECONDS > 0
    except Exception:
        cacheable = False
    if cacheable:
        hit = _lock_cache.get(int(child_id))
        if hit and _time.monotonic() - hit[0] < _LOCK_CACHE_TTL_SECONDS:
            return hit[1], hit[2]
    lim=fetch_one('SELECT *, (bonus_date = CURRENT_DATE) AS bonus_active_today FROM child_time_limits WHERE child_id=%s',(child_id,))
    used=minutes_today(child_id) if lim else 0
    if cacheable:
        if len(_lock_cache) > 2000:
            _lock_cache.clear()
        _lock_cache[int(child_id)] = (_time.monotonic(), lim, used)
    return lim, used


def lock_state(child_id):
    if is_demo_unlimited(child_id):
        return False,None
    lim,used=_limit_and_used(child_id)
    if not lim:return False,None
    # Today-only bonus granted via approved extension requests (defect
    # follow-up). bonus_date lets stale grants expire without a midnight cron;
    # the enforcement check always reads the effective limit, never trusts
    # client-side math.
    bonus_active = lim['bonus_active_today'] if 'bonus_active_today' in lim else (lim.get('bonus_date')==date.today())
    bonus=int(lim.get('bonus_minutes') or 0) if bonus_active else 0
    effective=int(lim['daily_limit_minutes'])+bonus
    remaining=max(0,effective-used);locked=bool(lim['strict_mode'] and remaining<=0)
    if lim['strict_mode']:
        warning_at=min(10,max(1,effective//5))
        if locked:
            _notice_once(child_id,'SCREEN_TIME_LIMIT_REACHED','SCREEN_TIME_LIMIT','Daily LittleNet screen-time limit was reached.',0)
        elif remaining<=warning_at:
            _notice_once(child_id,'SCREEN_TIME_WARNING','SCREEN_TIME_WARNING',f'{remaining} minute(s) of LittleNet time remaining today.',remaining)
    return locked,remaining


def effective_daily_limit(child_id):
    """Today's enforceable allowance: base limit plus any same-day bonus."""
    if is_demo_unlimited(child_id):
        return 24 * 60
    lim=fetch_one('SELECT *, (bonus_date = CURRENT_DATE) AS bonus_active_today FROM child_time_limits WHERE child_id=%s',(child_id,))
    if not lim:return 60
    bonus_active = lim['bonus_active_today'] if 'bonus_active_today' in lim else (lim.get('bonus_date')==date.today())
    bonus=int(lim.get('bonus_minutes') or 0) if bonus_active else 0
    return int(lim['daily_limit_minutes'])+bonus


def restart_child_sessions(child_id):
    """End active usage sessions and revoke existing child auth sessions."""
    _finalize_open(child_id)
    execute(
        "UPDATE users SET session_version=COALESCE(session_version,1)+1 WHERE user_id=%s AND role='CHILD'",
        (child_id,),
    )
    return True


def online_state(child_id, stale_seconds=90):
    row=fetch_one("""SELECT last_seen_at,ended_at,
        (ended_at IS NULL AND last_seen_at>=NOW()-(%s * INTERVAL '1 second')) AS online
        FROM child_usage_sessions WHERE child_id=%s
        ORDER BY last_seen_at DESC NULLS LAST,started_at DESC LIMIT 1""",(stale_seconds,child_id))
    return {'online':bool((row or {}).get('online')),'last_seen_at':(row or {}).get('last_seen_at') if row else None}
