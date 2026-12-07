"""The Mac app's hidden measurement mode: launch.py runs it for `--probe NAME [seconds]`, before the
app itself starts. It runs inside the signed app, so it has the app's own Screen Recording and
Accessibility, and nobody has to grant a terminal anything. Launched with `open`, a Developer ID
build of the release id inherits both:

    open -n -g "/Applications/SnipJack.app" --args --probe focus 30

Each probe writes probe-NAME.txt in the app's data folder (~/Library/Application
Support/SnipJack), line by line, ending with PROBE_DONE. Nothing it writes holds a window title or
anything from the screen: only app names, window ids, layers, key codes and counts.

    idle         does an event this app posts reset the idle counter, and how fine is the counter
                 (posts a mouse move to where the mouse already is, and a Shift press)
    hotkey       what a second process sees of a hotkey this one holds exclusively
    focus [s]    who has the keyboard, twice a second (open Spotlight, an alert, a sheet meanwhile)
    at [s]       the window under the mouse and its layer, twice a second
    layout       which letters and digits the current layout moves, and where Command+V goes
    keys         whether a posted key carrying Command leaves Command "held" (F19, which no app uses)
    paste        a paste into TextEdit's window of a scratch file named snipper-probe (open it first)
    apps         who has the keyboard with Safari, Chrome, VS Code and Claude each opened in front
    launcher     nobody may have the keyboard while a launcher (Command+Space) is open over VS Code
    locked [s]   screen_locked() once a second (lock the screen meanwhile)
    covered      is a Chrome window copied as it is now while another window covers all of it: a
                 throwaway profile shows a ticking clock, and two copies 2 s apart must differ
"""
import os
import subprocess
import sys
import time
import traceback
from pathlib import Path

from snipper import core

PROBES = ("idle", "hotkey", "hotkey-second", "focus", "at", "layout", "keys", "paste", "apps", "launcher", "locked",
          "covered")
PROBE_COMBO = "ctrl+alt+shift+f19"
MAX_SECONDS = 300


def parse(argv):
    """(name, seconds) from the words after --probe; ValueError with the usage when they're wrong.

    >>> parse(["focus", "30"]), parse(["idle"]), parse(["at", "9999"])
    (('focus', 30.0), ('idle', 20.0), ('at', 300.0))
    >>> parse(["spy"])
    Traceback (most recent call last):
    ...
    ValueError: usage: --probe idle|hotkey|hotkey-second|focus|at|layout|keys|paste|apps|launcher|locked [seconds]
    """
    if not argv or argv[0] not in PROBES or len(argv) > 2:
        raise ValueError(f"usage: --probe {'|'.join(PROBES)} [seconds]")
    try:
        seconds = float(argv[1]) if len(argv) > 1 else 20.0
    except ValueError:
        raise ValueError(f"usage: --probe {'|'.join(PROBES)} [seconds]") from None
    return argv[0], min(max(seconds, 1.0), float(MAX_SECONDS))


def out_path(name, folder=None):
    """Where a probe's lines go: probe-NAME.txt in the data folder.

    >>> out_path("focus", "/data").as_posix()
    '/data/probe-focus.txt'
    """
    return Path(folder if folder is not None else core.data_dir()) / f"probe-{name}.txt"


def probe_idle(say, seconds):
    import Quartz
    from snipper.plat import mac
    if not mac.permissions()["access"]:
        say("Accessibility is off for this app, so it can't post events")
        return
    samples = []
    end = time.monotonic() + 0.5
    while time.monotonic() < end:
        samples.append(mac.idle_seconds())
    steps = sorted({round(b - a, 4) for a, b in zip(samples, samples[1:]) if b > a})
    say(f"idle counter steps seen over 0.5 s, smallest first: {steps[:3]} (its resolution)")
    say("waiting 3 s with nobody touching the keyboard or mouse")
    time.sleep(3)
    x, y = mac.cursor()
    source = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStatePrivate)
    tests = {
        "a mouse move to where the mouse is": [Quartz.CGEventCreateMouseEvent(
            source, Quartz.kCGEventMouseMoved, Quartz.CGPointMake(x, y), Quartz.kCGMouseButtonLeft)],
        "a Shift press": mac._keys(0x38, 0),
    }
    for name, events in tests.items():
        before = mac.idle_seconds()
        posted = time.monotonic()
        mac._post(events)
        lag = None
        while time.monotonic() - posted < 1.0:  # when does the counter show it: sample every 5 ms
            if mac.idle_seconds() < before - 0.01:
                lag = mac.idle_seconds(), time.monotonic() - posted
                break
            time.sleep(0.005)
        if lag is None:
            say(f"{name}: idle {before:.3f} s before; no reset within 1 s: it does not reset the counter")
        else:
            say(f"{name}: idle {before:.3f} s before; the counter reset {lag[1] * 1000:.0f} ms after the post "
                f"(reading {lag[0]:.3f} s then, so it counts from {(lag[1] - lag[0]) * 1000:.0f} ms after the post)")
        time.sleep(3)


def _register(options):
    import quickmachotkey as q
    from quickmachotkey._MinimalHIToolbox import GetEventDispatcherTarget, RegisterEventHotKey
    from snipper.plat import mac
    mods, code = mac.combo_codes(PROBE_COMBO, mac._layout_keys())
    q.registrationCounter += 1
    return RegisterEventHotKey(code, mods, (q._QMHK, q.registrationCounter), GetEventDispatcherTarget(), options, None)


def _second_process():
    """The command that runs this program's hotkey-second probe."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--probe", "hotkey-second"]
    return [sys.executable, str(Path(__file__).with_name("launch.py")), "--probe", "hotkey-second"]


def probe_hotkey(say, seconds, second=False):
    from snipper.plat import mac
    if second:
        for name, options in (("exclusive", mac._HOTKEY_EXCLUSIVE), ("plain", 0)):
            status, _ref = _register(options)
            print(f"second process, {name}: status {status}{' (taken)' if status == mac._HOTKEY_TAKEN else ''}")
        return
    status, _ref = _register(mac._HOTKEY_EXCLUSIVE)
    say(f"this process holds {PROBE_COMBO} exclusively: status {status}")
    done = subprocess.run(_second_process(), capture_output=True, text=True, timeout=60, check=False)
    for line in (done.stdout + done.stderr).splitlines():
        say("  " + line)
    status, _ref = _register(0)
    say(f"then again from this process, plain: status {status}")


def probe_focus(say, seconds):
    from snipper.plat import mac
    for _ in range(int(seconds * 2)):
        front = mac._front_window()
        say(f"foreground_window {mac.foreground_window()}  Accessibility focus {mac._ax_focus()}  "
            f"top ordinary window {front and (front['pid'], front['id'], front['exe'])}  "
            f"locked {mac.screen_locked()}")
        time.sleep(0.5)


def probe_at(say, seconds):
    from snipper.plat import mac
    for _ in range(int(seconds * 2)):
        x, y = mac.cursor()
        under = mac.window_at(x, y)
        say(f"({x}, {y}): " + (f"{under['exe']} layer {under['layer']} id {under['id']}" if under else "nothing"))
        time.sleep(0.5)


def probe_layout(say, seconds):
    from snipper.plat import mac
    tables = mac._layout_tables()
    keys, command = tables.get("keys") or {}, tables.get("command_keys") or {}
    moved = {k: hex(c) for k, c in keys.items() if mac._KEY_CODES.get(k) != c}
    say(f"letters and digits found: {len(keys)} of 36; not where ANSI has them: {moved or 'none'}")
    say(f"Command+V goes to key {hex(command.get('v', mac._KEY_CODES['v']))} (ANSI 0x9)")
    combos = ("ctrl+alt+a", "ctrl+alt+z", "ctrl+alt+1")
    say("hotkeys: " + ", ".join(f"{combo} -> {mac.combo_codes(combo, keys)}" for combo in combos))


def probe_keys(say, seconds):
    """Does a posted key that carries a modifier flag leave that modifier "held" afterwards? F19
    with Command, which no app acts on, posted three ways; after each, what modifiers_down and the
    flag states read. It ends by posting a Command release, so nothing stays held."""
    import Quartz
    from AppKit import NSEvent
    from snipper.plat import mac
    if not mac.permissions()["access"]:
        say("Accessibility is off for this app, so it can't post events")
        return
    cmd, mask, f19, cmd_key = mac._EVENT_FLAGS["cmd"], sum(mac._EVENT_FLAGS.values()), 0x50, 0x37

    def state():
        return (f"modifiers_down {mac.modifiers_down()}  NSEvent {int(NSEvent.modifierFlags()) & mask:#x}  "
                f"combined {int(Quartz.CGEventSourceFlagsState(Quartz.kCGEventSourceStateCombinedSessionState)) & mask:#x}  "
                f"HID {int(Quartz.CGEventSourceFlagsState(Quartz.kCGEventSourceStateHIDSystemState)) & mask:#x}")

    def key(code, down, flags):
        source = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStatePrivate)
        event = Quartz.CGEventCreateKeyboardEvent(source, code, down)
        Quartz.CGEventSetFlags(event, flags)
        return event

    def release():
        mac._post([key(cmd_key, False, 0)])
        time.sleep(0.3)

    say("before: " + state())
    ways = {
        "A, as the app did before key_sequence: F19 down and up, both with Command":
            [key(f19, True, cmd), key(f19, False, cmd)],
        "B: F19 down with Command, up with no flags": [key(f19, True, cmd), key(f19, False, 0)],
        "C: Command down, F19 down and up with Command, Command up with no flags":
            [key(cmd_key, True, cmd), key(f19, True, cmd), key(f19, False, cmd), key(cmd_key, False, 0)],
    }
    for name, events in ways.items():
        mac._post(events)
        posted = time.monotonic()
        for wait in (0.05, 0.3, 1.0):
            time.sleep(max(0.0, posted + wait - time.monotonic()))
            say(f"{name}, {wait * 1000:.0f} ms after: " + state())
        release()
        say(f"after posting a Command release: " + state())


def _focused_text(pid):
    """The value of the focused text element of the app with that pid, through Accessibility."""
    import ApplicationServices as AX
    app = AX.AXUIElementCreateApplication(pid)
    error, element = AX.AXUIElementCopyAttributeValue(app, AX.kAXFocusedUIElementAttribute, None)
    if error or element is None:
        return None
    error, value = AX.AXUIElementCopyAttributeValue(element, AX.kAXValueAttribute, None)
    return None if error or value is None else str(value)


def probe_paste(say, seconds):
    """Paste into another app the way a paste does: TextEdit's window of a scratch file named
    snipper-probe (the caller opens it first; no other TextEdit window is touched) is brought to the
    front, clicked, then Command+V; the text is read back through Accessibility, and Command+W
    closes it (TextEdit keeps the change in the scratch file)."""
    from snipper.plat import mac
    if not mac.permissions()["access"] or not mac.permissions()["screen"]:
        say("Accessibility or Screen Recording is off for this app, so it can't find or paste into the window")
        return
    window = next((w for w in mac._windows(on_screen=False)
                   if w["cls"] == "com.apple.TextEdit" and "snipper-probe" in w["title"]), None)
    if window is None:
        say("no TextEdit window of a file named snipper-probe: open one first")
        return
    words = f"pasted by the probe at {time.strftime('%H:%M:%S')}"
    mac.text_to_clipboard(words)
    say(f"activate TextEdit's window: {mac.activate(window)}")
    window = mac.window_info(window["id"]) or window
    left, top, right, bottom = window["rect"]
    x, y = (left + right) // 2, (top + bottom) // 2
    say(f"click at ({x}, {y}): {mac.click(x, y, expect=window['id'])}")
    time.sleep(0.3)
    say(f"Command+V: {mac.press_paste(window)}")
    time.sleep(0.8)
    got = _focused_text(window["pid"]) or ""
    say(f"the text box reads back {'the pasted words' if words in got else f'something else ({len(got)} characters)'}")
    say(f"a modifier still held afterwards: {mac.modifiers_down()}")
    if mac.foreground_window() == window["id"]:  # only ever the scratch file's window
        mac._post(mac._keys(mac._layout_tables().get("command_keys", {}).get("w", mac._KEY_CODES["w"]),
                            mac._EVENT_FLAGS["cmd"]))
        time.sleep(0.8)
        say(f"after Command+W the scratch window is {'closed' if mac.window_info(window['id']) is None else 'still open'}")


APPS = (("Safari", "com.apple.Safari"), ("Google Chrome", "com.google.Chrome"),
        ("Visual Studio Code", "com.microsoft.VSCode"), ("Claude", "com.anthropic.claudefordesktop"))


def probe_apps(say, seconds):
    """Who has the keyboard with a browser or an Electron app in front: each is opened with
    `open -a`, then foreground_window must name that app's top window, never None."""
    from snipper.plat import mac
    for name, bundle in APPS:
        subprocess.run(["open", "-a", name], capture_output=True, timeout=30, check=False)
        end, front = time.monotonic() + 4, None
        while time.monotonic() < end:
            time.sleep(0.5)
            top = mac._front_window()
            front = mac.foreground_window()
            if top and top["cls"] == bundle and front == top["id"]:
                break
        top = mac._front_window()
        say(f"{name}: top ordinary window {top and (top['cls'], top['id'])}, foreground_window {front}, "
            f"Accessibility focus {mac._ax_focus()}: {'OK' if top and top['cls'] == bundle and front == top['id'] else 'WRONG'}")
        say("  " + _ax_steps(top["pid"] if top else None))


def _ax_steps(pid):
    """Each Accessibility question foreground_window asks, with its error code and how long it took."""
    import ApplicationServices as AX
    from AppKit import NSWorkspace
    from snipper.plat import mac
    steps = [f"frontmost app pid (NSWorkspace) {int(NSWorkspace.sharedWorkspace().frontmostApplication().processIdentifier())}"]
    for timeout in (0.5, 3.0):
        system = AX.AXUIElementCreateSystemWide()
        AX.AXUIElementSetMessagingTimeout(system, timeout)
        start = time.monotonic()
        error, app = AX.AXUIElementCopyAttributeValue(system, AX.kAXFocusedApplicationAttribute, None)
        steps.append(f"system-wide focused app, timeout {timeout}: error {error} in {(time.monotonic() - start) * 1000:.0f} ms")
    if pid:
        for timeout in (0.5, 3.0):
            app = AX.AXUIElementCreateApplication(pid)
            AX.AXUIElementSetMessagingTimeout(app, timeout)
            start = time.monotonic()
            error, window = AX.AXUIElementCopyAttributeValue(app, AX.kAXFocusedWindowAttribute, None)
            number = mac._ax_number(window) if not error and window is not None else None
            steps.append(f"its focused window, timeout {timeout}: error {error}, number {number} "
                         f"in {(time.monotonic() - start) * 1000:.0f} ms")
    return "; ".join(steps)


def probe_launcher(say, seconds):
    """A launcher over an Electron app must read as nobody having the keyboard: VS Code is opened
    in front, Command+Space opens the launcher (Spotlight, or whatever owns that key), and
    foreground_window is read before, with it open, and after Escape closes it."""
    from snipper.plat import mac
    if not mac.permissions()["access"]:
        say("Accessibility is off for this app, so it can't press keys")
        return
    subprocess.run(["open", "-a", "Visual Studio Code"], capture_output=True, timeout=30, check=False)
    time.sleep(3)
    top = mac._front_window()
    say(f"VS Code in front: top ordinary window {top and (top['cls'], top['id'])}, foreground_window "
        f"{mac.foreground_window()}")
    mac._post(mac._keys(0x31, mac._EVENT_FLAGS["cmd"]))  # Command+Space
    time.sleep(1.5)
    say(f"with the launcher open: foreground_window {mac.foreground_window()} (must be None), "
        f"Accessibility focus {mac._ax_focus()}")
    mac._post(mac._keys(0x35, 0))  # Escape
    time.sleep(1.0)
    say(f"after Escape: foreground_window {mac.foreground_window()}")


def probe_locked(say, seconds):
    from snipper.plat import mac
    for _ in range(int(seconds)):
        say(f"screen_locked {mac.screen_locked()}  idle {mac.idle_seconds():.1f} s")
        time.sleep(1)


CLOCK_PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>SnipClock test</title></head>
<body style="margin:0;background:white;font:bold 120px Helvetica;display:flex;align-items:center;justify-content:center;height:100vh">
<div id="t"></div><script>
function tick(){document.getElementById('t').textContent=new Date().toTimeString().slice(0,8);}
tick();setInterval(tick,200);</script></body></html>"""


def probe_covered(say, seconds):
    """A covered browser window: Chrome, in a throwaway profile, shows a ticking clock; a second
    Chrome window covers all of it; two copies of the clock window 2 s apart must still differ."""
    import tempfile

    from PIL import ImageChops

    from snipper.plat import mac
    folder = Path(tempfile.mkdtemp(prefix="snipclock-"))
    page = folder / "clock.html"
    page.write_text(CLOCK_PAGE, encoding="utf-8")
    cover = folder / "cover.html"
    cover.write_text("<body style='background:#556677'></body>", encoding="utf-8")

    def chrome(where, size, url):
        subprocess.run(["open", "-na", "Google Chrome", "--args", f"--user-data-dir={folder / 'profile'}",
                        "--no-first-run", "--no-default-browser-check", "--new-window",
                        f"--window-position={where}", f"--window-size={size}", url],
                       capture_output=True, timeout=30, check=False)

    def clock():
        return next((w for w in mac._windows() if "SnipClock test" in w["title"]), None)

    def ticking(label):
        window = clock()
        if window is None:
            say(f"{label}: the clock window isn't on the screen")
            return
        try:
            first = mac.grab_window(window).convert("RGB")
            time.sleep(2)
            second = mac.grab_window(window).convert("RGB")
            changed = first.size == second.size and ImageChops.difference(first, second).getbbox() is not None
            say(f"{label}: two copies 2 s apart differ: {changed}")
        except core.WindowNotDrawn as error:
            say(f"{label}: WindowNotDrawn {error.why}")

    chrome("300,200", "900,420", page.as_uri())
    time.sleep(6)
    window = clock()
    say(f"clock window found: {window is not None}")
    if window is None:
        return
    ticking("uncovered")
    chrome("250,150", "1000,520", cover.as_uri())
    time.sleep(3)
    left, top, right, bottom = window["rect"]
    under = mac.window_at((left + right) // 2, (top + bottom) // 2)
    say(f"covered fully: {under is not None and under['id'] != window['id']}")
    time.sleep(30)
    ticking("covered 30 s")
    subprocess.run(["kill", str(window["pid"])], capture_output=True, check=False)


def main(argv, folder=None):
    """Run the probe argv names; its lines go to out_path (the second hotkey process prints them
    for the first). Returns the exit code."""
    try:
        name, seconds = parse(argv)
    except ValueError as problem:
        print(problem, file=sys.stderr)
        return 2
    if name == "hotkey-second":
        probe_hotkey(print, seconds, second=True)
        return 0
    path = out_path(name, folder)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as out:
        def say(line):
            out.write(f"{time.strftime('%H:%M:%S')} {line}\n")
            out.flush()
        say(f"probe {name}, {seconds:g} s, pid {os.getpid()}, {sys.executable}")
        code = 0
        try:
            {"idle": probe_idle, "hotkey": probe_hotkey, "focus": probe_focus, "at": probe_at,
             "layout": probe_layout, "keys": probe_keys, "paste": probe_paste, "apps": probe_apps, "launcher": probe_launcher,
             "locked": probe_locked, "covered": probe_covered}[name](say, seconds)
        except Exception:
            say("FAILED: " + traceback.format_exc())
            code = 1
        say("PROBE_DONE")
    return code
