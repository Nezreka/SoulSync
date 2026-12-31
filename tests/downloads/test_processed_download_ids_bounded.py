"""processed_download_ids must stay bounded across long uptimes."""
import pytest

from core.runtime_state import MAX_PROCESSED_DOWNLOAD_IDS, _BoundedIdSet, processed_download_ids


def test_bounded_id_set_evicts_oldest_and_supports_set_ops():
    seen = _BoundedIdSet(3)
    for key in ("a", "b", "c"):
        seen.add(key)
    assert len(seen) == 3
    # Re-adding refreshes 'a' so 'b' becomes the oldest.
    seen.add("a")
    seen.add("d")
    assert len(seen) == 3
    assert "b" not in seen
    assert set(seen) == {"a", "c", "d"}

    seen.discard("missing")
    seen.remove("c")
    assert "c" not in seen
    with pytest.raises(KeyError):
        seen.remove("c")

    assert (seen - {"a"}) == {"d"}
    assert (seen | {"e"}) == {"a", "d", "e"}
    assert (seen & {"d", "z"}) == {"d"}
    assert (seen ^ {"a", "z"}) == {"d", "z"}

    seen.update(["f", "g", "h"])
    assert set(seen) == {"f", "g", "h"}

    seen.clear()
    assert len(seen) == 0


def test_runtime_processed_download_ids_is_bounded():
    assert isinstance(processed_download_ids, _BoundedIdSet)
    assert processed_download_ids._maxsize == MAX_PROCESSED_DOWNLOAD_IDS
