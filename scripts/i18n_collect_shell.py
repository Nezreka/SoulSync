"""Build the shell catalog from the __t() calls the legacy scripts make.

    python3 scripts/i18n_collect_shell.py            # report only
    python3 scripts/i18n_collect_shell.py --write    # write en, keep ru

The Russian side is kept: a key that already has a Russian line stays as it is,
and a new key is reported so it can be translated instead of being invented.
"""
import json
import pathlib
import re
import sys

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
FILES = [REPO_ROOT / "webui" / "static" / "init.js", REPO_ROOT / "webui" / "static" / "folder-check.js"]
LOCALES = REPO_ROOT / "webui" / "src" / "i18n" / "locales"

# __t('key', 'fallback') and __t("key", "fallback"), the fallback may hold \'
CALL = re.compile(r"__t\(\s*'([a-z][a-z0-9.]*)'\s*,\s*'((?:[^'\\]|\\.)*)'")


def put(tree: dict, key: str, value: str) -> None:
    parts = key.split(".")
    node = tree
    for part in parts[:-1]:
        node = node.setdefault(part, {})
    node[parts[-1]] = value


def get(tree: dict, key: str):
    node = tree
    for part in key.split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


def walk(node: dict, prefix: str = ""):
    for key, value in node.items():
        if isinstance(value, dict):
            yield from walk(value, f"{prefix}{key}.")
        else:
            yield f"{prefix}{key}", value


def main() -> int:
    found: dict[str, str] = {}
    for path in FILES:
        for key, fallback in CALL.findall(path.read_text(encoding="utf-8")):
            found.setdefault(key, fallback.replace("\\'", "'"))

    en_path = LOCALES / "en" / "shell.json"
    ru_path = LOCALES / "ru" / "shell.json"
    en = json.load(open(en_path, encoding="utf-8")) if en_path.exists() else {"shell": {}}
    ru = json.load(open(ru_path, encoding="utf-8")) if ru_path.exists() else {"shell": {}}

    # English follows the code exactly: it is the fallback the script already carries
    en = {"shell": {}}
    for key, text in found.items():
        put(en, key, text)

    missing = []
    for key, text in found.items():
        if get(ru, key) is None:
            missing.append((key, text))
    # a key the scripts no longer call is dropped, so the catalog matches the DOM
    keep = set(found)
    ru_new = {"shell": {}}
    for key, value in walk(ru.get("shell", {})):
        if f"shell.{key}" in keep:
            put(ru_new, f"shell.{key}", value)

    if "--write" in sys.argv:
        en_path.write_text(json.dumps(en, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        ru_path.write_text(json.dumps(ru_new, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    print(f"вызовов __t: {len(found)}; в ru есть {len(found) - len(missing)}; без перевода {len(missing)}")
    for key, text in missing:
        print(f"  {key}  =  {text[:70]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())