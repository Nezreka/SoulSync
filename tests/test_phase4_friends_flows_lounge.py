"""Phase 4 tests: Merged Friend Libraries, Ephemeral _flows/ Isolation,
Listen Together PIN + SSE Hub, and Share-Link ZIP64 + File-Copy Import."""

from __future__ import annotations

import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from core.friends import merged_library as ML
from core.personalized import flows_staging as FS
from core.player import party_links as PL
from core.player import share_downloads as SD


class _TempDB:
    def __init__(self, db_path: Path):
        self.db_path = db_path

    @contextmanager
    def _get_connection(self):
        conn = sqlite3.connect(str(self.db_path))
        try:
            yield conn
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# 4.1 Merged Friend Libraries Mode
# ---------------------------------------------------------------------------

def test_merged_friend_library_local_wins_offline_and_nontransitive(tmp_path):
    db = _TempDB(tmp_path / "friends.db")
    ML.set_merge_music(db, 7, True)
    assert ML.get_merge_music(db, 7) is True
    assert ML.parse_friend_uri("friend://7/trk_42") == (7, "trk_42")

    manifest = [
        {"id": "trk_1", "title": "Teardrop", "artist": "Massive Attack", "album": "Mezzanine", "isrc": "GBAAA9800001"},
        {"id": "trk_2", "title": "Angel", "artist": "Massive Attack", "album": "Mezzanine", "isrc": "GBAAA9800002"},
        # Transitive friend track must be rejected at ingest
        {"id": "friend://99/hack", "uri": "friend://99/hack", "title": "Leak", "artist": "Peer"},
    ]
    res = ML.sync_friend_manifest(db, 7, manifest)
    assert res["upserted"] == 2

    # Local-wins deduplication: local Teardrop shadows friend Teardrop by ISRC
    local = [
        {"id": "local_1", "title": "Teardrop", "artist": "Massive Attack", "album": "Mezzanine", "isrc": "GBAAA9800001"}
    ]
    hits = ML.merged_search(db, local, "Massive Attack")
    assert len(hits) == 2
    by_title = {h["title"]: h for h in hits}
    assert by_title["Teardrop"]["source"] == "local"
    assert by_title["Angel"]["source"] == "friend_merged"
    assert by_title["Angel"]["uri"] == "friend://7/trk_2"

    # Non-transitive export guard strips friend_merged tracks
    exportable = ML.filter_exportable_manifest(hits)
    assert [t["title"] for t in exportable] == ["Teardrop"]

    # Offline friend server sets available = 0 and hides tracks by default
    changed = ML.set_friend_availability(db, 7, False)
    assert changed == 2
    assert len(ML.merged_search(db, [], "Massive Attack")) == 0
    offline_hits = ML.merged_search(db, [], "Massive Attack", include_unavailable=True)
    assert len(offline_hits) == 2
    assert all(h["available"] is False for h in offline_hits)


# ---------------------------------------------------------------------------
# 4.2 Ephemeral _flows/ Isolation Mode
# ---------------------------------------------------------------------------

def test_ephemeral_flows_stage_promote_and_expire(tmp_path):
    db = _TempDB(tmp_path / "flows.db")
    flows_root = tmp_path / "staging"
    library_root = tmp_path / "library"
    FS.set_recipe_isolation(db, "mix_42", True, ttl_days=7)
    assert FS.is_recipe_isolated(db, "mix_42") is True

    src1 = tmp_path / "dl1.flac"
    src2 = tmp_path / "dl2.flac"
    src1.write_bytes(b"fLaC-track-1")
    src2.write_bytes(b"fLaC-track-2")

    t0 = 1_700_000_000.0
    staged1 = FS.stage_flow_track(
        db, flows_root, "mix_42", "p1", src1,
        {"artist": "Boards of Canada", "title": "Roygbiv", "album": "MHTRTC"},
        ttl_days=7, now=t0,
    )
    staged2 = FS.stage_flow_track(
        db, flows_root, "mix_42", "p1", src2,
        {"artist": "Aphex Twin", "title": "Xtal", "album": "SAW 85-92"},
        ttl_days=7, now=t0,
    )
    assert "_flows" in staged1["staged_path"]
    assert Path(staged1["staged_path"]).is_file()
    assert not src1.exists()

    # Promote track 1 into permanent library
    promoted = FS.promote_flow_track(db, staged1["id"], library_root)
    assert promoted["status"] == "promoted"
    assert Path(promoted["promoted_path"]).is_file()
    assert not Path(staged1["staged_path"]).exists()

    # Expire after 8 days: track 2 is deleted from _flows/, promoted track 1 is untouched
    sweep = FS.sweep_expired_flows(db, now=t0 + 8 * 86400)
    assert sweep["expired"] == 1
    assert sweep["removed_files"] == 1
    assert not Path(staged2["staged_path"]).exists()
    assert Path(promoted["promoted_path"]).is_file()


# ---------------------------------------------------------------------------
# 4.3 Listen Together Rotating PIN + SSE Event Hub
# ---------------------------------------------------------------------------

def test_party_rotating_pin_and_sse_hub(tmp_path):
    db = _TempDB(tmp_path / "party.db")
    pid = "a1b2c3d4"
    assert PL.is_pin_required(db, pid) is False
    assert PL.verify_party_pin(db, pid, None) is True

    created = PL.rotate_party_pin(db, pid)
    pin = created["pin"]
    assert len(pin) == 4 and pin.isdigit()
    assert PL.is_pin_required(db, pid) is True
    assert PL.verify_party_pin(db, pid, pin) is True
    assert PL.verify_party_pin(db, pid, "0000" if pin != "0000" else "9999") is False
    assert PL.verify_party_pin(db, pid, "abcd") is False

    PL.disable_party_pin(db, pid)
    assert PL.is_pin_required(db, pid) is False
    assert PL.verify_party_pin(db, pid, "") is True

    # SSE event hub delivers published events cleanly
    hub = PL.PartyEventHub()
    sub_pid, pair = hub.subscribe(pid)
    ev, queue = pair
    delivered = hub.publish(pid, "track_changed", {"track_id": 123})
    assert delivered == 1
    assert ev.is_set()
    assert queue[0]["event"] == "track_changed"
    assert queue[0]["data"]["track_id"] == 123
    hub.unsubscribe(sub_pid, pair)
    assert hub.publish(pid, "noop", {}) == 0


# ---------------------------------------------------------------------------
# 4.4 Public Share-Link ZIP64 Downloads & Direct File-Copy Import
# ---------------------------------------------------------------------------

def test_share_zip64_downloads_and_direct_file_copy_import(tmp_path):
    db = _TempDB(tmp_path / "shares.db")
    # Default-closed
    assert SD.is_download_allowed(db, 10) is False
    SD.set_allow_download(db, 10, True)
    assert SD.is_download_allowed(db, 10) is True

    f1 = tmp_path / "src" / "01 - Track One.flac"
    f2 = tmp_path / "src" / "02 - Track Two.flac"
    f1.parent.mkdir(parents=True)
    f1.write_bytes(b"FLAC-DATA-ONE-" + b"A" * 1024)
    f2.write_bytes(b"FLAC-DATA-TWO-" + b"B" * 1024)

    raw_zip = b"".join(
        SD.stream_zip64_chunks([
            {"path": str(f1), "arcname": "../evil/01 - Track One.flac"},
            {"path": str(f2), "arcname": "02 - Track Two.flac"},
        ])
    )
    names = SD.zip64_entry_names(raw_zip)
    assert len(names) == 2
    assert all(".." not in n and not n.startswith("/") for n in names)

    # Direct file-copy import copies new tracks and reuses local copies by SHA-256 or metadata
    dest = tmp_path / "imported"
    f1_hash = SD.sha256_file(f1)
    result = SD.import_shared_files(
        dest,
        [
            {"path": str(f1), "artist": "Artist A", "album": "Album 1", "title": "Track One"},
            {"path": str(f2), "artist": "Artist A", "album": "Album 1", "title": "Track Two"},
        ],
        existing_hashes={f1_hash},
    )
    assert result["reused_count"] == 1
    assert result["copied_count"] == 1
    assert Path(result["copied"][0]["path"]).is_file()
    assert time.time() > 0
