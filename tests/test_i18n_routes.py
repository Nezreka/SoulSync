"""The i18n routes, and the leak that used to let one profile's pack out.

The routes are thin, which is exactly why they were not covered: the download
route wrote a file to disk on every GET, `profiles/` showed up as a language, and
a personal pack could reach another profile through the merge cache. Each is a
test here, against a config directory of the test's own.
"""

from __future__ import annotations

import gzip
import json
import re
from pathlib import Path

import pytest

web_server = pytest.importorskip("web_server")

from api import i18n as i18n_api  # noqa: E402
from core import i18n, profile_context  # noqa: E402


class _Config:
    """Only `config_path` is touched: the api resolves the folder from its parent."""

    def __init__(self, folder: Path) -> None:
        self.config_path = folder / "config.json"


class _Database:
    def __init__(self, languages: dict[int, str]) -> None:
        self.languages = languages

    def get_profile(self, profile_id: int):
        return {"id": profile_id, "language": self.languages.get(profile_id)}


@pytest.fixture
def config(tmp_path: Path):
    (tmp_path / "config.json").write_text("{}", encoding="utf-8")
    i18n_api.configure(
        config_manager=_Config(tmp_path),
        get_database=lambda: _Database({1: "ru", 2: "en"}),
    )
    i18n.invalidate()
    yield tmp_path
    i18n.invalidate()


@pytest.fixture
def client():
    return web_server.app.test_client()


def _as(client, profile_id: int):
    with client.session_transaction() as session:
        session.clear()
        session["profile_id"] = profile_id
    return client


def _word_in(monkeypatch, database: Path, said_by_the_browser: str) -> str:
    """the language an answer's words come in, as a route asks for it"""
    monkeypatch.setenv("DATABASE_PATH", str(database))
    monkeypatch.setattr(web_server, "get_current_profile_id", lambda: 1)
    with web_server.app.test_request_context(
            "/", headers={"Cookie": f"soulsync_lang={said_by_the_browser}"}):
        return i18n.request_language()


def test_a_word_is_no_reason_to_open_the_database(tmp_path, monkeypatch):
    """a refused restore looked up its language, which opened the database it
    had just promised not to touch, and upgraded it"""
    database = tmp_path / "music_library.db"
    assert _word_in(monkeypatch, database, "ru") == "ru"
    assert not database.exists()


def test_an_open_database_says_the_profiles_language(tmp_path, monkeypatch):
    from database.music_database import close_database, get_database
    database = tmp_path / "music_library.db"
    monkeypatch.setenv("DATABASE_PATH", str(database))
    try:
        with get_database()._get_connection() as conn:
            conn.execute("UPDATE profiles SET language = 'ru' WHERE id = 1")
        assert _word_in(monkeypatch, database, "en") == "ru"
    finally:
        close_database()


def _ru_pack(**pages) -> dict:
    return {"language": "ru", "namespaces": {"nav": {"library": {"title": "Библиотека"}}}, **pages}


def test_catalog_returns_the_merged_tree(config, client):
    response = _as(client, 1).get("/api/i18n/catalog?lang=ru")
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["language"] == "ru"
    assert payload["resources"]["nav"]["library"]["title"] == "Библиотека"
    assert payload["profile_language"] == "ru"


def test_catalog_falls_back_for_an_unknown_tag(config, client):
    payload = _as(client, 1).get("/api/i18n/catalog?lang=xx-YY").get_json()
    assert payload["language"] == "en"


def test_download_leaves_nothing_on_disk(config, client):
    """It used to write .export-<lang>.json into the mounted config volume."""
    before = {p for p in config.rglob("*")}
    for _ in range(2):
        response = _as(client, 1).get("/api/i18n/ru/download")
        assert response.status_code == 200
        # a downloaded file round-trips: the section keeps its own root
        body = json.loads(response.get_data(as_text=True))
        assert "Библиотека" in json.dumps(body["namespaces"]["nav"], ensure_ascii=False)
    assert {p for p in config.rglob("*")} == before


def test_profiles_folder_is_not_a_language(config, client):
    """`config/i18n/profiles/<id>/<lang>/` sits next to the language folders."""
    personal = i18n.personal_root(1, config) / "ru"
    personal.mkdir(parents=True)
    (personal / "nav.json").write_text(
        json.dumps({"nav": {"library": {"title": "Личное"}}}), encoding="utf-8"
    )
    codes = [pack["code"] for pack in client.get("/api/i18n/languages").get_json()["packs"]]
    assert "profiles" not in codes
    assert "ru" in codes


def test_a_personal_pack_stays_with_its_profile(config):
    """The merge cache is shared; copy-on-insert is what keeps it shared safely."""
    personal = i18n.personal_root(2, config) / "ru"
    personal.mkdir(parents=True)
    (personal / "nav.json").write_text(
        json.dumps({"nav": {"library": {"title": "Только для второго"}}}), encoding="utf-8"
    )
    i18n.invalidate()

    assert i18n.translate("ru", "nav.library.title", 2, config) == "Только для второго"
    # profile 1 and anonymous: the shipped Russian, not the second profile's text
    assert i18n.translate("ru", "nav.library.title", 1, config) == "Библиотека"
    assert i18n.translate("ru", "nav.library.title", None, config) == "Библиотека"
    # and reading one must not have written into the cache the other reads
    assert i18n.translate("ru", "nav.library.title", 1, config) == "Библиотека"


def test_a_pack_on_disk_is_picked_up_without_a_restart(config, client):
    i18n_api.configure(
        config_manager=_Config(config), get_database=lambda: _Database({1: "ru"})
    )
    response = _as(client, 1).post(
        "/api/i18n/upload",
        json={
            "language": "de",
            "namespaces": {"nav": {"library": {"title": "Bibliothek"}}},
            "_filename": "de.json",
        },
    )
    assert response.status_code == 200, response.get_data(as_text=True)
    assert "de" in i18n.available_languages(config)
    assert i18n.translate("de", "nav.library.title", None, config) == "Bibliothek"


def test_a_downloaded_pack_uploads_back_whole(config, client):
    """The settings sections keep the root the download gave them.

    `settings.appearance.json` carries `settings`, not `settings.appearance`. The
    upload wrapped a downloaded section in its whole dotted name, so all 13
    settings files (8 373 keys) missed the catalog and a complete pack came back
    at 71% coverage.
    """
    downloaded = _as(client, 1).get("/api/i18n/en/download")
    assert downloaded.status_code == 200
    bundle = json.loads(downloaded.get_data(as_text=True))

    uploaded = _as(client, 1).post(
        "/api/i18n/upload",
        json={"language": "en", "namespaces": bundle["namespaces"], "_filename": "de.json"},
    )
    assert uploaded.status_code == 200, uploaded.get_data(as_text=True)
    assert uploaded.get_json()["coverage"] == 1.0
    assert i18n.translate("de", "settings.page.headings.apiKeys", None, config) == "API keys"
    written = json.loads(
        (config / "i18n" / "de" / "settings.appearance.json").read_text(encoding="utf-8")
    )
    assert list(written) == ["settings"]
    assert "appearance" in written["settings"]


def test_a_hand_written_settings_section_gets_the_dotted_root(config):
    """A section written by hand has no root; for `settings.page` that is
    `{"settings": {"page": {...}}}` — the root is the first segment only."""
    i18n.write_namespace(
        "de", "settings.page", {"headings": {"apiKeys": "API-Schlüssel"}}, config_dir=config
    )
    written = json.loads(
        (config / "i18n" / "de" / "settings.page.json").read_text(encoding="utf-8")
    )
    assert written == {"settings": {"page": {"headings": {"apiKeys": "API-Schlüssel"}}}}
    assert (
        i18n.translate("de", "settings.page.headings.apiKeys", None, config) == "API-Schlüssel"
    )


def test_a_hand_written_server_section_has_a_settings_key_of_its_own(config):
    """`settings.server` holds a `settings` key, which is no root."""
    flat = {"settings": {"title": "Server"}, "other": {"title": "Anderes"}}
    i18n.write_namespace("de", "settings.server", flat, config_dir=config)
    written = json.loads((config / "i18n" / "de" / "settings.server.json").read_text(encoding="utf-8"))
    assert written == {"settings": {"server": flat}}


def test_a_pack_stored_by_380_reads_right_without_a_new_upload(config):
    """3.8.0 wrote the dotted name around a downloaded section."""
    (config / "i18n" / "de").mkdir(parents=True, exist_ok=True)
    page = {"settings": {"page": {"headings": {"apiKeys": "API-Schlüssel"}}}}
    (config / "i18n" / "de" / "settings.page.json").write_text(
        json.dumps({"settings.page": page}), encoding="utf-8")
    i18n.invalidate()
    assert i18n.translate("de", "settings.page.headings.apiKeys", None, config) == "API-Schlüssel"


def test_upload_refuses_a_non_admin(config, client, monkeypatch):
    monkeypatch.setattr(profile_context, "is_admin_request", lambda: False)
    response = _as(client, 1).post(
        "/api/i18n/upload",
        json={"language": "de", "namespaces": {"nav": {}}, "_filename": "de.json"},
    )
    assert response.status_code == 403
    assert not (config / "i18n" / "de").exists()


def test_interpolation_keeps_double_braces(config):
    """`str.format` turned a catalog's `{{size}}` into `{size}`."""
    assert i18n.translate("ru", "shell.folder.gbFree", None, config, size="2.5") == "2.5 ГБ свободно"


def test_pt_br_survives_a_round_trip(config):
    """It uploaded but could not be picked, because the tag was lowercased."""
    folder = config / "i18n" / "pt-BR"
    folder.mkdir(parents=True)
    (folder / "nav.json").write_text(
        json.dumps({"nav": {"library": {"title": "Biblioteca"}}}), encoding="utf-8"
    )
    for requested in ("pt-BR", "pt_br", "PT-br"):
        assert i18n.resolve_language(requested, config) == "pt-BR"


def test_a_cached_tree_cannot_be_written_through(config):
    """Caching merged() handed every reader one object; one write changed them all."""
    tree = i18n.merged("ru", None, config)
    with pytest.raises(TypeError):
        tree["nav"]["library"]["title"] = "changed by a caller"  # type: ignore[index]
    assert i18n.translate("ru", "nav.library.title", None, config) == "Библиотека"
    # the copies that leave as data stay free to edit, and stay independent
    exported = i18n.merged_for_export("ru", None, config)
    exported["namespaces"]["nav"]["nav"]["library"]["title"] = "edited export"
    assert i18n.translate("ru", "nav.library.title", None, config) == "Библиотека"


def test_invalidate_reaches_every_cache(config):
    """A rewrite in the same mtime tick and size leaves the layer stamp unchanged."""
    import os

    folder = config / "i18n" / "ru"
    folder.mkdir(parents=True)
    pack = folder / "nav.json"
    pack.write_text(json.dumps({"nav": {"library": {"title": "Один"}}}), encoding="utf-8")
    assert i18n.translate("ru", "nav.library.title", None, config) == "Один"

    tick = pack.stat()
    pack.write_text(json.dumps({"nav": {"library": {"title": "Два!"}}}), encoding="utf-8")
    os.utime(pack, ns=(tick.st_atime_ns, tick.st_mtime_ns))
    i18n.invalidate()
    assert i18n.translate("ru", "nav.library.title", None, config) == "Два!"


def test_removing_an_unknown_tag_removes_nothing(config, client):
    """resolve_language answers English for a typo; the route used to delete it."""
    folder = config / "i18n" / "en"
    folder.mkdir(parents=True)
    (folder / "nav.json").write_text(
        json.dumps({"nav": {"library": {"title": "Our Library"}}}), encoding="utf-8"
    )
    response = _as(client, 1).delete("/api/i18n/xx-typo")
    assert response.status_code == 404
    assert (folder / "nav.json").is_file()


def _pack(config: Path, title: str) -> None:
    folder = config / "i18n" / "ru"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "nav.json").write_text(
        json.dumps({"nav": {"library": {"title": title}}}, ensure_ascii=False), encoding="utf-8"
    )
    i18n.invalidate()


@pytest.fixture
def russian(config, monkeypatch):
    monkeypatch.setattr(web_server, "_i18n_config_dir", lambda: config)
    monkeypatch.setattr(web_server, "_shell_language", lambda: "ru")
    return config


def _words_script(page: str) -> str:
    return re.search(r'<script src="(/static/i18n/[^"]+)"></script>', page).group(1)


def _words(body: bytes) -> dict:
    text = body.decode("utf-8")
    assert text.startswith("window.__I18N__ = ") and text.endswith(";\n")
    return json.loads(text[len("window.__I18N__ = "):-2])


def test_a_page_names_its_words_instead_of_carrying_them(russian, client):
    _pack(russian, "Моя особенная библиотека")
    page = client.get("/").get_data(as_text=True)
    assert "window.__I18N__ =" not in page
    address = _words_script(page)
    # everything after it reads the words, so it's a plain script before the others
    assert page.index(address) < page.index("i18n.js?v=")

    said = client.get(address)
    assert said.status_code == 200 and said.mimetype == "application/javascript"
    assert said.headers["Cache-Control"] == "public, max-age=31536000, immutable"
    words = _words(said.data)
    assert words["language"] == "ru"
    assert words["resources"]["nav"]["library"]["title"] == "Моя особенная библиотека"
    # the next page asks for the same one, so the browser asks for nothing
    assert _words_script(client.get("/").get_data(as_text=True)) == address


def test_the_words_are_there_before_anybody_signed_in(russian):
    from flask.testing import FlaskClient

    stranger = FlaskClient(web_server.app, web_server.app.response_class)
    name = i18n.page_script("ru", russian).name
    assert stranger.get(f"/static/i18n/{name}").status_code == 200


def test_a_changed_pack_is_a_new_name_and_the_old_one_still_works(russian, client):
    _pack(russian, "Раньше")
    before = _words_script(client.get("/").get_data(as_text=True))
    _pack(russian, "Теперь")
    after = _words_script(client.get("/").get_data(as_text=True))
    assert after != before
    # a page that was open or on its way gets words, and doesn't keep them under
    # a name that says something else
    late = client.get(before)
    assert late.headers["Cache-Control"] == "no-store"
    assert _words(late.data)["resources"]["nav"]["library"]["title"] == "Теперь"


@pytest.mark.parametrize("encoding,unpack", [("gzip", gzip.decompress), ("identity", bytes)])
def test_the_words_come_packed_once(russian, client, encoding, unpack):
    script = i18n.page_script("ru", russian)
    said = client.get(f"/static/i18n/{script.name}", headers={"Accept-Encoding": encoding})
    assert said.headers.get("Content-Encoding", "identity") == encoding
    assert "Accept-Encoding" in said.headers["Vary"]
    assert unpack(said.data) == script.body
    assert script.packed("gzip") is script.packed("gzip")


@pytest.mark.parametrize("name", ["ru.js", "ru-xyz.js", "..%2Fru-0123456789abcdef.js", "ru-0123456789abcdef.json"])
def test_anything_else_there_is_no_words_file(russian, client, name):
    assert client.get(f"/static/i18n/{name}").status_code == 404
