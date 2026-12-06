"""The macOS platform layer: every PyObjC, Quartz and Carbon call the app makes lives here.

It exports what plat.win exports, with the same contracts, but coordinates are points, the unit
Tk, CGEvent, CGWindowList and screencapture all use, on the global top-left screen: (0, 0) is the
top-left corner of the display with the menu bar and y grows down. Pictures are in pixels: on a
Retina display a 100 x 50 point area is a 200 x 100 picture that says 144 dpi, so it pastes at the
size it had on the screen. A window "id" is its window number.

Permissions: copying the screen needs Screen Recording; clicking and pressing keys need
Accessibility. Everything that could make macOS ask checks first with a preflight that never asks,
and refuses (core.PermissionNeeded, or False) when the answer is no. Only request_permission asks.

Tk owns NSApplication (its own subclass makes it), so nothing here touches NSApplication before
tk.Tk() has run; what __main__ calls before that (claim_instance, signal_show, make_icon) uses no
AppKit at all. PyObjC and the Carbon hotkey module are imported where they're used, so importing
this module (and its doctests) needs no window server.

The Change window's keys: Option turns letters into symbols (Option+A types a), so a key Tk
names that way is read back from its virtual key code instead; see event_keysym.

Self-test helpers: watch_clicks (as on Windows), front_app() and press_combo(combo).
"""
import ctypes
import fcntl
import io
import logging
import os
import plistlib
import re
import socket
import subprocess
import tempfile
import threading
import time
import traceback
from pathlib import Path

from PIL import Image, ImageDraw

from .. import BUNDLE_ID, core

__all__ = [
    "set_dpi_aware", "set_app_id", "system_dpi", "virtual_screen", "primary_size", "grab",
    "image_to_clipboard", "text_to_clipboard", "clipboard_text", "clipboard_image_size", "clear_clipboard",
    "window_at", "find_window", "activate", "foreground_window", "modifiers_down", "buttons_down", "press_paste",
    "press_enter", "click", "cursor",
    "set_cursor", "beep", "flash", "unflash", "alert", "ocr", "open_folder",
    "start_hotkeys", "Hotkeys", "Tray",
    "claim_instance", "signal_show", "serve_show",
    "make_icon", "window_icon", "promote_tray_icon", "autostart", "autostart_enabled",
    "ui", "tk_started", "permissions", "request_permission", "tk_window_id", "own_window_class",
    "overlay_screens", "pixel_size", "overlay_window", "overlay_shown", "event_keysym",
    "remember_front", "return_front",
    "watch_clicks", "front_app", "press_combo",
]

log = logging.getLogger("snipper")

ui = {
    "font": "Helvetica Neue", "heading_size": 13, "hint_size": 15, "tag_size": 13,
    "base_dpi": 72,  # Tk's scaling on a Mac is 1.0: a point is a point
    "wheel_step": 1,  # Tk on a Mac gives <MouseWheel> deltas in lines
    "paste_key": "<Command-v>", "cancel_buttons": ("<ButtonPress-2>", "<ButtonPress-3>"),  # Tk 8.6 calls the right button 2 here
    "hint_y": 60,  # below the notch
    "click_refused": "Didn't paste: macOS refused the click.", "os_name": "macOS",
    "mac_words": True, "permission_lines": True, "hand_back": True, "display_scaling": False,
}

OVERLAY_LEVEL = 1000  # above the menu bar (24) and the Dock (20); a borderless window below 24 is pushed under the menu bar
FLASH_LEVEL = 25  # the status window level: over normal windows, never key
GLYPH_FILE, WATCH_GLYPH_FILE = "snipper-menubar.png", "snipper-menubar-watch.png"
SETTINGS_PAGES = {"screen": "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture",
                  "access": "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"}
OPTION_STATE = 0x10  # Tk's Mod2, the Option key, in an event's state

# Carbon virtual key codes (the ANSI layout's positions) and modifier flags
_KEY_CODES = {
    "a": 0x00, "s": 0x01, "d": 0x02, "f": 0x03, "h": 0x04, "g": 0x05, "z": 0x06, "x": 0x07, "c": 0x08,
    "v": 0x09, "b": 0x0B, "q": 0x0C, "w": 0x0D, "e": 0x0E, "r": 0x0F, "y": 0x10, "t": 0x11, "1": 0x12,
    "2": 0x13, "3": 0x14, "4": 0x15, "6": 0x16, "5": 0x17, "9": 0x19, "7": 0x1A, "8": 0x1C, "0": 0x1D,
    "o": 0x1F, "u": 0x20, "i": 0x22, "p": 0x23, "l": 0x25, "j": 0x26, "k": 0x28, "n": 0x2D, "m": 0x2E,
    "f1": 0x7A, "f2": 0x78, "f3": 0x63, "f4": 0x76, "f5": 0x60, "f6": 0x61, "f7": 0x62, "f8": 0x64,
    "f9": 0x65, "f10": 0x6D, "f11": 0x67, "f12": 0x6F, "f13": 0x69, "f14": 0x6B, "f15": 0x71, "f16": 0x6A,
    "f17": 0x40, "f18": 0x4F, "f19": 0x50, "f20": 0x5A,
    "enter": 0x24, "tab": 0x30, "space": 0x31, "esc": 0x35, "delete": 0x75, "home": 0x73, "end": 0x77,
    "pageup": 0x74, "pagedown": 0x79, "left": 0x7B, "right": 0x7C, "down": 0x7D, "up": 0x7E,
}
_CARBON_MODS = {"ctrl": 0x1000, "alt": 0x0800, "shift": 0x0200, "cmd": 0x0100}
_EVENT_FLAGS = {"ctrl": 1 << 18, "alt": 1 << 19, "shift": 1 << 17, "cmd": 1 << 20}  # CGEvent and NSEvent flags
_FN_FLAG = 1 << 23  # kCGEventFlagMaskSecondaryFn: a laptop's F keys are media keys unless fn is held
_TK_NAMES = {"enter": "Return", "tab": "Tab", "space": "space", "esc": "Escape", "delete": "Delete",
             "home": "Home", "end": "End", "pageup": "Prior", "pagedown": "Next", "left": "Left",
             "right": "Right", "down": "Down", "up": "Up"}
_KEYSYMS = {code: (_TK_NAMES.get(key) or (key.upper() if key[0] == "f" and len(key) > 1 else key))
            for key, code in _KEY_CODES.items()}
_KEYSYMS.update({0x34: "Return", 0x4C: "Return", 0x38: "Shift_L", 0x3C: "Shift_R", 0x3B: "Control_L",
                 0x3E: "Control_R", 0x3A: "Alt_L", 0x3D: "Alt_R", 0x37: "Meta_L", 0x36: "Meta_R"})
_MENU_KEYS = {"enter": "\r", "tab": "\t", "space": " ", "esc": "\x1b", "delete": "", "home": "",
              "end": "", "pageup": "", "pagedown": "", "left": "", "right": "",
              "up": "", "down": ""}


# ---- pure helpers ----

def ns_to_top_left(frame, primary_height):
    """An AppKit frame (x, y from the bottom-left corner of the main display, width, height) as
    (left, top, width, height) in top-left points.

    >>> ns_to_top_left((0, 0, 1800, 1169), 1169)
    (0, 0, 1800, 1169)
    >>> ns_to_top_left((-1920, 1169, 1920, 1080), 1169)
    (-1920, -1080, 1920, 1080)
    """
    x, y, width, height = frame
    return int(round(x)), int(round(primary_height - (y + height))), int(round(width)), int(round(height))


def top_left_to_ns(rect, primary_height):
    """(left, top, width, height) in top-left points as an AppKit frame ((x, y), (width, height)).

    >>> top_left_to_ns((100, 0, 300, 40), 1169)
    ((100, 1129), (300, 40))
    >>> top_left_to_ns(ns_to_top_left((-1920, 1169, 1920, 1080), 1169), 1169)
    ((-1920, 1169), (1920, 1080))
    """
    left, top, width, height = rect
    return (left, primary_height - (top + height)), (width, height)


def union(screens):
    """(left, top, width, height) around all the screens given as (left, top, width, height, ...).

    >>> union([(0, 0, 1800, 1169, 2.0), (-1920, -1080, 1920, 1080, 1.0)])
    (-1920, -1080, 3720, 2249)
    """
    left = min(s[0] for s in screens)
    top = min(s[1] for s in screens)
    right = max(s[0] + s[2] for s in screens)
    bottom = max(s[1] + s[3] for s in screens)
    return left, top, right - left, bottom - top


def screen_for(rect, screens):
    """The screen (left, top, width, height, scale) that holds the most of rect, or the first.

    >>> screens = [(0, 0, 1800, 1169, 2.0), (-1920, -1080, 1920, 1080, 1.0)]
    >>> screen_for((-500, -300, -100, -100), screens)[4], screen_for((10, 10, 50, 50), screens)[4]
    (1.0, 2.0)
    >>> screen_for((9000, 9000, 9010, 9010), screens)[4]
    2.0
    """
    def overlap(screen):
        left, top, width, height = screen[:4]
        w = min(rect[2], left + width) - max(rect[0], left)
        h = min(rect[3], top + height) - max(rect[1], top)
        return max(0, w) * max(0, h)
    best = max(screens, key=overlap)
    return best if overlap(best) > 0 else screens[0]


def pixels(rect, scale):
    """(width, height) in pixels of a (left, top, right, bottom) point rect on a screen of that scale.

    >>> pixels((10, 20, 330, 260), 2.0), pixels((10, 20, 330, 260), 1.0)
    ((640, 480), (320, 240))
    """
    return int(round((rect[2] - rect[0]) * scale)), int(round((rect[3] - rect[1]) * scale))


def bounds_rect(bounds):
    """A CGWindowList bounds dict as (left, top, right, bottom).

    >>> bounds_rect({"X": 10.0, "Y": 20.0, "Width": 300.0, "Height": 200.0})
    [10, 20, 310, 220]
    """
    left, top = int(round(float(bounds.get("X", 0)))), int(round(float(bounds.get("Y", 0))))
    return [left, top, left + int(round(float(bounds.get("Width", 0)))),
            top + int(round(float(bounds.get("Height", 0))))]


def combo_codes(combo):
    """(Carbon modifier flags, virtual key code) for a combo string.

    >>> combo_codes("ctrl+alt+a")
    (6144, 0)
    >>> combo_codes("ctrl+alt+shift+f9")
    (6656, 101)
    >>> combo_codes("cmd+pageup"), combo_codes("ctrl+7")
    ((256, 116), (4096, 26))
    >>> combo_codes("ctrl+f24")
    Traceback (most recent call last):
    ...
    ValueError: 'ctrl+f24' uses a key a Mac keyboard doesn't have
    """
    mods, key = core.parse_hotkey(combo)
    if key not in _KEY_CODES:
        raise ValueError(f"{combo!r} uses a key a Mac keyboard doesn't have")
    flags = 0
    for mod in mods:
        flags |= _CARBON_MODS[mod]
    return flags, _KEY_CODES[key]


def keysym_for(keysym, keycode, state):
    """The keysym a key press in the Change window stands for: Tk's own when the app can use it;
    while Option is held (it makes letters into symbols), the key's own name from the virtual key
    code Tk keeps in the top byte of the keycode.

    >>> keysym_for("a", 97, 0), keysym_for("aring", 0, OPTION_STATE), keysym_for("aring", 0, 0)
    ('a', 'a', 'aring')
    >>> keysym_for("trademark", (0x02 << 24) | 0x2122, OPTION_STATE | 0x4)
    'd'
    >>> keysym_for("F3", 0x63 << 24, OPTION_STATE), keysym_for("Alt_L", 0x3A << 24, OPTION_STATE)
    ('F3', 'Alt_L')
    """
    if not state & OPTION_STATE or core.modifier_for_keysym(keysym) or core.key_for_keysym(keysym):
        return keysym
    return _KEYSYMS.get((keycode >> 24) & 0xFF, keysym)


def key_equivalent(shown):
    """A menu row's shortcut as AppKit draws it: (key equivalent, modifier mask), or None when
    shown isn't a shortcut.

    >>> key_equivalent("Control+Option+V") == ("v", (1 << 18) | (1 << 19))
    True
    >>> key_equivalent("Control+Option+Shift+F3")[0] == "\\uf706", key_equivalent("Off")
    (True, None)
    """
    try:
        mods, key = core.parse_hotkey(shown)
    except ValueError:
        return None
    if len(key) == 1:
        char = key
    elif key in _MENU_KEYS:
        char = _MENU_KEYS[key]
    else:
        char = chr(0xF703 + int(key[1:]))  # NSF1FunctionKey is 0xF704
    mask = 0
    for mod in mods:
        mask |= _EVENT_FLAGS[mod]
    return char, mask


def launch_agent_label(name):
    """The LaunchAgent label for the autostart entry called name: the bundle id, and the copy's
    name after it for a copy that isn't the main one.

    >>> launch_agent_label("Jacked Magic Snipper"), launch_agent_label("Jacked Magic Snipper (selftest)")
    ('com.jackmd.jackedmagicsnipper', 'com.jackmd.jackedmagicsnipper.selftest')
    """
    found = re.search(r"\(([^)]*)\)\s*$", name)
    suffix = _slug(found.group(1)).lower() if found else ""
    return f"{BUNDLE_ID}.{suffix}" if suffix else BUNDLE_ID


def _slug(name):
    """A lock or event name made safe for a file name.

    >>> _slug("Local\\\\jacked-magic-snipper-main-show"), _slug("a b/c")
    ('jacked-magic-snipper-main-show', 'a-b-c')
    """
    return re.sub(r"[^A-Za-z0-9_.-]", "-", name.split("\\")[-1])[:80]


def menu_glyph(watching=False, size=36):
    """The menu bar icon: black crop corners on clear (macOS tints it to fit the bar); the watching
    one has a dot. 36 pixels makes 18 points on a Retina screen.

    >>> glyph = menu_glyph()
    >>> glyph.size, glyph.getpixel((0, 0)), glyph.getpixel((6, 6))[3], menu_glyph(True).getpixel((27, 27))[3]
    ((36, 36), (0, 0, 0, 0), 255, 255)
    """
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    k = size / 36
    margin, arm, width = 4 * k, 11 * k, 3 * k
    for x, y, dx, dy in ((margin, margin, 1, 1), (size - margin, margin, -1, 1),
                         (margin, size - margin, 1, -1), (size - margin, size - margin, -1, -1)):
        draw.rectangle([min(x, x + dx * arm), min(y, y + dy * width), max(x, x + dx * arm), max(y, y + dy * width)],
                       fill="black")
        draw.rectangle([min(x, x + dx * width), min(y, y + dy * arm), max(x, x + dx * width), max(y, y + dy * arm)],
                       fill="black")
    if watching:
        draw.ellipse((20 * k, 20 * k, 34 * k, 34 * k), fill="black")
    return img


# ---- the screen ----

def set_dpi_aware():
    """Nothing to do: macOS gives every app points, and pictures in pixels."""


def set_app_id(app_id):
    """Nothing to do: the bundle id names the app."""


def system_dpi():
    """72: on a Mac, Tk's scaling stays 1.0 (one point is one point) and macOS does the rest.

    >>> system_dpi()
    72
    """
    return 72


def _screens():
    """[(left, top, width, height, scale)] of each display in top-left points, the main one first."""
    from AppKit import NSScreen
    screens = list(NSScreen.screens())
    primary_height = float(screens[0].frame().size.height)
    out = []
    for screen in screens:
        frame = screen.frame()
        rect = ns_to_top_left((frame.origin.x, frame.origin.y, frame.size.width, frame.size.height), primary_height)
        out.append((*rect, float(screen.backingScaleFactor())))
    return out


def _primary_height():
    from AppKit import NSScreen
    return float(NSScreen.screens()[0].frame().size.height)


def virtual_screen():
    """(left, top, width, height) of all displays together."""
    return union(_screens())


def primary_size():
    """(width, height) of the display with the menu bar."""
    return tuple(_screens()[0][2:4])


def overlay_screens():
    """Each display on its own: a borderless window can't span displays on a Mac."""
    return _screens()


def pixel_size(rect):
    """The size in pixels of a grab of rect: its points times its display's scale."""
    return pixels(rect, screen_for(rect, _screens())[4])


_last_grab = {}  # the last picture grab made, with screencapture's own PNG of it for the clipboard


def _png_bytes(img):
    buffer = io.BytesIO()
    dpi = img.info.get("dpi")
    img.save(buffer, "PNG", **({"dpi": dpi} if dpi else {}))
    return buffer.getvalue()


def grab(bbox=None):
    """A picture of rect bbox (in points), or of all displays, in pixels, saying its dpi. Raises
    core.PermissionNeeded("screen") without Screen Recording (screencapture would ask)."""
    import Quartz
    if not Quartz.CGPreflightScreenCaptureAccess():
        raise core.PermissionNeeded("screen")
    if bbox is None:
        left, top, width, height = virtual_screen()
    else:
        left, top, right, bottom = (int(v) for v in bbox)
        width, height = right - left, bottom - top
    fd, path = tempfile.mkstemp(prefix="snipper-grab-", suffix=".png")
    os.close(fd)
    try:
        done = subprocess.run(["/usr/sbin/screencapture", "-x", "-t", "png", "-R", f"{left},{top},{width},{height}",
                               path], capture_output=True, timeout=30)
        data = Path(path).read_bytes()
    finally:
        Path(path).unlink(missing_ok=True)
    if done.returncode != 0 or not data:
        raise OSError(f"screencapture failed ({done.returncode}): {done.stderr.decode(errors='replace')[:200]}")
    img = Image.open(io.BytesIO(data))
    img.load()
    scale = img.width / width if width else 1.0
    said = img.info.get("dpi")
    if not said or abs(float(said[0]) - 72 * scale) > 1:
        data = None  # it doesn't say its own size right: the clipboard gets a PNG made here instead
    img.info["dpi"] = (72 * scale, 72 * scale)
    _last_grab.clear()
    _last_grab.update(image=img, png=data)
    return img


# ---- the clipboard ----

def _nsdata(data):
    from Foundation import NSData
    return NSData.dataWithBytes_length_(data, len(data))


def image_to_clipboard(img):
    """Put the image on the clipboard as a PNG and a TIFF, both saying its dpi, so it pastes at the
    size it had on the screen."""
    from AppKit import (NSBitmapImageRep, NSPasteboard, NSPasteboardItem, NSPasteboardTypePNG,
                        NSPasteboardTypeTIFF)
    png = _last_grab.get("png") if _last_grab.get("image") is img and _last_grab.get("png") else _png_bytes(img)
    data = _nsdata(png)
    rep = NSBitmapImageRep.imageRepWithData_(data)
    item = NSPasteboardItem.alloc().init()
    item.setData_forType_(data, NSPasteboardTypePNG)
    if rep is not None:
        item.setData_forType_(rep.TIFFRepresentation(), NSPasteboardTypeTIFF)
    board = NSPasteboard.generalPasteboard()
    board.clearContents()
    if not board.writeObjects_([item]):
        raise OSError("the clipboard refused the picture")


def text_to_clipboard(text):
    """Replace the clipboard with plain text."""
    from AppKit import NSPasteboard, NSPasteboardTypeString
    board = NSPasteboard.generalPasteboard()
    board.clearContents()
    if not board.setString_forType_(text, NSPasteboardTypeString):
        raise OSError("the clipboard refused the text")


def clipboard_text():
    """The clipboard's plain text, or None when it holds none."""
    from AppKit import NSPasteboard, NSPasteboardTypeString
    text = NSPasteboard.generalPasteboard().stringForType_(NSPasteboardTypeString)
    return None if text is None else str(text)


def clipboard_image_size():
    """(width, height) in pixels of the clipboard's picture, or None when it holds none."""
    from AppKit import NSPasteboard, NSPasteboardTypePNG, NSPasteboardTypeTIFF
    board = NSPasteboard.generalPasteboard()
    data = board.dataForType_(NSPasteboardTypePNG) or board.dataForType_(NSPasteboardTypeTIFF)
    if data is None:
        return None
    try:
        with Image.open(io.BytesIO(bytes(data))) as picture:
            return picture.size
    except OSError:
        return None


def clear_clipboard():
    """Empty the clipboard."""
    from AppKit import NSPasteboard
    NSPasteboard.generalPasteboard().clearContents()


# ---- windows ----

_bundle_ids = {}


def _bundle_id(pid):
    if pid not in _bundle_ids:
        from AppKit import NSRunningApplication
        running = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        found = running.bundleIdentifier() if running is not None else None
        _bundle_ids[pid] = str(found) if found else None
    return _bundle_ids[pid]


def _window_list(on_screen=True):
    import Quartz
    options = Quartz.kCGWindowListExcludeDesktopElements | (
        Quartz.kCGWindowListOptionOnScreenOnly if on_screen else Quartz.kCGWindowListOptionAll)
    return Quartz.CGWindowListCopyWindowInfo(options, Quartz.kCGNullWindowID) or []


def _info(entry):
    """window_at's shape (plus the owner's pid) for a CGWindowList entry, or None when it isn't an
    ordinary window: another layer (the Dock, the menu bar, panels), see-through, or tiny."""
    if int(entry.get("kCGWindowLayer", 0)) != 0 or float(entry.get("kCGWindowAlpha", 1.0)) <= 0:
        return None
    rect = bounds_rect(entry.get("kCGWindowBounds") or {})
    if rect[2] - rect[0] < 20 or rect[3] - rect[1] < 20:
        return None
    pid = int(entry.get("kCGWindowOwnerPID", 0))
    owner = str(entry.get("kCGWindowOwnerName") or "")
    return {"exe": owner, "cls": _bundle_id(pid) or owner, "title": str(entry.get("kCGWindowName") or ""),
            "rect": rect, "id": int(entry.get("kCGWindowNumber", 0)), "pid": pid}


def _windows(on_screen=True):
    return [info for info in map(_info, _window_list(on_screen)) if info]


def window_at(x, y):
    """The window under a point (the top ordinary window there): its app, bundle id as class, title
    (empty for other apps' windows without Screen Recording), rect and id."""
    for info in _windows():
        left, top, right, bottom = info["rect"]
        if left <= x < right and top <= y < bottom:
            return info
    return None


def find_window(target, exclude=()):
    """The window a paste should go to now (see core.choose_window), or None.

    >>> find_window({"exe": "No Such App", "cls": "com.example.nosuchapp", "title": "", "id": None}) is None
    True
    """
    if not target or not target.get("cls"):
        return None
    kind = [w for w in _windows() if core.same_window_kind(w, target)]
    saved = target.get("id")
    if saved and all(w["id"] != saved for w in kind):  # minimized, or on another Space
        hidden = next((w for w in _windows(on_screen=False) if w["id"] == saved), None)
        if hidden is not None and core.same_window_kind(hidden, target):
            kind.insert(0, hidden)
    return core.choose_window(kind, target, exclude=set(exclude))


def _front_window():
    """The top ordinary window on the screen: the one that has the keyboard, near enough (the
    window server's own order, which needs no event processing in this app to be current)."""
    windows = _windows()
    return windows[0] if windows else None


def foreground_window():
    """The id of the window in front."""
    front = _front_window()
    return front["id"] if front else None


def _nswindow_numbered(number):
    from AppKit import NSApplication
    return next((w for w in NSApplication.sharedApplication().windows() if int(w.windowNumber()) == number), None)


def _ax_trusted():
    try:
        import ApplicationServices
        return bool(ApplicationServices.AXIsProcessTrusted())
    except ImportError:
        lib = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
        lib.AXIsProcessTrusted.restype = ctypes.c_bool
        return bool(lib.AXIsProcessTrusted())


def _ax_window(pid, number):
    """The Accessibility element of another app's window with that window number, or None."""
    import objc
    import ApplicationServices as AX
    app = AX.AXUIElementCreateApplication(pid)
    error, windows = AX.AXUIElementCopyAttributeValue(app, AX.kAXWindowsAttribute, None)
    if error or not windows:
        return app, None
    lib = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
    get_window = lib._AXUIElementGetWindow
    get_window.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
    for window in windows:
        found = ctypes.c_uint32(0)
        if get_window(ctypes.c_void_p(objc.pyobjc_id(window)), ctypes.byref(found)) == 0 and found.value == number:
            return app, window
    return app, None


def activate(window, timeout=1.0):
    """Bring the window to the front (out of the Dock when minimized); True once it's the top
    window, within timeout seconds. Another app's window is raised through Accessibility."""
    from AppKit import NSApplicationActivateAllWindows, NSApplicationActivateIgnoringOtherApps, NSRunningApplication
    number = window["id"]
    pid = window.get("pid") or next((w["pid"] for w in _windows(on_screen=False) if w["id"] == number), None)
    if pid is None:
        return False
    if pid == os.getpid():
        nswindow = _nswindow_numbered(number)
        if nswindow is None:
            return False
        if nswindow.isMiniaturized():
            nswindow.deminiaturize_(None)
        NSRunningApplication.currentApplication().activateWithOptions_(  # all its windows, like a Dock click
            NSApplicationActivateIgnoringOtherApps | NSApplicationActivateAllWindows)
        nswindow.makeKeyAndOrderFront_(None)
        nswindow.orderFrontRegardless()
    else:
        running = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if running is None:
            return False
        if running.isHidden():
            running.unhide()
        if _ax_trusted():
            try:
                import ApplicationServices as AX
                app, element = _ax_window(pid, number)
                if element is not None:
                    AX.AXUIElementSetAttributeValue(element, AX.kAXMinimizedAttribute, False)
                    AX.AXUIElementPerformAction(element, AX.kAXRaiseAction)
                AX.AXUIElementSetAttributeValue(app, AX.kAXFrontmostAttribute, True)
            except Exception:
                log.error(traceback.format_exc())
        running.activateWithOptions_(NSApplicationActivateIgnoringOtherApps)
    deadline = time.time() + timeout
    while foreground_window() != number:
        if time.time() > deadline:
            return False
        time.sleep(0.02)
    return True


def tk_window_id(toplevel):
    """A Tk toplevel's window number. Tk's NSWindow subclass keeps the toplevel's X id (what
    wm frame names) as its tkWindow."""
    from AppKit import NSApplication
    wanted = int(toplevel.wm_frame(), 16)
    for window in NSApplication.sharedApplication().windows():
        if window.respondsToSelector_("tkWindow") and int(window.tkWindow()) == wanted:
            return int(window.windowNumber())
    return None


def _nswindow(toplevel):
    number = tk_window_id(toplevel)
    return None if number is None else _nswindow_numbered(number)


def own_window_class():
    """The class window_at gives this app's windows: its bundle id (or its name, unbundled)."""
    from AppKit import NSRunningApplication
    return _bundle_id(os.getpid()) or str(NSRunningApplication.currentApplication().localizedName() or "")


# ---- keys and the mouse ----

def modifiers_down():
    """True while Control, Option, Shift, Command or Return is held."""
    import Quartz
    from AppKit import NSEvent
    if int(NSEvent.modifierFlags()) & sum(_EVENT_FLAGS.values()):
        return True
    return any(Quartz.CGEventSourceKeyState(Quartz.kCGEventSourceStateCombinedSessionState, code)
               for code in (0x24, 0x4C))


def buttons_down():
    """True while a mouse button is held."""
    from AppKit import NSEvent
    return int(NSEvent.pressedMouseButtons()) != 0


def _post(events):
    import Quartz
    for event in events:
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)


def _keys(code, flags):
    """A key's down and up events from a private source, so keys the person holds don't mix in."""
    import Quartz
    source = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStatePrivate)
    events = []
    for down in (True, False):
        event = Quartz.CGEventCreateKeyboardEvent(source, code, down)
        Quartz.CGEventSetFlags(event, flags)
        events.append(event)
    return events


def _press(code, flags=0):
    """Send one key to the app in front. Refused (False) without Accessibility (macOS would drop it)
    or when no window is in front to take it."""
    if not _ax_trusted() or _front_window() is None:
        return False
    _post(_keys(code, flags))
    return True


def press_paste():
    """Send Command+V to whatever has focus; False when that was refused."""
    return _press(_KEY_CODES["v"], _EVENT_FLAGS["cmd"])


def press_enter():
    """Send Return to whatever has focus; False when that was refused."""
    return _press(_KEY_CODES["enter"])


def click(x, y):
    """Left-click at (x, y). Refused (False) without Accessibility, or when the window under the
    point isn't the app in front's. The move, the press and the release each carry the point, and
    the person's mouse is cut off from the cursor while they go in, so nothing can pull the click
    elsewhere."""
    import Quartz
    if not _ax_trusted():
        return False
    under, front = window_at(x, y), _front_window()
    if under is None or front is None or under["pid"] != front["pid"]:
        return False
    source = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStatePrivate)
    point = Quartz.CGPointMake(x, y)
    events = []
    for kind in (Quartz.kCGEventMouseMoved, Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp):
        event = Quartz.CGEventCreateMouseEvent(source, kind, point, Quartz.kCGMouseButtonLeft)
        if kind != Quartz.kCGEventMouseMoved:
            Quartz.CGEventSetIntegerValueField(event, Quartz.kCGMouseEventClickState, 1)
        events.append(event)
    Quartz.CGAssociateMouseAndMouseCursorPosition(False)
    try:
        _post(events)
    finally:
        Quartz.CGAssociateMouseAndMouseCursorPosition(True)
    return True


def cursor():
    """Where the mouse is, in points."""
    import Quartz
    where = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
    return int(round(where.x)), int(round(where.y))


def set_cursor(x, y):
    """Move the mouse without clicking."""
    import Quartz
    Quartz.CGWarpMouseCursorPosition(Quartz.CGPointMake(x, y))
    Quartz.CGAssociateMouseAndMouseCursorPosition(True)


def beep():
    """The system's alert sound."""
    from AppKit import NSBeep
    NSBeep()


def flash(rect, text=None):
    """A see-through panel that never takes focus or clicks: plain white over rect, or a small card
    of text centered on it. Returns it, as the handle."""
    from AppKit import (NSBackingStoreBuffered, NSColor, NSFont, NSMakeRect, NSPanel, NSTextAlignmentCenter,
                        NSTextField, NSWindowCollectionBehaviorCanJoinAllSpaces, NSWindowStyleMaskBorderless,
                        NSWindowStyleMaskNonactivatingPanel)
    left, top, right, bottom = rect
    if text is None:
        frame = (left, top, right - left, bottom - top)
    else:
        width, height = 380, 56
        frame = ((left + right - width) // 2, (top + bottom - height) // 2, width, height)
    (x, y), (w, h) = top_left_to_ns(frame, _primary_height())
    panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
        NSMakeRect(x, y, w, h), NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel,
        NSBackingStoreBuffered, False)
    panel.setReleasedWhenClosed_(False)
    panel.setLevel_(FLASH_LEVEL)
    panel.setIgnoresMouseEvents_(True)
    panel.setHasShadow_(False)
    panel.setCollectionBehavior_(NSWindowCollectionBehaviorCanJoinAllSpaces)
    if text is None:
        panel.setBackgroundColor_(NSColor.whiteColor())
        panel.setAlphaValue_(110 / 255)
    else:
        panel.setBackgroundColor_(NSColor.windowBackgroundColor())
        panel.setAlphaValue_(240 / 255)
        label = NSTextField.labelWithString_(text)
        label.setFont_(NSFont.boldSystemFontOfSize_(15))
        label.setAlignment_(NSTextAlignmentCenter)
        label.setFrame_(NSMakeRect(8, (h - 22) / 2, w - 16, 22))
        panel.contentView().addSubview_(label)
    panel.orderFrontRegardless()
    return panel


def unflash(handle):
    """Take a flash down."""
    if handle is not None:
        handle.orderOut_(None)
        handle.close()


def alert(text, title):
    """A warning box from its own process, so the caller carries on."""
    script = ["-e", "on run argv", "-e", "display alert (item 1 of argv) message (item 2 of argv) as warning",
              "-e", "end run"]
    subprocess.Popen(["/usr/bin/osascript", *script, title, text], stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL)


def open_folder(path):
    """Show a folder in the Finder (made first if it isn't there yet)."""
    Path(path).mkdir(parents=True, exist_ok=True)
    subprocess.Popen(["/usr/bin/open", str(path)])


# ---- reading text ----

_ocr_lock = threading.Lock()  # one reader at a time: the warm-up and a real read must not both prepare it


def _read_png(png):
    import objc
    import Vision
    from Foundation import NSDictionary
    with objc.autorelease_pool():
        # a Python {} for the options raises "key does not exist"; an NSDictionary works
        handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(_nsdata(png), NSDictionary.dictionary())
        request = Vision.VNRecognizeTextRequest.alloc().init()
        request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
        request.setUsesLanguageCorrection_(True)
        ok, error = handler.performRequests_error_([request], None)
        if not ok:
            raise core.OcrUnavailable(f"the macOS text reader failed: {error}")
        lines = []
        for found in request.results() or []:
            best = found.topCandidates_(1)
            if best:
                box = found.boundingBox()  # 0 to 1, from the bottom-left
                lines.append((round(1 - (box.origin.y + box.size.height), 4), round(box.origin.x, 4),
                              str(best[0].string())))
        return core.join_lines(lines)


def _read_on_helper(png, seconds):
    done = {}

    def work():
        with _ocr_lock:
            try:
                done["text"] = _read_png(png)
            except BaseException as error:
                done["error"] = error
    worker = threading.Thread(target=work, name="snipper-ocr", daemon=True)
    worker.start()
    worker.join(seconds)
    if worker.is_alive():
        raise core.OcrUnavailable("the macOS text reader didn't answer.")
    if "error" in done:
        raise done["error"]
    return done["text"]


def ocr(img):
    """The words in a PIL image, lines top to bottom, through macOS's own text reader (Vision).
    Raises core.OcrUnavailable with a plain reason when it can't read. The first read on a
    computer waits while macOS prepares the reader (warm_up starts that early)."""
    factor = core.ocr_scale(img.width, img.height, 16000)
    if factor != 1:
        img = img.resize((max(1, round(img.width * factor)), max(1, round(img.height * factor))),
                         Image.Resampling.LANCZOS)
    return _read_on_helper(_png_bytes(img.convert("RGB")), 60)


def warm_up():
    """Read a small picture on a helper thread, so the first Copy as text doesn't wait for macOS to
    prepare its reader (about 25 seconds the first time on each computer)."""
    def work():
        try:
            _read_on_helper(_png_bytes(Image.new("RGB", (64, 32), "white")), 90)
        except Exception:
            log.info("text reader warm-up failed: " + traceback.format_exc().strip().splitlines()[-1])
    threading.Thread(target=work, name="snipper-ocr-warm", daemon=True).start()


# ---- hotkeys and the menu bar icon ----

_target_class = []


def _menu_target(callback):
    """An object a menu item can call: NSMenuItem holds its target weakly, so the Tray keeps it."""
    if not _target_class:
        from Foundation import NSObject

        class SnipperMenuTarget(NSObject):
            def fire_(self, sender):
                try:
                    self.callback(str(sender.representedObject()))
                except Exception:
                    log.error(traceback.format_exc())
        _target_class.append(SnipperMenuTarget)
    target = _target_class[0].alloc().init()
    target.callback = callback
    return target


class Tray:
    """The menu bar icon: a click opens its menu, whose first row opens the window. Made on the
    main thread, which delivers its clicks."""

    def __init__(self, on_action, menu, tooltip, class_name, icon):
        from AppKit import NSStatusBar, NSVariableStatusItemLength
        self.on_action = on_action
        self.items = []
        self.icon = self.tooltip = None
        self._target = _menu_target(self._chosen)
        self.item = NSStatusBar.systemStatusBar().statusItemWithLength_(NSVariableStatusItemLength)
        self.menu = None
        self.set_state(icon, tooltip)
        self.set_menu(menu)
        self.added = self.item is not None and self.item.button() is not None

    def _chosen(self, action):
        self.on_action(action)

    def set_state(self, icon=None, tooltip=None):
        """Swap the icon (a make_icon path) and or the tooltip; the watching icon is tinted red."""
        from AppKit import NSColor, NSImage
        button = self.item.button()
        if icon is not None:
            image = NSImage.alloc().initWithContentsOfFile_(str(icon))
            if image is not None:
                image.setSize_((18, 18))
                image.setTemplate_(True)
                button.setImage_(image)
            button.setContentTintColor_(NSColor.systemRedColor() if Path(icon).name == WATCH_GLYPH_FILE else None)
            self.icon = str(icon)
        if tooltip is not None:
            button.setToolTip_(tooltip)
            self.tooltip = tooltip

    def set_menu(self, menu):
        """Replace the menu: (label, action) rows, None for a separator. A shortcut after a tab in a
        label is drawn the Mac way, on the right."""
        from AppKit import NSMenu, NSMenuItem
        items, cid = [], 0
        built = NSMenu.alloc().initWithTitle_("Jacked Magic Snipper")
        built.setAutoenablesItems_(False)
        for row in menu:
            if row is None:
                items.append((None, None, None))
                built.addItem_(NSMenuItem.separatorItem())
                continue
            cid += 1
            text, action = row
            label, _, shown = text.partition("\t")
            keys = key_equivalent(shown) if shown else None
            entry = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(label if keys else text.replace("\t", "  "),
                                                                            "fire:", keys[0] if keys else "")
            if keys:
                entry.setKeyEquivalentModifierMask_(keys[1])
            entry.setTarget_(self._target)
            entry.setRepresentedObject_(action)
            entry.setTag_(cid)
            built.addItem_(entry)
            items.append((cid, text, action))
        self.item.setMenu_(built)
        self.menu, self.items = built, items

    def remove(self):
        from AppKit import NSStatusBar
        if self.item is not None:
            NSStatusBar.systemStatusBar().removeStatusItem_(self.item)
            self.item = None
        self.added = False

    def fake_click(self):
        """Choose the menu's first row (open the window), as the self-test's stand-in for a person."""
        self.menu.performActionForItemAtIndex_(0)


class Hotkeys:
    """The global hotkeys (Carbon's, which need no permission) and the menu bar icon, all on the
    main thread: Tk's event loop delivers both. Use start_hotkeys()."""

    def __init__(self, on_action):
        self.on_action = on_action
        self.failed = []
        self.tray = None
        self._held = {}  # action -> (hotkey ref, handler id)
        self._combos = {}

    def _register(self, action, combo):
        """Register combo for action; a plain reason when that can't be done."""
        try:
            mods, code = combo_codes(combo)
        except ValueError:
            return f'"{combo}" is not a shortcut this app can use.'
        import quickmachotkey as q
        from quickmachotkey._MinimalHIToolbox import GetEventDispatcherTarget, RegisterEventHotKey
        q.registrationCounter += 1
        hid = q.registrationCounter
        q.hotKeyHandlers[hid] = lambda: self._pressed(action)
        status, ref = RegisterEventHotKey(code, mods, (q._QMHK, hid), GetEventDispatcherTarget(), 0, None)
        if status != 0 or ref is None:  # -9878: someone holds it already
            q.hotKeyHandlers.pop(hid, None)
            return core.taken_message([combo])
        self._held[action] = (ref, hid)
        self._combos[action] = combo
        return None

    def _release(self, held):
        import quickmachotkey as q
        from quickmachotkey._MinimalHIToolbox import UnregisterEventHotKey
        ref, hid = held
        UnregisterEventHotKey(ref)
        q.hotKeyHandlers.pop(hid, None)

    def _pressed(self, action):
        try:
            self.on_action(action)
        except Exception:
            log.error(traceback.format_exc())

    def rebind(self, action, combo, timeout=2.0):
        """Move action to combo ("" turns it off): the new one first, the old one goes only once it
        holds. None when done; a plain reason when not (the old one stays)."""
        old = self._held.get(action)
        if not combo:
            if old is not None:
                self._release(self._held.pop(action))
                self._combos.pop(action, None)
            return None
        if old is not None and self._combos.get(action) == combo:
            return None
        problem = self._register(action, combo)
        if problem:
            return problem
        if old is not None:
            self._release(old)
        return None

    def fake(self, action):
        """Deliver that action's hotkey as if it were pressed (only while it's registered)."""
        if action in self._held:
            self.on_action(action)

    def stop(self, timeout=2.0):
        """Let the hotkeys go and take the menu bar icon down."""
        for held in list(self._held.values()):
            try:
                self._release(held)
            except Exception:
                log.error(traceback.format_exc())
        self._held.clear()
        if self.tray is not None:
            self.tray.remove()


def start_hotkeys(bindings, on_action, tray=None, timeout=5.0):
    """Register the hotkeys and put up the menu bar icon; call it on Tk's thread."""
    hotkeys = Hotkeys(on_action)
    for action, combo in bindings:
        if hotkeys._register(action, combo):
            hotkeys.failed.append(combo)
    if tray:
        try:
            hotkeys.tray = Tray(on_action, **tray)
        except Exception:
            log.error(traceback.format_exc())
    return hotkeys


# ---- one copy at a time ----

_held_locks = []  # the lock files this process holds, open for as long as it lives


def _runtime_dir():
    return Path(os.environ.get("TMPDIR") or tempfile.gettempdir())


def claim_instance(name):
    r"""Take the named lock (a locked file in the user's temporary folder); False when another
    copy already holds it.

    >>> import os
    >>> name = f"Local\\jacked-magic-snipper-doctest-{os.getpid()}"
    >>> claim_instance(name), claim_instance(name)
    (True, False)
    """
    fd = os.open(_runtime_dir() / f"{_slug(name)}.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return False
    _held_locks.append(fd)
    return True


def _socket_path(name):
    return str(_runtime_dir() / f"{_slug(name)}.sock")


def signal_show(name):
    r"""Ask the copy serving the named socket to open its window; False when none serves it.

    >>> import os, threading
    >>> name = f"Local\\jacked-magic-snipper-doctest-{os.getpid()}-show"
    >>> signal_show(name)
    False
    >>> shown = threading.Event()
    >>> serve_show(name, shown.set)
    True
    >>> signal_show(name), shown.wait(2)
    (True, True)
    """
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    client.settimeout(2)
    try:
        client.connect(_socket_path(name))
        client.sendall(b"show")
        return True
    except OSError:
        return False
    finally:
        client.close()


def serve_show(name, on_show):
    """Listen on the named socket and call on_show() (on a helper thread) each time someone signals.
    False when another copy serves it already."""
    path = _socket_path(name)
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        probe.connect(path)  # says nothing: a live server only shows its window for b"show"
        probe.close()
        return False
    except OSError:
        probe.close()
    Path(path).unlink(missing_ok=True)  # left by a copy that didn't get to clean up
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        server.bind(path)
        server.listen(4)
    except OSError:
        server.close()
        return False

    def serve():
        while True:
            try:
                conn, _ = server.accept()
            except OSError:
                return
            with conn:
                conn.settimeout(2)
                try:
                    said = conn.recv(16)
                except OSError:
                    said = b""
            if said == b"show":
                on_show()
    threading.Thread(target=serve, name="snipper-show", daemon=True).start()
    return True


# ---- the icon ----

def make_icon(folder, watching=False):
    """The menu bar icon (with watching, the one with a dot) as a PNG in folder, written once; returns
    its path. The app's own icon is in its bundle.

    >>> import tempfile
    >>> folder = tempfile.mkdtemp()
    >>> plain, dotted = make_icon(folder), make_icon(folder, watching=True)
    >>> plain.name, dotted.name, plain.read_bytes() != dotted.read_bytes()
    ('snipper-menubar.png', 'snipper-menubar-watch.png', True)
    """
    path = Path(folder) / (WATCH_GLYPH_FILE if watching else GLYPH_FILE)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        menu_glyph(watching).save(path, "PNG", dpi=(144, 144))
    return path


def window_icon(root, path):
    """Nothing to do: a Mac app's windows don't carry an icon."""


def promote_tray_icon(tooltip):
    """Nothing to do: the menu bar shows every icon."""
    return True


# ---- starting at sign-in ----

def _agent_path(name):
    return Path.home() / "Library" / "LaunchAgents" / f"{launch_agent_label(name)}.plist"


def autostart(enabled, name, args=None):
    """Start the app at sign-in or stop doing so: a LaunchAgent named for name (see
    launch_agent_label) that runs args. macOS loads it at the next sign-in. True when that took."""
    path = _agent_path(name)
    try:
        if enabled:
            path.parent.mkdir(parents=True, exist_ok=True)
            agent = {"Label": launch_agent_label(name), "ProgramArguments": [str(a) for a in args],
                     "RunAtLoad": True, "ProcessType": "Interactive", "LimitLoadToSessionType": "Aqua"}
            with open(path, "wb") as f:
                plistlib.dump(agent, f)
        else:
            path.unlink(missing_ok=True)
    except OSError:
        log.error(traceback.format_exc())
        return False
    return autostart_enabled(name) == bool(enabled)


def autostart_enabled(name):
    """True when the LaunchAgent for name is there.

    >>> autostart_enabled("Jacked Magic Snipper (no such copy)")
    False
    """
    return _agent_path(name).exists()


# ---- what the app's windows need to know ----

def tk_started(root, on_quit=None, on_reopen=None):
    """Tk is up: in its first idle moment make this a menu bar app (no Dock icon, no menu bar of its
    own; Tk sets the ordinary policy as it starts), route macOS's quit (also Quit and Reopen after a
    permission changes) and reopen requests, and start preparing the text reader."""
    def accessory():
        from AppKit import NSApplication, NSApplicationActivationPolicyAccessory
        NSApplication.sharedApplication().setActivationPolicy_(NSApplicationActivationPolicyAccessory)
    root.after(0, accessory)
    if on_quit is not None:
        root.createcommand("::tk::mac::Quit", on_quit)
    if on_reopen is not None:
        root.createcommand("::tk::mac::ReopenApplication", on_reopen)
    warm_up()


def permissions():
    """{"screen", "access", "listen"}: whether macOS lets the app copy the screen, click and press
    keys, and watch input. Preflights only: this never makes macOS ask."""
    import Quartz
    return {"screen": bool(Quartz.CGPreflightScreenCaptureAccess()), "access": _ax_trusted(),
            "listen": bool(Quartz.CGPreflightListenEventAccess())}


def request_permission(what):
    """Ask macOS for Screen Recording ("screen") or Accessibility ("access"), then open that page of
    System Settings, since macOS asks only once. True when it's on already."""
    if what == "screen":
        import Quartz
        if Quartz.CGPreflightScreenCaptureAccess():
            return True
        Quartz.CGRequestScreenCaptureAccess()
    elif what == "access":
        if _ax_trusted():
            return True
        import ApplicationServices
        from Foundation import NSDictionary
        ApplicationServices.AXIsProcessTrustedWithOptions(
            NSDictionary.dictionaryWithObject_forKey_(True, ApplicationServices.kAXTrustedCheckOptionPrompt))
    else:
        raise ValueError(f"no permission called {what!r}")
    subprocess.Popen(["/usr/bin/open", SETTINGS_PAGES[what]])
    return False


def overlay_window(top, kind):
    """Before the first map. "pick": a borderless window that can still take keys (Escape), which
    an overrideredirect one can't on a Mac; "show": a see-through borderless one. Returns the
    canvas background color to use (None for "pick")."""
    if kind == "pick":
        top.tk.call("::tk::unsupported::MacWindowStyle", "style", top._w, "plain", "none")
        return None
    top.overrideredirect(True)
    top.attributes("-transparent", True)
    top.configure(bg="systemTransparent")
    return "systemTransparent"


def overlay_shown(top, screen, kind):
    """Map the overlay, then raise its level and only then set its frame: macOS pushes a borderless
    window below the menu bar unless its level is above the bar's when the frame is set. (Tk's
    -topmost would put the level back to 19.) A "pick" window takes the keys; a "show" window lets
    every click through."""
    top.update_idletasks()
    window = _nswindow(top)
    if window is None:
        return
    window.setLevel_(OVERLAY_LEVEL)
    window.setFrame_display_(top_left_to_ns(screen[:4], _primary_height()), True)
    if kind == "show":
        window.setIgnoresMouseEvents_(True)
    else:
        from AppKit import NSApplicationActivateIgnoringOtherApps, NSRunningApplication
        NSRunningApplication.currentApplication().activateWithOptions_(NSApplicationActivateIgnoringOtherApps)
        window.makeKeyAndOrderFront_(None)


def event_keysym(event):
    """The keysym a key press stands for (see keysym_for)."""
    return keysym_for(event.keysym, int(event.keycode), int(event.state))


def _front_app_object():
    from AppKit import NSWorkspace
    return NSWorkspace.sharedWorkspace().frontmostApplication()


def remember_front():
    """The app in front now, unless it's this one: Tk takes the front for every window it shows, so
    it's handed back when the overlay closes."""
    from AppKit import NSApplication
    if NSApplication.sharedApplication().isActive():  # its own word, which can't lag behind
        return None
    front = _front_app_object()
    if front is None or int(front.processIdentifier()) == os.getpid():
        return None
    return front


def return_front(token):
    """Give the front back to the app remember_front named, when this app still has it."""
    from AppKit import NSApplication
    if token is not None and NSApplication.sharedApplication().isActive():
        token.activateWithOptions_(0)


# ---- self-test helpers ----

def front_app():
    """{"pid", "name"} of the app macOS has in front (the self-test's first look)."""
    front = _front_app_object()
    if front is None:
        return {"pid": None, "name": None}
    return {"pid": int(front.processIdentifier()), "name": str(front.bundleIdentifier() or front.localizedName())}


def press_combo(combo, fn=True):
    """Post a real key event for a shortcut (with fn held, as a laptop's F keys need), only while
    this app is in front, so a key a hotkey doesn't catch can only reach this app. False when
    refused."""
    if not _ax_trusted() or front_app()["pid"] != os.getpid():
        return False
    mods, key = core.parse_hotkey(combo)
    flags = sum(_EVENT_FLAGS[m] for m in mods) | (_FN_FLAG if fn and key.startswith("f") and len(key) > 1 else 0)
    _post(_keys(_KEY_CODES[key], flags))
    return True


class watch_clicks:
    """Self-test helper: while open, .presses lists the point of every left-button press a program
    posted (not the person's own), as the window server passed it on: a listen-only event tap on its
    own thread. It needs Accessibility or Input Monitoring; without either it never makes the tap
    (that would make macOS ask), .presses stays empty and .unavailable says why. Use as a `with`."""

    def __init__(self):
        self.presses = []
        self.unavailable = None
        self._loop = None
        self._tap = None
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, name="snipper-click-watch", daemon=True)

    def _callback(self, proxy, kind, event, refcon):
        import Quartz
        if kind == Quartz.kCGEventLeftMouseDown:
            if Quartz.CGEventGetIntegerValueField(event, Quartz.kCGEventSourceUnixProcessID):
                where = Quartz.CGEventGetLocation(event)
                self.presses.append((int(round(where.x)), int(round(where.y))))
        elif kind in (Quartz.kCGEventTapDisabledByTimeout, Quartz.kCGEventTapDisabledByUserInput):
            Quartz.CGEventTapEnable(self._tap, True)
        return event

    def _run(self):
        import Quartz
        try:
            self._tap = Quartz.CGEventTapCreate(
                Quartz.kCGSessionEventTap, Quartz.kCGHeadInsertEventTap, Quartz.kCGEventTapOptionListenOnly,
                Quartz.CGEventMaskBit(Quartz.kCGEventLeftMouseDown), self._callback, None)
            if self._tap is None:
                self.unavailable = "macOS refused the event tap"
                return
            source = Quartz.CFMachPortCreateRunLoopSource(None, self._tap, 0)
            self._loop = Quartz.CFRunLoopGetCurrent()
            Quartz.CFRunLoopAddSource(self._loop, source, Quartz.kCFRunLoopCommonModes)
            Quartz.CGEventTapEnable(self._tap, True)
        finally:
            self._ready.set()
        Quartz.CFRunLoopRun()

    def __enter__(self):
        granted = permissions()
        if not (granted["listen"] or granted["access"]):
            self.unavailable = "Input Monitoring and Accessibility are off"
            return self
        self._thread.start()
        self._ready.wait(2)
        return self

    def __exit__(self, *_exc):
        if self._loop is not None:
            import Quartz
            Quartz.CFRunLoopStop(self._loop)
            self._thread.join(2)
