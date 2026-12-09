"""Lyrics AI translation (OpenAI-compatible / Ollama) and romanisation (Wave 1).

- Keeps bilingual lyrics already inside files intact.
- Adds AI translation via any OpenAI-compatible ``/chat/completions`` endpoint
  (including local Ollama, no cloud key required), cached per track + language
  in ``lib2_lyrics_translations``.
- Adds romanisation (Korean Hangul Revised Romanization, Japanese Hiragana /
  Katakana Hepburn, Cyrillic transliteration, plus optional pypinyin/pykakasi
  or AI romanisation for Kanji/Hanzi).
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlparse

import requests

from utils.logging_config import get_logger

logger = get_logger("lyrics_translate")

DEFAULT_AI_BASE_URL = "http://localhost:11434/v1"
DEFAULT_AI_MODEL = "llama3.2"
DEFAULT_TARGET_LANGUAGE = "en"
AI_TIMEOUT = (5.0, 45.0)

LIB2_LYRICS_TRANSLATIONS_DDL = """
CREATE TABLE IF NOT EXISTS lib2_lyrics_translations (
    track_id INTEGER NOT NULL,
    target_language TEXT NOT NULL,
    mode TEXT NOT NULL,
    source_hash TEXT NOT NULL,
    provider TEXT NOT NULL DEFAULT 'ai',
    lines_json TEXT NOT NULL,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (track_id, target_language, mode, source_hash)
)
"""

# ── Script detection ────────────────────────────────────────────────────────

_NON_LATIN_RE = re.compile(
    r"[\u3040-\u309F\u30A0-\u30FF\u3400-\u4DBF\u4E00-\u9FFF"
    r"\uAC00-\uD7AF\u0400-\u04FF\u0370-\u03FF\u0600-\u06FF\u0E00-\u0E7F]"
)
_CJK_IDEOGRAPH_RE = re.compile(r"[\u3400-\u4DBF\u4E00-\u9FFF]")
_HANGUL_RE = re.compile(r"[\uAC00-\uD7A3]")
_KANA_RE = re.compile(r"[\u3040-\u309F\u30A0-\u30FF]")


def has_non_latin_script(text: Optional[str]) -> bool:
    return bool(text) and bool(_NON_LATIN_RE.search(text))


# ── Deterministic Romanisation (Hangul, Kana, Cyrillic) ─────────────────────

_HANGUL_LEADS = (
    "g", "kk", "n", "d", "tt", "r", "m", "b", "pp", "s",
    "ss", "", "j", "jj", "ch", "k", "t", "p", "h",
)
_HANGUL_VOWELS = (
    "a", "ae", "ya", "yae", "eo", "e", "yeo", "ye", "o", "wa",
    "wae", "oe", "yo", "u", "wo", "we", "wi", "yu", "eu", "ui", "i",
)
_HANGUL_TAILS = (
    "", "k", "k", "k", "n", "n", "n", "t", "l", "k", "m", "p", "l",
    "t", "p", "l", "m", "p", "p", "t", "t", "ng", "t", "t", "k", "t", "p", "t",
)


def _romanise_hangul(text: str) -> str:
    out: List[str] = []
    for ch in text:
        code = ord(ch)
        if 0xAC00 <= code <= 0xD7A3:
            idx = code - 0xAC00
            lead = idx // 588
            vowel = (idx % 588) // 28
            tail = idx % 28
            out.append(_HANGUL_LEADS[lead] + _HANGUL_VOWELS[vowel] + _HANGUL_TAILS[tail])
        else:
            out.append(ch)
    return "".join(out)


_HIRA_DIGRAPHS: Dict[str, str] = {
    "きゃ": "kya", "きゅ": "kyu", "きょ": "kyo",
    "しゃ": "sha", "しゅ": "shu", "しょ": "sho",
    "ちゃ": "cha", "ちゅ": "chu", "ちょ": "cho",
    "にゃ": "nya", "にゅ": "nyu", "にょ": "nyo",
    "ひゃ": "hya", "ひゅ": "hyu", "ひょ": "hyo",
    "みゃ": "mya", "みゅ": "myu", "みょ": "myo",
    "りゃ": "rya", "りゅ": "ryu", "りょ": "ryo",
    "ぎゃ": "gya", "ぎゅ": "gyu", "ぎょ": "gyo",
    "じゃ": "ja", "じゅ": "ju", "じょ": "jo",
    "びゃ": "bya", "びゅ": "byu", "びょ": "byo",
    "ぴゃ": "pya", "ぴゅ": "pyu", "ぴょ": "pyo",
    "ふぁ": "fa", "ふぃ": "fi", "ふぇ": "fe", "ふぉ": "fo",
    "てぃ": "ti", "でぃ": "di", "ゔぁ": "va", "ゔぃ": "vi", "ゔぇ": "ve", "ゔぉ": "vo",
}

_HIRA_MONOGRAPHS: Dict[str, str] = {
    "あ": "a", "い": "i", "う": "u", "え": "e", "お": "o",
    "か": "ka", "き": "ki", "く": "ku", "け": "ke", "こ": "ko",
    "さ": "sa", "し": "shi", "す": "su", "せ": "se", "そ": "so",
    "た": "ta", "ち": "chi", "つ": "tsu", "て": "te", "と": "to",
    "な": "na", "に": "ni", "ぬ": "nu", "ね": "ne", "の": "no",
    "は": "ha", "ひ": "hi", "ふ": "fu", "へ": "he", "ほ": "ho",
    "ま": "ma", "み": "mi", "む": "mu", "め": "me", "も": "mo",
    "や": "ya", "ゆ": "yu", "よ": "yo",
    "ら": "ra", "り": "ri", "る": "ru", "れ": "re", "ろ": "ro",
    "わ": "wa", "ゐ": "wi", "ゑ": "we", "を": "wo", "ん": "n",
    "が": "ga", "ぎ": "gi", "ぐ": "gu", "げ": "ge", "ご": "go",
    "ざ": "za", "じ": "ji", "ず": "zu", "ぜ": "ze", "ぞ": "zo",
    "だ": "da", "ぢ": "ji", "づ": "zu", "で": "de", "ど": "do",
    "ば": "ba", "び": "bi", "ぶ": "bu", "べ": "be", "ぼ": "bo",
    "ぱ": "pa", "ぴ": "pi", "ぷ": "pu", "ぺ": "pe", "ぽ": "po",
    "ぁ": "a", "ぃ": "i", "ぅ": "u", "ぇ": "e", "ぉ": "o",
    "ゃ": "ya", "ゅ": "yu", "ょ": "yo", "ゔ": "vu",
}


def _katakana_to_hiragana(text: str) -> str:
    out: List[str] = []
    for ch in text:
        code = ord(ch)
        if 0x30A1 <= code <= 0x30F6:
            out.append(chr(code - 0x60))
        else:
            out.append(ch)
    return "".join(out)


def _romanise_kana(text: str) -> str:
    hira = _katakana_to_hiragana(text)
    out: List[str] = []
    i = 0
    n = len(hira)
    while i < n:
        ch = hira[i]
        if ch == "っ" and i + 1 < n:
            nxt = _HIRA_DIGRAPHS.get(hira[i + 1 : i + 3]) or _HIRA_MONOGRAPHS.get(hira[i + 1], "")
            if nxt and nxt[0].isalpha():
                out.append("t" if nxt.startswith("ch") else nxt[0])
            i += 1
            continue
        if ch == "ー" and out:
            prev = out[-1]
            if prev and prev[-1] in "aeiou":
                out.append(prev[-1])
            i += 1
            continue
        if i + 1 < n and hira[i : i + 2] in _HIRA_DIGRAPHS:
            out.append(_HIRA_DIGRAPHS[hira[i : i + 2]])
            i += 2
            continue
        if ch in _HIRA_MONOGRAPHS:
            out.append(_HIRA_MONOGRAPHS[ch])
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


_CYRILLIC_MAP: Dict[str, str] = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "shch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
    "і": "i", "ї": "yi", "є": "ye", "ґ": "g",
}


def _romanise_cyrillic(text: str) -> str:
    out: List[str] = []
    for ch in text:
        low = ch.lower()
        if low in _CYRILLIC_MAP:
            rep = _CYRILLIC_MAP[low]
            out.append(rep.capitalize() if ch.isupper() and rep else rep)
        else:
            out.append(ch)
    return "".join(out)


def romanise_line(text: str) -> str:
    """Offline romanisation for Korean Hangul, Japanese Kana, Cyrillic, and optional CJK."""
    if not text or not has_non_latin_script(text):
        return text

    result = text
    # Optional pykakasi / pypinyin if installed in the environment.
    if _CJK_IDEOGRAPH_RE.search(result):
        if _KANA_RE.search(result):
            try:
                import pykakasi  # type: ignore[import-not-found]
                kks = pykakasi.kakasi()
                result = " ".join(part.get("hepburn", "") for part in kks.convert(result)).strip()
                return result
            except Exception as exc:  # noqa: BLE001
                logger.debug("pykakasi romanisation unavailable: %s", exc)
        else:
            try:
                from pypinyin import Style, lazy_pinyin  # type: ignore[import-not-found]
                result = " ".join(lazy_pinyin(result, style=Style.TONE)).strip()
                return result
            except Exception as exc:  # noqa: BLE001
                logger.debug("pypinyin romanisation unavailable: %s", exc)

    if _HANGUL_RE.search(result):
        result = _romanise_hangul(result)
    if _KANA_RE.search(result):
        result = _romanise_kana(result)
    result = _romanise_cyrillic(result)
    return result


def romanise_lines(lines: Sequence[str]) -> List[str]:
    return [romanise_line(line) for line in lines]


# ── AI Configuration & Cache ────────────────────────────────────────────────


def get_ai_config(config_manager: Any = None) -> Dict[str, Any]:
    raw: Dict[str, Any] = {}
    if config_manager is not None:
        try:
            sec = config_manager.get("lyrics_ai", None)
            if isinstance(sec, dict):
                raw = sec
        except Exception:  # noqa: BLE001
            raw = {}

    enabled = bool(raw.get("enabled", False))
    base_url = str(raw.get("base_url") or DEFAULT_AI_BASE_URL).strip()
    api_key = str(raw.get("api_key") or "").strip()
    model = str(raw.get("model") or DEFAULT_AI_MODEL).strip()
    target_language = str(raw.get("target_language") or DEFAULT_TARGET_LANGUAGE).strip() or "en"

    parsed = urlparse(base_url)
    valid_url = parsed.scheme in ("http", "https") and bool(parsed.netloc)
    is_local = (parsed.hostname or "").lower() in ("localhost", "127.0.0.1", "::1", "ollama")
    configured = enabled and valid_url and bool(model) and (bool(api_key) or is_local)

    return {
        "enabled": enabled,
        "configured": configured,
        "base_url": base_url,
        "api_key": api_key,
        "model": model,
        "target_language": target_language,
    }


def ai_public_status(config_manager: Any = None) -> Dict[str, Any]:
    """Safe public status payload (never exposes api_key)."""
    cfg = get_ai_config(config_manager)
    return {
        "enabled": cfg["enabled"],
        "configured": cfg["configured"],
        "model": cfg["model"],
        "target_language": cfg["target_language"],
    }


def compute_source_hash(lines: Sequence[str]) -> str:
    body = "\n".join(line.strip() for line in lines)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]


def ensure_translation_cache_schema(conn: Any) -> None:
    if conn is None:
        return
    try:
        conn.execute(LIB2_LYRICS_TRANSLATIONS_DDL)
    except Exception as exc:  # noqa: BLE001
        logger.debug("translation cache schema init skipped: %s", exc)


def invalidate_track_translations(conn: Any, track_id: int) -> None:
    if conn is None:
        return
    try:
        has = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='lib2_lyrics_translations'"
        ).fetchone()
        if has:
            conn.execute("DELETE FROM lib2_lyrics_translations WHERE track_id = ?", (int(track_id),))
            conn.commit()
    except Exception as exc:  # noqa: BLE001
        logger.debug("translation cache invalidate skipped: %s", exc)


def _read_translation_cache(
    conn: Any,
    track_id: int,
    target_language: str,
    mode: str,
    source_hash: str,
) -> Optional[Tuple[List[Dict[str, Any]], str]]:
    if conn is None:
        return None
    try:
        has = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='lib2_lyrics_translations'"
        ).fetchone()
        if not has:
            return None
        row = conn.execute(
            "SELECT lines_json, provider FROM lib2_lyrics_translations "
            "WHERE track_id = ? AND target_language = ? AND mode = ? AND source_hash = ?",
            (int(track_id), target_language, mode, source_hash),
        ).fetchone()
        if not row:
            return None
        parsed = json.loads(row[0])
        if isinstance(parsed, list):
            return parsed, str(row[1] or "cache")
    except Exception as exc:  # noqa: BLE001
        logger.debug("translation cache read skipped: %s", exc)
    return None


def _write_translation_cache(
    conn: Any,
    track_id: int,
    target_language: str,
    mode: str,
    source_hash: str,
    provider: str,
    entries: List[Dict[str, Any]],
) -> None:
    if conn is None:
        return
    try:
        ensure_translation_cache_schema(conn)
        conn.execute(
            """
            INSERT INTO lib2_lyrics_translations
                (track_id, target_language, mode, source_hash, provider, lines_json, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(track_id, target_language, mode, source_hash) DO UPDATE SET
                provider = excluded.provider,
                lines_json = excluded.lines_json,
                updated_at = CURRENT_TIMESTAMP
            """,
            (int(track_id), target_language, mode, source_hash, provider, json.dumps(entries)),
        )
        conn.commit()
    except Exception as exc:  # noqa: BLE001
        logger.debug("translation cache write skipped: %s", exc)


def _extract_json_block(raw_text: str) -> Any:
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except ValueError:
        m = re.search(r"\{[\s\S]*\}|\[[\s\S]*\]", text)
        if m:
            try:
                return json.loads(m.group(0))
            except ValueError:
                return None
    return None


def _call_openai_compatible(
    lines: Sequence[str],
    *,
    target_language: str,
    mode: str,
    cfg: Dict[str, Any],
    session: Optional[requests.Session] = None,
) -> Tuple[Optional[List[Dict[str, Any]]], Optional[str]]:
    """Call an OpenAI-compatible ``/chat/completions`` endpoint (including Ollama)."""
    endpoint = cfg["base_url"].rstrip("/") + "/chat/completions"
    headers = {"Content-Type": "application/json"}
    if cfg.get("api_key"):
        headers["Authorization"] = f"Bearer {cfg['api_key']}"

    numbered = [{"index": i, "text": txt} for i, txt in enumerate(lines)]
    if mode == "both":
        instruction = (
            f"Translate each lyric line into {target_language} and provide romanisation "
            "(romaji for Japanese, pinyin for Chinese, Revised Romanization for Korean) where applicable. "
            'Return ONLY valid JSON: {"lines": [{"index": 0, "translation": "...", "romanisation": "..."}]}. '
            "Keep the exact same indices and keep blank lines empty."
        )
    elif mode == "romanise":
        instruction = (
            "Provide accurate romanisation (romaji for Japanese, pinyin for Chinese, Revised Romanization for Korean) "
            'for each lyric line. Return ONLY valid JSON: {"lines": [{"index": 0, "romanisation": "..."}]}. '
            "Keep the exact same indices and keep blank or already-Latin lines empty."
        )
    else:
        instruction = (
            f"Translate each lyric line naturally into {target_language}, preserving poetic meaning. "
            'Return ONLY valid JSON: {"lines": [{"index": 0, "translation": "..."}]}. '
            "Keep the exact same indices and keep blank lines empty."
        )

    payload = {
        "model": cfg["model"],
        "temperature": 0.2,
        "messages": [
            {"role": "system", "content": instruction},
            {"role": "user", "content": json.dumps({"lines": numbered}, ensure_ascii=False)},
        ],
    }

    poster = session.post if session is not None else requests.post
    try:
        resp = poster(endpoint, json=payload, headers=headers, timeout=AI_TIMEOUT)
    except requests.exceptions.Timeout:
        return None, "AI translation endpoint timed out"
    except requests.exceptions.RequestException:
        return None, "Could not reach AI translation endpoint"

    if resp.status_code == 401 or resp.status_code == 403:
        return None, "AI translation API key rejected"
    if resp.status_code == 429:
        return None, "AI translation rate-limited"
    if not (200 <= resp.status_code < 300):
        return None, f"AI translation failed ({resp.status_code})"

    try:
        body = resp.json()
        content = body["choices"][0]["message"]["content"]
    except Exception:  # noqa: BLE001
        return None, "Unexpected response from AI translation endpoint"

    parsed = _extract_json_block(content)
    items = parsed.get("lines") if isinstance(parsed, dict) else parsed
    if not isinstance(items, list):
        return None, "Could not parse AI translation response"

    by_idx: Dict[int, Dict[str, Any]] = {}
    for pos, entry in enumerate(items):
        if isinstance(entry, str):
            by_idx[pos] = {"index": pos, "translation": entry.strip()}
        elif isinstance(entry, dict):
            try:
                idx = int(entry.get("index", pos))
            except (TypeError, ValueError):
                idx = pos
            out_row: Dict[str, Any] = {"index": idx}
            if entry.get("translation"):
                out_row["translation"] = str(entry["translation"]).strip()
            if entry.get("romanisation") or entry.get("romanization"):
                out_row["romanisation"] = str(
                    entry.get("romanisation") or entry.get("romanization")
                ).strip()
            by_idx[idx] = out_row

    normalized: List[Dict[str, Any]] = []
    for i in range(len(lines)):
        row = by_idx.get(i, {"index": i})
        normalized.append(row)
    return normalized, None


def translate_or_romanise_lyrics(
    lines: Sequence[str],
    *,
    track_id: Optional[int] = None,
    target_language: Optional[str] = None,
    mode: str = "translate",
    config_manager: Any = None,
    db_conn: Any = None,
    session: Optional[requests.Session] = None,
    force: bool = False,
) -> Dict[str, Any]:
    """Translate and/or romanise a list of lyric lines with SQLite caching.

    ``mode`` is ``'translate'``, ``'romanise'``, or ``'both'``.
    Romanisation works offline for Hangul, Hiragana/Katakana, and Cyrillic, and
    upgrades to AI romanisation for Kanji/Hanzi when an AI endpoint is enabled.
    """
    norm_mode = (mode or "translate").strip().lower()
    if norm_mode not in ("translate", "romanise", "both"):
        return {"success": False, "error": f"Invalid mode: {norm_mode!r}"}

    cfg = get_ai_config(config_manager)
    lang = (target_language or cfg["target_language"] or "en").strip().lower()
    source_hash = compute_source_hash(lines)

    if track_id is not None and not force:
        cached = _read_translation_cache(db_conn, track_id, lang, norm_mode, source_hash)
        if cached is not None:
            cached_lines, cached_provider = cached
            return {
                "success": True,
                "lines": cached_lines,
                "target_language": lang,
                "mode": norm_mode,
                "cached": True,
                "provider": cached_provider,
            }

    # Pure romanisation without Kanji/Hanzi (or without AI configured) stays 100% offline.
    joined = "\n".join(lines)
    needs_cjk_ai = bool(_CJK_IDEOGRAPH_RE.search(joined)) and cfg["configured"]
    if norm_mode == "romanise" and not needs_cjk_ai:
        rom_entries: List[Dict[str, Any]] = []
        for i, raw in enumerate(lines):
            rom = romanise_line(raw)
            entry: Dict[str, Any] = {"index": i}
            if rom and rom != raw:
                entry["romanisation"] = rom
            rom_entries.append(entry)
        if track_id is not None:
            _write_translation_cache(db_conn, track_id, lang, norm_mode, source_hash, "offline", rom_entries)
        return {
            "success": True,
            "lines": rom_entries,
            "target_language": lang,
            "mode": norm_mode,
            "cached": False,
            "provider": "offline",
        }

    if not cfg["configured"]:
        return {
            "success": False,
            "error": "AI lyrics translation is not configured in Settings",
            "configured": False,
        }

    ai_entries, err = _call_openai_compatible(
        lines,
        target_language=lang,
        mode=norm_mode,
        cfg=cfg,
        session=session,
    )
    if err or ai_entries is None:
        return {"success": False, "error": err or "AI translation failed", "configured": True}

    # Fill any missing romanisation lines with deterministic offline romanisation.
    if norm_mode in ("romanise", "both"):
        for i, raw in enumerate(lines):
            if i < len(ai_entries) and not ai_entries[i].get("romanisation") and has_non_latin_script(raw):
                rom = romanise_line(raw)
                if rom and rom != raw:
                    ai_entries[i]["romanisation"] = rom

    if track_id is not None:
        _write_translation_cache(db_conn, track_id, lang, norm_mode, source_hash, "ai", ai_entries)

    return {
        "success": True,
        "lines": ai_entries,
        "target_language": lang,
        "mode": norm_mode,
        "cached": False,
        "provider": "ai",
    }


__all__ = [
    "DEFAULT_AI_BASE_URL",
    "DEFAULT_AI_MODEL",
    "DEFAULT_TARGET_LANGUAGE",
    "has_non_latin_script",
    "romanise_line",
    "romanise_lines",
    "get_ai_config",
    "ai_public_status",
    "compute_source_hash",
    "ensure_translation_cache_schema",
    "invalidate_track_translations",
    "translate_or_romanise_lyrics",
]
