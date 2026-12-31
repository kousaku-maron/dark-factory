"""AGENTS.md rule 19 for dev/check-repo.sh: one file writes what an Automation saves.

    python3 dev/lib/check-state-writers.py <file>...

WRITERS names that file for each Automation the rule covers, and SHARED what those files are built on. To cover another
Automation, move its writes into one file and add the path as a line. The check fails on anything in the Automation's other files that changes a file, state or not:

- Python: open() with a mode that writes or that is no literal, open passed on under another name, what os, shutil, and
  tempfile have for changing files, the methods of pathlib that do, and a private name of the writer or SHARED itself,
  which would go around the lock.
- Shell scripts: a redirection to a file, and commands such as rm, mv, and tee.

It skips tests/, install.sh (it writes links and the config, no state), and Markdown.

It misses, because it reads names and runs nothing:
- a write by another program: subprocess.run(["mv", ...]), or a shell script that runs python3 -c.
- a write by orca/lib/ or another module on a path it is given, such as sqlite3 or logging.FileHandler.
- a name found at run time: getattr(os, "replace"), eval, exec, and importlib.
- Path.open() with a mode from a variable. Other things have an open() too.
- a second method for the same file inside the writer itself.
- a state file given to a function of the writer that needs no lock, such as crazy-diamond's write_text().

Prints one problem per line and exits 0; check-repo.sh counts the lines.
"""
import ast
import os
import re
import sys

WRITERS = (
    "orca/automations/aerosmith/scripts/state_writer.py",
    "orca/automations/crazy-diamond/scripts/state_writer.py",
    "orca/automations/harvest/scripts/state_writer.py",
    "orca/automations/hierophant-green/scripts/state_writer.py",
    "orca/automations/moody-blues/scripts/state_writer.py",
    "orca/automations/sticky-fingers/scripts/state_writer.py",
)
SHARED = "orca/lib/locked_files.py"
SHARED_NAME = os.path.basename(SHARED)[:-3]

RULE = "(AGENTS.md rule 19)"
OS_CHANGES = {
    "open", "fdopen", "replace", "rename", "renames", "remove", "unlink", "link", "symlink", "truncate", "ftruncate",
    "mkdir", "makedirs", "rmdir", "removedirs", "mkfifo", "mknod", "write", "writev", "pwrite", "sendfile",
    "copy_file_range"}
SHUTIL_READS = {"which", "disk_usage", "get_terminal_size", "Error", "SameFileError"}
PATH_CHANGES = {"write_text", "write_bytes", "touch", "unlink", "rmdir", "mkdir", "rename", "symlink_to", "hardlink_to"}
OPENERS = {("io", "open"), ("codecs", "open")}
SHELL_CHANGES = re.compile(
    r"(?:^|[;&|({]|\b(?:then|else|do|exec|xargs)\b)\s*(rm|mv|cp|ln|tee|touch|mkdir|rmdir|truncate|install|dd)\s"
    r"|\b(sed\s+(?:-\w+\s+)*-i)"
    r"|(?<![<>=-])(\d?&?>{1,2}\|?)(?!\s*(?:&\d|&-|/dev/(?:null|stdout|stderr)\b|\())")


def changes_files(module, name):
    return (module == "os" and name in OS_CHANGES or module == "shutil" and name not in SHUTIL_READS
            or module == "tempfile")


def writes(mode):
    """Whether open() may write with this mode, an AST node or None."""
    if mode is None:
        return False
    return not (isinstance(mode, ast.Constant) and isinstance(mode.value, str)) or bool(set(mode.value) & set("wax+"))


def private_names(tree):
    return {node.name for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.ClassDef))
            and node.name.startswith("_") and not node.name.startswith("__")}


def python_writes(tree, private):
    """(line, what) of each place in the tree that can change a file."""
    modules, called = {}, set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                modules[alias.asname or alias.name.split(".")[0]] = alias.name
        elif isinstance(node, ast.Call):
            called.add(id(node.func))

    def module_of(node):
        return modules.get(node.id) if isinstance(node, ast.Name) else None

    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if (changes_files(node.module, alias.name) or (node.module, alias.name) in OPENERS
                        or SHARED_NAME in (node.module, alias.name)
                        or alias.name in private or alias.name == "*" and node.module in ("os", "shutil", "tempfile")):
                    yield node.lineno, f"from {node.module} import {alias.name}"
        elif isinstance(node, ast.Import) and SHARED_NAME in [alias.name for alias in node.names]:
            yield node.lineno, f"import {SHARED_NAME}"
        elif isinstance(node, ast.Name) and node.id == "open" and id(node) not in called:
            yield node.lineno, "open under another name"
        elif isinstance(node, ast.Attribute):
            module = module_of(node.value)
            if (changes_files(module, node.attr) or node.attr in private
                    or node.attr == SHARED_NAME or module is None and node.attr in PATH_CHANGES):
                yield node.lineno, ast.unparse(node)
            elif (module, node.attr) in OPENERS and id(node) not in called:
                yield node.lineno, "open under another name"
        if not isinstance(node, ast.Call):
            continue
        func, mode = node.func, next((k.value for k in node.keywords if k.arg == "mode"), None)
        unpacked = any(isinstance(a, ast.Starred) for a in node.args) or any(k.arg is None for k in node.keywords)
        if isinstance(func, ast.Name) and func.id == "open" or (
                isinstance(func, ast.Attribute) and (module_of(func.value), func.attr) in OPENERS):
            if unpacked or writes(mode or (node.args[1] if len(node.args) > 1 else None)):
                yield node.lineno, "open() for writing"
        elif isinstance(func, ast.Attribute) and module_of(func.value) is None:
            first = node.args[0] if node.args else None
            is_mode = isinstance(first, ast.Constant) and re.fullmatch(r"[rwaxbt+]+", str(first.value))
            if func.attr == "open" and writes(mode or (first if is_mode else None)):
                yield node.lineno, ".open() for writing"
            elif func.attr == "replace" and len(node.args) == 1 and not node.keywords:
                yield node.lineno, ".replace() of a path"  # that of a text takes two arguments


def shell_writes(text):
    for number, line in enumerate(text.split("\n"), 1):
        # Without texts in quotes and a comment, and with [[ a > b ]] and (( a > b )) gone too.
        line = re.sub(r"'[^']*'|\"(?:\\.|[^\"\\])*\"", "Q", line)
        line = re.sub(r"(?:^|\s)#.*|\[\[.*?\]\]|\(\(.*?\)\)", " ", line)
        found = SHELL_CHANGES.search(line)
        if found:
            yield number, next(g for g in found.groups() if g)


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def problems(files):
    if SHARED not in files:
        yield f"dev/lib/check-state-writers.py names {SHARED}, which is not here. Write its new path there {RULE}."
        return
    for writer in WRITERS:
        if writer not in files:
            yield f"dev/lib/check-state-writers.py names {writer}, which is not here. Write its new path there {RULE}."
            continue
        folder = "/".join(writer.split("/")[:3]) + "/"
        private = {name for path in (writer, SHARED) for name in private_names(ast.parse(read(path), path))}
        for path in files:
            if not path.startswith(folder) or path == writer or "/tests/" in path or os.path.islink(path):
                continue
            if path.endswith(".py"):
                found = python_writes(ast.parse(read(path), path), private)
            elif path.startswith(folder + "scripts/") and path.endswith(".sh"):
                found = shell_writes(read(path))
            else:
                continue
            for line, what in sorted(set(found)):
                yield (f"{path}:{line} can change a file: {what}. Only {writer} writes what this Automation saves: give the "
                       f"file a method there, and call it on the writer that `with locked(state) as writer` gives {RULE}.")


if __name__ == "__main__":
    for problem in problems(sys.argv[1:]):
        print(problem)
