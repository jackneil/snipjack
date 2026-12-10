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
    tabs         does a Chrome window keep its id and retitle itself when the tab showing changes,
                 and does the paste-into-another-tab check (#14) fire: a throwaway profile, own pages
    survey       E2 of the answer loop (#21): Chrome's page controls through Accessibility, with
                 and without AXEnhancedUserInterface, AXPress against a real click, and covered.
                 A throwaway profile shows tests/debugging/survey.html; only its labels are written
    ocrboxes     E3 of the answer loop on a Mac: Vision's word boxes in that page, mapped to screen
                 points, against where Chrome's Accessibility says the same text is
    pagecontrols the app's own mac.page_controls on that page, and answer.in_area and submit_button
    answerchrome Answer it end to end on that page, with a stand-in chat (takes the mouse and keyboard)
    chatstandin  answerchrome's stand-in chat, run by answerchrome as a process of its own
    clickkinds   does Chrome's tree follow a click on a check box, with AXEnhancedUserInterface held on and
                 put back off, after another app had the front (takes the mouse)
    answercli    Answer it through the real Claude Code and Codex CLIs on that page, no chat window
                 (takes the mouse and keyboard; asks each CLI five times on the person's subscription)
    boxfocus     M0 of #25: does a box opened from the app's hotkey, with Chrome in front, take the keys
                 without a click, per way of bringing it forward (takes the keyboard for a few seconds)
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

from snipper import core

PROBES = ("idle", "hotkey", "hotkey-second", "focus", "at", "layout", "keys", "paste", "apps", "launcher", "locked",
          "covered", "pastekinds", "pastekinds2", "pastekinds3", "pasteclean", "notesclean", "pastenotes", "tabs",
          "survey", "ocrboxes", "pagecontrols", "answerchrome", "chatstandin", "clickkinds", "boxfocus", "answercli")
PROBE_COMBO = "ctrl+alt+shift+f19"
MAX_SECONDS = 300


def parse(argv):
    """(name, seconds) from the words after --probe; ValueError with the usage when they're wrong.

    >>> parse(["focus", "30"]), parse(["idle"]), parse(["at", "9999"])
    (('focus', 30.0), ('idle', 20.0), ('at', 300.0))
    >>> parse(["spy"])  # doctest: +ELLIPSIS
    Traceback (most recent call last):
    ...
    ValueError: usage: --probe idle|hotkey|...|tabs|survey|ocrboxes|pagecontrols|answerchrome|chatstandin|clickkinds|boxfocus|answercli [seconds]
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


def _second_process(name="hotkey-second", *more):
    """The command that runs this program's probe name (hotkey-second, chatstandin) in another process."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--probe", name, *more]
    return [sys.executable, str(Path(__file__).with_name("launch.py")), "--probe", name, *more]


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


def probe_tabs(say, seconds):
    """What the paste-into-another-tab check (#14) rests on: Chrome, in a throwaway profile, opens a
    window on page A, then page B in a new tab of that window (it shows B), then A again in a third
    tab (it shows A). Is it the same window id all along, does the title the app reads follow the
    tab that is showing, and does the check fire. Only its own test titles are compared; none is
    written."""
    import tempfile

    from snipper.plat import mac
    folder = Path(tempfile.mkdtemp(prefix="sniptabs-"))
    pages = {}
    for name in ("A", "B"):
        pages[name] = folder / f"tab{name}.html"
        pages[name].write_text(f"<title>SJTabs {name}</title><h1>{name}</h1>", encoding="utf-8")

    def chrome(url, new_window=False):
        subprocess.run(["open", "-na", "Google Chrome", "--args", f"--user-data-dir={folder / 'profile'}",
                        "--no-first-run", "--no-default-browser-check", *(["--new-window"] if new_window else []), url],
                       capture_output=True, timeout=30, check=False)

    def ours():
        return next((w for w in mac._windows() if str(w.get("title") or "").startswith("SJTabs")), None)

    chrome(pages["A"].as_uri(), new_window=True)
    time.sleep(6)
    chrome(pages["B"].as_uri())
    time.sleep(3)
    picked = ours()
    say(f"test window found: {picked is not None}")
    if picked is None:
        return
    say(f"title shows tab B: {picked['title'].startswith('SJTabs B')}")
    chrome(pages["A"].as_uri())
    time.sleep(3)
    now = next((w for w in mac._windows() if w["id"] == picked["id"]), None)
    say(f"same window id with tab A showing: {now is not None}")
    say(f"title now shows tab A: {bool(now) and str(now.get('title') or '').startswith('SJTabs A')}")
    target = core.target_record(picked)
    found = core.choose_window(mac.windows_front_to_back(), target)
    say(f"choose_window finds it (not strict): {found is not None and found['id'] == picked['id']}")
    say(f"other_tab fires with the source in it: {core.other_tab(target, found, True)}")
    subprocess.run(["kill", str(picked["pid"])], capture_output=True, check=False)


SURVEY_PAGE = Path.home() / "Github" / "jacked-magic-snipper" / "tests" / "debugging" / "survey.html"
SURVEY_TITLE = "SnipJack survey test"
SURVEY_ROLES = ("AXRadioButton", "AXCheckBox", "AXTextField", "AXButton", "AXStaticText")


def _survey_window(say, zoom=None):
    """Chrome, in a throwaway profile, showing survey.html: (window, profile folder) or None. zoom
    (a factor) draws the page smaller, so all of it, Submit too, fits a laptop's screen."""
    import tempfile

    from snipper.plat import mac
    if not SURVEY_PAGE.exists():
        say(f"survey.html isn't at {SURVEY_PAGE}")
        return None
    folder = Path(tempfile.mkdtemp(prefix="snipsurvey-"))
    scale = [f"--force-device-scale-factor={zoom}"] if zoom else []
    subprocess.run(["open", "-na", "Google Chrome", "--args", f"--user-data-dir={folder / 'profile'}",
                    "--no-first-run", "--no-default-browser-check", "--new-window", "--window-position=80,60",
                    "--window-size=900,1000", *scale, SURVEY_PAGE.as_uri()], capture_output=True, timeout=30,
                   check=False)
    for _ in range(30):
        time.sleep(0.5)
        window = next((w for w in mac._windows() if str(w.get("title") or "").startswith(SURVEY_TITLE)), None)
        if window is not None:
            time.sleep(1.5)
            return window, folder
    say("the survey window never appeared")
    return None


def _ax(element, name):
    import ApplicationServices as AX
    error, value = AX.AXUIElementCopyAttributeValue(element, name, None)
    return None if error else value


def _ax_rect(element):
    """(left, top, right, bottom) in top-left points, or None."""
    import ApplicationServices as AX
    where, size = _ax(element, "AXPosition"), _ax(element, "AXSize")
    if where is None or size is None:
        return None
    _ok, point = AX.AXValueGetValue(where, AX.kAXValueCGPointType, None)
    _ok, extent = AX.AXValueGetValue(size, AX.kAXValueCGSizeType, None)
    return (round(point.x), round(point.y), round(point.x + extent.width), round(point.y + extent.height))


def _ax_walk(root, limit=5000):
    """(elements seen, [rows]) of the controls and text under root; a row knows whether it's inside
    the page (an AXWebArea) or part of the browser around it."""
    rows, stack, seen = [], [(root, False)], 0
    while stack and seen < limit:
        element, in_page = stack.pop()
        seen += 1
        role = _ax(element, "AXRole")
        inside = in_page or role == "AXWebArea"
        if role in SURVEY_ROLES:
            rows.append({"role": role, "title": _ax(element, "AXTitle"), "desc": _ax(element, "AXDescription"),
                         "value": _ax(element, "AXValue"), "rect": _ax_rect(element), "page": inside,
                         "element": element})
        stack.extend((child, inside) for child in reversed(list(_ax(element, "AXChildren") or ())))
    return seen, rows


def _label(row):
    return str(row["title"] or row["desc"] or "")


def probe_survey(say, seconds):
    """E2 of the answer loop (#21): what Accessibility shows of Chrome's page controls."""
    import ApplicationServices as AX

    from snipper.plat import mac
    opened = _survey_window(say)
    if opened is None:
        return
    window, _folder = opened
    app, element = mac._ax_window(window["pid"], window["id"])
    say(f"window element found: {element is not None}, window rect (points) {window['rect']}")
    if element is None:
        return
    controls = lambda rows: [r for r in rows if r["page"] and r["role"] != "AXStaticText"]  # noqa: E731
    was = _ax(app, "AXEnhancedUserInterface")
    for wait in (0, 1, 1, 1, 2):  # asking alone, without the setting: does Chrome switch its tree on?
        time.sleep(wait)
        seen, rows = _ax_walk(element)
        say(f"without AXEnhancedUserInterface ({was!r}), {wait} s more: {seen} elements, "
            f"{len(controls(rows))} page controls")
    if not controls(rows):
        error = AX.AXUIElementSetAttributeValue(app, "AXEnhancedUserInterface", True)
        say(f"set AXEnhancedUserInterface to True: error {error}")
        for wait in (1, 2):
            time.sleep(wait)
            seen, rows = _ax_walk(element)
            say(f"after {wait} s more: {seen} elements, {len(controls(rows))} page controls")
    say(f"RESULT the tree came on without AXEnhancedUserInterface: {bool(controls(rows)) and _ax(app, 'AXEnhancedUserInterface') == was}")
    try:
        page = controls(rows)
        for row in page:
            say(f"  {row['role']:13} {_label(row)[:40]!r:44} value={row['value']!r} rect={row['rect']}")
        left, top, right, bottom = window["rect"]
        say(f"RESULT page controls: {len(page)} {sorted({r['role'] for r in page})}")
        say("RESULT rects inside the window: "
            f"{all(r['rect'] and left <= r['rect'][0] and r['rect'][2] <= right and top <= r['rect'][1] and r['rect'][3] <= bottom for r in page)}")
        submits = [r for r in rows if r["role"] == "AXButton" and _label(r).strip().lower() == "submit"]
        say(f"RESULT Submit buttons: {len(submits)}, inside the page: {[r['page'] for r in submits]}")
        say(f"RESULT browser buttons outside the page: {sum(1 for r in rows if r['role'] == 'AXButton' and not r['page'])}")

        def find(rows, role, name):
            return next((r for r in controls(rows) if r["role"] == role and _label(r).startswith(name)), None)

        pressed = find(rows, "AXRadioButton", "Every day")
        if pressed is not None:
            error = AX.AXUIElementPerformAction(pressed["element"], "AXPress")
            time.sleep(0.8)
            say(f"RESULT AXPress on 'Every day': error {error}, value after {_ax(pressed['element'], 'AXValue')!r}")
        clicked = find(rows, "AXRadioButton", "About once a week")
        if clicked is not None and clicked["rect"]:
            l, t, r, b = clicked["rect"]
            mac.activate(window)
            time.sleep(0.5)
            done = mac.click((l + r) // 2, (t + b) // 2, expect=window["id"])
            time.sleep(0.8)
            say(f"RESULT real click on 'About once a week': click made {done}, value after "
                f"{_ax(clicked['element'], 'AXValue')!r}")
        subprocess.run(["open", "-na", "Google Chrome", "--args", f"--user-data-dir={_folder / 'profile'}",
                        "--new-window", "--window-position=40,30", "--window-size=1000,1100",
                        "data:text/html,<body style='background:%23556677'></body>"],
                       capture_output=True, timeout=30, check=False)
        time.sleep(3)
        under = mac.window_at((left + right) // 2, (top + bottom) // 2)
        seen, covered = _ax_walk(element)
        same = [(_label(r), r["rect"]) for r in controls(covered)] == [(_label(r), r["rect"]) for r in page]
        say(f"RESULT covered fully: {under is not None and under['id'] != window['id']}, "
            f"{len(controls(covered))} page controls, same labels and rects: {same}")
        mac.activate(window)
        time.sleep(0.3)
        seen, back = _ax_walk(element)
        say(f"RESULT 300 ms after activate: {len(controls(back))} page controls")
    finally:
        AX.AXUIElementSetAttributeValue(app, "AXEnhancedUserInterface", bool(was))
        say(f"AXEnhancedUserInterface put back to {bool(was)}")
        subprocess.run(["kill", str(window["pid"])], capture_output=True, check=False)


def probe_pagecontrols(say, seconds):
    """The app's own mac.page_controls on survey.html, then answer.in_area for question 1 and
    answer.submit_button: the tree path of Answer it, read only."""
    from snipper import answer
    from snipper.plat import mac
    opened = _survey_window(say)
    if opened is None:
        return
    window, _folder = opened
    say(f"brought to the front: {mac.activate(window)}")
    for read in range(3):  # a run reads the tree three times or more in one process
        started = time.monotonic()
        controls, captcha = mac.page_controls(window)
        say(f"page_controls read {read + 1}: {len(controls)} controls, captcha {captcha}, "
            f"in {time.monotonic() - started:.1f} s")
    for c in controls:
        say(f"  {c['kind']:6} {c['label'][:36]!r:40} group={str(c['group'])[:28]!r:32} state={c['state']!r} {c['rect']}")
    radios = [c for c in controls if c["kind"] == "one" and c["label"] in ("Never", "Every day")]
    if radios:
        area = (window["rect"][0], min(c["rect"][1] for c in radios) - 40, window["rect"][2],
                max(c["rect"][3] for c in radios) + 60)
        marks = answer.in_area(controls, area)
        say(f"RESULT question 1's area holds: {[(m['number'], m['label']) for m in marks]}")
        say(f"RESULT stop reason for it: {answer.stop_reason(marks, area, captcha)}")
    button = answer.submit_button(controls)
    say(f"RESULT submit_button: {None if button is None else (button['label'], button['rect'])}")
    app, _element = mac._ax_window(window["pid"], window["id"])
    say(f"RESULT AXEnhancedUserInterface put back: {_ax(app, 'AXEnhancedUserInterface')!r}")
    subprocess.run(["kill", str(window["pid"])], capture_output=True, check=False)


def probe_answerchrome(say, seconds):
    """Answer it end to end on the tree path (selftest.answer_on_page): the app's own run, in
    instance 'probe' with a temp data folder, on survey.html in Chrome, with the self-test's
    stand-in chat answering from a process of its own (RemoteChat). Takes the mouse and keyboard."""
    import tempfile
    import tkinter as tk

    from snipper import core, plat
    from snipper.app import App
    from snipper.selftest import answer_on_page
    names = core.instance_names("probe")
    if not plat.claim_instance(names["mutex"]):
        say("another probe instance is running")
        return
    opened = _survey_window(say)
    if opened is None:
        return
    window, _folder = opened
    import logging

    from snipper.plat import mac
    log_file = logging.FileHandler(out_path("answerchrome").with_suffix(".log"), mode="w", encoding="utf-8")
    log_file.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    logging.getLogger("snipper").addHandler(log_file)  # the run's own lines: numbers and kinds, no page words
    logging.getLogger("snipper").setLevel(logging.INFO)
    CHAT_REPLY.write_text("[]", encoding="utf-8")
    standin = subprocess.Popen(_second_process("chatstandin", "300"))
    root = tk.Tk()
    root.withdraw()
    root.tk.call("tk", "scaling", plat.system_dpi() / 72)
    core.set_mac_words(plat.ui["mac_words"])
    app = App(root, Path(tempfile.mkdtemp(prefix="snipprobe-")), names, testing=True)
    try:
        end, chat = time.monotonic() + 20, None
        while chat is None and time.monotonic() < end:
            time.sleep(0.5)
            chat = next((w for w in mac._windows() if w.get("pid") == standin.pid), None)
        if chat is None:
            say("the stand-in chat's window didn't show")
            return
        say(f"{answer_on_page(root, app, window, say, chat=RemoteChat(chat))} of 5 right")
    finally:
        root.destroy()
        standin.kill()
        subprocess.run(["kill", str(window["pid"])], capture_output=True, check=False)


def probe_answercli(say, seconds):
    """Answer it through the person's real Claude Code and Codex CLIs (selftest.cli_on_page): the
    app's own run, in instance 'probe' with a temp data folder, on survey.html in Chrome, no chat
    window. The CLIs are found the app's way (the login shell's PATH too, since an app opened by
    `open` gets none). Takes the mouse and keyboard."""
    import logging
    import tempfile
    import tkinter as tk

    from snipper import asker, core, plat
    from snipper.app import App
    from snipper.selftest import cli_on_page
    names = core.instance_names("probe")
    if not plat.claim_instance(names["mutex"]):
        say("another probe instance is running")
        return
    opened = _survey_window(say)
    if opened is None:
        return
    window, _folder = opened
    log_file = logging.FileHandler(out_path("answercli").with_suffix(".log"), mode="w", encoding="utf-8")
    log_file.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    logging.getLogger("snipper").addHandler(log_file)  # the run's own lines: numbers and kinds, no page words
    logging.getLogger("snipper").setLevel(logging.INFO)
    root = tk.Tk()
    root.withdraw()
    root.tk.call("tk", "scaling", plat.system_dpi() / 72)
    core.set_mac_words(plat.ui["mac_words"])
    app = App(root, Path(tempfile.mkdtemp(prefix="snipprobe-")), names, testing=True)
    try:
        results = {}
        for kind in asker.KINDS:
            found = asker.locate(kind)
            say(f"{kind}: {found.state} {found.path or ''}")
            if found.state == "found":
                results[kind] = cli_on_page(root, app, window, say, kind)
        for kind, runs in results.items():
            times = sorted(s for _ok, s in runs)
            say(f"RESULT {kind}: {sum(ok for ok, _s in runs)} of {len(runs)} ok; median {times[len(times) // 2]:.1f}s, "
                f"slowest {times[-1]:.1f}s")
    finally:
        root.destroy()
        subprocess.run(["kill", str(window["pid"])], capture_output=True, check=False)


def probe_clickkinds(say, seconds):
    """Is it the click or the read (_tree_held)? Takes the mouse, and brings Finder forward twice."""
    from snipper.plat import mac
    opened = _survey_window(say)
    if opened is None:
        return
    window, _folder = opened
    try:
        _tree_held(say, mac, window)
    finally:
        subprocess.run(["kill", str(window["pid"])], capture_output=True, check=False)


def _tree_held(say, mac, window):
    """Is it the click or the read? The four check boxes, each clicked once, the truth taken from
    the screen's pixels; the tree read with AXEnhancedUserInterface held on (two boxes: Chrome in
    front all along, then after Finder had the front), then put back off (the same two ways, read
    at once and 3 s later). Each read's time says whether it found the tree or had to wait."""
    import ApplicationServices as AX
    from PIL import ImageChops
    app_element, element = mac._ax_window(window["pid"], window["id"])
    AX.AXUIElementSetAttributeValue(app_element, "AXEnhancedUserInterface", True)
    time.sleep(3)
    boxes = [c for c in mac.page_controls(window)[0] if c["kind"] == "many"]

    def read(box):
        start = time.monotonic()
        now = next((c for c in mac.page_controls(window)[0] if c["kind"] == "many" and c["rect"] == box["rect"]), None)
        return f"{now and now['state']} (read in {time.monotonic() - start:.1f} s)"

    def one(box, finder, held):
        if finder:
            subprocess.run(["open", "-a", "Finder"], capture_output=True, timeout=30, check=False)
            time.sleep(1.0)
        mac.activate(window)
        time.sleep(0.5)
        left, top, right, bottom = box["rect"]
        area = (left - 3, top - 3, right + 3, bottom + 3)
        before = mac.grab(area).convert("RGB")
        posted = mac.click((left + right) // 2, (top + bottom) // 2, expect=window["id"])
        time.sleep(0.6)
        changed = ImageChops.difference(before, mac.grab(area).convert("RGB")).getbbox() is not None
        line = (f"RESULT box '{box['label']}', setting {'held on' if held else 'put back off'}, "
                f"{'Finder first' if finder else 'Chrome in front all along'}: click posted {posted}, "
                f"pixels changed {changed}, tree says {read(box)}")
        if not held:
            time.sleep(3)
            line += f", 3 s later {read(box)}"
        say(line)
    try:
        one(boxes[0], finder=False, held=True)
        one(boxes[1], finder=True, held=True)
    finally:
        AX.AXUIElementSetAttributeValue(app_element, "AXEnhancedUserInterface", False)
    time.sleep(1)
    one(boxes[2], finder=False, held=False)
    one(boxes[3], finder=True, held=False)


CHAT_REPLY = Path(tempfile.gettempdir()) / "snipjack-probe-chat-reply.json"


class RemoteChat:
    """answer_on_page's chat when it's probe chatstandin's window, in another process: macOS 27 lets
    no app bring its own window in front of another app's from a timer (measured: every send to a
    stand-in chat in this process, after Chrome had the front, "wouldn't come to the front"), and a
    real chat is another app's window anyway. Its replies go through CHAT_REPLY, "{code}" standing
    in for the code."""

    def __init__(self, window):
        self.window, self.win = window, self

    @property
    def reply(self):
        return None

    @reply.setter
    def reply(self, make):
        CHAT_REPLY.write_text(json.dumps(make("{code}") if make is not None else []), encoding="utf-8")

    def clear(self):
        pass

    def spot(self):
        from snipper import plat
        live = plat.window_info(self.window["id"]) or self.window
        return live["rect"][0] + 200, live["rect"][1] + 70

    def destroy(self):
        pass


def probe_chatstandin(seconds):
    """The stand-in chat (selftest.Chat) as a process of its own: on Enter it answers with the
    chunks CHAT_REPLY holds, the message's code in place of "{code}"; it closes after seconds."""
    import tkinter as tk

    from snipper import plat
    from snipper.selftest import Chat
    root = tk.Tk()
    root.withdraw()
    chat = Chat(root, f"640x520+{max(0, plat.primary_size()[0] - 660)}+120")

    def reply(code):
        try:
            chunks = json.loads(CHAT_REPLY.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [chunk.replace("{code}", code) for chunk in chunks]
    chat.reply = reply
    root.after(int(seconds * 1000), root.destroy)
    root.mainloop()


def _vision_words(img):
    """[(word, left, top, right, bottom)] in picture pixels, from Vision's per-word boxes."""
    import re

    import objc
    import Vision
    from Foundation import NSDictionary

    from snipper.plat import mac
    png = mac._png_bytes(img.convert("RGB"))
    out = []
    with objc.autorelease_pool():
        handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(mac._nsdata(png), NSDictionary.dictionary())
        request = Vision.VNRecognizeTextRequest.alloc().init()
        request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
        ok, _error = handler.performRequests_error_([request], None)
        for found in (request.results() or []) if ok else []:
            best = found.topCandidates_(1)
            if not best:
                continue
            text = str(best[0].string())
            for match in re.finditer(r"\S+", text):
                got = best[0].boundingBoxForRange_error_((match.start(), match.end() - match.start()), None)
                box = got[0] if isinstance(got, tuple) else got
                if box is None:
                    continue
                b = box.boundingBox()
                out.append((match.group(), b.origin.x * img.width, (1 - b.origin.y - b.size.height) * img.height,
                            (b.origin.x + b.size.width) * img.width, (1 - b.origin.y) * img.height))
    return out


BOX_METHODS = ("activateWithOptions", "NSApp.activate", "pick style")
BOX_LETTERS = "abc"


def probe_boxfocus(say, seconds):
    """M0 of #25: does a small window this app opens from its global hotkey, with Chrome in front,
    take the keys without a click? Chrome (a throwaway profile on survey.html) is brought forward,
    the hotkey PROBE_COMBO is posted at the HID tap, and the app's own Hotkeys deliver it. The box
    is a Toplevel with an Entry, brought forward one way per trial (BOX_METHODS: activateWithOptions
    with IgnoringOtherApps, NSApplication.activate, or the picker's borderless "pick" window with
    activateWithOptions). 400 ms later three letters are posted; a line says whether the Entry had
    the focus and whether the letters landed in it. Takes the keyboard for a few seconds."""
    import tkinter as tk

    from AppKit import (NSApplication, NSApplicationActivateIgnoringOtherApps,
                        NSApplicationActivationPolicyAccessory, NSRunningApplication)
    from snipper.plat import mac
    root = tk.Tk()
    root.withdraw()
    NSApplication.sharedApplication().setActivationPolicy_(NSApplicationActivationPolicyAccessory)
    opened = _survey_window(say)
    if opened is None:
        root.destroy()
        return
    chrome, folder = opened
    mods, _key = core.parse_hotkey(PROBE_COMBO)
    combo_flags = sum(mac._EVENT_FLAGS[m] for m in mods) | mac._FN_FLAG
    combo_code = mac.combo_codes(PROBE_COMBO, mac._layout_keys())[1]
    letters = [mac._layout_keys().get(ch, mac._KEY_CODES[ch]) for ch in BOX_LETTERS]
    pending = list(BOX_METHODS)
    state = {"trial": 0, "opened": 0}

    def next_trial():
        if not pending:
            root.quit()
            return
        state["trial"] += 1
        mac.activate(chrome)
        root.after(1000, post_hotkey, state["trial"])

    def post_hotkey(trial):
        front = mac.front_app()
        say(f"trial {trial} ({pending[0]}): front before the hotkey is Chrome: {front['pid'] == chrome['pid']}")
        mac._post(mac._keys(combo_code, combo_flags))
        root.after(4000, hotkey_missed, trial)

    def hotkey_missed(trial):
        if state["opened"] < trial and pending:
            say(f"{pending.pop(0)}: the hotkey never arrived")
            next_trial()

    def on_action(_action):
        if not pending or state["opened"] >= state["trial"]:
            return
        state["opened"] = state["trial"]
        method = pending.pop(0)
        top = tk.Toplevel(root)
        top.title("SnipJack box probe")
        if method == "pick style":
            mac.overlay_window(top, "pick")
        entry = tk.Entry(top, width=30)
        entry.pack(padx=14, pady=14)
        top.geometry("+520+220")
        top.update_idletasks()
        app = NSApplication.sharedApplication()
        if method == "NSApp.activate":
            if hasattr(app, "activate"):
                app.activate()
            else:
                app.activateIgnoringOtherApps_(True)
        else:
            NSRunningApplication.currentApplication().activateWithOptions_(NSApplicationActivateIgnoringOtherApps)
        window = mac._nswindow(top)
        if window is not None:
            window.makeKeyAndOrderFront_(None)
        entry.focus_force()
        root.after(400, type_letters, method, top, entry)

    def type_letters(method, top, entry):
        try:
            focus = root.focus_get() is entry
        except KeyError:
            focus = False
        own_front = mac.front_app()["pid"] == os.getpid()
        for code in letters:
            mac._post(mac._keys(code, 0))
        root.after(400, record, method, top, entry, focus, own_front)

    def record(method, top, entry, focus, own_front):
        got = entry.get()
        say(f"{method}: focus={'yes' if focus else 'no'} keys={'yes' if got == BOX_LETTERS else 'no'} "
            f"(app in front {own_front}, the entry holds {len(got)} letters)")
        top.destroy()
        root.after(600, next_trial)

    hotkeys = mac.start_hotkeys([("box", PROBE_COMBO)], on_action)
    say(f"hotkey {PROBE_COMBO} registered: {not hotkeys.failed}")
    try:
        if not hotkeys.failed:
            root.after(500, next_trial)
            root.after(int(seconds * 1000), root.quit)
            root.mainloop()
    finally:
        hotkeys.stop()
        subprocess.run(["kill", str(chrome["pid"])], capture_output=True, check=False)
        import shutil
        shutil.rmtree(folder, ignore_errors=True)
        root.destroy()


def probe_ocrboxes(say, seconds):
    """E3 of the answer loop on a Mac: Vision's word boxes in the survey page, mapped to screen points,
    against the text's own position as Chrome's Accessibility gives it."""
    import ApplicationServices as AX

    from snipper.plat import mac
    opened = _survey_window(say)
    if opened is None:
        return
    window, _folder = opened
    app, element = mac._ax_window(window["pid"], window["id"])
    was = _ax(app, "AXEnhancedUserInterface")
    AX.AXUIElementSetAttributeValue(app, "AXEnhancedUserInterface", True)
    try:
        for waited in range(1, 11):  # the tree comes on a second or a few after the setting
            time.sleep(1)
            _seen, rows = _ax_walk(element)
            texts = [r for r in rows if r["page"] and r["role"] == "AXStaticText" and r["rect"]
                     and str(r["value"] or "").strip()]
            if texts:
                say(f"page texts there after {waited} s")
                break
        mac.activate(window)
        time.sleep(0.5)
        img = mac.grab_window(window)
        left, top, right, bottom = window["rect"]
        scale = img.width / (right - left)
        say(f"picture {img.size} of a {right - left} x {bottom - top} point window: scale {scale:g}; "
            f"{len(texts)} page texts from Accessibility")
        words = _vision_words(img)
        say(f"{len(words)} words read")
        worst, compared = 0.0, 0
        for row in texts:
            l, t, r, b = row["rect"]
            if b - t > 30:  # text that wraps: its middle isn't its first line's
                continue
            first = str(row["value"]).split()[0]
            same = [w for w in words if w[0] == first]
            if not same:
                continue
            # the read word nearest where Accessibility puts the text: a tab title or another row can
            # hold the same word
            hit = min(same, key=lambda w: abs(left + w[1] / scale - l) + abs(top + (w[2] + w[4]) / 2 / scale - (t + b) / 2))
            word_left = left + hit[1] / scale
            word_middle = top + (hit[2] + hit[4]) / 2 / scale
            miss_x = word_left - l
            miss_y = word_middle - (t + b) / 2
            compared += 1
            worst = max(worst, abs(miss_x), abs(miss_y))
            say(f"  {first!r}: off by x {miss_x:+.1f}, y {miss_y:+.1f} points")
        say(f"RESULT compared {compared} words, worst miss {worst:.1f} points, within 3: {compared > 0 and worst <= 3}")
    finally:
        AX.AXUIElementSetAttributeValue(app, "AXEnhancedUserInterface", bool(was))
        subprocess.run(["kill", str(window["pid"])], capture_output=True, check=False)


PASTE_NAMES = ("ALPHA", "BRAVO", "CHARLIE")
NOTE_TITLE = "SnipJack test (delete me)"
UNDER = ["click", "end", "picture", "shift+enter", "caption", "enter"]  # Add it under the last one
PARAS = tuple(f"PARA{i:02d}" for i in range(1, 21))  # a long document, so the end key has somewhere to go


def _probe_picture(index):
    """A test picture: a color, a width and a word, big enough for the text reader to find."""
    from PIL import Image, ImageDraw, ImageFont
    try:
        font = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", 22)
    except OSError:
        font = ImageFont.load_default()
    img = Image.new("RGB", (160 + 40 * index, 44), ("#ffd6d6", "#d6ffd6", "#d6d6ff")[index])
    ImageDraw.Draw(img).text((8, 8), PASTE_NAMES[index], fill="black", font=font)
    return img


def _read_order(mac, window):
    """Where the three test words and their captions come in the window's text, top to bottom.
    Only these words are reported, never anything else the window shows."""
    try:
        text = core.read_best(mac.grab_window(window), mac.ocr, budget_s=6)
    except core.WindowNotDrawn as why:
        return f"not read: the window is {why}"
    counts = {name: text.count(name) for name in PASTE_NAMES}
    counts.update({f"caption {n.lower()}": text.lower().count(f"caption {n.lower()}") for n in PASTE_NAMES})
    tokens = sorted((t for t in PARAS + PASTE_NAMES if t in text), key=text.index)
    paras_after = [t for t in tokens[tokens.index("ALPHA"):] if t in PARAS] if "ALPHA" in tokens else []
    return (f"order {[t for t in tokens if t in PASTE_NAMES]}, numbered lines seen after ALPHA {paras_after}, "
            f"last line seen {max((t for t in tokens if t in PARAS), default=None)} counts {counts}")


def _new_window(mac, match, before, seconds=40):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        time.sleep(1)
        found = next((w for w in mac._windows() if w["id"] not in before and match(w)), None)
        if found is not None:
            return found
    return None


def _pastes(mac, window, point, steps, end_key, say):
    """Three pastes the way steps say; True when every key went in."""
    for index in range(3):
        for step in steps:
            if mac.foreground_window() != window["id"]:
                say(f"  the window lost the front at paste {index + 1}, {step}")
                return False
            if step == "click":
                ok = mac.click(*point, expect=window["id"])
            elif step in ("picture", "caption"):
                if step == "picture":
                    mac.image_to_clipboard(_probe_picture(index))
                else:
                    mac.text_to_clipboard(f"caption {PASTE_NAMES[index].lower()}")
                time.sleep(0.2)
                ok = mac.press_paste(window)
            else:
                ok = mac.press_keys(end_key if step == "end" else step, window)
            if not ok:
                say(f"  refused at paste {index + 1}, {step}")
                return False
            time.sleep(1.2 if step == "picture" else 0.5)
        time.sleep(1.0)
    return True


def _menu_search(mac, window, words):
    """Google Docs' Search the menus (Option+/): type words and press Return."""
    if mac.foreground_window() != window["id"]:
        return False
    mac._post(mac._keys(0x2C, mac._EVENT_FLAGS["alt"]))  # Option+/ (the slash key, ANSI 0x2C)
    time.sleep(1.0)
    mac.text_to_clipboard(words)
    time.sleep(0.2)
    mac.press_paste(window)
    time.sleep(1.0)
    return mac.press_keys("enter", window)


def _close_with_cmd_w(mac, window, after=()):
    """Command+W on window, then each key press in after (a save sheet's answer), while it's in front."""
    if mac.foreground_window() == window["id"]:
        mac.press_keys("cmd+w", window)
        time.sleep(1.5)
        for combo in after:
            mac._post(mac._keys(*combo))
            time.sleep(1.0)
    return mac.window_info(window["id"]) is None


def _ax_children(element):
    import ApplicationServices as AX
    error, children = AX.AXUIElementCopyAttributeValue(element, AX.kAXChildrenAttribute, None)
    return list(children or []) if not error else []


def _ax_text(element):
    import ApplicationServices as AX
    parts = []
    for attribute in (AX.kAXTitleAttribute, AX.kAXValueAttribute, AX.kAXDescriptionAttribute):
        error, value = AX.AXUIElementCopyAttributeValue(element, attribute, None)
        if not error and isinstance(value, str):
            parts.append(value)
    return " ".join(parts)


def _ax_value(element, attribute):
    import ApplicationServices as AX
    error, value = AX.AXUIElementCopyAttributeValue(element, attribute, None)
    return None if error else value


def _notes_rows(pid):
    """The rows in Notes' list that name NOTE_TITLE (nothing else is read out)."""
    import ApplicationServices as AX
    stack, rows, seen = [AX.AXUIElementCreateApplication(pid)], [], 0
    while stack and seen < 20000:
        element = stack.pop()
        seen += 1
        if _ax_value(element, AX.kAXRoleAttribute) == "AXRow":
            inside, texts = [(element, 0)], []
            while inside:
                part, depth = inside.pop()
                texts.append(_ax_text(part))
                if depth < 4:
                    inside.extend((child, depth + 1) for child in _ax_children(part))
            if NOTE_TITLE in " ".join(texts):
                rows.append(element)
            continue
        stack.extend(_ax_children(element))
    return rows


def _notes_rows_naming(pid):
    """How many rows in Notes' list name NOTE_TITLE."""
    return len(_notes_rows(pid))


def _notes_showing_test_note(pid):
    """True when the note open in Notes' editor starts with NOTE_TITLE: only that is compared,
    nothing of the note is read out."""
    import ApplicationServices as AX
    stack = [AX.AXUIElementCreateApplication(pid)]
    while stack:
        element = stack.pop()
        if _ax_value(element, AX.kAXRoleAttribute) == "AXTextArea":
            if str(_ax_value(element, AX.kAXValueAttribute) or "").lstrip().startswith(NOTE_TITLE):
                return True
        stack.extend(_ax_children(element))
    return False


def _notes_new_note_is_focused(pid):
    """True when the keyboard is in an empty text area in Notes: Command+N made a new note, so a
    paste can't land in one of the person's own notes."""
    import ApplicationServices as AX
    focused = _ax_value(AX.AXUIElementCreateApplication(pid), AX.kAXFocusedUIElementAttribute)
    if focused is None or _ax_value(focused, AX.kAXRoleAttribute) != "AXTextArea":
        return False
    return not str(_ax_value(focused, AX.kAXValueAttribute) or "").strip()


def probe_pasteclean(say, seconds):
    """Close what an interrupted pastekinds run left: Word and Pages windows of its scratch files
    (Command+W, then Don't Save or Delete), its scratch folders, and a count of notes named
    NOTE_TITLE (none are expected; a stray one is reported, never searched for by its text). Only
    counts are written."""
    import glob
    import shutil
    import tempfile
    from snipper.plat import mac
    sheets = {"com.microsoft.Word": [(0x02, mac._EVENT_FLAGS["cmd"])],  # Command+D: Don't Save
              "com.apple.iWork.Pages": [(0x33, mac._EVENT_FLAGS["cmd"])]}  # Command+Delete: Delete
    for cls, answer in sheets.items():
        windows = [w for w in mac._windows() if w["cls"] == cls]
        ours = [w for w in windows if "probe-" in w["title"]]
        closed = 0
        for window in ours:
            mac.activate(window)
            time.sleep(1.0)
            closed += _close_with_cmd_w(mac, window, answer)
        say(f"{cls}: {len(windows)} windows, {len(ours)} named probe-, {closed} closed")
    folders = glob.glob(os.path.join(tempfile.gettempdir(), "snipjack-probe-*"))
    for folder in folders:
        shutil.rmtree(folder, ignore_errors=True)
    say(f"scratch folders removed: {len(folders)}, left: {len(glob.glob(os.path.join(tempfile.gettempdir(), 'snipjack-probe-*')))}")
    notes = next((w for w in mac._windows() if w["cls"] == "com.apple.Notes"), None)
    say("Notes: not open" if notes is None else f"Notes: {_notes_rows_naming(notes['pid'])} rows name the test note")


def _notes_delete(notes, say):
    """Delete the probe's note and nothing else: click the one row in Notes' list that names
    NOTE_TITLE (the list then has the keyboard), check the note then open starts with NOTE_TITLE,
    and press Delete, which in the list deletes the selected note. True when no row names the test
    note afterwards. Says what it did."""
    import ApplicationServices as AX
    from snipper.plat import mac
    pid = notes["pid"]
    rows = _notes_rows(pid)
    if len(rows) != 1:
        say(f"  Notes: {len(rows)} rows name the test note, so nothing was deleted")
        return False
    _, point = AX.AXValueGetValue(_ax_value(rows[0], AX.kAXPositionAttribute), AX.kAXValueCGPointType, None)
    _, extent = AX.AXValueGetValue(_ax_value(rows[0], AX.kAXSizeAttribute), AX.kAXValueCGSizeType, None)
    mac.activate(notes)
    time.sleep(0.8)
    if not mac.click(round(point.x + extent.width / 2), round(point.y + extent.height / 2), expect=notes["id"]):
        say("  Notes: the click on the test note's row didn't go in, so nothing was deleted")
        return False
    time.sleep(1.5)
    if not _notes_showing_test_note(pid) or mac.foreground_window() != notes["id"]:
        say("  Notes: the note open isn't the test note, so nothing was deleted")
        return False
    mac._post(mac._keys(0x33, 0))  # Delete (the key over Return): in the list it deletes the selected note
    time.sleep(3.0)
    left = _notes_rows_naming(pid)
    if left:
        say(f"  Notes: after Delete, {left} rows still name the test note")
    return left == 0


def probe_notesclean(say, seconds):
    """Delete the probe's own test note (the one row naming NOTE_TITLE) and say whether it's gone;
    it also says whether the list showing is Recently Deleted. Nothing else is read out."""
    import ApplicationServices as AX
    from snipper.plat import mac
    notes = next((w for w in mac._windows() if w["cls"] == "com.apple.Notes"), None)
    if notes is None:
        say("Notes: not open")
        return
    stack, recent = [AX.AXUIElementCreateApplication(notes["pid"])], False
    while stack and not recent:
        element = stack.pop()
        if _ax_value(element, AX.kAXRoleAttribute) == "AXRow" and _ax_value(element, AX.kAXSelectedAttribute):
            recent = "Recently Deleted" in " ".join(_ax_text(c) for c in [element, *_ax_children(element)])
        stack.extend(_ax_children(element))
    say(f"Notes: {_notes_rows_naming(notes['pid'])} rows name the test note; Recently Deleted showing: {recent}")
    say(f"Notes: test note deleted {_notes_delete(notes, say)}")


def mac_escape():
    from snipper.plat import mac
    mac._post(mac._keys(0x35, 0))


def probe_pastekinds(say, seconds, parts=("textedit", "word", "pages", "notes", "docs")):
    """How Mac apps take three pastes the Add it under the last one way (click, the end key, the
    picture, Shift+Return, a caption, Return), read back from the window: TextEdit (a scratch file),
    Word (Command+End and Command+Down, each in a scratch file), Pages (a scratch file it imports),
    Notes (a note named NOTE_TITLE, deleted after through its own row), and Google Docs in a new
    Chrome window (named NOTE_TITLE, moved to the trash after). parts picks some of them. Only app
    names, counts and the test words are written."""
    import shutil
    import tempfile
    from snipper.plat import mac
    if not mac.permissions()["access"] or not mac.permissions()["screen"]:
        say("Accessibility or Screen Recording is off for this app")
        return
    folder = Path(tempfile.mkdtemp(prefix="snipjack-probe-"))
    try:
        _pastekinds_in(say, mac, folder, parts)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _pastekinds_in(say, mac, folder, parts):
    import zipfile

    def docx(name):
        path = folder / name
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("[Content_Types].xml", '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
            z.writestr("_rels/.rels", '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
            z.writestr("word/document.xml", '<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>' + "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in PARAS) + '</w:body></w:document>')
        return path

    def run(label, opener, match, end_key, spot=(0.5, 0.35), close=(), steps=UNDER, setup=None, cleanup=None,
            wait=40):
        before = {w["id"] for w in mac._windows()}
        opener()
        window = _new_window(mac, match, before, wait)
        if window is None:
            say(f"{label}: its window never showed")
            return
        time.sleep(3)
        mac.activate(window)
        time.sleep(1)
        window = mac.window_info(window["id"]) or window
        left, top, right, bottom = window["rect"]
        point = (round(left + (right - left) * spot[0]), round(top + (bottom - top) * spot[1]))
        try:
            if setup is not None:
                setup(window)
            done = _pastes(mac, window, point, steps, end_key, say)
            time.sleep(2)
            say(f"{label} with {end_key}: {'all keys went in' if done else 'stopped early'}; {_read_order(mac, window)}")
        finally:
            if cleanup is not None:
                cleanup(window)
            else:
                say(f"  {label}: closed {_close_with_cmd_w(mac, window, close)}")

    def opens(app, path):
        return lambda: subprocess.run(["open", "-a", app, str(path)], capture_output=True, timeout=30, check=False)

    if "textedit" in parts:
        rtfd = folder / "probe-textedit.rtfd"
        rtfd.mkdir()
        (rtfd / "TXT.rtf").write_text("{\\rtf1\\ansi\\ansicpg1252\\cocoartf2\n" + "\\par\n".join(PARAS) + "}",
                                      encoding="ascii")
        run("TextEdit", opens("TextEdit", rtfd),
            lambda w: w["cls"] == "com.apple.TextEdit" and "probe-textedit" in w["title"], "cmd+down")
    dont_save = [(0x02, mac._EVENT_FLAGS["cmd"])]  # Command+D: Don't Save in a save sheet
    if "word" in parts:
        for name, key in (("probe-word-end.docx", "cmd+end"), ("probe-word-down.docx", "cmd+down")):
            run("Word", opens("Microsoft Word", docx(name)),
                lambda w, n=name: w["cls"] == "com.microsoft.Word" and n.split(".")[0] in w["title"], key,
                close=dont_save)
    delete_new = [(0x33, mac._EVENT_FLAGS["cmd"])]  # Command+Delete: Delete in a new document's save sheet
    if "pages" in parts:
        before = {w["id"] for w in mac._windows()}
        run("Pages", opens("Pages", docx("probe-pages.docx")),
            lambda w: w["cls"] == "com.apple.iWork.Pages" and "probe-pages" in w["title"], "cmd+down",
            close=delete_new, wait=120)
        others = [w for w in mac._windows() if w["cls"] == "com.apple.iWork.Pages" and w["id"] not in before]
        say(f"  Pages: {len(others)} new windows left, {sum('probe-pages' in w['title'] for w in others)} named probe-pages")
    if "notes" in parts:
        _notes_run(say, mac)
    if "docs" in parts:
        def name_doc(window):
            _menu_search(mac, window, "rename")
            time.sleep(1)
            mac.text_to_clipboard(NOTE_TITLE)
            time.sleep(0.2)
            mac.press_paste(window)
            time.sleep(0.5)
            mac.press_keys("enter", window)
            time.sleep(1.5)
            mac.text_to_clipboard("\n".join(PARAS))  # the numbered lines, as the document's text
            time.sleep(0.2)
            mac.press_paste(window)
            time.sleep(1.5)

        def trash_doc(window):
            trashed = _menu_search(mac, window, "move to trash")
            time.sleep(3)
            say(f"  Google Docs: moved to the trash {trashed}; closed {_close_with_cmd_w(mac, window)}")
        run("Google Docs", lambda: subprocess.run(["open", "-na", "Google Chrome", "--args", "--new-window",
                                                   "https://docs.new"], capture_output=True, timeout=30, check=False),
            lambda w: w["cls"] == "com.google.Chrome" and "Google Docs" in w["title"], "cmd+down",
            setup=name_doc, cleanup=trash_doc)


def _notes_run(say, mac):
    """Notes: its main window (titled Notes), Command+N, and only when the keyboard is then in an
    empty note, the title and three pastes; the note is deleted after through its own row. A stray
    or missing note, or a keyboard anywhere else, stops it before anything is typed."""
    subprocess.run(["open", "-a", "Notes"], capture_output=True, timeout=30, check=False)
    end, notes = time.monotonic() + 20, None
    while notes is None and time.monotonic() < end:
        time.sleep(1)
        notes = next((w for w in mac._windows() if w["cls"] == "com.apple.Notes" and w["title"] == "Notes"), None)
    if notes is None:
        say("Notes: no window titled Notes showed (a welcome screen, maybe), so nothing was typed")
        return
    already = _notes_rows_naming(notes["pid"])
    if already:
        say(f"Notes: {already} rows already name the test note, so nothing was typed")
        return
    mac.activate(notes)
    time.sleep(1)
    if mac.foreground_window() != notes["id"]:
        say("Notes: its window didn't take the front, so nothing was typed")
        return
    mac.press_keys("cmd+n", notes)
    time.sleep(1.5)
    if not _notes_new_note_is_focused(notes["pid"]):
        say("Notes: Command+N didn't leave the keyboard in an empty note, so nothing was typed")
        return
    try:
        mac.text_to_clipboard(NOTE_TITLE)
        time.sleep(0.2)
        mac.press_paste(notes)
        time.sleep(0.5)
        mac.press_keys("enter", notes)
        time.sleep(0.8)
        mac.text_to_clipboard("\n".join(PARAS))  # the numbered lines, as the note's text
        time.sleep(0.2)
        mac.press_paste(notes)
        time.sleep(1.0)
        # no click (it could land in the list): Command+Up puts the cursor at the top instead
        notes_steps = ["cmd+up"] + [s for s in UNDER if s != "click"]
        done = _pastes(mac, notes, None, notes_steps, "cmd+down", say)
        time.sleep(2)
        say(f"Notes with cmd+down: {'all keys went in' if done else 'stopped early'}; {_read_order(mac, notes)}")
    finally:
        say(f"  Notes: test note deleted {_notes_delete(notes, say)}")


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
    if name == "chatstandin":
        probe_chatstandin(seconds)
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
             "locked": probe_locked, "covered": probe_covered, "pastekinds": probe_pastekinds,
             "pastekinds2": lambda s, n: probe_pastekinds(s, n, parts=("pages", "notes", "docs")),
             "pastekinds3": lambda s, n: probe_pastekinds(s, n, parts=("textedit", "word", "notes", "docs")),
             "pasteclean": probe_pasteclean, "notesclean": probe_notesclean,
             "pastenotes": lambda s, n: probe_pastekinds(s, n, parts=("notes",)), "tabs": probe_tabs,
             "survey": probe_survey, "ocrboxes": probe_ocrboxes, "pagecontrols": probe_pagecontrols,
             "answerchrome": probe_answerchrome, "clickkinds": probe_clickkinds,
             "boxfocus": probe_boxfocus, "answercli": probe_answercli}[name](say, seconds)
        except Exception:
            say("FAILED: " + traceback.format_exc())
            code = 1
        say("PROBE_DONE")
    return code
