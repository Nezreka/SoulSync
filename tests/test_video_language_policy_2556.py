"""#2556: an audio language policy with a subtitle fallback, per video
quality profile, all opt in. ranking reads the release name, the check after
download reads the file's own tracks."""

from __future__ import annotations

import json

import pytest

from core.video import importer
from core.video.language_check import check, sidecar_languages
from core.video.mediainfo import stream_languages
from core.video.quality_eval import evaluate_release
from core.video.quality_profile import default_profile, normalize
from core.video.release_parse import parse_release


def _profile(**over):
    p = normalize({**default_profile(), "audio_language_mode": "prefer", "audio_languages": ["en"], **over})
    return p


def _judge(name, profile, scope="episode"):
    parsed = parse_release(name)
    return evaluate_release(parsed, profile, scope=scope, want_season=1, want_episode=1, size_gb=1.0)


def _lang(v):
    return [b for b in v["breakdown"] if "audio" in b["label"].lower() or "language" in b["label"].lower()]


def test_left_alone_a_profile_ranks_as_before():
    p = _profile()
    for key, value in (("untagged_audio", "english"), ("multi_audio", "match"), ("audio_fallback", False),
                       ("language_first", False), ("verify_languages", False)):
        assert p[key] == value
    untagged = _judge("Black.Clover.S01E01.1080p.WEB-DL.x264-GRP", p)
    assert any(b["points"] == 150 for b in _lang(untagged))


def test_untagged_and_multi_can_be_unknown():
    p = _profile(untagged_audio="unknown", multi_audio="unknown")
    untagged = _judge("Black.Clover.S01E01.1080p.WEB-DL.x264-GRP", p)
    multi = _judge("Black.Clover.S01E01.MULTi.1080p.WEB-DL.x264-GRP", p)
    for v in (untagged, multi):
        assert v["accepted"]
        assert not any(b["points"] > 0 for b in _lang(v))
    # even under require, unknown isn't a reason to skip: the file decides
    assert _judge("Black.Clover.S01E01.1080p.WEB-DL.x264-GRP",
                  _profile(untagged_audio="unknown", audio_language_mode="require"))["accepted"]


def test_original_audio_with_subtitles_is_an_accepted_fallback():
    req = _profile(audio_language_mode="require")
    name = "Black.Clover.S01E01.JAPANESE.1080p.WEB-DL.ENG.SUBS.x264-GRP"
    assert not _judge(name, req)["accepted"]
    fb = _profile(audio_language_mode="require", audio_fallback=True, fallback_subtitle_language="en")
    v = _judge(name, fb)
    assert v["accepted"]
    assert any("fallback" in b["label"] and b["points"] == 50 for b in v["breakdown"])
    # the english audio still ranks above it
    eng = _judge("Black.Clover.S01E01.ENGLISH.1080p.WEB-DL.x264-GRP", fb)
    assert eng["parts"]["quality"] > v["parts"]["quality"]


def test_language_first_beats_a_better_tier():
    p = _profile(language_first=True, audio_languages=["en"], untagged_audio="unknown")
    tiers = [{"key": t["key"], "enabled": True} for t in p["tiers"]]
    p["tiers"] = tiers
    eng_720 = _judge("Show.S01E01.ENGLISH.720p.WEB-DL.x264-GRP", p)
    jp_1080 = _judge("Show.S01E01.JAPANESE.1080p.WEB-DL.x264-GRP", p)
    assert eng_720["parts"]["quality"] > jp_1080["parts"]["quality"]
    off = _profile(language_first=False, untagged_audio="unknown")
    off["tiers"] = tiers
    assert (_judge("Show.S01E01.ENGLISH.720p.WEB-DL.x264-GRP", off)["parts"]["quality"]
            < _judge("Show.S01E01.JAPANESE.2160p.WEB-DL.x264-GRP", off)["parts"]["quality"])


# ── after download ──────────────────────────────────────────────────────

ON = dict(verify_languages=True, audio_fallback=True, fallback_subtitle_language="en")


def _probe(audio, subs=(), dialogue=None):
    return {"ok": True, "audio_languages": list(audio), "subtitle_languages": list(subs),
            "dialogue_subtitle_languages": list(subs if dialogue is None else dialogue)}


def test_the_check():
    p = _profile(**ON)
    assert check(p, _probe(["en", "ja"]))[2] == "preferred"
    assert check(p, _probe(["ja"], ["en"]))[2] == "fallback"
    # a forced-only english track is no translation
    ok, why, out = check(p, _probe(["ja"], ["en"], dialogue=[]))
    assert not ok and out == "missing" and "no full English subtitles" in why
    assert check(p, _probe(["ja"]), sidecars=["en"])[2] == "fallback"
    assert check(p, _probe(["ja"]), fetch_languages=["en"])[2] == "fallback"
    assert check(p, _probe([]))[2] == "unknown"                 # untagged tracks say nothing
    assert check(_profile(verify_languages=False), _probe(["ja"]))[0]
    nofb = _profile(verify_languages=True)
    ok, why, _ = check(nofb, _probe(["ja"], ["en"]))
    assert not ok and why == "Language check: Japanese audio, you want English"


def test_sidecars_and_forced_tracks():
    assert sidecar_languages("Show.S01E01.mkv",
                             ["Show.S01E01.en.srt", "Show.S01E01.fr.forced.srt", "Show.S01E01.mkv"]) == {"en"}
    streams = [{"codec_type": "subtitle", "tags": {"language": "eng"}, "disposition": {"forced": 1}},
               {"codec_type": "subtitle", "tags": {"language": "fre"}}]
    from core.video.mediainfo import _forced
    assert stream_languages([s for s in streams if not _forced(s)], "subtitle") == ["fr"]


def test_the_importer_leaves_a_miss_unfiled():
    dl = {"kind": "movie", "title": "The Matrix", "year": 1999, "source": "soulseek",
          "release_title": "The Matrix 1999 1080p BluRay", "size_bytes": 2_000_000_000,
          "target_dir": "/lib/movies",
          "search_ctx": json.dumps({"scope": "movie", "title": "The Matrix", "year": 1999})}
    probe = {"ok": True, "resolution": "1080p", "duration_sec": 8000, "video_codec": "x264",
             **_probe(["ja"], [], dialogue=[])}
    p = importer.plan_import(dl, "/dl/x/matrix.mkv", list_dir=lambda d: [], probe=probe,
                             language_profile=_profile(**ON))
    assert p["action"] == "reject" and p.get("bad_release") is True
    assert p["reason"].startswith("Language check:")
    # the subtitles came with it: filed
    p = importer.plan_import(dl, "/dl/x/matrix.mkv", list_dir=lambda d: ["matrix.en.srt"], probe=probe,
                             language_profile=_profile(**ON))
    assert p["action"] == "import"
    # without a language profile nothing changes
    p = importer.plan_import(dl, "/dl/x/matrix.mkv", list_dir=lambda d: [], probe=probe)
    assert p["action"] == "import"
