"""Answer it end to end on the tree path (selftest.answer_on_page): the app's own run, in instance
'probe' with its data in a temp folder, against tests/debugging/survey.html in a throwaway Chrome
profile, with the self-test's stand-in chat answering. Real clicks and keys go into Chrome: keep
hands off the mouse and keyboard while it runs (about a minute and a half). The Mac runs the same
steps as probe answerchrome. Run with the app's dev venv: python tests/debugging/answer_chrome_probe.py"""
import subprocess
import sys
import tempfile
import time
import tkinter as tk
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from snipper import core, plat  # noqa: E402
from snipper.app import App  # noqa: E402
from snipper.selftest import answer_on_page  # noqa: E402

CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"


def main():
    plat.set_dpi_aware()
    names = core.instance_names("probe")
    assert plat.claim_instance(names["mutex"]), "another probe is running"
    root = tk.Tk()
    root.withdraw()
    root.tk.call("tk", "scaling", plat.system_dpi() / 72)
    app = App(root, Path(tempfile.mkdtemp(prefix="snipprobe-")), names, testing=True)
    browser = subprocess.Popen([CHROME, f"--user-data-dir={tempfile.mkdtemp(prefix='snipchrome-')}", "--no-first-run",
                                "--no-default-browser-check", "--new-window", "--window-position=80,60",
                                "--window-size=900,1000", (REPO / "tests" / "debugging" / "survey.html").as_uri()])
    try:
        window = None
        for _ in range(40):
            time.sleep(0.5)
            window = next((w for w in plat.windows_front_to_back() if w["title"].startswith("SnipJack survey test")),
                          None)
            if window:
                break
        right = answer_on_page(root, app, window, print)
        print(f"{right} of 5 right")
    finally:
        browser.terminate()
        root.destroy()


if __name__ == "__main__":
    main()
