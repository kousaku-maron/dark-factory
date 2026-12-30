"""Checks what turns.decide was asked and answered while the tests ran, and keeps it as one file.

    python3 decision_pairs.py <folder>

Merges what recorder/sitecustomize.py left in the folder into <folder>/decisions.jsonl, one {"facts", "answer"} per line,
each pair once. Exits 1 when there is none, when a pair has another shape than turns.Facts and turns.Answer, or when
decide, asked again in this process, answers differently or opens a file, starts a process, or the like. Python does not
report that something reads the clock or the environment. impurities() finds that in the source.
"""
import ast
import collections
import json
import os
import sys
import types
import typing

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "scripts")
LIB = os.path.normpath(os.path.join(SCRIPTS, "..", "..", "..", "lib"))
sys.path[:0] = [SCRIPTS, LIB]
import turns  # noqa: E402

# What the module of decide, and each module of this repository that it imports, may use of others.
PURE_MODULES = {
    "__future__": {"annotations"},
    "datetime": {"datetime", "datetime.fromisoformat", "timedelta"},
    "typing": {"Literal", "TypedDict", "Union"},
    "pr_stack": {"below", "WAIT_LIMIT"},
}
PURE_BUILTINS = {"bool", "dict", "frozenset", "int", "len", "list", "max", "min", "next", "set", "sorted", "str", "sum"}
# Methods of a datetime that read the clock or the time zone of the machine.
IMPURE_METHODS = {"now", "utcnow", "today", "fromtimestamp", "timestamp", "astimezone"}


def shape_problems(shape, value, where="$"):
    """What is wrong with a JSON value that should have this type, as a list of texts."""
    if shape is None or shape is type(None):
        return [] if value is None else [f"{where}: {value!r} is not null"]
    if typing.is_typeddict(shape):
        fields = typing.get_type_hints(shape)
        if not isinstance(value, dict) or set(value) != set(fields):
            return [f"{where}: {value!r} does not have exactly the keys {', '.join(fields)}"]
        return [p for name in fields for p in shape_problems(fields[name], value[name], f"{where}.{name}")]
    kind, args = typing.get_origin(shape), typing.get_args(shape)
    if kind in (typing.Union, types.UnionType):
        tried = [shape_problems(one, value, where) for one in args]
        return [] if [] in tried else [f"{where}: fits none of {len(args)} shapes: {'; '.join(sum(tried, []))}"]
    if kind is typing.Literal:
        return [] if value in args else [f"{where}: {value!r} is none of {args}"]
    if kind is list and isinstance(value, list):
        return [p for i, one in enumerate(value) for p in shape_problems(args[0], one, f"{where}[{i}]")]
    if kind is dict and isinstance(value, dict):
        return [p for key, one in value.items() for p in
                shape_problems(args[0], key, f"{where} key") + shape_problems(args[1], one, f"{where}[{key!r}]")]
    return [] if type(value) is shape else [f"{where}: {value!r} is no {shape}"]


def impurities(source):
    """What the source of a module uses beyond PURE_MODULES and PURE_BUILTINS, as a list of texts."""
    tree, found = ast.parse(source), []
    modules, bound, inner = {}, set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update({a.asname or a.name.split(".")[0]: a.name for a in node.names})
        elif isinstance(node, ast.ImportFrom):
            bound.update(a.asname or a.name for a in node.names)
            found += [f"line {node.lineno}: from {node.module} import {a.name}" for a in node.names
                      if a.name not in PURE_MODULES.get(node.module, ())]
        elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            bound.add(node.name)
        elif isinstance(node, ast.arg):
            bound.add(node.arg)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            bound.add(node.id)
    found += [f"import {name}" for name in modules.values() if name not in PURE_MODULES]
    for node in ast.walk(tree):
        if isinstance(node, (ast.Global, ast.Nonlocal)):
            found.append(f"line {node.lineno}: a variable that outlives the call")
        elif isinstance(node, ast.Attribute) and node not in inner:
            names, at = [], node
            while isinstance(at, ast.Attribute):
                inner.add(at)
                names.insert(0, at.attr)
                at = at.value
            if isinstance(at, ast.Name) and at.id in modules:
                inner.add(at)
                if ".".join(names) not in PURE_MODULES.get(modules[at.id], ()):
                    found.append(f"line {node.lineno}: {modules[at.id]}.{'.'.join(names)}")
            found += [f"line {node.lineno}: {name}" for name in names if name.startswith("__")]
        elif isinstance(node, ast.Name) and node not in inner and node.id not in bound:
            if node.id in modules or node.id not in PURE_BUILTINS:
                found.append(f"line {node.lineno}: {node.id}")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in IMPURE_METHODS:
            found.append(f"line {node.lineno}: .{node.func.attr}()")
    return found


def sealed(function):
    """The function, for which every event that Python audits (a file, a process, a socket, an import) is an error."""
    state = types.SimpleNamespace(closed=False)

    def hook(event, _args):
        if state.closed:
            state.closed = False
            raise RuntimeError(f"it touches the outside: {event}")
    sys.addaudithook(hook)

    def call(*args):
        state.closed = True
        try:
            return function(*args)
        finally:
            state.closed = False
    return call


def main(folder):
    lines, parts = set(), [os.path.join(folder, name) for name in os.listdir(folder) if name.endswith(".part")]
    for path in parts:
        with open(path, encoding="utf-8") as f:
            lines.update(f)
    decide, problems, counts = sealed(turns.decide), [], collections.Counter()
    for line in sorted(lines):
        pair = json.loads(line)
        facts, answer = pair["facts"], pair["answer"]
        counts[answer["do"]] += 1
        problems += shape_problems(turns.Facts, facts, "facts") + shape_problems(turns.Answer, answer, "answer")
        again = decide(facts)
        if json.dumps(again) != json.dumps(answer) or facts != json.loads(line)["facts"]:
            problems.append(f"another answer to the same facts: {again}, not {answer}")
    with open(os.path.join(folder, "decisions.jsonl"), "w", encoding="utf-8") as f:
        f.writelines(sorted(lines))
    for path in parts:
        os.remove(path)
    print(*problems[:20], sep="\n", end="\n" if problems else "")
    print(f"{len(lines)} decisions ({', '.join(f'{n} {do}' for do, n in sorted(counts.items()))}): "
          f"{len(problems) or 'no'} problems")
    return 1 if problems or not lines else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
