"""The app's own plat.page_controls against tests/debugging/survey.html in a throwaway Chrome profile,
then answer.in_area for question 1 and answer.submit_button: the tree path of Answer it, read only.
No mouse or keys. Run with the app's dev venv: python tests/debugging/page_controls_probe.py"""
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from snipper import answer, plat  # noqa: E402

CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"


def main():
    plat.set_dpi_aware()
    profile = tempfile.mkdtemp(prefix="snippage-")
    browser = subprocess.Popen([CHROME, f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check",
                                "--new-window", "--window-position=80,60", "--window-size=900,1000",
                                (REPO / "tests" / "debugging" / "survey.html").as_uri()])
    try:
        window = None
        for _ in range(40):
            time.sleep(0.5)
            window = next((w for w in plat.windows_front_to_back() if w["title"].startswith("SnipJack survey test")), None)
            if window:
                break
        print(f"window found: {window is not None}, brought to the front: {plat.activate(window)}")
        started = time.perf_counter()
        controls, captcha = plat.page_controls(window)
        print(f"page_controls: {len(controls)} controls, captcha {captcha}, in {time.perf_counter() - started:.2f} s")
        for c in controls:
            print(f"  {c['kind']:6} {c['label'][:38]!r:42} group={str(c['group'])[:30]!r:34} state={c['state']!r} {c['rect']}")
        radios = [c for c in controls if c["kind"] == "one" and c["label"] in ("Never", "Every day")]
        left, top = window["rect"][0], min(c["rect"][1] for c in radios) - 40
        area = (left, top, window["rect"][2], max(c["rect"][3] for c in radios) + 60)
        marks = answer.in_area(controls, area)
        print(f"RESULT question 1's area holds: {[(m['number'], m['label']) for m in marks]}")
        print(f"RESULT stop reason for it: {answer.stop_reason(marks, area, captcha)}")
        button = answer.submit_button(controls)
        print(f"RESULT submit_button: {None if button is None else (button['label'], button['rect'])}")
    finally:
        browser.terminate()


if __name__ == "__main__":
    main()
