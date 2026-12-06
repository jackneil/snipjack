"""Run the doctests of the build helpers under packaging/ and scripts/, which are scripts rather
than modules. Each imports only the standard library at load, so they run on every OS.
packaging/mac/lock_check.py's check() doctest reads the real Mac lock: it is the CI guard that a
version bump in requirements.txt can't miss the Mac build."""
import doctest
import importlib.util
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("relative", ["packaging/windows/names.py", "scripts/readme_shots.py",
                                      "packaging/mac/lock_check.py"])
def test_helper_doctests(relative):
    path = REPO / relative
    spec = importlib.util.spec_from_file_location(f"helper_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    result = doctest.testmod(module)
    assert result.attempted > 0, f"{relative} has no doctests"
    assert result.failed == 0, f"{result.failed} of {result.attempted} doctests failed in {relative}"
