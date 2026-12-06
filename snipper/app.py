"""The app layer: the panel, the overlays, the flash, show-what's-picked, and the paste with
its guards. It reaches the OS only through plat, and keeps its pure logic in core."""
import logging
import queue
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, ttk
from types import SimpleNamespace

from PIL import Image, ImageTk

from . import APP_NAME, REPO, __version__, core, plat

log = logging.getLogger("snipper")

HINT_AREA = "Drag a box over what you want to copy.  Esc or right-click cancels."
HINT_SPOT = "Click the box you want it pasted into.  Esc or right-click cancels."
WENT_WRONG = f"Something went wrong. The details are in {core.LOG_FILE}."
LATEST_URL = f"https://api.github.com/repos/{REPO}/releases/latest"  # the self-test points this at a stub
MESSAGE_WAIT_MS = 400  # time a target app gets to read the clipboard after a paste keystroke
WATCH_SETTLE_MS = 600  # after a watch send, the wait before the area is looked at again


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
        self.detector = None
        self.watch_sent, self.watch_last, self.watch_last_at, self.watch_failures = 0, None, None, 0
        self._watch_after = None
        self.clock = time.monotonic  # the self-test swaps in its own clock to check the wait between sends
        self.watch_button = tk.StringVar(master=root, value="Watch the area")
        self.watch_text = tk.StringVar(master=root, value="")
        self.watch_vars = {key: tk.StringVar(master=root) for key in ("interval", "cooldown", "percent")}
        self.shortcut_texts = {}
        self.taken = {}  # action -> combo another app held when we tried to claim it
        self.capture = None  # the Change shortcut window, while it's open
        self.capture_note = None
        self.notebook = None
        self.tab_names = []
        root.after(50, self._poll)

    # -- what was picked, kept between runs --

    def settings(self):
        return core.load_settings(self.settings_file)

    def save(self, **changes):
        core.update_settings(self.settings_file, **changes)

    def saved_box(self):
        return core.valid_box(self.settings()["box"], plat.virtual_screen())

    def saved_spot(self):
        settings = self.settings()
        return core.valid_spot(settings["spot"], plat.virtual_screen()), settings["target"]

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
            with urllib.request.urlopen(request, timeout=5) as answer:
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
        """Look again every hour; check_updates itself keeps it to once a day."""
        self.check_updates()
        self.root.after(3600 * 1000, self.check_updates_daily)

    def toggle_autostart(self):
        """Start this app when the user signs in, or stop doing so, as the Settings box says."""
        wanted = bool(self.autostart_var.get())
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

    def history_copy(self, stem):
        plat.image_to_clipboard(self._history_image(stem))
        self.status.set(f"Copied the clip from {core.history_label(stem)}.")

    def history_paste(self, stem):
        if self.busy or self.picking:
            return
        self.paste(image=self._history_image(stem), remember=False)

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
        history = dict(self.settings()["history"])
        history["on"] = bool(self.history_on_var.get())
        try:
            history["keep"] = int(float(self.history_keep_var.get()))
        except ValueError:
            pass
        history["on"], history["keep"] = core.history_options({"history": history})
        if history != self.settings()["history"]:
            self.save(history=history)
            core.prune_history(self.history_dir, history["keep"])
            self._refresh_history_count()

    # -- watching the area --

    def toggle_watch(self):
        if self.watching:
            self.stop_watch("Stopped watching.")
            return
        box = self.saved_box()
        spot, target = self.saved_spot()
        if box is None or spot is None or not target:
            self.show_panel("Pick an area and a paste spot first.")
            return
        if not plat.permissions()["screen"]:
            self.show_panel(f"Can't watch the area: {core.permission_off('screen')}")
            return
        interval, _cooldown, threshold = core.watch_numbers(self.settings()["watch"])
        self.watching = True
        self.detector = core.ChangeDetector(threshold)
        self.watch_sent, self.watch_last, self.watch_last_at, self.watch_failures = 0, None, None, 0
        if self.panel is not None and self.panel.state() == "normal" and self._covers(box):
            self.panel.withdraw()  # it would be watched too
        if self.tray is not None:
            self.tray.set_state(icon=plat.make_icon(self.folder, watching=True),
                                tooltip=f"{self.names['title']}: watching, 0 sent")
            self.tray.set_menu(self.tray_rows())
        self._watch_show()
        self._watch_next(0)

    def stop_watch(self, why):
        self.watching = False
        if self._watch_after is not None:
            self.root.after_cancel(self._watch_after)
            self._watch_after = None
        if self.tray is not None:
            self.tray.set_state(icon=self.icon, tooltip=self.names["tooltip"])
            self.tray.set_menu(self.tray_rows())
        self.watch_button.set("Watch the area")
        self.watch_text.set(why)
        self.status.set(why)
        self._refresh_panel()

    def _watch_next(self, seconds):
        if self.watching:
            self._watch_after = self.root.after(int(seconds * 1000), self._watch_poll)

    def _watch_show(self):
        said = core.watch_status(self.watch_sent, self.watch_last_at)
        self.watch_button.set("Stop watching")
        self.watch_text.set(said)
        self.status.set(said)
        if self.tray is not None:
            self.tray.set_state(tooltip=f"{self.names['title']}: watching, {self.watch_sent} sent")
        self._refresh_panel()

    def _watch_poll(self):
        """One look at the area: send the normal paste when a change has held and the wait since the
        last send is over; wait for a later look while keys or buttons are held or something is busy."""
        self._watch_after = None
        if not self.watching:
            return
        interval, cooldown, threshold = core.watch_numbers(self.settings()["watch"])
        self.detector.threshold = threshold
        box = self.saved_box()
        spot, target = self.saved_spot()
        if box is None:
            self.stop_watch("Stopped watching: the area is off the screen.")
            return
        if spot is None or not target:
            self.stop_watch("Stopped watching: there's no paste spot.")
            return
        if plat.find_window(target, exclude=self.own_windows()) is None:
            self.stop_watch(f"Stopped watching: the {core.describe(target)} window it pastes into is gone.")
            return
        covered = self.panel is not None and self.panel.state() == "normal" and self._covers(box)
        if (self.busy or self.picking or self.capture is not None or covered
                or plat.modifiers_down() or plat.buttons_down()):
            self._watch_next(interval)
            return
        self._clear_flash()
        try:
            image = plat.grab(box)
        except core.PermissionNeeded as reason:
            self.stop_watch(f"Stopped watching: {reason}")
            return
        thumb = core.thumbnail(image)
        if self.detector.feed(thumb) and core.cooldown_over(self.watch_last, self.clock(), cooldown):
            self.paste(image=image, on_done=lambda pasted: self._watch_done(pasted, box, interval))
        else:
            self._watch_next(interval)

    def _watch_done(self, pasted, box, interval):
        if not self.watching:
            return
        if pasted:
            self.watch_sent += 1
            self.watch_last, self.watch_last_at, self.watch_failures = self.clock(), datetime.now(), 0
            self._watch_show()
            # start again from what the area shows once the paste settles, so a paste that lands in
            # the watched area doesn't count as the next change
            self.root.after(WATCH_SETTLE_MS, lambda: self._watch_rebase(box, interval))
            return
        self.watch_failures += 1
        if self.watch_failures >= 3:
            self.stop_watch(f"Stopped watching after 3 tries: {self.status.get()}")
        else:
            self._watch_next(interval)

    def _watch_rebase(self, box, interval):
        if not self.watching:
            return
        self._clear_flash()
        try:
            self.detector.sent(core.thumbnail(plat.grab(box)))
        except core.PermissionNeeded as reason:
            self.stop_watch(f"Stopped watching: {reason}")
            return
        self._watch_next(interval)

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
            self.status.set(f"{problem} {kept}")
            self._refresh_panel()
            return False
        self.save(hotkeys=dict(hotkeys, **{action: combo}))
        if self.taken.pop(action, None):
            self.keys_text.set(core.taken_message(list(self.taken.values())))
        self._hotkeys_changed()
        self.status.set(f'"{name}" is now {core.display_hotkey(combo)}.')
        self._refresh_panel()
        return True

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
        try:
            while True:
                self.run(self.events.get_nowait())
        except queue.Empty:
            pass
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
            self._done(WENT_WRONG)

    def _done(self, status):
        self.picking = self.busy = False
        self.status.set(status)
        self._refresh_panel()
        if self.reshow:
            self.reshow = False
            self.show_panel()

    def _hide_panel_then(self, step, rects=None):
        """Get the window, and any flash still showing, out of the way of what we copy or click."""
        self.reshow = False
        wait = 80 if self._clear_flash() else 0  # a message card left on the area would be copied too
        if self.panel is not None and self.panel.state() == "normal" and (
                rects is None or any(self._covers(rect) for rect in rects)):
            self.panel.withdraw()
            self.reshow = True
            wait = 150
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

    def _covers(self, rect):
        p = self.panel
        left, top = p.winfo_rootx() - 10, p.winfo_rooty() - 40
        return core.rects_overlap(rect, (left, top, left + p.winfo_width() + 20, top + p.winfo_height() + 50))

    # -- picking --

    def pick_area(self):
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
                self._done("Cancelled.")
            elif clip is None:  # the screen couldn't be frozen, so there is nothing to copy yet
                self._done(f"Area picked, but not copied: {core.permission_off('screen')}")
            else:
                self._done("Area picked and copied.")
        self.picking = True
        self._hide_panel_then(lambda: self.overlay("box", HINT_AREA, chosen))

    def pick_spot(self):
        def chosen(point, crop):
            if not point:
                self._done("Cancelled.")
                return
            self.root.after(200, lambda: self._save_spot(point))  # let the overlay vanish first
        self.picking = True
        self._hide_panel_then(lambda: self.overlay("point", HINT_SPOT, chosen))

    def _save_spot(self, point):
        target = self.remember_spot(point)
        self._done(f"Paste spot saved: {core.describe(target)}.")

    def remember_spot(self, point):
        """Save point as the paste spot, with the window under it; returns that window."""
        window = plat.window_at(*point)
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

    def paste(self, image=None, on_done=None, remember=True):
        """Copy the area (or send the given picture), click the paste spot, paste, and press Enter
        when that's on. on_done(pasted) runs at the end, whichever way it ends. remember=False
        keeps it out of the clip history (a clip pasted from the history is already there)."""
        box = self.saved_box()
        spot, target = self.saved_spot()
        if (image is None and box is None) or spot is None or not target:
            self.show_panel("Pick an area and a paste spot first.")
            if on_done:
                on_done(False)
            return
        self.busy = True
        self.trace = {}
        enter, delay = self.options()
        message = core.fill_message(str(self.settings().get("message") or ""), datetime.now())
        job = SimpleNamespace(box=box, image=image, spot=spot, target=target, deadline=time.time() + 3,
                              enter=enter, delay=delay, message=message, on_done=on_done, window=None, where="",
                              point=None, back=None, mouse_back=False, pasted=False, text_put=False,
                              remember=remember)
        rects = [(spot[0], spot[1], spot[0] + 1, spot[1] + 1)] + ([box] if image is None else [])
        self._hide_panel_then(lambda: self._paste_when_keys_up(job), rects=rects)

    def _paste_when_keys_up(self, job):
        if plat.modifiers_down() or plat.buttons_down():  # the hotkey's own Ctrl and Alt are probably still held
            if time.time() < job.deadline:
                self.root.after(30, lambda: self._paste_when_keys_up(job))
            else:
                self._paste_end(job, "Didn't paste: a key or mouse button stayed down.")
            return
        if not self._paste_window(job):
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
        plat.image_to_clipboard(job.image)
        if job.remember:
            self._remember(job.image)
        job.back = plat.cursor()
        self.trace.update(back=job.back, click=job.point)
        if not plat.click(*job.point):
            self._paste_end(job, plat.ui["click_refused"], alert=True)
            return
        self.root.after(200, lambda: self._paste_step(job, "image"))

    def _paste_window(self, job):
        """Find the paste spot's window wherever it went, bring it to the front, and work out the
        point to click in it; or refuse and say why."""
        mine = self.own_windows()
        window = plat.find_window(job.target, exclude=mine)
        if window is None:
            self._paste_end(job, f"Didn't paste: no {core.describe(job.target)} window is open. "
                                 "Open it, or pick the spot again.", alert=True)
            return False
        if not plat.activate(window):
            self._paste_end(job, f"Didn't paste: {core.describe(window)} wouldn't come to the front.", alert=True)
            return False
        window = plat.find_window(dict(job.target, id=window["id"]), exclude=mine) or window  # restored size
        point = core.follow_spot(job.spot, job.target.get("rect"), window.get("rect"))
        under = plat.window_at(*point)
        if under is None or under["id"] != window["id"]:
            self._paste_end(job, f"Didn't paste: {core.describe(under)} covers the paste spot in "
                                 f"{core.describe(window)}.", alert=True)
            return False
        job.window, job.where, job.point = window, core.describe(window), point
        self.save(spot={"x": point[0], "y": point[1]}, target=core.target_record(window))  # follow it from here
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

    def _in_front(self, job, step):
        """True when the paste's window still has the keyboard; otherwise end the paste and say so."""
        if self.test_hook is not None:
            self.test_hook(step)
        if plat.foreground_window() == job.window["id"]:
            return True
        self._paste_end(job, {
            "image": "The paste spot's window wasn't in front, so nothing was pasted.",
            "message": f"Pasted the picture into {job.where}, but its window lost the front, "
                       "so the message and Enter were skipped.",
            "enter": f"Pasted into {job.where}, but skipped Enter: another window took over.",
        }[step], alert=step == "image")
        return False

    def _paste_step(self, job, step):
        """One keystroke of the paste: the picture, then the message, then Enter, each only while
        the paste's window is still in front."""
        if not self._in_front(job, step):
            return
        if step == "image":
            plat.press_paste()
            job.pasted = True
            self.trace["paste"] = time.time()
            self._mouse_back(job)
        elif step == "message":
            plat.text_to_clipboard(job.message)
            job.text_put = True
            plat.press_paste()
            self.trace["message"] = time.time()
        elif step == "enter":
            plat.press_enter()
            self.trace["enter"] = time.time()
        if step == "image" and job.message:
            self.root.after(MESSAGE_WAIT_MS, lambda: self._paste_step(job, "message"))
        elif step != "enter" and job.enter:
            self.root.after(int(job.delay * 1000), lambda: self._paste_step(job, "enter"))
        else:
            with_message = " with the message" if job.message else ""
            with_enter = " and pressed Enter" if step == "enter" else ""
            self._paste_end(job, f"Pasted into {job.where}{with_message}{with_enter}.")

    def _mouse_back(self, job):
        if job.back is not None and not job.mouse_back:
            plat.set_cursor(*job.back)
            job.mouse_back = True
            self.trace["restored"] = job.back

    def _paste_end(self, job, status, alert=False):
        """The one way out of a paste: mouse back, picture back on the clipboard, busy cleared."""
        self._mouse_back(job)
        if job.text_put:  # give the target a moment to read the text before the picture goes back
            job.text_put = False
            self.root.after(MESSAGE_WAIT_MS, lambda: (plat.image_to_clipboard(job.image),
                                                      self._paste_end(job, status, alert)))
            return
        if alert:
            plat.beep()
            self.reshow = True
        reshown = self.reshow
        self._done(status)
        if reshown and job.pasted and plat.ui["hand_back"]:
            plat.activate(job.window, timeout=0.5)  # showing the window again took the front from the paste's
        if job.on_done:
            job.on_done(job.pasted)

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
        watch = self.settings()["watch"]
        changed = dict(watch)
        for key, setting, scale in (("interval", "interval", 1), ("cooldown", "cooldown", 1),
                                    ("percent", "threshold", 0.01)):
            try:
                changed[setting] = float(self.watch_vars[key].get()) * scale
            except ValueError:
                pass
        interval, cooldown, threshold = core.watch_numbers(changed)
        changed.update(interval=interval, cooldown=cooldown, threshold=threshold)
        if changed != watch:
            self.save(watch=changed)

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
        for event in ("<FocusOut>", "<KeyRelease>"):
            spin.bind(event, self.save_options)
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
        for event in ("<FocusOut>", "<KeyRelease>"):
            keep_spin.bind(event, self.save_history_options)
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
        interval, cooldown, threshold = core.watch_numbers(self.settings()["watch"])
        self.watch_vars["interval"].set(f"{interval:g}")
        self.watch_vars["cooldown"].set(f"{cooldown:g}")
        self.watch_vars["percent"].set(f"{threshold * 100:g}")
        ttk.Label(f, text="Watching the area", font=(plat.ui["font"], plat.ui["heading_size"], "bold")).grid(
            row=0, column=0, columnspan=3, sticky="w")
        for row, (before, key, low, high, step, after) in enumerate((
                ("Look at it every", "interval", 1, 3600, 1, "seconds"),
                ("Wait at least", "cooldown", 0, 86400, 5, "seconds between sends"),
                ("Send when", "percent", 0.1, 100, 0.5, "percent of it changes")), start=1):
            ttk.Label(f, text=before).grid(row=row, column=0, sticky="w", pady=px(2))
            spin = ttk.Spinbox(f, from_=low, to=high, increment=step, width=7, textvariable=self.watch_vars[key],
                               command=self.save_watch)
            spin.grid(row=row, column=1, sticky="w", padx=px(6))
            for event in ("<FocusOut>", "<KeyRelease>"):
                spin.bind(event, self.save_watch)
            ttk.Label(f, text=after).grid(row=row, column=2, sticky="w")
        self.about_text = f"{APP_NAME} {__version__}. Free and open source: github.com/{REPO}"
        ttk.Label(f, text=self.about_text, foreground="#666", wraplength=wrap).grid(
            row=20, column=0, columnspan=3, sticky="w", pady=(px(14), 0))
