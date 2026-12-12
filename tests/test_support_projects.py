"""the support sheet's download buttons: the newest stable release of the
player app and the browser companion, with the files they ship"""

from core.update_check import latest_download


def _rel(tag, assets=(), draft=False, prerelease=False):
    return {
        "tag_name": tag,
        "draft": draft,
        "prerelease": prerelease,
        "published_at": "2026-12-06T00:40:00Z",
        "html_url": f"https://github.com/x/y/releases/tag/{tag}",
        "assets": [{"name": n, "browser_download_url": f"https://dl/{n}"} for n in assets],
    }


def test_newest_stable_release_and_its_apk():
    got = latest_download(
        [
            _rel("v0.8.0", ["SoulSync-Player-0.8.0.apk"], draft=True),
            _rel("v0.8.0-beta", ["SoulSync-Player-0.8.0-beta.apk"], prerelease=True),
            _rel("v0.7.9", ["SoulSync-Player-0.7.9.apk", "notes.txt"]),
            _rel("v0.7.8", ["SoulSync-Player-0.7.8.apk"]),
        ],
        (".apk",),
    )
    assert got["version"] == "0.7.9"
    assert got["files"] == {".apk": "https://dl/SoulSync-Player-0.7.9.apk"}
    assert got["release_url"].endswith("/v0.7.9")


def test_companion_zips_by_browser():
    got = latest_download(
        [_rel("v0.3.0", ["soulsync-extension-0.3.0-chrome.zip", "soulsync-extension-0.3.0-firefox.zip"])],
        ("-chrome.zip", "-firefox.zip"),
    )
    assert got["files"] == {
        "-chrome.zip": "https://dl/soulsync-extension-0.3.0-chrome.zip",
        "-firefox.zip": "https://dl/soulsync-extension-0.3.0-firefox.zip",
    }


def test_nothing_published_and_a_release_without_files():
    assert latest_download([], (".apk",)) is None
    assert latest_download([_rel("v1", draft=True)], (".apk",)) is None
    bare = latest_download([_rel("1.0.0")], (".apk",))
    assert bare["version"] == "1.0.0" and bare["files"] == {}
