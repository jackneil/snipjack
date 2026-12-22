"""The app layer: the panel, the overlays, the flash, show-what's-picked, and the paste with
its guards. It reaches the OS only through plat, and keeps its pure logic in core."""
import errno
import logging
import queue
import shutil
import ssl
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
import tkinter as tk
from collections import Counter
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, font as tkfont, messagebox, ttk
from types import SimpleNamespace

import certifi
from PIL import Image, ImageDraw, ImageEnhance, ImageTk

from . import APP_NAME, REPO, __version__, asker, clips, core, plat, ui
from . import update as updater
from .answering import WAIT_S as ANSWER_WAIT_S, AnswerRun
from .answeropts import AnswerOptions
from .orb import AreaFrame, Orb

log = logging.getLogger("snipper")

HINT_AREA = "Drag over an area, click a window, or press S for the whole screen.  Esc or right-click cancels."
HINT_SPOT = "Click the box you want it pasted into.  Esc or right-click cancels."
WENT_WRONG = f"Something went wrong. The details are in {core.LOG_FILE}."
FLOATING_SPOT = "That's a window floating over the others; pick a spot in an ordinary window."
TARGET_COVERS = "Paused: the window it pastes into is covering the area. Move it off the area to keep watching."
TARGET_ON_SCREEN = "Paused: the window it pastes into is on the screen it watches. Move it to another screen to keep watching."
LATEST_URL = f"https://api.github.com/repos/{REPO}/releases/latest"  # the self-test points this at a stub
MAC = sys.platform == "darwin"
MESSAGE_WAIT_MS = 400  # time a target app gets to read the clipboard after a paste keystroke
KEYS_SETTLE_MS = 150  # after a key press of the paste (an end-of-document key, a line break), before the next
WATCH_SETTLE_MS = 600  # after a watch send, the wait before the area is looked at again
CLICK_SETTLE_MS = 200  # after the click on the paste spot, before Ctrl+V
WITHDRAW_SETTLE_MS = 150  # after hiding a window, before copying or clicking what it covered
FLASH_SETTLE_MS = 80  # after taking a flash down, the same
IDLE_BEFORE_SEND_S = 3.0  # a watch send waits until no one has touched the keyboard or mouse this long
CHECKING_AT_LEAST_S = 1.0  # "Checking..." stays up this long: GitHub answers faster than it can be read
NOTE_LONGEST_S = 20.0  # a note by the menu that waits for news (Checking, Downloading) goes by itself after this
ALERT_NOTE_S = 10.0  # a note by the menu saying why an action stopped, when the window isn't on top to say it
HANDBACK_MS = 50  # after showing the window behind another, before the front is handed back (as the orb waits)
# A web chat can title a new conversation after the first message, which renames its window. Measured
# here (Chrome, a local test page that renames itself 3 s after a paste): the window title follows the
# page 0.25 to 0.86 s later, 3.25 to 3.86 s after Ctrl+V. A rename seen this long after a watch send ends
# (plus one look) is taken as the send's own doing, but only if no one touched the keyboard or mouse
# since; any other rename stops the watch.
ADOPT_TITLE_S = 10.0


def tls_context():
    """The TLS settings for talking to GitHub: certificates checked against certifi's list, which
    ships inside the app, the same on every OS and every Python build.

    >>> tls_context().verify_mode == ssl.CERT_REQUIRED and tls_context().check_hostname
    True
    """
    return ssl.create_default_context(cafile=certifi.where())


def question_parent(windows):
    """The window a yes/no question opens over: the first of windows that's still there and on the
    screen, or None. Over a window that's gone Tk raises instead of asking, and over a hidden one
    the window behind the question can still be clicked.

    >>> def win(name, there, shown):
    ...     return SimpleNamespace(name=name, winfo_exists=lambda: there, winfo_viewable=lambda: shown)
    >>> gone, hidden, panel = win("history", 0, 0), win("history", 1, 0), win("panel", 1, 1)
    >>> [question_parent(found).name for found in ([gone, panel], [None, hidden, panel])]
    ['panel', 'panel']
    >>> question_parent([win("history", 1, 1), panel]).name, question_parent([gone, hidden, None])
    ('history', None)
    """
    return next((win for win in windows if win is not None and win.winfo_exists() and win.winfo_viewable()), None)


class App:
    def __init__(self, root, folder, names, testing=False):
        self.root = root
        self.folder = Path(folder)
        self.settings_file = self.folder / core.SETTINGS_FILE
        self.icon = plat.make_icon(self.folder)
        self.names = names
        self.events = queue.Queue()
        self.picking = False
        self.busy = False
        # how the window comes back after an action: False (it stays as it is), or panel_look's
        # "front" (on top, with the keyboard) or "behind" (open, under the window that has the front)
        self.reshow = False
        self.panel_handback = None  # the timer that gives the front back after showing the window behind
        self.canvas = None
        self.canvas_origin = (0, 0)  # where self.canvas sits on the screen
        self.overlay_tops = []  # the picker's windows, one per display where the OS needs that
        self.shown_tops = []  # Show what's picked's windows, the same way
        self.front = None  # the app that had the front before an overlay took it
        self.ask_permission = plat.request_permission  # the self-test swaps this out: it never asks
        self.permission_rows = {}
        self.permission_texts = {}
        self.panel = None
        self.keys_label = None
        self.hotkeys = None
        self.tray = None
        self.last_flash = None
        self.last_flash_text = None
        self.flashing = None  # the flash on screen now, if any
        self.flash_timers = []
        self.trace = {}  # what the paste sent and when, for the self-test
        self.test_hook = None  # the self-test's hand in the paste, called before each keystroke
        self.shown = None
        self.shown_timer = None
        self.shown_status = ""
        self.shown_reshow = False
        self.shown_rehide = []
        self._copy_timers = {}
        self.testing = testing  # in the self-test, the picker only takes the test's own events
        self.status = tk.StringVar(master=root, value="")
        self.status_shown = tk.StringVar(master=root, value="Ready")
        self.status_strips = []  # (lamp_frame, status_label) tuples across windows
        self.status.trace_add("write", lambda *_a: self._sync_status())
        self.keys_text = tk.StringVar(master=root, value="")
        self.area_text = tk.StringVar(master=root)
        self.spot_text = tk.StringVar(master=root)
        self.kind_var = tk.StringVar(master=root)  # Each paste: send, under or plain
        self.also_text = tk.StringVar(master=root)  # the Advanced settings that change a paste, in words
        self.wait_var = tk.StringVar(master=root)
        self.width_var = tk.StringVar(master=root)
        self.keep_cursor_var = tk.BooleanVar(master=root)
        self.go_back_var = tk.BooleanVar(master=root)
        self.what_var = tk.StringVar(master=root)
        self.message_at_var = tk.StringVar(master=root)
        self.paste_keys_shown = {name: tk.StringVar(master=root) for name in ("send_key", "before", "after")}
        self.advanced_win = None  # the Advanced paste settings window, when it's open
        self.message_var = tk.StringVar(master=root)
        self.save_folder_var = tk.StringVar(master=root)
        self.save_format_var = tk.StringVar(master=root)
        self.watch_files_var = tk.BooleanVar(master=root)
        self.history_dir = self.folder / core.HISTORY_DIR
        self.history_win = self.history_grid = self.preview_win = None
        self.history_stale = False  # clips came or went while the history window was out of sight
        self.preview_image = None
        self.history_count = tk.StringVar(master=root)
        self.history_on_var = tk.BooleanVar(master=root)
        self.history_keep_var = tk.StringVar(master=root)
        self.confirm = self._ask  # the self-test answers these itself
        self.open_folder = plat.open_folder
        self.open_url = webbrowser.open
        self.update = None  # (version, page) when a newer version is out
        self.update_note = None  # "checking", "failed" or "installing", for the menu (core.version_rows)
        self.update_asked = False  # someone chose Check for updates: the answer gets said
        self.update_checking = False  # a question to GitHub is out
        self.check_from_menu = False  # the Check for updates under way was chosen in the menu: its answer gets a note
        self.check_started = 0.0  # when it was chosen (time.monotonic)
        self.check_round = 0  # one more each time it's chosen; a held answer of an older round isn't said
        self.update_from_menu = False  # the Update under way was chosen in the menu
        self.note = None  # the note by the menu on screen now (plat.toast), if any
        self.note_number = 0  # one more for each note asked for; one that waited and isn't the newest is dropped
        self.notes_said = []  # every note's words, for the self-test
        self.restart_for_update = root.quit  # the self-test swaps this out: it never quits mid-test
        self.check_text = tk.StringVar(master=root, value="")  # Settings' line under Check for updates
        self.update_text = tk.StringVar(master=root, value="")
        self.update_row = None
        self.updates_var = tk.BooleanVar(master=root)
        self.autostart_var = tk.BooleanVar(master=root)
        self.about_text = ""
        self.watch_label = None
        self.watching = False
        self.session = None  # the watch under way: everything it uses, fixed when it started
        self.watch_number = 0  # each watch's session number; a callback from an older one does nothing
        self.watch_sent = 0  # sends by the latest watch
        self.job = None  # the paste under way
        self.rehide = []  # this app's other windows hidden for a paste, shown again after it
        self.clock = time.monotonic  # the self-test swaps in its own clock to check the wait between sends
        self.idle = plat.idle_seconds  # the self-test stands in for a person at the keyboard here
        self._settings_cache = None
        self.watch_button = tk.StringVar(master=root, value="Watch for changes")
        self.answering = None  # the Answer it run under way (answering.AnswerRun)
        self.answer_ok = set()  # (window id, title) of chats Answer it was told it may send to, until quit
        self.answer_button = tk.StringVar(master=root, value=core.ACTION_NAMES["answer"])
        self.answer_submit_var = tk.BooleanVar(master=root)
        self.answer_prompt_var = tk.BooleanVar(master=root)
        self.answer_type_var = tk.StringVar(master=root, value="fast")
        self.answer_recheck_var = tk.BooleanVar(master=root, value=False)  # on: answer.recheck "choices"
        self.controls_hook = None  # the self-test's stand-in for plat.page_controls: window -> (controls, captcha)
        self.answer_options = None  # the Answer it options window (answeropts.AnswerOptions)
        self.cli_states_hook = None  # the self-test's stand-in for asker.look_up, in that window
        asker.sweep()  # work folders of calls cut off by a crash
        asker.warm()  # where the CLIs are, learned off the Tk thread before the first press
        self.asker_hook = None  # the self-test's stand-in for a CLI: its work folder -> the command run in its place
        self.orb = Orb(root, self.px, lambda: self.answering.stop() if self.answering is not None else None)
        self.watch_orb = Orb(root, self.px, lambda: self.stop_watch("Stopped watching."))
        self.frame = AreaFrame(root, self.px)
        self.answer_wait_s = ANSWER_WAIT_S  # how long the chat gets to answer; the self-test shortens it
        self.type_waits = None  # how long between typed keys; the self-test shortens it
        self.watch_text = tk.StringVar(master=root, value="")
        self.watch_vars = {key: tk.StringVar(master=root) for key in ("interval", "cooldown", "percent", "max_sends")}
        self.shortcut_texts = {}
        self.taken = {}  # action -> combo another app held when we tried to claim it
        self.capture = None  # the Change shortcut window, while it's open
        self.capture_registered = None  # Windows delivers registered keys through the hotkey queue
        self.capture_note = None
        self.notebook = None
        self.tab_names = []
        self.look = None  # the fonts, styles and drawn pictures, for one display scaling
        self.key_texts = {}  # action -> the shortcut its button shows
        self.map_canvas = self.map_frame = self.lamp = self.watch_lamp = self.status_label = None
        self.watch_btn = self.answer_btn = None
        self.answer_summary_var = tk.StringVar(master=root, value="")
        self.map_picks = (None, None)  # the copy area and paste spot the Snip tab's picture shows
        self.guide = self.guide_canvas = self.guide_skip = self.picture = self.show_btn = None
        self.guide_shown = None  # the first steps as they're drawn now (core.guide_steps)
        self.recent, self.recent_images = None, []  # the History tab's row of the newest clips
        self.recent_shown = None  # (that row, the clips in it)
        root.after(50, self._poll)

    # -- what was picked, kept between runs --

    def settings(self):
        """The settings as saved. When the file can't be read just now, the last ones read."""
        try:
            self._settings_cache = core.load_settings(self.settings_file, on_broken=self._settings_broken)
        except OSError:
            log.error(traceback.format_exc())
        return core.normalize(self._settings_cache) if self._settings_cache is not None else core.default_settings()

    def save(self, **changes):
        """Change and save some settings. When the file can't be read or written just now, nothing
        is saved (so good settings are never replaced by defaults) and the status line says so. A
        new box, with no source given, makes the area what it copies."""
        if "box" in changes and "source" not in changes:
            changes["source"] = {"kind": "area"}
        try:
            self._settings_cache = core.update_settings(self.settings_file, on_broken=self._settings_broken, **changes)
        except OSError:
            log.error(traceback.format_exc())
            self.status.set("Couldn't save the settings just now. The details are in the log.")
            return False
        return True

    def _settings_broken(self, why):
        log.warning(why)
        self.status.set(f"The settings file couldn't be read, so it was kept as {core.SETTINGS_FILE}"
                        f"{core.BROKEN_SUFFIX} and this copy starts from the defaults.")

    def saved_box(self):
        """The copy area, when it is all on the monitors."""
        return core.valid_box(self.settings()["box"], plat.monitors())

    def picked_now(self):
        """What it copies, found again now: kind ("area", "window" or "screen"), rect (where it is
        on the screen now, or None), window (the window, for a window) and why (why it can't be
        copied just now, in words, or None). An area that isn't picked has no rect and no why."""
        settings = self.settings()
        source = settings["source"]
        if source["kind"] == "window":
            saved = source["window"]
            window = plat.find_window(saved, exclude=self.own_windows())
            if window is None:
                return SimpleNamespace(kind="window", rect=None, window=saved, why=core.window_not_drawn(saved, "closed"))
            shown = next((w for w in plat.windows_front_to_back() if w["id"] == window["id"]), None)
            if shown is None:
                return SimpleNamespace(kind="window", rect=None, window=window,
                                       why=core.window_not_drawn(window, "hidden"))
            return SimpleNamespace(kind="window", rect=tuple(shown["rect"]), window=shown, why=None)
        if source["kind"] == "screen":
            rect = core.find_screen(source["screen"]["rect"], plat.monitors())
            why = None if rect else "the screen it copies isn't connected now. Pick what to copy again."
            return SimpleNamespace(kind="screen", rect=rect, window=None, why=why)
        return SimpleNamespace(kind="area", rect=core.valid_box(settings["box"], plat.monitors()), window=None,
                               why=None)

    def grab_picked(self, picked, fallback=("refused", "busy")):
        """The picture of what picked_now found. Raises core.PermissionNeeded, OSError, and
        core.WindowNotDrawn for a window with no picture to give; a window whose app draws nothing
        for it off the screen, or isn't answering, is taken from the screen instead, when nothing
        covers it (for the reasons in fallback)."""
        if picked.kind != "window":
            with self.watch_orb.hidden(picked.rect):
                return plat.grab(picked.rect)
        try:
            return plat.grab_window(picked.window)
        except core.WindowNotDrawn as error:
            rect = self._uncovered(picked.window["id"]) if error.why in fallback else None
            if rect is None:
                raise
            self._clear_cards([rect])
            with self.watch_orb.hidden(rect):
                return plat.grab(rect)

    def _uncovered(self, window_id):
        """The window's frame when no other window is over any of it, this app's own included (a
        copy puts them aside first; a watch doesn't), else None."""
        above = []
        for window in plat.windows_front_to_back():
            if window["id"] == window_id:
                rect = tuple(window["rect"])
                return None if any(core.rects_overlap(rect, other) for other in above) else rect
            above.append(window["rect"])
        return None

    def saved_spot(self):
        """(paste spot, its window). A spot with a window is followed before it's checked against
        the monitors (at the paste); one without must be on a monitor as it is."""
        settings = self.settings()
        target = settings["target"]
        spot = core.saved_point(settings["spot"]) if target else core.valid_spot(settings["spot"], plat.monitors())
        return spot, target

    def options(self):
        """What a paste does (core.paste_settings): its kind, wait, keys and the rest."""
        return core.paste_options(self.settings())

    def save_paste(self, **changes):
        """Save changes to what a paste does, and show the window what was saved."""
        self.save(paste=core.paste_settings(dict(self.options(), **changes)))
        self._show_paste()

    # -- hotkeys and the tray --

    def start_background(self):
        """Claim the hotkeys and put up the tray icon, on their own thread."""
        hotkeys = self.settings()["hotkeys"]
        bindings, bad = core.hotkey_bindings(hotkeys)
        tray = {"menu": self.tray_rows(), "tooltip": self.names["tooltip"],
                "class_name": self.names["tray_class"], "icon": self.icon}
        self.hotkeys = plat.start_hotkeys(bindings, self.events.put, tray)
        if not MAC:
            # Only WM_HOTKEY can choose a shortcut. Tray clicks and second launches also queue actions.
            self.hotkeys.on_hotkey = lambda action: self.events.put(("hotkey", action))
        self.tray = self.hotkeys.tray
        self.taken = {action: combo for action, combo in bindings if combo in self.hotkeys.failed}
        self.report_hotkeys(self.hotkeys.failed, bad)

    def report_hotkeys(self, taken, bad=()):
        """Say which shortcuts don't work, in plain words: in the log, the panel, and (outside
        the self-test) a warning box. Never fatal."""
        text = " ".join(t for t in (core.taken_message(taken), core.bad_hotkey_message(bad)) if t)
        self.keys_text.set(text)
        if not text:
            return
        log.warning(text)
        self.status.set(text)
        self._refresh_panel()
        if not self.testing:
            plat.alert(f"{APP_NAME} couldn't claim every shortcut. {text}", APP_NAME)

    def stop_background(self):
        if self.watching:
            self.stop_watch("Stopped watching.")
        if self.answering is not None:  # a CLI call under way is killed, its work folder with it
            self.answering.stop()
        self.watch_orb.close()
        self.orb.close()
        self._clear_shown(restore=False)
        self._clear_flash()
        if self.hotkeys is not None:
            self.hotkeys.stop()

    def tray_rows(self, hotkeys=None):
        settings = self.settings()
        last, checked = settings["updates"].get("last"), None
        try:
            checked = datetime.fromtimestamp(last) if isinstance(last, (int, float)) and last > 0 else None
        except (OSError, OverflowError, ValueError):  # a time no clock can show: leave the line out
            pass
        versions = core.version_rows(__version__, self.update[0] if self.update else None, self.update_note, checked)
        return core.tray_menu(settings["hotkeys"] if hotkeys is None else hotkeys,
                              watching=self.watching, versions=versions,
                              answering=self.answering is not None, saving=settings["files"]["watch"])

    # -- new versions --

    def check_updates(self, force=False):
        """The daily look: ask GitHub whether a newer version is out, at most once a day (now, with
        force), and only while "Check for new versions" is on. The answer comes back through the
        event queue, and only a newer version is shown. True when it asked."""
        updates = self.settings()["updates"]
        if not updates.get("check") or self.update_checking or self.update_note == "installing":
            return False
        if not force and not core.update_due(updates.get("last"), time.time()):
            return False
        self._ask_github()
        return True

    def check_now(self, from_menu=False):
        """Check for updates, chosen in the menu or in Settings: ask GitHub now, whatever the daily
        look is set to, and say that it's checking and then what it found, no newer version and no
        answer included. Chosen in the menu, it says so in a note by the menu and leaves the window
        as it is; in Settings, on the line under its button."""
        if self.update_note == "installing":
            return
        self.update_asked, self.check_from_menu = True, from_menu
        self.check_started, self.check_round = time.monotonic(), self.check_round + 1
        if not self.update_checking:
            self._ask_github()
        self.update_note = "checking"
        self._show_update()
        checking = core.check_words("checking", __version__)
        self.check_text.set(checking)
        self.tell(checking, from_menu, seconds=None)

    def tell(self, text, from_menu, seconds=8.0):
        """News of a version check or an update, said where it was asked for: chosen in the menu,
        in a note by the menu for a few seconds (seconds=None: until the next news, or
        NOTE_LONGEST_S); chosen in the window, on its status line, and a note still up from an
        earlier choice in the menu goes. The status line gets it either way, for whenever the window
        is opened next."""
        self.status.set(text)
        if from_menu:
            self._show_note(text, seconds)
        else:
            self.note_number += 1  # a note still waiting to go up is out of date too
            self._clear_note()

    def _show_note(self, text, seconds, number=None):
        """Put a note by the menu up, in place of any that's up; while a copy, paste or pick is
        under way it waits, so it's never in a picture it takes or over a spot it clicks. A note
        that waited is dropped if a newer one was asked for meanwhile, so news never goes back."""
        if number is None:
            self.note_number += 1
            number = self.note_number
        if number != self.note_number:
            return
        if self.picking or self.busy or self.capture is not None:
            self.root.after(300, lambda: self._show_note(text, seconds, number))
            return
        self._clear_note()
        try:
            note = plat.toast(text)
        except Exception:  # the news is on the status line all the same
            log.error(traceback.format_exc())
            return
        if not note:
            return
        self.note = note
        self.notes_said.append(text)
        self.root.after(int((seconds or NOTE_LONGEST_S) * 1000), lambda: self._clear_note(note))

    def _clear_note(self, note=None):
        """Take the note by the menu down (only if it's still note, when that's given)."""
        if self.note is not None and (note is None or note == self.note):
            current, self.note = self.note, None
            plat.untoast(current)

    def _say_checked(self, found, newer=None):
        """Say what a Check for updates found, once "Checking..." has been up long enough to read
        (unless it was chosen again meanwhile: that round says its own answer)."""
        round_, from_menu = self.check_round, self.check_from_menu

        def say():
            if self.check_round != round_:  # chosen again meanwhile: that round says its own answer
                return
            if self.update_note == "installing":  # Update was chosen meanwhile: the install says what it's doing
                self.check_text.set("")
                return
            self.check_text.set(core.check_words(found, __version__, newer, where="window"))
            self.tell(core.check_words(found, __version__, newer, where="menu" if from_menu else "window"),
                      from_menu, seconds=5.0 if found == "newest" else 10.0)

        wait = CHECKING_AT_LEAST_S - (time.monotonic() - self.check_started)
        if wait > 0:
            self.root.after(int(wait * 1000), say)
        else:
            say()

    def _ask_github(self):
        self.save(updates=dict(self.settings()["updates"], last=time.time()))
        self.update_checking = True
        threading.Thread(target=self._fetch_latest, args=(LATEST_URL,), name="snipper-updates", daemon=True).start()

    def _fetch_latest(self, url):
        request = urllib.request.Request(url, headers={"User-Agent": f"snipjack/{__version__}",
                                                       "Accept": "application/vnd.github+json"})
        try:
            with urllib.request.urlopen(request, timeout=5, context=tls_context()) as answer:
                found = core.parse_latest(answer.read(500_000).decode("utf-8", "replace"))
        except Exception as error:  # no network, a proxy, GitHub down: the daily look says it only in the log
            log.info(f"update check failed: {error!r}")
            self.events.put(("latest", "failed"))
            return
        self.events.put(("latest", found))

    def _latest(self, found):
        self.update_checking = False
        asked, self.update_asked = self.update_asked, False
        if self.update_note == "installing":  # Update was clicked meanwhile: its install carries on, as it is
            log.info(f"update check answered during an install: {found!r}")
            if asked:  # its "Checking..." is over: the install says what it's doing
                self.check_text.set("")
            return
        if not asked:  # the daily look: Settings' line spoke of an earlier Check for updates, so it goes
            self.check_text.set("")
        if found == "failed" or found is None:
            if found is None:
                log.info("update check: GitHub's answer named no release")
            self.update_note = "failed" if asked else None
            self._show_update()
            if asked:
                self._say_checked("failed")
            return
        newer = found if core.is_newer(found[0], __version__) else None
        self.update, self.update_note = newer, None
        self.save(updates=dict(self.settings()["updates"], latest=newer[0] if newer else None))
        log.info(f"update check: {newer[0] + ' is out' if newer else __version__ + ' is the newest version'}")
        self._show_update()
        if asked:
            self._say_checked("newer" if newer else "newest", newer[0] if newer else None)

    def restore_update(self):
        """As the app starts: say how an update it installed went, and show a newer version found
        on an earlier day, without asking again."""
        updates = self.settings()["updates"]
        installing = updates.get("installing")
        if installing:
            self.save(updates=dict(updates, installing=None))
            # An update starts the new copy hidden: a good one says so in a note by the menu, once
            # the app is up; one that didn't finish opens the window, where its reason stays put.
            if core.version_key(installing) == core.version_key(__version__):
                log.info(f"updated to {__version__}")
                self._clear_downloads()  # the download is spent; a failed one stays, for what went wrong
                said = f"Updated to {APP_NAME} {__version__}."
                self.status.set(said)
                self.root.after(1000, lambda: self._show_note(said, 10.0))
            else:
                log.info(f"the update to {installing} didn't finish; still {__version__}")
                said = (f"The update to {installing} didn't finish, so this is still {__version__}. "
                        f"What happened is in the updates folder, beside {core.LOG_FILE}.")
                self.status.set(said)
                self.root.after(1000, lambda: self.show_panel(said))
        latest = updates.get("latest")
        if latest and core.is_newer(latest, __version__) and core.version_key(latest):
            self.update = (str(latest), f"{core.RELEASES_PAGE}/latest")
            self._show_update()

    def _clear_downloads(self, tries=3):
        """Delete the updates folder an update downloaded into. Windows Setup can still be closing
        when the new copy starts and hold its own file a moment, so it tries again a little later."""
        folder = self.folder / "updates"
        shutil.rmtree(folder, ignore_errors=True)
        if not folder.exists():
            return
        if tries > 1:
            self.root.after(5000, lambda: self._clear_downloads(tries - 1))
        else:
            log.info(f"couldn't clear away {folder}; the next update's download replaces what it can")

    def _show_update(self):
        text = ""
        if self.update:
            text = (f"Installing version {self.update[0]}..." if self.update_note == "installing"
                    else f"Version {self.update[0]} is out")
        self.update_text.set(text)
        if self.tray is not None:
            self.tray.set_menu(self.tray_rows())
        self._refresh_panel()

    def get_update(self, from_menu=False):
        """Update: install the newer version and start it. The download is checked (update.fetch,
        plat.prepare_update) on a helper thread, then Setup (Windows) or a swap of the app (Mac)
        takes over once this copy quits. A copy that can't update itself (plat.update_target says
        why) opens the release page instead, and so does any step that fails. Chosen in the menu,
        it says how it's going in a note by the menu, never by opening the window."""
        if not self.update or self.update_note == "installing":
            return
        version, page = self.update
        target, why = plat.update_target(self.names["name"])
        if target is None:
            log.info(f"not updating itself ({why}): opening {page}")
            self.open_url(page)
            self.tell(f"This copy can't update itself: {why.rstrip('.')}. "
                      "The release page is open in your browser instead.", from_menu, seconds=12.0)
            return
        self.update_note, self.update_from_menu = "installing", from_menu
        self._show_update()
        self.tell(f"Downloading {APP_NAME} {version}...", from_menu, seconds=None)
        work = self.folder / "updates" / version
        threading.Thread(target=self._prepare_update, args=(version, work, target), name="snipper-update",
                         daemon=True).start()

    def _prepare_update(self, version, work, target):
        try:
            download, digest = updater.fetch(version, work, tls_context())
            prepared = plat.prepare_update(download, version, work, target)
        except updater.UpdateError as error:
            self.events.put(("update", (version, None, str(error))))
            return
        except Exception:
            log.error(traceback.format_exc())
            self.events.put(("update", (version, None, f"something went wrong; the details are in {core.LOG_FILE}")))
            return
        self.events.put(("update", (version, (prepared, target, work, download, digest), None)))

    def _update_ready(self, version, ready, problem):
        if ready:
            prepared, target, work, download, digest = ready
            self.save(updates=dict(self.settings()["updates"], installing=version))
            try:
                # When the download itself is what runs (Setup), it's what was checked. (On a Mac the
                # disk image isn't run: the app copied out of it was checked where it now waits.)
                if Path(prepared) == Path(download) and updater.sha256_file(download) != digest:
                    raise updater.UpdateError("the download changed after it was checked")
                plat.start_update(prepared, target, work / "install.log")
            except updater.UpdateError as error:
                problem = str(error)
            except OSError as error:
                problem = f"couldn't start the install ({error})"
            else:
                log.info(f"updating to {version} from {prepared}; quitting so it can")
                self.restart_for_update()
                return
            self.save(updates=dict(self.settings()["updates"], installing=None))
        log.info(f"update to {version} failed: {problem}")
        self.update_note = None
        self._show_update()
        page = self.update[1] if self.update else f"{core.RELEASES_PAGE}/latest"
        self.open_url(page)
        self.tell(f"Couldn't install {version}: {problem}. The release page is open in your browser instead.",
                  self.update_from_menu, seconds=15.0)

    def check_updates_daily(self):
        """Look again every hour; check_updates itself keeps it to once a day. The next look is
        armed whatever this one does (a settings file that can't be saved just now included)."""
        try:
            self.check_updates()
        except Exception:
            log.error(traceback.format_exc())
        finally:
            self.root.after(3600 * 1000, self.check_updates_daily)

    def toggle_autostart(self):
        """Start this app when the user signs in, or stop doing so, as the Settings box says."""
        wanted = bool(self.autostart_var.get())
        # a Mac app run from its disk image would record a path that's gone after a restart
        blocked = getattr(plat, "autostart_blocked", lambda: None)() if wanted else None
        if blocked:
            self.autostart_var.set(False)
            self.status.set(blocked)
            self._refresh_panel()
            return
        folder = None if self.folder == core.data_dir() else self.folder
        args = core.autostart_args(sys.executable, getattr(sys, "frozen", False), self.names["name"], folder)
        if plat.autostart(wanted, self.names["autostart"], args):
            self.save(autostart=wanted)
            self.status.set("It will start when you sign in." if wanted else "It won't start when you sign in.")
        else:
            self.autostart_var.set(plat.autostart_enabled(self.names["autostart"]))
            self.status.set("Couldn't change whether it starts when you sign in. The details are in the log.")
        self._refresh_panel()

    def save_update_options(self, *_):
        updates = self.settings()["updates"]
        if bool(self.updates_var.get()) != bool(updates.get("check")):
            self.save(updates=dict(updates, check=bool(self.updates_var.get())))

    # -- clip history --

    def _remember(self, image, text=None, png=None):
        """Keep a copy in the clip history, when that's on. png is image's core.png_bytes, when the
        caller has them."""
        on, keep = core.history_options(self.settings())
        if not on:
            return
        try:
            core.save_history(self.history_dir, image, text, keep=keep, png=png)
        except OSError:
            log.error(traceback.format_exc())
            return
        self._history_changed()

    def _focused(self):
        """What has the keyboard in this app's windows, or None."""
        try:
            return self.root.focus_get()
        except KeyError:  # Tk names a focus window tkinter doesn't know
            return None

    def _ask(self, question):
        """Ask over the window someone is in, else the first of the app's that's open."""
        focused = self._focused()
        front = focused.winfo_toplevel() if focused is not None else None
        over = question_parent((front, self.capture, self.history_win, self.panel))
        return messagebox.askyesno(APP_NAME, question, parent=over or self.panel or self.root)

    def _refresh_history_count(self):
        self.history_count.set(core.history_count_text(len(core.list_history(self.history_dir)),
                                                       *core.history_options(self.settings())))
        if self.panel is not None and self.panel.state() == "normal":
            self._tab_opened(self.notebook.index("current"))

    def _tab_opened(self, index):
        """The History tab shows the newest clips, read from the folder when it's opened (and
        again when a copy is made while it's open), never while the window is out of sight."""
        if self.tab_names[index] == "History":
            self._fill_recent()

    def _fill_recent(self, most=4):
        """The newest few clips, small, on the History tab. A click copies that clip."""
        px, look, strip = self.px, self.look, self.recent
        stems = core.list_history(self.history_dir)[:most]
        if (strip, stems) == self.recent_shown:
            return
        for child in strip.winfo_children():
            child.destroy()
        self.recent_images, self.recent_shown = [], (strip, stems)
        for column, stem in enumerate(stems):
            try:
                photo = ImageTk.PhotoImage(clips.read_picture(self.history_dir, stem, (px(118), px(76))))
            except OSError:
                self.recent_shown = None  # maybe only just now: try again next time
                continue
            self.recent_images.append(photo)
            cell = tk.Frame(strip, bg=ui.FIELD)
            cell.grid(row=0, column=column, sticky="n", padx=(px(8) if column else 0, 0))
            tile = tk.Frame(cell, bg=ui.FIELD, width=px(124), height=px(82), cursor="hand2",
                            highlightthickness=max(1, px(1)), highlightbackground=ui.RULE)
            tile.pack()
            tile.pack_propagate(False)
            picture = tk.Label(tile, image=photo, bg=ui.FIELD, bd=0, cursor="hand2")
            picture.pack(expand=True)
            base_caption = core.history_label(stem)
            if core.history_text(self.history_dir, stem):
                base_caption = f"{base_caption} · Text"
            caption = look.words(cell, text=base_caption, kind="keys", fg=ui.MUTED)
            caption.pack(anchor="w", pady=(px(3), 0))
            for part in (tile, picture):
                part.bind("<Enter>", lambda _e, t=tile: t.configure(highlightbackground=ui.BLUE))
                part.bind("<Leave>", lambda _e, t=tile: t.configure(highlightbackground=ui.RULE))
                part.bind("<Button-1>", lambda _e, s=stem, c=caption, orig=base_caption: self._recent_copy(s, c, orig))
        strip.configure(height=1)  # with nothing in it, a frame would keep the size it had

    def _bind_underline(self, widget):
        normal = widget.cget("font")
        hover = tkfont.Font(root=self.root, font=normal)
        hover.configure(underline=True)
        widget.bind("<Enter>", lambda _e, w=widget, f=hover: w.configure(font=f))
        widget.bind("<Leave>", lambda _e, w=widget, f=normal: w.configure(font=f))

    def _flash_copied(self, widget, restore_text):
        """widget (a button, or a muted caption) says Copied for a moment, then restore_text again."""
        if widget is None or not widget.winfo_exists():
            return
        prev = self._copy_timers.pop(widget, None)
        if prev is not None:
            try:
                self.root.after_cancel(prev)
            except tk.TclError:
                pass
        if isinstance(widget, ui.Button):
            widget.set_text("Copied")
            widget.set_kind("outline")

            def undo(w=widget, text=restore_text):
                self._copy_timers.pop(w, None)
                if w.winfo_exists():
                    w.set_text(text)
                    w.set_kind("plain")
        else:
            widget.configure(text="Copied", fg=ui.GREEN)

            def undo(w=widget, text=restore_text):
                self._copy_timers.pop(w, None)
                if w.winfo_exists():
                    w.configure(text=text, fg=ui.MUTED)
        self._copy_timers[widget] = self.root.after(clips.COPIED_MS, undo)

    def _recent_copy(self, stem, caption, original):
        if self.history_copy(stem):
            self._flash_copied(caption, original)

    def open_advanced(self):
        """The Advanced paste settings window: what most people never change, for apps that need a
        paste done differently. Every field saves as it changes."""
        if self.advanced_win is not None and self.advanced_win.winfo_exists():
            self.advanced_win.deiconify()
            self.advanced_win.lift()
            self.advanced_win.focus_force()
            return
        px, look = self.px, self._look()
        wrap = px(520)
        win = tk.Toplevel(self.root, bg=ui.FACE)
        win.title("Advanced paste settings")
        win.resizable(False, False)
        page = tk.Frame(win, bg=ui.FACE, padx=px(20), pady=px(16))
        page.pack(fill="both", expand=True)
        self._show_paste()
        look.words(page, kind="small", fg=ui.MUTED, wrap=wrap,
                   text="These change what each paste does, on top of the choice under Each paste on the Snip "
                        "tab. Most people never need them. Reset puts them all back.").pack(anchor="w")

        def section(text):
            """A box with its heading, below the one before; its rows go in what's returned."""
            box, inside = look.box(page, text)
            box.pack(fill="x", pady=(px(8), 0))
            return inside

        def keys_row(inside, name, before):
            row = tk.Frame(inside, bg=ui.FIELD)
            row.pack(anchor="w", fill="x", pady=px(3))
            look.words(row, text=before).pack(side="left")
            look.words(row, textvariable=self.paste_keys_shown[name], kind="value").pack(side="left", padx=(px(8), px(10)))
            if name != "send_key":
                ui.Button(row, look, text="Clear", small=True, command=lambda: self.clear_paste_keys(name)).pack(
                    side="right")
            ui.Button(row, look, text="Change" if name == "send_key" else "Add a key", small=True,
                      command=lambda: self.change_paste_key(name)).pack(
                side="right", padx=(0, 0 if name == "send_key" else px(6)))  # its right edge in line with Clear's

        inside = section("SENDING (FOR SEND IT)")
        row = tk.Frame(inside, bg=ui.FIELD)
        row.pack(anchor="w", pady=px(3))
        look.words(row, text="Wait before sending").pack(side="left")
        spin = look.spin(row, self.wait_var, 0, 60, 0.5, self.save_advanced, width=5)
        spin.pack(side="left", padx=px(8))
        self._save_on_leave(spin, self.save_advanced)
        look.words(row, text="seconds, for a chat that takes a moment to load a picture").pack(side="left")
        keys_row(inside, "send_key", "Send with")

        inside = section("EXTRA KEYS")
        keys_row(inside, "before", "Before each paste, press")
        keys_row(inside, "after", "After it, press")
        example = ("a key before can start a new page or row for each paste" if MAC
                   else "Ctrl+M before puts each picture on a new PowerPoint slide")
        look.words(inside, kind="small", fg=ui.MUTED, wrap=look.box_wrap(wrap),
                   text=f"For example, {example}. Enter can't go before the paste: in a chat box it would send "
                        "whatever's already typed there.").pack(anchor="w", pady=(px(2), 0))

        inside = section("WHAT GOES IN")
        look.words(inside, text="Paste").pack(anchor="w")
        row = tk.Frame(inside, bg=ui.FIELD)
        row.pack(anchor="w", pady=(px(2), px(6)))
        for value, text in (("picture", "the picture"), ("words", "the words in it"), ("both", "both")):
            look.radio(row, text, self.what_var, value, self.save_advanced).pack(side="left", padx=(0, px(14)))
        look.words(inside, text="The message goes").pack(anchor="w")
        grid = tk.Frame(inside, bg=ui.FIELD)
        grid.pack(anchor="w", pady=(px(2), px(6)))
        for index, (value, text) in enumerate((("auto", "where it fits the choice"), ("after", "right after the picture"),
                                               ("under", "on the line under it"), ("above", "on the line above it"))):
            look.radio(grid, text, self.message_at_var, value, self.save_advanced).grid(
                row=index // 2, column=index % 2, sticky="w", padx=(0, px(14)))
        row = tk.Frame(inside, bg=ui.FIELD)
        row.pack(anchor="w", pady=px(3))
        look.words(row, text="Make pictures at most").pack(side="left")
        spin = look.spin(row, self.width_var, 0, 10000, 100, self.save_advanced, width=6)
        spin.pack(side="left", padx=px(8))
        self._save_on_leave(spin, self.save_advanced)
        look.words(row, text="pixels wide (100 or more; 0 for any width)").pack(side="left")

        inside = section("YOUR CURSOR AND WINDOW")
        look.check(inside, "Keep my cursor: don't click the paste spot, paste where the typing cursor already is",
                   self.keep_cursor_var, self.save_advanced).pack(anchor="w")
        look.check(inside, "Go back to the window I was in after a paste", self.go_back_var,
                   self.save_advanced).pack(anchor="w", pady=(px(4), 0))

        bottom = tk.Frame(page, bg=ui.FACE)
        bottom.pack(fill="x", pady=(px(16), 0))
        ui.Button(bottom, look, text="Close", command=win.withdraw).pack(side="right")
        ui.Button(bottom, look, text="Reset advanced settings", command=self.reset_advanced).pack(side="left")
        strip = tk.Frame(win, bg=ui.INK, padx=px(20), pady=px(9))
        strip.pack(fill="x", side="bottom")
        adv_lamp = tk.Frame(strip, bg=ui.LAMP_ON, width=px(8), height=px(8))
        adv_status = look.words(strip, textvariable=self.status_shown, fg=ui.ON_INK, bg=ui.INK, wrap=wrap - px(18))
        adv_status.pack(side="left")
        self.status_strips.append((adv_lamp, adv_status))
        self._sync_status()
        win.protocol("WM_DELETE_WINDOW", win.withdraw)
        win.bind("<Escape>", lambda _e: win.withdraw())
        self.advanced_win = win
        win.update_idletasks()
        if self.panel is not None and self.panel.state() == "normal":
            win.geometry(f"+{self.panel.winfo_rootx() + px(30)}+{self.panel.winfo_rooty() + px(30)}")
        win.focus_force()

    def show_history(self):
        """The clip history window: a grid of pictures with Copy, Paste to spot and Delete."""
        px, look = self.px, self._look()
        if self.history_win is not None and self.history_win.winfo_exists():
            if self.history_grid.look is look:
                if self.history_win.state() == "withdrawn":
                    self.history_grid.start_over()
                self.history_grid.keyed = False  # the Enter that opened it may still be held: that only rings
                self._fill_history()
                self.history_win.deiconify()
                self.history_win.lift()
                self.history_win.focus_force()
                self.history_grid.focus_set()
                return
            self.history_win.destroy()  # the display scaling changed: build it again
        win = tk.Toplevel(self.root, bg=ui.FACE)
        win.title("Clip history")
        win.geometry(f"{px(820)}x{px(600)}")
        bar = tk.Frame(win, bg=ui.INK, padx=px(18), pady=px(8))
        bar.pack(fill="x")
        look.words(bar, textvariable=self.history_count, kind="value", fg=ui.ON_INK, bg=ui.INK).pack(side="left")
        # made in reading order, so the Tab key reaches Open folder before Clear all
        open_folder = ui.Button(bar, look, text="Open folder", command=lambda: self.open_folder(self.history_dir))
        ui.Button(bar, look, text="Clear all", command=self.history_clear).pack(side="right")
        open_folder.pack(side="right", padx=px(6))
        strip = tk.Frame(win, bg=ui.INK, padx=px(18), pady=px(8))
        strip.pack(fill="x", side="bottom")
        hist_lamp = tk.Frame(strip, bg=ui.LAMP_ON, width=px(8), height=px(8))
        hist_status = look.words(strip, textvariable=self.status_shown, fg=ui.ON_INK, bg=ui.INK, wrap=px(760))
        hist_status.pack(side="left")
        self.status_strips.append((hist_lamp, hist_status))
        self._sync_status()
        ui.on_change(win, "<Map>", self._history_back)
        scroll = ttk.Scrollbar(win, orient="vertical")
        grid = clips.ClipGrid(win, look, self.history_dir, {
            "open": self.preview_clip, "paste": self.history_paste, "delete": self.history_delete,
            "copy": lambda stem: self.history_copy(stem) and grid.say_copied(stem, "copy"),
            "text": lambda stem: self.history_copy_text(stem) and grid.say_copied(stem, "text")})
        grid.configure(yscrollcommand=(scroll, "set"))
        scroll.configure(command=grid.scroll)
        scroll.pack(side="right", fill="y")
        grid.pack(side="left", fill="both", expand=True)
        win.bind("<MouseWheel>", lambda e: grid.scroll("scroll", int(-e.delta / plat.ui["wheel_step"]), "units"))
        win.bind("<Escape>", lambda _e: win.withdraw())
        win.protocol("WM_DELETE_WINDOW", win.withdraw)
        self.history_win, self.history_grid = win, grid
        self._fill_history()
        win.focus_force()
        grid.focus_set()

    def _fill_history(self):
        """Put the clips there are now into the history window."""
        self.history_stale = False
        stems = core.list_history(self.history_dir)
        self._refresh_history_count()
        on, _keep = core.history_options(self.settings())
        self.history_grid.show(stems, "Nothing yet. Every copy shows up here." if on
                               else "The history is off. Turn it on under Settings.")

    def _history_changed(self):
        """Clips came or went, or the history was turned on or off: show it. A history window out of
        sight does nothing for it until it's back (_history_back)."""
        if self.history_win is not None and self.history_win.winfo_exists() and self.history_win.winfo_viewable():
            self._fill_history()
            return
        self.history_stale = True
        self._refresh_history_count()

    def _history_back(self):
        if self.history_stale:
            self._fill_history()

    def _clip_or_gone(self, stem):
        """The clip's picture, or None (and the status says why, and the window catches up) when
        it was deleted, is no longer kept or can't be read."""
        try:
            return clips.read_picture(self.history_dir, stem)
        except FileNotFoundError:
            self.status.set(f"The clip from {core.history_label(stem)} is gone: it was deleted or is no longer kept.")
        except OSError:
            log.error(traceback.format_exc())
            self.status.set(f"Couldn't open the clip from {core.history_label(stem)}: its file is damaged or in use.")
        self._history_changed()
        return None

    def history_copy(self, stem, button=None):
        """Put a clip back on the clipboard. True when it's there."""
        if self.answering is not None:
            self._answering_busy()
            return
        image = self._clip_or_gone(stem)
        if image is None:
            return
        try:
            plat.image_to_clipboard(image)
        except OSError:
            log.error(traceback.format_exc())
            self.status.set("Couldn't copy: the clipboard was busy. Try again.")
            return
        self.status.set(f"Copied the clip from {core.history_label(stem)}.")
        self._flash_copied(button, "Copy")
        return True

    def history_copy_text(self, stem, button=None):
        """Put a clip's saved words on the clipboard. True when they're there."""
        if self.answering is not None:
            self._answering_busy()
            return
        text = core.history_text(self.history_dir, stem)
        if text is None:
            self.status.set("No saved text for that clip.")
            return
        try:
            plat.text_to_clipboard(text)
        except OSError:
            log.error(traceback.format_exc())
            self.status.set("Couldn't copy: the clipboard was busy. Try again.")
            return
        self.status.set(f"Copied text from {core.history_label(stem)}.")
        self._flash_copied(button, "Copy text")
        return True

    def preview_clip(self, stem):
        """Open a zoom preview of a saved clip, with its OCR text when present."""
        image = self._clip_or_gone(stem)
        if image is None:
            return
        if self.preview_win is not None and self.preview_win.winfo_exists():
            self.preview_win.destroy()
        px, look = self.px, self._look()
        text = core.history_text(self.history_dir, stem)
        win = self.preview_win = tk.Toplevel(self.root, bg=ui.FACE)
        win.title(f"Clip · {core.history_label(stem)}")
        page = tk.Frame(win, bg=ui.FACE, padx=px(16), pady=px(14))
        page.pack(fill="both", expand=True)
        sw, sh = plat.primary_size()
        max_w, max_h = max(px(320), int(sw * 0.72)), max(px(200), int(sh * (0.52 if text else 0.68)))
        shown = image.copy()
        if shown.width > max_w or shown.height > max_h:
            shown.thumbnail((max_w, max_h), Image.Resampling.LANCZOS)
        self.preview_image = ImageTk.PhotoImage(shown, master=self.root)
        frame = tk.Frame(page, bg=ui.FIELD, highlightthickness=max(1, px(1)), highlightbackground=ui.RULE)
        frame.pack()
        tk.Label(frame, image=self.preview_image, bg=ui.FIELD, bd=0).pack(padx=px(4), pady=px(4))
        if text:
            box, inside = look.box(page, "SAVED TEXT")
            box.pack(fill="x", pady=(px(10), 0))
            txt = tk.Text(inside, height=min(6, max(2, len(text.splitlines()))), width=1, wrap="word",
                          font=look.text, bg=ui.FIELD, fg=ui.INK, relief="flat", bd=0)
            txt.pack(fill="x")
            txt.insert("1.0", text)
            txt.configure(state="disabled")
        bottom = tk.Frame(page, bg=ui.FACE)
        bottom.pack(fill="x", pady=(px(12), 0))
        copy_btn = ui.Button(bottom, look, text="Copy", small=True)
        copy_btn.command = lambda s=stem, b=copy_btn: self.history_copy(s, b)
        copy_btn.pack(side="left")
        if text:
            text_btn = ui.Button(bottom, look, text="Copy text", small=True)
            text_btn.command = lambda s=stem, b=text_btn: self.history_copy_text(s, button=b)
            text_btn.pack(side="left", padx=(px(6), 0))
        ui.Button(bottom, look, text="Paste to spot", small=True,
                  command=lambda s=stem: (win.destroy(), self.history_paste(s))).pack(side="left", padx=(px(6), 0))
        ui.Button(bottom, look, text="Close", small=True, command=win.destroy).pack(side="right")
        win.bind("<Escape>", lambda _e: win.destroy())
        win.focus_force()

    def history_paste(self, stem):
        if self.answering is not None:
            self._answering_busy()
            return
        if self.busy or self.picking:
            return
        image = self._clip_or_gone(stem)
        if image is not None:
            self.paste(image=image, remember=False, from_panel=True)

    def history_delete(self, stem):
        core.delete_history(self.history_dir, stem)
        self._history_changed()

    def history_clear(self):
        count = len(core.list_history(self.history_dir))
        if count and self.confirm(f"Delete all {count} clips from the history? This can't be undone."):
            core.clear_history(self.history_dir)
            self.status.set("Cleared the clip history.")
        self._history_changed()

    def save_history_options(self, *_):
        """Save the history settings from their fields. A change that would delete clips (keeping
        fewer than there are) asks first; on no, the fields go back to what they were."""
        before = self.settings()["history"]
        history = dict(before)
        history["on"] = bool(self.history_on_var.get())
        try:
            history["keep"] = int(float(self.history_keep_var.get()))
        except ValueError:
            pass
        history["on"], history["keep"] = core.history_options({"history": history})
        if history == before:
            self.history_keep_var.set(str(history["keep"]))
            return
        extra = len(core.list_history(self.history_dir)) - history["keep"]
        if extra > 0 and not self.confirm(f"Delete {extra} older clip{'' if extra == 1 else 's'}? This can't be undone."):
            self.history_keep_var.set(str(before.get("keep")))
            self.history_on_var.set(bool(before.get("on")))
            self.status.set("Kept every clip.")
            return
        self.history_keep_var.set(str(history["keep"]))
        if not self.save(history=history):
            return
        if extra > 0:
            core.prune_history(self.history_dir, history["keep"])
        self._history_changed()

    # -- watching the area --
    #
    # A watch keeps the area and either the file settings or the paste spot's window as it is then
    # (id, app, class, title with unread counts taken out, and the rect the spot was picked in),
    # the message, Enter and its wait, and the numbers, all fixed then and never read from the
    # settings again. Each look at the area:
    #   - waits while something else is going on (a paste, a pick, the Change window);
    #   - stops when the window it pastes into closed or changed title (a rename right after its own
    #     send, with no one at the keyboard, is the chat naming itself, and is taken on);
    #   - is skipped (nothing sent, the starting point kept) while the screen is locked, the screen
    #     can't be copied, or the window it pastes into or one of this app's own covers the area;
    #   - saves a change once it has held for one more look and the cooldown is over. Pasting
    #     also waits for no one to touch the keyboard or mouse for IDLE_BEFORE_SEND_S.
    # A send pastes only into that same window, then puts the windows back: the one that showed the
    # area on top again if the paste's window now covers it, and the keyboard to the window that had
    # it. The area is looked at afresh once it settles. Stopping cancels every timer the watch set
    # and ends a send under way; it stops by itself after max_sends.

    def toggle_watch(self):
        if self.watching:
            self.stop_watch("Stopped watching.")
        else:
            self.start_watch()

    def _watch_destination(self, picked):
        """Check and freeze the paste spot and window for a watch that sends to an app."""
        spot, target = self.saved_spot()
        if spot is None or not target:
            self.show_panel("Can't watch: pick a paste spot first.")
            return
        window = plat.find_window(target, exclude=self.own_windows())
        if window is None:
            self.show_panel(f"Can't watch: {core.window_words(target)} it pastes into isn't open. "
                            "Open it, or pick the paste spot again.")
            return
        if picked.kind == "window" and picked.window["id"] == window["id"]:
            self.show_panel("Can't watch: the window it copies is the one it pastes into. "
                            "Pick another paste spot, or something else to copy.")
            return
        if picked.kind == "screen" and self._on_screen(window, picked.rect):
            self.show_panel("Can't watch: the window it pastes into is on the screen it copies, so every send "
                            "would change what it watches. Pick an area or a window to copy, or a paste spot "
                            "on another screen.")
            return
        if self._other_tab(target, window, picked, self.own_windows()):  # after the sure refusals above
            self.show_panel(core.other_tab_message(target, lead="Can't watch"))
            return
        snapshot = dict(core.target_record(window), title=core.normalize_title(window.get("title")),
                        rect=target.get("rect"))  # the rect the spot was picked in, to follow from
        return spot, snapshot

    def start_watch(self):
        """A watch saves to a folder or pastes into an app. Only pasting needs a target window."""
        picked = self.picked_now()
        if picked.why or picked.rect is None:
            self.show_panel(f"Can't watch: {picked.why or 'pick what to copy first.'}")
            return
        if not plat.permissions()["screen"]:
            self.show_panel(f"Can't watch: {core.permission_off('screen')}")
            return
        settings = self.settings()
        files = settings["files"] if settings["files"]["watch"] else None
        spot = snapshot = None
        if files:
            if files["folder"] and not core.capture_folder(files).is_dir():
                self.tell("Can't watch: the save folder isn't available. Choose a folder on the Snip tab.",
                          self.panel_look() != "front")
                return
        else:
            destination = self._watch_destination(picked)
            if destination is None:
                return
            spot, snapshot = destination
        box = picked.rect if picked.kind != "window" else None
        interval, cooldown, threshold, max_sends = core.watch_numbers(settings["watch"])
        self.watch_number += 1
        session = SimpleNamespace(
            number=self.watch_number, box=box, picked=picked, source=picked.window, spot=spot, target=snapshot, files=files,
            message=str(settings.get("message") or ""), paste=core.paste_options(settings), interval=interval,
            cooldown=cooldown, threshold=threshold, max_sends=max_sends, detector=core.ChangeDetector(threshold),
            sent=0, last=None, last_at=None, sent_at=None, adopt_until=None, failures=0, errors=0,
            paused=None, rebase=False, timers=set(), cancelled=False, job=None, send_note=None, restore_panel=False)
        self.session, self.watching, self.watch_sent = session, True, 0
        wait = FLASH_SETTLE_MS if self._clear_cards([box] if box is not None else None) else 0
        if box is not None and self.panel is not None and self.panel.state() == "normal" and self._covers(box):
            session.restore_panel = self.panel_look()
            plat.withdraw_now(self.panel)  # it would cover the area
            wait = WITHDRAW_SETTLE_MS
        if self.tray is not None:
            self.tray.set_state(icon=plat.make_icon(self.folder, watching=True))
            self.tray.set_menu(self.tray_rows())
        self._watch_show(session)
        self._watch_later(session, wait, self._watch_look)

    @staticmethod
    def _watch_area(session):
        if session is None:
            return None
        if session.box is not None:
            return tuple(session.box)
        live = plat.window_info(session.source["id"]) if session.source else None
        rect = (live or session.source or {}).get("rect")
        return tuple(rect) if rect else None

    def stop_watch(self, why, *, unexpected=False):
        """Stop the watch: every timer it set is cancelled, and a send under way ends now (the
        mouse and the clipboard picture go back as after any paste)."""
        session, self.session, self.watching = self.session, None, False
        last_area = self._watch_area(session)
        show_now = session is not None and session.restore_panel and session.job is None
        if session is not None:
            session.cancelled = True
            for timer in list(session.timers):
                try:
                    self.root.after_cancel(timer)
                except Exception:
                    pass
            session.timers.clear()
            if session.job is not None and not session.job.ended:
                self._paste_end(session.job, why)
        if self.tray is not None:
            self.tray.set_state(icon=self.icon, tooltip=self.names["tooltip"])
            self.tray.set_menu(self.tray_rows())
        self.watch_button.set(core.watch_action(self.settings()["files"]["watch"]))
        if getattr(self, "watch_btn", None) is not None:
            self.watch_btn.set_kind("plain")
        self.watch_text.set(why)
        self.status.set(why)
        (log.warning if unexpected else log.info)(f"watch: {why}")
        # A panel behind another app can't show why capturing stopped. Leave the reason
        # beside the watched area in that case, just as when the panel is shut.
        panel_look = session.restore_panel if show_now else self.panel_look()
        if unexpected and panel_look != "front" and last_area is not None:
            self.watch_orb.finish(last_area, "Watch stopped", detail=why, ok=False, sticky=True)
        else:
            self.watch_orb.close()
        if show_now:
            self.return_panel(session.restore_panel)
        else:
            self._refresh_panel()

    def _watch_current(self, session):
        """True while session is the watch that's on."""
        return self.session is session and session.number == self.watch_number and not session.cancelled

    def _watch_later(self, session, ms, step):
        """Run step(session) after ms, only while that same watch is on; the timer is kept so a
        stop cancels it."""
        holder = []

        def fire():
            session.timers.discard(holder[0])
            if not self._watch_current(session):
                return
            try:
                step(session)
            except Exception:
                log.error(traceback.format_exc())
                self.stop_watch(f"Stopped watching. {WENT_WRONG}", unexpected=True)
        holder.append(self.root.after(int(ms), fire))
        session.timers.add(holder[0])

    def _watch_show(self, session):
        saving = session.files is not None
        said = core.watch_status(session.sent, session.last_at, saving)
        if session.send_note:  # the last send didn't do all it was meant to: say what it did
            said = f"{said}. {session.send_note}"
        self.watch_button.set("Stop watching")
        if getattr(self, "watch_btn", None) is not None:
            self.watch_btn.set_kind("active_green")
        self.watch_text.set(said)
        self.status.set(said)
        area = self._watch_area(session)
        if area is not None:
            pill = core.watch_pill_text(session.sent, session.paused, saving)
            mode = "paused" if session.paused else "watching"
            if self.watch_orb.top is not None and self.watch_orb.state == mode:
                self.watch_orb.say(pill, area=area)
            else:
                self.watch_orb.show(area, pill, mode=mode, show_elapsed=False)
        if self.tray is not None:
            verb = "saved" if saving else "sent"
            self.tray.set_state(tooltip=f"{self.names['title']}: watching, {session.sent} {verb}")
        self._refresh_panel()

    def _watch_pause(self, session, why):
        if session.paused != why:
            session.paused = why
            self.watch_text.set(why)
            self.status.set(why)
            area = self._watch_area(session)
            if area is not None:
                self.watch_orb.show(area, core.watch_pill_text(session.sent, why), mode="paused", show_elapsed=False)
            self._refresh_panel()

    def _watch_resume(self, session):
        if session.paused is not None:
            session.paused = None
            self._watch_show(session)

    def _watch_look(self, session):
        """One look at the area; the next is armed in any case, unless the watch stopped or a send
        took over (a send arms its own)."""
        again = True
        try:
            again = self._watch_look_once(session)
            session.errors = 0
        except Exception:
            log.error(traceback.format_exc())
            session.errors += 1
            if session.errors >= 3:
                self.stop_watch(f"Stopped watching. {WENT_WRONG}", unexpected=True)
                again = False
        finally:
            if again and self._watch_current(session):
                self._watch_later(session, session.interval * 1000, self._watch_look)

    def _watch_look_once(self, session):
        """True to look again later; False when the watch stopped or a send took over."""
        if self.busy or self.picking or self.capture is not None:
            return True
        window = None
        if not session.files:
            window = self._watch_target(session)
            if window is None:
                return False
        if plat.screen_locked():
            self._watch_pause(session, "Paused: the screen is locked.")
            return True
        if session.box is not None:
            cover = self._watch_cover(session, window)
            if cover:
                self._watch_pause(session, cover)
                return True
            if self._clear_cards([session.box]):  # a flash or note over the area would be copied; look again once it's gone
                return True
        try:
            image = self._watch_grab(session)
        except core.PermissionNeeded as reason:
            self.stop_watch(f"Stopped watching: {reason}", unexpected=True)
            return False
        except core.WindowNotDrawn as error:
            said = core.window_not_drawn(session.source, error.why)
            if error.why == "closed":
                self.stop_watch(f"Stopped watching: {said}", unexpected=True)
                return False
            self._watch_pause(session, f"Paused: {said}")
            return True
        except OSError as error:
            log.info(f"watch: the screen couldn't be copied: {error}")
            self._watch_pause(session, "Paused: the screen couldn't be copied just now.")
            return True
        thumb = core.thumbnail(image)
        if session.rebase:  # the look after a send whose own look-again was skipped
            session.detector.sent(thumb)
            session.rebase = False
            self._watch_resume(session)
            return True
        if not session.detector.feed(thumb) or not core.cooldown_over(session.last, self.clock(), session.cooldown):
            self._watch_resume(session)
            return True
        if session.files:
            png = core.png_bytes(image) if session.files["format"] == "PNG" else None
            try:
                core.save_capture(session.files, image, png=png)
            except OSError as error:
                log.exception("save watched picture")
                self.stop_watch(f"Stopped watching: couldn't save the picture. {self._save_problem(error)}",
                                unexpected=True)
                return False
            # No paste changed the screen. Compare the next look to exactly what was saved.
            session.detector.sent(thumb)
            session.paused = None
            self._remember(image, png=png)
            return self._watch_count(session)
        if plat.modifiers_down() or plat.buttons_down() or not core.person_idle(
                self.idle(), time.monotonic(), IDLE_BEFORE_SEND_S, plat.last_injected()):
            self._watch_pause(session, "Waiting to send: someone is using the keyboard or mouse.")
            return True
        self._watch_resume(session)
        self.paste(image=image, session=session, on_done=lambda pasted: self._watch_sent(session, pasted))
        return False

    def _watch_target(self, session):
        """The window the watch pastes into, strictly: the same window, app, class and title as
        when it started. When it's gone or renamed this stops the watch, says why and returns None
        (with what it copies in that window, a rename is most likely another tab showing, and says
        so); a rename the watch's own send caused is taken on instead."""
        window = plat.find_window(session.target, exclude=self.own_windows(), strict=True)
        if window is not None:
            return window
        live = plat.window_info(session.target["id"])
        if live is None or not core.same_window_kind(live, session.target):
            self.stop_watch(f"Stopped watching: {core.window_words(session.target)} it pastes into closed.",
                            unexpected=True)
            return None
        title = core.normalize_title(live.get("title"))
        now = time.monotonic()
        if (session.adopt_until is not None and now <= session.adopt_until
                and not core.person_touched(self.idle(), now, session.sent_at, plat.last_injected())):
            log.info(f"watch: the window it pastes into renamed itself after a send, to {title!r}")
            session.target = dict(session.target, title=title)
            session.adopt_until = None
            return live
        stopped = f"Stopped watching: {core.window_words(session.target)} it pastes into changed to '{title}'."
        if self._copies_from(session.picked, live, self.own_windows()):  # maybe a switch to another tab
            stopped = f"{stopped} {core.TAB_HIDDEN}"
        self.stop_watch(stopped, unexpected=True)
        return None

    def _watch_grab(self, session):
        """A picture of what the watch copies: its area or screen, or its window, followed by id
        (its title may change as its app works). Raises as grab_picked does, and
        core.WindowNotDrawn("closed") once that window is gone."""
        if session.box is not None:
            with self.watch_orb.hidden(session.box):
                return plat.grab(session.box)
        live = plat.window_info(session.source["id"])
        if live is None or not core.same_window_kind(live, session.source):
            raise core.WindowNotDrawn("closed")
        # an app that isn't answering pauses the watch: a picture from the screen now and from the
        # app next time would differ by how they're made, and look like a change
        return self.grab_picked(SimpleNamespace(kind="window", rect=None, window=live, why=None),
                                fallback=("refused",))

    @staticmethod
    def _on_screen(window, screen):
        """True when the middle of the window is on the screen (left, top, right, bottom)."""
        rect = window.get("rect")
        return bool(rect) and core.on_monitors(((rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2), [screen])

    def _copies_from(self, picked, window, mine):
        """True when what picked (picked_now's shape) copies is in window: a window pick of that
        window, or an area whose middle shows that window on top (this app's own windows, mine,
        don't count). A whole screen never counts: with one monitor every window is on it, so any
        title change in the paste window (a new chat, an unread count mid-title) would refuse."""
        if picked is None or window is None:
            return False
        if picked.kind == "window":
            return bool(picked.window) and picked.window.get("id") == window["id"]
        if picked.kind != "area" or picked.rect is None:
            return False
        left, top, right, bottom = picked.rect
        under = self._window_under(((left + right) // 2, (top + bottom) // 2), mine)
        return under is not None and under["id"] == window["id"]

    @staticmethod
    def _window_under(point, exclude):
        """The window on top at point, not counting the ids in exclude, or None."""
        under = plat.window_at(*point)
        if under is None or under["id"] not in exclude:
            return under
        return next((w for w in plat.windows_front_to_back()
                     if w["id"] not in exclude and core.on_monitors(point, [w["rect"]])), None)

    def _other_tab(self, target, window, picked, mine):
        """core.other_tab for the paste spot's window target as picked and window as it is now."""
        return core.other_tab(target, window, lambda: self._copies_from(picked, window, mine))

    def _watch_cover(self, session, window):
        """Why the area or screen can't be watched just now, or None: the window it pastes into is
        on the screen it watches, or it or one of this app's own is over a corner or the middle of
        the area."""
        if window is not None and session.picked.kind == "screen" and self._on_screen(window, session.box):
            return TARGET_ON_SCREEN
        watch_ids = {plat.tk_window_id(w) for w in self.watch_orb.orb_windows() if w.winfo_exists()}
        mine = self.own_windows() - watch_ids
        for point in core.box_points(session.box):
            under = plat.window_at(*point)
            if under is not None and under["id"] in watch_ids:
                under = self._window_under(point, watch_ids)
            if under is None:
                continue
            if window is not None and under["id"] == window["id"]:
                return TARGET_COVERS
            if under["id"] in mine:
                return "Paused: this app's window is covering what it watches."
        return None

    def _watch_count(self, session):
        """Count one successful paste or save. True if there is more to watch."""
        session.sent += 1
        self.watch_sent = session.sent
        session.last, session.last_at, session.failures = self.clock(), datetime.now(), 0
        self._watch_show(session)
        if session.sent < session.max_sends:
            return True
        unit = "save" if session.files else "send"
        count = f"{session.sent} {unit}{'' if session.sent == 1 else 's'}"
        self.stop_watch(f"Stopped watching after {count}. Start it again to keep going.", unexpected=True)
        return False

    def _watch_sent(self, session, pasted):
        """A send is over (on_done of its paste): True sent, False failed, None held back because
        someone kept using the keyboard or mouse, which waits like the check before a send and
        doesn't count toward the three failed tries that stop a watch."""
        if not self._watch_current(session):
            return
        if pasted is None:
            self._watch_pause(session, "Waiting to send: someone is using the keyboard or mouse.")
            self._watch_later(session, session.interval * 1000, self._watch_look)
            return
        if pasted:
            session.sent_at = time.monotonic()
            session.adopt_until = session.sent_at + ADOPT_TITLE_S + session.interval
            if self._watch_count(session):
                self._watch_later(session, WATCH_SETTLE_MS, self._watch_rebase)
            return
        session.failures += 1
        if session.failures >= 3:
            self.stop_watch(f"Stopped watching after 3 tries: {self.status.get()}", unexpected=True)
            return
        self._watch_later(session, session.interval * 1000, self._watch_look)

    def _watch_rebase(self, session):
        """After a send settles, what the area shows now is the new starting point, so a paste that
        lands in the watched area isn't taken for the next change. When the area can't be seen
        cleanly just now, the next clean look does it instead."""
        try:
            session.rebase = True
            window = plat.find_window(session.target, exclude=self.own_windows(), strict=True)
            if window is None or plat.screen_locked() or (session.box is not None and (
                    self._watch_cover(session, window) or self._clear_cards([session.box]))):
                return
            try:
                thumb = core.thumbnail(self._watch_grab(session))
            except core.PermissionNeeded as reason:
                self.stop_watch(f"Stopped watching: {reason}", unexpected=True)
                return
            except (OSError, core.WindowNotDrawn):
                return
            session.detector.sent(thumb)
            session.rebase = False
        finally:
            if self._watch_current(session):
                self._watch_later(session, session.interval * 1000, self._watch_look)

    def promote_later(self, tries=6):
        if self.settings().get("tray_promoted"):
            return
        if plat.promote_tray_icon(self.names["tooltip"]):
            self.save(tray_promoted=True)
        elif tries > 1:
            self.root.after(10000, lambda: self.promote_later(tries - 1))

    # -- changing a shortcut --

    def change_shortcut(self, action):
        """Open the small window that takes the next key combination for action."""
        current = self.settings()["hotkeys"].get(action)

        def chosen(combo):
            owner = core.hotkey_clash(self.settings()["hotkeys"], action, combo)
            if not MAC and owner and self.hotkeys and self.hotkeys.held().get(owner) == combo:
                self._offer_reassignment(action, combo, owner)
            else:
                self.set_shortcut(action, combo)

        hint = f"Hold {core.modifier_words()} and press a letter, a number or an F key. Esc keeps the old one."
        if not MAC and core.canonical_hotkey(current):
            hint += (f"\nFor a Corsair G key, open iCUE and assign {core.display_hotkey(current)} "
                     "to that key under Key Assignments > Keystroke.")
        self._capture_keys(
            "Change shortcut", f'Press the new shortcut for "{core.ACTION_NAMES[action]}".',
            hint,
            f"Now: {core.display_hotkey_or_off(current)}", chosen,
            lambda: self.status.set(f'"{core.ACTION_NAMES[action]}" keeps {core.display_hotkey_or_off(current)}.'))

    def _offer_reassignment(self, action, combo, owner):
        """Choose both shortcuts before changing either one."""
        name, other = core.ACTION_NAMES[action], core.ACTION_NAMES[owner]
        shown = core.display_hotkey(combo)
        before = self.hotkeys.held()
        previous = before.get(action)

        def cancel():
            self.status.set("Kept both shortcuts.")

        if not self.confirm(f'{core.clash_message(combo, owner)}\n\nUse {shown} for "{name}" instead? '
                            f'Choose a new shortcut for "{other}" in the next window.'):
            return cancel()

        def ask(note):
            hint = f'Press {core.display_hotkey(previous)} to swap, or choose another shortcut. ' if previous else ""
            self._capture_keys("Replace shortcut", f'Press a new shortcut for "{other}".',
                               hint + "Esc keeps both shortcuts.", note, replace, cancel)

        def replace(replacement):
            hotkeys = self.settings()["hotkeys"]
            conflict = core.hotkey_clash(hotkeys, action, replacement)
            if conflict:
                return ask(core.clash_message(replacement, conflict) + " Try another shortcut.")
            if self.hotkeys.held() != before or core.canonical_hotkey(hotkeys.get(owner)) != combo:
                self.status.set("The shortcuts changed. Try again.")
                return
            problem = self.hotkeys.rebind(action, replacement, swap_with=owner)
            if problem and self.hotkeys.held().get(action) != combo:
                return ask(problem + " Try another shortcut.")
            hotkeys.update({action: combo, owner: replacement})
            if not self.save(hotkeys=hotkeys):
                # Reverse the exchange if the settings file could not be written.
                rollback = self.hotkeys.rebind(owner, previous or replacement, swap_with=action)
                if not rollback and not previous:
                    rollback = self.hotkeys.rebind(action, "")
                if rollback:
                    self._hotkeys_changed(self.hotkeys.held())
                    self.status.set("Couldn't save or restore both shortcuts. The Shortcuts tab shows the keys in use.")
                return
            self.taken.pop(action, None)
            self.keys_text.set(core.taken_message(list(self.taken.values())))
            self._hotkeys_changed()
            self.status.set(f'"{name}" is now {shown}. "{other}" is now {core.display_hotkey(replacement)}.')
            self._refresh_panel()

        ask(f'{shown} will go to "{name}".')

    def change_paste_key(self, name):
        """Take the next key press for the paste's send key (name "send_key"), or add one to the keys
        it presses before or after (name "before" or "after")."""
        paste = self.options()
        if name != "send_key" and len(paste[name]) >= core.MAX_EXTRA_KEYS:
            self.status.set(f"That's the most keys it presses {name} a paste ({core.MAX_EXTRA_KEYS}). "
                            "Clear them to start again.")
            return

        def chosen(combo):
            problem = core.keys_problem(combo, before=name == "before")
            keys = self.options()[name]  # as they are now: Clear or Reset may have run while it waited
            if problem:
                self.status.set(problem)
            elif name == "send_key":
                self.save_paste(send_key=combo)
                self.status.set(f"Send it now sends with {core.display_hotkey(combo, MAC)}.")
            elif len(keys) >= core.MAX_EXTRA_KEYS:
                self.status.set(f"That's the most keys it presses {name} a paste ({core.MAX_EXTRA_KEYS}).")
            else:
                self.save_paste(**{name: keys + [combo]})
                self.status.set(f"Each paste now presses {self.paste_keys_shown[name].get()} {name} it.")
        prompt = {"send_key": "Press the key that sends, with any keys you hold for it (like Ctrl+Enter).",
                  "before": "Press the key to press before each paste, with any keys you hold for it.",
                  "after": "Press the key to press after each paste, with any keys you hold for it."}[name]
        self._capture_keys("Advanced paste settings", prompt, "Esc changes nothing.",
                           f"Now: {self.paste_keys_shown[name].get()}", chosen, lambda: None, bare=True)

    def clear_paste_keys(self, name):
        self.save_paste(**{name: []})
        self.status.set(f"Each paste now presses nothing extra {name} it.")

    def _capture_keys(self, title, prompt, hint, now, chosen, kept, bare=False):
        """The small window that takes the next key press: chosen(combo) gets it, kept() runs when Esc
        closes it instead. bare: a key press for a paste to send, which needs no modifier."""
        if self.capture is not None:
            self.capture.lift()
            self.capture.focus_force()
            return
        px, look = self.px, self._look()
        win = tk.Toplevel(self.advanced_win if bare and self.advanced_win else (self.panel or self.root), bg=ui.FACE)
        win.title(title)
        win.resizable(False, False)
        win.attributes("-topmost", True)
        frame = tk.Frame(win, bg=ui.FACE, padx=px(20), pady=px(16))
        frame.grid()
        look.words(frame, text=prompt, kind="value", wrap=px(400)).grid(sticky="w")
        look.words(frame, fg=ui.MUTED, wrap=px(400), text=hint).grid(sticky="w", pady=(px(4), px(12)))
        self.capture_note = tk.StringVar(master=self.root, value=now)
        note, inside = look.notice(frame, ui.BLUE)
        note.grid(sticky="we")
        look.words(inside, textvariable=self.capture_note, kind="button", bg=ui.FIELD, wrap=px(370)).pack(side="left")
        held = set()

        def close():
            self.capture = None
            self.capture_registered = None
            win.destroy()

        def accept(combo):
            close()
            chosen(combo)

        def press(event):
            keysym = plat.event_keysym(event)
            mod = core.modifier_for_keysym(keysym)
            if mod:
                held.add(mod)
                if not MAC and not bare and mod == "cmd":
                    self.capture_note.set("Windows sent the Win key. Hold it and press another key for a shortcut.")
            elif keysym == "Escape":
                close()
                kept()
            else:
                combo, problem = core.capture_combo(keysym, held, bare=bare)
                if problem:
                    self.capture_note.set(problem)
                else:
                    accept(combo)
            return "break"  # keep Alt and F10 away from Tk's menu keys

        def release(event):
            held.discard(core.modifier_for_keysym(plat.event_keysym(event)))
            return "break"

        win.bind("<KeyPress>", press)
        win.bind("<KeyRelease>", release)
        win.bind("<FocusOut>", lambda _event: held.clear())
        win.protocol("WM_DELETE_WINDOW", close)
        self.capture = win
        if not bare and not MAC:
            self.capture_registered = accept
        win.update_idletasks()
        if self.panel is not None and self.panel.state() == "normal":
            win.geometry(f"+{self.panel.winfo_rootx() + px(40)}+{self.panel.winfo_rooty() + px(60)}")
        win.focus_force()

    def set_shortcut(self, action, combo):
        """Move action to combo: checked against this app's other shortcuts, registered with the
        OS, then saved. Says how it went in the status line; True when it changed."""
        hotkeys = self.settings()["hotkeys"]
        old = hotkeys.get(action)
        name = core.ACTION_NAMES[action]
        if core.canonical_hotkey(old) == combo and action not in self.taken:
            self.status.set(f'"{name}" already is {core.display_hotkey(combo)}.')
            return False
        other = core.hotkey_clash(hotkeys, action, combo)
        problem = core.clash_message(combo, other) if other else (
            self.hotkeys.rebind(action, combo) if self.hotkeys is not None else None)
        if problem:
            self._resync_hotkeys()
            now = self.settings()["hotkeys"].get(action)
            if core.canonical_hotkey(now) == combo:  # it timed out, but the thread had made the change
                self.taken.pop(action, None)
                self.status.set(f'"{name}" is now {core.display_hotkey(combo)}.')
                self._refresh_panel()
                return True
            self.status.set(f"{problem} Kept {core.display_hotkey_or_off(now)}.")
            self._refresh_panel()
            return False
        self.save(hotkeys=dict(hotkeys, **{action: combo}))
        if self.taken.pop(action, None):
            self.keys_text.set(core.taken_message(list(self.taken.values())))
        self._hotkeys_changed()
        self.status.set(f'"{name}" is now {core.display_hotkey(combo)}.')
        self._refresh_panel()
        return True

    def _resync_hotkeys(self):
        """Make the settings and every place a shortcut is shown match what the hotkey thread
        really holds (after a change that timed out, it may have gone through anyway)."""
        held_now = getattr(self.hotkeys, "held", None)
        if held_now is None:
            return
        held = held_now()
        hotkeys = self.settings()["hotkeys"]
        moved = {action: combo for action, combo in held.items() if core.canonical_hotkey(hotkeys.get(action)) != combo}
        if moved:
            log.warning(f"shortcuts out of step with what is registered, taken from it: {moved}")
            self.save(hotkeys=dict(hotkeys, **moved))
            self._hotkeys_changed()

    def _hotkeys_changed(self, hotkeys=None):
        """Show the current shortcuts everywhere they're listed: the tab, the buttons, the tray menu."""
        if hotkeys is None:
            hotkeys = self.settings()["hotkeys"]
        for action, shown in self.shortcut_texts.items():
            shown.set(core.display_hotkey_or_off(hotkeys.get(action)))
        for action, shown in self.key_texts.items():
            shown.set(core.button_keys(hotkeys, action))
        self._refresh_guide()
        if self.tray is not None:
            self.tray.set_menu(self.tray_rows(hotkeys))

    # -- the event loop --

    def _poll(self):
        """Hand each waiting event to run, each on its own: one that goes wrong is logged and the
        rest still run, and the next poll is always armed."""
        try:
            while True:
                try:
                    action = self.events.get_nowait()
                except queue.Empty:
                    break
                try:
                    self.run(action)
                except Exception:
                    log.error(traceback.format_exc())
        finally:
            self.root.after(50, self._poll)

    def run(self, action, *, from_panel=False):
        if isinstance(action, tuple) and action[0] == "hotkey":
            action = action[1]
            if self.capture_registered and self.capture.focus_get() == self.capture:
                combo = self.hotkeys.held().get(action)
                if combo:
                    self.capture_registered(combo)
                return
        if isinstance(action, tuple):  # news from a helper thread, never dropped for being busy
            if self.picking or self.busy or self.capture is not None or self.answering is not None:
                # held until the paste, send, pick or answer is done: the news can open the window or quit
                self.root.after(500, lambda: self.events.put(action))
                return
            if action[0] == "latest":
                self._latest(action[1])
            elif action[0] == "update":
                self._update_ready(*action[1])
            return
        if action == "quit":
            self.root.quit()
            return
        if action in ("get_update", "check_updates"):  # from the menu: the window stays as it is
            (self.get_update if action == "get_update" else self.check_now)(from_menu=True)
            return
        if action == "answer" and self.capture is None:  # stopping must work even mid-send
            if self.shown is not None:
                self._clear_shown(restore=False, bring_back=True)
            try:
                self.toggle_answer(from_panel=from_panel)
            except Exception:
                log.error(traceback.format_exc())
                if self.answering is not None:
                    self.answering.end(WENT_WRONG, alert=True)
            return
        if self.capture is not None:  # the Change window is taking keys
            return
        if self.answering is not None:
            if action == "panel" and self.answering.acting_since is None:
                self.answering.panel_was = "front"  # opened on purpose: it comes back on top at the end
                self.show_panel()
                return
            self._answering_busy()
            return
        if action == "watch":  # stopping must work even mid-send
            if not self.watching and (self.picking or self.busy):
                return
            if self.shown is not None:
                self._clear_shown(restore=False, bring_back=True)
            try:
                self.toggle_watch()
            except Exception:
                log.error(traceback.format_exc())
                self.stop_watch(WENT_WRONG)
            return
        if self.picking or self.busy:
            return
        if self.shown is not None and action != "show":
            self._clear_shown(restore=False, bring_back=action in ("panel", "history"))
        try:
            {"pick": self.pick_area, "spot": self.pick_spot, "again": self.copy_again,
             "save": lambda: self.copy_again(files=self.settings()["files"]),
             "paste": lambda: self.paste(from_panel=from_panel), "panel": self.show_panel, "show": self.show_picks,
             "text": self.copy_text, "history": self.show_history}[action]()
        except Exception:
            log.error(traceback.format_exc())
            if self.job is not None and not self.job.ended:
                self._paste_end(self.job, WENT_WRONG)
            else:
                self._done(WENT_WRONG)

    def _answering_busy(self):
        plat.beep()
        self.status.set("Answer it is running." + (self.answering.stop_words("to stop it first")
                                                   or " Stop it from the tray menu first."))

    def toggle_answer(self, from_panel=False):
        """Answer it (answering.AnswerRun), or stop the one under way."""
        if self.answering is not None:
            self.answering.stop()
            return
        if self.picking or self.busy:
            return
        if self.watching:
            plat.beep()
            self.show_panel("Answer it doesn't run while a watch is on. Stop watching first.")
            return
        self.orb.close()
        self.watch_orb.close()
        self.answering = AnswerRun(self, WENT_WRONG, from_panel=from_panel)
        self.answer_button.set("Stop answering")
        if getattr(self, "answer_btn", None) is not None:
            self.answer_btn.set_kind("active_blue")
        if self.tray is not None:
            self.tray.set_menu(self.tray_rows())
        self.answering.guarded(self.answering.start)

    def answer_backend(self):
        """(kind, path): the CLI Answer it asks, from the setting (asker.pick_backend: "auto" is
        Claude if it's here and not known to be signed out, else Codex the same way, else the chat
        window), or ("chat", None). A CLI chosen by name that can't be run comes back with path
        None (the run says why); with the self-test's stand-in, the chosen kind needs none."""
        chosen = self.settings()["answer"]["backend"]
        if self.asker_hook is not None:  # the self-test's stand-in plays the chosen CLI
            return (chosen, None) if chosen in asker.KINDS else ("chat", None)
        kind, path, skipped = asker.backend_for(chosen)
        for passed in skipped:
            log.info(f"answer: auto passed over {passed} (not signed in with a plan); checking it again")
        return kind, path

    def save_answer_options(self):
        """Save the options window's choices: Submit, the prompt before each run, how a typed answer goes
        in, and what must look the same before it clicks."""
        type_like = self.answer_type_var.get()
        self.save(answer=dict(self.settings()["answer"], submit=bool(self.answer_submit_var.get()),
                              prompt=bool(self.answer_prompt_var.get()),
                              type_like=type_like if type_like in core.TYPE_LIKE else "fast",
                              recheck="choices" if self.answer_recheck_var.get() else "area"))
        self._refresh_panel()

    def open_answer_options(self):
        """The Answer it options window: what it asks, About me, Submit."""
        if self.answer_options is None:
            self.answer_options = AnswerOptions(self)
        self.answer_options.open()

    def _done(self, status):
        self.picking = self.busy = False
        self.status.set(status)
        front = self.front_now() if self.reshow == "behind" else None  # before its own windows can take it
        rehide, self.rehide = self.rehide, []
        for win in rehide:
            if win.winfo_exists():
                win.deiconify()
        self._refresh_panel()
        if self.reshow:
            look, self.reshow = self.reshow, False
            self.return_panel(look if look in ("front", "behind") else "front", front)

    def _hide_panel_then(self, step, rects=None):
        """Get this app's own windows (the window, the clip history, Advanced paste settings) and any
        flash still showing out of the way of what we copy or click; they come back when the action
        is done (_done)."""
        self.reshow = self.shown_reshow
        self.rehide = [w for w in self.shown_rehide if w.winfo_exists()]
        self.shown_reshow, self.shown_rehide = False, []
        wait = FLASH_SETTLE_MS if self._clear_cards(rects) else 0  # a message card left on the area would be copied too
        if self.panel is not None and self.panel.state() == "normal" and (
                rects is None or any(self._covers(rect) for rect in rects)):
            # every action starts here, before its picker or flash can take the front: on top again
            # only if it was on top now
            self.reshow = self.panel_look() or "front"
            log.info(f"window: taken aside, to come back {self.reshow}")
            self._cancel_panel_handback()
            plat.withdraw_now(self.panel)
            self.trace["panel_aside"] = True
            wait = WITHDRAW_SETTLE_MS
        for side in self.side_windows():
            if side is not None and side.winfo_exists() and side.state() == "normal" and (
                    rects is None or any(self._covers(rect, side) for rect in rects)):
                plat.withdraw_now(side)
                self.rehide.append(side)
                wait = WITHDRAW_SETTLE_MS
        if wait:
            self.root.after(wait, lambda: self._guarded(step))
        else:
            step()

    def _guarded(self, step):
        """Run a step of an action later; whatever it raises ends the action with a plain status
        (the log has the details), so the app is never left picking or busy."""
        try:
            step()
        except Exception:
            log.error(traceback.format_exc())
            if self.job is not None and not self.job.ended:
                self._paste_end(self.job, WENT_WRONG)
            else:
                self._done(WENT_WRONG)

    def _clear_flash(self, handle=None):
        """Take down the flash on screen (only if it is still handle, when given); True if there was one."""
        if self.flashing is None or (handle is not None and handle != self.flashing):
            return False
        for timer in self.flash_timers:
            try:
                self.root.after_cancel(timer)
            except tk.TclError:
                pass
        self.flash_timers.clear()
        plat.unflash(self.flashing)
        self.flashing = None
        return True

    def _clear_cards(self, rects=None):
        """Before a picture of rects (any of them; None: the whole screen), take down this app's
        cards that would be in it: the flash, show-what's-picked, a finished orb, and a note by the
        menu if its corner overlaps. True if one was up (wait FLASH_SETTLE_MS before the picture)."""
        flash = self._clear_flash()
        if self.shown is not None:
            self._clear_shown(restore=False, bring_back=True)
            flash = True
        if self.orb.visible() and self.orb.state != "working":
            self.orb.close()
            flash = True
        if self.watch_orb.visible() and self.watch_orb.state not in ("watching", "paused"):
            self.watch_orb.close()
            flash = True
        if self.note is None:
            return flash
        scale = plat.system_dpi() / plat.ui["base_dpi"] if plat.ui["display_scaling"] else 1.0
        corner = core.note_area(plat.ui["note_corner"], plat.primary_size(), scale)
        if rects is not None and not any(core.rects_overlap(rect, corner) for rect in rects):
            return flash
        self._clear_note()
        return True

    def _covers(self, rect, win=None):
        """True when this app's window (the main one, or win) and its frame overlap rect."""
        p = win or self.panel
        left, top = p.winfo_rootx() - 10, p.winfo_rooty() - 40
        return core.rects_overlap(rect, (left, top, left + p.winfo_width() + 20, top + p.winfo_height() + 50))

    # -- picking --

    def _stop_watch_for(self, what):
        """Picking what to copy, or a new paste spot, while watching stops the watch; the words to
        add to the pick's status line say so."""
        if not self.watching:
            return ""
        self.stop_watch(f"Stopped watching: you're picking {what}.")
        return " Watching stopped; start it again to use what you picked."

    def pick_area(self, files=None):
        """The picker: drag over an area, click a window, or press S for a whole screen. What's
        picked is copied at once and remembered."""
        note = self._stop_watch_for("what to copy")

        def chosen(pick, crop):
            if not pick:
                self._done("Cancelled. Watching stopped." if note else "Cancelled.")
                return
            if pick["kind"] == "window":
                window = pick["window"]
                self.save(source={"kind": "window", "window": core.target_record(window)})
                picked = SimpleNamespace(kind="window", rect=tuple(window["rect"]), window=window, why=None)
                said = f"Window picked and copied: {core.window_words(window)}.{note}"
                # once the overlay is gone, in case its app draws it only on the screen
                self.root.after(200, lambda: self._guarded(
                    lambda: self._copy(picked, said, "Window picked, but not copied", note, files)))
                return
            rect = pick["rect"]
            clip = crop(rect)
            if pick["kind"] == "screen":
                self.save(source={"kind": "screen", "screen": {"rect": list(rect)}})
            else:
                self.save(box=list(rect))
            what = "Screen" if pick["kind"] == "screen" else "Area"
            if clip is None:  # the screen couldn't be frozen, so there is nothing to copy yet
                self._done(f"{what} picked, but not copied: {core.permission_off('screen')}{note}")
            else:
                self._copy_image(clip, f"{what} picked and copied.{note}", f"{what} picked, but not copied", note, files)
        self.picking = True
        self._hide_panel_then(lambda: self.overlay("box", HINT_AREA, chosen))

    def pick_spot(self):
        note = self._stop_watch_for("a new paste spot")

        def chosen(point, crop):
            if not point:
                self._done("Cancelled. Watching stopped." if note else "Cancelled.")
                return
            self.root.after(200, lambda: self._save_spot(point, note))  # let the overlay vanish first
        self.picking = True
        self._hide_panel_then(lambda: self.overlay("point", HINT_SPOT, chosen))

    def _save_spot(self, point, note=""):
        try:
            window = plat.window_at(*point)
            if window and window.get("layer", 0) != 0:  # a Mac panel or launcher; find_window never looks there
                self._done(f"{FLOATING_SPOT}{note}")
                return
            before = self.saved_spot()[1]
            target = self.remember_spot(point, window)
            guess = core.kind_for_new_spot(before, target)
            if guess is not None:
                self.save_paste(kind=guess)
            same = self._same_window(target)
        except Exception:
            log.error(traceback.format_exc())
            self._done(WENT_WRONG)
            return
        guessed = f" {core.kind_guess_words(guess)}" if guess else ""
        tab_note = core.same_window_note(target) if same else ""
        shown = self.reshow == "front"  # the window comes back on top with the status line; else the note goes by the menu
        self._done(f"Paste spot saved: {core.window_words(target)}.{guessed}{note}" + (f" {tab_note}" if same else ""))
        if same and not shown:
            self._show_note(tab_note, 12.0)

    def _same_window(self, target):
        """True when a paste spot just picked in target is in the window that what it copies is in
        too, where a tab is likely the trouble: a window pick of that window under another title
        (another tab), or an area whose middle shows that window."""
        if not target:
            return False
        picked = self.picked_now()
        if picked.kind == "window":
            return self._copies_from(picked, target, ()) and core.other_tab(
                self.settings()["source"]["window"], target, True)
        return picked.kind == "area" and self._copies_from(picked, target, self.own_windows())

    def remember_spot(self, point, window=None):
        """Save point as the paste spot, with the window under it (window, when the caller already
        looked); returns that window's record."""
        window = window if window is not None else plat.window_at(*point)
        target = core.target_record(window) if window else None
        self.save(spot={"x": point[0], "y": point[1]}, target=target)
        return target

    @staticmethod
    def _pill_image(root, width, height, radius, fill, outline=None, outline_width=1):
        """Rounded rectangle PhotoImage drawn at 4x scale for smooth edges."""
        big = 4
        img = Image.new("RGBA", (width * big, height * big), (0, 0, 0, 0))
        ImageDraw.Draw(img).rounded_rectangle(
            (0, 0, width * big - 1, height * big - 1), radius=radius * big,
            fill=fill, outline=outline, width=outline_width * big if outline else 0)
        return ImageTk.PhotoImage(img.resize((width, height), Image.LANCZOS), master=root)

    def overlay(self, mode, hint, chosen):
        """Freeze the screen; mode 'box' picks what to copy, 'point' takes a click. One window covers
        each of plat.overlay_screens() (all monitors at once on Windows, each display on a Mac). In
        'box' mode a drag picks an area, a click the window under it (outlined as the mouse moves)
        or, where there's none, that screen, and S the screen under the mouse. chosen(result, crop)
        gets {"kind": "area" or "screen", "rect": rect} or {"kind": "window", "window": window} in
        'box' mode and the point in 'point' mode, or None when cancelled; crop(rect) is rect cut
        from the frozen screen, or None when the screen couldn't be frozen."""
        self.picking = True
        px = self.px
        frozen = plat.permissions()["screen"]
        # listed before the overlay is up, or the overlay would be the window under the mouse
        mine = self.own_windows()
        windows = [w for w in plat.windows_front_to_back() if w["id"] not in mine]
        monitors = plat.monitors() or [(*plat.virtual_screen()[:2],
                                        plat.virtual_screen()[0] + plat.virtual_screen()[2],
                                        plat.virtual_screen()[1] + plat.virtual_screen()[3])]
        previous_target = self.saved_spot()[1] if mode == "point" else None
        source_win_id = None
        prev_pick_rect = None
        prev_spot = None
        if mode == "box":
            prev_pick_rect = self.picked_now().rect
        else:
            prev_spot = self.current_spot()[0]
            picked_src = self.picked_now()
            if picked_src.kind == "window" and picked_src.window:
                source_win_id = picked_src.window.get("id")
            elif picked_src.kind == "area" and picked_src.rect:
                pr = picked_src.rect
                under_src = self._window_under(((pr[0] + pr[2]) // 2, (pr[1] + pr[3]) // 2), mine)
                source_win_id = under_src.get("id") if under_src else None
        self.front = plat.remember_front()
        start, state, info, tops, outlines = {}, {"done": False, "hovered": None, "hid_prev": False}, {}, [], {}
        point_ui, drag_ui, overlay_images, cutout_items = {}, {}, [], {}
        pending_cutout, cutout_jobs, last_cutout = {}, {}, {}
        red, blue = ui.RED_ON_INK, ui.BLUE_ON_INK
        self.overlay_tops = tops

        def crop(box):
            for (left, top_, width, height, scale), shot, _seen in info.values():
                if left <= box[0] < left + width and top_ <= box[1] < top_ + height:
                    if shot is None:
                        return None
                    return shot.crop(tuple(round((v - o) * scale) for v, o in zip(box, (left, top_, left, top_))))
            return None

        def apply_cutout(canvas):
            cutout_jobs.pop(canvas, None)
            if state["done"] or not canvas.winfo_exists():
                return
            rect = pending_cutout.pop(canvas, None)
            if rect == last_cutout.get(canvas):
                return
            last_cutout[canvas] = rect
            item, _ref = cutout_items.get(canvas, (None, None))
            if item is None:
                return
            if rect is None:
                canvas.itemconfigure(item, state="hidden")
                return
            (left, top_, width, height, _scale), _shot, seen = info[canvas]
            if seen is None:
                return
            x0 = max(0, min(width, rect[0] - left))
            y0 = max(0, min(height, rect[1] - top_))
            x1 = max(0, min(width, rect[2] - left))
            y1 = max(0, min(height, rect[3] - top_))
            if x1 <= x0 or y1 <= y0:
                canvas.itemconfigure(item, state="hidden")
                return
            photo = ImageTk.PhotoImage(seen.crop((x0, y0, x1, y1)), master=self.root)
            cutout_items[canvas] = (item, photo)
            canvas.coords(item, x0, y0)
            canvas.itemconfigure(item, image=photo, state="normal")

        def schedule_cutout(canvas, rect=None):
            if canvas not in cutout_items:
                return
            if rect == last_cutout.get(canvas) and canvas not in pending_cutout:
                return
            pending_cutout[canvas] = rect
            if canvas not in cutout_jobs:
                cutout_jobs[canvas] = canvas.after_idle(lambda c=canvas: apply_cutout(c))

        def finish(result):
            if state["done"]:
                return
            state["done"] = True
            for c, job in list(cutout_jobs.items()):
                try:
                    c.after_cancel(job)
                except tk.TclError:
                    pass
            cutout_jobs.clear()
            for top in tops:
                top.destroy()
            overlay_images.clear()
            cutout_items.clear()
            self.overlay_tops = []
            self.canvas = None
            if self.reshow != "front":  # the window comes back on top only if it was on top
                plat.return_front(self.front)
            try:
                chosen(result, crop)
            except Exception:
                log.error(traceback.format_exc())
                self._done(WENT_WRONG)

        def theirs(event):
            return self.testing and not event.send_event

        def inside(event, canvas, edge=0):
            width, height = info[canvas][0][2:4]
            return min(max(event.x, 0), width - 1 + edge), min(max(event.y, 0), height - 1 + edge)

        def press_(event, canvas, rect, halo, origin):
            if theirs(event):
                return
            start.clear()
            start.update(x=event.x, y=event.y, canvas=canvas, rect=rect, halo=halo, origin=origin)
            if mode == "box":
                canvas.coords(rect, event.x, event.y, event.x, event.y)
                canvas.coords(halo, event.x, event.y, event.x, event.y)
                canvas.itemconfigure(rect, state="normal")
                canvas.itemconfigure(halo, state="normal")

        def clamp_badge(bx, by, bw, bh, mon_local):
            ml, mt, mr, mb = mon_local
            return max(ml + px(6), min(bx, mr - bw - px(6))), max(mt + px(6), min(by, mb - bh - px(6)))

        def hover(canvas, x=None, y=None):
            """Outline the window or monitor under (x, y) on canvas and name it; take every outline
            down when x is None."""
            left, top_, width, height, _scale = info[canvas][0]
            if x is None:
                if state["hovered"] is None:
                    return
                state["hovered"] = None
                for each, items in outlines.items():
                    for item in items:
                        each.itemconfigure(item, state="hidden")
                    schedule_cutout(each, None)
                return
            sx, sy = x + left, y + top_
            window = core.window_under(windows, sx, sy)
            mon = None if window else core.screen_under(monitors, sx, sy)
            key = (canvas, "win", window["id"]) if window else ((canvas, "scr", mon) if mon else None)
            if key == state["hovered"]:
                return
            state["hovered"] = key
            for each, items in outlines.items():
                if each is not canvas:
                    for item in items:
                        each.itemconfigure(item, state="hidden")
                    schedule_cutout(each, None)
            frame, backing, label = outlines[canvas]
            if window is None and mon is None:
                for item in (frame, backing, label):
                    canvas.itemconfigure(item, state="hidden")
                schedule_cutout(canvas, None)
                return
            if window is not None:
                x0, y0, x1, y1 = (v - o for v, o in zip(window["rect"], (left, top_, left, top_)))
                inset = max(2, px(2))
                canvas.coords(frame, x0 + inset, y0 + inset, x1 - inset, y1 - inset)
                text = core.source_text({"kind": "window", "window": window}, None)
                badge_fill = ui.RED
                schedule_cutout(canvas, window["rect"])
            else:
                x0, y0, x1, y1 = (v - o for v, o in zip(mon, (left, top_, left, top_)))
                inset = max(3, px(3))
                canvas.coords(frame, x0 + inset, y0 + inset, x1 - inset, y1 - inset)
                idx = [tuple(m) for m in monitors].index(mon) + 1
                size = f"{mon[2] - mon[0]} × {mon[3] - mon[1]}"
                text = f"Whole screen ({size}) · click or press S" if len(monitors) == 1 else f"Screen {idx} ({size}) · click or press S"
                badge_fill = ui.INK
                schedule_cutout(canvas, mon)
            canvas.itemconfigure(label, text=text, state="normal")
            canvas.coords(label, 0, 0)
            bx0, by0, bx1, by1 = canvas.bbox(label)
            pad_x, pad_y = px(8), px(4)
            bw, bh = (bx1 - bx0) + 2 * pad_x, (by1 - by0) + 2 * pad_y
            active_mon = mon or core.screen_under(monitors, sx, sy) or (left, top_, left + width, top_ + height)
            mon_local = (active_mon[0] - left, active_mon[1] - top_, active_mon[2] - left, active_mon[3] - top_)
            tx, ty = clamp_badge(max(x0, mon_local[0]) + px(14), max(y0, mon_local[1]) + px(12),
                                 bw + 2 * pad_x, bh + 2 * pad_y, mon_local)
            canvas.coords(label, tx, ty)
            bx0, by0, bx1, by1 = canvas.bbox(label)
            canvas.coords(backing, bx0 - pad_x, by0 - pad_y, bx1 + pad_x, by1 + pad_y)
            canvas.itemconfigure(backing, fill=badge_fill, outline=red if window is None else "",
                                 width=max(1, px(1)) if window is None else 0)
            for item in (frame, backing, label):
                canvas.itemconfigure(item, state="normal")
                canvas.tag_raise(item)
            canvas.tag_raise("hint")

        point_cache = {}

        def hover_point(canvas, x, y):
            left, top_, width, height, _scale = info[canvas][0]
            cx = min(max(x, 0), max(0, width - 1))
            cy = min(max(y, 0), max(0, height - 1))
            sx, sy = cx + left, cy + top_
            window = core.window_under(windows, sx, sy)
            mon = core.screen_under(monitors, sx, sy) or (left, top_, left + width, top_ + height)
            for each, items in point_ui.items():
                if each is not canvas:
                    for item in items:
                        each.itemconfigure(item, state="hidden")
                    schedule_cutout(each, None)
            p_frame, p_ring, p_h, p_v, p_bg, p_fg = point_ui[canvas]
            win_id = window["id"] if window is not None else None
            if window is not None:
                x0, y0, x1, y1 = (v - o for v, o in zip(window["rect"], (left, top_, left, top_)))
                inset = max(2, px(2))
                canvas.coords(p_frame, x0 + inset, y0 + inset, x1 - inset, y1 - inset)
                canvas.itemconfigure(p_frame, state="normal")
                canvas.tag_raise(p_frame)
                if state["hovered"] != (canvas, "pt", win_id):
                    state["hovered"] = (canvas, "pt", win_id)
                    schedule_cutout(canvas, window["rect"])
            else:
                canvas.itemconfigure(p_frame, state="hidden")
                if state["hovered"] is not None:
                    state["hovered"] = None
                    schedule_cutout(canvas, None)
            r = px(12)
            canvas.coords(p_ring, x - r, y - r, x + r, y + r)
            canvas.coords(p_h, x - r - px(6), y, x + r + px(6), y)
            canvas.coords(p_v, x, y - r - px(6), x, y + r + px(6))
            pad_x, pad_y = px(9), px(5)
            cached = point_cache.get(canvas)
            if cached is None or cached[0] != win_id:
                tip, is_warn = core.spot_hover_hint(window, previous_target, source_win_id)
                canvas.itemconfigure(p_fg, text=tip, fill="#ffbc66" if is_warn else ui.ON_INK, state="normal")
                canvas.coords(p_fg, 0, 0)
                tx0, ty0, tx1, ty1 = canvas.bbox(p_fg)
                bw, bh = (tx1 - tx0) + 2 * pad_x, (ty1 - ty0) + 2 * pad_y
                point_cache[canvas] = (win_id, bw, bh, is_warn)
                canvas.itemconfigure(p_bg, outline="#ffbc66" if is_warn else blue, state="normal")
            else:
                _, bw, bh, _is_warn = cached
            mon_local = (mon[0] - left, mon[1] - top_, mon[2] - left, mon[3] - top_)
            bx = x + px(18) if x + px(18) + bw <= mon_local[2] - px(8) else x - px(18) - bw
            by = y + px(18) if y + px(18) + bh <= mon_local[3] - px(8) else y - px(18) - bh
            bx, by = clamp_badge(bx, by, bw, bh, mon_local)
            canvas.coords(p_fg, bx + pad_x, by + pad_y)
            canvas.coords(p_bg, bx, by, bx + bw, by + bh)
            for item in (p_ring, p_h, p_v, p_bg, p_fg):
                canvas.itemconfigure(item, state="normal")
                canvas.tag_raise(item)
            canvas.tag_raise("hint")

        def drag(event, canvas):
            if theirs(event):
                return
            if mode == "point":
                hover_point(canvas, event.x, event.y)
                return
            if start.get("canvas") is canvas:
                end = inside(event, canvas, edge=1)
                canvas.coords(start["rect"], start["x"], start["y"], *end)
                hx0, hx1 = sorted((start["x"], end[0]))
                hy0, hy1 = sorted((start["y"], end[1]))
                canvas.coords(start["halo"], hx0 - 1, hy0 - 1, hx1 + 1, hy1 + 1)
                drag_rect = core.drag_box((start["x"], start["y"]), end, start["origin"])
                if drag_rect is not None:
                    hover(canvas)  # an area is being dragged: no window outlined
                    if not state["hid_prev"]:
                        canvas.itemconfigure("prev", state="hidden")
                        state["hid_prev"] = True
                    schedule_cutout(canvas, drag_rect)
                    left, top_, width, height, _scale = info[canvas][0]
                    cx = min(max(end[0], 0), max(0, width - 1)) + left
                    cy = min(max(end[1], 0), max(0, height - 1)) + top_
                    mon = core.screen_under(monitors, cx, cy) or (left, top_, left + width, top_ + height)
                    mon_local = (mon[0] - left, mon[1] - top_, mon[2] - left, mon[3] - top_)
                    s_bg, s_fg = drag_ui[canvas]
                    canvas.itemconfigure(s_fg, text=core.drag_dimensions_text(drag_rect), state="normal")
                    canvas.coords(s_fg, 0, 0)
                    tx0, ty0, tx1, ty1 = canvas.bbox(s_fg)
                    pad_x, pad_y = px(8), px(4)
                    bw, bh = (tx1 - tx0) + 2 * pad_x, (ty1 - ty0) + 2 * pad_y
                    bx = end[0] + px(10) if end[0] + px(10) + bw <= mon_local[2] - px(6) else end[0] - px(10) - bw
                    by = end[1] + px(10) if end[1] + px(10) + bh <= mon_local[3] - px(6) else end[1] - px(10) - bh
                    bx, by = clamp_badge(bx, by, bw, bh, mon_local)
                    canvas.coords(s_fg, bx + pad_x, by + pad_y)
                    canvas.coords(s_bg, bx, by, bx + bw, by + bh)
                    for item in (start["halo"], start["rect"], s_bg, s_fg):
                        canvas.itemconfigure(item, state="normal")
                        canvas.tag_raise(item)
                    canvas.tag_raise("hint")
                else:
                    schedule_cutout(canvas, None)
                    for item in drag_ui[canvas]:
                        canvas.itemconfigure(item, state="hidden")
                    canvas.itemconfigure(start["halo"], state="hidden")
            elif not start:
                hover(canvas, event.x, event.y)

        def release(event, canvas):
            if start.get("canvas") is not canvas or theirs(event):
                return
            ox, oy = start["origin"]
            if mode == "point":
                x, y = inside(event, canvas)
                finish((x + ox, y + oy))
                return
            end = inside(event, canvas, edge=1)
            box = core.drag_box((start["x"], start["y"]), end, (ox, oy))
            if box is not None:
                finish({"kind": "area", "rect": box})
                return
            x, y = inside(event, canvas)
            if not core.picker_is_click((start["x"], start["y"]), (x, y), threshold=max(6, px(6))):
                # An accidental thin drag stays in the picker instead of cancelling it.
                canvas.itemconfigure(start["rect"], state="hidden")
                canvas.itemconfigure(start["halo"], state="hidden")
                for item in drag_ui[canvas]:
                    canvas.itemconfigure(item, state="hidden")
                canvas.itemconfigure("prev", state="normal")
                state["hid_prev"] = False
                start.clear()
                hover(canvas, x, y)
                return
            window = core.window_under(windows, x + ox, y + oy)
            screen = None if window else core.screen_under(monitors, x + ox, y + oy)
            if window is not None:
                finish({"kind": "window", "window": window})
            elif screen is not None:
                finish({"kind": "screen", "rect": screen})
            else:  # between monitors: nothing there to pick
                start.clear()

        def whole_screen(event):
            if theirs(event):
                return
            screen = core.screen_under(monitors, *plat.cursor())
            if screen is not None:
                finish({"kind": "screen", "rect": screen})

        screens = plat.overlay_screens()
        try:  # every screen before any overlay is up, so a failed grab leaves none behind
            shots = [plat.grab((left, top_y, left + width, top_y + height)) if frozen else None
                     for left, top_y, width, height, _scale in screens]
        except OSError:
            log.error(traceback.format_exc())
            self.overlay_tops = []
            self._done("The picker didn't open: the screen couldn't be copied just now. Try again.")
            return
        main = None
        for screen, shot in zip(screens, shots):
            left, top_y, width, height, _scale = screen
            top = tk.Toplevel(self.root)
            plat.overlay_window(top, "pick")
            top.geometry(f"{width}x{height}+{left}+{top_y}")
            canvas = tk.Canvas(top, width=width, height=height, highlightthickness=0, cursor="crosshair",
                               bg="black")
            canvas.pack()
            seen = None
            if shot is not None:  # on a Retina display the picture has more pixels than the window has points
                seen = shot if shot.size == (width, height) else shot.resize((width, height), Image.Resampling.BILINEAR)
                dimmed = ImageEnhance.Brightness(seen).enhance(0.68)
                canvas.photo = ImageTk.PhotoImage(dimmed, master=self.root)
                canvas.create_image(0, 0, image=canvas.photo, anchor="nw")
                cutout_items[canvas] = (canvas.create_image(0, 0, anchor="nw", state="hidden"), None)
            else:
                top.attributes("-alpha", 0.35)
            info[canvas] = (screen, shot, seen)
            if mode == "box" and prev_pick_rect and core.rects_overlap(
                    prev_pick_rect, (left, top_y, left + width, top_y + height)):
                px0, py0, px1, py1 = (v - o for v, o in zip(prev_pick_rect, (left, top_y, left, top_y)))
                canvas.create_rectangle(px0, py0, px1, py1, outline="#d4dbe5", width=max(1, px(1)),
                                        dash=(6, 4), tags="prev")
            elif mode == "point" and prev_spot and core.on_monitors(prev_spot, [(left, top_y, left + width, top_y + height)]):
                sx0, sy0 = prev_spot[0] - left, prev_spot[1] - top_y
                pr = px(14)
                canvas.create_oval(sx0 - pr, sy0 - pr, sx0 + pr, sy0 + pr, outline=blue,
                                   width=max(1, px(2)), dash=(4, 4), tags="prev")
            for ml, mt, mr, mb in monitors:
                hx, hy = (ml + mr) // 2 - left, mt + px(plat.ui["hint_y"]) - top_y
                if 0 <= hx < width and 0 <= hy < height:
                    label = canvas.create_text(hx, hy, fill=ui.ON_INK,
                                               font=(plat.ui["font"], plat.ui["hint_size"]), text=hint, tags="hint")
                    x0, y0, x1, y1 = canvas.bbox(label)
                    pw, ph = (x1 - x0) + px(28), (y1 - y0) + px(14)
                    pill = self._pill_image(self.root, pw, ph, ph // 2, ui.INK, ui.SCREEN_EDGE, max(1, px(1)))
                    overlay_images.append(pill)
                    canvas.tag_lower(canvas.create_image(hx, hy, image=pill, anchor="center", tags="hint"), label)
            if mode == "box":
                outlines[canvas] = (
                    canvas.create_rectangle(0, 0, 0, 0, outline=red, width=max(2, px(3)), state="hidden"),
                    canvas.create_rectangle(0, 0, 0, 0, fill=ui.RED, outline="", state="hidden"),
                    canvas.create_text(0, 0, fill=ui.ON_INK, anchor="nw", state="hidden",
                                       font=(plat.ui["font"], plat.ui["tag_size"], "bold")))
                drag_ui[canvas] = (
                    canvas.create_rectangle(0, 0, 0, 0, fill=ui.INK, outline=ui.SCREEN_EDGE,
                                            width=max(1, px(1)), state="hidden"),
                    canvas.create_text(0, 0, fill=ui.ON_INK, anchor="nw", state="hidden",
                                       font=(plat.ui["font"], plat.ui["small_size"], "bold")))
                for key in ("<KeyPress-s>", "<KeyPress-S>"):
                    top.bind(key, whole_screen)
            else:
                point_ui[canvas] = (
                    canvas.create_rectangle(0, 0, 0, 0, outline=blue, width=max(2, px(3)), state="hidden"),
                    canvas.create_oval(0, 0, 0, 0, outline=blue, width=max(2, px(2)), state="hidden"),
                    canvas.create_line(0, 0, 0, 0, fill=blue, width=max(1, px(2)), state="hidden"),
                    canvas.create_line(0, 0, 0, 0, fill=blue, width=max(1, px(2)), state="hidden"),
                    canvas.create_rectangle(0, 0, 0, 0, fill=ui.INK, outline=blue,
                                            width=max(1, px(1)), state="hidden"),
                    canvas.create_text(0, 0, fill=ui.ON_INK, anchor="nw", state="hidden",
                                       font=(plat.ui["font"], plat.ui["small_size"], "bold")))
            halo = canvas.create_rectangle(0, 0, 0, 0, outline=ui.INK, width=max(1, px(1)), state="hidden")
            rect = canvas.create_rectangle(0, 0, 0, 0, outline=red, width=max(2, px(2)), state="hidden")
            canvas.bind("<ButtonPress-1>", lambda e, c=canvas, r=rect, h=halo, o=(left, top_y): press_(e, c, r, h, o))
            canvas.bind("<Motion>", lambda e, c=canvas: drag(e, c))
            canvas.bind("<ButtonRelease-1>", lambda e, c=canvas: release(e, c))
            for button in plat.ui["cancel_buttons"]:
                canvas.bind(button, lambda e: None if theirs(e) else finish(None))
            top.bind("<Escape>", lambda e: None if theirs(e) else finish(None))
            plat.overlay_shown(top, screen, "pick")
            tops.append(top)
            if main is None or (left <= 0 < left + width and top_y <= 0 < top_y + height):
                main = (top, canvas, (left, top_y))
        main[0].focus_force()
        self.canvas, self.canvas_origin = main[1], main[2]

    # -- copying and pasting --

    def copy_again(self, files=None):
        picked = self.picked_now()
        if picked.why:
            if files:
                self.tell(f"Couldn't copy or save: {picked.why}", self.panel_look() != "front")
            else:
                self.show_panel(f"Didn't copy: {picked.why}")
            return
        if picked.rect is None:
            self.pick_area(files)
            return
        self.busy = True
        self._hide_panel_then(lambda: self._copy(picked, "Copied.", files=files), rects=[picked.rect])

    def _copy(self, picked, said, failed="Didn't copy", note="", files=None):
        """Copy what picked_now found to the clipboard, flash it and keep it in the history; the
        status line says said, or failed and why, then note."""
        why, image = picked.why, None
        if why is None:
            try:
                image = self.grab_picked(picked)
            except core.PermissionNeeded as reason:
                why = str(reason)
            except core.WindowNotDrawn as error:
                why = core.window_not_drawn(picked.window, error.why)
            except OSError:
                log.error(traceback.format_exc())
                why = f"the {'window' if picked.kind == 'window' else 'screen'} couldn't be copied just now."
        if why is not None:
            self._done(f"{failed}: {why}{note}")
            if files and self.panel_look() != "front":
                self._show_note(self.status.get(), ALERT_NOTE_S)
            return
        self._copy_image(image, said, failed, note, files, picked.rect)

    @staticmethod
    def _save_problem(error):
        if isinstance(error, (FileNotFoundError, NotADirectoryError)):
            return "The folder is unavailable. Choose another folder."
        if isinstance(error, PermissionError):
            return "Choose a folder you can write to."
        if error.errno == errno.ENOSPC:
            return "Free up disk space or choose another drive."
        return "Check the folder and try again."

    def _copy_image(self, image, said, failed, note, files, flash_rect=None):
        """The clipboard and file get the very same capture. Either can succeed on its own."""
        copied, png = True, None
        try:
            png = plat.image_to_clipboard(image)
        except OSError:
            log.exception("copy to clipboard")
            copied = False
            said = f"{failed}: the clipboard was busy. Try again.{note}"
        if files:
            try:
                path = core.save_capture(files, image, png=png)
                said = (f"Copied and saved {path.name}." if copied else
                        f"Couldn't copy to the busy clipboard. Saved {path.name}.") + note
            except OSError as error:
                log.exception("save capture")
                said = f"Couldn't save the picture. {self._save_problem(error)}"
                said += (" Copied to the clipboard." if copied else " The clipboard was busy.") + note
        if copied:
            if flash_rect is not None:
                self.flash(flash_rect)
            self._remember(image, png=png)
            if not self.picking:  # the copy a pick makes is the first of the first steps, not the second
                self._copied_again()
        notify = files and (self.reshow or self.panel_look()) != "front"
        self._done(said)
        if notify:
            self._show_note(said, ALERT_NOTE_S if not copied or said.startswith("Couldn't") else 3)

    def copy_text(self):
        """Read the words in what's picked and put them on the clipboard as plain text."""
        picked = self.picked_now()
        if picked.why:
            self.show_panel(f"Couldn't copy the text: {picked.why}")
            return
        if picked.rect is None:
            self.show_panel("Pick what to copy first.")
            return
        box = picked.rect
        self.busy = True

        def read():
            try:
                image = self.grab_picked(picked)
            except core.PermissionNeeded as reason:
                self._done(f"Couldn't copy the text: {reason}")
                return
            except core.WindowNotDrawn as error:
                self._done(f"Couldn't copy the text: {core.window_not_drawn(picked.window, error.why)}")
                return
            except OSError:
                log.error(traceback.format_exc())
                self._done(f"Couldn't copy the text: the {'window' if picked.kind == 'window' else 'screen'} "
                           "couldn't be copied just now.")
                return
            got = {}

            def work():  # one read for each cleaned-up view: off the Tk thread, so the app stays awake
                try:
                    got["text"] = core.read_best(image, plat.ocr, budget_s=plat.ui["ocr_budget_s"])
                except Exception as error:
                    got["error"] = error
            worker = threading.Thread(target=work, name="snipper-read-text", daemon=True)
            worker.start()

            def finish():  # on the Tk thread; whatever goes wrong, the app is never left busy
                if worker.is_alive():
                    self.root.after(50, finish)
                    return
                try:
                    error = got.get("error")
                    if isinstance(error, core.OcrUnavailable):
                        self.flash(box, "Couldn't read the text")
                        self._done(f"Couldn't copy the text: {error}")
                        return
                    if error is not None:
                        raise error
                    text = got["text"]
                    said = core.copied_text_message(text)
                    if text.strip():
                        try:
                            plat.text_to_clipboard(text)
                        except OSError:
                            self._done("Couldn't copy the text: the clipboard was busy. Try again.")
                            return
                    self.flash(box, said)
                    self._remember(image, text)
                    self._done(f"{said}.")
                except Exception as failure:
                    log.error("".join(traceback.format_exception(failure)))
                    self._done(WENT_WRONG)
            finish()
        self._hide_panel_then(read, rects=[box])

    def paste(self, image=None, on_done=None, remember=True, session=None, options=None, message=None, *, from_panel=False):
        """Copy what's picked (or send the given picture), then paste it the way the paste settings
        say (core.paste_steps: click the spot, keys, the picture or its words, the message, the send
        key or a new line). on_done(pasted) runs at the end, whichever way it ends. remember=False
        keeps it out of the clip history (a clip pasted from the history is already there). session
        is the watch a send is for: it pastes only into that watch's own window (strict), skips the
        send key when someone used the keyboard or mouse since it started, and gives the keyboard
        back after. options and message, when given, stand in for the paste settings and the
        message (Answer it sends its question this way).

        The order: the picture is copied (and its words read, when they're pasted) and put on the
        clipboard (and in the history) first; then the window is found and brought to the front;
        then the window under the spot is checked and the click goes in at once, checked again
        right before it. Before each keystroke the window must still have the keyboard, no key may
        be held and the clipboard must still be this paste's; anything else stops it there and the
        status says what happened, never more. Nothing that can send goes before what's pasted."""
        override = (options, message) if options is not None else None
        if session is not None:
            picked, spot, target = session.picked, session.spot, session.target
            options, template = session.paste, session.message
        else:
            picked = self.picked_now()
            spot, target = self.saved_spot()
            options, template = self.options(), str(self.settings().get("message") or "")
        if override is not None:
            options, template = override
        if image is None and picked.why:
            self.show_panel(f"Didn't paste: {picked.why}")
            if on_done:
                on_done(False)
            return
        if (image is None and picked.rect is None) or spot is None or not target:
            self.show_panel("Pick what to copy and a paste spot first.")
            if on_done:
                on_done(False)
            return
        self.busy = True
        self.trace = {}
        box = picked.rect if picked.kind != "window" else None  # what a watch send puts back on top of
        message = core.fill_message(template, datetime.now())
        steps = core.paste_steps(options, message=bool(message), end_key=core.end_key(target, MAC))
        job = SimpleNamespace(box=box, picked=picked, image=image, spot=spot, target=target, session=session,
                              strict=session is not None, options=options, steps=steps, message=message,
                              on_done=on_done, remember=remember, deadline=time.time() + 3, started=time.monotonic(),
                              window=None, where=core.window_words(target), point=None, back=None, mouse_back=False,
                              activated=False, pasted=False, text_put=False, seq=None, clip=None, words=None,
                              pasted_image=None, png=None, front_before=None, area_top=None, timers=[], ended=False,
                              cancelled=False, complete=False, reading=None, held_back=False, from_panel=from_panel)
        self.job = job
        if session is not None:
            session.job = job
        rects = [(spot[0], spot[1], spot[0] + 1, spot[1] + 1)] + ([picked.rect] if image is None else [])
        self._hide_panel_then(lambda: self._paste_run(job, self._paste_when_keys_up), rects=rects)

    def _paste_run(self, job, step):
        """Run one step of the paste: nothing once it has ended; an error ends it with a plain status
        (the log has the details), so the app is never left busy."""
        if job.ended:
            return
        try:
            step(job)
        except Exception:
            log.error(traceback.format_exc())
            self._paste_end(job, WENT_WRONG, alert=True)

    def _paste_later(self, job, ms, step):
        """Run step(job) after ms, as _paste_run does; the timer is kept so the end cancels it."""
        job.timers.append(self.root.after(int(ms), lambda: self._paste_run(job, step)))

    def _paste_when_keys_up(self, job):
        if plat.modifiers_down() or plat.buttons_down():  # the hotkey's own Ctrl and Alt are probably still held
            if time.time() < job.deadline:
                self._paste_later(job, 30, self._paste_when_keys_up)
            else:
                self._paste_end(job, "Didn't paste: a key or mouse button stayed down.")
            return
        if not plat.permissions()["access"]:
            self._paste_end(job, f"Didn't paste: {core.permission_off('access')}", alert=True)
            return
        if job.image is None:
            try:
                job.image = self.grab_picked(job.picked)
            except core.PermissionNeeded as reason:
                self._paste_end(job, f"Didn't paste: {reason}", alert=True)
                return
            except core.WindowNotDrawn as error:
                self._paste_end(job, f"Didn't paste: {core.window_not_drawn(job.picked.window, error.why)}",
                                alert=True)
                return
            except OSError:
                log.error(traceback.format_exc())
                self._paste_end(job, f"Didn't paste: the {'window' if job.picked.kind == 'window' else 'screen'} "
                                     "couldn't be copied just now.", alert=True)
                return
            if job.session is None and job.on_done is None and job.picked.rect is not None:
                self.flash(job.picked.rect)
        job.pasted_image = job.image
        width = job.options["max_width"]
        if width and job.image.width > width:  # the history keeps the whole picture
            job.pasted_image = job.image.resize(core.fit_width(job.image.size, width), Image.Resampling.LANCZOS)
        if any(kind == "words" for kind, _ in job.steps):
            self._paste_read_words(job)
        else:
            self._paste_go(job)

    def _paste_read_words(self, job):
        """Read the words in the picture off the Tk thread (as Copy as text does), then go on."""
        got = {}

        def work():
            try:
                got["text"] = core.read_best(job.image, plat.ocr, budget_s=plat.ui["ocr_budget_s"])
            except Exception as error:
                got["error"] = error
        worker = threading.Thread(target=work, name="snipper-paste-words", daemon=True)
        worker.start()

        def finish(job):
            if worker.is_alive():
                self._paste_later(job, 50, finish)
                return
            error = got.get("error")
            if isinstance(error, core.OcrUnavailable):
                self._paste_end(job, f"Didn't paste the words: {error}", alert=True)
                return
            if error is not None:
                raise error
            if not got["text"].strip():
                self._paste_end(job, "Didn't paste: no words could be read in what it copied.", alert=True)
                return
            job.words = got["text"]
            self._paste_after_read(job, time.monotonic() + (30 if job.session is not None else 3))
        self._paste_later(job, 50, finish)

    def _paste_after_read(self, job, give_up):
        """Reading the words takes seconds, so before the window comes forward and the click goes
        in, keys and mouse buttons must be up again, and a watch send waits, as it did before it
        started, until no one has touched the keyboard or mouse for IDLE_BEFORE_SEND_S."""
        busy = plat.modifiers_down() or plat.buttons_down() or (job.session is not None and not core.person_idle(
            self.idle(), time.monotonic(), IDLE_BEFORE_SEND_S, plat.last_injected()))
        if not busy:
            job.started = time.monotonic()  # what a watch send's touched-since rule counts from
            self._paste_go(job)
        elif time.monotonic() < give_up:
            self._paste_later(job, 250, lambda j: self._paste_after_read(j, give_up))
        else:
            job.held_back = True  # a watch waits and tries again, as it does before a send; not a failed send
            self._paste_end(job, "Didn't paste: someone kept using the keyboard or mouse while it read the words.")

    def _paste_go(self, job):
        """What goes in first onto the clipboard (and the picture into the history), then the
        window to the front, then the click on the spot, unless the cursor is kept."""
        first = next(kind for kind, _ in job.steps if kind in ("picture", "words", "message"))
        try:
            self._clip(job, "words" if first == "words" else "picture")
        except OSError:
            log.error(traceback.format_exc())
            self._paste_end(job, "Didn't paste: the clipboard was busy. Try again.", alert=True)
            return
        if job.remember:
            self._remember(job.image, job.words, png=job.png)
            self._copied_again()
        if not self._paste_window(job):
            return
        if job.steps[0][0] != "click":  # Keep my cursor: no click, so the mouse is left where it is
            self._paste_later(job, KEYS_SETTLE_MS, lambda j: self._paste_step(j, 0))
            return
        job.back = plat.cursor()
        self.trace.update(back=job.back, click=job.point)
        if not plat.click(*job.point, expect=job.window["id"]):
            under = plat.window_at(*job.point)
            if under is None or under["id"] != job.window["id"]:
                self._paste_end(job, f"Didn't paste: {core.window_words(under, missing='something else')} covered "
                                     f"the paste spot in {job.where} just before the click.", alert=True)
            else:
                self._paste_end(job, plat.ui["click_refused"], alert=True)
            return
        self.trace["click_at"] = time.time()
        self._paste_later(job, CLICK_SETTLE_MS, lambda j: self._paste_step(j, 1))

    def _clip(self, job, what):
        """Put what ("picture", "words" or "message") on the clipboard for the next Ctrl+V, unless
        it's there already; job.seq is then the clipboard's number for this paste. Raises OSError
        when the clipboard is busy."""
        if job.clip == what and plat.clipboard_seq() == job.seq:
            return
        if what == "picture":
            if job.pasted_image is job.image:  # not made smaller for the paste: the history keeps the same one
                job.png = plat.image_to_clipboard(job.image, job.png)
            else:
                plat.image_to_clipboard(job.pasted_image)
        else:
            plat.text_to_clipboard(job.words if what == "words" else job.message)
            job.text_put = True  # the picture goes back on the clipboard however this ends
        job.seq, job.clip = plat.clipboard_seq(), what

    def _paste_window(self, job):
        """Find the paste spot's window wherever it went (strictly, for a watch send), bring it to
        the front, follow the spot to where it is in it now, and check that the spot is on a monitor
        and that the window is what's under it (not when the cursor is kept: there's no click);
        or end the paste and say why. A window showing another tab than the spot was picked in,
        with what it copies in that same window (core.other_tab), gets nothing: a click there
        would land in the tab that is showing."""
        mine = self.own_windows()
        window = plat.find_window(job.target, exclude=mine, strict=job.strict)
        if window is not None and self._other_tab(job.target, window, job.picked, mine):
            self._paste_end(job, core.other_tab_message(job.target), alert=True)
            return False
        if window is None:
            self._paste_end(job, core.not_open_message(job.target), alert=True)
            return False
        job.front_before = plat.foreground_window()
        if (job.session is not None and job.box is not None and self.watch_orb.top is not None
                and self.watch_orb.at is not None and not self.watch_orb.see_through
                and core.rects_overlap(self.watch_orb.at, job.box)):
            self.watch_orb.see_through = True
            plat.overlay_visible(self.watch_orb.top, False)
            time.sleep(0.08)
            job.hid_watch_orb = True
        if job.session is not None and job.box is not None:
            job.area_top = self._area_top(job.box, exclude={window["id"], *mine})
        if not plat.activate(window):
            self._paste_end(job, f"Didn't paste: {core.window_words(window)} wouldn't come to the front.", alert=True)
            return False
        job.activated = True
        window = plat.window_info(window["id"]) or window  # its size once restored
        point = core.follow_spot(job.spot, job.target.get("rect"), window.get("rect"))
        clicks = job.steps[0][0] == "click"
        if clicks and not core.on_monitors(point, plat.monitors()):
            self._paste_end(job, f"Didn't paste: the paste spot in {core.window_words(window)} is off the screen. "
                                 "Move the window back, or pick the spot again.", alert=True)
            return False
        if (clicks and self.watch_orb.top is not None and self.watch_orb.at is not None
                and not self.watch_orb.see_through and core.on_monitors(point, [self.watch_orb.at])):
            self.watch_orb.see_through = True
            plat.overlay_visible(self.watch_orb.top, False)
            time.sleep(0.08)
            job.hid_watch_orb = True
        under = plat.window_at(*point) if clicks else window
        if under is None or under["id"] != window["id"]:
            self.trace.update(covered_by=under and under["id"], own=sorted(self.own_windows()),
                              panel_state=self.panel and self.panel.state())
            self._paste_end(job, f"Didn't paste: {core.window_words(under, missing='something else')} covers "
                                 f"the paste spot in {core.window_words(window)}.", alert=True)
            return False
        job.window, job.where, job.point = window, core.window_words(window), point
        return True

    def side_windows(self):
        """This app's windows beside the main one (history, preview, Advanced, Answer it options),
        whether open or not: what a paste or an answer puts out of the way, and never pastes into."""
        options = self.answer_options.win if self.answer_options is not None else None
        return [win for win in (self.history_win, self.preview_win, self.advanced_win, options) if win is not None]

    def own_windows(self):
        """Ids of this app's own windows, which a paste never goes to."""
        box = self.answering.box.top if self.answering is not None and self.answering.box is not None else None
        mine = [self.panel, self.capture, *self.side_windows(), *self.overlay_tops, *self.shown_tops,
                *self.orb.orb_windows(), *self.watch_orb.orb_windows(), self.frame.top, box]
        return {plat.tk_window_id(w) for w in mine if w is not None and w.winfo_exists()}

    def current_spot(self):
        """The paste spot as it is now, following its window when that window can be found."""
        spot, target = self.saved_spot()
        if spot and target:
            window = plat.find_window(target, exclude=self.own_windows())
            if window is not None:
                return core.follow_spot(spot, target.get("rect"), window.get("rect")), window
        return spot, target

    def _stopped(self, job, index, why):
        """End the paste before step index, for why: what went in and what was skipped, said."""
        self._paste_end(job, core.paste_stopped(job.steps, index, job.where, why, MAC), alert=not job.pasted)

    def _keystroke_ok(self, job, index):
        """Right before keystroke index of the paste: True when it may go; otherwise the paste ends
        here and the status says what was done and why it stopped. A watch send leaves out its send
        key when someone used the keyboard or mouse since it started (the new line of Add it under
        the last one isn't a send, and goes in anyway)."""
        kind, value = job.steps[index]
        if self.test_hook is not None:
            self.test_hook({"picture": "image", "send": "enter", "line": "enter"}.get(kind, kind))
        why = None
        if job.cancelled:
            why = "the watch was stopped."
        elif plat.foreground_window() != job.window["id"]:
            if not any(done in ("picture", "words", "message") for done, _ in job.steps[:index]):
                self._paste_end(job, "The paste spot's window wasn't in front, so nothing was pasted.", alert=True)
            else:
                self._paste_end(job, core.paste_stopped_because(job.steps, index, job.where,
                                                                "its window lost the front", MAC))
            return False
        elif plat.modifiers_down():
            why = "a key was held down."
        elif plat.clipboard_seq() != job.seq:
            why = "something else changed the clipboard."
        elif (kind == "send" or (kind == "keys" and core.might_send(value))) and job.session is not None and core.person_touched(
                self.idle(), time.monotonic(), job.started, plat.last_injected()):
            why = "someone used the keyboard or mouse after the send started."
        if why is None:
            return True
        self._stopped(job, index, why)
        return False

    def _paste_step(self, job, index):
        """Step index of the paste (core.paste_steps): a wait, or one keystroke, which goes only when
        _keystroke_ok says so; then the next step, after the time the app it went to needs."""
        kind, value = job.steps[index]
        if kind != "wait":
            if not self._keystroke_ok(job, index):
                return
            if kind in ("picture", "words", "message"):
                try:
                    self._clip(job, kind)
                except OSError:
                    log.error(traceback.format_exc())
                    if job.pasted:
                        self._paste_end(job, core.paste_stopped_because(job.steps, index, job.where,
                                                                        "the clipboard was busy", MAC))
                    else:
                        self._stopped(job, index, "the clipboard was busy. Try again.")
                    return
                pressed = plat.press_paste(job.window)
            else:
                pressed = plat.press_keys(value, job.window)
            if not pressed:
                self._stopped(job, index, f"{plat.ui['os_name']} refused the key press.")
                return
            name = {"picture": "paste", "send": "enter", "line": "enter"}.get(kind, kind)
            self.trace[name if kind != "keys" else f"keys:{value}"] = time.time()
            if kind in ("picture", "words") and not job.pasted:
                job.pasted = True
                self._mouse_back(job)
        if index + 1 == len(job.steps):
            job.complete = True
            self._paste_end(job, core.paste_done(job.options, job.where, bool(job.message), MAC))
            return
        if kind == "wait":
            ms = value * 1000
        elif job.steps[index + 1][0] == "wait":
            ms = 0  # the wait is the time this step gets
        else:
            ms = MESSAGE_WAIT_MS if kind in ("picture", "words", "message") else KEYS_SETTLE_MS
        self._paste_later(job, ms, lambda j: self._paste_step(j, index + 1))

    def _mouse_back(self, job):
        if job.back is not None and not job.mouse_back:
            plat.set_cursor(*job.back)
            job.mouse_back = True
            self.trace["restored"] = job.back

    def _paste_end(self, job, status, alert=False):
        """The one way out of a paste, however it ends: no more steps, the mouse back, then, once
        the paste's window has had a moment with its last keystroke (and the message), the rest in
        _paste_finish."""
        if job.ended:
            return
        job.ended = True
        for timer in job.timers:
            try:
                self.root.after_cancel(timer)
            except Exception:
                pass
        job.timers.clear()
        try:
            self._mouse_back(job)
        except Exception:
            log.error(traceback.format_exc())
        if job.pasted or job.text_put:
            # Windows hands a key to whichever window is in front when it gets to it, not when it
            # was sent: showing a window or giving the keyboard back at once can take the last
            # keystroke away from the paste's window. Wait, as for the clipboard.
            self.root.after(MESSAGE_WAIT_MS, lambda: self._paste_finish(job, status, alert))
        else:
            self._paste_finish(job, status, alert)

    def _paste_finish(self, job, status, alert):
        """The picture back on the clipboard, busy cleared and the status set (whatever goes wrong
        here), the keyboard back to the window that had it (a watch send), then on_done."""
        try:
            if job.text_put:
                job.text_put = False
                plat.image_to_clipboard(job.image, job.png)
            if job.from_panel and self.panel is not None and self.panel.state() == "normal":
                self.reshow = "front"  # the destination may have covered the panel without us hiding it
            if alert:
                plat.beep()
                # no window on top to say why (shut, or coming back behind): a note by the menu does;
                # a watch and Answer it say it their own way
                on_top = self.reshow == "front" or (not self.reshow and self.panel_look() == "front")
                if not on_top and job.session is None and job.on_done is None:
                    self._show_note(status, ALERT_NOTE_S)
        except Exception:
            log.error(traceback.format_exc())
        finally:
            if getattr(job, "hid_watch_orb", False):
                self.watch_orb.see_through = False
                if self.watch_orb.top is not None:
                    plat.overlay_visible(self.watch_orb.top, True)
            if self.job is job:
                self.job = None
            if job.session is not None:
                job.session.send_note = None if job.complete else status  # what a send didn't do, for the status line
                if job.session.job is job:
                    job.session.job = None
            reshown = self.reshow
            try:
                self._done(status)
            except Exception:
                self.picking = self.busy = False
                log.error(traceback.format_exc())
        try:
            if job.session is not None and job.session.cancelled and job.session.restore_panel:
                # A watch stopped mid-send must let the last key land before taking focus.
                self.return_panel(job.session.restore_panel)
            elif job.activated and (job.session is not None or job.options["go_back"]) and not (job.from_panel and reshown):
                self._give_back(job)
        except Exception:
            log.error(traceback.format_exc())
        if job.on_done:
            try:
                job.on_done(None if job.held_back else job.pasted)
            except Exception:
                log.error(traceback.format_exc())

    def _area_top(self, box, exclude=()):
        """The id of the window showing most of the watched area (its corners and middle), not
        counting the ids in exclude; None when none shows."""
        seen = [(plat.window_at(*point) or {}).get("id") for point in core.box_points(box)]
        counts = Counter(wid for wid in seen if wid is not None and wid not in exclude)
        return counts.most_common(1)[0][0] if counts else None

    def _give_back(self, job):
        """After a watch send, or a paste with Go back on, put the windows back as they were. The
        send brought the paste's window to the front; when that leaves it over the watched area (a
        watch send only: no other paste has an area_top), the window that showed the
        area comes back on top first (or the watch would see only the paste's window from now on),
        then the keyboard goes back to the window that had it, when that's a different one. In the
        usual case, someone working in the watched window, that's one window and one activate.
        Neither is ever the paste's own window or one of this app's; a window that's gone is skipped."""
        paste_window = job.window["id"] if job.window is not None else None
        mine = self.own_windows()
        order = []
        if job.area_top is not None and paste_window in {
                (plat.window_at(*point) or {}).get("id") for point in core.box_points(job.box)}:
            order.append(job.area_top)
        if job.front_before is not None and job.front_before not in order:
            order.append(job.front_before)
        for wid in order:
            if wid == paste_window or wid in mine:
                continue
            window = plat.window_info(wid)
            if window is None or not plat.activate(window, timeout=0.5):
                log.info(f"watch: couldn't bring back window {wid} after a send")
                continue
            self.trace.setdefault("brought_back", []).append(wid)
            if wid == job.front_before:
                self.trace["gave_back"] = wid

    def show_picks(self, seconds=4):
        """Outline what it copies and ring the paste spot, so the user can see what's picked."""
        if self.shown is not None:
            self._clear_shown(restore=True)
            return
        picked = self.picked_now()
        spot, target = self.current_spot()
        if picked.rect is None and spot is None:
            self.show_panel(f"Nothing to show: {picked.why}" if picked.why else "Nothing picked yet.")
            return
        self.busy = True
        rects = [picked.rect] if picked.rect else []
        if spot:
            rects.append(core.ring(spot, self.px(40)))
        self._hide_panel_then(lambda: self._draw_picks(picked, spot, target, seconds), rects=rects)

    def _clear_shown(self, restore=False, bring_back=False):
        """Take down the Show what's picked overlay; if restore, finish the action and return panel."""
        if self.shown_timer is not None:
            try:
                self.root.after_cancel(self.shown_timer)
            except tk.TclError:
                pass
            self.shown_timer = None
        sr, sh = self.shown_reshow, list(self.shown_rehide)
        if restore or bring_back:
            self.shown_reshow, self.shown_rehide = False, []
        if self.shown is None and not self.shown_tops:
            return
        tops, self.shown, self.shown_tops = list(self.shown_tops), None, []
        for top in tops:
            if top.winfo_exists():
                top.destroy()
        if restore:
            self.reshow = self.reshow or sr
            for win in sh:
                if win not in self.rehide:
                    self.rehide.append(win)
            if self.reshow != "front":
                plat.return_front(self.front)
            self._done(self.shown_status)
        elif bring_back:
            for win in sh:
                if win.winfo_exists():
                    win.deiconify()
            if sr and self.panel is not None and self.panel.winfo_exists():
                self.panel.deiconify()

    def _draw_picks(self, picked, spot, target, seconds):
        px = self.px
        red, blue = ui.RED, ui.BLUE
        box, monitors = picked.rect, plat.monitors()
        words = {"area": "Copies from here", "window": "Copies this window", "screen": "Copies this screen"}[picked.kind]
        self.front = plat.remember_front()
        pad_x, pad_y = px(8), px(4)
        tops = []
        for screen in plat.overlay_screens():
            vx, vy, vw, vh, _scale = screen
            top = tk.Toplevel(self.root)
            key = plat.overlay_window(top, "show")  # see-through, non-activating, and click-through
            top.geometry(f"{vw}x{vh}+{vx}+{vy}")
            canvas = tk.Canvas(top, width=vw, height=vh, bg=key, highlightthickness=0)
            canvas.pack()

            def tag(x, y, text, color, anchor, canvas=canvas):
                label = canvas.create_text(x, y, text=text, fill="white", anchor=anchor,
                                           font=(plat.ui["font"], plat.ui["tag_size"], "bold"))
                x0, y0, x1, y1 = canvas.bbox(label)
                canvas.tag_lower(canvas.create_rectangle(x0 - pad_x, y0 - pad_y, x1 + pad_x, y1 + pad_y,
                                                         fill=color, outline=""), label)

            if box and core.rects_overlap(box, (vx, vy, vx + vw, vy + vh)):
                x0, y0, x1, y1 = core.outline_box(box, monitors)
                canvas.create_rectangle(x0 - vx, y0 - vy, x1 - vx, y1 - vy, outline=red, width=max(2, px(4)))
                x, y, anchor = core.tag_spot(box, monitors)
                tag(x - vx, y - vy, words, red, anchor)
            if spot and core.rects_overlap(core.ring(spot, px(40)), (vx, vy, vx + vw, vy + vh)):
                x, y = spot[0] - vx, spot[1] - vy
                r_ring, r_in, r_out = px(20), px(8), px(32)
                w_ring, w_arm = max(2, px(4)), max(2, px(3))
                canvas.create_oval(x - r_ring, y - r_ring, x + r_ring, y + r_ring, outline=blue, width=w_ring)
                canvas.create_line(x - r_out, y, x - r_in, y, fill=blue, width=w_arm)
                canvas.create_line(x + r_in, y, x + r_out, y, fill=blue, width=w_arm)
                canvas.create_line(x, y - r_out, x, y - r_in, fill=blue, width=w_arm)
                canvas.create_line(x, y + r_in, x, y + r_out, fill=blue, width=w_arm)
                spot_text = f"Pastes here: {core.window_words(target)}"
                probe = canvas.create_text(0, 0, text=spot_text, fill="white", anchor="nw",
                                           font=(plat.ui["font"], plat.ui["tag_size"], "bold"))
                bx0, by0, bx1, by1 = canvas.bbox(probe)
                canvas.delete(probe)
                mon = core.screen_under(monitors, *spot) or (vx, vy, vx + vw, vy + vh)
                tx, ty, anchor = core.spot_tag_placement(
                    spot, mon, (bx1 - bx0) + 2 * pad_x, (by1 - by0) + 2 * pad_y,
                    offset=px(28), margin=px(12))
                tag(tx - vx, ty - vy, spot_text, blue, anchor)
            plat.overlay_shown(top, screen, "show")
            tops.append((top, canvas))
        first = tops[0][0]
        self.shown, self.shown_tops = first, [top for top, _canvas in tops]
        self.shown_reshow, self.shown_rehide = self.reshow, list(self.rehide)
        self.reshow, self.rehide = False, []
        self.shown_status = (f"Blue ring: pastes there. {picked.why[:1].upper()}{picked.why[1:]}" if picked.why
                             else "Red box: copies from there. Blue ring: pastes there.")
        self.busy = False  # click-through and non-blocking: hotkeys work immediately while shown
        for top, canvas in tops:
            canvas.bind("<Button-1>", lambda _e: self._clear_shown(restore=True))
            top.bind("<Escape>", lambda _e: self._clear_shown(restore=True))
        self.shown_timer = self.root.after(int(seconds * 1000), lambda: self._clear_shown(restore=True))

    def flash(self, box, text=None):
        """A quick white flash with a red border over the copied area, or a short dark card on it,
        that never takes focus."""
        self._clear_flash()
        handle = plat.flash(box, text)
        self.last_flash, self.last_flash_text, self.flashing = handle, text, handle
        if handle:
            if text is None and not plat.reduce_motion():
                self.flash_timers.append(self.root.after(110, lambda h=handle: self.flashing == h and plat.flash_alpha(h, 0.55)))
                self.flash_timers.append(self.root.after(160, lambda h=handle: self.flashing == h and plat.flash_alpha(h, 0.22)))
                self.flash_timers.append(self.root.after(210, lambda h=handle: self._clear_flash(h)))
            else:
                self.flash_timers.append(self.root.after(180 if text is None else 1600, lambda h=handle: self._clear_flash(h)))

    # -- the window --

    def _sync_status(self):
        """Keep every status strip's text, muted/bright foreground, and semantic dot in sync."""
        text = self.status.get()
        tone = core.status_tone(text, self.watching)
        self.status_shown.set(text if text.strip() else "Ready")
        fg = ui.DIM_ON_INK if tone == "idle" else ui.ON_INK
        dot_fg = {"watch": ui.LAMP_ON, "ok": ui.LAMP_ON, "warn": "#ffbc66", "error": ui.RED_ON_INK}.get(tone)
        alive = []
        for lamp, label in self.status_strips:
            try:
                if not label.winfo_exists():
                    continue
            except tk.TclError:
                continue
            alive.append((lamp, label))
            label.configure(fg=fg)
            if dot_fg:
                lamp.configure(bg=dot_fg)
                lamp.pack(side="left", padx=(0, self.px(10)), before=label)
            else:
                lamp.pack_forget()
        self.status_strips = alive

    def _close_panel(self):
        """A deliberate close supersedes any automatic return, including a mid-run reopen."""
        self.reshow = False
        self._cancel_panel_handback()
        if self.session is not None:
            self.session.restore_panel = False
        if self.answering is not None:
            self.answering.panel_closed = True
        self.panel.withdraw()

    def panel_look(self):
        """How the window is now, so an action can leave it the same way: None when it's shut,
        "front" when it's open and this app has the keyboard, "behind" when it's open under another
        app's window (Answer it from a shortcut while working in the browser)."""
        panel = self.panel
        try:
            if panel is None or not panel.winfo_exists() or panel.state() != "normal":
                return None
        except tk.TclError:
            return None
        return "front" if plat.own_front() else "behind"

    def front_now(self):
        """(the window with the keyboard, the app in front unless it's this one), taken before this
        app shows its own windows again, for return_panel to hand the front back to. The keyboard
        can be with no window a person sees, or with this app's own: on Windows the tray's hidden
        window keeps it after a tray menu. Then the top window of another app a person sees stands
        in."""
        mine = self.own_windows()
        seen = [w["id"] for w in plat.windows_front_to_back() if w["id"] not in mine]
        window = plat.foreground_window()
        if window not in seen:
            window = seen[0] if seen else None
        return window, plat.remember_front()

    def return_panel(self, look, front=None):
        """Put the window back the way panel_look found it before an action: "front" comes back on
        top with the keyboard (show_panel); "behind" comes back open without keeping the front,
        which goes back to the window that had it (front, from front_now; now when not given: the
        question, the paste spot); None stays shut."""
        if look == "front":
            log.info("window: back on top, as it was")
            self.show_panel()
            return
        if look != "behind" or self.panel is None or not self.panel.winfo_exists():
            return
        self._cancel_panel_handback()
        front_window, front_app = front if front and any(front) else self.front_now()
        self._refresh_panel()
        self.panel.deiconify()  # Tk takes the front with it on a Mac, and on Windows when it's allowed to

        def give_back():
            self.panel_handback = None
            try:
                if self.panel is None or not self.panel.winfo_exists() or self.panel.state() != "normal":
                    return  # shut or taken aside again meanwhile
                took = plat.own_front()
                activated = None
                if took:
                    info = plat.window_info(front_window) if front_window else None
                    if info is not None:
                        activated = plat.activate(info, timeout=0.5)
                    else:
                        plat.return_front(front_app)
                under = plat.put_under(self.panel, front_window)  # it can be on top without the keyboard
                log.info(f"window: back behind (front window known {front_window is not None}, it took the "
                         f"front {took}, handed back {activated}, ordered under it {under})")
            except Exception:  # a finished action stays finished: this only tidies the window order
                log.error(traceback.format_exc())
        self.panel_handback = self.root.after(HANDBACK_MS, give_back)

    def _cancel_panel_handback(self):
        if self.panel_handback is not None:
            try:
                self.root.after_cancel(self.panel_handback)
            except tk.TclError:
                pass
            self.panel_handback = None

    def show_panel(self, status=None):
        self.orb.cancel_handback()
        self._cancel_panel_handback()
        if self.watch_orb.visible() and self.watch_orb.state == "stopped":
            self.watch_orb.close()
        self.shown_reshow = False
        rehide, self.shown_rehide = self.shown_rehide, []
        for win in rehide:
            if win.winfo_exists():
                win.deiconify()
        if self.answering is not None:
            self.answering.panel_closed = False
        if status is not None:
            self.status.set(status)
        if self.panel is None:
            self._build_panel()
        self._refresh_panel()
        self._tab_opened(self.notebook.index("current"))
        self.notebook.fit()
        self.panel.deiconify()
        self.panel.lift()
        self.panel.focus_force()

    def _refresh_panel(self):
        if self.panel is None:
            return
        box = self.saved_box()
        settings = self.settings()
        source, monitors = settings["source"], plat.monitors()
        live_spot, target = self.current_spot()
        self.area_text.set(core.source_text(source, box, monitors))
        self.spot_text.set(core.spot_text(live_spot, target))
        files = settings["files"]
        self.save_folder_var.set(str(core.capture_folder(files)))
        self.save_format_var.set(files["format"])
        self.watch_files_var.set(files["watch"])
        if not self.watching:
            self.watch_button.set(core.watch_action(files["watch"]))
        self._show_paste()
        src_rect = core.source_rect(source, box, monitors)
        if source["kind"] == "window":
            live_src = plat.find_window(source["window"], exclude=self.own_windows())
            if live_src and live_src.get("rect"):
                src_rect = tuple(live_src["rect"])
        self.map_picks = (src_rect, live_spot)
        self._draw_map()
        self._refresh_guide()
        if getattr(self, "watch_btn", None) is not None and self.watch_btn.winfo_exists():
            self.watch_btn.set_kind("active_green" if self.watching else "plain")
        if getattr(self, "answer_btn", None) is not None and self.answer_btn.winfo_exists():
            self.answer_btn.set_kind("active_blue" if self.answering is not None else "plain")
        ans = settings["answer"]
        backend_label = {"auto": "Auto", "claude": "Claude", "codex": "Codex", "chat": "Chat window"}.get(
            ans.get("backend"), "Auto")
        self.answer_summary_var.set(core.answer_summary(ans, backend_label))
        self._sync_status()
        self.watch_lamp.configure(bg=ui.GREEN if self.watching else ui.RULE)
        if self.keys_text.get() and self.keys_text.get() != self.status.get():  # once the status moves on
            self.keys_label.grid()
        else:
            self.keys_label.grid_remove()
        if self.update:
            self.update_row.grid()
        else:
            self.update_row.grid_remove()
        if self.watch_text.get():
            self.watch_label.grid()
        else:
            self.watch_label.grid_remove()
        if self.permission_rows:
            granted = plat.permissions()
            for what, row in self.permission_rows.items():
                self.permission_texts[what].set(core.permission_line(what))
                if granted[what]:
                    row.grid_remove()
                else:
                    row.grid()

    def turn_on(self, what):
        """Ask macOS for a permission (the window's button), then keep the lines up to date while
        the window is open: the switch is flipped in System Settings, not here."""
        self.ask_permission(what)
        later = " Then click Quit and Reopen." if what == "screen" else ""
        self.status.set(f"Turn on {core.PERMISSION_NAMES[what]} for {APP_NAME} in System Settings.{later}")
        self._refresh_panel()
        self._recheck_permissions()

    def _recheck_permissions(self, tries=90):
        if self.panel is None or self.panel.state() != "normal" or tries <= 0:
            return
        self._refresh_panel()
        if not all(plat.permissions()[what] for what in self.permission_rows):
            self.root.after(2000, lambda: self._recheck_permissions(tries - 1))

    def _show_paste(self):
        """The paste settings into the window's fields, and the Also line shown or hidden."""
        paste = self.options()
        self.kind_var.set(paste["kind"])
        self.also_text.set(core.paste_also(paste, MAC))
        self.wait_var.set(f"{paste['wait']:g}")
        self.width_var.set(str(paste["max_width"] or 0))
        self.keep_cursor_var.set(paste["keep_cursor"])
        self.go_back_var.set(paste["go_back"])
        self.what_var.set(paste["what"])
        self.message_at_var.set(paste["message_at"])
        self.paste_keys_shown["send_key"].set(core.display_hotkey(paste["send_key"], MAC))
        for side in ("before", "after"):
            self.paste_keys_shown[side].set(core.join_words([core.display_hotkey(k, MAC) for k in paste[side]])
                                     if paste[side] else "Nothing")
        label = getattr(self, "also_label", None)
        if label is not None and label.winfo_exists():
            if self.also_text.get():
                label.pack(anchor="w", pady=(self.px(3), 0))
            else:
                label.pack_forget()

    def save_kind(self, *_):
        self.save_paste(kind=self.kind_var.get())

    def save_advanced(self, *_):
        """Save the Advanced window's fields: the wait, the widest picture, the cursor, what's
        pasted, where the message goes and going back."""
        paste = self.options()
        try:
            width = int(float(self.width_var.get()))
        except (ValueError, OverflowError):
            width = paste["max_width"] or 0
        self.save_paste(wait=core.clamp_delay(self.wait_var.get(), fallback=paste["wait"]),
                        max_width=max(width, core.MIN_MAX_WIDTH) if width > 0 else None,
                        keep_cursor=bool(self.keep_cursor_var.get()), go_back=bool(self.go_back_var.get()),
                        what=self.what_var.get(), message_at=self.message_at_var.get())

    def reset_advanced(self):
        kind = self.options()["kind"]
        self.save_paste(**dict(core.default_paste(), kind=kind))
        self.status.set("The advanced paste settings are back to how they started.")

    def choose_folder(self):
        """Keep the previous folder on cancel. Pause captures until the dialog is gone."""
        if self.busy or self.picking or self.answering is not None:
            return
        folder = core.capture_folder(self.settings()["files"])
        self.busy = True
        try:
            chosen = filedialog.askdirectory(parent=self.panel, title="Save pictures to", mustexist=True,
                                             initialdir=str(folder) if folder.is_dir() else str(Path.home()))
        finally:
            self.busy = False
        if chosen:
            self.save_file_options(folder=str(Path(chosen)))

    def open_save_folder(self):
        try:
            self.open_folder(core.capture_folder(self.settings()["files"]))
        except OSError:
            log.exception("open save folder")
            self.status.set("Couldn't open the folder. Choose another folder on the Snip tab.")

    def save_file_options(self, folder=None):
        files = self.settings()["files"]
        changed = dict(files, folder=folder or files["folder"], format=self.save_format_var.get(),
                       watch=self.watch_files_var.get())
        if changed == files:
            return
        if self.save(files=changed):
            if self.watching and (self.session.files or changed["watch"]):
                self.stop_watch("Stopped watching. Start again to use the new save settings.")
            elif self.tray is not None:
                self.tray.set_menu(self.tray_rows())
        self._refresh_panel()

    def save_watch(self, *_):
        """Save the watch numbers from their fields, kept to their ranges (at least a second between
        looks, five between sends), and show the fields what was saved. A watch already on keeps
        the numbers it started with."""
        watch = self.settings()["watch"]
        changed = dict(watch)
        for key, setting, scale in (("interval", "interval", 1), ("cooldown", "cooldown", 1),
                                    ("percent", "threshold", 0.01), ("max_sends", "max_sends", 1)):
            try:
                changed[setting] = float(self.watch_vars[key].get()) * scale
            except ValueError:
                pass
        interval, cooldown, threshold, max_sends = core.watch_numbers(changed)
        changed.update(interval=interval, cooldown=cooldown, threshold=threshold, max_sends=max_sends)
        if changed != watch:
            self.save(watch=changed)
        self._show_watch_numbers(changed)

    def _show_watch_numbers(self, watch):
        interval, cooldown, threshold, max_sends = core.watch_numbers(watch)
        for key, value in (("interval", interval), ("cooldown", cooldown), ("percent", threshold * 100),
                           ("max_sends", max_sends)):
            shown = f"{value:g}"
            if self.watch_vars[key].get() != shown:
                self.watch_vars[key].set(shown)

    @staticmethod
    def _save_on_leave(field, save):
        """A number field saves when it loses the keyboard, on Return, and on its arrows (the
        Spinbox's command), never at each key: a half-typed number would be checked against its
        range and rewritten under the typing."""
        for event in ("<FocusOut>", "<Return>", "<KP_Enter>"):
            field.bind(event, save)

    def save_message(self, *_):
        if self.message_var.get() != self.settings().get("message"):
            self.save(message=self.message_var.get())

    def ui_scale(self):
        """1.0 at 100 percent display scaling, 2.0 at 200 percent."""
        return float(self.root.tk.call("tk", "scaling")) * 72 / plat.ui["base_dpi"]

    def px(self, n):
        """A layout size in pixels, grown with the display scaling."""
        return int(round(n * self.ui_scale()))

    def rebuild_panel(self):
        """Build the window again, for a new display scaling."""
        if self.panel is not None:
            self.panel.destroy()
            self.panel = None
        self.show_panel()

    def _look(self):
        """The fonts, styles and drawn pictures for the display scaling as it is now."""
        if self.look is None or self.look.scale != self.px(1000):
            self.look = ui.Look(self.root, self.px)
        return self.look

    def _keys(self, action):
        """The text a button shows for action's shortcut, kept current by _hotkeys_changed."""
        shown = self.key_texts.setdefault(action, tk.StringVar(master=self.root))
        shown.set(core.button_keys(self.settings()["hotkeys"], action))
        return shown

    def _build_panel(self):
        look, px = self._look(), self.px
        p = tk.Toplevel(self.root, bg=ui.FACE)
        p.withdraw()
        p.title(APP_NAME)
        p.resizable(False, False)
        p.protocol("WM_DELETE_WINDOW", self._close_panel)
        p.bind("<Escape>", lambda _e: self._clear_shown(restore=True) if self.shown is not None else None)
        p.grid_columnconfigure(0, weight=1)
        wrap, edge = px(560), px(18)
        band = tk.Frame(p, bg=ui.INK, padx=edge)
        band.grid(row=0, column=0, sticky="we")
        tk.Frame(band, bg=ui.INK, height=px(8)).pack(side="top")
        holder = tk.Frame(p, bg=ui.FACE)
        holder.grid(row=1, column=0, sticky="nsew")
        self.notebook = ui.Tabs(band, holder, look)
        self.notebook.on_select = self._tab_opened
        self.tab_names = []
        for name, build in (("Snip", self._tab_snip), ("Shortcuts", self._tab_shortcuts),
                            ("History", self._tab_history), ("Settings", self._tab_settings)):
            page = tk.Frame(holder, bg=ui.FACE, padx=edge, pady=px(16))
            build(page, wrap)
            self.notebook.add(page, name)
            self.tab_names.append(name)
        # Under the pages, whichever tab is open: what wants attention, then the status line.
        self.permission_rows = {}
        if plat.ui["permission_lines"]:  # macOS: a line and a button for each permission that's off
            for row, what in enumerate(("screen", "access"), start=2):
                frame, inside = look.notice(p, ui.STOP)
                frame.grid(row=row, column=0, sticky="we", padx=edge, pady=(0, px(8)))
                text = self.permission_texts.setdefault(what, tk.StringVar(master=self.root))
                ui.Button(inside, look, text=f"Turn on {core.PERMISSION_NAMES[what]}",
                          command=lambda w=what: self.turn_on(w)).pack(side="right", padx=(px(10), 0))
                look.words(inside, textvariable=text, bg=ui.FIELD, wrap=px(330)).pack(side="left")
                self.permission_rows[what] = frame
        self.update_row, inside = look.notice(p, ui.GREEN)
        self.update_row.grid(row=4, column=0, sticky="we", padx=edge, pady=(0, px(8)))
        ui.Button(inside, look, text="Update", command=self.get_update).pack(side="right")
        look.words(inside, textvariable=self.update_text, kind="value", fg=ui.GREEN, bg=ui.FIELD).pack(side="left")
        self.keys_label, inside = look.notice(p, ui.WARN)
        self.keys_label.grid(row=5, column=0, sticky="we", padx=edge, pady=(0, px(8)))
        look.words(inside, textvariable=self.keys_text, fg=ui.WARN, bg=ui.FIELD, wrap=wrap - px(30)).pack(side="left")
        strip = tk.Frame(p, bg=ui.INK, padx=edge, pady=px(9))
        strip.grid(row=6, column=0, sticky="we")
        self.lamp = tk.Frame(strip, bg=ui.LAMP_ON, width=px(8), height=px(8))
        self.status_label = look.words(strip, textvariable=self.status_shown, fg=ui.DIM_ON_INK, bg=ui.INK,
                                       wrap=wrap - px(18))
        self.status_label.pack(side="left")
        self.status_strips.append((self.lamp, self.status_label))
        self.panel = p
        self._refresh_panel()  # the real words first, so the window is measured as it will be
        self.notebook.fit()
        p.update_idletasks()
        width, height = p.winfo_reqwidth(), p.winfo_reqheight()
        screen_w, screen_h = plat.primary_size()
        p.geometry(f"+{max(0, (screen_w - width) // 2)}+{max(0, (screen_h - height) // 3)}")

    def _draw_map(self, _event=None):
        """The small picture of the screens on the Snip tab: the copy area as a red box and the
        paste spot as a blue ring, the way Show what's picked draws them on the real ones."""
        canvas, px = self.map_canvas, self.px
        canvas.delete("all")
        width = max(canvas.winfo_width(), int(canvas["width"]))  # as big as it has been made, or as it asked
        height = max(canvas.winfo_height(), int(canvas["height"]))
        found = core.screen_map(plat.monitors(), width - px(16), height - px(16), *self.map_picks)
        left, top = (width - found["size"][0]) // 2, (height - found["size"][1]) // 2
        multi = len(found["screens"]) > 1
        for idx, (x0, y0, x1, y1) in enumerate(found["screens"], start=1):
            canvas.create_rectangle(left + x0, top + y0, left + x1 - 1, top + y1 - 1, fill=ui.SCREEN,
                                    outline=ui.SCREEN_EDGE)
            if multi and (x1 - x0) >= px(20) and (y1 - y0) >= px(18):
                canvas.create_text(left + x0 + px(4), top + y0 + px(3), text=str(idx), anchor="nw",
                                   fill="#8c939e", font=(plat.ui["font"], max(7, plat.ui["small_size"] - 1)))
        line = max(1, px(2))
        if found["box"]:
            x0, y0, x1, y1 = found["box"]
            canvas.create_rectangle(left + x0, top + y0, left + x1, top + y1, outline=ui.RED_ON_INK, width=line)
        if found["spot"]:
            x, y = left + found["spot"][0], top + found["spot"][1]
            near, far = px(3), px(8)
            canvas.create_oval(x - near, y - near, x + near, y + near, outline=ui.BLUE_ON_INK, width=line)
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                canvas.create_line(x + dx * near, y + dy * near, x + dx * far, y + dy * far, fill=ui.BLUE_ON_INK,
                                   width=line)

    def guide_steps(self):
        """The first steps to show now (core.guide_steps)."""
        settings = self.settings()
        keys = "" if "again" in self.taken else core.button_keys(settings["hotkeys"], "again")
        granted = plat.permissions()
        return core.guide_steps(settings, keys, any(not granted[what] for what in self.permission_rows))

    def _copied_again(self):
        """What's picked was copied once more: that ticks off the second of the first steps."""
        if self.settings()["guide"] == "new":
            self.save(guide="copied")

    def _refresh_guide(self):
        """The first steps, on top of the picture of the screens until they're done or skipped; done
        is saved, so they stay away. This never opens the window or brings it up.

        The picture stays in the layout underneath, and the card is made when it's wanted and
        destroyed after: on a Mac, Tk can leave what's taken out and put back undrawn (ui.Tabs)."""
        if self.panel is None:
            return
        steps = self.guide_steps()
        if steps == self.guide_shown:
            return
        self.guide_shown = steps
        if steps:
            if self.guide is None:
                self._make_guide()
            self._draw_guide(steps)
            return
        focused = self._focused()
        if self.guide.focus_lastfor() is self.guide_skip and (
                focused is None or focused.winfo_toplevel() is self.panel):  # else it would bring the window up
            self.show_btn.take_focus(self.guide_skip)
        self.picture.tkraise(self.guide)
        self.guide.destroy()
        self.guide = None
        if self.settings()["guide"] != "done":
            self.save(guide="done")

    def _make_guide(self):
        look, px = self.look, self.px
        self.guide = tk.Frame(self.picture.master, bg=ui.INK, padx=px(12), pady=px(8))
        self.guide.grid(**dict(self.picture.grid_info(), sticky="nsew"))
        self.guide.tkraise(self.picture)  # right after it in the Tab key's order too
        head = tk.Frame(self.guide, bg=ui.INK)
        head.pack(side="top", fill="x", pady=(0, px(6)))
        look.words(head, text="FIRST STEPS", kind="label", fg=ui.DIM_ON_INK).pack(side="left")
        self.guide_skip = ui.Button(head, look, text="Skip", small=True, command=self.skip_guide)
        self.guide_skip.pack(side="right")
        wide = int(self.map_canvas["width"]) + 2 * max(1, px(1)) - px(24)
        self.guide_canvas = tk.Canvas(self.guide, width=wide, height=1, bg=ui.INK, highlightthickness=0, bd=0)
        self.guide_canvas.pack(side="top")

    def _draw_guide(self, steps):
        """Each step with a box before it, ticked once it's done; the one to do now is the brightest."""
        canvas, px, look = self.guide_canvas, self.px, self.look
        canvas.delete("all")
        side, left, y = px(12), px(20), 0
        line = look.metrics(look.text)[1]
        now = next(index for index, (_text, done) in enumerate(steps) if not done)
        for index, (text, done) in enumerate(steps):
            words = canvas.create_text(left, y, text=text, font=look.text, width=int(canvas["width"]) - left,
                                       fill=ui.ON_INK if index == now else ui.DIM_ON_INK, anchor="nw")
            top, thick = y + (line - side) // 2, max(1, px(1))
            canvas.create_rectangle(thick, top, side, top + side, width=thick, fill=ui.LAMP_ON if done else "",
                                    outline=ui.LAMP_ON if done else ui.BLUE_ON_INK if index == now else ui.DIM_ON_INK)
            if done:
                canvas.create_line(px(3), top + px(6), px(5), top + px(9), px(10), top + px(3), fill=ui.INK,
                                   width=max(2, px(2)))
            y = canvas.bbox(words)[3] + px(6)
        canvas.configure(height=y - px(6))

    def skip_guide(self):
        """Put the first steps away. Settings has a button that brings them back."""
        self.save(guide="done")
        self._refresh_guide()

    def show_guide(self):
        """Settings' Show first steps: start them again, on the Snip tab."""
        if self.save(guide="new"):
            self._refresh_guide()
            self.notebook.select(self.tab_names.index("Snip"))

    def _tab_snip(self, f, wrap):
        px, look = self.px, self.look
        f.grid_columnconfigure(1, weight=1)
        side = px(196)  # the picture of the screens, down the right of steps 1 and 2
        gap = px(18)

        def step(row, number, color, label, value, text, action, keys=None):
            look.words(f, text=number, kind="step", fg=color).grid(row=row, column=0, sticky="nw", padx=(0, px(14)))
            block = tk.Frame(f, bg=ui.FACE)
            block.grid(row=row, column=1, sticky="nwe", pady=(px(5), 0))
            look.words(block, text=label, kind="label", fg=ui.MUTED).pack(anchor="w")
            look.words(block, textvariable=value, kind="value", wrap=wrap - px(40) - side - gap).pack(
                anchor="w", pady=(px(1), px(8)))
            ui.Button(block, look, text=text, keys=keys, command=lambda: self.run(action)).pack(anchor="w")

        step(0, "1", ui.RED, "COPY FROM", self.area_text, "Pick", "pick", self._keys("pick"))
        look.rule(f).grid(row=1, column=0, columnspan=2, sticky="we", pady=px(7))
        step(2, "2", ui.BLUE, "PASTE INTO (OPTIONAL)", self.spot_text, "Pick paste spot", "spot")
        self.guide, self.guide_shown = None, []  # _refresh_guide puts the first steps up, if they're wanted
        self.picture = picture = tk.Frame(f, bg=ui.FACE)
        picture.grid(row=0, column=2, rowspan=3, sticky="nse", padx=(gap, 0), pady=(px(5), 0))
        self.show_btn = ui.Button(picture, look, text="Show what's picked", command=lambda: self.run("show"))
        # Tk asks when the Tab key gets to it: no keyboard while the first steps are over it
        self.show_btn.configure(takefocus=lambda _path: "0" if self.guide is not None else "")
        self.show_btn.pack(side="bottom", fill="x", pady=(px(8), 0))
        self.map_frame = tk.Frame(picture, bg=ui.INK, padx=max(1, px(1)), pady=max(1, px(1)))
        self.map_frame.pack(side="top", fill="both", expand=True)
        self.map_canvas = tk.Canvas(self.map_frame, width=side, height=px(96), bg=ui.INK,
                                    highlightthickness=0, bd=0, cursor="hand2")
        self.map_canvas.pack(fill="both", expand=True)
        ui.on_change(self.map_canvas, "<Configure>", self._draw_map)
        self.map_canvas.bind("<Button-1>", lambda _e: self.run("show"))
        self.map_canvas.bind("<Enter>", lambda _e: self.map_frame.configure(bg=ui.BLUE_ON_INK))
        self.map_canvas.bind("<Leave>", lambda _e: self.map_frame.configure(bg=ui.INK))

        box, extras = look.box(f)  # the message and what each paste does, together
        box.grid(row=3, column=1, columnspan=2, sticky="we", pady=(px(8), 0))
        look.words(extras, text="MESSAGE TO SEND WITH IT (OPTIONAL)", kind="label", fg=ui.MUTED).pack(anchor="w")
        self.message_var.set(str(self.settings().get("message") or ""))
        entry = ttk.Entry(extras, textvariable=self.message_var, font=look.text)
        entry.pack(fill="x", pady=(px(4), px(3)))
        for event in ("<FocusOut>", "<KeyRelease>"):
            entry.bind(event, self.save_message)
        look.words(extras, kind="small", fg=ui.MUTED,
                   text="It goes in with the picture. {time} and {date} fill in when it's sent.").pack(anchor="w")
        paste_head = tk.Frame(extras, bg=ui.FIELD)
        paste_head.pack(fill="x", pady=(px(6), px(2)))
        look.words(paste_head, text="EACH PASTE", kind="label", fg=ui.MUTED).pack(side="left")
        adv_link = look.words(paste_head, text="Advanced...", kind="small", fg=ui.BLUE, cursor="hand2")
        adv_link.pack(side="right")
        self._bind_underline(adv_link)
        adv_link.bind("<Button-1>", lambda _e: self.open_advanced())
        row = tk.Frame(extras, bg=ui.FIELD)
        row.pack(anchor="w")
        for kind in core.PASTE_KINDS:
            look.radio(row, core.KIND_NAMES[kind], self.kind_var, kind, self.save_kind).pack(
                side="left", padx=(0, px(14)))
        self.also_label = look.words(extras, textvariable=self.also_text, kind="small", fg=ui.BLUE,
                                     wrap=wrap - px(60) - px(40), cursor="hand2")
        self.also_label.bind("<Button-1>", lambda _e: self.open_advanced())
        self.also_label.pack(anchor="w", pady=(px(3), 0))

        self._file_controls(f).grid(row=4, column=1, columnspan=2, sticky="we", pady=(px(8), 0))
        look.words(f, text="3", kind="step").grid(row=5, column=0, sticky="nw", padx=(0, px(14)), pady=(px(10), 0))
        actions = tk.Frame(f, bg=ui.FACE)
        actions.grid(row=5, column=1, columnspan=2, sticky="we", pady=(px(12), 0))
        for column, (action, kind) in enumerate((("paste", "go"), ("save", "outline"))):
            actions.grid_columnconfigure(column, weight=1, uniform="actions")
            ui.Button(actions, look, text=core.ACTION_NAMES[action], kind=kind, tall=True, keys=self._keys(action),
                      command=lambda a=action: self.run(a, from_panel=True)).grid(
                row=0, column=column, sticky="we", padx=(px(8) if column else 0, 0))
        look.rule(f).grid(row=6, column=0, columnspan=3, sticky="we", pady=px(8))

        more = tk.Frame(f, bg=ui.FACE)  # the rest of what it does, each with its shortcut
        more.grid(row=7, column=1, columnspan=2, sticky="we")
        names = core.ACTION_NAMES  # the same names the Shortcuts tab and the README give them
        buttons = {}
        for column, (text, action) in enumerate(((names["again"], "again"), (names["text"], "text"),
                                                 (self.watch_button, "watch"), (self.answer_button, "answer"))):
            more.grid_columnconfigure(column, weight=1, uniform="more")
            name = {"text": text} if isinstance(text, str) else {"textvariable": text}
            btn = ui.Button(more, look, keys=self._keys(action), stack=True,
                            command=lambda a=action: self.run(a, from_panel=True), **name)
            btn.grid(row=0, column=column, sticky="we", padx=(px(8) if column else 0, 0))
            buttons[action] = btn
        self.watch_btn, self.answer_btn = buttons["watch"], buttons["answer"]
        self.watch_label = tk.Frame(f, bg=ui.FACE)
        self.watch_label.grid(row=8, column=1, columnspan=2, sticky="w", pady=(px(8), 0))
        self.watch_lamp = tk.Frame(self.watch_label, bg=ui.RULE, width=px(8), height=px(8))
        self.watch_lamp.pack(side="left", padx=(px(2), px(8)))
        look.words(self.watch_label, textvariable=self.watch_text, wrap=wrap - px(60)).pack(side="left")
        ans_row = tk.Frame(f, bg=ui.FACE)
        ans_row.grid(row=9, column=1, columnspan=2, sticky="we", pady=(px(8), 0))
        look.words(ans_row, textvariable=self.answer_summary_var, kind="small", fg=ui.MUTED,
                   wrap=wrap - px(210)).pack(side="left", anchor="w")
        ui.Button(ans_row, look, text="Answer it options...", small=True,
                  command=self.open_answer_options).pack(side="right")

    def _file_controls(self, parent):
        px, look = self.px, self.look
        box, files = look.box(parent)
        folder = tk.Frame(files, bg=ui.FIELD)
        folder.pack(fill="x")
        look.words(folder, text="SAVE TO", kind="label", fg=ui.MUTED).pack(side="left")
        path = ttk.Entry(folder, textvariable=self.save_folder_var, font=look.text, state="readonly", width=16)
        path.pack(side="left", fill="x", expand=True, padx=px(8))
        ui.Button(folder, look, text="Choose folder...", small=True, command=self.choose_folder).pack(side="left")
        ui.Button(folder, look, text="Open folder", small=True, command=self.open_save_folder).pack(
            side="left", padx=(px(6), 0))
        choices = tk.Frame(files, bg=ui.FIELD)
        choices.pack(fill="x", pady=(px(5), 0))
        look.words(choices, text="FORMAT", kind="label", fg=ui.MUTED).pack(side="left")
        for fmt in ("PNG", "JPEG"):
            look.radio(choices, fmt, self.save_format_var, fmt, self.save_file_options).pack(
                side="left", padx=(px(10), 0))
        look.words(choices, text="ON CHANGE", kind="label", fg=ui.MUTED).pack(side="left", padx=(px(28), 0))
        for text, value in (("Paste", False), ("Save to folder", True)):
            look.radio(choices, text, self.watch_files_var, value, self.save_file_options).pack(
                side="left", padx=(px(10), 0))
        return box

    def _tab_shortcuts(self, f, wrap):
        px, look = self.px, self.look
        f.grid_columnconfigure(0, weight=1)
        box, rows = look.box(f, "THESE WORK FROM ANY APP")
        box.grid(row=0, column=0, sticky="we")
        rows.grid_columnconfigure(0, weight=1)
        rows.grid_columnconfigure(1, minsize=px(190))  # the keys: one width down the column, wider when one is long
        hotkeys = self.settings()["hotkeys"]
        for index, action in enumerate(core.ACTIVE_HOTKEYS):
            row = index * 2
            if index:
                look.rule(rows).grid(row=row - 1, column=0, columnspan=3, sticky="we")
            look.words(rows, text=core.ACTION_NAMES[action], kind="value").grid(
                row=row, column=0, sticky="w", pady=px(7))
            shown = self.shortcut_texts.setdefault(action, tk.StringVar(master=self.root))
            shown.set(core.display_hotkey_or_off(hotkeys.get(action)))
            keys = tk.Label(rows, textvariable=shown, font=look.button, bg=ui.FIELD, fg=ui.INK, bd=0, padx=px(10),
                            pady=px(4), anchor="w", cursor="hand2", highlightthickness=max(1, px(1)),
                            highlightbackground=ui.EDGE, highlightcolor=ui.EDGE)
            keys.grid(row=row, column=1, sticky="we", padx=(px(12), px(10)))
            keys.bind("<Button-1>", lambda _event, a=action: self.change_shortcut(a))  # it looks like a field: act like one
            ui.Button(rows, look, text="Change", command=lambda a=action: self.change_shortcut(a)).grid(
                row=row, column=2, sticky="e")
        look.words(f, kind="small", fg=ui.MUTED, wrap=wrap, text=core.shortcuts_note()).grid(
            row=1, column=0, sticky="w", pady=(px(12), 0))

    def _tab_history(self, f, wrap):
        px, look = self.px, self.look
        self._refresh_history_count()
        f.grid_columnconfigure(0, weight=1)
        box, inside = look.box(f, "CLIP HISTORY")
        box.grid(row=0, column=0, sticky="we")
        inside.grid_columnconfigure(0, weight=1)
        look.words(inside, textvariable=self.history_count, kind="value", wrap=look.box_wrap(wrap)).grid(
            row=0, column=0, sticky="w", pady=(0, px(4)))
        look.words(inside, wrap=look.box_wrap(wrap),
                   text="Each copy, paste and watched change is kept here. Click a recent clip to copy it, "
                        "or open clip history to copy text, preview, or paste again.").grid(row=1, column=0, sticky="w")
        self.recent = tk.Frame(inside, bg=ui.FIELD, height=1)
        self.recent.grid(row=2, column=0, sticky="w", pady=(px(12), 0))
        ui.Button(inside, look, text="Open clip history", command=lambda: self.run("history")).grid(
            row=3, column=0, sticky="w", pady=(px(12), 0))
        look.words(f, kind="small", fg=ui.MUTED, wrap=wrap,
                   text="Turn it off or change how many are kept under Settings.").grid(
            row=1, column=0, sticky="w", pady=(px(12), 0))

    def _tab_settings(self, f, wrap):
        px, look = self.px, self.look
        f.grid_columnconfigure(0, weight=1)

        def section(row, title, icon):
            """A box with its heading, and the frame its rows go in."""
            box, inside = look.box(f, title, icon)
            box.grid(row=row, column=0, sticky="we", pady=(px(6) if row else 0, 0))  # the tallest tab: at 200% it must fit 1440
            return inside

        watch_rows = (("Look at it every", "interval", core.WATCH_MIN_INTERVAL_S, 3600, 1, "seconds"),
                      ("Wait at least", "cooldown", core.WATCH_MIN_COOLDOWN_S, 86400, 5, "seconds between saves or sends"),
                      ("Capture when", "percent", 0.1, 100, 0.5, "percent of it changes"),
                      ("Stop after", "max_sends", 1, 100000, 10, "saves or sends"))
        keep_words = "Keep the newest"
        measure = tkfont.Font(root=self.root, font=look.text).measure
        before_width = max(measure(text) for text in (keep_words, *(row[0] for row in watch_rows)))

        def number(inside, row, before, variable, low, high, by, after, save):
            inside.grid_columnconfigure(0, minsize=before_width)  # the boxes in one column, across sections
            look.words(inside, text=before).grid(row=row, column=0, sticky="w", pady=px(3))
            spin = look.spin(inside, variable, low, high, by, save)
            spin.grid(row=row, column=1, sticky="w", padx=px(10), pady=px(3))
            self._save_on_leave(spin, save)
            look.words(inside, text=after).grid(row=row, column=2, sticky="w")

        self._show_watch_numbers(self.settings()["watch"])
        watch = section(0, "WATCHING FOR CHANGES", "watch")
        for row, (before, key, low, high, by, after) in enumerate(watch_rows):
            number(watch, row, before, self.watch_vars[key], low, high, by, after, self.save_watch)

        on, keep = core.history_options(self.settings())
        self.history_on_var.set(on)
        self.history_keep_var.set(str(keep))
        history = section(1, "CLIP HISTORY", "clips")
        look.check(history, "Keep a history of clips", self.history_on_var, self.save_history_options).grid(
            row=0, column=0, columnspan=3, sticky="w")
        number(history, 1, keep_words, self.history_keep_var, 1, 1000, 10, "clips", self.save_history_options)

        self.updates_var.set(bool(self.settings()["updates"].get("check")))
        self.autostart_var.set(plat.autostart_enabled(self.names["autostart"]))
        this = section(2, "THIS APP", "app")
        look.check(this, "Start when I sign in", self.autostart_var, self.toggle_autostart).pack(anchor="w")
        look.check(this, "Check for new versions", self.updates_var, self.save_update_options).pack(
            anchor="w", pady=(px(4), 0))
        look.words(this, kind="small", fg=ui.MUTED, wrap=look.box_wrap(wrap),
                   text="Once a day it asks GitHub whether a newer version is out. Nothing is downloaded "
                        "until you click Update: then it gets the new version from its GitHub release, checks "
                        "it (on a Mac, Apple's signature too), installs it and starts it.").pack(anchor="w")
        buttons = tk.Frame(this, bg=ui.FIELD)
        buttons.pack(fill="x", pady=(px(6), 0))
        ui.Button(buttons, look, text="Check for updates", kind="go", command=self.check_now).pack(side="left")
        ui.Button(buttons, look, text="Show first steps", command=self.show_guide).pack(side="right")
        look.words(this, textvariable=self.check_text, wrap=look.box_wrap(wrap)).pack(anchor="w", pady=(px(4), 0))
        advanced = section(3, "ADVANCED", "advanced")
        look.words(advanced, kind="small", fg=ui.MUTED, wrap=look.box_wrap(wrap),
                   text="For pastes into apps that need something different: the key that sends, keys to press "
                        "before or after, pasting the words instead of the picture, and more.").pack(anchor="w")
        ui.Button(advanced, look, text="Advanced paste settings", kind="outline", command=self.open_advanced).pack(
            anchor="w", pady=(px(6), 0))
        self.about_text = f"{APP_NAME} {__version__}. Free and open source: github.com/{REPO}"
        look.rule(f).grid(row=4, column=0, sticky="we", pady=(px(8), px(6)))
        look.words(f, text=self.about_text, kind="small", fg=ui.MUTED, wrap=wrap).grid(row=5, column=0, sticky="w")
