"""snipper.plat star-imports one layer, so a name a layer leaves out of its __all__ is simply not
there on that OS, and the app's getattr fallbacks can hide the loss until someone runs it there.
This reads both layers' __all__ statically (ast, no import: mac.py can't load on Windows nor
win.py on a Mac) and checks they export the same names, apart from the self-test-only helpers
listed below, and that every exported name is defined in its file."""
import ast
from pathlib import Path

PLAT = Path(__file__).resolve().parents[2] / "snipper" / "plat"

# Exported by one layer only, on purpose: the self-test uses them, the app never does.
SELFTEST_ONLY = {
    "win.py": set(),
    "mac.py": {
        "front_app",    # which app has the keyboard, to check the Change window took focus
        "press_combo",  # posts a shortcut through the HID path, so the self-test can press a real hotkey
    },
}


def exported(source):
    """The names in a module's top-level __all__, read from its source.

    >>> exported('__all__ = ["a", "b"]\\nx = 1')
    ['a', 'b']
    >>> exported('__all__ = ("a",) + ("b",)')
    ['a', 'b']
    >>> exported('x = 1')
    Traceback (most recent call last):
    ...
    AssertionError: no __all__
    """
    def names(node):
        if isinstance(node, (ast.List, ast.Tuple)):
            return [elt.value for elt in node.elts if isinstance(elt, ast.Constant)]
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            return names(node.left) + names(node.right)
        raise AssertionError(f"__all__ isn't a list of strings: {ast.dump(node)[:120]}")
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign) and any(getattr(target, "id", None) == "__all__" for target in node.targets):
            return names(node.value)
    raise AssertionError("no __all__")


def defined(source):
    """The names a module binds at its top level: functions, classes, assignments and imports.

    >>> sorted(defined('import os\\nfrom x import y as z\\ndef f(): pass\\nclass C: pass\\na = b = 1\\nc: int = 2'))
    ['C', 'a', 'b', 'c', 'f', 'os', 'z']
    """
    found = set()
    for node in ast.parse(source).body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            found.add(node.name)
        elif isinstance(node, ast.Assign):
            found.update(t.id for t in node.targets if isinstance(t, ast.Name))
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            found.add(node.target.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            found.update((alias.asname or alias.name).split(".")[0] for alias in node.names)
    return found


def _read(name):
    return (PLAT / name).read_text(encoding="utf-8")


def test_both_layers_export_the_same_names():
    win, mac = set(exported(_read("win.py"))), set(exported(_read("mac.py")))
    assert win - mac == SELFTEST_ONLY["win.py"], f"win.py exports what mac.py doesn't: {sorted(win - mac)}"
    assert mac - win == SELFTEST_ONLY["mac.py"], f"mac.py exports what win.py doesn't: {sorted(mac - win)}"


def test_every_exported_name_is_defined():
    for name in ("win.py", "mac.py"):
        source = _read(name)
        names = exported(source)
        missing = sorted(set(names) - defined(source))
        assert not missing, f"{name} exports names it never defines: {missing}"
        doubled = sorted({n for n in names if names.count(n) > 1})
        assert not doubled, f"{name} lists these twice in __all__: {doubled}"


def test_helper_doctests():
    import doctest
    import sys
    result = doctest.testmod(sys.modules[__name__])
    assert result.attempted > 0 and result.failed == 0, result
