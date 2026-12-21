"""Pure logic for SnipJack: no ctypes, no Tk, no OS calls beyond plain file IO.

Data folder, settings (load, save, defaults, migration from the old v1 file), hotkey
strings ("ctrl+alt+a" to a structured combo and back, plus the "Ctrl+Alt+A" display form),
instance names, and the box and spot math the app layer needs.
"""
import functools
import io
import json
import logging
import math
import os
import re
import shutil
import sys
import tempfile
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from . import APP_NAME, BUNDLE_ID, REPO

log = logging.getLogger("snipper")

SETTINGS_VERSION = 3
SETTINGS_FILE = "settings.json"
LOG_FILE = "snipper.log"
ICON_FILE = "snipper.ico"
WATCH_ICON_FILE = "snipper-watch.ico"

HOTKEY_ACTIONS = ("pick", "again", "paste", "panel", "text", "watch", "answer", "save")
ACTIVE_HOTKEYS = HOTKEY_ACTIONS
DEFAULT_HOTKEYS = {"pick": "ctrl+alt+a", "again": "ctrl+alt+c", "paste": "ctrl+alt+v",
                   "panel": "ctrl+alt+p", "text": "ctrl+alt+t", "watch": "ctrl+alt+w",
                   "answer": "ctrl+alt+shift+q",  # AltGr+Q types @ on a German keyboard
                   "save": "ctrl+alt+s"}
ACTION_NAMES = {"pick": "Pick what to copy", "again": "Copy again", "paste": "Copy and paste now",
                "panel": "Open this window", "text": "Copy as text", "watch": "Watch for changes",
                "answer": "Answer it", "save": "Copy and save"}
NESTED = ("hotkeys", "history", "watch", "updates", "answer", "files")
IMPORT_KEYS = ("box", "spot", "target", "enter", "delay")  # tray_promoted stays behind: own tray entry

MODIFIERS = ("ctrl", "alt", "shift", "cmd")  # cmd is the Windows key on Windows, Command on a Mac
_MOD_ALIASES = {"ctrl": "ctrl", "control": "ctrl", "alt": "alt", "option": "alt", "opt": "alt",
                "shift": "shift", "cmd": "cmd", "command": "cmd", "win": "cmd", "super": "cmd",
                "meta": "cmd"}
_MOD_NAMES = {"ctrl": "Ctrl", "alt": "Alt", "shift": "Shift", "cmd": "Win"}
_MAC_MOD_NAMES = {"ctrl": "Control", "alt": "Option", "shift": "Shift", "cmd": "Command"}
NAMED_KEYS = {"space": "Space", "enter": "Enter", "tab": "Tab", "esc": "Esc", "insert": "Insert",
              "delete": "Delete", "home": "Home", "end": "End", "pageup": "PageUp",
              "pagedown": "PageDown", "left": "Left", "right": "Right", "up": "Up", "down": "Down"}
_KEY_ALIASES = {"return": "enter", "escape": "esc", "del": "delete", "ins": "insert",
                "pgup": "pageup", "pgdn": "pagedown"}
_INSTANCE_RE = re.compile(r"[A-Za-z0-9_-]{1,32}")
_MAC_WORDS = False  # set_mac_words(True) on a Mac, once, as the app starts


def set_mac_words(on):
    """Name keys and the menu bar the Mac's way (Control, Option, menu bar icon) in every message
    from here on, or Windows' way (the default).

    >>> set_mac_words(True); display_hotkey("ctrl+alt+a"); set_mac_words(False); display_hotkey("ctrl+alt+a")
    'Control+Option+A'
    'Ctrl+Alt+A'
    """
    global _MAC_WORDS
    _MAC_WORDS = bool(on)


def modifier_words(mac=None):
    """The keys a shortcut has to hold, in words.

    >>> modifier_words(), modifier_words(mac=True)
    ('Ctrl, Alt or Win', 'Control, Option or Command')
    """
    return "Control, Option or Command" if (_MAC_WORDS if mac is None else mac) else "Ctrl, Alt or Win"


# ---- where things live ----

def data_dir(platform=None, environ=None, home=None):
    """The folder that holds settings.json, the log and the icon.

    >>> data_dir("win32", {"APPDATA": "C:/Users/someone/AppData/Roaming"}).as_posix()
    'C:/Users/someone/AppData/Roaming/SnipJack'
    >>> data_dir("win32", {}, "C:/Users/someone").as_posix()
    'C:/Users/someone/AppData/Roaming/SnipJack'
    >>> data_dir("darwin", {}, "/Users/someone").as_posix()
    '/Users/someone/Library/Application Support/SnipJack'
    >>> data_dir("linux", {}, "/home/someone").as_posix()
    '/home/someone/.local/share/snipjack'
    """
    platform = sys.platform if platform is None else platform
    environ = os.environ if environ is None else environ
    home = Path.home() if home is None else Path(home)
    if platform == "win32":
        base = environ.get("APPDATA")
        return (Path(base) if base else home / "AppData" / "Roaming") / APP_NAME
    if platform == "darwin":
        return home / "Library" / "Application Support" / APP_NAME
    return home / ".local" / "share" / "snipjack"


OLD_APP_NAME = "Jacked Magic Snipper"  # the app's name before 1.1.0


def move_old_data(new, old=None, rename=None):
    """Move the data folder of the old name (settings, clip history, log, every instance's) to
    new, once: only while new doesn't exist and old does. A folder that won't move (a file in it
    held open) is copied into a folder beside new that only takes new's name once the copy is
    whole, so a copy cut short never leaves a half-filled new folder behind; the old one stays.
    It never raises: what happened, with the reason, for the log, or None when there was nothing
    to do (another copy of the app may have moved it a moment ago). rename is os.replace, retried
    for a moment while Windows says a file is in use.

    >>> base = Path(tempfile.mkdtemp())
    >>> old, new = base / OLD_APP_NAME, base / "SnipJack"
    >>> (old / "history").mkdir(parents=True)
    >>> _ = (old / "settings.json").write_text("{}")
    >>> move_old_data(new)
    'moved the data folder over from Jacked Magic Snipper'
    >>> sorted(p.name for p in new.iterdir()), old.exists()
    (['history', 'settings.json'], False)
    >>> old.mkdir()
    >>> move_old_data(new) is None, move_old_data(base / "Other", base / "missing") is None
    (True, True)

    A folder that won't move is copied, and nothing is left half done:

    >>> held_old, copied = base / "held", base / "Copied"
    >>> (held_old / "history").mkdir(parents=True)
    >>> def held(source, dest):
    ...     if Path(source) == held_old:
    ...         raise PermissionError("a file in it is open")
    ...     os.replace(source, dest)
    >>> move_old_data(copied, held_old, rename=held)
    "copied the data folder over from held, which couldn't be moved (a file in it is open), so it stays too"
    >>> sorted(p.name for p in copied.iterdir()), held_old.exists(), (base / "Copied.partial").exists()
    (['history'], True, False)
    """
    rename = _replace if rename is None else rename
    new = Path(new)
    old = new.with_name(OLD_APP_NAME) if old is None else Path(old)
    if new.exists() or not old.is_dir():
        return None
    try:
        rename(old, new)
        return f"moved the data folder over from {old.name}"
    except OSError as error:
        stuck = error
    if new.exists() or not old.is_dir():  # another copy of the app moved it meanwhile
        return None
    partial = new.with_name(new.name + ".partial")
    try:
        shutil.rmtree(partial, ignore_errors=True)
        shutil.copytree(old, partial)
        rename(partial, new)
    except Exception as error:  # a full disk, a file it can't read: the app still starts
        shutil.rmtree(partial, ignore_errors=True)
        return f"couldn't move the data folder over from {old.name} ({stuck}) or copy it ({error}); it stays there"
    return f"copied the data folder over from {old.name}, which couldn't be moved ({stuck}), so it stays too"


def instance_dir(base, name="main"):
    """The data folder of one copy: the main copy's is base itself; any other copy (a dev or test
    build) gets its own folder under base, so it never reads or writes the main copy's settings.

    >>> instance_dir(Path("data"), "main").as_posix(), instance_dir(Path("data"), "dev").as_posix()
    ('data', 'data/instances/dev')
    """
    return Path(base) if name == "main" else Path(base) / "instances" / name


def instance_names(name="main"):
    r"""The OS names one running copy uses, so a dev or test copy never collides with the main one.

    >>> names = instance_names("main")
    >>> names["mutex"], names["show_event"]
    ('Local\\snipjack-main', 'Local\\snipjack-main-show')
    >>> names["tray_class"], names["tooltip"], names["app_id"]
    ('SnipJackTray-main', 'SnipJack: click to open', 'com.jackmd.snipjack')
    >>> test = instance_names("selftest")
    >>> test["mutex"], test["tray_class"], test["tooltip"], test["app_id"]
    ('Local\\snipjack-selftest', 'SnipJackTray-selftest', 'SnipJack (dev): click to open', 'com.jackmd.snipjack.selftest')
    >>> names["autostart"], test["autostart"]
    ('SnipJack', 'SnipJack (selftest)')
    >>> instance_names("two words")
    Traceback (most recent call last):
    ...
    ValueError: an instance name is 1 to 32 letters, digits, - or _, not 'two words'
    """
    if not isinstance(name, str) or not _INSTANCE_RE.fullmatch(name):
        raise ValueError(f"an instance name is 1 to 32 letters, digits, - or _, not {name!r}")
    dev = name != "main"
    return {
        "name": name,
        "title": f"{APP_NAME}{' (dev)' if dev else ''}",
        "autostart": f"{APP_NAME} ({name})" if dev else APP_NAME,
        "mutex": f"Local\\snipjack-{name}",
        "show_event": f"Local\\snipjack-{name}-show",
        "tray_class": f"SnipJackTray-{name}",
        "tooltip": f"{APP_NAME}{' (dev)' if dev else ''}: click to open",
        "app_id": f"{BUNDLE_ID}.{name}" if dev else BUNDLE_ID,
    }


# ---- hotkeys ----

def parse_hotkey(text):
    """Turn "ctrl+alt+a" into (modifiers, key), modifiers in a fixed order.

    >>> parse_hotkey("ctrl+alt+a")
    (('ctrl', 'alt'), 'a')
    >>> parse_hotkey(" Alt + Control + F9 ")
    (('ctrl', 'alt'), 'f9')
    >>> parse_hotkey("shift+win+return")
    (('shift', 'cmd'), 'enter')
    >>> parse_hotkey("a")
    Traceback (most recent call last):
    ...
    ValueError: 'a' needs Ctrl, Alt, Shift or Win with the key
    >>> parse_hotkey("ctrl+alt")
    Traceback (most recent call last):
    ...
    ValueError: 'ctrl+alt' has no key
    >>> parse_hotkey("ctrl+a+b")
    Traceback (most recent call last):
    ...
    ValueError: 'ctrl+a+b' has more than one key
    >>> parse_hotkey("ctrl+f25")
    Traceback (most recent call last):
    ...
    ValueError: 'ctrl+f25' uses a key this app does not know: 'f25'
    >>> parse_hotkey(None)
    Traceback (most recent call last):
    ...
    ValueError: None is not a shortcut
    """
    mods, key = parse_keys(text)
    if not mods:
        raise ValueError(f"{text!r} needs Ctrl, Alt, Shift or Win with the key")
    return mods, key


def parse_keys(text):
    """A key press for a paste to send, with or without modifiers: (modifiers, key) as
    parse_hotkey gives them, which also needs a modifier.

    >>> parse_keys("End"), parse_keys("Control+End"), parse_keys("shift+return")
    (((), 'end'), (('ctrl',), 'end'), (('shift',), 'enter'))
    >>> parse_keys("ctrl+alt")
    Traceback (most recent call last):
    ...
    ValueError: 'ctrl+alt' has no key
    """
    if not isinstance(text, str) or not text.strip():
        raise ValueError(f"{text!r} is not a shortcut")
    mods, keys = set(), []
    for part in (p.strip().lower() for p in text.split("+")):
        if part in _MOD_ALIASES:
            mods.add(_MOD_ALIASES[part])
        else:
            keys.append(_KEY_ALIASES.get(part, part))
    if not keys:
        raise ValueError(f"{text!r} has no key")
    if len(keys) > 1:
        raise ValueError(f"{text!r} has more than one key")
    key = keys[0]
    if not _known_key(key):
        raise ValueError(f"{text!r} uses a key this app does not know: {key!r}")
    return tuple(m for m in MODIFIERS if m in mods), key


def _known_key(key):
    """
    >>> [_known_key(k) for k in ("a", "7", "f1", "f24", "pageup", "f0", "f25", "aa", "")]
    [True, True, True, True, True, False, False, False, False]
    """
    if len(key) == 1:
        return key.isascii() and key.isalnum()
    if key in NAMED_KEYS:
        return True
    return bool(re.fullmatch(r"f([1-9]|1[0-9]|2[0-4])", key))


def format_hotkey(parsed):
    """The canonical string for a parsed combo.

    >>> format_hotkey((("ctrl", "alt"), "a"))
    'ctrl+alt+a'
    >>> format_hotkey(parse_hotkey("Shift+Control+PgUp"))
    'ctrl+shift+pageup'
    """
    mods, key = parsed
    return "+".join(tuple(mods) + (key,))


def display_hotkey(combo, mac=None):
    """How a combo reads on screen: "Ctrl+Alt+A" (or "Control+Option+A" on a Mac, or with mac).

    >>> display_hotkey("ctrl+alt+a")
    'Ctrl+Alt+A'
    >>> display_hotkey("ctrl+alt+shift+f9")
    'Ctrl+Alt+Shift+F9'
    >>> display_hotkey((("cmd",), "pagedown"))
    'Win+PageDown'
    >>> display_hotkey("ctrl+alt+a", mac=True), display_hotkey("end"), display_hotkey("cmd+down", mac=True)
    ('Control+Option+A', 'End', 'Command+Down')
    """
    mods, key = combo if isinstance(combo, tuple) else parse_keys(combo)
    names = _MAC_MOD_NAMES if (_MAC_WORDS if mac is None else mac) else _MOD_NAMES
    shown = NAMED_KEYS.get(key) or key.upper()
    return "+".join([names[m] for m in mods] + [shown])


_TK_KEYS = {"Return": "enter", "KP_Enter": "enter", "Escape": "esc", "Prior": "pageup", "Next": "pagedown",
            "space": "space", "Tab": "tab", "Insert": "insert", "Delete": "delete", "Home": "home",
            "End": "end", "Left": "left", "Right": "right", "Up": "up", "Down": "down"}
_TK_MODIFIERS = {"Control_L": "ctrl", "Control_R": "ctrl", "Alt_L": "alt", "Alt_R": "alt",
                 "Shift_L": "shift", "Shift_R": "shift", "Win_L": "cmd", "Win_R": "cmd", "Super_L": "cmd",
                 "Super_R": "cmd", "Meta_L": "cmd", "Meta_R": "cmd"}


def modifier_for_keysym(keysym):
    """The modifier a Tk keysym is, or None.

    >>> modifier_for_keysym("Control_R"), modifier_for_keysym("Win_L"), modifier_for_keysym("a")
    ('ctrl', 'cmd', None)
    """
    return _TK_MODIFIERS.get(keysym)


def key_for_keysym(keysym):
    """The key name a Tk keysym stands for in a shortcut, or None when it can't be one.

    >>> [key_for_keysym(k) for k in ("a", "Q", "7", "F4", "F24", "Prior", "Return", "odiaeresis", "F25")]
    ['a', 'q', '7', 'f4', 'f24', 'pageup', 'enter', None, None]
    """
    if keysym in _TK_KEYS:
        return _TK_KEYS[keysym]
    low = keysym.lower()
    return low if _known_key(low) and low not in NAMED_KEYS else None


def capture_combo(keysym, held, bare=False):
    """What one key press in the Change window means, given the modifiers held: (combo, None)
    when it makes a shortcut, (None, problem) when it can't, (None, None) for a modifier on its
    own (keep waiting for the key). bare: a key press for a paste to send, which needs no
    modifier.

    >>> capture_combo("Control_L", set())
    (None, None)
    >>> capture_combo("F3", {"ctrl", "alt", "shift"})
    ('ctrl+alt+shift+f3', None)
    >>> capture_combo("a", {"shift"})
    (None, 'Hold Ctrl, Alt or Win with the key.')
    >>> capture_combo("odiaeresis", {"ctrl"})
    (None, "That key can't be part of a shortcut. Try a letter, a number or F1 to F24.")
    >>> capture_combo("End", set(), bare=True), capture_combo("Return", {"shift"}, bare=True)
    (('end', None), ('shift+enter', None))
    >>> capture_combo("odiaeresis", set(), bare=True)
    (None, "That key can't be pressed by a paste. Try a letter, a number, an arrow, Home, End, Tab, Enter or an F key.")
    """
    if modifier_for_keysym(keysym):
        return None, None
    key = key_for_keysym(keysym)
    if key is None:
        if bare:
            return None, ("That key can't be pressed by a paste. Try a letter, a number, an arrow, Home, End, "
                          "Tab, Enter or an F key.")
        return None, "That key can't be part of a shortcut. Try a letter, a number or F1 to F24."
    if not bare and not held & {"ctrl", "alt", "cmd"}:
        return None, f"Hold {modifier_words()} with the key."
    return format_hotkey((tuple(m for m in MODIFIERS if m in held), key)), None


def canonical_hotkey(combo):
    """The canonical form of a combo from settings, or None when it isn't one.

    >>> canonical_hotkey("Shift+Ctrl+X"), canonical_hotkey(""), canonical_hotkey("zz")
    ('ctrl+shift+x', None, None)
    """
    try:
        return format_hotkey(parse_hotkey(combo))
    except ValueError:
        return None


def hotkey_clash(hotkeys, action, combo):
    """The other action that already uses combo, or None.

    >>> hotkey_clash(DEFAULT_HOTKEYS, "again", "ctrl+alt+a"), hotkey_clash(DEFAULT_HOTKEYS, "pick", "ctrl+alt+a")
    ('pick', None)
    """
    for other, raw in hotkeys.items():
        if other != action and canonical_hotkey(raw) == combo:
            return other
    return None


def clash_message(combo, other):
    """
    >>> clash_message("ctrl+alt+a", "pick")
    'Ctrl+Alt+A is already the shortcut for "Pick what to copy".'
    """
    return f'{display_hotkey(combo)} is already the shortcut for "{ACTION_NAMES[other]}".'


def display_hotkey_or_off(combo):
    """A settings combo as the Shortcuts tab shows it, whatever the file holds.

    >>> display_hotkey_or_off("ctrl+alt+a"), display_hotkey_or_off(""), display_hotkey_or_off("zz")
    ('Ctrl+Alt+A', 'Off', 'Not usable: zz')
    >>> display_hotkey_or_off("a")  # a key press, but no shortcut: it needs a modifier
    'Not usable: a'
    """
    if combo in (None, ""):
        return "Off"
    try:
        return display_hotkey(parse_hotkey(combo))
    except ValueError:
        return f"Not usable: {combo}"


def hotkey_id(action):
    """The number the OS knows a hotkey by: its place in HOTKEY_ACTIONS, from 1.

    >>> [hotkey_id(a) for a in ("pick", "again", "paste", "panel", "text", "watch", "answer")]
    [1, 2, 3, 4, 5, 6, 7]
    """
    return HOTKEY_ACTIONS.index(action) + 1


def hotkey_bindings(hotkeys, actions=ACTIVE_HOTKEYS):
    """Split the settings' hotkeys into (action, canonical combo) pairs to register and
    (action, raw text) pairs that do not parse. An empty or missing combo means off.

    >>> hotkey_bindings({"pick": "Ctrl+Alt+A", "again": "nonsense", "paste": "", "text": "ctrl+alt+t"},
    ...                 ("pick", "again", "paste", "panel"))
    ([('pick', 'ctrl+alt+a')], [('again', 'nonsense')])
    """
    good, bad = [], []
    for action in actions:
        raw = hotkeys.get(action) if isinstance(hotkeys, dict) else None
        if raw in (None, ""):
            continue
        try:
            good.append((action, format_hotkey(parse_hotkey(raw))))
        except ValueError:
            bad.append((action, raw))
    return good, bad


def join_words(items):
    """A list in words.

    >>> join_words(["a"]), join_words(["a", "b"]), join_words(["a", "b", "c"])
    ('a', 'a and b', 'a, b and c')
    """
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def taken_message(combos):
    """Plain words for the combos the OS refused because another app holds them.

    >>> taken_message(["ctrl+alt+a"])
    'Ctrl+Alt+A is taken by another app.'
    >>> taken_message(["ctrl+alt+a", "ctrl+alt+c", "ctrl+alt+v"])
    'Ctrl+Alt+A, Ctrl+Alt+C and Ctrl+Alt+V are taken by another app.'
    >>> taken_message([])
    ''
    """
    if not combos:
        return ""
    shown = [display_hotkey(c) for c in combos]
    return f"{join_words(shown)} {'is' if len(shown) == 1 else 'are'} taken by another app."


def bad_hotkey_message(bad):
    """Plain words for shortcuts in settings.json that are not key combinations.

    >>> bad_hotkey_message([("pick", "ctrl+alt+zz")])
    'The pick shortcut in settings.json ("ctrl+alt+zz") is not one this app can use.'
    >>> bad_hotkey_message([])
    ''
    """
    return " ".join(f'The {action} shortcut in settings.json ("{raw}") is not one this app can use.'
                    for action, raw in bad)


def _shown(hotkeys, action):
    """
    >>> _shown({"pick": "ctrl+alt+a"}, "pick"), _shown({"pick": "zz"}, "pick"), _shown({}, "pick"), _shown({"pick": "a"}, "pick")
    ('Ctrl+Alt+A', None, None, None)
    """
    try:
        return display_hotkey(parse_hotkey(hotkeys.get(action)))
    except ValueError:
        return None


def shortcuts_note():
    """The words under the Shortcuts tab's list: how a shortcut is changed, and the other way in.

    >>> shortcuts_note()
    'Click a shortcut or its Change button, then press the new keys while holding Ctrl, Alt or Win. If another app already uses those keys, the old shortcut stays. The tray icon opens this window too.'
    >>> set_mac_words(True); shortcuts_note(); set_mac_words(False)
    'Click a shortcut or its Change button, then press the new keys while holding Control, Option or Command. If another app already uses those keys, the old shortcut stays. The menu bar icon opens this window too.'
    """
    icon = "menu bar icon" if _MAC_WORDS else "tray icon"
    return (f"Click a shortcut or its Change button, then press the new keys while holding {modifier_words()}. "
            f"If another app already uses those keys, the old shortcut stays. The {icon} opens this window too.")


def tray_menu(hotkeys, watching=False, versions=(), answering=False, saving=False):
    """The tray menu as (label, action) rows, None for a separator; the first row is the default,
    and a row whose action is None is shown greyed out. versions: the rows version_rows gives.

    >>> for row in tray_menu(DEFAULT_HOTKEYS, versions=version_rows("1.1.0")): print(row)
    ('Open SnipJack', 'panel')
    ("Show what's picked", 'show')
    ('Copy and paste now\\tCtrl+Alt+V', 'paste')
    ('Copy and save\\tCtrl+Alt+S', 'save')
    ('Copy again\\tCtrl+Alt+C', 'again')
    ('Copy as text\\tCtrl+Alt+T', 'text')
    ('Watch for changes\\tCtrl+Alt+W', 'watch')
    ('Answer it\\tCtrl+Alt+Shift+Q', 'answer')
    ('Pick what to copy\\tCtrl+Alt+A', 'pick')
    ('Clip history', 'history')
    None
    ('SnipJack 1.1.0', None)
    ('Check for updates', 'check_updates')
    None
    ('Quit SnipJack', 'quit')
    >>> tray_menu({})[2], tray_menu({}, watching=True)[6], tray_menu({}, answering=True)[7]
    (('Copy and paste now', 'paste'), ('Stop watching', 'watch'), ('Stop answering', 'answer'))
    >>> tray_menu({})[-3:]
    [('Clip history', 'history'), None, ('Quit SnipJack', 'quit')]
    """
    def row(text, action):
        shown = _shown(hotkeys, action)
        return (f"{text}\t{shown}" if shown else text, action)
    return [(f"Open {APP_NAME}", "panel"), ("Show what's picked", "show"),
            row("Copy and paste now", "paste"), row(ACTION_NAMES["save"], "save"),
            row("Copy again", "again"), row("Copy as text", "text"),
            row("Stop watching" if watching else watch_action(saving), "watch"),
            row("Stop answering" if answering else "Answer it", "answer"), row("Pick what to copy", "pick"),
            ("Clip history", "history"), *([None, *versions] if versions else []), None, (f"Quit {APP_NAME}", "quit")]


def checked_words(when):
    """When the last look for a newer version was, as the menu says it (a datetime, local time).

    >>> from datetime import datetime
    >>> checked_words(datetime(2026, 12, 6, 15, 4)), checked_words(datetime(2026, 1, 9, 0, 30))
    ('Checked Dec 6 at 3:04 PM', 'Checked Jan 9 at 12:30 AM')
    """
    month = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()[when.month - 1]
    return f"Checked {month} {when.day} at {when.hour % 12 or 12}:{when.minute:02d} {'AM' if when.hour < 12 else 'PM'}"


def version_rows(version, newer=None, note=None, checked=None):
    """The menu's rows about versions: this one (or Update to the newer one), what the last look
    for a newer one found, and Check for updates. note: "checking", "failed" (a look someone asked
    for got no answer) or "installing"; checked: when it last looked (a datetime), or None. A row
    that can't be chosen just now has the action None.

    >>> for row in version_rows("1.1.0"): print(row)
    ('SnipJack 1.1.0', None)
    ('Check for updates', 'check_updates')
    >>> from datetime import datetime
    >>> for row in version_rows("1.1.0", "1.2.0", checked=datetime(2026, 12, 6, 15, 4)): print(row)
    ('Update to 1.2.0', 'get_update')
    ('Checked Dec 6 at 3:04 PM', None)
    ('Check for updates', 'check_updates')
    >>> version_rows("1.1.0", note="checking")[1:]
    [('Looking for a newer version...', None), ('Check for updates', None)]
    >>> version_rows("1.1.0", note="failed", checked=datetime(2026, 12, 6, 15, 4))[1]
    ("Couldn't reach GitHub", None)
    >>> version_rows("1.1.0", "1.2.0", note="installing")
    [('Update to 1.2.0', None), ('Installing 1.2.0...', None), ('Check for updates', None)]
    """
    busy = note in ("checking", "installing")
    first = (f"Update to {newer}", None if busy else "get_update") if newer else (f"{APP_NAME} {version}", None)
    line = {"checking": "Looking for a newer version...", "failed": "Couldn't reach GitHub",
            "installing": f"Installing {newer}..."}.get(note) or (checked_words(checked) if checked else None)
    return [first, *([(line, None)] if line else []), ("Check for updates", None if busy else "check_updates")]


def check_words(found, version, newer=None, where="menu"):
    """What Check for updates says, in a note by the menu or on the line under its button in
    Settings (where: "menu" or "window"). found: "checking" while it asks, then "newest", "newer"
    (with the newer version) or "failed".

    >>> check_words("checking", "1.1.1")
    'Checking for a newer version of SnipJack...'
    >>> check_words("newest", "1.1.1")
    "You're up to date: SnipJack 1.1.1 is the newest version."
    >>> check_words("newer", "1.1.1", "1.2.0")
    'SnipJack 1.2.0 is out. To install it, choose "Update to 1.2.0" in the SnipJack menu.'
    >>> check_words("newer", "1.1.1", "1.2.0", where="window")
    'SnipJack 1.2.0 is out. To install it, click its Update button.'
    >>> check_words("failed", "1.1.1")
    "Couldn't reach GitHub to look for a newer version. Try again in a minute."
    """
    if found == "newer":
        how = f'choose "Update to {newer}" in the {APP_NAME} menu' if where == "menu" else "click its Update button"
        return f"{APP_NAME} {newer} is out. To install it, {how}."
    return {"checking": f"Checking for a newer version of {APP_NAME}...",
            "newest": f"You're up to date: {APP_NAME} {version} is the newest version.",
            "failed": "Couldn't reach GitHub to look for a newer version. Try again in a minute."}[found]


def note_area(corner, screen, scale=1.0):
    """Where a note by the menu can be on the main display of size screen (width, height), with
    room to spare, as (left, top, right, bottom): corner "top right" (a Mac: under the menu bar) or
    "bottom right" (Windows: above the taskbar); scale is the display scaling where sizes are in
    pixels. A copy of an area that overlaps it takes the note down first.

    >>> note_area("top right", (1512, 982))
    (1072, 0, 1512, 260)
    >>> note_area("bottom right", (1920, 1080)), note_area("bottom right", (3840, 2160), scale=2.0)
    ((1480, 820, 1920, 1080), (2960, 1640, 3840, 2160))
    """
    width, height = screen
    across, down = int(440 * scale), int(260 * scale)
    top = 0 if corner == "top right" else height - down
    return (width - across, top, width, top + down)


# ---- settings v3 ----

def default_settings():
    """A fresh settings v3 dict; every call returns new nested dicts.

    >>> s = default_settings()
    >>> list(s)
    ['version', 'box', 'source', 'spot', 'target', 'paste', 'message', 'hotkeys', 'history', 'watch', 'updates', 'autostart', 'tray_promoted', 'answer', 'files', 'guide']
    >>> s["source"]
    {'kind': 'area'}
    >>> s["hotkeys"]["pick"], s["paste"]["kind"], s["paste"]["wait"], s["history"], s["updates"]
    ('ctrl+alt+a', 'send', 1.0, {'on': True, 'keep': 50}, {'check': True, 'last': None, 'latest': None, 'installing': None})
    >>> s["watch"], s["answer"]
    ({'interval': 5.0, 'cooldown': 30.0, 'threshold': 0.02, 'max_sends': 100}, {'submit': False, 'backend': 'auto', 'about': '', 'instruction': '', 'prompt': False, 'recent': {}, 'type_like': 'fast', 'recheck': 'area'})
    >>> default_settings()["hotkeys"] is s["hotkeys"], default_settings()["paste"]["before"] is s["paste"]["before"]
    (False, False)
    >>> default_settings()["answer"]["recent"] is s["answer"]["recent"]
    False
    """
    return {"version": SETTINGS_VERSION, "box": None, "source": {"kind": "area"}, "spot": None, "target": None,
            "paste": default_paste(), "message": "", "hotkeys": dict(DEFAULT_HOTKEYS),
            "history": {"on": True, "keep": 50},
            "watch": {"interval": 5.0, "cooldown": 30.0, "threshold": 0.02, "max_sends": WATCH_MAX_SENDS},
            "updates": {"check": True, "last": None, "latest": None, "installing": None}, "autostart": False,
            "tray_promoted": False,
            "answer": {"submit": False, "backend": "auto", "about": "", "instruction": "", "prompt": False,
                       "recent": {}, "type_like": "fast", "recheck": "area"},
            "files": {"folder": "", "format": "PNG", "watch": False}, "guide": "new"}


# The first steps on the Snip tab: shown, shown with a copy made again since, and put away for good.
GUIDE = ("new", "copied", "done")


def _picks(settings):
    """(whether something to copy is picked, whether a paste spot is) in clean settings.

    >>> _picks(default_settings()), _picks(dict(default_settings(), source={"kind": "screen", "screen": {}}))
    ((False, False), (True, False))
    >>> _picks(dict(default_settings(), box=[1, 2, 3, 4], spot={"x": 1, "y": 2}, target={"exe": "x"}))
    (True, True)
    """
    return (settings["source"]["kind"] != "area" or settings["box"] is not None,
            bool(settings["spot"] and settings["target"]))


def guide_steps(settings, keys, blocked=False):
    """The first steps as [(what to do, whether it's done)], or [] when they're not to be shown:
    skipped, or all done. keys: the Copy again shortcut as shown, "" when it has none that works.
    blocked: a Mac still has a permission off, which comes before anything else.

    >>> for step in guide_steps(default_settings(), "Ctrl+Alt+C"): print(step)
    ('Click Pick, then drag over part of your screen.', False)
    ('Press Ctrl+Alt+C to copy it again.', False)
    ('Pick a paste spot for it, or skip this.', False)
    >>> picked = dict(default_settings(), box=[1, 2, 3, 4])
    >>> [done for _, done in guide_steps(picked, "")], guide_steps(picked, "")[1][0]
    ([True, False, False], 'Click Copy again to copy it again.')
    >>> all_done = dict(picked, guide="copied", spot={"x": 1, "y": 2}, target={"exe": "x"})
    >>> guide_steps(all_done, ""), guide_steps(all_done, "", blocked=True), guide_steps(dict(picked, guide="done"), "")
    ([], [], [])
    >>> [text for text, _ in guide_steps(default_settings(), "Control+Option+C", blocked=True)][0]
    'Turn on what the bottom of this window asks for.'
    """
    if settings["guide"] == "done":
        return []
    picked, spot = _picks(settings)
    steps = [("Click Pick, then drag over part of your screen.", picked),
             (f"Press {keys} to copy it again." if keys else "Click Copy again to copy it again.",
              settings["guide"] == "copied"),
             ("Pick a paste spot for it, or skip this.", spot)]
    if all(done for _text, done in steps):
        return []
    if blocked:  # still three lines: Screen Recording needs a restart anyway, and the third is there after it
        return [("Turn on what the bottom of this window asks for.", False), *steps[:2]]
    return steps


ANSWER_BACKENDS = ("auto", "claude", "codex", "chat")  # auto: Claude if found, else Codex, else the chat window
TYPE_LIKE = ("fast", "human")  # how a typed answer goes in: fast keys, or like a person at a keyboard
# what must look the same before Answer it clicks: the whole area, or only the rows of the choices it
# clicks (a page with a timer or a progress bar that moves by itself)
RECHECK = ("area", "choices")
ABOUT_MAX = 1000  # characters of the About me note
INSTRUCTION_MAX = 300  # characters of the saved Answer it instruction
RECENT_MAX = 20  # sites whose last instruction is kept


def recent_instructions(value):
    """The answer settings' recent map, {site key: last instruction}, as it may be kept: text keys
    and values only, the newest RECENT_MAX (the last ones in the map).

    >>> recent_instructions({"chrome|canvas": "Answer it", "x": 5, 7: "y", "": "z"})
    {'chrome|canvas': 'Answer it'}
    >>> full = recent_instructions({f"site{i}": f"do {i}" for i in range(25)})
    >>> len(full), next(iter(full)), list(full)[-1]
    (20, 'site5', 'site24')
    >>> recent_instructions("junk"), recent_instructions(None)
    ({}, {})
    """
    if not isinstance(value, dict):
        return {}
    kept = [(k, v) for k, v in value.items() if isinstance(k, str) and k and isinstance(v, str)]
    return dict(kept[-RECENT_MAX:])


def remember_instruction(recent, key, instruction):
    """recent with key's instruction set and moved to the newest end, cut to RECENT_MAX.

    >>> remember_instruction({"a": "1", "b": "2"}, "a", "3")
    {'b': '2', 'a': '3'}
    >>> len(remember_instruction({f"s{i}": "x" for i in range(20)}, "new", "y")), "s0" in remember_instruction({f"s{i}": "x" for i in range(20)}, "new", "y")
    (20, False)
    """
    out = {k: v for k, v in recent_instructions(recent).items() if k != key}
    out[key] = instruction
    return recent_instructions(out)


def _box_list(value):
    """
    >>> _box_list([1, 2.0, "3", 4]), _box_list([1, 2, 3]), _box_list("junk"), _box_list(None)
    ([1, 2, 3, 4], None, None, None)
    """
    try:
        box = [int(v) for v in value]
    except (TypeError, ValueError):
        return None
    return box if len(box) == 4 else None


def _spot_dict(value):
    """
    >>> _spot_dict([5, 6]), _spot_dict({"x": 5, "y": 6}), _spot_dict([5]), _spot_dict(None)
    ({'x': 5, 'y': 6}, {'x': 5, 'y': 6}, None, None)
    """
    if isinstance(value, dict):
        value = (value.get("x"), value.get("y"))
    try:
        x, y = (int(v) for v in value)
    except (TypeError, ValueError):
        return None
    return {"x": x, "y": y}


def migrate_v1(old):
    """Current settings from the old v1 dict: carries box, spot, target, enter (as the paste kind)
    and delay (as its wait), and nothing else. tray_promoted stays behind on purpose: this app's
    tray icon is a new entry in Windows' list, so it has to be shown once on its own.

    >>> v1 = {"box": [10, 20, 330, 260], "spot": [500, 600], "enter": False, "delay": 2.5,
    ...       "target": {"exe": "notepad.exe", "cls": "Notepad", "title": "x"}, "tray_promoted": True,
    ...       "something": 1}
    >>> new = migrate_v1(v1)
    >>> new["version"], new["box"], new["spot"], new["paste"]["kind"], new["paste"]["wait"], new["tray_promoted"]
    (3, [10, 20, 330, 260], {'x': 500, 'y': 600}, 'plain', 2.5, False)
    >>> new["target"]
    {'exe': 'notepad.exe', 'cls': 'Notepad', 'title': 'x', 'rect': None}
    >>> "something" in new, "enter" in new, new["hotkeys"] == DEFAULT_HOTKEYS
    (False, False, True)
    >>> junk = migrate_v1({"box": "junk", "spot": [1], "target": "junk", "delay": "slow"})
    >>> junk["box"], junk["spot"], junk["target"], junk["paste"]["wait"]
    (None, None, None, 1.0)
    >>> migrate_v1({}) == default_settings()
    True
    """
    new = default_settings()
    if "box" in old:
        new["box"] = _box_list(old["box"])
    if "spot" in old:
        new["spot"] = _spot_dict(old["spot"])
    target = old.get("target")
    if isinstance(target, dict):
        new["target"] = {"exe": target.get("exe", ""), "cls": target.get("cls", ""),
                         "title": target.get("title", ""), "rect": _box_list(target.get("rect"))}
    new["paste"] = paste_settings(None, old.get("enter", True), old.get("delay", 1.0))
    if any(_picks(new)):
        new["guide"] = "done"
    return new


V2_ONLY_KEYS = ("version", "message", "hotkeys", "history", "watch", "updates", "autostart", "paste", "files")


def _flag(value, default):
    """
    >>> _flag(True, False), _flag(0, True), _flag("yes", False), _flag(None, True)
    (True, False, False, True)
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return bool(value)
    return default


def _number_or_none(value):
    """
    >>> _number_or_none(3), _number_or_none(2.5), _number_or_none("3"), _number_or_none(True)
    (3, 2.5, None, None)
    """
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _target(value):
    """A saved paste-spot window, or None when it isn't one.

    >>> _target({"exe": "a.exe", "cls": "X", "title": None, "rect": [1, 2, 3, 4], "id": 7, "junk": 1})
    {'exe': 'a.exe', 'cls': 'X', 'title': '', 'rect': [1, 2, 3, 4], 'id': 7}
    >>> _target("junk"), _target({"exe": 1, "cls": "X"}), _target({"exe": "a.exe"})
    (None, None, None)
    """
    if not isinstance(value, dict) or not isinstance(value.get("exe"), str) or not isinstance(value.get("cls"), str):
        return None
    saved_id = value.get("id")
    return {"exe": value["exe"], "cls": value["cls"],
            "title": value["title"] if isinstance(value.get("title"), str) else "",
            "rect": _box_list(value.get("rect")),
            "id": saved_id if isinstance(saved_id, int) and not isinstance(saved_id, bool) else None}


def _source(value):
    """What it copies: {"kind": "area"} (the box), {"kind": "window", "window": a target_record}
    or {"kind": "screen", "screen": {"rect": [left, top, right, bottom]}}. Anything else is the
    area, so a settings file from before windows and screens could be picked copies its box.

    >>> _source({"kind": "window", "window": {"exe": "a.exe", "cls": "X", "title": "t", "rect": [0, 0, 9, 9], "id": 4}})
    {'kind': 'window', 'window': {'exe': 'a.exe', 'cls': 'X', 'title': 't', 'rect': [0, 0, 9, 9], 'id': 4}}
    >>> _source({"kind": "screen", "screen": {"rect": [0, 0, 2560, 1440]}})
    {'kind': 'screen', 'screen': {'rect': [0, 0, 2560, 1440]}}
    >>> _source(None), _source({"kind": "window", "window": "junk"}), _source({"kind": "screen"})
    ({'kind': 'area'}, {'kind': 'area'}, {'kind': 'area'})
    """
    if isinstance(value, dict):
        window = _target(value.get("window")) if value.get("kind") == "window" else None
        if window:
            return {"kind": "window", "window": window}
        screen = value.get("screen") if value.get("kind") == "screen" else None
        rect = _box_list(screen.get("rect")) if isinstance(screen, dict) else None
        if rect:
            return {"kind": "screen", "screen": {"rect": rect}}
    return {"kind": "area"}


def normalize(raw):
    """Current settings with every key present and of the right type; a value of the wrong type
    gets its default. A dict with none of the keys only v2 and later have is a v1 file and is
    migrated. A v2 file's enter and delay become the paste kind and its wait. Unknown keys and
    partly filled nested maps survive.

    >>> s = normalize({"version": 2, "hotkeys": {"pick": "ctrl+shift+q", "again": 5}, "watch": "junk", "future": [1]})
    >>> s["hotkeys"]["pick"], s["hotkeys"]["again"], s["watch"]["interval"], s["future"]
    ('ctrl+shift+q', 'ctrl+alt+c', 5.0, [1])
    >>> s = normalize({"version": 2, "box": "junk", "spot": [5, 6], "target": [1], "enter": "no", "delay": "x",
    ...                "message": 7, "history": {"on": 1, "keep": "x"}, "updates": {"last": "x", "latest": 3, "installing": 2}})
    >>> s["box"], s["spot"], s["target"], s["paste"]["kind"], s["paste"]["wait"], s["message"], s["history"]
    (None, {'x': 5, 'y': 6}, None, 'send', 1.0, '', {'on': True, 'keep': 50})
    >>> v2 = normalize({"version": 2, "enter": False, "delay": 2.5})
    >>> v2["version"], v2["paste"]["kind"], v2["paste"]["wait"], "enter" in v2, "delay" in v2
    (3, 'plain', 2.5, False, False)
    >>> normalize({"version": 3, "paste": {"kind": "under", "enter": 1}, "enter": False})["paste"]["kind"]
    'under'
    >>> s["updates"]
    {'check': True, 'last': None, 'latest': None, 'installing': None}
    >>> normalize({"box": [1, 2, 3, 4], "spot": [5, 6]})["spot"]
    {'x': 5, 'y': 6}
    >>> normalize({"box": [1, 2, 3, 4], "hotkeys": {"pick": "ctrl+shift+q"}})["hotkeys"]["pick"]  # no version, but v2
    'ctrl+shift+q'
    >>> normalize("junk") == default_settings() == normalize({})
    True
    >>> normalize({"files": {"folder": 42, "format": "raw", "watch": "no"}})["files"]
    {'folder': '', 'format': 'PNG', 'watch': False}
    >>> normalize({"hotkeys": {"again": "Alt+Ctrl+S"}})["hotkeys"]["save"]
    ''
    >>> [normalize({"version": 3, "answer": a})["answer"]["submit"] for a in ({"submit": True}, {"submit": "yes"}, "junk")]
    [True, False, False]
    >>> a = normalize({"version": 3, "answer": {"backend": "codex", "about": "I teach.", "recent": {"chrome|x": "Do it"}}})["answer"]
    >>> a["backend"], a["about"], a["recent"], a["instruction"], a["prompt"]
    ('codex', 'I teach.', {'chrome|x': 'Do it'}, '', False)
    >>> a = normalize({"version": 3, "answer": {"instruction": "  Pick the shortest  ", "prompt": True}})["answer"]
    >>> a["instruction"], a["prompt"]
    ('Pick the shortest', True)
    >>> a = normalize({"version": 3, "answer": {"backend": "grok", "about": "x" * 1500, "recent": [1]}})["answer"]
    >>> a["backend"], len(a["about"]), a["recent"]
    ('auto', 1000, {})
    >>> normalize({"version": 3, "answer": {"about": 5}})["answer"]["about"]
    ''
    >>> chatgpt = {"exe": "chrome.exe", "cls": "Chrome_WidgetWin_1", "title": "ChatGPT - Google Chrome"}
    >>> [normalize({"version": 3, "target": chatgpt, "answer": a})["answer"]["backend"]
    ...  for a in ({"submit": False}, {"backend": "auto"}, {"backend": "grok"})]
    ['chat', 'auto', 'auto']
    >>> normalize({"version": 3, "target": dict(chatgpt, title="Notepad"), "answer": {}})["answer"]["backend"]
    'auto'
    >>> [normalize(dict(s, version=3))["guide"]  # someone who already uses it isn't shown the first steps
    ...  for s in ({}, {"box": [1, 2, 3, 4]}, {"box": [1, 2, 3, 4], "guide": "new"}, {"guide": 5})]
    ['new', 'done', 'new', 'new']
    """
    if not isinstance(raw, dict):
        return default_settings()
    if not any(key in raw for key in V2_ONLY_KEYS):
        return migrate_v1(raw)
    out = default_settings()
    for key, value in raw.items():
        if key in NESTED:
            if isinstance(value, dict):
                out[key] = {**out[key], **value}
        else:
            out[key] = value
    out["version"] = SETTINGS_VERSION
    out["box"] = _box_list(out["box"])
    out["source"] = _source(out["source"])
    out["spot"] = _spot_dict(out["spot"])
    out["target"] = _target(out["target"])
    enter, delay = out.pop("enter", True), out.pop("delay", 1.0)  # a v2 file's, kept in paste from v3 on
    out["paste"] = paste_settings(raw.get("paste"), enter, delay)
    out["message"] = out["message"] if isinstance(out["message"], str) else ""
    out["hotkeys"] = {action: combo if isinstance(combo, str) else DEFAULT_HOTKEYS.get(action, "")
                      for action, combo in out["hotkeys"].items()}
    # An older install may already have assigned the new default to another action.
    saved_keys = raw.get("hotkeys")
    if (isinstance(saved_keys, dict) and "save" not in saved_keys
            and hotkey_clash(out["hotkeys"], "save", DEFAULT_HOTKEYS["save"])):
        out["hotkeys"]["save"] = ""
    files = out["files"]
    folder = files["folder"]
    if not isinstance(folder, str) or "\0" in folder or not Path(folder).is_absolute():
        files["folder"] = ""
    if files["format"] not in ("PNG", "JPEG"):
        files["format"] = "PNG"
    files["watch"] = _flag(files["watch"], False)
    on, keep = history_options(out)
    out["history"] = dict(out["history"], on=on, keep=keep)
    interval, cooldown, threshold, max_sends = watch_numbers(out["watch"])
    out["watch"] = dict(out["watch"], interval=interval, cooldown=cooldown, threshold=threshold, max_sends=max_sends)
    updates = out["updates"]
    out["updates"] = dict(updates, check=_flag(updates.get("check"), True), last=_number_or_none(updates.get("last")),
                          latest=updates["latest"] if isinstance(updates.get("latest"), str) else None,
                          installing=updates["installing"] if isinstance(updates.get("installing"), str) else None)
    out["autostart"] = _flag(out["autostart"], False)
    out["tray_promoted"] = _flag(out["tray_promoted"], False)
    answer = out["answer"]
    about = answer.get("about")
    instr = answer.get("instruction")
    saved = raw.get("answer") if isinstance(raw.get("answer"), dict) else {}  # the file's, before defaults
    backend = saved.get("backend")
    if backend not in ANSWER_BACKENDS:  # a file from before the CLIs: a chat already set up stays the chat
        backend = "chat" if "backend" not in saved and out["target"] and is_ai_chat(out["target"]) else "auto"
    type_like = answer.get("type_like")
    recheck = answer.get("recheck")
    out["answer"] = dict(answer, submit=_flag(answer.get("submit"), False), backend=backend,
                         about=about[:ABOUT_MAX] if isinstance(about, str) else "",
                         instruction=instr.strip()[:INSTRUCTION_MAX] if isinstance(instr, str) else "",
                         prompt=_flag(answer.get("prompt"), False),
                         recent=recent_instructions(answer.get("recent")),
                         type_like=type_like if type_like in TYPE_LIKE else "fast",
                         recheck=recheck if recheck in RECHECK else "area")
    if raw.get("guide") not in GUIDE:  # a file from before the first steps
        out["guide"] = "done" if any(_picks(out)) else "new"
    return out


BROKEN_SUFFIX = ".broken"


def load_settings(path, on_broken=None):
    """Read the settings from path; a missing file gives the defaults. A file that isn't settings
    (cut short, not JSON, not a JSON object) is renamed to settings.json.broken, replacing an older
    one, before anything can save over it, and on_broken(why) is called; then the defaults. A file
    that can't be read right now (another program has it open) raises OSError, so nothing saves
    defaults over good settings.

    >>> import tempfile
    >>> folder = Path(tempfile.mkdtemp())
    >>> load_settings(folder / "missing.json") == default_settings()
    True
    >>> _ = (folder / "settings.json").write_text('{"version": 2, "delay": 3')
    >>> said = []
    >>> load_settings(folder / "settings.json", said.append) == default_settings()
    True
    >>> (folder / "settings.json").exists(), (folder / "settings.json.broken").read_text(), said
    (False, '{"version": 2, "delay": 3', ['settings.json was not readable settings, so it was kept as settings.json.broken and the defaults are used'])
    """
    path = Path(path)
    text = None
    for attempt in range(5):
        try:
            text = path.read_text(encoding="utf-8")
            break
        except FileNotFoundError:
            return default_settings()
        except OSError:
            if attempt == 4:
                raise
            time.sleep(0.02)
    try:
        raw = json.loads(text)
        if not isinstance(raw, dict):
            raise ValueError("not a JSON object")
    except ValueError:
        broken = path.with_name(path.name + BROKEN_SUFFIX)
        _replace(path, broken)
        if on_broken is not None:
            on_broken(f"{path.name} was not readable settings, so it was kept as {broken.name} and the defaults are used")
        return default_settings()
    return normalize(raw)


def _replace(source, dest, tries=10):
    """os.replace, retried for a moment: on Windows it fails while another program (a virus
    scanner, a backup) has dest open."""
    for attempt in range(tries):
        try:
            os.replace(source, dest)
            return
        except PermissionError:
            if attempt == tries - 1:
                raise
            time.sleep(0.05)


def save_settings(path, settings):
    """Write the settings to path, making its folder if needed. The file is written whole or not at
    all: a temporary file in the same folder is written, flushed to the disk and then renamed over
    the old one. Temporary files left by a write that was cut short are removed.

    >>> import tempfile
    >>> path = Path(tempfile.mkdtemp()) / "deeper" / "settings.json"
    >>> _ = path.parent.mkdir(); _ = (path.parent / "settings.json.x1y2.tmp").write_text('{"vers')
    >>> save_settings(path, {"version": 2, "mine": "kept"})
    >>> saved = json.loads(path.read_text())
    >>> saved["mine"], saved["version"], saved["hotkeys"]["paste"], sorted(p.name for p in path.parent.iterdir())
    ('kept', 3, 'ctrl+alt+v', ['settings.json'])
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(normalize(settings), indent=1)
    handle, temp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        _replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise
    for left in path.parent.glob(path.name + ".*.tmp"):  # one writer per data folder: these are dead
        left.unlink(missing_ok=True)


def update_settings(path, on_broken=None, **changes):
    """Load, change the given keys, save; unknown keys already in the file are kept. Returns the
    saved settings. Raises OSError, and saves nothing, when the file can't be read just now.

    >>> import tempfile
    >>> path = Path(tempfile.mkdtemp()) / "settings.json"
    >>> _ = path.write_text(json.dumps({"version": 2, "mine": "kept", "hotkeys": {"pick": "ctrl+shift+q"}}))
    >>> _ = update_settings(path, message="hi", spot={"x": 1, "y": 2})
    >>> saved = json.loads(path.read_text())
    >>> saved["mine"], saved["message"], saved["spot"], saved["hotkeys"]["pick"], saved["hotkeys"]["watch"]
    ('kept', 'hi', {'x': 1, 'y': 2}, 'ctrl+shift+q', 'ctrl+alt+w')
    """
    settings = load_settings(path, on_broken=on_broken)
    settings.update(changes)
    save_settings(path, settings)
    return normalize(settings)


def import_settings(src, dest):
    """Carry the picks from a v1 settings.json at src into the v2 file at dest. Settings
    already at dest that v1 never had (hotkeys and the rest) are kept, and tray_promoted is
    never carried. Returns (keys carried, keys left out). Raises OSError when src can't be
    read, ValueError when it is not settings.

    >>> import tempfile
    >>> folder = Path(tempfile.mkdtemp())
    >>> old = folder / "old.json"
    >>> _ = old.write_text(json.dumps({"box": [1, 2, 30, 40], "spot": [5, 6], "enter": False,
    ...                                "tray_promoted": True, "junk": 1}))
    >>> dest = folder / "new" / "settings.json"
    >>> save_settings(dest, {"version": 2, "hotkeys": {"pick": "ctrl+shift+q"},
    ...                      "source": {"kind": "screen", "screen": {"rect": [0, 0, 1920, 1080]}}})
    >>> import_settings(old, dest)
    (['box', 'spot', 'enter'], ['tray_promoted'])
    >>> s = load_settings(dest)
    >>> s["box"], s["spot"], s["paste"]["kind"], s["hotkeys"]["pick"], s["tray_promoted"], "junk" in s
    ([1, 2, 30, 40], {'x': 5, 'y': 6}, 'plain', 'ctrl+shift+q', False, False)
    >>> s["source"], s["guide"]  # the box it brought is what it copies, and no first steps for an old hand
    ({'kind': 'area'}, 'done')
    >>> _ = old.write_text("[1, 2]")
    >>> import_settings(old, dest)
    Traceback (most recent call last):
    ...
    ValueError: that file does not hold settings
    """
    raw = json.loads(Path(src).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("that file does not hold settings")
    picked = normalize(raw)
    carried = [key for key in IMPORT_KEYS if key in raw]
    left_out = [key for key in ("tray_promoted",) if key in raw]
    settings = load_settings(dest)
    settings.update({key: picked[key] for key in carried if key in ("box", "spot", "target")})
    if "enter" in carried:
        settings["paste"]["kind"] = picked["paste"]["kind"]
    if "delay" in carried:
        settings["paste"]["wait"] = picked["paste"]["wait"]
    if "box" in carried:
        settings["source"] = {"kind": "area"}
    if picked["guide"] == "done":
        settings["guide"] = "done"
    save_settings(dest, settings)
    return carried, left_out


def clamp_delay(value, fallback=1.0):
    """Seconds to wait before Enter, kept between 0 and 60.

    >>> clamp_delay("2.5"), clamp_delay(-3), clamp_delay(99), clamp_delay("slow"), clamp_delay(None, 0.4)
    (2.5, 0.0, 60.0, 1.0, 0.4)
    """
    try:
        return max(0.0, min(60.0, float(value)))
    except (TypeError, ValueError):
        return fallback


def fill_message(template, now):
    """The message to send with a paste, with {time} and {date} filled in from now. Any other
    braces stay as typed.

    >>> from datetime import datetime
    >>> fill_message("Shot at {time} on {date}", datetime(2026, 12, 5, 14, 3))
    'Shot at 14:03 on 2026-12-05'
    >>> fill_message("{other} stays {time}", datetime(2026, 12, 5, 9, 7)), fill_message("", datetime(2026, 12, 5))
    ('{other} stays 09:07', '')
    """
    return template.replace("{time}", now.strftime("%H:%M")).replace("{date}", now.strftime("%Y-%m-%d"))


# ---- what a paste does ----

PASTE_KINDS = ("send", "under", "plain")  # Send it, Add it under the last one, Just put it in
PASTE_WHAT = ("picture", "words", "both")
MESSAGE_PLACES = ("auto", "after", "under", "above")
MAX_EXTRA_KEYS = 4
MIN_MAX_WIDTH = 100  # pixels: the narrowest "make pictures at most N pixels wide" takes
LINE_BREAK = "shift+enter"  # a new line inside a paste: never sends in a chat


def default_paste():
    """What a paste does when nothing's been changed: Send it, the picture, Enter after a second.

    >>> default_paste()
    {'kind': 'send', 'wait': 1.0, 'send_key': 'enter', 'before': [], 'after': [], 'keep_cursor': False, 'what': 'picture', 'message_at': 'auto', 'go_back': False, 'max_width': None}
    """
    return {"kind": "send", "wait": 1.0, "send_key": "enter", "before": [], "after": [], "keep_cursor": False,
            "what": "picture", "message_at": "auto", "go_back": False, "max_width": None}


def might_send(combo):
    """True for a key press that can send a chat message: Enter with anything but Shift alone.
    Shift+Enter starts a new line instead.

    >>> [might_send(k) for k in ("enter", "ctrl+enter", "cmd+enter", "shift+enter", "ctrl+end")]
    [True, True, True, False, False]
    """
    mods, key = parse_keys(combo)
    return key == "enter" and mods != ("shift",)


def keys_problem(combo, before=False):
    """Why combo can't be one of a paste's extra key presses, in plain words, or None when it can.
    Before the paste nothing that can send is allowed: on a chat box it would send whatever's
    already typed there.

    >>> keys_problem("ctrl+m", before=True), keys_problem("enter"), keys_problem("shift+enter", before=True)
    (None, None, None)
    >>> keys_problem("enter", before=True)
    "Enter can't go before the paste: in a chat box it would send whatever's already typed there."
    >>> keys_problem("ctrl+a+b")
    "'ctrl+a+b' has more than one key"
    """
    try:
        parse_keys(combo)
        if before and might_send(combo):
            return (f"{display_hotkey(combo)} can't go before the paste: in a chat box it would send "
                    "whatever's already typed there.")
    except ValueError as problem:
        return str(problem)
    return None


def _keys_list(value, before=False):
    """Up to MAX_EXTRA_KEYS key presses as canonical strings; anything keys_problem refuses is
    left out.

    >>> _keys_list(["Ctrl+M", "junk+", 5, "enter", "tab"], before=True), _keys_list("tab")
    (['ctrl+m', 'tab'], [])
    >>> _keys_list(["a", "b", "c", "d", "e"])
    ['a', 'b', 'c', 'd']
    """
    if not isinstance(value, list):
        return []
    keys = [format_hotkey(parse_keys(k)) for k in value
            if isinstance(k, str) and keys_problem(k, before=before) is None]
    return keys[:MAX_EXTRA_KEYS]


def paste_settings(value, enter=True, delay=1.0):
    """The paste settings with every key present and valid; a bad value gets its default. enter
    and delay are a v2 file's, used when it has no paste settings yet: Enter on is Send it, off
    is Just put it in.

    >>> p = paste_settings({"kind": "under", "wait": "3", "send_key": "Ctrl+Enter", "before": ["enter", "ctrl+m"],
    ...                     "keep_cursor": 1, "what": "both", "message_at": "above", "max_width": 640})
    >>> p["kind"], p["wait"], p["send_key"], p["before"], p["keep_cursor"], p["what"], p["message_at"], p["max_width"]
    ('under', 3.0, 'ctrl+enter', ['ctrl+m'], True, 'both', 'above', 640)
    >>> p = paste_settings({"kind": "x", "send_key": "nonsense", "what": 1, "max_width": 20, "go_back": "yes"})
    >>> p == default_paste()
    True
    >>> paste_settings(None, enter=False, delay=7)["kind"], paste_settings(None, enter=0, delay="x")["wait"]
    ('plain', 1.0)
    """
    legacy = dict(default_paste(), kind="send" if _flag(enter, True) else "plain", wait=clamp_delay(delay))
    raw = value if isinstance(value, dict) else {}
    out = dict(legacy, **{k: v for k, v in raw.items() if k not in legacy})  # unknown keys survive
    out["kind"] = raw.get("kind") if raw.get("kind") in PASTE_KINDS else legacy["kind"]
    out["wait"] = clamp_delay(raw.get("wait"), legacy["wait"])
    try:
        out["send_key"] = format_hotkey(parse_keys(raw.get("send_key")))
    except ValueError:
        out["send_key"] = "enter"
    out["before"] = _keys_list(raw.get("before"), before=True)
    out["after"] = _keys_list(raw.get("after"))
    out["keep_cursor"] = _flag(raw.get("keep_cursor"), False)
    out["what"] = raw.get("what") if raw.get("what") in PASTE_WHAT else "picture"
    out["message_at"] = raw.get("message_at") if raw.get("message_at") in MESSAGE_PLACES else "auto"
    out["go_back"] = _flag(raw.get("go_back"), False)
    width = raw.get("max_width")
    out["max_width"] = (width if isinstance(width, int) and not isinstance(width, bool) and width >= MIN_MAX_WIDTH
                        else None)
    return out


def paste_options(settings):
    """A settings dict's paste settings, valid.

    >>> paste_options(default_settings()) == default_paste()
    True
    >>> paste_options({"enter": 0, "delay": "7"})["kind"], paste_options({"paste": {"kind": "under"}})["kind"]
    ('plain', 'under')
    """
    return paste_settings(settings.get("paste"), settings.get("enter", True), settings.get("delay", 1.0))


def paste_steps(paste, message=False, end_key="ctrl+end"):
    """The order one paste goes in, as (step, value) pairs, for paste settings and whether there's
    a message:

    click     the paste spot (not with keep_cursor)
    keys      a key press (value): the extra keys, the end-of-document key, a line break
    picture   the picture
    words     the words in it
    message   the message
    wait      value seconds
    send      the send key (value), which sends: Send it, last
    line      Enter that starts a new line for the next paste: Add it under the last one, last

    Nothing that can send comes before the picture or the words.

    >>> paste_steps(default_paste())
    [('click', None), ('picture', None), ('wait', 1.0), ('send', 'enter')]
    >>> paste_steps(default_paste(), message=True)
    [('click', None), ('picture', None), ('message', None), ('wait', 1.0), ('send', 'enter')]
    >>> paste_steps(dict(default_paste(), kind="under"), message=True)
    [('click', None), ('keys', 'ctrl+end'), ('picture', None), ('keys', 'shift+enter'), ('message', None), ('line', 'enter')]
    >>> paste_steps(dict(default_paste(), kind="under", what="words"), end_key="cmd+down")
    [('click', None), ('keys', 'cmd+down'), ('words', None), ('line', 'enter')]
    >>> paste_steps(dict(default_paste(), kind="plain", keep_cursor=True, what="both", message_at="above",
    ...                  before=["ctrl+m"], after=["tab"]), message=True)
    [('keys', 'ctrl+m'), ('message', None), ('keys', 'shift+enter'), ('picture', None), ('keys', 'shift+enter'), ('words', None), ('keys', 'tab')]
    >>> paste_steps(dict(default_paste(), send_key="ctrl+enter", wait=0.0, message_at="under"), message=True)
    [('click', None), ('picture', None), ('keys', 'shift+enter'), ('message', None), ('wait', 0.0), ('send', 'ctrl+enter')]
    """
    kind, what = paste["kind"], paste["what"]
    at = paste["message_at"]
    if at == "auto":
        at = "under" if kind == "under" else "after"
    steps = [] if paste["keep_cursor"] else [("click", None)]
    steps += [("keys", combo) for combo in paste["before"]]
    if kind == "under":
        steps.append(("keys", end_key))
    if message and at == "above":
        steps += [("message", None), ("keys", LINE_BREAK)]
    if what in ("picture", "both"):
        steps.append(("picture", None))
    if what in ("words", "both"):
        steps += ([("keys", LINE_BREAK)] if what == "both" else []) + [("words", None)]
    if message and at == "after":
        steps.append(("message", None))
    elif message and at == "under":
        steps += [("keys", LINE_BREAK), ("message", None)]
    steps += [("keys", combo) for combo in paste["after"]]
    if kind == "send":
        steps += [("wait", paste["wait"]), ("send", paste["send_key"])]
    elif kind == "under":
        steps.append(("line", "enter"))
    return steps


_BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "arc.exe", "com.google.chrome",
             "com.apple.safari", "org.mozilla.firefox", "com.microsoft.edgemac", "com.brave.browser",
             "company.thebrowser.browser", "com.operasoftware.opera"}
_DOCUMENT_APPS = {"winword.exe", "onenote.exe", "com.microsoft.word", "com.microsoft.onenote.mac", "com.apple.notes",
                  "com.apple.textedit", "com.apple.iwork.pages"}
_CHAT_APPS = {"slack.exe", "ms-teams.exe", "teams.exe", "discord.exe", "whatsapp.exe", "telegram.exe", "signal.exe",
              "chatgpt.exe", "claude.exe", "com.tinyspeck.slackmacgap", "com.microsoft.teams2", "com.microsoft.teams",
              "com.hnc.discord", "com.apple.mobilesms", "net.whatsapp.whatsapp", "ru.keepcoder.telegram",
              "org.whispersystems.signal-desktop", "com.openai.chat", "com.anthropic.claudefordesktop"}
_DOCUMENT_PAGES = ("Google Docs",)
_CHAT_PAGES = ("Slack", "Microsoft Teams", "Discord", "ChatGPT", "Claude", "WhatsApp", "Messenger", "Telegram")


def _site(title):
    """The site a browser tab's title names in a part of its own ("Plan - Google Docs - Google
    Chrome" names Google Docs), the last such part first; None when no part is a site's name. A
    site named inside a page's own words ("Google Docs API question") doesn't count.

    >>> _site("Plan - Google Docs - Google Chrome"), _site("Google Docs API question - Claude - Google Chrome")
    ('Google Docs', 'Claude')
    >>> _site("(3) WhatsApp - Microsoft\\u200b Edge"), _site("Telegram Web"), _site("how to share Google Docs - Google Search")
    ('WhatsApp', 'Telegram', None)
    """
    parts = [title]
    for separator in _TITLE_SEPARATORS:
        parts = [piece for part in parts for piece in part.split(separator)]
    for part in reversed(parts):
        name = re.sub(r"^\(\d+\)\s*|\s+Web$", "", part.replace("​", "").strip()).lower()
        for site in _DOCUMENT_PAGES + _CHAT_PAGES:
            if name == site.lower():
                return site
    return None


def guess_paste_kind(target):
    """What a paste spot's window looks like it wants, from its app (exe on Windows, bundle id on a
    Mac) and, in a browser, the site its title names: "under" for a document, "send" for a chat,
    None when it can't tell. Outlook isn't guessed: a reply's title looks like a read message's,
    and the end of a reply is under the quoted thread.

    >>> guess_paste_kind({"exe": "WINWORD.EXE", "cls": "OpusApp", "title": "Status log - Word"})
    'under'
    >>> guess_paste_kind({"exe": "Notes", "cls": "com.apple.Notes", "title": "Notes"})
    'under'
    >>> guess_paste_kind({"exe": "OUTLOOK.EXE", "cls": "rctrl_renwnd32", "title": "RE: Hello - Message (HTML) "}) is None
    True
    >>> guess_paste_kind({"exe": "chrome.exe", "cls": "Chrome_WidgetWin_1", "title": "Plan - Google Docs - Google Chrome"})
    'under'
    >>> guess_paste_kind({"exe": "chrome.exe", "cls": "Chrome_WidgetWin_1", "title": "general (Channel) - Team - Slack - Google Chrome"})
    'send'
    >>> guess_paste_kind({"exe": "chrome.exe", "cls": "Chrome_WidgetWin_1", "title": "Google Docs API question - Claude - Google Chrome"})
    'send'
    >>> guess_paste_kind({"exe": "ms-teams.exe", "cls": "TeamsWebView", "title": "Chat | Microsoft Teams"})
    'send'
    >>> guess_paste_kind({"exe": "notepad.exe", "cls": "Notepad", "title": "x"}) is None, guess_paste_kind(None) is None
    (True, True)
    """
    if not isinstance(target, dict):
        return None
    app = {str(target.get("exe") or "").lower(), str(target.get("cls") or "").lower()}
    if app & _BROWSERS:
        site = _site(str(target.get("title") or ""))
        return "under" if site in _DOCUMENT_PAGES else "send" if site in _CHAT_PAGES else None
    if app & _DOCUMENT_APPS:
        return "under"
    if app & _CHAT_APPS:
        return "send"
    return None


_AI_CHAT_APPS = {"chatgpt.exe", "claude.exe", "com.openai.chat", "com.anthropic.claudefordesktop"}
_AI_CHAT_PAGES = ("ChatGPT", "Claude")


def is_ai_chat(target):
    """True when a paste spot's window is an AI chat SnipJack knows (ChatGPT or Claude, the app or
    the site): Answer it sends a question there without asking. Anywhere else (a chat with people,
    a document) it asks first, since it presses Enter.

    >>> is_ai_chat({"exe": "chrome.exe", "cls": "Chrome_WidgetWin_1", "title": "Survey help - ChatGPT - Google Chrome"})
    True
    >>> is_ai_chat({"exe": "Claude.exe", "cls": "x", "title": "Claude"}), is_ai_chat({"exe": "slack.exe", "title": "general"})
    (True, False)
    >>> is_ai_chat({"exe": "chrome.exe", "title": "general - Slack - Google Chrome"}), is_ai_chat(None)
    (False, False)
    """
    if not isinstance(target, dict):
        return False
    app = {str(target.get("exe") or "").lower(), str(target.get("cls") or "").lower()}
    if app & _BROWSERS:
        return _site(str(target.get("title") or "")) in _AI_CHAT_PAGES
    return bool(app & _AI_CHAT_APPS)


def kind_for_new_spot(before, after):
    """The paste choice picking a new paste spot sets, or None to keep the one there is: the new
    spot's guess, unless the old spot's app guessed the same, so a choice made on purpose for a
    chat (Just put it in) survives picking the spot again in that chat.

    >>> word = {"exe": "WINWORD.EXE", "title": "Log - Word"}
    >>> slack = {"exe": "slack.exe", "title": "general - Slack"}
    >>> kind_for_new_spot(None, word), kind_for_new_spot(slack, word), kind_for_new_spot(word, word)
    ('under', 'under', None)
    >>> kind_for_new_spot(slack, {"exe": "slack.exe", "title": "random - Slack"}), kind_for_new_spot(word, {"exe": "notepad.exe"})
    (None, None)
    """
    guess = guess_paste_kind(after)
    return None if guess is None or guess == guess_paste_kind(before) else guess


_MAC_END_KEYS = {"com.microsoft.word": "cmd+end"}  # Command+Down only moves a paragraph in Word


def end_key(target, mac):
    """The key that goes to the end of a document in the paste spot's app: Ctrl+End on Windows;
    Command+Down on a Mac (the text box's own key, and Google Docs'), except Word's Command+End.
    Measured with tests/debugging/paste_kinds_probe.py and packaging/mac/probes.py.

    >>> end_key({"exe": "WINWORD.EXE", "cls": "OpusApp"}, mac=False), end_key({"cls": "com.apple.Notes"}, mac=True)
    ('ctrl+end', 'cmd+down')
    >>> end_key({"cls": "com.microsoft.Word"}, mac=True), end_key(None, mac=True)
    ('cmd+end', 'cmd+down')
    """
    if not mac:
        return "ctrl+end"
    return _MAC_END_KEYS.get(str((target or {}).get("cls") or "").lower(), "cmd+down")


def paste_also(paste, mac=None):
    """The line under the paste choice that says which Advanced settings change what a paste does,
    in plain words, or "" when none do.

    >>> paste_also(default_paste())
    ''
    >>> paste_also(dict(default_paste(), what="words", keep_cursor=True))
    'Also: pastes the words instead of the picture, and pastes where the cursor is (Settings tab, Advanced).'
    >>> paste_also(dict(default_paste(), send_key="ctrl+enter", wait=3.0, before=["ctrl+m"], max_width=640))
    'Also: presses Ctrl+M first, waits 3 seconds, sends with Ctrl+Enter, and makes pictures at most 640 pixels wide (Settings tab, Advanced).'
    >>> paste_also(dict(default_paste(), kind="plain", send_key="ctrl+enter", wait=3.0))
    ''
    >>> paste_also(dict(default_paste(), kind="under", keep_cursor=True))
    "Also: doesn't click the paste spot first (Settings tab, Advanced)."
    """
    keys = lambda combos: join_words([display_hotkey(c, mac) for c in combos])  # noqa: E731
    parts = []
    if paste["before"]:
        parts.append(f"presses {keys(paste['before'])} first")
    if paste["what"] != "picture":
        parts.append("pastes the words instead of the picture" if paste["what"] == "words"
                     else "pastes the picture and its words")
    if paste["message_at"] != "auto":
        parts.append({"after": "puts the message right after the picture", "under": "puts the message under it",
                      "above": "puts the message above it"}[paste["message_at"]])
    if paste["after"]:
        parts.append(f"then presses {keys(paste['after'])}")
    if paste["kind"] == "send" and paste["wait"] != 1.0:
        parts.append(f"waits {paste['wait']:g} second{'' if paste['wait'] == 1 else 's'}")
    if paste["kind"] == "send" and paste["send_key"] != "enter":
        parts.append(f"sends with {display_hotkey(paste['send_key'], mac)}")
    if paste["keep_cursor"]:
        parts.append("doesn't click the paste spot first" if paste["kind"] == "under" else "pastes where the cursor is")
    if paste["go_back"]:
        parts.append("goes back to the window you were in")
    if paste["max_width"]:
        parts.append(f"makes pictures at most {paste['max_width']} pixels wide")
    if not parts:
        return ""
    return f"Also: {', '.join(parts[:-1]) + ', and ' + parts[-1] if len(parts) > 1 else parts[0]} (Settings tab, Advanced)."


KIND_NAMES = {"send": "Send it", "under": "Add it under the last one", "plain": "Just put it in"}
_GUESSED = {"under": "It looks like a document, so each paste goes under the last one.",
            "send": "It looks like a chat, so each paste is sent."}


def kind_guess_words(kind):
    """What the status line adds when picking a paste spot set the paste kind from its app.

    >>> kind_guess_words("under"), kind_guess_words(None)
    ('It looks like a document, so each paste goes under the last one.', '')
    """
    return _GUESSED.get(kind, "")


def step_name(step, mac=None):
    """A paste step in plain words, for a status line; None for the click and a wait.

    >>> [step_name(s) for s in (("picture", None), ("message", None), ("send", "enter"), ("keys", "ctrl+end"), ("wait", 1))]
    ['the picture', 'the message', 'Enter', 'Ctrl+End', None]
    """
    kind, value = step
    if kind in ("click", "wait"):
        return None
    if kind in ("picture", "words", "message"):
        return f"the {kind}"
    return display_hotkey(value, mac)


def _named(steps, mac):
    names = []
    for step in steps:
        name = step_name(step, mac)
        if name and name not in names:
            names.append(name)
    return names


def paste_stopped(steps, done, where, why, mac=None):
    """The status line for a paste that stopped before its step number done (counting from 0),
    for why. Nothing pasted yet: "Didn't paste: why". Otherwise it says what went in and what
    was skipped.

    >>> steps = paste_steps(default_paste(), message=True)
    >>> paste_stopped(steps, 1, "the Notepad window", "a key was held down.")
    "Didn't paste: a key was held down."
    >>> paste_stopped(steps, 2, "the Notepad window", "a key was held down.")
    'Pasted the picture into the Notepad window, but skipped the message and Enter: a key was held down.'
    >>> paste_stopped(steps, 4, "the Notepad window", "someone used the keyboard or mouse after the send started.")
    'Pasted the picture and the message into the Notepad window, but skipped Enter: someone used the keyboard or mouse after the send started.'
    """
    went = [name for name in _named(steps[:done], mac) if name.startswith("the ")]
    if not went:
        return f"Didn't paste: {why}"
    return f"Pasted {join_words(went)} into {where}, but skipped {join_words(_named(steps[done:], mac))}: {why}"


def paste_stopped_because(steps, done, where, cause, mac=None):
    """The status line for a paste stopped after something went in, when the cause reads as a
    clause ("its window lost the front", "the clipboard was busy").

    >>> steps = paste_steps(default_paste(), message=True)
    >>> paste_stopped_because(steps, 2, "the Notepad window", "the clipboard was busy")
    'Pasted the picture into the Notepad window, but the clipboard was busy, so the message and Enter were skipped.'
    >>> paste_stopped_because(steps, 4, "the Notepad window", "its window lost the front")
    'Pasted the picture and the message into the Notepad window, but its window lost the front, so Enter was skipped.'
    """
    went = [name for name in _named(steps[:done], mac) if name.startswith("the ")]
    left = _named(steps[done:], mac)
    return (f"Pasted {join_words(went)} into {where}, but {cause}, so {join_words(left)} "
            f"{'was' if len(left) == 1 else 'were'} skipped.")


def paste_done(paste, where, message=False, mac=None):
    """The status line for a paste that went all the way through.

    >>> paste_done(default_paste(), "the Notepad window", message=True)
    'Pasted into the Notepad window with the message and pressed Enter.'
    >>> paste_done(dict(default_paste(), kind="plain"), "the Notepad window")
    'Pasted into the Notepad window.'
    >>> paste_done(dict(default_paste(), kind="under", what="words"), "the Word window 'Log'")
    "Pasted the words at the end of the Word window 'Log'."
    >>> paste_done(dict(default_paste(), what="both", send_key="ctrl+enter"), "the Slack window")
    'Pasted the picture and its words into the Slack window and pressed Ctrl+Enter.'
    """
    what = {"picture": "", "words": " the words", "both": " the picture and its words"}[paste["what"]]
    place = "at the end of" if paste["kind"] == "under" else "into"
    sent = f" and pressed {display_hotkey(paste['send_key'], mac)}" if paste["kind"] == "send" else ""
    return f"Pasted{what} {place} {where}{' with the message' if message else ''}{sent}."


def fit_width(size, max_width):
    """The size a picture is pasted at: no wider than max_width (None for any width), the same
    shape.

    >>> fit_width((1920, 1080), 640), fit_width((300, 200), 640), fit_width((1920, 1080), None)
    ((640, 360), (300, 200), (1920, 1080))
    """
    width, height = size
    if not max_width or width <= max_width:
        return width, height
    return max_width, max(1, round(height * max_width / width))


# ---- reading text ----

class OcrUnavailable(Exception):
    """Text can't be read on this computer; str() is the reason in plain words."""


# ---- macOS permissions ----

PERMISSION_NAMES = {"screen": "Screen Recording", "access": "Accessibility", "listen": "Input Monitoring"}
_PERMISSION_LOSS = {"screen": "it can't see the screen: copying, Copy as text and watching don't work",
                    "access": "it can't click or press keys for you: pasting doesn't work"}
_PERMISSION_AFTER = {"screen": " Turn it on, then click Quit and Reopen.", "access": ""}  # macOS shows it only after a restart


def permission_off(what):
    """Why something didn't happen when macOS hasn't given the app a permission.

    >>> permission_off("screen")
    'Screen Recording is off for SnipJack. Turn it on with the button in its window.'
    """
    return f"{PERMISSION_NAMES[what]} is off for {APP_NAME}. Turn it on with the button in its window."


def permission_line(what):
    """The window's line while a permission is off: what doesn't work without it.

    >>> permission_line("access")
    "Accessibility is off, so it can't click or press keys for you: pasting doesn't work."
    >>> permission_line("screen")
    "Screen Recording is off, so it can't see the screen: copying, Copy as text and watching don't work. Turn it on, then click Quit and Reopen."
    """
    return f"{PERMISSION_NAMES[what]} is off, so {_PERMISSION_LOSS[what]}.{_PERMISSION_AFTER[what]}"


class PermissionNeeded(Exception):
    """macOS hasn't given the app a permission this needs. .what is "screen" or "access";
    str() says so in plain words.

    >>> str(PermissionNeeded("access"))
    'Accessibility is off for SnipJack. Turn it on with the button in its window.'
    """

    def __init__(self, what):
        self.what = what
        super().__init__(permission_off(what))


class WindowNotDrawn(Exception):
    """A window SnipJack copies has no picture to give. .why is "closed", "hidden" (minimized, or
    on another desktop), "busy" (its app isn't answering) or "refused" (its app draws nothing for
    it off the screen); window_not_drawn says it in words."""

    def __init__(self, why):
        self.why = why
        super().__init__(why)


def window_not_drawn(window, why):
    """Why a copy of a window got nothing, after "Didn't copy: " and the like.

    >>> window_not_drawn({"exe": "chrome.exe", "title": "Inbox"}, "hidden")
    "the Chrome window 'Inbox' is minimized, hidden or on another desktop, so there's nothing to copy."
    >>> window_not_drawn({"exe": "chrome.exe", "title": ""}, "closed")
    'the Chrome window it copies is closed. Open it, or pick what to copy again.'
    >>> window_not_drawn({"exe": "game.exe", "title": ""}, "refused")
    "the Game window can't be copied while other windows cover it. Bring it to the front, or pick an area."
    >>> window_not_drawn({"exe": "game.exe", "title": ""}, "busy")
    "the Game window isn't answering just now, so it can't be copied. Try again in a moment."
    """
    words = window_words(window)
    if why == "closed":
        return f"{words} it copies is closed. Open it, or pick what to copy again."
    if why == "hidden":
        return f"{words} is minimized, hidden or on another desktop, so there's nothing to copy."
    if why == "busy":
        return f"{words} isn't answering just now, so it can't be copied. Try again in a moment."
    return f"{words} can't be copied while other windows cover it. Bring it to the front, or pick an area."


def nothing_drawn(img):
    """True for a picture with nothing in it: every pixel black, which is what Windows gives for a
    window whose app only draws what's on the screen.

    >>> from PIL import Image
    >>> nothing_drawn(Image.new("RGB", (8, 8))), nothing_drawn(Image.new("RGB", (8, 8), (0, 0, 1)))
    (True, False)
    """
    return all(high == 0 for _low, high in img.convert("RGB").getextrema())


SMALL_PICTURE = 1_000_000  # pixels: below this the text reader misses small print, so it reads a doubled copy


def ocr_scale(width, height, max_side=10000):
    """How much to scale a picture before reading text from it: small ones are doubled (the
    reader misses small print), ones past the reader's size limit are shrunk to fit.

    >>> ocr_scale(320, 40), ocr_scale(1500, 900), ocr_scale(20000, 500)
    (2, 1, 0.5)
    """
    if max(width, height) > max_side:
        return max_side / max(width, height)
    if width * height < SMALL_PICTURE and max(width, height) * 2 <= max_side:
        return 2
    return 1


def join_lines(lines):
    """Lines read from a picture, as (top, left, text), joined top to bottom.

    >>> join_lines([(84, 22, "second line"), (25, 23, "Magic Snipper 123"), (25, 300, "right side")])
    'Magic Snipper 123\\nright side\\nsecond line'
    >>> join_lines([])
    ''
    """
    return "\n".join(text for _top, _left, text in sorted(lines, key=lambda line: (line[0], line[1])))


_CAPTCHA_WORDS = ("captcha", "not a robot", "cloudflare security challenge", "verify you are human",
                  "verifying you are human", "human verification", "funcaptcha", "arkose", "geetest")


def names_captcha(text):
    """Does a name on a web page say it's a CAPTCHA or a check that a person is there? Answer it
    stops for those and never tries one. Cloudflare's Turnstile names itself "Widget containing a
    Cloudflare security challenge" and its box "Verify you are human".

    >>> [names_captcha(t) for t in ("reCAPTCHA", "I’m not a robot", "hCaptcha challenge", "Capture settings")]
    [True, True, True, False]
    >>> [names_captcha(t) for t in ("Widget containing a Cloudflare security challenge", "Verify you are human",
    ...                             "Verifying you are human. This may take a few seconds.", "Verify your email")]
    [True, True, True, False]
    >>> [names_captcha(t) for t in ("What is your team's biggest security challenge?", "Are you human resources staff?")]
    [False, False]
    """
    low = str(text or "").lower()
    return any(word in low for word in _CAPTCHA_WORDS)


def unrotate(words, angle, width, height):
    """Word boxes (line, text, left, top, right, bottom) from a reader that turned a width by
    height picture by angle degrees (clockwise, round its middle) to level its text, put back in
    the picture's own frame: each box keeps its size and its middle goes back where it was.
    Windows' reader does this by itself, and with sparse text it guesses an angle: measured, 7.5
    degrees for three short words in a column, which put a word's box 25 pixels below its ink.

    >>> unrotate([(0, "a", 90, 40, 110, 60)], 90, 200, 100)  # the picture's middle stays put
    [(0, 'a', 90.0, 40.0, 110.0, 60.0)]
    >>> [tuple(round(v) for v in w[2:]) for w in unrotate([(0, "a", 140, 40, 160, 60)], 90, 200, 100)]
    [(90, 90, 110, 110)]
    >>> unrotate([(0, "a", 1, 2, 3, 4)], None, 10, 10)
    [(0, 'a', 1, 2, 3, 4)]
    """
    if not angle:
        return list(words)
    turn = math.radians(angle)
    cos, sin, cx, cy = math.cos(turn), math.sin(turn), width / 2, height / 2
    out = []
    for line, text, left, top, right, bottom in words:
        dx, dy = (left + right) / 2 - cx, (top + bottom) / 2 - cy
        mx, my = cx + dx * cos - dy * sin, cy + dx * sin + dy * cos
        half_w, half_h = (right - left) / 2, (bottom - top) / 2
        out.append((line, text, mx - half_w, my - half_h, mx + half_w, my + half_h))
    return out


def word_boxes(words, factor):
    """Words a reader found in a picture it read scaled by factor, as (line, text, left, top, right,
    bottom), brought back to the picture's own pixels.

    >>> word_boxes([(0, "Never", 24, 16, 104, 44)], 2)
    [(0, 'Never', 12.0, 8.0, 52.0, 22.0)]
    >>> word_boxes([(1, "big", 50, 10, 80, 20)], 0.5)
    [(1, 'big', 100.0, 20.0, 160.0, 40.0)]
    """
    return [(line, text, left / factor, top / factor, right / factor, bottom / factor)
            for line, text, left, top, right, bottom in words]


def ocr_lines(words):
    """Lines as (top, left, text), top to bottom, from a reader's words (line, text, left, top,
    right, bottom). A line is split where the gap between two words is wider than twice its height,
    so text from two columns at the same height never makes one line, and each line's left is its
    own first word's.

    >>> ocr_lines([(0, "Recent", 10, 100, 60, 116), (0, "k7qx", 300, 100, 340, 116),
    ...            (0, "5:", 346, 100, 360, 116), (1, "chats", 10, 130, 50, 146)])
    [(100, 10, 'Recent'), (100, 300, 'k7qx 5:'), (130, 10, 'chats')]
    >>> ocr_lines([])
    []
    """
    return [(top, left, text) for left, top, _right, _bottom, text in ocr_line_boxes(words)]


def ocr_line_boxes(words):
    """The lines of ocr_lines with their whole box: (left, top, right, bottom, text), top to
    bottom.

    >>> ocr_line_boxes([(0, "Every", 30, 100, 70, 116), (0, "day", 76, 102, 100, 118), (0, "Far", 400, 100, 420, 116)])
    [(30, 100, 100, 118, 'Every day'), (400, 100, 420, 116, 'Far')]
    """
    out, by_line = [], {}
    for word in words:
        by_line.setdefault(word[0], []).append(word)

    def box(group):
        return (group[0][2], min(w[3] for w in group), max(w[4] for w in group), max(w[5] for w in group),
                " ".join(w[1] for w in group))
    for line in by_line.values():
        line.sort(key=lambda word: word[2])
        height = max(word[5] - word[3] for word in line)
        group = [line[0]]
        for word in line[1:]:
            if word[2] - group[-1][4] > 2 * height:
                out.append(box(group))
                group = []
            group.append(word)
        out.append(box(group))
    return sorted(out, key=lambda line: (line[1], line[0]))


def copied_text_message(text):
    """What Copy as text says it did.

    >>> copied_text_message("abc"), copied_text_message("a" * 1234), copied_text_message("x")
    ('Copied 3 characters', 'Copied 1,234 characters', 'Copied 1 character')
    >>> copied_text_message("  \\n ")
    'No text found'
    """
    if not text.strip():
        return "No text found"
    return f"Copied {len(text):,} character{'' if len(text) == 1 else 's'}"


def ocr_views(img):
    """The picture as the text reader gets it, first as it is, then cleaned up the ways that let it
    read text pages make hard to see: (name, picture) pairs, made one at a time, the ones that
    help most first.

    channel: the one color channel with the most contrast, stretched, for faint text, see-through
    layers and colored text on a background as bright as it. open: speckle, stripes and grid lines
    lifted off at twice the size (only for a SMALL_PICTURE: a big area's text isn't small, and
    doubling it costs seconds and hundreds of megabytes). flatten: the background (a heavy blur of
    the picture) taken away, for text over gradients, pictures and watermarks. sharpen: for light
    blur and washed-out text.

    >>> from PIL import Image, ImageDraw
    >>> faint = Image.new("RGB", (60, 20), (178, 178, 178))
    >>> ImageDraw.Draw(faint).rectangle((10, 5, 30, 12), fill=(154, 154, 154))
    >>> views = dict(ocr_views(faint))
    >>> list(views)
    ['plain', 'channel', 'open', 'flatten', 'sharpen']
    >>> views["channel"].getextrema(), views["open"].size
    ((0, 255), (120, 40))
    >>> [name for name, _ in ocr_views(Image.new("RGB", (1000, 1000), "white"))]
    ['plain', 'channel', 'flatten', 'sharpen']
    """
    from PIL import Image, ImageChops, ImageFilter, ImageOps, ImageStat
    rgb = img.convert("RGB")
    yield "plain", rgb
    channel = max(rgb.split(), key=lambda band: ImageStat.Stat(band).stddev[0])
    yield "channel", ImageOps.autocontrast(channel, cutoff=1)
    gray = ImageOps.grayscale(rgb)
    boost = ImageOps.autocontrast(gray, cutoff=1)
    if rgb.width * rgb.height < SMALL_PICTURE:
        double = boost.resize((boost.width * 2, boost.height * 2), Image.Resampling.LANCZOS)
        yield "open", double.filter(ImageFilter.MaxFilter(3)).filter(ImageFilter.MinFilter(3))
    radius = max(6, min(rgb.size) // 8)
    background = gray.filter(ImageFilter.GaussianBlur(radius))
    yield "flatten", ImageOps.autocontrast(ImageOps.invert(ImageChops.difference(gray, background)), cutoff=1)
    yield "sharpen", boost.filter(ImageFilter.UnsharpMask(radius=2, percent=250, threshold=1))


_WORDISH = re.compile(r"^(?:[$#€£]?\d[\d.,:/%-]*[%kKmM]?|[^\W\d_](?:[^\W\d_]|['’-])*[^\W\d_]|[AaIi])$")
_PUNCT = ".,;:!?()[]{}\"'“”‘’…"
_REAL_LI = {"II", "III", "Ill", "ill"}  # the words and numerals made only of l and I


def reading_score(text):
    """How much real text a reading holds: the letters of the tokens that look like words (in any
    alphabet) or numbers, less twice the letters of the junk a reader makes of noise: runs of l, I
    and |, one letter three times running, long words with no vowel. Symbols, codes, addresses and
    other mixes count for nothing either way, so a reading never wins by dropping a dash, a
    bullet, an accent or an operator.

    >>> reading_score("Quarterly revenue rose 14 percent, 1000 times.")
    38
    >>> reading_score("IlIl | lll ,,, rnmn")
    -22
    >>> reading_score("I paid $40 at jack@example.com for H8935EWUM5")
    13
    >>> reading_score("Größe für Straße, café") == reading_score("Große fur Straße, cafe") == 18
    True
    >>> reading_score("• Henry III — x = a - b; www.example.com") == reading_score("Henry III x a b")
    True
    >>> reading_score("") == 0 and reading_score("Quarterly") > reading_score("Qu4rter1y")
    True
    """
    score = 0
    for token in text.split():
        core = token.strip(_PUNCT)
        if not core:
            continue
        if ((len(core) > 1 and set(core) <= set("lI|!") and core not in _REAL_LI)
                or (core.isalpha() and re.search(r"(.)\1\1", core.lower()))):
            score -= 2 * len(core)
        elif _WORDISH.match(core):
            alpha = re.sub(r"['’-]", "", core)
            no_vowel = (alpha.isalpha() and alpha.isascii() and len(alpha) > 3
                        and not re.search(r"[aeiouy]", alpha, re.I))
            score += -2 * len(core) if no_vowel else len(core)
    return score


def _line_key(line):
    """A line's words, lowercased and without punctuation, for telling repeated lines apart."""
    return tuple(word for word in (token.strip(_PUNCT).lower() for token in line.split()) if word)


def best_reading(readings):
    """Of several (view name, text) readings of one picture, the one with the most real text
    (reading_score), any reading with letters or digits ahead of one with none. A line counts as
    many times as most of the readings that have it saw it (as the first of them did, when they
    split evenly): a reader sometimes sees one line twice in a cleaned-up view (in two, when both
    are made from the same gray picture), and that mustn't win on length, while rows that really
    repeat (a status column) are seen repeated by most. Among readings that tie, the one whose
    words the others share most: a reader can turn a word into another real word of the same
    length ("Snipper" into "Shipper") in one view and not the rest. After that the first wins, so
    a page the plain picture reads well reads as before.

    >>> best_reading([("plain", "IlIl lll"), ("channel", "Quarterly revenue")])
    ('channel', 'Quarterly revenue')
    >>> twice = "Our new model\\nOur new model."
    >>> best_reading([("plain", "Our new model"), ("channel", twice), ("open", "Our new model"),
    ...               ("sharpen", twice)])
    ('plain', 'Our new model')
    >>> best_reading([("plain", "Pending\\nPending\\nPending\\nApproved"),
    ...               ("open", "Pending\\nPendlng\\nPending\\nApproved")])[0]
    'plain'
    >>> best_reading([("plain", "Magic Shipper 123"), ("channel", "Magic Snipper 123"),
    ...               ("open", "Magic Snipper 123")])
    ('channel', 'Magic Snipper 123')
    >>> best_reading([("plain", "Größe für Straße"), ("open", "Große fur Straße")])[0]
    'plain'
    >>> best_reading([("plain", "for (i = 0; i < n; i++) { x = a - b; }"), ("open", "for (i")])[0]
    'plain'
    >>> best_reading([("plain", ""), ("channel", "x + y = z")]), best_reading([("plain", "x + y = z"), ("open", "")])
    (('channel', 'x + y = z'), ('plain', 'x + y = z'))
    >>> best_reading([("plain", "same words"), ("channel", "same words")])
    ('plain', 'same words')
    """
    lines = []
    for _, text in readings:
        seen = {}
        for line in text.splitlines():
            key = _line_key(line)
            count, score = seen.get(key, (0, reading_score(line)))
            seen[key] = (count + 1, score)
        lines.append(seen)

    def usual(key):
        counts = [seen[key][0] for seen in lines if key in seen]
        tally = Counter(counts)
        return next(count for count in counts if tally[count] == max(tally.values()))
    kept = [{key: min(count, usual(key)) for key, (count, _) in seen.items()} for seen in lines]
    bags = [Counter(word for key, count in counts.items() for word in key * count) for counts in kept]

    def rank(index):
        score = sum(lines[index][key][1] * count for key, count in kept[index].items())
        shared = sum(sum((bags[index] & bag).values()) for at, bag in enumerate(bags) if at != index)
        return any(ch.isalnum() for ch in readings[index][1]), score, shared
    return readings[max(range(len(readings)), key=rank)]


def read_best(img, read, budget_s=2.5, with_view=False):
    """Read the text in a picture with read (plat.ocr) once as it is, then in each cleaned-up view
    (ocr_views), and keep the reading best_reading picks. A view isn't tried when the time so far
    plus the longest read yet would pass budget_s. A reader that can't read at all says so on the
    first try (OcrUnavailable); a view that can't be made or read later is logged, and the
    readings already made stand. with_view=True also gives the winning view's name.

    >>> from PIL import Image
    >>> def read(view):  # reads the cleaned-up gray views, gets junk from the plain color one
    ...     return "Quarterly revenue rose" if view.mode == "L" else "IlIl lll"
    >>> read_best(Image.new("RGB", (40, 20), "white"), read, with_view=True)
    ('Quarterly revenue rose', 'channel')
    >>> read_best(Image.new("RGB", (40, 20), "white"), read, budget_s=0)
    'IlIl lll'
    >>> def plain_only(view):
    ...     if view.mode == "L":
    ...         raise OcrUnavailable("the reader went away")
    ...     return "Quarterly revenue"
    >>> read_best(Image.new("RGB", (40, 20), "white"), plain_only)
    'Quarterly revenue'
    >>> def broken(view):
    ...     raise OcrUnavailable("no reader")
    >>> read_best(Image.new("RGB", (40, 20), "white"), broken)
    Traceback (most recent call last):
    ...
    snipper.core.OcrUnavailable: no reader
    """
    start, longest = time.monotonic(), 0.0
    readings, views = [], ocr_views(img)
    while not readings or time.monotonic() - start + longest < budget_s:
        began = time.monotonic()
        try:
            found = next(views, None)
            if found is None:
                break
            readings.append((found[0], read(found[1])))
        except Exception as error:
            if not readings:
                raise
            log.info(f"Copy as text kept the readings it had; the next view failed: {error!r}")
            break
        longest = max(longest, time.monotonic() - began)
    name, text = best_reading(readings)
    return (text, name) if with_view else text


# ---- watching the area ----

def thumbnail(img, width=64):
    """A small color copy of a picture, for spotting changes: (size, RGB bytes, 3 per pixel).
    Color, not gray: two colors of the same brightness (a blue badge turning red) are the same
    gray, and a change between them must still count.

    >>> from PIL import Image
    >>> size, data = thumbnail(Image.new("RGB", (640, 320), "white"))
    >>> size, len(data), tuple(data[:3])
    ((64, 32), 6144, (255, 255, 255))
    >>> thumbnail(Image.new("RGBA", (10, 10), (1, 2, 3, 0)))[1][:3]
    b'\\x01\\x02\\x03'
    """
    from PIL import Image
    height = max(1, round(img.height * width / img.width))
    small = img.convert("RGB").resize((width, height), Image.Resampling.BOX)
    return small.size, small.tobytes()


def changed_fraction(a, b, level=16):
    """The share of pixels where any color channel moved by more than level steps between two
    thumbnails (all of them when the sizes differ).

    >>> changed_fraction(((2, 1), bytes([0, 0, 0, 100, 100, 100])), ((2, 1), bytes([10, 10, 10, 200, 100, 100])))
    0.5
    >>> changed_fraction(((1, 1), bytes([100, 100, 100])), ((1, 1), bytes([100, 117, 100])))  # green alone
    1.0
    >>> changed_fraction(((2, 1), bytes(6)), ((1, 2), bytes(6)))
    1.0
    """
    if a[0] != b[0]:
        return 1.0
    x, y = a[1], b[1]
    moved = sum(1 for i in range(0, len(x) - 2, 3)
                if abs(x[i] - y[i]) > level or abs(x[i + 1] - y[i + 1]) > level or abs(x[i + 2] - y[i + 2]) > level)
    return moved / max(1, len(x) // 3)


def picture_change(before, after, width=320, level=16):
    """How much two pictures of the same screen area differ (0 to 1), for checking a question
    hasn't changed while it was being answered: sharp brightness (L at width) catches a changed
    word, and coarse color (RGB averaged across at least 8 source pixels) catches a color-only
    change while ignoring Windows ClearType subpixel fringes flipping on and off on unchanged
    browser text.

    >>> from PIL import Image
    >>> a = Image.new("RGB", (160, 40), "white")
    >>> b = a.copy()
    >>> picture_change(a, b)
    0.0
    >>> # 1-pixel alternating orange/blue ClearType-like fringes on a stroke average out in L and coarse RGB
    >>> for y in range(10, 30):
    ...     a.putpixel((40, y), (190, 190, 190)); a.putpixel((41, y), (190, 190, 190))
    ...     b.putpixel((40, y), (240, 190, 140)); b.putpixel((41, y), (140, 190, 240))
    >>> picture_change(a, b)
    0.0
    >>> # A real solid color change of equal brightness still counts
    >>> c = Image.new("RGB", (160, 40), (100, 100, 100))
    >>> d = c.copy()
    >>> for x in range(20, 60):
    ...     for y in range(10, 30):
    ...         d.putpixel((x, y), (180, 60, 60))
    >>> picture_change(c, d) > 0.05
    True
    """
    if before.size != after.size:
        return 1.0
    luma = changed_fraction(thumbnail(before.convert("L"), width),
                            thumbnail(after.convert("L"), width), level=level)
    coarse = min(64, max(16, before.width // 8))
    color = changed_fraction(thumbnail(before, coarse), thumbnail(after, coarse), level=level)
    return max(luma, color)


class ChangeDetector:
    """Decides when a watched area has changed enough, and for long enough, to send. The first
    picture only sets the starting point. A picture that differs from the last one sent by more
    than threshold (the share of pixels where a color channel moved by over level steps) counts
    only once the next picture matches it, so a send never catches something half drawn.

    >>> from PIL import Image
    >>> white, black, gray, blue, red = (thumbnail(Image.new("RGB", (8, 8), c))
    ...                                  for c in ("#ffffff", "#000000", "#808080", "#1a5fb4", "#e01b4c"))
    >>> d = ChangeDetector(threshold=0.02)
    >>> d.feed(white), d.feed(white)
    (False, False)
    >>> d.feed(black), d.feed(black)
    (False, True)
    >>> d.sent(black)
    >>> d.feed(black)
    False
    >>> d.feed(gray), d.feed(black), d.feed(black)
    (False, False, False)
    >>> d.feed(gray), d.feed(white), d.feed(white)
    (False, False, True)

    Blue to red at nearly the same brightness (gray 84 and 91, 7 steps apart) is a change:

    >>> gray_of = lambda color: Image.new("RGB", (1, 1), color).convert("L").getpixel((0, 0))
    >>> gray_of("#1a5fb4"), gray_of("#e01b4c")
    (84, 91)
    >>> d = ChangeDetector(threshold=0.02)
    >>> d.feed(blue), d.feed(red), d.feed(red)
    (False, False, True)
    """

    def __init__(self, threshold=0.02, level=16):
        self.threshold, self.level = threshold, level
        self.baseline = None  # the last picture sent, or the first one seen
        self.pending = None  # a changed picture waiting to hold for one more look

    def _differs(self, a, b):
        return changed_fraction(a, b, self.level) > self.threshold

    def feed(self, thumb):
        """Look at the next picture; True when a change has held and is due to be sent."""
        if self.baseline is None:
            self.baseline = thumb
            return False
        if not self._differs(thumb, self.baseline):
            self.pending = None
            return False
        if self.pending is not None and not self._differs(thumb, self.pending):
            return True
        self.pending = thumb
        return False

    def sent(self, thumb):
        """The picture that went out (or what the area shows once it settles) is the new starting point."""
        self.baseline, self.pending = thumb, None


def cooldown_over(last_sent, now, cooldown):
    """True when enough time has passed since the last send (or nothing has been sent yet).

    >>> cooldown_over(None, 5.0, 30), cooldown_over(100.0, 129.9, 30), cooldown_over(100.0, 130.0, 30)
    (True, False, True)
    """
    return last_sent is None or now - last_sent >= cooldown


WATCH_MIN_INTERVAL_S = 1.0
WATCH_MIN_COOLDOWN_S = 5.0
WATCH_MAX_SENDS = 100


def watch_numbers(watch):
    """(seconds between looks, seconds between sends, share of the area that must change, sends
    before it stops by itself) from the watch settings, each kept to a sensible range: at least
    a second between looks and five between sends.

    >>> watch_numbers({"interval": 5, "cooldown": 30, "threshold": 0.02, "max_sends": 100})
    (5.0, 30.0, 0.02, 100)
    >>> watch_numbers({"interval": "x", "cooldown": -4, "threshold": 7, "max_sends": 0})
    (5.0, 5.0, 1.0, 1)
    >>> watch_numbers({"interval": 0.01, "cooldown": 1})
    (1.0, 5.0, 0.02, 100)
    >>> watch_numbers("junk")
    (5.0, 30.0, 0.02, 100)
    """
    watch = watch if isinstance(watch, dict) else {}

    def number(key, default, low, high):
        try:
            value = float(watch.get(key, default))
        except (TypeError, ValueError):
            return default
        return max(low, min(high, value)) if value == value else default  # NaN is not a number here
    return (number("interval", 5.0, WATCH_MIN_INTERVAL_S, 3600.0), number("cooldown", 30.0, WATCH_MIN_COOLDOWN_S, 86400.0),
            number("threshold", 0.02, 0.001, 1.0), int(number("max_sends", WATCH_MAX_SENDS, 1, 100000)))


def watch_action(saving):
    """Name the Watch button and menu item for the chosen destination."""
    return "Watch and save" if saving else ACTION_NAMES["watch"]


def watch_status(sent, last_at, saving=False):
    """The status line while watching.

    >>> from datetime import datetime
    >>> watch_status(0, None), watch_status(3, datetime(2026, 12, 5, 14, 5))
    ('Watching: nothing sent yet', 'Watching: 3 sent, last at 14:05')
    """
    verb = "saved" if saving else "sent"
    if not sent or last_at is None:
        return f"Watching: nothing {verb} yet"
    return f"Watching: {sent} {verb}, last at {last_at.strftime('%H:%M')}"


# ---- saved pictures ----

def capture_folder(files):
    """The chosen folder, or the default in Pictures before a folder is picked."""
    return Path(files["folder"]) if files["folder"] else Path.home() / "Pictures" / APP_NAME


def png_bytes(image):
    """image as a PNG that keeps its dpi (a Retina grab says 144, so it comes back at its size on
    screen) and its color profile (a Mac's screen pictures carry the display's, and without it the
    colors shift when the PNG is pasted). A big screen takes 0.15 s, so a copy makes one and
    everything that keeps it shares it.

    >>> from PIL import Image
    >>> pic = Image.new("RGB", (4, 3), "red")
    >>> pic.info.update(dpi=(144, 144), icc_profile=b"a display's profile")
    >>> with Image.open(io.BytesIO(png_bytes(pic))) as again:
    ...     again.size, again.getpixel((0, 0)), [round(v) for v in again.info["dpi"]], again.info["icc_profile"]
    ((4, 3), (255, 0, 0), [144, 144], b"a display's profile")
    """
    out = io.BytesIO()
    image.save(out, "PNG", **{key: image.info[key] for key in ("dpi", "icc_profile") if image.info.get(key)})
    return out.getvalue()


def save_capture(files, image, now=None, png=None):
    """Save a full-size picture outside the rolling clip history. Never overwrite another
    picture, even if the clock repeats or another instance picks the same name. png is image's
    png_bytes, when the caller has them.

    >>> from PIL import Image
    >>> folder = Path(tempfile.mkdtemp())
    >>> files = {"folder": str(folder), "format": "PNG"}
    >>> pic, when = Image.new("RGBA", (4, 3), "red"), datetime(2026, 12, 5, 14, 5)
    >>> first = save_capture(files, pic, when)
    >>> second = save_capture(files, Image.new("RGB", (1, 1)), when)
    >>> third = save_capture(dict(files, format="JPEG"), pic, when, png=png_bytes(pic))
    >>> clear_history(folder)
    0
    >>> for path in (first, second, third):
    ...     with Image.open(path) as saved:
    ...         print(path.name, saved.format, saved.size)
    SnipJack 2026-12-05 14-05-00.png PNG (4, 3)
    SnipJack 2026-12-05 14-05-00 (2).png PNG (1, 1)
    SnipJack 2026-12-05 14-05-00.jpg JPEG (4, 3)
    """
    folder = capture_folder(files)
    if not files["folder"]:
        folder.mkdir(parents=True, exist_ok=True)
    stem = f"{APP_NAME} {(now or datetime.now()):%Y-%m-%d %H-%M-%S}"
    fmt = files["format"]
    ext = "jpg" if fmt == "JPEG" else "png"
    if fmt == "JPEG":
        dpi, out = image.info.get("dpi"), io.BytesIO()
        image.convert("RGB").save(out, "JPEG", quality=95, **({"dpi": dpi} if dpi else {}))
        data = out.getvalue()
    else:
        data = png or png_bytes(image)
    count = 1
    while True:
        suffix = f" ({count})" if count > 1 else ""
        path = folder / f"{stem}{suffix}.{ext}"
        try:
            stream = path.open("xb")
            break
        except FileExistsError:
            count += 1
    try:
        with stream:
            stream.write(data)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return path


# ---- clip history ----

HISTORY_DIR = "history"
_STEM_RE = re.compile(r"(\d{8}-\d{6}-\d{3})Z-(\d{4,9})")  # UTC time, then a counter
_OLD_STEM_RE = re.compile(r"(\d{8}-\d{6}-\d{3})(?:-(\d{1,9}))?")  # before: local time, which DST reorders


def history_stem(now, counter=0):
    """The file name (without .png) a clip taken at now gets: the time in UTC (a naive now is taken
    as UTC), so a clock change never reorders the history, then a counter for clips in the same
    millisecond.

    >>> history_stem(datetime(2026, 12, 5, 18, 1, 2, 345678, tzinfo=timezone.utc)), history_stem(datetime(2026, 12, 5), 2)
    ('20261205-180102-345Z-0000', '20261205-000000-000Z-0002')
    """
    when = now.astimezone(timezone.utc) if now.tzinfo else now
    return when.strftime("%Y%m%d-%H%M%S-") + f"{when.microsecond // 1000:03d}Z-{counter:04d}"


def _history_key(stem):
    """(UTC time, counter) for a clip's name, or None when it isn't one. Names from before the
    counter were local time; they are read as such.

    >>> _history_key("20261205-180102-345Z-0003")
    (datetime.datetime(2026, 12, 5, 18, 1, 2, 345000, tzinfo=datetime.timezone.utc), 3)
    >>> _history_key("notes"), _history_key("../settings")
    (None, None)
    """
    match = _STEM_RE.fullmatch(stem)
    if match:
        when = datetime.strptime(match.group(1), "%Y%m%d-%H%M%S-%f").replace(tzinfo=timezone.utc)
        return when, int(match.group(2))
    match = _OLD_STEM_RE.fullmatch(stem)
    if match:
        when = datetime.strptime(match.group(1), "%Y%m%d-%H%M%S-%f").astimezone(timezone.utc)
        return when, int(match.group(2) or 0)
    return None


def history_label(stem, tz=None):
    """When a clip was taken, in local time (or tz), for the history window.

    >>> history_label("20261205-180102-345Z-0000", tz=timezone.utc), history_label("20260301-090000-000Z-0002", tz=timezone.utc)
    ('Dec 5, 18:01:02', 'Mar 1, 09:00:00')
    """
    key = _history_key(stem)
    if key is None:
        return stem
    when = key[0].astimezone(tz)
    return f"{when:%b} {when.day}, {when:%H:%M:%S}"


def list_history(folder):
    """The clips in a history folder, newest first by their UTC time and counter. Only files named
    the way this app names them count, so nothing else in the folder is ever touched.

    >>> import tempfile
    >>> folder = Path(tempfile.mkdtemp())
    >>> for name in ("20261205-180102-345Z-0000.png", "20261205-180102-345Z-0000.txt", "20261205-180103-001Z-0000.png",
    ...              "20261205-180103-001Z-0010.png", "20261205-180103-001Z-0009.png", "notes.png", "20261205-180104-000Z-0000.txt"):
    ...     _ = (folder / name).write_bytes(b"x")
    >>> list_history(folder)
    ['20261205-180103-001Z-0010', '20261205-180103-001Z-0009', '20261205-180103-001Z-0000', '20261205-180102-345Z-0000']
    >>> list_history(folder / "missing")
    []
    """
    try:
        found = [(key, p.stem) for p in Path(folder).iterdir()
                 if p.suffix == ".png" and (key := _history_key(p.stem)) is not None]
    except OSError:
        return []
    return [stem for _key, stem in sorted(found, reverse=True)]


def delete_history(folder, stem):
    """Delete one clip (its picture and its words). Names that aren't clips are refused.

    >>> import tempfile
    >>> folder = Path(tempfile.mkdtemp())
    >>> _ = (folder / "20261205-180102-345Z-0000.png").write_bytes(b"x")
    >>> delete_history(folder, "20261205-180102-345Z-0000"), list_history(folder)
    (True, [])
    >>> delete_history(folder, "../settings")
    False
    """
    if _history_key(stem) is None:
        return False
    for suffix in (".png", ".txt"):
        (Path(folder) / f"{stem}{suffix}").unlink(missing_ok=True)
    return True


def history_text(folder, stem):
    """Saved OCR text beside clip stem, or None when absent or empty.

    >>> import tempfile
    >>> folder = Path(tempfile.mkdtemp())
    >>> _ = (folder / "20261205-180102-345Z-0000.txt").write_text("Hello\\n", encoding="utf-8")
    >>> history_text(folder, "20261205-180102-345Z-0000"), history_text(folder, "20261205-180102-345Z-0001")
    ('Hello', None)
    >>> history_text(folder, "../settings") is None
    True
    >>> _ = (folder / "20261205-180102-345Z-0002.txt").write_text("saved again by some editor", encoding="utf-16")
    >>> history_text(folder, "20261205-180102-345Z-0002") is None
    True
    """
    if _history_key(stem) is None:
        return None
    try:
        text = (Path(folder) / f"{stem}.txt").read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return None
    return text or None


def prune_history(folder, keep):
    """Delete all but the newest keep clips; returns the ones deleted."""
    old = list_history(folder)[max(0, keep):]
    for stem in old:
        delete_history(folder, stem)
    return old


def clear_history(folder):
    """Delete every clip; returns how many there were."""
    return len(prune_history(folder, 0))


def save_history(folder, image, text=None, now=None, keep=50, png=None):
    """Save a clip as a PNG (and its words beside it as .txt, when there are some), then keep only
    the newest keep. png is image's png_bytes, when the caller has them. Returns its name.

    >>> import tempfile
    >>> from PIL import Image
    >>> folder = Path(tempfile.mkdtemp())
    >>> names = [save_history(folder, Image.new("RGB", (4, 4)), now=datetime(2026, 12, 5, 18, 0, s), keep=3)
    ...          for s in range(5)]
    >>> list_history(folder) == names[:1:-1]
    True
    >>> save_history(folder, Image.new("RGB", (4, 4)), "words", now=datetime(2026, 12, 5, 18, 0, 4), keep=3)
    '20261205-180004-000Z-0001'
    >>> (folder / "20261205-180004-000Z-0001.txt").read_text(), len(list_history(folder)), list_history(folder)[0]
    ('words', 3, '20261205-180004-000Z-0001')
    """
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    when, count = now or datetime.now(timezone.utc), 0
    stem = history_stem(when, count)
    while (folder / f"{stem}.png").exists():
        count += 1
        stem = history_stem(when, count)
    data, path = png or png_bytes(image), folder / f"{stem}.png"
    try:
        path.write_bytes(data)
    except OSError:
        path.unlink(missing_ok=True)  # half a picture (the disk is full) would show as a broken clip
        raise
    if text and text.strip():
        (folder / f"{stem}.txt").write_text(text, encoding="utf-8")
    prune_history(folder, keep)
    return stem


def history_options(settings):
    """(keep a history, how many clips to keep) from settings, kept sensible.

    >>> history_options(default_settings()), history_options({"history": {"on": 0, "keep": "9000"}})
    ((True, 50), (False, 1000))
    """
    history = settings.get("history") if isinstance(settings.get("history"), dict) else {}
    try:
        keep = max(1, min(1000, int(history.get("keep", 50))))
    except (TypeError, ValueError):
        keep = 50
    return bool(history.get("on", True)), keep


def history_count_text(count, on, keep):
    """The line over the clip history, on the History tab and in the clip history window.

    >>> history_count_text(0, True, 50), history_count_text(1, True, 50), history_count_text(6, True, 50)
    ('No clips yet.', '1 clip kept (the newest 50).', '6 clips kept (the newest 50).')
    >>> history_count_text(0, False, 50), history_count_text(3, False, 50)
    ("The history is off, so copies aren't kept.", "The history is off, so copies aren't kept. 3 older clips are here.")
    """
    if not on:
        older = f" {count} older clip{'' if count == 1 else 's'} {'is' if count == 1 else 'are'} here." if count else ""
        return f"The history is off, so copies aren't kept.{older}"
    if not count:
        return "No clips yet."
    return f"{count} clip{'' if count == 1 else 's'} kept (the newest {keep})."


def autostart_args(executable, frozen, instance="main", data_dir=None):
    """The command that starts this app at sign-in, in its tray: the app itself when it's a built
    app, else the windowless Python running -m snipper.

    >>> autostart_args("C:/Apps/Snipper/SnipJack.exe", True)
    ['C:/Apps/Snipper/SnipJack.exe', '--hidden']
    >>> autostart_args("C:/venv/Scripts/python.exe", False, "selftest", "C:/tmp/x")
    ['C:/venv/Scripts/pythonw.exe', '-m', 'snipper', '--hidden', '--instance', 'selftest', '--data-dir', 'C:/tmp/x']
    """
    executable = str(executable)
    if frozen:
        args = [executable]
    else:
        if executable.lower().endswith("python.exe"):
            executable = executable[:-len("python.exe")] + "pythonw.exe"
        args = [executable, "-m", "snipper"]
    args.append("--hidden")
    if instance != "main":
        args += ["--instance", instance]
    if data_dir is not None:
        args += ["--data-dir", str(data_dir)]
    return args


# ---- the icon ----

ICON_PICTURE = Path(__file__).with_name("icon.png")  # the tile, 1024 square: red crop corners, a blue J


@functools.lru_cache(maxsize=1)
def _icon_tile():
    from PIL import Image
    with Image.open(ICON_PICTURE) as tile:
        return tile.convert("RGBA")


def icon_image(size=256, watching=False):
    """The app icon as a PIL picture: the dark tile with red crop corners and a glowing blue J
    (icon.png), with a clear edge round it, and with watching, a red dot. Laid out on a 256 grid
    and scaled, so every size has the same shape.

    >>> img = icon_image()
    >>> img.size, img.getpixel((0, 0)), img.getpixel((128, 128))[3]  # clear round it, the tile solid
    ((256, 256), (0, 0, 0, 0), 255)
    >>> stem, corner = img.getpixel((160, 100)), img.getpixel((45, 45))  # the J is blue, the corners red
    >>> stem[2] > stem[0] + 80, corner[0] > corner[2] + 60
    (True, True)
    >>> icon_image(1024, watching=True).getpixel((784, 784))
    (224, 27, 36, 255)
    """
    from PIL import Image, ImageDraw
    k = size / 256

    def s(v):
        return int(round(v * k))
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    side = s(256 - 8) - s(8)
    tile = _icon_tile().resize((side, side), Image.LANCZOS)
    img.paste(tile, (s(8), s(8)), tile)
    if watching:
        ImageDraw.Draw(img).ellipse((s(142), s(142), s(250), s(250)), fill=(224, 27, 36, 255), outline="white",
                                    width=s(12))
    return img


# ---- new versions ----

RELEASES_PAGE = f"https://github.com/{REPO}/releases"
_VERSION_RE = re.compile(r"v?(\d+(?:\.\d+){0,3})(?:\.?(dev|a|b|rc)(\d*))?")
_FINAL_TAG_RE = re.compile(r"v?\d+(?:\.\d+){0,3}")
_STAGES = {"dev": 0, "a": 1, "b": 2, "rc": 3}


def version_key(text):
    """A version as something that sorts right (dev, then a, b and rc, then the release), or None.

    >>> version_key("v1.2"), version_key("1.0.0.dev0"), version_key("1.0.0rc2"), version_key("x")
    ((1, 2, 0, 0, 4, 0), (1, 0, 0, 0, 0, 0), (1, 0, 0, 0, 3, 2), None)
    """
    match = _VERSION_RE.fullmatch(str(text).strip())
    if not match:
        return None
    numbers = [int(n) for n in match.group(1).split(".")] + [0, 0, 0]
    stage = _STAGES.get(match.group(2), 4)
    return (*numbers[:4], stage, int(match.group(3) or 0))


def is_newer(a, b):
    """True when version a is newer than version b (False when either can't be read).

    >>> is_newer("1.2.0", "1.0.0.dev0"), is_newer("v1.0.0", "1.0.0.dev0"), is_newer("1.0.0", "1.0.0")
    (True, True, False)
    >>> is_newer("0.9", "1.0.0.dev0"), is_newer("junk", "1.0")
    (False, False)
    """
    key_a, key_b = version_key(a), version_key(b)
    return key_a is not None and key_b is not None and key_a > key_b


def parse_latest(json_text):
    """(version, page to open) from GitHub's latest-release answer, or None when it isn't a final
    release. The page is built from the tag, never taken from the answer.

    >>> parse_latest('{"tag_name": "v1.2.0", "html_url": "https://elsewhere.example/", "draft": false, "prerelease": false}')
    ('1.2.0', 'https://github.com/jackneil/snipjack/releases/tag/v1.2.0')
    >>> parse_latest('{"tag_name": "v1.3.0", "prerelease": true}'), parse_latest('{"tag_name": "v2.0.0", "draft": true}')
    (None, None)
    >>> parse_latest('{"tag_name": "v1.3.0-beta"}'), parse_latest('{"tag_name": "v1.2/../x"}'), parse_latest("[]")
    (None, None, None)
    >>> parse_latest("not json")
    """
    try:
        release = json.loads(json_text)
    except ValueError:
        return None
    if not isinstance(release, dict) or release.get("draft") or release.get("prerelease"):
        return None
    tag = release.get("tag_name")
    if not isinstance(tag, str) or not _FINAL_TAG_RE.fullmatch(tag):
        return None
    return tag.lstrip("v"), f"{RELEASES_PAGE}/tag/{tag}"


def update_due(last, now, every=86400):
    """True when it's time to ask about new versions again: never asked, a day gone, or a clock
    that went backwards.

    >>> update_due(None, 100.0), update_due(100.0, 50000.0), update_due(100.0, 86500.0), update_due(900.0, 100.0)
    (True, False, True, True)
    """
    if not isinstance(last, (int, float)):
        return True
    return now - last >= every or now < last


# ---- boxes and spots ----

def valid_box(value, monitors):
    """The saved copy area as a tuple, or None when it is missing, malformed, empty, or not all on
    the monitors (each a (left, top, right, bottom) rect): its corners and center must each be on
    one, so a box partly off every monitor is refused.

    >>> monitors = [(0, 0, 1920, 1080)]
    >>> valid_box([10, 20, 330, 260], monitors), valid_box(["10", 20.7, 330, 260], monitors)
    ((10, 20, 330, 260), (10, 20, 330, 260))
    >>> valid_box([5000, 5000, 5100, 5100], monitors), valid_box([1800, 10, 2000, 50], monitors)
    (None, None)
    >>> valid_box(None, monitors), valid_box([1, 2, 3], monitors), valid_box([10, 10, 10, 50], monitors)
    (None, None, None)
    """
    try:
        box = tuple(int(v) for v in value)
    except (TypeError, ValueError):
        return None
    if len(box) != 4 or box[2] <= box[0] or box[3] <= box[1]:
        return None
    return box if box_on_monitors(box, monitors) else None


def valid_spot(value, monitors):
    """The saved paste spot as (x, y), or None when it is missing, malformed or on no monitor.
    Only for a spot with no window to follow: one that has a window is followed first and the
    point it lands on is checked (on_monitors).

    >>> monitors = [(0, 0, 1920, 1080)]
    >>> valid_spot({"x": 500, "y": 600}, monitors), valid_spot([500, 600], monitors)
    ((500, 600), (500, 600))
    >>> valid_spot({"x": 5000, "y": 600}, monitors), valid_spot({"x": 1}, monitors), valid_spot(None, monitors)
    (None, None, None)
    """
    spot = _spot_dict(value)
    if spot is None:
        return None
    x, y = spot["x"], spot["y"]
    return (x, y) if on_monitors((x, y), monitors) else None


def saved_point(value):
    """A saved paste spot as (x, y), or None when it is missing or malformed (where it is on the
    screen is checked once it has been followed).

    >>> saved_point({"x": 5000, "y": 600}), saved_point([1, 2]), saved_point("junk")
    ((5000, 600), (1, 2), None)
    """
    spot = _spot_dict(value)
    return None if spot is None else (spot["x"], spot["y"])


def drag_box(start, end, origin=(0, 0), min_size=3):
    """The screen box from a drag across the frozen screenshot, or None when it is too small
    to mean anything. start and end are canvas points; origin is where the canvas sits.

    >>> drag_box((520, 390), (200, 150), (-1920, 0))
    (-1720, 150, -1400, 390)
    >>> drag_box((10, 10), (12, 40)) is None
    True
    """
    left, right = sorted((start[0], end[0]))
    top, bottom = sorted((start[1], end[1]))
    if right - left < min_size or bottom - top < min_size:
        return None
    return left + origin[0], top + origin[1], right + origin[0], bottom + origin[1]


def picker_is_click(start, end, threshold=6):
    """True when press-to-release stayed within threshold pixels on both axes (a click, not an
    accidental thin drag).

    >>> picker_is_click((100, 100), (105, 102)), picker_is_click((100, 100), (106, 100)), picker_is_click((100, 100), (110, 101))
    (True, False, False)
    """
    return max(abs(end[0] - start[0]), abs(end[1] - start[1])) < threshold


def drag_dimensions_text(rect):
    """Live W x H label while dragging an area in the picker.

    >>> drag_dimensions_text((10, 20, 330, 260))
    '320 × 240'
    """
    return f"{rect[2] - rect[0]} × {rect[3] - rect[1]}"


def absolute_coords(x, y, screen):
    """A screen point as the 0..65535 numbers a synthetic absolute mouse event takes across the
    whole virtual screen. Windows maps n back to left + floor(n * width / 65536), so round up.

    >>> screen = (-1080, 0, 4520, 2112)
    >>> absolute_coords(-1080, 0, screen), absolute_coords(508, 601, screen)
    ((0, 0), (23025, 18650))
    >>> nx, ny = absolute_coords(3439, 2111, screen)
    >>> -1080 + nx * 4520 // 65536, ny * 2112 // 65536
    (3439, 2111)
    """
    vx, vy, vw, vh = screen
    return ((x - vx) * 65536 + vw - 1) // vw, ((y - vy) * 65536 + vh - 1) // vh


def anchor_spot(spot, rect):
    """Where a paste spot sits in its window, for following the window later: for each axis, the
    edge it is nearer to and how far it is from that edge. A text box near the bottom of a chat
    window stays near the bottom when the window grows. Taken from the spot and the window's rect
    as they were when the spot was picked (settings keep both, and a paste never changes them).

    >>> anchor_spot((350, 420), (300, 400, 1060, 700))
    (('left', 50), ('top', 20))
    >>> anchor_spot((1000, 680), (300, 400, 1060, 700))
    (('right', 60), ('bottom', 20))
    """
    left, top, right, bottom = rect
    x, y = spot
    across = ("left", x - left) if x - left <= right - x else ("right", right - x)
    down = ("top", y - top) if y - top <= bottom - y else ("bottom", bottom - y)
    return across, down


def follow_spot(spot, old_rect, new_rect):
    """Where the paste spot is now: on each axis, the same distance from the window's nearer edge
    as when it was picked (see anchor_spot). Without the old rect (settings from the old tool) or
    the new one, it stays put.

    >>> follow_spot((350, 420), [300, 400, 1060, 700], [500, 100, 1300, 440])
    (550, 120)
    >>> follow_spot((1000, 680), [300, 400, 1060, 700], [300, 400, 1260, 900])  # it grew: still near the bottom right
    (1200, 880)
    >>> follow_spot((350, 420), None, [500, 100, 1300, 440]), follow_spot((350, 420), [300, 400, 1060, 700], None)
    ((350, 420), (350, 420))
    """
    if not old_rect or not new_rect:
        return tuple(spot)
    (across, dx), (down, dy) = anchor_spot(spot, old_rect)
    left, top, right, bottom = new_rect
    return (left + dx if across == "left" else right - dx), (top + dy if down == "top" else bottom - dy)


def box_points(box):
    """The points of a box that have to be on a monitor: its four corners and its center.

    >>> box_points((0, 0, 100, 50))
    [(0, 0), (99, 0), (0, 49), (99, 49), (50, 25)]
    """
    left, top, right, bottom = box
    return [(left, top), (right - 1, top), (left, bottom - 1), (right - 1, bottom - 1),
            ((left + right) // 2, (top + bottom) // 2)]


def on_monitors(point, monitors):
    """True when a point is on one of the monitors, each a (left, top, right, bottom) rect.

    >>> monitors = [(0, 0, 1920, 1080), (1920, 0, 3840, 1440)]
    >>> on_monitors((100, 100), monitors), on_monitors((2000, 1200), monitors), on_monitors((100, 1200), monitors)
    (True, True, False)
    """
    x, y = point
    return any(left <= x < right and top <= y < bottom for left, top, right, bottom in monitors)


def box_on_monitors(box, monitors):
    """True when a box's corners and center are all on monitors (it may span two of them).

    >>> monitors = [(0, 0, 1920, 1080), (1920, 0, 3840, 1440)]
    >>> box_on_monitors((1800, 100, 2100, 300), monitors)  # across the two
    True
    >>> box_on_monitors((1800, 1000, 2100, 1200), monitors)  # its bottom-left corner is under the first monitor
    False
    """
    return all(on_monitors(point, monitors) for point in box_points(box))


def window_under(windows, x, y):
    """The first window, of windows listed front to back, whose rect holds the point, or None.

    >>> wins = [{"id": 1, "rect": [100, 100, 300, 200]}, {"id": 2, "rect": [0, 0, 800, 600]}]
    >>> window_under(wins, 150, 150)["id"], window_under(wins, 50, 50)["id"], window_under(wins, 900, 50)
    (1, 2, None)
    """
    return next((w for w in windows if w.get("rect") and on_monitors((x, y), [w["rect"]])), None)


def screen_under(monitors, x, y):
    """The (left, top, right, bottom) of the monitor holding the point, or None.

    >>> screen_under([(0, 0, 2560, 1440), (2560, 0, 4480, 1080)], 3000, 500)
    (2560, 0, 4480, 1080)
    """
    return next((tuple(m) for m in monitors if on_monitors((x, y), [m])), None)


def outline_box(box, monitors, pad=3, inset=2):
    """Where Show what's picked draws its outline around box: pad pixels outside it, but each side
    kept inset pixels inside the monitor that side is on, so a whole screen's outline shows and
    never spills onto the monitor beside it.

    >>> monitors = [(0, 0, 3440, 1440), (-1080, 192, 0, 2112)]
    >>> outline_box((0, 0, 3440, 1440), monitors), outline_box((-1080, 192, 0, 2112), monitors)
    ((2, 2, 3438, 1438), (-1078, 194, -2, 2110))
    >>> outline_box((100, 100, 400, 300), monitors), outline_box((-200, 300, 200, 500), monitors)
    ((97, 97, 403, 303), (-203, 297, 203, 503))
    """
    left, top, right, bottom = box
    mid_x, mid_y = (left + right) // 2, (top + bottom) // 2
    x0, y0, x1, y1 = left - pad, top - pad, right + pad, bottom + pad
    side = screen_under(monitors, left, mid_y)
    x0 = max(x0, side[0] + inset) if side else x0
    side = screen_under(monitors, right - 1, mid_y)
    x1 = min(x1, side[2] - inset) if side else x1
    side = screen_under(monitors, mid_x, top)
    y0 = max(y0, side[1] + inset) if side else y0
    side = screen_under(monitors, mid_x, bottom - 1)
    y1 = min(y1, side[3] - inset) if side else y1
    return x0, y0, x1, y1


def tag_spot(box, monitors, room=40, inset=16):
    """Where Show what's picked puts its words for box, as (x, y, anchor): above it, else below
    it, else inside its top (a whole screen), with room measured on the monitor of that side.

    >>> monitors = [(0, 0, 3440, 1440), (-1080, 192, 0, 2112)]
    >>> tag_spot((100, 200, 400, 300), monitors), tag_spot((100, 10, 400, 300), monitors)
    ((97, 190, 'sw'), (97, 310, 'nw'))
    >>> tag_spot((0, 0, 3440, 1440), monitors), tag_spot((-1080, 192, 0, 2112), monitors)
    ((16, 16, 'nw'), (-1064, 208, 'nw'))
    """
    left, top, right, bottom = box
    mid_x = (left + right) // 2
    home = screen_under(monitors, left, top) or screen_under(monitors, mid_x, (top + bottom) // 2)
    x = max(left - 3, home[0] + 4) if home else left - 3
    above = screen_under(monitors, mid_x, top)
    if above is None or top - above[1] > room:
        return x, top - 10, "sw"
    below = screen_under(monitors, mid_x, bottom - 1)
    if below is None or below[3] - bottom > room:
        return x, bottom + 10, "nw"
    return (max(left, home[0]) if home else left) + inset, (max(top, home[1]) if home else top) + inset, "nw"


def spot_tag_placement(spot, screen, label_w, label_h, offset=28, margin=12):
    """Where Show what's picked puts its blue tag for spot, kept inside screen=(l, t, r, b).

    >>> scr = (0, 0, 1920, 1080)
    >>> spot_tag_placement((500, 500), scr, 240, 28)
    (528, 472, 'sw')
    >>> spot_tag_placement((1800, 500), scr, 240, 28)
    (1772, 472, 'se')
    >>> spot_tag_placement((500, 20), scr, 240, 28)
    (528, 48, 'nw')
    >>> spot_tag_placement((1850, 20), scr, 240, 28)
    (1822, 48, 'ne')
    """
    sx, sy = spot
    sl, st, sr, sb = screen
    candidates = (
        (sx + offset, sy - offset, "sw", sx + offset, sy - offset - label_h),
        (sx - offset, sy - offset, "se", sx - offset - label_w, sy - offset - label_h),
        (sx + offset, sy + offset, "nw", sx + offset, sy + offset),
        (sx - offset, sy + offset, "ne", sx - offset - label_w, sy + offset),
    )
    for ax, ay, anchor, bx, by in candidates:
        if sl + margin <= bx and bx + label_w <= sr - margin and st + margin <= by and by + label_h <= sb - margin:
            return ax, ay, anchor
    x = min(max(sx + offset, sl + margin), max(sl + margin, sr - margin - label_w))
    y = min(max(sy + offset, st + margin), max(st + margin, sb - margin - label_h))
    return x, y, "nw"


def find_screen(rect, monitors):
    """The monitor a saved screen is now: the one with the same top-left corner, which stays put
    when the resolution changes. None once no monitor starts there.

    >>> find_screen([0, 0, 2560, 1440], [(0, 0, 1920, 1080), (1920, 0, 3840, 1080)])
    (0, 0, 1920, 1080)
    >>> find_screen([2560, 0, 4480, 1080], [(0, 0, 2560, 1440)]) is None
    True
    """
    return next((tuple(m) for m in monitors if tuple(m[:2]) == tuple(rect[:2])), None)


def choose_window(windows, target, exclude=(), strict=False):
    """The window a paste should go to, from windows listed front to back, or None. Titles are
    compared after normalize_title. It never falls back to some other window of the same app.

    Not strict (a paste from the shortcut or the window): the saved window while it's alive with
    the same app and class, whatever its title (a browser window's title is its current tab);
    else a window of that app and class with the same title, as when the window was closed and
    opened again. Strict (watching): only the saved window, alive, with the same app, class and
    title.

    >>> wins = [{"id": 1, "exe": "a.exe", "cls": "X", "title": "Other"},
    ...         {"id": 2, "exe": "a.exe", "cls": "X", "title": "(2) Chat"},
    ...         {"id": 3, "exe": "b.exe", "cls": "X", "title": "Chat"}]
    >>> choose_window(wins, {"id": 2, "exe": "a.exe", "cls": "X", "title": "Renamed"})["id"]
    2
    >>> choose_window(wins, {"id": 2, "exe": "a.exe", "cls": "X", "title": "Renamed"}, strict=True) is None
    True
    >>> choose_window(wins, {"id": 2, "exe": "a.exe", "cls": "X", "title": "Chat"}, strict=True)["id"]
    2
    >>> choose_window(wins, {"id": 3, "exe": "a.exe", "cls": "X", "title": "Chat"})["id"]
    2
    >>> choose_window(wins, {"id": 9, "exe": "a.exe", "cls": "X", "title": "Gone"}) is None
    True
    >>> choose_window(wins, {"exe": "a.exe", "cls": "X", "title": "Chat"}, exclude={2}) is None
    True
    >>> choose_window(wins, {"id": 9, "exe": "c.exe", "cls": "X"}) is None
    True
    """
    if not target:
        return None
    kind = [w for w in windows if same_window_kind(w, target) and w["id"] not in exclude]
    saved = target.get("id")
    alive = [w for w in kind if saved is not None and w["id"] == saved]
    title = normalize_title(target.get("title"))
    if strict:
        return next((w for w in alive if normalize_title(w.get("title")) == title), None)
    if alive:
        return alive[0]
    return next((w for w in kind if normalize_title(w.get("title")) == title), None)


_UNREAD_LEAD = re.compile(r"^\s*(?:[●•*]\s+|\(\d{1,4}\+?\)\s*|\[\d{1,4}\+?\]\s*)+")
_UNREAD_TAIL = re.compile(r"(?:\s*\(\d{1,4}\+?\)|\s*\[\d{1,4}\+?\])+\s*$")


def normalize_title(title):
    """A window title without the parts an app changes on its own: unread counts like "(3) ",
    " (12)" or "[2]", and a leading "● " or "* " (an unsaved or a new-message mark).

    >>> normalize_title("(3) Slack | general")
    'Slack | general'
    >>> normalize_title("Inbox (12)"), normalize_title("[2] Chat"), normalize_title("● notes.txt - Editor")
    ('Inbox', 'Chat', 'notes.txt - Editor')
    >>> normalize_title("* untitled"), normalize_title("(99+) Team chat"), normalize_title("  Plain  "), normalize_title(None)
    ('untitled', 'Team chat', 'Plain', '')
    >>> normalize_title("2*3 = 6"), normalize_title("Version (beta)")
    ('2*3 = 6', 'Version (beta)')
    """
    text = str(title or "")
    return _UNREAD_TAIL.sub("", _UNREAD_LEAD.sub("", text)).strip()


def app_name(target):
    """The paste spot's app, as a person would name it.

    >>> app_name({"exe": "slack.exe"}), app_name({"exe": "Google Chrome"}), app_name(None)
    ('Slack', 'Google Chrome', 'the app')
    """
    if not target or not target.get("exe"):
        return "the app"
    name = Path(target["exe"]).stem if str(target["exe"]).lower().endswith(".exe") else str(target["exe"])
    return name[:1].upper() + name[1:]


_TITLE_SEPARATORS = (" - ", " — ", " – ", " | ")  # Firefox ends its titles with an em dash


def title_without_app(title, app):
    """A window title without a last part that names its app, which the words around it name
    already: "Sales dashboard - Google Chrome" in Chrome is "Sales dashboard". For showing only;
    finding a window again goes by the whole title.

    >>> title_without_app("Sales dashboard - Google Chrome", "Chrome")
    'Sales dashboard'
    >>> title_without_app("app.py - snipjack - Visual Studio Code", "Code")
    'app.py - snipjack'
    >>> title_without_app("Notes — Mozilla Firefox", "Firefox"), title_without_app("Notepad", "Notepad")
    ('Notes', 'Notepad')
    >>> title_without_app("Budget - Q3", "Excel"), title_without_app(" - Notepad", "Notepad")
    ('Budget - Q3', ' - Notepad')
    """
    low = app.lower()
    for separator in _TITLE_SEPARATORS:
        head, found, tail = title.rpartition(separator)
        if found and head.strip() and low in tail.lower():
            return head.strip()
    return title


def window_words(target, missing="the window"):
    """A window in words, the same way everywhere: its app, then its title without the unread
    count and without the app's own name. Lowercase, for the middle of a sentence; missing when
    there is no window.

    >>> window_words({"exe": "slack.exe", "title": "(3) general"})
    "the Slack window 'general'"
    >>> window_words({"exe": "chrome.exe", "title": "Sales dashboard - Google Chrome"})
    "the Chrome window 'Sales dashboard'"
    >>> window_words({"exe": "notepad.exe", "title": ""}), window_words(None), window_words(None, "something else")
    ('the Notepad window', 'the window', 'something else')
    """
    if not target:
        return missing
    title = shown_title(target)
    return f"the {app_name(target)} window" + (f" '{title}'" if title else "")


def shown_title(target):
    """A window's title as the words about it show it: no unread count, no app name at the end,
    and cut at 40 characters.

    >>> shown_title({"exe": "chrome.exe", "title": "(1) Sales dashboard - Google Chrome"})
    'Sales dashboard'
    >>> shown_title({"exe": "a.exe", "title": "x" * 45}), shown_title({"exe": "a.exe"})
    ('xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx…', '')
    """
    title = title_without_app(normalize_title(target.get("title")), app_name(target))
    return f"{title[:40]}{'…' if len(title) > 40 else ''}"


def not_open_message(target):
    """What a paste says when its window can't be found.

    >>> not_open_message({"exe": "slack.exe", "title": "general"})
    "Didn't paste: the Slack window 'general' it pastes into isn't open. Pick the paste spot again."
    """
    return f"Didn't paste: {window_words(target)} it pastes into isn't open. Pick the paste spot again."


def other_tab(saved_target, window_now, copies_from_it):
    """True when the paste spot's window is now showing another tab: its title now differs from
    the one the spot was picked in (after normalize_title) and what it copies is in that same
    window. A title change alone is fine (a page renames itself, a chat counts unread), and so is
    a source in another window. copies_from_it is a bool, or a function asked only when the
    titles differ. An empty title (a Mac without Screen Recording gives no titles) says nothing.

    >>> saved = {"exe": "chrome.exe", "title": "Team notes - Google Chrome"}
    >>> other_tab(saved, {"title": "Sales dashboard - Google Chrome"}, True)
    True
    >>> other_tab(saved, {"title": "Sales dashboard - Google Chrome"}, False)
    False
    >>> other_tab(saved, {"title": "(3) Team notes - Google Chrome"}, True)
    False
    >>> other_tab(saved, {"title": ""}, True), other_tab({"title": ""}, {"title": "Sales"}, True)
    (False, False)
    >>> asked = []
    >>> other_tab(saved, {"title": "Team notes - Google Chrome"}, lambda: asked.append(1) or True), asked
    (False, [])
    >>> other_tab(saved, {"title": "Inbox"}, lambda: asked.append(1) or True), asked
    (True, [1])
    """
    before = normalize_title((saved_target or {}).get("title"))
    now = normalize_title((window_now or {}).get("title"))
    if not before or not now or before == now:
        return False
    return bool(copies_from_it() if callable(copies_from_it) else copies_from_it)


TAB_HIDDEN = ("If what it copies is on another tab, drag one of the two tabs into its own window and put the "
              "windows side by side: a tab that isn't showing can't be copied or pasted into.")


def other_tab_message(target, lead="Didn't paste"):
    """What a paste (or a watch, with its own lead) says when other_tab is true: target is the
    paste spot's window as it was picked. A changed title is all it knows, so it says that, and
    gives the way out when the title changed for another reason (pick the spot again).

    >>> other_tab_message({"exe": "chrome.exe", "title": "Team notes - Google Chrome"})
    "Didn't paste: the Chrome window's title changed since the paste spot was picked in 'Team notes', so it's probably showing another tab. If it's the right tab now, pick the paste spot again. If what it copies is on another tab, drag one of the two tabs into its own window and put the windows side by side: a tab that isn't showing can't be copied or pasted into."
    >>> other_tab_message({"exe": "Google Chrome", "title": "(2) Inbox"}, lead="Can't watch").split(", so")[0]
    "Can't watch: the Google Chrome window's title changed since the paste spot was picked in 'Inbox'"
    """
    return f"{lead}: the {app_name(target)} window's title changed since the paste spot was picked in " \
           f"'{shown_title(target)}', so it's probably showing another tab. If it's the right tab now, pick the " \
           f"paste spot again. {TAB_HIDDEN}"


def same_window_note(target):
    """The note after a paste spot is picked in the window that what it copies is in too.

    >>> same_window_note({"exe": "chrome.exe", "title": "Team notes - Google Chrome"})
    "What it copies is in this same Chrome window. If they're on two tabs, that won't work: drag one tab into its own window and put the windows side by side."
    """
    return f"What it copies is in this same {app_name(target)} window. If they're on two tabs, that won't work: " \
           "drag one tab into its own window and put the windows side by side."


# ---- a person at the keyboard ----

IDLE_MARGIN_S = 0.1  # the OS idle clock moves in 15 to 16 ms steps on Windows (measured), plus room


def person_touched(idle, now, since, injected=None, margin=IDLE_MARGIN_S):
    """True when a person pressed a key or moved the mouse after time since. idle is the OS's
    seconds since the last input of any kind, which counts this app's own synthetic input too
    (measured on Windows: SendInput resets it; moving or pinning the cursor doesn't), so only input
    after both since and the app's last synthetic event (injected) can be the person's. now, since
    and injected are on one clock (time.monotonic); plat.last_injected() is 0.0 before the first,
    which is before any since, and None means the same.

    >>> person_touched(idle=10.0, now=100.0, since=95.0)
    False
    >>> person_touched(idle=2.0, now=100.0, since=95.0)
    True
    >>> person_touched(idle=0.0, now=100.0, since=95.0, injected=99.98)  # only our own click
    False
    >>> person_touched(idle=0.5, now=100.0, since=95.0, injected=98.0)  # input after our click
    True
    >>> person_touched(idle=4.95, now=100.0, since=95.0)  # within the margin
    False
    >>> person_touched(idle=2.0, now=100.0, since=95.0, injected=0.0)  # nothing injected yet
    True
    """
    after = since if injected is None else max(since, injected)
    return idle < now - after - margin


def person_idle(idle, now, seconds, injected=None, margin=IDLE_MARGIN_S):
    """True when no person has touched the keyboard or mouse for at least seconds (see
    person_touched).

    >>> person_idle(idle=5.0, now=100.0, seconds=3)
    True
    >>> person_idle(idle=1.0, now=100.0, seconds=3)
    False
    >>> person_idle(idle=1.0, now=100.0, seconds=3, injected=99.0)  # that second is our own send
    True
    """
    return not person_touched(idle, now, now - seconds, injected, margin)


def target_record(window):
    """What settings keep about the paste spot's window.

    >>> target_record({"exe": "a.exe", "cls": "X", "title": "Chat", "rect": [1, 2, 3, 4], "id": 7, "extra": 1})
    {'exe': 'a.exe', 'cls': 'X', 'title': 'Chat', 'rect': [1, 2, 3, 4], 'id': 7}
    """
    return {key: window.get(key) for key in ("exe", "cls", "title", "rect", "id")}


def rects_overlap(a, b):
    """True when two (left, top, right, bottom) rects share any area.

    >>> rects_overlap((0, 0, 10, 10), (5, 5, 20, 20)), rects_overlap((0, 0, 10, 10), (10, 0, 20, 10))
    (True, False)
    """
    return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]


def ring(point, radius):
    """The square of the given radius around a point.

    >>> ring((100, 50), 40)
    (60, 10, 140, 90)
    """
    x, y = point
    return x - radius, y - radius, x + radius, y + radius


# ---- windows, in words ----

def same_window_kind(now, saved):
    """True when the window under the spot now is the same app and window class as when
    the spot was picked (the title may differ).

    >>> same_window_kind({"exe": "a.exe", "cls": "X", "title": "one"}, {"exe": "a.exe", "cls": "X", "title": "two"})
    True
    >>> same_window_kind({"exe": "a.exe", "cls": "X"}, {"exe": "a.exe", "cls": "Y"}), same_window_kind(None, {"exe": "a.exe"})
    (False, False)
    """
    return bool(now and saved) and (now["exe"], now["cls"]) == (saved.get("exe"), saved.get("cls"))


def area_text(box):
    """The panel's line for the copy area.

    >>> area_text((10, 20, 330, 260)), area_text(None)
    ('320 × 240 at 10, 20', 'Not picked yet')
    """
    return f"{box[2] - box[0]} × {box[3] - box[1]} at {box[0]}, {box[1]}" if box else "Not picked yet"


def source_text(source, box, monitors=()):
    """The panel's line for what it copies: the area's size and place, the window, or the screen.

    >>> source_text({"kind": "area"}, (10, 20, 330, 260)), source_text({"kind": "area"}, None)
    ('320 × 240 at 10, 20', 'Not picked yet')
    >>> source_text({"kind": "window", "window": {"exe": "chrome.exe", "title": "(2) Inbox"}}, None)
    "The Chrome window 'Inbox'"
    >>> source_text({"kind": "screen", "screen": {"rect": [2560, 0, 4480, 1080]}}, None,
    ...             [(0, 0, 2560, 1440), (2560, 0, 4480, 1080)])
    'Screen 2, 1920 × 1080'
    >>> source_text({"kind": "screen", "screen": {"rect": [5000, 0, 6000, 900]}}, None, [(0, 0, 2560, 1440)])
    "A screen that isn't connected now"
    """
    if source["kind"] == "window":
        words = window_words(source["window"])
        return words[:1].upper() + words[1:]
    if source["kind"] == "screen":
        rect = find_screen(source["screen"]["rect"], monitors)
        if rect is None:
            return "A screen that isn't connected now"
        number = [tuple(m) for m in monitors].index(rect) + 1
        return f"Screen {number}, {rect[2] - rect[0]} × {rect[3] - rect[1]}"
    return area_text(box)


def source_rect(source, box, monitors):
    """Where what it copies is, for the Snip tab's picture: the area, the window where it was
    picked, or the screen (None once that screen isn't connected).

    >>> source_rect({"kind": "area"}, (10, 20, 330, 260), [])
    (10, 20, 330, 260)
    >>> source_rect({"kind": "window", "window": {"rect": [0, 0, 800, 600]}}, None, [])
    (0, 0, 800, 600)
    >>> source_rect({"kind": "screen", "screen": {"rect": [0, 0, 2560, 1440]}}, None, [(0, 0, 1920, 1080)])
    (0, 0, 1920, 1080)
    """
    if source["kind"] == "window":
        rect = source["window"].get("rect")
        return tuple(rect) if rect else None
    if source["kind"] == "screen":
        return find_screen(source["screen"]["rect"], monitors)
    return box


def spot_text(spot, target):
    """The panel's line for the paste spot.

    >>> spot_text((500, 600), {"exe": "notepad.exe", "title": "Team notes - Notepad"}), spot_text(None, None)
    ("The Notepad window 'Team notes' at 500, 600", 'Not picked yet')
    """
    if not (spot and target):
        return "Not picked yet"
    words = window_words(target)
    return f"{words[:1].upper()}{words[1:]} at {spot[0]}, {spot[1]}"


def spot_hover_hint(window, previous_target, source_window_id=None):
    """Live preview (text, warning) while hovering in Pick paste spot mode.

    >>> spot_hover_hint(None, None)
    ('Click inside an app window', True)
    >>> spot_hover_hint({"exe": "Raycast", "layer": 3, "title": "Raycast"}, None)
    ("Floating window (can't paste here)", True)
    >>> spot_hover_hint({"id": 7, "exe": "WINWORD.EXE", "title": "Notes - Word"}, None)
    ("The WINWORD window 'Notes - Word' · Add it under the last one", False)
    >>> spot_hover_hint({"id": 7, "exe": "chrome.exe", "title": "Quiz - Google Chrome"}, None, source_window_id=7)
    ("The Chrome window 'Quiz' · same window as Copy from", True)
    """
    if window is None:
        return "Click inside an app window", True
    if window.get("layer", 0) != 0:
        return "Floating window (can't paste here)", True
    words = window_words(window)
    text = words[:1].upper() + words[1:]
    if source_window_id is not None and window.get("id") == source_window_id:
        return f"{text} · same window as Copy from", True
    guess = kind_for_new_spot(previous_target, window)
    if guess is not None:
        text = f"{text} · {KIND_NAMES[guess]}"
    return text, False


def watch_pill_text(sent, paused=None, saving=False):
    """Short status for the on-screen Watch pill.

    >>> watch_pill_text(0), watch_pill_text(3), watch_pill_text(1, "Paused: the window it pastes into is covering the area.")
    ('Watching', 'Watching · 3 sent', 'Paused: covered')
    >>> watch_pill_text(2, "Waiting to send: someone is using the keyboard or mouse.")
    'Waiting to send'
    """
    if paused:
        low = paused.lower()
        if low.startswith("waiting to send"):
            return "Waiting to send"
        if "locked" in low:
            return "Paused: screen locked"
        if "minimized" in low or "hidden" in low:
            return "Paused: minimized"
        if "covering" in low or "covers" in low or "on the screen" in low:
            return "Paused: covered"
        return "Paused"
    if saving:
        return f"Watching · {sent} saved"
    return f"Watching · {sent} sent" if sent else "Watching"


def answer_summary(answer_settings, backend_name):
    """One-line summary beside Answer it options... on the Snip tab.

    >>> answer_summary({"submit": False, "prompt": False}, "Claude")
    'Answer it: Claude · Submit off'
    >>> answer_summary({"submit": True, "prompt": True}, "Chat window")
    'Answer it: Chat window · Ask before each run · Submit on'
    >>> answer_summary({"submit": False, "recheck": "choices"}, "Codex")
    'Answer it: Codex · Submit off · Timers allowed'
    """
    parts = [backend_name]
    if answer_settings.get("prompt"):
        parts.append("Ask before each run")
    parts.append("Submit on" if answer_settings.get("submit") else "Submit off")
    if answer_settings.get("recheck") == "choices":  # the looser check, kept in sight
        parts.append("Timers allowed")
    return "Answer it: " + " · ".join(parts)


def status_tone(text, watching=False):
    """Semantic tone for the status bar dot: 'idle', 'watch', 'error', 'warn', or 'ok'.

    >>> [status_tone(""), status_tone("Watching: 1 sent", True), status_tone("Didn't paste: x"), status_tone("Paused: x"), status_tone("Copied.")]
    ['idle', 'watch', 'error', 'warn', 'ok']
    >>> [status_tone("The paste spot's window wasn't in front, so nothing was pasted."), status_tone("Pasted 10x10 into Notepad, but the message was skipped."), status_tone("The question changed while it was being answered, so nothing was clicked."), status_tone("You were using the keyboard or mouse, so it didn't click."), status_tone("Stopped watching after 3 tries: x")]
    ['error', 'warn', 'error', 'warn', 'error']
    """
    if not (text or "").strip():
        return "watch" if watching else "idle"
    low = text.strip().lower()
    if low.startswith(("didn't", "couldn't", "can't", "stopped watching:", "stopped watching. something went wrong",
                       "stopped watching after 3 tries:", "the paste spot", "the question's window",
                       "the question changed", "the update", "something went wrong", "something covered",
                       "no text found", "no words", "no choices", "no window")):
        return "error"
    if (low.startswith(("paused:", "waiting to send", "cancelled", "stopped", "you were using",
                        "answer it", "not usable", "nothing ", "check "))
            or (low.startswith("pasted ") and ", but " in low)):
        return "warn"
    if watching:
        return "watch"
    return "ok"


def button_keys(hotkeys, action):
    """The shortcut a button shows beside its name: the keys, or nothing when the action has no
    usable shortcut (the Shortcuts tab is where an unusable one is spelled out).

    >>> button_keys({"paste": "ctrl+alt+v", "text": "", "watch": "zz"}, "paste")
    'Ctrl+Alt+V'
    >>> button_keys({"paste": "ctrl+alt+v", "text": "", "watch": "zz"}, "text"), button_keys({"watch": "zz"}, "watch")
    ('', '')
    """
    return _shown(hotkeys, action) or ""


def screen_map(monitors, width, height, box=None, spot=None, least=3):
    """Where everything goes in the panel's small picture of the screens, at most width by height
    and the same shape as the desktop: {"size": (w, h), "screens": [rect, ...], "box": rect or
    None, "spot": (x, y) or None}, all in the picture's own pixels from its top left corner. The
    copy area is never drawn thinner than least pixels, so a small one can still be seen. An area
    or a spot that is off every monitor is left out; with no monitors there is no picture.

    >>> found = screen_map([(0, 0, 1920, 1080)], 192, 120, box=(160, 140, 800, 500), spot=(1180, 640))
    >>> found["size"], found["screens"], found["box"], found["spot"]
    ((192, 108), [(0, 0, 192, 108)], (16, 14, 80, 50), (118, 64))

    A second monitor to the left and higher up, a sliver of an area, and a spot that is on neither:

    >>> found = screen_map([(0, 0, 1920, 1080), (-1280, -200, 0, 824)], 160, 100, box=(-1000, 0, -990, 400), spot=(-100, 900))
    >>> found["size"], found["screens"], found["box"], found["spot"]
    ((160, 64), [(64, 10, 160, 64), (0, 0, 64, 51)], (12, 10, 15, 30), None)
    >>> screen_map([(0, 0, 1920, 1080)], 192, 120, box=(5000, 5000, 5100, 5100))["box"], screen_map([], 192, 120)
    (None, {'size': (0, 0), 'screens': [], 'box': None, 'spot': None})
    """
    nothing = {"size": (0, 0), "screens": [], "box": None, "spot": None}
    monitors = [tuple(m) for m in monitors or () if m[2] > m[0] and m[3] > m[1]]
    if not monitors or width <= 0 or height <= 0:
        return nothing
    left, top = min(m[0] for m in monitors), min(m[1] for m in monitors)
    right, bottom = max(m[2] for m in monitors), max(m[3] for m in monitors)
    scale = min(width / (right - left), height / (bottom - top))
    w, h = max(1, round((right - left) * scale)), max(1, round((bottom - top) * scale))

    def place(rect):
        return (round((rect[0] - left) * scale), round((rect[1] - top) * scale),
                round((rect[2] - left) * scale), round((rect[3] - top) * scale))

    def grown(low, high, limit):
        """low..high made at least `least` long, kept inside 0..limit."""
        if high - low < least:
            low = max(0, min((low + high - least) // 2, limit - least))
            high = low + least
        return low, high

    drawn = None
    if box and any(rects_overlap(box, m) for m in monitors):
        x0, y0, x1, y1 = place(box)
        (x0, x1), (y0, y1) = grown(x0, x1, w), grown(y0, y1, h)
        drawn = (x0, y0, x1, y1)
    point = None
    if spot and on_monitors(spot, monitors):
        point = (min(w - 1, round((spot[0] - left) * scale)), min(h - 1, round((spot[1] - top) * scale)))
    return {"size": (w, h), "screens": [place(m) for m in monitors], "box": drawn, "spot": point}
