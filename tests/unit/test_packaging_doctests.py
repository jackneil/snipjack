"""Run the doctests of the build helpers under packaging/, which are scripts rather than modules."""
import doctest
import importlib.util
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def test_windows_names_doctests():
    path = REPO / "packaging" / "windows" / "names.py"
    spec = importlib.util.spec_from_file_location("packaging_windows_names", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    result = doctest.testmod(module)
    assert result.attempted > 0, f"{path.name} has no doctests"
    assert result.failed == 0, f"{result.failed} of {result.attempted} doctests failed in {path.name}"
