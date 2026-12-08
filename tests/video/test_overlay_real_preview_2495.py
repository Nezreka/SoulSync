"""#2495: a preview on real titles uses their own data.

the gallery card and the filmstrip filled every value a title didn't have
from representative samples, so The Office showed a 92% rotten tomatoes
badge it doesn't have. the filmstrip draws only a title's own values now
(as apply does); sample values are a choice, and the gallery keeps them."""
from types import SimpleNamespace

import pytest

from core.video.overlays import compositor, service


@pytest.fixture()
def seen(monkeypatch):
    got = []
    engine = SimpleNamespace(poster_options=lambda kind, tmdb_id: [{"thumb": "http://x/p.jpg"}])
    monkeypatch.setattr("core.video.enrichment.engine.get_video_enrichment_engine", lambda: engine)
    monkeypatch.setattr(service, "_fetch_external", lambda url: b"poster")
    monkeypatch.setattr(compositor, "render_overlay", lambda base, definition, values: got.append(values) or b"jpg")
    return got


class Db:
    def overlay_sample_data(self, kind, item_id):
        return {"title": "The Office", "rt": None, "imdb": 9.0, "status": "Ended"}

    def random_overlay_preview_items(self, n):
        return [{"kind": "show", "id": 1, "tmdb_id": 2316, "title": "The Office"}]

    def random_overlay_preview_item(self):
        return self.random_overlay_preview_items(1)[0]


def test_the_filmstrip_draws_only_what_the_title_has(seen):
    frames = service.preview_filmstrip(Db(), {"layers": []}, 1)
    assert frames and frames[0]["real_only"] is True
    assert seen[0]["rt"] is None and seen[0]["imdb"] == 9.0


def test_sample_values_are_still_there_to_show_off_a_design(seen):
    service.preview_filmstrip(Db(), {"layers": []}, 1, real_only=False)
    assert seen[0]["rt"] == compositor._THUMB_SAMPLE["rt"]
    # the title's own values still win
    assert seen[0]["imdb"] == 9.0 and seen[0]["status"] == "Ended"


def test_the_gallery_card_keeps_sample_values(seen):
    service.preview_thumbnail(Db(), {"layers": []})
    assert seen[0]["rt"] == compositor._THUMB_SAMPLE["rt"]
