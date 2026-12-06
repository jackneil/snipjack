"""Measurements of the macOS layer that only a real Mac desktop can give. Not a test pytest runs:
run it by hand on the Mac, from the repo folder, in the desktop session (a Terminal window, or
ssh with `open -a Terminal`), with the Python that runs the app:

    python tests/debugging/mac_probes.py idle      does a posted event reset the idle counter?
    python tests/debugging/mac_probes.py hotkey    what a second process sees of an exclusive hotkey
    python tests/debugging/mac_probes.py focus 20  who has the keyboard, twice a second (open Spotlight)
    python tests/debugging/mac_probes.py at 20     the window under the mouse, twice a second
    python tests/debugging/mac_probes.py layout    the current layout's keys for letters, digits, Command+V
    python tests/debugging/mac_probes.py locked 30 screen_locked() once a second (lock the screen)

idle, focus and at need Accessibility for the Python (or Terminal) that runs them; idle posts a
mouse move to where the mouse already is and a Shift press, nothing that types or clicks.
"""
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from snipper.plat import mac  # noqa: E402

PROBE_COMBO = "ctrl+alt+shift+f19"


def probe_idle():
    import Quartz
    if not mac.permissions()["access"]:
        print("Accessibility is off for this Python, so it can't post events: turn it on and run again")
        return
    samples = []
    end = time.monotonic() + 0.5
    while time.monotonic() < end:
        samples.append(mac.idle_seconds())
    steps = sorted({round(b - a, 4) for a, b in zip(samples, samples[1:]) if b > a})
    print(f"idle counter steps seen over 0.5 s: smallest {steps[:3]} (its resolution)")
    print("keep your hands off the keyboard and mouse for 3 seconds...")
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
        mac._post(events)
        time.sleep(0.05)
        after = mac.idle_seconds()
        verdict = "RESETS the counter" if after < before - 0.01 else "does not reset the counter"
        print(f"{name}: idle {before:.3f} s before, {after:.3f} s after: it {verdict}")
        time.sleep(1.5)


def _register(options):
    import quickmachotkey as q
    from quickmachotkey._MinimalHIToolbox import GetEventDispatcherTarget, RegisterEventHotKey
    mods, code = mac.combo_codes(PROBE_COMBO, mac._layout_keys())
    q.registrationCounter += 1
    return RegisterEventHotKey(code, mods, (q._QMHK, q.registrationCounter), GetEventDispatcherTarget(), options, None)


def probe_hotkey(second=False):
    if second:
        for name, options in (("exclusive", mac._HOTKEY_EXCLUSIVE), ("plain", 0)):
            status, ref = _register(options)
            print(f"  second process, {name}: status {status}{' (taken)' if status == mac._HOTKEY_TAKEN else ''}")
        return
    status, ref = _register(mac._HOTKEY_EXCLUSIVE)
    print(f"this process holds {PROBE_COMBO} exclusively: status {status}")
    subprocess.run([sys.executable, __file__, "hotkey-second"], check=False)
    status, ref = _register(0)
    print(f"  then again from this process, plain: status {status}")


def probe_focus(seconds):
    for _ in range(int(seconds * 2)):
        front = mac._front_window()
        print(f"foreground_window {mac.foreground_window()}  Accessibility focus {mac._ax_focus()}  "
              f"top ordinary window {front and (front['pid'], front['id'], front['exe'])}  "
              f"locked {mac.screen_locked()}")
        time.sleep(0.5)


def probe_at(seconds):
    for _ in range(int(seconds * 2)):
        x, y = mac.cursor()
        under = mac.window_at(x, y)
        print(f"({x}, {y}): " + (f"{under['exe']} layer {under['layer']} id {under['id']}" if under else "nothing"))
        time.sleep(0.5)


def probe_layout():
    tables = mac._layout_tables()
    keys, command = tables.get("keys") or {}, tables.get("command_keys") or {}
    moved = {k: hex(c) for k, c in keys.items() if mac._KEY_CODES.get(k) != c}
    print(f"letters and digits found: {len(keys)} of 36; not where ANSI has them: {moved or 'none'}")
    print(f"Command+V goes to key {hex(command.get('v', mac._KEY_CODES['v']))} (ANSI 0x9)")
    combos = ("ctrl+alt+a", "ctrl+alt+z", "ctrl+alt+1")
    print("hotkeys: " + ", ".join(f"{combo} -> {mac.combo_codes(combo, keys)}" for combo in combos))


def probe_locked(seconds):
    for _ in range(int(seconds)):
        print(f"screen_locked {mac.screen_locked()}  idle {mac.idle_seconds():.1f} s")
        time.sleep(1)


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else ""
    seconds = float(sys.argv[2]) if len(sys.argv) > 2 else 20
    probes = {"idle": probe_idle, "hotkey": probe_hotkey, "hotkey-second": lambda: probe_hotkey(second=True),
              "focus": lambda: probe_focus(seconds), "at": lambda: probe_at(seconds), "layout": probe_layout,
              "locked": lambda: probe_locked(seconds)}
    if what not in probes:
        sys.exit(__doc__)
    probes[what]()
