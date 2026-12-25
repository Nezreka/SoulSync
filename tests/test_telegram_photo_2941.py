"""#2941: the cover as a real telegram photo, and what kind of release it is."""

import pytest

import core.notify.channels as channels
from core.notify.variables import new_release_vars
from core.video import download_events, notifications

COVER = "https://i.example/k.jpg"
STEP = {"bot_token": "999:SECRETBOTTOKEN", "chat_id": "42", "send_photo": True,
        "message": "New: {artist} - {releases} ({release_type}) - {image_url}"}
SAID = {"artist": "Itro", "releases": "Homecoming", "release_type": "Single", "image_url": COVER}


class _Resp:
    def __init__(self, status=200, headers=None, body=b""):
        self.status_code, self.headers, self._body = status, headers or {}, body
        self.text = "" if status == 200 else "Bad Request: failed to get HTTP URL content"

    def json(self):
        return {"ok": self.status_code == 200}

    def iter_content(self, _size):
        yield self._body

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False


@pytest.fixture()
def telegram(monkeypatch):
    calls, answers = [], []

    def post(url, **kw):
        kw.pop("timeout", None)
        calls.append((url.rsplit("/", 1)[1], kw))
        return _Resp(answers.pop(0) if answers else 200)
    monkeypatch.setattr(channels.requests, "post", post)
    monkeypatch.setattr(channels.requests, "get",
                        lambda url, **kw: _Resp(200, {"Content-Type": "image/jpeg"}, b"JPG"))
    return calls, answers


def test_the_cover_arrives_as_a_photo_with_the_message_under_it(telegram):
    calls, _ = telegram
    channels.send_telegram({**STEP, "thread_id": "7"}, SAID)
    assert calls == [("sendPhoto", {"json": {
        "chat_id": "42", "parse_mode": "HTML", "message_thread_id": 7, "photo": COVER,
        "caption": "New: Itro - Homecoming (Single)"}})]


def test_a_step_that_never_asked_for_a_photo_sends_what_it_always_did(telegram):
    calls, _ = telegram
    old = {k: v for k, v in STEP.items() if k != "send_photo"}
    channels.send_telegram(old, SAID)
    channels.send_telegram(STEP, {**SAID, "image_url": ""})            # nothing to show
    channels.send_telegram(STEP, {**SAID, "image_url": "/covers/1"})   # nor anything others can open
    assert [c[0] for c in calls] == ["sendMessage"] * 3
    assert calls[0][1]["json"] == {"chat_id": "42", "parse_mode": "HTML",
                                   "text": f"New: Itro - Homecoming (Single) - {COVER}"}


def test_a_cover_telegram_cant_open_is_uploaded(telegram):
    calls, answers = telegram
    answers[:] = [400]
    channels.send_telegram(STEP, {**SAID, "image_url": "http://192.168.1.5/cover"})
    assert [c[0] for c in calls] == ["sendPhoto", "sendPhoto"]
    assert calls[1][1]["files"] == {"photo": ("cover", b"JPG", "image/jpeg")}
    assert calls[1][1]["data"]["caption"] == "New: Itro - Homecoming (Single)"


def test_a_members_note_never_fetches_from_the_home_network(telegram, monkeypatch):
    calls, answers = telegram
    answers[:] = [400]
    monkeypatch.setattr(channels.requests, "get", lambda *a, **k: pytest.fail("fetched a private address"))
    channels.send_telegram(STEP, {**SAID, "image_url": "http://192.168.1.5/cover"}, guard=True)
    assert [c[0] for c in calls] == ["sendPhoto", "sendMessage"]


def test_the_note_still_goes_out_when_no_photo_can(telegram, monkeypatch):
    calls, answers = telegram
    answers[:] = [400]
    monkeypatch.setattr(channels.requests, "get", lambda url, **kw: _Resp(200, {"Content-Type": "text/html"}, b"<p>"))
    channels.send_telegram(STEP, SAID)
    assert [c[0] for c in calls] == ["sendPhoto", "sendMessage"]
    assert COVER in calls[1][1]["json"]["text"]


def test_a_busy_telegram_is_tried_again_later_not_sent_as_text(telegram):
    calls, answers = telegram
    for status in (429, 502):
        answers[:] = [status]
        with pytest.raises(channels.NoteError) as said:
            channels.send_telegram(STEP, SAID)
        assert said.value.retry is True and "SECRETBOTTOKEN" not in str(said.value)
    assert [c[0] for c in calls] == ["sendPhoto", "sendPhoto"]


def test_a_message_too_long_for_a_caption_keeps_its_picture(telegram):
    calls, _ = telegram
    channels.send_telegram({**STEP, "message": "{tracks} {image_url}"}, {**SAID, "tracks": "x" * 1100})
    method, sent = calls[0]
    assert method == "sendMessage" and sent["json"]["text"] == "x" * 1100
    assert sent["json"]["link_preview_options"]["url"] == COVER


@pytest.mark.parametrize("template,under", [
    ("{image_url}\n{artist}", "Itro"), ("{artist} | {image_url}", "Itro"), ("{image_url}", ""),
    ("{artist}\n{image_url}\nbye", "Itro\n\nbye"), ("{artist}: new, {releases}", "Itro: new, Homecoming"),
])
def test_only_the_address_and_what_led_up_to_it_goes(telegram, template, under):
    calls, _ = telegram
    channels.send_telegram({**STEP, "message": template}, SAID)
    assert calls[0][1]["json"]["caption"] == under


def test_a_new_release_says_what_it_is():
    found = [{"track": "A", "album": "Homecoming", "type": "single", "image_url": COVER},
             {"track": "B", "album": "Kintsugi", "type": "album"}, {"track": "C", "album": "Kintsugi", "type": "album"},
             {"track": "D", "album": "Four", "type": "ep"}, {"track": "E", "album": "Old"}]
    said = new_release_vars(found)
    assert said["release_type"] == "Single, Album, EP"
    assert said["releases_typed"] == "Homecoming (Single), Kintsugi (Album), Four (EP), Old"
    assert said["releases"] == "Homecoming, Kintsugi, Four, Old"


@pytest.mark.parametrize("data,said", [
    ({"kind": "movie"}, "Movie"), ({"kind": "episode", "count": 1}, "Episode"),
    ({"kind": "episode", "count": 8}, "Episodes"), ({"kind": "show", "season": 2, "episode": 3}, "Episode"),
    ({"kind": "show", "season": 2}, "Season"), ({"kind": "show"}, "Show"), ({"kind": "youtube"}, "Video"),
    ({"kind": "channel"}, "Channel"), ({}, ""), ({"kind": "elsething"}, ""),
])
def test_a_video_event_says_what_it_is(monkeypatch, data, said):
    got = []
    monkeypatch.setattr(download_events, "_forwarders", [lambda t, d: got.append(d)])
    download_events.publish("video_download_completed", data)
    assert got[0].get("release_type", "") == said
    assert {k: v for k, v in got[0].items() if k != "release_type"} == data


def test_a_wish_carries_its_poster_and_which_episode(tmp_path, monkeypatch):
    from database.video_database import VideoDatabase
    got = []
    monkeypatch.setattr(download_events, "_forwarders", [lambda t, d: got.append((t, d))])
    db = VideoDatabase(str(tmp_path / "v.db"))
    db.add_movie_to_wishlist(603, "The Matrix", year=1999, poster_url="https://i.example/m.jpg")
    db.add_episodes_to_wishlist(1399, "Thrones", [{"season_number": 1, "episode_number": 2}],
                                poster_url="/library/poster/9")
    db.add_episodes_to_wishlist(1399, "Thrones", [{"season_number": 3, "episode_number": n} for n in (1, 2)])
    movie, one, more = (d for t, d in got if t == "video_wishlist_item_added")
    assert (movie["release_type"], movie["year"], movie["image_url"]) == ("Movie", 1999, "https://i.example/m.jpg")
    assert (one["release_type"], one["season"], one["episode"]) == ("Episode", 1, 2)
    assert "image_url" not in one        # a path of ours is no use to telegram
    assert (more["release_type"], more["season"], more["count"]) == ("Episodes", 3, 2) and "episode" not in more


def test_a_video_connection_shows_the_poster(telegram):
    calls, _ = telegram
    conn = {"type": "telegram", "token": "tok", "chat_id": "42", "name": "t"}
    assert notifications._send(conn, "video_wishlist_item_added",
                               {"title": "Heat", "year": 1995, "image_url": COVER}) == (True, "")
    assert calls[0][0] == "sendPhoto" and calls[0][1]["json"]["caption"].endswith("Heat (1995)")
