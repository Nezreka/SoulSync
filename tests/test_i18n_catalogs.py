"""The catalogs are a contract: a page that asks for a key must find it.

Two layers of protection. The parity script is the mechanical gate a CI job and a
pre-commit hook run; these tests are the same gate inside pytest, plus the
resolution rules from docs/adr/0007 that a script cannot see.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
CHECK_SCRIPT = REPO_ROOT / "scripts" / "i18n_check.py"

from core import i18n  # noqa: E402  (after REPO_ROOT so the import is explained)


def test_catalogs_are_in_parity():
    result = subprocess.run(
        [sys.executable, str(CHECK_SCRIPT), "--quiet"],
        capture_output=True, text=True, cwd=str(REPO_ROOT),
    )
    assert result.returncode == 0, (result.stdout + result.stderr).strip()


def test_every_namespace_has_a_source_locale_file():
    namespaces = i18n.namespaces()
    assert namespaces, "the source locale ships no namespaces"
    for ns in namespaces:
        assert (i18n.BUILTIN_ROOT / "en" / f"{ns}.json").is_file()


def test_missing_key_falls_back_to_english():
    # `nav` exists in both locales; `en` is the fallback for a language that has none.
    assert i18n.translate("ru", "nav.library.title") == "Библиотека"
    assert i18n.translate("de", "nav.library.title") == "Library"


def test_unknown_key_returns_the_key_path_not_a_crash():
    assert i18n.translate("ru", "nav.does.not.exist") == "nav.does.not.exist"


def test_instance_pack_overrides_builtin(tmp_path):
    pack = tmp_path / "i18n" / "ru"
    pack.mkdir(parents=True)
    (pack / "nav.json").write_text(
        json.dumps({"nav": {"library": {"title": "Моя библиотека"}}}, ensure_ascii=False), encoding="utf-8"
    )
    i18n.invalidate()
    assert i18n.translate("ru", "nav.library.title", config_dir=tmp_path) == "Моя библиотека"

    # The rest of the same file still comes from the built-in catalog.
    assert i18n.translate("ru", "nav.settings.title", config_dir=tmp_path) == "Настройки"
    i18n.invalidate()


def test_personal_pack_beats_instance_pack(tmp_path):
    instance = tmp_path / "i18n" / "ru"
    instance.mkdir(parents=True)
    (instance / "nav.json").write_text(json.dumps({"nav": {"library": {"title": "Инстанс"}}}, ensure_ascii=False), encoding="utf-8")

    personal = tmp_path / "i18n" / "profiles" / "7" / "ru"
    personal.mkdir(parents=True)
    (personal / "nav.json").write_text(json.dumps({"nav": {"library": {"title": "Личный"}}}, ensure_ascii=False), encoding="utf-8")

    i18n.invalidate()
    assert i18n.translate("ru", "nav.library.title", profile_id=7, config_dir=tmp_path) == "Личный"
    # A different profile does not see it.
    assert i18n.translate("ru", "nav.library.title", profile_id=8, config_dir=tmp_path) == "Инстанс"
    i18n.invalidate()


@pytest.mark.parametrize("requested,expected", [
    ("ru", "ru"), ("RU", "ru"), ("ru-RU", "ru"), ("ru_RU", "ru"),
    ("de", "en"), ("", "en"), (None, "en"), ("xx-YY", "en"),
])
def test_requested_language_is_normalised(requested, expected):
    assert i18n.resolve_language(requested) == expected