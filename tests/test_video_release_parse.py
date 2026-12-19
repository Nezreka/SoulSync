"""Release-title parser — the Sonarr-style seam that pulls quality + season/episode
scope out of a raw release name. Isolated from music."""

from __future__ import annotations

from core.video.release_parse import parse_release


def test_movie_release():
    p = parse_release("The Matrix 1999 2160p UHD BluRay x265 TrueHD Atmos-FraMeSToR")
    assert p["resolution"] == "2160p" and p["source"] == "bluray"
    assert p["codec"] == "hevc" and p["audio"] == "atmos"
    assert p["group"] == "FraMeSToR"
    assert p["season"] is None and p["episode"] is None
    assert not p["is_season_pack"] and not p["is_series_pack"]


def test_single_episode():
    p = parse_release("The.Wire.S02E03.1080p.WEB-DL.x264-GROUP")
    assert p["season"] == 2 and p["episode"] == 3
    assert p["source"] == "web-dl" and p["codec"] == "x264"
    assert not p["is_season_pack"] and not p["is_series_pack"]


def test_season_pack_no_episode():
    p = parse_release("The Wire S02 1080p BluRay x265 DDP5.1-GROUP")
    assert p["season"] == 2 and p["episode"] is None
    assert p["is_season_pack"] is True and p["is_series_pack"] is False


def test_season_word_pack():
    p = parse_release("The.Wire.Season.2.COMPLETE.720p.HDTV.x264")
    assert p["season"] == 2
    # "COMPLETE" with one season is that season, whole: a season pack, the way
    # the arr apps read it. only COMPLETE with no season is the series (#2750)
    assert p["is_season_pack"] is True and p["is_series_pack"] is False


def test_series_range_pack():
    p = parse_release("The Wire S01-S05 COMPLETE 1080p BluRay x265-GROUP")
    assert p["season"] == 1 and p["season_end"] == 5
    assert p["is_series_pack"] is True


def test_hdr_and_dv():
    assert parse_release("Dune 2021 2160p BluRay HDR10 x265")["hdr"] == "hdr10"
    assert parse_release("Dune 2021 2160p WEB-DL DV HEVC")["hdr"] == "dv"
    assert parse_release("Dune 2021 1080p BluRay x264")["hdr"] is None


def test_junk_sources_detected_for_rejection():
    assert parse_release("Some Movie 2024 HDCAM x264")["source"] == "cam"
    assert parse_release("Some Movie 2024 DVDScr XviD")["source"] == "screener"
    assert parse_release("Some.Movie.2024.1080p.WEB-DL.x264.3D")["three_d"] is True


def test_repack_proper():
    p = parse_release("Show.S01E01.REPACK.1080p.WEB-DL.x265-GRP")
    assert p["repack"] is True
    assert parse_release("Show.S01E01.PROPER.1080p.HDTV.x264")["proper"] is True


def test_garbage_never_raises():
    p = parse_release(None)
    assert p["resolution"] is None and p["title"] == ""
    assert parse_release(12345)["title"] == "12345"


def test_plain_web_is_recognised_as_a_source():
    # 'WEB' (not just 'WEB-DL') is extremely common — must parse as web-dl
    assert parse_release("Show S01E01 1080p WEB h264-GRP")["source"] == "web-dl"
    assert parse_release("Movie.2020.WEB.x265")["source"] == "web-dl"
    # but it must NOT mis-grab the WEB inside WEBRip
    assert parse_release("Movie 1080p WEBRip x264")["source"] == "webrip"


def test_cam_rip_variants_are_cam():
    for name in ("How.to.Rob.a.Bank.2026.1080p.CAMRip.ENG.mkv", "Movie 2026 HDCAMRip 720p",
                 "Movie 2026 HDTC 1080p", "Movie 2026 Telecine 720p", "Movie 2026 PreDVDRip x264"):
        assert parse_release(name)["source"] == "cam", name


def test_ordinary_rips_are_not_cam():
    assert parse_release("Movie 2024 1080p WEBRip x265")["source"] == "webrip"
    assert parse_release("Movie 2024 DVDRip XviD")["source"] == "dvd"


def test_cam_grade_names_are_caught_however_they_are_split():
    for name in ("Movie 2026 HDTSRip x264", "Movie 2026 TSRip", "Movie.2026.HD-TC.x264",
                 "Movie.2026.HD-TS.1080p", "Movie.2026.HD.CAM.1080p", "Movie 2026 HDCAM-Rip",
                 "Movie 2026 CAM-Rip 720p", "Movie.2026.PRE-DVDRip.x264", "Movie 2026 PDVDRip",
                 "Movie 2026 PreDVD", "Movie 2026 pDVD x264"):
        assert parse_release(name)["source"] == "cam", name


def test_a_title_with_cam_in_it_is_not_a_cam_release():
    for name, source in (("The.Camera.Man.2024.1080p.WEB-DL", "web-dl"),
                         ("Camp.Rock.2008.1080p.BluRay", "bluray"),
                         ("Scam.1992.S01.1080p.WEB-DL", "web-dl"),
                         ("Movie.2024.1080p.BluRay.DTS.x264", "bluray"),
                         ("Movie.2024.WEB-DL.DTS-HD", "web-dl"),
                         ("Movie 2024 HDTV 720p", "hdtv")):
        assert parse_release(name)["source"] == source, name


# ── a site's name stamped on the front (#2450) ──────────────────────────────

def test_a_site_tag_on_the_front_is_not_the_title_2450():
    from core.video.release_parse import extract_title, strip_site_tag, titles_match
    tagged = "PSArips.com | MobLand.S02E01.1080p.10bit.WEBRip.6CH.x265.HEVC-PSA"
    assert extract_title(tagged) == "MobLand"
    assert titles_match(tagged, ["MobLand"], 2025)
    for name in ("[www.example.org] MobLand.S02E01.1080p", "(example.net) MobLand S02E01 720p",
                 "www.example.info - MobLand.S02E01.1080p", "example.to ~ MobLand.S02E01"):
        assert extract_title(name) == "MobLand", name
    # a release with nothing on the front is untouched, and so is a show named
    # like a domain: only a common site ending and a separator count
    assert strip_site_tag("MobLand.S02E01.1080p") == "MobLand.S02E01.1080p"
    assert extract_title("This.Is.Us.S01E01.1080p") == "This Is Us"
    assert strip_site_tag("This.Is.Us - S01E01") == "This.Is.Us - S01E01"
    # a tag is still a tag for the wrong show: it never makes a mismatch pass
    assert not titles_match("PSArips.com | Other.Show.S02E01.1080p", ["MobLand"], 2025)
