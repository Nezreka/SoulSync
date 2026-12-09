"""Enhanced LRC (word-by-word, duet agents, background vocals) parsing and conversion.

Supports:
- Standard line-synced LRC: ``[mm:ss.xx]line``
- Enhanced LRC (ELRC) inline word timestamps: ``[mm:ss.xx]<mm:ss.xx>word <mm:ss.xx>word``
- Duet vocal agent markers: ``v1:`` / ``v2:``
- Background vocal spans: ``[bg:<mm:ss.xx>ooh <mm:ss.xx>yeah]``
- Apple Music / Paxsenix / LyricsPlus / BetterLyrics TTML XML -> ELRC + line LRC + plain
- Structured word-sync JSON (Paxsenix / LyricsPlus / QQ) -> ELRC + line LRC + plain
- NetEase YRC word-sync -> ELRC + line LRC + plain
- Timing offset shifting across both ``[mm:ss.xx]`` and ``<mm:ss.xx>`` timestamps
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional, Tuple

_LINE_STAMP_RE = re.compile(r"\[(\d+):(\d+(?:\.\d+)?)\]")
_WORD_STAMP_RE = re.compile(r"<(\d+):(\d+(?:\.\d+)?)>")
_OFFSET_TAG_RE = re.compile(r"^\s*\[offset:\s*([+-]?\d+)\s*\]\s*$", re.IGNORECASE | re.MULTILINE)
_META_TAG_RE = re.compile(r"^\s*\[[a-zA-Z]{2,}:[^\]]*\]\s*$")
_AGENT_PREFIX_RE = re.compile(r"^(v[12])\s*:\s*", re.IGNORECASE)
_BG_SPAN_RE = re.compile(r"\[bg:\s*(.*?)\]\s*$", re.IGNORECASE)
_YRC_LINE_RE = re.compile(r"^\[(\d+),(\d+)\](.*)$")
_YRC_WORD_RE = re.compile(r"\((\d+),(\d+),\d+\)([^(]*)")
_UNSAFE_XML_RE = re.compile(r"<!(?:DOCTYPE|ENTITY)", re.IGNORECASE)


def format_lrc_time(seconds: float, *, brackets: str = "[]") -> str:
    """Format seconds as ``[mm:ss.xx]`` or ``<mm:ss.xx>`` clamped at >= 0."""
    clamped = max(0.0, float(seconds))
    total_cs = int(round(clamped * 100.0))
    minutes = total_cs // 6000
    rem_cs = total_cs % 6000
    secs = rem_cs // 100
    cs = rem_cs % 100
    left, right = brackets[0], brackets[1]
    return f"{left}{minutes:02d}:{secs:02d}.{cs:02d}{right}"


def parse_clock_to_seconds(raw: Any) -> Optional[float]:
    """Parse TTML / LRC clock values (``01:23.456``, ``1:23``, ``83.4s``, ``83400ms``)."""
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
        return val if val >= 0 else None
    s = str(raw).strip()
    if not s:
        return None
    if s.endswith("ms"):
        try:
            return max(0.0, float(s[:-2]) / 1000.0)
        except ValueError:
            return None
    if s.endswith("s") and ":" not in s:
        try:
            return max(0.0, float(s[:-1]))
        except ValueError:
            return None
    parts = s.split(":")
    try:
        if len(parts) == 1:
            return max(0.0, float(parts[0]))
        if len(parts) == 2:
            return max(0.0, int(parts[0]) * 60.0 + float(parts[1]))
        if len(parts) == 3:
            return max(0.0, int(parts[0]) * 3600.0 + int(parts[1]) * 60.0 + float(parts[2]))
    except ValueError:
        return None
    return None


def is_enhanced_lrc(text: Optional[str]) -> bool:
    """True when the text carries word-by-word ``<mm:ss.xx>`` timestamps."""
    return bool(text) and bool(_WORD_STAMP_RE.search(text))


def is_synced_lrc(text: Optional[str]) -> bool:
    """True when the text carries at least one ``[mm:ss.xx]`` line stamp."""
    return bool(text) and bool(_LINE_STAMP_RE.search(text))


def _parse_word_tokens(body: str) -> Tuple[str, List[Dict[str, Any]]]:
    """Extract inline ``<mm:ss.xx>word`` tokens from a line body."""
    matches = list(_WORD_STAMP_RE.finditer(body))
    if not matches:
        return body.strip(), []

    words: List[Dict[str, Any]] = []
    prefix = body[: matches[0].start()]
    for idx, m in enumerate(matches):
        t = int(m.group(1)) * 60.0 + float(m.group(2))
        next_start = matches[idx + 1].start() if idx + 1 < len(matches) else len(body)
        chunk = body[m.end() : next_start]
        if idx == 0 and prefix.strip():
            chunk = prefix + chunk
        # A trailing timestamp with no following text marks the end time of the previous word.
        if not chunk:
            if words and words[-1].get("end") is None:
                words[-1]["end"] = round(t, 3)
            continue
        if words and words[-1].get("end") is None:
            words[-1]["end"] = round(t, 3)
        words.append({"time": round(t, 3), "end": None, "text": chunk})

    plain_text = "".join(w["text"] for w in words).strip()
    return plain_text, words


def parse_enhanced_lrc(text: Optional[str]) -> List[Dict[str, Any]]:
    """Parse standard or enhanced LRC into structured lines with words, agent, bg, and sub."""
    if not text:
        return []
    raw_entries: List[Dict[str, Any]] = []
    for raw_line in text.splitlines():
        stamps = [
            int(m.group(1)) * 60.0 + float(m.group(2))
            for m in _LINE_STAMP_RE.finditer(raw_line)
        ]
        if not stamps:
            continue
        body = _LINE_STAMP_RE.sub("", raw_line).strip()
        agent: Optional[str] = None
        m_agent = _AGENT_PREFIX_RE.match(body)
        if m_agent:
            agent = m_agent.group(1).lower()
            body = body[m_agent.end() :].strip()

        bg_obj: Optional[Dict[str, Any]] = None
        m_bg = _BG_SPAN_RE.search(body)
        if m_bg:
            bg_raw = m_bg.group(1).strip()
            body = body[: m_bg.start()].strip()
            bg_text, bg_words = _parse_word_tokens(bg_raw)
            if bg_text:
                bg_obj = {"text": bg_text}
                if bg_words:
                    bg_obj["words"] = bg_words

        line_text, words = _parse_word_tokens(body)
        for t in stamps:
            entry: Dict[str, Any] = {
                "time": round(t, 3),
                "text": line_text,
            }
            if words:
                entry["words"] = words
            if agent:
                entry["agent"] = agent
            if bg_obj:
                entry["bg"] = bg_obj
            raw_entries.append(entry)

    raw_entries.sort(key=lambda item: item["time"])

    # Group bilingual lines that share the exact same timestamp (within 5ms).
    grouped: List[Dict[str, Any]] = []
    for entry in raw_entries:
        if grouped and abs(entry["time"] - grouped[-1]["time"]) < 0.005:
            last = grouped[-1]
            if not entry["text"] and not entry.get("bg"):
                continue
            if not last["text"] and entry["text"]:
                last["text"] = entry["text"]
                if entry.get("words"):
                    last["words"] = entry["words"]
                if entry.get("agent") and not last.get("agent"):
                    last["agent"] = entry["agent"]
            elif entry["text"] and entry["text"] != last["text"]:
                last.setdefault("sub", []).append(entry["text"])
            if entry.get("bg") and not last.get("bg"):
                last["bg"] = entry["bg"]
            continue
        grouped.append(entry)
    return grouped


def enhanced_to_line_lrc(text: Optional[str]) -> Optional[str]:
    """Strip inline word timestamps, agent prefixes, and [bg:...] into universal line LRC."""
    if not text:
        return None
    out_lines: List[str] = []
    for raw_line in text.splitlines():
        stamps = list(_LINE_STAMP_RE.finditer(raw_line))
        if not stamps:
            if _META_TAG_RE.match(raw_line):
                out_lines.append(raw_line.strip())
            continue
        body = _LINE_STAMP_RE.sub("", raw_line).strip()
        body = _AGENT_PREFIX_RE.sub("", body).strip()
        body = _BG_SPAN_RE.sub("", body).strip()
        clean_body = _WORD_STAMP_RE.sub("", body).strip()
        prefix = "".join(m.group(0) for m in stamps)
        out_lines.append(f"{prefix}{clean_body}")
    result = "\n".join(out_lines).strip()
    return result or None


def lrc_to_plain(text: Optional[str]) -> Optional[str]:
    """Strip all LRC / ELRC timestamps and metadata tags into plain lyrics text."""
    if not text:
        return None
    out: List[str] = []
    for raw_line in text.splitlines():
        if _META_TAG_RE.match(raw_line) and not _LINE_STAMP_RE.search(raw_line):
            continue
        cleaned = _LINE_STAMP_RE.sub("", raw_line)
        cleaned = _AGENT_PREFIX_RE.sub("", cleaned.strip())
        cleaned = _BG_SPAN_RE.sub("", cleaned).strip()
        cleaned = _WORD_STAMP_RE.sub("", cleaned).strip()
        out.append(cleaned)
    # Collapse leading/trailing blanks while keeping stanza breaks.
    joined = "\n".join(out).strip()
    return joined or None


def shift_lrc_timestamps(text: Optional[str], offset_ms: int) -> Optional[str]:
    """Shift both ``[mm:ss.xx]`` and ``<mm:ss.xx>`` timestamps by ``offset_ms``.

    Follows the LRC ``[offset:+ms]`` convention: positive ``offset_ms`` shows
    lyrics earlier (subtracts ``offset_ms / 1000`` from each timestamp);
    negative ``offset_ms`` delays lyrics later. Timestamps are clamped at >= 0
    and any existing ``[offset:]`` header tag is folded and removed.
    """
    if not text:
        return text

    total_offset_ms = int(offset_ms or 0)
    m_off = _OFFSET_TAG_RE.search(text)
    if m_off:
        try:
            total_offset_ms += int(m_off.group(1))
        except ValueError:
            pass
        text = _OFFSET_TAG_RE.sub("", text)

    shift_s = total_offset_ms / 1000.0
    if shift_s == 0.0:
        return text.strip("\n")

    def _move_line(m: re.Match) -> str:
        t = int(m.group(1)) * 60.0 + float(m.group(2)) - shift_s
        return format_lrc_time(t, brackets="[]")

    def _move_word(m: re.Match) -> str:
        t = int(m.group(1)) * 60.0 + float(m.group(2)) - shift_s
        return format_lrc_time(t, brackets="<>")

    shifted = _LINE_STAMP_RE.sub(_move_line, text)
    shifted = _WORD_STAMP_RE.sub(_move_word, shifted)
    return shifted.strip("\n")


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if "}" in tag else tag.lower()


def _attr(elem: ET.Element, name: str) -> Optional[str]:
    low = name.lower()
    for k, v in elem.attrib.items():
        if _local_tag(k) == low:
            return v
    return None


def _normalize_agent(raw_agent: Optional[str], seen_agents: List[str]) -> Optional[str]:
    if not raw_agent:
        return None
    norm = raw_agent.strip().lower()
    if norm in ("v1", "v2"):
        return norm
    if norm not in seen_agents:
        seen_agents.append(norm)
    idx = seen_agents.index(norm)
    return "v1" if idx == 0 else "v2"


def _format_words_inline(words: List[Tuple[float, Optional[float], str]]) -> str:
    """Format a list of ``(start_s, end_s, text)`` into ``<mm:ss.xx>word ...``."""
    parts: List[str] = []
    last_end: Optional[float] = None
    for idx, (start_s, end_s, chunk) in enumerate(words):
        if not chunk:
            continue
        parts.append(f"{format_lrc_time(start_s, brackets='<>')}{chunk}")
        last_end = end_s
        # If there is a gap before the next word, close this word explicitly.
        if (
            end_s is not None
            and idx + 1 < len(words)
            and words[idx + 1][0] - end_s > 0.05
        ):
            parts.append(format_lrc_time(end_s, brackets="<>"))
    if last_end is not None and parts:
        parts.append(format_lrc_time(last_end, brackets="<>"))
    return "".join(parts)


def ttml_to_enhanced_lrc(
    ttml_xml: str,
) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """Convert Apple Music / Paxsenix / BetterLyrics TTML into ``(enhanced, line, plain)``.

    Preserves word-level spans, duet agents (``ttm:agent`` -> ``v1:`` / ``v2:``),
    and background vocals (``ttm:role="x-bg"`` -> ``[bg:...]``).
    """
    if not ttml_xml or _UNSAFE_XML_RE.search(ttml_xml):
        return None, None, None
    try:
        root = ET.fromstring(ttml_xml.strip())
    except ET.ParseError:
        return None, None, None

    seen_agents: List[str] = []
    enhanced_lines: List[str] = []
    line_lrc_lines: List[str] = []
    plain_lines: List[str] = []
    has_word_timing = False

    for elem in root.iter():
        if _local_tag(elem.tag) != "p":
            continue
        p_begin = parse_clock_to_seconds(_attr(elem, "begin"))
        if p_begin is None:
            continue
        agent = _normalize_agent(_attr(elem, "agent"), seen_agents)

        main_words: List[Tuple[float, Optional[float], str]] = []
        bg_words: List[Tuple[float, Optional[float], str]] = []
        bg_plain_parts: List[str] = []
        plain_parts: List[str] = []

        spans = [child for child in elem if _local_tag(child.tag) == "span"]
        if spans:
            if elem.text and elem.text.strip():
                plain_parts.append(elem.text)
            for sp in spans:
                role = (_attr(sp, "role") or "").lower()
                if role == "x-bg":
                    # Background vocal container: may hold nested timed spans or direct text.
                    nested = [c for c in sp if _local_tag(c.tag) == "span"]
                    if nested:
                        for nsp in nested:
                            nb = parse_clock_to_seconds(_attr(nsp, "begin"))
                            ne = parse_clock_to_seconds(_attr(nsp, "end"))
                            nt = (nsp.text or "")
                            ntail = nsp.tail or ""
                            if ntail and "\n" not in ntail:
                                nt += ntail
                            elif ntail and not nt.endswith(" "):
                                nt += " "
                            if nt.strip():
                                bg_plain_parts.append(nt)
                                if nb is not None:
                                    bg_words.append((nb, ne, nt))
                                    has_word_timing = True
                    else:
                        bt = "".join(sp.itertext()).strip()
                        if bt:
                            bg_plain_parts.append(bt)
                            sb = parse_clock_to_seconds(_attr(sp, "begin"))
                            se = parse_clock_to_seconds(_attr(sp, "end"))
                            if sb is not None:
                                bg_words.append((sb, se, bt))
                                has_word_timing = True
                    continue

                if role == "x-translation" or role == "x-roman":
                    continue

                sb = parse_clock_to_seconds(_attr(sp, "begin"))
                se = parse_clock_to_seconds(_attr(sp, "end"))
                txt = sp.text or ""
                stail = sp.tail or ""
                if stail and "\n" not in stail:
                    txt += stail
                elif stail and stail.strip():
                    txt += " " + stail.strip()
                if txt.strip():
                    plain_parts.append(txt)
                    if sb is not None:
                        main_words.append((sb, se, txt))
                        has_word_timing = True
        else:
            raw_text = "".join(elem.itertext()).strip()
            if raw_text:
                plain_parts.append(raw_text)

        line_plain = "".join(plain_parts).strip()
        bg_plain = "".join(bg_plain_parts).strip()
        if not line_plain and not bg_plain:
            continue

        line_stamp = format_lrc_time(p_begin, brackets="[]")
        agent_prefix = f"{agent}:" if agent and len(seen_agents) > 1 or agent == "v2" else ""
        if main_words:
            enh_body = _format_words_inline(main_words)
        else:
            enh_body = line_plain

        if bg_words:
            enh_body = f"{enh_body} [bg:{_format_words_inline(bg_words)}]".strip()
        elif bg_plain:
            enh_body = f"{enh_body} [bg:{bg_plain}]".strip()

        enhanced_lines.append(f"{line_stamp}{agent_prefix}{enh_body}")
        if line_plain:
            line_lrc_lines.append(f"{line_stamp}{line_plain}")
            plain_lines.append(line_plain)
        elif bg_plain:
            line_lrc_lines.append(f"{line_stamp}{bg_plain}")
            plain_lines.append(bg_plain)

    if not line_lrc_lines:
        return None, None, None

    line_lrc = "\n".join(line_lrc_lines)
    plain = "\n".join(plain_lines)
    enhanced = "\n".join(enhanced_lines) if (has_word_timing or any("v2:" in l or "[bg:" in l for l in enhanced_lines)) else None
    return enhanced, line_lrc, plain


def word_sync_json_to_enhanced_lrc(
    lines_json: List[Dict[str, Any]],
) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """Convert Paxsenix / LyricsPlus / QQ structured word-sync JSON into ``(enhanced, line, plain)``."""
    if not isinstance(lines_json, list) or not lines_json:
        return None, None, None

    seen_agents: List[str] = []
    enhanced_lines: List[str] = []
    line_lrc_lines: List[str] = []
    plain_lines: List[str] = []
    has_word_timing = False

    for item in lines_json:
        if not isinstance(item, dict):
            continue
        raw_start = (
            item.get("startTimeMs")
            if item.get("startTimeMs") is not None
            else item.get("time")
            if item.get("time") is not None
            else item.get("timestamp")
        )
        if raw_start is None:
            continue
        try:
            start_val = float(raw_start)
        except (TypeError, ValueError):
            continue
        # Heuristic: values > 10000 or keys named *Ms are milliseconds.
        is_ms = "Ms" in "".join(k for k in item if k in ("startTimeMs", "endTimeMs", "durationMs")) or (
            item.get("startTimeMs") is not None
        )
        start_s = start_val / 1000.0 if is_ms else start_val

        agent = _normalize_agent(
            item.get("agent") or item.get("voice") or item.get("singer"),
            seen_agents,
        )
        is_bg = bool(item.get("isBackground") or item.get("background"))

        raw_words = item.get("syllabus") or item.get("words") or item.get("content") or []
        main_words: List[Tuple[float, Optional[float], str]] = []
        bg_words: List[Tuple[float, Optional[float], str]] = []
        text_chunks: List[str] = []
        bg_chunks: List[str] = []

        if isinstance(raw_words, list) and raw_words:
            for w in raw_words:
                if not isinstance(w, dict):
                    continue
                wtxt = str(w.get("text") or w.get("word") or w.get("chars") or "")
                if not wtxt:
                    continue
                w_start_raw = (
                    w.get("time")
                    if w.get("time") is not None
                    else w.get("startTimeMs")
                    if w.get("startTimeMs") is not None
                    else w.get("timestamp")
                )
                w_dur_raw = w.get("duration") if w.get("duration") is not None else w.get("durationMs")
                w_end_raw = w.get("endTimeMs") if w.get("endTimeMs") is not None else w.get("endtime")
                w_is_ms = (
                    w.get("startTimeMs") is not None
                    or w.get("durationMs") is not None
                    or w.get("endTimeMs") is not None
                    or is_ms
                )
                if w_start_raw is not None:
                    try:
                        ws = float(w_start_raw) / (1000.0 if w_is_ms else 1.0)
                    except (TypeError, ValueError):
                        ws = start_s
                else:
                    ws = start_s
                we: Optional[float] = None
                if w_end_raw is not None:
                    try:
                        we = float(w_end_raw) / (1000.0 if w_is_ms else 1.0)
                    except (TypeError, ValueError):
                        we = None
                elif w_dur_raw is not None:
                    try:
                        we = ws + float(w_dur_raw) / (1000.0 if w_is_ms else 1.0)
                    except (TypeError, ValueError):
                        we = None

                # Preserve inter-word spacing when provider sends bare word tokens.
                if not wtxt.endswith(" ") and w.get("part") is not True:
                    wtxt = wtxt + " "
                if w.get("isBackground") or is_bg:
                    bg_words.append((ws, we, wtxt))
                    bg_chunks.append(wtxt)
                else:
                    main_words.append((ws, we, wtxt))
                    text_chunks.append(wtxt)
                has_word_timing = True

        line_plain = str(item.get("text") or item.get("words") if isinstance(item.get("words"), str) else "").strip()
        if not line_plain:
            line_plain = "".join(text_chunks).strip()
        bg_plain = "".join(bg_chunks).strip()
        if not line_plain and not bg_plain:
            continue

        stamp = format_lrc_time(start_s, brackets="[]")
        agent_prefix = f"{agent}:" if agent == "v2" or (agent and len(seen_agents) > 1) else ""
        enh_body = _format_words_inline(main_words).strip() if main_words else line_plain
        if bg_words:
            enh_body = f"{enh_body} [bg:{_format_words_inline(bg_words).strip()}]".strip()
        elif bg_plain:
            enh_body = f"{enh_body} [bg:{bg_plain}]".strip()

        enhanced_lines.append(f"{stamp}{agent_prefix}{enh_body}")
        line_lrc_lines.append(f"{stamp}{line_plain or bg_plain}")
        plain_lines.append(line_plain or bg_plain)

    if not line_lrc_lines:
        return None, None, None
    line_lrc = "\n".join(line_lrc_lines)
    plain = "\n".join(plain_lines)
    enhanced = "\n".join(enhanced_lines) if (has_word_timing or any("v2:" in l or "[bg:" in l for l in enhanced_lines)) else None
    return enhanced, line_lrc, plain


def yrc_to_enhanced_lrc(
    yrc_text: Optional[str],
) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """Convert NetEase YRC word-sync lyrics into ``(enhanced, line, plain)``."""
    if not yrc_text:
        return None, None, None
    enhanced_lines: List[str] = []
    line_lrc_lines: List[str] = []
    plain_lines: List[str] = []
    has_words = False

    for raw in yrc_text.splitlines():
        m = _YRC_LINE_RE.match(raw.strip())
        if not m:
            continue
        start_s = int(m.group(1)) / 1000.0
        rest = m.group(3)
        words: List[Tuple[float, Optional[float], str]] = []
        plain_parts: List[str] = []
        for wm in _YRC_WORD_RE.finditer(rest):
            ws = int(wm.group(1)) / 1000.0
            wd = int(wm.group(2)) / 1000.0
            wtxt = wm.group(3)
            if not wtxt:
                continue
            words.append((ws, ws + wd if wd > 0 else None, wtxt))
            plain_parts.append(wtxt)
            has_words = True
        line_plain = "".join(plain_parts).strip()
        if not line_plain:
            continue
        stamp = format_lrc_time(start_s, brackets="[]")
        enhanced_lines.append(f"{stamp}{_format_words_inline(words).strip()}")
        line_lrc_lines.append(f"{stamp}{line_plain}")
        plain_lines.append(line_plain)

    if not line_lrc_lines:
        return None, None, None
    return (
        "\n".join(enhanced_lines) if has_words else None,
        "\n".join(line_lrc_lines),
        "\n".join(plain_lines),
    )


def merge_bilingual_lrc(primary_lrc: Optional[str], translation_lrc: Optional[str]) -> Optional[str]:
    """Merge a primary LRC and a secondary translation LRC on shared timestamps."""
    if not primary_lrc:
        return primary_lrc
    if not translation_lrc or not is_synced_lrc(translation_lrc):
        return primary_lrc
    trans_by_cs: Dict[int, str] = {}
    for raw in translation_lrc.splitlines():
        stamps = list(_LINE_STAMP_RE.finditer(raw))
        if not stamps:
            continue
        body = _LINE_STAMP_RE.sub("", raw).strip()
        if not body:
            continue
        for m in stamps:
            cs = int(round((int(m.group(1)) * 60.0 + float(m.group(2))) * 100.0))
            trans_by_cs[cs] = body

    if not trans_by_cs:
        return primary_lrc

    merged: List[str] = []
    for raw in primary_lrc.splitlines():
        merged.append(raw)
        stamps = list(_LINE_STAMP_RE.finditer(raw))
        if not stamps:
            continue
        body = _LINE_STAMP_RE.sub("", raw).strip()
        if not body:
            continue
        for m in stamps:
            cs = int(round((int(m.group(1)) * 60.0 + float(m.group(2))) * 100.0))
            t_text = trans_by_cs.get(cs)
            if t_text and t_text != body:
                merged.append(f"{m.group(0)}{t_text}")
    return "\n".join(merged)


__all__ = [
    "format_lrc_time",
    "parse_clock_to_seconds",
    "is_enhanced_lrc",
    "is_synced_lrc",
    "parse_enhanced_lrc",
    "enhanced_to_line_lrc",
    "lrc_to_plain",
    "shift_lrc_timestamps",
    "ttml_to_enhanced_lrc",
    "word_sync_json_to_enhanced_lrc",
    "yrc_to_enhanced_lrc",
    "merge_bilingual_lrc",
]
