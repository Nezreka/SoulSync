"""lidarr-style naming: what a colon and the other forbidden characters
become, and the album artist with its article moved to the end
("Beatles, The") plus that name's letter.

all of it is opt-in. off, every name comes out byte for byte as before. on,
a library lidarr filed is named the way lidarr names it, and a download and a
reorganize of the same tagged file land in the same folder: both are checked
from tags read off a real flac, the way a library scan reads them.
"""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

import core.imports.paths as import_paths
import core.library_reorganize as lr
from core.imports.paths import (
    apply_path_template,
    artist_folder_names,
    artist_letter,
    build_final_path_for_track,
    colon_replacement_mode,
    get_file_path_from_template_raw,
    illegal_character_replacement_mode,
    lidarr_clean_value,
    sanitize_context_values,
    sanitize_filename,
    title_the,
)
from core.library.file_tags import read_embedded_tags
from core.library2.reorganize_plan import _as_provider_album
from core.text.colons import lidarr_smart_colons
from core.text.diacritics import DIACRITICS, title_first_character
from tests.source_i18n import react

_ROOT = Path(__file__).resolve().parents[2]

LIDARR = "$albumartisttheletter/$albumartistthe/$album ($year)/$albumartist - $album - $track - $title"
# the same layout with the variables that existed before
LEGACY = "$albumartistletter/$albumartist/$album ($year)/$albumartist - $album - $track - $title"
COLON = "file_organization.colon_replacement"
SYMBOLS = "file_organization.illegal_character_replacement"
LOOKALIKES = "file_organization.unicode_substitution"


class _Config:
    def __init__(self, values):
        self.values = values

    def get(self, key, default=None):
        return self.values.get(key, default)

    def get_active_media_server(self):
        return "primary"


@pytest.fixture()
def cfg(monkeypatch, tmp_path):
    config = _Config({
        "soulseek.transfer_path": str(tmp_path),
        "file_organization.enabled": True,
        "file_organization.templates": {"album_path": LIDARR},
        "file_organization.collab_artist_mode": "first",
        "file_organization.disc_label": "Disc",
    })
    monkeypatch.setattr(import_paths, "_get_config_manager", lambda: config)
    monkeypatch.setattr(import_paths, "_get_album_tracks_for_source", lambda *a: None)
    monkeypatch.setattr(lr, "_preserve_casing_enabled", lambda: True)
    monkeypatch.setattr(lr, "_feat_in_title_enabled", lambda: False)
    return config


def _lidarr(cfg, colon="smart"):
    cfg.values[COLON] = colon
    cfg.values[SYMBOLS] = "lidarr"


# ── off: byte for byte as before ────────────────────────────────────────────

@pytest.mark.parametrize("raw, want", [
    ("AC/DC", "AC_DC"),
    ("DAMN.", "DAMN"),
    ("The Notorious B.I.G.", "The Notorious B.I.G"),
    ("Live: Are You Ready?", "Live_ Are You Ready_"),
    ("Live: 12:30", "Live_ 12_30"),
    ("Re**Mix", "Re__Mix"),
    ("Wait... What", "Wait... What"),
    ("Who Made Who?", "Who Made Who_"),
    ('Say "Hi" <x> | y', "Say _Hi_ _x_ _ y"),
    ("Édith Piaf", "Édith Piaf"),
    ("311", "311"),
])
def test_off_sanitize_filename_is_unchanged(cfg, raw, want):
    assert sanitize_filename(raw) == want


def test_off_context_values_are_unchanged(cfg):
    context = {"artist": "AC/DC", "album": "Live: Are You Ready?", "title": "T.N.T.",
               "year": "1992", "track_number": 7, "empty": "", "none": None}
    assert sanitize_context_values(context) == {
        "artist": "AC_DC", "album": "Live_ Are You Ready_", "title": "T.N.T",
        "year": "1992", "track_number": 7, "empty": "", "none": None}


def _download(artist, album, year, title, track=1, disc=1, total_discs=1, track_artist=None):
    """what the download pipeline files a finished track as."""
    track_artist = track_artist or artist
    context = {
        "artist": {"name": artist},
        "album": {"name": album, "id": "a1", "release_date": year, "total_tracks": 12,
                  "total_discs": total_discs, "album_type": "album",
                  "artists": [{"name": artist}]},
        "track_info": {"name": title, "id": "t", "track_number": track,
                       "disc_number": disc, "artists": [{"name": track_artist}]},
        "original_search_result": {"title": title, "clean_title": title,
                                   "clean_album": album, "clean_artist": artist,
                                   "artists": [{"name": track_artist}]},
        "source": "spotify", "is_album_download": True,
    }
    path, _ = build_final_path_for_track(
        context, {"name": artist},
        {"is_album": True, "album_name": album, "track_number": track, "disc_number": disc},
        ".flac", create_dirs=False)
    return path


def _parts(path, root):
    return Path(path).relative_to(root).parts


def test_off_built_path_is_unchanged(cfg, tmp_path):
    cfg.values["file_organization.templates"] = {"album_path": LEGACY}
    assert _parts(_download("AC/DC", "Live: Are You Ready?", "1992", "T.N.T.", 7), tmp_path) == (
        "A", "AC_DC", "Live_ Are You Ready_ (1992)", "AC_DC - Live_ Are You Ready_ - 07 - T.N.T.flac")
    assert _parts(_download("Kendrick Lamar", "DAMN.", "2017", "HUMBLE.", 8), tmp_path) == (
        "K", "Kendrick Lamar", "DAMN (2017)", "Kendrick Lamar - DAMN - 08 - HUMBLE.flac")
    assert _parts(_download("The Beatles", "The Beatles", "1968", "Birthday", 1, 2, 2), tmp_path) == (
        "T", "The Beatles", "The Beatles (1968)", "Disc 2", "The Beatles - The Beatles - 01 - Birthday.flac")


def test_off_the_new_variables_still_render(cfg, tmp_path):
    # the article moves whatever the modes say; only the characters wait for them
    assert _parts(_download("AC/DC", "Live: Are You Ready?", "1992", "T.N.T.", 7), tmp_path)[:3] == (
        "A", "AC_DC", "Live_ Are You Ready_ (1992)")
    assert _parts(_download("Kendrick Lamar", "DAMN.", "2017", "HUMBLE.", 8), tmp_path)[:3] == (
        "K", "Kendrick Lamar", "DAMN (2017)")
    assert _parts(_download("The Beatles", "The Beatles", "1968", "Birthday"), tmp_path)[:2] == (
        "B", "Beatles, The")


# ── the colon modes and lidarr's characters ─────────────────────────────────

@pytest.mark.parametrize("mode, album, time", [
    ("underscore", "Live_ Are You Ready_", "Live_ 12_30"),
    ("delete", "Live Are You Ready_", "Live 1230"),
    ("dash", "Live- Are You Ready_", "Live- 12-30"),
    ("space_dash_space", "Live - Are You Ready_", "Live - 12 - 30"),
    ("smart", "Live - Are You Ready_", "Live - 12-30"),
])
def test_each_colon_mode_through_sanitize_filename(cfg, mode, album, time):
    cfg.values[COLON] = mode
    assert colon_replacement_mode() == mode
    assert sanitize_filename("Live: Are You Ready?") == album
    assert sanitize_filename("Live: 12:30") == time


@pytest.mark.parametrize("mode, album, time", [
    ("underscore", "Live_ Are You Ready!", "Live_ 12_30"),
    ("delete", "Live Are You Ready!", "Live 1230"),
    ("dash", "Live- Are You Ready!", "Live- 12-30"),
    ("space_dash_space", "Live - Are You Ready!", "Live - 12 - 30"),
    ("smart", "Live - Are You Ready!", "Live - 12-30"),
])
def test_each_colon_mode_through_per_part_cleaning(cfg, mode, album, time):
    _lidarr(cfg, mode)
    assert lidarr_clean_value("Live: Are You Ready?") == album
    assert sanitize_context_values({"album": "Live: Are You Ready?", "title": "Live: 12:30"}) == {
        "album": album, "title": time}


@pytest.mark.parametrize("raw, want", [
    ("AC/DC", "AC+DC"),
    ("a\\b", "a+b"),
    ("Who Made Who?", "Who Made Who!"),
    ("Re**Mix", "Re--Mix"),
    ("Track*", "Track-"),
    ('Say "Hi" <x> | y', "Say Hi x y"),
    # the whole name is sanitized: a final dot still goes
    ("DAMN.", "DAMN"),
    ("Wait... What", "Wait... What"),
])
def test_lidarr_style_through_sanitize_filename(cfg, raw, want):
    cfg.values[SYMBOLS] = "lidarr"
    assert illegal_character_replacement_mode() == "lidarr"
    assert sanitize_filename(raw) == want


@pytest.mark.parametrize("raw, want", [
    ("AC/DC", "AC+DC"),
    ("Who Made Who?", "Who Made Who!"),
    ("Track*", "Track-"),
    # a run of one separator becomes one, lidarr's FileNameCleanupRegex
    ("Re**Mix", "Re-Mix"),
    ("Wait... What", "Wait. What"),
    # a part keeps its final dot; leading dots and spaces go
    ("DAMN.", "DAMN."),
    ("The Notorious B.I.G.", "The Notorious B.I.G."),
    ("...Baby One More Time", "Baby One More Time"),
    ('Say "Hi" <x> | y', "Say Hi x y"),
    ('"', "_"),
    ("Édith Piaf", "Édith Piaf"),
    ("311", "311"),
])
def test_lidarr_style_through_per_part_cleaning(cfg, raw, want):
    _lidarr(cfg)
    assert lidarr_clean_value(raw) == want
    assert sanitize_context_values({"v": raw}) == {"v": want}


@pytest.mark.parametrize("value", ["bogus", "", None, "plus"])
def test_unknown_values_read_as_underscore(cfg, value):
    cfg.values[COLON] = value
    cfg.values[SYMBOLS] = value
    assert colon_replacement_mode() == "underscore"
    assert illegal_character_replacement_mode() == "underscore"
    assert sanitize_filename("AC/DC: Live?") == "AC_DC_ Live_"
    assert sanitize_context_values({"a": "DAMN."}) == {"a": "DAMN"}


def test_lookalikes_take_what_the_modes_leave(cfg):
    cfg.values[LOOKALIKES] = True
    cfg.values[SYMBOLS] = "lidarr"
    # the underscore colon mode leaves the colon: the lookalike takes it
    assert sanitize_filename("Live: Are You Ready?") == "Live꞉ Are You Ready!"
    assert lidarr_clean_value("Live: Are You Ready?") == "Live꞉ Are You Ready!"
    assert sanitize_filename("DAMN.") == "DAMN․"
    cfg.values[COLON] = "smart"
    assert sanitize_filename("Live: Are You Ready?") == "Live - Are You Ready!"
    cfg.values[SYMBOLS] = "underscore"
    assert sanitize_filename("AC/DC: Live?") == "AC∕DC - Live？"


# ── the article and its letter ──────────────────────────────────────────────

@pytest.mark.parametrize("name, moved, letter, legacy", [
    ("The Beatles", "Beatles, The", "B", "T"),
    ("The Beatles (UK)", "Beatles, The (UK)", "B", "T"),
    ("The The", "The, The", "T", "T"),
    ("A Tribe Called Quest", "Tribe Called Quest, A", "T", "A"),
    ("A-ha", "A-ha", "A", "A"),
    ("Theory of a Deadman", "Theory of a Deadman", "T", "T"),
    ("Anthrax", "Anthrax", "A", "A"),
    ("AC/DC", "AC/DC", "A", "A"),
    ("The Notorious B.I.G.", "Notorious B.I.G., The", "N", "T"),
    ("Édith Piaf", "Édith Piaf", "E", "É"),
    ("311", "311", "3", "3"),
])
def test_title_the_and_its_letter(cfg, name, moved, letter, legacy):
    assert title_the(name) == moved
    assert artist_letter(title_the(name), lidarr=True) == letter
    # the old letter is untouched for the same names
    assert artist_letter(name) == legacy


def test_lidarr_letter_ignores_the_symbol_fallback(cfg):
    cfg.values["file_organization.artistletter_symbol_fallback"] = True
    assert artist_letter("311") == "#"
    assert artist_letter("Édith Piaf") == "E"
    assert artist_letter("311", lidarr=True) == "3"
    # lidarr's rule: the first character, else the second, else '_'
    assert artist_letter(":wumpscut:", lidarr=True) == "W"
    assert artist_letter("...Baby", lidarr=True) == "_"
    assert artist_letter("!!!", lidarr=True) == "_"


@pytest.mark.parametrize("raw, moved", [
    (" The Beatles", "Beatles, The"),
    ("The Beatles ", "Beatles, The"),
    # the run inside is the cleaners' to squeeze
    ("The  Beatles", " Beatles, The"),
    ("  The  Beatles  ", " Beatles, The"),
])
@pytest.mark.parametrize("modes", [{}, {SYMBOLS: "lidarr", COLON: "smart"}])
def test_spaces_around_the_name_never_keep_the_article(cfg, monkeypatch, raw, moved, modes):
    import web_server
    monkeypatch.setattr(web_server, "config_manager", cfg)
    cfg.values.update(modes)
    assert title_the(raw) == moved
    assert artist_letter(title_the(raw), lidarr=True) == "B"
    context = {**_CONTEXT, "artist": raw, "albumartist": raw}
    template = "$albumartisttheletter/$albumartistthe"
    assert apply_path_template(template, context) == "B/Beatles, The"
    assert web_server._apply_path_template(template, context) == "B/Beatles, The"


def test_title_the_of_nothing_is_empty():
    assert title_the(None) == ""
    assert title_the("") == ""
    assert title_the("   ") == ""


_CONTEXT = {"artist": "The Beatles", "albumartist": "The Beatles", "album": "The Beatles",
            "title": "Birthday", "track_number": 1, "disc_number": 1, "year": "1968"}


def test_both_variables_plain_and_braced(cfg):
    assert apply_path_template("$albumartisttheletter/$albumartistthe", _CONTEXT) == "B/Beatles, The"
    assert apply_path_template("${albumartisttheletter}/${albumartistthe}x", _CONTEXT) == "B/Beatles, Thex"


def test_longest_prefix_first(cfg):
    out = apply_path_template(
        "$albumartisttheletter/$albumartistthe/$albumartistletter/$albumartist/$album", _CONTEXT)
    assert out == "B/Beatles, The/T/The Beatles/The Beatles"


def test_a_default_render_reads_the_config_no_more_than_before(cfg, monkeypatch):
    import web_server
    monkeypatch.setattr(web_server, "config_manager", cfg)
    reads = []
    get = cfg.get
    monkeypatch.setattr(cfg, "get", lambda key, default=None: reads.append(key) or get(key, default))
    moved = []
    for module in (import_paths, web_server):
        monkeypatch.setattr(module, "title_the", lambda name: moved.append(name) or title_the(name))
    folder, name = get_file_path_from_template_raw("$albumartist/$album/$track - $title", _CONTEXT)
    assert (Path(folder).parts, name) == (("The Beatles", "The Beatles"), "01 - Birthday")
    # the same render read the config 12 times before the naming modes existed
    assert len(reads) <= 12, reads
    # the article is only moved for a template that asks for it
    assert web_server._apply_path_template("$albumartist/$album/$track - $title", _CONTEXT) == (
        "The Beatles/The Beatles/01 - Birthday")
    assert moved == []
    assert apply_path_template("$albumartistthe", _CONTEXT) == "Beatles, The"
    assert web_server._apply_path_template("$albumartistthe", _CONTEXT) == "Beatles, The"
    assert moved == ["The Beatles", "The Beatles"]


# ── web_server's copies ─────────────────────────────────────────────────────

_MODES = [{}] + [{COLON: m} for m in ("delete", "dash", "space_dash_space", "smart")] + [
    {SYMBOLS: "lidarr"},
    {SYMBOLS: "lidarr", COLON: "smart"},
    {SYMBOLS: "lidarr", COLON: "delete", LOOKALIKES: True},
    {COLON: "dash", LOOKALIKES: True},
]
_NAMES = ["AC/DC", "DAMN.", "The Notorious B.I.G.", "Live: Are You Ready?", "Live: 12:30",
          "Re**Mix", "Wait... What", "Who Made Who?", 'Say "Hi" <x> | y', "Édith Piaf", "311"]


@pytest.mark.parametrize("modes", _MODES)
def test_web_server_copies_agree(cfg, monkeypatch, modes):
    import web_server
    monkeypatch.setattr(web_server, "config_manager", cfg)
    cfg.values.update(modes)
    for raw in _NAMES:
        assert web_server._sanitize_filename(raw) == sanitize_filename(raw), raw
    context = {"artist": "AC/DC", "album": "Live: Are You Ready?", "title": "T.N.T.",
               "track_number": 7, "year": "1992"}
    assert web_server._sanitize_context_values(context) == sanitize_context_values(context)
    for artist, album in (("AC/DC", "Live: Are You Ready?"), ("The Beatles", "The Beatles"),
                          ("The Notorious B.I.G.", "Ready to Die"), ("Kendrick Lamar", "DAMN.")):
        ctx = {"artist": artist, "albumartist": artist, "album": album, "title": "Re**Mix?",
               "track_number": 1, "disc_number": 1, "year": "1990"}
        for template in (LIDARR, "${albumartisttheletter}/${albumartistthe}/$album"):
            assert web_server._apply_path_template(template, ctx) == apply_path_template(template, ctx)


@pytest.mark.parametrize("modes, want", [
    ({}, "Hank Williams (Sr. & Jr)"),
    ({SYMBOLS: "lidarr", COLON: "smart"}, "Hank Williams (Sr. & Jr.)"),
])
def test_artist_facts_are_cleaned_like_the_other_values(cfg, monkeypatch, modes, want):
    import web_server
    monkeypatch.setattr(web_server, "config_manager", cfg)
    cfg.values.update(modes)
    context = {"artist": "Hank Williams", "albumartist": "Hank Williams", "album": "x",
               "title": "y", "track_number": 1, "disc_number": 1,
               "_artist_facts": {"album": {"disambiguation": "Sr. & Jr."}}}
    template = "$albumartist ($albumartistdisambiguation)"
    assert apply_path_template(template, context) == want
    assert web_server._apply_path_template(template, context) == want


class _ITunes:
    def resolve_primary_artist(self, _artist_id):
        return "The Weeknd"


def _engine(name, cfg, monkeypatch):
    import web_server
    monkeypatch.setattr(web_server, "config_manager", cfg)
    monkeypatch.setattr(import_paths, "_get_itunes_client", lambda: _ITunes())
    monkeypatch.setattr(web_server, "_get_itunes_client", lambda: _ITunes())
    return apply_path_template if name == "paths" else web_server._apply_path_template


_ENGINES = pytest.mark.parametrize("engine", ["paths", "web_server"])
_BOTH_MODES = pytest.mark.parametrize("modes", [{}, {SYMBOLS: "lidarr", COLON: "smart"}])


@_ENGINES
@_BOTH_MODES
def test_the_article_moves_on_the_collab_primary(cfg, monkeypatch, engine, modes):
    # the folder is the first listed artist's, so its article moves, not the credit's
    render = _engine(engine, cfg, monkeypatch)
    cfg.values.update(modes)
    context = {**_CONTEXT, "artist": "The Beatles, Billy Preston",
               "albumartist": "The Beatles, Billy Preston",
               "_artists_list": [{"name": "The Beatles"}, {"name": "Billy Preston"}]}
    assert render("$albumartisttheletter/$albumartistthe", context) == "B/Beatles, The"


@_ENGINES
@_BOTH_MODES
def test_the_article_moves_on_the_itunes_primary(cfg, monkeypatch, engine, modes):
    render = _engine(engine, cfg, monkeypatch)
    cfg.values.update(modes)
    context = {**_CONTEXT, "artist": "The Weeknd & Daft Punk", "albumartist": "The Weeknd & Daft Punk",
               "_artists_list": [{"name": "The Weeknd & Daft Punk"}], "_itunes_artist_id": "479756766"}
    assert render("$albumartisttheletter/$albumartistthe", context) == "W/Weeknd, The"


# ── the stored settings ─────────────────────────────────────────────────────

def test_naming_fingerprint_moves_only_when_a_mode_is_set(monkeypatch):
    import core.settings as settings
    values = {"file_organization": {"templates": {"album_path": LIDARR}}}
    monkeypatch.setattr(settings.config_manager, "get",
                        lambda key, default=None: values.get(key, default))
    before = lr.naming_fingerprint()
    values["file_organization"] = {**values["file_organization"],
                                   "colon_replacement": "underscore",
                                   "illegal_character_replacement": "underscore"}
    assert lr.naming_fingerprint() == before
    org = values["file_organization"]
    # a value naming reads as underscore names files as before, so it's absent too
    for key in ("colon_replacement", "illegal_character_replacement"):
        for value in ("Underscore", " underscore ", "bogus", None, ""):
            values["file_organization"] = {**org, key: value}
            assert lr.naming_fingerprint() == before, (key, value)
    for key, value in (("colon_replacement", "smart"), ("illegal_character_replacement", "lidarr"),
                       ("colon_replacement", " Smart "), ("illegal_character_replacement", "LIDARR")):
        values["file_organization"] = {**org, key: value}
        assert lr.naming_fingerprint() != before, key


def test_auto_import_knows_the_lidarr_artist_folder(cfg):
    _lidarr(cfg)
    assert "Beatles, The" in artist_folder_names("The Beatles")
    assert "AC+DC" in artist_folder_names("AC/DC")


def test_settings_ui_wiring():
    card = (_ROOT / "webui" / "src" / "features" / "settings" / "tabs"
            / "library-organization.tsx").read_text(encoding="utf-8")
    assert 'id="colon-replacement"' in card
    assert "value={text(org.colon_replacement) || 'underscore'}" in card
    assert "setOrg('colon_replacement', event.target.value || 'underscore')" in card
    assert 'id="illegal-character-replacement"' in card
    assert "value={text(org.illegal_character_replacement) || 'underscore'}" in card
    assert "setOrg('illegal_character_replacement', event.target.value || 'underscore')" in card
    rules = (_ROOT / "webui" / "src" / "features" / "settings" / "tabs"
             / "organization.ts").read_text(encoding="utf-8")
    assert "'$albumartistthe'" in rules
    assert "'$albumartisttheletter'" in rules
    assert "scenario('symbols', () => 'Symbols')" in react(rules)
    assert "colon_replacement: str(org.colon_replacement) || 'underscore'" in rules
    assert ("illegal_character_replacement: str(org.illegal_character_replacement) || 'underscore'"
            in rules)


# ── what the settings card and the docs say ─────────────────────────────────

def _card():
    return (_ROOT / "webui" / "src" / "features" / "settings" / "tabs"
            / "library-organization.tsx").read_text(encoding="utf-8")


def _docs():
    return (_ROOT / "webui" / "static" / "docs-content" / "11-settings.js").read_text(encoding="utf-8")


def _words(source):
    """jsx or markdown text as it reads: {' '} and line breaks are spaces."""
    return " ".join(source.replace("{' '}", " ").split())


def _row(card, control_id):
    """one settings row's source, from its label to the next row."""
    start = card.index(f'htmlFor="{control_id}"')
    end = card.find("<Row", start)
    return _words(card[start:end if end != -1 else len(card)])


def _bullet(docs, title):
    """one '- **title** — ...' bullet of the settings docs."""
    start = docs.index(f"- **{title}** ")
    return docs[start:docs.index("\n", start)]


def test_the_docs_name_lidarrs_custom_artist_folder_format(monkeypatch):
    import core.settings
    readme = (_ROOT / "docs" / "guides" / "music.md").read_text(encoding="utf-8")
    docs = _docs()
    # lidarr's default artist folder is {Artist Name}: the letter and "the" are its custom format
    assert "default folders" not in docs
    assert "the way Lidarr does" not in readme
    for text in (readme, docs):
        assert "{Artist Name}" in text
        assert "{Artist NameFirstCharacter}/{Artist NameThe}" in text
        assert "SoulSync's own settings" in text
        assert "a run of the same dot, dash, underscore or space as one" in text
    assert f"`{LIDARR}`" in readme
    assert f"\\`{LIDARR}\\`" in docs
    lidarr = _bullet(docs, "Lidarr-style names")
    assert "else the second, else \\`_\\`" in lidarr
    assert "\\`_\\` for !!!" in lidarr
    assert "else `_`" in readme
    # and the template the docs give makes those folders
    monkeypatch.setattr(core.settings, "config_manager", _Config({
        "file_organization.enabled": True, "file_organization.collab_artist_mode": "first"}))
    with import_paths.preview_settings({COLON: "smart", SYMBOLS: "lidarr"}):
        assert apply_path_template(LIDARR, _CONTEXT) == (
            "B/Beatles, The/The Beatles (1968)/The Beatles - The Beatles - 01 - Birthday")
    symbols = _row(_card(), "illegal-character-replacement")
    assert "a run of the same dot, dash, underscore or space as one" in symbols
    assert "trims leading dots and spaces" in symbols


def test_the_lookalike_switch_says_the_colon_and_symbol_choices_come_first():
    # under those choices the switch no longer changes what they replace
    lookalikes = _row(_card(), "unicode-substitution")
    bullet = _bullet(_docs(), "Lookalike characters")
    for text in (lookalikes, bullet):
        assert "Colons in names" in text
        assert "Other symbols in names" in text
        assert "come first" in text
    assert "lookalikes then cover only what they leave" in lookalikes


def test_the_album_template_help_explains_the_and_its_letter():
    card = _card()
    start = card.index("function AlbumMore() {")
    album_more = react(card[start:card.index("\n}", start)])
    assert "<code>$albumartistthe</code> moves a leading The, A or An to the end" in album_more
    assert "<code>$albumartisttheletter</code> is its first letter or digit, else <code>_</code>" in (
        album_more)
    assert "{'{Artist NameThe}'}" in album_more
    assert "{'{Artist NameFirstCharacter}'}" in album_more


def test_the_new_rows_say_music_video_names_keep_their_own_rules():
    # a music video is named by its own sanitiser, so the symbols preview can
    # show AC+DC for an album beside AC_DC for a video
    card = _card()
    for control_id in ("colon-replacement", "illegal-character-replacement"):
        assert "Music video names keep their own rules" in _row(card, control_id), control_id
    assert "Music video names keep their own rules" in _bullet(_docs(), "Lidarr-style names")


# ── lidarr's layout, end to end ─────────────────────────────────────────────

@pytest.mark.parametrize("artist, album, year, title, track, disc, total, want", [
    ("The Beatles", "The Beatles", "1968", "Birthday", 1, 1, 1,
     ("B", "Beatles, The", "The Beatles (1968)", "The Beatles - The Beatles - 01 - Birthday.flac")),
    ("The Beatles", "The Beatles", "1968", "Birthday", 1, 2, 2,
     ("B", "Beatles, The", "The Beatles (1968)", "Disc 2",
      "The Beatles - The Beatles - 01 - Birthday.flac")),
    ("The Notorious B.I.G.", "Ready to Die", "1994", "Juicy", 10, 1, 1,
     ("N", "Notorious B.I.G., The", "Ready to Die (1994)",
      "The Notorious B.I.G. - Ready to Die - 10 - Juicy.flac")),
    ("AC/DC", "Live: Are You Ready?", "1992", "T.N.T.", 7, 1, 1,
     ("A", "AC+DC", "Live - Are You Ready! (1992)",
      "AC+DC - Live - Are You Ready! - 07 - T.N.T.flac")),
    # the final dot stays inside the folder; the file name still loses its own
    ("Kendrick Lamar", "DAMN.", "2017", "HUMBLE.", 8, 1, 1,
     ("K", "Kendrick Lamar", "DAMN. (2017)", "Kendrick Lamar - DAMN. - 08 - HUMBLE.flac")),
    ("A Tribe Called Quest", "The Low End Theory", "1991", "Check the Rhime", 3, 1, 1,
     ("T", "Tribe Called Quest, A", "The Low End Theory (1991)",
      "A Tribe Called Quest - The Low End Theory - 03 - Check the Rhime.flac")),
    ("Édith Piaf", "Re**Mix", "1960", "Wait... What", 2, 1, 1,
     ("E", "Édith Piaf", "Re-Mix (1960)", "Édith Piaf - Re-Mix - 02 - Wait. What.flac")),
    ("311", "Who Made Who?", "1995", "Who Made Who?", 4, 1, 1,
     ("3", "311", "Who Made Who! (1995)", "311 - Who Made Who! - 04 - Who Made Who.flac")),
    ("311", "Star*Line", "1995", "Star*Line", 5, 1, 1,
     ("3", "311", "Star-Line (1995)", "311 - Star-Line - 05 - Star-Line.flac")),
])
def test_the_lidarr_layout(cfg, tmp_path, artist, album, year, title, track, disc, total, want):
    _lidarr(cfg)
    assert _parts(_download(artist, album, year, title, track, disc, total), tmp_path) == want


def _write_flac(path, tags):
    """a real flac carrying the given vorbis comments; a list writes one
    comment per value, as a tagger does for a multi-value field."""
    from mutagen.flac import FLAC

    streaminfo = bytearray(34)
    streaminfo[0:2] = struct.pack(">H", 4096)
    streaminfo[2:4] = struct.pack(">H", 4096)
    streaminfo[10] = 0x0A
    streaminfo[12] = 0x70
    with open(path, "wb") as f:
        f.write(b"fLaC" + bytes([0x80, 0x00, 0x00, 0x22]) + bytes(streaminfo))
    audio = FLAC(path)
    for key, value in tags.items():
        audio[key] = value
    audio.save()


def _from_tags(path):
    """what a library scan reads back: lowercase keys, multi-value joined."""
    read = read_embedded_tags(str(path))
    assert read["available"], read
    return read["tags"]


def _download_from_tags(tags):
    disc = int(tags.get("discnumber") or 1)
    total = int(tags.get("totaldiscs") or 1)
    return _download(tags["albumartist"], tags["album"], tags["date"], tags["title"],
                     int(tags["tracknumber"]), disc, total, track_artist=tags["artist"])


def _reorganize_from_tags(tags):
    """the destination reorganize plans for the catalogue album those tags
    made, through the planner's own context and album-info builders."""
    disc = int(tags.get("discnumber") or 1)
    total = int(tags.get("totaldiscs") or 1)
    album_title = tags["album"]
    album = {"title": album_title, "year": int(tags["date"][:4]), "release_date": None,
             "album_type": "album", "secondary_types": "[]", "image_url": "",
             "explicit": None, "spotify_id": None}
    context = lr._build_post_process_context(
        _as_provider_album({**album, "duration_ms": 0}, 12, total),
        {"id": "", "name": tags["title"], "track_number": int(tags["tracknumber"]),
         "disc_number": disc, "duration_ms": 0, "artists": [{"name": tags["artist"]}]},
        tags["albumartist"], album_title, total,
        local_title=tags["title"], local_year=str(album["year"]),
        local_explicit=None, local_album_explicit=None, local_artist_mbid=None,
        record_type="album", type_source="tags",
    )
    path, _ = build_final_path_for_track(
        context, context["spotify_artist"], lr._build_album_info(context), ".flac",
        create_dirs=False)
    return path


_WHITE_ALBUM = {"ARTIST": "The Beatles", "ALBUM": "The Beatles", "DATE": "1968",
                "TITLE": "Birthday", "TRACKNUMBER": "1"}


@pytest.mark.parametrize("discs, want", [
    ({"DISCNUMBER": "1", "TOTALDISCS": "1"},
     ("B", "Beatles, The", "The Beatles (1968)", "The Beatles - The Beatles - 01 - Birthday.flac")),
    ({"DISCNUMBER": "2", "TOTALDISCS": "2"},
     ("B", "Beatles, The", "The Beatles (1968)", "Disc 2",
      "The Beatles - The Beatles - 01 - Birthday.flac")),
])
def test_download_and_reorganize_agree_from_real_tags(cfg, tmp_path, discs, want):
    _lidarr(cfg)
    flac = tmp_path / "in.flac"
    _write_flac(flac, {"ALBUMARTIST": "The Beatles", **_WHITE_ALBUM, **discs})
    tags = _from_tags(flac)
    assert tags["albumartist"] == "The Beatles"
    download = _download_from_tags(tags)
    reorganize = _reorganize_from_tags(tags)
    assert _parts(download, tmp_path) == want
    assert _parts(reorganize, tmp_path) == want


@pytest.mark.parametrize("collab, want", [
    # first listed: the track names the primary on its own
    ("first", ("B", "Beatles, The", "The Beatles (1968)",
               "The Beatles - The Beatles - 01 - Birthday.flac")),
    ("all", ("B", "Beatles, Billy Preston, The", "The Beatles (1968)",
             "The Beatles, Billy Preston - The Beatles - 01 - Birthday.flac")),
])
def test_a_two_value_album_artist_lands_in_one_folder(cfg, tmp_path, collab, want):
    # two ALBUMARTIST comments read back as one name joined with ", ": both
    # pipelines have to make the same folder of that
    _lidarr(cfg)
    cfg.values["file_organization.collab_artist_mode"] = collab
    flac = tmp_path / "in.flac"
    _write_flac(flac, {"ALBUMARTIST": ["The Beatles", "Billy Preston"], **_WHITE_ALBUM,
                       "DISCNUMBER": "1", "TOTALDISCS": "1"})
    tags = _from_tags(flac)
    assert tags["albumartist"] == "The Beatles, Billy Preston"
    download = _parts(_download_from_tags(tags), tmp_path)
    reorganize = _parts(_reorganize_from_tags(tags), tmp_path)
    assert download == reorganize == want


# ── lidarr's letter table ───────────────────────────────────────────────────

def test_the_letter_table_is_the_whole_diacritical_table():
    assert len(DIACRITICS) == 826
    assert DIACRITICS["Ø"] == "O"
    assert DIACRITICS["ß"] == "ss"
    assert "Ð" not in DIACRITICS and "Þ" not in DIACRITICS


@pytest.mark.parametrize("title, letter", [
    ("Øystein", "O"), ("Æther", "A"), ("élan", "E"), ("!Band", "B"), ("123", "1"),
    ("Ðorđe", "Ð"), ("Þór", "Þ"), ("坂本", "坂"), ("웅산", "웅"), ("Мумий Тролль", "М"),  # not in the table
    ("ßand", "s"),  # one char stays one char when uppercased, so ß maps through the table
    ("\U0001d11eBand", "_"), ("\U0001d11e", "_"),  # beyond the BMP: two units, neither a letter
    ("!!Band", "_"), ("!", "_"), ("", "_"),
])
def test_lidarr_first_letter(title, letter):
    assert title_first_character(title) == letter


@pytest.mark.parametrize("artist, lidarr, default, legacy", [
    ("Øystein Sevåg", "O", "Ø", "Ø"), ("Æther Realm", "A", "Æ", "Æ"),
    ("Ðorđe Balašević", "Ð", "Ð", "Ð"), ("坂本龍一", "坂", "坂", "坂"), ("웅산", "웅", "웅", "웅"),
    ("Édith Piaf", "E", "E", "É"), ("!!!", "_", "_", "!"), ("!Band", "B", "B", "!"),
    # lidarr's {Artist NameFirstCharacter} is TitleFirstCharacter(TitleThe(name))
    ("The Øresund", "O", "Ø", "T"), ("The !Band", "B", "B", "T"),
])
def test_letter_folder_takes_lidarrs_table(cfg, tmp_path, artist, lidarr, default, legacy):
    def letters():
        folders = []
        for template in (LEGACY, LIDARR):
            cfg.values["file_organization.templates"] = {"album_path": template}
            folders.append(_parts(_download(artist, "Album", "2001", "Song"), tmp_path)[0])
        context = {**_CONTEXT, "artist": artist, "albumartist": artist}
        return [*folders, apply_path_template("${albumartisttheletter}", context)]

    assert letters() == [legacy, default, default]
    _lidarr(cfg)
    assert letters() == [legacy, lidarr, lidarr]
    assert artist_letter(title_the(artist), lidarr=True) == lidarr


# ── lidarr's smart colon and its per-component trims ────────────────────────

@pytest.mark.parametrize("raw, want", [
    ("A: B", "A - B"), ("Title: Sub", "Title - Sub"), ("RE-RE-RE:", "RE-RE-RE-"),
    ("12:30", "12-30"), (":wumpscut:", "-wumpscut-"), ("no colon", "no colon"),
])
def test_lidarr_smart_colons(raw, want):
    assert lidarr_smart_colons(raw) == want


_ALBUM_FOLDER = "$albumartist/$albumartist - $album/$track - $title"


def _split(template, artist="Artist", album="Album", title="Song", year=""):
    folder, name = get_file_path_from_template_raw(template, {
        "artist": artist, "albumartist": artist, "album": album, "title": title,
        "track_number": 3, "disc_number": 1, "total_discs": 1, "year": year})
    return folder.replace("\\", "/"), name


@pytest.mark.parametrize("colon, want", [
    ("smart", ["RE-RE-RE-", "Title - Sub", "12-30"]),
    ("dash", ["RE-RE-RE-", "Title- Sub", "12-30"]),
    ("underscore", ["RE-RE-RE_", "Title_ Sub", "12_30"]),
    ("delete", ["RE-RE-RE", "Title Sub", "1230"]),
])
def test_each_colon_mode_in_both_sanitizers_and_an_album_path(cfg, monkeypatch, colon, want):
    import web_server
    monkeypatch.setattr(web_server, "config_manager", cfg)
    cfg.values[COLON] = colon
    raws = ["RE-RE-RE:", "Title: Sub", "12:30"]
    assert [web_server._sanitize_filename(raw) for raw in raws] == [sanitize_filename(raw) for raw in raws] == want
    assert _split(_ALBUM_FOLDER, album="RE-RE-RE:") == (f"Artist/Artist - {want[0]}", "03 - Song")


@pytest.mark.parametrize("template, values, lidarr, default", [
    # the artist folder keeps its edge dashes
    ("$albumartist/$album ($year)/$albumartist - $album - $track - $title",
     {"artist": ":wumpscut:", "album": "Bunkertor 7", "title": "Chase Init_", "year": "1999"},
     ("-wumpscut-/Bunkertor 7 (1999)", "-wumpscut- - Bunkertor 7 - 03 - Chase Init"),
     ("_wumpscut_/Bunkertor 7 (1999)", "_wumpscut_ - Bunkertor 7 - 03 - Chase Init_")),
    # a non-artist component loses its trailing separators
    (_ALBUM_FOLDER, {"album": "RE-RE-RE:"},
     ("Artist/Artist - RE-RE-RE", "03 - Song"), ("Artist/Artist - RE-RE-RE_", "03 - Song")),
    # the artist folder keeps a trailing '_', the album folder doesn't
    (_ALBUM_FOLDER, {"artist": "Artist_", "album": "Album_"},
     ("Artist_/Artist_ - Album", "03 - Song"), ("Artist_/Artist_ - Album_", "03 - Song")),
    # dots: squeezed and trimmed off the artist folder, trimmed off the rest
    (_ALBUM_FOLDER, {"artist": "Fred again..", "album": "Album._", "title": "Song._"},
     ("Fred again/Fred again. - Album", "03 - Song"), ("Fred again/Fred again - Album._", "03 - Song._")),
    # nothing trims a leading dash
    ("$albumartist/$album/$track - $title", {"album": "-Happiness Not Included", "title": "-27"},
     ("Artist/-Happiness Not Included", "03 - -27"), ("Artist/-Happiness Not Included", "03 - -27")),
])
def test_lidarr_style_trims_each_component_like_lidarr(cfg, template, values, lidarr, default):
    assert _split(template, **values) == default
    _lidarr(cfg)
    assert _split(template, **values) == lidarr


def test_an_artist_folder_with_fixed_text_is_still_the_artist_folder(cfg):
    _lidarr(cfg)
    assert _split("Artists/$albumartist_/$album/$track", artist="X") == ("Artists/X_/Album", "03")
    assert _split("$albumartist../$album/$track", artist="X") == ("X/Album", "03")
    assert "-wumpscut-" in artist_folder_names(":wumpscut:")


@pytest.mark.parametrize("title, lidarr, legacy", [
    # trimmed before cleaning, so the '?' never turns into '!'
    ("WTF R U!?", "01 - WTF R U!", "01 - WTF R U!_"), ("Why?", "01 - Why", "01 - Why_"),
    # a title that empties: the name ends at the track number
    ("?", "01", "01 - _"), ("??", "01", "01 - __"), ("...", "01", "01 - _"),
    ("Song...", "01 - Song", "01 - Song"), ("Song. . ", "01 - Song", "01 - Song"),
    ("Who? Me", "01 - Who! Me", "01 - Who_ Me"), ("Why? Not.", "01 - Why! Not", "01 - Why_ Not"),
])
def test_track_title_trailing_trim(cfg, tmp_path, title, lidarr, legacy):
    assert _parts(_download("Artist", "Album", "2001", title), tmp_path)[-1] == f"Artist - Album - {legacy}.flac"
    _lidarr(cfg)
    assert _parts(_download("Artist", "Album", "2001", title), tmp_path)[-1] == f"Artist - Album - {lidarr}.flac"


def test_track_title_trim_is_only_the_titles(cfg):
    _lidarr(cfg)
    context = {"artist": "Who?", "album": "Why?", "title": "What?", "track_number": 1,
               "disc_number": 1, "year": "2001"}
    assert apply_path_template("$albumartist/$album/${title} - $title", context) == "Who!/Why!/What - What"
    assert apply_path_template("$albumartist/$album/$track - $title", {**context, "title": "?"}) == "Who!/Why!/01 -"


# ── web_server's m3u folder ─────────────────────────────────────────────────

def _m3u_folder_is_the_import_folder(cfg, monkeypatch, template, ctx):
    import web_server
    monkeypatch.setattr(web_server, "config_manager", cfg)
    cfg.values["file_organization.templates"] = {"album_path": template}
    assert (web_server._get_file_path_from_template(ctx, "album_path")[0]
            == import_paths.get_file_path_from_template(ctx, "album_path")[0])


@_BOTH_MODES
@pytest.mark.parametrize("album", ["-DISCO2", "void();", "RE-RE-RE-", "Rio -",
                                   "Best of Casiopea -Alfa Collection-", "( )", "Live - - Unplugged"])
@pytest.mark.parametrize("template", [LIDARR, _ALBUM_FOLDER, "$albumartist/[$year] $album {$quality}/$track - $title"])
def test_web_server_m3u_folder_is_the_albums_folder(cfg, monkeypatch, modes, album, template):
    # both builders tidy only the template's own text, so a name's own dashes and brackets stay
    cfg.values.update(modes)
    _m3u_folder_is_the_import_folder(cfg, monkeypatch, template, {
        "artist": "HEALTH", "albumartist": "HEALTH", "album": album, "title": "In Heat",
        "track_number": 1, "disc_number": 1, "year": "2010", "quality": ""})


@pytest.mark.parametrize("template", ["$album/Disc ${disc}/$track - $title", "$album/${discnum}/$track - $title",
                                      "$album/$media $disc/$track - $title", "$album/$cdnum/$track - $title"])
@pytest.mark.parametrize("media, total, disc", [
    ([None, None, "CD"], 3, 3),  # one medium, numbered 3: one disc
    (["CD", "Digital Media"], 2, 2), ([], 1, 1),
])
def test_web_server_disc_variables_follow_the_medium_count(cfg, monkeypatch, template, media, total, disc):
    _m3u_folder_is_the_import_folder(cfg, monkeypatch, template, {
        "artist": "Drake", "albumartist": "Drake", "album": "Views", "title": "Side C", "track_number": 1,
        "disc_number": disc, "total_discs": total, "media": media, "year": "2016"})
