"""The instruction box: when Answer it asks a CLI, a small card opens by the question for what to
do ("Answer the question", "Pick the cheapest", "Write it as me"), with a grey suggestion: the last
instruction used on this site, else "Answer the question". Right arrow or Tab takes the suggestion
(only with the caret at the end), Enter sends what's typed or, with nothing typed, the suggestion,
Esc cancels. The run reads the question while it's open, so it costs no time.

It must have the keyboard to be useful, and an app can't always take it (macOS 27 is strict about
that; on jackmb the hotkey's box took it all three ways tried, docs/plans/2026-12-09-ask-cli.html,
M0). So 300 ms after it opens it looks: without the keys it says "Click here to type" and holds the
suggestion, selected, so a click and Enter are all it takes.

The same card asks back (ask()): the CLI's question over an empty field for the person's answer.
"""
import time
import tkinter as tk
from contextlib import contextmanager
from tkinter import font as tkfont

from PIL import Image, ImageDraw, ImageTk

from . import answer, plat, ui
from .orb import HIDE_S, overlaps, place, screen_of

WIDTH = 420  # at 100 percent
FOCUS_CHECK_MS = 300
CLICK_TO_TYPE = "Click here to type"
KEYS_HINT = "Enter asks   → or Tab takes the grey words   Esc cancels"
BACK_HINT = "Enter answers   Esc stops   It sees only the page: never give it a password or a code"


def suggestion(recent, key, default=answer.DEFAULT_INSTRUCTION):
    """The grey words the box offers: what was last asked on this site, else default (or Answer the question).

    >>> suggestion({"chrome|canvas": "Pick the best answer"}, "chrome|canvas")
    'Pick the best answer'
    >>> suggestion({"chrome|canvas": "Pick the best answer"}, "chrome|gmail"), suggestion({}, "x")
    ('Answer the question', 'Answer the question')
    >>> suggestion({"x": "   "}, "x", default="Pick the shortest"), suggestion({}, "y", default="  ")
    ('Pick the shortest', 'Answer the question')
    """
    kept = (recent or {}).get(key)
    if isinstance(kept, str) and kept.strip():
        return kept.strip()
    fallback = (default or "").strip() if isinstance(default, str) else ""
    return fallback or answer.DEFAULT_INSTRUCTION


def ghost(typed, offered):
    """The rest of the suggestion after what's typed, shown grey after it: all of it before
    anything is typed, the rest while the typing matches its start (case aside), else nothing.

    >>> ghost("", "Answer the question"), ghost("ans", "Answer the question"), ghost("pick", "Answer the question")
    ('Answer the question', 'wer the question', '')
    >>> ghost("Answer the question", "Answer the question"), ghost("x", "")
    ('', '')
    """
    if not offered or len(typed) >= len(offered) or not offered.lower().startswith(typed.lower()):
        return ""
    return offered[len(typed):]


def to_send(typed, offered):
    """What Enter sends: the typed words, or the suggestion when nothing is typed.

    >>> to_send("  pick blue ", "Answer the question"), to_send("   ", "Answer the question")
    ('pick blue', 'Answer the question')
    """
    return typed.strip() or offered


def cycle_history(items, index, direction, draft=""):
    """Step through recent instructions with Up (direction=-1) and Down (direction=1).
    items is newest-first; index is None while editing draft.

    >>> items = ["Pick blue", "Shortest"]
    >>> cycle_history(items, None, -1, "my ")
    (0, 'Pick blue')
    >>> cycle_history(items, 0, -1, "my ")
    (1, 'Shortest')
    >>> cycle_history(items, 1, 1, "my ")
    (0, 'Pick blue')
    >>> cycle_history(items, 0, 1, "my ")
    (None, 'my ')
    """
    if not items:
        return None, draft
    if direction < 0:
        nxt = 0 if index is None else min(index + 1, len(items) - 1)
        return nxt, items[nxt]
    if index is None or index <= 0:
        return None, draft
    nxt = index - 1
    return nxt, items[nxt]


class AskBox:
    """The card. root: the app's Tk root; px(n): n at 100 percent in this screen's units. on_send
    (instruction) and on_cancel() are called once, then it's gone."""

    def __init__(self, root, px, on_send, on_cancel):
        self.root, self.px, self.on_send, self.on_cancel = root, px, on_send, on_cancel
        self.top = self.entry = self.ghost_label = self.hint = self.question_item = None
        self.title_item = self.status_item = None
        self.offered = ""
        self.images = []
        self.done = False
        self.click_to_type = False
        self.checking = None
        self.at = None
        self.front = None
        self.history = ()
        self.history_index = None
        self.draft = ""
        self._hint_text = KEYS_HINT

    def open(self, area, offered, question=None, title=None, status=None, history=()):
        """Up by area, offering offered (grey); question: the CLI's question, for an ask-back;
        title & status: header naming who is asked about what when prompting upfront."""
        self.offered = offered if question is None else ""
        self.history = tuple(dict.fromkeys(h for h in history if isinstance(h, str) and h.strip())) if question is None else ()
        self.history_index = None
        self.draft = ""
        px = self.px
        top = self.top = tk.Toplevel(self.root)
        top.withdraw()
        top.title("SnipJack: what to do")
        key = plat.overlay_window(top, "card")
        bg = key or ui.FACE
        if key is None:
            top.configure(bg=bg)
        words = tkfont.Font(root=self.root, family=plat.ui["font"], size=plat.ui["text_size"] + 1)
        small = tkfont.Font(root=self.root, family=plat.ui["font"], size=plat.ui["small_size"])
        display_font = plat.ui["display_font"] if plat.ui["display_font"] in tkfont.families(self.root) else plat.ui["font"]
        btn_font = tkfont.Font(root=self.root, family=display_font, size=plat.ui["small_size"], weight="bold")
        pad, radius = px(12), px(12)
        width = px(WIDTH)
        canvas = tk.Canvas(top, bg=bg, highlightthickness=0, bd=0)
        canvas.pack(fill="both", expand=True)
        y = pad
        self.question_item = self.title_item = self.status_item = None
        if question is not None:
            self.question_item = canvas.create_text(pad, y, text=question, anchor="nw", width=width - 2 * pad,
                                                    fill=ui.INK, font=words)
            y = canvas.bbox(self.question_item)[3] + px(8)
        elif title:
            self.title_item = canvas.create_text(pad, y, text=title, anchor="nw",
                                                 width=width - 2 * pad - px(110), fill=ui.INK, font=small)
            self.status_item = canvas.create_text(width - pad, y, text=status or "", anchor="ne",
                                                  fill=ui.MUTED, font=small)
            y = canvas.bbox(self.title_item)[3] + px(6)
        line = words.metrics("linespace")
        entry_h = line + px(10)
        btn_label = "Send" if question is not None else "Ask"
        btn_w = max(px(46), btn_font.measure(btn_label) + px(18))
        entry_w = width - 2 * pad - btn_w - px(6)
        entry = tk.Entry(canvas, font=words, bd=0, relief="flat", bg=ui.FIELD, fg=ui.INK, insertbackground=ui.INK,
                         highlightthickness=1, highlightbackground=ui.RULE, highlightcolor=ui.BLUE)
        canvas.create_window(pad, y, window=entry, anchor="nw", width=entry_w, height=entry_h)
        ask_btn = tk.Label(canvas, text=btn_label, font=btn_font, bg=ui.BLUE, fg=ui.ON_INK, cursor="hand2",
                           bd=0, padx=0, pady=0)
        ask_btn.bind("<Enter>", lambda _e: ask_btn.configure(bg=ui.BLUE_DEEP))
        ask_btn.bind("<Leave>", lambda _e: ask_btn.configure(bg=ui.BLUE))
        ask_btn.bind("<Button-1>", self.send)
        canvas.create_window(pad + entry_w + px(6), y, window=ask_btn, anchor="nw", width=btn_w, height=entry_h)
        y += entry_h + px(6)
        hint_text = KEYS_HINT if question is None else BACK_HINT
        if question is None and len(self.history) > 1:
            hint_text = f"{KEYS_HINT}   ↑/↓ recent"
        self._hint_text = hint_text
        hint = canvas.create_text(pad, y, text=hint_text,
                                  anchor="nw", fill=ui.MUTED, font=small, width=width - 2 * pad)
        height = canvas.bbox(hint)[3] + pad
        self.hint, self.canvas, self.entry = hint, canvas, entry
        if key is not None:
            card = Image.new("RGBA", (width * 4, height * 4), (0, 0, 0, 0))
            ImageDraw.Draw(card).rounded_rectangle((0, 0, width * 4 - 1, height * 4 - 1), radius=radius * 4,
                                                   fill=ui.FACE, outline=ui.EDGE, width=4)
            card = card.resize((width, height), Image.LANCZOS)
            if key.startswith("#"):
                ground = Image.new("RGBA", card.size, key)
                ground.paste(card, mask=card.getchannel("A").point(lambda a: 255 if a >= 128 else 0))
                card = ground.convert("RGB")
            self.images = [ImageTk.PhotoImage(card, master=self.root)]
            canvas.create_image(0, 0, image=self.images[0], anchor="nw")
            canvas.tag_lower(canvas.find_all()[-1])
        else:
            self.images = []
        canvas.configure(width=width, height=height)
        # the grey suggestion: a label over the entry, just after what's typed
        self.ghost_label = tk.Label(entry, text="", bg=ui.FIELD, fg=ui.MUTED, font=words, bd=0, padx=0, pady=0)
        self.ghost_label.bind("<Button-1>", lambda _e: (entry.focus_force(), "break")[1])
        self.words_font = words
        for sequence, handler in (("<Return>", self.send), ("<KP_Enter>", self.send), ("<Escape>", self.cancel),
                                  ("<Right>", self.take), ("<Tab>", self.take),
                                  ("<Up>", lambda _e: self._cycle(-1)), ("<Down>", lambda _e: self._cycle(1)),
                                  ("<KeyRelease>", self.update_ghost),
                                  ("<KeyPress>", self._on_key_press), ("<FocusIn>", self.focused),
                                  ("<Button-1>", self.focused)):
            entry.bind(sequence, handler)
        top.bind("<Escape>", self.cancel)
        monitors = plat.monitors() or [plat.virtual_screen()]
        x, y0 = place(area, screen_of(area, monitors), (width, height))
        self.at = (x, y0, x + width, y0 + height)
        top.geometry(f"{width}x{height}+{x}+{y0}")
        self.front = plat.remember_front()
        top.deiconify()
        top.lift()
        plat.overlay_shown(top, (x, y0, width, height), "card")
        entry.focus_force()
        self.update_ghost()
        self.checking = self.root.after(FOCUS_CHECK_MS, self.check_focus)

    def set_status(self, text):
        if self.top is not None and self.status_item is not None and self.canvas is not None:
            self.canvas.itemconfigure(self.status_item, text=text)

    def at_end(self):
        """The caret after the last character (Tk counts an emoji as two, so not len())."""
        return self.entry.index("insert") == self.entry.index("end")

    @contextmanager
    def hidden(self, rect=None):
        """See-through while the screen is copied, when it's up and (given rect) over rect, as the
        orb is: the question's picture never holds the box."""
        top = self.top
        if top is None or self.at is None or (rect is not None and not overlaps(self.at, rect)):
            yield
            return
        try:
            plat.overlay_visible(top, False)
            time.sleep(HIDE_S)
            yield
        finally:
            if self.top is top and top.winfo_exists():
                plat.overlay_visible(top, True)

    def has_keys(self):
        try:
            return self.top is not None and self.root.focus_get() is self.entry
        except (KeyError, tk.TclError):
            return False

    def check_focus(self):
        """Without the keyboard: say Click here to type, the suggestion in the field, selected."""
        self.checking = None
        if self.done or self.has_keys():
            return
        self.click_to_type = True
        self.canvas.itemconfigure(self.hint, text=CLICK_TO_TYPE, fill=ui.BLUE)
        if self.offered and not self.entry.get():
            self.entry.insert(0, self.offered)
            self.entry.select_range(0, "end")
            self.entry.icursor("end")
        self.update_ghost()

    def focused(self, _event=None):
        if self.click_to_type and self.top is not None:
            self.canvas.itemconfigure(self.hint, text=self._hint_text, fill=ui.MUTED)
            self.entry.focus_force()

    def _on_key_press(self, event=None):
        if event is not None and event.keysym not in ("Up", "Down", "Return", "KP_Enter", "Escape", "Tab", "Right"):
            self.history_index = None
        self.update_ghost_later(event)

    def _cycle(self, direction):
        if not self.history or self.top is None:
            return "break"
        if self.history_index is None:
            self.draft = self.entry.get()
        self.history_index, text = cycle_history(self.history, self.history_index, direction, self.draft)
        self.entry.delete(0, "end")
        if text:
            self.entry.insert(0, text)
        self.entry.icursor("end")
        self.update_ghost()
        return "break"

    def update_ghost_later(self, _event=None):
        if self.top is not None:
            self.root.after_idle(self.update_ghost)

    def update_ghost(self, _event=None):
        if self.top is None or self.ghost_label is None:
            return
        rest = ghost(self.entry.get(), self.offered)
        at_end = self.at_end()
        if rest and at_end and not self.entry.selection_present():
            x = self.words_font.measure(self.entry.get()) + 1
            self.ghost_label.configure(text=rest)
            self.ghost_label.place(x=x, rely=0.5, anchor="w")
        else:
            self.ghost_label.place_forget()

    def take(self, event=None):
        """Right arrow or Tab: the rest of the suggestion, when the caret is at the end; else Right
        moves the caret as ever, and Tab does nothing (it never leaves the box)."""
        typed = self.entry.get()
        rest = ghost(typed, self.offered)
        if rest and self.at_end() and not self.entry.selection_present():
            self.entry.insert("end", rest)
            self.entry.icursor("end")
            self.update_ghost()
            return "break"
        if event is not None and event.keysym == "Tab":
            return "break"
        self.update_ghost_later()
        return None

    def send(self, _event=None):
        if self.done:
            return "break"
        text = to_send(self.entry.get(), self.offered)
        if not text:
            return "break"
        self._finish()
        self.on_send(text)
        return "break"

    def cancel(self, _event=None):
        if self.done:
            return "break"
        self._finish(restore_front=True)
        self.on_cancel()
        return "break"

    def close(self, restore_front=False):
        """Gone without a word to the run (the run ended on its own)."""
        self._finish(restore_front=restore_front)

    def _finish(self, restore_front=False):
        self.done = True
        if self.checking is not None:
            try:
                self.root.after_cancel(self.checking)
            except tk.TclError:
                pass
            self.checking = None
        front, self.front = self.front, None
        top, self.top = self.top, None
        if top is not None and top.winfo_exists():
            top.destroy()
        if restore_front:
            plat.return_front(front)
