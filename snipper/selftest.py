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
import json
import os
import re
import sys
import threading
import time
import tkinter as tk
import traceback
from datetime import datetime
from webbrowser import open as webbrowser_open

from . import answer, answeropts, askbox, asker, core, plat, ui
from .orb import DONE_MS, STOPPED_MS, Orb, overlaps

SECTIONS = ("base", "instance", "click", "shortcuts", "follow", "text", "source", "message", "pastekinds", "watch",
            "files", "answer", "history", "settings", "updates", "autostart", "panel")
NEW_COMBO = "ctrl+alt+shift+f3"  # what the shortcuts section moves "pick" to
SCREEN_AT_200 = (2560, 1440)  # a common laptop screen at 200 percent: the window must fit it
SMALL_MAC = (1280, 800)  # the smallest screen macOS 12 runs on, in points
TEST_HOTKEYS = {"pick": "ctrl+alt+shift+f6", "again": "ctrl+alt+shift+f7", "paste": "ctrl+alt+shift+f8",
                "panel": "ctrl+alt+shift+f9", "text": "ctrl+alt+shift+f10", "watch": "ctrl+alt+shift+f11",
                "answer": "ctrl+alt+shift+f2", "save": "ctrl+alt+shift+f4"}
HELD_COMBO = "ctrl+alt+shift+f5"  # a helper holds this one, to prove a taken combo is reported
OLD_MUTEX = "Local\\jack-magic-snipper"  # the personal tool this app grew from
WINDOWS = sys.platform == "win32"
TIME_LIMIT_S = 900  # measured: a full Windows run took 569 s (2026-12-09), the answer section about 170 of it


def long_idle():
    """The self-test's stand-in for idle_seconds: no one has touched the keyboard or mouse for a
    long time, so a person using this computer meanwhile never holds up a watch check. A check that
    needs someone typing swaps in its own."""
    return 1e6


def typing():
    """Someone pressed a key just now."""
    return 0.0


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
        self.pastes, self.enters, self.clicks, self.keys = [], [], [], []
        self.text.bind(plat.ui["paste_key"], self._paste)
        self.text.bind("<Return>", self._enter)
        self.text.bind("<Button-1>", lambda e: self.clicks.append((e.x_root, e.y_root)), add="+")
        recorder = f"SnipJackKeys{id(self)}"  # first in line, so it sees every key the box's own bindings get
        self.text.bind_class(recorder, "<KeyPress>", self._key)
        self.text.bindtags((recorder,) + self.text.bindtags())

    def _key(self, event):
        """Note each key that reaches the box as "mods+keysym" (ctrl, cmd, shift), modifiers alone left out."""
        if core.modifier_for_keysym(event.keysym) or event.keysym in ("Meta_L", "Meta_R", "Super_L", "Super_R"):
            return
        mods = [name for name, bit in (("ctrl", 0x4), ("cmd", 0x8 if plat.ui["hand_back"] else 0), ("shift", 0x1))
                if bit and event.state & bit]
        self.keys.append("+".join(mods + [event.keysym]))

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
        self.keys.clear()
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
        self.win.title("SnipJack self-test decoy")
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
        self.win.title("SnipJack self-test source")
        keep_on_top(self.win)
        self.win.geometry(geometry)
        self.label = tk.Label(self.win, text="Magic Snipper 123", font=(plat.ui["font"], 30), bg="white", fg="black")
        self.label.pack(fill="both", expand=True)

    def box(self):
        x, y = self.label.winfo_rootx(), self.label.winfo_rooty()
        return x, y, x + self.label.winfo_width(), y + self.label.winfo_height()

    def show(self, text, bg="white", fg="black"):
        self.label.config(text=text, bg=bg, fg=fg)


class Chat(Target):
    """A stand-in chat for Answer it: on Enter it takes the code from the message just pasted and
    a second later types what reply(code) gives, one chunk every 0.7 s, as a chat streams its
    answer. reply None: it never answers."""

    def __init__(self, root, geometry):
        super().__init__(root, "SnipJack self-test chat", geometry)
        # no caret: a chat's is in its message box, not after its reply, where OCR read "Green|" as "Greed"
        self.text.configure(font=(plat.ui["font"], 15), wrap="word", insertwidth=0)
        self.reply = None
        self.pending = []

    def _enter(self, event):
        super()._enter(event)
        said = " ".join(words for _when, words in self.pastes if words)
        codes = re.findall(r"the code ((?:[a-z0-9]-){3}[a-z0-9])", said)
        if codes and self.reply is not None:
            for index, chunk in enumerate(self.reply(codes[-1].replace("-", ""))):
                chunk = "\n" + chunk if index == 0 else chunk  # the reply starts a line of its own
                self.pending.append(self.win.after(1000 + 700 * index, lambda c=chunk: self.say(c)))
        return "break"

    def say(self, chunk):
        self.text.insert("end", chunk)
        self.text.see("end")

    def clear(self):
        for pending in self.pending:
            self.win.after_cancel(pending)
        self.pending.clear()
        super().clear()


class Survey:
    """A question for Answer it, in one of two forms. "drawn": three choices drawn as a circle and
    a word, which no accessibility tree shows (Tk has none on either OS), so Answer it reads them
    by OCR; a click on a row's words chooses it. "form": real Tk radio buttons, check boxes, a box
    to type in and a Submit button, which controls() reports as a page's tree would."""

    CHOICES = ("Red", "Blue", "Green")
    BOXES = ("Red", "Yes, sometimes", "Green")

    def __init__(self, root, geometry):
        self.win = tk.Toplevel(root)
        self.win.title("SnipJack self-test survey")
        keep_on_top(self.win)
        self.win.geometry(geometry)
        self.win.configure(bg="white")
        big, small = (plat.ui["font"], 20), (plat.ui["font"], 14)
        self.drawn = tk.Frame(self.win, bg="white", padx=24, pady=16)
        # a bar with no words over the choices, white until a check colors it: a page's countdown or
        # progress bar, which moves by itself and which OCR doesn't number
        self.bar = tk.Frame(self.drawn, bg="white", height=10)
        self.bar.pack(fill="x", pady=(0, 6))
        self.rows, self.chosen, self.clicks = {}, None, []
        for name in self.CHOICES:
            row = tk.Frame(self.drawn, bg="white")
            row.pack(anchor="w", pady=6)
            dot = tk.Canvas(row, width=24, height=24, bg="white", highlightthickness=0)
            dot.create_oval(3, 3, 21, 21, outline="#333333", width=2)
            dot.pack(side="left", padx=(0, 12))
            words = tk.Label(row, text=name, font=big, bg="white", fg="black")
            words.pack(side="left")
            # the whole row takes the click, the gap between circle and words too, as a page's label
            # does: an OCR click lands at the start of the words, give or take the reader's few pixels
            for part in (row, dot, words):
                part.bind("<Button-1>", lambda _e, n=name: self.choose(n))
            self.rows[name] = (dot, words)
        self.form = tk.Frame(self.win, bg="white", padx=24, pady=10)
        self.color = tk.StringVar(master=root, value="")
        self.radio_part = tk.Frame(self.form, bg="white")
        self.radio_part.pack(anchor="w", pady=(0, 10))
        self.radios = [tk.Radiobutton(self.radio_part, text=name, value=name, variable=self.color, font=small,
                                      bg="white") for name in self.CHOICES]
        self.check_part = tk.Frame(self.form, bg="white")
        self.check_part.pack(anchor="w", pady=(0, 10))
        self.ticks = {name: tk.BooleanVar(master=root, value=False) for name in self.BOXES}
        self.boxes = [tk.Checkbutton(self.check_part, text=name, variable=self.ticks[name], font=small, bg="white")
                      for name in self.BOXES]
        self.entry_part = tk.Frame(self.form, bg="white")
        self.entry_part.pack(anchor="w", pady=(0, 10))
        tk.Label(self.entry_part, text="Your answer", font=small, bg="white").pack(anchor="w")
        self.entry = tk.Entry(self.entry_part, font=small, width=26)
        self.entry.pack(anchor="w")
        self.keys = []  # each key that reached the box, so a typed answer can be told from a paste
        self.entry.bind("<KeyPress>", lambda e: self.keys.append(e.keysym))
        self.submits = []
        self.submit = tk.Button(self.form, text="Submit", font=small, command=lambda: self.submits.append(time.time()))
        self.submit.pack(anchor="w")
        for widget in (*self.radios, *self.boxes):
            widget.pack(anchor="w")

    def show(self, form):
        """Show "drawn" or "form", each choice clear, the box empty and no click counted."""
        (self.form if form == "drawn" else self.drawn).pack_forget()
        (self.drawn if form == "drawn" else self.form).pack(fill="both", expand=True)
        self.chosen = None
        self.clicks.clear()
        self.submits.clear()
        for name, (dot, words) in self.rows.items():
            dot.delete("chosen")
            words.configure(text=name)
        self.bar.configure(bg="white")
        self.color.set("")
        for tick in self.ticks.values():
            tick.set(False)
        self.entry.delete(0, "end")
        self.keys.clear()
        self.win.focus_set()

    def choose(self, name):
        self.clicks.append(name)
        self.chosen = name
        for other, (dot, _words) in self.rows.items():
            dot.delete("chosen")
            if other == name:
                dot.create_oval(8, 8, 16, 16, fill="#333333", outline="", tags="chosen")

    @staticmethod
    def rect(widget, pad=0):
        x, y = widget.winfo_rootx(), widget.winfo_rooty()
        return x - pad, y - pad, x + widget.winfo_width() + pad, y + widget.winfo_height() + pad

    def controls(self, _window):
        """What a page's tree would give for the form: every control, its state read from it."""
        made = [{"kind": "one", "label": r.cget("text"), "rect": self.rect(r), "group": "color",
                 "state": self.color.get() == r.cget("text")} for r in self.radios]
        made += [{"kind": "many", "label": b.cget("text"), "rect": self.rect(b), "group": None,
                  "state": self.ticks[b.cget("text")].get()} for b in self.boxes]
        made.append({"kind": "text", "label": "Your answer", "rect": self.rect(self.entry), "group": None,
                     "state": self.entry.get()})
        made.append({"kind": "button", "label": "Submit", "rect": self.rect(self.submit), "group": None,
                     "state": None})
        return made, []

    def one_question(self, window):
        """The tree of a page that holds only the color question and its Submit button."""
        made, captcha = self.controls(window)
        return [c for c in made if c["kind"] in ("one", "button")], captcha


def cli_standin(kind, reply):
    """app.asker_hook for a stand-in CLI: the run's own Ask (temp folder, pipes, no window, the
    reply read the CLI's way, the kill) with a system program in the CLI's place. reply: the JSON
    answer it gives (a dict), "unreadable" for a reply with no JSON answer, or None for one that
    takes 30 s, to be stopped; a list gives its replies one call at a time (the last one again
    after that). Claude's reply comes on stdout, as a stream-json result event; Codex's in the
    reply file, written here, as Codex writes it."""
    system = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
    replies = list(reply) if isinstance(reply, list) else None

    def argv(work):
        nonlocal reply
        if replies:
            reply = replies.pop(0) if len(replies) > 1 else replies[0]
        if reply is None:
            return [os.path.join(system, "PING.EXE"), "-n", "31", "127.0.0.1"] if WINDOWS else ["/bin/sleep", "30"]
        if kind == "codex":
            path = work / "reply.json"
            path.write_text("" if reply == "unreadable" else json.dumps(reply), encoding="utf-8")
        else:
            event = {"type": "result", "subtype": "success", "is_error": False}
            if reply != "unreadable":
                event["structured_output"] = reply
            path = work / "standin.jsonl"
            path.write_text(json.dumps(event) + "\n", encoding="utf-8")
        return [os.path.join(system, "findstr.exe"), "/R", "^", str(path)] if WINDOWS else ["/bin/cat", str(path)]
    return argv


SURVEY_QUESTIONS = {"radio": ("Never", "About once a week", "Every day", "Yes, sometimes several times an hour"),
                    "boxes": ("Slack", "Teams", "Word", "ChatGPT"), "typed": ("Your answer",), "unlabeled": ()}


def _question_area(page, window, labels):
    """An area round one survey.html question: the window's width, from just above its first
    control (room for the question's words) to just below its last. labels () means the radios
    with no name."""
    rects = [c["rect"] for c in page if c["kind"] in ("one", "many", "text")
             and (c["label"] in labels or (not labels and c["label"] == ""))]
    return window["rect"][0] + 12, min(r[1] for r in rects) - 45, window["rect"][2] - 40, max(r[3] for r in rects) + 12


def _pump_for(root):
    def pump(seconds, until=lambda: False):
        end = time.time() + seconds
        while time.time() < end and not until():
            root.update()
            time.sleep(0.02)
    return pump


def cli_on_page(root, app, window, say, backend):
    """Answer it end to end with the person's real CLI (backend "claude" or "codex") on
    tests/debugging/survey.html open in window: the app's own run, no chat window. For each of the
    five steps say gets `<backend> q<n> expected=<what the CLI chose> got=<what the page's tree
    shows now> ok=<True|False> secs=<press to done>`. Real clicks and keys go into the browser.
    Returns [(ok, seconds)]."""
    pump = _pump_for(root)
    plat.activate(window)
    pump(0.5)
    page, _captcha = plat.page_controls(window, hold=True)
    say(f"page: {len(page)} controls")
    out = []
    steps = (("radio", SURVEY_QUESTIONS["radio"], False), ("boxes", SURVEY_QUESTIONS["boxes"], False),
             ("typed", SURVEY_QUESTIONS["typed"], True), ("unlabeled", SURVEY_QUESTIONS["unlabeled"], False),
             ("submit", SURVEY_QUESTIONS["radio"], True))
    try:
        for number, (name, labels, submit) in enumerate(steps, 1):
            area = _question_area(page, window, labels)
            app.trace.pop("answer_got", None)
            app.save(answer=dict(app.settings()["answer"], submit=submit, backend=backend, prompt=False,
                                 instruction="", recent={}),
                     source={"kind": "area"}, box=list(area), spot=None, target=None)
            started = time.monotonic()
            app.run("answer")
            pump(60, until=lambda: app.answering is None)
            seconds = time.monotonic() - started
            if app.answering is not None:
                app.answering.stop()
                pump(1)
            plat.activate(window)
            pump(0.4)
            now, _ = plat.page_controls(window, hold=True)  # the run let go of it: the tree's live only held
            marks = answer.number_marks(answer.in_area(now, area))
            got = app.trace.get("answer_got") or {}
            if got.get("text") is not None:
                expected, shown = got["text"], next((m["state"] for m in marks if m["kind"] == "text"), None)
            else:
                expected = sorted(got.get("numbers") or [])
                shown = sorted(m["number"] for m in marks if m["kind"] in ("one", "many") and m["state"] is True)
            ok = bool(got) and expected == shown and "Pressed" not in app.status.get()
            say(f"{backend} q{number} expected={expected!r} got={shown!r} ok={ok} secs={seconds:.1f}"
                + ("" if ok else f"  status: {app.status.get()}"))
            out.append((ok, seconds))
    finally:
        plat.release_pages()
    return out


def answer_on_page(root, app, window, say, chat=None):
    """Answer it end to end on the tree path: tests/debugging/survey.html open in window (a
    browser's), the app's own run, a stand-in chat answering (chat: one in another process, with
    Chat's reply, clear and spot; None makes a Chat here). Real clicks and keys go into the
    browser. say(line) gets a RESULT line for each question, confirmed through the page's tree.
    The debugging probe on Windows and the Mac probe answerchrome both run this. Returns how many
    of the five came out right."""
    def pump(seconds, until=lambda: False):
        end = time.time() + seconds
        while time.time() < end and not until():
            root.update()
            time.sleep(0.02)

    own = chat is None
    if own:
        chat = Chat(root, f"640x520+{max(0, plat.primary_size()[0] - 660)}+120")
    try:
        plat.activate(window)
        pump(0.5)
        page, _captcha = plat.page_controls(window, hold=True)
        say(f"page: {len(page)} controls")
        right = 0

        def area_of(labels):
            return _question_area(page, window, labels)

        def ask(name, labels, reply, submit=False):
            chat.clear()
            chat.reply = reply
            app.save(answer=dict(app.settings()["answer"], submit=submit, backend="chat"), source={"kind": "area"},
                     box=list(area_of(labels)))
            app.remember_spot(chat.spot())
            app.run("answer")
            pump(60, until=lambda: app.answering is None)
            if app.answering is not None:
                app.answering.stop()
                pump(1)
            plat.activate(window)
            pump(0.4)
            now, _ = plat.page_controls(window, hold=True)  # the run let go of it: the tree's live only held
            say(f"{name}: {app.status.get()}")
            return {c["label"]: c["state"] for c in now if c["kind"] in ("one", "many", "text")}, now

        app.confirm = lambda question: True  # the stand-in chat isn't an AI chat it knows

        def result(words, ok, detail=""):
            say(f"RESULT {words}: {ok} {detail}".rstrip())
            return int(bool(ok))

        state, _ = ask("radio", SURVEY_QUESTIONS["radio"], lambda code: ["Thinking about it.\n", f"{code} 3 | Every day"])
        right += result("radio: Every day chosen, nothing else", state.get("Every day") is True
                        and state.get("Never") is False)
        state, _ = ask("boxes", SURVEY_QUESTIONS["boxes"], lambda code: [f"{code} 1, 4 | Slack, ChatGPT"])
        right += result("boxes: Slack and ChatGPT checked, Teams and Word not",
                        [state.get(n) for n in ("Slack", "Teams", "Word", "ChatGPT")] == [True, False, False, True])
        state, _ = ask("typed", SURVEY_QUESTIONS["typed"], lambda code: [f"{code} 1: a hotkey for ", f"the last area {code}"],
                       submit=True)
        right += result("typed: the box holds the text, no Submit", state.get("Your answer") == "a hotkey for the last area"
                        and "Pressed" not in app.status.get(), repr(state.get("Your answer")))
        _state, now = ask("unlabeled", SURVEY_QUESTIONS["unlabeled"], lambda code: [f"{code} 2 | Somewhat disagree"])
        bare = [c["state"] for c in now if c["kind"] == "one" and c["label"] == ""]
        right += result("unlabeled: the second one chosen, by its words read beside it", bare == [False, True], bare)
        ask("submit", SURVEY_QUESTIONS["radio"], lambda code: [f"{code} 1 | Never"], submit=True)
        right += result("submit: with the setting on, not pressed while the page's other questions are outside the area",
                        app.status.get().startswith("Picked 1, Never. Submit wasn't pressed: the page has"),
                        app.status.get())
        return right
    finally:
        plat.release_pages()
        app.confirm = app._ask
        if own:
            chat.win.destroy()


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
            print(f"FAIL {name} ({detail}) [status line: {self.app.status.get()!r}]", flush=True)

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

    def flat_widgets(self, win, part):
        """The widgets in part (a frame of win) that should show something but are one flat color in
        a picture of the screen: words, a picture, a drawing, a text box, a number box or a check
        box. Tk on a Mac can leave a widget undrawn while every value in it is right, which no other
        check sees. Raises core.PermissionNeeded("screen") on a Mac without Screen Recording."""
        from tkinter import ttk
        covering = [h.win for h in (self.source, self.target) if h is not None and h.win.winfo_viewable()]
        for helper in covering:  # kept on top, so they'd be in the picture
            helper.withdraw()
        try:
            win.lift()  # on Windows lift alone leaves it under whatever app has the front
            plat.activate({"id": plat.tk_window_id(win), "pid": os.getpid()})
            self.pump(0.4)
            left, top, width = win.winfo_rootx(), win.winfo_rooty(), win.winfo_width()
            picture = plat.grab((left, top, left + width, top + win.winfo_height())).convert("RGB")
        finally:
            for helper in covering:
                helper.deiconify()
        scale = picture.width / width  # a Mac gives pixels, two to a point on a Retina screen
        flat = []
        for widget in [part, *ui.descendants(part)]:
            if isinstance(widget, tk.Label):
                if not (str(widget.cget("text")).strip() or widget.cget("image")):
                    continue
            elif isinstance(widget, tk.Canvas):  # a button is one too
                if not widget.find_all():
                    continue
            elif not isinstance(widget, (ttk.Entry, ttk.Spinbox, ttk.Checkbutton)):
                continue
            x, y = widget.winfo_rootx() - left, widget.winfo_rooty() - top
            w, h = widget.winfo_width(), widget.winfo_height()
            off_screen = (left + x + w > self.root.winfo_screenwidth()
                          or top + y + h > self.root.winfo_screenheight())  # the picture is black there
            if not widget.winfo_viewable() or w < 4 or h < 4 or off_screen:
                continue
            # a box's border is its outermost pixel (all an empty text box shows), so it's kept; words
            # lose a pixel all round, so no neighbor's edge gets in; a button loses its edge and its
            # ring, which show without its words
            inset = 1 if isinstance(widget, tk.Label) else widget.face.inset if isinstance(widget, ui.Button) else 0
            box = tuple(round(v * scale) for v in (x + inset, y + inset, x + w - inset, y + h - inset))
            if picture.crop(box).getcolors(1) is not None:  # None: more than one color
                words = (widget.text if isinstance(widget, ui.Button) else widget.cget("text")
                         if isinstance(widget, (tk.Label, ttk.Checkbutton)) else None)
                flat.append(widget.winfo_class() if words is None else f"{type(widget).__name__} {str(words)[:30]!r}")
        return flat

    def window_shot(self, suffix, win):
        left, top = win.winfo_rootx() - 8, win.winfo_rooty() - 32
        self.shot(suffix, (left, top, left + win.winfo_width() + 16, top + win.winfo_height() + 40))

    def note_shot(self, suffix):
        """A picture of the corner of the main display where a note by the menu shows: top right,
        under the menu bar, on a Mac; bottom right, above the taskbar, on Windows."""
        scale = plat.system_dpi() / plat.ui["base_dpi"] if plat.ui["display_scaling"] else 1.0
        self.shot(suffix, core.note_area(plat.ui["note_corner"], plat.primary_size(), scale))

    def set_paste(self, **changes):
        """What a paste does: the defaults (Send it, the picture, Enter after a second) with changes."""
        self.app.save(paste=core.paste_settings(dict(core.default_paste(), **changes)))

    def ensure_target(self):
        if self.target is None:
            self.target = Target(self.root, "SnipJack self-test target", "760x300+300+500")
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

    def press_snip_button(self, text):
        self.app.show_panel()
        self.app.notebook.select(0)
        self.pump(0.2)
        next(w for w in ui.descendants(self.app.panel)
             if isinstance(w, ui.Button) and w.text == text).invoke()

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
        app.idle = long_idle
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
                        app.idle = long_idle
        finally:
            self.clean_up(saved_text)
            watchdog.cancel()
        if hasattr(plat, "autostart_enabled") and plat.autostart_enabled(app.names["autostart"]):
            plat.autostart(False, app.names["autostart"])
            self.check("the self-test left no sign-in entry behind", False, app.names["autostart"])
        if "fail" in self.results:
            self.print_log_errors()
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

    def print_log_errors(self, most=40):
        """After a failed check, the errors this run logged, so a FAIL comes with its traceback."""
        try:
            lines = (self.app.folder / core.LOG_FILE).read_text(encoding="utf-8").splitlines()
        except OSError:
            return
        start = next((i for i, line in enumerate(lines) if "Traceback" in line), 0)
        if lines[start:]:
            print("LOG " + "\nLOG ".join(lines[start:][-most:]), flush=True)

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
        # a box on the main monitor (its top-left is 0, 0): the overlay spans every monitor's
        # bounding box, and a corner of that can be on no monitor at all
        app.canvas.event_generate("<ButtonPress-1>", x=200 - vx, y=150 - vy, sendevent=True)
        app.canvas.event_generate("<Motion>", x=400 - vx, y=300 - vy, sendevent=True)
        app.canvas.event_generate("<ButtonRelease-1>", x=520 - vx, y=390 - vy, sendevent=True)
        pump(0.2)
        expected = (200, 150, 520, 390)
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
        check("...and ticks off the second of the first steps, after the pick",
              [done for _text, done in app.guide_steps()] == [True, True, False], app.guide_steps(), needs=both)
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
        check("...and the first steps are done", app.guide_steps() == [], app.guide_steps(), needs=both)

        self.set_paste(kind="send", wait=0.4)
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
        app.run("panel")
        pump(0.3)
        check("the SnipJack window opens", app.panel is not None and app.panel.state() == "normal")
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
        """The click lands on the spot even while the real mouse is moved, a paste whose window lost
        the front sends nothing, and this app's window, hidden for a paste that lands, returns."""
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
        self.set_paste(kind="plain")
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
                    rounds.append((app.trace.get("click"), list(witness.presses), app.status.get()))
        finally:
            jiggling.clear()
            mover.join(1)
        check(names[0], all(point is not None and got == [point] for point, got, _said in rounds), rounds,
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

        # this app's window, open right over the paste spot, steps aside for the paste and returns
        target.clear()
        app.show_panel()
        where = app.panel.geometry().split("+", 1)[1]
        sx, sy = target.spot()
        app.panel.geometry(f"+{max(0, sx - 120)}+{max(0, sy - 80)}")
        pump(0.5)
        app.hotkeys.fake("paste")
        pump(0.3)
        self.wait_idle()
        check("a shortcut paste lands and restores the panel that covered the spot",
              len(target.pastes) == 1 and app.trace.get("panel_aside") and app.panel.state() == "normal",
              (target.pastes, app.panel.state(), app.status.get(), app.trace))
        target.clear()
        self.press_snip_button("Copy and paste now")
        self.wait_idle()
        check("the paste button brings the panel back after pasting over its spot",
              len(target.pastes) == 1 and app.trace.get("panel_aside") and app.panel.state() == "normal",
              (target.pastes, app.panel.state(), app.status.get(), app.trace))
        app.panel.withdraw()
        app.panel.geometry(f"+{where}")
        decoy.win.destroy()

    def section_follow(self):
        """The paste spot follows its window when it moves and grows, minimizes, or closes and opens again."""
        app, check, pump = self.app, self.check, self.pump
        source = self.ensure_source()
        target = self.ensure_target()
        target.win.geometry("760x300+300+500")
        pump(0.4)
        self.aim(box=source.box())
        self.set_paste(kind="plain")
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

        # a browser window's title is its current tab: a paste from the shortcut keeps going to the
        # same window whatever its title says now (only a watch insists on the title)
        target.clear()
        picked_title = target.win.title()
        target.win.title("Another tab - SnipJack self-test")
        pump(0.4)
        app.hotkeys.fake("paste")
        pump(0.3)
        self.wait_idle()
        check("...and after its title changes (another tab), the paste still goes to that window",
              target.pastes and app.trace.get("click") == target.spot(),
              (target.pastes, app.trace.get("click"), target.spot(), app.status.get()), needs=both)
        target.win.title(picked_title)
        pump(0.3)

        # but with what it copies in that same window, a new title is another tab showing in it: the
        # tab the spot was picked in isn't showing, and a click would land in the one that is
        target.clear()
        x, y = target.win.winfo_rootx(), target.win.winfo_rooty()
        inside = [x + 360, y + 120, x + 560, y + 220]  # in its text box, clear of the spot
        app.save(box=inside)
        target.win.title("Another tab - SnipJack self-test")
        pump(0.4)
        app.hotkeys.fake("paste")
        pump(0.3)
        self.wait_idle()
        said = core.other_tab_message(app.settings()["target"])
        check("...but when what it copies is in that same window, a new title (another tab) pastes nothing and says why",
              not target.pastes and not target.clicks and app.status.get() == said
              and app.settings()["source"]["kind"] == "area" and app.saved_box() == tuple(inside),
              (target.pastes, target.clicks, app.status.get(), app.settings()["source"], app.saved_box()),
              needs=both)
        app.start_watch()
        pump(0.3)
        check("...and a watch won't start there either, and says why",
              not app.watching and app.status.get() == core.other_tab_message(app.settings()["target"], lead="Can't watch"),
              (app.watching, app.status.get()), needs=both)
        if app.watching:
            app.stop_watch("Stopped watching.")
        target.win.title(picked_title)
        pump(0.3)
        self.aim(box=source.box())  # the alert brought the window back; the spot and area as before
        target.text.focus_set()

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
        self.target = target = Target(self.root, "SnipJack self-test target", "700x280+420+620")
        pump(0.6)
        target.text.focus_set()
        app.hotkeys.fake("paste")
        pump(0.3)
        self.wait_idle()
        check("...and when it's closed and opened again, the new one is found by app, class and title",
              target.pastes and app.trace.get("click") == target.spot(),
              (target.pastes, app.trace.get("click"), target.spot(), app.status.get()), needs=both)

        other = Target(self.root, "SnipJack self-test, another window", "700x280+460+560")
        self.helpers.append(other.win)
        pump(0.5)
        gone = app.settings()["target"]
        target.win.destroy()
        self.target = None
        pump(0.4)
        if app.panel is not None:
            plat.withdraw_now(app.panel)
        app.notes_said.clear()
        other.text.focus_set()
        app.hotkeys.fake("paste")
        pump(0.3)
        self.wait_idle()
        pump(0.5)
        check("a paste whose window is gone refuses, rather than paste into another window of that app",
              not other.pastes and app.status.get() == core.not_open_message(gone),
              (other.pastes, app.status.get()), needs=both)
        check("...from a shortcut with the window shut, it stays shut and a note by the menu says why",
              (app.panel is None or app.panel.state() == "withdrawn") and app.notes_said == [core.not_open_message(gone)],
              (app.panel and app.panel.state(), app.notes_said), needs=both)
        other.win.destroy()

        # A Mac reports a panel or launcher floating over the ordinary windows with its layer, and
        # find_window only searches layer 0, so a spot on one is refused. Windows has no layers,
        # so the check stands one in for window_at.
        from .app import FLOATING_SPOT
        before = (app.settings()["spot"], app.settings()["target"])
        real_window_at = plat.window_at
        plat.window_at = lambda x, y: {"exe": "Floater", "cls": "com.example.floater", "title": "Floating",
                                       "rect": (x - 5, y - 5, x + 5, y + 5), "id": 4242, "layer": 3}
        try:
            app._save_spot((400, 300))
        finally:
            plat.window_at = real_window_at
        after = (app.settings()["spot"], app.settings()["target"])
        check("a spot on a window floating over the others is refused, and the old spot stays",
              app.status.get() == FLOATING_SPOT and after == before, (app.status.get(), before, after))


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
        self.wait_idle(15)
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
        self.wait_idle(15)
        got = plat.clipboard_text() or ""
        check("...lines come out top to bottom", [" ".join(line.split()) for line in got.splitlines()]
              == ["First line", "Second line 42"], got, needs=screen)
        source.show("")
        pump(0.4)
        app.run("text")
        self.wait_idle(15)
        check("an area with no words says so and leaves the clipboard alone",
              app.status.get() == "No text found." and plat.clipboard_text() == got,
              (app.status.get(), plat.clipboard_text()), needs=screen)
        # each one Windows' reader gets nothing from as it is; the cleaned-up views read it
        for what, fg, bg in (("faint gray on gray", "#a8a8a8", "#b8b8b8"), ("dim text on dark", "#3a3a3a", "#202020"),
                             ("red on green of the same brightness", "#d05050", "#4a9a4a")):
            source.show("Magic Snipper 123", bg=bg, fg=fg)
            pump(0.4)
            plat.clear_clipboard()
            app.run("text")
            self.wait_idle(15)
            got = plat.clipboard_text() or ""
            check(f"Copy as text reads {what}", " ".join(got.split()) == "Magic Snipper 123",
                  (got, app.status.get()), needs=screen)
        source.show("Magic Snipper 123")

    def section_source(self):
        """The picker picks a window with a click and a whole screen with S. A picked window is
        copied as itself, by Copy again, Copy as text and Watch, even while another window covers
        all of it; a minimized one says so; and it won't watch the window it pastes into."""
        from PIL import Image
        app, check, pump = self.app, self.check, self.pump
        screen, both = ("screen",), ("screen", "access")
        kept = {key: app.settings()[key] for key in ("box", "source", "spot", "target", "paste", "message", "watch")}
        source = self.ensure_source()
        source.show("Magic Snipper 123")
        self.to_front(source.win)
        pump(0.4)
        source_id = plat.tk_window_id(source.win)
        sx, sy = source.win.winfo_rootx(), source.win.winfo_rooty()
        cover, home = None, source.win.geometry()

        def newest(before):
            """The newest clip's size and the words in it, when there's a new one."""
            stems = core.list_history(app.history_dir)
            if not stems or stems == before:
                return None, ""
            with Image.open(app.history_dir / f"{stems[0]}.png") as picture:
                return picture.size, " ".join(core.read_best(picture.convert("RGB"), plat.ocr).split())
        try:
            app.run("pick")
            pump(2, until=lambda: app.canvas is not None)
            pump(0.3)
            vx, vy = app.canvas_origin
            for event in ("<Motion>", "<ButtonPress-1>", "<ButtonRelease-1>"):
                app.canvas.event_generate(event, x=sx + 30 - vx, y=sy + 60 - vy, sendevent=True)
            pump(3, until=lambda: not app.picking)
            saved = app.settings()["source"]
            check("a click in the picker picks the window under it, and copies it",
                  saved["kind"] == "window" and saved["window"]["id"] == source_id
                  and app.status.get().startswith("Window picked and copied: ") and plat.clipboard_image_size(),
                  (saved, app.status.get()), needs=screen)

            cover = tk.Toplevel(self.root)
            cover.title("SnipJack self-test cover")
            keep_on_top(cover)
            cover.geometry(f"{source.win.winfo_width() + 80}x{source.win.winfo_height() + 120}+{sx - 40}+{sy - 60}")
            tk.Label(cover, text="COVER WINDOW", font=(plat.ui["font"], 30), bg="#ffe9a8").pack(fill="both", expand=True)
            self.helpers.append(cover)
            self.to_front(cover)
            pump(0.6)
            under = plat.window_at(sx + 30, sy + 60)
            check("the cover window is over all of the source window", under is not None and under["id"] != source_id,
                  under, needs=screen)
            before = core.list_history(app.history_dir)
            app.hotkeys.fake("again")
            pump(0.3)
            self.wait_idle(6)
            _size, words = newest(before)
            check("Copy again copies the picked window as itself while another window covers it",
                  "Magic Snipper 123" in words and "COVER" not in words, (words, app.status.get()), needs=screen)
            plat.clear_clipboard()
            app.hotkeys.fake("text")
            pump(0.3)
            self.wait_idle(15)
            got = " ".join((plat.clipboard_text() or "").split())
            check("Copy as text reads the picked window while another window covers it",
                  "Magic Snipper 123" in got and "COVER" not in got, (got, app.status.get()), needs=screen)

            target = self.ensure_target()
            self.aim()
            self.set_paste(kind="plain")
            app.save(message="", watch={"interval": 1, "cooldown": 30, "threshold": 0.02, "max_sends": 100})
            target.clear()
            before = core.list_history(app.history_dir)
            app.hotkeys.fake("paste")
            pump(0.3)
            self.wait_idle(6)
            _size, words = newest(before)
            check("Copy and paste now pastes the picked window as itself while another window covers it",
                  len(target.pastes) == 1 and "Magic Snipper 123" in words and "COVER" not in words,
                  (target.pastes, words, app.status.get()), needs=both)
            target.clear()
            app.hotkeys.fake("watch")
            pump(1, until=lambda: app.watching)
            pump(1.4)  # its first look sets the starting point
            source.show("Changed under the cover", bg="#d6ffd6")
            pump(6, until=lambda: app.watch_sent >= 1 and not app.busy)
            check("Watch sends a change in the picked window while another window covers it",
                  app.watch_sent == 1 and len(target.pastes) == 1,
                  (app.watching, app.watch_sent, target.pastes, app.status.get()), needs=both)
            if app.watching:
                app.hotkeys.fake("watch")
                pump(1, until=lambda: not app.watching)
            source.show("Magic Snipper 123")
            cover.destroy()
            self.helpers.remove(cover)
            cover = None
            pump(0.3)

            source.win.iconify()
            pump(0.8)
            app.hotkeys.fake("again")
            pump(0.5)
            check("a minimized window it copies says so, and nothing is copied",
                  app.status.get().startswith("Didn't copy: the ") and " is minimized" in app.status.get(),
                  app.status.get())
            source.win.deiconify()
            self.to_front(source.win)
            pump(0.5)
            app.remember_spot((sx + 30, sy + 60))
            app.hotkeys.fake("watch")
            pump(0.5)
            check("it won't watch the window it pastes into",
                  not app.watching and app.status.get().startswith("Can't watch: the window it copies is the one it "),
                  app.status.get(), needs=screen)

            source.win.geometry(f"560x220+{sx - 120}+{sy + 40}")
            pump(0.6)
            frame = next((w["rect"] for w in plat.windows_front_to_back() if w["id"] == source_id), None)
            before = core.list_history(app.history_dir)
            app.hotkeys.fake("again")
            pump(0.3)
            self.wait_idle(6)
            size, words = newest(before)
            check("a picked window that moved and changed size is copied where it is now, all of it",
                  frame is not None and size == self.pixels(frame) and "Magic Snipper 123" in words,
                  (frame, size, words, app.status.get()), needs=screen)
            source.win.geometry(home)
            pump(0.4)

            app.run("pick")
            pump(2, until=lambda: app.canvas is not None)
            pump(0.3)
            app.canvas.winfo_toplevel().event_generate("<KeyPress-s>", sendevent=True)
            pump(2, until=lambda: not app.picking)
            saved = app.settings()["source"]
            check("S in the picker picks the whole screen under the mouse, and copies it",
                  saved["kind"] == "screen" and app.status.get() == "Screen picked and copied.",
                  (saved, app.status.get()), needs=screen)

            self.aim()
            app.save(source={"kind": "screen", "screen": {"rect": list(core.screen_under(plat.monitors(),
                                                                                          *target.spot()))}})
            app.hotkeys.fake("watch")
            pump(0.5)
            check("it won't watch a whole screen the window it pastes into is on",
                  not app.watching and app.status.get().startswith(
                      "Can't watch: the window it pastes into is on the screen it copies"), app.status.get(),
                  needs=screen)
        finally:
            if app.watching:
                app.stop_watch("Stopped watching.")
            if cover is not None:
                cover.destroy()
                self.helpers.remove(cover)
            if source.win.state() == "iconic":
                source.win.deiconify()
            source.win.geometry(home)
            source.show("Magic Snipper 123")
            app.save(**kept)
            pump(0.3)

    def section_message(self):
        """A message typed in the window goes in after the picture, then Enter, then the picture
        goes back on the clipboard."""
        app, check, pump = self.app, self.check, self.pump
        source = self.ensure_source()
        target = self.ensure_target()
        self.aim(box=source.box())
        self.set_paste(kind="send", wait=0.3)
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
        sent = app.trace  # when the app sent each key: the target's own clock adds how long it took to handle each
        check("...then Enter, after the wait",
              len(target.enters) == 1 and len(pastes) == 2 and "enter" in sent and "message" in sent
              and sent["enter"] - sent["message"] >= 0.29, (target.enters, pastes, sent), needs=both)
        check("...and the picture is back on the clipboard afterwards",
              plat.clipboard_image_size() == self.pixels(source.box()) and plat.clipboard_text() is None,
              (plat.clipboard_image_size(), plat.clipboard_text()), needs=both)

        real_text_to_clipboard = plat.text_to_clipboard

        def busy_clipboard(_text):
            raise OSError("the clipboard stayed busy")
        target.clear()
        target.text.focus_set()
        plat.text_to_clipboard = busy_clipboard
        try:
            app.hotkeys.fake("paste")
            pump(0.3)
            self.wait_idle(6)
        finally:
            plat.text_to_clipboard = real_text_to_clipboard
        failed_status, failed_pastes = app.status.get(), list(target.pastes)
        target.clear()
        app.hotkeys.fake("paste")
        pump(0.3)
        self.wait_idle(6)
        check("a clipboard that fails in the middle of a paste ends it in plain words, and the next paste works",
              failed_status.startswith("Pasted the picture into ") and failed_status.endswith(
                  "but the clipboard was busy, so the message and Enter were skipped.")
              and len(failed_pastes) == 1 and not app.busy and len(target.pastes) == 2 and len(target.enters) == 1,
              (failed_status, failed_pastes, app.busy, target.pastes), needs=both)
        app.message_var.set("")
        app.save_message()
        self.set_paste(kind="plain")

    def section_pastekinds(self):
        """Each paste choice sends its keys in its order to the test's own window: Add it under the
        last one goes to the end, pastes, puts the message on the next line and starts a new line;
        a send key and a message above the picture; Keep my cursor never clicks; pasting the words
        puts in the text it reads, and nothing when there's none; Go back returns the keyboard."""
        app, check, pump = self.app, self.check, self.pump
        both = ("screen", "access")
        mod = "cmd" if plat.ui["hand_back"] else "ctrl"
        paste = f"{mod}+v"
        source = self.ensure_source()
        target = self.ensure_target()
        source.show("Magic Snipper 123", bg="white")
        self.aim(box=source.box())

        def run():
            target.clear()
            target.text.focus_set()
            app.hotkeys.fake("paste")
            pump(0.3)
            self.wait_idle(8)

        try:
            app.save(message="caption")
            self.set_paste(kind="under")
            run()
            end = "cmd+Down" if plat.ui["hand_back"] else "ctrl+End"
            check("Add it under the last one goes to the end, pastes, puts the message on the next line, then a new line",
                  target.keys == [end, paste, "shift+Return", paste, "Return"]
                  and [p[1] for p in target.pastes] == [None, "caption"], (target.keys, target.pastes), needs=both)

            send = f"{mod}+Return"
            self.set_paste(kind="send", wait=0.2, send_key=send.replace("Return", "enter"), message_at="above")
            run()
            check("a message above the picture, then the send key set under Advanced",
                  target.keys == [paste, "shift+Return", paste, send]
                  and [p[1] for p in target.pastes] == ["caption", None], (target.keys, target.pastes), needs=both)

            app.save(message="")
            self.set_paste(kind="plain", keep_cursor=True)
            run()
            check("Keep my cursor pastes where the cursor is, with no click",
                  len(target.pastes) == 1 and not target.clicks and "click_at" not in app.trace,
                  (target.pastes, target.clicks, app.trace), needs=both)

            self.set_paste(kind="plain", what="words")
            run()
            check("pasting the words puts in the text it reads",
                  len(target.pastes) == 1 and "Magic Snipper" in (target.pastes[0][1] or ""), target.pastes, needs=both)
            source.show("", bg="white")
            pump(0.3)
            run()
            check("...and pastes nothing when there's no text to read, and says so",
                  not target.pastes and app.status.get().startswith("Didn't paste: no words"),
                  (target.pastes, app.status.get()), needs=both)
            source.show("Magic Snipper 123", bg="white")

            decoy = Decoy(self.root, f"300x200+{self.right_x(300)}+500")
            self.helpers.append(decoy.win)
            self.set_paste(kind="plain", go_back=True)
            target.clear()
            self.to_front(decoy.win)
            decoy.win.focus_force()
            pump(0.4)
            front = plat.foreground_window()
            app.hotkeys.fake("paste")
            pump(0.3)
            self.wait_idle(8)
            pump(0.5)
            check("Go back gives the keyboard back to the window that had it",
                  len(target.pastes) == 1 and front == plat.tk_window_id(decoy.win) == plat.foreground_window(),
                  (target.pastes, front, plat.foreground_window()), needs=both)
            decoy.win.destroy()  # on Windows it stays on top, over the window the panel section looks at

            self.set_paste(kind="plain")
            app.open_advanced()
            pump(0.5)
            shown = app.advanced_win is not None and app.advanced_win.state() == "normal"
            app.what_var.set("both")
            app.width_var.set("50")
            app.keep_cursor_var.set(True)
            app.save_advanced()
            saved = app.options()
            app.reset_advanced()
            reset = app.options()
            app.advanced_win.withdraw()
            check("the Advanced paste settings window opens, saves its fields (a width under 100 counts as 100) "
                  "and Reset puts them back", shown and saved["what"] == "both" and saved["max_width"] == 100
                  and saved["keep_cursor"] and reset == dict(core.default_paste(), kind="plain"), (shown, saved, reset))
        finally:
            app.save(message="")
            self.set_paste(kind="plain")

    def section_watch(self):
        """Watch sends once per change, never during the wait between sends, never for an unchanged
        area, never while the window it pastes into covers the area or someone is typing; gives the
        keyboard back after a send; takes on a rename its own send caused but stops at any other;
        skips Enter when someone uses the keyboard after a send starts; stops after its most sends
        and when the window it pastes into is gone; and its numbers have floors."""
        app, check, pump = self.app, self.check, self.pump
        screen, both = ("screen",), ("screen", "access")
        names = ("watching an unchanged area sends nothing",
                 "...the tray icon gets a red dot and its tooltip says watching",
                 "a change is sent once, after it holds for one more look",
                 "...and the status line counts it",
                 "a second change during the wait between sends isn't sent yet",
                 "...and goes, once, when the wait is over",
                 "...and the keyboard goes back to the window that had it before the send",
                 "watch starts, then pauses, while the window it pastes into covers the area, and sends once it doesn't",
                 "watch waits while someone is typing, then sends the change once",
                 "a rename right after its own send (a chat naming itself) is taken on, and watching goes on",
                 "Enter is skipped when someone uses the keyboard or mouse after the send starts",
                 "watch stops when the window it pastes into changes title, and says to what",
                 "watch stops by itself after its most sends, and says so",
                 "when the window it pastes into is gone, watching stops and says so",
                 "Add it under the last one keeps its new line when someone uses the keyboard during a send")
        source = self.ensure_source()
        target = self.ensure_target()
        source.show("Watch me", bg="white")
        self.to_front(source.win)
        pump(0.3)
        self.aim(box=source.box())
        title = target.win.title()
        saved_target = app.settings()["target"]
        self.set_paste(kind="plain")
        app.save(message="", watch={"interval": 1, "cooldown": 30, "threshold": 0.02, "max_sends": 100})
        now = [1000.0]
        app.clock = lambda: now[0]  # the wait between sends runs on this clock
        target.clear()
        target.text.focus_set()
        decoy = Decoy(self.root, f"300x200+{self.right_x(300)}+500")
        self.helpers.append(decoy.win)
        shades = iter(("#ffd6d6", "#d6ffd6", "#d6d6ff", "#fff0c0", "#e0c0ff", "#c0fff0", "#ffc0e0", "#f0f0a0",
                       "#c0e0ff", "#ffe0c0"))

        def change(text):
            source.show(text, bg=next(shades))

        def sends(count, seconds=6.0):
            pump(seconds, until=lambda: app.watch_sent >= count and not app.busy)
            pump(0.9)  # past the look that takes what the area shows after a send as its new starting point

        def start():
            app.hotkeys.fake("watch")
            pump(1, until=lambda: app.watching)
            pump(1.4)  # its first look sets the starting point
            return app.watching

        def stop():
            if app.watching:
                app.hotkeys.fake("watch")
                pump(1, until=lambda: not app.watching)

        watch_icon, plain_icon = str(plat.make_icon(app.folder, watching=True)), str(app.icon)
        try:
            if not start():
                for name in names:
                    check(name, False, app.status.get(), needs=screen)
                return
            pump(1.2)
            dotted = app.tray is not None and app.tray.icon == watch_icon
            check(names[0], app.watching and app.watch_sent == 0 and not target.pastes,
                  (app.watching, app.watch_sent, target.pastes, app.status.get()), needs=screen)
            check(names[1], dotted and "watching" in app.tray.tooltip,
                  (app.tray.icon, app.tray.tooltip) if app.tray else None, needs=screen)

            change("Changed once")
            sends(1)
            pump(1.2)
            check(names[2], app.watch_sent == 1 and len(target.pastes) == 1,
                  (app.watch_sent, target.pastes, app.status.get()), needs=both)
            check(names[3], app.status.get().startswith("Watching: 1 sent, last at "), app.status.get(), needs=both)

            change("Changed twice")
            pump(2.6)
            check(names[4], app.watch_sent == 1 and len(target.pastes) == 1, (app.watch_sent, target.pastes),
                  needs=both)
            now[0] += 30
            sends(2)
            check(names[5], app.watch_sent == 2 and len(target.pastes) == 2, (app.watch_sent, target.pastes),
                  needs=both)

            decoy.win.focus_force()  # someone is working in another window when the next send goes
            pump(0.3)
            front = plat.foreground_window()
            now[0] += 30
            change("Changed while someone works elsewhere")
            sends(3)
            check(names[6], front == plat.tk_window_id(decoy.win) and app.trace.get("gave_back") == front
                  and plat.foreground_window() == front and len(target.pastes) == 3,
                  (front, app.trace.get("gave_back"), plat.foreground_window(), target.pastes), needs=both)

            now[0] += 30
            app.idle = typing
            change("Changed while typing")
            pump(3.2)
            waiting, held = app.status.get(), app.watch_sent
            app.idle = long_idle
            sends(4)
            check(names[8], held == 3 and waiting == "Waiting to send: someone is using the keyboard or mouse."
                  and app.watch_sent == 4, (waiting, held, app.watch_sent), needs=both)

            now[0] += 30
            renamed = f"{title}, named by the send"
            app.test_hook = lambda step: target.win.title(renamed) if step == "image" else None
            change("Named by the send")
            sends(5)
            app.test_hook = None
            pump(2.5)  # the looks after the send see the new title
            check(names[9], app.watching and app.session is not None and app.session.target["title"] == renamed
                  and app.watch_sent == 5, (app.watching, app.status.get(), app.watch_sent, target.win.title(),
                                            app.session.target["title"] if app.session else None, app.busy,
                                            app.job, app.picking, app.capture), needs=both)
            stop()
            target.win.title(title)

            self.set_paste(kind="send", wait=0.6)
            target.clear()
            start()

            def someone_types(step):
                if step == "image":
                    app.idle = typing
            app.test_hook = someone_types
            change("Enter skipped")
            sends(1)
            pump(1.2)  # past the wait before Enter
            app.test_hook = None
            app.idle = long_idle
            check(names[10], len(target.pastes) == 1 and not target.enters
                  and "but skipped Enter: someone used the keyboard or mouse after the send started." in app.status.get(),
                  (target.pastes, target.enters, app.status.get()), needs=both)
            stop()

            self.set_paste(kind="under")  # its Enter only starts the next line, so it isn't held back
            target.clear()
            start()
            app.test_hook = someone_types
            change("New line kept")
            sends(1)
            pump(0.6)
            app.test_hook = None
            app.idle = long_idle
            check(names[14], len(target.pastes) == 1 and len(target.enters) == 1 and "skipped" not in app.status.get(),
                  (target.pastes, target.enters, app.status.get()), needs=both)
            stop()
            self.set_paste(kind="plain")

            start()
            other = f"{title}, another chat"
            target.win.title(other)
            pump(3, until=lambda: not app.watching)
            said = f"Stopped watching: {core.window_words(dict(saved_target, title=title))} it pastes into changed to '{other}'."
            check(names[11], not app.watching and app.status.get() == said, (app.watching, app.status.get(), said),
                  needs=screen)
            target.win.title(title)
            stop()

            app.save(watch=dict(app.settings()["watch"], max_sends=1))
            start()
            change("Only one")
            pump(6, until=lambda: not app.watching)
            check(names[12], not app.watching and app.watch_sent == 1
                  and app.status.get() == "Stopped watching after 1 send. Start it again to keep going.",
                  (app.watching, app.watch_sent, app.status.get()), needs=both)
            app.save(watch=dict(app.settings()["watch"], max_sends=100))

            start()
            target.win.destroy()
            self.target = None
            pump(3, until=lambda: not app.watching)
            check(names[13], not app.watching and app.status.get() == (
                f"Stopped watching: {core.window_words(dict(saved_target, title=title))} it pastes into closed.")
                  and app.tray.icon == plain_icon, (app.watching, app.status.get()), needs=screen)

            # A window it pastes into that sits over the area (two maximized windows overlap fully on
            # most laptops): watching starts anyway and pauses; while the area shows, it is watched;
            # a change made while the window covers it again goes once it doesn't. The covering is
            # done by stacking, not moving: Tk stops honoring wm geometry on a test window once the
            # app has brought it to the front (the app itself never moves a window).
            left, top, _right, _bottom = source.box()
            target = self.target = Target(self.root, title, f"760x300+{left - 40}+{top - 40}")
            pump(0.5)
            self.aim(box=source.box())
            started = start()
            starting = app.status.get()
            source.win.lift()
            pump(2.4)
            target.win.lift()
            pump(0.6)
            change("Changed under it")
            pump(3.2)
            paused, held = app.status.get(), app.watch_sent
            under = [(plat.window_at(*point) or {}).get("title") for point in core.box_points(source.box())]
            source.win.lift()
            sends(1)
            from .app import TARGET_COVERS
            check(names[7], started and starting == paused == TARGET_COVERS
                  and held == 0 and app.watch_sent == 1 and len(target.pastes) == 1,
                  (started, starting, paused, held, app.watch_sent, target.pastes, under), needs=both)
            stop()
            target.win.destroy()
            self.target = None
        finally:
            stop()
            app.test_hook = None
            app.idle = long_idle
            app.clock = time.monotonic
            source.show("Magic Snipper 123", bg="white")
            decoy.win.destroy()
        app.watch_vars["interval"].set("0.2")
        app.watch_vars["cooldown"].set("1")
        app.save_watch()
        saved = app.settings()["watch"]
        check("the wait between sends can't be set under 5 seconds, nor the time between looks under 1",
              saved["cooldown"] == 5.0 and saved["interval"] == 1.0
              and (app.watch_vars["cooldown"].get(), app.watch_vars["interval"].get()) == ("5", "1"), saved)

    def section_files(self):
        """The manual button copies and saves. A watch can save while someone types,
        without a paste spot, the clipboard, or clip history."""
        from tkinter import ttk
        from PIL import Image
        app, check, pump = self.app, self.check, self.pump
        source = self.ensure_source()
        source.show("Save me")
        self.to_front(source.win)
        pump(0.3)
        before = app.settings()
        folder = app.folder / "Saved pictures"
        folder.mkdir(exist_ok=True)
        app.save(box=list(source.box()), spot=None, target=None, files={"folder": str(folder)},
                 history={"on": False}, watch={"interval": 1, "max_sends": 1})
        size = self.pixels(source.box())
        try:
            plat.clear_clipboard()
            self.press_snip_button("Copy and save")
            self.wait_idle()
            files = list(folder.glob("*.png"))
            check("Copy and save makes a PNG and copies that size with history off",
                  len(files) == 1 and plat.clipboard_image_size() == size, (files, app.status.get()), needs=("screen",))
            for label in ("JPEG", "Save to folder"):
                next(w for w in ui.descendants(app.panel)
                     if isinstance(w, ttk.Radiobutton) and w.cget("text") == label).invoke()
            app.panel.withdraw()
            app.idle = typing
            app.hotkeys.fake("watch")
            pump(1.5)
            started = app.watching and not list(folder.glob("*.jpg"))
            plat.clear_clipboard()
            app.hotkeys.fake("save")
            pump(3, until=lambda: plat.clipboard_image_size() == size)
            manual = set(folder.glob("*.jpg"))
            check("the save shortcut works during a watch and leaves a shut panel shut",
                  started and app.watching and app.watch_sent == 0 and len(manual) == 1
                  and plat.clipboard_image_size() == size and app.panel.state() == "withdrawn",
                  (manual, app.status.get()), needs=("screen",))
            plat.text_to_clipboard("Keep this")
            source.show("Changed", bg="#3366cc")
            pump(5, until=lambda: not app.watching)
            saved = list(set(folder.glob("*.jpg")) - manual)
            check("watch saves a stable change as JPEG without a paste spot and stops at the limit",
                  started and not app.watching and app.watch_sent == 1 and len(saved) == 1
                  and "1 save" in app.status.get() and plat.clipboard_text() == "Keep this",
                  (started, saved, app.status.get()), needs=("screen",))
            if saved:
                with Image.open(saved[0]) as picture:
                    check("the file holds the changed area at full size",
                          picture.size == size and picture.format == "JPEG" and picture.getpixel((5, 5))[0] < 100,
                          (picture.size, picture.getpixel((5, 5))))
        finally:
            if app.watching:
                app.stop_watch("Stopped watching.")
            source.show("Magic Snipper 123")
            app.idle = long_idle
            app.save(**{k: before[k] for k in ("box", "source", "spot", "target", "files", "history", "watch")})
            app._refresh_panel()

    def section_answer(self):
        """Answer it end to end, with a stand-in chat that answers from the code in the message.
        First drawn choices, which only OCR can read (the fallback); then real Tk controls the
        self-test reports as a page's tree would (app.controls_hook), for all three kinds and
        Submit."""
        from .answering import WAIT_S
        app, check, pump = self.app, self.check, self.pump
        both = ("screen", "access")
        x = self.right_x(700)
        survey = Survey(self.root, "520x430+120+160")
        chat = Chat(self.root, f"700x560+{x}+160")
        self.helpers.append(survey.win)
        pump(0.6)

        asked = []

        def yes(question):  # the stand-in chat isn't one it knows, so it asks
            asked.append(question)
            return True
        app.confirm = yes
        app.answer_ok.clear()
        app.type_waits = lambda low, _high: min(low, 5)  # the gaps are tested in the doctests; here they only slow it down

        def ask(form, reply, area_of, before_reply=None, submit=False, hook=None, prepare=None, cli=None,
                backend="chat", box=None, window_pick=False, prompt=None, instruction="", button=False):
            """One press of Answer it on the survey in form, the chat replying with reply(code)
            (chunks; None: no reply); the copy area is area_of() and the paste spot the chat. hook:
            the page's tree (a Survey method), None for none; prepare() runs before the press.
            backend "claude" or "codex": a stand-in CLI answers instead (cli_standin's reply cli),
            with no paste spot set at all; with prompt True (or box given), waits for the instruction
            card and runs box(card)."""
            survey.show(form)
            if prepare is not None:
                prepare()
            chat.clear()
            chat.reply = reply
            app.controls_hook = hook
            app.asker_hook = cli_standin(backend, cli) if backend != "chat" else None
            ask_first = (box is not None) if prompt is None else prompt
            app.save(answer=dict(app.settings()["answer"], submit=submit, backend=backend,
                                 prompt=ask_first, instruction=instruction))
            self.to_front(survey.win)
            pump(0.4)
            if window_pick:
                app.save(source={"kind": "window", "window": plat.window_info(plat.tk_window_id(survey.win))})
            else:
                app.save(source={"kind": "area"}, box=list(area_of()))
            if backend == "chat":
                self.to_front(chat.win)
                pump(0.2)
                app.remember_spot(chat.spot())
            else:
                app.save(spot=None, target=None)
            app.trace.pop("answer_instruction", None)
            if button:
                self.press_snip_button("Answer it")
            else:
                app.hotkeys.fake("answer")
            pump(3, until=lambda: app.answering is not None)
            seen = {"button": app.answer_button.get(), "box": False}
            pump(3, until=lambda: app.answering is None or app.frame.at is not None)
            seen["framed"] = app.frame.visible()
            if backend != "chat" and ask_first:
                pump(5, until=lambda: app.answering is None or (
                    app.answering.box is not None and app.answering.box.top is not None))
                opened = app.answering.box if app.answering is not None else None
                seen["box"] = opened is not None
                seen["framed"] = seen["framed"] or app.frame.visible()
                if opened is not None:
                    pump(0.4)  # past its look for the keyboard
                    (box or (lambda b: keys(b, "Return")))(opened)
            if before_reply is not None:  # once it waits: for the chat's reply, or on a CLI's call
                pump(20, until=lambda: "waiting for the chat" in app.status.get() or (
                    app.answering is not None and app.answering.asking is not None
                    and app.answering.asking.proc is not None))
                seen["framed"] = seen["framed"] or app.frame.visible()
                before_reply()
            pump(45, until=lambda: app.answering is None)
            if app.answering is not None:  # still waiting: stopped here, so the next press starts one
                seen["left_running"] = app.status.get()
                app.answering.stop()
                pump(1)
            seen["frame_closed"] = app.frame.at is None
            return seen

        def drawn_area():
            return Survey.rect(survey.drawn, pad=-4)

        def keys(box, *steps):
            """Work the instruction box: each step a key ("Return", "Right", "Tab", "Escape", "Home"),
            or ("type", words) typed at the caret."""
            for step in steps:
                if box.top is None:
                    return
                if isinstance(step, tuple):
                    box.entry.insert("insert", step[1])
                    box.update_ghost()
                else:
                    box.entry.event_generate(f"<{step}>")
                pump(0.15)

        try:
            # the fallback: no tree, so each line OCR reads is a choice; Red 1, Blue 2, Green 3
            seen = ask("drawn", lambda code: ["Good question. ", "I'd go with blue.\n", f"{code} 2 | Blue"],
                       drawn_area)
            check("Answer it clicks the choice the chat names, read by OCR where there's no tree",
                  survey.clicks == ["Blue"] and app.status.get() == "Picked 2, Blue.",
                  (survey.clicks, app.status.get(), "dot and words at", *map(Survey.rect, survey.rows["Blue"])),
                  needs=both)
            check("...its button reads Stop answering while it runs, and Answer it after",
                  seen["button"] == "Stop answering" and app.answer_button.get() == "Answer it",
                  (seen, app.answer_button.get()))
            sent = [words for _when, words in chat.pastes]
            check("...the chat got the numbered picture and the message, and was sent, after asking once since "
                  "the paste spot isn't a chat it knows",
                  len(sent) == 2 and sent[0] is None and "blue number" in (sent[1] or "") and len(chat.enters) == 1
                  and len(asked) == 1 and "presses Enter" in asked[0], (sent, chat.enters, asked), needs=both)
            said_yes = set(app.answer_ok)
            app.answer_ok.clear()
            app.confirm = lambda question: False
            ask("drawn", lambda code: [f"{code} 2 | Blue"], drawn_area)
            app.confirm = yes
            app.answer_ok |= said_yes
            check("...and answered No, it sends nothing",
                  chat.pastes == [] and survey.clicks == []
                  and app.status.get() == "Didn't answer: the paste spot isn't a chat to ask.",
                  (chat.pastes, app.status.get()), needs=both)
            ask("drawn", None, lambda: Survey.rect(chat.win, pad=-20))
            check("an area the chat's window is over stops before anything is sent",
                  chat.pastes == [] and app.status.get().startswith("The chat's window is over what it copies"),
                  (chat.pastes, app.status.get()), needs=both)
            check("...the clipboard holds the picture again, not the message",
                  "blue number" not in (plat.clipboard_text() or ""), plat.clipboard_text(), needs=both)
            ask("drawn", lambda code: [f"{code} 2 | Red"], drawn_area)
            check("words that don't fit the number click nothing, and say why",
                  survey.clicks == [] and "2 is 'Blue'" in app.status.get()
                  and "Nothing was clicked" in app.status.get() and app.orb.text == "Answer it stopped",
                  (survey.clicks, app.status.get(), app.orb.text), needs=both)
            check("...and it didn't ask again about the chat it was told Yes for", len(asked) == 1, asked, needs=both)

            refused = {}

            def press_again():
                for action in ("paste", "again", "text", "pick"):
                    app.run(action)
                    refused[action] = app.status.get()
                app.hotkeys.fake("answer")
            seen = ask("drawn", None, drawn_area, before_reply=press_again)
            check("while it waits, Copy and paste now, Copy again, Copy as text and Pick refuse and say how to stop it",
                  all(refused.get(a, "").startswith("Answer it is running") for a in ("paste", "again", "text", "pick"))
                  and not app.picking and not app.busy, refused, needs=both)
            check("...and its shortcut pressed again stops it",
                  "left_running" not in seen and app.status.get() == "Stopped answering." and survey.clicks == [],
                  (seen, app.status.get()), needs=both)
            ask("drawn", lambda code: [f"{code} 2 | Blue"], drawn_area,
                before_reply=lambda: setattr(app, "idle", typing))  # after the send, which waits for quiet too
            app.idle = long_idle
            check("someone typing when the chat answers: it waits, then clicks nothing and says why",
                  survey.clicks == [] and app.status.get().startswith("You were using the keyboard or mouse"),
                  (survey.clicks, app.status.get()), needs=both)
            shown = app.orb.canvas.itemcget("detail", "text") if app.orb.visible() else ""
            check("a checked suggestion stays on screen when the click cannot run",
                  app.orb.visible() and app.orb.closing is None and "2. Blue" in shown
                  and shown.startswith(app.status.get()), (app.orb.text, shown), needs=both)
            if app.orb.canvas is not None:
                app.orb.canvas.event_generate("<Button-1>", x=8, y=8)
            check("clicking the suggestion dismisses it without acting", not app.orb.visible() and not survey.clicks,
                  (app.orb.visible(), survey.clicks), needs=both)
            app.answer_wait_s = 4
            ask("drawn", None, drawn_area)
            check("no answer from the chat: it gives up and says so",
                  app.status.get() == "The chat hasn't answered in 4 seconds. Nothing was clicked or typed.",
                  app.status.get(), needs=both)
            app.answer_wait_s = WAIT_S
            ask("drawn", lambda code: [f"{code} 2 | Blue"], drawn_area,
                before_reply=lambda: survey.rows["Green"][1].configure(text="Purple"))
            check("the question changing while the chat answers stops it before any click",
                  survey.clicks == [] and "question changed" in app.status.get(),
                  (survey.clicks, app.status.get()), needs=both)

            def tick():  # the bar over the choices changes color while the chat answers, like a countdown
                survey.bar.configure(bg="#2e7d32")
            app.panel.withdraw()
            ask("drawn", lambda code: [f"{code} 2 | Blue"], drawn_area, before_reply=tick)
            check("checking everything it copies: a bar over the choices that moves by itself stops it, and the "
                  "reason says how to let it click",
                  survey.clicks == [] and "question changed" in app.status.get()
                  and answeropts.TIMER_OPTION in app.status.get(),
                  (survey.clicks, app.status.get()), needs=both)
            check("...and a shortcut run that stops with an alert leaves a shut window shut",
                  app.panel.state() == "withdrawn", (app.panel.state(), app.status.get()))
            app.save(answer=dict(app.settings()["answer"], recheck="choices"))
            ask("drawn", lambda code: [f"{code} 2 | Blue"], drawn_area, before_reply=tick)
            check("with Let a countdown or a progress bar move on, that bar no longer stops it: it clicks the choice",
                  survey.clicks == ["Blue"] and app.status.get() == "Picked 2, Blue.",
                  (survey.clicks, app.status.get()), needs=both)
            ask("drawn", lambda code: [f"{code} 2 | Blue"], drawn_area,
                before_reply=lambda: survey.rows["Blue"][1].configure(text="Purple"))
            check("...but the row of the choice it picked changing still stops it before any click",
                  survey.clicks == [] and "question changed" in app.status.get(),
                  (survey.clicks, app.status.get()), needs=both)
            ask("drawn", lambda code: [f"{code} 2 | Blue"], drawn_area,
                before_reply=lambda: survey.rows["Green"][1].configure(text="Purple"))
            check("...and so do words changing outside it, as when a timed page moves on to a question with the "
                  "same choices", survey.clicks == [] and "question changed" in app.status.get()
                  and app.trace.get("answer_note") == "the question's words changed",
                  (survey.clicks, app.status.get(), app.trace.get("answer_note")), needs=both)
            app.save(answer=dict(app.settings()["answer"], recheck="area"))

            # the self-test's own windows share this app's process, so another app having the front is
            # stood in for: the first look, when the shortcut is pressed, says this app hasn't it
            real_own_front, looked = plat.own_front, []

            def elsewhere_once():
                if not looked:
                    looked.append(True)
                    return False
                return real_own_front()
            app.show_panel()
            pump(0.3)
            app.trace.pop("answer_panel_was", None)
            plat.own_front = elsewhere_once
            try:
                ask("drawn", lambda code: [f"{code} 2 | Blue"], drawn_area)
            finally:
                plat.own_front = real_own_front
            pump(0.5)
            check("Answer it from a shortcut with the window open behind another app's: it comes back open, and the "
                  "question's window keeps the front",
                  survey.clicks == ["Blue"] and app.trace.get("answer_panel_was") == "behind"
                  and app.panel.state() == "normal" and plat.foreground_window() == plat.tk_window_id(survey.win),
                  (survey.clicks, app.trace.get("answer_panel_was"), app.panel.state(), plat.foreground_window(),
                   plat.tk_window_id(survey.win)), needs=both)

            # the tree's path, through the hook: radios 1-3, check boxes 4-6, the box to type in 7
            def radio_area():
                return Survey.rect(survey.radio_part, pad=6)

            ask("form", lambda code: ["Sure.\n", f"{code} 2 | Blue"], radio_area, hook=survey.controls)
            check("pick one: the named radio button is set, and Submit isn't pressed with the setting off",
                  survey.color.get() == "Blue" and not survey.submits, (survey.color.get(), survey.submits,
                                                                          app.status.get()), needs=both)
            ask("form", lambda code: [f"{code} 3: Green"], radio_area, hook=survey.one_question, submit=True)
            check("a colon after a radio's number still picks it, and with the setting on Submit is pressed once",
                  survey.color.get() == "Green" and len(survey.submits) == 1
                  and app.status.get() == "Picked 3, Green. Pressed Submit.",
                  (survey.color.get(), survey.submits, app.status.get()), needs=both)
            ask("form", lambda code: [f"{code} 1 | Red"], radio_area, hook=survey.controls, submit=True)
            check("...but not while the page has other choices outside what it copies",
                  survey.color.get() == "Red" and not survey.submits and "Submit wasn't pressed" in app.status.get(),
                  (survey.color.get(), survey.submits, app.status.get()), needs=both)

            def box_area():
                return Survey.rect(survey.check_part, pad=6)

            ask("form", lambda code: [f"{code} 2, 3 | Yes, sometimes, Green"], box_area, hook=survey.controls,
                prepare=lambda: survey.ticks["Red"].set(True))
            check("pick several, one label holding a comma: exactly the named boxes end up checked, one that was "
                  "checked and not named cleared",
                  {name: tick.get() for name, tick in survey.ticks.items()}
                  == {"Red": False, "Yes, sometimes": True, "Green": True} and "Cleared 1" in app.status.get(),
                  ({name: tick.get() for name, tick in survey.ticks.items()}, app.status.get()), needs=both)

            def entry_area():
                return Survey.rect(survey.entry_part, pad=6)

            ask("form", lambda code: [f"{code} 1: twice a week, ", f"more in summer {code}"], entry_area,
                hook=survey.controls, submit=True)
            check("typed: the box holds the chat's text, one key at a time, and Submit isn't pressed after a typed answer",
                  survey.entry.get() == "twice a week, more in summer" and not survey.submits
                  and app.status.get().startswith("Typed the answer into 1.")
                  and survey.keys[:2] == ["Control_L" if WINDOWS else "Meta_L", "a"] and "v" not in survey.keys,
                  (survey.entry.get(), survey.submits, app.status.get(), survey.keys), needs=both)
            check("...and the clipboard doesn't keep the typed text",
                  plat.clipboard_text() != "twice a week, more in summer", plat.clipboard_text(), needs=both)

            # a CLI instead of the chat window: a stand-in, answering from the survey's own labels
            def cli_answer(numbers, words="", text=None):
                return {"numbers": numbers, "words": words, "text": text, "question": None}

            app.show_panel()
            seen = ask("form", None, radio_area, hook=survey.one_question, backend="claude",
                       cli=cli_answer([2], Survey.CHOICES[1]), instruction="pick the blue one")
            check("through a CLI: one press frames the area, asks with the saved instruction without a popup, "
                  "and clicks the pick",
                  not seen["box"] and seen["framed"] and seen["frame_closed"]
                  and app.trace.get("answer_instruction") == "pick the blue one"
                  and survey.color.get() == "Blue" and chat.pastes == [] and not chat.enters
                  and app.status.get() == "Picked 2, Blue." and app.settings()["spot"] is None,
                  (seen, app.trace.get("answer_instruction"), survey.color.get(), chat.pastes, app.status.get()),
                  needs=both)
            check("the Answer it shortcut returns an open panel", app.panel.state() == "normal",
                  (app.panel.state(), app.status.get()))
            app.panel.withdraw()
            last_words = (app.orb.visible(), app.orb.text, app.orb.detail, app.orb.state)
            pump(DONE_MS / 1000 + 0.5, until=lambda: app.orb.top is None)
            check("...the result names the choice and closes automatically",
                  last_words == (True, "Answer selected", "Picked 2, Blue.", "done") and app.orb.top is None,
                  (last_words, app.orb.top))
            ask("form", None, entry_area, hook=survey.controls, backend="codex",
                cli=cli_answer([1], text="twice a week, more in summer, and some winters too"), button=True)
            check("...the stand-in Codex's text, read from its reply file, is typed into the box",
                  survey.entry.get() == "twice a week, more in summer, and some winters too"
                  and app.status.get().startswith("Typed the answer into 1."),
                  (survey.entry.get(), app.status.get()), needs=both)
            check("the Answer it button brings the panel back when done",
                  app.panel.state() == "normal", (app.panel.state(), app.status.get()))
            app.panel.withdraw()
            ask("form", None, radio_area, hook=survey.one_question, backend="claude",
                cli=cli_answer([2], Survey.CHOICES[0]))
            check("...a CLI's words that don't fit its number click nothing, and the reason names it",
                  survey.color.get() == "" and app.status.get().startswith("Claude picked 2 ('Red'), but 2 is 'Blue'"),
                  (survey.color.get(), app.status.get()), needs=both)
            ask("form", None, radio_area, hook=survey.one_question, backend="claude", cli="unreadable")
            check("...a reply without its JSON answer clicks nothing and says so",
                  survey.color.get() == ""
                  and app.status.get() == "Didn't answer: Claude replied without the JSON answer. Nothing was clicked.",
                  (survey.color.get(), app.status.get()), needs=both)

            calls = {}

            def ink_share(img):
                """How much of a picture is the orb's pill color (compared against the bare background
                after the orb closes, since dark-mode windows behind it can be close to ui.INK)."""
                ink = tuple(int(ui.INK[i:i + 2], 16) for i in (1, 3, 5))
                data = img.convert("RGB").tobytes()
                pixels = [data[i:i + 3] for i in range(0, len(data), 3)]
                return sum(1 for p in pixels if max(abs(a - b) for a, b in zip(p, ink)) <= 6) / max(1, len(pixels))

            def look_at_orb():
                orb, area = app.orb, radio_area()
                calls["orb"] = (orb.visible(), orb.text, orb.at and not overlaps(orb.at, area))
                calls["front"] = plat.foreground_window() == plat.tk_window_id(survey.win)
                if orb.at is not None and self.granted["screen"]:
                    calls["orb_rect"] = orb.at
                    shown = plat.grab(orb.at)
                    with orb.hidden(orb.at):
                        hidden = plat.grab(orb.at)
                    calls["ink"] = (round(ink_share(shown), 2), round(ink_share(hidden), 3))
                    if self.shot_path:
                        hidden.save(self.shot_path.replace(".png", "-orb-hidden.png"))
                    pad = self.app.px(16)
                    self.shot("-orb-100", (min(area[0], orb.at[0]) - pad, min(area[1], orb.at[1]) - pad,
                                           max(area[2], orb.at[2]) + pad, max(area[3], orb.at[3]) + pad))

            def stop_mid_call():
                calls["said"] = app.status.get()
                look_at_orb()
                call = calls["call"] = app.answering.asking if app.answering is not None else None
                gone = {}
                if call is not None:  # when the process itself ends, not when Tk is next free to look
                    threading.Thread(target=lambda: gone.update(at=(call.proc.wait(), time.monotonic())[1]),
                                     daemon=True).start()
                calls["at"] = time.monotonic()
                app.hotkeys.fake("answer")
                pump(3, until=lambda: call is None or "at" in gone)
                calls["took"] = gone.get("at", time.monotonic() + 99) - calls["at"]

            seen = ask("form", None, radio_area, hook=survey.one_question, backend="claude", cli=None,
                       before_reply=stop_mid_call)
            call = calls.get("call")
            check("...its shortcut pressed while the CLI thinks kills the call within 2 seconds, and clicks nothing",
                  call is not None and call.proc.poll() is not None and calls["took"] <= 2.0
                  and "asking Claude" in calls["said"] and "left_running" not in seen
                  and app.status.get() == "Stopped answering." and survey.color.get() == "",
                  (calls, seen, app.status.get(), survey.color.get()), needs=both)
            check("...meanwhile the orb says Asking Claude beside the question, off the area, and leaves the "
                  "question's window in front",
                  calls.get("orb") == (True, "Asking Claude", True) and calls.get("front"),
                  (calls.get("orb"), calls.get("front")), needs=both)
            stopped_words = (app.orb.visible(), app.orb.text, app.orb.state)
            pump(STOPPED_MS / 1000 + 0.5, until=lambda: app.orb.top is None)
            check("...after the stop it says Stopped, then goes",
                  stopped_words == (True, "Stopped", "stopped") and app.orb.top is None,
                  (stopped_words, app.orb.top))
            ink = calls.get("ink", (0, 1))
            base = (round(ink_share(plat.grab(calls["orb_rect"])), 3)
                    if calls.get("orb_rect") is not None and self.granted["screen"] and app.orb.top is None else 0.0)
            check("...and a copy of the screen made while it's see-through holds none of it",
                  ink[0] - base > 0.3 and ink[1] <= base + 0.01, (ink, base), needs=("screen",))

            def click_orb():
                calls["clicked"] = app.orb.canvas is not None
                if app.orb.canvas is not None:
                    app.orb.canvas.event_generate("<Button-1>", x=app.orb.px(8), y=app.orb.px(8))
                pump(2, until=lambda: app.answering is None)
            ask("form", None, radio_area, hook=survey.one_question, backend="claude", cli=None,
                before_reply=click_orb)
            check("...and a click on the orb stops the run too",
                  calls.get("clicked") and app.status.get() == "Stopped answering." and survey.color.get() == "",
                  (calls.get("clicked"), app.status.get(), survey.color.get()), needs=both)
            # the instruction box: what to do, with the site's last words offered in grey
            site = answer.site_key(plat.window_info(plat.tk_window_id(survey.win)) or {})
            app.save(answer=dict(app.settings()["answer"], recent={}))
            blue = cli_answer([2], Survey.CHOICES[1])
            opened = {}

            def look_then(*steps):
                def work(box):
                    opened.update(keys=box.has_keys(), grey=box.ghost_label.cget("text"),
                                  title=box.canvas.itemcget(box.title_item, "text") if box.title_item else None,
                                  shown=bool(box.ghost_label.winfo_ismapped()), off=not overlaps(box.at, radio_area()))
                    if self.shot_path and self.granted["screen"]:
                        pad = app.px(16)
                        self.shot("-box", (box.at[0] - pad, box.at[1] - pad, box.at[2] + pad, box.at[3] + pad))
                    keys(box, *steps)
                    opened["entry"] = box.entry.get()
                    keys(box, "Return")
                return work

            def entry_after(*steps, then=("Return",)):
                """steps, then a look at the field, then the keys in then (which may close the box)."""
                def work(box):
                    keys(box, *steps)
                    opened["entry"] = box.entry.get()
                    opened["caret"] = box.entry.index("insert")
                    keys(box, *then)
                return work

            ask("form", None, radio_area, hook=survey.one_question, backend="claude", cli=blue,
                box=look_then("Right"))
            check("the instruction box opens by the question, labeled with who is asked about what, off its area, "
                  "with the keys and the grey words Answer the question; Right takes them",
                  opened.get("keys") and opened.get("off")
                  and (opened.get("title") or "").startswith("Ask Claude about")
                  and opened.get("grey") == "Answer the question"
                  and opened.get("shown") and opened.get("entry") == "Answer the question"
                  and app.trace.get("answer_instruction") == "Answer the question"
                  and survey.color.get() == "Blue", (opened, app.trace.get("answer_instruction")), needs=both)
            ask("form", None, radio_area, hook=survey.one_question, backend="claude", cli=blue,
                box=lambda b: keys(b, ("type", "pick the blue one"), "Return"))
            check("...typed words and Enter: those are what it asks, and they're kept as this site's grey words",
                  app.trace.get("answer_instruction") == "pick the blue one"
                  and app.settings()["answer"]["recent"].get(site) == "pick the blue one",
                  (app.trace.get("answer_instruction"), app.settings()["answer"]["recent"], site), needs=both)
            ask("form", None, radio_area, hook=survey.one_question, backend="claude", cli=blue, prompt=True)
            check("...with nothing typed, Enter asks this site's last words",
                  app.trace.get("answer_instruction") == "pick the blue one",
                  app.trace.get("answer_instruction"), needs=both)
            ask("form", None, radio_area, hook=survey.one_question, backend="claude", cli=blue,
                box=entry_after(("type", "pi"), "Tab"))
            check("...Tab takes the rest of the grey words after what's typed",
                  opened.get("entry") == "pick the blue one", opened.get("entry"), needs=both)
            keys_box = entry_after(("type", "pi"), "Home", "Right", "Right", then=("Escape",))
            ask("form", None, radio_area, hook=survey.one_question, backend="claude", cli=blue, box=keys_box)
            check("...with the caret not at the end, Right only moves the caret; Esc then cancels, asking and "
                  "clicking nothing",
                  opened.get("entry") == "pi" and opened.get("caret") == 2 and "answer_instruction" not in app.trace
                  and app.status.get() == "Didn't answer: cancelled." and survey.color.get() == "",
                  (opened, app.status.get(), survey.color.get()), needs=both)

            def without_keys(box):  # another window has the keyboard when the box looks for it
                survey.entry.focus_force()
                pump(0.3)
                box.check_focus()
                pump(0.1)
                opened.update(hint=box.canvas.itemcget(box.hint, "text"), entry=box.entry.get(),
                              selected=box.entry.selection_present())
                box.entry.event_generate("<Button-1>", x=4, y=4)
                pump(0.2)
                keys(box, "Return")
            ask("form", None, radio_area, hook=survey.one_question, backend="claude", cli=blue, box=without_keys)
            check("...without the keyboard it says Click here to type, the grey words in the box and selected, "
                  "so a click and Enter ask them",
                  opened.get("hint") == askbox.CLICK_TO_TYPE and opened.get("entry") == "pick the blue one"
                  and opened.get("selected") and app.trace.get("answer_instruction") == "pick the blue one"
                  and survey.color.get() == "Blue", (opened, app.trace.get("answer_instruction")), needs=both)

            # the box inside the question's area (a maximized window leaves no room round it): the
            # picture that's asked about, and checked again before the click, never holds it
            inside = {}
            real_place = askbox.place

            def place_inside(area, screen, size, gap=0):
                inside["area"] = area
                return area[0] + 4, area[1] + 4
            askbox.place = place_inside
            try:
                ask("form", None, radio_area, hook=survey.one_question, backend="claude", cli=blue,
                    box=lambda b: (inside.update(at=b.at), keys(b, "Return")))
            finally:
                askbox.place = real_place
            check("the box inside the question's area, as on a maximized window: it's kept out of the picture, so "
                  "the question reads as unchanged and the pick is clicked",
                  inside.get("at") is not None and overlaps(inside["at"], inside["area"])
                  and survey.color.get() == "Blue" and app.status.get() == "Picked 2, Blue.",
                  (inside, survey.color.get(), app.status.get()), needs=both)
            ask("form", None, None, hook=survey.one_question, backend="claude", cli=blue, window_pick=True,
                prompt=True)
            check("a window pick through a CLI: captured while active before the box opens, so recheck matches and clicks",
                  survey.color.get() == "Blue" and app.status.get() == "Picked 2, Blue.",
                  (survey.color.get(), app.status.get()), needs=both)

            # asking back: one question for the person, then the answer
            which = {"numbers": [], "words": "", "text": None, "question": "Which color is your favorite?"}
            back = {}

            def answer_back(box):
                keys(box, "Return")  # the instruction
                pump(5, until=lambda: app.answering is None or (
                    app.answering.box is not None and app.answering.box.top is not None))
                asking = app.answering.box if app.answering is not None else None
                back["asked"] = asking is not None
                if asking is not None:
                    pump(0.4)
                    back["question"] = (asking.canvas.itemcget(asking.question_item, "text")
                                        if asking.question_item is not None else None)
                    if self.shot_path and self.granted["screen"]:
                        pad = app.px(16)
                        self.shot("-askback", (asking.at[0] - pad, asking.at[1] - pad, asking.at[2] + pad,
                                               asking.at[3] + pad))
                    keys(asking, *back.get("keys", (("type", "Blue"), "Return")))

            ask("form", None, radio_area, hook=survey.one_question, backend="claude", cli=[which, blue],
                box=answer_back)
            check("asking back: its one question comes up in the box, saying who asks, and the answer goes back "
                  "with it, then the page is filled in",
                  back.get("asked") and back.get("question") == "Claude asks: Which color is your favorite?"
                  and app.trace.get("answer_exchange") == [("Which color is your favorite?", "Blue")]
                  and survey.color.get() == "Blue" and app.status.get() == "Picked 2, Blue.",
                  (back, app.trace.get("answer_exchange"), survey.color.get(), app.status.get()), needs=both)
            ask("form", None, radio_area, hook=survey.one_question, backend="claude", cli=[which, which],
                box=answer_back)
            check("...a second question ends the run with that question shown, and nothing clicked",
                  app.status.get() == "Claude asked again: Which color is your favorite? Nothing was clicked."
                  and survey.color.get() == "" and app.orb.detail == app.status.get()
                  and app.orb.detail.startswith("Claude asked again: Which color is your favorite?"),
                  (app.status.get(), survey.color.get(), app.orb.text), needs=both)
            back["keys"] = ("Escape",)
            ask("form", None, radio_area, hook=survey.one_question, backend="claude", cli=[which, blue],
                box=answer_back)
            check("...Esc at its question ends the run cleanly, nothing clicked",
                  app.status.get() == "Didn't answer: stopped at its question. Nothing was clicked."
                  and survey.color.get() == "" and app.answering is None,
                  (app.status.get(), survey.color.get()), needs=both)

            # the options window: each CLI marked with what's here, About me held to 1000 characters
            states = {"claude": (asker.Found("claude", "C:/x/claude.exe", "found"), True),
                      "codex": (asker.Found("codex", "C:/x/codex.exe", "found"), False)}
            app.cli_states_hook = lambda kind: states[kind]
            app.answer_options = None
            app.save(answer=dict(app.settings()["answer"], backend="auto", about="", submit=False))
            app.open_answer_options()
            options = app.answer_options
            pump(5, until=lambda: options.states)
            first = {kind: mark.get() for kind, mark in options.marks.items()}
            picked = options.backend_var.get()
            options.win.attributes("-topmost", True)  # over the survey, for the pictures
            if self.shot_path and self.granted["screen"]:
                pump(0.3)
                self.window_shot("-options-states-1", options.win)
            states.update(claude=(asker.Found("claude", "C:/x/claude.cmd", "shim"), None),
                          codex=(asker.Found("codex", None, "missing"), None))
            options.states = {}
            options.refresh()
            pump(5, until=lambda: options.states)
            second = {kind: mark.get() for kind, mark in options.marks.items()}
            if self.shot_path and self.granted["screen"]:
                self.window_shot("-options-states-2", options.win)
            check("the Answer it options window marks each CLI, learned off the Tk thread: Found, Not signed in, "
                  "then Found but only as an npm script, and Not installed; set to auto it shows Claude picked",
                  first == {"claude": "Found", "codex": "Not signed in", "chat": answeropts.CHAT_NOTE}
                  and picked == "claude"
                  and second["claude"] == "Found, but only as an npm script; install the native CLI"
                  and second["codex"] == "Not installed" and app.settings()["answer"]["backend"] == "auto",
                  (first, picked, second))
            options.instruction.delete(0, "end")
            options.instruction.insert(0, "Pick the best choice")
            options.about.insert("end", "x" * (core.ABOUT_MAX + 100))
            pump(0.3)
            held, counted = len(options.text()), options.count.get()
            options.backend_var.set("codex")
            options.save_backend()
            app.answer_submit_var.set(True)
            app.answer_prompt_var.set(True)
            app.answer_type_var.set("human")
            app.answer_recheck_var.set(True)
            app.save_answer_options()
            options.close()
            saved = app.settings()["answer"]
            # opened again, the timer box shows the saved setting, and taking it off saves the whole-area check:
            # a box shown off while "choices" is saved would be written back as "area" by any other toggle
            app.answer_recheck_var.set(False)
            app.open_answer_options()
            pump(5, until=lambda: app.answer_options.states)
            ticked = app.answer_recheck_var.get()
            app.answer_recheck_var.set(False)
            app.save_answer_options()
            app.answer_options.close()
            check("...About me holds at most 1000 characters, counted under it, and saves with Instruction, prompt, "
                  "Codex, Submit, typing like a person and letting a countdown move when the window closes; opened "
                  "again the countdown box is ticked, and unticked it saves the whole-area check",
                  held == core.ABOUT_MAX and counted == "1000 of 1000" and len(saved["about"]) == core.ABOUT_MAX
                  and saved["instruction"] == "Pick the best choice" and saved["prompt"] is True
                  and saved["backend"] == "codex" and saved["submit"] is True and saved["type_like"] == "human"
                  and saved["recheck"] == "choices" and ticked is True
                  and app.settings()["answer"]["recheck"] == "area",
                  (held, counted, len(saved["about"]), saved, ticked, app.settings()["answer"]["recheck"]))

            if self.shot_path and self.granted["screen"] and plat.ui["display_scaling"]:  # at 200 percent, for the eye
                base = float(self.root.tk.call("tk", "scaling"))
                self.root.tk.call("tk", "scaling", base * 2)
                big = Orb(self.root, lambda n: 2 * app.px(n), lambda: None)
                try:
                    big.show(radio_area(), "Asking Claude")
                    pump(0.4)
                    if big.at is not None:
                        self.shot("-orb-200", (big.at[0] - 24, big.at[1] - 24, big.at[2] + 24, big.at[3] + 24))
                finally:
                    big.close()
                    self.root.tk.call("tk", "scaling", base)
        finally:
            if app.answering is not None:
                app.answering.stop()
            app.confirm = app._ask
            app.answer_ok.clear()
            app.idle = long_idle
            app.controls_hook = None
            app.asker_hook = None
            app.cli_states_hook = None
            if app.answer_options is not None:
                app.answer_options.close()
            app.answer_options = None
            app.answer_wait_s = WAIT_S
            app.type_waits = None
            app.save(answer=dict(app.settings()["answer"], submit=False, prompt=False, instruction="",
                                 backend="auto", about="", type_like="fast", recheck="area"))
            chat.clear()
            chat.win.destroy()
            survey.win.destroy()
            self.helpers.remove(survey.win)

    def section_history(self):
        """Every copy is kept, only the newest N stay, and the history window copies, pastes,
        deletes and (after asking) clears."""
        from PIL import Image
        app, check, pump = self.app, self.check, self.pump
        if not self.granted["screen"]:  # every check here starts from clips it copied off the screen
            for name in ("each copy is kept in the clip history", "with keep at 3, only the newest 3 stay",
                         "with the history off, nothing is written", "copied text is kept beside its picture",
                         "the history window shows each clip", "Copy in the history puts that clip on the clipboard",
                         "...and so does the keyboard, with the ring on what it presses",
                         "Paste to spot sends that clip to the paste spot, without adding it again",
                         "Delete takes one clip out", "...and so does a held Space, however long it's held",
                         "Clear all asks first, and only clears on yes",
                         "Copy on a clip that's gone says so, and the window catches up"):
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
        self.wait_idle(15)
        newest = core.list_history(app.history_dir)[0]
        words = (app.history_dir / f"{newest}.txt").read_text(encoding="utf-8") if newest else ""
        check("copied text is kept beside its picture", " ".join(words.split()) == "Magic Snipper 123", words)

        app.run("history")
        pump(1, until=lambda: app.history_win is not None)
        grid, stems = app.history_grid, core.list_history(app.history_dir)
        pump(5, until=lambda: grid.pictures_in_view() == 3)
        check("the history window shows each clip", grid.stems == stems and grid.pictures_in_view() == len(stems) == 3,
              (grid.stems, grid.pictures_in_view(), stems))
        self.window_shot("-history", app.history_win)

        def click(stem, part):
            left, top, right, bottom = grid.cells[stem].boxes[part]
            x, y = (left + right) // 2, int((top + bottom) // 2 - grid.canvasy(0))
            for event in ("<ButtonPress-1>", "<ButtonRelease-1>"):
                grid.event_generate(event, x=x, y=y)

        oldest = stems[-1]
        plat.clear_clipboard()
        click(oldest, "copy")
        check("Copy in the history puts that clip on the clipboard", plat.clipboard_image_size() == size_of(oldest),
              (plat.clipboard_image_size(), size_of(oldest)))
        plat.clear_clipboard()
        grid.start_over()
        grid.focus_force()
        for keysym in ("Tab", "Right", "Tab", "Return"):  # the ring on the first clip, the second, its Copy
            self.key(grid, keysym)
            pump(0.05)
        check("...and so does the keyboard, with the ring on what it presses",
              (grid.at, grid.part) == (stems[1], "copy") and plat.clipboard_image_size() == size_of(stems[1]),
              (grid.at, grid.part, plat.clipboard_image_size(), size_of(stems[1])))
        target.clear()
        self.set_paste(kind="plain")
        app.save(message="")
        click(oldest, "paste")
        pump(0.3)
        self.wait_idle()
        check("Paste to spot sends that clip to the paste spot, without adding it again",
              len(target.pastes) == 1 and core.list_history(app.history_dir) == stems,
              (target.pastes, app.status.get()), needs=("access",))
        click(stems[0], "delete")
        check("Delete takes one clip out", core.list_history(app.history_dir) == grid.stems == stems[1:],
              (core.list_history(app.history_dir), grid.stems, stems))
        grid.focus_force()
        self.key(grid, "Left")  # the ring onto Delete, where the click left the keyboard
        for events in (("KeyPress",), ("KeyPress",), ("KeyRelease", "KeyPress"), ("KeyRelease", "KeyPress"), ("KeyRelease",)):
            for event in events:  # a held key: on Windows press after press, on a Mac a release before each repeat
                grid.event_generate(f"<{event}-space>")
            pump(0.03)
        check("...and so does a held Space, however long it's held",
              core.list_history(app.history_dir) == grid.stems == stems[2:], (grid.stems, grid.part, stems))
        asked = []
        app.confirm = lambda question: asked.append(question) or False
        app.history_clear()
        kept = len(core.list_history(app.history_dir))
        app.confirm = lambda question: asked.append(question) or True
        app.history_clear()
        check("Clear all asks first, and only clears on yes",
              kept == 1 and len(asked) == 2 and not core.list_history(app.history_dir), (kept, asked))
        app.confirm = app._ask
        stem = core.save_history(app.history_dir, Image.new("RGB", (8, 8)))
        app._fill_history()
        shown = len(grid.stems)
        core.delete_history(app.history_dir, stem)  # gone behind the window's back
        app.history_copy(stem)
        check("Copy on a clip that's gone says so, and the window catches up",
              shown == 1 and app.status.get().endswith(" is gone: it was deleted or is no longer kept.")
              and not grid.stems, (shown, app.status.get(), grid.stems))
        app.history_win.destroy()
        app.history_win = None

    def section_settings(self):
        """Settings are written whole or not at all; a file that can't be read is kept aside, never
        saved over; keeping fewer clips asks first; settings aren't imported into a running copy."""
        import contextlib
        import io

        from PIL import Image

        from . import __main__ as entry
        app, check = self.app, self.check
        path = app.settings_file
        before = app.settings()
        leftovers = lambda: list(path.parent.glob(path.name + ".*.tmp"))  # noqa: E731

        def power_cut(_source, _dest, tries=10):
            raise OSError("the power went out before the rename")
        real_replace, core._replace = core._replace, power_cut
        try:
            app.save(message="cut short")
        finally:
            core._replace = real_replace
        whole = app.settings()["message"] == before["message"] and not leftovers()
        (path.parent / f"{path.name}.x7k2.tmp").write_text('{"version": 3, "message": "nine"', encoding="utf-8")
        ignored = app.settings()["message"] == before["message"]
        app.save(message=before["message"])
        cleared = not leftovers() and app.settings()["message"] == before["message"]
        check("settings survive a write cut short: the old file stays whole, and a half-written one is ignored and cleared",
              whole and ignored and cleared, (whole, ignored, cleared, app.status.get()))

        saved = path.read_text(encoding="utf-8")
        half = saved[: len(saved) // 2]  # what an older copy's interrupted write left
        path.write_text(half, encoding="utf-8")
        fresh = app.settings()
        broken = path.with_name(path.name + core.BROKEN_SUFFIX)
        kept = broken.exists() and broken.read_text(encoding="utf-8") == half
        said = app.status.get()
        logged = "was not readable settings" in (app.folder / core.LOG_FILE).read_text(encoding="utf-8")
        path.write_text(saved, encoding="utf-8")  # the self-test's own settings back
        broken.unlink(missing_ok=True)
        check("a settings file that can't be read is kept as settings.json.broken, said and logged, and the app "
              "starts from the defaults", kept and fresh == core.default_settings() and logged
              and said.startswith("The settings file couldn't be read"), (kept, logged, said))

        history = app.history_dir
        core.clear_history(history)
        for second in range(3):
            core.save_history(history, Image.new("RGB", (8, 8)), now=datetime(2026, 12, 5, 12, 0, second))
        app.save(history={"on": True, "keep": 50})
        app.history_on_var.set(True)
        asked = []
        try:
            app.confirm = lambda question: asked.append(question) or False
            app.history_keep_var.set("2")
            app.save_history_options()
            refused = (len(core.list_history(history)) == 3 and app.settings()["history"]["keep"] == 50
                       and app.history_keep_var.get() == "50")
            app.confirm = lambda question: asked.append(question) or True
            app.history_keep_var.set("2")
            app.save_history_options()
            took = len(core.list_history(history)) == 2 and app.settings()["history"]["keep"] == 2
        finally:
            app.confirm = app._ask
            app.save(history={"on": True, "keep": 50})
            core.clear_history(history)
        check("making Keep the newest smaller asks before it deletes clips, and on no keeps them all",
              refused and took and asked == ["Delete 1 older clip? This can't be undone."] * 2, (refused, took, asked))

        old = app.folder / "old-settings.json"
        old.write_text('{"delay": 9}', encoding="utf-8")
        said = io.StringIO()
        with contextlib.redirect_stderr(said):
            code = entry.import_locked(entry.parse_args(["--import-settings", str(old), "--instance", app.names["name"]]),
                                       app.folder)
        old.unlink(missing_ok=True)
        check("settings aren't imported into a copy that is running, which could save over them",
              code == 3 and "Quit it first" in said.getvalue() and app.settings()["paste"] == before["paste"],
              (code, said.getvalue()))

    def section_updates(self):
        """New versions, against a stub on this computer. The daily look: a newer release shows a
        line and a menu row; it asks once a day at most, never when it's switched off, and says
        nothing on a dead network. Check for updates asks anyway, says at once that it's checking
        and then what it found, no answer included: chosen in the menu, in a note by the menu with
        the window left shut; in Settings, on the line under its button. Update on a copy that
        can't update itself opens the release page; on one
        that can (stood in for here) it downloads and checks the new version, refusing one that
        doesn't match its checksum (on a Mac, one not signed by the developer; on Windows, a Setup
        of another version) and handing a good one over to install. The hand-over is stubbed: it
        would quit."""
        import hashlib
        import json
        import shutil
        import subprocess
        import sys
        import tempfile
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from pathlib import Path

        from . import __version__
        from . import app as app_module
        from . import update as updater
        app, check, pump = self.app, self.check, self.pump
        hits, files, latest = [], {}, "/repos/x/releases/latest"

        def release(tag):
            files[latest] = json.dumps({"tag_name": f"v{tag}", "html_url": "https://elsewhere.example/",
                                        "draft": False, "prerelease": False}).encode()

        def serve(version, data, listed=None):
            name = updater.ASSETS[sys.platform]
            files[f"/v{version}/{name}"] = data
            digest = hashlib.sha256(data if listed is None else listed).hexdigest()
            files[f"/v{version}/{updater.SUMS_NAME}"] = f"{digest}  {name}\n".encode()

        class Stub(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == latest:
                    hits.append({"agent": self.headers.get("User-Agent"), "accept": self.headers.get("Accept")})
                body = files.get(self.path)
                self.send_response(404 if body is None else 200)
                self.send_header("Content-Length", str(len(body or b"")))
                self.end_headers()
                self.wfile.write(body or b"")

            def log_message(self, *_args):
                pass

        def menu():
            return [(text, action) for _cid, text, action in app.tray.items if text] if app.tray else []

        def install(version, until):
            app.update, app.update_note = (version, f"{core.RELEASES_PAGE}/tag/v{version}"), None
            opened.clear()
            app.get_update()
            pump(30, until=until)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        stub = f"http://127.0.0.1:{server.server_port}"
        real = (app_module.LATEST_URL, updater.DOWNLOAD_BASE, updater.ALLOW_LOOPBACK, plat.update_target,
                plat.start_update, app.restart_for_update)
        opened, started, restarted = [], [], []
        target_dir = Path(tempfile.mkdtemp(prefix="snipjack-update-"))
        app_module.LATEST_URL = stub + latest
        app.open_url = opened.append
        release("9.9.9")
        try:
            app.save(updates={"check": True, "last": None, "latest": None})
            asked = app.check_updates()
            pump(5, until=lambda: app.update is not None)
            app.show_panel()
            pump(0.4)
            check('a newer release shows "Version 9.9.9 is out" with an Update button',
                  asked and app.update_text.get() == "Version 9.9.9 is out" and app.update_row.winfo_ismapped(),
                  (asked, app.update_text.get(), hits))
            try:
                row_flat = self.flat_widgets(app.panel, app.update_row)
            except core.PermissionNeeded:
                row_flat = ["no picture: Screen Recording is off"]
            check("...and the line is drawn, its words and its button", not row_flat, row_flat, needs=("screen",))
            check("...the request names the app and its version, the way the GitHub API asks",
                  hits[:1] == [{"agent": f"snipjack/{__version__}",
                                "accept": "application/vnd.github+json"}], hits)
            check("...the menu offers Update to 9.9.9 too", ("Update to 9.9.9", "get_update") in menu(), menu())
            self.window_shot("-update", app.panel)
            app.get_update()
            app.notes_said.clear()
            app.tray.on_action("get_update") if app.tray else app.events.put("get_update")  # the menu's way
            pump(0.3)
            check("...and on a copy that can't update itself (this test's), Update opens the release page on "
                  "GitHub, not the address the answer gave, and in the menu says why in a note",
                  opened == ["https://github.com/jackneil/snipjack/releases/tag/v9.9.9"] * 2
                  and len(app.notes_said) == 1 and app.notes_said[0].startswith("This copy can't update itself"),
                  (opened, app.notes_said))
            again = app.check_updates()
            pump(0.5)
            check("the daily look asks at most once a day", not again and len(hits) == 1, (again, len(hits)))
            app.show_panel()
            app.notebook.select(app.tab_names.index("Settings"))
            app.updates_var.set(False)
            app.save_update_options()
            app.save(updates=dict(app.settings()["updates"], last=None))
            off = app.check_updates()
            pump(0.5)
            check('with "Check for new versions" off, the daily look never asks', not off and len(hits) == 1
                  and app.settings()["updates"]["check"] is False, (off, len(hits)))

            release(__version__)
            checking, newest = core.check_words("checking", __version__), core.check_words("newest", __version__)
            plat.withdraw_now(app.panel)
            pump(0.3)
            app.notes_said.clear()
            chosen = time.monotonic()
            app.tray.on_action("check_updates") if app.tray else app.events.put("check_updates")  # the menu's way
            pump(0.3)
            first, up = list(app.notes_said), app.note is not None
            self.note_shot("-note-checking")
            pump(5, until=lambda: len(app.notes_said) > 1)
            waited, rows = time.monotonic() - chosen, menu()
            pump(0.3)
            self.note_shot("-note-answer")
            check("Check for updates in the menu asks even with that off, says at once in a note by the menu that "
                  "it's checking, then, after a moment to read it, that this is the newest version",
                  len(hits) == 2 and first == [checking] and up and app.notes_said[1:] == [newest] and waited >= 0.9
                  and app.note is not None and app.update is None, (len(hits), app.notes_said, up, round(waited, 2)))
            check("...and leaves the window shut", app.panel.state() == "withdrawn", app.panel.state())
            check("...and the menu names this version (not a row to choose), when it last looked, and Check for "
                  "updates", (f"SnipJack {__version__}", None) in rows and ("Check for updates", "check_updates") in rows
                  and any(text.startswith("Checked ") and action is None for text, action in rows), rows)
            app.show_panel()
            app.notebook.select(app.tab_names.index("Settings"))
            app._clear_note()
            app.notes_said.clear()
            app.check_now()  # the Settings button's way
            first = app.check_text.get()
            pump(5, until=lambda: app.check_text.get() != first)
            check("Check for updates in Settings says it's checking on the line under its button, then that this "
                  "is the newest version, with no note by the menu",
                  first == checking and app.check_text.get() == newest and not app.notes_said,
                  (first, app.check_text.get(), app.notes_said))

            app_module.LATEST_URL = "http://127.0.0.1:9/repos/x/releases/latest"  # nothing listens there
            app.updates_var.set(True)
            app.save_update_options()
            app.status.set("Quiet.")
            app.notes_said.clear()
            asked = app.check_updates(force=True)
            pump(6.5, until=lambda: not app.update_checking)
            pump(0.2)
            logged = "update check failed" in (app.folder / core.LOG_FILE).read_text(encoding="utf-8")
            check("a dead network: the daily look says nothing on screen, only in the log",
                  asked and logged and app.status.get() == "Quiet." and not app.notes_said
                  and ("Couldn't reach GitHub", None) not in menu(), (asked, logged, app.status.get(), app.notes_said))
            app.events.put("check_updates")  # the menu's way
            pump(6.5, until=lambda: len(app.notes_said) > 1)
            failed = core.check_words("failed", __version__)
            check("...while Check for updates in the menu says it couldn't reach GitHub, in its note and the menu",
                  app.notes_said[-1:] == [failed] and ("Couldn't reach GitHub", None) in menu(),
                  (app.notes_said, menu()))

            app_module.LATEST_URL = stub + latest
            updater.DOWNLOAD_BASE, updater.ALLOW_LOOPBACK = stub, True
            target = target_dir / ("SnipJack.app" if sys.platform == "darwin" else "SnipJack")
            plat.update_target = lambda _instance: (target, None)
            plat.start_update = lambda prepared, where, log, relaunch=True: started.append((prepared, where)) or True
            app.restart_for_update = lambda: restarted.append(True)
            serve("9.9.9", b"not what the release lists", listed=b"what the release lists")
            install("9.9.9", until=lambda: app.update_note != "installing")
            check("Update refuses a download that doesn't match the release's checksum, and opens the release "
                  "page instead", not started and not restarted and opened == [app.update[1]]
                  and "didn't match the release's checksum" in app.status.get(), (started, opened, app.status.get()))
            if sys.platform == "darwin":
                fake = target_dir / "fake"
                (fake / "SnipJack.app" / "Contents" / "MacOS").mkdir(parents=True)
                (fake / "SnipJack.app" / "Contents" / "MacOS" / "SnipJack").write_text("#!/bin/sh\n")
                image = target_dir / "fake.dmg"
                with open(target_dir / "hdiutil.log", "wb") as out:
                    subprocess.run(["/usr/bin/hdiutil", "create", "-srcfolder", str(fake), "-format", "UDRO",
                                    "-ov", str(image)], stdin=subprocess.DEVNULL, stdout=out, stderr=out, timeout=120)
                serve("9.9.9", image.read_bytes())
                install("9.9.9", until=lambda: app.update_note != "installing")
                disk = app.folder / "updates" / "9.9.9" / "disk"
                check("...and on a Mac, a disk image that isn't signed by SnipJack's developer, before it's even "
                      "opened, with nothing left beside the app", not started and opened == [app.update[1]]
                      and "isn't signed by SnipJack's developer" in app.status.get() and not os.path.ismount(disk)
                      and not (target_dir / ".SnipJack-update.app").exists(), (opened, app.status.get()))
            else:
                from .plat import win
                version = win.file_version(sys.executable)
                serve("9.9.9", Path(sys.executable).read_bytes())
                install("9.9.9", until=lambda: app.update_note != "installing")
                check("...and on Windows, a Setup that says it's another version",
                      not started and f"says it's version {version}, not 9.9.9" in app.status.get(), app.status.get())
                serve(version, Path(sys.executable).read_bytes())
                install(version, until=lambda: bool(restarted))
                check("Update downloads Setup, checks it, hands it over to install and quits so it can, noting "
                      "the version it's installing", len(started) == 1 and started[0][0].name == "SnipJack-Setup.exe"
                      and started[0][1] == target and restarted == [True] and not opened
                      and app.settings()["updates"]["installing"] == version, (started, restarted, opened))
            app.update, app.update_note, app.update_asked = ("9.9.9", f"{core.RELEASES_PAGE}/tag/v9.9.9"), "installing", True
            app._show_update()
            app.status.set("Installing.")
            app._latest(("9.9.9", f"{core.RELEASES_PAGE}/tag/v9.9.9"))
            daily = app.check_updates(force=True)
            check("an answer that lands during an install leaves it alone (Update stays off), and the daily "
                  "look waits", app.update_note == "installing" and app.status.get() == "Installing." and not daily
                  and ("Update to 9.9.9", None) in menu(), (app.update_note, app.status.get(), daily, menu()))
            app.update_note = None
            download = app.folder / "updates" / __version__ / updater.ASSETS[sys.platform]
            download.parent.mkdir(parents=True, exist_ok=True)
            download.write_bytes(b"the installer it ran")
            app.notes_said.clear()
            plat.withdraw_now(app.panel)
            app.save(updates=dict(app.settings()["updates"], installing=__version__))
            app.restore_update()
            first, cleared = app.status.get(), not (app.folder / "updates").exists()
            pump(2.0)
            noted, shut = list(app.notes_said), app.panel.state() == "withdrawn"
            download.parent.mkdir(parents=True, exist_ok=True)
            download.write_bytes(b"the installer it ran")
            app.save(updates=dict(app.settings()["updates"], installing="9.9.9"))
            app.restore_update()
            pump(2.0)
            check("the copy that starts after an update says it went in, in a note by the menu with the window "
                  "shut, and says it didn't by opening the window",
                  first == f"Updated to SnipJack {__version__}." and noted == [first] and shut
                  and app.notes_said == [first] and app.panel.state() == "normal"
                  and app.status.get().startswith("The update to 9.9.9 didn't finish")
                  and app.settings()["updates"]["installing"] is None,
                  (first, noted, shut, app.notes_said, app.panel.state(), app.status.get()))
            check("...and clears the download away once it went in, keeping it when it didn't",
                  cleared and download.exists(), (cleared, download.exists()))
            app._clear_note()
        finally:
            (app_module.LATEST_URL, updater.DOWNLOAD_BASE, updater.ALLOW_LOOPBACK, plat.update_target,
             plat.start_update, app.restart_for_update) = real
            app.open_url = webbrowser_open
            server.shutdown()
            shutil.rmtree(target_dir, ignore_errors=True)
            app.update, app.update_note, app.update_asked = None, None, False
            app._show_update()
            app._clear_note()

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
              and app.status.get() == f'"Pick what to copy" is now {new}.',
              (nagged, saved, app.status.get()))
        new_probe = plat.start_hotkeys([("pick", NEW_COMBO)], noop)
        old_probe = plat.start_hotkeys([("pick", old)], noop)
        new_probe.stop()
        old_probe.stop()
        check(f"...registers it with {plat.ui['os_name']} and lets the old one go",
              new_probe.failed == [NEW_COMBO] and old_probe.failed == [], (new_probe.failed, old_probe.failed))
        tray_rows = [row[1] for row in app.tray.items if row[1]] if app.tray else []
        check("...and the tab, the Snip button and the tray menu all show it",
              app.shortcut_texts["pick"].get() == new and app.key_texts["pick"].get() == new
              and any(new in text for text in tray_rows),
              (app.shortcut_texts["pick"].get(), app.key_texts["pick"].get(), tray_rows))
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
                  f'{new} is already the shortcut for "Pick what to copy". '
                  f"Kept {core.display_hotkey(again)}.") and app.settings()["hotkeys"]["again"] == again,
              (changed, app.status.get()))
        app.change_shortcut("again")
        pump(1, until=lambda: app.capture is not None)
        self.key(app.capture, "Escape")
        pump(1, until=lambda: app.capture is None)
        check("Esc in the Change window keeps the old shortcut",
              app.capture is None and app.settings()["hotkeys"]["again"] == again, app.status.get())
        if WINDOWS:
            try:
                self.check_reassignment(old)
            finally:
                app.confirm = app._ask
        app.set_shortcut("pick", old)

    def check_reassignment(self, free):
        """Use the registered key path: Windows sends WM_HOTKEY instead of a Tk key press."""
        app, pump = self.app, self.pump
        before = app.hotkeys.held()
        questions = []

        def request(agree):
            app.confirm = lambda question: questions.append(question) or agree
            app.change_shortcut("answer")
            first = app.capture
            app.hotkeys.fake("pick")
            pump(1, until=lambda: app.capture is not first)

        request(False)
        self.check("using Pick for Answer it asks first and No changes nothing",
                   questions and core.clash_message(NEW_COMBO, "pick") in questions[0] and "Answer it" in questions[0]
                   and app.capture is None and app.hotkeys.held() == before and app.settings()["hotkeys"] == before,
                   (questions, app.status.get()))
        request(True)
        self.key(app.capture, "Escape")
        self.check("Esc while choosing the replacement keeps both shortcuts",
                   app.capture is None and app.hotkeys.held() == before and app.settings()["hotkeys"] == before,
                   app.status.get())
        request(True)
        app.hotkeys.fake("answer")
        pump(1, until=lambda: app.capture is None)
        swapped = dict(before, answer=NEW_COMBO, pick=before["answer"])
        self.check("choosing the previous Answer it shortcut swaps the registrations and the saved keys",
                   app.hotkeys.held() == swapped == app.settings()["hotkeys"]
                   and app.shortcut_texts["answer"].get() == core.display_hotkey(NEW_COMBO), app.status.get())
        request(True)
        for key in ("Control_L", "Alt_L", "Shift_L", free.split("+")[-1].upper()):
            self.key(app.capture, key)
        restored = dict(before, pick=free)
        self.check("choosing a free replacement moves both shortcuts together",
                   app.hotkeys.held() == restored == app.settings()["hotkeys"], app.status.get())

    def section_panel(self):
        """Every tab of the window, at this screen's scaling and at 200 percent."""
        from tkinter import font as tkfont
        app, check, pump = self.app, self.check, self.pump
        base = float(self.root.tk.call("tk", "scaling"))
        for helper in (self.source, self.target):  # they'd sit over the big window in the pictures
            if helper is not None:
                helper.win.withdraw()
        seen, flat, guide = {}, {}, app.settings()["guide"]
        scales = (("100", 1), ("200", 2)) if plat.ui["display_scaling"] else (("100", 1),)

        def look_at(where, win, part):
            try:
                flat[where] = self.flat_widgets(win, part)
            except core.PermissionNeeded:
                flat[where] = ["no picture: Screen Recording is off"]

        try:
            app.save(guide="done")
            for label, factor in scales:
                self.root.tk.call("tk", "scaling", base * factor)
                app.rebuild_panel()
                app.show_panel()
                pump(0.5)
                opened = []
                # every tab, then back to the first: on a Mac a page could come back undrawn
                for index, name in [*enumerate(app.tab_names), (0, app.tab_names[0] + " again")]:
                    app.notebook.select(index)
                    pump(0.3)
                    opened.append(app.notebook.index("current") == index)
                    self.window_shot(f"-{label}-{name.lower().replace(' ', '-')}", app.panel)
                    look_at(f"{label} {name}", app.panel, app.notebook.select())
                app.show_guide()  # put up over the picture of the screens, then skipped
                pump(0.3)
                self.window_shot(f"-{label}-first-steps", app.panel)
                look_at(f"{label} First steps", app.panel, app.guide)
                app.skip_guide()
                pump(0.3)
                look_at(f"{label} the picture after them", app.panel, app.picture)
                seen[label] = {"tabs": all(opened) and len(opened) == len(app.tab_names) + 1,
                               "size": (app.panel.winfo_width(), app.panel.winfo_height()),
                               "line": tkfont.Font(root=self.root, font=app.look.text).metrics("linespace")}
                app.open_answer_options()  # the Answer it options window, built for this scaling
                options = app.answer_options.win
                pump(20, until=lambda: app.answer_options.states)  # the real CLIs' status commands
                self.window_shot(f"-{label}-answer-options", options)
                look_at(f"{label} Answer it options", options, options)
                seen[label]["options"] = (options.winfo_width(), options.winfo_height())
                app.answer_options.close()
        finally:
            if app.answer_options is not None:
                app.answer_options.close()
            self.root.tk.call("tk", "scaling", base)
            app.save(guide=guide)
            app.rebuild_panel()
            pump(0.3)
        check(f"every tab of the window opens ({', '.join(app.tab_names)})",
              all(row["tabs"] for row in seen.values()) and len(seen) == len(scales), seen)
        check("...and draws everything on it, each time it's opened: no words, text box, number box or "
              "check box left blank", flat and not any(flat.values()),
              {where: rows for where, rows in flat.items() if rows}, needs=("screen",))
        if not plat.ui["display_scaling"]:  # macOS scales a Retina screen itself; Tk's scaling leaves text as is
            fits = all(width <= SMALL_MAC[0] and height <= SMALL_MAC[1] - 60
                       for width, height in (seen["100"]["size"], seen["100"]["options"]))
            print(f"NOTE at 100 percent the window is {seen['100']['size']} and Answer it options "
                  f"{seen['100']['options']}; at most {SMALL_MAC[0]} x {SMALL_MAC[1] - 60} fits", flush=True)
            check("the window and the Answer it options window fit the smallest Mac screen, 1280 x 800", fits, seen)
            return
        fits = all(width <= SCREEN_AT_200[0] and height <= SCREEN_AT_200[1] - 80
                   for width, height in (seen["200"]["size"], seen["200"]["options"]))
        check("at 200 percent the text is twice as tall and the window and the Answer it options window still "
              "fit a 2560 x 1440 screen", seen["200"]["line"] >= 1.9 * seen["100"]["line"] and fits, seen)


def run(root, app, shot_path=None, only=None):
    return SelfTest(root, app, shot_path, only).run()
