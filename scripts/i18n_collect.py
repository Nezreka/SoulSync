"""Collect the i18n keys a tab's code asks for, with their English default.

Scans `t('settings.<domain>.…', { defaultValue: '…' })` calls, skipping quoted
text while matching brackets so a `)` inside a sentence cannot cut the object.

    python3 scripts/i18n_collect.py settings.quality   # settings.<domain> file
    python3 scripts/i18n_collect.py ui                 # en/ui.json
    python3 scripts/i18n_collect.py dashboard          # en/dashboard.json
"""
import json
import pathlib
import re
import sys

# `t(` inside components, `i18nT(` outside them (module-level maps, helpers).
# A leading word boundary keeps `format(` and friends out of the match.
CALL = re.compile(r"\b(?:i18nT|t)\(\s*['\"]([a-z][A-Za-z0-9_-]*(?:\.[A-Za-z0-9_]+)+)['\"]\s*,")
DV = re.compile(
    r"""defaultValue(?P<suffix>_[a-z]+)?:\s*(?:'((?:[^'\\]|\\.)*)'|"((?:[^"\\]|\\.)*)")""", re.S
)


def object_at(text: str, start: int) -> str:
    """The `{...}` that follows a call, ignoring brackets inside strings."""
    i = text.index("{", start)
    depth = 0
    buf = []
    quote = None
    while i < len(text):
        c = text[i]
        if quote:
            buf.append(c)
            if c == "\\":
                buf.append(text[i + 1])
                i += 2
                continue
            if c == quote:
                quote = None
        elif c in "'\"`":
            quote = c
            buf.append(c)
        elif c in "{([":
            depth += 1
            buf.append(c)
        elif c in "}])":
            depth -= 1
            if depth == 0:
                return "".join(buf)
            buf.append(c)
        else:
            buf.append(c)
        i += 1
    return "".join(buf)


def unescape(value: str) -> str:
    return value.replace("\\'", "'").replace('\\"', '"').replace("\\n", "\n").replace("\\\\", "\\")


def depth_at(obj: str, stop: int) -> int:
    """Brace depth at `stop` inside an options object, ignoring quoted text."""
    depth = 0
    quote = None
    i = 0
    while i < stop:
        c = obj[i]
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


def own_defaults(obj: str) -> list[re.Match]:
    """`defaultValue` entries of this call itself — not of a `t()` nested in it."""
    return [m for m in DV.finditer(obj) if depth_at(obj, m.start()) == 1]


def target(domain: str) -> tuple[list[str], str, pathlib.Path]:
    """`(root path in the JSON tree, key prefix, output file)` for a domain.

    `settings.quality` lives in `settings.quality.json` under `settings.quality`,
    `ui` in `ui.json` under `ui`, and any other name — `dashboard` — is a
    namespace of its own: `dashboard.json` under `dashboard`.
    """
    if domain == "ui":
        return ["ui"], "ui", pathlib.Path("src/i18n/locales/en/ui.json")
    if domain.startswith("settings."):
        leaf = domain.split(".", 1)[1]
        return ["settings", leaf], domain, pathlib.Path(f"src/i18n/locales/en/settings.{leaf}.json")
    return [domain], domain, pathlib.Path(f"src/i18n/locales/en/{domain}.json")


def main(domain: str) -> int:
    """`settings.quality` collects that domain; `ui` the shared parts; any other
    name is a namespace of its own."""
    found: dict[str, set[str]] = {}
    missing: list[str] = []
    root_path, prefix, out = target(domain)
    for path in pathlib.Path("src").rglob("*"):
        if path.suffix not in (".ts", ".tsx") or ".test." in path.name:
            continue
        text = path.read_text(encoding="utf-8")
        for match in CALL.finditer(text):
            key = match.group(1)
            if not key.startswith(prefix + "."):
                continue
            obj = object_at(text, match.start())
            defaults = own_defaults(obj)
            if not defaults:
                missing.append(f"{path}:{key}")
                continue
            for one in defaults:
                suffix = one.group("suffix") or ""
                value = one.group(2) if one.group(2) is not None else one.group(3)
                found.setdefault(key + suffix, set()).add(unescape(value))

    clashes = {k: v for k, v in found.items() if len(v) > 1}
    if clashes:
        print("two texts for one key:", list(clashes.items())[:3], file=sys.stderr)
        return 2
    tree: dict = {}
    node0 = tree
    for part in root_path:
        node0 = node0.setdefault(part, {})
    for key, values in found.items():
        node = node0
        parts = key[len(prefix) + 1:].split(".")
        for part in parts[:-1]:
            # a word and its children can share a segment ("...sources.group" and
            # "...sources.group.streaming"); the word moves aside, nothing is lost
            if isinstance(node.get(part), str):
                node[part] = {"_": node[part]}
            node = node.setdefault(part, {})
        if isinstance(node.get(parts[-1]), dict):
            node[parts[-1]]["_"] = next(iter(values))
        else:
            node[parts[-1]] = next(iter(values))

    existing: dict = {}
    if out.exists():
        existing = json.load(open(out, encoding="utf-8"))

    # Keys a card map supplies at render time (dynamic keys) have no literal
    # call site, so they are kept from the file instead of being dropped.
    def merge(dst: dict, src: dict) -> dict:
        for key, value in src.items():
            if isinstance(value, dict) and isinstance(dst.get(key), dict):
                merge(dst[key], value)
            elif key not in dst:
                dst[key] = value
        return dst

    target_existing = existing
    for part in root_path:
        target_existing = target_existing.get(part, {}) if isinstance(target_existing, dict) else {}
    merge(node0, target_existing if isinstance(target_existing, dict) else {})

    json.dump(tree, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=2, sort_keys=True)
    open(out, "a", encoding="utf-8").write("\n")
    print(f"{domain}: {len(found)} keys -> {out}")
    if missing:
        print("no defaultValue:", missing)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
