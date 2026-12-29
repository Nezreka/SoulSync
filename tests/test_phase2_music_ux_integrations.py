"""Phase 2 tests: CritiqueBrainz, Picard handoff, Album Liner Notes, Setlist.fm
URL & tour sync, Road Trip scheduler, Typographic Covers, Playlist Folders,
and Catalog Favorites / Release Waits."""

from __future__ import annotations

from datetime import date
import io
import sqlite3
from types import SimpleNamespace

from PIL import Image
import pytest

from core import concerts_client
from core.integrations import picard
from core.metadata import critiquebrainz, liner_notes
from core import music_bookmarks
from core.playlists import cover_templates, folders, road_trip
from core.playlists.sources.base import SOURCE_ROAD_TRIP, SOURCE_SETLISTFM
from core.playlists.sources.bootstrap import build_playlist_source_registry
from core.search.link_resolver import parse_any_music_link as parse_link


class _MiniDB:
    """In-memory SQLite wrapper matching SoulSync's ``_get_connection()`` contract."""

    def __init__(self, tmp_path):
        self._path = str(tmp_path / "player.db")

    def _get_connection(self):
        return sqlite3.connect(self._path)


# ── CritiqueBrainz ───────────────────────────────────────────────────────────

def test_critiquebrainz_fetches_strips_markdown_and_caches(monkeypatch):
    critiquebrainz.clear_cache()
    calls = []

    def fake_get(url, params=None, headers=None, timeout=None):
        calls.append((url, params))
        return SimpleNamespace(
            status_code=200,
            json=lambda: {
                "count": 1,
                "reviews": [{
                    "id": "rev-1",
                    "rating": 5,
                    "language": "en",
                    "created": "2026-01-01T00:00:00Z",
                    "text": "# Masterpiece\n**Lush** [shoegaze](https://example.com) soundscapes throughout.",
                    "user": {"display_name": "Alex"},
                }],
            },
        )

    monkeypatch.setattr(critiquebrainz.requests, "get", fake_get)
    mbid = "11111111-2222-3333-4444-555555555555"
    res = critiquebrainz.fetch_reviews(mbid, entity_type="release_group", language="en")
    assert res["total"] == 1
    assert res["reviews"][0]["rating"] == 5
    assert res["reviews"][0]["author"] == "Alex"
    assert "Masterpiece Lush shoegaze soundscapes" in res["reviews"][0]["excerpt"]
    assert res["write_url"] == f"https://critiquebrainz.org/review/write?entity={mbid}&entity_type=release_group"
    # Second call hits cache
    assert critiquebrainz.fetch_reviews(mbid, entity_type="release_group", language="en")["total"] == 1
    assert len(calls) == 1


# ── MusicBrainz Picard handoff ───────────────────────────────────────────────

def test_picard_opens_directly_and_falls_back_gracefully(monkeypatch):
    rel = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    rec = "11111111-bbbb-cccc-dddd-eeeeeeeeeeee"
    hits = []

    def ok_get(url, params=None, timeout=None):
        hits.append((url, params))
        return SimpleNamespace(status_code=200)

    monkeypatch.setattr(picard.requests, "get", ok_get)
    res = picard.open_in_picard(release_mbid=rel, recording_mbids=[rec], host="127.0.0.1", port=8000)
    assert res["opened"] is True
    assert res["count"] == 2
    assert hits == [
        ("http://127.0.0.1:8000/openalbum", {"id": rel}),
        ("http://127.0.0.1:8000/opennat", {"id": rec}),
    ]
    assert res["fallback_links"][0]["url"] == f"https://musicbrainz.org/release/{rel}?tport=8000"

    def fail_get(*_a, **_k):
        raise picard.requests.ConnectionError("refused")

    monkeypatch.setattr(picard.requests, "get", fail_get)
    offline = picard.open_in_picard(release_mbid=rel, host="127.0.0.1", port=8123)
    assert offline["opened"] is False
    assert offline["fallback_links"][0]["url"] == f"https://musicbrainz.org/release/{rel}?tport=8123"


# ── Album Liner Notes & Recording Relations ──────────────────────────────────

def test_liner_notes_extracts_grouped_credits_and_sample_relations():
    payload = {
        "id": "rel-1",
        "relations": [
            {"type": "producer", "artist": {"id": "a1", "name": "Nigel Godrich"}, "attributes": []},
        ],
        "media": [{
            "tracks": [{
                "title": "Everything In Its Right Place",
                "recording": {
                    "title": "Everything In Its Right Place",
                    "relations": [
                        {"type": "mix", "artist": {"id": "a1", "name": "Nigel Godrich"}, "attributes": []},
                        {"type": "engineer", "artist": {"id": "a2", "name": "Chris Blair"}, "attributes": ["mastering"]},
                        {
                            "type": "samples material",
                            "direction": "forward",
                            "recording": {
                                "id": "rec-src",
                                "title": "Original Sample",
                                "artist-credit": [{"name": "Classic Artist", "joinphrase": ""}],
                            },
                        },
                        {
                            "type": "samples material",
                            "direction": "backward",
                            "recording": {
                                "id": "rec-child",
                                "title": "Later Song",
                                "artist-credit": [{"name": "Newer Artist", "joinphrase": ""}],
                            },
                        },
                        {
                            "type": "performance",
                            "work": {
                                "relations": [
                                    {"type": "writer", "artist": {"id": "a3", "name": "Thom Yorke"}, "attributes": []},
                                ],
                            },
                        },
                    ],
                },
            }],
        }],
    }
    notes = liner_notes.extract_liner_notes(payload)
    groups = {g["group"]: g["people"] for g in notes["credits"]}
    assert groups["Produced by"][0]["name"] == "Nigel Godrich"
    assert groups["Mixed & mastered"][0]["name"] == "Nigel Godrich"
    assert groups["Engineered by"][0]["name"] == "Chris Blair"
    assert groups["Written by"][0]["name"] == "Thom Yorke"
    assert notes["relations"]["samples"][0]["title"] == "Original Sample"
    assert notes["relations"]["sampled_by"][0]["title"] == "Later Song"


# ── Setlist.fm cover attribution, URL parsing & current-tour builder ─────────

def test_setlistfm_preserves_cover_artists_and_builds_tour_playlist():
    show_latest = {
        "id": "abc12345",
        "artist": {"name": "Slowdive", "mbid": "artist-1"},
        "tour": {"name": "Everything Is Alive Tour"},
        "sets": {"set": [{
            "song": [
                {"name": "Intro Tape", "tape": True},
                {"name": "Shanty"},
                {"name": "Golden Hair", "cover": {"name": "Syd Barrett", "mbid": "syd-1"}},
            ],
        }]},
    }
    show_older_1 = {
        "id": "abc12344",
        "artist": {"name": "Slowdive"},
        "tour": {"name": "Everything Is Alive Tour"},
        "sets": {"set": [{"song": [{"name": "Shanty"}, {"name": "Alison"}, {"name": "Souvlaki Space Station"}]}]},
    }
    show_older_2 = {
        "id": "abc12343",
        "artist": {"name": "Slowdive"},
        "tour": {"name": "Everything Is Alive Tour"},
        "sets": {"set": [{"song": [{"name": "Alison"}]}]},
    }
    entries = concerts_client._setlist_track_entries(show_latest)
    assert [(e["artist"], e["title"], e["is_cover"]) for e in entries] == [
        ("Slowdive", "Shanty", False),
        ("Syd Barrett", "Golden Hair", True),
    ]
    tour_name, tracks = concerts_client.build_tour_playlist_tracks([show_latest, show_older_1, show_older_2])
    assert tour_name == "Everything Is Alive Tour"
    # Latest show first in play order, then extra tour songs ranked by play count (Alison=2 > Souvlaki=1)
    assert [t["title"] for t in tracks] == ["Shanty", "Golden Hair", "Alison", "Souvlaki Space Station"]


def test_link_resolver_parses_setlistfm_and_google_maps_links():
    sl_show = parse_link("https://www.setlist.fm/setlist/slowdive/2026/the-fillmore-san-francisco-ca-1b2c3d4e.html")
    assert sl_show is not None and sl_show.service == "setlistfm" and sl_show.kind == "playlist"
    sl_tour = parse_link("https://www.setlist.fm/setlists/slowdive-5bd6b3a4.html")
    assert sl_tour is not None and sl_tour.service == "setlistfm" and sl_tour.kind == "playlist"
    gm = parse_link("https://www.google.com/maps/dir/Seattle,+WA/Portland,+OR/")
    assert gm is not None and gm.service == "road_trip" and gm.kind == "playlist"


def test_playlist_registry_includes_setlistfm_and_road_trip():
    reg = build_playlist_source_registry(
        spotify_client_getter=lambda: None,
        tidal_client_getter=lambda: None,
        qobuz_client_getter=lambda: None,
        deezer_client_getter=lambda: None,
    )
    assert reg.get_source(SOURCE_SETLISTFM) is not None
    assert reg.get_source(SOURCE_ROAD_TRIP) is not None


# ── Road Trip scheduler & polyline decoding ──────────────────────────────────

def test_road_trip_parses_waypoints_and_schedules_to_drive_duration():
    waypoints = road_trip.parse_google_maps_waypoints(
        "https://www.google.com/maps/dir/Seattle,+WA/Tacoma,+WA/Portland,+OR/@46.5,-122.5,7z"
    )
    assert waypoints == ["Seattle, WA", "Tacoma, WA", "Portland, OR"]

    # 20-minute drive = 1200s; 10 tracks of 200-240s distributed from 0.0 to 1.0
    candidates = [
        road_trip.RoadTripCandidate(
            title=f"Song {i}",
            artist=f"Artist {i}",
            duration_s=210.0 if i % 2 == 0 else 190.0,
            route_fraction=i / 9.0,
            place=f"Town {i}",
        )
        for i in range(10)
    ]
    plan = road_trip.schedule_road_trip(candidates, drive_duration_s=1200.0)
    total_s = sum(c.duration_s for c in plan)
    assert 1080.0 <= total_s <= 1320.0
    # Route progress generally increases along the drive
    assert plan[0].route_fraction < plan[-1].route_fraction


# ── Local Typographic Cover Templates ────────────────────────────────────────

@pytest.mark.parametrize("style", cover_templates.STYLES)
def test_cover_templates_render_valid_images_deterministically(style):
    sample = io.BytesIO()
    Image.new("RGB", (128, 128), (120, 40, 180)).save(sample, format="PNG")
    raw_a = cover_templates.generate_template_cover(
        "Late Night Drive", subtitle="24 tracks", style=style, images=[sample.getvalue()], size=256,
    )
    raw_b = cover_templates.generate_template_cover(
        "Late Night Drive", subtitle="24 tracks", style=style, images=[sample.getvalue()], size=256,
    )
    assert raw_a == raw_b
    with Image.open(io.BytesIO(raw_a)) as img:
        assert img.size == (256, 256)


# ── Collapsible Playlist Folders ─────────────────────────────────────────────

def test_playlist_folders_crud_nesting_cycle_guard_and_assignment(tmp_path):
    db = _MiniDB(tmp_path)
    root = folders.create_folder(db, 1, "Moods")
    child = folders.create_folder(db, 1, "Late Night", parent_id=root["id"])

    # Cycle guard prevents moving root under its own child
    with pytest.raises(ValueError):
        folders.update_folder(db, 1, root["id"], parent_id=child["id"])

    updated = folders.update_folder(db, 1, root["id"], collapsed=True, name="Vibes")
    assert updated["collapsed"] is True and updated["name"] == "Vibes"

    assert folders.assign_playlist(db, 1, "user:42", child["id"]) is True
    listed = {f["id"]: f for f in folders.list_folders(db, 1)["folders"]}
    assert listed[child["id"]]["playlist_keys"] == ["user:42"]

    # Profile isolation: profile 2 sees no folders
    assert folders.list_folders(db, 2)["folders"] == []

    # Deleting parent promotes child to top-level
    assert folders.delete_folder(db, 1, root["id"]) is True
    listed_after = {f["id"]: f for f in folders.list_folders(db, 1)["folders"]}
    assert listed_after[child["id"]]["parent_id"] is None


# ── Catalog Favorites & Release Waits ────────────────────────────────────────

def test_catalog_favorites_and_release_wait_countdown(tmp_path):
    db = _MiniDB(tmp_path)
    fav = music_bookmarks.add_catalog_favorite(
        db, 1, kind="album", external_key="mb:rg-1", title="Loveless", subtitle="My Bloody Valentine",
    )
    assert fav["kind"] == "album"
    assert len(music_bookmarks.list_catalog_favorites(db, 1, kind="album")) == 1
    assert music_bookmarks.remove_catalog_favorite(db, 1, kind="album", external_key="mb:rg-1") is True
    assert music_bookmarks.list_catalog_favorites(db, 1) == []

    music_bookmarks.add_release_wait(
        db, 1, release_group_mbid="rg-future", title="Next LP", artist="Band", release_date="2027-01-15",
    )
    music_bookmarks.add_release_wait(
        db, 1, release_group_mbid="rg-today", title="Out Today", artist="Band", release_date="2026-12-28",
    )
    waits = music_bookmarks.list_release_waits(db, 1, today=date(2026, 12, 28))
    by_rg = {w["release_group_mbid"]: w for w in waits}
    assert by_rg["rg-future"]["days_until"] == 18
    assert by_rg["rg-today"]["days_until"] == 0

    due = music_bookmarks.due_release_waits(db, today=date(2026, 12, 28))
    assert [d["release_group_mbid"] for d in due] == ["rg-today"]
    music_bookmarks.mark_release_wait_triggered(db, due[0]["id"])
    assert music_bookmarks.due_release_waits(db, today=date(2026, 12, 28)) == []
