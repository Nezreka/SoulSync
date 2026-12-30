#!/usr/bin/env python3
"""Key parity check for the interface catalogs.

Three questions, all of which must answer "yes" before a translation PR is worth
opening:

1. every key the code asks for exists in the source locale (en);
2. every key in `en` exists in every other shipped locale, so no page silently
   falls back to English;
3. no namespace on disk is missing from the source locale (a namespace file in
   `ru/` without `en/` is dead weight).

Exit code 1 on any failure, so CI and `pre-commit` can gate on it.

Usage:
    python scripts/i18n_check.py [--locales DIR] [--src DIR] [--quiet]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_LOCALES = REPO_ROOT / "webui" / "src" / "i18n" / "locales"
DEFAULT_SRC = REPO_ROOT / "webui" / "src"

# t('settings:appearance.language.title') / t("language.title")
_KEY_CALL = re.compile(r"""\b(?:i18nT|t)\(\s*(['"])([A-Za-z0-9_.:\-]+)\1""")
# i18next's plural keys carry a suffix (`…_one`, `…_other`); the call asks for
# `key` with `count` and `defaultValue_one: '…'` beside it, so the catalog key
# the code needs is the suffixed one, not the bare path.
_PLURAL_SUFFIX = re.compile(r"defaultValue(_[a-z]+)\s*:")


def options_at(text: str, start: int) -> str:
    """The `{...}` options object of a call, skipping quotes while bracing.

    Only whitespace and a comma may separate the key from the brace: `t('x')`
    with no options must not pick up the next object literal in the file.
    """
    i = start
    while i < len(text) and text[i] in " \t\r\n,":
        i += 1
    if i >= len(text) or text[i] != "{":
        return ""
    start = i
    i = start
    depth = 0
    quote = None
    j = i
    while j < len(text):
        c = text[j]
        if quote:
            if c == "\\":
                j += 2
                continue
            if c == quote:
                quote = None
        elif c in "'\"`":
            quote = c
        elif c in "{([":
            depth += 1
        elif c in "})]":
            depth -= 1
            if depth == 0:
                return text[i:j + 1]
        j += 1
    return text[i:]


def depth_at(options: str, stop: int) -> int:
    """Brace depth at `stop` inside an options object, ignoring quoted text."""
    depth = 0
    quote = None
    i = 0
    while i < stop:
        c = options[i]
        if quote:
            if c == "\\":
                i += 2
                continue
            if c == quote:
                quote = None
        elif c in "'\"`":
            quote = c
        elif c in "{([":
            depth += 1
        elif c in "})]":
            depth -= 1
        i += 1
    return depth


# Files that actually own an i18n `t`: importing the module or the hook. Without
# this gate, unrelated `t` variables (timers, handlers) would be read as keys.
_I18N_FILE = re.compile(r"from\s+['\"]@/i18n['\"]|useTranslation\s*\(")
# Test files ask for keys too, but a key used only by a test is not a page.
_SKIP_SUFFIXES = (".test.ts", ".test.tsx", ".d.ts")


def _shape(value: str) -> str:
    """Whitespace inside a line collapsed, line breaks kept — a multiline
    default must still agree with the catalog line for line."""
    lines = value.replace("\r\n", "\n").strip().split("\n")
    return "\n".join(" ".join(line.split()) for line in lines)


def flatten(tree: dict, prefix: str = "") -> dict[str, str]:
    out: dict[str, str] = {}
    for key, value in tree.items():
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            out.update(flatten(value, path))
        else:
            out[path] = value
    return out


def load_locale(root: Path, language: str) -> dict[str, dict[str, str]]:
    directory = root / language
    if not directory.is_dir():
        return {}
    return {p.stem: flatten(json.loads(p.read_text(encoding="utf-8"))) for p in sorted(directory.glob("*.json"))}


def merged_locale(root: Path, language: str) -> dict[str, str]:
    """Every file carries its own root, so the merge is prefix-free."""
    out: dict[str, str] = {}
    for entries in load_locale(root, language).values():
        out.update(entries)
    return out


def keys_used_by_code(src: Path, default_namespace: str = "common") -> dict[str, list[str]]:
    used: dict[str, list[str]] = {}
    for path in src.rglob("*"):
        if path.suffix not in (".ts", ".tsx") or path.name.endswith(_SKIP_SUFFIXES):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        if not _I18N_FILE.search(text):
            continue
        where = str(path.relative_to(REPO_ROOT))
        for match in _KEY_CALL.finditer(text):
            raw = match.group(2)
            key = raw.replace(":", ".") if ":" in raw else raw
            if "." not in key:
                continue                      # a bare word is not a dotted catalog path
            options = options_at(text, match.end())
            suffixes = sorted(
                {
                    m.group(1)
                    for m in _PLURAL_SUFFIX.finditer(options)
                    if depth_at(options, m.start()) == 1
                }
            )
            if suffixes:
                for suffix in suffixes:
                    used.setdefault(key + suffix, []).append(where)
            else:
                used.setdefault(key, []).append(where)

    # The shell does not go through the TypeScript helper: the template calls
    # t() while rendering, and the classic scripts call __t() at runtime. A key
    # misspelled in either is a blank label on screen, so they count as code.
    webui = REPO_ROOT / "webui"
    shell: list[tuple[Path, str]] = []
    index = webui / "index.html"
    if index.exists():
        shell.append((index, r"\{\{\s*t\(\s*'([\w.]+)'"))
    for script in sorted((webui / "static").glob("*.js")):
        shell.append((script, r"__t\(\s*'([\w.]+)'"))
    for path, pattern in shell:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        for raw in re.findall(pattern, text):
            used.setdefault(raw.replace(":", "."), []).append(str(path.relative_to(REPO_ROOT)))
    return used


_SHELL_CALL = re.compile(r"__t\(\s*'([\w.]+)'\s*,\s*'((?:[^'\\]|\\.)*)'")
_CALL_START = re.compile(r"""\b(?:i18nT|t)\(\s*(['"])([\w.:\-]+)\1""")
_DEFAULT_STRING = re.compile(r"""defaultValue(_[a-z]+)?:\s*(?:'((?:[^'\\]|\\.)*)'|"((?:[^"\\]|\\.)*)")""", re.S)


def defaults_in_code(src: Path) -> dict[str, str]:
    """Every `t('key', {..., defaultValue: 'English'})` in the sources.

    The options object is matched with its own braces, so a default is paired
    with its own key even in a file that renders a dozen calls side by side.
    Plural calls carry `defaultValue_one` / `defaultValue_other`; each lands
    under the suffixed key i18next will look up.
    """
    found: dict[str, str] = {}
    for path in src.rglob("*"):
        if path.suffix not in (".ts", ".tsx") or path.name.endswith(_SKIP_SUFFIXES):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        for match in _CALL_START.finditer(text):
            key = match.group(2).replace(":", ".")
            options = options_at(text, match.end())
            for default in _DEFAULT_STRING.finditer(options):
                if depth_at(options, default.start()) != 1:
                    continue
                raw = default.group(2) if default.group(2) is not None else default.group(3)
                name = key + (default.group(1) or "")
                found.setdefault(
                    name,
                    raw.replace("\\'", "'")
                    .replace('\\"', '"')
                    .replace("\\n", "\n")
                    .replace("\\\\", "\\"),
                )

    # The classic scripts carry the English as the second positional argument:
    # __t('shell.common.done', 'Done'). Same rule — the catalog has to agree.
    for script in sorted((REPO_ROOT / "webui" / "static").glob("*.js")):
        try:
            text = script.read_text(encoding="utf-8")
        except OSError:
            continue
        for key, raw in _SHELL_CALL.findall(text):
            found.setdefault(key, raw.replace("\\'", "'"))
    return found


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--locales", type=Path, default=DEFAULT_LOCALES)
    parser.add_argument("--src", type=Path, default=DEFAULT_SRC)
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()

    if not args.locales.is_dir():
        print(f"no locales at {args.locales}", file=sys.stderr)
        return 2

    languages = sorted(p.name for p in args.locales.iterdir() if p.is_dir())
    if "en" not in languages:
        print("source locale 'en' is missing", file=sys.stderr)
        return 2

    per_file = {lang: load_locale(args.locales, lang) for lang in languages}
    source = merged_locale(args.locales, "en")

    problems: list[str] = []

    # 1. keys the code asks for, missing from the source locale
    used = keys_used_by_code(args.src)
    for key in sorted(used):
        if key not in source:
            where = sorted(set(used[key]))[:2]
            problems.append(f"missing in en: {key}  (used in {', '.join(where)})")

    # 2. keys in en, missing from another locale
    for lang in languages:
        if lang == "en":
            continue
        other = merged_locale(args.locales, lang)
        for key in source:
            if key not in other:
                problems.append(f"missing in {lang}: {key}")

    # 3. namespaces that exist in a translation but not in the source
    for lang in languages:
        extra = set(per_file[lang]) - set(per_file["en"])
        for namespace in sorted(extra):
            problems.append(f"namespace '{namespace}' exists in {lang} but not in en")

    # 4. `defaultValue` is a second copy of the English. The catalog is what
    #    ships and what i18next falls back to, so the two drifting apart means
    #    the button and the catalog disagree (it happened: "Install model" in the
    #    code, "Download model" in en).
    for key, text in sorted(defaults_in_code(args.src).items()):
        expected = _shape(text)
        actual = _shape(str(source.get(key, "")))
        if key in source and actual != expected:
            problems.append(f"en differs from defaultValue: {key}\n      code: {expected}\n      en:   {actual}")

    # 5. i18next reads {{name}}; a single-brace {name} is printed literally
    single = re.compile(r"(?<!\{)\{\s*[A-Za-z_]\w*\s*\}(?!\})")
    for key, text in sorted(source.items()):
        if single.search(text):
            problems.append(f"single-brace placeholder (i18next needs {{{{ }}}}): {key} = {text}")

    total_source = len(source)
    if not args.quiet:
        print(f"languages: {', '.join(languages)}")
        print(f"namespaces: {', '.join(sorted(per_file['en']))}")
        print(f"source keys: {total_source} | referenced by code: {len(used)}")

    if problems:
        print(f"\n{len(problems)} problem(s):")
        for line in problems[:60]:
            print("  " + line)
        if len(problems) > 60:
            print(f"  … and {len(problems) - 60} more")
        return 1

    if not args.quiet:
        print("catalogs are in parity")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())