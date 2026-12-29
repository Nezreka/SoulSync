"""explore: hand-picked corners of music, and which of them come first for you.

each card is a place to start (a scene, a city, a label, a producer, an era)
with eight artists who made it. opening one is a mix of their songs
(core/player/explore.py). this file is the cards and the order they come in,
nothing here reads a database.
"""

from __future__ import annotations

import hashlib
from datetime import date, datetime, timedelta
from typing import Any, Dict, Iterable, List, Mapping, NamedTuple, Optional, Sequence, Tuple

KINDS = {
    "scene": "Scene", "city": "City", "label": "Record label", "producer": "Behind the glass",
    "movement": "Movement", "voices": "Voices", "craft": "Craft", "deep-cuts": "Deep cuts", "era": "Era",
    "yours": "Made for you",
}

# near = like what you play, step = a step away from it, new = somewhere else
RINGS = ("near", "step", "new")

GENRES: Tuple[Tuple[str, str], ...] = (
    ("pop", "Pop"), ("rock", "Rock"), ("indie", "Indie & shoegaze"), ("hip-hop", "Hip-hop"),
    ("soul", "Soul & R&B"), ("funk", "Funk & disco"), ("electronic", "Electronic"),
    ("dance", "House, techno & jungle"), ("ambient", "Ambient & experimental"), ("metal", "Metal"),
    ("punk", "Punk"), ("new-wave", "New wave & post-punk"), ("folk", "Folk"), ("country", "Country"),
    ("blues", "Blues"), ("jazz", "Jazz"), ("classical", "Classical"), ("reggae", "Reggae & dub"),
    ("latin", "Latin"), ("african", "African"),
)

# what a library calls these genres, to know how close one is without the taste map
GENRE_WORDS: Dict[str, Tuple[str, ...]] = {
    "pop": ("pop", "dance pop", "k-pop", "teen pop"), "rock": ("rock", "grunge", "classic rock", "britpop"),
    "indie": ("indie", "indie rock", "alternative", "shoegaze", "dream pop", "alternative rock"),
    "hip-hop": ("hip hop", "hip-hop", "rap", "rap/hip hop", "trap"),
    "soul": ("soul", "r&b", "neo soul", "neo-soul", "motown"), "funk": ("funk", "disco", "boogie"),
    "electronic": ("electronic", "electro", "idm", "electronica", "trip hop", "synthwave"),
    "dance": ("house", "techno", "jungle", "drum and bass", "dance"),
    "ambient": ("ambient", "experimental", "drone", "krautrock"),
    "metal": ("metal", "heavy metal", "doom metal", "thrash metal", "progressive metal"),
    "punk": ("punk", "hardcore", "punk rock", "post-hardcore", "emo"),
    "new-wave": ("new wave", "post-punk", "synthpop", "synth-pop"),
    "folk": ("folk", "singer-songwriter", "indie folk", "acoustic"), "country": ("country", "americana", "bluegrass"),
    "blues": ("blues", "electric blues", "blues rock"), "jazz": ("jazz", "bebop", "hard bop", "fusion"),
    "classical": ("classical", "modern classical", "soundtrack"), "reggae": ("reggae", "dub", "ska", "dancehall"),
    "latin": ("latin", "reggaeton", "salsa", "bossa nova", "mpb", "latin music"),
    "african": ("afrobeat", "african music", "highlife", "world"),
}


class Card(NamedTuple):
    id: str
    title: str
    blurb: str
    genres: Tuple[str, ...]
    when: Tuple[str, ...]        # the parts of the day it suits
    artists: Tuple[str, ...]

    @property
    def kind(self) -> str:
        return next(k for k in KINDS if self.id.startswith(k + "-"))


def _c(id: str, title: str, blurb: str, genres: str, when: str, *artists: str) -> Card:
    return Card(id, title, blurb, tuple(genres.split()), tuple(when.split()), artists)


CARDS: Tuple[Card, ...] = (
    _c("scene-bristol", "The Bristol sound", "Slow breaks, dub bass and rainy nights.", "electronic", "evening night",
       "Massive Attack", "Portishead", "Tricky", "Smith & Mighty", "Beth Gibbons", "Martina Topley-Bird", "Alpha",
       "Roni Size"),
    _c("scene-south-london-jazz", "South London jazz", "Afrobeat drums, broken beat and big horns.", "jazz",
       "evening weekend", "Ezra Collective", "Nubya Garcia", "Sons of Kemet", "Yussef Dayes", "Moses Boyd", "KOKOROKO",
       "Joe Armon-Jones", "The Comet Is Coming"),
    _c("scene-pacific-northwest", "Pacific Northwest indie", "Lo-fi guitars and overcast hooks.", "indie rock",
       "morning afternoon", "Built to Spill", "Modest Mouse", "The Microphones", "Elliott Smith",
       "Death Cab for Cutie", "Sleater-Kinney", "Sunny Day Real Estate", "Beat Happening"),
    _c("scene-laurel-canyon", "Laurel Canyon", "Harmonies from one street in the hills, around 1970.", "folk rock",
       "morning weekend", "Joni Mitchell", "Crosby, Stills & Nash", "Carole King", "Jackson Browne", "The Byrds",
       "Linda Ronstadt", "James Taylor", "Buffalo Springfield"),
    _c("scene-seattle", "Seattle, 1991", "Flannel, feedback and a very loud year.", "rock", "afternoon evening",
       "Nirvana", "Pearl Jam", "Soundgarden", "Alice in Chains", "Mudhoney", "Screaming Trees", "Temple of the Dog",
       "Mother Love Bone"),
    _c("scene-britpop", "Britpop", "Big choruses and bigger rivalries.", "rock indie", "afternoon weekend",
       "Oasis", "Blur", "Pulp", "Suede", "Elastica", "Supergrass", "The Verve", "Ash"),

    _c("city-detroit", "Detroit techno", "Soulful chords, drum machines and late nights.", "dance", "night weekend",
       "Derrick May", "Juan Atkins", "Moodymann", "Theo Parrish", "Carl Craig", "Robert Hood", "Jeff Mills",
       "Drexciya"),
    _c("city-tokyo", "Tokyo city pop", "Studio funk for a drive along the bay.", "pop funk", "evening afternoon",
       "Tatsuro Yamashita", "Mariya Takeuchi", "Anri", "Taeko Onuki", "Miki Matsubara", "Toshiki Kadomatsu",
       "Casiopea", "Yellow Magic Orchestra"),
    _c("city-kingston", "Kingston echo chamber", "Tape delay, heavy bass and version sides.", "reggae",
       "afternoon weekend", "King Tubby", "Lee “Scratch” Perry", "Augustus Pablo", "Scientist", "Burning Spear",
       "The Congos", "Horace Andy", "Bob Marley & The Wailers"),
    _c("city-atlanta", "Atlanta", "How the South took over hip-hop.", "hip-hop", "evening night",
       "OutKast", "Goodie Mob", "T.I.", "Gucci Mane", "Future", "Migos", "Young Thug", "21 Savage"),
    _c("city-new-york", "New York golden age", "Dusty drums and the sharpest words of the 90s.", "hip-hop",
       "afternoon evening", "Nas", "Wu-Tang Clan", "A Tribe Called Quest", "The Notorious B.I.G.", "Gang Starr",
       "Mobb Deep", "De La Soul", "Jay-Z"),
    _c("city-havana", "Havana nights", "Son, bolero and a dance floor full of grandparents.", "latin",
       "evening weekend", "Buena Vista Social Club", "Ibrahim Ferrer", "Compay Segundo", "Omara Portuondo",
       "Rubén González", "Celia Cruz", "Eliades Ochoa", "Afro-Cuban All Stars"),
    _c("city-seoul", "Seoul", "The groups that made K-pop a world language.", "pop", "afternoon weekend",
       "BTS", "BLACKPINK", "SEVENTEEN", "TWICE", "Stray Kids", "NewJeans", "IU", "EXO"),

    _c("label-warp", "Warp Records", "Electronic music for listening at home.", "electronic ambient",
       "night afternoon", "Aphex Twin", "Boards of Canada", "Autechre", "Squarepusher", "Broadcast", "Plaid", "LFO",
       "Nightmares on Wax"),
    _c("label-4ad", "4AD", "Cathedral guitars and beautiful sleeves.", "indie", "evening night",
       "Cocteau Twins", "Lush", "This Mortal Coil", "Dead Can Dance", "Pixies", "The Breeders", "Throwing Muses",
       "Red House Painters"),
    _c("label-blue-note", "Blue Note after midnight", "Hard bop from the room everybody wanted to record in.", "jazz",
       "evening night", "Art Blakey & The Jazz Messengers", "Hank Mobley", "Grant Green", "Joe Henderson",
       "Lee Morgan", "Horace Silver", "Dexter Gordon", "Wayne Shorter"),
    _c("label-motown", "Motown", "The sound of young America.", "soul pop", "morning weekend",
       "Marvin Gaye", "Stevie Wonder", "The Supremes", "The Temptations", "Smokey Robinson & The Miracles",
       "Four Tops", "Martha Reeves & The Vandellas", "The Jackson 5"),
    _c("label-stax", "Stax, Memphis", "Horns, sweat and the best house band in soul.", "soul funk", "afternoon evening",
       "Otis Redding", "Sam & Dave", "Booker T. & the M.G.’s", "Isaac Hayes", "The Staple Singers", "Carla Thomas",
       "Eddie Floyd", "Rufus Thomas"),

    _c("producer-j-dilla", "The J Dilla swing", "Chopped soul and drums that lean back.", "hip-hop",
       "afternoon evening", "J Dilla", "Madlib", "Nujabes", "Slum Village", "Common", "The Pharcyde", "Pete Rock",
       "Flying Lotus"),
    _c("producer-brian-eno", "Brian Eno in the studio", "The records he made, and the ones he had a hand in.",
       "ambient new-wave", "morning night", "Brian Eno", "Harold Budd", "Cluster", "Talking Heads", "David Bowie",
       "Roxy Music", "Jon Hassell", "Devo"),
    _c("producer-kevin-shields", "Walls of guitar", "Everything My Bloody Valentine set loose.", "indie",
       "evening night", "My Bloody Valentine", "Slowdive", "Ride", "Lush", "Swervedriver", "Pale Saints", "Nothing",
       "Drop Nineteens"),
    _c("producer-max-martin", "Max Martin's hooks", "One songwriter, twenty five years of number ones.", "pop",
       "morning afternoon", "Britney Spears", "Backstreet Boys", "Katy Perry", "Taylor Swift", "The Weeknd", "P!nk",
       "Kelly Clarkson", "Ariana Grande"),
    _c("producer-quincy-jones", "Quincy Jones at the desk", "The smoothest studio of the late 70s.", "funk soul",
       "evening weekend", "Quincy Jones", "Michael Jackson", "George Benson", "The Brothers Johnson", "Patti Austin",
       "James Ingram", "Rufus & Chaka Khan", "Donna Summer"),

    _c("movement-krautrock", "Krautrock", "Steady beats down an endless autobahn.", "ambient rock",
       "afternoon night", "CAN", "NEU!", "Kraftwerk", "Harmonia", "Faust", "Cluster", "Tangerine Dream",
       "Amon Düül II"),
    _c("movement-post-punk", "Post-punk, 1978 to 1983", "Scratchy guitars and basslines borrowed from dub.",
       "new-wave punk", "evening afternoon", "Wire", "Gang of Four", "Joy Division", "This Heat",
       "Public Image Ltd", "The Fall", "Siouxsie and the Banshees", "Talking Heads"),
    _c("movement-afrobeat", "Lagos afrobeat", "Twenty minute grooves with a message.", "african funk",
       "afternoon weekend", "Fela Kuti", "Tony Allen", "William Onyeabor", "Antibalas", "Ebo Taylor",
       "King Sunny Adé", "Seun Kuti", "Orlando Julius"),
    _c("movement-tropicalia", "Tropicália", "Brazil, 1968: bossa nova plugged in.", "latin", "morning weekend",
       "Caetano Veloso", "Gilberto Gil", "Os Mutantes", "Gal Costa", "Tom Zé", "Jorge Ben Jor", "Novos Baianos",
       "Rita Lee"),
    _c("movement-british-metal", "New wave of British heavy metal", "Twin guitars and a lot of denim.", "metal",
       "afternoon evening", "Iron Maiden", "Judas Priest", "Saxon", "Motörhead", "Diamond Head", "Def Leppard",
       "Girlschool", "Angel Witch"),
    _c("movement-synthwave", "Synthwave", "The 80s as they never quite were.", "electronic", "night weekend",
       "The Midnight", "Kavinsky", "Perturbator", "Chromatics", "Carpenter Brut", "FM-84", "Com Truise", "College"),
    _c("movement-reggaeton", "Reggaetón", "From San Juan to everywhere.", "latin pop", "evening weekend",
       "Daddy Yankee", "Don Omar", "Tego Calderón", "Wisin & Yandel", "Ivy Queen", "J Balvin", "Bad Bunny",
       "KAROL G"),
    _c("movement-california-punk", "California punk", "Fast, short and melodic.", "punk", "afternoon weekend",
       "Green Day", "Rancid", "NOFX", "Bad Religion", "The Offspring", "Descendents", "Dead Kennedys", "Black Flag"),
    _c("movement-outlaw-country", "Outlaw country", "Nashville rules, broken.", "country", "afternoon evening",
       "Willie Nelson", "Waylon Jennings", "Johnny Cash", "Merle Haggard", "Kris Kristofferson", "Jessi Colter",
       "David Allan Coe", "Townes Van Zandt"),

    _c("voices-neo-soul", "Neo-soul voices", "Stacked harmonies over a lazy pocket.", "soul", "evening weekend",
       "D’Angelo", "Erykah Badu", "Cleo Sol", "Sade", "Jill Scott", "Maxwell", "Lauryn Hill", "Solange"),
    _c("voices-quiet-folk", "Close to the microphone", "One guitar, one voice, nothing to hide behind.", "folk",
       "morning night", "Nick Drake", "Vashti Bunyan", "Adrianne Lenker", "Leonard Cohen", "Iron & Wine",
       "José González", "Laura Marling", "Townes Van Zandt"),
    _c("voices-desert-blues", "Desert blues", "Sahara guitars and handclaps.", "african blues", "afternoon evening",
       "Tinariwen", "Ali Farka Touré", "Mdou Moctar", "Bombino", "Songhoy Blues", "Vieux Farka Touré",
       "Oumou Sangaré", "Etran de L’Aïr"),
    _c("voices-new-country", "New country voices", "Old stories from people who don't care for radio.", "country folk",
       "morning evening", "Chris Stapleton", "Sturgill Simpson", "Kacey Musgraves", "Tyler Childers", "Jason Isbell",
       "Margo Price", "Zach Bryan", "Colter Wall"),

    _c("craft-piano-and-strings", "Felt piano and strings", "Quiet rooms for a slow morning.", "classical ambient",
       "morning afternoon", "Nils Frahm", "Max Richter", "Ólafur Arnalds", "Ryuichi Sakamoto", "Ludovico Einaudi",
       "Hania Rani", "Dustin O’Halloran", "Jóhann Jóhannsson"),
    _c("craft-composers", "The composers", "The ones you know, before the first coffee.", "classical",
       "morning weekend", "Johann Sebastian Bach", "Ludwig van Beethoven", "Wolfgang Amadeus Mozart",
       "Frédéric Chopin", "Claude Debussy", "Erik Satie", "Franz Schubert", "Antonio Vivaldi"),
    _c("craft-heavy-riffs", "Slow and enormous", "Doom and post-metal that takes its time.", "metal", "night evening",
       "Sleep", "Neurosis", "Russian Circles", "Electric Wizard", "Isis", "Cult of Luna", "YOB", "Pallbearer"),
    _c("craft-jungle", "Atmospheric jungle", "Chopped breaks over deep, warm bass.", "dance electronic",
       "night afternoon", "LTJ Bukem", "Goldie", "Photek", "Calibre", "Roni Size", "Source Direct", "4hero",
       "Omni Trio"),
    _c("craft-electric-blues", "Electric blues guitar", "Six strings, twelve bars.", "blues", "evening weekend",
       "B.B. King", "Muddy Waters", "Buddy Guy", "Albert King", "Stevie Ray Vaughan", "Howlin’ Wolf",
       "Freddie King", "John Lee Hooker"),
    _c("craft-music-for-rooms", "Music for rooms", "It fills the air and asks for nothing.", "ambient",
       "morning night", "Stars of the Lid", "William Basinski", "Tim Hecker", "Grouper", "Harold Budd",
       "Hiroshi Yoshimura", "Laraaji", "Brian Eno"),

    _c("deep-cuts-dub-techno", "Dub techno", "Chords sinking slowly under water.", "dance ambient", "night",
       "Basic Channel", "DeepChord", "Rhythm & Sound", "Shinichi Atobe", "Vladislav Delay", "Maurizio", "Monolake",
       "Fluxion"),
    _c("deep-cuts-lost-folk", "Lost folk records", "Hardly heard then, loved decades later.", "folk", "morning evening",
       "Sibylle Baier", "Karen Dalton", "Linda Perhacs", "Michael Hurley", "Vashti Bunyan", "Bridget St. John",
       "Judee Sill", "Connie Converse"),
    _c("deep-cuts-abstract-hip-hop", "Abstract hip-hop", "No drums needed, every word counts.", "hip-hop",
       "night evening", "MF DOOM", "billy woods", "MIKE", "Quasimoto", "Earl Sweatshirt", "Armand Hammer", "Ka",
       "Roc Marciano"),

    _c("era-1967", "1967", "The year the studio became an instrument.", "rock", "afternoon weekend",
       "The Beatles", "The Beach Boys", "Jimi Hendrix", "The Doors", "The Velvet Underground", "Love",
       "Jefferson Airplane", "Pink Floyd"),
    _c("era-1970s-disco", "The disco years", "Strings, handclaps and a mirror ball.", "funk dance", "evening weekend",
       "Chic", "Donna Summer", "Sylvester", "Sister Sledge", "Giorgio Moroder", "Cerrone", "Arthur Russell",
       "Patrick Cowley"),
    _c("era-1984", "1984 on the radio", "Every song a video.", "pop new-wave", "morning afternoon",
       "Prince", "Madonna", "Cyndi Lauper", "Duran Duran", "Tears for Fears", "Eurythmics", "a-ha", "Depeche Mode"),
    _c("era-1990s-post-hardcore", "90s post-hardcore", "Basement shows and guitars that argue.", "punk indie",
       "afternoon evening", "Fugazi", "Unwound", "Drive Like Jehu", "Jawbox", "Quicksand", "At the Drive-In",
       "Refused", "Shellac"),
    _c("era-2000s-indie", "The 2000s come alive", "Skinny jeans and one great riff each.", "indie rock",
       "evening weekend", "The Strokes", "Interpol", "Arcade Fire", "Yeah Yeah Yeahs", "LCD Soundsystem",
       "The White Stripes", "TV on the Radio", "Bloc Party"),
)

BY_ID: Dict[str, Card] = {c.id: c for c in CARDS}


# ── what comes first ─────────────────────────────────────────────────────

REST_DAYS = 7           # shown and left alone: it steps back this long
_RING_FIRST = {"near": 0.62, "step": 0.56, "new": 0.44}


class Seen(NamedTuple):
    """what one profile did with one card"""
    shown_on: Optional[str] = None      # the last day it was on their page
    days: int = 0                       # days shown since it was last opened
    opened_on: Optional[str] = None
    hidden_until: Optional[str] = None


def day_part(now: datetime) -> str:
    return ("morning" if 5 <= now.hour < 11 else "afternoon" if 11 <= now.hour < 17
            else "evening" if 17 <= now.hour < 22 else "night")


def suits(card: Card, now: datetime) -> bool:
    return day_part(now) in card.when or ("weekend" in card.when and now.weekday() >= 5)


def genre_fit(card: Card, weights: Mapping[str, float]) -> float:
    """how much of what you play is this card's genres, when there's no taste map"""
    total = sum(weights.values())
    words = {w for g in card.genres for w in GENRE_WORDS[g]}
    return min(1.0, 2 * sum(v for g, v in weights.items() if g in words) / total) if total > 0 else 0.0


def ring(fit: float, played: int = 0) -> str:
    """``played``: how many of its artists you play already"""
    return "near" if fit >= 0.5 or played >= 3 else "step" if fit >= 0.25 or played else "new"


def _luck(profile_id: int, card_id: str, day: date) -> float:
    """a little of a different order every day, the same all day"""
    digest = hashlib.sha256(f"{profile_id}:{card_id}:{day.isoformat()}".encode()).digest()
    return int.from_bytes(digest[:2], "big") / 65535 * 0.08


def resting(seen: Optional[Seen], today: date) -> bool:
    """on their page on an earlier day this week and never opened. today
    doesn't count: the page mustn't change its order while they look at it"""
    if not seen or not seen.shown_on or seen.shown_on >= today.isoformat():
        return False
    since = (today - timedelta(days=REST_DAYS)).isoformat()
    return seen.shown_on >= since and not (seen.opened_on and seen.opened_on >= seen.shown_on)


def rank(rows: Iterable[Tuple[Card, float, str]], seen: Mapping[str, Seen], *, profile_id: int,
         now: datetime) -> List[Tuple[Card, float, str]]:
    """(card, fit, ring) in the order this profile sees them now. hidden ones are left out"""
    today = now.date()
    scored = []
    for card, fit, where in rows:
        mine = seen.get(card.id)
        if mine and mine.hidden_until and mine.hidden_until > today.isoformat():
            continue
        score = _RING_FIRST[where] + fit * 0.25 + 0.1 * suits(card, now) + _luck(profile_id, card.id, today)
        if resting(mine, today):
            score -= 0.45 + min(0.25, 0.05 * mine.days)
        scored.append((score, card, fit, where))
    scored.sort(key=lambda s: (-s[0], s[1].id))
    out = [(card, fit, where) for _s, card, fit, where in scored]
    # one from somewhere else among the first six, or the page only ever agrees with you
    if len(out) > 6 and not any(where == "new" for _c, _f, where in out[:6]):
        far = next((i for i, row in enumerate(out) if row[2] == "new"), None)
        if far is not None:
            out.insert(5, out.pop(far))
    return out


def take_turns(streams: Sequence[Sequence[Any]], size: int) -> List[Any]:
    """one from each, round and round"""
    out: List[Any] = []
    for n in range(max((len(s) for s in streams), default=0)):
        for s in streams:
            if n < len(s):
                out.append(s[n])
                if len(out) >= size:
                    return out
    return out
