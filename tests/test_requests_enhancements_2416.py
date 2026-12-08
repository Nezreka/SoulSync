"""Tests for Issue #2416: Enhanced Requests Page metadata, source, seasons,
avatars, last-modified tracking, and expandable request history."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from database.video_database import VideoDatabase

_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture()
def vdb(tmp_path):
    return VideoDatabase(str(tmp_path / "video.db"))


def test_video_request_lifecycle_records_events_and_enrichment(vdb):
    # Create a named quality profile so quality_profile_name resolves cleanly
    qp_id = vdb.create_named_quality_profile(
        name="TV Show 720p/1080p", media_type="tv"
    ) if hasattr(vdb, "create_named_quality_profile") else None

    rid, created = vdb.add_video_request(
        profile_id=2,
        requester_name="Plex User",
        kind="show",
        tmdb_id=94997,
        title="Blade Runner 2099",
        year=2026,
        note="Can't wait for this",
        monitor="all",
        quality_profile_id=qp_id,
        source="seerr",
        requested_seasons=[1, 2],
    )
    assert created is True
    assert rid is not None

    profiles = {
        1: {"id": 1, "name": "Administrator", "avatar_url": "/avatars/admin.png", "avatar_color": "#10b981"},
        2: {"id": 2, "name": "Plex User", "avatar_url": None, "avatar_color": "#3b82f6"},
    }

    rows = vdb.list_video_requests()
    vdb.annotate_request_enrichment(rows, profiles_by_id=profiles)
    assert len(rows) == 1
    r = rows[0]
    assert r["source"] == "seerr"
    assert r["source_label"] == "Seerr"
    assert r["requested_seasons"] == [1, 2]
    assert r["requester_avatar_color"] == "#3b82f6"
    assert r["target_library_name"]
    assert r["last_modified_at"] is None
    assert len(r["history"]) == 1
    assert r["history"][0]["event_type"] == "submitted"
    assert r["history"][0]["source"] == "seerr"
    assert r["history"][0]["actor_name"] == "Plex User"

    # Approve the request and check approved_by, last_modified, and history
    claimed = vdb.claim_video_requests(
        "show", 94997, resolved_by=1, resolved_by_name="Administrator",
        admin_response="Added to queue", status="approved",
    )
    assert len(claimed) == 1

    # Record a modification event (e.g., switched from manual pick to auto)
    vdb.record_video_request_event(
        [rid], "modified", actor_id=1, actor_name="Administrator",
        source="soulsync", details="Switched to automatic download",
        touch_modified=True,
    )

    # Mark available
    assert vdb.mark_video_requests_available([rid]) == 1

    rows = vdb.list_video_requests()
    vdb.annotate_request_enrichment(rows, profiles_by_id=profiles)
    r = rows[0]
    assert r["approved_by_name"] == "Administrator"
    assert r["approved_by_avatar_url"] == "/avatars/admin.png"
    assert r["last_modified_by_name"] == "System"
    assert r["last_modified_at"] is not None
    ev_types = [e["event_type"] for e in r["history"]]
    assert ev_types == ["submitted", "approved", "modified", "available"]


def test_seerr_link_enriches_legacy_row_source_and_seasons(vdb):
    rid, _ = vdb.add_video_request(
        profile_id=3,
        requester_name="Plex Tester",
        kind="show",
        tmdb_id=202555,
        title="The Hunting Wives",
        year=2025,
        monitor="all",
        source="soulsync",  # simulate legacy pre-v86 row
    )
    conn = vdb._get_connection()
    try:
        conn.execute(
            "INSERT INTO seerr_request_links "
            "(seerr_request_id, kind, tmdb_id, profile_id, soulsync_request_id, seasons, outcome) "
            "VALUES (777, 'show', 202555, 3, ?, ?, 'waiting')",
            (rid, json.dumps([1, 2])),
        )
        conn.commit()
    finally:
        conn.close()

    rows = vdb.list_video_requests()
    vdb.annotate_request_enrichment(rows, profiles_by_id={})
    assert rows[0]["source"] == "seerr"
    assert rows[0]["source_label"] == "Seerr"
    assert rows[0]["requested_seasons"] == [1, 2]


def test_multi_requester_consolidation_preserves_individual_dates_and_sources(vdb):
    r1, _ = vdb.add_video_request(
        profile_id=2, requester_name="Alex", kind="movie", tmdb_id=550,
        title="Fight Club", year=1999, source="soulsync",
    )
    r2, _ = vdb.add_video_request(
        profile_id=3, requester_name="Kim", kind="movie", tmdb_id=550,
        title="Fight Club", year=1999, source="seerr",
    )
    assert r1 != r2
    claimed = vdb.claim_video_requests(
        "movie", 550, resolved_by=1, resolved_by_name="Admin", status="approved"
    )
    assert len(claimed) == 2

    rows = vdb.list_video_requests()
    vdb.annotate_request_enrichment(rows, profiles_by_id={
        1: {"id": 1, "name": "Admin", "avatar_url": None, "avatar_color": "#1db954"},
        2: {"id": 2, "name": "Alex", "avatar_url": None, "avatar_color": "#6366f1"},
        3: {"id": 3, "name": "Kim", "avatar_url": None, "avatar_color": "#ec4899"},
    })
    by_name = {r["requester_name"]: r for r in rows}
    assert by_name["Alex"]["source"] == "soulsync"
    assert by_name["Kim"]["source"] == "seerr"
    assert by_name["Alex"]["approved_by_name"] == "Admin"
    assert by_name["Kim"]["approved_by_name"] == "Admin"
    assert by_name["Alex"]["requester_avatar_color"] == "#6366f1"
    assert by_name["Kim"]["requester_avatar_color"] == "#ec4899"


def test_legacy_row_synthesizes_history_without_events_table_entries(vdb):
    rid, _ = vdb.add_video_request(
        profile_id=2, requester_name="Sam", kind="movie", tmdb_id=603,
        title="The Matrix", year=1999,
    )
    # Remove recorded events to simulate a pre-v86 legacy database row
    conn = vdb._get_connection()
    try:
        conn.execute("DELETE FROM video_request_events WHERE request_id=?", (rid,))
        conn.execute(
            "UPDATE video_requests SET created_at='2026-10-01 12:00:00', status='denied', resolved_by=1, "
            "resolved_at='2026-10-02 12:00:00', admin_response='Already on Blu-ray' WHERE id=?",
            (rid,),
        )
        conn.commit()
    finally:
        conn.close()

    rows = vdb.list_video_requests()
    vdb.annotate_request_enrichment(rows, profiles_by_id={
        1: {"id": 1, "name": "Admin", "avatar_url": None, "avatar_color": "#1db954"},
    })
    ev_types = [e["event_type"] for e in rows[0]["history"]]
    assert ev_types == ["submitted", "declined"]
    assert rows[0]["history"][1]["details"] == "Already on Blu-ray"


def test_video_requests_frontend_includes_2416_controls_and_metadata():
    js = (_ROOT / "webui/static/video/video-requests.js").read_text(encoding="utf-8")
    css = (_ROOT / "webui/static/video/video-side.css").read_text(encoding="utf-8")
    for token in (
        "data-vreq-filter=",
        "data-vreq-sort",
        "data-vreq-history=",
        "vreq-meta-grid",
        "vreq-avatar",
        "vreq-season-pill",
        "vreq-timeline",
        "View request history",
    ):
        assert token in js, f"Missing {token} in video-requests.js"
    for cls in (".vreq-controls", ".vreq-meta-grid", ".vreq-avatar", ".vreq-season-pill", ".vreq-timeline"):
        assert cls in css, f"Missing {cls} in video-side.css"


def test_delete_request_cleans_up_request_events(vdb):
    rid, _ = vdb.add_video_request(
        profile_id=2, requester_name="Alex", kind="movie", tmdb_id=680,
        title="Pulp Fiction", year=1994,
    )
    assert vdb.delete_video_request(rid, profile_id=2) is True
    conn = vdb._get_connection()
    try:
        cnt = conn.execute(
            "SELECT COUNT(*) FROM video_request_events WHERE request_id=?", (rid,)
        ).fetchone()[0]
        assert cnt == 0
    finally:
        conn.close()


def test_music_quality_label_reads_active_default_profile():
    from api.music_requests import _music_quality_label

    class _FakeDb:
        def list_quality_profiles(self):
            return [{"id": 1, "name": "FLAC 24-bit Lossless", "is_default": 1}]

    assert _music_quality_label(_FakeDb()) == "FLAC 24-bit Lossless"


def test_2467_a_request_without_a_profile_names_the_one_it_inherits(vdb):
    """no profile on the request: the card named the kind's default, though
    the title's own pick is what it's searched with"""
    pid = vdb.upsert_named_quality_profile(None, "4K Remux", "{}", None)
    pid = pid if isinstance(pid, int) else vdb.named_quality_profiles()[-1]["id"]
    vdb.add_video_request(profile_id=2, requester_name="Member", kind="movie",
                          tmdb_id=603, title="The Matrix", year=1999)
    rows = vdb.list_video_requests()
    vdb.annotate_request_enrichment(rows, profiles_by_id={})
    before = rows[0]["quality_profile_name"]
    assert before != "4K Remux"
    vdb.set_title_profile_choice("movie", 603, pid)
    rows = vdb.list_video_requests()
    vdb.annotate_request_enrichment(rows, profiles_by_id={})
    assert rows[0]["quality_profile_name"] == "4K Remux"


def test_2467_a_request_with_its_own_profile_names_it(vdb):
    pid = vdb.upsert_named_quality_profile(None, "1080p WEB", "{}", None)
    vdb.add_video_request(profile_id=2, requester_name="Member", kind="movie",
                          tmdb_id=604, title="The Matrix Reloaded", year=2003, quality_profile_id=pid)
    rows = vdb.list_video_requests()
    vdb.annotate_request_enrichment(rows, profiles_by_id={})
    assert rows[0]["quality_profile_name"] == "1080p WEB"
