"""Run the doctests: snipper.core and snipper.__main__ on every OS, snipper.plat.win on Windows."""
import doctest
import importlib
import sys

import pytest


def _run(name):
    module = importlib.import_module(name)
    result = doctest.testmod(module)
    assert result.attempted > 0, f"{name} has no doctests"
    assert result.failed == 0, f"{result.failed} of {result.attempted} doctests failed in {name}"


def test_core_doctests():
    _run("snipper.core")


def test_main_doctests():
    _run("snipper.__main__")


@pytest.mark.skipif(sys.platform != "win32", reason="the Windows layer only runs on Windows")
def test_plat_win_doctests():
    _run("snipper.plat.win")
