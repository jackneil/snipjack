"""Pure logic for Jacked Magic Snipper: no ctypes, no Tk, no OS calls beyond plain file IO.

Data folder, settings v2 (load, save, defaults, migration from the old v1 file), hotkey
strings ("ctrl+alt+a" to a structured combo and back, plus the "Ctrl+Alt+A" display form),
instance names, and the box and spot math the app layer needs.
"""
import json
import os
import re
import sys
from pathlib import Path

from . import APP_NAME, BUNDLE_ID, REPO

SETTINGS_VERSION = 2
SETTINGS_FILE = "settings.json"
LOG_FILE = "snipper.log"
ICON_FILE = "snipper.ico"
WATCH_ICON_FILE = "snipper-watch.ico"

HOTKEY_ACTIONS = ("pick", "again", "paste", "panel", "text", "watch")
ACTIVE_HOTKEYS = HOTKEY_ACTIONS
DEFAULT_HOTKEYS = {"pick": "ctrl+alt+a", "again": "ctrl+alt+c", "paste": "ctrl+alt+v",
                   "panel": "ctrl+alt+p", "text": "ctrl+alt+t", "watch": "ctrl+alt+w"}
ACTION_NAMES = {"pick": "Pick a new area", "again": "Copy the area again", "paste": "Copy and paste now",
                "panel": "Open this window", "text": "Copy as text", "watch": "Watch the area"}
NESTED = ("hotkeys", "history", "watch", "updates")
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
    'C:/Users/someone/AppData/Roaming/Jacked Magic Snipper'
    >>> data_dir("win32", {}, "C:/Users/someone").as_posix()
    'C:/Users/someone/AppData/Roaming/Jacked Magic Snipper'
    >>> data_dir("darwin", {}, "/Users/someone").as_posix()
    '/Users/someone/Library/Application Support/Jacked Magic Snipper'
    >>> data_dir("linux", {}, "/home/someone").as_posix()
    '/home/someone/.local/share/jacked-magic-snipper'
    """
    platform = sys.platform if platform is None else platform
    environ = os.environ if environ is None else environ
    home = Path.home() if home is None else Path(home)
    if platform == "win32":
        base = environ.get("APPDATA")
        return (Path(base) if base else home / "AppData" / "Roaming") / APP_NAME
    if platform == "darwin":
        return home / "Library" / "Application Support" / APP_NAME
    return home / ".local" / "share" / "jacked-magic-snipper"


def instance_names(name="main"):
    r"""The OS names one running copy uses, so a dev or test copy never collides with the main one.

    >>> names = instance_names("main")
    >>> names["mutex"], names["show_event"]
    ('Local\\jacked-magic-snipper-main', 'Local\\jacked-magic-snipper-main-show')
    >>> names["tray_class"], names["tooltip"], names["app_id"]
    ('JackedMagicSnipperTray-main', 'Jacked Magic Snipper: click to open', 'com.jackmd.jackedmagicsnipper')
    >>> test = instance_names("selftest")
    >>> test["mutex"], test["tray_class"], test["tooltip"], test["app_id"]
    ('Local\\jacked-magic-snipper-selftest', 'JackedMagicSnipperTray-selftest', 'Jacked Magic Snipper (dev): click to open', 'com.jackmd.jackedmagicsnipper.selftest')
    >>> names["autostart"], test["autostart"]
    ('Jacked Magic Snipper', 'Jacked Magic Snipper (selftest)')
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
        "mutex": f"Local\\jacked-magic-snipper-{name}",
        "show_event": f"Local\\jacked-magic-snipper-{name}-show",
        "tray_class": f"JackedMagicSnipperTray-{name}",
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
    if not mods:
        raise ValueError(f"{text!r} needs Ctrl, Alt, Shift or Win with the key")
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
    >>> display_hotkey("ctrl+alt+a", mac=True)
    'Control+Option+A'
    """
    mods, key = combo if isinstance(combo, tuple) else parse_hotkey(combo)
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


def capture_combo(keysym, held):
    """What one key press in the Change window means, given the modifiers held: (combo, None)
    when it makes a shortcut, (None, problem) when it can't, (None, None) for a modifier on its
    own (keep waiting for the key).

    >>> capture_combo("Control_L", set())
    (None, None)
    >>> capture_combo("F3", {"ctrl", "alt", "shift"})
    ('ctrl+alt+shift+f3', None)
    >>> capture_combo("a", {"shift"})
    (None, 'Hold Ctrl, Alt or Win with the key.')
    >>> capture_combo("odiaeresis", {"ctrl"})
    (None, "That key can't be part of a shortcut. Try a letter, a number or F1 to F24.")
    """
    if modifier_for_keysym(keysym):
        return None, None
    key = key_for_keysym(keysym)
    if key is None:
        return None, "That key can't be part of a shortcut. Try a letter, a number or F1 to F24."
    if not held & {"ctrl", "alt", "cmd"}:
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
    'Ctrl+Alt+A is already the shortcut for "Pick a new area".'
    """
    return f'{display_hotkey(combo)} is already the shortcut for "{ACTION_NAMES[other]}".'


def display_hotkey_or_off(combo):
    """A settings combo as the Shortcuts tab shows it, whatever the file holds.

    >>> display_hotkey_or_off("ctrl+alt+a"), display_hotkey_or_off(""), display_hotkey_or_off("zz")
    ('Ctrl+Alt+A', 'Off', 'Not usable: zz')
    """
    if combo in (None, ""):
        return "Off"
    try:
        return display_hotkey(combo)
    except ValueError:
        return f"Not usable: {combo}"


def hotkey_id(action):
    """The number the OS knows a hotkey by: its place in HOTKEY_ACTIONS, from 1.

    >>> [hotkey_id(a) for a in ("pick", "again", "paste", "panel", "text", "watch")]
    [1, 2, 3, 4, 5, 6]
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
    >>> _shown({"pick": "ctrl+alt+a"}, "pick"), _shown({"pick": "zz"}, "pick"), _shown({}, "pick")
    ('Ctrl+Alt+A', None, None)
    """
    try:
        return display_hotkey(hotkeys.get(action))
    except ValueError:
        return None


_HINT_WORDS = (("paste", "copies and pastes"), ("again", "only copies"), ("text", "copies the words"),
               ("watch", "watches the area"), ("pick", "picks a new area"))


def shortcuts_hint(hotkeys):
    """The line under the panel's buttons that lists the shortcuts.

    >>> shortcuts_hint(DEFAULT_HOTKEYS)
    'From anywhere: Ctrl+Alt+V copies and pastes, Ctrl+Alt+C only copies, Ctrl+Alt+T copies the words, Ctrl+Alt+W watches the area, Ctrl+Alt+A picks a new area. Ctrl+Alt+P or the tray icon opens this window.'
    >>> shortcuts_hint({"paste": "ctrl+shift+f8"})
    'From anywhere: Ctrl+Shift+F8 copies and pastes. The tray icon opens this window.'
    >>> shortcuts_hint({})
    'The tray icon opens this window.'
    >>> set_mac_words(True); shortcuts_hint({"panel": "ctrl+alt+p"}); set_mac_words(False)
    'Control+Option+P or the menu bar icon opens this window.'
    """
    parts = [f"{shown} {what}" for action, what in _HINT_WORDS
             if action in ACTIVE_HOTKEYS and (shown := _shown(hotkeys, action))]
    panel = _shown(hotkeys, "panel")
    icon = "menu bar icon" if _MAC_WORDS else "tray icon"
    tail = f"{panel} or the {icon} opens this window." if panel else f"The {icon} opens this window."
    return f"From anywhere: {', '.join(parts)}. {tail}" if parts else tail


def tray_menu(hotkeys, watching=False, update=None):
    """The tray menu as (label, action) rows, None for a separator; the first row is the default.

    >>> for row in tray_menu(DEFAULT_HOTKEYS): print(row)
    ('Open Jacked Magic Snipper', 'panel')
    ("Show what's picked", 'show')
    ('Copy and paste now\\tCtrl+Alt+V', 'paste')
    ('Copy the area\\tCtrl+Alt+C', 'again')
    ('Copy as text\\tCtrl+Alt+T', 'text')
    ('Watch the area\\tCtrl+Alt+W', 'watch')
    ('Pick a new area\\tCtrl+Alt+A', 'pick')
    ('Clip history', 'history')
    None
    ('Quit Jacked Magic Snipper', 'quit')
    >>> tray_menu({})[2], tray_menu({}, watching=True)[5], tray_menu({}, update="1.2.0")[-3]
    (('Copy and paste now', 'paste'), ('Stop watching', 'watch'), ('Version 1.2.0 is out: get it', 'get_update'))
    """
    def row(text, action):
        shown = _shown(hotkeys, action)
        return (f"{text}\t{shown}" if shown else text, action)
    news = [(f"Version {update} is out: get it", "get_update")] if update else []
    return [(f"Open {APP_NAME}", "panel"), ("Show what's picked", "show"),
            row("Copy and paste now", "paste"), row("Copy the area", "again"), row("Copy as text", "text"),
            row("Stop watching" if watching else "Watch the area", "watch"), row("Pick a new area", "pick"),
            ("Clip history", "history"), *news, None, (f"Quit {APP_NAME}", "quit")]


# ---- settings v2 ----

def default_settings():
    """A fresh settings v2 dict; every call returns new nested dicts.

    >>> s = default_settings()
    >>> list(s)
    ['version', 'box', 'spot', 'target', 'enter', 'delay', 'message', 'hotkeys', 'history', 'watch', 'updates', 'autostart', 'tray_promoted']
    >>> s["hotkeys"]["pick"], s["enter"], s["delay"], s["history"], s["watch"], s["updates"]
    ('ctrl+alt+a', True, 1.0, {'on': True, 'keep': 50}, {'interval': 5, 'cooldown': 30, 'threshold': 0.02}, {'check': True, 'last': None, 'latest': None})
    >>> default_settings()["hotkeys"] is s["hotkeys"]
    False
    """
    return {"version": SETTINGS_VERSION, "box": None, "spot": None, "target": None, "enter": True,
            "delay": 1.0, "message": "", "hotkeys": dict(DEFAULT_HOTKEYS),
            "history": {"on": True, "keep": 50},
            "watch": {"interval": 5, "cooldown": 30, "threshold": 0.02},
            "updates": {"check": True, "last": None, "latest": None}, "autostart": False, "tray_promoted": False}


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
    """Settings v2 from the old v1 dict: carries box, spot, target, enter and delay, and
    nothing else. tray_promoted stays behind on purpose: this app's tray icon is a new entry
    in Windows' list, so it has to be shown once on its own.

    >>> v1 = {"box": [10, 20, 330, 260], "spot": [500, 600], "enter": False, "delay": 2.5,
    ...       "target": {"exe": "notepad.exe", "cls": "Notepad", "title": "x"}, "tray_promoted": True,
    ...       "something": 1}
    >>> v2 = migrate_v1(v1)
    >>> v2["version"], v2["box"], v2["spot"], v2["enter"], v2["delay"], v2["tray_promoted"]
    (2, [10, 20, 330, 260], {'x': 500, 'y': 600}, False, 2.5, False)
    >>> v2["target"]
    {'exe': 'notepad.exe', 'cls': 'Notepad', 'title': 'x', 'rect': None}
    >>> "something" in v2, v2["hotkeys"] == DEFAULT_HOTKEYS
    (False, True)
    >>> junk = migrate_v1({"box": "junk", "spot": [1], "target": "junk", "delay": "slow"})
    >>> junk["box"], junk["spot"], junk["target"], junk["delay"]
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
    if "enter" in old:
        new["enter"] = bool(old["enter"])
    if "delay" in old:
        new["delay"] = clamp_delay(old["delay"])
    return new


def normalize(raw):
    """Settings v2 with every key present. A dict without a version is a v1 file and is
    migrated. Unknown keys and partly filled nested maps survive.

    >>> s = normalize({"version": 2, "hotkeys": {"pick": "ctrl+shift+q"}, "watch": "junk", "future": [1]})
    >>> s["hotkeys"]["pick"], s["hotkeys"]["again"], s["watch"]["interval"], s["future"]
    ('ctrl+shift+q', 'ctrl+alt+c', 5, [1])
    >>> normalize({"box": [1, 2, 3, 4], "spot": [5, 6]})["spot"]
    {'x': 5, 'y': 6}
    >>> normalize("junk") == default_settings() == normalize({})
    True
    """
    if not isinstance(raw, dict):
        return default_settings()
    version = raw.get("version")
    if not isinstance(version, int) or version < SETTINGS_VERSION:
        return migrate_v1(raw)
    out = default_settings()
    for key, value in raw.items():
        if key in NESTED:
            if isinstance(value, dict):
                out[key] = {**out[key], **value}
        else:
            out[key] = value
    return out


def load_settings(path):
    """Read settings v2 from path; a missing or broken file gives the defaults.

    >>> import tempfile
    >>> folder = Path(tempfile.mkdtemp())
    >>> load_settings(folder / "missing.json") == default_settings()
    True
    >>> _ = (folder / "broken.json").write_text("{not json")
    >>> load_settings(folder / "broken.json") == default_settings()
    True
    """
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    return normalize(raw)


def save_settings(path, settings):
    """Write settings v2 to path, making its folder if needed.

    >>> import tempfile
    >>> path = Path(tempfile.mkdtemp()) / "deeper" / "settings.json"
    >>> save_settings(path, {"version": 2, "mine": "kept"})
    >>> saved = json.loads(path.read_text())
    >>> saved["mine"], saved["version"], saved["hotkeys"]["paste"]
    ('kept', 2, 'ctrl+alt+v')
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(normalize(settings), indent=1), encoding="utf-8")


def update_settings(path, **changes):
    """Load, change the given keys, save; unknown keys already in the file are kept.
    Returns the saved settings.

    >>> import tempfile
    >>> path = Path(tempfile.mkdtemp()) / "settings.json"
    >>> _ = path.write_text(json.dumps({"version": 2, "mine": "kept", "hotkeys": {"pick": "ctrl+shift+q"}}))
    >>> _ = update_settings(path, delay=0.4, spot={"x": 1, "y": 2})
    >>> saved = json.loads(path.read_text())
    >>> saved["mine"], saved["delay"], saved["spot"], saved["hotkeys"]["pick"], saved["hotkeys"]["watch"]
    ('kept', 0.4, {'x': 1, 'y': 2}, 'ctrl+shift+q', 'ctrl+alt+w')
    """
    settings = load_settings(path)
    settings.update(changes)
    save_settings(path, settings)
    return settings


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
    >>> save_settings(dest, {"version": 2, "hotkeys": {"pick": "ctrl+shift+q"}})
    >>> import_settings(old, dest)
    (['box', 'spot', 'enter'], ['tray_promoted'])
    >>> s = load_settings(dest)
    >>> s["box"], s["spot"], s["enter"], s["hotkeys"]["pick"], s["tray_promoted"], "junk" in s
    ([1, 2, 30, 40], {'x': 5, 'y': 6}, False, 'ctrl+shift+q', False, False)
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
    settings.update({key: picked[key] for key in carried})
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


def paste_options(settings):
    """(press Enter after pasting, seconds to wait before that Enter).

    >>> paste_options(default_settings()), paste_options({"enter": 0, "delay": "7"})
    ((True, 1.0), (False, 7.0))
    """
    return bool(settings.get("enter", True)), clamp_delay(settings.get("delay", 1.0))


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
    'Screen Recording is off for Jacked Magic Snipper. Turn it on with the button in its window.'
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
    'Accessibility is off for Jacked Magic Snipper. Turn it on with the button in its window.'
    """

    def __init__(self, what):
        self.what = what
        super().__init__(permission_off(what))


def ocr_scale(width, height, max_side=10000):
    """How much to scale a picture before reading text from it: small ones are doubled (the
    reader misses small print), ones past the reader's size limit are shrunk to fit.

    >>> ocr_scale(320, 40), ocr_scale(1500, 900), ocr_scale(20000, 500)
    (2, 1, 0.5)
    """
    if max(width, height) > max_side:
        return max_side / max(width, height)
    if width * height < 1_000_000 and max(width, height) * 2 <= max_side:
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


def copied_text_message(text):
    """What Copy as text says it did.

    >>> copied_text_message("abc"), copied_text_message("a" * 1234), copied_text_message("x")
    ('Copied 3 characters', 'Copied 1,234 characters', 'Copied 1 character')
    >>> copied_text_message("  \\n ")
    'No text found in the area'
    """
    if not text.strip():
        return "No text found in the area"
    return f"Copied {len(text):,} character{'' if len(text) == 1 else 's'}"


# ---- watching the area ----

def thumbnail(img, width=64):
    """A small grayscale copy of a picture, for spotting changes: (size, bytes).

    >>> from PIL import Image
    >>> size, data = thumbnail(Image.new("RGB", (640, 320), "white"))
    >>> size, len(data), data[0]
    ((64, 32), 2048, 255)
    """
    from PIL import Image
    height = max(1, round(img.height * width / img.width))
    small = img.convert("L").resize((width, height), Image.Resampling.BOX)
    return small.size, small.tobytes()


def changed_fraction(a, b, level=16):
    """The share of pixels that moved by more than level gray steps between two thumbnails
    (all of them when the sizes differ).

    >>> changed_fraction(((2, 1), bytes([0, 100])), ((2, 1), bytes([10, 200])))
    0.5
    >>> changed_fraction(((2, 1), bytes([0, 0])), ((1, 2), bytes([0, 0])))
    1.0
    """
    if a[0] != b[0]:
        return 1.0
    moved = sum(1 for x, y in zip(a[1], b[1]) if abs(x - y) > level)
    return moved / max(1, len(a[1]))


class ChangeDetector:
    """Decides when a watched area has changed enough, and for long enough, to send. The first
    picture only sets the starting point. A picture that differs from the last one sent by more
    than threshold (the share of pixels moved by over level gray steps) counts only once the next
    picture matches it, so a send never catches something half drawn.

    >>> white, black, gray = (((4, 4), bytes([v] * 16)) for v in (255, 0, 128))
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


def watch_numbers(watch):
    """(seconds between looks, seconds between sends, share of the area that must change) from
    the watch settings, each kept to a sensible range.

    >>> watch_numbers({"interval": 5, "cooldown": 30, "threshold": 0.02})
    (5.0, 30.0, 0.02)
    >>> watch_numbers({"interval": "x", "cooldown": -4, "threshold": 7})
    (5.0, 0.0, 1.0)
    >>> watch_numbers({"interval": 0.01})
    (0.2, 30.0, 0.02)
    """
    def number(key, default, low, high):
        try:
            return max(low, min(high, float(watch.get(key, default))))
        except (TypeError, ValueError):
            return default
    return (number("interval", 5.0, 0.2, 3600.0), number("cooldown", 30.0, 0.0, 86400.0),
            number("threshold", 0.02, 0.001, 1.0))


def watch_status(sent, last_at):
    """The status line while watching.

    >>> from datetime import datetime
    >>> watch_status(0, None), watch_status(3, datetime(2026, 12, 5, 14, 5))
    ('Watching: nothing sent yet', 'Watching: 3 sent, last at 14:05')
    """
    if not sent or last_at is None:
        return "Watching: nothing sent yet"
    return f"Watching: {sent} sent, last at {last_at.strftime('%H:%M')}"


# ---- clip history ----

HISTORY_DIR = "history"
_STEM_RE = re.compile(r"\d{8}-\d{6}-\d{3}(?:-\d+)?")


def history_stem(now):
    """The file name (without .png) a clip taken at now gets.

    >>> from datetime import datetime
    >>> history_stem(datetime(2026, 12, 5, 18, 1, 2, 345678))
    '20261205-180102-345'
    """
    return now.strftime("%Y%m%d-%H%M%S-") + f"{now.microsecond // 1000:03d}"


def history_label(stem):
    """When a clip was taken, for the history window.

    >>> history_label("20261205-180102-345"), history_label("20260301-090000-000-2")
    ('Dec 5, 18:01:02', 'Mar 1, 09:00:00')
    """
    from datetime import datetime
    when = datetime.strptime(stem[:15], "%Y%m%d-%H%M%S")
    return f"{when:%b} {when.day}, {when:%H:%M:%S}"


def list_history(folder):
    """The clips in a history folder, newest first. Only files named the way this app names
    them count, so nothing else in the folder is ever touched.

    >>> import tempfile
    >>> folder = Path(tempfile.mkdtemp())
    >>> for name in ("20261205-180102-345.png", "20261205-180102-345.txt", "20261205-180103-001.png",
    ...              "20261205-180103-001-2.png", "notes.png", "20261205-180104-000.txt"):
    ...     _ = (folder / name).write_bytes(b"x")
    >>> list_history(folder)
    ['20261205-180103-001-2', '20261205-180103-001', '20261205-180102-345']
    >>> list_history(folder / "missing")
    []
    """
    try:
        names = [p.stem for p in Path(folder).iterdir() if p.suffix == ".png" and _STEM_RE.fullmatch(p.stem)]
    except OSError:
        return []
    return sorted(names, reverse=True)


def delete_history(folder, stem):
    """Delete one clip (its picture and its words). Names that aren't clips are refused.

    >>> import tempfile
    >>> folder = Path(tempfile.mkdtemp())
    >>> _ = (folder / "20261205-180102-345.png").write_bytes(b"x")
    >>> delete_history(folder, "20261205-180102-345"), list_history(folder)
    (True, [])
    >>> delete_history(folder, "../settings")
    False
    """
    if not _STEM_RE.fullmatch(stem):
        return False
    for suffix in (".png", ".txt"):
        (Path(folder) / f"{stem}{suffix}").unlink(missing_ok=True)
    return True


def prune_history(folder, keep):
    """Delete all but the newest keep clips; returns the ones deleted."""
    old = list_history(folder)[max(0, keep):]
    for stem in old:
        delete_history(folder, stem)
    return old


def clear_history(folder):
    """Delete every clip; returns how many there were."""
    return len(prune_history(folder, 0))


def save_history(folder, image, text=None, now=None, keep=50):
    """Save a clip as a PNG (and its words beside it as .txt, when there are some), then keep only
    the newest keep. Returns its name.

    >>> import tempfile
    >>> from datetime import datetime
    >>> from PIL import Image
    >>> folder = Path(tempfile.mkdtemp())
    >>> names = [save_history(folder, Image.new("RGB", (4, 4)), now=datetime(2026, 12, 5, 18, 0, s), keep=3)
    ...          for s in range(5)]
    >>> list_history(folder) == names[:1:-1]
    True
    >>> save_history(folder, Image.new("RGB", (4, 4)), "words", now=datetime(2026, 12, 5, 18, 0, 4), keep=3)
    '20261205-180004-000-2'
    >>> (folder / "20261205-180004-000-2.txt").read_text(), len(list_history(folder))
    ('words', 3)
    """
    from datetime import datetime
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    stem = base = history_stem(now or datetime.now())
    count = 2
    while (folder / f"{stem}.png").exists():
        stem, count = f"{base}-{count}", count + 1
    dpi = image.info.get("dpi")  # a Retina grab says 144, so the clip copies back at its size on screen
    image.save(folder / f"{stem}.png", "PNG", **({"dpi": dpi} if dpi else {}))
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


def autostart_args(executable, frozen, instance="main", data_dir=None):
    """The command that starts this app at sign-in, in its tray: the app itself when it's a built
    app, else the windowless Python running -m snipper.

    >>> autostart_args("C:/Apps/Snipper/JackedMagicSnipper.exe", True)
    ['C:/Apps/Snipper/JackedMagicSnipper.exe', '--hidden']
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

def icon_image(size=256, watching=False):
    """The app icon as a PIL picture: a blue tile with white crop corners, and with watching, a
    red dot. Drawn on a 256 grid and scaled, so every size has the same shape.

    >>> img = icon_image()
    >>> img.size, img.getpixel((0, 0)), img.getpixel((128, 128)), img.getpixel((62, 62))
    ((256, 256), (0, 0, 0, 0), (26, 95, 180, 255), (255, 255, 255, 255))
    >>> icon_image(1024, watching=True).getpixel((784, 784))
    (224, 27, 36, 255)
    """
    from PIL import Image, ImageDraw
    k = size / 256

    def s(v):
        return int(round(v * k))
    margin, arm, width = 62, 58, 24
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((s(8), s(8), s(256 - 8), s(256 - 8)), radius=s(52), fill=(26, 95, 180, 255))
    half = width // 2
    for x, y, dx, dy in ((margin, margin, 1, 1), (256 - margin, margin, -1, 1),
                         (margin, 256 - margin, 1, -1), (256 - margin, 256 - margin, -1, -1)):
        draw.rectangle([s(min(x - dx * half, x + dx * arm)), s(y - half),
                        s(max(x - dx * half, x + dx * arm)), s(y + half)], fill="white")
        draw.rectangle([s(x - half), s(min(y - dy * half, y + dy * arm)),
                        s(x + half), s(max(y - dy * half, y + dy * arm))], fill="white")
    if watching:
        draw.ellipse((s(142), s(142), s(250), s(250)), fill=(224, 27, 36, 255), outline="white", width=s(12))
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
    ('1.2.0', 'https://github.com/jackneil/jacked-magic-snipper/releases/tag/v1.2.0')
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

def on_screen(rect, screen):
    """True when any part of rect (left, top, right, bottom) lies on the screen
    (left, top, width, height).

    >>> screen = (-1920, 0, 3840, 1080)
    >>> on_screen((10, 10, 20, 20), screen), on_screen((-1930, 5, -1921, 9), screen), on_screen((1920, 0, 2000, 9), screen)
    (True, False, False)
    """
    vx, vy, vw, vh = screen
    left, top, right, bottom = rect
    return left < vx + vw and right > vx and top < vy + vh and bottom > vy


def valid_box(value, screen):
    """The saved copy area as a tuple, or None when it is missing, malformed or off every screen.

    >>> screen = (0, 0, 1920, 1080)
    >>> valid_box([10, 20, 330, 260], screen), valid_box(["10", 20.7, 330, 260], screen)
    ((10, 20, 330, 260), (10, 20, 330, 260))
    >>> valid_box([5000, 5000, 5100, 5100], screen), valid_box(None, screen), valid_box([1, 2, 3], screen)
    (None, None, None)
    """
    try:
        box = tuple(int(v) for v in value)
    except (TypeError, ValueError):
        return None
    return box if len(box) == 4 and on_screen(box, screen) else None


def valid_spot(value, screen):
    """The saved paste spot as (x, y), or None when it is missing, malformed or off every screen.

    >>> screen = (0, 0, 1920, 1080)
    >>> valid_spot({"x": 500, "y": 600}, screen), valid_spot([500, 600], screen)
    ((500, 600), (500, 600))
    >>> valid_spot({"x": 5000, "y": 600}, screen), valid_spot({"x": 1}, screen), valid_spot(None, screen)
    (None, None, None)
    """
    spot = _spot_dict(value)
    if spot is None:
        return None
    x, y = spot["x"], spot["y"]
    return (x, y) if on_screen((x, y, x + 1, y + 1), screen) else None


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


def spot_offset(point, rect):
    """Where a point sits in a window, measured from the window's top-left corner.

    >>> spot_offset((350, 420), (300, 400, 1060, 700))
    (50, 20)
    """
    return point[0] - rect[0], point[1] - rect[1]


def spot_from_offset(rect, offset):
    """The screen point at offset from a window's top-left corner.

    >>> spot_from_offset((-500, 100, 0, 400), (50, 20))
    (-450, 120)
    """
    return rect[0] + offset[0], rect[1] + offset[1]


def follow_spot(spot, old_rect, new_rect):
    """Where the paste spot is now: the same offset from the window's top-left corner as when it
    was picked. Without the old rect (settings from the old tool) or the new one, it stays put.

    >>> follow_spot((350, 420), [300, 400, 1060, 700], [500, 100, 1300, 440])
    (550, 120)
    >>> follow_spot((350, 420), None, [500, 100, 1300, 440]), follow_spot((350, 420), [300, 400, 1060, 700], None)
    ((350, 420), (350, 420))
    """
    if not old_rect or not new_rect:
        return tuple(spot)
    return spot_from_offset(new_rect, spot_offset(spot, old_rect))


def choose_window(windows, target, exclude=()):
    """The window a paste should go to, from windows listed front to back: the saved one when it
    is still there and still the same app and class; otherwise the frontmost window of that app
    and class, an exact title first. None when there is none.

    >>> wins = [{"id": 1, "exe": "a.exe", "cls": "X", "title": "Other"},
    ...         {"id": 2, "exe": "a.exe", "cls": "X", "title": "Chat"},
    ...         {"id": 3, "exe": "b.exe", "cls": "X", "title": "Chat"}]
    >>> choose_window(wins, {"id": 2, "exe": "a.exe", "cls": "X", "title": "Renamed"})["id"]
    2
    >>> choose_window(wins, {"id": 3, "exe": "a.exe", "cls": "X", "title": "Chat"})["id"]
    2
    >>> choose_window(wins, {"id": 9, "exe": "a.exe", "cls": "X", "title": "Gone"})["id"]
    1
    >>> choose_window(wins, {"exe": "a.exe", "cls": "X", "title": "Chat"}, exclude={2})["id"]
    1
    >>> choose_window(wins, {"id": 9, "exe": "c.exe", "cls": "X"}) is None
    True
    """
    if not target:
        return None
    kind = [w for w in windows if same_window_kind(w, target) and w["id"] not in exclude]
    for pick in ([w for w in kind if w["id"] == target.get("id")],
                 [w for w in kind if w["title"] == target.get("title")], kind):
        if pick:
            return pick[0]
    return None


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


def describe(target):
    """A window in a few words: its app, and its title when it has one.

    >>> describe(None), describe({"exe": "notepad.exe", "title": ""})
    ('nothing', 'notepad')
    >>> describe({"exe": "chrome.exe", "title": "  Inbox  "})
    'chrome (Inbox)'
    >>> describe({"exe": "chrome.exe", "title": "x" * 50})
    'chrome (xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx…)'
    """
    if not target:
        return "nothing"
    name = Path(target.get("exe") or "?").stem
    title = (target.get("title") or "").strip()
    if not title:
        return name
    return f"{name} ({title[:40]}{'…' if len(title) > 40 else ''})"


def area_text(box):
    """The panel's line for the copy area.

    >>> area_text((10, 20, 330, 260)), area_text(None)
    ('320 × 240 at 10, 20', 'Not picked yet')
    """
    return f"{box[2] - box[0]} × {box[3] - box[1]} at {box[0]}, {box[1]}" if box else "Not picked yet"


def spot_text(spot, target):
    """The panel's line for the paste spot.

    >>> spot_text((500, 600), {"exe": "notepad.exe", "title": ""}), spot_text(None, None)
    ('notepad at 500, 600', 'Not picked yet')
    """
    return f"{describe(target)} at {spot[0]}, {spot[1]}" if spot and target else "Not picked yet"
