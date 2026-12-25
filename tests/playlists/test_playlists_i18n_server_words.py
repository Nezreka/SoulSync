"""The playlists page's server-side words follow the reader's language.

`source_state.words()` and the server-playlist endpoints used to build English
sentences themselves. They now go through `core.i18n.tr()` / the `common` and
`sync` catalogs, so English stays exactly as it was and Russian is complete.
"""

from core.i18n import translate


def test_source_problem_words_keep_their_english_and_get_russian():
    assert translate("en", "common.sourceProblem.deleted", name="Spotify") == "Deleted on Spotify"
    assert translate("en", "common.sourceProblem.signInAgain", name="Spotify") == (
        "Sign in to Spotify again"
    )
    assert translate("ru", "common.sourceProblem.deleted", name="Spotify") == (
        "Удалён: Spotify"
    )
    assert "Spotify" in translate("ru", "common.sourceProblem.signInAgain", name="Spotify")
    assert translate("ru", "common.sourceProblem.refused", name="Spotify") == (
        "Spotify не отдаёт свои песни"
    )
    assert translate("en", "common.sourceProblem.refusedDetail", name="Spotify").startswith(
        "Spotify only hands over playlists"
    )


def test_server_playlist_errors_are_translated():
    assert translate("en", "sync.server.notConnected", server="Plex") == "Plex isn't connected."
    assert translate("ru", "sync.server.notConnected", server="Plex") == "Plex не подключён."
    assert translate("en", "sync.server.noServerConfigured") == "No media server configured"
    assert translate("ru", "sync.server.noServerConfigured") == "Медиа-сервер не настроен"


def test_sync_catalog_holds_the_playlist_page():
    for lang in ("en", "ru"):
        assert translate(lang, "sync.mirrored.runtimeMinutes", minutes=34) == (
            "34 min" if lang == "en" else "34 мин"
        )
        assert translate(
            lang,
            "sync.library.summaryMissing_other" if lang == "en" else "sync.library.summaryMissing_many",
            count=19,
        ) == ("19 tracks missing" if lang == "en" else "отсутствует: 19 треков")
        assert translate(lang, "sync.playlist.play") == (
            "Play" if lang == "en" else "Воспроизвести"
        )
