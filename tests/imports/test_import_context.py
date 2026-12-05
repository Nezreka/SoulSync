import pytest

from core.imports.context import (
    build_import_album_info,
    detect_album_info_web,
    get_import_clean_album,
    get_import_clean_artist,
    get_import_clean_title,
    get_import_has_clean_metadata,
    get_import_has_full_metadata,
    get_import_source,
    get_import_source_ids,
    get_library_source_id_columns,
    get_source_tag_names,
    normalize_import_context,
)


def test_normalize_import_context_promotes_neutral_fields_without_legacy_aliases():
    context = {
        "source": "deezer",
        "spotify_artist": {"name": "Artist One", "id": "artist-1"},
        "spotify_album": {
            "name": "Album One",
            "id": "album-1",
            "release_date": "2024-01-01",
            "total_tracks": 12,
            "album_type": "album",
            "image_url": "https://img.example/album.jpg",
        },
        "track_info": {
            "name": "Song One",
            "id": "track-1",
            "track_number": 3,
            "disc_number": 2,
            "artists": [{"name": "Artist One"}],
        },
        "original_search_result": {
            "spotify_clean_title": "Song One",
            "spotify_clean_album": "Album One",
            "spotify_clean_artist": "Artist One",
        },
        "has_clean_spotify_data": True,
        "has_full_spotify_metadata": False,
    }

    normalized = normalize_import_context(context)

    assert normalized["artist"]["name"] == "Artist One"
    assert normalized["album"]["name"] == "Album One"
    assert "spotify_artist" not in normalized
    assert "spotify_album" not in normalized
    assert normalized["original_search_result"]["clean_title"] == "Song One"
    assert normalized["original_search_result"]["clean_album"] == "Album One"
    assert normalized["original_search_result"]["clean_artist"] == "Artist One"
    assert "spotify_clean_title" not in normalized["original_search_result"]
    assert "spotify_clean_album" not in normalized["original_search_result"]
    assert "spotify_clean_artist" not in normalized["original_search_result"]
    assert get_import_clean_title(normalized) == "Song One"
    assert get_import_clean_album(normalized) == "Album One"
    assert get_import_clean_artist(normalized) == "Artist One"
    assert get_import_source(normalized) == "deezer"
    assert get_import_has_clean_metadata(normalized) is True
    assert get_import_has_full_metadata(normalized) is False


def test_normalize_import_context_promotes_legacy_source_alias():
    context = {
        "_source": "spotify",
        "artist": {"name": "Artist One", "id": "artist-1"},
        "album": {"name": "Album One", "id": "album-1"},
        "track_info": {"name": "Song One", "id": "track-1"},
        "original_search_result": {"title": "Song One"},
    }

    normalized = normalize_import_context(context)

    assert normalized["source"] == "spotify"
    assert "_source" not in normalized
    assert get_import_source(normalized) == "spotify"


def test_normalize_import_context_promotes_search_result_when_original_search_missing():
    context = {
        "source": "spotify",
        "track_info": {"name": "Song One", "id": "track-1"},
        "search_result": {
            "title": "Song One",
            "album": "Album One",
            "artist": "Artist One",
            "spotify_clean_title": "Song One",
            "spotify_clean_album": "Album One",
            "spotify_clean_artist": "Artist One",
        },
    }

    normalized = normalize_import_context(context)

    assert normalized["original_search_result"]["clean_title"] == "Song One"
    assert normalized["original_search_result"]["clean_album"] == "Album One"
    assert normalized["original_search_result"]["clean_artist"] == "Artist One"
    assert "spotify_clean_title" not in normalized["original_search_result"]
    assert "spotify_clean_album" not in normalized["original_search_result"]
    assert "spotify_clean_artist" not in normalized["original_search_result"]
    assert get_import_clean_title(normalized) == "Song One"
    assert get_import_clean_album(normalized) == "Album One"
    assert get_import_clean_artist(normalized) == "Artist One"


def test_neutral_import_context_helpers_work_without_legacy_aliases():
    context = {
        "source": "deezer",
        "artist": {"name": "Artist One", "id": "artist-1"},
        "album": {
            "name": "Album One",
            "id": "album-1",
            "release_date": "2024-01-01",
            "total_tracks": 12,
            "album_type": "album",
            "image_url": "https://img.example/album.jpg",
        },
        "track_info": {
            "name": "Song One",
            "id": "track-1",
            "track_number": 3,
            "disc_number": 2,
            "artists": [{"name": "Artist One"}],
        },
        "original_search_result": {
            "title": "Song One",
            "artist": "Artist One",
            "album": "Album One",
            "clean_title": "Song One",
            "clean_album": "Album One",
            "clean_artist": "Artist One",
        },
        "has_clean_metadata": True,
        "has_full_metadata": True,
    }

    assert get_import_clean_title(context) == "Song One"
    assert get_import_clean_album(context) == "Album One"
    assert get_import_clean_artist(context) == "Artist One"
    assert get_import_source(context) == "deezer"

    normalized = normalize_import_context(context)
    assert normalized["artist"]["name"] == "Artist One"
    assert normalized["album"]["name"] == "Album One"
    assert normalized["original_search_result"]["clean_title"] == "Song One"
    assert "spotify_artist" not in normalized
    assert "spotify_album" not in normalized
    assert get_import_has_clean_metadata(normalized) is True
    assert get_import_has_full_metadata(normalized) is True


@pytest.mark.parametrize(
    "source,expected_tags,expected_columns",
    [
        (
            "spotify",
            {"track": "SPOTIFY_TRACK_ID", "artist": "SPOTIFY_ARTIST_ID", "album": "SPOTIFY_ALBUM_ID"},
            {"artist": "spotify_artist_id", "album": "spotify_album_id", "track": "spotify_track_id"},
        ),
        (
            "itunes",
            {"track": "ITUNES_TRACK_ID", "artist": "ITUNES_ARTIST_ID", "album": "ITUNES_ALBUM_ID"},
            {"artist": "itunes_artist_id", "album": "itunes_album_id", "track": "itunes_track_id"},
        ),
        (
            "deezer",
            {"track": "DEEZER_TRACK_ID", "artist": "DEEZER_ARTIST_ID", "album": None},
            {"artist": "deezer_id", "album": "deezer_id", "track": "deezer_id"},
        ),
        (
            "hydrabase",
            {"track": None, "artist": None, "album": None},
            {"artist": "soul_id", "album": "soul_id", "track": "soul_id", "track_album": "album_soul_id"},
        ),
        (
            "discogs",
            {"track": None, "artist": None, "album": None},
            {"artist": "discogs_id", "album": "discogs_id", "track": None},
        ),
    ],
)
def test_source_tag_and_library_column_mappings(source, expected_tags, expected_columns):
    assert get_source_tag_names(source) == expected_tags
    assert get_library_source_id_columns(source) == expected_columns


def test_get_import_source_ids_prefers_nested_source_specific_ids():
    context = normalize_import_context(
        {
            "source": "deezer",
            "artist": {"deezer_id": "deezer-artist-1"},
            "album": {"deezer_id": "deezer-album-1"},
            "track_info": {"deezer_id": "deezer-track-1"},
            "original_search_result": {"source_artist_id": "deezer-artist-1"},
        }
    )

    assert get_import_source_ids(context) == {
        "track_id": "deezer-track-1",
        "artist_id": "deezer-artist-1",
        "album_id": "deezer-album-1",
    }


def test_get_import_source_ids_prefers_spotify_ids_over_numeric_fallbacks():
    context = normalize_import_context(
        {
            "source": "spotify",
            "artist": {
                "id": "396753",
                "spotify_artist_id": "sp-artist-1",
                "deezer_id": "396753",
            },
            "album": {
                "id": "284076172",
                "spotify_album_id": "sp-album-1",
                "deezer_id": "284076172",
            },
            "track_info": {
                "id": "1607091752",
                "spotify_track_id": "sp-track-1",
                "deezer_id": "1607091752",
            },
        }
    )

    assert get_import_source_ids(context) == {
        "track_id": "sp-track-1",
        "artist_id": "sp-artist-1",
        "album_id": "sp-album-1",
    }


def test_build_import_album_info_uses_normalized_album_context():
    context = normalize_import_context(
        {
            "source": "deezer",
            "artist": {"name": "Artist One"},
            "album": {
                "name": "Album One",
                "image_url": "https://img.example/album.jpg",
                "release_date": "2024-05-01",
                "total_tracks": 8,
                "album_type": "album",
            },
            "track_info": {
                "name": "Song One",
            "track_number": 4,
            "disc_number": 2,
            "duration_ms": 240000,
            "artists": [{"name": "Artist One"}],
        },
        "original_search_result": {
            "title": "Song One",
            "album": "Album One",
            "clean_title": "Song One",
            "clean_album": "Album One",
            "clean_artist": "Artist One",
        },
    }
    )

    album_info = build_import_album_info(context)

    assert album_info["is_album"] is True
    assert album_info["album_name"] == "Album One"
    assert album_info["track_number"] == 4
    assert album_info["disc_number"] == 2
    assert album_info["clean_track_name"] == "Song One"
    assert album_info["album_image_url"] == "https://img.example/album.jpg"
    assert album_info["source"] == "deezer"


@pytest.mark.parametrize(
    "album_name,track_name,artist_name",
    [
        ("Song One", "Song One", "Artist One"),
        ("Artist One", "Different Song", "Artist One"),
    ],
)
def test_detect_album_info_web_returns_none_for_ambiguous_album_names(album_name, track_name, artist_name):
    context = normalize_import_context(
        {
            "source": "deezer",
            "artist": {"name": artist_name},
            "album": {"name": album_name, "total_tracks": 12, "album_type": "album"},
            "track_info": {"name": track_name, "track_number": 4, "disc_number": 1},
            "original_search_result": {
                "title": track_name,
                "clean_title": track_name,
                "clean_album": album_name,
                "clean_artist": artist_name,
            },
        }
    )

    assert detect_album_info_web(context) is None


def test_detect_album_info_web_forces_album_when_track_and_artist_differ():
    context = normalize_import_context(
        {
            "source": "deezer",
            "artist": {"name": "Artist One"},
            "album": {
                "name": "Album One",
                "image_url": "https://img.example/album.jpg",
                "release_date": "2024-05-01",
                "total_tracks": 1,
                "album_type": "album",
            },
            "track_info": {
                "name": "Song One",
                "track_number": 4,
                "disc_number": 2,
                "duration_ms": 240000,
                "artists": [{"name": "Artist One"}],
            },
            "original_search_result": {
                "title": "Song One",
                "album": "Album One",
                "clean_title": "Song One",
                "clean_album": "Album One",
                "clean_artist": "Artist One",
            },
        }
    )

    album_info = detect_album_info_web(context)

    assert album_info is not None
    assert album_info["is_album"] is True
    assert album_info["confidence"] == 0.5
    assert album_info["album_name"] == "Album One"
    assert album_info["track_number"] == 4
    assert album_info["disc_number"] == 2


def test_get_import_source_reads_underscore_source_from_nested_dicts():
    """Netti93 multi-artist fix: many track payloads carry '_source' (the
    discography/wishlist dicts) or 'source' only inside track_info (search
    results). get_import_source must resolve all of them — previously only
    the context-level keys worked, so direct downloads resolved '' and
    source-specific metadata logic never ran."""
    from core.imports.context import get_import_source

    assert get_import_source({"track_info": {"source": "deezer"}}) == "deezer"
    assert get_import_source({"track_info": {"_source": "deezer"}}) == "deezer"
    assert get_import_source({"original_search_result": {"_source": "itunes"}}) == "itunes"
    assert get_import_source({"_source": "tidal"}) == "tidal"
    # context-level 'source' still wins over nested
    assert get_import_source({"source": "spotify", "track_info": {"_source": "deezer"}}) == "spotify"
    assert get_import_source({}) == ""


# --- cover art from a Library-v2 wishlist payload ---------------------------
# `album.images[0]` is SoulSync's own RELATIVE artwork URL for a Library-v2 row,
# because the browser should prefer the locally cached cover. This process
# cannot resolve a relative URL, so cover.jpg and embedded tag art have to skip
# to the first absolute entry instead of indexing the list.

def test_cover_art_skips_the_relative_local_artwork_url():
    from core.imports.resolution import _fetchable_album_image_url

    assert _fetchable_album_image_url([
        {"url": "/api/library/v2/artwork/album/4158"},
        {"url": "https://i.scdn.co/image/cover"},
    ]) == "https://i.scdn.co/image/cover"


def test_cover_art_is_empty_when_only_the_local_endpoint_is_offered():
    """Better nothing than a URL urlopen will raise `unknown url type` on."""
    from core.imports.resolution import _fetchable_album_image_url

    assert _fetchable_album_image_url([{"url": "/api/library/v2/artwork/album/9"}]) == ""


def test_cover_art_still_takes_a_plain_cdn_list_unchanged():
    """Non-Library-v2 payloads are untouched: the first entry is still used."""
    from core.imports.resolution import _fetchable_album_image_url

    assert _fetchable_album_image_url([
        {"url": "https://i.scdn.co/image/big"},
        {"url": "https://i.scdn.co/image/small"},
    ]) == "https://i.scdn.co/image/big"


def test_cover_art_tolerates_junk_entries():
    from core.imports.resolution import _fetchable_album_image_url

    assert _fetchable_album_image_url(None) == ""
    assert _fetchable_album_image_url([None, {}, {"url": ""}]) == ""


# A selected release arrives with one album context and, per track, a search
# result that still names that track's own single or original album.
# ``_is_explicit_album_download`` is the flag the download pipeline sets when
# the user picked the release (core/downloads/candidates.py).


def _selected_release_track(release_name, search_album, title, number, artist, album_type, total_tracks, source="deezer"):
    return {
        "source": source,
        "is_album_download": True,
        "artist": {"name": artist},
        "album": {
            "name": release_name,
            "album_type": album_type,
            "total_tracks": total_tracks,
        },
        "track_info": {
            "name": title,
            "track_number": number,
            "artists": [{"name": artist}],
            "_is_explicit_album_download": True,
        },
        "original_search_result": {
            "title": title,
            "artist": artist,
            "album": search_album,
            "clean_album": search_album,
            "clean_title": title,
            "track_number": number,
        },
    }


def test_selected_release_tracks_keep_one_album_name_and_their_positions():
    """Two tracks of one EP, each search result naming its own single, stay
    on the EP. A compilation does the same when the track artists differ."""
    first, second = (
        _selected_release_track("Mirror", "Mirror - Single", "Glass", 2, "Makeup and Vanity Set", "ep", 4),
        _selected_release_track("Mirror", "Vanity - Single", "Chrome", 4, "Makeup and Vanity Set", "ep", 4),
    )

    first_info = build_import_album_info(first)
    second_info = build_import_album_info(second)

    assert first_info["album_name"] == "Mirror"
    assert second_info["album_name"] == "Mirror"
    assert first_info["track_number"] == 2
    assert second_info["track_number"] == 4

    comp_a = _selected_release_track("Chronicle", "Cosmo's Factory", "Travelin' Band", 3, "Creedence Clearwater Revival", "compilation", 20)
    comp_b = _selected_release_track("Chronicle", "Green River", "Bad Moon Rising", 7, "John Fogerty", "compilation", 20)
    assert build_import_album_info(comp_a)["album_name"] == "Chronicle"
    assert build_import_album_info(comp_b)["album_name"] == "Chronicle"
    assert build_import_album_info(comp_a)["track_number"] == 3
    assert build_import_album_info(comp_b)["track_number"] == 7


def test_single_and_placeholder_release_keep_the_search_album():
    """A standalone single, and a release context that only holds the
    placeholder, still take a usable album off the search result."""
    single = _selected_release_track("Context Single", "Usable Single", "Only Song", 1, "Artist One", "single", 1)
    assert build_import_album_info(single)["album_name"] == "Usable Single"

    placeholder = _selected_release_track("Unknown Album", "Usable Album", "Song", 1, "Artist One", "ep", 4)
    assert build_import_album_info(placeholder)["album_name"] == "Usable Album"


def test_spotify_ep_labeled_single_keeps_the_selected_release():
    """Spotify has no EP label, so a multi-track EP arrives as
    album_type 'single'. Both tracks stay on the release the user
    selected instead of splitting onto each search result's single."""
    first, second = (
        _selected_release_track(
            "Mirror", "Mirror - Single", "Glass", 2,
            "Makeup and Vanity Set", "single", 5, source="spotify",
        ),
        _selected_release_track(
            "Mirror", "Vanity - Single", "Chrome", 4,
            "Makeup and Vanity Set", "single", 5, source="spotify",
        ),
    )

    first_info = build_import_album_info(first)
    second_info = build_import_album_info(second)

    assert first_info["album_name"] == "Mirror"
    assert second_info["album_name"] == "Mirror"
    assert first_info["track_number"] == 2
    assert second_info["track_number"] == 4
