"""The Mac app's hidden measurement mode: launch.py runs it for `--probe NAME [seconds]`, before the
app itself starts. It runs inside the signed app, so it has the app's own Screen Recording and
Accessibility, and nobody has to grant a terminal anything. Launched with `open`, a Developer ID
build of the release id inherits both:

    open -n -g "/Applications/Jacked Magic Snipper.app" --args --probe focus 30

Each probe writes probe-NAME.txt in the app's data folder (~/Library/Application Support/Jacked
Magic Snipper), line by line, ending with PROBE_DONE. Nothing it writes holds a window title or
anything from the screen: only app names, window ids, layers, key codes and counts.

    idle         does an event this app posts reset the idle counter, and how fine is the counter
                 (posts a mouse move to where the mouse already is, and a Shift press)
    hotkey       what a second process sees of a hotkey this one holds exclusively
    focus [s]    who has the keyboard, twice a second (open Spotlight, an alert, a sheet meanwhile)
    at [s]       the window under the mouse and its layer, twice a second
    layout       which letters and digits the current layout moves, and where Command+V goes
    keys         whether a posted key carrying Command leaves Command "held" (F19, which no app uses)
    locked [s]   screen_locked() once a second (lock the screen meanwhile)
"""
import os
import subprocess
import sys
import time
import traceback
from pathlib import Path

from snipper import core

PROBES = ("idle", "hotkey", "hotkey-second", "focus", "at", "layout", "keys", "locked")
PROBE_COMBO = "ctrl+alt+shift+f19"
MAX_SECONDS = 300


def parse(argv):
    """(name, seconds) from the words after --probe; ValueError with the usage when they're wrong.

    >>> parse(["focus", "30"]), parse(["idle"]), parse(["at", "9999"])
    (('focus', 30.0), ('idle', 20.0), ('at', 300.0))
    >>> parse(["spy"])
    Traceback (most recent call last):
    ...
    ValueError: usage: --probe idle|hotkey|hotkey-second|focus|at|layout|keys|locked [seconds]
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
        "A, as the app does now: F19 down and up, both with Command": [key(f19, True, cmd), key(f19, False, cmd)],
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


def probe_locked(say, seconds):
    from snipper.plat import mac
    for _ in range(int(seconds)):
        say(f"screen_locked {mac.screen_locked()}  idle {mac.idle_seconds():.1f} s")
        time.sleep(1)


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
             "layout": probe_layout, "keys": probe_keys, "locked": probe_locked}[name](say, seconds)
        except Exception:
            say("FAILED: " + traceback.format_exc())
            code = 1
        say("PROBE_DONE")
    return code
