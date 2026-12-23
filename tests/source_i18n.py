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


def read_jsx(path) -> str:
    """A component's source, rendered to English and whitespace-collapsed."""
    return norm(render(Path(path).read_text(encoding="utf-8")))
