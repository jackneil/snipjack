"""Step 1 of SnipJack 1.3.0 (Windows): how real apps take three pastes in a row, measured before the
paste choices are built on top. Each case opens a fresh document, pastes three test pictures of
different widths (120, 160 and 200 pixels) the way a paste kind would, reads the document back
through Office's own COM interface (office_helper.py, under a Python with pywin32), and closes it
without saving. A case passes when the three pictures come back in order and none replaced
another.

It waits until nobody has touched this PC for IDLE seconds, and stops before the next case the
moment a person's key or mouse input shows up (the harness's input hook). It writes one JSON
record a case to OUT and pictures of each document window to SHOTS, nothing from any other window.

usage: <SnipJack venv python> paste_kinds_probe.py OUT SHOTS HELPER_PYTHON [IDLE] [case ...]
cases: word-today word-under word-cursor outlook-under powerpoint-slides excel-words
"""
import json
import subprocess
import sys
import time
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, "C:/Github/snipjack-release-harness")
from selftest_loop import HumanWatch, idle_seconds  # noqa: E402

from snipper import plat  # noqa: E402
from snipper.plat import win  # noqa: E402

WIDTHS = (120, 160, 200)
NAMES = ("ALPHA", "BRAVO", "CHARLIE")
EXTENDED = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E}
MOD_VKS = {"ctrl": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B}
NAMED = {"enter": 0x0D, "end": 0x23, "home": 0x24, "down": 0x28, "up": 0x26, "pagedown": 0x22, "tab": 0x09,
         "esc": 0x1B}


def press(combo):
    """Press a key combo ("ctrl+end", "shift+enter", "enter", "ctrl+v") with SendInput; navigation
    keys carry KEYEVENTF_EXTENDEDKEY so they don't arrive as keypad keys."""
    *mods, key = combo.lower().split("+")
    vk = NAMED.get(key) or (ord(key.upper()) if len(key) == 1 else 0x70 + int(key[1:]) - 1)
    flags = 0x0001 if vk in EXTENDED else 0
    down = [win.INPUT(type=1, ki=win.KEYBDINPUT(wVk=MOD_VKS[m])) for m in mods]
    up = [win.INPUT(type=1, ki=win.KEYBDINPUT(wVk=MOD_VKS[m], dwFlags=win.KEYEVENTF_KEYUP)) for m in reversed(mods)]
    key_events = [win.INPUT(type=1, ki=win.KEYBDINPUT(wVk=vk, dwFlags=flags)),
                  win.INPUT(type=1, ki=win.KEYBDINPUT(wVk=vk, dwFlags=flags | win.KEYEVENTF_KEYUP))]
    return win._send(*down, *key_events, *up)


def picture(index):
    img = Image.new("RGB", (WIDTHS[index], 40), ("#d33", "#3a3", "#36d")[index])
    ImageDraw.Draw(img).text((6, 12), NAMES[index], fill="white")
    return img


CASES = {
    # (office app, spot as fractions of the window, keep the cursor, steps for one paste)
    "word-today": ("word", (0.5, 0.30), False, ["click", "picture", "enter"]),
    "word-under": ("word", (0.5, 0.30), False, ["click", "ctrl+end", "picture", "shift+enter", "caption", "enter"]),
    "word-cursor": ("word", (0.5, 0.30), True, ["picture", "shift+enter", "caption", "enter"]),
    "outlook-under": ("outlook", (0.5, 0.62), False, ["click", "ctrl+end", "picture", "shift+enter", "caption", "enter"]),
    "powerpoint-slides": ("powerpoint", (0.55, 0.55), False, ["click", "ctrl+m", "picture"]),
    "excel-words": ("excel", None, True, ["number", "enter"]),
}
EXES = {"word": "winword.exe", "outlook": "outlook.exe", "powerpoint": "powerpnt.exe", "excel": "excel.exe"}


class Probe:
    def __init__(self, out, shots, helper_python):
        self.out, self.shots, self.helper = Path(out), Path(shots), helper_python
        self.shots.mkdir(parents=True, exist_ok=True)

    def office(self, verb, kind, name=None):
        args = [self.helper, str(HERE / "office_helper.py"), verb, kind] + ([name] if name else [])
        done = subprocess.run(args, capture_output=True, text=True, timeout=120)
        if done.returncode:
            raise RuntimeError(f"office_helper {verb} {kind}: {done.stderr.strip().splitlines()[-1:]}")
        return json.loads(done.stdout.strip().splitlines()[-1])

    def window(self, kind, caption):
        end = time.monotonic() + 15
        while time.monotonic() < end:
            for window in plat.windows_front_to_back():
                if window["exe"].lower() == EXES[kind] and caption.split(" - ")[0] in window["title"]:
                    return window
            time.sleep(0.5)
        return None

    def step(self, step, index, window, point):
        if step == "click":
            return plat.click(*point, expect=window["id"])
        if step == "picture":
            plat.image_to_clipboard(picture(index))
            time.sleep(0.15)
            return press("ctrl+v")
        if step == "caption":
            plat.text_to_clipboard(f"caption {NAMES[index].lower()}")
            time.sleep(0.15)
            return press("ctrl+v")
        if step == "number":
            plat.text_to_clipboard(str(101 * (index + 1)))
            time.sleep(0.15)
            return press("ctrl+v")
        return press(step)

    def run_case(self, name, watch):
        kind, where, keep_cursor, steps = CASES[name]
        record = {"case": name, "steps": steps, "keep_cursor": keep_cursor}
        opened = self.office("open", kind)
        try:
            window = self.window(kind, opened["caption"])
            if window is None:
                record["error"] = "its window never showed"
                return record
            plat.activate(window)
            time.sleep(1.0)
            window = plat.window_info(window["id"]) or window
            left, top, right, bottom = window["rect"]
            point = None if where is None else (round(left + (right - left) * where[0]),
                                                round(top + (bottom - top) * where[1]))
            record["window"] = [right - left, bottom - top]
            for index in range(3):
                if watch.mouse or watch.keys:
                    record["error"] = "a person used the PC, so it stopped"
                    return record
                if plat.foreground_window() != window["id"]:
                    plat.activate(window)
                    time.sleep(0.5)
                for step in steps:
                    if not self.step(step, index, window, point):
                        record.setdefault("refused", []).append(f"{index}:{step}")
                    time.sleep(0.6 if step in ("picture", "ctrl+m") else 0.35)
                time.sleep(0.8)
            time.sleep(1.0)
            try:
                plat.grab_window(window).save(self.shots / f"{name}.png")
            except Exception as error:
                record["shot"] = repr(error)
            record["read"] = self.office("read", kind, opened["name"])
            return record
        finally:
            try:
                self.office("close", kind, opened["name"])
            except Exception as error:
                record["close_error"] = repr(error)


def main(argv):
    out, shots, helper = argv[:3]
    need = float(argv[3]) if len(argv) > 3 else 300.0
    cases = argv[4:] or list(CASES)
    end = time.monotonic() + 8 * 3600
    while idle_seconds() < need:
        if time.monotonic() > end:
            print("nobody stepped away in 8 hours")
            return 1
        time.sleep(10)
    print(f"{time.strftime('%H:%M:%S')} idle {idle_seconds():.0f} s; running {', '.join(cases)}", flush=True)
    probe = Probe(out, shots, helper)
    watch = HumanWatch().start()
    saved = plat.clipboard_text()
    results = []
    try:
        for name in cases:
            if watch.mouse or watch.keys:
                results.append({"case": name, "error": "skipped: a person used the PC"})
                continue
            try:
                results.append(probe.run_case(name, watch))
            except Exception as error:
                results.append({"case": name, "error": repr(error)})
            print(json.dumps(results[-1]), flush=True)
    finally:
        watch.stop()
        if saved is not None:
            plat.text_to_clipboard(saved)
        Path(out).write_text(json.dumps(results, indent=1), encoding="utf-8")
    print(f"{watch.words()}; PROBE_DONE", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
