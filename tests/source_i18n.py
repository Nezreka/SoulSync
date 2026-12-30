"""Read a template the way the server renders it.

The shell is rendered server-side with t(), so a test that reads webui/index.html
raw sees `{{ t('nav.section.collect') }}` where a user sees "Collect". These
helpers put the English back, from the English catalog, so an assertion keeps
testing the words on screen instead of the machinery that produced them.
"""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CATALOG = ROOT / "webui" / "src" / "i18n" / "locales" / "en"

# {{ t('nav.section.collect') }} and {{ t('a.b', {'x': y}) }}
_CALL = re.compile(r"\{\{\s*t\(\s*'([^']+)'[^}]*?\)\s*\}\}")


def catalog() -> dict:
    """English, merged over every namespace, keyed by its dotted path."""
    tree: dict = {}
    for path in sorted(CATALOG.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        for key, value in data.items():
            if isinstance(value, dict):
                node = tree.setdefault(key, {})
                if isinstance(node, dict):
                    node.update(value)
            else:
                tree[key] = value
    return tree


_tree = None


def lookup(key: str):
    global _tree
    if _tree is None:
        _tree = catalog()
    node = _tree
    for part in key.split("."):
        if not isinstance(node, dict):
            return None
        node = node.get(part)
    return node if isinstance(node, str) else None


def render(text: str) -> str:
    """Replace every `{{ t('key') }}` with its English line; leave the rest alone."""
    return _CALL.sub(lambda m: lookup(m.group(1)) or m.group(0), text)


def read(path) -> str:
    """A template file, rendered to English."""
    return render(Path(path).read_text(encoding="utf-8"))


def norm(text: str) -> str:
    """Collapse whitespace, so an assertion written on one line still matches a
    line the formatter wrapped. The JSX a test cares about is unaffected."""
    return re.sub(r"\s+", " ", text).strip()


# t('settings.page.title', { defaultValue: 'Settings' }), under the names it has
_T_CALL = re.compile(r"(?<![\w.])(?:i18next\.t|i18nT|t)\(\s*'([\w.-]+)'")
# get label() { return 'Sources'; } is label: 'Sources', asked for later
_GETTER = re.compile(r"get ([\w-]+|'[^']+')\(\) \{ return ((?:'(?:[^'\\]|\\.)*')); \}")


def _call_end(text: str, start: int) -> int:
    """past the bracket that closes the one before `start`, strings skipped"""
    depth, i, quote = 1, start, ""
    while i < len(text) and depth:
        c = text[i]
        if quote:
            if c == "\\":
                i += 1
            elif c == quote:
                quote = ""
        elif c in "'\"`":
            quote = c
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        i += 1
    return i


def react(text: str) -> str:
    """A react source with its english back in: label={t('key', …)} reads
    label="Codec", label: t('key', …) reads label: 'Codec' and {t('key')} between
    tags reads Codec, all on one line. a key the english catalog doesn't have
    stays as it is, and the assertion says so."""
    out, at = [], 0
    for match in _T_CALL.finditer(text):
        words = lookup(match.group(1))
        if match.start() < at or words is None:
            continue
        start, end = match.start(), _call_end(text, match.end())
        alone = text[start - 1] == "{" and text[end:].lstrip().startswith("}")
        if alone and text[start - 2] != "$":
            start -= 1
            end = text.index("}", end) + 1
            said = '"' + words.replace('"', "&quot;") + '"' if text[start - 1] == "=" else words
        else:
            said = "'" + words.replace("\\", "\\\\").replace("'", "\\'") + "'"
        out += [text[at:start], said]
        at = end
    flat = norm("".join(out) + text[at:])
    return _GETTER.sub(r"\1: \2", flat).replace(", }", " }").replace(", )", ")")


def read_react(path) -> str:
    return react(Path(path).read_text(encoding="utf-8"))


def read_jsx(path) -> str:
    """A component's source, rendered to English and whitespace-collapsed."""
    return norm(render(Path(path).read_text(encoding="utf-8")))
