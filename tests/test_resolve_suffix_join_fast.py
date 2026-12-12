"""A path stored under another mount resolves by an exact suffix join, before
the confusable-folding scan lists and folds the library root (a scan's tag read
of 22k new tracks ran at ~37 tracks a minute on a 40k-artist root)."""

import web_server as ws


def _setup(tmp_path, monkeypatch):
    transfer = tmp_path / "Transfer"
    (transfer / "Artist's Name" / "Album").mkdir(parents=True)
    (transfer / "Artist's Name" / "Album" / "01 - Song.flac").write_bytes(b"x")
    for n in range(50):
        (transfer / f"Other {n}").mkdir()
    values = {"soulseek.transfer_path": str(transfer), "soulseek.download_path": str(tmp_path / "none"),
              "library.music_paths": []}
    monkeypatch.setattr(ws.config_manager, "get", lambda key, default=None: values.get(key, default))
    monkeypatch.setattr(ws, "docker_resolve_path", lambda p: p)
    return transfer


def test_a_path_from_another_mount_resolves_without_folding(tmp_path, monkeypatch):
    transfer = _setup(tmp_path, monkeypatch)
    import core.library.path_resolve as pr
    folded = []
    real = pr.fold_confusables
    monkeypatch.setattr(pr, "fold_confusables", lambda s: folded.append(s) or real(s))

    got = ws._resolve_library_file_path("/mnt/music/Artist's Name/Album/01 - Song.flac")

    assert got == str(transfer / "Artist's Name" / "Album" / "01 - Song.flac")
    assert folded == []


def test_a_typographic_apostrophe_still_resolves_by_folding(tmp_path, monkeypatch):
    transfer = _setup(tmp_path, monkeypatch)
    got = ws._resolve_library_file_path("/mnt/music/Artist’s Name/Album/01 - Song.flac")
    assert got == str(transfer / "Artist's Name" / "Album" / "01 - Song.flac")
