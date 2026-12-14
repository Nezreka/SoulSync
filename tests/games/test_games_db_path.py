"""#2708: where the games db goes when no path is passed."""

from database import games_database
from database.games_database import default_path


def test_explicit_env_wins(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GAMES_DATABASE_PATH", "/x/games.db")
    monkeypatch.setenv("DATABASE_PATH", "/app/data/music_library.db")
    assert default_path() == "/x/games.db"


def test_new_install_goes_beside_the_music_db(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GAMES_DATABASE_PATH", raising=False)
    monkeypatch.setenv("DATABASE_PATH", "/app/data/music_library.db")
    assert default_path().replace("\\", "/") == "/app/data/games_library.db"


def test_an_existing_db_at_the_old_default_is_kept(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "database").mkdir()
    (tmp_path / "database" / "games_library.db").write_bytes(b"")
    monkeypatch.delenv("GAMES_DATABASE_PATH", raising=False)
    monkeypatch.setenv("DATABASE_PATH", "/app/data/music_library.db")
    assert default_path() == games_database._DEFAULT_DB_PATH


def test_no_env_at_all_uses_the_old_default(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GAMES_DATABASE_PATH", raising=False)
    monkeypatch.delenv("DATABASE_PATH", raising=False)
    assert default_path() == games_database._DEFAULT_DB_PATH


def test_the_image_sets_the_games_path_in_the_data_volume():
    from pathlib import Path

    dockerfile = (Path(__file__).resolve().parents[2] / "Dockerfile").read_text(encoding="utf-8")
    assert "ENV GAMES_DATABASE_PATH=/app/data/games_library.db" in dockerfile


def _app_whose_db_cannot_open(monkeypatch, error):
    import sqlite3

    from flask import Flask, g

    import api.games as games_api_pkg
    from api.games import create_games_blueprint

    def _boom():
        raise sqlite3.OperationalError(error)

    monkeypatch.setattr(games_api_pkg, "get_games_library", _boom)
    app = Flask(__name__)
    app.secret_key = "test"

    @app.before_request
    def _profile():
        g.profile_id = 1
        g.is_admin = True

    app.register_blueprint(create_games_blueprint(), url_prefix="/api/games")
    return app.test_client()


def test_an_unopenable_db_says_what_to_fix(monkeypatch):
    client = _app_whose_db_cannot_open(monkeypatch, "unable to open database file")
    res = client.get("/api/games/setup")
    assert res.status_code == 503
    body = res.get_json()
    assert body["code"] == "games_db_unavailable"
    assert "GAMES_DATABASE_PATH" in body["error"]


def test_other_sqlite_errors_are_not_dressed_up(monkeypatch):
    client = _app_whose_db_cannot_open(monkeypatch, "database is locked")
    res = client.get("/api/games/setup")
    assert res.status_code == 500
