"""The app layer: the panel, the overlays, the flash, show-what's-picked, and the paste with
its guards. It reaches the OS only through plat, and keeps its pure logic in core."""
import logging
import queue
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
from tkinter import messagebox, ttk
from types import SimpleNamespace

import certifi
from PIL import Image, ImageTk

from . import APP_NAME, REPO, __version__, core, plat

log = logging.getLogger("snipper")

HINT_AREA = "Drag a box over what you want to copy.  Esc or right-click cancels."
HINT_SPOT = "Click the box you want it pasted into.  Esc or right-click cancels."
WENT_WRONG = f"Something went wrong. The details are in {core.LOG_FILE}."
FLOATING_SPOT = "That's a window floating over the others; pick a spot in an ordinary window."
TARGET_COVERS = "Paused: the window it pastes into is covering the area. Move it off the area to keep watching."
LATEST_URL = f"https://api.github.com/repos/{REPO}/releases/latest"  # the self-test points this at a stub
MESSAGE_WAIT_MS = 400  # time a target app gets to read the clipboard after a paste keystroke
WATCH_SETTLE_MS = 600  # after a watch send, the wait before the area is looked at again
CLICK_SETTLE_MS = 200  # after the click on the paste spot, before Ctrl+V
WITHDRAW_SETTLE_MS = 150  # after hiding a window, before copying or clicking what it covered
FLASH_SETTLE_MS = 80  # after taking a flash down, the same
IDLE_BEFORE_SEND_S = 3.0  # a watch send waits until no one has touched the keyboard or mouse this long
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
        self.reshow = False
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
        self.trace = {}  # what the paste sent and when, for the self-test
        self.test_hook = None  # the self-test's hand in the paste, called before each keystroke
        self.shown = None
        self.testing = testing  # in the self-test, the picker only takes the test's own events
        self.status = tk.StringVar(master=root, value="")
        self.keys_text = tk.StringVar(master=root, value="")
        self.area_text = tk.StringVar(master=root)
        self.spot_text = tk.StringVar(master=root)
        self.enter_var = tk.BooleanVar(master=root)
        self.delay_var = tk.StringVar(master=root)
        self.hint_text = tk.StringVar(master=root)
        self.message_var = tk.StringVar(master=root)
        self.history_dir = self.folder / core.HISTORY_DIR
        self.history_win = self.history_inner = None
        self.history_images, self.history_cells = [], 0
        self.history_count = tk.StringVar(master=root)
        self.history_on_var = tk.BooleanVar(master=root)
        self.history_keep_var = tk.StringVar(master=root)
        self.confirm = self._ask  # the self-test answers these itself
        self.open_folder = plat.open_folder
        self.open_url = webbrowser.open
        self.update = None  # (version, page) when a newer version is out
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
        self.watch_button = tk.StringVar(master=root, value="Watch the area")
        self.watch_text = tk.StringVar(master=root, value="")
        self.watch_vars = {key: tk.StringVar(master=root) for key in ("interval", "cooldown", "percent", "max_sends")}
        self.shortcut_texts = {}
        self.taken = {}  # action -> combo another app held when we tried to claim it
        self.capture = None  # the Change shortcut window, while it's open
        self.capture_note = None
        self.notebook = None
        self.tab_names = []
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
        is saved (so good settings are never replaced by defaults) and the status line says so."""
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

    def saved_spot(self):
        """(paste spot, its window). A spot with a window is followed before it's checked against
        the monitors (at the paste); one without must be on a monitor as it is."""
        settings = self.settings()
        target = settings["target"]
        spot = core.saved_point(settings["spot"]) if target else core.valid_spot(settings["spot"], plat.monitors())
        return spot, target

    def options(self):
        """(press Enter after pasting, seconds to wait before that Enter)."""
        return core.paste_options(self.settings())

    # -- hotkeys and the tray --

    def start_background(self):
        """Claim the hotkeys and put up the tray icon, on their own thread."""
        hotkeys = self.settings()["hotkeys"]
        bindings, bad = core.hotkey_bindings(hotkeys)
        tray = {"menu": self.tray_rows(), "tooltip": self.names["tooltip"],
                "class_name": self.names["tray_class"], "icon": self.icon}
        self.hotkeys = plat.start_hotkeys(bindings, self.events.put, tray)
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
        if self.hotkeys is not None:
            self.hotkeys.stop()

    def tray_rows(self):
        return core.tray_menu(self.settings()["hotkeys"], watching=self.watching,
                              update=self.update[0] if self.update else None)

    # -- new versions --

    def check_updates(self, force=False):
        """Ask GitHub whether a newer version is out, at most once a day (now, with force); the
        answer comes back through the event queue. Never downloads or runs anything. True when it
        asked."""
        updates = self.settings()["updates"]
        if not updates.get("check"):
            return False
        if not force and not core.update_due(updates.get("last"), time.time()):
            return False
        self.save(updates=dict(updates, last=time.time()))
        threading.Thread(target=self._fetch_latest, args=(LATEST_URL,), name="snipper-updates", daemon=True).start()
        return True

    def _fetch_latest(self, url):
        request = urllib.request.Request(url, headers={"User-Agent": f"jacked-magic-snipper/{__version__}",
                                                       "Accept": "application/vnd.github+json"})
        try:
            with urllib.request.urlopen(request, timeout=5, context=tls_context()) as answer:
                found = core.parse_latest(answer.read(500_000).decode("utf-8", "replace"))
        except Exception as error:  # no network, a proxy, GitHub down: say nothing but in the log
            log.info(f"update check failed: {error!r}")
            return
        self.events.put(("latest", found))

    def _latest(self, found):
        newer = found if found and core.is_newer(found[0], __version__) else None
        self.update = newer
        updates = self.settings()["updates"]
        self.save(updates=dict(updates, latest=newer[0] if newer else None))
        self._show_update()

    def restore_update(self):
        """Show a newer version found on an earlier day, without asking again."""
        latest = self.settings()["updates"].get("latest")
        if latest and core.is_newer(latest, __version__) and core.version_key(latest):
            self.update = (str(latest), f"{core.RELEASES_PAGE}/latest")
            self._show_update()

    def _show_update(self):
        self.update_text.set(f"Version {self.update[0]} is out" if self.update else "")
        if self.tray is not None:
            self.tray.set_menu(self.tray_rows())
        self._refresh_panel()

    def get_update(self):
        """Open the release page in the browser. Nothing is downloaded or run here."""
        if self.update:
            self.open_url(self.update[1])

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

    def _remember(self, image, text=None):
        """Keep a copy in the clip history, when that's on."""
        on, keep = core.history_options(self.settings())
        if not on:
            return
        try:
            core.save_history(self.history_dir, image, text, keep=keep)
        except OSError:
            log.error(traceback.format_exc())
            return
        if self.history_win is not None and self.history_win.winfo_exists():
            self._fill_history()
        self._refresh_history_count()

    def _ask(self, question):
        return messagebox.askyesno(APP_NAME, question, parent=self.history_win or self.panel or self.root)

    def _refresh_history_count(self):
        count = len(core.list_history(self.history_dir))
        on, keep = core.history_options(self.settings())
        if not on:
            self.history_count.set(f"The history is off, so copies aren't kept. {count} older clips are here.")
        else:
            self.history_count.set(f"{count} clip{'' if count == 1 else 's'} kept (the newest {keep}).")

    def show_history(self):
        """The clip history window: a grid of pictures with Copy, Paste to spot and Delete."""
        if self.history_win is not None and self.history_win.winfo_exists():
            self._fill_history()
            self.history_win.deiconify()
            self.history_win.lift()
            self.history_win.focus_force()
            return
        px = self.px
        win = tk.Toplevel(self.root)
        win.title("Clip history")
        win.geometry(f"{px(800)}x{px(600)}")
        bar = ttk.Frame(win, padding=(px(10), px(8)))
        bar.pack(fill="x")
        ttk.Button(bar, text="Open folder", command=lambda: self.open_folder(self.history_dir)).pack(side="left")
        ttk.Button(bar, text="Clear all", command=self.history_clear).pack(side="left", padx=px(8))
        ttk.Label(bar, textvariable=self.history_count).pack(side="left", padx=px(8))
        canvas = tk.Canvas(win, highlightthickness=0)
        scroll = ttk.Scrollbar(win, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        inner = ttk.Frame(canvas, padding=px(6))
        canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        win.bind("<MouseWheel>", lambda e: canvas.yview_scroll(int(-e.delta / plat.ui["wheel_step"]), "units"))
        self.history_win, self.history_inner = win, inner
        self._fill_history()
        win.focus_force()

    def _fill_history(self):
        px = self.px
        for child in self.history_inner.winfo_children():
            child.destroy()
        self.history_images = []
        stems = core.list_history(self.history_dir)
        self._refresh_history_count()
        if not stems:
            on, _keep = core.history_options(self.settings())
            ttk.Label(self.history_inner, padding=px(12),
                      text="Every copy shows up here." if on else "The history is off. Turn it on under Settings.").grid()
        for index, stem in enumerate(stems):
            cell = ttk.Frame(self.history_inner, padding=px(6))
            cell.grid(row=index // 3, column=index % 3, sticky="n")
            try:
                with Image.open(self.history_dir / f"{stem}.png") as picture:
                    picture.load()
                    thumb = picture.copy()  # let go of the file, so Delete can remove it
            except OSError:
                continue
            thumb.thumbnail((px(230), px(150)))
            photo = ImageTk.PhotoImage(thumb)
            self.history_images.append(photo)
            ttk.Label(cell, image=photo, relief="solid").pack()
            ttk.Label(cell, text=core.history_label(stem)).pack(pady=(px(2), px(2)))
            buttons = ttk.Frame(cell)
            buttons.pack()
            ttk.Button(buttons, text="Copy", command=lambda s=stem: self.history_copy(s)).pack(side="left")
            ttk.Button(buttons, text="Paste to spot", command=lambda s=stem: self.history_paste(s)).pack(
                side="left", padx=px(4))
            ttk.Button(buttons, text="Delete", command=lambda s=stem: self.history_delete(s)).pack(side="left")
        self.history_cells = len(self.history_images)

    def _history_image(self, stem):
        with Image.open(self.history_dir / f"{stem}.png") as picture:
            picture.load()
            return picture.copy()

    def _clip_or_gone(self, stem):
        """The clip's picture, or None (and the status says so, and the window catches up) when
        it was deleted or is no longer kept."""
        try:
            return self._history_image(stem)
        except OSError:
            self.status.set(f"The clip from {core.history_label(stem)} is gone: it was deleted or is no longer kept.")
            if self.history_win is not None and self.history_win.winfo_exists():
                self._fill_history()
            return None

    def history_copy(self, stem):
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

    def history_paste(self, stem):
        if self.busy or self.picking:
            return
        image = self._clip_or_gone(stem)
        if image is not None:
            self.paste(image=image, remember=False)

    def history_delete(self, stem):
        core.delete_history(self.history_dir, stem)
        self._fill_history()

    def history_clear(self):
        count = len(core.list_history(self.history_dir))
        if count and self.confirm(f"Delete all {count} clips from the history? This can't be undone."):
            core.clear_history(self.history_dir)
            self.status.set("Cleared the clip history.")
        if self.history_win is not None and self.history_win.winfo_exists():
            self._fill_history()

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
            if self.history_win is not None and self.history_win.winfo_exists():
                self._fill_history()
        self._refresh_history_count()

    # -- watching the area --
    #
    # A watch is a session made when it starts: the area, the paste spot's window as it is then
    # (id, app, class, title with unread counts taken out, and the rect the spot was picked in),
    # the message, Enter and its wait, and the numbers, all fixed then and never read from the
    # settings again. Each look at the area:
    #   - waits while something else is going on (a paste, a pick, the Change window);
    #   - stops when the window it pastes into closed or changed title (a rename right after its own
    #     send, with no one at the keyboard, is the chat naming itself, and is taken on);
    #   - is skipped (nothing sent, the starting point kept) while the screen is locked, the screen
    #     can't be copied, or the window it pastes into or one of this app's own covers the area;
    #   - sends a change once it has held for one more look, the wait between sends is over, and no
    #     one has touched the keyboard or mouse for IDLE_BEFORE_SEND_S; until then it keeps checking.
    # A send pastes only into that same window, then puts the windows back: the one that showed the
    # area on top again if the paste's window now covers it, and the keyboard to the window that had
    # it. The area is looked at afresh once it settles. Stopping cancels every timer the watch set
    # and ends a send under way; it stops by itself after max_sends.

    def toggle_watch(self):
        if self.watching:
            self.stop_watch("Stopped watching.")
        else:
            self.start_watch()

    def start_watch(self):
        """Start watching, or say in plain words why it can't: no area, no paste spot, or the paste
        spot's window isn't open. Windows that overlap are fine: what's on top of the area is
        checked at each look."""
        box = self.saved_box()
        spot, target = self.saved_spot()
        if box is None:
            self.show_panel("Can't watch: pick an area first.")
            return
        if spot is None or not target:
            self.show_panel("Can't watch: pick a paste spot first.")
            return
        if not plat.permissions()["screen"]:
            self.show_panel(f"Can't watch the area: {core.permission_off('screen')}")
            return
        window = plat.find_window(target, exclude=self.own_windows())
        if window is None:
            self.show_panel(f"Can't watch: {core.window_words(target)} it pastes into isn't open. "
                            "Open it, or pick the paste spot again.")
            return
        settings = self.settings()
        interval, cooldown, threshold, max_sends = core.watch_numbers(settings["watch"])
        enter, delay = core.paste_options(settings)
        self.watch_number += 1
        snapshot = dict(core.target_record(window), title=core.normalize_title(window.get("title")),
                        rect=target.get("rect"))  # the rect the spot was picked in, to follow from
        session = SimpleNamespace(
            number=self.watch_number, box=box, spot=spot, target=snapshot,
            message=str(settings.get("message") or ""), enter=enter, delay=delay, interval=interval,
            cooldown=cooldown, threshold=threshold, max_sends=max_sends, detector=core.ChangeDetector(threshold),
            sent=0, last=None, last_at=None, sent_at=None, adopt_until=None, failures=0, errors=0,
            paused=None, rebase=False, timers=set(), cancelled=False, job=None, send_note=None)
        self.session, self.watching, self.watch_sent = session, True, 0
        wait = FLASH_SETTLE_MS if self._clear_flash() else 0
        if self.panel is not None and self.panel.state() == "normal" and self._covers(box):
            self.panel.withdraw()  # it would cover the area
            wait = WITHDRAW_SETTLE_MS
        if self.tray is not None:
            self.tray.set_state(icon=plat.make_icon(self.folder, watching=True),
                                tooltip=f"{self.names['title']}: watching, 0 sent")
            self.tray.set_menu(self.tray_rows())
        self._watch_show(session)
        self._watch_later(session, wait, self._watch_look)

    def stop_watch(self, why):
        """Stop the watch: every timer it set is cancelled, and a send under way ends now (the
        mouse and the clipboard picture go back as after any paste)."""
        session, self.session, self.watching = self.session, None, False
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
        self.watch_button.set("Watch the area")
        self.watch_text.set(why)
        self.status.set(why)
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
                self.stop_watch(f"Stopped watching. {WENT_WRONG}")
        holder.append(self.root.after(int(ms), fire))
        session.timers.add(holder[0])

    def _watch_show(self, session):
        said = core.watch_status(session.sent, session.last_at)
        if session.send_note:  # the last send didn't do all it was meant to: say what it did
            said = f"{said}. {session.send_note}"
        self.watch_button.set("Stop watching")
        self.watch_text.set(said)
        self.status.set(said)
        if self.tray is not None:
            self.tray.set_state(tooltip=f"{self.names['title']}: watching, {session.sent} sent")
        self._refresh_panel()

    def _watch_pause(self, session, why):
        if session.paused != why:
            session.paused = why
            self.watch_text.set(why)
            self.status.set(why)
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
                self.stop_watch(f"Stopped watching. {WENT_WRONG}")
                again = False
        finally:
            if again and self._watch_current(session):
                self._watch_later(session, session.interval * 1000, self._watch_look)

    def _watch_look_once(self, session):
        """True to look again later; False when the watch stopped or a send took over."""
        if self.busy or self.picking or self.capture is not None:
            return True
        window = self._watch_target(session)
        if window is None:
            return False
        if plat.screen_locked():
            self._watch_pause(session, "Paused: the screen is locked.")
            return True
        cover = self._watch_cover(session, window)
        if cover:
            self._watch_pause(session, cover)
            return True
        if self._clear_flash():  # a flash over the area would be copied; look again once it's gone
            return True
        try:
            image = plat.grab(session.box)
        except core.PermissionNeeded as reason:
            self.stop_watch(f"Stopped watching: {reason}")
            return False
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
        if plat.modifiers_down() or plat.buttons_down() or not core.person_idle(
                self.idle(), time.monotonic(), IDLE_BEFORE_SEND_S, plat.last_injected()):
            self._watch_pause(session, "Waiting to send: someone is using the keyboard or mouse.")
            return True
        self._watch_resume(session)
        self.paste(image=image, session=session, on_done=lambda pasted: self._watch_sent(session, pasted))
        return False

    def _watch_target(self, session):
        """The window the watch pastes into, strictly: the same window, app, class and title as
        when it started. When it's gone or renamed this stops the watch, says why and returns None;
        a rename the watch's own send caused is taken on instead."""
        window = plat.find_window(session.target, exclude=self.own_windows(), strict=True)
        if window is not None:
            return window
        live = plat.window_info(session.target["id"])
        if live is None or not core.same_window_kind(live, session.target):
            self.stop_watch(f"Stopped watching: {core.window_words(session.target)} it pastes into closed.")
            return None
        title = core.normalize_title(live.get("title"))
        now = time.monotonic()
        if (session.adopt_until is not None and now <= session.adopt_until
                and not core.person_touched(self.idle(), now, session.sent_at, plat.last_injected())):
            log.info(f"watch: the window it pastes into renamed itself after a send, to {title!r}")
            session.target = dict(session.target, title=title)
            session.adopt_until = None
            return live
        self.stop_watch(f"Stopped watching: {core.window_words(session.target)} it pastes into changed to '{title}'.")
        return None

    def _watch_cover(self, session, window):
        """Why the area can't be watched just now, or None: the window it pastes into, or one of this
        app's own, is over a corner or the middle of it."""
        mine = self.own_windows()
        for point in core.box_points(session.box):
            under = plat.window_at(*point)
            if under is None:
                continue
            if under["id"] == window["id"]:
                return TARGET_COVERS
            if under["id"] in mine:
                return "Paused: this app's window is covering the area."
        return None

    def _watch_sent(self, session, pasted):
        """A send is over (on_done of its paste)."""
        if not self._watch_current(session):
            return
        if pasted:
            session.sent += 1
            self.watch_sent = session.sent
            session.last, session.last_at, session.failures = self.clock(), datetime.now(), 0
            session.sent_at = time.monotonic()
            session.adopt_until = session.sent_at + ADOPT_TITLE_S + session.interval
            self._watch_show(session)
            if session.sent >= session.max_sends:
                n = session.sent
                self.stop_watch(f"Stopped watching after {n} send{'' if n == 1 else 's'}. Start it again to keep going.")
                return
            self._watch_later(session, WATCH_SETTLE_MS, self._watch_rebase)
            return
        session.failures += 1
        if session.failures >= 3:
            self.stop_watch(f"Stopped watching after 3 tries: {self.status.get()}")
            return
        self._watch_later(session, session.interval * 1000, self._watch_look)

    def _watch_rebase(self, session):
        """After a send settles, what the area shows now is the new starting point, so a paste that
        lands in the watched area isn't taken for the next change. When the area can't be seen
        cleanly just now, the next clean look does it instead."""
        try:
            session.rebase = True
            window = plat.find_window(session.target, exclude=self.own_windows(), strict=True)
            if window is None or plat.screen_locked() or self._watch_cover(session, window) or self._clear_flash():
                return
            try:
                thumb = core.thumbnail(plat.grab(session.box))
            except core.PermissionNeeded as reason:
                self.stop_watch(f"Stopped watching: {reason}")
                return
            except OSError:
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
        if self.capture is not None:
            self.capture.lift()
            return
        px = self.px
        win = tk.Toplevel(self.panel or self.root)
        win.title("Change shortcut")
        win.resizable(False, False)
        win.attributes("-topmost", True)
        frame = ttk.Frame(win, padding=(px(18), px(14)))
        frame.grid()
        current = self.settings()["hotkeys"].get(action)
        ttk.Label(frame, text=f'Press the new shortcut for "{core.ACTION_NAMES[action]}".').grid(sticky="w")
        ttk.Label(frame, foreground="#666", wraplength=px(400),
                  text=f"Hold {core.modifier_words()} and press a letter, a number or an F key. "
                       "Esc keeps the old one.").grid(sticky="w", pady=(px(4), px(8)))
        self.capture_note = tk.StringVar(master=self.root, value=f"Now: {core.display_hotkey_or_off(current)}")
        ttk.Label(frame, textvariable=self.capture_note, foreground="#1a5fb4", wraplength=px(400)).grid(sticky="w")
        held = set()

        def close():
            self.capture = None
            win.destroy()

        def press(event):
            keysym = plat.event_keysym(event)
            mod = core.modifier_for_keysym(keysym)
            if mod:
                held.add(mod)
            elif keysym == "Escape":
                close()
                self.status.set(f'"{core.ACTION_NAMES[action]}" keeps {core.display_hotkey_or_off(current)}.')
            else:
                combo, problem = core.capture_combo(keysym, held)
                if problem:
                    self.capture_note.set(problem)
                else:
                    close()
                    self.set_shortcut(action, combo)
            return "break"  # keep Alt and F10 away from Tk's menu keys

        def release(event):
            held.discard(core.modifier_for_keysym(plat.event_keysym(event)))
            return "break"

        win.bind("<KeyPress>", press)
        win.bind("<KeyRelease>", release)
        win.protocol("WM_DELETE_WINDOW", close)
        self.capture = win
        win.update_idletasks()
        if self.panel is not None and self.panel.state() == "normal":
            win.geometry(f"+{self.panel.winfo_rootx() + px(40)}+{self.panel.winfo_rooty() + px(60)}")
        win.focus_force()

    def set_shortcut(self, action, combo):
        """Move action to combo: checked against this app's other shortcuts, registered with the
        OS, then saved. Says how it went in the status line; True when it changed."""
        hotkeys = self.settings()["hotkeys"]
        old = hotkeys.get(action)
        kept = f"Kept {core.display_hotkey_or_off(old)}."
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

    def _hotkeys_changed(self):
        """Show the current shortcuts everywhere they're listed: the tab, the hint, the tray menu."""
        hotkeys = self.settings()["hotkeys"]
        for action, shown in self.shortcut_texts.items():
            shown.set(core.display_hotkey_or_off(hotkeys.get(action)))
        self.hint_text.set(core.shortcuts_hint(hotkeys))
        if self.tray is not None:
            self.tray.set_menu(self.tray_rows())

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

    def run(self, action):
        if isinstance(action, tuple):  # news from a helper thread, never dropped for being busy
            if action[0] == "latest":
                self._latest(action[1])
            return
        if action == "quit":
            self.root.quit()
            return
        if action == "get_update":
            self.get_update()
            return
        if action == "watch" and self.capture is None:  # stopping must work even mid-send
            try:
                self.toggle_watch()
            except Exception:
                log.error(traceback.format_exc())
                self.stop_watch(WENT_WRONG)
            return
        if self.picking or self.busy or self.capture is not None:  # the Change window is taking keys
            return
        try:
            {"pick": self.pick_area, "spot": self.pick_spot, "again": self.copy_again,
             "paste": self.paste, "panel": self.show_panel, "show": self.show_picks,
             "text": self.copy_text, "history": self.show_history}[action]()
        except Exception:
            log.error(traceback.format_exc())
            if self.job is not None and not self.job.ended:
                self._paste_end(self.job, WENT_WRONG)
            else:
                self._done(WENT_WRONG)

    def _done(self, status):
        self.picking = self.busy = False
        self.status.set(status)
        rehide, self.rehide = self.rehide, []
        for win in rehide:
            if win.winfo_exists():
                win.deiconify()
        self._refresh_panel()
        if self.reshow:
            self.reshow = False
            self.show_panel()

    def _hide_panel_then(self, step, rects=None):
        """Get this app's own windows (the window, the clip history) and any flash still showing out
        of the way of what we copy or click; they come back when the action is done (_done)."""
        self.reshow = False
        self.rehide = []
        wait = FLASH_SETTLE_MS if self._clear_flash() else 0  # a message card left on the area would be copied too
        if self.panel is not None and self.panel.state() == "normal" and (
                rects is None or any(self._covers(rect) for rect in rects)):
            self.panel.withdraw()
            self.reshow = True
            wait = WITHDRAW_SETTLE_MS
        history = self.history_win
        if history is not None and history.winfo_exists() and history.state() == "normal" and (
                rects is None or any(self._covers(rect, history) for rect in rects)):
            history.withdraw()
            self.rehide.append(history)
            wait = WITHDRAW_SETTLE_MS
        if wait:
            self.root.after(wait, step)
        else:
            step()

    def _clear_flash(self, handle=None):
        """Take down the flash on screen (only if it is still handle, when given); True if there was one."""
        if self.flashing is None or (handle is not None and handle != self.flashing):
            return False
        plat.unflash(self.flashing)
        self.flashing = None
        return True

    def _covers(self, rect, win=None):
        """True when this app's window (the main one, or win) and its frame overlap rect."""
        p = win or self.panel
        left, top = p.winfo_rootx() - 10, p.winfo_rooty() - 40
        return core.rects_overlap(rect, (left, top, left + p.winfo_width() + 20, top + p.winfo_height() + 50))

    # -- picking --

    def _stop_watch_for(self, what):
        """Picking a new area or paste spot while watching stops the watch; the words to add to the
        pick's status line say so."""
        if not self.watching:
            return ""
        self.stop_watch(f"Stopped watching: you're picking a new {what}.")
        return f" Watching stopped; start it again to use the new {what}."

    def pick_area(self):
        note = self._stop_watch_for("area")

        def chosen(box, crop):
            clip = None
            if box:
                clip = crop(box)
                if clip is not None:
                    plat.image_to_clipboard(clip)
                self.save(box=list(box))
                if clip is not None:
                    self._remember(clip)
            if not box:
                self._done(f"Cancelled.{note}")
            elif clip is None:  # the screen couldn't be frozen, so there is nothing to copy yet
                self._done(f"Area picked, but not copied: {core.permission_off('screen')}{note}")
            else:
                self._done(f"Area picked and copied.{note}")
        self.picking = True
        self._hide_panel_then(lambda: self.overlay("box", HINT_AREA, chosen))

    def pick_spot(self):
        note = self._stop_watch_for("paste spot")

        def chosen(point, crop):
            if not point:
                self._done(f"Cancelled.{note}")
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
            target = self.remember_spot(point, window)
        except Exception:
            log.error(traceback.format_exc())
            self._done(WENT_WRONG)
            return
        self._done(f"Paste spot saved: {core.describe(target)}.{note}")

    def remember_spot(self, point, window=None):
        """Save point as the paste spot, with the window under it (window, when the caller already
        looked); returns that window's record."""
        window = window if window is not None else plat.window_at(*point)
        target = core.target_record(window) if window else None
        self.save(spot={"x": point[0], "y": point[1]}, target=target)
        return target

    def overlay(self, mode, hint, chosen):
        """Freeze the screen; mode 'box' takes a dragged box, 'point' a click. One window covers
        each of plat.overlay_screens() (all monitors at once on Windows, each display on a Mac).
        chosen(result, crop) gets the box or point (None when cancelled); crop(box) is that box cut
        from the frozen screen, or None when the screen couldn't be frozen."""
        self.picking = True
        frozen = plat.permissions()["screen"]
        self.front = plat.remember_front()
        hint_x, hint_y = plat.primary_size()[0] // 2, plat.ui["hint_y"]
        start, state, info, tops = {}, {"done": False}, {}, []
        self.overlay_tops = tops

        def crop(box):
            canvas = start.get("canvas")
            if canvas is None or info[canvas][1] is None:
                return None
            (left, top_, _width, _height, scale), shot = info[canvas]
            return shot.crop(tuple(round((v - o) * scale) for v, o in zip(box, (left, top_, left, top_))))

        def finish(result):
            if state["done"]:
                return
            state["done"] = True
            for top in tops:
                top.destroy()
            self.overlay_tops = []
            self.canvas = None
            if not self.reshow:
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

        def press_(event, canvas, rect, origin):
            if theirs(event):
                return
            start.clear()
            start.update(x=event.x, y=event.y, canvas=canvas, rect=rect, origin=origin)
            if mode == "box":
                canvas.coords(rect, event.x, event.y, event.x, event.y)

        def drag(event, canvas):
            if start.get("canvas") is canvas and mode == "box" and not theirs(event):
                canvas.coords(start["rect"], start["x"], start["y"], *inside(event, canvas, edge=1))

        def release(event, canvas):
            if start.get("canvas") is not canvas or theirs(event):
                return
            ox, oy = start["origin"]
            if mode == "point":
                x, y = inside(event, canvas)
                finish((x + ox, y + oy))
                return
            finish(core.drag_box((start["x"], start["y"]), inside(event, canvas, edge=1), (ox, oy)))

        main = None
        for screen in plat.overlay_screens():
            left, top_y, width, height, _scale = screen
            shot = plat.grab((left, top_y, left + width, top_y + height)) if frozen else None
            top = tk.Toplevel(self.root)
            plat.overlay_window(top, "pick")
            top.geometry(f"{width}x{height}+{left}+{top_y}")
            canvas = tk.Canvas(top, width=width, height=height, highlightthickness=0, cursor="crosshair",
                               bg="black")
            canvas.pack()
            info[canvas] = (screen, shot)
            if shot is not None:  # on a Retina display the picture has more pixels than the window has points
                seen = shot if shot.size == (width, height) else shot.resize((width, height), Image.Resampling.BILINEAR)
                canvas.photo = ImageTk.PhotoImage(seen)
                canvas.create_image(0, 0, image=canvas.photo, anchor="nw")
            else:
                top.attributes("-alpha", 0.35)
            hx, hy = hint_x - left, hint_y - top_y
            if 0 <= hx < width and 0 <= hy < height:
                label = canvas.create_text(hx, hy, fill="white", font=(plat.ui["font"], plat.ui["hint_size"]),
                                           text=hint)
                x0, y0, x1, y1 = canvas.bbox(label)
                canvas.tag_lower(canvas.create_rectangle(x0 - 12, y0 - 6, x1 + 12, y1 + 6,
                                                         fill="#222", outline=""), label)
            rect = canvas.create_rectangle(0, 0, 0, 0, outline="#ff2d55", width=2)
            canvas.bind("<ButtonPress-1>", lambda e, c=canvas, r=rect, o=(left, top_y): press_(e, c, r, o))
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

    def copy_again(self):
        box = self.saved_box()
        if box is None:
            self.pick_area()
            return
        self.busy = True

        def copy():
            try:
                image = plat.grab(box)
            except core.PermissionNeeded as reason:
                self._done(f"Didn't copy: {reason}")
                return
            plat.image_to_clipboard(image)
            self.flash(box)
            self._remember(image)
            self._done("Copied.")
        self._hide_panel_then(copy, rects=[box])

    def copy_text(self):
        """Read the words in the area and put them on the clipboard as plain text."""
        box = self.saved_box()
        if box is None:
            self.show_panel("Pick an area first.")
            return
        self.busy = True

        def read():
            try:
                image = plat.grab(box)
            except core.PermissionNeeded as reason:
                self._done(f"Couldn't copy the text: {reason}")
                return
            try:
                text = plat.ocr(image)
            except core.OcrUnavailable as reason:
                self.flash(box, "Couldn't read the text")
                self._done(f"Couldn't copy the text: {reason}")
                return
            said = core.copied_text_message(text)
            if text.strip():
                plat.text_to_clipboard(text)
            self.flash(box, said)
            self._remember(image, text)
            self._done(f"{said}.")
        self._hide_panel_then(read, rects=[box])

    def paste(self, image=None, on_done=None, remember=True, session=None):
        """Copy the area (or send the given picture), click the paste spot, paste, and press Enter
        when that's on. on_done(pasted) runs at the end, whichever way it ends. remember=False keeps
        it out of the clip history (a clip pasted from the history is already there). session is the
        watch a send is for: it pastes only into that watch's own window (strict), skips Enter when
        someone used the keyboard or mouse since it started, and gives the keyboard back after.

        The order: the picture is copied and put on the clipboard (and in the history) first; then
        the window is found and brought to the front; then the window under the spot is checked and
        the click goes in at once, checked again right before it. Before each keystroke the window
        must still have the keyboard, no key may be held and the clipboard must still be this
        paste's; anything else stops it there and the status says what happened, never more."""
        if session is not None:
            box, spot, target = session.box, session.spot, session.target
            (enter, delay), template = (session.enter, session.delay), session.message
        else:
            box = self.saved_box()
            spot, target = self.saved_spot()
            (enter, delay), template = self.options(), str(self.settings().get("message") or "")
        if (image is None and box is None) or spot is None or not target:
            self.show_panel("Pick an area and a paste spot first.")
            if on_done:
                on_done(False)
            return
        self.busy = True
        self.trace = {}
        job = SimpleNamespace(box=box, image=image, spot=spot, target=target, session=session,
                              strict=session is not None, enter=enter, delay=delay,
                              message=core.fill_message(template, datetime.now()), on_done=on_done,
                              remember=remember, deadline=time.time() + 3, started=time.monotonic(),
                              window=None, where=core.describe(target), point=None, back=None, mouse_back=False,
                              activated=False, pasted=False, text_put=False, seq=None, front_before=None,
                              area_top=None, timers=[], ended=False, cancelled=False, complete=False)
        self.job = job
        if session is not None:
            session.job = job
        rects = [(spot[0], spot[1], spot[0] + 1, spot[1] + 1)] + ([box] if image is None else [])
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
                job.image = plat.grab(job.box)
            except core.PermissionNeeded as reason:
                self._paste_end(job, f"Didn't paste: {reason}", alert=True)
                return
            except OSError:
                log.error(traceback.format_exc())
                self._paste_end(job, "Didn't paste: the screen couldn't be copied just now.", alert=True)
                return
        try:
            plat.image_to_clipboard(job.image)
            job.seq = plat.clipboard_seq()
        except OSError:
            log.error(traceback.format_exc())
            self._paste_end(job, "Didn't paste: the clipboard was busy. Try again.", alert=True)
            return
        if job.remember:
            self._remember(job.image)
        if not self._paste_window(job):
            return
        job.back = plat.cursor()
        self.trace.update(back=job.back, click=job.point)
        if not plat.click(*job.point, expect=job.window["id"]):
            under = plat.window_at(*job.point)
            if under is None or under["id"] != job.window["id"]:
                self._paste_end(job, f"Didn't paste: {core.describe(under)} covered the paste spot in "
                                     f"{job.where} just before the click.", alert=True)
            else:
                self._paste_end(job, plat.ui["click_refused"], alert=True)
            return
        self._paste_later(job, CLICK_SETTLE_MS, lambda j: self._paste_step(j, "image"))

    def _paste_window(self, job):
        """Find the paste spot's window wherever it went (strictly, for a watch send), bring it to
        the front, follow the spot to where it is in it now, and check that the spot is on a monitor
        and that the window is what's under it; or end the paste and say why."""
        mine = self.own_windows()
        window = plat.find_window(job.target, exclude=mine, strict=job.strict)
        if window is None:
            self._paste_end(job, core.not_open_message(job.target), alert=True)
            return False
        job.front_before = plat.foreground_window()
        if job.session is not None:
            job.area_top = self._area_top(job.box, exclude={window["id"], *mine})
        if not plat.activate(window):
            self._paste_end(job, f"Didn't paste: {core.describe(window)} wouldn't come to the front.", alert=True)
            return False
        job.activated = True
        window = plat.window_info(window["id"]) or window  # its size once restored
        point = core.follow_spot(job.spot, job.target.get("rect"), window.get("rect"))
        if not core.on_monitors(point, plat.monitors()):
            self._paste_end(job, f"Didn't paste: the paste spot in {core.describe(window)} is off the screen. "
                                 "Move the window back, or pick the spot again.", alert=True)
            return False
        under = plat.window_at(*point)
        if under is None or under["id"] != window["id"]:
            self._paste_end(job, f"Didn't paste: {core.describe(under)} covers the paste spot in "
                                 f"{core.describe(window)}.", alert=True)
            return False
        job.window, job.where, job.point = window, core.describe(window), point
        return True

    def own_windows(self):
        """Ids of this app's own windows, which a paste never goes to."""
        mine = [self.panel, self.capture, self.history_win, *self.overlay_tops, *self.shown_tops]
        return {plat.tk_window_id(w) for w in mine if w is not None and w.winfo_exists()}

    def current_spot(self):
        """The paste spot as it is now, following its window when that window can be found."""
        spot, target = self.saved_spot()
        if spot and target:
            window = plat.find_window(target, exclude=self.own_windows())
            if window is not None:
                return core.follow_spot(spot, target.get("rect"), window.get("rect")), window
        return spot, target

    def _keystroke_ok(self, job, step):
        """Right before a keystroke of the paste: True when it may go; otherwise the paste ends here
        and the status says what was done and why it stopped."""
        if self.test_hook is not None:
            self.test_hook(step)
        with_message = " with the message" if job.message else ""
        before = {"image": "Didn't paste: ",
                  "message": f"Pasted the picture into {job.where}, but skipped the message and Enter: ",
                  "enter": f"Pasted into {job.where}{with_message}, but skipped Enter: "}[step]
        why = None
        if job.cancelled:
            why = "the watch was stopped."
        elif plat.foreground_window() != job.window["id"]:
            self._paste_end(job, {
                "image": "The paste spot's window wasn't in front, so nothing was pasted.",
                "message": f"Pasted the picture into {job.where}, but its window lost the front, "
                           "so the message and Enter were skipped.",
                "enter": f"Pasted into {job.where}{with_message}, but skipped Enter: another window took over.",
            }[step], alert=step == "image")
            return False
        elif plat.modifiers_down():
            why = "a key was held down."
        elif plat.clipboard_seq() != job.seq:
            why = "something else changed the clipboard."
        elif step == "enter" and job.session is not None and core.person_touched(
                self.idle(), time.monotonic(), job.started, plat.last_injected()):
            why = "someone used the keyboard or mouse after the send started."
        if why is None:
            return True
        self._paste_end(job, before + why, alert=step == "image")
        return False

    def _paste_step(self, job, step):
        """One keystroke of the paste: the picture, then the message, then Enter, each only when
        _keystroke_ok says so."""
        if not self._keystroke_ok(job, step):
            return
        if step == "message":
            job.text_put = True  # the picture goes back on the clipboard however this ends
            try:
                plat.text_to_clipboard(job.message)
                job.seq = plat.clipboard_seq()
            except OSError:
                log.error(traceback.format_exc())
                self._paste_end(job, f"Pasted the picture into {job.where}, but the clipboard was busy, "
                                     "so the message and Enter were skipped.")
                return
        pressed = plat.press_enter(job.window) if step == "enter" else plat.press_paste(job.window)
        if not pressed:
            refused = f"{plat.ui['os_name']} refused the key press."
            self._paste_end(job, {
                "image": f"Didn't paste: {refused}",
                "message": f"Pasted the picture into {job.where}, but skipped the message and Enter: {refused}",
                "enter": f"Pasted into {job.where}, but skipped Enter: {refused}",
            }[step], alert=step == "image")
            return
        self.trace[{"image": "paste"}.get(step, step)] = time.time()
        if step == "image":
            job.pasted = True
            self._mouse_back(job)
        if step == "image" and job.message:
            self._paste_later(job, MESSAGE_WAIT_MS, lambda j: self._paste_step(j, "message"))
        elif step != "enter" and job.enter:
            self._paste_later(job, job.delay * 1000, lambda j: self._paste_step(j, "enter"))
        else:
            with_message = " with the message" if job.message else ""
            with_enter = " and pressed Enter" if step == "enter" else ""
            job.complete = True
            self._paste_end(job, f"Pasted into {job.where}{with_message}{with_enter}.")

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
                plat.image_to_clipboard(job.image)
            if alert:
                plat.beep()
                self.reshow = True
        except Exception:
            log.error(traceback.format_exc())
        finally:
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
            if job.session is not None and job.activated:
                self._give_back(job)
            elif reshown and job.pasted and plat.ui["hand_back"]:
                plat.activate(job.window, timeout=0.5)  # showing the window again took the front from the paste's
        except Exception:
            log.error(traceback.format_exc())
        if job.on_done:
            try:
                job.on_done(job.pasted)
            except Exception:
                log.error(traceback.format_exc())

    def _area_top(self, box, exclude=()):
        """The id of the window showing most of the watched area (its corners and middle), not
        counting the ids in exclude; None when none shows."""
        seen = [(plat.window_at(*point) or {}).get("id") for point in core.box_points(box)]
        counts = Counter(wid for wid in seen if wid is not None and wid not in exclude)
        return counts.most_common(1)[0][0] if counts else None

    def _give_back(self, job):
        """After a watch send, put the windows back as they were. The send brought the paste's
        window to the front; when that leaves it over the watched area, the window that showed the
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
        """Outline the copy area and ring the paste spot, so the user can see what's picked."""
        box = self.saved_box()
        spot, target = self.current_spot()
        if box is None and spot is None:
            self.show_panel("Nothing picked yet.")
            return
        self.busy = True
        rects = [box] if box else []
        if spot:
            rects.append(core.ring(spot, 40))
        self._hide_panel_then(lambda: self._draw_picks(box, spot, target, seconds), rects=rects)

    def _draw_picks(self, box, spot, target, seconds):
        red, blue = "#e01b4c", "#1a5fb4"
        self.front = plat.remember_front()
        tops = []
        for screen in plat.overlay_screens():
            vx, vy, vw, vh, _scale = screen
            top = tk.Toplevel(self.root)
            key = plat.overlay_window(top, "show")  # this color is see-through and click-through
            top.geometry(f"{vw}x{vh}+{vx}+{vy}")
            canvas = tk.Canvas(top, width=vw, height=vh, bg=key, highlightthickness=0)
            canvas.pack()

            def tag(x, y, text, color, anchor, canvas=canvas):
                label = canvas.create_text(x, y, text=text, fill="white", anchor=anchor,
                                           font=(plat.ui["font"], plat.ui["tag_size"], "bold"))
                x0, y0, x1, y1 = canvas.bbox(label)
                canvas.tag_lower(canvas.create_rectangle(x0 - 8, y0 - 4, x1 + 8, y1 + 4, fill=color, outline=""),
                                 label)

            if box:
                left, top_, right, bottom = box[0] - vx, box[1] - vy, box[2] - vx, box[3] - vy
                canvas.create_rectangle(left - 3, top_ - 3, right + 3, bottom + 3, outline=red, width=4)
                above = top_ > 40
                tag(left - 3, top_ - 10 if above else bottom + 10, "Copies from here", red, "sw" if above else "nw")
            if spot:
                x, y = spot[0] - vx, spot[1] - vy
                canvas.create_oval(x - 20, y - 20, x + 20, y + 20, outline=blue, width=4)
                canvas.create_line(x - 32, y, x - 8, y, fill=blue, width=3)
                canvas.create_line(x + 8, y, x + 32, y, fill=blue, width=3)
                canvas.create_line(x, y - 32, x, y - 8, fill=blue, width=3)
                canvas.create_line(x, y + 8, x, y + 32, fill=blue, width=3)
                right_side = x + 460 < vw
                tag(x + 28 if right_side else x - 28, y - 28, f"Pastes here: {core.describe(target)}", blue,
                    "sw" if right_side else "se")
            plat.overlay_shown(top, screen, "show")
            tops.append((top, canvas))
        first = tops[0][0]
        self.shown, self.shown_tops = first, [top for top, _canvas in tops]

        def close(_event=None):
            if self.shown is first:
                self.shown, self.shown_tops = None, []
                for top, _canvas in tops:
                    top.destroy()
                if not self.reshow:
                    plat.return_front(self.front)
                self._done("Red box: copies from there. Blue ring: pastes there.")

        for top, canvas in tops:
            canvas.bind("<Button-1>", close)
            top.bind("<Escape>", close)
        self.root.after(int(seconds * 1000), close)

    def flash(self, box, text=None):
        """A quick white flash over the copied area, or a short message on it, that never takes focus."""
        self._clear_flash()
        handle = plat.flash(box, text)
        self.last_flash, self.last_flash_text, self.flashing = handle, text, handle
        if handle:
            self.root.after(180 if text is None else 1600, lambda: self._clear_flash(handle))

    # -- the window --

    def show_panel(self, status=None):
        if status is not None:
            self.status.set(status)
        if self.panel is None:
            self._build_panel()
        self._refresh_panel()
        self.panel.deiconify()
        self.panel.lift()
        self.panel.focus_force()

    def _refresh_panel(self):
        if self.panel is None:
            return
        box = self.saved_box()
        spot, target = self.saved_spot()
        enter, delay = self.options()
        self.area_text.set(core.area_text(box))
        self.spot_text.set(core.spot_text(spot, target))
        self.enter_var.set(enter)
        self.delay_var.set(f"{delay:g}")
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

    def save_options(self, *_):
        delay = core.clamp_delay(self.delay_var.get(), fallback=self.options()[1])
        self.save(enter=bool(self.enter_var.get()), delay=delay)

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

    def _build_panel(self):
        p = tk.Toplevel(self.root)
        p.withdraw()
        p.title(APP_NAME)
        p.resizable(False, False)
        p.protocol("WM_DELETE_WINDOW", p.withdraw)
        px = self.px
        wrap = px(540)
        outer = ttk.Frame(p, padding=(px(12), px(10)))
        outer.grid(sticky="nsew")
        self.notebook = ttk.Notebook(outer)
        self.notebook.grid(row=0, column=0, sticky="nsew")
        self.tab_names = []
        for name, build in (("Snip", self._tab_snip), ("Shortcuts", self._tab_shortcuts),
                            ("History", self._tab_history), ("Settings", self._tab_settings)):
            tab = ttk.Frame(self.notebook, padding=(px(14), px(12)))
            build(tab, wrap)
            self.notebook.add(tab, text=name)
            self.tab_names.append(name)
        self.update_row = ttk.Frame(outer)
        self.update_row.grid(row=1, column=0, sticky="w", pady=(px(8), 0))
        ttk.Label(self.update_row, textvariable=self.update_text, foreground="#1f7a3f").pack(side="left")
        ttk.Button(self.update_row, text="Get it", command=self.get_update).pack(side="left", padx=px(10))
        ttk.Label(outer, textvariable=self.status, foreground="#1a5fb4", wraplength=wrap).grid(
            row=2, column=0, sticky="w", pady=(px(8), 0))
        self.keys_label = ttk.Label(outer, textvariable=self.keys_text, foreground="#b3681c", wraplength=wrap)
        self.keys_label.grid(row=3, column=0, sticky="w", pady=(px(4), 0))
        self.permission_rows = {}
        if plat.ui["permission_lines"]:  # macOS: a line and a button for each permission that's off
            for row, what in enumerate(("screen", "access"), start=4):
                frame = ttk.Frame(outer)
                frame.grid(row=row, column=0, sticky="we", pady=(px(6), 0))
                text = self.permission_texts.setdefault(what, tk.StringVar(master=self.root))
                ttk.Label(frame, textvariable=text, foreground="#b42318", wraplength=px(380)).pack(side="left")
                ttk.Button(frame, text=f"Turn on {core.PERMISSION_NAMES[what]}",
                           command=lambda w=what: self.turn_on(w)).pack(side="right", padx=(px(10), 0))
                self.permission_rows[what] = frame
        self.panel = p
        self._refresh_panel()
        p.update_idletasks()
        width, height = p.winfo_reqwidth(), p.winfo_reqheight()
        screen_w, screen_h = plat.primary_size()
        p.geometry(f"+{max(0, (screen_w - width) // 2)}+{max(0, (screen_h - height) // 3)}")

    def _tab_snip(self, f, wrap):
        px = self.px
        ttk.Button(f, text="1.  Pick area", width=22, command=lambda: self.run("pick")).grid(
            row=0, column=0, sticky="w", pady=px(3))
        ttk.Label(f, textvariable=self.area_text, wraplength=px(330)).grid(
            row=0, column=1, sticky="w", padx=(px(12), 0))
        ttk.Button(f, text="2.  Pick paste spot", width=22, command=lambda: self.run("spot")).grid(
            row=1, column=0, sticky="w", pady=px(3))
        ttk.Label(f, textvariable=self.spot_text, wraplength=px(330)).grid(
            row=1, column=1, sticky="w", padx=(px(12), 0))
        row = ttk.Frame(f)
        row.grid(row=2, column=0, columnspan=2, sticky="w", pady=(px(12), px(2)))
        ttk.Checkbutton(row, text="Press Enter", variable=self.enter_var, command=self.save_options).pack(side="left")
        spin = ttk.Spinbox(row, from_=0, to=60, increment=0.5, width=5, textvariable=self.delay_var,
                           command=self.save_options)
        spin.pack(side="left", padx=px(6))
        self._save_on_leave(spin, self.save_options)
        ttk.Label(row, text="seconds after pasting").pack(side="left")
        ttk.Label(f, text="Message to send with it (optional)").grid(
            row=3, column=0, columnspan=2, sticky="w", pady=(px(10), px(2)))
        self.message_var.set(str(self.settings().get("message") or ""))
        entry = ttk.Entry(f, textvariable=self.message_var)
        entry.grid(row=4, column=0, columnspan=2, sticky="we")
        for event in ("<FocusOut>", "<KeyRelease>"):
            entry.bind(event, self.save_message)
        ttk.Label(f, foreground="#666", wraplength=wrap,
                  text="It goes in after the picture. {time} and {date} fill in when it's sent.").grid(
            row=5, column=0, columnspan=2, sticky="w", pady=(px(2), 0))
        ttk.Button(f, text="Show what's picked", width=22, command=lambda: self.run("show")).grid(
            row=6, column=0, sticky="we", pady=(px(12), px(4)), ipady=px(4))
        ttk.Button(f, text="3.  Copy and paste now", command=lambda: self.run("paste")).grid(
            row=6, column=1, sticky="we", padx=(px(12), 0), pady=(px(12), px(4)), ipady=px(4))
        ttk.Button(f, text="Copy as text", width=22, command=lambda: self.run("text")).grid(
            row=7, column=0, sticky="we", pady=px(4), ipady=px(2))
        ttk.Button(f, textvariable=self.watch_button, command=lambda: self.run("watch")).grid(
            row=7, column=1, sticky="we", padx=(px(12), 0), pady=px(4), ipady=px(2))
        self.watch_label = ttk.Label(f, textvariable=self.watch_text, wraplength=wrap)
        self.watch_label.grid(row=8, column=0, columnspan=2, sticky="w")
        self.hint_text.set(core.shortcuts_hint(self.settings()["hotkeys"]))
        ttk.Label(f, textvariable=self.hint_text, foreground="#666", wraplength=wrap).grid(
            row=9, column=0, columnspan=2, sticky="w", pady=(px(10), 0))

    def _tab_shortcuts(self, f, wrap):
        px = self.px
        hotkeys = self.settings()["hotkeys"]
        for row, action in enumerate(core.ACTIVE_HOTKEYS):
            ttk.Label(f, text=core.ACTION_NAMES[action]).grid(row=row, column=0, sticky="w", pady=px(3))
            shown = self.shortcut_texts.setdefault(action, tk.StringVar(master=self.root))
            shown.set(core.display_hotkey_or_off(hotkeys.get(action)))
            ttk.Label(f, textvariable=shown, width=22).grid(row=row, column=1, sticky="w", padx=(px(16), 0))
            ttk.Button(f, text="Change", command=lambda a=action: self.change_shortcut(a)).grid(
                row=row, column=2, sticky="e", padx=(px(8), 0))
        ttk.Label(f, foreground="#666", wraplength=wrap,
                  text=f"These work from any app. Change one, then press the new keys while holding "
                       f"{core.modifier_words()}. If another app already uses those keys, the old shortcut "
                       "stays.").grid(
            row=len(core.ACTIVE_HOTKEYS), column=0, columnspan=3, sticky="w", pady=(px(12), 0))

    def _tab_history(self, f, wrap):
        px = self.px
        self._refresh_history_count()
        ttk.Label(f, wraplength=wrap,
                  text="Every copy, paste and watch send is kept here, so you can copy or paste it again. "
                       "Copied text is kept with its picture.").grid(row=0, column=0, sticky="w")
        ttk.Label(f, textvariable=self.history_count, wraplength=wrap).grid(row=1, column=0, sticky="w", pady=px(8))
        ttk.Button(f, text="Open clip history", width=22, command=lambda: self.run("history")).grid(
            row=2, column=0, sticky="w", ipady=px(2))
        ttk.Label(f, foreground="#666", wraplength=wrap,
                  text="Turn it off or change how many are kept under Settings.").grid(
            row=3, column=0, sticky="w", pady=(px(10), 0))

    def _tab_settings(self, f, wrap):
        px = self.px
        on, keep = core.history_options(self.settings())
        self.history_on_var.set(on)
        self.history_keep_var.set(str(keep))
        ttk.Label(f, text="Clip history", font=(plat.ui["font"], plat.ui["heading_size"], "bold")).grid(
            row=5, column=0, columnspan=3, sticky="w", pady=(px(12), 0))
        ttk.Checkbutton(f, text="Keep a history of clips", variable=self.history_on_var,
                        command=self.save_history_options).grid(row=6, column=0, columnspan=3, sticky="w")
        ttk.Label(f, text="Keep the newest").grid(row=7, column=0, sticky="w", pady=px(2))
        keep_spin = ttk.Spinbox(f, from_=1, to=1000, increment=10, width=7, textvariable=self.history_keep_var,
                                command=self.save_history_options)
        keep_spin.grid(row=7, column=1, sticky="w", padx=px(6))
        self._save_on_leave(keep_spin, self.save_history_options)
        ttk.Label(f, text="clips").grid(row=7, column=2, sticky="w")
        self.updates_var.set(bool(self.settings()["updates"].get("check")))
        ttk.Label(f, text="This app", font=(plat.ui["font"], plat.ui["heading_size"], "bold")).grid(
            row=8, column=0, columnspan=3, sticky="w", pady=(px(12), 0))
        ttk.Checkbutton(f, text="Check for new versions", variable=self.updates_var,
                        command=self.save_update_options).grid(row=9, column=0, columnspan=3, sticky="w")
        ttk.Label(f, foreground="#666", wraplength=wrap,
                  text="Once a day it asks GitHub whether a newer version is out. It never downloads or "
                       "installs anything; Get it opens the release page in your browser.").grid(
            row=10, column=0, columnspan=3, sticky="w")
        self.autostart_var.set(plat.autostart_enabled(self.names["autostart"]))
        ttk.Checkbutton(f, text="Start when I sign in", variable=self.autostart_var,
                        command=self.toggle_autostart).grid(row=11, column=0, columnspan=3, sticky="w",
                                                            pady=(px(6), 0))
        self._show_watch_numbers(self.settings()["watch"])
        ttk.Label(f, text="Watching the area", font=(plat.ui["font"], plat.ui["heading_size"], "bold")).grid(
            row=0, column=0, columnspan=3, sticky="w")
        for row, (before, key, low, high, step, after) in enumerate((
                ("Look at it every", "interval", core.WATCH_MIN_INTERVAL_S, 3600, 1, "seconds"),
                ("Wait at least", "cooldown", core.WATCH_MIN_COOLDOWN_S, 86400, 5, "seconds between sends"),
                ("Send when", "percent", 0.1, 100, 0.5, "percent of it changes"),
                ("Stop after", "max_sends", 1, 100000, 10, "sends")), start=1):
            ttk.Label(f, text=before).grid(row=row, column=0, sticky="w", pady=px(2))
            spin = ttk.Spinbox(f, from_=low, to=high, increment=step, width=7, textvariable=self.watch_vars[key],
                               command=self.save_watch)
            spin.grid(row=row, column=1, sticky="w", padx=px(6))
            self._save_on_leave(spin, self.save_watch)
            ttk.Label(f, text=after).grid(row=row, column=2, sticky="w")
        self.about_text = f"{APP_NAME} {__version__}. Free and open source: github.com/{REPO}"
        ttk.Label(f, text=self.about_text, foreground="#666", wraplength=wrap).grid(
            row=20, column=0, columnspan=3, sticky="w", pady=(px(14), 0))
