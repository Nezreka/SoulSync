"""one name for a genre, however a service spells it.

"Rap", "Hip-Hop", "hip hop" and "Hip-Hop/Rap" are one place on the map, and
"Deep house" lives in House. a genre too small for a place of its own goes to
its parent, so nobody has to sit in "Other" who doesn't belong there.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from functools import lru_cache
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

OTHER = "Other"

# (name, parent, the words that say so). the first line that fits a tag wins,
# so what's particular stands above what's general: "trap latino" is latin
# before it's hip-hop, "punk rock" is punk before it's rock
_RULES: Tuple[Tuple[str, str, str], ...] = (
    ("Holiday", "Holiday", "christmas|holiday|holidays|xmas|weihnachten"),
    ("Kids", "Kids", "children|childrens|kids|nursery|lullaby|lullabies|disney"),
    ("Soundtrack", "Soundtrack", "soundtrack|soundtracks|score|scores|film|movie|movies|musical|musicals|broadway|"
                                 "show tunes|video game|video games|game|chiptune|anime"),
    ("Spoken", "Spoken", "comedy|spoken|spoken word|audiobook|audiobooks|drama|podcast|asmr"),
    ("Phonk", "Hip-Hop", "phonk"),
    ("House", "Electronic", "lo fi house|deep house|tech house|afro house|acid house|garage house|uk garage|"
                            "future house|bass house|progressive house|tropical house|french house|electro house"),
    ("Lo-fi", "Electronic", "lo fi|lofi|chillhop"),
    ("Synthwave", "Electronic", "synthwave|retrowave|outrun|darksynth|chillsynth"),
    ("Vaporwave", "Electronic", "vaporwave|future funk|mallsoft|vapor|vaportrap|dreampunk"),
    ("Chillwave", "Electronic", "chillwave"),
    ("K-Pop", "Pop", "k pop|kpop|korean|k indie|k rap"),
    ("J-Pop", "Pop", "j pop|jpop|j rock|japanese|city pop|vocaloid|kayokyoku"),
    ("Mandopop", "Pop", "mandopop|cantopop|c pop|chinese|taiwanese"),
    ("Latin", "Latin", "latin|latino|latina|reggaeton|urbano|corrido|corridos|bachata|salsa|cumbia|banda|mexicana|"
                       "mexicano|mariachi|norteno|tejano|ranchera|sertanejo|mpb|bossa nova|samba|tango|flamenco|"
                       "tropical|merengue|dembow|brazilian|forro|pagode|vallenato|bolero"),
    ("Reggae", "World", "reggae|dancehall|dub|soca|rocksteady|calypso"),
    ("Afrobeats", "World", "afro|afrobeat|afrobeats|afropop|amapiano|highlife|african|gqom|afroswing"),
    ("Christian", "Christian", "christian|gospel|worship|ccm|inspirational|praise"),
    ("Country", "Country", "country|bluegrass|americana|honky tonk|red dirt|outlaw country"),
    ("New Wave", "Pop", "new wave|synthpop|synth pop|new romantic|electropop"),
    ("Drum & Bass", "Electronic", "drum and bass|drum n bass|drumnbass|jungle|dnb|liquid funk|neurofunk|breakcore"),
    ("Dubstep", "Electronic", "dubstep|brostep|riddim|future bass|bass music|midtempo bass"),
    ("Darkwave", "Electronic", "darkwave|dark wave|witch house|coldwave|ebm|goth|gothic|minimal wave"),
    ("House", "Electronic", "house"),
    ("Techno", "Electronic", "techno|minimal techno|acid"),
    ("Trance", "Electronic", "trance|psytrance|hardstyle|happy hardcore|hands up"),
    ("Downtempo", "Electronic", "downtempo|trip hop|triphop|chillout|chill out|lounge|chill"),
    ("IDM", "Electronic", "idm|glitch|glitch hop|leftfield|braindance|footwork"),
    ("Breakbeat", "Electronic", "breakbeat|breaks|big beat|electro swing"),
    ("New Age", "Ambient", "new age|meditation|relaxation|healing|sleep|nature sounds|spa|yoga"),
    ("Ambient", "Ambient", "ambient|dark ambient|drone|space music|soundscape|field recording"),
    ("Hyperpop", "Pop", "hyperpop|pc music|glitchcore|digicore"),
    ("Indie", "Rock", "indie|shoegaze|dream pop|bedroom pop|art pop|baroque pop|chamber pop|jangle pop|slowcore|"
                      "alternative dance|indietronica"),
    ("R&B", "R&B", "r and b|rnb|r b|soul|neo soul|motown|new jack swing|quiet storm|doo wop"),
    ("Hip-Hop", "Hip-Hop", "hip hop|hiphop|rap|trap|drill|grime|crunk|horrorcore|gangsta|boom bap|hyphy|plugg|turntablism|dirty south|nerdcore"),
    ("Funk", "R&B", "funk|disco|boogie|go go"),
    ("Metal", "Rock", "metal|metalcore|deathcore|djent|grindcore|doom|sludge|nu metal"),
    ("Industrial", "Rock", "industrial"),
    ("Punk", "Rock", "punk|pop punk|post punk|emo|hardcore|post hardcore|screamo|ska|oi"),
    ("Blues", "Jazz", "blues"),
    ("Jazz", "Jazz", "jazz|swing|bebop|big band|bop|smooth jazz|vocal jazz"),
    ("Classical", "Classical", "classical|opera|orchestral|orchestra|baroque|minimalism|neoclassical|chamber music|"
                               "choral|symphony|piano|romantic era|contemporary classical|modern classical"),
    ("Experimental", "Experimental", "experimental|avant garde|noise|musique concrete|sound art|free improvisation"),
    ("Folk", "Folk", "folk|singer songwriter|acoustic|celtic|irish|traditional"),
    ("World", "World", "world|worldwide|indian|bollywood|arabic|turkish|persian|balkan|klezmer|hawaiian|oriental"),
    ("Alternative", "Rock", "alternative|alt"),
    ("Rock", "Rock", "rock|grunge|psychedelic|britpop|aor|krautrock|prog"),
    ("Dance", "Electronic", "dance|edm|eurodance|euro dance|italo|club|big room"),
    ("Pop", "Pop", "pop|easy listening|vocal|vocals|schlager|chanson|adult contemporary|boy band|girl group|"
                   "variete|karaoke"),
    ("Electronic", "Electronic", "electronic|electro|electronica|electronics|synth|bass|instrumental"),
)
_PARENT: Dict[str, str] = {name: parent for name, parent, _words in _RULES}
_WORDS = tuple((name, re.compile(r"(?:^| )(?:" + words + r")(?: |$)")) for name, _parent, words in _RULES)

#: what a service says when it doesn't know better. a second tag of the same
#: family that says more is the one to go by
BROAD = frozenset({"Electronic", "Dance", "Pop", "Rock", "Alternative"})
#: what a record is, not what somebody plays: a christmas album doesn't make a
#: christmas singer. only when there's nothing else to go by
RECORDS = frozenset({"Holiday", "Spoken", "Kids"})


def _plain(tag: Any) -> str:
    text = re.sub(r"&|\+", " and ", str(tag or "").casefold())
    text = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^\w]+", " ", text.replace("'n'", " n ").replace("'", "")).split())


@lru_cache(maxsize=20_000)
def genre_of(tag: str) -> Optional[str]:
    """the map's name for a tag. one no line knows keeps its own name"""
    text = _plain(tag)
    if not text:
        return None
    for name, words in _WORDS:
        if words.search(text):
            return name
    return text.title() if len(text) <= 32 else None


def parent_of(genre: str) -> str:
    return _PARENT.get(genre, OTHER)


def pick(tags: Optional[Iterable[Any]]) -> Optional[str]:
    """the one genre an artist's tags come down to: the first, unless it's a
    broad one and a later tag says more about the same family. a long list is
    everything anybody ever called them, in no order: there, most tags win"""
    known = [g for g in (genre_of(str(t)) for t in tags or () if t) if g]
    known = [g for g in known if g not in RECORDS] or known
    if not known:
        return None
    if len(known) > 4:
        return Counter(known).most_common(1)[0][0]
    if known[0] in BROAD:
        for genre in known[1:]:
            if genre not in BROAD and parent_of(genre) == parent_of(known[0]):
                return genre
    return known[0]


def voted(own: Iterable[Any], services: Sequence[Iterable[Any]] = (),
          albums: Sequence[Iterable[Any]] = ()) -> Optional[str]:
    """the one genre going by everything there is: an artist's own tags, what
    each service calls them, and what's on their albums. one wrong word can't
    decide it (a tag says Paul McCartney is Electronic, thirty of his albums
    say rock)"""
    votes: Dict[str, float] = {}

    def vote(tags: Iterable[Any], weight: float, falls: float = 1.0) -> None:
        # "Pop/Rock" is what one database calls everything
        said = [g for g in dict.fromkeys(genre_of(t) for t in map(str, tags) if t and t.casefold() != "pop/rock") if g]
        for genre in said:
            # next to another word "Electronic" only says there's a synth in it
            thin = .4 if genre == "Electronic" and (falls < 1 or len(said) > 1) else .6 if genre == "Dance" else 1.0
            votes[genre] = votes.get(genre, 0.0) + weight * (.15 if genre in RECORDS else thin)
            weight *= falls

    vote(own, 1.2, .6)
    for tags in services:
        vote(tags, 1.2 / len(services), .6)
    said = [tags for tags in ([t for t in album if t] for album in albums) if tags]
    for tags in said:
        vote(tags, 2.0 / (len(said) + 2) / len(tags))
    if not votes:
        return None
    best = max(votes, key=lambda g: (votes[g], g))
    if best in BROAD or best == "Hip-Hop":
        # lo-fi is made of both, and a service only knows hip-hop
        closer = [g for g in votes if g not in BROAD and g not in RECORDS and g != best
                  and (parent_of(g) == parent_of(best) or (g, best) == ("Lo-fi", "Hip-Hop"))]
        closest = max(closer, key=lambda g: (votes[g], g), default=None)
        if closest and votes[closest] >= votes[best] * .45:
            return closest
    return best


def places(genres: Sequence[Optional[str]], *, least: Optional[int] = None) -> List[Optional[str]]:
    """where everybody goes when each genre gets an island: a genre with too
    few goes to its parent, and one without a parent to Other"""
    counts = Counter(g for g in genres if g)
    least = max(6, round(len(genres) * .0025)) if least is None else least
    into: Dict[str, str] = {}
    for genre, n in counts.items():
        into[genre] = genre if n >= least else parent_of(genre)
    after = Counter()
    for genre, n in counts.items():
        after[into[genre]] += n
    for genre, home in into.items():
        if after[home] < least and home != OTHER:
            into[genre] = OTHER
    return [into[g] if g else None for g in genres]


__all__ = ["BROAD", "OTHER", "RECORDS", "genre_of", "parent_of", "pick", "places", "voted"]
