# Free-tier runbook (Neon + Modal + R2)

Why this file exists: on 2026-11-18 the Neon project spent its free compute
allowance and on 2026-11-27 Modal hit its usage limit. Every scheduled job then
failed. These rules stop a repeat.

## Rules that keep the app inside free limits
1. **No per-minute or per-5-minute crons.** A frequent cron keeps Neon awake
   24 hours a day. Neon free gives about 100 compute-hours per month. Use the
   event-driven paths. The only schedules allowed are hourly and 30-minute sweeps.
2. **One Neon branch, one compute.** Delete test branches when done. Use the
   pooled host (`-pooler`) in `DATABASE_URL`. Use a direct host only for
   migrations and dumps.
3. **Keep the web pool small.** `DB_POOL_MIN_CONNECTIONS=1`, `DB_POOL_MAX_CONNECTIONS=8`.
4. **Scale to zero on Modal.** `min_containers=0` for every function. The GPU
   function stays off for images. It runs only for video.
5. **Do not add a request-time database query without a cache.** Measure first:
   `python tools/profile_page_queries.py CHILD_ID /feed/ /reels/ /discover/search/`
   Current counts: discover 17, dashboard 17, reels 18, feed 12.

## What the code does when a quota is spent
- `database/connection.py` opens a 60-second circuit breaker on a quota error.
  Calls fail fast with `DatabaseQuotaError`. Web users get HTTP 503 with `Retry-After`.
- Scheduled jobs return `{"skipped": ...}` instead of failing and retrying.

## Database location (since 2026-12-02)
- Project `weathered-breeze-06006761`, org `org-still-hall-21898809`, branch `production`.
- The old project `steep-silence-70924571` is kept until the new one has run for a few days.
- `DATABASE_URL` lives only in the Modal secret `littlemuse-web-secrets`.
  Edit that one key in the Modal dashboard. Do not recreate the secret from the CLI.

## Backups
`.github/workflows/nightly-db-backup.yml` dumps the database to R2 every night
(02:00 IST) and keeps 14 dumps. Add these repository secrets: `BACKUP_DATABASE_URL`
(direct Neon URL), `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET`.

## Before every deploy
1. Modal usage limit is above current spend. Card is valid.
2. `python -m pytest tests -q` passes in CI (Postgres service).
3. After deploy: open `/healthz`, log in as a test child, open the feed and reels.
