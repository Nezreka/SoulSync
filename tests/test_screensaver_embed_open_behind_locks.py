"""the apps' screensaver page holds nothing private (its scenes and art are
static files), but the launch pin and login gates refused it, so an app on a
server with a launch pin read the 401 as "no screensaver" and never showed
one. it's open behind both; everything else stays locked."""

from core.security.launch_lock import request_is_locked
from core.security.login_gate import login_request_is_blocked


def test_the_screensaver_page_is_open_behind_the_launch_pin():
    assert not request_is_locked('/player/screensaver-embed', 'GET', require_pin=True, pin_verified=False)
    assert request_is_locked('/player/screensaver-embed', 'POST', require_pin=True, pin_verified=False)
    assert request_is_locked('/api/weather', 'GET', require_pin=True, pin_verified=False)
    assert request_is_locked('/player', 'GET', require_pin=True, pin_verified=False)


def test_the_screensaver_page_is_open_behind_login():
    assert not login_request_is_blocked('/player/screensaver-embed', 'GET', require_login=True, authenticated=False)
    assert login_request_is_blocked('/api/weather', 'GET', require_login=True, authenticated=False)
