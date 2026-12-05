import re
from safety.text_service import _lexical_flags
USERNAME_RE=re.compile(r'^[A-Za-z0-9_.]{3,30}$')
NAME_RE=re.compile(r"^[A-Za-z][A-Za-z .'-]{1,79}$")

# Usernames join words without spaces ("sexyboy"), so these also match inside a name.
_NAME_STEMS=('porn','xxx','nude','sexy','hentai','onlyfans','nsfw','xvideos','xnxx','blowjob','boobs')

def _contains_adult(value):
    low=(value or '').lower()
    return bool(_lexical_flags(low)[0]) or any(stem in low for stem in _NAME_STEMS)

def validate_username(value):
    value=(value or '').strip()
    return bool(USERNAME_RE.fullmatch(value)) and not _contains_adult(value)

def validate_name(value):
    value=' '.join((value or '').split())
    return bool(NAME_RE.fullmatch(value)) and not _contains_adult(value)
