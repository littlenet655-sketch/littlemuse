"""Audit and repair generic/mismatched captions on curated_content and posts."""
from __future__ import annotations

from database.connection import execute, fetch_all
from services import object_storage


def _sign(ref: str | None) -> str | None:
    if not ref:
        return None
    s = str(ref).strip()
    if object_storage.is_reference(s):
        try:
            return object_storage.signed_download_url(s, expires_seconds=3600)
        except Exception:
            return None
    return s


def _no_em_dash(text: str) -> str:
    return str(text or "").replace("\u2014", "-").replace("\u2013", "-")


def audit() -> dict:
    curated_rows = fetch_all(
        """SELECT cc.content_id, cc.title, cc.caption, cc.is_reel,
                  cat.display_name AS category,
                  cma.media_type, cma.delivery_object_key, cma.original_object_key,
                  cma.poster_object_key, cma.thumbnail_object_key
             FROM curated_content cc
             JOIN curated_media_assets cma ON cma.asset_id = cc.asset_id
             JOIN content_categories cat ON cat.category_id = cc.category_id
            WHERE cc.publish_status = 'PUBLISHED'
              AND cma.moderation_status = 'ALLOWED'
              AND cma.is_safe = TRUE
            ORDER BY cc.content_id ASC"""
    ) or []
    curated = []
    for r in curated_rows:
        mtype = str(r.get("media_type") or "IMAGE").upper()
        thumb_ref = r.get("poster_object_key") or r.get("thumbnail_object_key")
        if not thumb_ref and mtype == "IMAGE":
            thumb_ref = r.get("delivery_object_key") or r.get("original_object_key")
        curated.append({
            "content_id": int(r["content_id"]),
            "title": r.get("title") or "",
            "caption": r.get("caption") or "",
            "is_reel": bool(r.get("is_reel")),
            "category": r.get("category") or "",
            "media_type": mtype,
            "object_key": r.get("original_object_key") or r.get("delivery_object_key") or "",
            "thumb_url": _sign(thumb_ref),
        })

    post_rows = fetch_all(
        """SELECT p.post_id, p.child_id, u.username, u.full_name,
                  p.caption, p.is_reel, p.media_type, p.media_path, p.poster_path
             FROM posts p
             JOIN users u ON u.user_id = p.child_id
            WHERE p.moderation_status = 'ALLOWED'
              AND p.is_safe = TRUE
              AND p.is_story = FALSE
            ORDER BY p.post_id ASC"""
    ) or []
    posts = []
    for r in post_rows:
        mtype = str(r.get("media_type") or "IMAGE").upper()
        thumb_ref = r.get("poster_path")
        if not thumb_ref and mtype == "IMAGE":
            thumb_ref = r.get("media_path")
        posts.append({
            "post_id": int(r["post_id"]),
            "username": r.get("username") or "",
            "full_name": r.get("full_name") or "",
            "caption": r.get("caption") or "",
            "is_reel": bool(r.get("is_reel")),
            "media_type": mtype,
            "media_path": r.get("media_path") or "",
            "thumb_url": _sign(thumb_ref),
        })
    return {"curated": curated, "posts": posts}


def apply_repairs(
    curated_updates: list[dict] | None = None,
    post_updates: list[dict] | None = None,
    hide_post_ids: list[int] | None = None,
) -> dict:
    updated_curated = 0
    for item in curated_updates or []:
        cid = int(item["content_id"])
        title = _no_em_dash(item["title"]).strip()
        caption = _no_em_dash(item["caption"]).strip()
        if not title or not caption:
            continue
        execute(
            "UPDATE curated_content SET title=%s, caption=%s, updated_at=NOW() WHERE content_id=%s",
            (title, caption, cid),
        )
        updated_curated += 1

    updated_posts = 0
    for item in post_updates or []:
        pid = int(item["post_id"])
        caption = _no_em_dash(item["caption"]).strip()
        if not caption:
            continue
        execute(
            "UPDATE posts SET caption=%s WHERE post_id=%s",
            (caption, pid),
        )
        updated_posts += 1

    hidden_posts = 0
    ids = [int(x) for x in (hide_post_ids or []) if x]
    if ids:
        execute(
            "UPDATE posts SET moderation_status='REVIEW', is_safe=FALSE WHERE post_id = ANY(%s)",
            (ids,),
        )
        hidden_posts = len(ids)

    return {
        "ok": True,
        "updated_curated": updated_curated,
        "updated_posts": updated_posts,
        "hidden_posts": hidden_posts,
    }


def backfill_missing_avatars() -> dict:
    """Assign distinct safe R2 nature/animal/hobby profile pictures to any child
    profiles or curated creators missing an R2 avatar reference."""
    pool_rows = fetch_all(
        """SELECT DISTINCT cma.delivery_object_key AS ref
             FROM curated_media_assets cma
             JOIN curated_content cc ON cc.asset_id = cma.asset_id
            WHERE cma.media_type = 'IMAGE'
              AND cma.moderation_status = 'ALLOWED'
              AND cma.is_safe = TRUE
              AND cma.delivery_object_key LIKE 'uploads/r2/%%'
            ORDER BY ref ASC"""
    ) or []
    refs = [r["ref"] for r in pool_rows if r.get("ref")]
    if not refs:
        return {"ok": False, "error": "no_r2_image_refs"}

    child_rows = fetch_all(
        """SELECT cp.child_id, cp.profile_picture
             FROM child_profiles cp
             JOIN users u ON u.user_id = cp.child_id
            WHERE u.role = 'CHILD'
              AND (cp.profile_picture IS NULL
                   OR cp.profile_picture = ''
                   OR cp.profile_picture NOT LIKE 'uploads/r2/%%')
            ORDER BY cp.child_id ASC"""
    ) or []
    updated_children = 0
    for idx, row in enumerate(child_rows):
        ref = refs[idx % len(refs)]
        execute(
            "UPDATE child_profiles SET profile_picture=%s, updated_at=NOW() WHERE child_id=%s",
            (ref, int(row["child_id"])),
        )
        updated_children += 1

    creator_rows = fetch_all(
        """SELECT creator_id, avatar_reference
             FROM curated_creators
            WHERE avatar_reference IS NULL
               OR avatar_reference = ''
               OR avatar_reference NOT LIKE 'uploads/r2/%%'
            ORDER BY creator_id ASC"""
    ) or []
    updated_creators = 0
    for idx, row in enumerate(creator_rows):
        ref = refs[(idx + len(child_rows)) % len(refs)]
        execute(
            "UPDATE curated_creators SET avatar_reference=%s WHERE creator_id=%s",
            (ref, int(row["creator_id"])),
        )
        updated_creators += 1

    return {
        "ok": True,
        "updated_children": updated_children,
        "updated_creators": updated_creators,
    }


def seed_fresh_stories() -> dict:
    """Ensure seeded/discoverable child accounts have fresh 24h safe R2 stories
    so the Stories tray showcases real friends (Maya Sharma, Ananya, Aarav, etc.)."""
    kids = fetch_all(
        """SELECT u.user_id, u.username, u.full_name
             FROM users u
             JOIN child_profiles cp ON cp.child_id = u.user_id
            WHERE u.role = 'CHILD'
              AND u.account_status = 'ACTIVE'
              AND u.username IN (
                  'maya_astronomy', 'ananya_explores', 'aarav_cooking',
                  'kabir_sports', 'leo_robotics', 'sam_origami'
              )
            ORDER BY u.user_id ASC"""
    ) or []
    media_pool = fetch_all(
        """SELECT cma.delivery_object_key AS ref, cat.display_name AS category
             FROM curated_media_assets cma
             JOIN curated_content cc ON cc.asset_id = cma.asset_id
             JOIN content_categories cat ON cat.category_id = cc.category_id
            WHERE cma.media_type = 'IMAGE'
              AND cma.moderation_status = 'ALLOWED'
              AND cma.is_safe = TRUE
              AND cma.delivery_object_key LIKE 'uploads/r2/%%'
            ORDER BY cc.content_id ASC"""
    ) or []
    if not kids or not media_pool:
        return {"ok": False, "created": 0}

    created = 0
    for idx, k in enumerate(kids):
        uid = int(k["user_id"])
        existing = fetch_all(
            """SELECT post_id FROM posts
                WHERE child_id = %s AND is_story = TRUE
                  AND created_at > NOW() - INTERVAL '20 hours'
                  AND moderation_status = 'ALLOWED' AND is_safe = TRUE
                LIMIT 1""",
            (uid,),
        )
        if existing:
            continue
        pick = media_pool[(idx * 3) % len(media_pool)]
        execute(
            """INSERT INTO posts(
                   child_id, content_category, caption, media_type, media_path,
                   moderation_status, processing_status, is_safe, is_story, audience_age_group
               ) VALUES (%s, %s, %s, 'IMAGE', %s, 'ALLOWED', 'ALLOWED', TRUE, TRUE, 'ALL')""",
            (
                uid,
                pick.get("category") or "General Knowledge",
                f"Sharing a happy moment from {k.get('full_name') or k.get('username')}!",
                pick["ref"],
            ),
        )
        created += 1
    return {"ok": True, "created": created}


def _fetch_thumb_image(url: str, media_type: str):
    import io
    import shutil
    import subprocess
    import tempfile
    from pathlib import Path
    from PIL import Image
    import urllib.request

    if not url:
        return None
    if media_type == "IMAGE":
        req = urllib.request.Request(url, headers={"User-Agent": "LittleNetAudit/1.0"})
        with urllib.request.urlopen(req, timeout=20) as r:
            raw = r.read()
        return Image.open(io.BytesIO(raw)).convert("RGB")
    # Video: extract 1 frame directly from signed URL via ffmpeg (fast range reads)
    if not shutil.which("ffmpeg"):
        return None
    with tempfile.TemporaryDirectory() as tmp:
        out_jpg = Path(tmp) / "frame.jpg"
        cmd = [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-ss", "1.0", "-i", url,
            "-frames:v", "1", "-vf", "scale=320:-2",
            str(out_jpg),
        ]
        res = subprocess.run(cmd, capture_output=True, timeout=30, check=False)
        if res.returncode != 0 or not out_jpg.is_file():
            # fallback to t=0.1s for very short clips
            cmd[5] = "0.1"
            res = subprocess.run(cmd, capture_output=True, timeout=30, check=False)
        if res.returncode == 0 and out_jpg.is_file():
            return Image.open(out_jpg).convert("RGB")
    return None


def build_contact_sheets(batch_size: int = 25) -> list[dict]:
    """Build labeled 5x5 contact-sheet PNGs for all R2 curated items and posts."""
    import io
    from concurrent.futures import ThreadPoolExecutor
    from PIL import Image, ImageDraw, ImageOps

    curated_rows = fetch_all(
        """SELECT cc.content_id, cma.media_type, cma.delivery_object_key, cma.original_object_key,
                  cma.poster_object_key, cma.thumbnail_object_key
             FROM curated_content cc
             JOIN curated_media_assets cma ON cma.asset_id = cc.asset_id
            WHERE cc.publish_status = 'PUBLISHED'
              AND cma.moderation_status = 'ALLOWED'
              AND cma.is_safe = TRUE
            ORDER BY cc.content_id ASC"""
    ) or []
    post_rows = fetch_all(
        """SELECT p.post_id, p.media_type, p.media_path, p.poster_path
             FROM posts p
            WHERE p.moderation_status = 'ALLOWED'
              AND p.is_safe = TRUE
              AND p.is_story = FALSE
              AND p.media_path LIKE 'uploads/r2/%%'
            ORDER BY p.post_id ASC"""
    ) or []

    jobs = []
    for r in curated_rows:
        mtype = str(r.get("media_type") or "IMAGE").upper()
        thumb_ref = r.get("poster_object_key") or r.get("thumbnail_object_key")
        url_type = "IMAGE" if thumb_ref else mtype
        ref = thumb_ref or r.get("delivery_object_key") or r.get("original_object_key")
        jobs.append((f"C:{int(r['content_id'])}", url_type, _sign(ref)))
    for r in post_rows:
        mtype = str(r.get("media_type") or "IMAGE").upper()
        thumb_ref = r.get("poster_path")
        url_type = "IMAGE" if thumb_ref else mtype
        ref = thumb_ref or r.get("media_path")
        jobs.append((f"P:{int(r['post_id'])}", url_type, _sign(ref)))

    def _worker(job):
        label, mtype, url = job
        try:
            img = _fetch_thumb_image(url, mtype)
        except Exception:
            img = None
        return label, img

    with ThreadPoolExecutor(max_workers=12) as pool:
        results = list(pool.map(_worker, jobs))

    sheets = []
    cols, rows_n = 5, 5
    cell_w, cell_h = 260, 280
    for idx in range(0, len(results), batch_size):
        chunk = results[idx : idx + batch_size]
        canvas = Image.new("RGB", (cols * cell_w, rows_n * cell_h), (245, 245, 245))
        draw = ImageDraw.Draw(canvas)
        labels = []
        for i, (label, img) in enumerate(chunk):
            labels.append(label)
            x0 = (i % cols) * cell_w
            y0 = (i // cols) * cell_h
            if img is not None:
                thumb = ImageOps.fit(img, (cell_w - 8, cell_h - 32))
                canvas.paste(thumb, (x0 + 4, y0 + 4))
            else:
                draw.rectangle([x0 + 4, y0 + 4, x0 + cell_w - 4, y0 + cell_h - 32], fill=(210, 210, 210))
            draw.rectangle([x0 + 4, y0 + cell_h - 28, x0 + cell_w - 4, y0 + cell_h - 4], fill=(20, 20, 20))
            draw.text((x0 + 10, y0 + cell_h - 22), label, fill=(255, 255, 255))
        buf = io.BytesIO()
        canvas.save(buf, format="JPEG", quality=82)
        sheets.append({"index": idx // batch_size, "labels": labels, "jpeg": buf.getvalue()})
    return sheets
