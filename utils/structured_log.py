"""the structured log: app.log again, one json object per line.

app.log stays the one people read. next to it SoulSync writes app.jsonl
(same folder, same level, its own rotation: 10 MB x 2 backups, so 30 MB at
most) and each line is

    {"ts": "2026-12-02T10:00:00.123Z", "level": "ERROR", "logger": "soulsync.x",
     "msg": "...", "req": "a1b2c3d4e5f6", "job": "dl-1234", "fp": "9f86d081884c",
     "err": "Traceback ..."}

``req`` and ``job`` come from utils/log_context, ``fp`` groups lines that are
the same problem (see :func:`fingerprint`), ``err`` is the traceback cut to
its last 15 frames. a browser error (api/help.py) also has ``src: "browser"``
and the profile name. every text field goes through the same ``redact`` the
text log uses, before it's turned into json, so a secret never lands here
either.
"""

from __future__ import annotations

import hashlib
import json
import logging
import logging.handlers
import re
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from utils import log_context

MAX_BYTES = 10 * 1024 * 1024
BACKUPS = 2
MSG_CAP = 4000
ERR_CAP = 12000
LINE_CAP = 16 * 1024
FRAMES = 15

# ── fingerprints ────────────────────────────────────────────────────────────
# what changes between two lines about the same problem: quoted names, paths,
# urls, ids, numbers. strip them and what's left is the problem.
_FP_STEPS = (
    (re.compile(r"\b[a-z][a-z0-9+.-]*://\S+", re.I), "<url>"),
    # a quote that opens after a letter is an apostrophe: "couldn't"
    (re.compile(r"(?<!\w)'[^'\n]*'(?!\w)|\"[^\"\n]*\"|`[^`\n]*`"), "<q>"),
    # a path: /a/b, ./a/b, C:\a\b, \\server\share
    (re.compile(r"(?<![\w])(?:[A-Za-z]:[\\/]|\\\\|\.{0,2}/)[^\s,;:()\[\]{}<>]+"), "<path>"),
    (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I), "<id>"),
    (re.compile(r"\b(?=[0-9a-f]*[0-9])(?=[0-9a-f]*[a-f])[0-9a-f]{6,}\b", re.I), "<id>"),
    (re.compile(r"\b0x[0-9a-f]+\b", re.I), "<id>"),
    (re.compile(r"\d+(?:[.,:]\d+)*"), "<n>"),
    (re.compile(r"\s+"), " "),
)


def normalize(message: str) -> str:
    """the message with what varies taken out"""
    text = str(message or "")[:MSG_CAP]
    for pattern, repl in _FP_STEPS:
        text = pattern.sub(repl, text)
    return text.strip()[:400]


def fingerprint(message: str, logger: str = "") -> str:
    """12 hex chars of sha1 over the logger and the normalized message. the
    logger is in it so the same words from two places stay two problems."""
    raw = f"{logger}|{normalize(message)}"
    return hashlib.sha1(raw.encode("utf-8", "replace")).hexdigest()[:12]


# ── tracebacks ──────────────────────────────────────────────────────────────
def short_traceback(exc_info, frames: int = FRAMES) -> str:
    """the traceback with only its last ``frames`` frames, where the error is"""
    etype, value, tb = exc_info
    stack = traceback.extract_tb(tb) if tb is not None else []
    dropped = max(0, len(stack) - frames)
    lines = ["Traceback (most recent call last):"]
    if dropped:
        lines.append(f"  ... {dropped} earlier frames left out")
    lines += [ln.rstrip("\n") for ln in traceback.format_list(stack[dropped:])]
    lines += [ln.rstrip("\n") for ln in traceback.format_exception_only(etype, value)]
    return "\n".join(lines)


def cut_stack_text(text: str, frames: int = FRAMES) -> str:
    """a stack someone else formatted (a browser's) cut to ``frames`` lines
    that look like frames, the message lines kept"""
    lines = str(text or "").splitlines()
    frame_idx = [i for i, ln in enumerate(lines) if re.match(r"^\s*(at\s|\S*@|File\s\")", ln)]
    if len(frame_idx) > frames:
        drop = set(frame_idx[frames:])
        kept = [ln for i, ln in enumerate(lines) if i not in drop]
        kept.append(f"    ... {len(drop)} more frames left out")
        lines = kept
    return "\n".join(lines)[:ERR_CAP]


# ── the formatter ───────────────────────────────────────────────────────────
def _iso(created: float) -> str:
    return datetime.fromtimestamp(created, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _message(record: logging.LogRecord) -> str:
    try:
        return record.getMessage()
    except Exception:  # noqa: BLE001 - a bad %s still leaves a line
        return f"{record.msg} {record.args!r}"


def _redact(text: str) -> str:
    from utils.logging_config import redact
    try:
        return redact(text)
    except Exception:  # noqa: BLE001
        return text


class JsonLineFormatter(logging.Formatter):
    """one json object per record, every text field redacted first"""

    def format(self, record: logging.LogRecord) -> str:
        msg = _redact(_message(record))[:MSG_CAP]
        entry = {
            "ts": _iso(record.created),
            # levelno, not levelname: a handler's formatter may have dressed the name up
            "level": logging.getLevelName(record.levelno),
            "logger": record.name,
            "msg": msg,
            "req": getattr(record, "soulsync_req", None) or log_context.request_id(),
            "job": getattr(record, "soulsync_job", None) or log_context.job_id(),
            "fp": fingerprint(msg, record.name),
        }
        err = getattr(record, "soulsync_err", None)
        if err:
            err = cut_stack_text(err)
        elif record.exc_info and record.exc_info[0] is not None:
            try:
                err = short_traceback(record.exc_info)
            except Exception:  # noqa: BLE001
                err = None
        if err:
            entry["err"] = _redact(err)[:ERR_CAP]
        src = getattr(record, "soulsync_src", None)
        if src:
            entry["src"] = str(src)
        extra = getattr(record, "soulsync_extra", None)
        if isinstance(extra, dict):
            for key, value in extra.items():
                if key in entry or not (value is None or isinstance(value, (str, int, float, bool))):
                    continue
                entry[key] = _redact(value)[:500] if isinstance(value, str) else value
        line = json.dumps(entry, ensure_ascii=False, separators=(",", ":"))
        if len(line) > LINE_CAP:
            entry["msg"] = entry["msg"][:1000] + " ...(cut)"
            if "err" in entry:
                entry["err"] = entry["err"][-4000:]
            line = json.dumps(entry, ensure_ascii=False, separators=(",", ":"))[:LINE_CAP]
        return line


def sidecar_path(log_file) -> Path:
    """app.log -> app.jsonl, anything else -> <name>.jsonl"""
    path = Path(log_file)
    return path.with_suffix(".jsonl") if path.suffix == ".log" else path.with_name(path.name + ".jsonl")


class _QuietRotatingHandler(logging.handlers.RotatingFileHandler):
    """a failed write or rotation is dropped quietly: the text log already
    says what happened, and a second copy of the error helps nobody"""

    def handleError(self, record):  # noqa: N802 - logging's name
        return None


def make_handler(log_file, level: int = logging.INFO) -> Optional[logging.Handler]:
    """the sidecar handler next to ``log_file``, or None when it can't be opened"""
    try:
        path = sidecar_path(log_file)
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = _QuietRotatingHandler(path, encoding="utf-8", maxBytes=MAX_BYTES,
                                        backupCount=BACKUPS, delay=True)
    except OSError:
        return None
    handler.setLevel(level)
    handler.setFormatter(JsonLineFormatter())
    handler.soulsync_structured = True
    return handler
