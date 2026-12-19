import json
import os

from core.imports.quarantine import (
    approve_quarantine_entry,
    delete_quarantine_entry,
    entry_id_from_quarantined_filename,
    find_quarantine_siblings,
    get_quarantine_entry_stream_info,
    get_quarantined_source_keys,
    list_quarantine_entries,
    quarantine_group_key,
    recover_to_staging,
    serialize_quarantine_context,
)
from core.imports.pipeline import _should_skip_quarantine_check


# ──────────────────────────────────────────────────────────────────────
# serialize_quarantine_context — JSON-safe coercion
# ──────────────────────────────────────────────────────────────────────

def test_serialize_passes_scalar_dict_unchanged():
    ctx = {"title": "DNA.", "track_number": 2, "active": True, "missing": None, "duration_ms": 185000}
    out = serialize_quarantine_context(ctx)
    assert out == ctx


def test_serialize_walks_nested_dicts():
    ctx = {"track_info": {"name": "DNA.", "artists": [{"name": "Kendrick"}, {"name": "Rihanna"}]}}
    out = serialize_quarantine_context(ctx)
    assert out == ctx


def test_serialize_coerces_set_to_list():
    ctx = {"sources": {"spotify", "deezer"}}
    out = serialize_quarantine_context(ctx)
    assert sorted(out["sources"]) == ["deezer", "spotify"]


def test_serialize_coerces_tuple_to_list():
    ctx = {"pair": (1, 2, 3)}
    out = serialize_quarantine_context(ctx)
    assert out == {"pair": [1, 2, 3]}


def test_serialize_stringifies_unknown_objects():
    class Custom:
        def __str__(self):
            return "<custom obj>"
    out = serialize_quarantine_context({"obj": Custom()})
    assert out["obj"] == "<custom obj>"


def test_serialize_non_dict_returns_empty_dict():
    assert serialize_quarantine_context(None) == {}
    assert serialize_quarantine_context("string") == {}
    assert serialize_quarantine_context([1, 2, 3]) == {}


def test_serialize_round_trips_through_json():
    ctx = {
        "track_info": {"name": "X", "artists": [{"name": "A"}, {"name": "B"}]},
        "spotify_artist": {"name": "A", "id": "abc"},
        "duration_ms": 180000,
        "sources": {"spotify"},
    }
    serialized = serialize_quarantine_context(ctx)
    json.dumps(serialized)  # must not raise


# ──────────────────────────────────────────────────────────────────────
# list_quarantine_entries
# ──────────────────────────────────────────────────────────────────────

def _write_entry(quarantine_dir, entry_id, original_name, *, with_context=False, trigger="integrity", reason="boom", file_bytes=b"X" * 100, expected_track="Track", expected_artist="Artist", context=None):
    qfile = quarantine_dir / f"{entry_id}_{original_name}.quarantined"
    qfile.write_bytes(file_bytes)
    sidecar = {
        "original_filename": original_name,
        "quarantine_reason": reason,
        "expected_track": expected_track,
        "expected_artist": expected_artist,
        "timestamp": "2026-05-14T12:00:00",
        "trigger": trigger,
    }
    if context is not None:
        sidecar["context"] = context
    elif with_context:
        sidecar["context"] = {"track_info": {"name": "Track"}, "context_key": entry_id}
    sidecar_path = quarantine_dir / f"{entry_id}_{os.path.splitext(original_name)[0]}.json"
    sidecar_path.write_text(json.dumps(sidecar))
    return qfile, sidecar_path


def test_list_returns_empty_for_missing_dir(tmp_path):
    assert list_quarantine_entries(str(tmp_path / "nope")) == []


def test_list_returns_empty_for_empty_dir(tmp_path):
    assert list_quarantine_entries(str(tmp_path)) == []


def test_list_returns_entry_with_sidecar_fields(tmp_path):
    _write_entry(tmp_path, "20260514_120000", "song.flac", reason="Duration mismatch")
    entries = list_quarantine_entries(str(tmp_path))
    assert len(entries) == 1
    e = entries[0]
    assert e["original_filename"] == "song.flac"
    assert e["reason"] == "Duration mismatch"
    assert e["expected_track"] == "Track"
    assert e["expected_artist"] == "Artist"
    assert e["has_full_context"] is False
    assert e["trigger"] == "integrity"
    assert e["size_bytes"] == 100


def test_list_flags_full_context_entries(tmp_path):
    _write_entry(tmp_path, "20260514_120000", "song.flac", with_context=True)
    entries = list_quarantine_entries(str(tmp_path))
    assert entries[0]["has_full_context"] is True


def test_list_handles_orphan_quarantined_file_without_sidecar(tmp_path):
    qfile = tmp_path / "20260514_120000_orphan.flac.quarantined"
    qfile.write_bytes(b"X")
    entries = list_quarantine_entries(str(tmp_path))
    assert len(entries) == 1
    assert entries[0]["reason"] == "Unknown reason"
    assert entries[0]["has_full_context"] is False


# ──────────────────────────────────────────────────────────────────────
# get_quarantine_entry_stream_info — in-app "Listen" support
# ──────────────────────────────────────────────────────────────────────

def test_stream_info_resolves_path_and_extension_from_sidecar(tmp_path):
    qfile, _ = _write_entry(tmp_path, "20260514_120000", "song.flac", with_context=True)
    entry_id = entry_id_from_quarantined_filename(qfile.name)

    info = get_quarantine_entry_stream_info(str(tmp_path), entry_id)

    assert info is not None
    file_path, ext = info
    assert file_path == str(qfile)
    assert ext == ".flac"  # real audio ext, NOT ".quarantined"


def test_stream_info_recovers_extension_without_sidecar(tmp_path):
    # Orphan .quarantined with no sidecar — extension comes from the filename
    # convention so playback still gets a correct Content-Type.
    qfile = tmp_path / "20260514_120000_orphan.mp3.quarantined"
    qfile.write_bytes(b"X" * 100)
    entry_id = entry_id_from_quarantined_filename(qfile.name)

    info = get_quarantine_entry_stream_info(str(tmp_path), entry_id)

    assert info is not None
    file_path, ext = info
    assert file_path == str(qfile)
    assert ext == ".mp3"


def test_stream_info_returns_none_for_missing_entry(tmp_path):
    assert get_quarantine_entry_stream_info(str(tmp_path), "does_not_exist") is None


def test_list_skips_orphan_sidecars_without_file(tmp_path):
    sidecar = tmp_path / "20260514_120000_only.json"
    sidecar.write_text(json.dumps({"original_filename": "only.flac", "quarantine_reason": "x"}))
    assert list_quarantine_entries(str(tmp_path)) == []


def test_list_sorts_newest_first(tmp_path):
    _write_entry(tmp_path, "20260101_120000", "old.flac")
    _write_entry(tmp_path, "20260514_120000", "new.flac")
    entries = list_quarantine_entries(str(tmp_path))
    assert entries[0]["original_filename"] == "new.flac"
    assert entries[1]["original_filename"] == "old.flac"


def test_list_swallows_corrupt_sidecar_gracefully(tmp_path):
    qfile = tmp_path / "20260514_120000_song.flac.quarantined"
    qfile.write_bytes(b"X")
    sidecar = tmp_path / "20260514_120000_song.json"
    sidecar.write_text("{ this is not valid json")
    entries = list_quarantine_entries(str(tmp_path))
    assert len(entries) == 1
    assert entries[0]["reason"] == "Unknown reason"


def test_entry_id_helper_handles_paths_and_quarantine_suffix():
    path = "/music/ss_quarantine/20260514_120000_song.flac.quarantined"
    assert entry_id_from_quarantined_filename(path) == "20260514_120000_song"


def test_quarantine_bypass_all_skips_every_gate():
    context = {"_skip_quarantine_check": "all"}
    assert _should_skip_quarantine_check(context, "integrity") is True
    assert _should_skip_quarantine_check(context, "acoustid") is True
    assert _should_skip_quarantine_check(context, "bit_depth") is True


# ──────────────────────────────────────────────────────────────────────
# delete_quarantine_entry
# ──────────────────────────────────────────────────────────────────────

def test_delete_removes_both_file_and_sidecar(tmp_path):
    _write_entry(tmp_path, "20260514_120000", "song.flac")
    assert delete_quarantine_entry(str(tmp_path), "20260514_120000_song") is True
    assert not (tmp_path / "20260514_120000_song.flac.quarantined").exists()
    assert not (tmp_path / "20260514_120000_song.json").exists()


def test_delete_returns_false_when_entry_missing(tmp_path):
    assert delete_quarantine_entry(str(tmp_path), "nonexistent") is False


def test_delete_handles_orphan_file_without_sidecar(tmp_path):
    qfile = tmp_path / "20260514_120000_orphan.flac.quarantined"
    qfile.write_bytes(b"X")
    assert delete_quarantine_entry(str(tmp_path), "20260514_120000_orphan") is True
    assert not qfile.exists()


# ──────────────────────────────────────────────────────────────────────
# approve_quarantine_entry — full-context path
# ──────────────────────────────────────────────────────────────────────

def test_approve_restores_file_and_returns_context_and_trigger(tmp_path):
    quarantine = tmp_path / "ss_quarantine"
    quarantine.mkdir()
    restore = tmp_path / "restore"

    _write_entry(quarantine, "20260514_120000", "song.flac", with_context=True, trigger="integrity")

    result = approve_quarantine_entry(str(quarantine), "20260514_120000_song", str(restore))
    assert result is not None
    restored_path, context, trigger = result
    assert os.path.basename(restored_path) == "song.flac"
    assert os.path.isfile(restored_path)
    assert context["track_info"]["name"] == "Track"
    assert trigger == "integrity"
    # Sidecar removed after approve
    assert not (quarantine / "20260514_120000_song.json").exists()


def test_approve_returns_none_for_thin_sidecar_without_context(tmp_path):
    _write_entry(tmp_path, "20260514_120000", "song.flac", with_context=False)
    result = approve_quarantine_entry(str(tmp_path), "20260514_120000_song", str(tmp_path / "restore"))
    assert result is None


def test_approve_returns_none_for_missing_entry(tmp_path):
    assert approve_quarantine_entry(str(tmp_path), "nope", str(tmp_path)) is None


def test_approve_detailed_reports_distinct_failure_reasons(tmp_path, monkeypatch):
    from core.imports.quarantine import approve_quarantine_entry_detailed

    # Missing file/sidecar -> 404, not misreported as thin sidecar
    res, err, status = approve_quarantine_entry_detailed(str(tmp_path), "nope", str(tmp_path / "r"))
    assert res is None
    assert status == 404
    assert "not found" in (err or "").lower()

    # Thin sidecar -> 400 with recover-to-staging hint
    thin_dir = tmp_path / "thin"
    thin_dir.mkdir()
    _write_entry(thin_dir, "20260514_120000", "song.flac", with_context=False)
    res, err, status = approve_quarantine_entry_detailed(str(thin_dir), "20260514_120000_song", str(tmp_path / "r"))
    assert res is None
    assert status == 400
    assert "thin sidecar" in (err or "").lower()

    # Move failure -> 500 with OS error detail, not misreported as thin sidecar
    move_dir = tmp_path / "movefail"
    move_dir.mkdir()
    _write_entry(move_dir, "20260514_120001", "track.flac", with_context=True)

    def _boom(_src, _dst):
        raise PermissionError("Permission denied")

    monkeypatch.setattr("core.imports.quarantine.shutil.move", _boom)
    monkeypatch.setattr("core.imports.quarantine.time.sleep", lambda _d: None)
    res, err, status = approve_quarantine_entry_detailed(str(move_dir), "20260514_120001_track", str(tmp_path / "r"))
    assert res is None
    assert status == 500
    assert "Permission denied" in (err or "")


def test_approve_avoids_filename_collision(tmp_path):
    quarantine = tmp_path / "q"
    quarantine.mkdir()
    restore = tmp_path / "r"
    restore.mkdir()
    (restore / "song.flac").write_bytes(b"existing")
    _write_entry(quarantine, "20260514_120000", "song.flac", with_context=True)
    result = approve_quarantine_entry(str(quarantine), "20260514_120000_song", str(restore))
    assert result is not None
    restored_path = result[0]
    assert os.path.basename(restored_path) == "song_(2).flac"
    assert (restore / "song.flac").read_bytes() == b"existing"


# ──────────────────────────────────────────────────────────────────────
# recover_to_staging — fallback for thin sidecars
# ──────────────────────────────────────────────────────────────────────

def test_recover_strips_prefix_and_suffix(tmp_path):
    quarantine = tmp_path / "q"
    quarantine.mkdir()
    staging = tmp_path / "s"

    qfile, _ = _write_entry(quarantine, "20260514_120000", "song.flac")

    target = recover_to_staging(str(quarantine), str(staging), "20260514_120000_song")
    assert target is not None
    assert os.path.basename(target) == "song.flac"
    assert os.path.isfile(target)
    assert not qfile.exists()


def test_recover_uses_sidecar_original_filename_when_available(tmp_path):
    quarantine = tmp_path / "q"
    quarantine.mkdir()
    staging = tmp_path / "s"
    qfile = quarantine / "20260514_120000_munged_name.flac.quarantined"
    qfile.write_bytes(b"X")
    sidecar = quarantine / "20260514_120000_munged_name.json"
    sidecar.write_text(json.dumps({"original_filename": "Pretty Track Name.flac"}))

    target = recover_to_staging(str(quarantine), str(staging), "20260514_120000_munged_name")
    assert target is not None
    assert os.path.basename(target) == "Pretty Track Name.flac"


def test_recover_returns_none_for_missing_entry(tmp_path):
    assert recover_to_staging(str(tmp_path / "q"), str(tmp_path / "s"), "nope") is None


def test_recover_avoids_filename_collision(tmp_path):
    quarantine = tmp_path / "q"
    quarantine.mkdir()
    staging = tmp_path / "s"
    staging.mkdir()
    (staging / "song.flac").write_bytes(b"existing")
    _write_entry(quarantine, "20260514_120000", "song.flac")

    target = recover_to_staging(str(quarantine), str(staging), "20260514_120000_song")
    assert target is not None
    assert os.path.basename(target) == "song_(2).flac"


def test_recover_removes_sidecar_after_move(tmp_path):
    quarantine = tmp_path / "q"
    quarantine.mkdir()
    staging = tmp_path / "s"
    _, sidecar = _write_entry(quarantine, "20260514_120000", "song.flac")

    recover_to_staging(str(quarantine), str(staging), "20260514_120000_song")
    assert not sidecar.exists()


# ──────────────────────────────────────────────────────────────────────
# get_quarantined_source_keys — issue #652 dedup primitive
# ──────────────────────────────────────────────────────────────────────


def _write_quarantine_sidecar_with_source(quarantine_dir, entry_id, *,
                                          username=None, filename=None):
    """Helper that writes a sidecar matching the shape `move_to_quarantine`
    produces — `context.original_search_result.{username, filename}` is
    the path `get_quarantined_source_keys` pulls from."""
    sidecar = {
        "original_filename": "song.flac",
        "quarantine_reason": "boom",
        "timestamp": "2026-05-14T12:00:00",
        "trigger": "acoustid",
    }
    if username is not None or filename is not None:
        sidecar["context"] = {
            "original_search_result": {
                "username": username or "",
                "filename": filename or "",
            }
        }
    path = quarantine_dir / f"{entry_id}.json"
    path.write_text(json.dumps(sidecar))
    return path


def test_source_keys_empty_for_missing_dir(tmp_path):
    """Defensive: caller may pass a path that doesn't exist (config not
    initialised, quarantine never used). Don't crash, just return an
    empty set — Soulseek filter then keeps every candidate."""
    assert get_quarantined_source_keys(str(tmp_path / "nope")) == set()


def test_source_keys_empty_for_empty_dir(tmp_path):
    """Empty quarantine dir → empty set."""
    assert get_quarantined_source_keys(str(tmp_path)) == set()


def test_source_keys_collects_username_filename_tuples(tmp_path):
    """Sidecars with `context.original_search_result.username` and
    `.filename` round-trip into `(username, filename)` tuples — that's
    the exact shape the Soulseek candidate filter looks up against."""
    _write_quarantine_sidecar_with_source(
        tmp_path, "20260514_120000_a",
        username="badpeer", filename="path/to/bad.flac",
    )
    _write_quarantine_sidecar_with_source(
        tmp_path, "20260514_120100_b",
        username="otherpeer", filename="other.mp3",
    )

    keys = get_quarantined_source_keys(str(tmp_path))

    assert ("badpeer", "path/to/bad.flac") in keys
    assert ("otherpeer", "other.mp3") in keys
    assert len(keys) == 2


def test_source_keys_skip_legacy_sidecars_without_context(tmp_path):
    """Sidecars written pre-Feb 2026 don't have the `context` field —
    can't gate against them since the originating source is unknown.
    Must skip silently rather than crashing the dedup path."""
    _write_quarantine_sidecar_with_source(tmp_path, "legacy_id")  # no username/filename

    assert get_quarantined_source_keys(str(tmp_path)) == set()


def test_source_keys_skip_sidecars_with_empty_source_fields(tmp_path):
    """Defensive: a sidecar with an empty string for username OR filename
    can't gate anything meaningfully — dropping every result whose
    username equals '' would catch unrelated downloads. Skip those
    entries entirely."""
    _write_quarantine_sidecar_with_source(tmp_path, "empty_user", username="", filename="x.flac")
    _write_quarantine_sidecar_with_source(tmp_path, "empty_file", username="u", filename="")

    assert get_quarantined_source_keys(str(tmp_path)) == set()


def test_source_keys_skip_corrupt_sidecars(tmp_path):
    """A corrupt JSON sidecar (truncated write, encoding glitch) must
    not propagate up and break the dedup path. Filesystem read errors
    are swallowed at debug level."""
    bad = tmp_path / "corrupt.json"
    bad.write_text("{not valid json")
    _write_quarantine_sidecar_with_source(
        tmp_path, "good", username="good_peer", filename="good.flac",
    )

    keys = get_quarantined_source_keys(str(tmp_path))

    assert keys == {("good_peer", "good.flac")}


def test_source_keys_dedup_repeated_sources(tmp_path):
    """If the SAME `(username, filename)` was quarantined twice (which
    is exactly the #652 bug — but until now wasn't being prevented),
    the set collapses to one entry. The Soulseek filter still acts as
    a single-membership check, so a single set entry is enough."""
    _write_quarantine_sidecar_with_source(
        tmp_path, "first", username="peer", filename="dupe.flac",
    )
    _write_quarantine_sidecar_with_source(
        tmp_path, "second", username="peer", filename="dupe.flac",
    )

    keys = get_quarantined_source_keys(str(tmp_path))

    assert keys == {("peer", "dupe.flac")}


# ──────────────────────────────────────────────────────────────────────
# _move_with_retry — resilient move (Windows file-lock case)
# ──────────────────────────────────────────────────────────────────────

def test_move_with_retry_succeeds(tmp_path):
    from core.imports.quarantine import _move_with_retry
    src = tmp_path / "a.flac"; src.write_bytes(b"x" * 10)
    dst = tmp_path / "out" / "a.flac"
    (tmp_path / "out").mkdir()
    assert _move_with_retry(str(src), str(dst)) is True
    assert dst.exists() and not src.exists()


def test_move_with_retry_returns_false_on_missing_source(tmp_path):
    from core.imports.quarantine import _move_with_retry
    # attempts=1 keeps the test fast (no retry sleeps)
    assert _move_with_retry(str(tmp_path / "nope.flac"), str(tmp_path / "dst.flac"),
                            attempts=1, delay=0) is False


# ──────────────────────────────────────────────────────────────────────
# #876: grouping alternatives for one song — quarantine_group_key /
# find_quarantine_siblings, and the group_key field on list entries.
# ──────────────────────────────────────────────────────────────────────

def test_group_key_prefers_isrc_over_everything():
    ctx = {"track_info": {"isrc": "USRC12345678", "id": "spid", "uri": "spotify:track:x"}}
    assert quarantine_group_key("Artist", "Track", ctx) == "isrc:usrc12345678"


def test_group_key_uses_isrc_and_ignores_source_specific_ids():
    # ISRC is the universal target identity → wins.
    assert quarantine_group_key("A", "T", {"track_info": {"isrc": "USABC1234567"}}) == "isrc:usabc1234567"
    # Source-specific ids / uris are intentionally NOT used (they differ across
    # sources/batches and break cross-batch sibling matching) — with no ISRC the
    # key falls back to the normalized artist|track name, NOT the id/uri.
    assert quarantine_group_key("A", "T", {"track_info": {"id": "abc123"}}) == "nm:a|t"
    assert quarantine_group_key("A", "T", {"track_info": {"uri": "spotify:track:z"}}) == "nm:a|t"


def test_group_key_falls_back_to_normalized_name_without_context():
    # Trivial case/whitespace differences still collapse to one key.
    k1 = quarantine_group_key("Kendrick  Lamar", "DNA.")
    k2 = quarantine_group_key("kendrick lamar", "dna.")
    assert k1 == k2 == "nm:kendrick lamar|dna."


def test_group_key_none_when_nothing_identifies_target():
    assert quarantine_group_key("", "", {}) is None
    assert quarantine_group_key("", "", None) is None


def test_list_entries_carry_group_key(tmp_path):
    _write_entry(tmp_path, "20260514_120000", "a.flac",
                 context={"track_info": {"isrc": "USABC1234567"}})
    entries = list_quarantine_entries(str(tmp_path))
    assert entries[0]["group_key"] == "isrc:usabc1234567"


def test_find_siblings_returns_same_target_attempts(tmp_path):
    # Two failed source attempts at the SAME target track (same isrc) + an
    # unrelated entry. Siblings of #2 = {#1}, never the unrelated one.
    same = {"track_info": {"isrc": "USAAA0000001"}}
    other = {"track_info": {"isrc": "USZZZ9999999"}}
    q1, _ = _write_entry(tmp_path, "20260514_120000", "src1.flac", context=same)
    q2, _ = _write_entry(tmp_path, "20260514_120001", "src2.flac", context=same)
    _write_entry(tmp_path, "20260514_120002", "diff.flac", context=other)

    id1 = entry_id_from_quarantined_filename(q1.name)
    id2 = entry_id_from_quarantined_filename(q2.name)
    assert find_quarantine_siblings(str(tmp_path), id2) == [id1]


def test_find_siblings_groups_by_intended_target_not_file_tags(tmp_path):
    # Same intended target (isrc) even though the bad files differ — that's
    # the whole point: the file metadata is wrong, the target is constant.
    same = {"track_info": {"isrc": "USAAA0000001", "name": "Whatever"}}
    q1, _ = _write_entry(tmp_path, "20260514_120000", "garbage_wrong_song.flac", context=same)
    q2, _ = _write_entry(tmp_path, "20260514_120001", "another_bad_rip.flac", context=same)
    id1 = entry_id_from_quarantined_filename(q1.name)
    id2 = entry_id_from_quarantined_filename(q2.name)
    assert find_quarantine_siblings(str(tmp_path), id1) == [id2]


def test_find_siblings_empty_for_ungroupable_entry(tmp_path):
    # No id and blank expected fields -> None key -> never grouped.
    q1, _ = _write_entry(tmp_path, "20260514_120000", "orphan.flac",
                         expected_track="", expected_artist="")
    id1 = entry_id_from_quarantined_filename(q1.name)
    assert find_quarantine_siblings(str(tmp_path), id1) == []


def test_find_siblings_empty_for_missing_entry(tmp_path):
    _write_entry(tmp_path, "20260514_120000", "a.flac")
    assert find_quarantine_siblings(str(tmp_path), "does_not_exist") == []


def test_siblings_must_be_captured_before_accepted_entry_leaves_quarantine(tmp_path):
    # Regression for the approve-endpoint ordering: approving RESTORES (moves)
    # the accepted entry out of quarantine, after which an id-based sibling
    # lookup for that id can't resolve its group_key and returns []. The
    # endpoint therefore captures siblings BEFORE approving. This pins that
    # invariant: lookup-before == sibling found, lookup-after == empty.
    same = {"track_info": {"isrc": "USAAA0000001"}}
    q1, _ = _write_entry(tmp_path, "20260514_120000", "a.flac", context=same)
    q2, _ = _write_entry(tmp_path, "20260514_120001", "b.flac", context=same)
    id1 = entry_id_from_quarantined_filename(q1.name)
    id2 = entry_id_from_quarantined_filename(q2.name)

    captured = find_quarantine_siblings(str(tmp_path), id1)  # while id1 present
    assert captured == [id2]

    delete_quarantine_entry(str(tmp_path), id1)  # simulate approve restoring it

    assert find_quarantine_siblings(str(tmp_path), id1) == []  # too late now


# ──────────────────────────────────────────────────────────────────────
# §27 dd28-49 / dd28-50 — where quarantine entries land, and collisions
# ──────────────────────────────────────────────────────────────────────

def test_quarantine_dir_is_docker_resolved(tmp_path, monkeypatch):
    """dd28-49: every other consumer resolves the download path first.

    Writing entries to the *unresolved* path meant that with a Windows-style
    drive path configured under Docker they landed where approve/delete/list
    could never find them again.
    """
    import core.imports.guards as guards
    import core.imports.paths as paths

    configured = r"C:\\downloads"
    resolved = str(tmp_path / "resolved-downloads")
    os.makedirs(resolved, exist_ok=True)

    monkeypatch.setattr(
        guards, "_get_config_manager",
        lambda: type("_C", (), {"get": staticmethod(lambda *_a, **_k: configured)})(),
    )
    monkeypatch.setattr(
        paths, "docker_resolve_path",
        lambda p: resolved if p == configured else p,
    )
    monkeypatch.setattr(guards, "safe_move_file", lambda src, dst: open(dst, "wb").close())

    source = tmp_path / "candidate.flac"
    source.write_bytes(b"\x00")

    out = guards.move_to_quarantine(str(source), {}, "integrity", trigger="integrity")

    assert out.startswith(resolved), f"entry landed outside the resolved root: {out}"
    assert os.path.isdir(os.path.join(resolved, "ss_quarantine"))


def test_two_candidates_in_the_same_second_do_not_overwrite_each_other(
    tmp_path, monkeypatch,
):
    """dd28-50: the multi-candidate retry walk is exactly this shape.

    The filename is ``<second-resolution timestamp>_<stem>``, and
    ``safe_move_file`` overwrites its destination — so the second candidate
    silently destroyed the first entry AND its sidecar.
    """
    import core.imports.guards as guards
    import core.imports.paths as paths

    root = str(tmp_path / "dl")
    os.makedirs(root, exist_ok=True)
    monkeypatch.setattr(
        guards, "_get_config_manager",
        lambda: type("_C", (), {"get": staticmethod(lambda *_a, **_k: root)})(),
    )
    monkeypatch.setattr(paths, "docker_resolve_path", lambda p: p)
    monkeypatch.setattr(guards, "safe_move_file", lambda src, dst: open(dst, "wb").close())

    # Freeze the clock so both entries share a timestamp, as they do in a
    # back-to-back candidate walk.
    import datetime as _dt

    frozen = _dt.datetime(2026, 7, 28, 3, 0, 0)

    class _FrozenDateTime(_dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return frozen

    monkeypatch.setattr(guards, "datetime", _FrozenDateTime)

    first_src = tmp_path / "Song.flac"
    first_src.write_bytes(b"\x01")
    first = guards.move_to_quarantine(str(first_src), {}, "integrity")

    second_src = tmp_path / "other" / "Song.flac"
    second_src.parent.mkdir(parents=True, exist_ok=True)
    second_src.write_bytes(b"\x02")
    second = guards.move_to_quarantine(str(second_src), {}, "integrity")

    assert first != second, "the second candidate overwrote the first entry"
    assert os.path.exists(first) and os.path.exists(second)

    entries = list_quarantine_entries(os.path.join(root, "ss_quarantine"))
    assert len(entries) == 2, f"expected both candidates to survive, got {entries}"
    assert entry_id_from_quarantined_filename(first) != \
        entry_id_from_quarantined_filename(second)
