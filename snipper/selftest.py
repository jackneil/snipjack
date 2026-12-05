"""The self-test: drives the real app on this desktop and prints PASS or FAIL for each check.

It runs as its own instance in a temporary data folder, so it never touches the settings,
lock or tray icon of a copy that is already running. Its hotkeys are combos an everyday
copy does not use, and it presses them by posting the hotkey message to the app's hotkey
thread, so a person's keyboard is never needed. The picker ignores real mouse and key
events while the test runs; the paste checks do move the mouse and send Ctrl+V and Enter
to the test's own window.
"""
import time
import tkinter as tk

from . import core, plat

TEST_HOTKEYS = {"pick": "ctrl+alt+shift+f6", "again": "ctrl+alt+shift+f7",
                "paste": "ctrl+alt+shift+f8", "panel": "ctrl+alt+shift+f9"}
HELD_COMBO = "ctrl+alt+shift+f10"  # a helper holds this one, to prove a taken combo is reported
OLD_MUTEX = "Local\\jack-magic-snipper"  # the personal tool this app grew from


def run(root, app, shot_path=None):
    results = []

    def check(name, ok, detail=""):
        results.append(bool(ok))
        print(("PASS " if ok else "FAIL ") + name + ("" if ok else f" ({detail})"), flush=True)

    def pump(seconds, until=lambda: False):
        end = time.time() + seconds
        while time.time() < end and not until():
            root.update()
            time.sleep(0.02)

    app.testing = True
    app.save(hotkeys=dict(app.settings()["hotkeys"], **TEST_HOTKEYS))
    app.start_background()
    saved_text = plat.clipboard_text()
    vx, vy, _, _ = plat.virtual_screen()
    target = holder = probe = None
    try:
        check("all four hotkeys register", not app.hotkeys.failed, f"{', '.join(app.hotkeys.failed)} taken")
        app.run("pick")
        pump(2, until=lambda: app.canvas is not None)
        pump(0.3)
        app.canvas.event_generate("<ButtonPress-1>", x=200, y=150, sendevent=True)
        app.canvas.event_generate("<Motion>", x=400, y=300, sendevent=True)
        app.canvas.event_generate("<ButtonRelease-1>", x=520, y=390, sendevent=True)
        pump(0.2)
        check("dragging a box copies it", plat.clipboard_image_size() == (320, 240), plat.clipboard_image_size())
        expected = (200 + vx, 150 + vy, 520 + vx, 390 + vy)
        check("dragging a box remembers it", app.saved_box() == expected, app.saved_box())
        check("the picker closes after the drag", not app.picking)

        plat.clear_clipboard()
        before = plat.foreground_window()
        app.hotkeys.fake("again")
        pump(3, until=lambda: plat.clipboard_image_size() is not None)
        check("the copy hotkey copies the remembered box", plat.clipboard_image_size() == (320, 240),
              plat.clipboard_image_size())
        check("the flash shows", bool(app.last_flash))
        check("the flash leaves focus where it was", plat.foreground_window() == before)
        pump(0.4)

        target = tk.Toplevel(root)
        target.title("Jacked Magic Snipper self-test target")
        target.attributes("-topmost", True)
        target.geometry("760x300+300+500")
        text = tk.Text(target)
        text.pack(fill="both", expand=True)
        got = {}
        text.bind("<Control-v>", lambda e: got.setdefault("paste", time.time()) and "break")
        text.bind("<Return>", lambda e: got.setdefault("enter", time.time()) and "break")
        pump(0.5)
        cx, cy = target.winfo_rootx() + 200, target.winfo_rooty() + 70

        app.run("spot")
        pump(2, until=lambda: app.canvas is not None)
        pump(0.3)
        app.canvas.event_generate("<ButtonPress-1>", x=cx - vx, y=cy - vy, sendevent=True)
        app.canvas.event_generate("<ButtonRelease-1>", x=cx - vx, y=cy - vy, sendevent=True)
        pump(2, until=lambda: app.saved_spot()[0] is not None)
        spot, saved_target = app.saved_spot()
        check("clicking a spot remembers it", spot == (cx, cy), spot)
        check("...and the window under it", bool(saved_target) and saved_target["cls"] == "TkTopLevel",
              saved_target)

        app.save(enter=True, delay=0.4)
        back = plat.cursor()
        plat.clear_clipboard()
        app.hotkeys.fake("paste")
        pump(4, until=lambda: "enter" in got and not app.busy)
        check("the paste hotkey clicks the spot and pastes", "paste" in got, got)
        sent = app.trace
        check("...then presses Enter after the wait", "enter" in got and "enter" in sent and "paste" in sent
              and sent["enter"] - sent["paste"] >= 0.39, (got, sent))
        check("...with the area on the clipboard", plat.clipboard_image_size() == (320, 240),
              plat.clipboard_image_size())
        check("...and puts the mouse back", sent.get("restored") == back, (sent.get("restored"), back))

        tx, ty = target.winfo_rootx(), target.winfo_rooty()
        real_box = app.settings()["box"]
        app.save(box=[tx + 30, ty + 130, tx + 250, ty + 270])
        app.run("show")
        pump(1, until=lambda: app.shown is not None)
        pump(0.4)
        check("Show what's picked draws the box and the ring", app.shown is not None)
        if shot_path and app.shown is not None:
            plat.grab((tx, ty, tx + target.winfo_width(), ty + target.winfo_height())).save(
                shot_path.replace(".png", "_show.png"))
        pump(5, until=lambda: app.shown is None and not app.busy)
        check("...and takes it down by itself", app.shown is None and not app.busy)
        app.save(box=real_box)

        got.clear()
        app.save(target=dict(saved_target or {}, cls="SomeOtherApp"))
        app.hotkeys.fake("paste")
        pump(1.5, until=lambda: not app.busy and app.status.get().startswith("Didn't"))
        pump(0.5)
        check("a different window under the spot gets nothing", not got, got)
        check("...and the window says why", app.status.get().startswith("Didn't paste"), app.status.get())
        check("the Jacked Magic Snipper window opens", app.panel is not None and app.panel.state() == "normal")
        check("the tray icon shows", app.tray is not None and app.tray.added)
        if app.tray is not None and app.panel is not None:
            app.panel.withdraw()
            pump(0.3)
            app.tray.fake_click()
            pump(2, until=lambda: app.panel.state() == "normal")
            check("clicking the tray icon opens the window", app.panel.state() == "normal")

        # the instance profile: a taken combo, its own lock, its own show event
        holder = plat.start_hotkeys([("watch", HELD_COMBO)], lambda action: None)
        probe = plat.start_hotkeys([("watch", HELD_COMBO)], lambda action: None)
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
        check("this copy holds its own instance lock, apart from the everyday copy's",
              not plat.claim_instance(app.names["mutex"])
              and app.names["mutex"] not in (OLD_MUTEX, core.instance_names("main")["mutex"]),
              app.names["mutex"])
        if app.panel is not None:
            app.panel.withdraw()
            pump(0.3)
            signalled = plat.signal_show(app.names["show_event"])
            pump(2, until=lambda: app.panel.state() == "normal")
            check("a second launch opens the window", signalled and app.panel.state() == "normal",
                  (signalled, app.panel.state()))

        if shot_path and app.panel is not None:
            pump(0.4)
            p = app.panel
            left, top = p.winfo_rootx() - 8, p.winfo_rooty() - 32
            plat.grab((left, top, left + p.winfo_width() + 16, top + p.winfo_height() + 40)).save(shot_path)
    finally:
        if app.canvas is not None:
            app.canvas.winfo_toplevel().destroy()
        if target is not None:
            target.destroy()
        for helper in (probe, holder):
            if helper is not None:
                helper.stop()
        app.stop_background()
        if saved_text is not None:
            plat.text_to_clipboard(saved_text)
    print(f"{sum(results)} of {len(results)} checks passed", flush=True)
    return 0 if results and all(results) else 1
