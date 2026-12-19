"""Collect the i18n keys a tab's code asks for, with their English default.

Scans `t('settings.<domain>.…', { defaultValue: '…' })` calls, skipping quoted
text while matching brackets so a `)` inside a sentence cannot cut the object.
"""
import json
import pathlib
import re
import sys

# `t(` inside components, `i18nT(` outside them (module-level maps, helpers).
CALL = re.compile(r"(?:i18nT|t)\(\s*'((?:settings\.[a-z]+|ui)\.[^']*)'\s*,")
DV = re.compile(
    r"""defaultValue:\s*(?:'((?:[^'\\]|\\.)*)'|"((?:[^"\\]|\\.)*)")""", re.S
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
        elif c in "{[(":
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


def main(domain: str) -> int:
    """`settings.quality` collects that domain; `ui` collects the shared parts."""
    found: dict[str, set[str]] = {}
    missing: list[str] = []
    prefix = domain if domain == "ui" else f"settings.{domain}"
    for path in pathlib.Path("src").rglob("*"):
        if path.suffix not in (".ts", ".tsx") or ".test." in path.name:
            continue
        text = path.read_text(encoding="utf-8")
        for match in CALL.finditer(text):
            key = match.group(1)
            if not key.startswith(prefix + "."):
                continue
            obj = object_at(text, match.start())
            default = DV.search(obj)
            if not default:
                missing.append(f"{path}:{key}")
                continue
            found.setdefault(key, set()).add(unescape(default.group(1) if default.group(1) is not None else default.group(2)))

    clashes = {k: v for k, v in found.items() if len(v) > 1}
    if clashes:
        print("two texts for one key:", list(clashes.items())[:3], file=sys.stderr)
        return 2
    root = "ui" if domain == "ui" else "settings"
    tree: dict = {root: {} if domain == "ui" else {domain: {}}}
    for key, values in found.items():
        node = tree["ui"] if domain == "ui" else tree["settings"][domain]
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

    out = pathlib.Path(f"src/i18n/locales/en/{domain}.json" if domain == "ui" else f"src/i18n/locales/en/settings.{domain}.json")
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

    if domain == "ui":
        merge(tree["ui"], existing.get("ui", {}))
    else:
        merge(tree["settings"][domain], existing.get("settings", {}).get(domain, {}))

    json.dump(tree, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=2, sort_keys=True)
    open(out, "a", encoding="utf-8").write("\n")
    print(f"{domain}: {len(found)} keys -> {out}")
    if missing:
        print("no defaultValue:", missing)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))