"""The Windows platform layer: every ctypes and Win32 call the app makes lives here.

plat.mac exports the same names with the same contracts. Coordinates are physical pixels
on the virtual screen (all monitors together; it can start left of or above 0). A rect is
(left, top, right, bottom); a screen is (left, top, width, height). A window "id" is an
opaque value that only needs to compare equal to itself.

Screen
    set_dpi_aware()               Make the process use real pixels, so the box drawn is the box copied.
    set_app_id(app_id)            Name the process for the taskbar, so instances do not group together.
    system_dpi() -> int           Dots per inch of the main display (96 at 100 percent).
    virtual_screen() -> screen    (left, top, width, height) of all monitors together.
    monitors() -> [rect]          Each display's rect in the app's coordinates, the main one first.
                                  A box or a spot counts as on screen only when it is on one of
                                  these (core.valid_box, core.on_monitors), never by the bounding box.
    primary_size() -> (w, h)      Size of the main monitor, for centering windows and hints.
    grab(bbox=None) -> Image      A PIL image of rect bbox, or of the whole virtual screen. Raises
                                  core.PermissionNeeded (the OS hasn't given the permission) or
                                  OSError (it couldn't be copied just now: locked, a secure desktop,
                                  a capture that failed or timed out), and nothing else.
    screen_locked() -> bool       True while the screen is locked or isn't the user's desktop.
                                  Windows: the input desktop isn't "Default", or can't be opened.
                                  Mac: CGSessionCopyCurrentDictionary's CGSSessionScreenIsLocked.

A person at the keyboard
    idle_seconds() -> float       Seconds since the last key or mouse input anywhere, as the OS
                                  counts it (Windows GetLastInputInfo; Mac
                                  CGEventSourceSecondsSinceLastEventType(HIDSystemState, any input)).
    last_injected() -> float      time.monotonic() when this app's last synthetic event went in
                                  (click, press_paste, press_enter), 0.0 before the first.
                                  The app decides "a person touched the keyboard or mouse after T"
                                  as idle_seconds() < now - max(T, last_injected()) - margin
                                  (core.person_touched, margin core.IDLE_MARGIN_S = 0.1 s).
                                  Measured on Windows (this PC, 2026-12-05): GetLastInputInfo counts
                                  SendInput's mouse and key events (idle reads 0 to 16 ms right
                                  after); SetCursorPos and ClipCursor don't move it; GetTickCount
                                  steps by 15 to 16 ms. So every SendInput stamps last_injected,
                                  and the margin covers one step on each reading with room.

Clipboard
    image_to_clipboard(img, png)  Replace the clipboard with img, as a bitmap and as a PNG (png:
                                  its core.png_bytes, when the caller has them). Returns that PNG,
                                  so whatever keeps the picture next needn't make it again.
    text_to_clipboard(text)       Replace the clipboard with plain text.
    clipboard_text() -> str|None  The clipboard's plain text, or None when it holds none.
    clipboard_image_size()        (width, height) of the clipboard's bitmap, or None.
    clear_clipboard()             Empty the clipboard.
    clipboard_seq() -> int        A number that changes whenever anything puts something on the
                                  clipboard (Windows GetClipboardSequenceNumber; Mac changeCount).
                                  The paste re-reads it before each keystroke: a different number
                                  means someone else's clipboard, so it stops.
    All of these raise OSError when the clipboard can't be opened or written.

Windows, keys and the mouse
    window_at(x, y) -> dict|None  The window a click at this point would reach: {"exe", "cls",
                                  "title", "rect", "id"}; exe is the program's file name (Mac: the
                                  app's name), rect a rect or None. Windows: the root of
                                  WindowFromPoint, which skips hidden and click-through windows. Mac:
                                  all on-screen windows top down; the first holding the point with
                                  0 < layer < 20 from another app is returned as itself (so the
                                  under-the-spot check refuses), and the Dock's layer-20 full-screen
                                  window, the menu bar layers and this app's own overlays are skipped.
                                  Mac adds "pid" and "layer"; Windows has no layers and leaves
                                  "layer" out, which the app reads as 0. Picking a paste spot on a
                                  window whose layer isn't 0 is refused (find_window on a Mac only
                                  searches layer 0, so such a target could never be found again).
    window_info(id) -> dict|None  window_at's shape for a window id, or None once it's gone.
    find_window(target, exclude=(), strict=False) -> dict|None
                                  The window a paste should go to now, in window_at's shape (see
                                  core.choose_window; titles compare after core.normalize_title).
                                  Not strict (a paste from the shortcut or the window): the saved id
                                  while it's alive with the same exe and class, whatever its title;
                                  else a visible window of that exe and class with the same title.
                                  Strict (watching): only the saved id, alive, same exe, class and
                                  title. Never another window of the same app. Ids in exclude are
                                  never picked.
    activate(window) -> bool      Restore the window if minimized and bring it to the front; True
                                  once the OS says it's the foreground window (waits up to 1 s).
    foreground_window() -> id|None
                                  The window that really has the keyboard now; None when something
                                  that isn't an ordinary app window has it (a launcher like
                                  Spotlight, Raycast or Alfred, an alert or sheet over the window,
                                  the lock screen). Windows: GetForegroundWindow, a top-level window.
                                  Mac: the AX system-wide focused app's pid and its focused window
                                  must match the top layer-0 window, else None.
    modifiers_down() -> bool      True while Ctrl, Alt, Shift, the Windows key or Enter is held.
    buttons_down() -> bool        True while a mouse button is held.
    press_paste(window=None) -> bool
                                  Send the paste keystroke (Ctrl+V) as one uninterrupted burst.
                                  False when the OS refused it; the app then stops the paste and
                                  says so. Windows sends it to the foreground window and ignores
                                  window. Mac: refused unless window (a window_at dict) holds the
                                  keyboard (the AX focus check); posting to its pid
                                  (CGEventPostToPid) sits behind an off-by-default switch until it is
                                  proven against a real browser and an Electron app.
    press_enter(window=None) -> bool
                                  Send Enter the same way.
    click(x, y, expect=None) -> bool
                                  Left-click at a point: the move and both button events go in as
                                  one burst carrying the point, so a mouse the user moves meanwhile
                                  can't pull the click elsewhere. With expect (a window id), right
                                  before the click (Windows: after the cursor is pinned) the window
                                  a click there reaches must be that window, else no click and
                                  False. False too when the OS refused it.
    cursor() -> (x, y)            Where the mouse is.
    set_cursor(x, y)              Move the mouse without clicking.
    beep()                        The system's warning sound.
    flash(rect, text=None) -> handle|None
                                  Show a see-through tile that never takes focus: plain white over
                                  rect, or with text, a small card of those words centered on rect.
    unflash(handle)               Take that tile down.
    ocr(img) -> str               The words in a PIL image, lines joined top to bottom. Raises
                                  core.OcrUnavailable(reason) when text can't be read here.
    alert(text, title)            A warning box that does not block the caller.
    open_folder(path)             Show a folder in the file manager, making it first if needed.

Hotkeys and the tray
    start_hotkeys(bindings, on_action, tray=None, timeout=5.0) -> Hotkeys
                                  Start the thread that owns the global hotkeys and the tray icon.
                                  bindings: [(action, "ctrl+alt+a"), ...], action in core.HOTKEY_ACTIONS.
                                  on_action(name) is called on that thread for a hotkey or a tray
                                  click, so it must be thread-safe (a queue's put). tray: None, or
                                  {"menu": core.tray_menu(...), "tooltip", "class_name", "icon"}.
                                  A combo the OS refuses never raises.
    Hotkeys.failed                The combos the OS refused (another app holds them), canonical form.
    Hotkeys.tray                  The Tray, or None.
    Hotkeys.rebind(action, combo) -> str|None
                                  Move one action to a new combo ("" turns it off), on the thread
                                  that owns the registration, and wait for it (2 s at most). None
                                  when done; a plain reason when not, and the old combo stays. A
                                  rebind that times out is dropped if it hasn't started (waited for
                                  if it has), so held() then tells the truth.
    Hotkeys.held() -> dict        {action: combo} the thread has registered now; after a timed out
                                  rebind the app takes its settings and window from this.
    Hotkeys.fake(action)          Deliver that action's hotkey as if pressed (for the self-test).
    Hotkeys.stop()                Let the hotkeys go and take the tray icon down.
    Tray.added                    True when the icon made it into the notification area.
    Tray.set_menu(menu)           Replace the right-click menu (same rows as start_hotkeys takes).
    Tray.set_state(icon=None, tooltip=None)
                                  Swap the icon (a make_icon path) and or the tooltip in place.
    Tray.remove()                 Take the icon down.
    Tray.fake_click()             Deliver a left click on the icon (for the self-test).

One copy at a time
    default_instance() -> str     The copy a plain start is when --instance isn't given: "main",
                                  except a Mac returns "dev" when the running bundle id isn't
                                  snipper.BUNDLE_ID (a dev app or python -m snipper), so a dev copy
                                  never shares the release's lock, socket, LaunchAgent or data folder.
    claim_instance(name) -> bool  Take the named lock; False when another copy holds it, including
                                  this same process holding it already (--import-settings in the
                                  self-test relies on that). Windows: a session mutex. Mac: a flock
                                  on a file in the real data folder, never --data-dir, so every copy
                                  of an instance meets at one lock. The Mac versions of these three
                                  take an optional folder for their doctests; the app passes only
                                  the name, on both OSes.
    signal_show(name) -> bool     Ask the copy that serves the named event to open its window.
    serve_show(name, on_show)     Call on_show() (on a helper thread) each time someone signals.

Icon
    make_icon(folder, watching=False) -> Path
                                  Write the app icon (with watching, the one with a red dot) into
                                  folder once, and return its path.
    window_icon(root, path)       Use that icon for every Tk window.
    promote_tray_icon(tooltip)    Windows 11 hides a new tray icon behind the arrow; show the one
                                  whose tooltip is this one. True when it found it.

Starting at sign-in
    autostart(enabled, name, args=None) -> bool
                                  Start the app at sign-in (args: the command as a list, see
                                  core.autostart_args) under the entry called name, or remove that
                                  entry. Windows: a value under HKCU\\...\\CurrentVersion\\Run. True
                                  when it took.
    autostart_enabled(name) -> bool
                                  True when the entry called name is there.
    autostart_blocked() -> str | None
                                  Why sign-in start can't be turned on from where this copy runs
                                  (Mac: "Move SnipJack to Applications first." from a
                                  disk image or AppTranslocation path), or None. Windows: None.

What the app's windows need to know (Windows keeps its old behavior: one overlay over all
monitors, no permissions to ask for, nothing to hand back)
    ui                            A dict: font, hint_size, tag_size, the window's look (display_font,
                                  text_size, small_size, label_size, value_size, button_size,
                                  tab_size, step_size), base_dpi (where
                                  Tk's scaling is 100 percent), wheel_step, paste_key (the Tk event
                                  a paste keystroke arrives as), cancel_buttons, hint_y, click_refused,
                                  os_name, and the flags mac_words, permission_lines (the window shows
                                  a line and a button per missing permission), hand_back (Tk takes the
                                  front whenever it shows a window, so give it back after a paste),
                                  display_scaling (Tk's scaling follows the display's, so text grows
                                  with it), stack_pages (every tab's page stays in the layout,
                                  the open one on top, instead of only the open one) and
                                  event_timer (Python answers a window event from a timer, not
                                  inside it).
    tk_started(root, on_quit=None, on_reopen=None)
                                  Tk is up; on_quit and on_reopen are for the OS's quit and reopen
                                  requests where it sends them.
    permissions() -> dict         {"screen", "access", "listen"}: True where the OS lets the app copy
                                  the screen, click and press keys, and watch clicks. Never asks.
    request_permission(what)      Ask the OS for one of those (the only function that asks).
    tk_window_id(toplevel)        A Tk window's id, as window_at and foreground_window give ids.
    own_window_class() -> str     The "cls" window_at reports for this app's own windows.
    overlay_screens()             [(left, top, width, height, scale)]: one overlay window for each.
    pixel_size(rect) -> (w, h)    The size in pixels of a grab of rect.
    overlay_window(top, kind)     Before the first map: make top a borderless overlay, kind "pick"
                                  (takes keys) or "show" (see-through); returns the background
                                  color its canvas must use (None for "pick").
    overlay_shown(top, screen, kind)
                                  After building it: put the overlay exactly over that screen.
    frame_open(rect, color, width) -> handle or None
                                  Open a native non-activating target outline when the OS needs one.
    frame_visible(handle, show)   Hide or show that native target outline.
    frame_close(handle)           Close that native target outline.
    event_keysym(event) -> str    The keysym a key press in the Change window stands for.
    remember_front() -> token     The app in front now, to hand the front back to after an overlay.
    return_front(token)           Hand it back, when this app still holds the front.
    own_front() -> bool           True when one of this app's own windows has the keyboard (the
                                  window was on top when an action started, not just open).
    put_under(toplevel, window_id) -> bool
                                  Order this app's window just under that window, activating none.

Self-test helpers (a platform may leave these out; the self-test then fails the checks that
need them and says the helper is missing, so a gap never passes quietly)
    watch_clicks()                A `with` block whose .presses lists the screen point of every
                                  synthetic left-button press (not the person's own) as the OS
                                  processed it. Tk's own events are no witness here: Tk can credit a
                                  press to whatever widget the pointer is over when it reads it.
"""
import ctypes
import io
import logging
import os
import queue
import struct
import subprocess
import sys
import threading
import time
import traceback
from ctypes import wintypes
from pathlib import Path

from PIL import Image, ImageGrab

from .. import APP_NAME, core
from ..update import UpdateError

__all__ = [
    "set_dpi_aware", "set_app_id", "system_dpi", "virtual_screen", "primary_size", "monitors", "grab",
    "grab_window", "windows_front_to_back",
    "screen_locked", "idle_seconds", "last_injected", "default_instance",
    "image_to_clipboard", "text_to_clipboard", "clipboard_text", "clipboard_image_size", "clear_clipboard",
    "clipboard_seq",
    "window_at", "window_info", "find_window", "activate", "foreground_window", "modifiers_down", "buttons_down",
    "press_paste", "press_enter", "press_keys", "type_char", "move_pointer", "click",
    "cursor",
    "set_cursor", "reduce_motion", "beep", "flash", "flash_alpha", "unflash", "frame_open", "frame_visible", "frame_close",
    "toast", "untoast", "alert", "ocr", "ocr_words", "page_controls", "release_pages", "uia_ready", "open_folder",
    "start_hotkeys", "Hotkeys", "Tray",
    "claim_instance", "signal_show", "serve_show",
    "make_icon", "window_icon", "promote_tray_icon", "autostart", "autostart_enabled", "autostart_blocked",
    "update_target", "prepare_update", "start_update", "withdraw_now",
    "ui", "tk_started", "permissions", "request_permission", "tk_window_id", "own_window_class",
    "overlay_screens", "pixel_size", "overlay_window", "overlay_shown", "overlay_visible", "event_keysym",
    "remember_front", "return_front", "own_front", "put_under",
    "watch_clicks",
]

log = logging.getLogger("snipper")

ui = {
    "font": "Segoe UI", "hint_size": 13, "tag_size": 12,
    # the window's own look (snipper.ui): the lettering for labels, numerals, tabs and buttons, and each text size
    "display_font": "Bahnschrift", "text_size": 9, "small_size": 8, "label_size": 8, "value_size": 10,
    "button_size": 10, "tab_size": 10, "step_size": 22,
    "base_dpi": 96,  # the dpi at which Tk's scaling means 100 percent
    "wheel_step": 120,  # a mouse wheel notch, in <MouseWheel> delta
    "paste_key": "<Control-v>", "cancel_buttons": ("<ButtonPress-3>",), "hint_y": 40,
    "click_refused": "Didn't paste: Windows refused the click.", "os_name": "Windows",
    "mac_words": False, "permission_lines": False, "hand_back": False, "display_scaling": True,
    "note_corner": "bottom right",  # where toast() puts a note: above the taskbar's notification area
    "stack_pages": False,  # a tab's page leaves the layout while another is open (ui.Tabs)
    "event_timer": False,  # Python can answer a window event right in it (ui.on_change)
    "ocr_budget_s": 2.5,  # Copy as text tries cleaned-up views of the area for this long (a read is about 0.1 s)
}

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
WM_QUIT, WM_HOTKEY, WM_APP = 0x0012, 0x0312, 0x8000
WM_CONTROL = WM_APP + 2  # "rebind requests are waiting" for the hotkey thread
CF_UNICODETEXT, CF_DIB = 13, 8
VK_SHIFT, VK_CONTROL, VK_MENU, VK_LWIN, VK_RWIN, VK_RETURN, VK_V = 0x10, 0x11, 0x12, 0x5B, 0x5C, 0x0D, 0x56
ERROR_ALREADY_EXISTS = 183
INFINITE = 0xFFFFFFFF

_MOD_CODES = {"ctrl": MOD_CONTROL, "alt": MOD_ALT, "shift": MOD_SHIFT, "cmd": MOD_WIN}
_NAMED_VKS = {"space": 0x20, "enter": 0x0D, "tab": 0x09, "esc": 0x1B, "insert": 0x2D, "delete": 0x2E,
              "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22, "left": 0x25, "up": 0x26,
              "right": 0x27, "down": 0x28}

LRESULT = ctypes.c_ssize_t
ULONG_PTR = ctypes.c_size_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
MOUSEEVENTF_MOVE, MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x0001, 0x0002, 0x0004
MOUSEEVENTF_VIRTUALDESK, MOUSEEVENTF_ABSOLUTE, KEYEVENTF_KEYUP = 0x4000, 0x8000, 0x0002


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR)]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uID", wintypes.UINT),
                ("uFlags", wintypes.UINT), ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HICON),
                ("szTip", wintypes.WCHAR * 128), ("dwState", wintypes.DWORD), ("dwStateMask", wintypes.DWORD),
                ("szInfo", wintypes.WCHAR * 256), ("uVersion", wintypes.UINT),
                ("szInfoTitle", wintypes.WCHAR * 64), ("dwInfoFlags", wintypes.DWORD),
                ("guidItem", ctypes.c_byte * 16), ("hBalloonIcon", wintypes.HICON)]


kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalLock.restype = wintypes.LPVOID
kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalFree.restype = wintypes.HGLOBAL
kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.CreateMutexW.restype = wintypes.HANDLE
kernel32.CreateEventW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.CreateEventW.restype = wintypes.HANDLE
kernel32.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.OpenEventW.restype = wintypes.HANDLE
kernel32.SetEvent.argtypes = [wintypes.HANDLE]
kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel32.WaitForSingleObject.restype = wintypes.DWORD
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                ctypes.POINTER(wintypes.DWORD)]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE
kernel32.GetCurrentThreadId.restype = wintypes.DWORD
user32.OpenClipboard.argtypes = [wintypes.HWND]
user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
user32.SetClipboardData.restype = wintypes.HANDLE
user32.GetClipboardData.argtypes = [wintypes.UINT]
user32.GetClipboardData.restype = wintypes.HANDLE
user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
user32.RegisterClipboardFormatW.restype = wintypes.UINT
user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.GetMessageW.restype = wintypes.BOOL
user32.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT,
                                wintypes.UINT]
user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.GetForegroundWindow.restype = wintypes.HWND
user32.CreateWindowExW.argtypes = [
    wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
]
user32.CreateWindowExW.restype = wintypes.HWND
user32.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.DWORD, wintypes.BYTE, wintypes.DWORD]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                wintypes.UINT]
user32.SetWindowPos.restype = wintypes.BOOL
user32.DestroyWindow.argtypes = [wintypes.HWND]
user32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
user32.MessageBeep.argtypes = [wintypes.UINT]
user32.WindowFromPoint.argtypes = [wintypes.POINT]
user32.WindowFromPoint.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetAncestor.restype = wintypes.HWND
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetWindowRect.restype = wintypes.BOOL
_WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [_WNDENUMPROC, wintypes.LPARAM]
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsIconic.argtypes = [wintypes.HWND]
user32.BringWindowToTop.argtypes = [wintypes.HWND]
user32.AllowSetForegroundWindow.argtypes = [wintypes.DWORD]
user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.SendMessageW.restype = LRESULT
gdi32 = ctypes.WinDLL("gdi32")
gdi32.CreateFontW.argtypes = [ctypes.c_int] * 5 + [wintypes.DWORD] * 8 + [wintypes.LPCWSTR]
gdi32.CreateFontW.restype = wintypes.HFONT
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
user32.GetDC.argtypes = [wintypes.HWND]
user32.GetDC.restype = wintypes.HDC
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.DrawTextW.argtypes = [wintypes.HDC, wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(wintypes.RECT), wintypes.UINT]
user32.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT, wintypes.LPVOID, wintypes.UINT]
user32.SystemParametersInfoW.restype = wintypes.BOOL
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
gdi32.DeleteDC.argtypes = [wintypes.HDC]
gdi32.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, wintypes.LPVOID,
                            wintypes.LPVOID, wintypes.UINT]
gdi32.CreateSolidBrush.argtypes = [wintypes.DWORD]
gdi32.CreateSolidBrush.restype = wintypes.HBRUSH
gdi32.SetTextColor.argtypes = [wintypes.HDC, wintypes.DWORD]
gdi32.SetTextColor.restype = wintypes.DWORD
gdi32.SetBkMode.argtypes = [wintypes.HDC, ctypes.c_int]
gdi32.SetBkMode.restype = ctypes.c_int
user32.FillRect.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.HBRUSH]
user32.FillRect.restype = ctypes.c_int
user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetClientRect.restype = wintypes.BOOL
user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
user32.SendMessageTimeoutW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM, wintypes.UINT,
                                       wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
user32.SendMessageTimeoutW.restype = ctypes.c_size_t
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongW.restype = wintypes.LONG
dwmapi = ctypes.WinDLL("dwmapi")
dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD]
dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long
dwmapi.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD]
dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int
user32.VkKeyScanW.argtypes = [wintypes.WCHAR]
user32.VkKeyScanW.restype = ctypes.c_short
user32.GetDpiForSystem.restype = wintypes.UINT
shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
shell32.Shell_NotifyIconW.restype = wintypes.BOOL
shell32.SetCurrentProcessExplicitAppUserModelID.argtypes = [wintypes.LPCWSTR]
user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
user32.RegisterClassW.restype = wintypes.WORD
user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
user32.RegisterWindowMessageW.restype = wintypes.UINT
user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int,
                              wintypes.UINT]
user32.LoadImageW.restype = wintypes.HANDLE
user32.CreatePopupMenu.restype = wintypes.HMENU
user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
user32.SetMenuDefaultItem.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.UINT]
user32.TrackPopupMenu.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                  wintypes.HWND, wintypes.LPVOID]
user32.DestroyMenu.argtypes = [wintypes.HMENU]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.DispatchMessageW.restype = LRESULT
kernel32.GetTickCount.restype = wintypes.DWORD
user32.GetClipboardSequenceNumber.restype = wintypes.DWORD
user32.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
user32.OpenInputDesktop.restype = wintypes.HANDLE
user32.GetUserObjectInformationW.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD,
                                             ctypes.POINTER(wintypes.DWORD)]
user32.GetUserObjectInformationW.restype = wintypes.BOOL
user32.CloseDesktop.argtypes = [wintypes.HANDLE]

PNG_FORMAT = user32.RegisterClipboardFormatW("PNG")


# ---- the screen ----

def set_dpi_aware():
    """Real pixels everywhere, so the box drawn is the box copied."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except OSError:
        user32.SetProcessDPIAware()


def set_app_id(app_id):
    """Name the process for the taskbar, so its windows group under their own button."""
    shell32.SetCurrentProcessExplicitAppUserModelID(app_id)


def system_dpi():
    """Dots per inch of the main display.

    >>> system_dpi() >= 96
    True
    """
    return int(user32.GetDpiForSystem())


def virtual_screen():
    """(left, top, width, height) of all monitors together.

    >>> left, top, width, height = virtual_screen()
    >>> width > 0 and height > 0
    True
    """
    gm = user32.GetSystemMetrics
    return gm(76), gm(77), gm(78), gm(79)


def primary_size():
    """(width, height) of the main monitor.

    >>> width, height = primary_size()
    >>> width > 0 and height > 0
    True
    """
    return user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)


def grab(bbox=None):
    """A picture of rect bbox on the virtual screen, or of all of it. Raises OSError, and nothing
    else, when the screen can't be copied (a locked screen, a secure desktop in front)."""
    try:
        return ImageGrab.grab(bbox=tuple(bbox) if bbox else None, all_screens=True)
    except OSError:
        raise
    except Exception as error:
        raise OSError(f"the screen couldn't be copied: {error}") from error


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


def _frame(hwnd):
    """The part of a window a person sees, (left, top, right, bottom): its rect without the
    invisible resize border Windows 10 and 11 add around it."""
    rect = wintypes.RECT()
    if dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(rect), ctypes.sizeof(rect)) != 0:  # EXTENDED_FRAME_BOUNDS
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return None
    return rect.left, rect.top, rect.right, rect.bottom


PRINT_WAIT_S = 3.0  # how long a copy of a window waits for its app to draw it (it takes 20 to 40 ms)
_printing = {}  # window id -> the helper still waiting for that window's app to draw


def grab_window(window):
    """A picture of one window as its app draws it, even under other windows, in pixels: the part
    a person sees (_frame). Raises core.WindowNotDrawn when the window is closed, minimized, hidden
    or on another desktop ("hidden"), its app isn't answering ("busy"), or its app draws nothing for it
    off the screen ("refused"), and OSError when Windows can't make the picture.

    >>> grab_window({"id": 0})
    Traceback (most recent call last):
    ...
    snipper.core.WindowNotDrawn: closed
    """
    hwnd = window.get("id")
    if not hwnd or not user32.IsWindow(hwnd):
        raise core.WindowNotDrawn("closed")
    if user32.IsIconic(hwnd) or _cloaked(hwnd) or not user32.IsWindowVisible(hwnd):  # minimized, elsewhere, to the tray
        raise core.WindowNotDrawn("hidden")
    outer, frame = wintypes.RECT(), _frame(hwnd)
    if frame is None or not user32.GetWindowRect(hwnd, ctypes.byref(outer)):
        raise core.WindowNotDrawn("closed")
    width, height = outer.right - outer.left, outer.bottom - outer.top
    if width <= 0 or height <= 0:
        raise core.WindowNotDrawn("hidden")
    buffer = _print_window(hwnd, width, height)
    if buffer is None:
        raise core.WindowNotDrawn("busy")
    img = Image.frombuffer("RGB", (width, height), buffer, "raw", "BGRX", 0, 1)
    img = img.crop((frame[0] - outer.left, frame[1] - outer.top, frame[2] - outer.left, frame[3] - outer.top))
    if core.nothing_drawn(img):
        raise core.WindowNotDrawn("refused")
    return img


def _print_window(hwnd, width, height):
    """The window's pixels (BGRX) from PrintWindow, which has its app draw them: so they're taken
    on a helper thread, PRINT_WAIT_S at most, or an app that stopped answering would freeze this
    one as long as it's stuck (measured: 7.5 s for a 7.5 s hang). This thread's own windows are
    taken here, since a helper would wait on this very thread. None when the app isn't answering:
    asked first, too slow to draw, or still drawing for a helper from before. Raises OSError when
    Windows can't make the picture."""
    if user32.GetWindowThreadProcessId(hwnd, None) == kernel32.GetCurrentThreadId():
        return _print_now(hwnd, width, height)
    waiting = _printing.get(hwnd)
    if waiting is not None and waiting.is_alive():
        return None
    answer = ctypes.c_size_t()
    if not user32.SendMessageTimeoutW(hwnd, 0, 0, 0, 0x2, 500, ctypes.byref(answer)):  # WM_NULL, SMTO_ABORTIFHUNG
        return None
    got = {}

    def work():
        try:
            got["pixels"] = _print_now(hwnd, width, height)
        except (OSError, core.WindowNotDrawn) as error:
            got["error"] = error
    helper = threading.Thread(target=work, name="snipper-print-window", daemon=True)
    _printing[hwnd] = helper
    helper.start()
    helper.join(PRINT_WAIT_S)
    if helper.is_alive():
        return None
    _printing.pop(hwnd, None)
    if "error" in got:
        raise got["error"]
    return got["pixels"]


def _print_now(hwnd, width, height):
    """PrintWindow into a bitmap the size of the window's rect, on this thread: its pixels (BGRX).
    Raises core.WindowNotDrawn("refused") when Windows won't print it (measured: an elevated
    window, Task Manager, for a copy of SnipJack that isn't), OSError when the bits can't be read."""
    screen = user32.GetDC(None)
    dc = gdi32.CreateCompatibleDC(screen)
    bitmap = gdi32.CreateCompatibleBitmap(screen, width, height)
    buffer = ctypes.create_string_buffer(width * height * 4)
    try:
        old = gdi32.SelectObject(dc, bitmap)
        drawn = user32.PrintWindow(hwnd, dc, 2)  # PW_RENDERFULLCONTENT: the app's own drawing, covered or not
        header = _BITMAPINFOHEADER(ctypes.sizeof(_BITMAPINFOHEADER), width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
        rows = gdi32.GetDIBits(dc, bitmap, 0, height, buffer, ctypes.byref(header), 0)
        gdi32.SelectObject(dc, old)
    finally:
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(dc)
        user32.ReleaseDC(None, screen)
    if not drawn:
        raise core.WindowNotDrawn("refused")
    if rows != height:
        raise OSError("Windows couldn't make a picture of the window")
    return buffer


_SHELL_CLASSES = {"Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Progman", "WorkerW"}  # the taskbars and the desktop


def windows_front_to_back():
    """The windows a person sees and can pick, front to back, as window_at dicts whose rect is the
    part a person sees (_frame): shown, not minimized, not on another desktop, not click-through,
    not a tool palette, and not the taskbar or the desktop."""
    found = []

    def each(hwnd, _lparam):
        extended = user32.GetWindowLongW(hwnd, -20)  # GWL_EXSTYLE
        if (user32.IsWindowVisible(hwnd) and not user32.IsIconic(hwnd) and not _cloaked(hwnd)
                and not extended & 0xA0 and _class_name(hwnd) not in _SHELL_CLASSES):  # TOOLWINDOW, TRANSPARENT
            found.append(hwnd)
        return True
    user32.EnumWindows(_WNDENUMPROC(each), 0)
    windows = []
    for hwnd in found:
        frame = _frame(hwnd)
        if frame and frame[2] - frame[0] >= 20 and frame[3] - frame[1] >= 20:
            windows.append(dict(_window_info(hwnd), rect=list(frame)))
    return windows


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD)]


_MONITORENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT),
                                      wintypes.LPARAM)
user32.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), _MONITORENUMPROC, wintypes.LPARAM]
user32.EnumDisplayMonitors.restype = wintypes.BOOL
user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MONITORINFO)]
user32.GetMonitorInfoW.restype = wintypes.BOOL


def monitors():
    """Each monitor's (left, top, right, bottom) on the virtual screen, the main one first.

    >>> found = monitors()
    >>> len(found) >= 1 and all(right > left and bottom > top for left, top, right, bottom in found)
    True
    >>> found[0][:2]
    (0, 0)
    """
    found = []

    def each(monitor, _dc, _rect, _data):
        info = _MONITORINFO(cbSize=ctypes.sizeof(_MONITORINFO))
        if user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            r = info.rcMonitor
            found.append(((r.left, r.top, r.right, r.bottom), bool(info.dwFlags & 1)))  # MONITORINFOF_PRIMARY
        return True
    user32.EnumDisplayMonitors(None, None, _MONITORENUMPROC(each), 0)
    return [rect for rect, _primary in sorted(found, key=lambda item: not item[1])]


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


user32.GetLastInputInfo.argtypes = [ctypes.POINTER(_LASTINPUTINFO)]
user32.GetLastInputInfo.restype = wintypes.BOOL


def idle_seconds():
    """Seconds since the last key press or mouse input anywhere, as Windows counts it. Measured
    here: Windows counts this app's own SendInput events too (a click, Ctrl+V, Enter), so see
    last_injected; moving the cursor with SetCursorPos and pinning it with ClipCursor don't count.
    Its clock (GetTickCount) moves in 15 to 16 ms steps.

    >>> idle_seconds() >= 0
    True
    """
    info = _LASTINPUTINFO(cbSize=ctypes.sizeof(_LASTINPUTINFO))
    if not user32.GetLastInputInfo(ctypes.byref(info)):
        return 0.0
    return ((kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000.0


_injected = [0.0]  # time.monotonic() of the last SendInput that went in


def last_injected():
    """time.monotonic() when this app's last synthetic key or mouse event went in, 0.0 before the
    first (the agreed shape; mac.py does the same). The app tells a person's input from its own
    with it (core.person_touched).

    >>> isinstance(last_injected(), float)
    True
    """
    return _injected[0]


def screen_locked():
    """True while the screen is locked or another desktop has the keyboard (the sign-in screen,
    a UAC prompt): the input desktop isn't the user's "Default" one, or can't even be opened.

    >>> isinstance(screen_locked(), bool)
    True
    """
    desktop = user32.OpenInputDesktop(0, False, 0x0001)  # DESKTOP_READOBJECTS
    if not desktop:
        return True
    try:
        name = ctypes.create_unicode_buffer(256)
        needed = wintypes.DWORD()
        if not user32.GetUserObjectInformationW(desktop, 2, name, ctypes.sizeof(name), ctypes.byref(needed)):  # UOI_NAME
            return True
        return name.value.lower() != "default"
    finally:
        user32.CloseDesktop(desktop)


def default_instance():
    """The copy a plain start is: always "main" on Windows (a dev copy is named with --instance).

    >>> default_instance()
    'main'
    """
    return "main"


# ---- windows, keys and the mouse ----

def _class_name(hwnd):
    cls = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, cls, 256)
    return cls.value


def _window_info(hwnd):
    """A top-level window's app, class, title, rect and id."""
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    exe = ""
    process = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if process:
        buf, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(process, 0, buf, ctypes.byref(size)):
            exe = Path(buf.value).name
        kernel32.CloseHandle(process)
    title = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(hwnd, title, 256)
    rect = wintypes.RECT()
    box = [rect.left, rect.top, rect.right, rect.bottom] if user32.GetWindowRect(hwnd, ctypes.byref(rect)) else None
    return {"exe": exe, "cls": _class_name(hwnd), "title": title.value, "rect": box, "id": hwnd}


def _root_at(x, y):
    """The top-level window a click at this point would reach (WindowFromPoint skips hidden,
    disabled and click-through windows, as a click does)."""
    return user32.GetAncestor(user32.WindowFromPoint(wintypes.POINT(x, y)), 2) or None  # GA_ROOT


def window_at(x, y):
    """The top-level window a click at this point would reach: its app, class, title, rect and id."""
    hwnd = _root_at(x, y)
    return _window_info(hwnd) if hwnd else None


def window_info(window_id):
    """window_at's shape for a window id, or None once that window is gone.

    >>> window_info(0) is None
    True
    """
    return _window_info(window_id) if window_id and user32.IsWindow(window_id) else None


def _cloaked(hwnd):
    """True for a window Windows keeps out of sight (another virtual desktop, a suspended app)."""
    flag = wintypes.DWORD()
    return dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(flag), 4) == 0 and flag.value != 0  # DWMWA_CLOAKED


def _windows_of_class(cls):
    """Visible top-level windows of a class, front to back, as _window_info dicts."""
    found = []

    def each(hwnd, _lparam):
        if _class_name(hwnd) == cls and user32.IsWindowVisible(hwnd) and not _cloaked(hwnd):
            found.append(hwnd)
        return True
    user32.EnumWindows(_WNDENUMPROC(each), 0)
    return [_window_info(hwnd) for hwnd in found]


def find_window(target, exclude=(), strict=False):
    """The window a paste should go to now (see core.choose_window, strict or not), or None.

    >>> find_window({"exe": "no-such-app.exe", "cls": "NoSuchClass", "title": "", "id": None}) is None
    True
    """
    if not target or not target.get("cls"):
        return None
    windows = _windows_of_class(target["cls"])
    saved = target.get("id")
    if saved and user32.IsWindow(saved) and all(w["id"] != saved for w in windows):
        windows.insert(0, _window_info(saved))  # alive but hidden or minimized out of the list
    return core.choose_window(windows, target, exclude=set(exclude), strict=strict)


def activate(window, timeout=1.0):
    """Restore the window if it's minimized and bring it to the front. Windows only lets the
    foreground process hand the front to another window, so this joins the input of the window
    in front for the moment it asks. True once GetForegroundWindow says it worked."""
    hwnd = window["id"]
    if not user32.IsWindow(hwnd):
        return False
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    if user32.GetForegroundWindow() != hwnd:
        me = kernel32.GetCurrentThreadId()
        pid = wintypes.DWORD()
        theirs = user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        user32.AllowSetForegroundWindow(pid.value)
        front = user32.GetForegroundWindow()
        front_thread = user32.GetWindowThreadProcessId(front, None) if front else 0
        joined = []
        try:
            for thread in {front_thread, theirs}:
                if thread and thread != me and user32.AttachThreadInput(me, thread, True):
                    joined.append(thread)
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        finally:
            for thread in joined:
                user32.AttachThreadInput(me, thread, False)
    deadline = time.time() + timeout
    while user32.GetForegroundWindow() != hwnd:
        if time.time() > deadline:
            return False
        time.sleep(0.02)
    return True


def foreground_window():
    """The id of the window that has the keyboard now."""
    return user32.GetForegroundWindow()


def modifiers_down():
    """True while Ctrl, Alt, Shift, a Windows key or Enter is held."""
    keys = (VK_SHIFT, VK_CONTROL, VK_MENU, VK_LWIN, VK_RWIN, VK_RETURN)
    return any(user32.GetAsyncKeyState(vk) & 0x8000 for vk in keys)


def buttons_down():
    """True while a mouse button is held."""
    return any(user32.GetAsyncKeyState(vk) & 0x8000 for vk in (0x01, 0x02, 0x04))  # left, right, middle


def _send(*events):
    """Hand events to SendInput in one call, which the OS keeps together; True when all went in.

    >>> ctypes.sizeof(INPUT)
    40
    >>> _send()
    True
    """
    if not events:
        return True
    array = (INPUT * len(events))(*events)
    sent = user32.SendInput(len(events), array, ctypes.sizeof(INPUT))
    if sent:
        _injected[0] = time.monotonic()  # after it went in: GetLastInputInfo has it from here on
    return sent == len(events)


KEYEVENTF_EXTENDEDKEY = 0x0001
# PageUp, PageDown, End, Home, the arrows, Insert and Delete: without the extended flag SendInput
# sends them as the number pad's keys, which some apps read as digits
_EXTENDED_VKS = frozenset({0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E})
_MOD_VKS = {"ctrl": VK_CONTROL, "alt": VK_MENU, "shift": VK_SHIFT, "cmd": VK_LWIN}


def _key(vk, up=False):
    flags = (KEYEVENTF_KEYUP if up else 0) | (KEYEVENTF_EXTENDEDKEY if vk in _EXTENDED_VKS else 0)
    return INPUT(type=1, ki=KEYBDINPUT(wVk=vk, dwFlags=flags))  # INPUT_KEYBOARD


def _press(*vks):
    return _send(*[_key(vk) for vk in vks], *[_key(vk, up=True) for vk in reversed(vks)])


def key_vks(combo):
    """The virtual-key codes a key press (core.parse_keys) goes down in: modifiers first.

    >>> key_vks("ctrl+end"), key_vks("shift+enter"), key_vks("tab"), key_vks("ctrl+m"), key_vks("f5")
    ([17, 35], [16, 13], [9], [17, 77], [116])
    """
    mods, key = core.parse_keys(combo)
    if len(key) == 1:
        vk = ord(key.upper())
    elif key in _NAMED_VKS:
        vk = _NAMED_VKS[key]
    else:
        vk = 0x70 + int(key[1:]) - 1  # VK_F1 onward
    return [_MOD_VKS[m] for m in mods] + [vk]


def press_keys(combo, window=None):
    """Press a key with its modifiers ("ctrl+end", "shift+enter", "tab") in whatever has the
    keyboard; False when Windows refused it. window is for the Mac, which can aim the keys at one
    app; Windows sends them to the foreground window."""
    return _press(*key_vks(combo))


def press_paste(window=None):
    """Send Ctrl+V to whatever has the keyboard; False when Windows refused it."""
    return _press(VK_CONTROL, VK_V)


def press_enter(window=None):
    """Send Enter the same way; False when Windows refused it."""
    return _press(VK_RETURN)


def char_events(char):
    """The two keyboard events that type one character: down, then up, as a keystroke, never as a
    paste. A character the keyboard has goes as that key (with Shift when it needs it). Anything
    else goes as the character itself, which is how a key the layout has no key for still arrives
    one at a time. "backspace" is the Backspace key.

    >>> [event.ki.wVk for event in char_events("a")]
    [65, 65]
    >>> [(event.ki.wVk, event.ki.wScan) for event in char_events("A")]
    [(16, 0), (65, 0), (65, 0), (16, 0)]
    >>> [event.ki.wScan for event in char_events("é")]
    [233, 233]
    >>> [event.ki.wVk for event in char_events("backspace")]
    [8, 8]
    """
    if char == "backspace":
        return [_key(0x08), _key(0x08, up=True)]  # VK_BACK
    if len(char) == 1 and char.isascii() and char.isalpha():
        events = [_key(0x10)] if char.isupper() else []  # VK_SHIFT, held as a person holds it
        events += [_key(ord(char.upper())), _key(ord(char.upper()), up=True)]
        return events + [_key(0x10, up=True)] if char.isupper() else events
    if len(char) == 1 and " " <= char <= "~":
        vk = user32.VkKeyScanW(char)
        if vk != -1:
            events = [_key(0x10)] if vk & 0x100 else []
            events += [_key(vk & 0xFF), _key(vk & 0xFF, up=True)]
            return events + [_key(0x10, up=True)] if vk & 0x100 else events
    return [_unicode(char), _unicode(char, up=True)]


def _unicode(char, up=False):
    """One event that carries the character itself, for a key the layout has none of."""
    flags = 0x0004 | (KEYEVENTF_KEYUP if up else 0)  # KEYEVENTF_UNICODE
    return INPUT(type=1, ki=KEYBDINPUT(wScan=ord(char), dwFlags=flags))


def type_char(char, window=None):
    """Type one character into whatever has the keyboard, as a keystroke; False when Windows
    refused it. window is for the Mac, which can aim a key at one app."""
    return _send(*char_events(char))


def move_pointer(x, y):
    """Move the pointer to (x, y) without clicking. True when it went."""
    nx, ny = core.absolute_coords(x, y, virtual_screen())
    flags = MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK
    return _send(INPUT(type=0, mi=MOUSEINPUT(dx=nx, dy=ny, dwFlags=flags)))


def click(x, y, expect=None):
    """Left-click at (x, y); False when Windows refused it, or, with expect (a window id), when the
    window a click there would reach isn't that window right before the click, which then isn't
    made. One SendInput call carries three events (move, press, release), each with the point, and
    the cursor is pinned to that pixel while they go in, so neither the user's mouse nor another
    program moving the cursor can pull the click elsewhere. (One event with all the flags together
    is not enough: a low-level mouse hook saw 3 of 10 such presses land where another thread had
    just moved the cursor.)"""
    nx, ny = core.absolute_coords(x, y, virtual_screen())
    where = MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK

    def mouse(flags):
        return INPUT(type=0, mi=MOUSEINPUT(dx=nx, dy=ny, dwFlags=flags))  # INPUT_MOUSE
    pin = wintypes.RECT(x - 2, y - 2, x + 3, y + 3)  # a couple of pixels, not one: a hand doesn't hold still
    try:
        if expect is not None and _root_at(x, y) != expect:
            return False
        return _send(mouse(where), mouse(where | MOUSEEVENTF_LEFTDOWN), mouse(where | MOUSEEVENTF_LEFTUP))
    finally:
        user32.ClipCursor(None)


_HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)


class _MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("pt", wintypes.POINT), ("mouseData", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


user32.SetWindowsHookExW.argtypes = [ctypes.c_int, _HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
user32.SetWindowsHookExW.restype = wintypes.HHOOK
user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
user32.CallNextHookEx.restype = LRESULT
user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
user32.ClipCursor.argtypes = [ctypes.POINTER(wintypes.RECT)]


class watch_clicks:
    """Self-test helper: while open, .presses lists the screen point of every left-button press
    as the OS itself processes it (a low-level mouse hook on its own thread). Use as a `with`."""

    def __init__(self):
        self.presses = []
        self._proc = _HOOKPROC(self._hook)
        self._ready = threading.Event()
        self._thread_id = None
        self._thread = threading.Thread(target=self._loop, name="snipper-click-watch", daemon=True)

    def _hook(self, code, wparam, lparam):
        if code == 0 and wparam == 0x201:  # WM_LBUTTONDOWN
            info = ctypes.cast(lparam, ctypes.POINTER(_MSLLHOOKSTRUCT)).contents
            if info.flags & 0x1:  # LLMHF_INJECTED: a program's click, not the person at the mouse
                self.presses.append((info.pt.x, info.pt.y))
        return user32.CallNextHookEx(None, code, wparam, lparam)

    def _loop(self):
        hook = user32.SetWindowsHookExW(14, self._proc, kernel32.GetModuleHandleW(None), 0)  # WH_MOUSE_LL
        self._thread_id = kernel32.GetCurrentThreadId()
        self._ready.set()
        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                pass
        finally:
            if hook:
                user32.UnhookWindowsHookEx(hook)

    def __enter__(self):
        self._thread.start()
        self._ready.wait(2)
        return self

    def __exit__(self, *_exc):
        if self._thread_id:
            user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
            self._thread.join(2)


def cursor():
    """Where the mouse is.

    >>> len(cursor())
    2
    """
    point = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(point))
    return point.x, point.y


def set_cursor(x, y):
    """Move the mouse without clicking."""
    user32.SetCursorPos(x, y)


def reduce_motion():
    """True when the person turned Windows' animations off (Settings, Accessibility, Visual
    effects, Animation effects): SPI_GETCLIENTAREAANIMATION."""
    on = wintypes.BOOL(True)
    if not user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(on), 0):
        return False
    return not on.value


def beep():
    """The system's warning sound."""
    user32.MessageBeep(0x30)  # MB_ICONEXCLAMATION


class _PAINTSTRUCT(ctypes.Structure):
    _fields_ = [("hdc", wintypes.HDC), ("fErase", wintypes.BOOL), ("rcPaint", wintypes.RECT),
                ("fRestore", wintypes.BOOL), ("fIncUpdate", wintypes.BOOL), ("rgbReserved", ctypes.c_byte * 32)]


user32.BeginPaint.argtypes = [wintypes.HWND, ctypes.POINTER(_PAINTSTRUCT)]
user32.BeginPaint.restype = wintypes.HDC
user32.EndPaint.argtypes = [wintypes.HWND, ctypes.POINTER(_PAINTSTRUCT)]
user32.EndPaint.restype = wintypes.BOOL

_flash_fonts = {}  # flash tile -> tuple of GDI fonts
_toast_fonts = {}  # toast -> tuple of GDI fonts
_overlay_paints = {}  # custom-drawn HWND -> paint spec dict
_flash_alpha_base = {}  # flash HWND -> initial layered alpha (0..255)
_overlay_classes = set()


def _colorref(hex_color):
    """#RRGGBB as a Win32 COLORREF (0x00BBGGRR).

    >>> hex(_colorref("#17191c")), hex(_colorref("#e01b4c"))
    ('0x1c1917', '0x4c1be0')
    """
    value = hex_color.lstrip("#")
    r, g, b = int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)
    return (b << 16) | (g << 8) | r


def _dwm_round(hwnd, border_hex=None):
    """Apply Windows 11 native rounded corners (with drop shadow) and optional border color."""
    if not hwnd or sys.getwindowsversion().build < 22000:
        return False
    pref = ctypes.c_int(2)  # DWMWCP_ROUND
    if dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref)) != 0:
        return False
    if border_hex:
        color = ctypes.c_uint(_colorref(border_hex))
        dwmapi.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(color), ctypes.sizeof(color))
    return True


def _draw_solid(dc, rect, colorref):
    brush = gdi32.CreateSolidBrush(colorref)
    if brush:
        try:
            user32.FillRect(dc, ctypes.byref(rect), brush)
        finally:
            gdi32.DeleteObject(brush)


def _paint_overlay(hwnd, dc):
    spec = _overlay_paints.get(hwnd)
    if not spec:
        return
    client = wintypes.RECT()
    if not user32.GetClientRect(hwnd, ctypes.byref(client)):
        return
    w, h = client.right, client.bottom
    _draw_solid(dc, client, spec["bg"])
    kind = spec["kind"]
    if kind == "flash_box":
        b = min(spec["border"], max(1, w // 3), max(1, h // 3))
        edge = spec["border_color"]
        for r in (wintypes.RECT(0, 0, w, b), wintypes.RECT(0, h - b, w, h),
                  wintypes.RECT(0, 0, b, h), wintypes.RECT(w - b, 0, w, h)):
            _draw_solid(dc, r, edge)
        return
    if spec.get("bar_w"):
        _draw_solid(dc, wintypes.RECT(0, 0, spec["bar_w"], h), spec["bar_color"])
    if not spec.get("rounded") and spec.get("edge_color"):
        e = spec["edge_color"]
        for r in (wintypes.RECT(0, 0, w, 1), wintypes.RECT(0, h - 1, w, h),
                  wintypes.RECT(0, 0, 1, h), wintypes.RECT(w - 1, 0, w, h)):
            _draw_solid(dc, r, e)
    gdi32.SetBkMode(dc, 1)  # TRANSPARENT
    for text, font, color, box, flags in spec.get("runs", ()):
        old_font = gdi32.SelectObject(dc, font) if font else None
        gdi32.SetTextColor(dc, color)
        rc = wintypes.RECT(*box)
        user32.DrawTextW(dc, text, -1, ctypes.byref(rc), flags | 0x800)  # DT_NOPREFIX
        if old_font:
            gdi32.SelectObject(dc, old_font)


def _overlay_proc(hwnd, msg, wparam, lparam):
    if msg == 0x0014:  # WM_ERASEBKGND
        return 1
    if msg == 0x000F:  # WM_PAINT
        ps = _PAINTSTRUCT()
        dc = user32.BeginPaint(hwnd, ctypes.byref(ps))
        try:
            _paint_overlay(hwnd, dc)
        finally:
            user32.EndPaint(hwnd, ctypes.byref(ps))
        return 0
    if msg == 0x0318:  # WM_PRINTCLIENT (for PrintWindow)
        _paint_overlay(hwnd, wparam)
        return 0
    if msg == 0x0002:  # WM_DESTROY
        _overlay_paints.pop(hwnd, None)
        _flash_alpha_base.pop(hwnd, None)
    return user32.DefWindowProcW(hwnd, msg, wparam, lparam)


_OVERLAY_WNDPROC = WNDPROC(_overlay_proc)


def _ensure_overlay_class(name):
    if name in _overlay_classes:
        return True
    wc = WNDCLASSW(lpfnWndProc=_OVERLAY_WNDPROC, hInstance=kernel32.GetModuleHandleW(None), lpszClassName=name)
    if user32.RegisterClassW(ctypes.byref(wc)) or ctypes.get_last_error() == 1410:  # ERROR_CLASS_ALREADY_EXISTS
        _overlay_classes.add(name)
        return True
    return False


def _text_width(dc, font, text):
    gdi32.SelectObject(dc, font)
    rect = wintypes.RECT(0, 0, 0, 0)
    user32.DrawTextW(dc, text, -1, ctypes.byref(rect), 0x400 | 0x800 | 0x20)  # DT_CALCRECT | DT_NOPREFIX | DT_SINGLELINE
    return rect.right


def flash(rect, text=None):
    """A see-through tile that never takes focus: white with a red border over rect, or a dark
    rounded card with text centered on rect. Returns its handle or None."""
    if not _ensure_overlay_class("SnipJackFlash"):
        return None
    left, top, right, bottom = rect
    ex_style = 0x08000000 | 0x80 | 0x20 | 0x8 | 0x80000  # noactivate, tool, click-through, topmost, layered
    dpi = system_dpi()
    scale = dpi / 96
    if text is None:
        w, h = max(1, right - left), max(1, bottom - top)
        hwnd = user32.CreateWindowExW(ex_style, "SnipJackFlash", None, 0x80000000,
                                      left, top, w, h, None, None, None, None)
        if not hwnd:
            return None
        _overlay_paints[hwnd] = {"kind": "flash_box", "bg": 0x00FFFFFF,
                                 "border": max(3, round(3 * scale)), "border_color": _colorref("#e01b4c")}
        alpha = 165
    else:
        font = gdi32.CreateFontW(-int(11 * dpi / 72), 0, 0, 0, 600, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI")
        dc = user32.GetDC(None)
        old = gdi32.SelectObject(dc, font)
        try:
            max_w = int(380 * scale)
            text_w = min(max(int(80 * scale), _text_width(dc, font, text) + int(4 * scale)), max_w)
            text_h = _text_height(dc, font, text, text_w, 0x10)
        finally:
            gdi32.SelectObject(dc, old)
            user32.ReleaseDC(None, dc)
        pad_x, pad_y, bar_w = int(16 * scale), int(10 * scale), int(4 * scale)
        width = bar_w + pad_x + text_w + pad_x
        height = max(int(38 * scale), text_h + 2 * pad_y)
        top_y = (height - text_h) // 2
        mons = monitors()
        mx, my = (left + right) // 2, (top + bottom) // 2
        mon = next((m for m in mons if m[0] <= mx < m[2] and m[1] <= my < m[3]), mons[0] if mons else None)
        if mon is not None:
            sl, st, sr, sb = mon
        else:
            vx, vy, vw, vh = virtual_screen()
            sl, st, sr, sb = vx, vy, vx + vw, vy + vh
        x = min(max((left + right - width) // 2, sl + 8), sr - width - 8)
        y = min(max((top + bottom - height) // 2, st + 8), sb - height - 8)
        hwnd = user32.CreateWindowExW(ex_style, "SnipJackFlash", None, 0x80000000,
                                      x, y, width, height, None, None, None, None)
        if not hwnd:
            if font:
                gdi32.DeleteObject(font)
            return None
        rounded = _dwm_round(hwnd, "#555b65")
        bar_hex = "#3ddc84" if text.startswith("Copied") else "#58a6ff"
        _overlay_paints[hwnd] = {
            "kind": "flash_text", "bg": _colorref("#17191c"), "bar_w": bar_w, "bar_color": _colorref(bar_hex),
            "rounded": rounded, "edge_color": _colorref("#555b65"),
            "runs": [(text, font, _colorref("#f4f2ec"),
                      (bar_w + pad_x, top_y, bar_w + pad_x + text_w, top_y + text_h), 0x10)],
        }
        if font:
            _flash_fonts[hwnd] = (font,)
        alpha = 248
    _flash_alpha_base[hwnd] = alpha
    user32.SetLayeredWindowAttributes(hwnd, 0, alpha, 0x2)  # LWA_ALPHA
    user32.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE
    return hwnd


def flash_alpha(handle, fraction):
    """Set a flash tile's opacity as a fraction (0.0 to 1.0) of its initial alpha."""
    if handle and user32.IsWindow(handle):
        base = _flash_alpha_base.get(handle, 165)
        alpha = max(0, min(255, round(base * max(0.0, min(1.0, float(fraction))))))
        user32.SetLayeredWindowAttributes(handle, 0, alpha, 0x2)


def unflash(handle):
    """Take a flash tile down."""
    if handle:
        user32.DestroyWindow(handle)
        _overlay_paints.pop(handle, None)
        _flash_alpha_base.pop(handle, None)
        for font in _flash_fonts.pop(handle, ()):
            gdi32.DeleteObject(font)


def frame_open(rect, color, width):
    """Windows draws the target frame as a layered Tk Toplevel (see overlay_window); returning
    None tells AreaFrame to use that path."""
    return None


def frame_visible(handle, show):
    """See frame_open."""


def frame_close(handle):
    """See frame_open."""


def _text_height(dc, font, text, width, flags):
    """How tall text comes out in font, drawn width pixels wide with DrawTextW's flags."""
    gdi32.SelectObject(dc, font)
    rect = wintypes.RECT(0, 0, width, 0)
    user32.DrawTextW(dc, text, -1, ctypes.byref(rect), flags | 0x400 | 0x800)  # DT_CALCRECT | DT_NOPREFIX
    return rect.bottom


def toast(text):
    """A dark rounded note in the bottom right corner of the main monitor, just above the taskbar:
    the app's name over the text, wrapped to fit. It never takes focus and lets clicks through.
    Returns its handle or None.

    >>> handle = toast("Checking for a newer version of SnipJack...")
    >>> bool(handle) and user32.IsWindowVisible(handle) == 1
    True
    >>> untoast(handle)
    >>> user32.IsWindow(handle)
    0
    """
    if not _ensure_overlay_class("SnipJackToast"):
        return None
    dpi = system_dpi()
    scale = dpi / 96
    pad, gap, bar_w, width = int(14 * scale), int(4 * scale), int(4 * scale), int(350 * scale)
    text_x, text_w = bar_w + pad, width - bar_w - 2 * pad
    title_font = gdi32.CreateFontW(-int(10 * dpi / 72), 0, 0, 0, 700, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI")
    body_font = gdi32.CreateFontW(-int(10 * dpi / 72), 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI")
    dc = user32.GetDC(None)
    old = gdi32.SelectObject(dc, body_font)
    try:
        title_h = _text_height(dc, title_font, APP_NAME, text_w, 0x20)  # DT_SINGLELINE
        body_h = _text_height(dc, body_font, text, text_w, 0x10)  # DT_WORDBREAK
    finally:
        gdi32.SelectObject(dc, old)
        user32.ReleaseDC(None, dc)
    height = pad + title_h + gap + body_h + pad
    area = wintypes.RECT()
    if not user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(area), 0):  # SPI_GETWORKAREA
        area.right, area.bottom = primary_size()
    margin = int(12 * scale)
    ex_style = 0x08000000 | 0x80 | 0x20 | 0x8 | 0x80000  # noactivate, tool, click-through, topmost, layered
    hwnd = user32.CreateWindowExW(ex_style, "SnipJackToast", None, 0x80000000 | 0x02000000,
                                  area.right - width - margin, area.bottom - height - margin,
                                  width, height, None, None, None, None)
    if not hwnd:
        gdi32.DeleteObject(title_font)
        gdi32.DeleteObject(body_font)
        return None
    rounded = _dwm_round(hwnd, "#555b65")
    _overlay_paints[hwnd] = {
        "kind": "toast", "bg": _colorref("#17191c"), "bar_w": bar_w, "bar_color": _colorref("#58a6ff"),
        "rounded": rounded, "edge_color": _colorref("#555b65"),
        "runs": [
            (APP_NAME, title_font, _colorref("#f4f2ec"), (text_x, pad, text_x + text_w, pad + title_h), 0x20),
            (text, body_font, _colorref("#d4dbe5"),
             (text_x, pad + title_h + gap, text_x + text_w, pad + title_h + gap + body_h), 0x10),
        ],
    }
    _toast_fonts[hwnd] = tuple(font for font in (title_font, body_font) if font)
    user32.SetLayeredWindowAttributes(hwnd, 0, 248, 0x2)  # LWA_ALPHA
    user32.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE
    return hwnd


def untoast(handle):
    """Take a toast down."""
    if handle:
        user32.DestroyWindow(handle)
        _overlay_paints.pop(handle, None)
        for font in _toast_fonts.pop(handle, ()):
            gdi32.DeleteObject(font)


def ocr(img):
    """The words in a PIL image, lines top to bottom, through Windows' own text reader
    (Windows.Media.Ocr). Raises core.OcrUnavailable with a plain reason when it can't read.

    >>> from PIL import ImageDraw, ImageFont
    >>> img = Image.new("RGB", (540, 150), "white")
    >>> draw = ImageDraw.Draw(img)
    >>> font = ImageFont.truetype("segoeui.ttf", 40)
    >>> draw.text((20, 10), "Magic Snipper 123", fill="black", font=font)
    >>> draw.text((20, 80), "second line", fill="black", font=font)
    >>> ocr(img)
    'Magic Snipper 123\\nsecond line'
    >>> ocr(Image.new("RGB", (200, 60), "white"))
    ''
    """
    return _on_reader_thread(_ocr_here, img)


def ocr_words(img):
    """The words in a PIL image and where each is: (line, text, left, top, right, bottom) in the
    picture's own pixels, through the same reader as ocr. Raises core.OcrUnavailable as ocr does.

    >>> from PIL import ImageDraw, ImageFont
    >>> img = Image.new("RGB", (540, 150), "white")
    >>> draw = ImageDraw.Draw(img)
    >>> font = ImageFont.truetype("segoeui.ttf", 40)
    >>> draw.text((20, 10), "Magic Snipper 123", fill="black", font=font)
    >>> draw.text((20, 80), "second line", fill="black", font=font)
    >>> words = ocr_words(img)
    >>> [(w[0], w[1]) for w in words]
    [(0, 'Magic'), (0, 'Snipper'), (0, '123'), (1, 'second'), (1, 'line')]
    >>> 15 <= words[0][2] <= 30, 80 <= words[3][3] <= 100
    (True, True)
    """
    return _on_reader_thread(_ocr_words_here, img)


def _on_reader_thread(read, img):
    """read(img) on a thread of its own: the reader's blocking wait refuses to run on a thread in a
    single-threaded COM apartment, which the Tk thread is once the shell has been called."""
    done = {}

    def work():
        try:
            done["value"] = read(img)
        except BaseException as error:
            done["error"] = error
    worker = threading.Thread(target=work, name="snipper-ocr", daemon=True)
    worker.start()
    worker.join(30)
    if worker.is_alive():
        raise core.OcrUnavailable("the Windows text reader didn't answer.")
    if "error" in done:
        raise done["error"]
    return done["value"]


def _ocr_here(img):
    result, _factor = _recognize(img)
    lines = []
    for line in result.lines:
        words = list(line.words)
        top = min((w.bounding_rect.y for w in words), default=0)
        left = min((w.bounding_rect.x for w in words), default=0)
        lines.append((top, left, line.text))
    return core.join_lines(lines)


def _ocr_words_here(img):
    result, factor = _recognize(img)
    found = []
    for number, line in enumerate(result.lines):
        for word in line.words:
            box = word.bounding_rect
            found.append((number, word.text, box.x, box.y, box.x + box.width, box.y + box.height))
    # the reader levels text it thinks is slanted and gives boxes in that turned picture
    level = core.unrotate(found, result.text_angle, img.width * factor, img.height * factor)
    return core.word_boxes(level, factor)


def _recognize(img):
    """(the reader's result for img, the factor img was scaled by before it read it)."""
    try:
        from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap
        from winrt.windows.media.ocr import OcrEngine
        from winrt.windows.storage.streams import DataWriter
    except ImportError:
        raise core.OcrUnavailable("the Windows text reader isn't installed with this copy of the app.") from None
    engine = OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        raise core.OcrUnavailable("Windows has no text-reading language installed. Add one under Settings, "
                                  "Time and language, Language and region.")
    factor = core.ocr_scale(img.width, img.height, OcrEngine.max_image_dimension)
    if factor != 1:
        img = img.resize((max(1, round(img.width * factor)), max(1, round(img.height * factor))),
                         Image.Resampling.LANCZOS)
    red, green, blue, alpha = img.convert("RGBA").split()
    writer = DataWriter()
    writer.write_bytes(Image.merge("RGBA", (blue, green, red, alpha)).tobytes())
    bitmap = SoftwareBitmap.create_copy_from_buffer(writer.detach_buffer(), BitmapPixelFormat.BGRA8, img.width,
                                                    img.height, BitmapAlphaMode.PREMULTIPLIED)
    return engine.recognize_async(bitmap).get(), factor


_UIA_KINDS = {50013: "one", 50002: "many", 50004: "text", 50000: "button"}  # RadioButton, CheckBox, Edit, Button
_UIA_DOCUMENT, _UIA_GROUP = 50030, 50026


def release_pages():
    """The Mac puts back a browser setting page_controls(hold=True) held; Windows holds nothing."""


def page_controls(window, hold=False, cancel=None):
    """(controls, captcha) of the web page window shows, read through Windows UI Automation: its
    radio buttons ("one"), check boxes ("many"), text boxes ("text") and buttons ("button"), each a
    dict of kind, label, rect (screen pixels, as click takes), group (for a radio, the name of the
    nearest named group around it, None when there's none) and state (selected or checked as a
    bool, a text box's text). captcha lists the rects of what on the page names a CAPTCHA
    (core.names_captcha), so the caller can tell whether one is in its area. Only controls that
    are enabled, on screen, with their middle in the page's own box (a control scrolled half out
    of view can lie over the browser's toolbar), count; password boxes never do. A choice or box
    scrolled out of view comes as kind "hidden", which nothing numbers or clicks but which keeps
    Submit from being pressed with it unanswered. ([], []) when the
    window shows no page or the tree can't be read (logged). hold is for the Mac (see its
    page_controls): UI Automation keeps a browser's tree live by itself. A browser switches its tree on when something first asks and fills
    it in a second or two later (measured on Chrome and Edge), so a page with nothing on it is asked
    again for up to 5 seconds. Bring the window to the front first: Chrome builds no page tree for a
    window that has been covered since it opened (measured: none in 5 seconds behind another window,
    all of it at once in front; once built, the tree stays while covered).

    >>> import threading, tkinter as tk
    >>> root = tk.Tk()
    >>> root.update()
    >>> hwnd = int(root.wm_frame(), 16)
    >>> checks = [0]
    >>> def one_pass():
    ...     checks[0] += 1
    ...     return checks[0] >= 3
    >>> got = {}
    >>> worker = threading.Thread(target=lambda: got.update(v=page_controls({"id": hwnd}, cancel=one_pass)), daemon=True)
    >>> worker.start()
    >>> while worker.is_alive():
    ...     root.update()
    ...     time.sleep(0.01)
    >>> got["v"]
    ([], [])
    >>> root.destroy()
    """
    if cancel and cancel():
        return [], []
    done = {}

    def work():  # UI Automation is COM: on a thread of its own, in the multithreaded apartment
        try:
            done["value"] = _uia_page(window["id"], cancel=cancel)
        except Exception:
            log.warning("the page's controls couldn't be read:\n" + traceback.format_exc())
    worker = threading.Thread(target=work, name="snipper-uia", daemon=True)
    worker.start()
    worker.join(20)
    if worker.is_alive():
        log.warning("the page's controls weren't read in 20 seconds")
    return done.get("value", ([], []))


def uia_ready():
    """For the build's smoke check: comtypes makes (or finds) and loads UI Automation's module,
    which Answer it reads pages through. A frozen app has no comtypes.gen of its own, so this is
    the one place a build shows it can."""
    import comtypes.client
    comtypes.client.GetModule("UIAutomationCore.dll")
    from comtypes.gen import UIAutomationClient  # noqa: F401


def _uia_page(hwnd, cancel=None):
    import comtypes
    import comtypes.client
    try:
        comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        started = True
    except OSError:  # this thread has its apartment already: comtypes gives one to the thread that imports it
        started = False
    try:
        comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen import UIAutomationClient as UIA
        auto = comtypes.client.CreateObject(UIA.CUIAutomation, interface=UIA.IUIAutomation)
        root = auto.ElementFromHandle(hwnd)
        is_document = auto.CreatePropertyCondition(UIA.UIA_ControlTypePropertyId, _UIA_DOCUMENT)
        end = time.monotonic() + 5  # the first question switches the browser's tree on; it fills in after
        awake_tries = 0
        while True:
            if cancel and cancel():
                return [], []
            document = root.FindFirst(UIA.TreeScope_Descendants, is_document)
            controls, captcha, nodes = _uia_controls(UIA, auto, document) if document else ([], [], 0)
            if controls or captcha or time.monotonic() > end or (cancel and cancel()):
                return controls, captcha
            if nodes > 10:  # the page tree is already populated (custom controls rather than waking up)
                awake_tries += 1
                if awake_tries >= 2:
                    return [], []
                time.sleep(0.4)
            else:
                time.sleep(0.5)
    finally:
        if started:
            comtypes.CoUninitialize()


def _uia_controls(UIA, auto, document):
    every = document.FindAll(UIA.TreeScope_Descendants, auto.CreateTrueCondition())
    walker = auto.ControlViewWalker
    page = document.CurrentBoundingRectangle
    page_box = (page.left, page.top, page.right, page.bottom)
    controls, captcha = [], []
    if every.Length > 5000:
        log.warning(f"the page has {every.Length} elements: only the first 5000 were read")
    for index in range(min(every.Length, 5000)):
        element = every.GetElement(index)
        name = element.CurrentName or ""
        kind = _UIA_KINDS.get(element.CurrentControlType)
        named_captcha = core.names_captcha(name)
        if kind is None and not named_captcha:
            continue
        box = element.CurrentBoundingRectangle
        rect = (box.left, box.top, box.right, box.bottom)
        if named_captcha:
            captcha.append(rect)
        if kind is None or not element.CurrentIsEnabled or (kind == "text" and element.CurrentIsPassword):
            continue
        middle = ((box.left + box.right) // 2, (box.top + box.bottom) // 2)
        if element.CurrentIsOffscreen or not core.on_monitors(middle, [page_box]):
            if kind != "button":  # scrolled out of view: Submit would send it unanswered
                controls.append({"kind": "hidden", "label": "", "rect": rect, "group": None, "state": None})
            continue
        if box.right <= box.left or box.bottom <= box.top:
            continue
        controls.append({"kind": kind, "label": name, "rect": rect,
                         "group": _uia_group(walker, element) if kind == "one" else None,
                         "state": _uia_state(UIA, element, kind)})
    return controls, captcha, every.Length


def _uia_group(walker, element):
    """The name of the nearest named group around a radio (a fieldset's legend, a radiogroup's label)."""
    node = element
    for _ in range(8):
        try:
            node = walker.GetParentElement(node)
        except Exception:
            return None
        if not node or node.CurrentControlType == _UIA_DOCUMENT:
            return None
        if node.CurrentControlType == _UIA_GROUP and node.CurrentName:
            return node.CurrentName
    return None


def _uia_state(UIA, element, kind):
    try:
        if kind == "one":
            pattern = element.GetCurrentPattern(UIA.UIA_SelectionItemPatternId)
            return bool(pattern.QueryInterface(UIA.IUIAutomationSelectionItemPattern).CurrentIsSelected)
        if kind == "many":
            pattern = element.GetCurrentPattern(UIA.UIA_TogglePatternId)
            return pattern.QueryInterface(UIA.IUIAutomationTogglePattern).CurrentToggleState == 1
        if kind == "text":
            pattern = element.GetCurrentPattern(UIA.UIA_ValuePatternId)
            return pattern.QueryInterface(UIA.IUIAutomationValuePattern).CurrentValue
    except Exception:
        return None
    return None


def alert(text, title):
    """A warning box on its own thread, so the caller carries on."""
    threading.Thread(target=user32.MessageBoxW, args=(None, text, title, 0x30), daemon=True).start()


def open_folder(path):
    """Show a folder in the file manager (made first if it isn't there yet)."""
    Path(path).mkdir(parents=True, exist_ok=True)
    os.startfile(str(path))


# ---- the clipboard ----

def _open_clipboard():
    for _ in range(40):
        if user32.OpenClipboard(None):
            return
        time.sleep(0.025)
    raise OSError("the clipboard stayed busy")


def _global(data):
    handle = kernel32.GlobalAlloc(0x0002, len(data))  # GMEM_MOVEABLE
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    ctypes.memmove(kernel32.GlobalLock(handle), data, len(data))
    kernel32.GlobalUnlock(handle)
    return handle


def _set_clipboard(items):
    _open_clipboard()
    try:
        user32.EmptyClipboard()
        for fmt, data in items:
            handle = _global(data)
            if not user32.SetClipboardData(fmt, handle):
                kernel32.GlobalFree(handle)
                raise ctypes.WinError(ctypes.get_last_error())
    finally:
        user32.CloseClipboard()


def _read_clipboard(fmt, reader):
    _open_clipboard()
    try:
        handle = user32.GetClipboardData(fmt)
        if not handle:
            return None
        ptr = kernel32.GlobalLock(handle)
        try:
            return reader(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def _text_bytes(text):
    r"""CF_UNICODETEXT bytes: UTF-16 with the closing nul.

    >>> _text_bytes("hi")
    b'h\x00i\x00\x00\x00'
    """
    return (text + "\0").encode("utf-16-le")


def _dib_size(header):
    """(width, height) from the first 12 bytes of a CF_DIB (a BITMAPINFOHEADER); height can be
    negative for a top-down bitmap.

    >>> _dib_size(struct.pack("<Iii", 40, 320, -240))
    (320, 240)
    >>> _dib_size(None) is None
    True
    """
    if header is None:
        return None
    width, height = struct.unpack_from("<ii", header, 4)
    return width, abs(height)


def image_to_clipboard(img, png=None):
    """Put the image on the clipboard as a bitmap and as a PNG (png, or one made here). Returns that PNG."""
    bmp = io.BytesIO()
    img.convert("RGB").save(bmp, "BMP")
    png = png or core.png_bytes(img)
    _set_clipboard([(CF_DIB, bmp.getvalue()[14:]), (PNG_FORMAT, png)])
    return png


def text_to_clipboard(text):
    """Replace the clipboard with plain text."""
    _set_clipboard([(CF_UNICODETEXT, _text_bytes(text))])


def clipboard_text():
    """The clipboard's plain text, or None when it holds none."""
    return _read_clipboard(CF_UNICODETEXT, ctypes.wstring_at)


def clipboard_image_size():
    """(width, height) of the clipboard's bitmap, or None when it holds no picture."""
    return _dib_size(_read_clipboard(CF_DIB, lambda p: ctypes.string_at(p, 12)))


def clear_clipboard():
    """Empty the clipboard."""
    _set_clipboard([])


def clipboard_seq():
    """A number that changes each time anything puts something on the clipboard
    (GetClipboardSequenceNumber), so a paste can tell its own clipboard from someone else's.

    >>> isinstance(clipboard_seq(), int)
    True
    """
    return int(user32.GetClipboardSequenceNumber())


# ---- hotkeys and the tray ----

def combo_codes(combo):
    """(RegisterHotKey modifier flags, virtual-key code) for a combo string.

    >>> combo_codes("ctrl+alt+a")
    (3, 65)
    >>> combo_codes("ctrl+alt+shift+f9")
    (7, 120)
    >>> combo_codes("win+pageup"), combo_codes("ctrl+7")
    ((8, 33), (2, 55))
    >>> combo_codes("a")
    Traceback (most recent call last):
    ...
    ValueError: 'a' needs Ctrl, Alt, Shift or Win with the key
    """
    mods, key = core.parse_hotkey(combo)
    flags = 0
    for mod in mods:
        flags |= _MOD_CODES[mod]
    if len(key) == 1:
        vk = ord(key.upper())
    elif key in _NAMED_VKS:
        vk = _NAMED_VKS[key]
    else:
        vk = 0x70 + int(key[1:]) - 1  # VK_F1 onward
    return flags, vk


class Tray:
    """The notification-area icon: click to open the window, right-click for a menu.

    Made on the hotkey thread, whose message loop delivers its clicks.
    """
    CALLBACK = WM_APP + 1

    def __init__(self, on_action, menu, tooltip, class_name, icon, on_control=None):
        self.on_action = on_action
        self.on_control = on_control
        self.items = []
        self.set_menu(menu)
        self.taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")  # set before the window exists
        self.proc = WNDPROC(self._proc)  # kept on self: Windows calls it for as long as the window lives
        instance = kernel32.GetModuleHandleW(None)
        user32.RegisterClassW(ctypes.byref(WNDCLASSW(lpfnWndProc=self.proc, hInstance=instance,
                                                     lpszClassName=class_name)))
        self.hwnd = user32.CreateWindowExW(0, class_name, tooltip, 0, 0, 0, 0, 0, None, None, instance, None)
        handle = user32.LoadImageW(None, str(icon), 1, 0, 0, 0x10 | 0x40)  # IMAGE_ICON, from file, default size
        self.nid = NOTIFYICONDATAW(cbSize=ctypes.sizeof(NOTIFYICONDATAW), hWnd=self.hwnd, uID=1,
                                   uFlags=0x1 | 0x2 | 0x4, uCallbackMessage=self.CALLBACK, hIcon=handle,
                                   szTip=tooltip[:127])
        self.icon, self.tooltip = str(icon), tooltip
        self.added = self.add()

    def set_state(self, icon=None, tooltip=None):
        """Swap the icon (a path) and or the tooltip of the icon already showing."""
        if icon is not None:
            self.nid.hIcon = user32.LoadImageW(None, str(icon), 1, 0, 0, 0x10 | 0x40)
            self.icon = str(icon)
        if tooltip is not None:
            self.nid.szTip = tooltip[:127]
            self.tooltip = tooltip
        shell32.Shell_NotifyIconW(1, ctypes.byref(self.nid))  # NIM_MODIFY

    def set_menu(self, menu):
        """Replace the right-click menu: (label, action) rows, None for a separator; a row whose
        action is None is greyed out."""
        items, cid = [], 0
        for row in menu:
            if row is None:
                items.append((None, None, None))
            else:
                cid += 1
                items.append((cid, row[0], row[1]))
        self.items = items  # one assignment, so the menu thread never sees half a list

    def add(self):
        return bool(shell32.Shell_NotifyIconW(0, ctypes.byref(self.nid)))  # NIM_ADD

    def remove(self):
        shell32.Shell_NotifyIconW(2, ctypes.byref(self.nid))  # NIM_DELETE

    def fake_click(self):
        """Deliver a left click on the icon, as the self-test's stand-in for a person."""
        user32.PostMessageW(self.hwnd, self.CALLBACK, 1, 0x202)

    def _proc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == self.CALLBACK:
                event = lparam & 0xFFFF
                if event == 0x202:  # WM_LBUTTONUP
                    self.on_action("panel")
                elif event == 0x205:  # WM_RBUTTONUP
                    self._menu()
                return 0
            if msg == self.taskbar_created:  # Explorer restarted: put the icon back
                self.add()
                return 0
            if msg == WM_CONTROL and self.on_control is not None:  # a window message survives an open menu
                self.on_control()
                return 0
        except Exception:
            log.error(traceback.format_exc())
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _menu(self):
        menu = user32.CreatePopupMenu()
        for cid, text, action in self.items:
            if cid is None:
                user32.AppendMenuW(menu, 0x800, 0, None)  # MF_SEPARATOR
            else:
                user32.AppendMenuW(menu, 0 if action else 0x1, cid, text)  # MF_GRAYED: a line to read, not choose
        user32.SetMenuDefaultItem(menu, 1, False)
        x, y = cursor()
        user32.SetForegroundWindow(self.hwnd)
        chosen = user32.TrackPopupMenu(menu, 0x100 | 0x2, x, y, 0, self.hwnd, None)  # return the pick, right button
        user32.PostMessageW(self.hwnd, 0, 0, 0)
        user32.DestroyMenu(menu)
        action = {cid: act for cid, _, act in self.items if cid}.get(chosen)
        if action:
            self.on_action(action)


class Hotkeys:
    """The thread that owns the global hotkeys and the tray icon. Use start_hotkeys()."""

    def __init__(self, bindings, on_action, tray=None):
        self.bindings = list(bindings)
        self.on_action = on_action
        self.on_hotkey = on_action
        self.tray_spec = tray
        self.failed = []
        self.tray = None
        self.thread_id = None
        self._ids = {}  # hotkey id -> action, for every id this thread registered
        self._current = {}  # action -> the id its combo is registered under now
        self._combos = {}  # action -> the combo registered for it now
        self._next_id = 100  # ids for re-registered combos, apart from the fixed first ones
        self._requests = queue.Queue()
        self._ready = queue.Queue()
        self._lock = threading.Lock()  # held while a rebind runs, so held() never sees one half done
        self._thread = threading.Thread(target=self._loop, name="snipper-hotkeys", daemon=True)

    def _register(self, action, combo, hid):
        """Register combo under hid on this thread; a plain reason when that can't be done."""
        try:
            mods, vk = combo_codes(combo)
        except ValueError:
            return f'"{combo}" is not a shortcut this app can use.'
        if not user32.RegisterHotKey(None, hid, mods | MOD_NOREPEAT, vk):
            return core.taken_message([combo])
        self._ids[hid] = action
        self._current[action] = hid
        self._combos[action] = combo
        return None

    def _loop(self):
        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)  # make this thread's queue
        failed = []
        try:
            for action, combo in self.bindings:
                if self._register(action, combo, core.hotkey_id(action)):
                    failed.append(combo)
            self.thread_id = kernel32.GetCurrentThreadId()
            if self.tray_spec:
                try:
                    self.tray = Tray(self.on_action, on_control=self._serve, **self.tray_spec)
                except Exception:
                    log.error(traceback.format_exc())
        finally:
            self._ready.put(failed)
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY and msg.wParam in self._ids:
                self.on_hotkey(self._ids[msg.wParam])
            elif msg.message == WM_CONTROL and not msg.hWnd:
                self._serve()
            else:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        for hid in self._current.values():
            user32.UnregisterHotKey(None, hid)
        if self.tray is not None:
            self.tray.remove()

    def _serve(self):
        """Carry out the rebind requests waiting for this thread; one whose caller stopped waiting
        is dropped."""
        while True:
            try:
                action, combo, swap_with, reply, given_up = self._requests.get_nowait()
            except queue.Empty:
                return
            with self._lock:
                if given_up.is_set():
                    continue
                try:
                    if swap_with is None:
                        reply.put(self._rebind_here(action, combo))
                    else:
                        reply.put(self._swap_here(action, combo, swap_with))
                except Exception:
                    log.error(traceback.format_exc())
                    reply.put("The shortcut couldn't be changed: something went wrong.")

    def _rebind_here(self, action, combo):
        old = self._current.get(action)
        if not combo:
            if old is not None:
                user32.UnregisterHotKey(None, old)
                self._ids.pop(old, None)
                del self._current[action]
                self._combos.pop(action, None)
            return None
        if old is not None and self._combos.get(action) == combo:
            return None
        hid = self._next_id
        self._next_id += 1
        problem = self._register(action, combo, hid)  # the new one first; the old one goes only once it holds
        if problem:
            if old is not None:
                self._current[action] = old
            return problem
        if old is not None:
            user32.UnregisterHotKey(None, old)
            self._ids.pop(old, None)
        return None

    def _swap_here(self, action, replacement, owner):
        """Keep the contested shortcut registered throughout. First secure the replacement
        (a no-op for a straight swap), then exchange the actions behind the two Windows IDs."""
        if action == owner or owner not in self._current or not replacement:
            return "The shortcuts changed. Try again."
        problem = self._rebind_here(action, replacement)
        if problem:
            return problem
        first, second = self._current[action], self._current[owner]
        self._ids[first], self._ids[second] = owner, action
        self._current[action], self._current[owner] = second, first
        self._combos[action], self._combos[owner] = self._combos[owner], self._combos[action]
        return None

    def rebind(self, action, combo, timeout=2.0, *, swap_with=None):
        """Move action to combo ("" turns it off). Runs on the hotkey thread, which must own the
        registration, and waits for it. None when done; a plain reason when not (the old one stays).
        When it times out, the request is dropped if the thread hasn't started it, or waited for
        if it has, so held() afterwards is what the thread really holds. With swap_with, that
        action gets combo and its existing registration goes to action in the same request."""
        reply, given_up = queue.Queue(), threading.Event()
        self._requests.put((action, combo, swap_with, reply, given_up))
        if self.tray is not None:
            user32.PostMessageW(self.tray.hwnd, WM_CONTROL, 0, 0)
        else:
            user32.PostThreadMessageW(self.thread_id, WM_CONTROL, 0, 0)
        try:
            return reply.get(timeout=timeout)
        except queue.Empty:
            given_up.set()
            if self._lock.acquire(timeout=1.0):  # a rebind under way finishes first
                self._lock.release()
            return "The shortcut couldn't be changed just now. Try again."

    def held(self):
        """{action: combo} for what the hotkey thread has registered right now."""
        with self._lock:
            return dict(self._combos)

    def fake(self, action):
        """Deliver that action's hotkey as if it were pressed."""
        user32.PostThreadMessageW(self.thread_id, WM_HOTKEY, self._current.get(action, core.hotkey_id(action)), 0)

    def stop(self, timeout=2.0):
        """Let the hotkeys go, take the tray icon down, and end the thread."""
        if self.thread_id and self._thread.is_alive():
            user32.PostThreadMessageW(self.thread_id, WM_QUIT, 0, 0)
            self._thread.join(timeout)


def start_hotkeys(bindings, on_action, tray=None, timeout=5.0):
    """Start the hotkey and tray thread; returns its Hotkeys once registration is done."""
    hotkeys = Hotkeys(bindings, on_action, tray)
    hotkeys._thread.start()
    hotkeys.failed = hotkeys._ready.get(timeout=timeout)
    return hotkeys


# ---- one copy at a time ----

def claim_instance(name):
    r"""Take the named lock for this process; False when another copy already holds it.

    >>> import os
    >>> name = f"Local\\snipjack-doctest-{os.getpid()}"
    >>> claim_instance(name), claim_instance(name)
    (True, False)
    """
    ctypes.set_last_error(0)
    handle = kernel32.CreateMutexW(None, False, name)
    return bool(handle) and ctypes.get_last_error() != ERROR_ALREADY_EXISTS


def signal_show(name):
    r"""Ask the copy serving the named event to open its window; False when none serves it.

    >>> import os, threading
    >>> name = f"Local\\snipjack-doctest-{os.getpid()}-show"
    >>> signal_show(name)
    False
    >>> shown = threading.Event()
    >>> serve_show(name, shown.set)
    True
    >>> signal_show(name), shown.wait(2)
    (True, True)
    """
    event = kernel32.OpenEventW(0x0002, False, name)  # EVENT_MODIFY_STATE
    if not event:
        return False
    try:
        return bool(kernel32.SetEvent(event))
    finally:
        kernel32.CloseHandle(event)


def serve_show(name, on_show):
    """Make the named event and call on_show() on a helper thread each time it is signalled."""
    event = kernel32.CreateEventW(None, False, False, name)
    if not event:
        return False

    def wait():
        while kernel32.WaitForSingleObject(event, INFINITE) == 0:
            on_show()
    threading.Thread(target=wait, name="snipper-show", daemon=True).start()
    return True


# ---- the icon ----

_ICONS_MADE = set()  # the icon files this run has written


def make_icon(folder, watching=False):
    """The app icon (core.icon_image) for the tray, the window and the shortcuts; the watching one
    has a red dot. Written into folder once a run, so an icon left there by an earlier version is
    replaced; returns its path.

    >>> import tempfile
    >>> folder = tempfile.mkdtemp()
    >>> (Path(folder) / core.ICON_FILE).write_bytes(b"an older version's icon")
    23
    >>> plain, dotted = make_icon(folder), make_icon(folder, watching=True)
    >>> plain.name, dotted.name, plain.stat().st_size > 1000, plain.read_bytes() != dotted.read_bytes()
    ('snipper.ico', 'snipper-watch.ico', True, True)
    """
    path = Path(folder) / (core.WATCH_ICON_FILE if watching else core.ICON_FILE)
    if path in _ICONS_MADE and path.exists():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    core.icon_image(256, watching).save(path, format="ICO", sizes=[(16, 16), (20, 20), (24, 24), (32, 32),
                                                                   (40, 40), (48, 48), (64, 64), (256, 256)])
    _ICONS_MADE.add(path)
    return path


def window_icon(root, path):
    """Use the icon at path for every Tk window."""
    root.iconbitmap(default=str(path))


RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def autostart(enabled, name, args=None):
    """Start the app at sign-in or stop doing so: the value called name under the current user's
    Run key, holding args as a command line with the program quoted. True when that took."""
    import subprocess
    import winreg
    try:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                command = f'"{args[0]}" {subprocess.list2cmdline(args[1:])}'.rstrip()
                winreg.SetValueEx(key, name, 0, winreg.REG_SZ, command)
            else:
                try:
                    winreg.DeleteValue(key, name)
                except FileNotFoundError:
                    pass
    except OSError:
        log.error(traceback.format_exc())
        return False
    return autostart_enabled(name) == bool(enabled)


def autostart_enabled(name):
    """True when the value called name is under the current user's Run key.

    >>> autostart_enabled("SnipJack (no such copy)")
    False
    """
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, name)
        return True
    except OSError:
        return False


def autostart_blocked():
    """Why "Start when I sign in" can't be turned on from where this copy runs, or None. Windows
    has no such place (the Mac says to move the app to Applications first).

    >>> autostart_blocked() is None
    True
    """
    return None


def promote_tray_icon(tooltip):
    """Windows 11 hides a new tray icon behind the ^ arrow. Show the one this program made
    with this tooltip, once; after that it's the user's to move."""
    import winreg
    tail = "\\".join(Path(sys.executable).parts[-3:]).lower()
    found = False
    try:
        settings = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\NotifyIconSettings")
    except OSError:
        return False
    with settings:
        index = 0
        while True:
            try:
                name = winreg.EnumKey(settings, index)
            except OSError:
                break
            index += 1
            try:
                with winreg.OpenKey(settings, name, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
                    path_ = str(winreg.QueryValueEx(key, "ExecutablePath")[0]).lower()
                    try:
                        tip = str(winreg.QueryValueEx(key, "InitialTooltip")[0])
                    except OSError:
                        tip = ""
                    if path_.endswith(tail) and tip == tooltip:
                        winreg.SetValueEx(key, "IsPromoted", 0, winreg.REG_DWORD, 1)
                        found = True
            except OSError:
                continue
    return found


# ---- installing a newer version ----

_version_dll = ctypes.WinDLL("version", use_last_error=True)
_version_dll.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
_version_dll.GetFileVersionInfoSizeW.restype = wintypes.DWORD
_version_dll.GetFileVersionInfoW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
_version_dll.GetFileVersionInfoW.restype = wintypes.BOOL
_version_dll.VerQueryValueW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p),
                                        ctypes.POINTER(wintypes.UINT)]
_version_dll.VerQueryValueW.restype = wintypes.BOOL
# Setup's switches for an update: no questions, only its progress bar (so the app isn't just gone
# while it installs) with no Cancel on it (a cancel halfway leaves half an app), close whatever
# still holds the files (the app has quit by then), and /UPDATE=1, which installer.iss reads to
# start the app after.
SETUP_SWITCHES = ("/SILENT", "/NOCANCEL", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS")
# Setup's entry in Installed apps, under installer.iss's AppId (scripts/release_sums.py checks
# the two agree)
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\{427ACE25-0200-484C-8570-202660086BDC}_is1"


def withdraw_now(toplevel):
    """Hide a window of this app before copying or clicking what it covered. Windows takes it off
    the screen at once (a Mac turns off its fade first)."""
    toplevel.withdraw()


def file_version(path):
    """The four-part file version in a program's version resource ("1.1.0.0"), or None.

    >>> found = file_version(sys.executable)
    >>> found is not None and len(found.split(".")) == 4
    True
    >>> file_version(__file__) is None
    True
    """
    path = str(path)
    size = _version_dll.GetFileVersionInfoSizeW(path, None)
    if not size:
        return None
    data = ctypes.create_string_buffer(size)
    if not _version_dll.GetFileVersionInfoW(path, 0, size, data):
        return None
    pointer, length = ctypes.c_void_p(), wintypes.UINT()
    if not _version_dll.VerQueryValueW(data, "\\", ctypes.byref(pointer), ctypes.byref(length)) or length.value < 16:
        return None
    signature, _structure, high, low = ctypes.cast(pointer, ctypes.POINTER(ctypes.c_uint32 * 4)).contents
    if signature != 0xFEEF04BD:  # VS_FIXEDFILEINFO's mark
        return None
    return f"{high >> 16}.{high & 0xFFFF}.{low >> 16}.{low & 0xFFFF}"


def installed_folder():
    """The folder SnipJack-Setup.exe says it installed SnipJack in for this user (its entry in
    Installed apps), or None. Setup updates that copy, whichever copy runs it."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as key:
            location = winreg.QueryValueEx(key, "InstallLocation")[0]
    except OSError:
        return None
    return Path(location) if isinstance(location, str) and location.strip() else None


def same_folder(a, b):
    """True when two folder paths name the same folder, as Windows compares them.

    >>> same_folder("C:\\\\Users\\\\x\\\\Programs\\\\SnipJack\\\\", "c:/users/X/programs/snipjack"), same_folder("C:\\\\a", "C:\\\\b")
    (True, False)
    """
    return os.path.normcase(os.path.abspath(a)).rstrip("\\") == os.path.normcase(os.path.abspath(b)).rstrip("\\")


def update_target(instance):
    """(the folder an update replaces, None), or (None, why it can't update itself): only the
    main copy of SnipJack.exe, run from the folder Setup installed it in (installed_folder),
    since Setup updates that copy and no other. The zip's copy is updated by hand.

    >>> update_target("main")
    (None, 'it runs from source, not as an installed app')
    """
    if not getattr(sys, "frozen", False):
        return None, "it runs from source, not as an installed app"
    if instance != "main":
        return None, f"it's the {instance} copy, not the main one"
    exe = Path(sys.executable).resolve()
    if exe.name.lower() != f"{APP_NAME}.exe".lower():
        return None, f"it runs as {exe.name}, not {APP_NAME}.exe"
    installed = installed_folder()
    if installed is None or not same_folder(installed, exe.parent):
        return None, (f"it isn't the copy {APP_NAME}-Setup.exe installed ({installed or 'none'}); "
                      "the zip's copy updates by hand")
    return exe.parent, None


def prepare_update(download, version, work, target):
    """Check the downloaded Setup says it's the version expected (its version resource); returns
    it. Raises UpdateError. Setup isn't code-signed yet, so its checksum, taken from the same
    release over https, is all that vouches for it; a signature check comes with the signing.

    >>> prepare_update(sys.executable, "0.0.1", None, None)  # doctest: +ELLIPSIS
    Traceback (most recent call last):
    ...
    snipper.update.UpdateError: the download says it's version ..., not 0.0.1
    """
    found = file_version(download)
    if found is None or core.version_key(found) != core.version_key(version):
        raise UpdateError(f"the download says it's version {found or 'nothing'}, not {version}")
    return Path(download)


def start_update(prepared, target, log, relaunch=True):
    """Run Setup quietly over the installed copy, on its own, so it carries on once this app
    quits; with relaunch it starts the app again when it's done, whether or not the install went
    through (installer.iss). Setup's own log goes to log. True once it started."""
    args = [str(prepared), *SETUP_SWITCHES, f"/LOG={log}"] + (["/UPDATE=1"] if relaunch else [])
    subprocess.Popen(args, creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     close_fds=True, env=fresh_environment(os.environ))
    return True


def fresh_environment(environ):
    """environ without what this frozen app's loader set for itself, so the copy Setup starts
    afterwards (it inherits Setup's environment, which is this app's) starts as its own app.

    >>> fresh_environment({"PATH": "x", "_PYI_APPLICATION_HOME_DIR": "y", "_MEIPASS2": "z"})
    {'PATH': 'x', 'PYINSTALLER_RESET_ENVIRONMENT': '1'}
    """
    clean = {key: value for key, value in environ.items() if not key.upper().startswith(("_PYI_", "_MEIPASS"))}
    return dict(clean, PYINSTALLER_RESET_ENVIRONMENT="1")


# ---- what the app's windows need to know ----

def tk_started(root, on_quit=None, on_reopen=None):
    """Tk is up. Windows needs nothing more: the tray menu's Quit is the only way to quit."""


def permissions():
    """Windows asks nothing of the user for copying the screen, clicking or pressing keys.

    >>> permissions()
    {'screen': True, 'access': True, 'listen': True}
    """
    return {"screen": True, "access": True, "listen": True}


def request_permission(what):
    """Nothing to ask for on Windows."""
    return True


def tk_window_id(toplevel):
    """A Tk toplevel's id as window_at gives it: the handle of its frame window."""
    return int(toplevel.wm_frame(), 16)


def own_window_class():
    """The class Tk gives its top-level windows on Windows.

    >>> own_window_class()
    'TkTopLevel'
    """
    return "TkTopLevel"


def overlay_screens():
    """One overlay over all the monitors together, at scale 1 (pixels are the coordinates)."""
    return [(*virtual_screen(), 1.0)]


def pixel_size(rect):
    """The size in pixels of a grab of rect: the rect's own size here.

    >>> pixel_size((10, 20, 330, 260))
    (320, 240)
    """
    return rect[2] - rect[0], rect[3] - rect[1]


def _apply_overlay_ex(top, hidden=False):
    flags = getattr(top, "_snipjack_ex_flags", None)
    if flags is None:
        return
    hwnd = tk_window_id(top)
    if not hwnd:
        return
    ex = user32.GetWindowLongW(hwnd, -20)
    new_ex = (ex | flags | 0x20) if hidden else ((ex & ~0x20) | flags)
    if new_ex != ex:
        user32.SetWindowLongW(hwnd, -20, new_ex)


def overlay_window(top, kind):
    """Make top a borderless window over everything, before it shows; "show", "orb", "card" and
    "frame" ones are see-through where they're painted the color this returns (and click-through
    where needed). Setting noactivate/tool styles before deiconify prevents orb/frame/show from
    stealing focus on Windows, and Windows 11 DWM rounding gives orb and card crisp corners and a
    shadow without colorkey fringes."""
    top.overrideredirect(True)
    top.attributes("-topmost", True)
    key = None
    if kind in ("orb", "frame", "show", "card"):
        top.update_idletasks()
        hwnd = tk_window_id(top)
        if kind in ("orb", "frame", "show"):
            top._snipjack_ex_flags = 0x08000000 | 0x80 | (0x20 if kind in ("frame", "show") else 0)
        rounded = False
        if kind in ("orb", "card"):
            rounded = _dwm_round(hwnd, "#555b65" if kind == "orb" else "#807d75")
        if not rounded:
            key = "#010203"
            # Set -transparentcolor BEFORE SetWindowLongW because Tk rewrites GWL_EXSTYLE.
            top.attributes("-transparentcolor", key)
        _apply_overlay_ex(top)
    return key


def overlay_shown(top, screen, kind):
    """Finish showing an overlay: lift an orb or frame; activate a card."""
    _apply_overlay_ex(top)
    if kind in ("orb", "frame"):
        top.lift()
    elif kind == "card":
        top.update_idletasks()
        own = tk_window_id(top)
        if own is not None:
            activate({"id": own, "pid": os.getpid()}, timeout=0.5)


def overlay_visible(top, show):
    """Hide or show an overlay (the orb, the instruction box) without moving focus."""
    top.attributes("-alpha", 1.0 if show else 0.0)
    _apply_overlay_ex(top, hidden=not show)
    top.update_idletasks()


def event_keysym(event):
    """Use the same virtual key as RegisterHotKey for letters and top-row digits.
    Tk reports the resulting symbol for Shift+1 or a non-Latin layout.

    >>> from types import SimpleNamespace
    >>> event_keysym(SimpleNamespace(keycode=0x31, keysym="exclam"))
    '1'
    >>> event_keysym(SimpleNamespace(keycode=0x41, keysym="Cyrillic_ef"))
    'a'
    >>> event_keysym(SimpleNamespace(keycode=0x72, keysym="F3"))
    'F3'
    """
    vk = event.keycode
    if vk in (VK_LWIN, VK_RWIN):
        return "Win_L" if vk == VK_LWIN else "Win_R"
    if 0x30 <= vk <= 0x39 or 0x41 <= vk <= 0x5A:
        return chr(vk).lower()
    return event.keysym


def remember_front():
    """Windows gives the front back by itself when an overlay closes."""
    return None


def own_front():
    """True when one of this app's own Tk windows has the keyboard. The tray's hidden window
    doesn't count: a tray icon's menu takes the front for that window before it opens (the usual
    SetForegroundWindow) and leaves it there after an item is chosen, whatever was on top before.

    >>> own_front() in (True, False)
    True
    """
    front = user32.GetForegroundWindow()
    if not front:
        return False
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(front, ctypes.byref(pid))
    if pid.value != os.getpid():
        return False
    name = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(front, name, 64)
    return name.value == own_window_class()


def put_under(toplevel, window_id):
    """Order a window of this app just under another window, taking the keyboard from no one: a
    window shown again while another app has the front can land on top of it without the keyboard.
    True when it was moved. Not under an always-on-top window: placed there, it would turn
    always-on-top too."""
    if not window_id or user32.GetWindowLongW(window_id, -20) & 0x00000008:  # GWL_EXSTYLE, WS_EX_TOPMOST
        return False
    return bool(user32.SetWindowPos(tk_window_id(toplevel), window_id, 0, 0, 0, 0,
                                    0x0002 | 0x0001 | 0x0010))  # SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE


def return_front(token):
    """See remember_front."""
