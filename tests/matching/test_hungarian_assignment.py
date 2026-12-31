"""Tests for Kuhn-Munkres Hungarian assignment and Phase 1 matching upgrades."""

from __future__ import annotations

import itertools
import random
import shutil
import subprocess
import time
from types import SimpleNamespace

import pytest

from core import acceleration as acc
from core.downloads import size_limit
from core.downloads.soulseek_identity import (
    assign_album_tracks,
    is_exact_release_match,
)
from core.imports import decode_check as dc
from core.imports import file_integrity
from core.imports.album_matching import default_quality_rank, match_files_to_tracks
from core.matching.assignment import _hungarian_python, max_weight_assignment
from core.soulseek_client import SoulseekClient
from core.spotify_client import Track as SpotifyTrack
from core.youtube_client import YouTubeClient, YouTubeSearchResult


# ── Kuhn-Munkres Hungarian solver ────────────────────────────────────────────

def _brute_force_max_weight(num_rows: int, num_cols: int, edges: list[tuple[int, int, float]]) -> float:
    weight_map: dict[tuple[int, int], float] = {}
    for r, c, w in edges:
        if 0 <= r < num_rows and 0 <= c < num_cols and w > 0:
            weight_map[(r, c)] = max(weight_map.get((r, c), 0.0), w)
    best = 0.0
    # Enumerate subsets of rows mapped to distinct cols
    cols = list(range(num_cols))
    for k in range(1, min(num_rows, num_cols) + 1):
        for r_subset in itertools.combinations(range(num_rows), k):
            for c_perm in itertools.permutations(cols, k):
                if all((r, c) in weight_map for r, c in zip(r_subset, c_perm)):
                    total = sum(weight_map[(r, c)] for r, c in zip(r_subset, c_perm))
                    if total > best:
                        best = total
    return best


def test_hungarian_beats_descending_greedy():
    # Greedy takes (0, 0) = 0.85 and leaves row 1 unmatched (total 0.85).
    # Optimal takes (0, 1) + (1, 0) = 0.70 + 0.75 = 1.45.
    edges = [(0, 0, 0.85), (0, 1, 0.70), (1, 0, 0.75)]
    assert max_weight_assignment(2, 2, edges) == [(0, 1), (1, 0)]


def test_hungarian_matches_brute_force_on_random_rectangular_matrices():
    rng = random.Random(42)
    for _ in range(80):
        rows = rng.randint(1, 5)
        cols = rng.randint(1, 5)
        edges = []
        for r in range(rows):
            for c in range(cols):
                if rng.random() < 0.65:
                    edges.append((r, c, round(rng.uniform(0.1, 1.0), 4)))
        expected = _brute_force_max_weight(rows, cols, edges)
        pairs = _hungarian_python(rows, cols, edges)
        edge_map = {(r, c): w for r, c, w in edges}
        got = sum(edge_map[(r, c)] for r, c in pairs)
        assert abs(got - expected) < 1e-9
        # Strict 1-to-1 invariant
        assert len({r for r, _ in pairs}) == len(pairs)
        assert len({c for _, c in pairs}) == len(pairs)


def test_hungarian_maximize_cardinality_strictly_prefers_more_matches():
    # Without maximize_cardinality: (0, 0) = 0.99 beats (0, 1) + (1, 0) = 0.45 + 0.45 = 0.90.
    # With maximize_cardinality: 2 matches strictly beats 1 match.
    edges = [(0, 0, 0.99), (0, 1, 0.45), (1, 0, 0.45)]
    assert max_weight_assignment(2, 2, edges, maximize_cardinality=False) == [(0, 0)]
    assert max_weight_assignment(2, 2, edges, maximize_cardinality=True) == [(0, 1), (1, 0)]


def test_hungarian_ignores_non_positive_and_non_finite_edges():
    edges = [
        (0, 0, 0.9),
        (1, 1, 0.0),
        (1, 2, -0.5),
        (1, 3, float("nan")),
        (1, 3, float("inf")),
        (99, 0, 1.0),
    ]
    assert max_weight_assignment(2, 4, edges) == [(0, 0)]


def test_native_assignment_delegates_when_present(monkeypatch):
    called = []

    def fake_native(rows, cols, edges):
        called.append((rows, cols, len(edges)))
        return [(0, 1), (1, 0)]

    monkeypatch.setattr(acc, "native", SimpleNamespace(linear_sum_assignment=fake_native))
    assert max_weight_assignment(2, 2, [(0, 0, 0.85), (0, 1, 0.70), (1, 0, 0.75)]) == [(0, 1), (1, 0)]
    assert called == [(2, 2, 3)]


# ── Album matching & Soulseek identity optimal pairing ───────────────────────

def test_album_matching_uses_hungarian_globally_optimal_pairing():
    # Track 1 ("Echo") matches File A slightly better (exact track #1) than File B,
    # while Track 2 ("Echo (Part 2)") ONLY crosses threshold on File A.
    # Descending-greedy grabs (Track 1 -> File A) and leaves Track 2 unmatched;
    # Hungarian matches BOTH tracks for higher total confidence.
    tracks = [
        {"name": "Signal", "artists": ["Band"], "track_number": 1, "disc_number": 1, "duration_ms": 200_000},
        {"name": "Signal Reprise", "artists": ["Band"], "track_number": 2, "disc_number": 1, "duration_ms": 200_000},
    ]
    files = ["/staging/a.flac", "/staging/b.flac"]
    file_tags = {
        "/staging/a.flac": {
            "title": "Signal Reprise", "artist": "Band", "album": "Record",
            "track_number": 1, "disc_number": 1, "duration_ms": 200_000,
        },
        "/staging/b.flac": {
            "title": "Signal", "artist": "Band", "album": "Record",
            "track_number": 3, "disc_number": 1, "duration_ms": 200_000,
        },
    }
    res = match_files_to_tracks(
        files, file_tags, tracks, target_album="Record", quality_rank=default_quality_rank,
    )
    by_track = {m["track"]["name"]: m["file"] for m in res["matches"]}
    assert by_track == {"Signal": "/staging/b.flac", "Signal Reprise": "/staging/a.flac"}


def test_a_bonus_track_does_not_move_the_right_songs():
    """the perfect file for a song was given away because two so-so pairs added up to
    more: both songs ended up with the wrong sound"""
    tracks = [{"name": "Silver Road", "track_number": 1, "disc_number": 1, "artists": [{"name": "Band"}]},
              {"name": "Ghost Summer", "track_number": 2, "disc_number": 1, "artists": [{"name": "Band"}]}]
    base = {"artist": "Band", "albumartist": "Band", "album": "Album", "disc_number": 1}
    # the folder has no Ghost Summer, but a bonus track, and it's numbered another way
    file_tags = {"/s/right.flac": {**base, "title": "Silver Road", "track_number": 2},
                 "/s/bonus.flac": {**base, "title": "Mirror", "track_number": 1}}
    result = match_files_to_tracks(list(file_tags), file_tags, tracks, target_album="Album",
                                   quality_rank=default_quality_rank)
    assert {m["track"]["name"]: m["file"] for m in result["matches"]}["Silver Road"] == "/s/right.flac"


@pytest.mark.parametrize("songs, files", [(12, 3000), (3000, 12)])
def test_a_huge_folder_is_quick(monkeypatch, songs, files):
    monkeypatch.setattr("core.acceleration.linear_sum_assignment", lambda *a: None)
    edges = [(r, c, 1.0 + ((r * 7 + c * 13) % 11) / 10) for r in range(songs) for c in range(files)]
    began = time.monotonic()
    pairs = max_weight_assignment(songs, files, edges, maximize_cardinality=True)
    assert len(pairs) == 12 and time.monotonic() - began < 5


def test_soulseek_assignment_optimizes_duration_globally():
    expected = [
        {"name": "Intro", "artists": ["Band"], "track_number": 1, "duration_ms": 180_000},
        {"name": "Intro", "artists": ["Band"], "track_number": 2, "duration_ms": 360_000},
    ]
    candidates = [
        SimpleNamespace(filename="Band/Album/Intro_A.flac", duration=360_000),
        SimpleNamespace(filename="Band/Album/Intro_B.flac", duration=180_000),
    ]
    # Both files have unknown track numbers and identical title similarity;
    # Hungarian must align 180s -> Track 1 and 360s -> Track 2.
    assignment = assign_album_tracks(expected, candidates, album="Album")
    assert assignment.pairs == ((0, 1), (1, 0))
    assert is_exact_release_match(assignment)
    assert is_exact_release_match(assignment, allow_extra_files=False)


# ── Silence-fraud lossy floor & peer folder condemnation ─────────────────────

def test_lossy_silence_fraud_floor_and_exemptions(monkeypatch):
    monkeypatch.setattr(size_limit, "configured_limit", lambda: 0)
    fake_mp3 = SimpleNamespace(
        username="peer", filename="Album/01 - Song.mp3", quality="mp3",
        size=100_000, duration=240_000,  # ~3.3 kbps -> silence fraud
    )
    real_mp3 = SimpleNamespace(
        username="peer", filename="Album/02 - Song.mp3", quality="mp3",
        size=3_840_000, duration=240_000,  # 128 kbps -> valid
    )
    short_clip = SimpleNamespace(
        username="peer", filename="Album/03 - Interlude.mp3", quality="mp3",
        size=2_000, duration=3_000,  # <5s exempt
    )
    silence_track = SimpleNamespace(
        username="peer", filename="Album/04 - [silence].mp3", quality="mp3",
        size=50_000, duration=240_000,  # [silence] exempt
    )
    assert size_limit.filter_music_candidates([fake_mp3, real_mp3, short_clip, silence_track]) == [
        real_mp3, short_clip, silence_track,
    ]


def test_soulseek_folder_condemned_on_two_silence_fraud_tracks():
    client = object.__new__(SoulseekClient)
    client.filter_results_by_quality_preference = lambda tracks, profile_id=None: tracks
    expected = [
        {"name": "One", "artists": ["Band"], "track_number": 1},
        {"name": "Two", "artists": ["Band"], "track_number": 2},
        {"name": "Three", "artists": ["Band"], "track_number": 3},
    ]
    fraud_folder = SimpleNamespace(
        album_title="Album", album_path="Band/Album", artist="Band",
        track_count=3, quality_score=1.0,
        tracks=[
            SimpleNamespace(username="badpeer", filename="Band/Album/01 - One.flac", quality="flac", size=100_000, duration=240_000),
            SimpleNamespace(username="badpeer", filename="Band/Album/02 - Two.flac", quality="flac", size=100_000, duration=240_000),
            SimpleNamespace(username="badpeer", filename="Band/Album/03 - Three.flac", quality="flac", size=25_000_000, duration=240_000),
        ],
    )
    good_folder = SimpleNamespace(
        album_title="Album", album_path="Band/Album", artist="Band",
        track_count=3, quality_score=0.8,
        tracks=[
            SimpleNamespace(username="goodpeer", filename="Band/Album/01 - One.flac", quality="flac", size=25_000_000, duration=240_000),
            SimpleNamespace(username="goodpeer", filename="Band/Album/02 - Two.flac", quality="flac", size=25_000_000, duration=240_000),
            SimpleNamespace(username="goodpeer", filename="Band/Album/03 - Three.flac", quality="flac", size=25_000_000, duration=240_000),
        ],
    )
    ranked = client._rank_album_bundle_folders(
        [fraud_folder, good_folder], "Album", "Band", expected_tracks=expected,
    )
    assert ranked == [good_folder]


def test_an_album_full_of_silent_seconds_is_no_fraud():
    """Korn's Follow the Leader starts with twelve silent tracks of five seconds"""
    def files(length_ms, size):
        return [SimpleNamespace(username="peer", filename=f"Album/{n:02d} - Track {n}.flac", quality="flac",
                                size=size, duration=length_ms) for n in range(1, 13)]
    assert not size_limit.is_silence_fraud_folder(files(5_000, 9_000))
    assert size_limit.is_silence_fraud_folder(files(200_000, 400_000))


def test_require_full_coverage_rejects_partial_folder():
    client = object.__new__(SoulseekClient)
    client.filter_results_by_quality_preference = lambda tracks, profile_id=None: tracks
    expected = [{"name": f"Track {i}", "artists": ["Band"], "track_number": i} for i in range(1, 6)]
    partial = SimpleNamespace(
        album_title="Album", album_path="Band/Album", artist="Band",
        track_count=5, quality_score=1.0,
        tracks=[SimpleNamespace(filename=f"Band/Album/{i:02d} - Track {i}.flac") for i in range(1, 5)],
    )
    # Default 80% accepts 4/5; require_full_coverage rejects it.
    assert client._rank_album_bundle_folders([partial], "Album", "Band", expected_tracks=expected) == [partial]
    assert client._rank_album_bundle_folders(
        [partial], "Album", "Band", expected_tracks=expected, require_full_coverage=True,
    ) == []


def test_only_whole_albums_is_a_switch(monkeypatch):
    from core.downloads.soulseek_identity import AlbumAssignment, enough_of_release
    from core.settings import config_manager

    most = AlbumAssignment(((0, 0), (1, 1), (2, 2), (3, 3)), 5, 4)
    whole = AlbumAssignment(((0, 0), (1, 1)), 2, 3)
    half = AlbumAssignment(((0, 0),), 2, 1)
    client = object.__new__(SoulseekClient)
    client.filter_results_by_quality_preference = lambda tracks, profile_id=None: tracks
    expected = [{"name": f"Track {i}", "artists": ["Band"], "track_number": i} for i in range(1, 6)]
    partial = SimpleNamespace(
        album_title="Album", album_path="Band/Album", artist="Band", track_count=5, quality_score=1.0,
        tracks=[SimpleNamespace(filename=f"Band/Album/{i:02d} - Track {i}.flac") for i in range(1, 5)],
    )

    def ranked():
        return client._rank_album_bundle_folders([partial], "Album", "Band", expected_tracks=expected)

    real, on = config_manager.get, {}
    monkeypatch.setattr(config_manager, "get", lambda key, default=None: on.get(key, real(key, default)))
    assert [enough_of_release(a) for a in (most, whole, half)] == [True, True, False]
    assert ranked() == [partial]
    on["soulseek.whole_release_only"] = True
    assert [enough_of_release(a) for a in (most, whole, half)] == [False, True, False]
    assert ranked() == []


# ── YouTube Topic official audio recognition ─────────────────────────────────

def test_youtube_topic_channel_gets_official_bonus():
    yt = object.__new__(YouTubeClient)
    from core.matching_engine import MusicMatchingEngine
    yt.matching_engine = MusicMatchingEngine()
    track = SpotifyTrack(
        id="1", name="Midnight City", artists=["M83"], album="Hurry Up, We're Dreaming",
        duration_ms=243_000, popularity=80,
    )
    base = YouTubeSearchResult(
        video_id="a", title="Midnight City", channel="RandomUploader", duration=243,
        url="https://youtu.be/a", thumbnail="", view_count=100, upload_date="20200101",
        parsed_artist="M83", parsed_title="Midnight City", available_quality="160kbps OPUS",
        is_official_audio=False,
    )
    topic = YouTubeSearchResult(
        video_id="b", title="Midnight City", channel="M83", duration=243,
        url="https://youtu.be/b", thumbnail="", view_count=100, upload_date="20200101",
        parsed_artist="M83", parsed_title="Midnight City", available_quality="160kbps OPUS",
        is_official_audio=True,
    )
    c_base, r_base = yt.calculate_match_confidence(track, base)
    c_topic, r_topic = yt.calculate_match_confidence(track, topic)
    assert c_topic >= c_base
    assert r_topic.endswith("_official") and not r_base.endswith("_official")


# ── Decode check parallel split-decode & cache ───────────────────────────────

def test_decode_check_uses_parallel_split_for_long_clean_tracks_and_caches(tmp_path, monkeypatch):
    dc.clear_decode_cache()
    audio_file = tmp_path / "long_song.flac"
    audio_file.write_bytes(b"fLaC" + b"\x00" * 64)

    monkeypatch.setattr(file_integrity, "_find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(dc, "counted_length", lambda _audio: 200.0)

    calls = []

    def fake_run(cmd, **_kwargs):
        calls.append(cmd)
        # First half (-t 102.000) or second half (-ss 98.000)
        return SimpleNamespace(stdout="out_time_us=102000000\n", stderr="")

    monkeypatch.setattr(dc.subprocess, "run", fake_run)
    # Fake mutagen.File so no real FLAC header is needed
    import mutagen
    monkeypatch.setattr(mutagen, "File", lambda _p: SimpleNamespace(info=SimpleNamespace(length=200.0)))

    assert dc.decode_fault(str(audio_file)) is None
    assert len(calls) == 2
    assert any("-t" in cmd for cmd in calls)
    assert any("-ss" in cmd for cmd in calls)

    # Second call hits cache with zero extra ffmpeg invocations
    assert dc.decode_fault(str(audio_file)) is None
    assert len(calls) == 2

    # Modifying file invalidates cache
    audio_file.write_bytes(b"fLaC" + b"\x01" * 128)
    assert dc.decode_fault(str(audio_file)) is None
    assert len(calls) == 4


def test_a_damaged_file_is_looked_at_again(tmp_path, monkeypatch):
    """a drive that hiccuped must not mark a good file for as long as the server runs"""
    dc.clear_decode_cache()
    audio_file = tmp_path / "song.flac"
    audio_file.write_bytes(b"audio")
    monkeypatch.setattr(dc, "_SPLITS_WELL", ())
    monkeypatch.setattr(file_integrity, "_find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr("mutagen.File", lambda path: None)
    monkeypatch.setattr(dc, "counted_length", lambda audio: 100.0)
    answers = [("read error", 40.0), ("", 100.0)]
    monkeypatch.setattr(dc, "_run_ffmpeg_decode", lambda command: answers.pop(0))
    assert dc.decode_fault(str(audio_file)) == "only 0:40 of its 1:40 plays"
    assert dc.decode_fault(str(audio_file)) is None


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
@pytest.mark.parametrize("ext, codec", [("opus", "libopus"), ("ogg", "libvorbis"), ("flac", "flac"), ("mp3", "libmp3lame")])
def test_a_hole_in_the_first_half_is_heard(tmp_path, ext, codec):
    """the first half was filled up with sound from behind the hole and passed"""
    dc.clear_decode_cache()
    song = tmp_path / f"song.{ext}"
    made = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anoisesrc=r=48000:a=0.3:d=120:s=1",
                           "-ac", "2", "-c:a", codec, str(song)], capture_output=True)
    if made.returncode:
        pytest.skip(f"this ffmpeg has no {codec}")
    assert dc.decode_fault(str(song)) is None
    data = song.read_bytes()
    song.write_bytes(data[:len(data) // 5] + data[len(data) * 7 // 20:])
    assert dc.decode_fault(str(song))


def test_decode_check_split_falls_back_to_single_pass_on_half_error(tmp_path, monkeypatch):
    dc.clear_decode_cache()
    audio_file = tmp_path / "damaged_long.flac"
    audio_file.write_bytes(b"fLaC" + b"\x00" * 64)

    monkeypatch.setattr(file_integrity, "_find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(dc, "counted_length", lambda _audio: 200.0)
    import mutagen
    monkeypatch.setattr(mutagen, "File", lambda _p: SimpleNamespace(info=SimpleNamespace(length=200.0)))

    calls = []

    def fake_run(cmd, **_kwargs):
        calls.append(cmd)
        if "-ss" in cmd:
            return SimpleNamespace(stdout="out_time_us=102000000\n", stderr="[flac @ 0x1] CRC error at PTS 120\n")
        if "-t" in cmd:
            return SimpleNamespace(stdout="out_time_us=102000000\n", stderr="")
        # Authoritative single-pass fallback
        return SimpleNamespace(stdout="out_time_us=200000000\n", stderr="[flac @ 0x1] CRC error at PTS 120\n")

    monkeypatch.setattr(dc.subprocess, "run", fake_run)
    assert dc.decode_fault(str(audio_file)) == "a part of the sound is damaged"
    assert len(calls) == 3
