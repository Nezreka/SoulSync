"""checks for the security settings the auth upgrades added, before a
settings save writes them. a bad value is refused with plain words, never
stored and then guessed at."""

from __future__ import annotations

from typing import Any, Mapping, Optional

_BOOLS = ("auth_proxy_auto_create", "oidc_public_client", "oidc_admin_groups_enabled",
          "oidc_logout_at_provider", "profile_api_keys")
_TEXTS = ("auth_proxy_groups_header", "auth_proxy_admin_groups", "oidc_admin_groups")


def check_auth_settings(sec: Mapping[str, Any]) -> Optional[str]:
    """None when every new auth key in ``sec`` is fine, else why not"""
    from core.security import proxy_signin, session_lifetime, step_up
    for key in _BOOLS:
        if key in sec and not isinstance(sec[key], bool):
            return f"{key} is on or off"
    for key in _TEXTS:
        if key in sec and not isinstance(sec[key], str):
            return f"{key} is text"
    if "auth_proxy_groups_header" in sec and any(c in sec["auth_proxy_groups_header"] for c in " :\r\n"):
        return "The groups header is a header name, like Remote-Groups."
    url = sec.get("auth_proxy_logout_url")
    if url not in (None, "") and proxy_signin.logout_url(lambda k, d=None: url) is None:
        return "The sign-out address has to start with http://, https:// or /."
    if "step_up_minutes" in sec:
        raw = sec["step_up_minutes"]
        if isinstance(raw, bool) or not isinstance(raw, int) \
                or not step_up.MIN_MINUTES <= raw <= step_up.MAX_MINUTES:
            return f"Confirm-it's-you lasts {step_up.MIN_MINUTES} to {step_up.MAX_MINUTES} minutes."
    if "session_days" in sec:
        err = session_lifetime.check_setting(sec["session_days"])
        if err:
            return err
    if "auth_proxy_group_templates" in sec:
        rows = sec["auth_proxy_group_templates"]
        if not isinstance(rows, list) or len(rows) > 50:
            return "Group templates are a list of groups and templates."
        for row in rows:
            if not isinstance(row, dict) or not str(row.get("group") or "").strip():
                return "Every group template needs a group."
            tid = row.get("template_id")
            if isinstance(tid, bool) or not isinstance(tid, int):
                return "Every group template needs a template."
    return None


__all__ = ["check_auth_settings"]
