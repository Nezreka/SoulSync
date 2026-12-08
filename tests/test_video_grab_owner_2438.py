"""#2438: an automatic grab of a member's wish records that member, so their
Downloads shows the movie their request is fetching."""
from core.automation.handlers import video_process_wishlist as VW


def test_an_automatic_grab_records_whose_wish_it_is(monkeypatch):
    monkeypatch.setattr(VW, "search_context", lambda item, media_type: {"title": "Dune", "year": 2021, "scope": "movie"})
    monkeypatch.setattr(VW, "_library_profile", lambda item: 1)
    item = {"tmdb_id": 438631, "profile_id": 3, "title": "Dune", "quality_profile_id": 2}
    best = {"source": "torrent", "title": "Dune.2021.1080p", "size_bytes": 1}
    rec = VW.build_download_record(item, best, [best], media_type="movie", target_dir="/x", query="Dune 2021")
    assert rec["profile_id"] == 3
