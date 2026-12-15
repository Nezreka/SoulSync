"""read metadata and artwork out of a RomM server, read-only (#2777).

RomM (5.x) keeps what it scraped and what its users corrected. this client
only reads it: platforms, then each platform's roms a page at a time, and
turns each rom into the same kind of record a gamelist entry is, so the
same reconcile (#2781), preview and write path take over from there.

auth, as RomM accepts it on every API route: a username + password (HTTP
Basic) or an API token (``rmm_...``, sent as a bearer token; needs the
roms.read and platforms.read scopes). credentials are stored encrypted
(core/games/vault.py), sent only to the RomM URL the admin saved, never
logged, never returned by the API, and scrubbed from every error.

the URL is the admin's own setting, but the requests are kept tight
anyway: only http(s), only the configured host, no redirects followed (a
redirect could carry the Authorization header somewhere else), a timeout
on every call, and asset paths from RomM's answers are accepted only when
they are paths under /assets/romm/resources/ on that same host.
"""

from __future__ import annotations

import base64
import json
import os
import re
from datetime import datetime, timezone
from urllib.parse import quote, urlsplit

from core.games import vault as games_secrets
from core.games.errors import AuthError, GamesClientError, HttpError, redact
from utils.logging_config import get_logger

logger = get_logger("games_romm")

KEY_URL = "romm_url"
KEY_USERNAME = "romm_username"
KEY_PASSWORD = "romm_password"
KEY_TOKEN = "romm_api_token"
KEY_LIBRARY_PATH = "romm_library_path"
KEY_RESOURCES_PATH = "romm_resources_path"
KEY_PLATFORM_MAP = "romm_platform_map"

PAGE_SIZE = 250
MAX_RESPONSE_BYTES = 64 * 1024 * 1024
TIMEOUT = 20.0
ASSET_PREFIX = "/assets/romm/resources/"
_SAFE_ASSET_RE = re.compile(r"^[A-Za-z0-9 _\-./()\[\]',&+!]+$")


class RommError(GamesClientError):
    pass


def normalize_url(raw: str) -> str:
    """scheme://host[:port][/base] with no query, fragment or credentials"""
    text = (raw or "").strip()
    if not text:
        raise RommError("RomM URL is empty")
    if "://" not in text:
        text = "http://" + text
    try:
        parts = urlsplit(text)
        port_num = parts.port
    except ValueError:
        raise RommError("RomM URL isn't a valid address") from None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise RommError("RomM URL must be an http or https address")
    if parts.username or parts.password:
        raise RommError("put the RomM username and password in their own fields, not the URL")
    host = parts.hostname
    if ":" in host:
        host = f"[{host}]"
    port = f":{port_num}" if port_num else ""
    return f"{parts.scheme}://{host}{port}{parts.path.rstrip('/')}"


class RommClient:
    def __init__(self, url: str, *, username: str | None = None, password: str | None = None,
                 token: str | None = None, http=None, timeout: float = TIMEOUT):
        self.base = normalize_url(url)
        self._username = username or None
        self._password = password or None
        self._token = token or None
        if http is None:
            import requests

            http = requests
        self._http = http
        self.timeout = float(timeout)

    # ── transport ────────────────────────────────────────────────────────
    def _auth_header(self) -> dict:
        if self._token:
            return {"Authorization": f"Bearer {self._token}"}
        if self._username and self._password is not None:
            raw = f"{self._username}:{self._password}".encode()
            return {"Authorization": "Basic " + base64.b64encode(raw).decode("ascii")}
        return {}

    def _scrub(self, text: str) -> str:
        out = redact(str(text))
        for secret in (self._password, self._token):
            if secret:
                out = out.replace(secret, "<redacted>")
        return out

    def _get(self, path: str, params: dict | list | None = None, *, auth: bool = True):
        url = self.base + path
        headers = {"Accept": "application/json"}
        if auth:
            headers.update(self._auth_header())
        try:
            resp = self._http.request(
                "GET", url, params=params, headers=headers, timeout=self.timeout,
                allow_redirects=False, stream=True,
            )
        except Exception as err:  # noqa: BLE001 - transport errors vary by library
            raise RommError(self._scrub(f"couldn't reach RomM: {type(err).__name__}")) from None
        status = int(getattr(resp, "status_code", 0) or 0)
        if status in (401, 403):
            raise AuthError(
                "RomM refused the credentials" if status == 401
                else "the RomM account or token can't read roms and platforms (needs roms.read and platforms.read)"
            )
        if 300 <= status < 400:
            raise RommError("RomM answered with a redirect; use the address it redirects to")
        if status != 200:
            raise HttpError(f"RomM answered HTTP {status} for {path}", status)
        body = bytearray()
        try:
            for chunk in resp.iter_content(chunk_size=64 * 1024):
                body += chunk
                if len(body) > MAX_RESPONSE_BYTES:
                    raise RommError(f"RomM's answer for {path} is too big")
        except RommError:
            raise
        except Exception as err:  # noqa: BLE001
            raise RommError(self._scrub(f"RomM's answer for {path} broke off: {type(err).__name__}")) from None
        finally:
            close = getattr(resp, "close", None)
            if callable(close):
                close()
        try:
            return json.loads(bytes(body))
        except ValueError:
            raise RommError(f"RomM's answer for {path} wasn't JSON (is this the RomM address?)") from None

    # ── calls ────────────────────────────────────────────────────────────
    def test(self) -> dict:
        """the server's version (no auth needed), then a scoped read to prove
        the credentials"""
        beat = self._get("/api/heartbeat", auth=False)
        version = ((beat or {}).get("SYSTEM") or {}).get("VERSION") if isinstance(beat, dict) else None
        if not version:
            raise RommError("that address answered, but not like a RomM server")
        if not self._auth_header():
            raise AuthError("enter a RomM username and password, or an API token")
        platforms = self.platforms()
        return {
            "ok": True, "version": str(version), "platforms": len(platforms),
            "roms": sum(int(p.get("rom_count") or 0) for p in platforms),
        }

    def platforms(self) -> list[dict]:
        data = self._get("/api/platforms")
        if not isinstance(data, list):
            raise RommError("RomM's platform list had an unexpected shape")
        return [p for p in data if isinstance(p, dict) and p.get("id") is not None]

    def roms_page(self, platform_id: int, offset: int, limit: int = PAGE_SIZE) -> dict:
        data = self._get("/api/roms", {
            "platform_ids": int(platform_id), "limit": int(limit), "offset": int(offset),
            "with_files": "true", "with_char_index": "false", "with_rom_id_index": "false",
            "order_by": "id", "order_dir": "asc",
        })
        if not isinstance(data, dict) or not isinstance(data.get("items"), list):
            raise RommError("RomM's rom list had an unexpected shape")
        return data

    def iter_roms(self, platform_id: int, *, should_stop=None, page_size: int | None = None):
        """every rom of a platform, a page at a time. stops when a page comes
        back short, or at the total RomM reports"""
        page_size = int(page_size or PAGE_SIZE)
        offset = 0
        seen: set = set()
        while True:
            if should_stop is not None and should_stop():
                return
            page = self.roms_page(platform_id, offset, page_size)
            items = [i for i in page["items"] if isinstance(i, dict)]
            ids = {i.get("id") for i in items}
            if items and ids <= seen:
                # a server that ignores the offset hands back the same page
                # forever when it reports no total: stop instead of looping
                raise RommError("RomM sent the same page twice; stopped reading that platform")
            seen |= ids
            yield from items
            offset += len(items)
            total = page.get("total")
            if not items or len(items) < page_size or (isinstance(total, int) and offset >= total):
                return

    def asset_url(self, path: str | None) -> str | None:
        """the URL of a RomM artwork path, on the RomM host only"""
        if not path or not isinstance(path, str):
            return None
        text = path.split("?", 1)[0].strip()
        if not text.startswith("/"):
            text = ASSET_PREFIX + text
        if not text.startswith(ASSET_PREFIX) or ".." in text or "//" in text[1:]:
            return None
        if not _SAFE_ASSET_RE.match(text):
            return None
        return self.base + quote(text, safe="/()[]',&+!")


# ── settings ─────────────────────────────────────────────────────────────
def load_config(db) -> dict:
    return {
        "url": db.get_setting(KEY_URL) or "",
        "username": db.get_setting(KEY_USERNAME) or "",
        "has_password": bool(db.get_setting(KEY_PASSWORD)),
        "has_token": bool(db.get_setting(KEY_TOKEN)),
        "library_path": db.get_setting(KEY_LIBRARY_PATH) or "",
        "resources_path": db.get_setting(KEY_RESOURCES_PATH) or "",
        "platform_map": _json(db.get_setting(KEY_PLATFORM_MAP), {}),
    }


def _json(raw, default):
    try:
        return json.loads(raw) if raw else default
    except ValueError:
        return default


def save_config(db, body: dict) -> list[str]:
    """write the fields present. a blank password / token field leaves the
    saved one alone; ``clear_credentials`` removes both"""
    written = []
    if "url" in body:
        url = str(body.get("url") or "").strip()
        db.set_setting(KEY_URL, normalize_url(url) if url else "")
        written.append("url")
    if "username" in body:
        db.set_setting(KEY_USERNAME, str(body.get("username") or "").strip())
        written.append("username")
    for field, key in (("password", KEY_PASSWORD), ("api_token", KEY_TOKEN)):
        value = body.get(field)
        if isinstance(value, str) and value:
            db.set_setting(key, games_secrets.encrypt(value))
            written.append(field)
    if body.get("clear_credentials"):
        db.set_setting(KEY_PASSWORD, "")
        db.set_setting(KEY_TOKEN, "")
        written.append("clear_credentials")
    for field, key in (("library_path", KEY_LIBRARY_PATH), ("resources_path", KEY_RESOURCES_PATH)):
        if field in body:
            db.set_setting(key, str(body.get(field) or "").strip())
            written.append(field)
    if isinstance(body.get("platform_map"), dict):
        clean = {str(k): str(v or "") for k, v in body["platform_map"].items()}
        db.set_setting(KEY_PLATFORM_MAP, json.dumps(clean))
        written.append("platform_map")
    return written


def _origin(url: str) -> tuple[str, str, int | None]:
    parts = urlsplit(normalize_url(url))
    port = parts.port or (443 if parts.scheme == "https" else 80)
    return (parts.scheme, (parts.hostname or "").lower(), port)


def client_from_settings(db, *, http=None, overrides: dict | None = None) -> RommClient:
    """the client for the saved settings; ``overrides`` lets a connection test
    try values before they're saved. a blank secret means the saved one, but
    only for the saved server: a test aimed at any other address never gets
    the saved password or token (it would hand them to that address)"""
    o = overrides or {}
    saved_url = str(db.get_setting(KEY_URL) or "")
    url = str(o.get("url") or saved_url)
    if not url:
        raise RommError("enter the RomM address first")
    same_server = bool(saved_url) and _origin(url) == _origin(saved_url)
    username = str(o.get("username") if o.get("username") is not None else db.get_setting(KEY_USERNAME) or "")
    password = o.get("password") or None
    token = o.get("api_token") or None
    if same_server and not password and not token:
        password = games_secrets.decrypt(db.get_setting(KEY_PASSWORD) or "") or None
        token = games_secrets.decrypt(db.get_setting(KEY_TOKEN) or "") or None
    return RommClient(url, username=username or None, password=password,
                      token=token, http=http)


# ── RomM rom -> an import record ─────────────────────────────────────────
def _date_from_ms(value) -> str | None:
    try:
        ms = int(value)
    except (TypeError, ValueError):
        return None
    if ms <= 0:
        return None
    # RomM's merged metadatum is in ms; a provider blob is in seconds
    seconds = ms / 1000 if ms > 10**11 else ms
    return datetime.fromtimestamp(seconds, tz=timezone.utc).strftime("%Y-%m-%d")


def rom_fields(rom: dict) -> dict:
    """the metadata a RomM rom carries, in soulsync's columns. RomM's own
    name and summary are the curated ones (a user's edit lands there), and
    its merged ``metadatum`` puts manual edits first"""
    meta = rom.get("metadatum") if isinstance(rom.get("metadatum"), dict) else {}
    from core.games.gamelist import parse_players

    fields = {
        "name": (rom.get("name") or "").strip() or None,
        "summary": (rom.get("summary") or "").strip() or None,
        "genres": json.dumps(meta["genres"]) if meta.get("genres") else None,
        "developer": ", ".join(meta.get("developers") or []) or None,
        "publisher": ", ".join(meta.get("publishers") or []) or None,
        "release_date": _date_from_ms(meta.get("first_release_date")),
        "max_players_offline": parse_players(str(meta.get("player_count") or "")),
        "rating": round(float(meta["average_rating"]), 1) if meta.get("average_rating") else None,
    }
    if isinstance(rom.get("igdb_id"), int):
        fields["igdb_id"] = rom["igdb_id"]
    return {k: v for k, v in fields.items() if v not in (None, "")}


def rom_media(rom: dict, client: RommClient, resources_root: str | None) -> dict[str, str]:
    """art kind -> where to get it: a file under the mounted RomM resources
    folder when one is set (referenced in place), else the URL on the RomM
    host. videos and manuals are only taken from the mounted folder"""
    ss = rom.get("ss_metadata") if isinstance(rom.get("ss_metadata"), dict) else {}
    shots = rom.get("merged_screenshots") if isinstance(rom.get("merged_screenshots"), list) else []
    raw = {
        "boxart": rom.get("path_cover_large") or rom.get("path_cover_small"),
        "screenshot": shots[0] if shots else None,
        "title_screen": ss.get("title_screen_path"),
        "marquee": ss.get("marquee_path"),
        "fanart": ss.get("fanart_path"),
        "backcover": ss.get("box2d_back_path"),
        "video": rom.get("path_video") or ss.get("video_path"),
        "manual": rom.get("path_manual"),
    }
    out = {}
    for kind, value in raw.items():
        if not value or not isinstance(value, str):
            continue
        rel = value.split("?", 1)[0]
        if rel.startswith(ASSET_PREFIX):
            rel = rel[len(ASSET_PREFIX):]
        rel = rel.lstrip("/")
        if resources_root:
            out[kind] = os.path.normpath(os.path.join(resources_root, rel))
        elif kind not in ("video", "manual"):
            url = client.asset_url(value)
            if url:
                out[kind] = url
    return out


def rom_ids(rom: dict) -> dict:
    ids = {}
    files = rom.get("files") if isinstance(rom.get("files"), list) else []
    first = files[0] if len(files) == 1 and isinstance(files[0], dict) else {}
    for col, key in (("sha1", "sha1_hash"), ("md5", "md5_hash"), ("crc32", "crc_hash")):
        value = first.get(key) or rom.get(key)
        if isinstance(value, str) and re.fullmatch(r"[0-9a-fA-F]{8,40}", value):
            ids[col] = value.lower()
    return ids
