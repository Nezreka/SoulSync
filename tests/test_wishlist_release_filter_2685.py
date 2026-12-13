"""#2685: a scheduled Process Wishlist run can retry only some release types"""
from core.wishlist import release_filter as RF


class _Cfg:
    def __init__(self, **values):
        self.values = values

    def get(self, key, default=None):
        return self.values.get(key, default)


def _track(name, album, total, album_type="album"):
    return {"spotify_data": {"name": name, "album": {"name": album, "total_tracks": total,
                                                     "album_type": album_type}}}


STUDIO = _track("Song", "Studio Album", 11)
EP = _track("Song", "An EP", 5, "single")
SINGLE = _track("Song", "Song", 1, "single")
CONCERT = _track("Song", "Live at Wembley", 14)
LIVE_BONUS = _track("Song (Live)", "Studio Album", 11)
BEST_OF = _track("Song", "Greatest Hits", 18, "compilation")


def test_everything_is_today_by_default():
    assert RF.rules_for(_Cfg()) is None
    kept, left = RF.split([STUDIO, SINGLE, CONCERT], None)
    assert len(kept) == 3 and left == {}


def test_the_reporters_example_albums_and_eps_without_live():
    cfg = _Cfg(**{"wishlist.auto_release_filter": "custom",
                  "wishlist.auto_release_rules": {"include_singles": False}})
    kept, left = RF.split([STUDIO, EP, SINGLE, CONCERT, LIVE_BONUS, BEST_OF], RF.rules_for(cfg))
    assert kept == [STUDIO, EP]
    assert left == {"singles": 1, "live": 2, "compilation": 1}


def test_the_watchlist_rules_can_be_followed():
    cfg = _Cfg(**{"wishlist.auto_release_filter": "watchlist", "watchlist.global_include_singles": False})
    kept, _ = RF.split([STUDIO, SINGLE], RF.rules_for(cfg))
    assert kept == [STUDIO]


def test_an_action_can_override_the_setting():
    cfg = _Cfg(**{"wishlist.auto_release_filter": "watchlist", "watchlist.global_include_singles": False})
    assert RF.rules_for(cfg, "all") is None
    assert RF.rules_for(_Cfg(), "custom")["include_singles"] is True


def test_an_unknown_release_size_is_never_judged_by_type():
    unknown = {"spotify_data": {"name": "Song", "album": {"name": "Something"}}}
    cfg = _Cfg(**{"wishlist.auto_release_filter": "custom",
                  "wishlist.auto_release_rules": {"include_albums": False, "include_eps": False,
                                                  "include_singles": False}})
    assert RF.why_left_out(unknown, RF.rules_for(cfg)) is None


def test_the_handler_passes_an_actions_own_choice():
    from core.automation.handlers.process_wishlist import auto_process_wishlist
    seen = {}

    class _Deps:
        def process_wishlist_automatically(self, **kw):
            seen.clear()
            seen.update(kw)

    auto_process_wishlist({"release_types": "watchlist"}, _Deps())
    assert seen["release_filter"] == "watchlist"
    auto_process_wishlist({"release_types": "default"}, _Deps())
    assert "release_filter" not in seen
