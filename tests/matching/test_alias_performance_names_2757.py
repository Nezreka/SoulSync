"""MusicBrainz links a person's performance names with "is person"
("performs as" / "performance name of"), not with aliases: Lena Raine
performs as Lena Chappelle. Verification should see both as the artist."""

from __future__ import annotations

from unittest.mock import MagicMock

from core.matching.audio_verification import Decision, evaluate
from core.musicbrainz_service import MusicBrainzService

LENA_RAINE = {  # get_artist(mbid, includes=['aliases', 'artist-rels']), trimmed
    "name": "Lena Raine", "sort-name": "Raine, Lena",
    "aliases": [{"name": "Lena Raine", "sort-name": "Raine, Lena", "type": "Artist name"}],
    "relations": [
        {"type": "is person", "direction": "forward", "artist": {"name": "Lena Chappelle"}},
        {"type": "is person", "direction": "forward", "artist": {"name": "Kuraine"}},
        {"type": "member of band", "direction": "forward", "artist": {"name": "pluswav"}},
    ],
}
TARIR = [{"title": "Tarir, The Forgotten City", "artist": "Lena Chappelle",
          "mbid": "154ad5cd-f06a-42ab-ab49-81e7af56cab8", "score": 0.97}]


def _service(payload):
    svc = MusicBrainzService.__new__(MusicBrainzService)
    svc.mb_client = MagicMock()
    svc.mb_client.get_artist = MagicMock(return_value=payload)
    return svc


def test_performance_names_count_as_the_artist():
    svc = _service(LENA_RAINE)
    names = svc.resolve_artist_aliases("raine-mbid")
    print("\naliases:", names)
    assert names == ["Lena Raine", "Raine, Lena", "Lena Chappelle", "Kuraine"]   # not the band
    assert "artist-rels" in svc.mb_client.get_artist.call_args.kwargs["includes"]
    out = evaluate("Tarir, the Forgotten City", "Lena Raine", TARIR,
                   fingerprint_score=0.97, aliases_provider=names)
    print("verdict:", out.decision, "|", out.reason)
    assert out.decision == Decision.PASS


def test_the_performance_name_finds_the_person_too():
    svc = _service({"name": "Lena Chappelle", "sort-name": "Chappelle, Lena", "aliases": [],
                    "relations": [{"type": "is person", "direction": "backward",
                                   "artist": {"name": "Lena Raine"}}]})
    assert svc.resolve_artist_aliases("chappelle-mbid") == ["Lena Chappelle", "Chappelle, Lena", "Lena Raine"]
