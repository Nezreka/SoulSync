"""slskd's settings, as SoulSync writes them.

slskd.yml holds nothing secret: folders, ports, sharing. the Soulseek login,
the API key SoulSync talks with and the slskd page password go to the child
in its environment only, so they are never on disk in plain text (they sit
encrypted in SoulSync's own config).

slskd reads environment first, then slskd.yml, then the command line; none
of the secrets are set in the yml, so nothing there can override them.
"""

from __future__ import annotations

import json
import os
import platform
import secrets
import socket
from typing import Any, Dict, Iterable, List, Optional

LOOPBACK = "127.0.0.1"
DEFAULT_LISTEN_PORT = 50300
# the api key only works from this machine, even when the slskd page is
# opened up to the network
API_KEY_CIDR = "127.0.0.1/32,::1/128"
WEB_USERNAME = "slskd"


def new_api_key() -> str:
    # 43 characters; slskd takes 16 to 255
    return secrets.token_urlsafe(32)


def new_web_password() -> str:
    return secrets.token_urlsafe(18)


def port_free(port: int, host: str = LOOPBACK) -> bool:
    if not (1 <= int(port) <= 65535):
        return False
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if os.name != "nt":
            # a port slskd just left is in TIME_WAIT; it's still ours to take
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, int(port)))
        return True
    except OSError:
        return False
    finally:
        sock.close()


def free_port(host: str = LOOPBACK) -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])
    finally:
        sock.close()


def free_listen_port(preferred: int = DEFAULT_LISTEN_PORT) -> int:
    """the Soulseek peer port: the preferred one, or the next free one near it
    (another slskd on this machine already has 50300)."""
    for port in [preferred] + list(range(DEFAULT_LISTEN_PORT, DEFAULT_LISTEN_PORT + 100)):
        if port_free(port, "0.0.0.0"):
            return port
    return free_port("0.0.0.0")


def _q(value: str) -> str:
    """a yaml double-quoted string (json's escaping is valid yaml)"""
    return json.dumps(str(value))


def render_yml(*, downloads: str, incomplete: str, http_port: int, listen_port: int,
               shares: Iterable[str] = (), expose_web: bool = False) -> str:
    share_list = [os.path.abspath(p) for p in shares if p]
    lines: List[str] = [
        "# written by SoulSync, which runs this slskd for you.",
        "# it is rewritten on every start: change these in SoulSync's",
        "# Settings > Downloads > Soulseek instead.",
        "remote_configuration: false",
        "remote_file_management: false",
        "flags:",
        "  no_logo: true",
        # SoulSync checks for and installs updates itself
        "  no_version_check: true",
        "directories:",
        f"  downloads: {_q(os.path.abspath(downloads))}",
        f"  incomplete: {_q(os.path.abspath(incomplete))}",
        "shares:",
    ]
    if share_list:
        lines.append("  directories:")
        lines.extend(f"    - {_q(p)}" for p in share_list)
    else:
        lines.append("  directories: []")
    lines += [
        "web:",
        f"  port: {int(http_port)}",
        f"  ip_address: {_q('0.0.0.0' if expose_web else LOOPBACK)}",
        "  https:",
        "    disabled: true",
        "  logging: false",
        "soulseek:",
        f"  listen_port: {int(listen_port)}",
        "  description: \"\"",
        "",
    ]
    return "\n".join(lines)


def child_env(*, app_dir: str, username: str, password: str, api_key: str,
              web_password: str, http_port: int, expose_web: bool,
              base: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """the child's environment: the parent's, minus anything slskd would read
    that SoulSync didn't set, plus the managed settings and the secrets."""
    env = {k: v for k, v in (base if base is not None else os.environ).items()
           if not k.upper().startswith("SLSKD_") and k.upper() != "APP_DIR"}
    tmp = os.path.join(app_dir, "tmp")
    os.makedirs(tmp, exist_ok=True)
    env.update({
        "APP_DIR": app_dir,
        "SLSKD_CONFIG": os.path.join(app_dir, "slskd.yml"),
        "SLSKD_SLSK_USERNAME": username,
        "SLSKD_SLSK_PASSWORD": password,
        "SLSKD_API_KEY": f"role=Administrator;cidr={API_KEY_CIDR};{api_key}",
        "SLSKD_USERNAME": WEB_USERNAME,
        "SLSKD_PASSWORD": web_password,
        "SLSKD_HTTP_PORT": str(int(http_port)),
        "SLSKD_HTTP_IP_ADDRESS": "0.0.0.0" if expose_web else LOOPBACK,
        "SLSKD_NO_HTTPS": "true",
        "SLSKD_NO_LOGO": "true",
        "SLSKD_NO_VERSION_CHECK": "true",
        "SLSKD_REMOTE_CONFIGURATION": "false",
        # a single-file .NET program unpacks a few native libraries on first
        # run; by default into the system temp folder
        "DOTNET_BUNDLE_EXTRACT_BASE_DIR": os.path.join(app_dir, "dotnet"),
        "TMPDIR": tmp,
        "TEMP": tmp,
        "TMP": tmp,
    })
    if platform.system().lower() == "linux":
        # the slim docker image has no icu; slskd needs no locale data
        env.setdefault("DOTNET_SYSTEM_GLOBALIZATION_INVARIANT", "1")
    return env


def secret_values(*values: Any) -> List[str]:
    return [str(v) for v in values if v and len(str(v)) >= 4]


def redact(line: str, secrets_: Iterable[str]) -> str:
    for s in secrets_:
        if s and s in line:
            line = line.replace(s, "[hidden]")
    return line
