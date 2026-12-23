"""#2957: a song was "upgraded" from 139 to 153 kbps opus, from a file AcoustID
had verified to one it could not place; and one that found nothing better went
back on the Wishlist minutes after it was taken off, as a second row."""

import pytest

from core.imports import pipeline
from core.library2 import quality_eval, upgrade_attempts
from core.library2.quality_eval import UpgradeDecision
from core.quality.model import AudioQuality, is_small_lossy_gain
from core.wishlist.identity import wishlist_row_key

PROFILE = {"id": 1, "fallback_enabled": False, "upgrade_policy": "until_cutoff", "upgrade_cutoff_index": 0,
           "ranked_targets": [
               {"format": "flac", "label": "FLAC 16-bit", "bit_depth": 16, "max_sample_rate": 48000},
               {"format": "mp3", "label": "MP3 320kbps", "min_bitrate": 320},
               {"format": "mp3", "label": "MP3 192kbps", "min_bitrate": 192},
               {"format": "opus", "label": "OPUS", "min_bitrate": 96}]}


@pytest.mark.parametrize("old, new, allowed", [
    (("opus", 139), ("opus", 153), False),
    (("opus", 139), ("opus", 140), False),
    (("opus", 128), ("opus", 160), True),
    # another rung of the profile is what somebody asked for, however close
    (("mp3", 310), ("mp3", 320), True),
    (("opus", 139), ("mp3", 192), True),
    (("mp3", 320), ("flac", None, 44100, 16), True),
])
def test_a_swap_has_to_be_worth_it(old, new, allowed):
    got = quality_eval.decide_probed_upgrade(AudioQuality(*old), AudioQuality(*new), PROFILE, track_id=1)
    assert got.allowed is allowed, got.reason


def test_nothing_is_said_without_a_bitrate():
    assert not is_small_lossy_gain(AudioQuality("mp3", None), AudioQuality("mp3", 320))
    assert not is_small_lossy_gain(AudioQuality("flac", 900), AudioQuality("flac", 950))


def _basis():
    from core.quality.selection import targets_from_profile
    from core.quality.model import rank_candidate
    quality = AudioQuality("opus", 139)
    targets, _ = targets_from_profile(PROFILE)
    return {"targets": targets, "rank": rank_candidate(quality, targets)[0], "score": quality.tier_score(),
            "quality": quality, "source": "", "added": None}


def test_it_is_not_downloaded_either():
    from types import SimpleNamespace
    def hit(bitrate):
        return SimpleNamespace(filename="a.opus", quality="opus", bitrate=bitrate, sample_rate=48000, bit_depth=None,
                               size=4_000_000, duration=200_000, username="peer",
                               audio_quality=AudioQuality("opus", bitrate))
    assert upgrade_attempts.candidate_refusal(_basis(), hit(153)) == "hardly better than the file you have"
    assert upgrade_attempts.candidate_refusal(_basis(), hit(192)) is None


# ── a verified file ──

def _snapshot(verified=True):
    return pipeline._UpgradeSnapshot(track_id=1, primary_id=2, primary_path="/m/a.opus",
                                     primary_resolved_path=None, profile={}, profile_fingerprint="",
                                     verified=verified)


ALLOWED = UpgradeDecision(True, True, "better", 1)


@pytest.mark.parametrize("verified, context, allowed", [
    (True, {"_acoustid_unconfirmed": True, "_acoustid_message": "Track not found"}, False),
    (True, {"_acoustid_unconfirmed": False}, True),
    (True, {}, True),
    (False, {"_acoustid_unconfirmed": True}, True),
])
def test_a_verified_file_is_not_traded_for_an_unconfirmed_one(verified, context, allowed):
    got = pipeline._keep_the_verified_file(_snapshot(verified), ALLOWED, context)
    assert got.allowed is allowed
    if not allowed:
        assert "Track not found" in got.reason


def test_the_snapshot_knows_the_file_was_verified(legacy_db, imported_conn, monkeypatch):
    row = imported_conn.execute("SELECT id, track_id FROM lib2_track_files ORDER BY id LIMIT 1").fetchone()
    monkeypatch.setattr(pipeline, "get_database", lambda *a, **k: legacy_db)
    for status, verified in (("verified", True), ("human_verified", True), ("unverified", False), (None, False)):
        imported_conn.execute("UPDATE lib2_track_files SET is_primary=1, verification_status=? WHERE id=?",
                              (status, row["id"]))
        imported_conn.commit()
        assert pipeline._load_upgrade_snapshot(row["track_id"]).verified is verified


# ── the Wishlist ──

def test_a_row_key_is_made_once():
    assert wishlist_row_key("trk", "alb", allow_duplicates=True) == "trk::alb"
    assert wishlist_row_key("trk::alb", "alb", allow_duplicates=True) == "trk::alb"
    assert wishlist_row_key("trk::alb", "other", allow_duplicates=True) != "trk::alb"


def test_an_upgrade_that_found_nothing_is_not_put_back():
    from unittest.mock import MagicMock

    from core.downloads.wishlist_failed import add_failed_tracks_to_wishlist
    service = MagicMock()
    service.add_failed_track_from_modal.return_value = True
    failed = [{"track_name": name, "download_index": i, "table_index": i, "track_info": {
        "id": name, "name": name, "artists": [{"name": "A"}]}, "upgrade_settled": settled}
        for i, (name, settled) in enumerate([("Settled", True), ("Missing", False)])]
    batch = {"playlist_name": "Wishlist", "playlist_id": "wishlist", "source_page": "wishlist"}
    add_failed_tracks_to_wishlist(batch, failed, service)
    names = [str(call) for call in service.mock_calls]
    assert any("Missing" in n for n in names) and not any("Settled" in n for n in names)
