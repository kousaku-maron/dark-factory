"""Tests that no annotation in the Python of a bot stops Python 3.9, the `python3` of some macOS developer tools.

Python 3.9 cannot evaluate a union written as `A | B`. `from __future__ import annotations` keeps it from evaluating the
annotations. This reads the code and does not run it, because a newer Python loads such a file without an error.

It does not see a union outside an annotation, such as `Answer = Look | Compare`, which that import does not help.
"""
# test-reads-only: orca/automations/<bot>/scripts/ orca/automations/<bot>/settings.py orca/lib/
import ast
import os
import unittest

ORCA = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))


def shipped_files():
    """The Python files that a bot runs: all in orca/ but the tests."""
    for folder, folders, names in os.walk(ORCA):
        folders[:] = sorted(set(folders) - {"tests", "__pycache__"})
        for name in sorted(names):
            if name.endswith(".py"):
                yield os.path.join(folder, name)


def evaluated_unions(source):
    """The lines of the annotations with `|` in a file that lacks the import."""
    tree = ast.parse(source)
    if any(isinstance(node, ast.ImportFrom) and node.module == "__future__"
           and "annotations" in [alias.name for alias in node.names] for node in tree.body):
        return []
    annotations = [getattr(node, field, None) for node in ast.walk(tree) for field in ("annotation", "returns")]
    return sorted({part.lineno for annotation in annotations if annotation is not None
                   for part in ast.walk(annotation) if isinstance(part, ast.BinOp) and isinstance(part.op, ast.BitOr)})


class Python39(unittest.TestCase):
    def test_no_bot_has_a_union_that_python_3_9_evaluates(self):
        files = list(shipped_files())
        self.assertIn(os.path.join(ORCA, "automations", "crazy-diamond", "scripts", "precheck.py"), files)
        found = []
        for path in files:
            with open(path, encoding="utf-8") as f:
                found += [f"{os.path.relpath(path, ORCA)}:{line}" for line in evaluated_unions(f.read())]
        self.assertEqual(found, [], "Python 3.9 cannot load these files. Put `from __future__ import annotations` below "
                                    "the docstring of each.")

    def test_it_finds_a_union_in_every_kind_of_annotation(self):
        for source in ("class A:\n    b: int | None = None\n", "def f(\n        a: list[int | str]): pass\n",
                       "def f(a,\n      *, b: int | None = None): pass\n", "async def f(\n) -> int | None: pass\n"):
            with self.subTest(source):
                self.assertEqual(evaluated_unions(source), [2])
                self.assertEqual(evaluated_unions("from __future__ import annotations\n" + source), [])

    def test_it_passes_what_python_3_9_can_evaluate(self):
        for source in ("from typing import Optional\na: Optional[int] = None\n", "a: 'int | None' = None\n", "a = 1 | 2\n"):
            with self.subTest(source):
                self.assertEqual(evaluated_unions(source), [])


if __name__ == "__main__":
    unittest.main()
