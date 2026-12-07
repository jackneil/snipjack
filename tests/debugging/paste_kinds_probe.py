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
cases: word-today word-under word-cursor outlook-under powerpoint-slides excel-words gdocs-under
teams-send:ACCOUNT
(gdocs-under runs only when named: it makes a doc in the signed-in Google account, named
"SnipJack test (delete me)", and moves it to the trash at the end. teams-send:ACCOUNT runs only
when named, with the signed-in Teams account: it sends three test pictures to Teams' chat with
yourself, and they stay there)
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, "C:/Github/snipjack-release-harness")
from selftest_loop import HumanWatch, idle_seconds  # noqa: E402

from snipper import core, plat  # noqa: E402
from snipper.plat import win  # noqa: E402

WIDTHS = (120, 160, 200)
NAMES = ("ALPHA", "BRAVO", "CHARLIE")
EXTENDED = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E}
MOD_VKS = {"ctrl": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B}
NAMED = {"enter": 0x0D, "end": 0x23, "home": 0x24, "down": 0x28, "up": 0x26, "pagedown": 0x22, "tab": 0x09, "delete": 0x2E,
         "esc": 0x1B}


def press(combo):
    """Press a key combo ("ctrl+end", "shift+enter", "enter", "ctrl+v") with SendInput; navigation
    keys carry KEYEVENTF_EXTENDEDKEY so they don't arrive as keypad keys."""
    *mods, key = combo.lower().split("+")
    if key == "/":
        vk = 0xBF  # VK_OEM_2, the slash key on a US keyboard
    else:
        vk = NAMED.get(key) or (ord(key.upper()) if len(key) == 1 else 0x70 + int(key[1:]) - 1)
    flags = 0x0001 if vk in EXTENDED else 0
    down = [win.INPUT(type=1, ki=win.KEYBDINPUT(wVk=MOD_VKS[m])) for m in mods]
    up = [win.INPUT(type=1, ki=win.KEYBDINPUT(wVk=MOD_VKS[m], dwFlags=win.KEYEVENTF_KEYUP)) for m in reversed(mods)]
    key_events = [win.INPUT(type=1, ki=win.KEYBDINPUT(wVk=vk, dwFlags=flags)),
                  win.INPUT(type=1, ki=win.KEYBDINPUT(wVk=vk, dwFlags=flags | win.KEYEVENTF_KEYUP))]
    return win._send(*down, *key_events, *up)


def picture(index):
    """A test picture: a color, a width and a word, big enough for the text reader to find."""
    from PIL import ImageFont
    try:
        font = ImageFont.truetype("segoeuib.ttf", 22)
    except OSError:
        font = ImageFont.load_default()
    img = Image.new("RGB", (WIDTHS[index] + 40, 44), ("#ffd6d6", "#d6ffd6", "#d6d6ff")[index])
    ImageDraw.Draw(img).text((8, 8), NAMES[index], fill="black", font=font)
    return img


# After a fresh Office document comes forward, before the first key. At 1 second, word-cursor lost
# its first picture twice: Word, busy finishing its start, read the clipboard after the caption
# had replaced the picture. word-under's click and Ctrl+End gave it 0.7 seconds more.
SETTLE_S = 3.0
CHROME = "C:/Program Files/Google/Chrome/Application/chrome.exe"
DOC_NAME = "SnipJack test (delete me)"


def ocr_order(img):
    """Where the three test words and their captions come in the window's text, top to bottom:
    only these words are reported, never anything else the window shows."""
    from snipper import core
    text = core.read_best(img, plat.ocr, budget_s=6)
    found = {}
    for name in NAMES:
        found[name] = text.count(name)
        found[f"caption {name.lower()}"] = text.lower().count(f"caption {name.lower()}")
    order = sorted((n for n in NAMES if n in text), key=text.index)
    return {"counts": found, "picture_order": order}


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

    def keys_in(self, window, *combos):
        """Press combos only while window has the keyboard; False (and nothing pressed) otherwise."""
        for combo in combos:
            if plat.foreground_window() != window["id"]:
                return False
            press(combo)
            time.sleep(0.6)
        return True

    def type_in(self, window, text):
        if plat.foreground_window() != window["id"]:
            return False
        plat.text_to_clipboard(text)
        time.sleep(0.15)
        press("ctrl+v")
        time.sleep(0.6)
        return True

    def run_gdocs(self, watch):
        """Google Docs in a new Chrome window: docs.new makes a doc, it's named DOC_NAME, three
        pastes go in the Add it under way (Ctrl+End, picture, Shift+Enter, caption, Enter), the
        window is read back, and the doc goes to the trash before the window closes."""
        record = {"case": "gdocs-under"}
        before = {w["id"] for w in plat.windows_front_to_back()}
        subprocess.Popen([CHROME, "--new-window", "https://docs.new"])
        window, end = None, time.monotonic() + 40
        while window is None and time.monotonic() < end:
            time.sleep(1)
            window = next((w for w in plat.windows_front_to_back() if w["id"] not in before
                           and w["exe"].lower() == "chrome.exe" and "Google Docs" in w["title"]), None)
        if window is None:
            record["error"] = "no new Google Docs window showed"
            return record
        try:
            time.sleep(6)  # the page finishes loading
            plat.activate(window)
            time.sleep(0.8)
            window = plat.window_info(window["id"]) or window
            left, top, right, bottom = window["rect"]
            point = (round(left + (right - left) * 0.5), round(top + (bottom - top) * 0.55))
            record["named"] = (self.keys_in(window, "alt+/") and self.type_in(window, "rename")
                               and self.keys_in(window, "enter") and self.type_in(window, DOC_NAME)
                               and self.keys_in(window, "enter"))
            time.sleep(1.5)
            for index in range(3):
                if watch.mouse or watch.keys:
                    record["error"] = "a person used the PC, so it stopped"
                    break
                for step in ["click", "ctrl+end", "picture", "shift+enter", "caption", "enter"]:
                    if plat.foreground_window() != window["id"]:
                        record["error"] = "the Docs window lost the front"
                        break
                    if not self.step(step, index, window, point):
                        record.setdefault("refused", []).append(f"{index}:{step}")
                    time.sleep(1.2 if step == "picture" else 0.5)
                time.sleep(1.5)
            time.sleep(2)
            shot = plat.grab_window(window)
            shot.save(self.shots / "gdocs-under.png")
            record["read"] = ocr_order(shot)
            return record
        finally:
            record["trashed"] = (plat.foreground_window() == window["id"] and self.keys_in(window, "alt+/")
                                 and self.type_in(window, "move to trash") and self.keys_in(window, "enter"))
            time.sleep(3)
            try:
                plat.grab_window(window).save(self.shots / "gdocs-trashed.png")
            except Exception:
                pass
            if plat.foreground_window() == window["id"]:
                press("ctrl+w")  # the one tab of the window the probe opened (never a window that was already open)

    def run_teams(self, watch, account):
        """Teams' chat with yourself (a chat with the signed-in account): three Send it pastes (Ctrl+R
        to the message box, picture, caption, Enter), then the window's text is searched for the test
        words only. No picture of the window is kept: it shows other chats."""
        record = {"case": "teams-send"}
        before = plat.foreground_window()
        os.startfile(f"msteams:/l/chat/0/0?users={account}")
        window, end = None, time.monotonic() + 30
        while window is None and time.monotonic() < end:
            time.sleep(1)
            front = plat.window_info(plat.foreground_window())
            if front and front["id"] != before and front["exe"].lower() == "ms-teams.exe":
                window = front
        if window is None:
            record["error"] = "Teams never came to the front"
            return record
        time.sleep(6)  # the chat finishes opening
        for index in range(3):
            if watch.mouse or watch.keys:
                record["error"] = "a person used the PC, so it stopped"
                break
            for step in ["ctrl+r", "picture", "caption", "enter"]:
                if plat.foreground_window() != window["id"]:
                    record["error"] = "Teams lost the front"
                    break
                if not self.step(step, index, window, None):
                    record.setdefault("refused", []).append(f"{index}:{step}")
                time.sleep(1.5 if step in ("picture", "caption") else 0.6)
            time.sleep(3)
        time.sleep(2)
        record["read"] = ocr_order(plat.grab_window(window))
        return record

    def run_teams_retest(self, watch, account):
        """teams-send left its three pastes in the message box of a new chat with yourself (the
        window still read "starting a new conversation"): clear that box, then send once with a
        longer wait and see whether the placeholder goes, which only a sent message does. It types
        only while that chat shows the placeholder (and, before clearing, the test words), so a
        draft in any other chat is never touched. Only token counts are reported."""
        record = {"case": "teams-retest"}

        def tokens(window):
            text = core.read_best(plat.grab_window(window), plat.ocr, budget_s=6)
            return {t: text.count(t) for t in ("ALPHA", "caption alpha", "BRAVO", "CHARLIE",
                                              "starting a new conversation")}
        os.startfile(f"msteams:/l/chat/0/0?users={account}")
        time.sleep(8)
        window = plat.window_info(plat.foreground_window())
        if not window or window["exe"].lower() != "ms-teams.exe":
            record["error"] = "Teams didn't come to the front"
            return record
        record["before"] = before = tokens(window)
        if not (before["starting a new conversation"] and before["ALPHA"]):
            record["error"] = "the chat isn't the probe's new chat with its test words, so nothing was typed"
            return record

        def clear():
            return self.keys_in(window, "ctrl+r", "ctrl+a", "delete")
        record["cleared"] = clear()
        time.sleep(1.5)
        record["after_clear"] = tokens(window)
        if record["after_clear"]["ALPHA"] or watch.mouse or watch.keys:
            record["error"] = "the test words didn't go away (or a person used the PC), so nothing was sent"
            return record
        record["sent_steps"] = (self.keys_in(window, "ctrl+r") and self.step("picture", 0, window, None)
                                and not time.sleep(1.5) and self.step("caption", 0, window, None)
                                and not time.sleep(5.0) and plat.foreground_window() == window["id"]
                                and press("enter"))
        time.sleep(6)
        record["after_send"] = after = tokens(window)
        if after["starting a new conversation"]:  # not sent: leave the box empty again
            record["cleared_again"] = clear()
        return record

    def run_case(self, name, watch):
        if name.startswith("teams-retest:"):
            return self.run_teams_retest(watch, name.split(":", 1)[1])
        if name == "gdocs-under":
            return self.run_gdocs(watch)
        if name.startswith("teams-send:"):
            return self.run_teams(watch, name.split(":", 1)[1])
        kind, where, keep_cursor, steps = CASES[name]
        record = {"case": name, "steps": steps, "keep_cursor": keep_cursor}
        opened = self.office("open", kind)
        try:
            window = self.window(kind, opened["caption"])
            if window is None:
                record["error"] = "its window never showed"
                return record
            plat.activate(window)
            time.sleep(SETTLE_S)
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
