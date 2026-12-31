"""
AcoustID Client for audio fingerprinting and lookup.

Uses the pyacoustid library which handles:
- Fingerprint generation via chromaprint library
- AcoustID API lookups
- Rate limiting

The fpcalc binary is auto-downloaded if not found (Windows, macOS, Linux x86_64).
"""

import threading
import sys
import platform
import zipfile
import tarfile
import tempfile
import urllib.request
from typing import Dict, List, Optional, Any, Tuple
from pathlib import Path
import os
import shutil
import subprocess
import logging
import logging.handlers

from utils.logging_config import SafeFormatter, app_log_path, get_logger
from core.settings import config_manager
from core import acoustid_account

# fpcalc binary location (downloaded automatically if needed)
FPCALC_BIN_DIR = Path(__file__).parent.parent / "bin"
CHROMAPRINT_VERSION = "1.5.1"

_acoustid_logger = logging.getLogger("soulsync.acoustid")
_acoustid_logger.setLevel(logging.DEBUG)
_acoustid_log_path = Path(app_log_path(config_manager.get('logging.path', 'logs/app.log'))).parent / "acoustid.log"
_acoustid_log_path.parent.mkdir(parents=True, exist_ok=True)
if not _acoustid_logger.handlers:
    _acoustid_file_handler = logging.handlers.RotatingFileHandler(
        _acoustid_log_path, encoding='utf-8', maxBytes=5*1024*1024, backupCount=2
    )
    _acoustid_file_handler.setLevel(logging.DEBUG)
    _acoustid_file_handler.setFormatter(SafeFormatter(
        fmt='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S'
    ))
    _acoustid_logger.addHandler(_acoustid_file_handler)
    _acoustid_logger.propagate = False

logger = get_logger("acoustid.client")

# Check if pyacoustid is available
try:
    import acoustid
    ACOUSTID_AVAILABLE = True
    logger.info("pyacoustid library loaded successfully")
except ImportError:
    ACOUSTID_AVAILABLE = False
    logger.warning("pyacoustid library not installed - run: pip install pyacoustid")

# AcoustID web service error codes (acoustid-server acoustid/api/errors.py).
# The client key is checked before anything else in the request, so any other
# code means the key was accepted.
ACOUSTID_ERROR_INVALID_FINGERPRINT = 3
ACOUSTID_ERROR_INVALID_APIKEY = 4
ACOUSTID_ERROR_TOO_MANY_REQUESTS = 14
# from 1 january 2027: a lookup without the user's own key (#2318)
ACOUSTID_ERROR_USER_KEY_REQUIRED = acoustid_account.ACOUSTID_ERROR_USER_KEY_REQUIRED

# a rate limited lookup tries again after these waits (seconds) before the
# file is given up on. acoustid's limit is per second, so a short wait clears
# it; every import used to go in unverified on the first refusal (#2390)
RATE_LIMIT_RETRY_WAITS = (1.0, 2.0, 4.0)


def is_rate_limited(response: Any) -> bool:
    """an acoustid error answer that says slow down (code 14)."""
    if not isinstance(response, dict) or response.get('status') == 'ok':
        return False
    err = response.get('error') if isinstance(response.get('error'), dict) else {}
    try:
        code = int(err.get('code') or 0)
    except (TypeError, ValueError):
        code = 0
    message = str(err.get('message') or '').lower()
    return code == ACOUSTID_ERROR_TOO_MANY_REQUESTS or 'rate limit' in message


def _rate_limit_pause(seconds: float) -> None:
    import random
    import time
    time.sleep(seconds + random.uniform(0, 0.5))


def is_invalid_key_error(code: Any, message: Optional[str]) -> bool:
    """True when an AcoustID error means the API key itself was rejected.

    The error code decides when there is one: "invalid fingerprint" (code 3,
    a file with no usable audio) also contains "invalid" but says nothing about
    the key, and treating it as a dead key aborted whole scans on one bad file.
    The message is only read when no code came back.
    """
    if code:
        return code == ACOUSTID_ERROR_INVALID_APIKEY
    msg = (message or '').lower()
    return 'invalid api key' in msg or 'invalid client' in msg or 'invalid key' in msg


def parse_lookup_with_duration(data: Dict[str, Any]):
    """pyacoustid's parse_lookup_result, plus each recording's duration.

    acoustid sends a length (seconds) on every recording, pyacoustid drops it.
    without it the duration guards had nothing to read and never fired (#1804).
    yields (score, recording_id, title, artist, duration_or_None).
    """
    import acoustid
    if data.get("status") != "ok":
        raise acoustid.WebServiceError("status: {}".format(data.get("status")))
    if "results" not in data:
        raise acoustid.WebServiceError("results not included")
    for result in data["results"]:
        score = result["score"]
        for recording in result.get("recordings") or []:
            artists = recording.get("artists")
            artist_name = "".join(
                a["name"] + a.get("joinphrase", "") for a in artists
            ) if artists else None
            duration = recording.get("duration")
            if not isinstance(duration, (int, float)) or isinstance(duration, bool) or duration <= 0:
                duration = None
            yield score, recording["id"], recording.get("title"), artist_name, duration


def _get_fpcalc_download_url() -> Optional[str]:
    """Get the download URL for fpcalc based on current platform."""
    system = platform.system().lower()
    machine = platform.machine().lower()

    # Map architecture names
    if machine in ('x86_64', 'amd64'):
        arch = 'x86_64'
    elif machine in ('i386', 'i686', 'x86'):
        arch = 'i686'
    elif machine in ('arm64', 'aarch64'):
        arch = 'aarch64'
    else:
        logger.warning(f"Unknown architecture: {machine}")
        return None

    base_url = f"https://github.com/acoustid/chromaprint/releases/download/v{CHROMAPRINT_VERSION}"

    if system == 'windows':
        if arch == 'x86_64':
            return f"{base_url}/chromaprint-fpcalc-{CHROMAPRINT_VERSION}-windows-x86_64.zip"
    elif system == 'darwin':
        # Universal build supports both Intel and Apple Silicon natively
        return f"{base_url}/chromaprint-fpcalc-{CHROMAPRINT_VERSION}-macos-universal.tar.gz"
    elif system == 'linux':
        if arch == 'x86_64':
            return f"{base_url}/chromaprint-fpcalc-{CHROMAPRINT_VERSION}-linux-x86_64.tar.gz"

    logger.warning(f"No fpcalc download available for {system}-{arch}")
    return None


def _download_fpcalc() -> Optional[str]:
    """
    Download and extract fpcalc binary for the current platform.

    Returns:
        Path to fpcalc binary if successful, None otherwise.
    """
    url = _get_fpcalc_download_url()
    if not url:
        return None

    try:
        logger.info(f"Downloading fpcalc from: {url}")

        # Create bin directory
        FPCALC_BIN_DIR.mkdir(parents=True, exist_ok=True)

        # Download to temp file
        with tempfile.NamedTemporaryFile(delete=False, suffix=Path(url).suffix) as tmp:
            tmp_path = tmp.name
            urllib.request.urlretrieve(url, tmp_path)

        # Extract based on file type
        fpcalc_name = "fpcalc.exe" if platform.system().lower() == 'windows' else "fpcalc"
        fpcalc_dest = FPCALC_BIN_DIR / fpcalc_name

        if url.endswith('.zip'):
            with zipfile.ZipFile(tmp_path, 'r') as zf:
                # Find fpcalc in the archive
                for name in zf.namelist():
                    if name.endswith(fpcalc_name):
                        # Extract to bin directory
                        with zf.open(name) as src, open(fpcalc_dest, 'wb') as dst:
                            dst.write(src.read())
                        break
        elif url.endswith('.tar.gz'):
            with tarfile.open(tmp_path, 'r:gz') as tf:
                for member in tf.getmembers():
                    if member.name.endswith('fpcalc'):
                        # Extract to bin directory
                        member.name = fpcalc_name
                        tf.extract(member, FPCALC_BIN_DIR)
                        break

        # Clean up temp file
        os.unlink(tmp_path)

        # Make executable on Unix
        if platform.system().lower() != 'windows':
            os.chmod(fpcalc_dest, 0o755)

        if fpcalc_dest.exists():
            logger.info(f"fpcalc downloaded successfully: {fpcalc_dest}")
            return str(fpcalc_dest)
        else:
            logger.error("fpcalc not found in downloaded archive")
            return None

    except Exception as e:
        logger.error(f"Failed to download fpcalc: {e}")
        return None


def _find_fpcalc() -> Optional[str]:
    """Find fpcalc binary, downloading if necessary."""
    # Check PATH first
    fpcalc = shutil.which("fpcalc") or shutil.which("fpcalc.exe")
    if fpcalc:
        return fpcalc

    # Check our bin directory
    fpcalc_name = "fpcalc.exe" if platform.system().lower() == 'windows' else "fpcalc"
    local_fpcalc = FPCALC_BIN_DIR / fpcalc_name
    if local_fpcalc.exists():
        return str(local_fpcalc)

    # Try to download
    return _download_fpcalc()


# Check if chromaprint/fpcalc is available for fingerprinting
CHROMAPRINT_AVAILABLE = False
FPCALC_PATH = None

if ACOUSTID_AVAILABLE:
    # Try to find or download fpcalc
    FPCALC_PATH = _find_fpcalc()
    if FPCALC_PATH:
        CHROMAPRINT_AVAILABLE = True
        logger.info(f"fpcalc binary ready: {FPCALC_PATH}")
        # Set environment variable so pyacoustid can find it
        os.environ['FPCALC'] = FPCALC_PATH
    else:
        logger.warning("fpcalc not available - fingerprinting will not work")


def out_of_process() -> bool:
    """fingerprint in an fpcalc process whenever there is one (#2891).

    with the chromaprint library installed too (the docker image has both),
    pyacoustid decoded every file inside the app with audioread: a reader
    thread per file buffering decoded audio, and the scanner's worker grew
    to the container's limit in minutes and was killed, taking the app with
    it. a child process gives all of that back when it exits"""
    return bool(FPCALC_PATH)


def printed_fingerprint(audio_file: str) -> Optional[Tuple[float, bytes]]:
    """(seconds, fingerprint) of a file fpcalc complains about, or None.

    a damaged frame makes fpcalc exit with an error after it has printed both,
    and pyacoustid throws them away: a song that plays to its end stayed
    unverified for good (#3029). -ignore-errors also hears what comes after the
    damage; an fpcalc from before 1.5 doesn't know it, so ask without too"""
    if not FPCALC_PATH:
        return None
    for ignore_errors in (['-ignore-errors'], []):
        try:
            done = subprocess.run([FPCALC_PATH, *ignore_errors, '-length', '120', audio_file],
                                  capture_output=True, timeout=300)
            said = dict(line.strip().split(b'=', 1) for line in done.stdout.splitlines() if b'=' in line)
            seconds, fp = float(said.get(b'DURATION') or 0), said.get(b'FINGERPRINT')
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            logger.debug("fpcalc said nothing usable about %s: %s", audio_file, e)
            continue
        if seconds > 0 and fp:
            return seconds, fp
    return None


def _fingerprint(acoustid, audio_file: str) -> Tuple[float, Any]:
    """pyacoustid's fingerprint, or the one it threw away"""
    try:
        return acoustid.fingerprint_file(audio_file, force_fpcalc=out_of_process())
    except acoustid.FingerprintGenerationError:
        printed = printed_fingerprint(audio_file)
        if printed is None:
            raise
        logger.info("fpcalc complained about %s, its fingerprint is used anyway", audio_file)
        return printed


def _match(acoustid, api_key: str, audio_file: str, parse: bool) -> Any:
    """acoustid.match, also for a file fpcalc complains about"""
    try:
        return acoustid.match(api_key, audio_file, parse=parse, force_fpcalc=out_of_process())
    except acoustid.FingerprintGenerationError:
        printed = printed_fingerprint(audio_file)
        if printed is None:
            raise
        logger.info("fpcalc complained about %s, its fingerprint is used anyway", audio_file)
        answer = acoustid.lookup(api_key, printed[1], printed[0])
        return acoustid.parse_lookup_result(answer) if parse else answer


class AcoustIDClient:
    """
    Client for audio fingerprinting via pyacoustid.

    Usage:
        client = AcoustIDClient()
        available, reason = client.is_available()
        if available:
            result = client.fingerprint_and_lookup("/path/to/audio.mp3")
            if result:
                for mbid in result['recording_mbids']:
                    logger.info(f"Match: {mbid}")
    """

    def __init__(self, api_key: Optional[str] = None):
        """Initialize AcoustID client with settings from config."""
        self._api_key = api_key
        self._enabled = None

    @property
    def api_key(self) -> str:
        """The application key (sent as ``client``): an explicit override,
        else soulsync's own, else the one this install registered (#2318)."""
        if self._api_key is not None:
            return self._api_key
        return acoustid_account.app_key(config_manager) if config_manager else ''

    @property
    def user_key(self) -> str:
        """The person's own AcoustID key, sent with every lookup (#2318)."""
        return acoustid_account.user_key(config_manager) if config_manager else ''

    @property
    def enabled(self) -> bool:
        """Check if AcoustID verification is enabled in config."""
        if self._enabled is not None:
            return self._enabled
        return bool(config_manager.get('acoustid.enabled', False)) if config_manager else False

    def _ready(self, require_enabled: bool) -> Tuple[bool, str]:
        if not ACOUSTID_AVAILABLE:
            return False, "pyacoustid library not installed"

        if not self.api_key:
            return False, "No AcoustID API key configured"

        if require_enabled and not self.enabled:
            return False, "AcoustID verification is disabled"

        # from 1 january 2027 a lookup without the user's key is refused
        # (error 21): say so once, up front, instead of failing every file
        if acoustid_account.missing_user_key(config_manager):
            return False, acoustid_account.NEEDS_LINK_MESSAGE

        # Check if chromaprint or fpcalc is available
        if not self._check_fingerprint_available():
            return False, "Chromaprint library not installed (install libchromaprint1)"

        return True, "AcoustID verification ready"

    def is_available(self) -> Tuple[bool, str]:
        """
        Check if AcoustID verification is available and ready.

        This is the answer for anything SoulSync does on its own: checking a
        new download, the background matcher. It needs the setting on.

        Returns:
            Tuple of (is_available, reason_message)
        """
        return self._ready(require_enabled=True)

    def can_fingerprint(self) -> Tuple[bool, str]:
        """can this install fingerprint a file and look it up: the library, a
        key, chromaprint. it doesn't ask whether download verification is on.

        that setting means "check every new download", and it used to gate
        everything. turning it off also killed the scan and the fingerprint
        button a person starts by hand, which is exactly what someone who
        turned it off to check later wants to run (#2042)."""
        return self._ready(require_enabled=False)

    def _check_fingerprint_available(self) -> bool:
        """Check if we can generate fingerprints (chromaprint lib or fpcalc)."""
        global CHROMAPRINT_AVAILABLE, FPCALC_PATH

        if CHROMAPRINT_AVAILABLE:
            return True

        # Try to find/download fpcalc if not already available
        FPCALC_PATH = _find_fpcalc()
        if FPCALC_PATH:
            CHROMAPRINT_AVAILABLE = True
            os.environ['FPCALC'] = FPCALC_PATH
            logger.info(f"fpcalc now available: {FPCALC_PATH}")
            return True

        return False

    def _find_test_audio_file(self) -> Optional[str]:
        """Find an audio file to use for testing the AcoustID API key."""
        audio_extensions = {'.mp3', '.flac', '.ogg', '.m4a', '.wav', '.wma', '.aac'}
        search_dirs = []

        # Check transfer and download paths from config
        transfer_path = config_manager.get('soulseek.transfer_path', '')
        download_path = config_manager.get('soulseek.download_path', '')
        if transfer_path:
            search_dirs.append(Path(transfer_path))
        if download_path:
            search_dirs.append(Path(download_path))

        for search_dir in search_dirs:
            if not search_dir.exists():
                continue
            # Walk up to 2 levels deep to find an audio file quickly
            for _depth, pattern in enumerate(['*', '*/*']):
                for f in search_dir.glob(pattern):
                    if f.is_file() and f.suffix.lower() in audio_extensions:
                        return str(f)
        return None

    def test_api_key(self) -> Tuple[bool, str]:
        """
        Validate the API key with a direct AcoustID lookup call. An invalid key
        is reported as invalid (error code 4); any other error means the key was
        accepted.

        Returns:
            Tuple of (success, message)
        """
        if not self.api_key:
            return False, "No API key configured"

        import requests

        try:
            # Authoritative key check: a direct API lookup with a dummy
            # fingerprint. AcoustID validates the client key first, so an
            # invalid key returns error code 4 regardless of the fingerprint.
            # (The previous real-file path trusted "no exception = valid", but
            # fingerprint_and_lookup swallows the invalid-key error and returns
            # None — so it reported broken keys as valid. #756-adjacent.)
            url = 'https://api.acoustid.org/v2/lookup'
            params = {
                'client': self.api_key,
                'duration': 187,
                'fingerprint': 'AQADtMkWaYkSZRGO',
                'meta': 'recordings'
            }

            user = self.user_key
            response = requests.get(url, params=params, timeout=10,
                                    headers=acoustid_account.headers(user))
            data = response.json()

            if data.get('status') == 'error':
                error = data.get('error', {})
                error_code = error.get('code', 0)
                error_msg = error.get('message', '')

                # #2318: the application key was fine, the user's key is
                # missing (or a linked one isn't approved yet)
                told = acoustid_account.explain(error_code, error_msg, config_manager)
                if told['needs_user_key']:
                    return False, told['message']

                # Error code 4 is specifically "invalid API key"
                if error_code == 4 or 'invalid api key' in error_msg.lower() or 'invalid client' in error_msg.lower() or 'invalid key' in error_msg.lower():
                    return False, "Invalid AcoustID API key — use an Application API key from https://acoustid.org/new-application (not your user account key)"
                # Any other error (e.g. "invalid fingerprint") means the API key
                # was accepted — the dummy test fingerprint is just rejected as expected
                return True, "AcoustID API key is valid"

            # Status is 'ok' - key is valid
            if not user and acoustid_account.user_key_required():
                return False, acoustid_account.NEEDS_LINK_MESSAGE
            return True, "AcoustID API key is valid"

        except requests.exceptions.Timeout:
            return False, "AcoustID API timeout - try again later"
        except requests.exceptions.RequestException as e:
            return False, f"Network error: {str(e)}"
        except Exception as e:
            logger.error(f"Error testing AcoustID API key: {e}")
            return False, f"Error: {str(e)}"

    def lookup_with_status(self, audio_file: str) -> Dict[str, Any]:
        """Fingerprint + AcoustID lookup returning a STRUCTURED result.

        Unlike fingerprint_and_lookup() (which collapses every outcome into
        dict-or-None), this distinguishes a genuine no-match from an actual
        error — an invalid API key, rate limit, missing chromaprint, or a
        fingerprint failure. That distinction is what lets the UI show "AcoustID
        Error" (something is broken — fix it) instead of a benign-looking
        "Skipped" that silently hides a dead key.

        Returns dict with:
            'status':   'ok' | 'no_match' | 'error' | 'no_backend'
                        | 'fingerprint_error' | 'unsupported' | 'unavailable'
                        | 'not_found'
            'recordings': list (meaningful only for 'ok')
            'best_score': float
            'recording_mbids': list
            'error':    human-readable detail for any non-'ok' status
            'invalid_key': bool (True when the API specifically rejected the key)
        """
        if not ACOUSTID_AVAILABLE:
            return {'status': 'unavailable', 'recordings': [], 'error': 'pyacoustid library not installed'}
        if not self.api_key:
            return {'status': 'unavailable', 'recordings': [], 'error': 'No AcoustID API key configured'}
        user_key = self.user_key
        if not user_key and acoustid_account.user_key_required():
            acoustid_account.log_needs_link()
            return {'status': 'unavailable', 'recordings': [], 'needs_user_key': True,
                    'error': acoustid_account.NEEDS_LINK_MESSAGE}
        if not os.path.isfile(audio_file):
            logger.warning(f"Cannot lookup: file not found: {audio_file}")
            return {'status': 'not_found', 'recordings': [], 'error': f'File not found: {audio_file}'}

        # Check channel count — chromaprint crashes (SIGABRT) on >2 channel files (e.g. 5.1 surround)
        try:
            from mutagen import File as MutagenFile
            mf = MutagenFile(audio_file)
            if mf and mf.info:
                channels = getattr(mf.info, 'channels', 2)
                if channels and channels > 2:
                    logger.warning(f"Skipping AcoustID: file has {channels} channels (surround audio): {audio_file}")
                    return {'status': 'unsupported', 'recordings': [],
                            'error': f'{channels}-channel (surround) audio not supported by chromaprint'}
        except Exception as e:
            logger.debug(f"Could not check channel count, proceeding anyway: {e}")

        try:
            import acoustid

            api_key_preview = f"{self.api_key[:8]}..." if self.api_key and len(self.api_key) > 8 else "NOT SET"
            logger.info(f"Fingerprinting and looking up: {audio_file} (API key: {api_key_preview})")

            recordings = []
            seen_mbids = set()
            best_score = 0.0

            # Try to get raw parsed JSON response first if pyacoustid supports parse_lookup_result,
            # so we can inspect error codes instead of losing them to pyacoustid's bare "status: error".
            raw_response = None
            raw_lookup = None
            if user_key:
                # pyacoustid can't send a user key, so the fingerprint is
                # looked up here with both keys (#2318)
                duration, fp = _fingerprint(acoustid, audio_file)

                def raw_lookup():
                    return acoustid_account.lookup(fp, duration, self.api_key, user_key)
            elif hasattr(acoustid, 'parse_lookup_result'):
                def raw_lookup():
                    try:
                        return _match(acoustid, self.api_key, audio_file, parse=False)
                    except (acoustid.NoBackendError, acoustid.FingerprintGenerationError):
                        raise
                    except Exception:
                        return None
            if raw_lookup is not None:
                raw_response = raw_lookup()
                for wait in RATE_LIMIT_RETRY_WAITS:
                    if not is_rate_limited(raw_response):
                        break
                    logger.info("AcoustID rate limit, trying again in %.0fs: %s", wait, audio_file)
                    _rate_limit_pause(wait)
                    raw_response = raw_lookup()

            if isinstance(raw_response, dict):
                if raw_response.get('status') != 'ok':
                    err = raw_response.get('error', {})
                    err_code = err.get('code', 0)
                    err_msg = err.get('message', 'Unknown AcoustID error')
                    told = acoustid_account.explain(err_code, err_msg, config_manager)
                    if told['needs_user_key']:
                        # error 21, or a linked key not approved yet: the
                        # account, not the file and not the app key
                        acoustid_account.log_needs_link(told['message'])
                        return {'status': 'error', 'recordings': [], 'invalid_key': False,
                                'needs_user_key': True, 'error': told['message']}
                    invalid = is_invalid_key_error(err_code, err_msg)
                    if invalid:
                        logger.error(
                            "AcoustID API key appears to be invalid (Application API key required): %s (code %s)",
                            err_msg, err_code
                        )
                    elif 'rate' in err_msg.lower() or 'limit' in err_msg.lower() or err_code == ACOUSTID_ERROR_TOO_MANY_REQUESTS:
                        logger.warning(
                            "AcoustID still rate limited after %d tries, this file is not checked now "
                            "(the AcoustID Scanner checks it later): %s",
                            len(RATE_LIMIT_RETRY_WAITS) + 1, err_msg)
                        return {'status': 'error', 'recordings': [], 'invalid_key': False,
                                'rate_limited': True,
                                'error': f'AcoustID API error (code {err_code}): {err_msg}'}
                    return {'status': 'error', 'recordings': [], 'invalid_key': invalid,
                            'error': f'AcoustID API error (code {err_code}): {err_msg}'}
                match_results = parse_lookup_with_duration(raw_response)
            else:
                match_results = _match(acoustid, self.api_key, audio_file, parse=True)

            for result in match_results:
                # match() with parse=True returns (score, recording_id, title, artist)
                if not isinstance(result, tuple) or len(result) < 2:
                    logger.warning(f"Unexpected result format: {result}")
                    continue

                score = result[0]
                recording_id = result[1]
                title = result[2] if len(result) > 2 else None
                artist = result[3] if len(result) > 3 else None
                duration = result[4] if len(result) > 4 else None

                logger.debug(f"Got result: score={score}, id={recording_id}, title={title}, artist={artist}")

                if score > best_score:
                    best_score = score

                if recording_id and recording_id not in seen_mbids:
                    seen_mbids.add(recording_id)
                    recordings.append({'mbid': recording_id, 'title': title, 'artist': artist,
                                       'score': score, 'duration': duration})
                    logger.debug(f"Found match: {title} by {artist} (MBID: {recording_id}, score: {score})")

            if not recordings:
                logger.info(f"No AcoustID matches found for: {audio_file}")
                return {'status': 'no_match', 'recordings': [], 'best_score': best_score,
                        'recording_mbids': [], 'error': 'Track not found in AcoustID database'}

            logger.info(f"AcoustID found {len(recordings)} recording(s) (best score: {best_score:.2f})")
            return {'status': 'ok', 'recordings': recordings, 'best_score': best_score,
                    'recording_mbids': list(seen_mbids)}

        except acoustid.NoBackendError:
            logger.error("Chromaprint library not found and fpcalc not available")
            return {'status': 'no_backend', 'recordings': [],
                    'error': 'Chromaprint/fpcalc not installed (install libchromaprint1)'}
        except acoustid.FingerprintGenerationError as e:
            logger.warning(f"Failed to fingerprint {audio_file}: {e}")
            return {'status': 'fingerprint_error', 'recordings': [], 'error': f'Could not fingerprint file: {e}'}
        except acoustid.WebServiceError as e:
            api_key_preview = f"{self.api_key[:8]}..." if self.api_key and len(self.api_key) > 8 else "???"
            logger.warning(f"AcoustID API error (key: {api_key_preview}): {e}")
            error_str = str(e).lower()
            invalid = is_invalid_key_error(getattr(e, 'code', None), str(e))
            # Old pyacoustid (no parse_lookup_result) reports an invalid key as
            # the bare "status: error" (it drops the detail), so treat that as
            # an invalid-key signal too. A current pyacoustid only gets here
            # after the raw lookup above failed, and there the bare message is
            # as likely a bad file (code 3) as a bad key, and the scanner has
            # already checked the key with test_api_key() before it started.
            if not invalid and not hasattr(acoustid, 'parse_lookup_result'):
                invalid = error_str.strip() == 'status: error'
            if invalid:
                logger.error("AcoustID API key appears to be invalid — check your AcoustID settings")
            elif 'rate' in error_str or 'limit' in error_str:
                logger.warning("Rate limited by AcoustID, this file is not checked now "
                               "(the AcoustID Scanner checks it later)")
            return {'status': 'error', 'recordings': [], 'invalid_key': invalid,
                    'error': f'AcoustID API error: {e}'}
        except Exception as e:
            logger.error(f"Unexpected error in AcoustID lookup: {e}", exc_info=True)
            return {'status': 'error', 'recordings': [], 'error': f'Unexpected error: {e}'}

    def fingerprint_and_lookup(self, audio_file: str) -> Optional[Dict[str, Any]]:
        """Legacy dict-or-None lookup. Returns the recordings dict on a confirmed
        match, else None. Kept for callers that only need "did we identify it"
        (library scanner, auto-import). Callers that must report WHY a lookup
        didn't match (verification badge, key test) should use
        ``lookup_with_status`` so an error isn't mistaken for a no-match.
        """
        res = self.lookup_with_status(audio_file)
        if res.get('status') == 'ok':
            return {
                'recordings': res['recordings'],
                'best_score': res.get('best_score', 0.0),
                'recording_mbids': res.get('recording_mbids', []),
            }
        return None

    def refresh_config(self):
        """Refresh cached config values (call after settings change)."""
        self._api_key = None
        self._enabled = None
