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
tk.Tk() has run; what __main__ calls before that (default_instance, claim_instance, signal_show,
make_icon) uses no AppKit at all (default_instance reads NSBundle, which is Foundation). PyObjC and
the Carbon hotkey module are imported where they're used, so importing this module (and its
doctests) needs no window server.

Who has the keyboard: foreground_window() asks Accessibility which app and which of its windows
have the keyboard, and answers only when that is also the top ordinary window; a launcher
(Spotlight, Raycast, Alfred), an alert or a sheet makes it None. Without Accessibility it falls back
to the top ordinary window, since nothing that clicks or presses keys works without it anyway.

Keyboard layouts: letters and digits are found by the character the current layout types
(UCKeyTranslate), not by their ANSI position, for the hotkeys, Command+V and the Change window;
the hotkeys are registered again when the input source changes. F keys, arrows and the like keep
their codes, which every layout shares.

idle_seconds() and last_injected(), measured with `--probe idle` (packaging/mac/probes.py) on macOS
26: an event this app posts does reset CGEventSourceSecondsSinceLastEventType(HIDSystemState), but
the counter shows it 130 to 500 ms late, and then counts from no later than the post (it read as if
the event came 5 to 370 ms before it). So the app's rule (a person touched input after time T when
idle_seconds() < now - max(T, last_injected()) - margin) never mistakes our own event for a person's.

Posted keys: the window server takes the flags of the last key event posted as the modifiers held,
so key_sequence presses each modifier key first and releases it last, ending on no flags (measured
with `--probe keys`: Command+F19 posted with Command on both events left Command held).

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
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

from PIL import Image, ImageDraw

from .. import APP_NAME, BUNDLE_ID, TEAM_ID, core
from ..update import UpdateError

__all__ = [
    "set_dpi_aware", "set_app_id", "system_dpi", "virtual_screen", "primary_size", "monitors", "grab",
    "grab_window", "windows_front_to_back",
    "image_to_clipboard", "text_to_clipboard", "clipboard_text", "clipboard_image_size", "clear_clipboard",
    "clipboard_seq",
    "window_at", "window_info", "find_window", "activate", "foreground_window", "modifiers_down", "buttons_down",
    "press_paste",
    "press_enter", "press_keys", "type_char", "move_pointer", "click", "cursor", "idle_seconds", "last_injected", "screen_locked",
    "set_cursor", "reduce_motion", "beep", "flash", "flash_alpha", "unflash", "frame_open", "frame_visible", "frame_close",
    "toast", "untoast", "alert", "ocr", "ocr_words", "page_controls", "release_pages", "uia_ready", "open_folder",
    "start_hotkeys", "Hotkeys", "Tray",
    "default_instance", "claim_instance", "signal_show", "serve_show",
    "make_icon", "window_icon", "promote_tray_icon", "autostart", "autostart_enabled", "autostart_blocked",
    "update_target", "prepare_update", "start_update", "withdraw_now",
    "ui", "tk_started", "permissions", "request_permission", "tk_window_id", "own_window_class",
    "overlay_screens", "pixel_size", "overlay_window", "overlay_shown", "overlay_visible", "event_keysym",
    "remember_front", "return_front", "own_front", "put_under",
    "watch_clicks", "front_app", "press_combo",
]

log = logging.getLogger("snipper")

ui = {
    "font": "Helvetica Neue", "hint_size": 15, "tag_size": 13,
    # the window's own look (snipper.ui): the lettering for labels, numerals, tabs and buttons, and each text size
    "display_font": "DIN Alternate", "text_size": 13, "small_size": 11, "label_size": 11, "value_size": 14,
    "button_size": 14, "tab_size": 14, "step_size": 30,
    "base_dpi": 72,  # Tk's scaling on a Mac is 1.0: a point is a point
    "wheel_step": 1,  # Tk on a Mac gives <MouseWheel> deltas in lines
    "paste_key": "<Command-v>", "cancel_buttons": ("<ButtonPress-2>", "<ButtonPress-3>"),  # Tk 8.6 calls the right button 2 here
    "hint_y": 60,  # below the notch
    "click_refused": "Didn't paste: macOS refused the click.", "os_name": "macOS",
    "mac_words": True, "permission_lines": True, "hand_back": True, "display_scaling": False,
    "note_corner": "top right",  # where toast() puts a note: under the menu bar, near the menu bar icon
    "stack_pages": True,  # every tab's page stays in the layout: Tk here can leave one put back undrawn (ui.Tabs)
    "ocr_budget_s": 5.0,  # Copy as text tries cleaned-up views of the area for this long (Vision reads slower)
}

OVERLAY_LEVEL = 1000  # above the menu bar (24) and the Dock (20); a borderless window below 24 is pushed under the menu bar
FLASH_LEVEL = 25  # the status window level: over normal windows, never key
GLYPH_FILE, WATCH_GLYPH_FILE = "snipper-menubar.png", "snipper-menubar-watch.png"
SETTINGS_PAGES = {"screen": "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture",
                  "access": "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"}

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
# what an NSMenuItem shows for a named key (AppKit's NS...FunctionKey characters)
_MENU_KEYS = {"enter": "\r", "tab": "\t", "space": " ", "esc": "\x1b", "delete": "\uf728", "insert": "\uf727",
              "home": "\uf729", "end": "\uf72b", "pageup": "\uf72c", "pagedown": "\uf72d", "left": "\uf702",
              "right": "\uf703", "up": "\uf700", "down": "\uf701"}
_KEYPAD_CODES = frozenset({0x41, 0x43, 0x45, 0x47, 0x4B, 0x4C, 0x4E, 0x51, 0x52, 0x53, 0x54, 0x55, 0x56, 0x57,
                           0x58, 0x59, 0x5B, 0x5C})
_LAYOUT_KEYS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789")  # the keys a layout can move
_HOTKEY_EXCLUSIVE = 1  # kEventHotKeyExclusive (1 << 0): no other app may register the same hotkey
_HOTKEY_TAKEN = -9878  # eventHotKeyExistsErr
# Post the paste keys to the target app's process (CGEventPostToPid) instead of the HID stream.
# Off: unproven. Turn it on only after it pastes into a real browser and an Electron app on a Mac.
POST_TO_PID = False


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


def key_codes(chars):
    """{letter or digit: key code} from what a keyboard layout types on each key ({code: text}, as
    _layout_tables reads it). The keypad doesn't count: a digit the main keys don't type keeps its
    ANSI position, the key the Change window names it by (see keysym_for).

    >>> azerty = {0x00: "q", 0x0C: "a", 0x06: "w", 0x0D: "z", 0x1D: "\\xe0", 0x52: "0", 0x31: " "}
    >>> key_codes(azerty)
    {'q': 0, 'w': 6, 'a': 12, 'z': 13}
    >>> key_codes({0x52: "0", 0x1D: "0", 0x09: "V", 0x24: "\\r"})
    {'v': 9, '0': 29}
    """
    found = {}
    for code in sorted(chars):
        text = (chars[code] or "").lower()
        if code not in _KEYPAD_CODES and len(text) == 1 and text in _LAYOUT_KEYS and text not in found:
            found[text] = code
    return found


def combo_codes(combo, keys=None):
    """(Carbon modifier flags, virtual key code) for a combo string. keys ({letter or digit: code},
    see key_codes) places letters and digits by the current keyboard layout; a letter or digit the
    layout doesn't type keeps its ANSI position.

    >>> combo_codes("ctrl+alt+a")
    (6144, 0)
    >>> combo_codes("ctrl+alt+a", {"a": 0x0C, "q": 0x00}), combo_codes("ctrl+alt+1", {"a": 0x0C})
    ((6144, 12), (6144, 18))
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
    code = (keys or {}).get(key, _KEY_CODES.get(key))
    if code is None:
        raise ValueError(f"{combo!r} uses a key a Mac keyboard doesn't have")
    flags = 0
    for mod in mods:
        flags |= _CARBON_MODS[mod]
    return flags, code


def moved_hotkeys(held, wanted):
    """The actions whose hotkey has to move: held and wanted are {action: (modifiers, key code)},
    now and in the new layout. Hotkeys.relayout lets all of them go before taking any new key, so
    two that swap keys can both move.

    >>> qwerty, azerty = {"pick": (6144, 0x00), "again": (6144, 0x0C), "text": (6144, 0x11)}, {"a": 0x0C, "q": 0x00}
    >>> combos = {"pick": "ctrl+alt+a", "again": "ctrl+alt+q", "text": "ctrl+alt+t"}
    >>> moved_hotkeys(qwerty, {action: combo_codes(combo, azerty) for action, combo in combos.items()})
    ['again', 'pick']
    """
    return sorted(action for action, codes in wanted.items() if held.get(action) != codes)


def keysym_for(keysym, keycode, chars=None):
    """The keysym a key press in the Change window stands for: Tk's own when the app can use it.
    Otherwise (Option makes letters into symbols, Shift makes digits into signs, and a layout can
    put a sign where a digit is) what the key types in the current layout with nothing held
    (chars, {code: text}), and failing that the key's ANSI name, which is where combo_codes puts a
    letter or digit the layout doesn't type. When the layout types that name on another key, the
    ANSI name would register that other key, so Tk's keysym comes back and the key is refused. The
    virtual key code is in the top byte of Tk's keycode.

    >>> keysym_for("a", 97), keysym_for("aring", 0), keysym_for("trademark", (0x02 << 24) | 0x2122)
    ('a', 'a', 'd')
    >>> keysym_for("F3", 0x63 << 24), keysym_for("Alt_L", 0x3A << 24), keysym_for("odiaeresis", 0x29 << 24)
    ('F3', 'Alt_L', 'odiaeresis')
    >>> azerty = {0x0C: "a", 0x00: "q", 0x12: "&", 0x1D: "\\xe0", 0x2E: ",", 0x29: "m"}
    >>> keysym_for("ae", 0x0C << 24, azerty), keysym_for("ampersand", 0x12 << 24, azerty)
    ('a', '1')
    >>> keysym_for("agrave", 0x1D << 24, azerty), combo_codes("ctrl+alt+0", key_codes(azerty))
    ('0', (6144, 29))
    >>> keysym_for("comma", 0x2E << 24, azerty), keysym_for("apostrophe", 0x0C << 24, {0x0C: "'", 0x07: "q"})
    ('comma', 'apostrophe')
    """
    if core.modifier_for_keysym(keysym) or core.key_for_keysym(keysym):
        return keysym
    code = (keycode >> 24) & 0xFF
    typed = (chars or {}).get(code)
    if typed and core.key_for_keysym(typed):
        return typed
    ansi = _KEYSYMS.get(code, keysym)
    return keysym if ansi in key_codes(chars or {}) else ansi


def key_equivalent(shown):
    """A menu row's shortcut as AppKit draws it: (key equivalent, modifier mask), or None when
    shown isn't a shortcut or names a key a menu can't show.

    >>> key_equivalent("Control+Option+V") == ("v", (1 << 18) | (1 << 19))
    True
    >>> key_equivalent("Control+Option+Shift+F3")[0] == "\\uf706", key_equivalent("Off")
    (True, None)
    >>> key_equivalent("Ctrl+Alt+Insert")[0] == "\\uf727", key_equivalent("Ctrl+Alt+F24")[0] == "\\uf71b"
    (True, True)
    """
    try:
        mods, key = core.parse_hotkey(shown)
    except ValueError:
        return None
    if len(key) == 1:
        char = key
    elif key in _MENU_KEYS:
        char = _MENU_KEYS[key]
    elif re.fullmatch(r"f([1-9]|[1-2][0-9]|3[0-5])", key):
        char = chr(0xF703 + int(key[1:]))  # NSF1FunctionKey is 0xF704
    else:
        return None
    mask = 0
    for mod in mods:
        mask |= _EVENT_FLAGS[mod]
    return char, mask


def launch_agent_label(name):
    """The LaunchAgent label for the autostart entry called name: the bundle id, and the copy's
    name after it for a copy that isn't the main one.

    >>> launch_agent_label("SnipJack"), launch_agent_label("SnipJack (selftest)")
    ('com.jackmd.snipjack', 'com.jackmd.snipjack.selftest')
    """
    found = re.search(r"\(([^)]*)\)\s*$", name)
    suffix = _slug(found.group(1)).lower() if found else ""
    return f"{BUNDLE_ID}.{suffix}" if suffix else BUNDLE_ID


def _slug(name):
    """A lock or event name made safe for a file name.

    >>> _slug("Local\\\\snipjack-main-show"), _slug("a b/c")
    ('snipjack-main-show', 'a-b-c')
    """
    return re.sub(r"[^A-Za-z0-9_.-]", "-", name.split("\\")[-1])[:80]


def runtime_name(name, kind):
    r"""The file name of an instance's lock (kind "lock") or show socket ("sock") for its OS name
    (core.instance_names' mutex or show_event). Short, since a socket's path can't pass 104 bytes.

    >>> runtime_name("Local\\snipjack-main", "lock")
    'main.lock'
    >>> runtime_name("Local\\snipjack-main-show", "sock")
    'main-show.sock'
    >>> runtime_name("Local\\something-else", "lock")
    'something-else.lock'
    """
    slug = _slug(name)
    prefix = "snipjack-"
    return f"{slug[len(prefix):] if slug.startswith(prefix) else slug}.{kind}"


def screen_rects(screens):
    """(left, top, right, bottom) of each screen given as (left, top, width, height, scale).

    >>> screen_rects([(0, 0, 1800, 1169, 2.0), (-1920, -1080, 1920, 1080, 1.0)])
    [(0, 0, 1800, 1169), (-1920, -1080, 0, 0)]
    """
    return [(left, top, left + width, top + height) for left, top, width, height, *_ in screens]


def _shown(entry, top_layer):
    """Whether a CGWindowList entry is a window a click can land on, at layer 0 to top_layer: not
    see-through, and at least 20 points each way."""
    layer = int(entry.get("kCGWindowLayer", 0))
    if not 0 <= layer <= top_layer or float(entry.get("kCGWindowAlpha", 1.0)) <= 0:
        return False
    rect = bounds_rect(entry.get("kCGWindowBounds") or {})
    return rect[2] - rect[0] >= 20 and rect[3] - rect[1] >= 20


def hit_window(entries, x, y):
    """The CGWindowList entry a click at (x, y) would reach, from entries in the window server's
    order (top first), or None. That's the first one there that is an ordinary window (layer 0)
    or floats above them (layers 1 to 19: panels, pickers, always-on-top windows, which a paste
    must never click through), skipping the Dock's full-screen layer (20), the menu bar and its
    icons, status windows and this app's overlays (above 20), and see-through or tiny windows.

    >>> def window(number, layer, x, y, w, h, alpha=1.0):
    ...     return {"kCGWindowNumber": number, "kCGWindowLayer": layer, "kCGWindowAlpha": alpha,
    ...             "kCGWindowBounds": {"X": x, "Y": y, "Width": w, "Height": h}}
    >>> entries = [window(1, 1000, 0, 0, 1800, 1169), window(2, 25, 0, 0, 1800, 24), window(3, 20, 0, 0, 1800, 1169),
    ...            window(4, 3, 500, 500, 200, 100), window(5, 0, 0, 0, 1800, 1169, alpha=0.0),
    ...            window(6, 0, 100, 100, 900, 700)]
    >>> [hit_window(entries, *point)["kCGWindowNumber"] for point in ((550, 550), (150, 150), (950, 750))]
    [4, 6, 6]
    >>> hit_window(entries, 1500, 1000) is None
    True
    """
    for entry in entries:
        if _shown(entry, 19):
            left, top, right, bottom = bounds_rect(entry.get("kCGWindowBounds") or {})
            if left <= x < right and top <= y < bottom:
                return entry
    return None


def session_locked(info):
    """Whether a CGSessionCopyCurrentDictionary answer says nobody can see this session's screen:
    it's locked, another user's session is on the screen, or there's no window server session.

    >>> session_locked({"CGSSessionScreenIsLocked": True, "kCGSSessionOnConsoleKey": True})
    True
    >>> session_locked({"kCGSSessionOnConsoleKey": True}), session_locked({"kCGSSessionOnConsoleKey": False})
    (False, True)
    >>> session_locked(None)
    True
    """
    if not info:
        return True
    on_console = info.get("kCGSSessionOnConsoleKey")
    return bool(info.get("CGSSessionScreenIsLocked")) or (on_console is not None and not bool(on_console))


def instance_for_bundle(bundle_id):
    """The instance a copy runs as when none is named: "main" only for the release app; a dev
    build or python -m snipper is "dev", so it never shares the release's lock, socket, sign-in
    entry or data folder.

    >>> instance_for_bundle(BUNDLE_ID), instance_for_bundle(BUNDLE_ID + ".dev"), instance_for_bundle(None)
    ('main', 'dev', 'dev')
    """
    return "main" if bundle_id == BUNDLE_ID else "dev"


def blocked_location(path):
    """Why the copy at path (its program) can't be started at sign-in, or None. A copy still on
    its disk image (/Volumes/...) is gone once that's ejected, and one macOS moved to a hidden
    folder because it was opened where it was downloaded (App Translocation) moves again.

    >>> blocked_location("/Applications/SnipJack.app/Contents/MacOS/SnipJack") is None
    True
    >>> blocked_location("/Volumes/SnipJack/SnipJack.app/Contents/MacOS/SnipJack")
    'Move SnipJack to Applications first.'
    >>> blocked_location("/private/var/folders/ab/cd/T/AppTranslocation/0A1B/d/Snipper.app/Contents/MacOS/x")
    'Move SnipJack to Applications first.'
    """
    path = str(path)
    if path.startswith("/Volumes/") or "/AppTranslocation/" in path:
        return f"Move {APP_NAME} to Applications first."
    return None


def pick_languages(preferred, supported):
    """The text reader's languages on a macOS that can't detect them itself (12): each of the
    person's languages it can read, by exact tag or else by language, in their order; English when
    none.

    >>> pick_languages(["fr-CA", "en-GB", "xx"], ["en-US", "fr-FR", "de-DE"])
    ['fr-FR', 'en-US']
    >>> pick_languages(["de-DE"], ["en-US", "de-DE"]), pick_languages(["ja-JP"], ["en-US", "fr-FR"])
    (['de-DE'], ['en-US'])
    """
    picked = []
    for tag in preferred:
        match = tag if tag in supported else next(
            (s for s in supported if s.split("-")[0] == tag.split("-")[0]), None)
        if match and match not in picked:
            picked.append(match)
    return picked or ["en-US"]


def menu_glyph(watching=False, size=36):
    """The menu bar icon, the app icon in one color: black crop corners round a J, on clear (macOS
    tints it to fit the bar). Watching, a dot takes the bottom right corner's place. 36 pixels
    makes 18 points on a Retina screen; drawn at 4x and averaged down, for smooth curves.

    >>> glyph, watch = menu_glyph(), menu_glyph(True)
    >>> glyph.size, glyph.getpixel((0, 0)), glyph.getpixel((6, 6))[3], watch.getpixel((29, 29))[3]
    ((36, 36), (0, 0, 0, 0), 255, 255)
    >>> glyph.getpixel((22, 14))[3], glyph.getpixel((18, 24))[3], glyph.getpixel((18, 18))[3]  # the J's stem, hook, open middle
    (255, 255, 0)
    """
    big = size * 4
    k = big / 36
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    margin, arm, width = 4 * k, 9 * k, 3 * k
    corners = [(margin, margin, 1, 1), (big - margin, margin, -1, 1), (margin, big - margin, 1, -1)]
    if not watching:
        corners.append((big - margin, big - margin, -1, -1))
    for x, y, dx, dy in corners:
        draw.rectangle([min(x, x + dx * arm), min(y, y + dy * width), max(x, x + dx * arm), max(y, y + dy * width)],
                       fill="black")
        draw.rectangle([min(x, x + dx * width), min(y, y + dy * arm), max(x, x + dx * width), max(y, y + dy * arm)],
                       fill="black")
    # the J: a stem down the right of the middle, then a half ring for the hook
    cx, hook_y, outer, inner, top = 17 * k, 20.5 * k, 7 * k, 3 * k, 9 * k
    draw.pieslice((cx - outer, hook_y - outer, cx + outer, hook_y + outer), 0, 180, fill="black")
    draw.pieslice((cx - inner, hook_y - inner, cx + inner, hook_y + inner), 0, 180, fill=(0, 0, 0, 0))
    draw.rectangle((cx + inner, top, cx + outer, hook_y), fill="black")
    if watching:
        draw.ellipse((24 * k, 24 * k, 34 * k, 34 * k), fill="black")
    return img.resize((size, size), Image.BOX)  # each pixel the share of it covered: smooth, no ringing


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


def monitors():
    """(left, top, right, bottom) of each display in points, the one with the menu bar first."""
    return screen_rects(_screens())


_last_grab = {}  # the last picture grab made, with screencapture's own PNG of it for the clipboard


def _png_bytes(img):
    """img as PNG bytes that keep its dpi and its color profile (a Mac's screen pictures carry the
    display's, and without it the colors shift when the PNG is pasted).

    >>> img = Image.new("RGB", (4, 4))
    >>> img.info.update(dpi=(144, 144), icc_profile=b"a display's profile")
    >>> again = Image.open(io.BytesIO(_png_bytes(img)))
    >>> again.info["icc_profile"], [round(v) for v in again.info["dpi"]]
    (b"a display's profile", [144, 144])
    """
    buffer = io.BytesIO()
    options = {key: img.info[key] for key in ("dpi", "icc_profile") if img.info.get(key)}
    img.save(buffer, "PNG", **options)
    return buffer.getvalue()


def grab(bbox=None):
    """A picture of rect bbox (in points), or of all displays, in pixels, saying its dpi. Raises
    only core.PermissionNeeded("screen") without Screen Recording (screencapture would ask), and
    OSError when screencapture fails, hangs or gives no picture."""
    import Quartz
    if not Quartz.CGPreflightScreenCaptureAccess():
        raise core.PermissionNeeded("screen")
    if bbox is None:
        left, top, width, height = virtual_screen()
    else:
        left, top, right, bottom = (int(v) for v in bbox)
        width, height = right - left, bottom - top
    return _screencapture(["-R", f"{left},{top},{width},{height}"], width)


def grab_window(window):
    """A picture of one window as it is drawn, even under other windows (screencapture -l takes the
    window server's own copy of it), without its shadow, in pixels, saying its dpi. Raises
    core.PermissionNeeded("screen") without Screen Recording, core.WindowNotDrawn when the window
    is closed, or minimized or on another Space ("hidden": nothing of it is drawn), and OSError
    when screencapture fails."""
    import Quartz
    if not Quartz.CGPreflightScreenCaptureAccess():
        raise core.PermissionNeeded("screen")
    number = int(window.get("id") or 0)
    entries = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionIncludingWindow, number) if number else None
    entry = next((e for e in entries or [] if int(e.get("kCGWindowNumber", 0)) == number), None)
    if entry is None:
        raise core.WindowNotDrawn("closed")
    if not entry.get("kCGWindowIsOnscreen"):
        raise core.WindowNotDrawn("hidden")
    left, _top, right, _bottom = bounds_rect(entry.get("kCGWindowBounds") or {})
    img = _screencapture(["-o", "-l", str(number)], right - left)
    if core.nothing_drawn(img):
        raise core.WindowNotDrawn("refused")
    return img


def windows_front_to_back():
    """The windows a person sees and can pick, front to back, as window_at dicts: the ordinary
    ones (layer 0) on the screen. The app leaves out its own windows by id."""
    return _windows()


def _screencapture(where, width):
    """screencapture's picture of where (its -R rect or -l window arguments), saying its dpi for a
    width in points; screencapture's own PNG is kept for the clipboard."""
    fd, path = tempfile.mkstemp(prefix="snipper-grab-", suffix=".png")
    os.close(fd)
    try:
        done = subprocess.run(["/usr/sbin/screencapture", "-x", "-t", "png", *where, path],
                              capture_output=True, timeout=30)
        data = Path(path).read_bytes()
    except subprocess.TimeoutExpired as error:
        raise OSError("screencapture didn't finish in 30 seconds") from error
    finally:
        Path(path).unlink(missing_ok=True)
    if done.returncode != 0 or not data:
        raise OSError(f"screencapture failed ({done.returncode}): {done.stderr.decode(errors='replace')[:200]}")
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except Exception as error:  # Pillow raises SyntaxError or ValueError for some broken files
        raise OSError(f"screencapture's picture can't be read: {error}") from error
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


def image_to_clipboard(img, png=None):
    """Put the image on the clipboard as a PNG and a TIFF, both saying its dpi, so it pastes at the
    size it had on the screen. The PNG is screencapture's own while img is the last grab, then png
    (its core.png_bytes, when the caller has them), or one made here."""
    from AppKit import (NSBitmapImageRep, NSPasteboard, NSPasteboardItem, NSPasteboardTypePNG,
                        NSPasteboardTypeTIFF)
    own = _last_grab.get("png") if _last_grab.get("image") is img else None
    data = _nsdata(own or png or _png_bytes(img))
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


def clipboard_seq():
    """A number that changes every time anything changes the clipboard (its changeCount)."""
    from AppKit import NSPasteboard
    return int(NSPasteboard.generalPasteboard().changeCount())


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
    """window_at's shape (plus the owner's pid and the window's layer) for a CGWindowList entry."""
    pid = int(entry.get("kCGWindowOwnerPID", 0))
    owner = str(entry.get("kCGWindowOwnerName") or "")
    return {"exe": owner, "cls": _bundle_id(pid) or owner, "title": str(entry.get("kCGWindowName") or ""),
            "rect": bounds_rect(entry.get("kCGWindowBounds") or {}), "id": int(entry.get("kCGWindowNumber", 0)),
            "pid": pid, "layer": int(entry.get("kCGWindowLayer", 0))}


def _windows(on_screen=True):
    """The ordinary windows (layer 0), top first: the ones a paste can go to."""
    return [_info(entry) for entry in _window_list(on_screen) if _shown(entry, 0)]


def window_at(x, y):
    """The window a click at this point would reach (see hit_window): its app, bundle id as class,
    title (empty for other apps' windows without Screen Recording), rect, id, pid and layer. A
    window floating over the ordinary ones comes back as itself, with its layer (1 to 19), so a
    check of the window under the paste spot refuses it; nothing pastes into one."""
    entry = hit_window(_window_list(), x, y)
    return None if entry is None else _info(entry)


def find_window(target, exclude=(), strict=False):
    """The window a paste should go to now (core.choose_window chooses, strict for watch), or None.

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
    return core.choose_window(kind, target, exclude=set(exclude), strict=strict)


def window_info(window_id):
    """window_at's shape for the live window with that id, minimized or on another Space too, or
    None once it's gone (watch tells a closed window from a renamed one by this). Its title is
    empty without Screen Recording.

    >>> window_info(None), window_info(0)
    (None, None)
    """
    if not window_id:
        return None
    import Quartz
    entries = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionIncludingWindow, int(window_id)) or []
    entry = next((e for e in entries if int(e.get("kCGWindowNumber", 0)) == int(window_id)), None)
    return None if entry is None else _info(entry)


def _front_window():
    """The top ordinary window on the screen, in the window server's own order (which needs no
    event processing in this app to be current)."""
    windows = _windows()
    return windows[0] if windows else None


def foreground_window():
    """The id of the window that really has the keyboard now, or None when something that isn't
    an ordinary app window has it: a launcher (Spotlight, Raycast, Alfred), an alert or a sheet
    over the window, the lock screen. Accessibility names the app and the window with the
    keyboard, and that has to be the top ordinary window too. Without Accessibility it is the top
    ordinary window, since nothing that clicks or presses keys works without it anyway."""
    front = _front_window()
    if front is None:
        return None
    if not _ax_trusted():
        return front["id"]
    focus = _ax_focus()
    return front["id"] if focus == (front["pid"], front["id"]) else None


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


_AX_TIMEOUT = 0.5  # seconds an Accessibility question to another app may take before it counts as no answer
_AX_NO_VALUE = -25212  # kAXErrorNoValue: the question was fine, the element has no value for it


def _ax_number(element):
    """The window number of an Accessibility window element, or None (a private but long-standing
    call: there's no public way from one to the other)."""
    import objc
    lib = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
    get_window = lib._AXUIElementGetWindow
    get_window.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
    found = ctypes.c_uint32(0)
    if get_window(ctypes.c_void_p(objc.pyobjc_id(element)), ctypes.byref(found)) != 0:
        return None
    return int(found.value)


def _ax_focus():
    """(pid, window number) of the app and window that have the keyboard, as Accessibility tells
    it; the number is None when that app has no focused window, and the whole is None when
    Accessibility can't say. For this app itself it asks AppKit (its key window) instead, since an
    Accessibility question to its own main thread would wait on itself."""
    import ApplicationServices as AX
    system = AX.AXUIElementCreateSystemWide()
    AX.AXUIElementSetMessagingTimeout(system, _AX_TIMEOUT)
    error, app = AX.AXUIElementCopyAttributeValue(system, AX.kAXFocusedApplicationAttribute, None)
    if error == _AX_NO_VALUE:
        # Electron apps (VS Code, Slack, Teams, Claude) leave the system-wide question with no value
        # until assistive software switches on their own Accessibility tree, yet their app and
        # window elements answer at once (measured on macOS 26): ask the app with the top ordinary
        # window whether it's the frontmost one instead. Only for that answer: a question that
        # timed out or failed some other way still means nobody can be sure who has the keyboard.
        front = _front_window()
        if front is None:
            return None
        if front["pid"] == os.getpid():  # never an Accessibility question to this app itself
            from AppKit import NSApplication
            if not NSApplication.sharedApplication().isActive():
                return None
            key = NSApplication.sharedApplication().keyWindow()
            return front["pid"], (int(key.windowNumber()) if key is not None else None)
        app = AX.AXUIElementCreateApplication(front["pid"])
        AX.AXUIElementSetMessagingTimeout(app, _AX_TIMEOUT)
        error, frontmost = AX.AXUIElementCopyAttributeValue(app, AX.kAXFrontmostAttribute, None)
        if error or not frontmost:
            return None
    elif error or app is None:
        return None
    error, pid = AX.AXUIElementGetPid(app, None)
    if error:
        return None
    pid = int(pid)
    if pid == os.getpid():
        from AppKit import NSApplication
        key = NSApplication.sharedApplication().keyWindow()
        return pid, (int(key.windowNumber()) if key is not None else None)
    AX.AXUIElementSetMessagingTimeout(app, _AX_TIMEOUT)
    error, window = AX.AXUIElementCopyAttributeValue(app, AX.kAXFocusedWindowAttribute, None)
    if error or window is None:
        return pid, None
    return pid, _ax_number(window)


def _ax_window(pid, number):
    """The Accessibility element of another app's window with that window number, or None."""
    import ApplicationServices as AX
    app = AX.AXUIElementCreateApplication(pid)
    AX.AXUIElementSetMessagingTimeout(app, _AX_TIMEOUT)
    error, windows = AX.AXUIElementCopyAttributeValue(app, AX.kAXWindowsAttribute, None)
    if error or not windows:
        return app, None
    for window in windows:
        if _ax_number(window) == number:
            return app, window
    return app, None


_AX_KINDS = {"AXRadioButton": "one", "AXCheckBox": "many", "AXTextField": "text", "AXTextArea": "text",
             "AXButton": "button"}


def _ax_get(element, name):
    import ApplicationServices as AX
    error, value = AX.AXUIElementCopyAttributeValue(element, name, None)
    return None if error else value


def _ax_box(element):
    """(left, top, right, bottom) of an element in top-left points, or None."""
    import ApplicationServices as AX
    where, size = _ax_get(element, "AXPosition"), _ax_get(element, "AXSize")
    if where is None or size is None:
        return None
    _ok, point = AX.AXValueGetValue(where, AX.kAXValueCGPointType, None)
    _ok, extent = AX.AXValueGetValue(size, AX.kAXValueCGSizeType, None)
    return (round(point.x), round(point.y), round(point.x + extent.width), round(point.y + extent.height))


def _ax_page(window_element, limit=5000):
    """(controls, captcha rects) of the web page in a window, or None when it shows no page
    controls yet. Only controls whose middle is in the page's visible box count: Chrome gives the
    ones scrolled out of view a position too, which can lie over the window's own tab strip."""
    controls, captcha, seen = [], [], 0
    stack = [(window_element, None, None)]
    while stack and seen < limit:
        element, page, group = stack.pop()
        seen += 1
        role = _ax_get(element, "AXRole")
        name = str(_ax_get(element, "AXTitle") or _ax_get(element, "AXDescription") or "")
        if page is None and role == "AXWebArea":
            page = _ax_box(element)
        if page is not None:
            named_captcha = core.names_captcha(name)
            if role in ("AXGroup", "AXRadioGroup") and name:
                group = name
            kind = _AX_KINDS.get(role)
            box = _ax_box(element) if kind or named_captcha else None
            if named_captcha:
                captcha.append(box if box is not None else page)  # no place given: count it as the whole page
            if kind == "text" and _ax_get(element, "AXSubrole") == "AXSecureTextField":
                kind = None  # a password box: never filled in
            seen_now = box is not None and core.on_monitors(((box[0] + box[2]) // 2, (box[1] + box[3]) // 2), [page])
            enabled = _ax_get(element, "AXEnabled") is not False
            if kind and kind != "button" and enabled and box is not None and not seen_now:
                controls.append({"kind": "hidden", "label": "", "rect": box, "group": None, "state": None})
            if kind and seen_now and box[2] > box[0] and box[3] > box[1] and enabled:
                value = _ax_get(element, "AXValue")
                state = str(value or "") if kind == "text" else (bool(value) if kind != "button" else None)
                controls.append({"kind": kind, "label": name, "rect": box, "group": group if kind == "one" else None,
                                 "state": state})
        stack.extend((child, page, group) for child in reversed(list(_ax_get(element, "AXChildren") or ())))
    return (controls, captcha) if controls or captcha else None


def uia_ready():
    """The build's smoke check of what reads a page's controls: on a Mac that's Accessibility,
    part of the system, so there's nothing to load."""


_held_pages = {}  # pid -> (its app element, its AXEnhancedUserInterface before): held on by page_controls(hold=True)
_held_lock = threading.Lock()


def _hold_page(pid, app, cancel=None):
    """AXEnhancedUserInterface on for pid's app until release_pages, and the page given time to
    come live the first time. Measured (probe clickkinds): with it held on, the tree follows every
    click, even after another app had the front; put back off, the tree Chrome leaves behind
    stops following clicks once another app has had the front, and a read finds that dead tree
    straight away (a box checked on the screen still read unchecked 3 s later). Held on, after 3 s
    the tree was live."""
    import ApplicationServices as AX
    with _held_lock:
        if cancel and cancel():
            return False
        if pid in _held_pages:
            return True
        _held_pages[pid] = (app, bool(_ax_get(app, "AXEnhancedUserInterface")))
        AX.AXUIElementSetAttributeValue(app, "AXEnhancedUserInterface", True)
    end = time.monotonic() + 3
    while time.monotonic() < end:
        if cancel and cancel():
            return False
        time.sleep(0.1)
    return True


def release_pages():
    """Put back AXEnhancedUserInterface on every app page_controls(hold=True) held it on for."""
    import ApplicationServices as AX
    with _held_lock:
        held = list(_held_pages.values())
        _held_pages.clear()
    for app, was in held:
        try:
            AX.AXUIElementSetAttributeValue(app, "AXEnhancedUserInterface", was)
        except Exception:
            log.warning("AXEnhancedUserInterface couldn't be put back:\n" + traceback.format_exc())


def page_controls(window, hold=False, cancel=None):
    """(controls, captcha) of the web page window shows, read through Accessibility, with the same
    contract as on Windows: radio buttons ("one"), check boxes ("many"), text boxes ("text") and
    buttons ("button"), each a dict of kind, label, rect (top-left points, as click takes), group
    and state; choices and boxes scrolled out of view come as kind "hidden", and password boxes
    not at all; captcha lists the rects of what on the page names a CAPTCHA. ([], []) when there's
    no page, or nothing on it to read (logged when the read failed).

    Chrome builds its page tree only once AXEnhancedUserInterface is set on it: measured, it stays
    empty for 5 seconds without, and comes on 2 to 3 seconds after the set, even though the set
    reports an error. So when the first look finds nothing it's set, the page waited for (up to 8
    seconds) and the old value put back. With hold, it's set first and kept on until
    release_pages, which a run that reads a page more than once needs: see _hold_page. Never asked
    of this app itself, whose own main thread would have to answer."""
    import ApplicationServices as AX
    if window.get("pid") in (None, os.getpid()) or (cancel and cancel()):
        return [], []
    try:
        app, element = _ax_window(window["pid"], window["id"])
        if element is None or (cancel and cancel()):
            return [], []
        if hold:
            if not _hold_page(window["pid"], app, cancel=cancel):
                return [], []
            end = time.monotonic() + 8
            found = _ax_page(element)
            while found is None and time.monotonic() < end and not (cancel and cancel()):
                time.sleep(0.5)
                found = _ax_page(element)
            return found if found is not None else ([], [])
        found = _ax_page(element)
        if found is not None:
            return found
        was = bool(_ax_get(app, "AXEnhancedUserInterface"))
        AX.AXUIElementSetAttributeValue(app, "AXEnhancedUserInterface", True)
        try:
            end = time.monotonic() + 8
            while time.monotonic() < end and not (cancel and cancel()):
                time.sleep(0.5)
                found = _ax_page(element)
                if found is not None:
                    return found
            return [], []
        finally:
            AX.AXUIElementSetAttributeValue(app, "AXEnhancedUserInterface", was)
    except Exception:
        log.warning("the page's controls couldn't be read:\n" + traceback.format_exc())
        return [], []


def activate(window, timeout=1.0):
    """Bring the window to the front (out of the Dock when minimized); True once it has the
    keyboard, within timeout seconds. Another app's window is raised through Accessibility, and
    counts once it's also the top ordinary window. This app's own window counts once it's the key
    window of the app with the keyboard: AppKit hands its new order to the window server only when
    this app's event loop next runs, which waiting here can't give it (measured: the window was key
    while the server still listed the old one on top), and the caller's next step does."""
    from AppKit import (NSApplication, NSApplicationActivateAllWindows, NSApplicationActivateIgnoringOtherApps,
                        NSRunningApplication)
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
        if not NSApplication.sharedApplication().isActive():
            return True

        def ready():
            if not nswindow.isKeyWindow():
                return False
            return _ax_focus() == (pid, number) if _ax_trusted() else NSApplication.sharedApplication().isActive()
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

        def ready():
            return foreground_window() == number
    deadline = time.time() + timeout
    while not ready():
        if time.time() > deadline:
            front = _front_window()
            log.warning(f"window {number} of pid {pid} didn't take the front: the top ordinary window is "
                        f"{front and (front['pid'], front['id'], front.get('layer'))}, Accessibility focus "
                        f"{_ax_focus() if _ax_trusted() else 'unknown'}")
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


# ---- the keyboard layout ----

_layout = {}  # the current layout's tables (see _layout_tables); emptied when the input source changes
_LAYOUT_NOTE = "com.apple.Carbon.TISNotifySelectedKeyboardInputSourceChanged"


def _read_layout():
    """{"plain": {code: text}, "command": {code: text}}: what each key of the current keyboard
    layout types with nothing held, and with Command held (a "Dvorak - QWERTY Command" layout types
    QWERTY then); {} when the layout has no key table."""
    carbon = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/Carbon.framework/Carbon")
    cf = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    carbon.TISCopyCurrentKeyboardLayoutInputSource.restype = ctypes.c_void_p
    carbon.TISGetInputSourceProperty.restype = ctypes.c_void_p
    carbon.TISGetInputSourceProperty.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    carbon.LMGetKbdType.restype = ctypes.c_uint8
    carbon.UCKeyTranslate.restype = ctypes.c_int32
    carbon.UCKeyTranslate.argtypes = [ctypes.c_void_p, ctypes.c_uint16, ctypes.c_uint16, ctypes.c_uint32,
                                      ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32),
                                      ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_uint16)]
    cf.CFDataGetBytePtr.restype = ctypes.c_void_p
    cf.CFDataGetBytePtr.argtypes = [ctypes.c_void_p]
    cf.CFRelease.argtypes = [ctypes.c_void_p]
    source = carbon.TISCopyCurrentKeyboardLayoutInputSource()
    if not source:
        return {}
    try:
        data = carbon.TISGetInputSourceProperty(
            source, ctypes.c_void_p.in_dll(carbon, "kTISPropertyUnicodeKeyLayoutData"))
        if not data:
            return {}
        table, kind = cf.CFDataGetBytePtr(data), carbon.LMGetKbdType()
        tables = {}
        for name, mods in (("plain", 0), ("command", 0x0100 >> 8)):  # cmdKey, as UCKeyTranslate takes it
            typed = {}
            for code in range(128):
                dead, length, chars = ctypes.c_uint32(0), ctypes.c_ulong(0), (ctypes.c_uint16 * 4)()
                # kUCKeyActionDisplay, kUCKeyTranslateNoDeadKeysMask
                if carbon.UCKeyTranslate(table, code, 3, mods, kind, 1, ctypes.byref(dead), 4, ctypes.byref(length),
                                         chars) == 0 and length.value:
                    typed[code] = "".join(map(chr, chars[:length.value]))
            tables[name] = typed
        return tables
    finally:
        cf.CFRelease(source)


def _layout_tables():
    """The current layout's tables: "plain" and "command" ({code: text}) and their "keys" and
    "command_keys" ({letter or digit: code}, see key_codes). Read on the main thread only (macOS
    asserts there for the input source calls) and kept until the layout changes; empty tables, which
    mean the ANSI positions, when it can't be read."""
    if not _layout and threading.current_thread() is threading.main_thread():
        try:
            tables = _read_layout()
        except Exception:
            log.error("couldn't read the keyboard layout, so letters keep their ANSI keys: " + traceback.format_exc())
            tables = {}
        plain, command = tables.get("plain", {}), tables.get("command", {})
        _layout.update(plain=plain, command=command, keys=key_codes(plain), command_keys=key_codes(command))
    return _layout


def _layout_keys():
    return _layout_tables().get("keys") or {}


_watch_class = []


def _watcher(callback):
    """An object a notification can call back: the notification center holds it weakly."""
    if not _watch_class:
        from Foundation import NSObject

        class SnipperLayoutWatch(NSObject):
            def changed_(self, note):
                try:
                    self.callback()
                except Exception:
                    log.error(traceback.format_exc())
        _watch_class.append(SnipperLayoutWatch)
    watcher = _watch_class[0].alloc().init()
    watcher.callback = callback
    return watcher


# ---- keys and the mouse ----

_injected = [0.0]  # time.monotonic() just after this app last posted a key or mouse event


def last_injected():
    """time.monotonic() just after this app last posted a key or mouse event; 0.0 before the first."""
    return _injected[0]


def idle_seconds():
    """Seconds since the last keyboard or mouse input, as the window server's HID state counts it
    (CGEventSourceSecondsSinceLastEventType). Whether that counts the events this app posts isn't
    measured yet; see the module docstring."""
    import Quartz
    return float(Quartz.CGEventSourceSecondsSinceLastEventType(
        Quartz.kCGEventSourceStateHIDSystemState, Quartz.kCGAnyInputEventType))


def screen_locked():
    """True while nobody can see this session's screen: it's locked, or another user's session
    is on the screen (see session_locked)."""
    import Quartz
    info = Quartz.CGSessionCopyCurrentDictionary()
    return session_locked(dict(info) if info is not None else None)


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


def _post(events, pid=None):
    """Post events into the window server's input stream, or with pid straight to that process
    (CGEventPostToPid), and note the time for last_injected."""
    import Quartz
    try:
        for event in events:
            if pid:
                Quartz.CGEventPostToPid(pid, event)
            else:
                Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
    finally:
        _injected[0] = time.monotonic()


def key_sequence(code, flags):
    """[(key code, down, flags)] for one press of code with flags: each modifier key pressed
    first and released last, as a person does it. The last event carries no flags, because the
    window server keeps the flags of the last event posted as the ones held (measured: Command+F19
    posted with Command on both events left Command held until a Command release). fn has no key
    of its own here: it rides on the key's events only.

    >>> key_sequence(0x9, 1 << 20)  # Command+V
    [(55, True, 1048576), (9, True, 1048576), (9, False, 1048576), (55, False, 0)]
    >>> key_sequence(0x50, (1 << 18) | (1 << 19) | (1 << 23))  # Control+Option+F19 with fn
    [(59, True, 262144), (58, True, 786432), (80, True, 9175040), (80, False, 9175040), (58, False, 262144), (59, False, 0)]
    >>> key_sequence(0x24, 0), key_sequence(0x50, 1 << 23)  # Return; F19 with fn only
    ([(36, True, 0), (36, False, 0)], [(80, True, 8388608), (80, False, 0)])
    """
    mods = [(flag, key) for name, key in (("ctrl", 0x3B), ("alt", 0x3A), ("shift", 0x38), ("cmd", 0x37))
            if flags & (flag := _EVENT_FLAGS[name])]
    events, held = [], 0
    for flag, key in mods:
        held |= flag
        events.append((key, True, held))
    events += [(code, True, flags), (code, False, flags if mods else 0)]
    for flag, key in reversed(mods):
        held &= ~flag
        events.append((key, False, held))
    return events


def _keys(code, flags):
    """The events of key_sequence(code, flags), from a private source so keys the person holds
    don't mix in."""
    import Quartz
    source = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStatePrivate)
    events = []
    for key, down, held in key_sequence(code, flags):
        event = Quartz.CGEventCreateKeyboardEvent(source, key, down)
        Quartz.CGEventSetFlags(event, held)
        events.append(event)
    return events


def _press(code, flags, window):
    """Send one key to the window that has the keyboard. Refused (False) without Accessibility
    (macOS would drop it), when nothing ordinary has the keyboard (see foreground_window), or, given
    window (a window_at or find_window dict, or an id), when that window doesn't have it."""
    if not _ax_trusted():
        return False
    want = window.get("id") if isinstance(window, dict) else window
    front = foreground_window()
    if front is None or (want is not None and front != want):
        return False
    pid = window.get("pid") if POST_TO_PID and isinstance(window, dict) else None
    _post(_keys(code, flags), pid=pid)
    return True


def press_paste(window=None):
    """Send Command+V (the key that types v with Command held, in the current layout) to the window
    that has the keyboard, only when that's window (see _press); False when refused."""
    code = _layout_tables().get("command_keys", {}).get("v", _KEY_CODES["v"])
    return _press(code, _EVENT_FLAGS["cmd"], window)


def press_enter(window=None):
    """Send Return to the window that has the keyboard, only when that's window (see _press);
    False when refused."""
    return _press(_KEY_CODES["enter"], 0, window)


def char_key(char, keys=None):
    """(key code, flags) for one character on the current layout, or None when the layout has no
    key for it. "backspace" is the key that deletes backward. A capital letter holds Shift, as a
    person does.

    >>> char_key("a", {"a": 0}), char_key("A", {"a": 0})
    ((0, 0), (0, 131072))
    >>> char_key("backspace"), char_key("é", {"a": 0})
    ((51, 0), None)
    """
    if char == "backspace":
        return 0x33, 0  # kVK_Delete: the key labeled Delete on a Mac, which deletes backward
    if len(char) != 1:
        return None
    code = (keys or {}).get(char.lower())
    if code is None:
        return None
    return code, (_EVENT_FLAGS["shift"] if char.isupper() else 0)


def type_char(char, window=None):
    """Type one character into the window that has the keyboard, as a keystroke, only when that's
    window (see _press); False when refused. A character the layout has no key for is sent as the
    character itself, still one at a time, never as a paste."""
    found = char_key(char, _layout_tables().get("keys"))
    if found is not None:
        return _press(*found, window)
    return len(char) == 1 and _type_unmapped(char, window)


def _type_unmapped(char, window):
    """Send one character the layout has no key for, straight to the window that has the keyboard."""
    import Quartz
    if not _ax_trusted():
        return False
    want = window.get("id") if isinstance(window, dict) else window
    front = foreground_window()
    if front is None or (want is not None and front != want):
        return False
    source = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStatePrivate)
    events = []
    for down in (True, False):
        event = Quartz.CGEventCreateKeyboardEvent(source, 0, down)
        Quartz.CGEventKeyboardSetUnicodeString(event, len(char), char)
        events.append(event)
    pid = window.get("pid") if POST_TO_PID and isinstance(window, dict) else None
    _post(events, pid=pid)
    return True


_FN_KEYS = frozenset({"home", "end", "pageup", "pagedown", "left", "right", "up", "down", "delete"})


def key_press_codes(combo, keys=None, command_keys=None):
    """(key code, event flags) for a key press (core.parse_keys): letters and digits where the
    current layout types them (command_keys with Command held, as Command+V is found), the
    navigation keys and F keys with fn, as a keyboard sends them; None for a key a Mac keyboard
    doesn't have.

    >>> key_press_codes("cmd+down"), key_press_codes("shift+enter"), key_press_codes("tab")
    ((125, 9437184), (36, 131072), (48, 0))
    >>> key_press_codes("cmd+m", command_keys={"m": 0x29}), key_press_codes("insert")
    ((41, 1048576), None)
    """
    mods, key = core.parse_keys(combo)
    layout = (command_keys if "cmd" in mods else keys) or {}
    code = layout.get(key, _KEY_CODES.get(key))
    if code is None:
        return None
    fn = key in _FN_KEYS or (key.startswith("f") and len(key) > 1)
    return code, sum(_EVENT_FLAGS[m] for m in mods) | (_FN_FLAG if fn else 0)


def press_keys(combo, window=None):
    """Send a key press with its modifiers ("cmd+down", "shift+enter", "tab") to the window that has
    the keyboard, only when that's window (see _press); False when refused or when a Mac keyboard
    has no such key."""
    tables = _layout_tables()
    found = key_press_codes(combo, tables.get("keys"), tables.get("command_keys"))
    return found is not None and _press(*found, window)


def move_pointer(x, y):
    """Move the pointer to (x, y) without clicking. True when it went."""
    import Quartz
    if not _ax_trusted():
        return False
    _post([Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, Quartz.CGPointMake(x, y),
                                          Quartz.kCGMouseButtonLeft)])
    return True


def click(x, y, expect=None):
    """Left-click at (x, y). Refused (False) without Accessibility, when the window under the point
    isn't the app in front's, or, given expect (a window id), when the window under the point isn't
    that one; that's checked with the person's mouse already cut off from the cursor, right before
    the click. The move, the press and the release each carry the point, so nothing can pull the
    click elsewhere."""
    import Quartz
    if not _ax_trusted():
        return False
    Quartz.CGAssociateMouseAndMouseCursorPosition(False)
    try:
        under, front = window_at(x, y), _front_window()
        if under is None or front is None or under["pid"] != front["pid"]:
            return False
        if expect is not None and under["id"] != expect:
            return False
        source = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStatePrivate)
        point = Quartz.CGPointMake(x, y)
        events = []
        for kind in (Quartz.kCGEventMouseMoved, Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp):
            event = Quartz.CGEventCreateMouseEvent(source, kind, point, Quartz.kCGMouseButtonLeft)
            if kind != Quartz.kCGEventMouseMoved:
                Quartz.CGEventSetIntegerValueField(event, Quartz.kCGMouseEventClickState, 1)
            events.append(event)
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


def reduce_motion():
    """True when the person asked macOS for less motion (Accessibility, Display, Reduce motion)."""
    try:
        from AppKit import NSWorkspace
        return bool(NSWorkspace.sharedWorkspace().accessibilityDisplayShouldReduceMotion())
    except Exception:
        log.error(traceback.format_exc())
        return False


def beep():
    """The system's alert sound."""
    from AppKit import NSBeep
    NSBeep()


def flash(rect, text=None):
    """A see-through panel that never takes focus or clicks: white with a red border over rect, or
    a dark rounded card of text centered on it. Returns it, as the handle."""
    from AppKit import (NSBackingStoreBuffered, NSColor, NSFont, NSMakeRect, NSPanel, NSScreen,
                        NSTextAlignmentCenter, NSTextField, NSWindowCollectionBehaviorCanJoinAllSpaces,
                        NSWindowStyleMaskBorderless, NSWindowStyleMaskNonactivatingPanel)
    from Quartz import CGColorCreateGenericRGB
    left, top, right, bottom = rect
    if text is None:
        frame = (left, top, max(4, right - left), max(4, bottom - top))
    else:
        font = NSFont.systemFontOfSize_weight_(13, 0.23)  # semibold
        label = NSTextField.wrappingLabelWithString_(text)
        label.setFont_(font)
        label.setTextColor_(NSColor.colorWithSRGBRed_green_blue_alpha_(0xF4 / 255, 0xF2 / 255, 0xEC / 255, 1.0))
        label.setAlignment_(NSTextAlignmentCenter)
        label.setPreferredMaxLayoutWidth_(380)
        fit = label.fittingSize()
        width = max(120, min(420, int(round(fit.width)) + 32))
        height = max(36, int(round(fit.height)) + 20)
        screens = [ns_to_top_left((s.frame().origin.x, s.frame().origin.y, s.frame().size.width, s.frame().size.height),
                                  _primary_height()) for s in NSScreen.screens()]
        x, y = (left + right - width) // 2, (top + bottom - height) // 2
        if screens:
            s = screen_for(rect, [(*r, 1.0) for r in screens])
            x = min(max(x, s[0] + 8), s[0] + s[2] - width - 8)
            y = min(max(y, s[1] + 8), s[1] + s[3] - height - 8)
        frame = (x, y, width, height)
    (x, y), (w, h) = top_left_to_ns(frame, _primary_height())
    panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
        NSMakeRect(x, y, w, h), NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel,
        NSBackingStoreBuffered, False)
    panel.setReleasedWhenClosed_(False)
    panel.setLevel_(FLASH_LEVEL)
    panel.setIgnoresMouseEvents_(True)
    panel.setCollectionBehavior_(NSWindowCollectionBehaviorCanJoinAllSpaces)
    if text is None:
        panel.setHasShadow_(False)
        panel.setOpaque_(False)
        panel.setBackgroundColor_(NSColor.colorWithCalibratedWhite_alpha_(1.0, 0.35))
        view = panel.contentView()
        if view is not None:
            view.setWantsLayer_(True)
            layer = view.layer()
            if layer is not None:
                layer.setBorderWidth_(3.0)
                layer.setBorderColor_(CGColorCreateGenericRGB(0xE0 / 255, 0x1B / 255, 0x4C / 255, 0.95))
    else:
        panel.setHasShadow_(True)
        panel.setOpaque_(False)
        panel.setBackgroundColor_(NSColor.clearColor())
        view = panel.contentView()
        if view is not None:
            view.setWantsLayer_(True)
            layer = view.layer()
            if layer is not None:
                layer.setBackgroundColor_(CGColorCreateGenericRGB(0x17 / 255, 0x19 / 255, 0x1C / 255, 0.96))
                layer.setCornerRadius_(12.0)
                layer.setMasksToBounds_(True)
                layer.setBorderWidth_(1.0)
                layer.setBorderColor_(CGColorCreateGenericRGB(0x55 / 255, 0x5B / 255, 0x65 / 255, 1.0))
        label.setFrame_(NSMakeRect(16, (h - fit.height) / 2, w - 32, fit.height))
        panel.contentView().addSubview_(label)
        panel.invalidateShadow()
    panel.orderFrontRegardless()
    return panel


def flash_alpha(handle, fraction):
    """Set a flash panel's opacity as a fraction (0.0 to 1.0)."""
    if handle is not None:
        handle.setAlphaValue_(max(0.0, min(1.0, float(fraction))))


def unflash(handle):
    """Take a flash down."""
    if handle is not None:
        handle.orderOut_(None)
        handle.close()


def frame_open(rect, color, width):
    """A click-through, non-activating hollow outline right round rect (left, top, right, bottom)
    at FLASH_LEVEL, so Answer it never steals focus or sits at layer 0 on macOS. Returns the panel
    handle."""
    from AppKit import (NSBackingStoreBuffered, NSColor, NSMakeRect, NSPanel,
                        NSWindowCollectionBehaviorCanJoinAllSpaces,
                        NSWindowCollectionBehaviorFullScreenAuxiliary,
                        NSWindowStyleMaskBorderless, NSWindowStyleMaskNonactivatingPanel)
    from Foundation import NSDate, NSRunLoop
    from Quartz import CGColorCreateGenericRGB
    left, top, right, bottom = rect
    (x, y), (w, h) = top_left_to_ns((left, top, max(4, right - left), max(4, bottom - top)), _primary_height())
    panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
        NSMakeRect(x, y, w, h), NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel,
        NSBackingStoreBuffered, False)
    panel.setReleasedWhenClosed_(False)
    panel.setAnimationBehavior_(2)  # NSWindowAnimationBehaviorNone: hide/show without the 280 ms fade
    panel.setLevel_(FLASH_LEVEL)
    panel.setHidesOnDeactivate_(False)
    panel.setIgnoresMouseEvents_(True)
    panel.setOpaque_(False)
    panel.setBackgroundColor_(NSColor.clearColor())
    panel.setHasShadow_(False)
    panel.setCollectionBehavior_(NSWindowCollectionBehaviorCanJoinAllSpaces
                                 | NSWindowCollectionBehaviorFullScreenAuxiliary)
    view = panel.contentView()
    if view is not None:
        view.setWantsLayer_(True)
        layer = view.layer()
        if layer is not None:
            r, g, b = (int(color[i:i + 2], 16) / 255.0 for i in (1, 3, 5))
            layer.setBorderWidth_(float(width))
            layer.setBorderColor_(CGColorCreateGenericRGB(r, g, b, 1.0))
            layer.setShadowColor_(CGColorCreateGenericRGB(0.0, 0.0, 0.0, 1.0))
            layer.setShadowOpacity_(0.55)
            layer.setShadowRadius_(2.0)
            layer.setShadowOffset_((0.0, 0.0))
    panel.orderFrontRegardless()
    NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(0.02))
    return panel


def frame_visible(handle, show):
    """Take a frame panel off screen or put it back without activating the app."""
    if handle is None:
        return
    from Foundation import NSDate, NSRunLoop
    if show:
        handle.setAlphaValue_(1.0)
        handle.orderFrontRegardless()
    else:
        handle.setAlphaValue_(0.0)
        handle.orderOut_(None)
    NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(0.02))


def frame_close(handle):
    """Take a frame panel down."""
    if handle is not None:
        handle.orderOut_(None)
        handle.close()


def toast(text):
    """A note in the top right corner of the display with the menu bar, just under the menu bar,
    the way a notification shows: the app's name over the text, wrapped to fit, on the system's
    own frosted panel (light or dark, as the Mac is set). It never takes focus or clicks, and it
    shows over a full-screen app too. Returns it, as the handle."""
    from AppKit import (NSBackingStoreBuffered, NSColor, NSFont, NSMakeRect, NSPanel, NSScreen, NSTextField,
                        NSVisualEffectView, NSWindowCollectionBehaviorCanJoinAllSpaces,
                        NSWindowCollectionBehaviorFullScreenAuxiliary, NSWindowStyleMaskBorderless,
                        NSWindowStyleMaskNonactivatingPanel)
    pad, gap, width = 14, 3, 340
    title = NSTextField.labelWithString_(APP_NAME)
    title.setFont_(NSFont.boldSystemFontOfSize_(13))
    body = NSTextField.wrappingLabelWithString_(text)
    body.setFont_(NSFont.systemFontOfSize_(13))
    body.setPreferredMaxLayoutWidth_(width - 2 * pad)
    title_h, body_h = title.fittingSize().height, body.fittingSize().height
    height = pad + title_h + gap + body_h + pad
    room = NSScreen.screens()[0].visibleFrame()  # below the menu bar, beside the Dock
    x = room.origin.x + room.size.width - width - 12
    y = room.origin.y + room.size.height - height - 12
    panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
        NSMakeRect(x, y, width, height), NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel,
        NSBackingStoreBuffered, False)
    panel.setReleasedWhenClosed_(False)
    panel.setLevel_(FLASH_LEVEL)
    panel.setIgnoresMouseEvents_(True)
    panel.setOpaque_(False)
    panel.setBackgroundColor_(NSColor.clearColor())
    panel.setHasShadow_(True)
    panel.setCollectionBehavior_(NSWindowCollectionBehaviorCanJoinAllSpaces
                                 | NSWindowCollectionBehaviorFullScreenAuxiliary)
    frosted = NSVisualEffectView.alloc().initWithFrame_(NSMakeRect(0, 0, width, height))
    frosted.setMaterial_(6)  # NSVisualEffectMaterialPopover
    frosted.setBlendingMode_(0)  # behind the window
    frosted.setState_(1)  # active, even though the app isn't
    frosted.setWantsLayer_(True)
    frosted.layer().setCornerRadius_(12)
    frosted.layer().setMasksToBounds_(True)
    title.setFrame_(NSMakeRect(pad, height - pad - title_h, width - 2 * pad, title_h))
    body.setFrame_(NSMakeRect(pad, pad, width - 2 * pad, body_h))
    frosted.addSubview_(title)
    frosted.addSubview_(body)
    panel.setContentView_(frosted)
    panel.orderFrontRegardless()
    panel.invalidateShadow()  # the shadow follows the rounded card, not the square it sits in
    return panel


def untoast(handle):
    """Take a toast down."""
    unflash(handle)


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


def _set_languages(request):
    """Let the text reader find the language itself (macOS 13 and later), or else give it the
    person's own languages that it can read (it reads only English when told nothing)."""
    try:
        if request.respondsToSelector_("setAutomaticallyDetectsLanguage:"):
            request.setAutomaticallyDetectsLanguage_(True)
            return
        from Foundation import NSLocale
        supported, _error = request.supportedRecognitionLanguagesAndReturnError_(None)
        preferred = [str(tag) for tag in NSLocale.preferredLanguages()]
        request.setRecognitionLanguages_(pick_languages(preferred, [str(tag) for tag in supported or []]))
    except Exception:
        log.info("the text reader keeps its default language: " + traceback.format_exc().strip().splitlines()[-1])


def _vision(png, each, language_correction=True):
    """Run Vision's text reader on png and call each(line, its best reading) for every line it
    found, inside the autorelease pool the results live in."""
    import objc
    import Vision
    from Foundation import NSDictionary
    with objc.autorelease_pool():
        # a Python {} for the options raises "key does not exist"; an NSDictionary works
        handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(_nsdata(png), NSDictionary.dictionary())
        request = Vision.VNRecognizeTextRequest.alloc().init()
        request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
        request.setUsesLanguageCorrection_(language_correction)
        _set_languages(request)
        ok, error = handler.performRequests_error_([request], None)
        if not ok:
            raise core.OcrUnavailable(f"the macOS text reader failed: {error}")
        for found in request.results() or []:
            best = found.topCandidates_(1)
            if best:
                each(found, best[0])


def _read_png(png):
    lines = []

    def each(found, best):
        box = found.boundingBox()  # 0 to 1, from the bottom-left
        lines.append((round(1 - (box.origin.y + box.size.height), 4), round(box.origin.x, 4), str(best.string())))
    _vision(png, each)
    return core.join_lines(lines)


def _read_words_png(png, width, height):
    """(line, text, left, top, right, bottom) of each word, in the pixels of the width x height
    picture png is. A line's start and its top and bottom come from the line's own box; a word's
    place along the line from its range, which Vision gives only roughly (up to 7 points off,
    measured), so the first word starts where the line does."""
    words = []

    def each(found, best):
        number = len({word[0] for word in words})
        line = found.boundingBox()  # 0 to 1, from the bottom-left
        top, bottom = (1 - line.origin.y - line.size.height) * height, (1 - line.origin.y) * height
        text = str(best.string())
        for index, match in enumerate(re.finditer(r"\S+", text)):
            got = best.boundingBoxForRange_error_((match.start(), match.end() - match.start()), None)
            piece = got[0] if isinstance(got, tuple) else got
            box = piece.boundingBox() if piece is not None else line
            left = line.origin.x if index == 0 else box.origin.x
            words.append((number, match.group(), left * width, top, (box.origin.x + box.size.width) * width, bottom))
    _vision(png, each, language_correction=False)
    return words


def _read_on_helper(png, seconds, read=_read_png):
    done = {}

    def work():
        with _ocr_lock:
            try:
                done["value"] = read(png)
            except BaseException as error:
                done["error"] = error
    worker = threading.Thread(target=work, name="snipper-ocr", daemon=True)
    worker.start()
    worker.join(seconds)
    if worker.is_alive():
        raise core.OcrUnavailable("the macOS text reader didn't answer.")
    if "error" in done:
        raise done["error"]
    return done["value"]


def ocr(img):
    """The words in a PIL image, lines top to bottom, through macOS's own text reader (Vision).
    Raises core.OcrUnavailable with a plain reason when it can't read. The first read on a
    computer waits while macOS prepares the reader (warm_up starts that early)."""
    factor = core.ocr_scale(img.width, img.height, 16000)
    if factor != 1:
        img = img.resize((max(1, round(img.width * factor)), max(1, round(img.height * factor))),
                         Image.Resampling.LANCZOS)
    return _read_on_helper(_png_bytes(img.convert("RGB")), 60)


def ocr_words(img):
    """The words in a PIL image and where each is: (line, text, left, top, right, bottom) in the
    picture's own pixels, through the same reader as ocr. Raises core.OcrUnavailable as ocr does."""
    factor = core.ocr_scale(img.width, img.height, 16000)
    if factor != 1:
        img = img.resize((max(1, round(img.width * factor)), max(1, round(img.height * factor))),
                         Image.Resampling.LANCZOS)
    width, height = img.size
    words = _read_on_helper(_png_bytes(img.convert("RGB")), 60, read=lambda png: _read_words_png(png, width, height))
    return core.word_boxes(words, factor)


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
        """Replace the menu: (label, action) rows, None for a separator; a row whose action is None
        is greyed out. A shortcut after a tab in a label is drawn the Mac way, on the right."""
        from AppKit import NSMenu, NSMenuItem
        items, cid = [], 0
        built = NSMenu.alloc().initWithTitle_("SnipJack")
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
            entry.setEnabled_(action is not None)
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
        self._codes = {}  # action -> (Carbon modifiers, key code) it's registered with
        self._layout_watch = None

    def _register(self, action, combo, keys=None):
        """Register combo for action, its letter or digit on the key that types it in the current
        layout (keys, see key_codes), exclusively, so no other app can take it while this one
        holds it; a plain reason when that can't be done."""
        try:
            mods, code = combo_codes(combo, _layout_keys() if keys is None else keys)
        except ValueError:
            return f'"{combo}" is not a shortcut this app can use.'
        return self._hold(action, combo, mods, code)

    def _hold(self, action, combo, mods, code):
        """Register these Carbon modifiers and key code as action's hotkey (for combo); a plain
        reason when that can't be done."""
        import quickmachotkey as q
        from quickmachotkey._MinimalHIToolbox import GetEventDispatcherTarget, RegisterEventHotKey
        q.registrationCounter += 1
        hid = q.registrationCounter
        q.hotKeyHandlers[hid] = lambda: self._pressed(action)
        status, ref = RegisterEventHotKey(code, mods, (q._QMHK, hid), GetEventDispatcherTarget(), _HOTKEY_EXCLUSIVE,
                                          None)
        if status not in (0, _HOTKEY_TAKEN):  # not refused for being taken: try once without exclusive
            log.warning(f"an exclusive hotkey for {combo} was refused ({status}); registering it plainly")
            status, ref = RegisterEventHotKey(code, mods, (q._QMHK, hid), GetEventDispatcherTarget(), 0, None)
        if status != 0 or ref is None:  # -9878: someone holds it already
            q.hotKeyHandlers.pop(hid, None)
            return core.taken_message([combo])
        self._held[action] = (ref, hid)
        self._combos[action] = combo
        self._codes[action] = (mods, code)
        return None

    def watch_layout(self):
        """Register the hotkeys again whenever the keyboard's input source changes (see relayout)."""
        from Foundation import NSDistributedNotificationCenter
        self._layout_watch = _watcher(self.relayout)
        NSDistributedNotificationCenter.defaultCenter().addObserver_selector_name_object_suspensionBehavior_(
            self._layout_watch, "changed:", _LAYOUT_NOTE, None, 4)  # 4: deliver even while this app is inactive

    def relayout(self):
        """The input source changed: read the layout again and move each hotkey whose letter or digit
        sits on another key now. All the moving ones are let go first, since two of them can swap
        keys (Control+Option+A and Control+Option+Q between QWERTY and AZERTY) and neither new key
        is free while the other holds it. One whose new key can't be had goes back on its old key,
        and the log says why."""
        _layout.clear()
        keys = _layout_keys()
        wanted = {}
        for action, combo in self._combos.items():
            try:
                wanted[action] = combo_codes(combo, keys)
            except ValueError:
                pass
        moving = [action for action in moved_hotkeys(self._codes, wanted) if action in self._held]
        before = {action: self._codes[action] for action in moving}
        for action in moving:
            self._release(self._held.pop(action))
            self._codes.pop(action, None)
        for action in moving:
            combo = self._combos[action]
            problem = self._hold(action, combo, *wanted[action])
            if problem:
                log.warning(f"the keyboard layout changed, and {combo} stays on its old key: {problem}")
                if self._hold(action, combo, *before[action]):
                    log.error(f"{combo} couldn't go back on its old key either, so it's off until it's set again")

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
                self._codes.pop(action, None)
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
        self._codes.clear()
        if self._layout_watch is not None:
            from Foundation import NSDistributedNotificationCenter
            NSDistributedNotificationCenter.defaultCenter().removeObserver_(self._layout_watch)
            self._layout_watch = None
        if self.tray is not None:
            self.tray.remove()


def start_hotkeys(bindings, on_action, tray=None, timeout=5.0):
    """Register the hotkeys and put up the menu bar icon; call it on Tk's thread."""
    hotkeys = Hotkeys(on_action)
    for action, combo in bindings:
        if hotkeys._register(action, combo):
            hotkeys.failed.append(combo)
    try:
        hotkeys.watch_layout()
    except Exception:
        log.error("hotkeys won't follow a change of keyboard layout: " + traceback.format_exc())
    if tray:
        try:
            hotkeys.tray = Tray(on_action, **tray)
        except Exception:
            log.error(traceback.format_exc())
    return hotkeys


# ---- one copy at a time ----

_held_locks = []  # the lock files this process holds, open for as long as it lives
_SOCKET_PATH_MAX = 103  # bytes: sun_path holds 104, with the closing zero


def default_instance():
    """The instance a copy runs as when --instance isn't given (see instance_for_bundle): "main"
    only for the release app, by the bundle id it's running as."""
    from Foundation import NSBundle
    found = NSBundle.mainBundle().bundleIdentifier()
    return instance_for_bundle(str(found) if found else None)


def _runtime_dir(folder=None):
    """Where the instance locks and show sockets live: the app's own data folder (core.data_dir,
    whatever --data-dir says, so two copies of one instance always meet), which only this user can
    write. Not TMPDIR, which falls back to the shared /tmp when it isn't set."""
    folder = Path(folder) if folder is not None else core.data_dir()
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    return folder


def _private(folder):
    """Whether folder is a real folder (not a link) that this user owns and nobody else can write."""
    try:
        info = os.lstat(folder)
    except OSError:
        return False
    return stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o022


def claim_instance(name, folder=None):
    r"""Take the named lock (a locked file in the data folder, or folder); False when another copy
    already holds it. A lock that can't be opened at all (say the name is a link: it's opened
    without following one) is logged and this copy runs without it.

    >>> import os, tempfile
    >>> folder, name = tempfile.mkdtemp(), f"Local\\snipjack-doctest-{os.getpid()}"
    >>> claim_instance(name, folder), claim_instance(name, folder)
    (True, False)
    >>> os.symlink(os.path.join(folder, "elsewhere"), os.path.join(folder, "linked.lock"))
    >>> claim_instance("Local\\snipjack-linked", folder), os.path.exists(os.path.join(folder, "elsewhere"))
    (True, False)
    """
    try:
        fd = os.open(_runtime_dir(folder) / runtime_name(name, "lock"), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    except OSError:
        log.error("couldn't open the instance lock, so this copy runs without one: " + traceback.format_exc())
        return True
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return False
    except OSError:
        os.close(fd)
        log.error("couldn't lock the instance lock, so this copy runs without one: " + traceback.format_exc())
        return True
    _held_locks.append(fd)
    return True


def _socket_path(name, folder=None):
    """The show socket's path: in the data folder, or, when that path is too long for a socket (a
    very long user name), in TMPDIR if that is a private folder; None when neither will do."""
    path = str(_runtime_dir(folder) / runtime_name(name, "sock"))
    if len(os.fsencode(path)) <= _SOCKET_PATH_MAX:
        return path
    spare = os.environ.get("TMPDIR")
    if spare and _private(spare):
        path = os.path.join(spare, runtime_name(name, "sock"))
        if len(os.fsencode(path)) <= _SOCKET_PATH_MAX:
            return path
    log.error(f"no folder for the show socket: {path} is too long")
    return None


def signal_show(name, folder=None):
    r"""Ask the copy serving the named socket to open its window; False when none serves it.

    >>> import os, tempfile, threading
    >>> folder, name = tempfile.mkdtemp(), f"Local\\snipjack-doctest-{os.getpid()}-show"
    >>> signal_show(name, folder)
    False
    >>> shown = threading.Event()
    >>> serve_show(name, shown.set, folder)
    True
    >>> signal_show(name, folder), shown.wait(2), serve_show(name, shown.set, folder)
    (True, True, False)
    >>> oct(os.stat(os.path.join(folder, "doctest-%d-show.sock" % os.getpid())).st_mode & 0o777)
    '0o600'
    """
    path = _socket_path(name, folder)
    if path is None:
        return False
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    client.settimeout(2)
    try:
        client.connect(path)
        client.sendall(b"show")
        return True
    except OSError:
        return False
    finally:
        client.close()


def serve_show(name, on_show, folder=None):
    """Listen on the named socket (only this user can reach it) and call on_show() (on a helper
    thread) each time someone signals. False when another copy serves it already, or when the path
    holds something that isn't a socket, which is left alone."""
    path = _socket_path(name, folder)
    if path is None:
        return False
    try:
        found = os.lstat(path)
    except FileNotFoundError:
        found = None
    except OSError:
        log.error(traceback.format_exc())
        return False
    if found is not None:
        if not stat.S_ISSOCK(found.st_mode):
            log.error(f"{path} isn't a socket, so this copy can't be asked to show its window")
            return False
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            probe.connect(path)  # says nothing: a live server only shows its window for b"show"
            return False
        except OSError:
            pass
        finally:
            probe.close()
        try:
            os.unlink(path)  # left by a copy that didn't get to clean up
        except OSError:
            log.error(traceback.format_exc())
            return False
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        server.bind(path)
        os.chmod(path, 0o600)
        server.listen(4)
    except OSError:
        log.error(traceback.format_exc())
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

_ICONS_MADE = set()  # the icon files this run has written


def make_icon(folder, watching=False):
    """The menu bar icon (with watching, the one with a dot) as a PNG in folder, written once a run,
    so one left there by an earlier version is replaced; returns its path. The app's own icon is in
    its bundle.

    >>> import tempfile
    >>> folder = tempfile.mkdtemp()
    >>> (Path(folder) / GLYPH_FILE).write_bytes(b"an older version's glyph")
    24
    >>> plain, dotted = make_icon(folder), make_icon(folder, watching=True)
    >>> plain.name, dotted.name, plain.read_bytes()[:4], plain.read_bytes() != dotted.read_bytes()
    ('snipper-menubar.png', 'snipper-menubar-watch.png', b'\\x89PNG', True)
    """
    path = Path(folder) / (WATCH_GLYPH_FILE if watching else GLYPH_FILE)
    if path not in _ICONS_MADE or not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        menu_glyph(watching).save(path, "PNG", dpi=(144, 144))
        _ICONS_MADE.add(path)
    return path


def window_icon(root, path):
    """Nothing to do: a Mac app's windows don't carry an icon."""


def promote_tray_icon(tooltip):
    """Nothing to do: the menu bar shows every icon."""
    return True


# ---- starting at sign-in ----

def _agent_path(name):
    return Path.home() / "Library" / "LaunchAgents" / f"{launch_agent_label(name)}.plist"


def autostart_blocked():
    """Why this copy can't be set to start at sign-in, in plain words, or None (see
    blocked_location): the app has to be moved to Applications first."""
    return blocked_location(sys.executable)


def autostart(enabled, name, args=None):
    """Start the app at sign-in or stop doing so: a LaunchAgent named for name (see
    launch_agent_label) that runs args. macOS loads it at the next sign-in. True when that took.
    Refused (False, with the reason in the log) for a program that won't be there at the next
    sign-in (see blocked_location)."""
    path = _agent_path(name)
    try:
        if enabled:
            reason = blocked_location(args[0])
            if reason:
                log.error(f"not starting {args[0]} at sign-in: {reason}")
                return False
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


def agent_runs(path):
    """True when the LaunchAgent at path is there and the program it starts still is too.

    >>> import os, plistlib, sys, tempfile
    >>> folder = tempfile.mkdtemp()
    >>> here, gone = os.path.join(folder, "here.plist"), os.path.join(folder, "gone.plist")
    >>> with open(here, "wb") as f: plistlib.dump({"ProgramArguments": [sys.executable, "--hidden"]}, f)
    >>> with open(gone, "wb") as f: plistlib.dump({"ProgramArguments": [os.path.join(folder, "moved.app")]}, f)
    >>> agent_runs(here), agent_runs(gone), agent_runs(os.path.join(folder, "none.plist"))
    (True, False, False)
    """
    try:
        with open(path, "rb") as f:
            program = (plistlib.load(f).get("ProgramArguments") or [None])[0]
    except (OSError, ValueError, plistlib.InvalidFileException):
        return False
    return isinstance(program, str) and os.path.exists(program)


def autostart_enabled(name):
    """True when the LaunchAgent for name is there and still starts a program that exists (one
    left behind by a copy that was moved or deleted counts as off).

    >>> autostart_enabled("SnipJack (no such copy)")
    False
    """
    return agent_runs(_agent_path(name))


# ---- installing a newer version ----

# Signed with a Developer ID certificate (Apple's chain, the Developer ID CA, a Developer ID
# Application leaf) by this developer's team: what the disk image has to satisfy.
DEVELOPER_ID = ('anchor apple generic and certificate 1[field.1.2.840.113635.100.6.2.6] '
                f'and certificate leaf[field.1.2.840.113635.100.6.1.13] and certificate leaf[subject.OU] = "{TEAM_ID}"')
# ...and, for the app in it, this bundle id too: the release app's own designated requirement,
# which macOS keeps the Screen Recording and Accessibility permissions under, so an app that
# passes it keeps them.
UPDATE_REQUIREMENT = f'identifier "{BUNDLE_ID}" and {DEVELOPER_ID}'
# Run by /bin/sh once the app has quit: $1 its pid, $2 the checked new app, $3 the app it
# replaces, $4 1 to open it again. The old app is put back if the new one can't be moved in.
_SWAP = r'''pid=$1 new=$2 target=$3 relaunch=$4
i=0
while kill -0 "$pid" 2>/dev/null && [ "$i" -lt 600 ]; do /bin/sleep 0.1; i=$((i + 1)); done
if kill -0 "$pid" 2>/dev/null; then echo "it never quit; nothing changed"; /bin/rm -rf "$new"; exit 1; fi
old="$target.old"
/bin/rm -rf "$old"
if /bin/mv "$target" "$old"; then
  if /bin/mv "$new" "$target"; then /bin/rm -rf "$old"; /usr/bin/touch "$target"; echo "swapped in $target"
  else /bin/mv "$old" "$target"; echo "couldn't move the new app in; the old one is back"; fi
else /bin/rm -rf "$new"; echo "couldn't move $target aside; nothing changed"; fi
if [ "$relaunch" = 1 ]; then /usr/bin/open "$target" --args --hidden; fi
'''


def update_target(instance):
    """(the app an update replaces, None), or (None, why it can't update itself): only the
    release app, run as the main copy, from a folder this user can write to and no other user
    can (owned by this user or by root, not writable by everyone), since the checked copy waits
    there until the app has quit.

    >>> update_target("main")
    (None, 'it runs from source, not as an installed app')
    """
    if not getattr(sys, "frozen", False):
        return None, "it runs from source, not as an installed app"
    if instance != "main":
        return None, f"it's the {instance} copy, not the main one"
    exe = Path(sys.executable).resolve()
    bundle = exe.parents[2] if len(exe.parents) > 2 else exe
    if exe.parent.name != "MacOS" or bundle.suffix != ".app":
        return None, f"{exe} isn't inside an app"
    blocked = blocked_location(exe)
    if blocked:
        return None, blocked
    try:
        with open(bundle / "Contents" / "Info.plist", "rb") as f:
            bundle_id = plistlib.load(f).get("CFBundleIdentifier")
    except (OSError, ValueError, plistlib.InvalidFileException) as error:
        return None, f"couldn't read its Info.plist ({error})"
    if bundle_id != BUNDLE_ID:
        return None, f"it's a test build ({bundle_id})"
    if not os.access(bundle.parent, os.W_OK):
        return None, f"this user can't change {bundle.parent}"
    folder = os.stat(bundle.parent)
    if folder.st_uid not in (0, os.getuid()) or folder.st_mode & stat.S_IWOTH:
        return None, f"other users can change {bundle.parent}"
    return bundle, None


def _succeeds(args, log, timeout=300):
    """Run a command with its output in the log file (never a pipe: hdiutil's helper outlives it
    and would hold one open). True only when it finished in time with exit code 0: a check that
    hangs or can't start is a check that failed.

    >>> import tempfile
    >>> log = Path(tempfile.mkdtemp()) / "update.log"
    >>> _succeeds(["/usr/bin/true"], log), _succeeds(["/usr/bin/false"], log), _succeeds(["/bin/sleep", "5"], log, timeout=0.2)
    (True, False, False)
    >>> _succeeds(["/no/such/program"], log)
    False
    """
    with open(log, "ab") as out:
        out.write(f"$ {' '.join(map(str, args))}\n".encode())
        out.flush()
        try:
            return subprocess.run([str(a) for a in args], stdin=subprocess.DEVNULL, stdout=out, stderr=out,
                                  timeout=timeout).returncode == 0
        except (OSError, subprocess.TimeoutExpired) as error:
            out.write(f"{error!r}\n".encode())
            return False


def check_update_app(app, version, log):
    """Refuse (UpdateError) an app that isn't signed by this app's developer under its bundle id,
    that Gatekeeper wouldn't open (signed and notarized), or that isn't the version expected.

    >>> import tempfile
    >>> folder = Path(tempfile.mkdtemp())
    >>> fake = folder / "SnipJack.app"
    >>> (fake / "Contents").mkdir(parents=True)
    >>> with open(fake / "Contents" / "Info.plist", "wb") as f: plistlib.dump({"CFBundleIdentifier": BUNDLE_ID}, f)
    >>> check_update_app(fake, "9.9.9", folder / "update.log")
    Traceback (most recent call last):
    ...
    snipper.update.UpdateError: the new copy isn't signed by SnipJack's developer
    """
    if not _succeeds(["/usr/bin/codesign", "--verify", "--deep", "--strict", "-R", "=" + UPDATE_REQUIREMENT, app], log):
        raise UpdateError(f"the new copy isn't signed by {APP_NAME}'s developer")
    if not _succeeds(["/usr/sbin/spctl", "--assess", "--type", "execute", app], log):
        raise UpdateError("macOS's Gatekeeper won't open the new copy")
    try:
        with open(Path(app) / "Contents" / "Info.plist", "rb") as f:
            found = plistlib.load(f).get("CFBundleShortVersionString")
    except (OSError, ValueError, plistlib.InvalidFileException):
        found = None
    if core.version_key(str(found)) != core.version_key(version):
        raise UpdateError(f"the download is version {found}, not {version}")


def prepare_update(download, version, work, target):
    """Check the downloaded disk image is signed by this developer and that Gatekeeper takes it
    (before it's opened at all), open it, copy its app in beside target (as .SnipJack-update.app,
    so the swap is a rename on one disk) and check that copy (check_update_app); returns it.
    Raises UpdateError, with the copy taken away. The disk image is put away again whatever
    happens."""
    work, target = Path(work), Path(target)
    log, disk = work / "update.log", work / "disk"
    if not _succeeds(["/usr/bin/codesign", "--verify", "--strict", "-R", "=" + DEVELOPER_ID, download], log):
        raise UpdateError(f"the disk image isn't signed by {APP_NAME}'s developer")
    if not _succeeds(["/usr/sbin/spctl", "--assess", "--type", "open", "--context", "context:primary-signature",
                      download], log):
        raise UpdateError("macOS's Gatekeeper won't open the disk image")
    disk.mkdir(parents=True, exist_ok=True)
    if not _succeeds(["/usr/bin/hdiutil", "attach", "-nobrowse", "-readonly", "-noautoopen", "-mountpoint", disk,
                      download], log):
        raise UpdateError("couldn't open the disk image")
    staged = target.with_name(f".{APP_NAME}-update.app")
    try:
        shutil.rmtree(staged, ignore_errors=True)
        if staged.exists() or not _succeeds(["/usr/bin/ditto", disk / f"{APP_NAME}.app", staged], log):
            raise UpdateError(f"couldn't copy the new app into {target.parent}")
        check_update_app(staged, version, log)
    except UpdateError:
        shutil.rmtree(staged, ignore_errors=True)
        raise
    finally:
        _succeeds(["/usr/bin/hdiutil", "detach", disk, "-force"], log, timeout=60)
    return staged


def _swap_args(pid, new, target, relaunch):
    """The command that swaps new in for target once pid has quit (_SWAP), its paths passed as
    arguments, never written into the script.

    >>> import tempfile
    >>> folder = Path(tempfile.mkdtemp())
    >>> for name in ("SnipJack.app", ".SnipJack-update.app"):
    ...     (folder / name).mkdir()
    ...     _ = (folder / name / "which").write_text(name)
    >>> gone = subprocess.Popen(["/usr/bin/true"])
    >>> _ = gone.wait()
    >>> def swap():
    ...     args = _swap_args(gone.pid, folder / ".SnipJack-update.app", folder / "SnipJack.app", False)
    ...     return subprocess.run(args, capture_output=True, text=True).stdout.strip()
    >>> swap() == f"swapped in {folder / 'SnipJack.app'}"
    True
    >>> (folder / "SnipJack.app" / "which").read_text(), sorted(p.name for p in folder.iterdir())
    ('.SnipJack-update.app', ['SnipJack.app'])
    >>> swap(), sorted(p.name for p in folder.iterdir())  # no new app this time: the old one stays
    ("couldn't move the new app in; the old one is back", ['SnipJack.app'])
    """
    return ["/bin/sh", "-c", _SWAP, "snipjack-update", str(pid), str(new), str(target), "1" if relaunch else "0"]


def start_update(prepared, target, log, relaunch=True):
    """Once this app has quit, swap prepared in for target and open it again: a shell outside the
    bundle does it (_SWAP), since an app can't replace itself while it runs. True once it started."""
    with open(log, "ab") as out:
        subprocess.Popen(_swap_args(os.getpid(), prepared, target, relaunch), stdin=subprocess.DEVNULL, stdout=out,
                         stderr=out, start_new_session=True, close_fds=True)
    return True


# ---- what the app's windows need to know ----

_APPLE_EVENTS = {  # Tk's handlers for these Apple Events would run a script or open a file: they only log here
    "::tk::mac::DoScriptText": "run a script", "::tk::mac::DoScriptFile": "run a script file",
    "::tk::mac::OpenDocument": "open a document", "::tk::mac::PrintDocument": "print a document",
    "::tk::mac::LaunchURL": "open a link",
}


def _ignore_apple_event(what):
    def handler(*args):
        log.warning(f"ignored an Apple Event asking this app to {what} ({len(args)} argument(s))")
        return ""
    return handler


def withdraw_now(toplevel):
    """Hide a window of this app before copying or clicking what it covered. macOS fades a hidden
    window out instead, and the window server still lists (and draws) it for about 280 ms
    (measured: 270 and 287 ms; 19 ms with the fade off), longer than the app waits after hiding it
    (WITHDRAW_SETTLE_MS), so its fade is turned off first (NSWindowAnimationBehaviorNone). That's
    done here, in the app's own code, never from a Tk event: a window event can come inside
    AppKit's own call (un-minimizing a window), where Python can't run (it aborted the app)."""
    try:
        window = _nswindow(toplevel)
        if window is not None and window.animationBehavior() != 2:
            window.setAnimationBehavior_(2)
    except Exception:
        log.error(traceback.format_exc())
    toplevel.withdraw()


def tk_started(root, on_quit=None, on_reopen=None):
    """Tk is up: in its first idle moment make this a menu bar app (no Dock icon, no menu bar of its
    own; Tk sets the ordinary policy as it starts), route macOS's quit (also Quit and Reopen after a
    permission changes) and reopen requests, and start preparing the text reader. Apple Events that
    ask Tk to run a script (it would run any Tcl another app sends) or open, print or launch
    something are only logged."""
    def accessory():
        from AppKit import NSApplication, NSApplicationActivationPolicyAccessory
        NSApplication.sharedApplication().setActivationPolicy_(NSApplicationActivationPolicyAccessory)
    for command, what in _APPLE_EVENTS.items():
        root.createcommand(command, _ignore_apple_event(what))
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
    """Before the first map. "pick" and "card": a borderless window that can still take keys,
    which an overrideredirect one can't on a Mac; "orb": borderless without activating; "show": a
    see-through borderless one. Returns the canvas background color to use (None unless "show")."""
    if kind in ("pick", "card"):
        top.tk.call("::tk::unsupported::MacWindowStyle", "style", top._w, "plain", "none")
        return None
    top.overrideredirect(True)
    if kind == "orb":
        return None
    top.attributes("-transparent", True)
    top.configure(bg="systemTransparent")
    return "systemTransparent"


def _round_layer(window, radius, border_hex, shadow=False):
    from AppKit import NSColor
    from Quartz import CGColorCreateGenericRGB
    window.setOpaque_(False)
    window.setBackgroundColor_(NSColor.clearColor())
    window.setHasShadow_(shadow)
    view = window.contentView()
    if view is not None:
        view.setWantsLayer_(True)
        layer = view.layer()
        if layer is not None:
            layer.setCornerRadius_(float(radius))
            layer.setMasksToBounds_(True)
            layer.setBorderWidth_(1.0)
            r, g, b = (int(border_hex[i:i + 2], 16) / 255.0 for i in (1, 3, 5))
            layer.setBorderColor_(CGColorCreateGenericRGB(r, g, b, 1.0))
    if shadow:
        window.invalidateShadow()


def overlay_shown(top, screen, kind):
    """Map the overlay, then raise its level and only then set its frame: macOS pushes a borderless
    window below the menu bar unless its level is above the bar's when the frame is set. (Tk's
    -topmost would put the level back to 19.) A "pick" window takes the keys; a "show" window lets
    every click through; an "orb" stays visible at FLASH_LEVEL without activating; a "card" comes
    front at FLASH_LEVEL and takes the keyboard."""
    top.update_idletasks()
    window = _nswindow(top)
    if window is None:
        return
    if kind == "orb":
        from AppKit import (NSWindowCollectionBehaviorCanJoinAllSpaces,
                            NSWindowCollectionBehaviorFullScreenAuxiliary)
        window.setLevel_(FLASH_LEVEL)
        window.setHidesOnDeactivate_(False)
        window.setCollectionBehavior_(NSWindowCollectionBehaviorCanJoinAllSpaces
                                      | NSWindowCollectionBehaviorFullScreenAuxiliary)
        window.setFrame_display_(top_left_to_ns(screen[:4], _primary_height()), True)
        # no shadow: the orb sits GAP off the question and stays up while it's copied, and a window's
        # shadow falls on the question's picture (measured: 3.5% of a small area, so every recheck failed)
        _round_layer(window, min(14.0, screen[3] / 2.0), "#555b65", shadow=False)
        window.orderFrontRegardless()
        return
    if kind == "card":
        from AppKit import NSApplicationActivateIgnoringOtherApps, NSRunningApplication
        window.setLevel_(FLASH_LEVEL)
        window.setFrame_display_(top_left_to_ns(screen[:4], _primary_height()), True)
        _round_layer(window, 12.0, "#807d75", shadow=True)
        NSRunningApplication.currentApplication().activateWithOptions_(NSApplicationActivateIgnoringOtherApps)
        window.makeKeyAndOrderFront_(None)
        return
    window.setLevel_(OVERLAY_LEVEL)
    window.setFrame_display_(top_left_to_ns(screen[:4], _primary_height()), True)
    if kind == "show":
        window.setIgnoresMouseEvents_(True)
    else:
        from AppKit import NSApplicationActivateIgnoringOtherApps, NSRunningApplication
        NSRunningApplication.currentApplication().activateWithOptions_(NSApplicationActivateIgnoringOtherApps)
        window.makeKeyAndOrderFront_(None)


def overlay_visible(top, show):
    """Take an overlay off screen or put it back without activating the app, ticking the run loop
    once so screencapture never catches a stale frame."""
    window = _nswindow(top)
    if window is None:
        top.attributes("-alpha", 1.0 if show else 0.0)
        top.update()
        return
    if show:
        window.setAlphaValue_(1.0)
        if getattr(top, "_was_key_before_hide", False):
            top._was_key_before_hide = False
            window.makeKeyAndOrderFront_(None)
        else:
            window.orderFrontRegardless()
    else:
        top._was_key_before_hide = bool(window.isKeyWindow())
        window.setAlphaValue_(0.0)
        window.orderOut_(None)
    from Foundation import NSDate, NSRunLoop
    NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(0.02))


def event_keysym(event):
    """The keysym a key press stands for (see keysym_for), read with the current keyboard layout."""
    return keysym_for(event.keysym, int(event.keycode), _layout_tables().get("plain"))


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


def own_front():
    """True when this app is the active one (one of its windows has the keyboard). A menu bar app
    is only active once its own window was clicked or brought forward, never from a shortcut alone."""
    from AppKit import NSApplication
    return bool(NSApplication.sharedApplication().isActive())


def put_under(toplevel, window_id):
    """Order a window of this app just under another window (the window server's number), taking
    the keyboard from no one: Tk brings a window it shows again to the front. True when it was
    ordered."""
    if not window_id:
        return False
    try:
        window = _nswindow(toplevel)
        if window is None:
            return False
        window.orderWindow_relativeTo_(-1, int(window_id))  # NSWindowBelow
        return True
    except Exception:
        log.error(traceback.format_exc())
        return False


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
    _post(_keys(combo_codes(combo, _layout_keys())[1], flags))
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
