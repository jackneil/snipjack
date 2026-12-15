"""The Answer it options window: which helper Answer it asks (Claude, Codex or the chat window
picked as the paste spot), each marked with what's on this computer, the About me note sent along
with each question, Submit, how it types, what must look the same before it clicks, and one line on
what goes where.

Whether a CLI is here and signed in takes a moment to learn (a status command each, run on a
worker thread with the scrubbed environment); the window opens at once and fills the marks in.
"""
import logging
import threading
import tkinter as tk
import traceback
from tkinter import font as tkfont

from . import asker, core, plat, ui

PRIVACY = ("The picture of the question, your instruction and About me go to Anthropic or OpenAI under your own "
           "account. Nothing else is sent.")
LOOKING = "Looking..."
CHAT_NOTE = "uses the paste spot on the Snip tab"
log = logging.getLogger("snipper")
POLL_MS = 100  # how often the window looks whether the lookup thread is done
SAVE_AFTER_MS = 700  # About me is saved this long after the typing stops, and when the window closes
DIGIT_FONTS = ("Consolas", "Menlo", "Courier New", "Courier")  # fallbacks whose digits all have one width


def even_digits(measure):
    """Whether all ten digits are one width in a font (measure(text) -> pixels), so a count that
    changes doesn't jiggle the words after it.

    >>> even_digits(lambda text: 7 * len(text)), even_digits(lambda text: 4 if text == "1" else 7)
    (True, False)
    """
    return len({measure(digit) for digit in "0123456789"}) == 1


def counter_words(count, most=core.ABOUT_MAX):
    """The count under About me.

    >>> counter_words(0), counter_words(1000)
    ('0 of 1000', '1000 of 1000')
    """
    return f"{count} of {most}"


class AnswerOptions:
    """The window, opened from the Snip tab. app: the SnipJack app. Each CLI is looked up with
    asker.look_up, or app.cli_states_hook (the self-test's stand-in) when that's set."""

    def __init__(self, app):
        self.app = app
        self.win = self.about = self.count = self.instruction = None
        self.marks = {}  # kind -> StringVar beside its choice
        self.states = {}  # kind -> (Found, signed in), once learned
        self.saving = self.saving_instruction = None
        self.built_at = None  # the scaling it was built for
        self.backend_var = tk.StringVar(master=app.root)

    def open(self):
        """Up, in front; built again when the display scaling changed since."""
        app = self.app
        if self.win is not None and self.win.winfo_exists():
            if self.built_at == app.px(1000):
                self.win.deiconify()
                self.win.lift()
                self.win.focus_force()
                return
            self.close()
        self._build()
        self.refresh()

    def _build(self):
        app = self.app
        px, look = app.px, app._look()
        self.built_at = px(1000)
        wrap = px(460)
        win = self.win = tk.Toplevel(app.root, bg=ui.FACE)
        win.title("Answer it options")
        win.resizable(False, False)
        page = tk.Frame(win, bg=ui.FACE, padx=px(20), pady=px(14))
        page.pack(fill="both", expand=True)

        box, inside = look.box(page, "ASK WITH")
        box.pack(fill="x")
        chosen = app.settings()["answer"]["backend"]
        self.backend_var.set(chosen if chosen != "auto" else "")
        for kind, name in (("claude", "Claude"), ("codex", "Codex"), ("chat", "The chat window I picked")):
            row = tk.Frame(inside, bg=ui.FIELD)
            row.pack(anchor="w", fill="x", pady=px(2))
            look.radio(row, name, self.backend_var, kind, self.save_backend).pack(side="left")
            mark = self.marks[kind] = tk.StringVar(master=app.root, value=CHAT_NOTE if kind == "chat" else LOOKING)
            look.words(row, textvariable=mark, kind="small", fg=ui.MUTED, wrap=look.box_wrap(wrap) - px(150)).pack(
                side="left", padx=(px(10), 0))
        look.words(inside, kind="small", fg=ui.MUTED, wrap=look.box_wrap(wrap),
                   text="Claude and Codex run on this computer, signed in as you, and nothing opens on the screen. "
                        "Sign in once in a terminal: claude, or codex login.").pack(anchor="w", pady=(px(4), 0))

        box, inside = look.box(page, "WHAT TO ASK")
        box.pack(fill="x", pady=(px(8), 0))
        entry = self.instruction = tk.Entry(inside, font=look.text, bg=ui.FIELD, fg=ui.INK, insertbackground=ui.INK,
                                            relief="flat", bd=0, highlightthickness=max(1, px(1)),
                                            highlightbackground=ui.MUTED, highlightcolor=ui.BLUE)
        entry.pack(fill="x")
        entry.insert(0, app.settings()["answer"]["instruction"])
        entry.bind("<KeyRelease>", self.instruction_typed)
        entry.bind("<FocusOut>", lambda _e: self.save_instruction())
        look.words(inside, kind="small", fg=ui.MUTED, wrap=look.box_wrap(wrap),
                   text="Sent with the picture (leave blank for 'Answer the question').").pack(anchor="w", pady=(px(3), 0))
        app.answer_prompt_var.set(bool(app.settings()["answer"]["prompt"]))
        look.check(inside, "Ask what to do before each run", app.answer_prompt_var, app.save_answer_options).pack(
            anchor="w", pady=(px(4), 0))

        box, inside = look.box(page, "ABOUT ME")
        box.pack(fill="x", pady=(px(8), 0))
        look.words(inside, kind="small", fg=ui.MUTED, wrap=look.box_wrap(wrap),
                   text="Sent with each question, for answers that need to know you: your name, your job, how you "
                        "write.").pack(anchor="w")
        about = self.about = tk.Text(inside, height=3, width=1, wrap="word", font=look.text, bg=ui.FIELD, fg=ui.INK,
                                     insertbackground=ui.INK, relief="flat", bd=0, highlightthickness=max(1, px(1)),
                                     highlightbackground=ui.MUTED, highlightcolor=ui.BLUE, padx=px(6), pady=px(4),
                                     undo=True)
        about.pack(fill="x", pady=(px(4), 0))
        about.insert("1.0", app.settings()["answer"]["about"])
        about.edit_modified(False)
        about.bind("<<Modified>>", self.typed)
        about.bind("<FocusOut>", lambda _e: self.save_about())
        about.bind("<Tab>", lambda _e: (about.tk_focusNext().focus_set(), "break")[1])  # Tab leaves, as in a form
        self.count = tk.StringVar(master=app.root)
        counter = look.words(inside, textvariable=self.count, kind="small", fg=ui.MUTED)
        counter.configure(font=self.digit_font(look))
        counter.pack(anchor="e", pady=(px(2), 0))
        self.show_count()

        box, inside = look.box(page, "AFTER IT ANSWERS")
        box.pack(fill="x", pady=(px(8), 0))
        app.answer_submit_var.set(bool(app.settings()["answer"]["submit"]))
        look.check(inside, "Press Submit after a choice", app.answer_submit_var, app.save_answer_options).pack(
            anchor="w")
        look.words(inside, kind="small", fg=ui.MUTED, wrap=look.box_wrap(wrap),
                   text="Only when the page has one Submit, Next, Continue, Done or Finish button, and never after "
                        "a typed answer.").pack(anchor="w", pady=(px(2), 0))

        look.words(inside, kind="small", fg=ui.INK, text="When it types an answer").pack(anchor="w", pady=(px(8), 0))
        app.answer_type_var.set(app.settings()["answer"]["type_like"])
        look.radio(inside, "Quick keystrokes", app.answer_type_var, "fast", app.save_answer_options).pack(anchor="w")
        look.radio(inside, "Like a person typing", app.answer_type_var, "human", app.save_answer_options).pack(
            anchor="w")
        look.words(inside, kind="small", fg=ui.MUTED, wrap=look.box_wrap(wrap),
                   text="A paste arrives all at once, which a page can see. Keystrokes arrive one at a time. Like a "
                        "person adds the pauses and the odd corrected key a page sees from someone at a keyboard. "
                        "It still never presses Enter.").pack(anchor="w", pady=(px(2), 0))

        box, inside = look.box(page, "BEFORE IT CLICKS")
        box.pack(fill="x", pady=(px(8), 0))
        look.words(inside, kind="small", fg=ui.INK, text="Stop if the question changed while it was answered").pack(
            anchor="w")
        app.answer_recheck_var.set(app.settings()["answer"]["recheck"])
        look.radio(inside, "Anywhere in the area", app.answer_recheck_var, "area", app.save_answer_options).pack(
            anchor="w")
        look.radio(inside, "Only around the choices it clicks", app.answer_recheck_var, "choices",
                   app.save_answer_options).pack(anchor="w")
        look.words(inside, kind="small", fg=ui.MUTED, wrap=look.box_wrap(wrap),
                   text="Use the second when the page has a countdown timer, a progress bar or anything else that "
                        "moves by itself. The rows of the choices it clicks still have to look the same, so a page "
                        "that moved on to the next question is never clicked.").pack(anchor="w", pady=(px(2), 0))

        look.words(page, kind="small", fg=ui.MUTED, wrap=wrap, text=PRIVACY).pack(anchor="w", pady=(px(10), 0))
        bottom = tk.Frame(page, bg=ui.FACE)
        bottom.pack(fill="x", pady=(px(10), 0))
        ui.Button(bottom, look, text="Close", command=self.close).pack(side="right")
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<Escape>", lambda _e: self.close())
        win.update_idletasks()
        panel = app.panel
        if panel is not None and panel.winfo_exists() and panel.state() == "normal":
            win.geometry(f"+{panel.winfo_rootx() + px(30)}+{panel.winfo_rooty() + px(30)}")
        win.focus_force()

    def digit_font(self, look):
        """The small font if its digits are one width, else one that's like it with even digits."""
        small = tkfont.Font(root=self.app.root, font=look.small)
        if even_digits(small.measure):
            return look.small
        families = set(tkfont.families(self.app.root))
        for family in (plat.ui["display_font"], *DIGIT_FONTS):
            if family in families:
                candidate = tkfont.Font(root=self.app.root, family=family, size=look.small[1])
                if even_digits(candidate.measure):
                    return (family, look.small[1])
        return look.small

    # -- what's on this computer, learned off the Tk thread --

    def refresh(self):
        """Look for both CLIs again, on a worker thread; the marks fill in when it's done."""
        for kind in asker.KINDS:
            self.marks[kind].set(LOOKING)
        win, root, states = self.win, self.app.root, {}

        look_up = self.app.cli_states_hook or asker.look_up

        def work():  # never touches Tk: a thread can't, unless Tk's mainloop runs
            for kind in asker.KINDS:
                try:
                    states[kind] = look_up(kind)
                except Exception:  # noqa: BLE001 - a lookup that breaks is shown, and logged, not raised
                    log.error(traceback.format_exc())
                    states[kind] = (asker.Found(kind, None, "missing"), None)
        worker = threading.Thread(target=work, name="answer-options", daemon=True)
        worker.start()

        def poll():
            if win is not self.win:  # closed, or opened again since
                return
            if worker.is_alive():
                root.after(POLL_MS, poll)
            else:
                self.learned(win, states)
        root.after(POLL_MS, poll)

    def learned(self, win, states):
        if win is not self.win or win is None or not win.winfo_exists():
            return
        self.states = states
        for kind, (found, signed) in states.items():
            self.marks[kind].set(asker.state_words(found.state, signed))
        if not self.backend_var.get():  # "auto": show which it would ask now
            kind, _path = asker.pick_backend("auto", {k: found for k, (found, _s) in states.items()},
                                             {k: signed for k, (_f, signed) in states.items()})
            self.backend_var.set(kind)

    # -- saving --

    def save_backend(self):
        value = self.backend_var.get()
        if value in core.ANSWER_BACKENDS:
            self.app.save(answer=dict(self.app.settings()["answer"], backend=value))
            self.app._refresh_panel()

    def text(self):
        return self.about.get("1.0", "end-1c") if self.about is not None else ""

    def typed(self, _event=None):
        """Each change: held to ABOUT_MAX characters, counted, and saved a moment after the typing stops."""
        about = self.about
        if about is None or not about.edit_modified():
            return
        about.edit_modified(False)
        over = len(self.text()) - core.ABOUT_MAX
        if over > 0:
            about.delete(f"1.0 + {core.ABOUT_MAX} chars", "end-1c")
            about.edit_modified(False)
            about.bell()
        self.show_count()
        if self.saving is not None:
            self.app.root.after_cancel(self.saving)
        self.saving = self.app.root.after(SAVE_AFTER_MS, self.save_about)

    def show_count(self):
        if self.count is not None:
            self.count.set(counter_words(len(self.text())))

    def save_about(self):
        if self.saving is not None:
            try:
                self.app.root.after_cancel(self.saving)
            except tk.TclError:
                pass
            self.saving = None
        if self.about is None or not self.about.winfo_exists():
            return
        about = self.text()[:core.ABOUT_MAX]
        settings = self.app.settings()["answer"]
        if about != settings["about"]:
            self.app.save(answer=dict(settings, about=about))

    def instruction_text(self):
        return self.instruction.get() if self.instruction is not None else ""

    def instruction_typed(self, _event=None):
        entry = self.instruction
        if entry is None:
            return
        text = entry.get()
        if len(text) > core.INSTRUCTION_MAX:
            pos = entry.index("insert")
            entry.delete(core.INSTRUCTION_MAX, "end")
            entry.icursor(min(pos, core.INSTRUCTION_MAX))
            entry.bell()
        if self.saving_instruction is not None:
            self.app.root.after_cancel(self.saving_instruction)
        self.saving_instruction = self.app.root.after(SAVE_AFTER_MS, self.save_instruction)

    def save_instruction(self):
        if self.saving_instruction is not None:
            try:
                self.app.root.after_cancel(self.saving_instruction)
            except tk.TclError:
                pass
            self.saving_instruction = None
        if self.instruction is None or not self.instruction.winfo_exists():
            return
        instr = self.instruction_text().strip()[:core.INSTRUCTION_MAX]
        settings = self.app.settings()["answer"]
        if instr != settings["instruction"]:
            self.app.save(answer=dict(settings, instruction=instr))

    def close(self):
        self.save_instruction()
        self.save_about()
        self.app._refresh_panel()
        win, self.win = self.win, None
        self.about = self.instruction = None
        if win is not None and win.winfo_exists():
            win.destroy()
