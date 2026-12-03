"""a record label stored as a provider's object.

qobuz sends an album's label as {"name": ..., "id": ..., "albums_count": ...}.
the provider adapter str()'d it, so 11k albums' pages read
"{'name': 'The Lunar Group', 'id': ...". the adapter takes the name now, and a
startup repair turns the stored ones back into names."""

from __future__ import annotations

from core.library2.provider_adapters import _optional_text
from core.library2.schema import ensure_library_v2_schema, repair_object_labels
from tests import lib2_seed


def test_the_adapter_takes_a_named_objects_name():
    assert _optional_text({"name": "The Lunar Group", "id": 1, "albums_count": 3}) == "The Lunar Group"
    assert _optional_text([{"name": "Def Jam"}]) == "Def Jam"
    assert _optional_text("{int}erpret") == "{int}erpret"
    assert _optional_text({"id": 5}) is None
    assert _optional_text("") is None


def test_stored_objects_become_names_and_real_labels_stay(tmp_path):
    c = lib2_seed.row_conn(str(tmp_path / "labels.db"))
    ensure_library_v2_schema(c)
    lib2_seed.track(c, "Cal Scruby", "Rob The Bank", "Crown Vic", owned=True)
    lib2_seed.track(c, "Someone", "Other", "Song", owned=True)
    c.execute("UPDATE lib2_albums SET label = ? WHERE title = 'Rob The Bank'",
              ("{'name': 'The Lunar Group', 'id': 777752, 'albums_count': 695, 'slug': 'lunar'}",))
    c.execute("UPDATE lib2_albums SET label = '{int}erpret' WHERE title = 'Other'")
    assert repair_object_labels(c.cursor()) == 1
    labels = dict(c.execute("SELECT title, label FROM lib2_albums").fetchall())
    assert labels == {"Rob The Bank": "The Lunar Group", "Other": "{int}erpret"}
    # a second pass has nothing left
    assert repair_object_labels(c.cursor()) == 0
