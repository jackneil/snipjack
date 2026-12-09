"""E1 for the answer loop (docs/plans/2026-12-09-answer-loop.html): what Windows UI Automation
shows of a browser's page controls. Opens tests/debugging/survey.html in a throwaway profile and
reads only that window. With --click it moves the mouse and types, so hands off.

    python uia_probe.py [--browser chrome|edge|firefox] [--click] [--covered] [--threads] [--flag]

Needs comtypes: run it from a throwaway venv, never the app's. Prints plain lines; RESULT lines are
the answers the plan asks for.
"""
import argparse
import ctypes
import subprocess
import sys
import tempfile
import threading
import time
from ctypes import wintypes
from pathlib import Path

PAGE = Path(__file__).with_name("survey.html").resolve().as_uri()
TITLE = "SnipJack survey test"
BROWSERS = {
    "chrome": r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    "edge": r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    "firefox": r"C:\Program Files\Mozilla Firefox\firefox.exe",
}
TYPES = {50000: "Button", 50002: "CheckBox", 50004: "Edit", 50013: "RadioButton"}
DOCUMENT = 50030

user32 = ctypes.windll.user32
user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # per-monitor v2, as SnipJack runs


def say(*parts):
    print(*parts, flush=True)


def find_hwnd(title, timeout=25):
    found = []
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def each(hwnd, _):
        length = user32.GetWindowTextLengthW(hwnd)
        if length and user32.IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            if buf.value.startswith(title):
                found.append(hwnd)
        return True
    callback = proc(each)
    end = time.time() + timeout
    while time.time() < end:
        found.clear()
        user32.EnumWindows(callback, 0)
        if found:
            return found[0]
        time.sleep(0.5)
    return None


def window_rect(hwnd):
    rect = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return rect.left, rect.top, rect.right, rect.bottom


def automation():
    import comtypes.client
    comtypes.client.GetModule("UIAutomationCore.dll")
    from comtypes.gen import UIAutomationClient as UIA
    return UIA, comtypes.client.CreateObject(UIA.CUIAutomation, interface=UIA.IUIAutomation)


def state(UIA, element, kind):
    try:
        if kind == 50013:
            pattern = element.GetCurrentPattern(UIA.UIA_SelectionItemPatternId)
            return bool(pattern.QueryInterface(UIA.IUIAutomationSelectionItemPattern).CurrentIsSelected)
        if kind == 50002:
            pattern = element.GetCurrentPattern(UIA.UIA_TogglePatternId)
            return int(pattern.QueryInterface(UIA.IUIAutomationTogglePattern).CurrentToggleState)
        if kind == 50004:
            pattern = element.GetCurrentPattern(UIA.UIA_ValuePatternId)
            return pattern.QueryInterface(UIA.IUIAutomationValuePattern).CurrentValue
    except Exception as error:
        return f"no pattern ({type(error).__name__})"
    return None


def in_document(auto, walker, element, root):
    node = element
    for _ in range(80):
        try:
            node = walker.GetParentElement(node)
        except Exception:
            return False
        if not node:
            return False
        if node.CurrentControlType == DOCUMENT:
            return True
        if auto.CompareElements(node, root):
            return False
    return False


def read(hwnd):
    """(elements in all, [control rows], seconds) for the window's whole tree."""
    UIA, auto = automation()
    start = time.perf_counter()
    root = auto.ElementFromHandle(hwnd)
    every = root.FindAll(UIA.TreeScope_Descendants, auto.CreateTrueCondition())
    walker = auto.ControlViewWalker
    rows = []
    for index in range(every.Length):
        element = every.GetElement(index)
        kind = element.CurrentControlType
        if kind not in TYPES:
            continue
        r = element.CurrentBoundingRectangle
        rows.append({"type": TYPES[kind], "name": element.CurrentName, "rect": (r.left, r.top, r.right, r.bottom),
                     "offscreen": bool(element.CurrentIsOffscreen), "enabled": bool(element.CurrentIsEnabled),
                     "state": state(UIA, element, kind), "in_document": in_document(auto, walker, element, root)})
    return every.Length, rows, time.perf_counter() - start


def show(rows):
    for row in rows:
        say(f"  {row['type']:11} {row['name'][:40]!r:44} rect={row['rect']} off={row['offscreen']} "
            f"on={row['enabled']} state={row['state']!r} in_doc={row['in_document']}")


def page_rows(rows):
    """The survey's own controls: the ones inside the page's document."""
    return [row for row in rows if row["in_document"]]


def click(x, y):
    user32.SetCursorPos(int(x), int(y))
    time.sleep(0.15)
    user32.mouse_event(0x0002, 0, 0, 0, 0)  # left down
    user32.mouse_event(0x0004, 0, 0, 0, 0)  # left up
    time.sleep(0.4)


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class INPUT(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT), ("pad", ctypes.c_byte * 32)]
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _U)]


def type_text(text):
    for char in text:
        for flags in (0x0004, 0x0004 | 0x0002):  # KEYEVENTF_UNICODE, then with KEYUP
            item = INPUT(type=1, ki=KEYBDINPUT(0, ord(char), flags, 0, 0))
            user32.SendInput(1, ctypes.byref(item), ctypes.sizeof(INPUT))
        time.sleep(0.03)
    time.sleep(0.4)


def centre(row):
    left, top, right, bottom = row["rect"]
    return (left + right) / 2, (top + bottom) / 2


def by_name(rows, kind, name):
    return next((row for row in rows if row["type"] == kind and row["name"].startswith(name)), None)


def covered(hwnd):
    """Read the tree while a Tk window covers the browser window completely."""
    import tkinter as tk
    left, top, right, bottom = window_rect(hwnd)
    root = tk.Tk()
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    root.geometry(f"{right - left + 40}x{bottom - top + 40}+{left - 20}+{top - 20}")
    root.configure(bg="#556677")
    out = {}
    root.after(1200, lambda: (out.update(result=read(hwnd)), root.destroy()))
    root.mainloop()
    return out["result"]


def threads(hwnd):
    """Read the tree on the Tk thread inside mainloop, and on a worker thread (MTA) meanwhile."""
    import comtypes
    import tkinter as tk
    root = tk.Tk()
    root.withdraw()
    out = {}

    def worker():
        try:
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
            out["worker"] = read(hwnd)
        except Exception as error:
            out["worker"] = error

    def on_tk():
        try:
            out["tk"] = read(hwnd)
        except Exception as error:
            out["tk"] = error
        thread = threading.Thread(target=worker, daemon=True)
        thread.start()

        def wait():
            if thread.is_alive():
                root.after(100, wait)
            else:
                root.destroy()
        wait()
    root.after(200, on_tk)
    root.mainloop()
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--browser", default="chrome", choices=sorted(BROWSERS))
    parser.add_argument("--click", action="store_true")
    parser.add_argument("--covered", action="store_true")
    parser.add_argument("--threads", action="store_true")
    parser.add_argument("--flag", action="store_true", help="add --force-renderer-accessibility (Chromium)")
    args = parser.parse_args()
    exe = BROWSERS[args.browser]
    if not Path(exe).exists():
        say(f"RESULT {args.browser} isn't installed at {exe}")
        return 0
    profile = tempfile.mkdtemp(prefix=f"snipsurvey-{args.browser}-")
    if args.browser == "firefox":
        command = [exe, "-no-remote", "-profile", profile, "-new-window", PAGE]
    else:
        command = [exe, f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check",
                   "--new-window", "--window-position=80,60", "--window-size=900,1000", PAGE]
        if args.flag:
            command.insert(1, "--force-renderer-accessibility")
    say(f"python {sys.version.split()[0]}, {args.browser}, flag={args.flag}")
    browser = subprocess.Popen(command)
    try:
        hwnd = find_hwnd(TITLE)
        if hwnd is None:
            say("RESULT the test window never appeared")
            return 1
        say(f"window {hwnd:#x} rect={window_rect(hwnd)}")
        for wait in (0, 1, 3):
            time.sleep(wait)
            total, rows, seconds = read(hwnd)
            say(f"after {wait} s more: {total} elements, {len(page_rows(rows))} page controls, read in {seconds:.2f} s")
        total, rows, seconds = read(hwnd)
        show(rows)
        page = page_rows(rows)
        kinds = {row["type"] for row in page}
        say(f"RESULT page controls seen: {len(page)} {sorted(kinds)}")
        say(f"RESULT labels come through: {all(row['name'] for row in page if row['type'] != 'Edit')}")
        left, top, right, bottom = window_rect(hwnd)
        say(f"RESULT rects inside the window: "
            f"{all(left <= r['rect'][0] and r['rect'][2] <= right and top <= r['rect'][1] and r['rect'][3] <= bottom for r in page)}")
        submits = [row for row in rows if row["type"] == "Button" and row["name"].strip().lower() == "submit"]
        say(f"RESULT Submit buttons: {len(submits)}, in the page's document: {[row['in_document'] for row in submits]}")
        say(f"RESULT browser buttons outside the document: {sum(1 for row in rows if row['type'] == 'Button' and not row['in_document'])}")
        if args.covered:
            total, covered_rows, seconds = covered(hwnd)
            same = [(r["name"], r["rect"]) for r in page_rows(covered_rows)] == [(r["name"], r["rect"]) for r in page]
            say(f"RESULT covered: {len(page_rows(covered_rows))} page controls, same names and rects: {same}")
        if args.threads:
            out = threads(hwnd)
            for where in ("tk", "worker"):
                got = out.get(where)
                said = (f"{len(page_rows(got[1]))} page controls in {got[2]:.2f} s" if isinstance(got, tuple)
                        else f"failed: {got!r}")
                say(f"RESULT read on the {where} thread: {said}")
        if args.click:
            user32.SetForegroundWindow(hwnd)
            time.sleep(0.6)
            targets = [("RadioButton", "About once a week"), ("CheckBox", "Slack"), ("CheckBox", "Word"),
                       ("RadioButton", "Very dissatisfied")]
            for kind, name in targets:
                row = by_name(page, kind, name)
                if row is None:
                    say(f"RESULT {kind} {name!r}: not found")
                    continue
                click(*centre(row))
            box = next((row for row in page if row["type"] == "Edit"), None)
            if box is not None:
                click(*centre(box))
                type_text("hello there")
            _total, after, _s = read(hwnd)
            after = page_rows(after)
            for kind, name in targets:
                row = by_name(after, kind, name)
                say(f"RESULT after a real click, {kind} {name!r} state: {None if row is None else row['state']!r}")
            box = next((row for row in after if row["type"] == "Edit"), None)
            say(f"RESULT after typing, the text box's value: {None if box is None else box['state']!r}")
    finally:
        browser.terminate()
    return 0


if __name__ == "__main__":
    sys.exit(main())
