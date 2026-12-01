"""Regression tests for #2248 (non-Latin shortened & spaced-character queries)
and #2249 (Traditional/Simplified Chinese folding + YouTube romanized artist aliases)."""

from __future__ import annotations

from core.download_plugins.types import TrackResult
from core.matching_engine import MusicMatchingEngine
from core.spotify_client import Track


def test_shortened_original_script_query_generated_for_cyrillic_with_suffix():
    engine = MusicMatchingEngine()
    track = Track(
        id="1",
        name="Когда душе твоей больно (When Your Soul Hurts) - Arknights Image Song",
        artists=["Ploho"],
        album="Single",
        duration_ms=210000,
        popularity=0,
    )
    queries = engine.generate_download_queries(track)
    assert "Ploho Когда душе твоей больно" in queries
    assert "Когда душе твоей больно" in queries


def test_spaced_stylized_title_gets_collapsed_variant():
    engine = MusicMatchingEngine()
    track = Track(
        id="2",
        name="モ\u3000ミ\u3000ア\u3000ゲ\u3000ヲ\u3000シ\u3000ャ\u3000カ\u3000ア\u3000ゲ\u3000ヲ feat. ずんだもん",
        artists=["ぬぬぬぬぬぬぬぬぬぬぬぬぬぬぬぬ"],
        album="Single",
        duration_ms=180000,
        popularity=0,
    )
    queries = engine.generate_download_queries(track)
    assert "モミアゲヲシャカアゲヲ" in queries


def test_traditional_chinese_folds_to_simplified_in_normalize_and_queries():
    engine = MusicMatchingEngine()
    assert engine.normalize_string("無名策") == engine.normalize_string("无名策")

    track = Track(
        id="3",
        name="無名策",
        artists=["塞壬唱片-MSR"],
        album="無名策",
        duration_ms=200000,
        popularity=0,
    )
    queries = engine.generate_download_queries(track)
    assert "塞壬唱片-MSR 无名策" in queries
    assert "无名策" in queries


def test_youtube_romanized_artist_alias_passes_artist_gate(monkeypatch):
    from core.downloads import validation

    engine = MusicMatchingEngine()
    monkeypatch.setattr(validation, "matching_engine", engine)
    monkeypatch.setattr(validation, "_artist_aliases", lambda name: ["Saishinonana"] if name == "彩糸乃七" else [])

    track = Track(
        id="4",
        name="魔法少女A",
        artists=["彩糸乃七"],
        album="魔法少女A",
        duration_ms=195000,
        popularity=0,
    )
    yt = TrackResult(
        username="youtube",
        filename="eksy1uWA60g||魔法少女A - Magical GirlA",
        size=1,
        bitrate=256,
        duration=195000,
        quality="opus",
        free_upload_slots=999,
        upload_speed=999999,
        queue_length=0,
        artist="Saishinonana",
        title="魔法少女A",
    )
    accepted = validation._score_streaming_candidates([yt], track)
    assert len(accepted) == 1
    assert accepted[0].filename == yt.filename


def _yt(video_id, title, artist, channel, handle):
    r = TrackResult(
        username="youtube",
        filename=f"{video_id}||{title}",
        size=1,
        bitrate=256,
        duration=229000,
        quality="opus",
        free_upload_slots=999,
        upload_speed=999999,
        queue_length=0,
        artist=artist,
        title="魔法少女A",
    )
    r._source_metadata = {"channel": channel, "channel_handle": handle}
    return r


def _magical_girl():
    return Track(id="5", name="魔法少女A", artists=["彩糸乃七"], album="魔法少女A",
                 duration_ms=229000, popularity=0)


def test_the_artists_own_channel_lends_its_handle_to_the_topic_upload(monkeypatch):
    # #2353: musicbrainz knows no alias for a small artist; the MV comes from her
    # own channel (彩糸乃七, @saishinonana) and the topic upload is "Saishinonana"
    from core.downloads import validation

    monkeypatch.setattr(validation, "matching_engine", MusicMatchingEngine())
    monkeypatch.setattr(validation, "_artist_aliases", lambda name: [])
    mv = _yt("ljZbvuZmQpg", "彩糸乃七 feat.初音ミク / 魔法少女A【MV】", "彩糸乃七", "彩糸乃七", "@saishinonana")
    topic = _yt("eksy1uWA60g", "魔法少女A - Magical GirlA", "Saishinonana", "Saishinonana - Topic", "")
    accepted = validation._score_streaming_candidates([mv, topic], _magical_girl())
    assert topic.filename in [r.filename for r in accepted]


def test_another_artists_channel_lends_nothing(monkeypatch):
    # only a channel named exactly like the artist can lend its handle
    from core.downloads import validation

    monkeypatch.setattr(validation, "matching_engine", MusicMatchingEngine())
    monkeypatch.setattr(validation, "_artist_aliases", lambda name: [])
    cover = _yt("aaaaaaaaaaa", "魔法少女A cover", "Someone Else", "Someone Else", "@saishinonana")
    topic = _yt("eksy1uWA60g", "魔法少女A - Magical GirlA", "Saishinonana", "Saishinonana - Topic", "")
    accepted = validation._score_streaming_candidates([cover, topic], _magical_girl())
    assert topic.filename not in [r.filename for r in accepted]
