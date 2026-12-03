"""SRT parsing, time-shifting, and multi-language subtitle translation
(AI Subtitles Phase 2 & 3).

Files are the source of truth: translated subtitles are written right beside
the video as ``<stem>.<target_lang>.srt``, never overwriting the source track.
Supports local offline Argos Translate, self-hosted LibreTranslate, DeepL, or
any injected translator callable for testing.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional

from utils.logging_config import get_logger

logger = get_logger("video.subtitles.translate")

_TS_RE = re.compile(
    r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})"
)


@dataclass
class SrtCue:
    index: int
    start_ms: int
    end_ms: int
    text: str


def _to_ms(h: str, m: str, s: str, ms: str) -> int:
    return ((int(h) * 3600 + int(m) * 60 + int(s)) * 1000) + int(ms.ljust(3, "0")[:3])


def _fmt_ms(total_ms: int) -> str:
    clamped = max(0, int(total_ms))
    ms = clamped % 1000
    sec = (clamped // 1000) % 60
    mins = (clamped // 60_000) % 60
    hrs = clamped // 3_600_000
    return f"{hrs:02d}:{mins:02d}:{sec:02d},{ms:03d}"


def parse_srt(srt_text: str) -> List[SrtCue]:
    """Parse standard SRT text into ordered cues."""
    cues: List[SrtCue] = []
    blocks = re.split(r"\r?\n\s*\r?\n", str(srt_text or "").lstrip("\ufeff").strip())
    idx = 1
    for block in blocks:
        lines = [ln.rstrip("\r") for ln in block.splitlines()]
        if not lines:
            continue
        ts_line = -1
        m = None
        for i, ln in enumerate(lines[:3]):
            m = _TS_RE.search(ln)
            if m:
                ts_line = i
                break
        if not m or ts_line < 0:
            continue
        start_ms = _to_ms(m.group(1), m.group(2), m.group(3), m.group(4))
        end_ms = _to_ms(m.group(5), m.group(6), m.group(7), m.group(8))
        body = "\n".join(lines[ts_line + 1 :]).strip()
        if not body:
            continue
        cues.append(SrtCue(index=idx, start_ms=start_ms, end_ms=max(start_ms + 100, end_ms), text=body))
        idx += 1
    return cues


def format_srt(cues: List[SrtCue]) -> str:
    out: List[str] = []
    for i, c in enumerate(cues, 1):
        out.append(f"{i}\n{_fmt_ms(c.start_ms)} --> {_fmt_ms(c.end_ms)}\n{c.text}")
    return "\n\n".join(out) + ("\n" if out else "")


def shift_srt(srt_text: str, offset_ms: int) -> str:
    """Shift every cue in ``srt_text`` by ``offset_ms`` milliseconds."""
    cues = parse_srt(srt_text)
    shifted = [
        SrtCue(
            index=c.index,
            start_ms=max(0, c.start_ms + int(offset_ms)),
            end_ms=max(100, c.end_ms + int(offset_ms)),
            text=c.text,
        )
        for c in cues
    ]
    return format_srt(shifted)


def available_translators() -> dict:
    """Report which translation engines are configured/installed."""
    argos_ok = False
    try:
        import argostranslate.translate  # noqa: F401
        argos_ok = True
    except Exception:  # noqa: BLE001
        argos_ok = False
    libre_url = ""
    deepl_key = ""
    try:
        from core.settings import config_manager
        libre_url = str(config_manager.get("subtitles.translate_url", "") or "").strip()
        deepl_key = str(config_manager.get("subtitles.deepl_api_key", "") or "").strip()
    except Exception:  # noqa: BLE001
        pass
    return {
        "argos": argos_ok,
        "libretranslate": bool(libre_url),
        "deepl": bool(deepl_key),
    }


def _translate_batch_argos(lines: List[str], source_lang: str, target_lang: str) -> Optional[List[str]]:
    try:
        import argostranslate.translate as argos
        return [argos.translate(t, source_lang, target_lang) for t in lines]
    except Exception as exc:  # noqa: BLE001
        logger.debug("argos translate unavailable: %s", exc)
        return None


def _translate_batch_libre(lines: List[str], source_lang: str, target_lang: str) -> Optional[List[str]]:
    try:
        import requests
        from core.settings import config_manager
        url = str(config_manager.get("subtitles.translate_url", "") or "").strip().rstrip("/")
        if not url:
            return None
        api_key = str(config_manager.get("subtitles.translate_api_key", "") or "").strip()
        out: List[str] = []
        for text in lines:
            payload = {"q": text, "source": source_lang or "auto", "target": target_lang, "format": "text"}
            if api_key:
                payload["api_key"] = api_key
            r = requests.post(f"{url}/translate", json=payload, timeout=30)
            r.raise_for_status()
            out.append(str(r.json().get("translatedText") or text))
        return out
    except Exception as exc:  # noqa: BLE001
        logger.debug("libretranslate failed: %s", exc)
        return None


def _translate_batch_deepl(lines: List[str], source_lang: str, target_lang: str) -> Optional[List[str]]:
    try:
        import requests
        from core.settings import config_manager
        key = str(config_manager.get("subtitles.deepl_api_key", "") or "").strip()
        if not key:
            return None
        host = "https://api-free.deepl.com" if key.endswith(":fx") else "https://api.deepl.com"
        payload: dict = {"text": lines, "target_lang": target_lang.upper()}
        if source_lang and source_lang.lower() != "auto":
            payload["source_lang"] = source_lang.upper()
        r = requests.post(
            f"{host}/v2/translate",
            headers={"Authorization": f"DeepL-Auth-Key {key}"},
            json=payload,
            timeout=45,
        )
        r.raise_for_status()
        items = r.json().get("translations") or []
        return [str(x.get("text") or "") for x in items] if len(items) == len(lines) else None
    except Exception as exc:  # noqa: BLE001
        logger.debug("deepl translate failed: %s", exc)
        return None


def translate_srt_text(
    srt_text: str,
    *,
    source_lang: str = "en",
    target_lang: str = "es",
    translator: Optional[Callable[[List[str], str, str], List[str]]] = None,
) -> str:
    """Translate all cue texts in ``srt_text`` while preserving exact timings."""
    cues = parse_srt(srt_text)
    if not cues:
        return ""
    texts = [c.text for c in cues]
    translated: Optional[List[str]] = None
    if translator is not None:
        translated = translator(texts, source_lang, target_lang)
    else:
        for fn in (_translate_batch_deepl, _translate_batch_libre, _translate_batch_argos):
            translated = fn(texts, source_lang, target_lang)
            if translated is not None:
                break
    if translated is None or len(translated) != len(cues):
        raise RuntimeError(
            "No subtitle translation engine is configured (install argostranslate, or set a LibreTranslate URL / DeepL key)."
        )
    new_cues = [
        SrtCue(index=c.index, start_ms=c.start_ms, end_ms=c.end_ms, text=t or c.text)
        for c, t in zip(cues, translated, strict=True)
    ]
    return format_srt(new_cues)


def translate_subtitle_file(
    srt_path: str,
    *,
    source_lang: str = "en",
    target_lang: str = "es",
    translator: Optional[Callable[[List[str], str, str], List[str]]] = None,
) -> str:
    """Translate ``srt_path`` and write ``<video_stem>.<target_lang>.srt`` beside it."""
    p = Path(srt_path)
    if not p.is_file():
        raise FileNotFoundError(f"Subtitle file not found: {srt_path}")
    raw = p.read_text(encoding="utf-8", errors="replace")
    translated = translate_srt_text(
        raw, source_lang=source_lang, target_lang=target_lang, translator=translator
    )
    lang_clean = re.sub(r"[^a-zA-Z0-9_-]", "", str(target_lang or "")).lower()
    if not lang_clean:
        raise ValueError("target_lang is required")
    # strip existing language suffix like movie.en.srt -> movie.<target>.srt
    stem = p.stem
    if "." in stem and len(stem.rsplit(".", 1)[1]) in (2, 3):
        stem = stem.rsplit(".", 1)[0]
    out_path = p.parent / f"{stem}.{lang_clean}.srt"
    tmp = str(out_path) + ".tmp"
    Path(tmp).write_text(translated, encoding="utf-8")
    os.replace(tmp, str(out_path))
    return str(out_path)
