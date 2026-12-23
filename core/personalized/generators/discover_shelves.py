"""Discover's other lists as SoulSync Discovery playlists (#2566).

On Repeat, Repeat Rewind, the blends (core.personalized.for_you) and the mixes
of the hour, a style or an artist (core.personalized.moments), the mood
mixes (core.discovery.moods) and each Because You Listen To shelf
(core.discovery.bylt_store) only reached a music app as a one-off copy. as
kinds here they show under Playlists, Add playlist, SoulSync Discovery, and
the 24 hour Refresh Mirrored Playlists renews them like a Daily Mix.

each generator reads what Discover itself shows, so the playlist is the shelf:
the same build, the same blocklist, the same sharing rules for a blend (both
profiles share their listening, core.personalized.for_you.blend_partners).

Flow stays out on purpose: it's new on every call, which is radio, not a
playlist."""

from __future__ import annotations

from typing import Any, Dict, List

from core.personalized.specs import PlaylistKindSpec, get_registry
from core.personalized.types import PlaylistConfig, Track


def _database(deps: Any):
    db = getattr(deps, 'database', None) or (deps.get('database') if isinstance(deps, dict) else None)
    if db is None:
        raise RuntimeError("discover shelf generator deps missing `database`")
    return db


def _profile_id(deps: Any) -> int:
    fn = getattr(deps, 'get_current_profile_id', None) or (
        deps.get('get_current_profile_id') if isinstance(deps, dict) else None
    )
    try:
        return int(fn()) if callable(fn) else 1
    except (TypeError, ValueError):
        return 1


def _mix_track(t: Dict[str, Any]) -> Track:
    """the {name, artists, album, duration_ms} shape for you and moods use"""
    artists = t.get('artists') or []
    first = artists[0] if artists else {}
    artist = first.get('name', '') if isinstance(first, dict) else str(first)
    album = t.get('album') if isinstance(t.get('album'), dict) else {}
    images = album.get('images') or []
    cover = images[0].get('url') if images and isinstance(images[0], dict) else None
    rich = {k: v for k, v in t.items() if k not in ('owned', 'play_count')}
    return Track(
        track_name=t.get('name') or 'Unknown',
        artist_name=artist or 'Unknown',
        album_name=album.get('name', '') or '',
        album_cover_url=cover,
        duration_ms=int(t.get('duration_ms') or 0),
        track_data_json=rich,
        source=t.get('source'),
    )


def _card(cards: List[Dict[str, Any]], key: str):
    return next((c for c in cards if isinstance(c, dict) and c.get('key') == key), None)


# ── On Repeat, Repeat Rewind, blends ────────────────────────────────────────

FOR_YOU = 'for_you'
_FOR_YOU_FIXED = {'on_repeat': 'On Repeat', 'repeat_rewind': 'Repeat Rewind', 'moment': 'Right Now',
                  'rediscover': 'Rediscover', 'unplayed': 'Never Played'}
# blend_<profile> or best_<artist> -> the card's own name ('Ana + Sam'), filled when listed
_card_names: Dict[str, str] = {}


def _for_you_cards(deps: Any) -> List[Dict[str, Any]]:
    from core.personalized.for_you import build_for_you
    payload = build_for_you(_database(deps), _profile_id(deps), moments=False) or {}
    cards = [c for c in payload.get('mixes') or [] if isinstance(c, dict)]
    for c in cards:
        if str(c.get('key') or '').startswith('blend_') and c.get('name'):
            _card_names[c['key']] = c['name']
    return cards


def generate_for_you(deps: Any, variant: str, config: PlaylistConfig) -> List[Track]:
    from core.personalized import moments
    if moments.is_key(variant):
        # by its key, not off this week's shelf: a synced one keeps renewing
        # after the shelf has moved on
        card = moments.one(_database(deps), _profile_id(deps), variant)
        if card and variant not in _FOR_YOU_FIXED:
            _card_names[variant] = card['name']
    elif variant in _FOR_YOU_FIXED or variant.startswith('blend_'):
        # a blend whose partner stopped sharing isn't built any more: empty, and
        # the manager keeps nothing of theirs (the card is gone from Discover too)
        card = _card(_for_you_cards(deps), variant)
    else:
        raise ValueError(f"For You variant {variant!r} is no mix of Discover's")
    if not card:
        return []
    return [_mix_track(t) for t in card.get('tracks') or [] if isinstance(t, dict)][:config.limit]


def for_you_variants(deps: Any) -> List[str]:
    try:
        keys = [str(c.get('key') or '') for c in _for_you_cards(deps)]
    except Exception:  # noqa: BLE001 - the picker must still render
        return list(_FOR_YOU_FIXED)
    from core.personalized.moments import shown
    # these take seconds to make, so the ones Discover showed last
    more = shown(_database(deps), _profile_id(deps))
    _card_names.update({k: n for k, n in more.items() if k not in _FOR_YOU_FIXED})
    found = [k for k in keys if k in _FOR_YOU_FIXED or k.startswith('blend_')]
    return [*found, *(k for k in more if k not in found)] or list(_FOR_YOU_FIXED)


def for_you_label(variant: str) -> str:
    if variant in _FOR_YOU_FIXED:
        return _FOR_YOU_FIXED[variant]
    if variant in _card_names:
        return _card_names[variant]
    from core.personalized.moments import name_of
    return name_of(variant) or 'Blend'


# ── mood mixes ──────────────────────────────────────────────────────────────

MOOD = 'mood_mix'


def _mood_names() -> Dict[str, str]:
    from core.discovery.moods import MOODS
    return {m['key']: m['name'] for m in MOODS}


def generate_mood(deps: Any, variant: str, config: PlaylistConfig) -> List[Track]:
    if variant not in _mood_names():
        raise ValueError(f"Mood variant {variant!r} is not a mood")
    from core.discovery.moods import get_or_build_mood_mixes
    payload = get_or_build_mood_mixes(_database(deps), _profile_id(deps)) or {}
    card = _card(payload.get('mixes') or [], f'mood_{variant}')
    if not card:
        # too few tagged songs for this mood today
        return []
    return [_mix_track(t) for t in card.get('tracks') or [] if isinstance(t, dict)][:config.limit]


def mood_variants(deps: Any) -> List[str]:
    return list(_mood_names())


def mood_label(variant: str) -> str:
    return _mood_names().get(variant) or variant


# ── sound mixes ─────────────────────────────────────────────────────────────

SOUND = 'sound_mix'
# group id -> its name, filled when listed
_sound_names: Dict[str, str] = {}


def generate_sound(deps: Any, variant: str, config: PlaylistConfig) -> List[Track]:
    if not variant:
        raise ValueError("A sound mix needs a group")
    from core.personalized.sound_mixes import one
    # by its group, not off this week's shelf: a synced one keeps renewing
    # after the shelf has moved on
    card = one(_database(deps), _profile_id(deps), variant, localize=False)
    if not card:
        return []
    _sound_names[variant] = card['name']
    return [_mix_track(t) for t in card.get('tracks') or [] if isinstance(t, dict)][:config.limit]


def sound_variants(deps: Any) -> List[str]:
    try:
        from core.personalized.sound_mixes import get_or_build
        cards = get_or_build(_database(deps), _profile_id(deps), localize=False).get('mixes') or []
    except Exception:  # noqa: BLE001 - the picker must still render
        return []
    for c in cards:
        _sound_names[str(c['key'])[len('sound_'):]] = c['name']
    return [str(c['key'])[len('sound_'):] for c in cards]


def sound_label(variant: str) -> str:
    return _sound_names.get(variant) or 'Sound mix'


# ── Because You Listen To ───────────────────────────────────────────────────

BYLT = 'because_you_listen'
# seed key -> the artist it's for, filled when listed
_seed_names: Dict[str, str] = {}


def _bylt_sections(deps: Any) -> List[Dict[str, Any]]:
    from core.discovery import bylt_store
    generation = bylt_store.read_generation(_database(deps), profile_id=_profile_id(deps)) or {}
    sections = [s for s in generation.get('sections') or [] if isinstance(s, dict) and s.get('seed_key')]
    for s in sections:
        if s.get('seed_name'):
            _seed_names[str(s['seed_key'])] = str(s['seed_name'])
    return sections


def _bylt_track(row: Dict[str, Any]) -> Track:
    data = row.get('track_data_json')
    return Track(
        track_name=row.get('track_name') or row.get('name') or 'Unknown',
        artist_name=row.get('artist_name') or row.get('artist') or 'Unknown',
        album_name=row.get('album_name') or row.get('album') or '',
        spotify_track_id=row.get('spotify_track_id'),
        itunes_track_id=row.get('itunes_track_id'),
        deezer_track_id=row.get('deezer_track_id'),
        album_cover_url=row.get('album_cover_url') or row.get('image_url'),
        duration_ms=int(row.get('duration_ms') or 0),
        popularity=int(row.get('popularity') or 0),
        track_data_json=data,
        source=row.get('source'),
    )


def generate_bylt(deps: Any, variant: str, config: PlaylistConfig) -> List[Track]:
    if not variant:
        raise ValueError("Because You Listen To needs an artist")
    section = next((s for s in _bylt_sections(deps) if str(s.get('seed_key')) == variant), None)
    if not section:
        # the shelf rotated off: nothing new, the manager keeps the last list
        return []
    rows = [r for r in section.get('tracks') or []
            if isinstance(r, dict) and str(r.get('track_id') or '').strip()]
    return [_bylt_track(r) for r in rows][:config.limit]


def bylt_variants(deps: Any) -> List[str]:
    try:
        return [str(s['seed_key']) for s in _bylt_sections(deps)]
    except Exception:  # noqa: BLE001 - the picker must still render
        return []


def bylt_label(variant: str) -> str:
    name = _seed_names.get(variant)
    if not name and variant.startswith('name:'):
        name = variant[len('name:'):].title()
    return name or 'an artist'


SPECS = (
    PlaylistKindSpec(
        kind=FOR_YOU,
        name_template='{variant}',
        description="On Repeat, Rediscover, a style and a decade, the best of an artist, your blends and more from "
                    "Discover: songs you own, from what you play.",
        default_config=PlaylistConfig(limit=50, max_per_album=3, max_per_artist=3),
        generator=generate_for_you,
        variant_resolver=for_you_variants,
        requires_variant=True,
        tags=['personalized', 'listening'],
        variant_label=for_you_label,
        family='For You',
    ),
    PlaylistKindSpec(
        kind=MOOD,
        name_template='{variant} Mix',
        description='The mood mixes from Discover: songs you own, on albums tagged that way.',
        default_config=PlaylistConfig(limit=50, max_per_album=3, max_per_artist=3),
        generator=generate_mood,
        variant_resolver=mood_variants,
        requires_variant=True,
        tags=['personalized', 'mood'],
        variant_label=mood_label,
        family='Moods',
    ),
    PlaylistKindSpec(
        kind=SOUND,
        name_template='{variant}',
        description='The sound mixes from Discover: songs you own that belong together, new ones every week.',
        default_config=PlaylistConfig(limit=50, max_per_album=2, max_per_artist=3),
        generator=generate_sound,
        variant_resolver=sound_variants,
        requires_variant=True,
        tags=['personalized', 'sound'],
        variant_label=sound_label,
        family='Sound mixes',
    ),
    PlaylistKindSpec(
        kind=BYLT,
        name_template='Because You Listen To {variant}',
        description='A Because You Listen To shelf from Discover, one playlist per artist.',
        default_config=PlaylistConfig(limit=50, max_per_album=3, max_per_artist=4),
        generator=generate_bylt,
        variant_resolver=bylt_variants,
        requires_variant=True,
        tags=['discovery', 'listening'],
        variant_label=bylt_label,
    ),
)


for _spec in SPECS:
    if get_registry().get(_spec.kind) is None:
        get_registry().register(_spec)
