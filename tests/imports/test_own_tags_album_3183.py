"""an album no catalogue has is taken in by its files' own tags, and stays one
album on disk (#3183)"""

import os

import pytest

from core.imports import context as import_context
from core.imports import paths, routes
from core.imports.resolution import get_single_track_import_context


@pytest.fixture
def take_in(tmp_path, monkeypatch):
    """one file through the page's route, answered with the folder and name it
    would get. the tags stand in for a real file's"""
    def run(title, *, album, number=0, **sent):
        file = tmp_path / f"{title}.flac"
        file.write_bytes(b"x")
        monkeypatch.setattr(routes, "_read_staging_file_metadata", lambda path, **kw: {
            "title": title, "artist": "Some Band", "album": album, "albumartist": "Some Band",
            "track_number": number, "disc_number": 1, "duration_ms": 200_000})
        landed = []

        def post(key, context, path):
            artist = import_context.get_import_context_artist(context)
            info = import_context.build_import_album_info(
                context, force_album=bool(context.get("is_album_download")))
            if not info["is_album"]:
                info = import_context.detect_album_info_web(context, artist) or info
            final, _ = paths.build_final_path_for_track(context, artist, info, ".flac", create_dirs=False)
            landed.append((os.path.basename(os.path.dirname(final)), os.path.basename(final), context))

        runtime = routes.ImportRouteRuntime(
            get_allowed_import_roots=lambda: [str(tmp_path)],
            get_single_track_import_context=get_single_track_import_context,
            post_process_matched_download=post)
        answer = routes.process_single_import_file(runtime, {
            "full_path": str(file), "filename": file.name, "title": title, "artist": "Some Band",
            "album": album, "from_own_tags": True, **sent})
        assert answer[0] == "ok", answer
        return landed[0]
    return run


@pytest.mark.parametrize("album", ["Rare Record", "Some Band"])
def test_the_files_of_one_album_share_a_folder(take_in, album):
    # the title song and a self-titled album looked like singles
    songs = [take_in(title, album=album, number=n, album_files=3)
             for n, title in enumerate(["One", album, "Three"], 1)]
    assert len({folder for folder, _, _ in songs}) == 1
    assert songs[0][0].endswith(album)
    assert [name[:2] for _, name, _ in songs] == ["01", "02", "03"]
    assert songs[0][2]["album"]["total_tracks"] == 3


def test_a_file_without_a_number_gets_the_one_the_page_shows(take_in):
    assert take_in("Four", album="Rare Record", track_number=4, album_files=5)[1].startswith("04")


@pytest.mark.parametrize("sent", [{}, {"album_files": 1}, {"album_files": True}, {"album_files": "3"},
                                  {"album_files": -2}, {"album_files": 10**9}, {"album_files": None}])
def test_one_file_alone_is_filed_like_before(take_in, sent):
    folder, _, context = take_in("Rare Record", album="Rare Record", number=1, **sent)
    assert context["is_album_download"] is False and context["album"]["total_tracks"] == 1
    # with an album tag that isn't the song itself it still goes to that album
    assert take_in("One", album="Rare Record", number=1, **sent)[0].endswith("Rare Record")


@pytest.mark.parametrize("album", ["", "Unknown Album"])
def test_files_without_an_album_never_become_one(take_in, album):
    assert take_in("One", album=album, number=1, album_files=4)[2]["is_album_download"] is False
