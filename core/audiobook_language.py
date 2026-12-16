"""One key per audiobook language, for the search language filter.

Audible reports a book's language as a lowercase english name ("english",
"german", "brazilian_portuguese"), a listener or an api caller types whatever
they think of first ("de", "deu", "Deutsch", "pt-BR"), and the two have to
meet. Everything here turns any of those into one key: an iso 639-1 code, with
a region where the catalogue tells regional editions apart ("pt-br"), so the
browser can name it in the listener's own ui language.

A value nobody mapped is kept as its own slug rather than dropped: an Audible
language missing from the table still gets its own filter entry, it just reads
in english.

Pure and stdlib only. The audiobook side must not import core.video, which has
its own subtitle language table; this is the audiobook copy, shaped for
catalogue values.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

# key -> english label. The label is only a fallback for a browser without
# Intl.DisplayNames and for api callers; the page names languages itself.
_LABELS: Dict[str, str] = {
    "af": "Afrikaans", "ar": "Arabic", "bg": "Bulgarian", "bn": "Bengali",
    "ca": "Catalan", "cs": "Czech", "cy": "Welsh", "da": "Danish",
    "de": "German", "el": "Greek", "en": "English", "es": "Spanish",
    "et": "Estonian", "eu": "Basque", "fa": "Persian", "fi": "Finnish",
    "fr": "French", "ga": "Irish", "gl": "Galician", "gu": "Gujarati",
    "he": "Hebrew", "hi": "Hindi", "hr": "Croatian", "hu": "Hungarian",
    "id": "Indonesian", "is": "Icelandic", "it": "Italian", "ja": "Japanese",
    "kn": "Kannada", "ko": "Korean", "la": "Latin", "lt": "Lithuanian",
    "lv": "Latvian", "ml": "Malayalam", "mr": "Marathi", "ms": "Malay",
    "nl": "Dutch", "no": "Norwegian", "pa": "Punjabi", "pl": "Polish",
    "pt": "Portuguese", "pt-br": "Brazilian Portuguese", "ro": "Romanian",
    "ru": "Russian", "sk": "Slovak", "sl": "Slovenian", "sr": "Serbian",
    "sv": "Swedish", "sw": "Swahili", "ta": "Tamil", "te": "Telugu",
    "th": "Thai", "tl": "Filipino", "tr": "Turkish", "uk": "Ukrainian",
    "ur": "Urdu", "vi": "Vietnamese", "yue": "Cantonese", "zh": "Chinese",
    "zh-cn": "Simplified Chinese", "zh-tw": "Traditional Chinese",
}

# iso 639-2 (bibliographic and terminology forms) -> key.
_ISO3: Dict[str, str] = {
    "afr": "af", "ara": "ar", "bul": "bg", "ben": "bn", "cat": "ca",
    "ces": "cs", "cze": "cs", "cym": "cy", "wel": "cy", "dan": "da",
    "deu": "de", "ger": "de", "ell": "el", "gre": "el", "eng": "en",
    "spa": "es", "est": "et", "eus": "eu", "baq": "eu", "fas": "fa",
    "per": "fa", "fin": "fi", "fra": "fr", "fre": "fr", "gle": "ga",
    "glg": "gl", "guj": "gu", "heb": "he", "hin": "hi", "hrv": "hr",
    "hun": "hu", "ind": "id", "isl": "is", "ice": "is", "ita": "it",
    "jpn": "ja", "kan": "kn", "kor": "ko", "lat": "la", "lit": "lt",
    "lav": "lv", "mal": "ml", "mar": "mr", "msa": "ms", "may": "ms",
    "nld": "nl", "dut": "nl", "nor": "no", "nob": "no", "nno": "no",
    "pan": "pa", "pol": "pl", "por": "pt", "ron": "ro", "rum": "ro",
    "rus": "ru", "slk": "sk", "slo": "sk", "slv": "sl", "srp": "sr",
    "swe": "sv", "swa": "sw", "tam": "ta", "tel": "te", "tha": "th",
    "tgl": "tl", "fil": "tl", "tur": "tr", "ukr": "uk", "urd": "ur",
    "vie": "vi", "zho": "zh", "chi": "zh",
}

# Two-letter codes that are a variant of a language listed under another
# code: Bokmål and Nynorsk are both Norwegian on every storefront.
_ISO2_ALIASES: Dict[str, str] = {"nb": "no", "nn": "no"}

# Names, english and native, -> key. Audible's own values are the english
# lowercase names with underscores ("brazilian_portuguese", "mandarin_chinese"),
# which the slugging below turns into the same spelling as these.
_NAMES: Dict[str, str] = {
    "afrikaans": "af", "arabic": "ar", "bulgarian": "bg", "bengali": "bn",
    "catalan": "ca", "catala": "ca", "czech": "cs", "cestina": "cs",
    "welsh": "cy", "danish": "da", "dansk": "da",
    "german": "de", "deutsch": "de", "greek": "el",
    "english": "en", "spanish": "es", "espanol": "es", "castellano": "es",
    "castilian": "es", "castilian_spanish": "es", "latin_american_spanish": "es",
    "estonian": "et", "basque": "eu", "euskara": "eu",
    "persian": "fa", "farsi": "fa", "finnish": "fi", "suomi": "fi",
    "french": "fr", "francais": "fr", "irish": "ga", "galician": "gl",
    "galego": "gl", "gujarati": "gu", "hebrew": "he", "hindi": "hi",
    "croatian": "hr", "hrvatski": "hr", "hungarian": "hu", "magyar": "hu",
    "indonesian": "id", "icelandic": "is", "islenska": "is",
    "italian": "it", "italiano": "it", "japanese": "ja", "nihongo": "ja",
    "kannada": "kn", "korean": "ko", "latin": "la", "lithuanian": "lt",
    "latvian": "lv", "malayalam": "ml", "marathi": "mr", "malay": "ms",
    "dutch": "nl", "nederlands": "nl", "flemish": "nl",
    "norwegian": "no", "norsk": "no", "norwegian_bokmal": "no",
    "bokmal": "no", "nynorsk": "no", "norwegian_nynorsk": "no",
    "punjabi": "pa", "polish": "pl", "polski": "pl",
    "portuguese": "pt", "portugues": "pt", "european_portuguese": "pt",
    "portuguese_portugal": "pt",
    "brazilian_portuguese": "pt-br", "portuguese_brazil": "pt-br",
    "portuguese_brazilian": "pt-br", "brazilian": "pt-br",
    "romanian": "ro", "romana": "ro", "russian": "ru",
    "slovak": "sk", "slovenian": "sl", "serbian": "sr", "swedish": "sv",
    "svenska": "sv", "swahili": "sw", "tamil": "ta", "telugu": "te",
    "thai": "th", "filipino": "tl", "tagalog": "tl", "turkish": "tr",
    "turkce": "tr", "ukrainian": "uk", "urdu": "ur", "vietnamese": "vi",
    "chinese": "zh", "mandarin": "zh", "mandarin_chinese": "zh",
    # cantonese is its own spoken language: a Cantonese reading is not a
    # Mandarin one, so it does not fold into zh
    "cantonese": "yue", "cantonese_chinese": "yue", "simplified_chinese": "zh-cn", "chinese_simplified": "zh-cn",
    "traditional_chinese": "zh-tw", "chinese_traditional": "zh-tw",
}

# Values that say "no language" rather than naming one.
_UNKNOWN = frozenset({"", "und", "unknown", "none", "null", "n_a", "na", "zxx", "mul"})

# A tag like "pt-BR", "en_GB" or "es-419" (a UN M.49 region). Only pt and zh
# keep their region: those are the ones the catalogue sells as separate
# editions. Any other region folds into the bare language, so "en-GB" and
# "english" land on one entry. zh-HK is Hong Kong, which reads Cantonese.
_TAG = re.compile(r"^([a-z]{2,3})[-_]([a-z]{2,4}|[0-9]{3})$")
_KEEP_REGION = {("pt", "br"): "pt-br", ("zh", "cn"): "zh-cn", ("zh", "hans"): "zh-cn",
                ("zh", "tw"): "zh-tw", ("zh", "hant"): "zh-tw", ("zh", "hk"): "yue"}

# Accented letters, folded so "Español" and "espanol" are one name.
_FOLD = str.maketrans("áàâäãåçéèêëíìîïñóòôöõúùûüýœæ", "aaaaaaceeeeiiiinooooouuuuyoa")


def _slug(value: Any) -> str:
    text = str(value or "").strip().lower().translate(_FOLD)
    return re.sub(r"[^a-z0-9]+", "_", text).strip("_")


def language_key(value: Any) -> str:
    """The one key for a language value, or "" when it names none.

    "english" / "en" / "eng" / "English" -> "en"; "deutsch" / "ger" -> "de";
    "brazilian_portuguese" / "pt-BR" -> "pt-br"; "en-GB" -> "en". A value the
    tables do not know comes back as its own slug ("klingon"), so it still
    filters against itself. Pure, never raises.
    """
    raw = str(value or "").strip().lower()
    tag = _TAG.match(raw)
    if tag:
        base = language_key(tag.group(1))
        region = tag.group(2)
        if base:
            return _KEEP_REGION.get((base, region), base)
    slug = _slug(value)
    if slug in _UNKNOWN:
        return ""
    if slug in _ISO2_ALIASES:
        return _ISO2_ALIASES[slug]
    if slug in _LABELS:
        return slug
    if slug in _ISO3:
        return _ISO3[slug]
    if slug in _NAMES:
        return _NAMES[slug]
    return slug


def language_label(key: str) -> str:
    """English name for a key, the slug title-cased when the table has none."""
    if not key:
        return ""
    if key in _LABELS:
        return _LABELS[key]
    return key.replace("_", " ").title()


def language_matches(value: Any, wanted: str) -> bool:
    """True when a book in ``value`` is in the ``wanted`` key's language.

    A regional edition counts as the bare language (a Brazilian Portuguese book
    is Portuguese), never the other way round. A book with no language never
    matches a chosen one: the filter cannot vouch for it.
    """
    have = language_key(value)
    if not have or not wanted:
        return False
    return have == wanted or ("-" not in wanted and have.split("-", 1)[0] == wanted)


def language_facets(values: Iterable[Any], selected: Optional[str] = None) -> List[Dict[str, Any]]:
    """The languages present in a result set, most common first, with counts.

    ``selected`` is always listed, counted by the filter's own rule, so its
    count is the number of books choosing it keeps: Portuguese counts the
    Brazilian Portuguese books too. A remembered choice the results do not
    contain shows at zero, so it can still be seen and cleared. Books with no
    language are left out: they are not a language.
    """
    counts: Dict[str, int] = {}
    keys: List[str] = []
    for value in values:
        key = language_key(value)
        if key:
            keys.append(key)
            counts[key] = counts.get(key, 0) + 1
    if selected:
        counts[selected] = sum(1 for key in keys if language_matches(key, selected))
    ordered: List[Tuple[str, int]] = sorted(
        counts.items(), key=lambda pair: (-pair[1], language_label(pair[0]).lower()),
    )
    return [{"key": key, "label": language_label(key), "count": count} for key, count in ordered]


__all__ = ["language_key", "language_label", "language_matches", "language_facets"]
