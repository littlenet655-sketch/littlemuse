"""Offline regressions: separator fusing, substring matches, long-text windows,
video first pass, document merge/PII/truncation/zip-bomb. No DB or models."""
import sys
import types
import zipfile
from pathlib import Path

import pytest

from safety import document_service, text_service
from safety.policy import decide
from safety.text_service import check_text_deterministic


@pytest.mark.parametrize("text,category", [
    ("i.will.kill.you", "SEVERE_ABUSE"),
    ("i will kill you", "SEVERE_ABUSE"),
    ("don't.tell.your.mom", "GROOMING"),
    ("don't tell your mom", "GROOMING"),
    ("18+ video", "SEXUAL_LANGUAGE"),
    ("18+ content", "SEXUAL_LANGUAGE"),
    ("you are a loser", "CYBERBULLYING"),
    ("po.rn", "SEXUAL_LANGUAGE"),
])
def test_flagged(text, category):
    assert check_text_deterministic(text)["category"] == category


@pytest.mark.parametrize("text", ["come closer", "hello friend", "see you at 18:00"])
def test_allowed(text):
    r = check_text_deterministic(text)
    assert r["category"] == "TEXT" and r["general_score"] == 0.0


def test_windows_bounded_and_overlapping():
    assert text_service._text_windows("a" * 1500) == ["a" * 1500]
    w = text_service._text_windows("x" * 100000)
    assert len(w) == 6 and all(len(c) == 1500 for c in w)
    w = text_service._text_windows("".join(chr(65 + i // 1000) for i in range(2600)))
    assert len(w) == 3 and w[1][0] == "B" and w[2][-1] == "C"


def test_trained_text_takes_max_over_windows(monkeypatch):
    from safety import littlenet_trained_text as t
    seen = []

    def pipe(chunk):
        seen.append(chunk)
        return [{"label": "sexual", "score": 0.9 if "BAD" in chunk else 0.1}]

    monkeypatch.setattr(t, "_pipeline", lambda: pipe)
    monkeypatch.setattr(t, "path", lambda: Path("x"))
    out = t.predict("a" * 3000 + "BAD" + "a" * 1000)
    assert len(seen) > 1 and out["sexual_score"] == 0.9


def test_detox_windows_max(monkeypatch):
    calls = []

    class D:
        def predict(self, chunk):
            calls.append(chunk)
            return {"sexual_explicit": 0.9 if "BAD" in chunk else 0.0, "toxicity": 0.0}

    monkeypatch.setattr(text_service, "_DETOX", D())
    monkeypatch.setattr(text_service, "_DETOX_NAME", "multilingual")
    monkeypatch.setenv("LITTLENET_DETOXIFY_MODEL", "multilingual")
    monkeypatch.setitem(sys.modules, "detoxify", types.SimpleNamespace(Detoxify=lambda n: D()))
    scores = text_service._detox_scores("a" * 3000 + "BAD" + "a" * 500)
    assert len(calls) > 1 and scores["sexual_explicit"] == 0.9


def test_video_first_pass_indices():
    from safety.video_service import _initial_frame_indices
    idx = _initial_frame_indices(1000, 8)
    assert idx[0] == 0 and len(idx) == 6 and idx == sorted(set(idx))
    assert len(_initial_frame_indices(1000, 3)) == 3
    assert _initial_frame_indices(1000, 1) == [0]


def _ok_text(monkeypatch):
    monkeypatch.setattr(document_service, "check_text", lambda t: {
        "category": "TEXT", "adult_score": 0, "general_score": 0})


def test_merge_keeps_flags():
    out = document_service._merge([
        {"category": "TEXT", "deterministic_grooming": True, "ocr_category": "X", "errors": ["e1"]},
        {"category": "DOC_PII", "deterministic_ocr_pii": True},
    ])
    assert out["deterministic_grooming"] and out["deterministic_ocr_pii"]
    assert out["ocr_category"] == "X" and out["errors"] == ["e1"]
    assert decide(out).action == "BLOCK"


def test_txt_pii_blocks_and_truncation_reviews(tmp_path, monkeypatch):
    _ok_text(monkeypatch)
    f = tmp_path / "a.txt"
    f.write_text("call me on 9876543210 please")
    assert decide(document_service.check_document(str(f), "txt")).action == "BLOCK"
    f.write_text("hello " * 20000)
    out = document_service.check_document(str(f), "txt")
    assert out["partial_safety_failure"] and "document_truncated" in out["errors"]
    assert decide(out).action != "ALLOW"
    f.write_text("hello there")
    assert decide(document_service.check_document(str(f), "txt")).action == "ALLOW"


def test_docx_zip_limits_fail_closed(tmp_path, monkeypatch):
    _ok_text(monkeypatch)
    monkeypatch.setattr(document_service, "MAX_ZIP_ENTRY_BYTES", 1000)
    p = tmp_path / "b.docx"
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", "<a>" + "x" * 5000 + "</a>")
    out = document_service.check_document(str(p), "docx")
    assert out["partial_safety_failure"] and "docx_zip_too_large" in out["errors"]
    assert decide(out).action != "ALLOW"


def test_adult_terms_still_match_inside_longer_words():
    from safety.text_service import check_text_deterministic
    for phrase in ("watch pornhub", "my pornstar"):
        assert check_text_deterministic(phrase)["adult_score"] == 1.0, phrase
    assert check_text_deterministic("come closer please").get("toxicity_score", 0) == 0


def test_strip_emoji_keeps_words_and_never_returns_empty():
    from safety.text_service import _strip_emoji
    assert _strip_emoji('hi 😀 friend') == 'hi friend'
    assert _strip_emoji('😀') == 'ok'
    assert _strip_emoji('happy birthday 🎂🎉') == 'happy birthday'
