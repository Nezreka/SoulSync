"""$media on a reorganize: the track's edition's formats (else the default edition's), a hand-set
value on top; the file's MEDIA tag answers only for a release that records none."""

from __future__ import annotations

import json
import os

import pytest

from core.library2 import reorganize_plan
from tests.library2.test_reorganize_plan import _Cfg, _plan, _recorder, _seed

MEDIA = "$albumartist/$album/$media $disc/$track - $title"
PLAIN = "$albumartist/$album/$track - $title"
SIDES = (("Side A", 1, 1), ("Side B", 1, 2))
TWO_DISCS = [{"format": "CD", "disc": 1}, {"format": "Digital Media", "disc": 2}]
CD_CD = [{"format": "CD", "disc": 1}, {"format": "CD", "disc": 2}]


def _edition(conn, album_id, media, *, default=True, mbid=None):
    cur = conn.execute(
        "INSERT INTO lib2_release_editions(release_group_id, is_default, media, disc_count, track_count,"
        " musicbrainz_id) VALUES(?,?,?,2,2,?)",
        (album_id, 1 if default else 0, json.dumps(media), mbid))
    conn.commit()
    return cur.lastrowid


def _bind(conn, edition_id, track_ids):
    for track_id in track_ids:
        title, number, disc = conn.execute(
            "SELECT title, track_number, disc_number FROM lib2_tracks WHERE id=?", (track_id,)).fetchone()
        recording = conn.execute("INSERT INTO lib2_recordings(title) VALUES(?)", (title,)).lastrowid
        conn.execute("INSERT INTO lib2_release_tracks(release_edition_id, recording_id, track_id, disc_number,"
                     " track_number) VALUES(?,?,?,?,?)", (edition_id, recording, track_id, disc, number))
    conn.commit()


def _bound_album(conn, media, tracks=SIDES):
    _, album_id, track_ids = _seed(conn, tracks=tracks)
    edition = _edition(conn, album_id, media)
    _bind(conn, edition, track_ids)
    return album_id, edition


def _stored_media(conn, album_id):
    return json.loads(conn.execute(
        "SELECT media FROM lib2_release_editions WHERE release_group_id=? AND is_default=1",
        (album_id,)).fetchone()[0])


def _use_template(monkeypatch, tmp_path, template):
    from core.imports import paths

    monkeypatch.setattr(paths, "_get_config_manager", lambda: _Cfg({
        "file_organization.templates": {"album_path": template},
        "file_organization.enabled": True,
        "soulseek.transfer_path": str(tmp_path),
    }))
    return paths.build_final_path_for_track


@pytest.fixture
def reorganized(imported_conn, monkeypatch, tmp_path):
    def new_paths(album_id, template=MEDIA, resolve=lambda p: p):
        plan = _plan(imported_conn, album_id, _use_template(monkeypatch, tmp_path, template),
                     transfer_dir=str(tmp_path), resolve_file_path_fn=resolve)
        assert plan["status"] == "planned", plan
        return [os.path.relpath(t["new_path_abs"], str(tmp_path)).replace(os.sep, "/")
                for t in plan["tracks"]]

    return new_paths


def _flac_per_track(tmp_path, tags):
    from tests.test_album_consistency_adopt import _make_flac

    def resolve(db_path):
        on_disk = tmp_path / "src" / os.path.basename(db_path)
        if not on_disk.exists():
            on_disk.parent.mkdir(exist_ok=True)
            _make_flac(on_disk, tags)
        return str(on_disk)

    return resolve


def _count_tag_reads(monkeypatch):
    opened, real = [], reorganize_plan._tagged_media
    monkeypatch.setattr(reorganize_plan, "_tagged_media", lambda path: opened.append(path) or real(path))
    return opened


def test_reorganize_names_the_disc_folder_after_the_bound_editions_media(imported_conn, reorganized):
    _, album_id, track_ids = _seed(imported_conn, tracks=SIDES)
    _edition(imported_conn, album_id, ["CD", "CD"])
    _bind(imported_conn, _edition(imported_conn, album_id, ["Digital Media"] * 2, default=False), track_ids)

    assert reorganized(album_id) == [
        "Drake/Views/Digital Media 01/01 - Side A.flac", "Drake/Views/Digital Media 02/01 - Side B.flac"]


def test_reorganize_uses_the_default_edition_for_a_track_bound_to_none(imported_conn, reorganized):
    # both editions place the tracks at the same slots, so neither is the track's own
    _, album_id, track_ids = _seed(imported_conn, tracks=SIDES)
    _bind(imported_conn, _edition(imported_conn, album_id, ["CD", "Vinyl"]), track_ids)
    _bind(imported_conn, _edition(imported_conn, album_id, ["Digital Media"] * 2, default=False), track_ids)

    assert reorganized(album_id) == [
        "Drake/Views/CD 01/01 - Side A.flac", "Drake/Views/Vinyl 02/01 - Side B.flac"]


def test_reorganize_renders_a_hand_set_media_over_the_editions(imported_conn, reorganized):
    from core.library2.metadata_overrides import set_field_override

    album_id, edition = _bound_album(imported_conn, ["CD", "CD"])
    set_field_override(imported_conn, entity_type="release_edition", entity_id=edition,
                       field_name="media", value=["CD", "Blu-ray"])
    imported_conn.commit()

    assert reorganized(album_id) == [
        "Drake/Views/CD 01/01 - Side A.flac", "Drake/Views/Blu-ray 02/01 - Side B.flac"]


@pytest.mark.parametrize(("template", "tracks", "media", "tag", "expected", "reads"), [
    (MEDIA, SIDES, [], "Cassette",
     ["Drake/Views/Cassette 01/01 - Side A.flac", "Drake/Views/Cassette 02/01 - Side B.flac"], 2),
    (MEDIA, SIDES, ["CD", "CD"], "Cassette",
     ["Drake/Views/CD 01/01 - Side A.flac", "Drake/Views/CD 02/01 - Side B.flac"], 0),
    (MEDIA, (("Side C", 1, 3),), [{"format": "CD", "disc": 3}], None, ["Drake/Views/01 - Side C.flac"], 0),
    # without $media an import files by the #981 rule, so the stored medium count must not move Disc 3/
    (PLAIN, (("Side C", 1, 3),), [{"format": "CD", "disc": 3}], None,
     ["Drake/Views/Disc 3/01 - Side C.flac"], 0),
    (MEDIA, (("Side A", 1, 1),), [{"format": "CD", "disc": 1}, {"format": "Vinyl", "disc": 2}], None,
     ["Drake/Views/CD 01/01 - Side A.flac"], 0),
], ids=["tag_when_the_edition_has_none", "edition_over_the_tag", "one_medium_numbered_3_is_single_disc",
        "no_media_template_keeps_disc_3", "two_media_for_a_disc_1_track"])
def test_reorganize_disc_folder_comes_from_the_edition_else_the_tag(
        imported_conn, reorganized, monkeypatch, tmp_path, template, tracks, media, tag, expected, reads):
    album_id, _ = _bound_album(imported_conn, media, tracks)
    opened = _count_tag_reads(monkeypatch)
    resolve = _flac_per_track(tmp_path, {"MEDIA": tag}) if tag else (lambda p: p)

    assert reorganized(album_id, template, resolve) == expected
    assert len(opened) == reads


def test_reorganize_without_media_in_the_template_is_unchanged(
        imported_conn, reorganized, monkeypatch, tmp_path):
    album_id, edition = _bound_album(imported_conn, [])
    before = reorganized(album_id, PLAIN)
    imported_conn.execute("UPDATE lib2_release_editions SET media=? WHERE id=?",
                          (json.dumps(["Digital Media", "Vinyl"]), edition))
    imported_conn.commit()
    opened = _count_tag_reads(monkeypatch)

    assert reorganized(album_id, PLAIN, _flac_per_track(tmp_path, {"MEDIA": "Cassette"})) == before == [
        "Drake/Views/Disc 1/01 - Side A.flac", "Drake/Views/Disc 2/01 - Side B.flac"]
    assert opened == []


def test_reorganize_puts_the_whole_media_list_on_the_album_context(imported_conn, monkeypatch, tmp_path):
    album_id, _ = _bound_album(imported_conn, ["CD", ""])
    _use_template(monkeypatch, tmp_path, MEDIA)
    build, seen = _recorder()

    _plan(imported_conn, album_id, build)

    albums = [s["context"]["spotify_album"] for s in seen]
    assert [(a["media"], a["media_tag"]) for a in albums] == [(["CD", ""], "")] * 2


def test_reorganize_context_without_media_carries_an_empty_list():
    from core.library_reorganize import _build_post_process_context

    album = _build_post_process_context(
        {"id": "AL1", "name": "Views", "release_date": "2016-01-01", "total_tracks": 1},
        {"name": "One Dance", "track_number": 1, "disc_number": 1}, "Drake", "Views", 1)["spotify_album"]

    assert (album["media"], album["media_tag"]) == ([], "")


@pytest.fixture
def autolink_db(monkeypatch, legacy_db, imported_conn):
    from core.library2 import autolink

    monkeypatch.setattr(autolink, "_warm_new_artwork", lambda *_args, **_kwargs: None)
    monkeypatch.setattr("database.music_database.get_database", lambda: legacy_db)
    return imported_conn


def _download(**extra):
    return {
        "_final_processed_path": "/music/Drake/Views/01 Keep the Family Close.flac",
        "username": "usenet",
        "track_info": {
            "name": "Keep the Family Close", "artists": [{"name": "Drake"}], "track_number": 1,
            "album": {"name": "Views", "id": "sp-views", "total_tracks": 20, "album_type": "album"},
            "provider": "spotify", "id": "sp-track-ktfc",
        },
        **extra,
    }


@pytest.mark.parametrize("again", [{}, {"_release_media": []}], ids=["absent", "empty"])
def test_an_import_stores_the_release_media_and_one_without_keeps_it(autolink_db, again):
    from core.library2 import autolink

    file_id = autolink.link_download_into_library_v2(_download(_release_media=["CD", "Digital Media"]))
    assert file_id is not None
    album_id = autolink_db.execute(
        "SELECT t.album_id FROM lib2_track_files f JOIN lib2_tracks t ON t.id=f.track_id WHERE f.id=?",
        (file_id,)).fetchone()[0]
    assert _stored_media(autolink_db, album_id) == TWO_DISCS

    assert autolink.link_download_into_library_v2(_download(**again)) == file_id
    assert _stored_media(autolink_db, album_id) == TWO_DISCS


def test_pinning_a_musicbrainz_release_stores_its_media(tmp_path, monkeypatch):
    from contextlib import closing

    from core.library2 import edition_retag
    from tests.library2.test_edition_retag import _build, mb_payload

    lib = _build(tmp_path, monkeypatch)
    payload = mb_payload()
    payload["media"][1]["format"] = "Digital Media"
    release = edition_retag.release_from_musicbrainz(payload)
    assert release["facts"]["media"] == TWO_DISCS

    result = edition_retag.plan(lib.db, 1, config=lib.config, fetch=lambda s, r: release)
    edition_retag.bind_edition(lib.db, 1, result)

    with closing(lib.db._get_connection()) as conn:
        stored = conn.execute("SELECT media FROM lib2_release_editions WHERE id=1").fetchone()[0]
    assert json.loads(stored) == TWO_DISCS


def test_a_musicbrainz_release_without_media_carries_none():
    from core.library2 import edition_retag

    assert edition_retag.release_from_musicbrainz({"id": "mb-bare", "title": "Views"})["facts"]["media"] == []


def test_a_replaced_release_resets_the_media(imported_conn):
    from core.library2.editions import sync_default_edition

    conn = imported_conn
    _, album_id, _ = _seed(conn, tracks=SIDES)
    conn.execute("UPDATE lib2_albums SET musicbrainz_id='mb-a' WHERE id=?", (album_id,))
    sync_default_edition(conn.cursor(), album_id)
    conn.execute("UPDATE lib2_release_editions SET media=? WHERE release_group_id=?",
                 (json.dumps(TWO_DISCS), album_id))

    # another provider's id added to the same release keeps it
    conn.execute("UPDATE lib2_albums SET spotify_id='sp-views' WHERE id=?", (album_id,))
    assert sync_default_edition(conn.cursor(), album_id)
    assert _stored_media(conn, album_id) == TWO_DISCS

    conn.execute("UPDATE lib2_albums SET musicbrainz_id='mb-b' WHERE id=?", (album_id,))
    assert sync_default_edition(conn.cursor(), album_id)
    assert _stored_media(conn, album_id) == []


# tagging finds its release by name and cache, not by the album's pin: only the pinned release may write
@pytest.mark.parametrize(("stored", "tagged", "release_id", "after"), [
    (CD_CD, ["CD"], "mb-1cd", CD_CD),
    ([{"format": "CD", "disc": 1}], ["CD", "Digital Media"], "mb-2cd", TWO_DISCS),
    ([], ["CD", "Digital Media"], None, []),
    ([{"format": "CD", "disc": 1}], ["CD", "Digital Media"], None, [{"format": "CD", "disc": 1}]),
], ids=["another_release_keeps", "the_pinned_release_writes", "no_release_id_keeps_empty",
        "no_release_id_keeps_stored"])
def test_only_the_pinned_release_writes_a_pinned_editions_media(
        imported_conn, stored, tagged, release_id, after):
    from core.library2 import autolink

    _, album_id, _ = _seed(imported_conn, tracks=SIDES)
    _edition(imported_conn, album_id, stored, mbid="mb-2cd")
    ctx = {"_release_media": tagged}
    if release_id:
        ctx["_embedded_id_tags"] = {"MUSICBRAINZ_RELEASE_ID": release_id}
    autolink._record_release_media(imported_conn, album_id, ctx)
    imported_conn.commit()

    assert _stored_media(imported_conn, album_id) == after


def test_reorganize_renders_the_media_an_import_stored(imported_conn, reorganized):
    from core.library2 import autolink

    album_id, _ = _bound_album(imported_conn, [])
    autolink._record_release_media(imported_conn, album_id, {"_release_media": ["CD", "Digital Media"]})
    imported_conn.commit()

    assert reorganized(album_id) == [
        "Drake/Views/CD 01/01 - Side A.flac", "Drake/Views/Digital Media 02/01 - Side B.flac"]


def test_edition_media_stores_only_the_real_media():
    from core.library2.edition_retag import edition_media

    assert edition_media([None, None, "CD"]) == [{"format": "CD", "disc": 3}]
    assert edition_media(["CD", None, ""]) == [{"format": "CD", "disc": 1}, {"format": "", "disc": 3}]
    assert edition_media([]) == [] and edition_media(None) == []


@pytest.mark.parametrize("positions,by_disc,count", [
    ((3,), [None, None, "CD"], 1),
    ((1, 3), ["CD", None, "CD"], 2),
    ((1, 2), ["CD", "CD"], 2),
])
def test_a_skipped_disc_round_trips_as_none_and_is_not_counted(positions, by_disc, count):
    from core.imports.paths import medium_count
    from core.library2.edition_retag import edition_media
    from core.metadata.musicbrainz_tags import media_by_disc

    release = {"media": [{"position": p, "format": "CD"} for p in positions]}
    formats = media_by_disc(release)
    assert formats == by_disc
    stored = json.loads(json.dumps(edition_media(formats)))
    assert stored == [{"format": "CD", "disc": p} for p in positions]
    assert reorganize_plan._media_by_disc(stored) == by_disc
    assert medium_count(reorganize_plan._media_by_disc(stored)) == count
