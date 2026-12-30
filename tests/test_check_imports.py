"""scripts/check_imports.py runs beside ruff on every push. here: that it sees what it should"""

import ast

from scripts.check_imports import problems


def _look(**files):
    return problems({name.replace("__", "/") + ".py": ast.parse(text) for name, text in files.items()})


def test_a_name_that_is_not_there_is_named():
    assert _look(core__a="def one(): pass", core__b="def go():\n    from core.a import two\n") == [
        "core/b.py:2 core.a has no two"]
    assert _look(core__b="def go():\n    from core.gone import x\n") == ["core/b.py:2 core.gone isn't there"]
    assert _look(core__a="one = 1", core__b="from core import a as A\nA.one\nA.two\n") == ["core/b.py:3 A has no two"]


def test_what_is_there_in_any_shape_is_fine():
    assert _look(core__a="from x import one\nclass Two: pass\nthree, four = 1, 2\nif one:\n    five = 1\n",
                 core__b="from core.a import one, Two, three, four, five\nfrom .a import Two as T\nfrom . import a\na.five\n") == []
    # a module that makes its names up as it goes can't be judged
    assert _look(core__a="def __getattr__(name): return 1", core__b="from core.a import anything\n") == []


def test_a_name_used_for_something_else_too_is_left_alone():
    assert _look(core__a="one = 1", core__b="from core import a\ndef go(a):\n    return a.two\n") == []
