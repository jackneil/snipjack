"""The self-test: drives the real app on this desktop and prints PASS or FAIL for each check.

It runs as its own instance in a temporary data folder, so it never touches the settings,
lock or tray icon of a copy that is already running. Its hotkeys are combos an everyday
copy does not use, and it presses them by posting the hotkey message to the app's hotkey
thread, so a person's keyboard is never needed. The picker ignores real mouse and key
events while the test runs; the paste checks do move the mouse and send Ctrl+V and Enter,
always to the test's own windows.

Sections run in order; --checks picks some of them. A watchdog ends the run if it hangs.

On a Mac, a check that can't pass because macOS hasn't given the app a permission (Screen
Recording, Accessibility) prints NEEDS instead of FAIL, naming it; whether a permission is on
comes from macOS's own answer when the run starts, never from the check failing. The test never
asks macOS for a permission.
"""
import os
import threading
import time
import tkinter as tk
import traceback
from datetime import datetime
from webbrowser import open as webbrowser_open

from . import core, plat

SECTIONS = ("base", "instance", "click", "shortcuts", "follow", "text", "message", "watch", "history", "updates",
            "autostart", "panel")
NEW_COMBO = "ctrl+alt+shift+f3"  # what the shortcuts section moves "pick" to
SCREEN_AT_200 = (2560, 1440)  # a common laptop screen at 200 percent: the window must fit it
SMALL_MAC = (1280, 800)  # the smallest screen macOS 12 runs on, in points
TEST_HOTKEYS = {"pick": "ctrl+alt+shift+f6", "again": "ctrl+alt+shift+f7", "paste": "ctrl+alt+shift+f8",
                "panel": "ctrl+alt+shift+f9", "text": "ctrl+alt+shift+f10", "watch": "ctrl+alt+shift+f11"}
HELD_COMBO = "ctrl+alt+shift+f5"  # a helper holds this one, to prove a taken combo is reported
OLD_MUTEX = "Local\\jack-magic-snipper"  # the personal tool this app grew from
TIME_LIMIT_S = 300


def keep_on_top(win):
    """Keep a test window over other apps' windows on Windows. Not on a Mac: there -topmost makes a
    floating window, and a paste never goes to one (window_at counts only ordinary windows), so the
    test brings its windows forward when it needs them instead (SelfTest.to_front)."""
    if not plat.ui["hand_back"]:
        win.attributes("-topmost", True)


class Target:
    """A test window with a text box that records the clicks, pastes and Enters that reach it."""

    def __init__(self, root, title, geometry):
        self.win = tk.Toplevel(root)
        self.win.title(title)
        keep_on_top(self.win)
        self.win.geometry(geometry)
        self.text = tk.Text(self.win)
        self.text.pack(fill="both", expand=True)
        self.pastes, self.enters, self.clicks = [], [], []
        self.text.bind(plat.ui["paste_key"], self._paste)
        self.text.bind("<Return>", self._enter)
        self.text.bind("<Button-1>", lambda e: self.clicks.append((e.x_root, e.y_root)), add="+")

    def _paste(self, _event):
        words = plat.clipboard_text()
        self.pastes.append((time.time(), words))
        if words:
            self.text.insert("insert", words)
        return "break"

    def _enter(self, _event):
        self.enters.append(time.time())
        return "break"

    def clear(self):
        self.pastes.clear()
        self.enters.clear()
        self.clicks.clear()
        self.text.delete("1.0", "end")

    def spot(self):
        return self.win.winfo_rootx() + 200, self.win.winfo_rooty() + 70

    def rect(self):
        x, y = self.win.winfo_rootx(), self.win.winfo_rooty()
        return x, y, x + self.win.winfo_width(), y + self.win.winfo_height()


class Decoy:
    """A small window that only counts clicks: where a stray click would land."""

    def __init__(self, root, geometry):
        self.win = tk.Toplevel(root)
        self.win.title("Jacked Magic Snipper self-test decoy")
        keep_on_top(self.win)
        self.win.geometry(geometry)
        self.clicks = []
        pad = tk.Frame(self.win, bg="#ffe9a8")
        pad.pack(fill="both", expand=True)
        pad.bind("<Button-1>", lambda e: self.clicks.append((e.x_root, e.y_root)))

    def center(self):
        return (self.win.winfo_rootx() + self.win.winfo_width() // 2,
                self.win.winfo_rooty() + self.win.winfo_height() // 2)


class Source:
    """A window with big text, for the copy area: what OCR reads and what watch sees change."""

    def __init__(self, root, geometry):
        self.win = tk.Toplevel(root)
        self.win.title("Jacked Magic Snipper self-test source")
        keep_on_top(self.win)
        self.win.geometry(geometry)
        self.label = tk.Label(self.win, text="Magic Snipper 123", font=(plat.ui["font"], 30), bg="white", fg="black")
        self.label.pack(fill="both", expand=True)

    def box(self):
        x, y = self.label.winfo_rootx(), self.label.winfo_rooty()
        return x, y, x + self.label.winfo_width(), y + self.label.winfo_height()

    def show(self, text, bg="white"):
        self.label.config(text=text, bg=bg)


class SelfTest:
    def __init__(self, root, app, shot_path=None, only=None):
        self.root, self.app, self.shot_path = root, app, shot_path
        self.only = [s.strip() for s in only.split(",") if s.strip()] if only else None
        self.results = []  # "pass", "needs" or "fail", one for each check
        self.granted = plat.permissions()  # macOS's own answer, asked once, never by asking the user
        self.target = None
        self.source = None
        self.helpers = []  # hotkey threads and windows to take down at the end

    # -- the basics --

    def check(self, name, ok, detail="", needs=()):
        """One line for each check, every run: PASS; NEEDS when it failed and a permission it needs
        is off; FAIL otherwise."""
        off = [core.PERMISSION_NAMES[what] for what in needs if not self.granted.get(what, True)]
        if ok:
            self.results.append("pass")
            print("PASS " + name, flush=True)
        elif off:
            self.results.append("needs")
            print(f"NEEDS {name} ({core.join_words(off)} off)", flush=True)
        else:
            self.results.append("fail")
            print(f"FAIL {name} ({detail})", flush=True)

    def pump(self, seconds, until=lambda: False):
        end = time.time() + seconds
        while time.time() < end and not until():
            self.root.update()
            time.sleep(0.02)

    def shot(self, suffix, rect):
        if self.shot_path and self.granted["screen"]:
            plat.grab(rect).save(self.shot_path.replace(".png", f"{suffix}.png"))

    def right_x(self, width):
        """An x for a test window at the right of the main screen, 1500 where the screen is wide enough."""
        return min(1500, plat.primary_size()[0] - width - 20)

    def pixels(self, rect):
        """The size in pixels of the picture of rect, which is its size in points times the
        display's scale on a Mac (Retina doubles it)."""
        return plat.pixel_size(tuple(rect))

    def window_shot(self, suffix, win):
        left, top = win.winfo_rootx() - 8, win.winfo_rooty() - 32
        self.shot(suffix, (left, top, left + win.winfo_width() + 16, top + win.winfo_height() + 40))

    def ensure_target(self):
        if self.target is None:
            self.target = Target(self.root, "Jacked Magic Snipper self-test target", "760x300+300+500")
            self.pump(0.5)
        return self.target

    def ensure_source(self):
        if self.source is None:
            self.source = Source(self.root, f"460x160+{self.right_x(460)}+150")
            self.helpers.append(self.source.win)
            self.pump(0.5)
        return self.source

    def aim(self, box=None):
        """Point the paste spot at the target's text box (and the copy area at box) without the picker."""
        target = self.ensure_target()
        # the target lives in this same Tk process, so with the window open Tk hands the pasted
        # keys to the window instead of the target in front; a real paste spot is another app
        if self.app.panel is not None and self.app.panel.state() == "normal":
            self.app.panel.withdraw()
        target.win.lift()
        self.to_front(target.win)
        self.pump(0.2)
        self.app.remember_spot(target.spot())
        if box is not None:
            self.app.save(box=list(box))

    def to_front(self, win):
        """On a Mac, bring the app's windows (win on top) in front of other apps' windows. On
        Windows -topmost keeps them there; a Mac ignores -topmost set before a window first shows,
        and an app there gives the front back when its overlay closes."""
        if plat.ui["hand_back"]:
            self.pump(0.1)
            plat.activate({"id": plat.tk_window_id(win), "pid": os.getpid()})
            self.pump(0.2)

    def key(self, win, keysym):
        """Press a key in win, as Tk would deliver it. Tk hands a key to whichever of its windows has
        the focus, and on a Mac the window server can move that focus while the test pumps, so the
        window takes it back first there."""
        if plat.ui["hand_back"]:
            win.focus_force()
        win.event_generate(f"<KeyPress-{keysym}>")

    def wait_idle(self, seconds=5):
        self.pump(seconds, until=lambda: not self.app.busy)

    # -- running it --

    def run(self):
        unknown = [s for s in self.only or [] if s not in SECTIONS]
        if unknown:
            print(f"FAIL unknown sections: {', '.join(unknown)} (known: {', '.join(SECTIONS)})", flush=True)
            return 1
        watchdog = threading.Timer(TIME_LIMIT_S, self._out_of_time)
        watchdog.daemon = True
        watchdog.start()
        app = self.app
        app.testing = True
        app.save(hotkeys=dict(app.settings()["hotkeys"], **TEST_HOTKEYS))
        app.ask_permission = lambda what: None  # the test never asks macOS for anything
        app.start_background()
        saved_text = plat.clipboard_text()
        try:
            if plat.ui["hand_back"]:
                self.front_check()
            for name in SECTIONS:
                if self.only is None or name in self.only:
                    try:
                        getattr(self, f"section_{name}")()
                    except Exception:
                        self.check(f"the {name} section ran to its end", False,
                                   traceback.format_exc().strip().splitlines()[-1])
                        print(traceback.format_exc(), flush=True)
                    finally:
                        app.test_hook = None
        finally:
            self.clean_up(saved_text)
            watchdog.cancel()
        if hasattr(plat, "autostart_enabled") and plat.autostart_enabled(app.names["autostart"]):
            plat.autostart(False, app.names["autostart"])
            self.check("the self-test left no sign-in entry behind", False, app.names["autostart"])
        passed, needs = self.results.count("pass"), self.results.count("needs")
        tail = f", {needs} need a permission that is off" if needs else ""
        print(f"{passed} of {len(self.results)} checks passed{tail}", flush=True)
        return 0 if self.results and passed == len(self.results) else 1

    def front_check(self):
        """macOS lets an app take the front only when nothing holds it (a system alert can), and
        half the checks need the front: say up front whether this run could have it."""
        app = self.app
        app.show_panel()
        self.pump(2, until=lambda: plat.front_app()["pid"] == os.getpid())
        front = plat.front_app()
        self.check("this app can take the front", front["pid"] == os.getpid(), f"in front: {front['name']}")
        if self.granted["access"] and front["pid"] == os.getpid():
            # not a check: a posted F-key press may never reach a Carbon hotkey (a person's does)
            app.panel.withdraw()
            self.pump(0.3)
            posted = plat.press_combo(TEST_HOTKEYS["panel"])
            self.pump(2, until=lambda: app.panel.state() == "normal")
            print(f"NOTE a posted {core.display_hotkey(TEST_HOTKEYS['panel'])} with fn held "
                  f"{'reached' if app.panel.state() == 'normal' else 'did not reach'} its hotkey"
                  f"{'' if posted else ' (the key was not posted)'}", flush=True)
        app.panel.withdraw()
        self.pump(0.3)

    def clean_up(self, saved_text):
        app = self.app
        if app.canvas is not None:
            app.canvas.winfo_toplevel().destroy()
        for helper in reversed(self.helpers):
            try:
                helper.stop() if hasattr(helper, "stop") else helper.destroy()
            except Exception:
                pass
        if self.target is not None:
            self.target.win.destroy()
        app.stop_background()
        if saved_text is not None:
            plat.text_to_clipboard(saved_text)

    def _out_of_time(self):
        print(f"FAIL the self-test ran past its {TIME_LIMIT_S} second limit and was stopped", flush=True)
        try:
            if self.app.names["name"] != "main":
                plat.autostart(False, self.app.names["autostart"])
            if self.app.tray is not None:
                self.app.tray.remove()
        finally:
            os._exit(3)

    # -- sections --

    def section_base(self):
        """The 20 checks the personal tool had, in its order."""
        app, check, pump = self.app, self.check, self.pump
        screen, both = ("screen",), ("screen", "access")
        check("all the hotkeys register", not app.hotkeys.failed, f"{', '.join(app.hotkeys.failed)} taken")
        app.run("pick")
        pump(2, until=lambda: app.canvas is not None)
        pump(0.3)
        vx, vy = app.canvas_origin
        app.canvas.event_generate("<ButtonPress-1>", x=200, y=150, sendevent=True)
        app.canvas.event_generate("<Motion>", x=400, y=300, sendevent=True)
        app.canvas.event_generate("<ButtonRelease-1>", x=520, y=390, sendevent=True)
        pump(0.2)
        expected = (200 + vx, 150 + vy, 520 + vx, 390 + vy)
        size = self.pixels(expected)
        check("dragging a box copies it", plat.clipboard_image_size() == size, plat.clipboard_image_size(),
              needs=screen)
        check("dragging a box remembers it", app.saved_box() == expected, app.saved_box())
        check("the picker closes after the drag", not app.picking)

        plat.clear_clipboard()
        before = plat.foreground_window()
        app.hotkeys.fake("again")
        pump(3, until=lambda: plat.clipboard_image_size() is not None)
        check("the copy hotkey copies the remembered box", plat.clipboard_image_size() == size,
              plat.clipboard_image_size(), needs=screen)
        check("the flash shows", bool(app.last_flash), needs=screen)
        check("the flash leaves focus where it was", bool(app.last_flash) and plat.foreground_window() == before,
              needs=screen)
        pump(0.4)

        target = self.ensure_target()
        self.to_front(target.win)
        cx, cy = target.spot()
        app.run("spot")
        pump(2, until=lambda: app.canvas is not None)
        pump(0.3)
        vx, vy = app.canvas_origin
        app.canvas.event_generate("<ButtonPress-1>", x=cx - vx, y=cy - vy, sendevent=True)
        app.canvas.event_generate("<ButtonRelease-1>", x=cx - vx, y=cy - vy, sendevent=True)
        pump(2, until=lambda: app.saved_spot()[0] is not None)
        spot, saved_target = app.saved_spot()
        check("clicking a spot remembers it", spot == (cx, cy), spot)
        check("...and the window under it", bool(saved_target) and saved_target["cls"] == plat.own_window_class(),
              saved_target)

        app.save(enter=True, delay=0.4)
        back = plat.cursor()
        plat.clear_clipboard()
        app.hotkeys.fake("paste")
        pump(4, until=lambda: target.enters and not app.busy)
        check("the paste hotkey clicks the spot and pastes", target.pastes, target.pastes, needs=both)
        sent = app.trace
        check("...then presses Enter after the wait", target.enters and "enter" in sent and "paste" in sent
              and sent["enter"] - sent["paste"] >= 0.39, (target.enters, sent), needs=both)
        check("...with the area on the clipboard", plat.clipboard_image_size() == size,
              plat.clipboard_image_size(), needs=both)
        check("...and puts the mouse back", sent.get("restored") == back, (sent.get("restored"), back), needs=both)

        tx, ty, tr, tb = target.rect()
        real_box = app.settings()["box"]
        app.save(box=[tx + 30, ty + 130, tx + 250, ty + 270])
        app.run("show")
        pump(1, until=lambda: app.shown is not None)
        pump(0.4)
        check("Show what's picked draws the box and the ring", app.shown is not None)
        if app.shown is not None:
            self.shot("_show", (tx, ty, tr, tb))
        pump(5, until=lambda: app.shown is None and not app.busy)
        check("...and takes it down by itself", app.shown is None and not app.busy)
        app.save(box=real_box)

        target.clear()
        app.save(target=dict(saved_target or {}, cls="SomeOtherApp"))
        app.hotkeys.fake("paste")
        pump(1.5, until=lambda: not app.busy and app.status.get().startswith("Didn't"))
        pump(0.5)
        check("a different window under the spot gets nothing", not target.pastes, target.pastes)
        check("...and the window says why", app.status.get().startswith("Didn't paste"), app.status.get())
        check("the Jacked Magic Snipper window opens", app.panel is not None and app.panel.state() == "normal")
        check("the tray icon shows", app.tray is not None and app.tray.added)
        if app.tray is not None and app.panel is not None:
            app.panel.withdraw()
            pump(0.3)
            app.tray.fake_click()
            pump(2, until=lambda: app.panel.state() == "normal")
            check("clicking the tray icon opens the window", app.panel.state() == "normal")
        app.save(target=saved_target)

    def section_instance(self):
        """A taken combo, its own lock, its own show event."""
        app, check, pump = self.app, self.check, self.pump
        holder = plat.start_hotkeys([("watch", HELD_COMBO)], lambda action: None)
        probe = plat.start_hotkeys([("watch", HELD_COMBO)], lambda action: None)
        self.helpers += [holder, probe]
        app.report_hotkeys(probe.failed)
        said = core.taken_message([HELD_COMBO])
        app.show_panel()
        pump(0.3)
        in_status = app.status.get() == said
        app._done("Cancelled.")  # when the status moves on, the warning keeps its own line
        pump(0.3)
        logged = (app.folder / core.LOG_FILE).read_text(encoding="utf-8")
        check("a shortcut another app holds is reported in plain words, not fatal",
              not holder.failed and probe.failed == [HELD_COMBO] and in_status
              and said in logged and app.keys_label.winfo_ismapped(),
              (holder.failed, probe.failed, in_status, said in logged, app.keys_label.winfo_ismapped()))
        app.report_hotkeys([])
        holder.stop()
        probe.stop()
        check("this copy holds its own instance lock, apart from the everyday copy's",
              not plat.claim_instance(app.names["mutex"])
              and app.names["mutex"] not in (OLD_MUTEX, core.instance_names("main")["mutex"]),
              app.names["mutex"])
        app.panel.withdraw()
        pump(0.3)
        signalled = plat.signal_show(app.names["show_event"])
        pump(2, until=lambda: app.panel.state() == "normal")
        check("a second launch opens the window", signalled and app.panel.state() == "normal",
              (signalled, app.panel.state()))
        self.window_shot("", app.panel)

    def section_click(self):
        """The click lands on the spot even while the real mouse is moved, and a paste whose window
        lost the front sends nothing."""
        app, check, pump = self.app, self.check, self.pump
        names = ("the paste click lands on the spot while the mouse is pulled elsewhere, 3 times out of 3",
                 "...and each of those pastes arrives",
                 "a paste whose window lost the front sends nothing and says so")
        if not (self.granted["screen"] and self.granted["access"]):  # don't drag the mouse around for nothing
            for name in names:
                check(name, False, needs=("screen", "access"))
            return
        target = self.ensure_target()
        tx, ty, _, _ = target.rect()
        self.aim(box=(tx + 30, ty + 130, tx + 250, ty + 270))
        app.save(enter=False)
        decoy = Decoy(self.root, f"300x200+{self.right_x(300)}+500")
        self.helpers.append(decoy.win)
        pump(0.4)
        target.clear()
        target.text.focus_set()
        parked = decoy.center()
        jiggling = threading.Event()
        jiggling.set()
        rounds = []

        def jiggle():
            while jiggling.is_set():
                plat.set_cursor(*parked)
                time.sleep(0.002)
        if not hasattr(plat, "watch_clicks"):
            check("the paste click lands on the spot while the mouse is pulled elsewhere", False,
                  "this platform has no click witness")
            return
        mover = threading.Thread(target=jiggle, daemon=True)
        mover.start()
        try:
            # the OS's own record of each press is the witness: Tk can credit a press to whichever
            # of its widgets the pointer is over when it reads the message
            with plat.watch_clicks() as witness:
                for _ in range(3):
                    witness.presses.clear()
                    app.hotkeys.fake("paste")
                    pump(0.3)
                    self.wait_idle()
                    rounds.append((app.trace.get("click"), list(witness.presses)))
        finally:
            jiggling.clear()
            mover.join(1)
        check(names[0], all(point is not None and got == [point] for point, got in rounds), rounds,
              needs=("listen",))
        check(names[1], len(target.pastes) == 3, (target.pastes, app.status.get()))

        target.clear()

        def steal(step):
            if step == "image":
                decoy.win.focus_force()
                decoy.win.update()
        app.test_hook = steal
        app.hotkeys.fake("paste")
        pump(0.3)
        self.wait_idle()
        app.test_hook = None
        check(names[2], app.status.get() == "The paste spot's window wasn't in front, so nothing was pasted."
              and not target.pastes and app.trace.get("restored") == app.trace.get("back") is not None,
              (app.status.get(), target.pastes, app.trace))
        decoy.win.destroy()

    def section_follow(self):
        """The paste spot follows its window when it moves and grows, minimizes, or closes and opens again."""
        app, check, pump = self.app, self.check, self.pump
        source = self.ensure_source()
        target = self.ensure_target()
        target.win.geometry("760x300+300+500")
        pump(0.4)
        self.aim(box=source.box())
        app.save(enter=False)
        target.text.focus_set()
        target.win.geometry("820x340+700+560")
        pump(0.6)
        target.clear()
        app.hotkeys.fake("paste")
        pump(0.3)
        self.wait_idle()
        both = ("screen", "access")
        check("after its window moves and grows, the paste still lands in its text box",
              target.pastes and app.trace.get("click") == target.spot(),
              (target.pastes, app.trace.get("click"), target.spot(), app.status.get()), needs=both)

        target.clear()
        target.win.iconify()
        pump(0.8)
        app.hotkeys.fake("paste")
        pump(0.3)
        self.wait_idle()
        pump(0.3)
        check("...when it's minimized, it comes back and gets the paste",
              target.win.state() == "normal" and target.pastes, (target.win.state(), target.pastes, app.status.get()),
              needs=both)

        target.win.destroy()
        self.target = target = Target(self.root, "Jacked Magic Snipper self-test target", "700x280+420+620")
        pump(0.6)
        target.text.focus_set()
        app.hotkeys.fake("paste")
        pump(0.3)
        self.wait_idle()
        check("...and when it's closed and opened again, the new one is found by app, class and title",
              target.pastes and app.trace.get("click") == target.spot(),
              (target.pastes, app.trace.get("click"), target.spot(), app.status.get()), needs=both)


    def section_text(self):
        """Copy as text reads the words in the area onto the clipboard."""
        app, check, pump = self.app, self.check, self.pump
        source = self.ensure_source()
        source.show("Magic Snipper 123")
        self.to_front(source.win)
        pump(0.4)
        app.save(box=list(source.box()))
        plat.clear_clipboard()
        app.hotkeys.fake("text")
        pump(0.3)
        self.wait_idle()
        got = plat.clipboard_text() or ""
        screen = ("screen",)
        check("Copy as text puts the words in the area on the clipboard", " ".join(got.split()) == "Magic Snipper 123",
              (got, app.status.get()), needs=screen)
        check("...and says how many characters it copied",
              app.status.get() == "Copied 17 characters." and app.last_flash_text == "Copied 17 characters",
              (app.status.get(), app.last_flash_text), needs=screen)
        source.show("First line\nSecond line 42")
        pump(0.4)
        app.run("text")
        self.wait_idle()
        got = plat.clipboard_text() or ""
        check("...lines come out top to bottom", [" ".join(line.split()) for line in got.splitlines()]
              == ["First line", "Second line 42"], got, needs=screen)
        source.show("")
        pump(0.4)
        app.run("text")
        self.wait_idle()
        check("an area with no words says so and leaves the clipboard alone",
              app.status.get() == "No text found in the area." and plat.clipboard_text() == got,
              (app.status.get(), plat.clipboard_text()), needs=screen)
        source.show("Magic Snipper 123")

    def section_message(self):
        """A message typed in the window goes in after the picture, then Enter, then the picture
        goes back on the clipboard."""
        app, check, pump = self.app, self.check, self.pump
        source = self.ensure_source()
        target = self.ensure_target()
        self.aim(box=source.box())
        app.save(enter=True, delay=0.3)
        app.show_panel()
        app.message_var.set("Sent at {time}")
        app.save_message()
        check("the message typed in the window is kept", app.settings()["message"] == "Sent at {time}",
              app.settings()["message"])
        target.clear()
        target.text.focus_set()
        before = datetime.now()
        app.hotkeys.fake("paste")
        pump(0.3)
        self.wait_idle(6)
        allowed = {core.fill_message("Sent at {time}", moment) for moment in (before, datetime.now())}
        pastes = target.pastes
        both = ("screen", "access")
        check("the message goes in after the picture, with the time filled in",
              len(pastes) == 2 and pastes[0][1] is None and pastes[1][1] in allowed
              and target.text.get("1.0", "end-1c") in allowed, (pastes, target.text.get("1.0", "end-1c")), needs=both)
        check("...then Enter, after the wait",
              len(target.enters) == 1 and len(pastes) == 2 and target.enters[0] - pastes[1][0] >= 0.29,
              (target.enters, pastes), needs=both)
        check("...and the picture is back on the clipboard afterwards",
              plat.clipboard_image_size() == self.pixels(source.box()) and plat.clipboard_text() is None,
              (plat.clipboard_image_size(), plat.clipboard_text()), needs=both)
        app.message_var.set("")
        app.save_message()
        app.save(enter=False)

    def section_watch(self):
        """Watch sends once per change, never during the wait between sends, never for an unchanged
        area, and stops by itself when the window it pastes into is gone."""
        app, check, pump = self.app, self.check, self.pump
        source = self.ensure_source()
        target = self.ensure_target()
        source.show("Watch me", bg="white")
        self.to_front(source.win)
        pump(0.3)
        self.aim(box=source.box())
        app.save(enter=False, message="", watch={"interval": 0.3, "cooldown": 30, "threshold": 0.02})
        now = [1000.0]
        app.clock = lambda: now[0]  # the wait between sends runs on this clock
        target.clear()
        target.text.focus_set()
        try:
            app.hotkeys.fake("watch")
            pump(1, until=lambda: app.watching)
            pump(1.6)
            started = app.watching
            watch_icon, plain_icon = str(plat.make_icon(app.folder, watching=True)), str(app.icon)
            dotted = app.tray is not None and app.tray.icon == watch_icon
            screen, both = ("screen",), ("screen", "access")
            check("watching an unchanged area sends nothing", app.watching and app.watch_sent == 0 and not target.pastes,
                  (app.watching, app.watch_sent, target.pastes, app.status.get()), needs=screen)
            check("...the tray icon gets a red dot and its tooltip says watching",
                  dotted and "watching" in app.tray.tooltip, (app.tray.icon, app.tray.tooltip) if app.tray else None,
                  needs=screen)
            source.show("Changed once", bg="#ffd6d6")
            pump(5 if started else 0.1, until=lambda: app.watch_sent >= 1)
            pump(1.5 if started else 0.1)
            check("a change is sent once, after it holds for one more look",
                  app.watch_sent == 1 and len(target.pastes) == 1, (app.watch_sent, target.pastes, app.status.get()),
                  needs=both)
            check("...and the status line counts it",
                  app.status.get().startswith("Watching: 1 sent, last at "), app.status.get(), needs=both)
            source.show("Changed twice", bg="#d6ffd6")
            pump(1.8 if started else 0.1)
            check("a second change during the wait between sends isn't sent yet",
                  app.watch_sent == 1 and len(target.pastes) == 1, (app.watch_sent, target.pastes), needs=both)
            now[0] += 30
            pump(5 if started else 0.1, until=lambda: app.watch_sent >= 2)
            pump(1.2 if started else 0.1)
            check("...and goes, once, when the wait is over",
                  app.watch_sent == 2 and len(target.pastes) == 2, (app.watch_sent, target.pastes), needs=both)
            saved_target = app.settings()["target"]
            app.save(target=dict(saved_target, cls="SomeOtherApp", id=None))
            pump(2 if started else 0.1, until=lambda: not app.watching)
            check("when the window it pastes into is gone, watching stops and says so",
                  started and not app.watching and app.status.get().startswith("Stopped watching: the ")
                  and app.tray.icon == plain_icon, (app.watching, app.status.get()), needs=screen)
            app.save(target=saved_target)
        finally:
            if app.watching:
                app.stop_watch("Stopped watching.")
            app.clock = time.monotonic
            source.show("Magic Snipper 123", bg="white")

    def section_history(self):
        """Every copy is kept, only the newest N stay, and the history window copies, pastes,
        deletes and (after asking) clears."""
        from PIL import Image
        app, check, pump = self.app, self.check, self.pump
        if not self.granted["screen"]:  # every check here starts from clips it copied off the screen
            for name in ("each copy is kept in the clip history", "with keep at 3, only the newest 3 stay",
                         "with the history off, nothing is written", "copied text is kept beside its picture",
                         "the history window shows each clip", "Copy in the history puts that clip on the clipboard",
                         "Paste to spot sends that clip to the paste spot, without adding it again",
                         "Delete takes one clip out", "Clear all asks first, and only clears on yes"):
                check(name, False, needs=("screen",))
            return
        source = self.ensure_source()
        target = self.ensure_target()
        source.show("Magic Snipper 123")
        self.to_front(source.win)
        pump(0.3)
        self.aim()
        app.save(history={"on": True, "keep": 50})
        core.clear_history(app.history_dir)
        x, y, _, _ = source.box()

        def copy_clip(width):
            app.save(box=[x, y, x + width, y + 80])
            app.run("again")
            self.wait_idle()
            pump(0.05)

        def size_of(stem):
            with Image.open(app.history_dir / f"{stem}.png") as picture:
                return picture.size

        for i in range(3):
            copy_clip(120 + 20 * i)
        check("each copy is kept in the clip history", len(core.list_history(app.history_dir)) == 3,
              core.list_history(app.history_dir))
        app.save(history={"on": True, "keep": 3})
        for i in range(3, 5):
            copy_clip(120 + 20 * i)
        stems = core.list_history(app.history_dir)
        check("with keep at 3, only the newest 3 stay",
              len(stems) == 3 and size_of(stems[0]) == self.pixels((x, y, x + 200, y + 80)),
              (stems, [size_of(s) for s in stems]))
        app.save(history={"on": False, "keep": 3})
        copy_clip(260)
        check("with the history off, nothing is written", core.list_history(app.history_dir) == stems,
              core.list_history(app.history_dir))
        app.save(history={"on": True, "keep": 3})
        app.save(box=list(source.box()))
        app.run("text")
        self.wait_idle()
        newest = core.list_history(app.history_dir)[0]
        words = (app.history_dir / f"{newest}.txt").read_text(encoding="utf-8") if newest else ""
        check("copied text is kept beside its picture", " ".join(words.split()) == "Magic Snipper 123", words)

        app.run("history")
        pump(1, until=lambda: app.history_win is not None)
        pump(0.5)
        stems = core.list_history(app.history_dir)
        check("the history window shows each clip", app.history_cells == len(stems) == 3,
              (app.history_cells, stems))
        self.window_shot("-history", app.history_win)
        oldest = stems[-1]
        plat.clear_clipboard()
        app.history_copy(oldest)
        check("Copy in the history puts that clip on the clipboard", plat.clipboard_image_size() == size_of(oldest),
              (plat.clipboard_image_size(), size_of(oldest)))
        target.clear()
        target.text.focus_set()
        app.save(enter=False, message="")
        app.history_paste(oldest)
        pump(0.3)
        self.wait_idle()
        check("Paste to spot sends that clip to the paste spot, without adding it again",
              len(target.pastes) == 1 and core.list_history(app.history_dir) == stems,
              (target.pastes, app.status.get()), needs=("access",))
        app.history_delete(stems[0])
        check("Delete takes one clip out", core.list_history(app.history_dir) == stems[1:]
              and app.history_cells == 2, core.list_history(app.history_dir))
        asked = []
        app.confirm = lambda question: asked.append(question) or False
        app.history_clear()
        kept = len(core.list_history(app.history_dir))
        app.confirm = lambda question: asked.append(question) or True
        app.history_clear()
        check("Clear all asks first, and only clears on yes",
              kept == 2 and len(asked) == 2 and not core.list_history(app.history_dir), (kept, asked))
        app.confirm = app._ask
        app.history_win.destroy()
        app.history_win = None

    def section_updates(self):
        """The update check, against a stub on this computer: a newer release shows a line and a
        tray item that open the release page; once a day at most; never when it's switched off;
        a dead network says nothing but in the log."""
        import json
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        from . import __version__
        from . import app as app_module
        app, check, pump = self.app, self.check, self.pump
        hits = []
        body = json.dumps({"tag_name": "v9.9.9", "html_url": "https://elsewhere.example/", "draft": False,
                           "prerelease": False}).encode()

        class Stub(BaseHTTPRequestHandler):
            def do_GET(self):
                hits.append({"agent": self.headers.get("User-Agent"), "accept": self.headers.get("Accept")})
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        real_url, opened = app_module.LATEST_URL, []
        app_module.LATEST_URL = f"http://127.0.0.1:{server.server_port}/repos/x/releases/latest"
        app.open_url = opened.append
        try:
            app.save(updates={"check": True, "last": None, "latest": None})
            asked = app.check_updates()
            pump(5, until=lambda: app.update is not None)
            app.show_panel()
            pump(0.4)
            check('a newer release shows "Version 9.9.9 is out" with a Get it button',
                  asked and app.update_text.get() == "Version 9.9.9 is out" and app.update_row.winfo_ismapped(),
                  (asked, app.update_text.get(), hits))
            check("...the request names the app and its version, the way the GitHub API asks",
                  hits[:1] == [{"agent": f"jacked-magic-snipper/{__version__}",
                                "accept": "application/vnd.github+json"}], hits)
            tray_rows = [row[2] for row in app.tray.items if row[1] and "9.9.9" in row[1]] if app.tray else []
            check("...the tray menu offers it too", tray_rows == ["get_update"], tray_rows)
            self.window_shot("-update", app.panel)
            app.get_update()
            app.tray.on_action("get_update") if app.tray else None
            pump(0.3)
            check("...and Get it opens the release page on GitHub, not the address the answer gave",
                  opened == ["https://github.com/jackneil/jacked-magic-snipper/releases/tag/v9.9.9"] * 2, opened)
            again = app.check_updates()
            pump(0.5)
            check("it asks at most once a day", not again and len(hits) == 1, (again, len(hits)))
            app.show_panel()
            app.notebook.select(app.tab_names.index("Settings"))
            app.updates_var.set(False)
            app.save_update_options()
            app.save(updates=dict(app.settings()["updates"], last=None))
            off = app.check_updates()
            pump(0.5)
            check('with "Check for new versions" off, it never asks', not off and len(hits) == 1
                  and app.settings()["updates"]["check"] is False, (off, len(hits)))
            app_module.LATEST_URL = "http://127.0.0.1:9/repos/x/releases/latest"  # nothing listens there
            app.updates_var.set(True)
            app.save_update_options()
            app.status.set("Quiet.")
            asked = app.check_updates(force=True)
            pump(6.5, until=lambda: "update check failed" in (app.folder / core.LOG_FILE).read_text(encoding="utf-8"))
            logged = "update check failed" in (app.folder / core.LOG_FILE).read_text(encoding="utf-8")
            check("a dead network says nothing on screen, only in the log",
                  asked and logged and app.status.get() == "Quiet.", (asked, logged, app.status.get()))
        finally:
            app_module.LATEST_URL = real_url
            app.open_url = webbrowser_open
            server.shutdown()
            app.update = None
            app._show_update()

    def section_autostart(self):
        """Start when I sign in writes and removes this copy's own entry, never the real one; the
        Settings tab shows the version."""
        from . import __version__
        app, check, pump = self.app, self.check, self.pump
        mine, real = app.names["autostart"], core.instance_names("main")["autostart"]
        real_before = plat.autostart_enabled(real)
        try:
            app.show_panel()
            app.notebook.select(app.tab_names.index("Settings"))
            pump(0.3)
            app.autostart_var.set(True)
            app.toggle_autostart()
            on = plat.autostart_enabled(mine) and app.settings()["autostart"] is True
            self.window_shot("-settings-autostart", app.panel)
            app.autostart_var.set(False)
            app.toggle_autostart()
            off = not plat.autostart_enabled(mine) and app.settings()["autostart"] is False
            check("Start when I sign in adds this copy's own sign-in entry and takes it away again",
                  on and off and mine != real, (on, off, mine))
            check("...and never touches the real one", plat.autostart_enabled(real) == real_before, real_before)
        finally:
            plat.autostart(False, mine)
        check("the Settings tab shows the version", __version__ in app.about_text, app.about_text)

    def section_shortcuts(self):
        """Change a shortcut from the keys pressed; refused ones keep the old shortcut."""
        app, check, pump = self.app, self.check, self.pump
        noop = lambda action: None  # noqa: E731
        old = app.settings()["hotkeys"]["pick"]
        app.show_panel()
        app.notebook.select(app.tab_names.index("Shortcuts"))
        app.change_shortcut("pick")
        pump(1, until=lambda: app.capture is not None)
        cap = app.capture
        self.key(cap, "a")
        pump(0.2)
        nagged = app.capture_note.get()
        for keysym in ("Control_L", "Alt_L", "Shift_L", "F3"):
            self.key(cap, keysym)
        pump(1, until=lambda: app.capture is None)
        saved = app.settings()["hotkeys"]["pick"]
        new = core.display_hotkey(NEW_COMBO)  # Ctrl+Alt+Shift+F3, or Control+Option+Shift+F3 on a Mac
        check("Change takes the new shortcut from the keys pressed",
              nagged == core.capture_combo("a", set())[1] and app.capture is None and saved == NEW_COMBO
              and app.status.get() == f'"Pick a new area" is now {new}.',
              (nagged, saved, app.status.get()))
        new_probe = plat.start_hotkeys([("pick", NEW_COMBO)], noop)
        old_probe = plat.start_hotkeys([("pick", old)], noop)
        new_probe.stop()
        old_probe.stop()
        check(f"...registers it with {plat.ui['os_name']} and lets the old one go",
              new_probe.failed == [NEW_COMBO] and old_probe.failed == [], (new_probe.failed, old_probe.failed))
        tray_rows = [row[1] for row in app.tray.items if row[1]] if app.tray else []
        check("...and the tab, the hint line and the tray menu all show it",
              app.shortcut_texts["pick"].get() == new and new in app.hint_text.get()
              and any(new in text for text in tray_rows),
              (app.shortcut_texts["pick"].get(), app.hint_text.get(), tray_rows))
        app.hotkeys.fake("pick")
        pump(2, until=lambda: app.canvas is not None)
        opened = app.canvas is not None
        if opened:
            app.canvas.winfo_toplevel().event_generate("<Escape>", sendevent=True)
            pump(1, until=lambda: app.canvas is None and not app.picking)
        check("...and the moved shortcut still runs its action", opened and not app.picking, (opened, app.picking))
        app.show_panel()
        pump(0.6)
        self.window_shot("-shortcuts-changed", app.panel)

        holder = plat.start_hotkeys([("watch", HELD_COMBO)], noop)
        self.helpers.append(holder)
        changed = app.set_shortcut("pick", HELD_COMBO)
        check("a shortcut another app holds is refused in plain words, and the old one stays",
              not changed and app.status.get() == f"{core.display_hotkey(HELD_COMBO)} is taken by another app. Kept {new}."
              and app.settings()["hotkeys"]["pick"] == NEW_COMBO, (changed, app.status.get()))
        holder.stop()
        again = app.settings()["hotkeys"]["again"]
        changed = app.set_shortcut("again", NEW_COMBO)
        check("a shortcut this app already uses for something else is refused",
              not changed and app.status.get() == (
                  f'{new} is already the shortcut for "Pick a new area". '
                  f"Kept {core.display_hotkey(again)}.") and app.settings()["hotkeys"]["again"] == again,
              (changed, app.status.get()))
        app.change_shortcut("again")
        pump(1, until=lambda: app.capture is not None)
        self.key(app.capture, "Escape")
        pump(1, until=lambda: app.capture is None)
        check("Esc in the Change window keeps the old shortcut",
              app.capture is None and app.settings()["hotkeys"]["again"] == again, app.status.get())
        app.set_shortcut("pick", old)

    def section_panel(self):
        """Every tab of the window, at this screen's scaling and at 200 percent."""
        from tkinter import font as tkfont
        app, check, pump = self.app, self.check, self.pump
        base = float(self.root.tk.call("tk", "scaling"))
        if self.source is not None:  # it stays on top, and would sit over the big window in the pictures
            self.source.win.withdraw()
        seen = {}
        scales = (("100", 1), ("200", 2)) if plat.ui["display_scaling"] else (("100", 1),)
        try:
            for label, factor in scales:
                self.root.tk.call("tk", "scaling", base * factor)
                app.rebuild_panel()
                pump(0.5)
                opened = []
                for index, name in enumerate(app.tab_names):
                    app.notebook.select(index)
                    pump(0.3)
                    opened.append(app.notebook.index("current") == index)
                    self.window_shot(f"-{label}-{name.lower()}", app.panel)
                seen[label] = {"tabs": all(opened) and len(opened) == len(app.tab_names),
                               "size": (app.panel.winfo_width(), app.panel.winfo_height()),
                               "line": tkfont.nametofont("TkDefaultFont").metrics("linespace")}
        finally:
            self.root.tk.call("tk", "scaling", base)
            app.rebuild_panel()
            pump(0.3)
        check(f"every tab of the window opens ({', '.join(app.tab_names)})",
              all(row["tabs"] for row in seen.values()) and len(seen) == len(scales), seen)
        if not plat.ui["display_scaling"]:  # macOS scales a Retina screen itself; Tk's scaling leaves text as is
            width, height = seen["100"]["size"]
            check("the window fits the smallest Mac screen, 1280 x 800",
                  width <= SMALL_MAC[0] and height <= SMALL_MAC[1] - 60, seen)
            return
        width, height = seen["200"]["size"]
        check("at 200 percent the text is twice as tall and the window still fits a 2560 x 1440 screen",
              seen["200"]["line"] >= 1.9 * seen["100"]["line"]
              and width <= SCREEN_AT_200[0] and height <= SCREEN_AT_200[1] - 80, seen)


def run(root, app, shot_path=None, only=None):
    return SelfTest(root, app, shot_path, only).run()
