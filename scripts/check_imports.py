"""every name one of our modules takes from another has to be there.

an import inside a function only fails when it runs, and those sit in a try more
often than not: the place in a film never reached plex, and a pasted public
playlist was "not found", each over a function that didn't exist.

    python scripts/check_imports.py
"""

from __future__ import annotations

import ast
import sys
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OURS = ("core", "api", "database", "services", "scripts", "utils", "config")


def _parse() -> dict[str, ast.Module]:
    files = [p for top in OURS for p in (ROOT / top).rglob("*.py")] + list(ROOT.glob("*.py"))
    return {p.relative_to(ROOT).as_posix(): ast.parse(p.read_text(encoding="utf-8-sig")) for p in files}


def problems(trees: dict[str, ast.Module]) -> list[str]:
    folders = {"/".join(f.split("/")[:n]) for f in trees for n in range(1, f.count("/") + 1)}

    def module(name: str) -> str | None:
        path = name.replace(".", "/")
        return next((f for f in (f"{path}.py", f"{path}/__init__.py") if f in trees), None)

    @lru_cache(maxsize=None)
    def defines(file: str) -> frozenset[str] | None:
        """what a module holds, None when it can't be told from its text"""
        out: set[str] = set()
        for n in ast.walk(trees[file]):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                out.add(n.name)
            elif isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
                out.add(n.id)
            elif isinstance(n, (ast.Import, ast.ImportFrom)):
                out.update((a.asname or a.name).split(".")[0] for a in n.names)
        return None if out & {"*", "__getattr__"} else frozenset(out)

    def there(owner: str, name: str) -> bool:
        path = f"{owner}.{name}"
        if module(path) or path.replace(".", "/") in folders:
            return True
        file = module(owner)
        held = defines(file) if file else frozenset()
        return held is None or name in held

    bad = []
    for file, tree in trees.items():
        package = file[:-3].split("/")[:-1]
        modules: dict[str, set[str]] = {}
        other: set[str] = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.ImportFrom):
                base = package[: len(package) - n.level + 1] if n.level else []
                owner = ".".join([*base, *([n.module] if n.module else [])])
                ours = module(owner) or owner.replace(".", "/") in folders
                if not ours:
                    if owner.split(".")[0] in OURS:
                        bad.append(f"{file}:{n.lineno} {owner} isn't there")
                    other.update(a.asname or a.name for a in n.names)
                    continue
                for a in n.names:
                    if a.name != "*" and not there(owner, a.name):
                        bad.append(f"{file}:{n.lineno} {owner} has no {a.name}")
                    held = defines(module(owner)) if module(owner) else frozenset()
                    if module(f"{owner}.{a.name}") and held is not None and a.name not in held:
                        modules.setdefault(a.asname or a.name, set()).add(f"{owner}.{a.name}")
                    else:
                        other.add(a.asname or a.name)
            elif isinstance(n, ast.Import):
                for a in n.names:
                    if a.asname and module(a.name):
                        modules.setdefault(a.asname, set()).add(a.name)
                    else:
                        other.add((a.asname or a.name).split(".")[0])
            elif isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
                other.add(n.id)
            elif isinstance(n, ast.arg):
                other.add(n.arg)
        for n in ast.walk(tree):
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and not n.attr.startswith("__"):
                name = n.value.id
                if name in modules and name not in other and not any(there(m, n.attr) for m in modules[name]):
                    bad.append(f"{file}:{n.lineno} {name} has no {n.attr}")
    return bad


def main() -> int:
    bad = problems(_parse())
    print("\n".join(bad) or "every import finds what it asks for")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
