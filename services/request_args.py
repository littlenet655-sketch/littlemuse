"""Small request-argument helpers shared by route modules."""
from flask import abort


def child_id_or_400(source, kids):
    """Return int child_id from a request mapping, defaulting to the first child.

    Aborts with HTTP 400 when the value is not an integer (instead of a 500).
    """
    raw = source.get('child_id')
    if raw is None or str(raw).strip() == '':
        return int(kids[0]['user_id']) if kids else 0
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        abort(400)
