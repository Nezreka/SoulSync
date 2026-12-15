"""#2658 + #2659: the rename preview names what changes, and an import's
search badge is never the quality a rename renders."""

import os

from core.video.file_ops import naming_change, same_path
from core.video.library_ingest import file_facts
from core.video.library_paths import file_quality, is_display_badge


def test_badge_is_not_a_stored_quality():
    badge = "1080p · WEBRIP · X264"
    assert is_display_badge(badge)
    assert not is_display_badge("WEBRip-1080p")
    name = "/lib/Louis C.K. at the Dolby (2023) WEBRip-1080p.mp4"
    assert file_quality(badge, name) == "WEBRip-1080p"
    assert file_quality("WEBRip-1080p", name) == "WEBRip-1080p"


def test_import_stores_the_files_own_tag(tmp_path):
    p = tmp_path / "Louis C.K. at the Dolby (2023) WEBRip-1080p.mp4"
    p.write_bytes(b"x")
    facts = file_facts(str(p), {"quality_label": "1080p · WEBRIP · X264"})
    assert facts["quality"] == "WEBRip-1080p"


def test_decomposed_unicode_is_the_same_path():
    nfc = "/lib/Amélie (2001)/Amélie (2001).mkv"
    nfd = "/lib/Amélie (2001)/Amélie (2001).mkv"
    assert same_path(nfc, nfd)


def test_change_names_the_folder_when_the_file_name_matches():
    root = os.path.join(os.sep, "movies")
    real = os.path.join(root, "1080p", "Antz (1998) [1080p]", "Antz (1998) Bluray-1080p.mp4")
    want = os.path.join(root, "Antz (1998) [1080p]", "Antz (1998) Bluray-1080p.mp4")
    out = naming_change(real, want, [root])
    assert out["change"] == "folder"
    assert out["current_rel"] == "1080p/Antz (1998) [1080p]/Antz (1998) Bluray-1080p.mp4"
    assert out["expected_rel"] == "Antz (1998) [1080p]/Antz (1998) Bluray-1080p.mp4"


def test_change_kinds():
    root = os.path.join(os.sep, "movies")
    a = os.path.join(root, "A (2000)", "A (2000) Bluray-1080p.mkv")
    assert naming_change(a, a, [root])["change"] == "none"
    assert naming_change(a, os.path.join(root, "A (2000)", "A (2000) WEBDL-1080p.mkv"),
                         [root])["change"] == "name"
    assert naming_change(a, os.path.join(root, "B (2000)", "B (2000).mkv"), [root])["change"] == "both"
    # a case-only difference: a rename on linux, nothing at all on windows
    want = "case" if os.path.normcase("A") == "A" else "none"
    assert naming_change(a, os.path.join(root, "a (2000)", "a (2000) bluray-1080p.mkv"),
                         [root])["change"] == want
