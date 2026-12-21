"""Run the doctests: snipper.core, snipper.update and snipper.__main__ on every OS, snipper.plat.win on Windows,
snipper.plat.mac on a Mac once that layer is in."""
import doctest
import importlib
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
MAC_LAYER = REPO / "snipper" / "plat" / "mac.py"


def _run(name):
    module = importlib.import_module(name)
    # an editable install in a shared venv can point at another checkout; these tests must test this one
    assert Path(module.__file__).resolve().is_relative_to(REPO), (
        f"{name} came from {module.__file__}, not this checkout ({REPO})")
    result = doctest.testmod(module)
    assert result.attempted > 0, f"{name} has no doctests"
    assert result.failed == 0, f"{result.failed} of {result.attempted} doctests failed in {name}"


def test_core_doctests():
    _run("snipper.core")


def test_main_doctests():
    _run("snipper.__main__")


def test_update_doctests():
    _run("snipper.update")


def test_answer_doctests():
    _run("snipper.answer")


def test_asker_doctests():
    _run("snipper.asker")


@pytest.mark.skipif(sys.platform not in ("win32", "darwin"), reason="the app runs on Windows and macOS only")
def test_orb_doctests():
    _run("snipper.orb")


@pytest.mark.skipif(sys.platform not in ("win32", "darwin"), reason="the app runs on Windows and macOS only")
def test_askbox_doctests():
    _run("snipper.askbox")


@pytest.mark.skipif(sys.platform not in ("win32", "darwin"), reason="the app runs on Windows and macOS only")
def test_answeropts_doctests():
    _run("snipper.answeropts")


@pytest.mark.skipif(sys.platform not in ("win32", "darwin"), reason="the app runs on Windows and macOS only")
def test_app_doctests():
    _run("snipper.app")


@pytest.mark.skipif(sys.platform not in ("win32", "darwin"), reason="the app runs on Windows and macOS only")
def test_ui_doctests():
    _run("snipper.ui")


@pytest.mark.skipif(sys.platform not in ("win32", "darwin"), reason="the app runs on Windows and macOS only")
def test_clips_doctests():
    _run("snipper.clips")


@pytest.mark.skipif(sys.platform != "win32", reason="the Windows layer only runs on Windows")
def test_plat_win_doctests():
    _run("snipper.plat.win")


# keyed on the file, not an import: importing snipper.plat on a Mac raises until mac.py exists
@pytest.mark.skipif(sys.platform != "darwin" or not MAC_LAYER.exists(),
                    reason="the Mac layer only runs on a Mac" if sys.platform != "darwin"
                    else "the Mac layer (snipper/plat/mac.py) isn't merged yet")
def test_plat_mac_doctests():
    _run("snipper.plat.mac")
