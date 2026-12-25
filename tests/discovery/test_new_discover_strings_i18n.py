"""the two #2947 Discover shelves speak the reader's language on the way out:
names, blurbs, reasons and facts are translated; the stored payload stays English
and song/artist/genre data is never touched."""

from __future__ import annotations

from contextlib import contextmanager

from flask import Flask, g

from core.discovery import moods
from core.personalized import sound_mixes

_APP = Flask("i18n-shelves")


@contextmanager
def _language(lang: str):
    with _APP.test_request_context("/"):
        g.soulsync_lang = lang
        yield


CARD = {
    "key": "sound_abc",
    "name": "Heavy Mixed Styles",
    "subtitle": "Depeche Mode, Avril Lavigne, Gorillaz and more",
    "about": "128 bpm · mostly 1990s",
    "styles": [],
    "cue": "Heavy",
    "style_title": None,
    "reason": "Because you play Noize MC and Wildways",
    "reason_lead": ["Noize MC", "Wildways"],
    "yours": True,
    "songs_in_group": 1337,
    "tracks": [],
}

STYLED = {**CARD, "name": "Warm House & Disco", "cue": "Warm", "styles": ["house", "disco"],
          "style_title": "House & Disco", "subtitle": "A and B and more", "about": "mostly 1990s"}


def test_a_sound_mix_speaks_russian_but_keeps_its_data():
    with _language("ru"):
        card = sound_mixes.localized([CARD])[0]
    assert card["name"] == "Тяжёлое · Разное"
    assert card["subtitle"] == "Depeche Mode, Avril Lavigne, Gorillaz и другие"
    assert card["about"] == "128 уд/мин · в основном 1990-е"
    assert card["reason"] == "Потому что вы слушаете Noize MC и Wildways"


def test_english_is_unchanged():
    with _language("en"):
        card = sound_mixes.localized([CARD])[0]
    assert card["name"] == CARD["name"]
    assert card["subtitle"] == CARD["subtitle"]
    assert card["about"] == CARD["about"]
    assert card["reason"] == CARD["reason"]


def test_a_styled_title_keeps_every_style():
    with _language("ru"):
        card = sound_mixes.localized([STYLED])[0]
    assert card["name"] == "Тёплое · House & Disco"
    assert card["subtitle"] == "A and B и другие"


def test_a_mood_mix_speaks_russian_and_the_payload_is_not_rewritten():
    payload = {"mixes": [{"key": "mood_chill", "name": "Chill",
                          "subtitle": "Downtempo, lo-fi and chillout"}]}
    with _language("ru"):
        out = moods.localized(payload)
    assert out["mixes"][0]["name"] == "Спокойное"
    assert out["mixes"][0]["subtitle"] == "Даунтемпо, lo-fi и чиллаут"
    assert payload["mixes"][0]["name"] == "Chill"


def _for_you(name, subtitle, spec):
    from core.personalized import for_you
    return {"key": "k", "name": name, "subtitle": subtitle, "i18n": spec}


def test_the_for_you_shelf_names_speak_russian_and_english_is_unchanged():
    from core.personalized import for_you
    cards = [
        _for_you("On Repeat", "What you can't stop playing right now", {"kind": "onRepeat"}),
        _for_you("Best of Noize MC", "Their biggest songs, and the ones you play most",
                 {"kind": "bestOf", "artist": "Noize MC"}),
        _for_you("90s Shoegaze", "More of where A and B came from",
                 {"kind": "era", "decade": 1990, "genre": "Shoegaze", "names": ["A", "B"]}),
        _for_you("Monday morning", "What you play on Monday mornings: A and more",
                 {"kind": "moment", "day": 0, "period": "morning", "weekend": False,
                  "specific": True, "names": ["A"]}),
        _for_you("Weekend night", "What you play on weekend nights: A and more",
                 {"kind": "moment", "day": 5, "period": "night", "weekend": True,
                  "specific": False, "names": ["A"]}),
        _for_you("Admin + Alice", "A blend of what you and Alice play",
                 {"kind": "blend", "me": "Admin", "them": "Alice"}),
    ]
    with _language("en"):
        same = for_you.localized(cards)
    for before, after in zip(cards, same):
        assert after["name"] == before["name"] and after["subtitle"] == before["subtitle"]
    with _language("ru"):
        ru = for_you.localized(cards)
    assert ru[0]["name"] == "На повторе"
    assert ru[1]["name"] == "Лучшее: Noize MC"
    assert ru[2]["name"] == "90-е · Shoegaze"
    assert ru[2]["subtitle"] == "Ещё больше в духе A и B"
    assert ru[3]["name"] == "Понедельник: утро"
    assert ru[3]["subtitle"] == "Что вы слушаете в это время: A и другие"
    assert ru[4]["name"] == "Выходные: ночь"
    assert ru[5]["subtitle"] == "Смесь того, что слушаете вы и Alice"
    assert cards[0]["name"] == "On Repeat"  # the payload itself stays as it was
    assert "i18n" not in ru[0] and "i18n" not in same[0]


def test_for_you_localized_names_a_language_without_a_request():
    from core.personalized import for_you
    card = _for_you("Blend", "A blend of what you and Someone play",
                    {"kind": "blend", "me": "You", "them": "Someone"})
    out = for_you.localized([card], lang="ru")[0]
    assert out["name"] == "Вы + Кто-то"
    assert out["subtitle"] == "Смесь того, что слушаете вы и Кто-то"
    assert card["i18n"]["kind"] == "blend"  # the input card is not touched


def test_for_you_leaves_old_or_unknown_cards_alone():
    from core.personalized import for_you
    old = {"key": "x", "name": "Old", "subtitle": "Old sub"}
    odd = {"key": "y", "name": "Odd", "subtitle": "Odd sub", "i18n": {"kind": "nope"}}
    out = for_you.localized([old, odd], lang="ru")
    assert [(c["name"], c["subtitle"]) for c in out] == [("Old", "Old sub"), ("Odd", "Odd sub")]
    assert "i18n" not in out[0] and "i18n" not in out[1]


def test_an_era_without_names_gets_the_empty_subtitle():
    from core.personalized import for_you
    card = _for_you("90s Rock", "What you have of it",
                    {"kind": "era", "decade": 1990, "genre": "Rock", "names": []})
    assert for_you.localized([card], lang="ru")[0]["subtitle"] == "То, что у вас есть из этого"
    assert for_you.localized([card], lang="en")[0]["subtitle"] == "What you have of it"
