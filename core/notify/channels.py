"""the channels a note can go out on: discord, pushbullet, telegram, ntfy,
gotify and any webhook.

one implementation for every sender. automation steps, video connections and
the outbox worker all land here, so a fix to a channel fixes it everywhere.

every failure is a NoteError that knows whether trying again could help: a
dead server or a 503 might come back, a 404 or a missing token won't. the
outbox reads that to decide between a retry and the dead letter list.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, Iterable, Optional
from urllib.parse import urlsplit

import requests

from utils.logging_config import get_logger

logger = get_logger("notify.channels")

# the six channels, by the type name automation steps already use
CHANNELS = ('discord_webhook', 'pushbullet', 'telegram', 'ntfy', 'gotify', 'webhook')

LABELS = {
    'discord_webhook': 'Discord', 'pushbullet': 'Pushbullet', 'telegram': 'Telegram',
    'ntfy': 'ntfy', 'gotify': 'Gotify', 'webhook': 'Webhook',
}

# statuses worth another go: the server is busy, slow or rate limiting
_RETRY_STATUSES = frozenset({408, 425, 429})


class NoteError(RuntimeError):
    """a note that didn't go out. ``retry`` says whether trying later could
    work. a RuntimeError, so callers that caught RuntimeError still do."""

    def __init__(self, message: str, retry: bool = False):
        super().__init__(message)
        self.retry = bool(retry)


def retryable(exc: BaseException) -> bool:
    """could this failure clear up on its own. a NoteError says; a missing
    url or token (ValueError) never will; anything else unknown gets one
    more go rather than being dropped."""
    if isinstance(exc, NoteError):
        return exc.retry
    if isinstance(exc, (ValueError, TypeError, KeyError)):
        return False
    return True


# ── redaction ────────────────────────────────────────────────────────────────

MASK = '••••'


def redact(text: Any, secrets: Iterable[Any]) -> str:
    """``text`` with every secret swapped for dots. longest first, so a token
    inside a url doesn't leave half of the url behind."""
    out = str(text if text is not None else '')
    for s in sorted({str(s) for s in secrets if s and len(str(s)) >= 4}, key=len, reverse=True):
        out = out.replace(s, MASK)
    return out


def _url_secrets(url: str) -> list:
    """the bits of a url that can carry a secret: the whole thing, its path
    (discord and telegram keep the token there), its query and any userinfo."""
    out = [url]
    try:
        parts = urlsplit(url)
        if parts.path and parts.path not in ('/', ''):
            out.append(parts.path)
            out.extend(seg for seg in parts.path.split('/') if len(seg) >= 8)
        if parts.query:
            out.append(parts.query)
        if parts.password:
            out.append(parts.password)
    except ValueError:
        pass
    return out


def _request_secrets(url: str, kwargs: Dict[str, Any]) -> list:
    out = _url_secrets(url)
    for value in (kwargs.get('headers') or {}).values():
        out.append(value)
        if isinstance(value, str) and ' ' in value:
            out.append(value.split(' ', 1)[1])     # "Bearer abc" → abc too
    for value in (kwargs.get('params') or {}).values():
        out.append(value)
    auth = kwargs.get('auth')
    if isinstance(auth, (tuple, list)) and len(auth) == 2:
        out.append(auth[1])
    return out


# ── transport ────────────────────────────────────────────────────────────────

def post(url: str, guard: bool = False, **kwargs):
    """requests.post for a note. guarded (a member's own automation), the
    address must be public http or https, checked the way every server fetch
    is (core.podcast_ingest_guard.check_url), and redirects aren't followed,
    so a public url can't bounce the post to a private one.

    checked on every attempt, retries too: a name that was public an hour ago
    can point somewhere private now.

    a transport failure comes back as a retryable NoteError with the url and
    any token taken out of its message, since that message ends up in logs."""
    if guard:
        from core.podcast_ingest_guard import check_url
        ok, reason = check_url(url)
        if not ok:
            raise NoteError(f"Notes from your own automations go to public addresses only: {reason}")
        kwargs['allow_redirects'] = False
    try:
        return requests.post(url, **kwargs)
    except requests.RequestException as e:
        raise NoteError(redact(f"{type(e).__name__}: {e}", _request_secrets(url, kwargs)),
                        retry=True) from None


def _check(name: str, resp, ok: Optional[Iterable[int]] = None, secrets: Iterable[Any] = ()) -> None:
    """raise for a reply that isn't a success. 5xx and rate limits retry,
    any other 4xx is the config and won't fix itself."""
    status = int(getattr(resp, 'status_code', 0) or 0)
    good = (status in ok) if ok is not None else (200 <= status < 400)
    if good:
        return
    text = redact(str(getattr(resp, 'text', '') or '')[:200], secrets)
    raise NoteError(f"{name} returned {status}: {text}",
                    retry=status >= 500 or status in _RETRY_STATUSES or status == 0)


def fill(text: str, variables: Dict[str, Any]) -> str:
    """swap {name} tags for their values. one helper, so a channel can't
    quietly invent its own slightly different templating."""
    text = str(text or '')
    for key, value in (variables or {}).items():
        text = text.replace('{' + key + '}', str(value))
    return text


# ── the channels ─────────────────────────────────────────────────────────────

def send_discord(config: Dict[str, Any], variables: Dict[str, Any], guard: bool = False) -> None:
    url = str(config.get('webhook_url') or '').strip()
    if not url:
        raise ValueError("No webhook URL configured")
    message = fill(config.get('message', '{name} completed with status: {status}'), variables)
    payload = {"content": message}
    if config.get('username'):
        payload['username'] = str(config['username'])
    resp = post(url, guard, json=payload, timeout=10)
    _check('Discord webhook', resp, ok=(200, 204), secrets=_url_secrets(url))


def send_pushbullet(config: Dict[str, Any], variables: Dict[str, Any], guard: bool = False) -> None:
    token = str(config.get('access_token') or '').strip()
    if not token:
        raise ValueError("No Pushbullet access token configured")
    title = fill(config.get('title', '{name}'), variables)
    message = fill(config.get('message', 'Completed with status: {status}'), variables)
    # a fixed public host, so there's nothing for the guard to hold
    resp = post('https://api.pushbullet.com/v2/pushes', False,
                json={"type": "note", "title": title, "body": message},
                headers={"Access-Token": token}, timeout=10)
    _check('Pushbullet', resp, ok=(200, 201), secrets=[token])


# telegram's own limits: a caption's text, and a photo's size
_CAPTION_MAX = 1024
_PHOTO_MAX = 10 * 1024 * 1024


def _without_image_tag(message: str) -> str:
    """the message for under a photo: ``{image_url}`` goes, with the dash or
    bar in front of it ("{artist} - {releases} - {image_url}")"""
    return re.sub(r'[ \t]*[-\u2013\u2014|\u00b7:,]*[ \t]*\{image_url\}', '', str(message or ''))


def _photo_bytes(url: str, guard: bool) -> Optional[tuple]:
    """(bytes, content type) of a cover telegram couldn't fetch itself, or
    None. a member's note reads public addresses only."""
    if guard:
        from core.podcast_ingest_guard import check_url
        if not check_url(url)[0]:
            return None
    try:
        with requests.get(url, timeout=10, stream=True, allow_redirects=not guard) as resp:
            kind = str(resp.headers.get('Content-Type') or '').split(';')[0].strip().lower()
            if resp.status_code != 200 or not kind.startswith('image/'):
                return None
            body = b''
            for part in resp.iter_content(65536):
                body += part
                if len(body) > _PHOTO_MAX:
                    return None
            return (body, kind) if body else None
    except requests.RequestException as e:
        logger.debug("telegram photo: %s", redact(f"{type(e).__name__}: {e}", _url_secrets(url)))
        return None


def _telegram(bot_token: str, method: str, **kwargs) -> bool:
    """one Bot API call. True when it's done, False when telegram won't take
    it as it is; raises when trying later could help."""
    resp = post(f'https://api.telegram.org/bot{bot_token}/{method}', False, timeout=20, **kwargs)
    status = int(getattr(resp, 'status_code', 0) or 0)
    try:
        if status == 200 and resp.json().get('ok'):
            return True
    except ValueError:
        pass
    text = redact(str(getattr(resp, 'text', '') or '')[:200], [bot_token])
    if status >= 500 or status in _RETRY_STATUSES or status == 0:
        raise NoteError(f"Telegram returned {status}: {text}", retry=True)
    logger.debug("telegram %s: %s %s", method, status, text)
    return False


def _telegram_photo(bot_token: str, address: Dict[str, Any], caption: str, photo: str, guard: bool) -> bool:
    """the cover as a real photo with the message under it. telegram fetches
    it when it can; a cover only this server can reach is uploaded. False
    when neither works, and the note goes out as text."""
    fields = {**address, 'caption': caption}
    if _telegram(bot_token, 'sendPhoto', json={**fields, 'photo': photo}):
        return True
    got = _photo_bytes(photo, guard)
    if got is None:
        return False
    return _telegram(bot_token, 'sendPhoto', data=fields,
                     files={'photo': ('cover', got[0], got[1])})


def send_telegram(config: Dict[str, Any], variables: Dict[str, Any], guard: bool = False) -> None:
    """a message, or with ``send_photo`` and a cover to show, a photo with the
    message as its caption."""
    bot_token = str(config.get('bot_token') or '').strip()
    chat_id = str(config.get('chat_id') or '').strip()
    thread_id = str(config.get('thread_id') or '').strip()
    if not bot_token or not chat_id:
        raise ValueError("Bot token and chat ID are required for Telegram")
    template = config.get('message', '{name} completed with status: {status}')
    message = fill(template, variables)
    payload: Dict[str, Any] = {"chat_id": chat_id}
    # automation steps always sent html; video connections send plain text
    parse_mode = config.get('parse_mode', 'HTML')
    if parse_mode:
        payload['parse_mode'] = parse_mode
    if thread_id:
        try:
            payload["message_thread_id"] = int(thread_id)
        except ValueError:
            pass  # not a number, it goes to the main chat
    photo = str((variables or {}).get('image_url') or '').strip()
    if config.get('send_photo') and photo.startswith(('http://', 'https://')):
        caption = fill(_without_image_tag(template), variables).strip()
        if len(caption) <= _CAPTION_MAX:
            if _telegram_photo(bot_token, payload, caption, photo, guard):
                return
        else:       # too long for a caption: the text, with the cover large above it
            message = caption
            payload['link_preview_options'] = {'url': photo, 'prefer_large_media': True,
                                               'show_above_text': True}
    payload['text'] = message
    resp = post(f'https://api.telegram.org/bot{bot_token}/sendMessage', False,
                json=payload, timeout=10)
    status = int(getattr(resp, 'status_code', 0) or 0)
    try:
        data = resp.json() if status == 200 else {}
    except ValueError:
        data = {}
    if not data.get('ok'):
        text = redact(str(getattr(resp, 'text', '') or '')[:200], [bot_token])
        raise NoteError(f"Telegram returned {status}: {text}",
                        retry=status >= 500 or status in _RETRY_STATUSES or status == 0)


def send_ntfy(config: Dict[str, Any], variables: Dict[str, Any], guard: bool = False) -> None:
    """publish to an ntfy topic.

    most people self-host it, so the server is configurable and only defaults
    to ntfy.sh. a token wins over user/pass when both are there, the order
    ntfy itself resolves them in.

    sent as json to the server root rather than POST /<topic> with header
    metadata: headers have to be ascii, so an album with an accent in its
    name would arrive mangled."""
    server = str(config.get('server') or 'https://ntfy.sh').strip().rstrip('/')
    topic = str(config.get('topic') or '').strip().lstrip('/')
    if not topic:
        raise ValueError("An ntfy topic is required")
    if not server.startswith(('http://', 'https://')):
        server = 'https://' + server
    payload: Dict[str, Any] = {
        'topic': topic,
        'title': fill(config.get('title', '{name}'), variables),
        'message': fill(config.get('message', 'Completed with status: {status}'), variables),
    }
    try:
        payload['priority'] = max(1, min(5, int(config.get('priority') or 3)))
    except (TypeError, ValueError):
        pass    # ntfy's own default (3) is fine
    tags = str(config.get('tags') or '').strip()
    if tags:
        payload['tags'] = [t.strip() for t in tags.split(',') if t.strip()]
    click = str(config.get('click') or '').strip()
    if click:
        payload['click'] = fill(click, variables)
    headers = {}
    token = str(config.get('token') or '').strip()
    username = str(config.get('username') or '').strip()
    password = config.get('password') or ''
    auth = None
    if token:
        headers['Authorization'] = f'Bearer {token}'
    elif username:
        auth = (username, password)
    resp = post(server, guard, json=payload, headers=headers, auth=auth, timeout=10)
    _check('ntfy', resp, secrets=[token, password])


def send_gotify(config: Dict[str, Any], variables: Dict[str, Any], guard: bool = False) -> None:
    """a message to a gotify server. the token is an APPLICATION token and
    goes in the query string, the only place /message reads it. priority is
    0-10 here, not ntfy's 1-5."""
    server = str(config.get('server') or '').strip().rstrip('/')
    token = str(config.get('token') or '').strip()
    if not server:
        raise ValueError("A Gotify server URL is required")
    if not token:
        raise ValueError("A Gotify application token is required")
    if not server.startswith(('http://', 'https://')):
        server = 'http://' + server
    payload: Dict[str, Any] = {
        'title': fill(config.get('title', '{name}'), variables),
        'message': fill(config.get('message', 'Completed with status: {status}'), variables),
    }
    try:
        payload['priority'] = max(0, min(10, int(config.get('priority') or 5)))
    except (TypeError, ValueError):
        payload['priority'] = 5
    resp = post(f'{server}/message', guard, params={'token': token}, json=payload, timeout=10)
    _check('Gotify', resp, secrets=[token])


def parse_headers(raw: Any, variables: Optional[Dict[str, Any]] = None) -> Dict[str, str]:
    """"Key: value" lines into a dict, {tags} filled in the values."""
    out: Dict[str, str] = {}
    for line in str(raw or '').split('\n'):
        line = line.strip()
        if ':' in line:
            key, value = line.split(':', 1)
            out[key.strip()] = fill(value, variables or {}).strip()
    return out


def render_template(template: str, variables: Dict[str, Any]):
    """a payload template, as ``(body, is_json)``.

    json first: each {var} gets its json-escaped value and the result is
    parsed, valid json posts as json. anything else posts as raw text with
    plain substitution (ntfy's plain bodies, form-ish payloads)."""
    json_sub = template
    for k, v in variables.items():
        json_sub = json_sub.replace('{' + k + '}', json.dumps(str(v))[1:-1])
    try:
        return json.loads(json_sub), True
    except (json.JSONDecodeError, ValueError):
        plain = template
        for k, v in variables.items():
            plain = plain.replace('{' + k + '}', str(v))
        return plain, False


def send_webhook(config: Dict[str, Any], variables: Dict[str, Any], guard: bool = False,
                 body: Any = None) -> None:
    """a POST to any url. ``body`` is a fixed json body (video connections
    send the raw event); otherwise a payload template, otherwise every
    variable as json plus the message."""
    url = str(config.get('url') or '').strip()
    if not url:
        raise ValueError("No webhook URL configured")
    headers = {'Content-Type': 'application/json'}
    headers.update(parse_headers(config.get('headers'), variables))
    secrets = _url_secrets(url) + list(parse_headers(config.get('headers')).values())

    if body is not None:
        resp = post(url, guard, json=body, headers=headers, timeout=15)
        _check('Webhook', resp, secrets=secrets)
        return

    # a custom payload is the "works with anything" mode: the exact body with
    # {variable} tags. a template that can't produce anything sendable falls
    # back to the default payload, a bad template must degrade, never drop
    # the note
    template = str(config.get('payload_template') or '').strip()
    if template:
        try:
            rendered, is_json = render_template(template, variables)
            if is_json:
                resp = post(url, guard, json=rendered, headers=headers, timeout=15)
            else:
                if headers.get('Content-Type') == 'application/json':
                    headers['Content-Type'] = 'text/plain; charset=utf-8'
                resp = post(url, guard, data=rendered.encode('utf-8'), headers=headers, timeout=15)
            _check('Webhook', resp, secrets=secrets)
            return
        except RuntimeError:
            raise                       # the post failed, that's real
        except Exception as e:          # the template broke, send the default body
            logger.warning("Webhook payload template failed (%s), sending the default payload", e)

    payload = dict(variables)
    message = str(config.get('message') or '').strip()
    if message:
        payload['message'] = fill(message, variables)
    resp = post(url, guard, json=payload, headers=headers, timeout=15)
    _check('Webhook', resp, secrets=secrets)


SENDERS = {
    'discord_webhook': send_discord,
    'pushbullet': send_pushbullet,
    'telegram': send_telegram,
    'ntfy': send_ntfy,
    'gotify': send_gotify,
    'webhook': send_webhook,
}


def deliver(channel: str, config: Dict[str, Any], variables: Dict[str, Any],
            guard: bool = False, body: Any = None) -> None:
    """send one note. raises NoteError (or ValueError for a broken config)."""
    sender = SENDERS.get(channel)
    if sender is None:
        raise NoteError(f"Unknown channel {channel!r}")
    if channel == 'webhook':
        sender(config, variables, guard, body=body)
    else:
        sender(config, variables, guard)


__all__ = ['CHANNELS', 'LABELS', 'MASK', 'NoteError', 'SENDERS', 'deliver', 'fill',
           'parse_headers', 'post', 'redact', 'render_template', 'retryable']
