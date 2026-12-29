"""Multi-archetype Editorial Explore engine.

Provides:
* 20 curated Genre Channels
* 9 Editorial Archetypes (``scene``, ``city``, ``label``, ``producer``,
  ``movement``, ``voices``, ``craft``, ``deep-cuts``, ``era``)
* 3 Taste Rings (``core``, ``adjacent``, ``stretch``) computed locally
  against the active profile's genre distribution
* Time-of-Day + Weekend Clock Affinity (``morning``, ``afternoon``,
  ``evening``, ``night``)
* SQLite-backed 7-day Impression Cooldown (``editorial_impressions``) so
  recently surfaced cards rotate cleanly across visits
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from utils.logging_config import get_logger

logger = get_logger("discovery.editorial_explore")

IMPRESSION_COOLDOWN_DAYS = 7

ARCHETYPES: Tuple[str, ...] = (
    "scene",
    "city",
    "label",
    "producer",
    "movement",
    "voices",
    "craft",
    "deep-cuts",
    "era",
)

TASTE_RINGS: Tuple[str, ...] = ("core", "adjacent", "stretch")

# 20 distinct genre channels for the Explore header rail
GENRE_CHANNELS: List[Dict[str, Any]] = [
    {"id": "electronic", "label": "Electronic", "tags": ["electronic", "idm", "electronica", "synth", "electro"]},
    {"id": "indie", "label": "Indie & Alternative", "tags": ["indie", "indie rock", "indie pop", "alternative", "alt-rock"]},
    {"id": "hip-hop", "label": "Hip-Hop & Rap", "tags": ["hip-hop", "hip hop", "rap", "boom bap", "abstract hip hop"]},
    {"id": "jazz", "label": "Jazz", "tags": ["jazz", "spiritual jazz", "nu jazz", "bebop", "hard bop", "fusion"]},
    {"id": "ambient", "label": "Ambient & Drone", "tags": ["ambient", "drone", "dark ambient", "new age", "minimalism"]},
    {"id": "metal", "label": "Metal & Heavy", "tags": ["metal", "doom metal", "post-metal", "black metal", "progressive metal"]},
    {"id": "folk", "label": "Folk & Acoustic", "tags": ["folk", "indie folk", "americana", "singer-songwriter", "acoustic"]},
    {"id": "soul-rnb", "label": "Soul & R&B", "tags": ["soul", "neo-soul", "r&b", "rnb", "motown", "quiet storm"]},
    {"id": "post-punk", "label": "Post-Punk & Wave", "tags": ["post-punk", "new wave", "darkwave", "coldwave", "goth rock"]},
    {"id": "shoegaze", "label": "Shoegaze & Dream Pop", "tags": ["shoegaze", "dream pop", "noise pop", "ethereal wave"]},
    {"id": "house-techno", "label": "House & Techno", "tags": ["house", "deep house", "techno", "dub techno", "detroit techno"]},
    {"id": "funk-disco", "label": "Funk & Disco", "tags": ["funk", "disco", "nu-disco", "boogie", "p-funk", "italo disco"]},
    {"id": "classical", "label": "Classical & Modern", "tags": ["classical", "modern classical", "neoclassical", "chamber", "orchestral"]},
    {"id": "blues", "label": "Blues & Roots", "tags": ["blues", "electric blues", "delta blues", "blues rock", "roots"]},
    {"id": "punk", "label": "Punk & Hardcore", "tags": ["punk", "hardcore", "post-hardcore", "skate punk", "emo"]},
    {"id": "world-afrobeat", "label": "Afrobeat & Global", "tags": ["afrobeat", "highlife", "bossa nova", "mpb", "cumbia", "desert blues"]},
    {"id": "synthwave", "label": "Synthwave & Outrun", "tags": ["synthwave", "darksynth", "retrowave", "outrun", "vaporwave"]},
    {"id": "drum-and-bass", "label": "Drum & Bass / Jungle", "tags": ["drum and bass", "dnb", "jungle", "liquid funk", "breakbeat"]},
    {"id": "dub-reggae", "label": "Dub & Reggae", "tags": ["dub", "reggae", "roots reggae", "rocksteady", "ska"]},
    {"id": "experimental", "label": "Experimental & Avant", "tags": ["experimental", "avant-garde", "krautrock", "industrial", "noise"]},
]

# 27 curated editorial cards covering all 9 archetypes and 20 channels
EDITORIAL_CARDS: List[Dict[str, Any]] = [
    # scene
    {
        "id": "scene-bristol-sound",
        "archetype": "scene",
        "title": "The Bristol Sound",
        "subtitle": "Slow breaks, dub basslines, and rainy-night downtempo.",
        "channel": "dub-reggae",
        "tags": ["trip-hop", "downtempo", "dub", "electronic", "reggae"],
        "time_affinity": ["night", "evening"],
        "weekend_boost": False,
        "seed_artists": ["Massive Attack", "Portishead", "Tricky", "Smith & Mighty"],
    },
    {
        "id": "scene-london-spiritual-jazz",
        "archetype": "scene",
        "title": "South London Jazz Wave",
        "subtitle": "Afrobeat percussion, broken beat, and modal horns.",
        "channel": "jazz",
        "tags": ["jazz", "spiritual jazz", "nu jazz", "afrobeat", "soul"],
        "time_affinity": ["evening", "night"],
        "weekend_boost": True,
        "seed_artists": ["Ezra Collective", "Nubya Garcia", "Sons of Kemet", "Yussef Dayes"],
    },
    {
        "id": "scene-pacific-nw-indie",
        "archetype": "scene",
        "title": "Rainy Tape-Deck Indie",
        "subtitle": "Lo-fi guitars, overcast hooks, and Pacific Northwest warmth.",
        "channel": "indie",
        "tags": ["indie", "indie rock", "indie folk", "lo-fi", "alternative"],
        "time_affinity": ["morning", "afternoon"],
        "weekend_boost": False,
        "seed_artists": ["Built to Spill", "Modest Mouse", "The Microphones", "Elliott Smith"],
    },
    # city
    {
        "id": "city-detroit-after-midnight",
        "archetype": "city",
        "title": "Detroit: Motor City Machines",
        "subtitle": "Soulful chord stabs, analog drums, and late-night propulsion.",
        "channel": "house-techno",
        "tags": ["detroit techno", "techno", "deep house", "house", "electronic"],
        "time_affinity": ["night"],
        "weekend_boost": True,
        "seed_artists": ["Derrick May", "Juan Atkins", "Moodymann", "Theo Parrish"],
    },
    {
        "id": "city-tokyo-city-pop",
        "archetype": "city",
        "title": "Tokyo Neon Boogie",
        "subtitle": "Crisp studio funk, jazz-chord pop, and Showa highway glow.",
        "channel": "funk-disco",
        "tags": ["funk", "disco", "boogie", "soul", "synthwave"],
        "time_affinity": ["evening", "afternoon"],
        "weekend_boost": True,
        "seed_artists": ["Tatsuro Yamashita", "Anri", "Taeko Onuki", "Casiopea"],
    },
    {
        "id": "city-kingston-echo-chamber",
        "archetype": "city",
        "title": "Kingston Spring-Reverb Studios",
        "subtitle": "Tape delay, heavyweight low-end, and version-side alchemy.",
        "channel": "dub-reggae",
        "tags": ["dub", "reggae", "roots reggae", "rocksteady"],
        "time_affinity": ["afternoon", "evening"],
        "weekend_boost": True,
        "seed_artists": ["King Tubby", "Lee Scratch Perry", "Augustus Pablo", "Scientist"],
    },
    # label
    {
        "id": "label-warp-1990s",
        "archetype": "label",
        "title": "Warp & Artificial Intelligence",
        "subtitle": "Home-listening acid, fractured breaks, and Sheffield electronics.",
        "channel": "electronic",
        "tags": ["idm", "electronic", "electronica", "ambient", "experimental"],
        "time_affinity": ["night", "afternoon"],
        "weekend_boost": False,
        "seed_artists": ["Aphex Twin", "Boards of Canada", "Autechre", "Squarepusher"],
    },
    {
        "id": "label-4ad-ethereal",
        "archetype": "label",
        "title": "4AD Velvet & Reverb",
        "subtitle": "Cathedral guitars, glacial vocals, and graphic-design romance.",
        "channel": "shoegaze",
        "tags": ["dream pop", "shoegaze", "ethereal wave", "post-punk", "indie"],
        "time_affinity": ["evening", "night"],
        "weekend_boost": False,
        "seed_artists": ["Cocteau Twins", "Lush", "This Mortal Coil", "Dead Can Dance"],
    },
    {
        "id": "label-blue-note-hard-bop",
        "archetype": "label",
        "title": "Blue Note Midnight Sessions",
        "subtitle": "Van Gelder rooms, sharp horn themes, and swinging pocket.",
        "channel": "jazz",
        "tags": ["jazz", "hard bop", "bebop", "blues"],
        "time_affinity": ["evening", "morning"],
        "weekend_boost": False,
        "seed_artists": ["Art Blakey", "Hank Mobley", "Grant Green", "Joe Henderson"],
    },
    # producer
    {
        "id": "producer-j-dilla-swing",
        "archetype": "producer",
        "title": "Unquantized Soul: J Dilla Lineage",
        "subtitle": "Dusty MPC chops, off-grid hi-hats, and warm Rhodes loops.",
        "channel": "hip-hop",
        "tags": ["hip-hop", "boom bap", "neo-soul", "soul", "jazz"],
        "time_affinity": ["afternoon", "evening"],
        "weekend_boost": False,
        "seed_artists": ["J Dilla", "Madlib", "Nujabes", "Slum Village"],
    },
    {
        "id": "producer-brian-eno-oblique",
        "archetype": "producer",
        "title": "Studio as Instrument: Eno & Friends",
        "subtitle": "Tape loops, generative stillness, and art-rock shimmer.",
        "channel": "ambient",
        "tags": ["ambient", "experimental", "electronic", "new wave", "krautrock"],
        "time_affinity": ["morning", "night"],
        "weekend_boost": False,
        "seed_artists": ["Brian Eno", "Harold Budd", "Cluster", "Talking Heads"],
    },
    {
        "id": "producer-kevin-shields-glide",
        "archetype": "producer",
        "title": "Glide Guitar Architects",
        "subtitle": "Reverse reverb, tremolo-arm wash, and buried melodies.",
        "channel": "shoegaze",
        "tags": ["shoegaze", "noise pop", "dream pop", "indie rock"],
        "time_affinity": ["evening", "night"],
        "weekend_boost": False,
        "seed_artists": ["My Bloody Valentine", "Slowdive", "Ride", "Lush"],
    },
    # movement
    {
        "id": "movement-krautrock-motorik",
        "archetype": "movement",
        "title": "Kosmische & Motorik",
        "subtitle": "Hypnotic 4/4 autobahn beats and early German synthesizers.",
        "channel": "experimental",
        "tags": ["krautrock", "experimental", "electronic", "post-punk", "ambient"],
        "time_affinity": ["afternoon", "night"],
        "weekend_boost": False,
        "seed_artists": ["CAN", "NEU!", "Kraftwerk", "Harmonia"],
    },
    {
        "id": "movement-post-punk-angular",
        "archetype": "movement",
        "title": "Angular Post-Punk 1978–83",
        "subtitle": "Scratchy guitars, dub-informed bass, and stark drum machines.",
        "channel": "post-punk",
        "tags": ["post-punk", "new wave", "punk", "darkwave"],
        "time_affinity": ["evening", "afternoon"],
        "weekend_boost": False,
        "seed_artists": ["Wire", "Gang of Four", "Joy Division", "This Heat"],
    },
    {
        "id": "movement-afrobeat-lagos",
        "archetype": "movement",
        "title": "Lagos Afrobeat & Highlife",
        "subtitle": "Polyrhythmic brass, insistent guitar interlock, and marathon grooves.",
        "channel": "world-afrobeat",
        "tags": ["afrobeat", "highlife", "funk", "jazz", "soul"],
        "time_affinity": ["afternoon", "evening"],
        "weekend_boost": True,
        "seed_artists": ["Fela Kuti", "Tony Allen", "William Onyeabor", "Antibalas"],
    },
    # voices
    {
        "id": "voices-neo-soul-velvet",
        "archetype": "voices",
        "title": "Velvet & Brass: Neo-Soul Voices",
        "subtitle": "Laid-back pocket, stacked harmonies, and Fender Rhodes warmth.",
        "channel": "soul-rnb",
        "tags": ["neo-soul", "soul", "r&b", "jazz", "funk"],
        "time_affinity": ["evening", "morning"],
        "weekend_boost": True,
        "seed_artists": ["D'Angelo", "Erykah Badu", "Cleo Sol", "Sade"],
    },
    {
        "id": "voices-intimate-folk",
        "archetype": "voices",
        "title": "Close-Mic Acoustic Storytelling",
        "subtitle": "Fingerpicked guitar, weathered lyricism, and morning light.",
        "channel": "folk",
        "tags": ["folk", "indie folk", "singer-songwriter", "acoustic", "americana"],
        "time_affinity": ["morning", "afternoon"],
        "weekend_boost": True,
        "seed_artists": ["Nick Drake", "Vashti Bunyan", "Adrianne Lenker", "Townes Van Zandt"],
    },
    {
        "id": "voices-desert-blues",
        "archetype": "voices",
        "title": "Sahara Guitar & Blues Voices",
        "subtitle": "Trance-inducing pentatonic riffs and handclap percussion.",
        "channel": "blues",
        "tags": ["desert blues", "blues", "folk", "afrobeat", "roots"],
        "time_affinity": ["afternoon", "evening"],
        "weekend_boost": False,
        "seed_artists": ["Tinariwen", "Ali Farka Toure", "Mdou Moctar", "Bombino"],
    },
    # craft
    {
        "id": "craft-modern-piano-strings",
        "archetype": "craft",
        "title": "Felt Piano & Chamber Strings",
        "subtitle": "Quiet studio acoustics built for deep focus and slow mornings.",
        "channel": "classical",
        "tags": ["modern classical", "neoclassical", "classical", "ambient", "chamber"],
        "time_affinity": ["morning", "afternoon"],
        "weekend_boost": False,
        "seed_artists": ["Nils Frahm", "Max Richter", "Olafur Arnalds", "Ryuichi Sakamoto"],
    },
    {
        "id": "craft-heavy-riff-architecture",
        "archetype": "craft",
        "title": "Cathedral Riffs: Doom & Post-Metal",
        "subtitle": "Tectonic fuzz, slow builds, and towering dynamic payoffs.",
        "channel": "metal",
        "tags": ["doom metal", "post-metal", "metal", "progressive metal"],
        "time_affinity": ["night", "evening"],
        "weekend_boost": False,
        "seed_artists": ["Sleep", "Neurosis", "Russian Circles", "Electric Wizard"],
    },
    {
        "id": "craft-breakbeat-science",
        "archetype": "craft",
        "title": "Amen Science: Atmospheric Jungle",
        "subtitle": "Chopped breaks floating over lush sub-bass and jazz pads.",
        "channel": "drum-and-bass",
        "tags": ["jungle", "drum and bass", "liquid funk", "breakbeat", "electronic"],
        "time_affinity": ["night", "afternoon"],
        "weekend_boost": True,
        "seed_artists": ["LTJ Bukem", "Goldie", "Photek", "Calibre"],
    },
    # deep-cuts
    {
        "id": "deep-cuts-dub-techno-vault",
        "archetype": "deep-cuts",
        "title": "Deep Cuts: Basic Channel Echoes",
        "subtitle": "Submerged chords, vinyl crackle, and hypnotic Berlin dub techno.",
        "channel": "house-techno",
        "tags": ["dub techno", "techno", "dub", "ambient", "electronic"],
        "time_affinity": ["night"],
        "weekend_boost": False,
        "seed_artists": ["Basic Channel", "Deepchord", "Rhythm & Sound", "Shinichi Atobe"],
    },
    {
        "id": "deep-cuts-private-press-folk",
        "archetype": "deep-cuts",
        "title": "Deep Cuts: Private-Press Folk Gems",
        "subtitle": "Small-run 1970s pressings rediscovered decades later.",
        "channel": "folk",
        "tags": ["folk", "acoustic", "singer-songwriter", "blues"],
        "time_affinity": ["morning", "afternoon"],
        "weekend_boost": True,
        "seed_artists": ["Sibylle Baier", "Karen Dalton", "Linda Perhacs", "Michael Hurley"],
    },
    {
        "id": "deep-cuts-abstract-hiphop",
        "archetype": "deep-cuts",
        "title": "Deep Cuts: Abstract Beat Tapes",
        "subtitle": "Drumless loops, crate-digging samples, and sideways lyricism.",
        "channel": "hip-hop",
        "tags": ["abstract hip hop", "hip-hop", "boom bap", "experimental", "jazz"],
        "time_affinity": ["night", "evening"],
        "weekend_boost": False,
        "seed_artists": ["MF DOOM", "billy woods", "MIKE", "Quasimoto"],
    },
    # era
    {
        "id": "era-1980s-midnight-synth",
        "archetype": "era",
        "title": "1984 Midnight Analog Synth",
        "subtitle": "Arpeggiated basslines, gated snares, and cassette-era cinema.",
        "channel": "synthwave",
        "tags": ["synthwave", "darksynth", "darkwave", "retrowave", "new wave"],
        "time_affinity": ["night", "evening"],
        "weekend_boost": True,
        "seed_artists": ["The Midnight", "Kavinsky", "Perturbator", "Chromatics"],
    },
    {
        "id": "era-1990s-diy-hardcore",
        "archetype": "era",
        "title": "1990s DIY Post-Hardcore",
        "subtitle": "Interlocking guitars, basement urgency, and Dischord precision.",
        "channel": "punk",
        "tags": ["post-hardcore", "punk", "hardcore", "emo", "indie rock"],
        "time_affinity": ["afternoon", "evening"],
        "weekend_boost": False,
        "seed_artists": ["Fugazi", "Unwound", "Drive Like Jehu", "Jawbox"],
    },
    {
        "id": "era-1970s-disco-loft",
        "archetype": "era",
        "title": "1977 Loft Disco & Cosmic Funk",
        "subtitle": "Extended 12-inch percussion breaks and ecstatic string swells.",
        "channel": "funk-disco",
        "tags": ["disco", "funk", "italo disco", "nu-disco", "soul"],
        "time_affinity": ["evening", "night"],
        "weekend_boost": True,
        "seed_artists": ["Chic", "Arthur Russell", "Sylvester", "Patrick Cowley"],
    },
]


def ensure_schema(db: Any) -> None:
    """Ensure the editorial_impressions cooldown table exists."""
    with db._get_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS editorial_impressions (
                profile_id TEXT NOT NULL,
                card_id TEXT NOT NULL,
                last_shown_at TEXT NOT NULL,
                shown_count INTEGER NOT NULL DEFAULT 1,
                dismissed INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (profile_id, card_id)
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_editorial_impressions_profile "
            "ON editorial_impressions(profile_id, last_shown_at)"
        )
        conn.commit()


def clock_context(now: Optional[datetime] = None) -> Tuple[str, bool]:
    """Return ``(clock_bucket, is_weekend)`` for a local/UTC datetime."""
    dt = now or datetime.now(timezone.utc)
    hour = dt.hour
    if 5 <= hour < 11:
        bucket = "morning"
    elif 11 <= hour < 17:
        bucket = "afternoon"
    elif 17 <= hour < 22:
        bucket = "evening"
    else:
        bucket = "night"
    is_weekend = dt.weekday() >= 5
    return bucket, is_weekend


def classify_taste_ring(card_tags: Iterable[str], profile_genre_weights: Mapping[str, float]) -> Tuple[str, float]:
    """Classify a card into one of 3 Taste Rings (core / adjacent / stretch).

    Returns ``(ring, affinity_score)`` where ``affinity_score`` is in ``[0, 1]``.
    """
    tags = {str(t).strip().lower() for t in card_tags if t}
    if not tags or not profile_genre_weights:
        return "adjacent", 0.25

    total_weight = sum(max(0.0, float(v)) for v in profile_genre_weights.values())
    if total_weight <= 0:
        return "adjacent", 0.25

    # Exact tag overlap plus substring neighbor overlap (e.g. "indie rock" <-> "indie")
    exact_hit = 0.0
    partial_hit = 0.0
    for genre, raw_w in profile_genre_weights.items():
        w = max(0.0, float(raw_w)) / total_weight
        g = str(genre).strip().lower()
        if not g or w <= 0:
            continue
        if g in tags:
            exact_hit += w
        elif any(g in t or t in g for t in tags):
            partial_hit += w * 0.55

    affinity = min(1.0, exact_hit + partial_hit)
    if exact_hit >= 0.14 or affinity >= 0.24:
        return "core", round(affinity, 4)
    if affinity >= 0.04:
        return "adjacent", round(affinity, 4)
    return "stretch", round(affinity, 4)


def record_impressions(
    db: Any,
    profile_id: str,
    card_ids: Sequence[str],
    *,
    dismissed: bool = False,
    now: Optional[datetime] = None,
) -> int:
    """Record shown/dismissed timestamps for the 7-day cooldown table."""
    if not card_ids:
        return 0
    ensure_schema(db)
    ts = (now or datetime.now(timezone.utc)).isoformat()
    pid = str(profile_id or "default")
    count = 0
    with db._get_connection() as conn:
        for cid in card_ids:
            if not cid:
                continue
            conn.execute(
                """
                INSERT INTO editorial_impressions (profile_id, card_id, last_shown_at, shown_count, dismissed)
                VALUES (?, ?, ?, 1, ?)
                ON CONFLICT(profile_id, card_id) DO UPDATE SET
                    last_shown_at = excluded.last_shown_at,
                    shown_count = editorial_impressions.shown_count + 1,
                    dismissed = CASE WHEN excluded.dismissed = 1 THEN 1 ELSE editorial_impressions.dismissed END
                """,
                (pid, str(cid), ts, 1 if dismissed else 0),
            )
            count += 1
        conn.commit()
    return count


def get_recent_impressions(
    db: Any,
    profile_id: str,
    *,
    cooldown_days: int = IMPRESSION_COOLDOWN_DAYS,
    now: Optional[datetime] = None,
) -> Dict[str, Dict[str, Any]]:
    """Return impressions inside the cooldown window keyed by card_id."""
    ensure_schema(db)
    anchor = now or datetime.now(timezone.utc)
    cutoff = (anchor - timedelta(days=max(1, int(cooldown_days)))).isoformat()
    pid = str(profile_id or "default")
    with db._get_connection() as conn:
        rows = conn.execute(
            """
            SELECT card_id, last_shown_at, shown_count, dismissed
            FROM editorial_impressions
            WHERE profile_id = ? AND last_shown_at >= ?
            """,
            (pid, cutoff),
        ).fetchall()
    return {
        row[0]: {
            "last_shown_at": row[1],
            "shown_count": int(row[2] or 1),
            "dismissed": bool(row[3]),
        }
        for row in rows
    }


def _extract_profile_genre_weights(db: Any) -> Dict[str, float]:
    """Best-effort extraction of genre weights from the local SoulSync DB."""
    weights: Dict[str, float] = {}
    if db is None or not hasattr(db, "_get_connection"):
        return weights
    try:
        with db._get_connection() as conn:
            # Check library v2 albums/artists tables if present
            tables = {
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            for table, col in (("lib2_albums", "genres"), ("albums", "genres"), ("artists", "genres")):
                if table not in tables:
                    continue
                try:
                    rows = conn.execute(
                        f"SELECT {col} FROM {table} WHERE {col} IS NOT NULL LIMIT 1500"
                    ).fetchall()
                except Exception:  # noqa: BLE001
                    continue
                for (raw,) in rows:
                    if not raw:
                        continue
                    items: List[str] = []
                    if isinstance(raw, str):
                        s = raw.strip()
                        if s.startswith("["):
                            try:
                                parsed = json.loads(s)
                                if isinstance(parsed, list):
                                    items = [str(x) for x in parsed if isinstance(x, str)]
                            except ValueError:
                                items = [x.strip() for x in s.split(",")]
                        else:
                            items = [x.strip() for x in s.split(",")]
                    for tag in items:
                        norm = tag.strip().lower()
                        if norm:
                            weights[norm] = weights.get(norm, 0.0) + 1.0
                if weights:
                    break
    except Exception as exc:  # noqa: BLE001
        logger.debug("Could not extract profile genre weights: %s", exc)
    return weights


def _daily_jitter(profile_id: str, card_id: str, anchor: datetime) -> float:
    """Deterministic daily tie-breaker in [0, 0.08] so feeds vary day-to-day."""
    seed = f"{profile_id}:{card_id}:{anchor.strftime('%Y-%m-%d')}".encode("utf-8")
    digest = hashlib.sha256(seed).digest()
    return (int.from_bytes(digest[:2], "big") / 65535.0) * 0.08


def get_explore_feed(
    db: Any,
    profile_id: str = "default",
    *,
    profile_genre_weights: Optional[Mapping[str, float]] = None,
    now: Optional[datetime] = None,
    channel: Optional[str] = None,
    archetype: Optional[str] = None,
    ring: Optional[str] = None,
    record_shown: bool = True,
    limit: int = 18,
) -> Dict[str, Any]:
    """Build the ranked Editorial Explore feed with 20 channels, 9 archetypes,
    3 taste rings, time-of-day/weekend affinity, and 7-day impression cooldown."""
    anchor = now or datetime.now(timezone.utc)
    bucket, is_weekend = clock_context(anchor)
    genre_weights = (
        dict(profile_genre_weights)
        if profile_genre_weights is not None
        else _extract_profile_genre_weights(db)
    )
    impressions = get_recent_impressions(db, profile_id, now=anchor) if db is not None else {}

    # Rank the 20 genre channels with ring badges too
    ranked_channels: List[Dict[str, Any]] = []
    for ch in GENRE_CHANNELS:
        ch_ring, ch_affinity = classify_taste_ring(ch["tags"], genre_weights)
        ranked_channels.append({
            "id": ch["id"],
            "label": ch["label"],
            "tags": list(ch["tags"]),
            "taste_ring": ch_ring,
            "affinity": ch_affinity,
        })

    scored_cards: List[Tuple[float, Dict[str, Any]]] = []
    ring_counts: Dict[str, int] = {"core": 0, "adjacent": 0, "stretch": 0}
    filter_channel = (channel or "").strip().lower() or None
    filter_archetype = (archetype or "").strip().lower() or None
    filter_ring = (ring or "").strip().lower() or None

    for card in EDITORIAL_CARDS:
        if filter_channel and card["channel"] != filter_channel:
            continue
        if filter_archetype and card["archetype"] != filter_archetype:
            continue

        card_ring, affinity = classify_taste_ring(card["tags"], genre_weights)
        if filter_ring and card_ring != filter_ring:
            continue

        imp = impressions.get(card["id"])
        if imp and imp.get("dismissed"):
            continue

        # Base score combines taste ring balance + time-of-day + weekend + cooldown
        ring_base = {"core": 0.62, "adjacent": 0.56, "stretch": 0.44}[card_ring]
        clock_bonus = 0.22 if bucket in card.get("time_affinity", []) else 0.0
        weekend_bonus = 0.10 if (is_weekend and card.get("weekend_boost")) else 0.0
        cooldown_penalty = 0.0
        cooled_down = False
        if imp:
            cooled_down = True
            cooldown_penalty = 0.45 + min(0.25, 0.05 * imp.get("shown_count", 1))

        score = (
            ring_base
            + affinity * 0.25
            + clock_bonus
            + weekend_bonus
            + _daily_jitter(profile_id, card["id"], anchor)
            - cooldown_penalty
        )
        ring_counts[card_ring] += 1
        enriched = {
            "id": card["id"],
            "archetype": card["archetype"],
            "title": card["title"],
            "subtitle": card["subtitle"],
            "channel": card["channel"],
            "tags": list(card["tags"]),
            "seed_artists": list(card["seed_artists"]),
            "taste_ring": card_ring,
            "affinity": affinity,
            "clock_match": bucket in card.get("time_affinity", []),
            "weekend_boost": bool(is_weekend and card.get("weekend_boost")),
            "in_cooldown": cooled_down,
            "score": round(score, 4),
        }
        scored_cards.append((score, enriched))

    scored_cards.sort(key=lambda pair: (-pair[0], pair[1]["id"]))
    safe_limit = max(1, min(int(limit or 18), len(EDITORIAL_CARDS)))
    selected = [card for _, card in scored_cards[:safe_limit]]

    # Balance rings when unfiltered: ensure at least 1 stretch card surfaces near top
    if not filter_ring and not filter_channel and not filter_archetype and len(selected) >= 6:
        if not any(c["taste_ring"] == "stretch" for c in selected[:6]):
            stretch_candidate = next(
                (c for _, c in scored_cards if c["taste_ring"] == "stretch" and c not in selected[:6]),
                None,
            )
            if stretch_candidate is not None:
                if stretch_candidate in selected:
                    selected.remove(stretch_candidate)
                selected.insert(5, stretch_candidate)
                selected = selected[:safe_limit]

    if record_shown and db is not None and selected:
        record_impressions(db, profile_id, [c["id"] for c in selected], now=anchor)

    return {
        "clock_bucket": bucket,
        "is_weekend": is_weekend,
        "archetypes": list(ARCHETYPES),
        "taste_rings": list(TASTE_RINGS),
        "rings_summary": ring_counts,
        "channels": ranked_channels,
        "cards": selected,
    }
