"""The wishlist doesn't grab a file again that this title already refused at import."""

from __future__ import annotations

from core.automation.handlers.video_process_wishlist import apply_refused_releases


def test_a_release_refused_for_this_title_is_rejected_with_a_reason():
    cands = [{"username": "u1", "filename": "a.mkv", "accepted": True},
             {"username": "u2", "filename": "a.mkv", "accepted": True}]
    apply_refused_releases(cands, {("u1", "a.mkv")})
    assert cands[0]["accepted"] is False and "refused at import" in cands[0]["rejected"]
    assert cands[1]["accepted"] is True and "rejected" not in cands[1]


def test_no_refusals_leaves_candidates_alone():
    cands = [{"username": "u1", "filename": "a.mkv", "accepted": True}]
    assert apply_refused_releases(cands, set()) == cands and cands[0]["accepted"] is True


class _Db:
    def __init__(self):
        self.updates = []

    def update_video_download(self, dl_id, **kw):
        self.updates.append((dl_id, kw))


def test_refused_pairs_come_from_this_titles_import_failures(tmp_path):
    from database.video_database import VideoDatabase
    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    ep = '{"season": 0, "episode": 9}'
    db.record_download_history({"id": 1, "kind": "episode", "status": "import_failed",
                                "media_id": "2693", "search_ctx": ep, "source": "soulseek",
                                "username": "u1", "filename": "a.mkv"})
    db.record_download_history({"id": 2, "kind": "episode", "status": "completed",
                                "media_id": "2693", "search_ctx": ep, "source": "soulseek",
                                "username": "u2", "filename": "b.mkv"})
    db.record_download_history({"id": 3, "kind": "episode", "status": "import_failed",
                                "media_id": "2693", "search_ctx": '{"season": 0, "episode": 10}',
                                "source": "soulseek", "username": "u3", "filename": "c.mkv"})
    db.record_download_history({"id": 4, "kind": "movie", "status": "import_failed",
                                "media_id": "99", "source": "soulseek",
                                "username": "u4", "filename": "d.mkv"})
    assert db.refused_release_pairs("2693", 0, 9) == {("u1", "a.mkv")}
    assert db.refused_release_pairs(99) == {("u4", "d.mkv")}
    assert db.refused_release_pairs(None) == set()
