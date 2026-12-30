"""Tests that no union in the Python of a bot stops Python 3.9, the `python3` of some macOS developer tools.

Python 3.9 cannot evaluate a union written as `A | B`. `from __future__ import annotations` keeps it from evaluating the
annotations. That import does not help a union anywhere else, such as `Answer = Look | Compare`, which has to be
`Union[Look, Compare]`. This reads the code and does not run it, because a newer Python loads such a file without an
error.

Outside an annotation, `|` also joins sets and flags. There it is a union when one side is None, a built-in type, a
class of the same file, or a name written like a class, such as `Look` or `model.Look`.
"""
# test-reads-only: orca/automations/<bot>/scripts/ orca/automations/<bot>/settings.py orca/lib/
import ast
import builtins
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


def annotations_in(tree):
    found = [getattr(node, field, None) for node in ast.walk(tree) for field in ("annotation", "returns")]
    return [annotation for annotation in found if annotation is not None]


def unions_in(tree):
    return [part for part in ast.walk(tree) if isinstance(part, ast.BinOp) and isinstance(part.op, ast.BitOr)]


def evaluated_unions(source):
    """The lines of the annotations with `|` in a file that lacks the import."""
    tree = ast.parse(source)
    if any(isinstance(node, ast.ImportFrom) and node.module == "__future__"
           and "annotations" in [alias.name for alias in node.names] for node in tree.body):
        return []
    return sorted({union.lineno for annotation in annotations_in(tree) for union in unions_in(annotation)})


def names_a_class(node, classes):
    """Whether one side of `|` is a class or None, as far as the code says. classes: those that the file defines."""
    if isinstance(node, ast.Subscript):  # list[int]
        node = node.value
    if isinstance(node, ast.Constant):
        return node.value is None
    if isinstance(node, ast.Name) and (node.id in classes or isinstance(getattr(builtins, node.id, None), type)):
        return True
    name = node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else ""
    return name.lstrip("_")[:1].isupper() and not name.isupper()


def unions_outside_annotations(source):
    """The lines with a union of classes that is no annotation."""
    tree = ast.parse(source)
    classes = {node.name for node in ast.walk(tree) if isinstance(node, ast.ClassDef)}
    in_annotations = {union for annotation in annotations_in(tree) for union in unions_in(annotation)}
    return sorted({union.lineno for union in unions_in(tree) if union not in in_annotations
                   and (names_a_class(union.left, classes) or names_a_class(union.right, classes))})


class Python39(unittest.TestCase):
    def found_in_the_bots(self, find):
        files = list(shipped_files())
        self.assertIn(os.path.join(ORCA, "automations", "crazy-diamond", "scripts", "precheck.py"), files)
        found = []
        for path in files:
            with open(path, encoding="utf-8") as f:
                found += [f"{os.path.relpath(path, ORCA)}:{line}" for line in find(f.read())]
        return found

    def test_no_bot_has_an_annotation_that_python_3_9_cannot_evaluate(self):
        self.assertEqual(self.found_in_the_bots(evaluated_unions), [],
                         "Python 3.9 cannot load these files. Put `from __future__ import annotations` below the "
                         "docstring of each.")

    def test_no_bot_has_a_union_outside_an_annotation(self):
        self.assertEqual(self.found_in_the_bots(unions_outside_annotations), [],
                         "Python 3.9 cannot evaluate these lines, and `from __future__ import annotations` does not "
                         "help. Write `Union[A, B]` from typing, or `(A, B)` in isinstance.")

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

    def test_it_finds_a_union_outside_an_annotation(self):
        for line in ("Answer = Look | Compare | Finish", "Answer = model.Look | None",
                     "Answer: object = _Look | _Compare", "Answer = LOOK | COMPARE",
                     "Answers = dict[str, int | str]", "Answer = list[int] | None", "def f(a=int | None): pass", "isinstance(1, int | str)"):
            source = f"from __future__ import annotations\nclass LOOK: pass\n{line}\n"
            with self.subTest(line):
                self.assertEqual(unions_outside_annotations(source), [3])

    def test_it_passes_a_bar_that_is_no_union(self):
        for source in ("a = 1 | 2\n", "a = b | {1}\n", "a = set(b) | c.d\n", "a = os.O_RDWR | os.O_CREAT\n",
                       "a = re.M | re.DOTALL\n", "a = FLAGS[0] | MORE\n", "a: int | None = None\n",
                       "def f(a: A | B) -> A | None: pass\n", "a = Union[A, B]\n", "a = 'A | B'\n"):
            with self.subTest(source):
                self.assertEqual(unions_outside_annotations(source), [])


if __name__ == "__main__":
    unittest.main()
