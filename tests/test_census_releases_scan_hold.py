"""The Navidrome census only reads Navidrome (hours on a 250k-album library):
the background workers paused for the update's database writes run meanwhile,
and are paused again before the update writes."""

from core import background_pause
from core import database_update_worker as duw


class _Worker:
    def __init__(self):
        self.held = False

    def hold_for_foreground(self):
        self.held = True

    def release_foreground(self):
        self.held = False


def test_the_hold_is_dropped_during_the_read_and_taken_back():
    background_pause._reset_for_tests()
    w = _Worker()
    background_pause.register_workers(lambda: {"repair": w})
    background_pause.hold("database scan")
    assert w.held
    seen = []
    released = duw._release_scan_hold()
    seen.append(w.held)
    if released:
        duw._retake_scan_hold()
    assert released and seen == [False] and w.held
    assert background_pause.holders() == {"database scan": 1}
    background_pause.release("database scan")
    assert not w.held
    background_pause._reset_for_tests()


def test_without_a_hold_nothing_changes():
    background_pause._reset_for_tests()
    assert duw._release_scan_hold() is False
    assert background_pause.holders() == {}


def test_another_reason_keeps_the_workers_paused():
    background_pause._reset_for_tests()
    w = _Worker()
    background_pause.register_workers(lambda: {"repair": w})
    background_pause.hold("database scan")
    background_pause.hold("playlist sync")
    assert duw._release_scan_hold() is True
    assert w.held  # the sync still needs them quiet
    duw._retake_scan_hold()
    background_pause.release("playlist sync")
    background_pause.release("database scan")
    assert not w.held
    background_pause._reset_for_tests()
