"""The look of the windows: one palette, the ttk styles, and the few widgets drawn here instead of
taken from the OS. Every color is set, none is left to the OS, so the windows read the same on
Windows and on a Mac in light or dark appearance. Sizes and font names come from plat.ui."""
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

from PIL import Image, ImageDraw, ImageTk

from . import plat

# The faceplate: putty, near-white fields and boxes, hairlines, and one ink for text and the dark strips.
FACE, FIELD, RULE, INK, MUTED = "#ecebe6", "#fbfaf7", "#c4c1b7", "#17191c", "#5a5c5f"
HOVER = "#dddbd2"
EDGE = "#807d75"  # a button's edge: 3.4:1 on FACE, 3.9:1 on FIELD, 4.3:1 on INK
# Two colors that mean something: red is where it copies from, blue is where it pastes, the same
# two that Show what's picked draws on the screen. Green is a watch that's on.
RED, BLUE, GREEN = "#e01b4c", "#1a5fb4", "#1f7a3f"
WARN, STOP = "#8f4a00", "#b42318"
# Blue is also the button that pastes: a darker blue under the mouse, a pale tint behind an outline
# button under the mouse, and the shortcut's lighter words on blue (4.5:1).
BLUE_DEEP, BLUE_TINT, KEYS_ON_BLUE = "#154c91", "#e6eefa", "#cfdcf0"
# On the dark strips (the tabs, the status line, the little picture of the screens).
ON_INK, DIM_ON_INK, INK_HOVER = "#f4f2ec", "#a4a8ae", "#2c3038"
SCREEN, SCREEN_EDGE, RED_ON_INK, BLUE_ON_INK, LAMP_ON = "#2a2e35", "#555b65", "#ff4d74", "#58a6ff", "#3ddc84"

BUTTONS = {  # kind -> (edge, fill, text, shortcut text), then the same under the mouse, then pressed
    "plain": ((EDGE, FIELD, INK, MUTED), (EDGE, HOVER, INK, MUTED), (INK, INK, ON_INK, DIM_ON_INK)),
    "go": ((BLUE, BLUE, ON_INK, KEYS_ON_BLUE), (BLUE_DEEP, BLUE_DEEP, ON_INK, KEYS_ON_BLUE),
           (INK, INK, ON_INK, DIM_ON_INK)),
    "outline": ((BLUE, FIELD, BLUE, BLUE), (BLUE, BLUE_TINT, BLUE, BLUE), (BLUE, BLUE, ON_INK, ON_INK)),  # a way out
    "quiet": ((RULE, FACE, STOP, STOP), (STOP, FIELD, STOP, STOP), (STOP, STOP, ON_INK, ON_INK)),  # for Delete
    "active_green": ((GREEN, "#e6f4ea", GREEN, GREEN), (GREEN, "#d5ecd9", GREEN, GREEN),
                     (GREEN, GREEN, ON_INK, ON_INK)),
    "active_blue": ((BLUE, BLUE_TINT, BLUE, BLUE), (BLUE, "#d5e4f7", BLUE, BLUE),
                    (BLUE, BLUE, ON_INK, ON_INK)),
}


class Look:
    """The fonts, the ttk styles and the drawn pictures for one display scaling. Made again when
    the scaling changes: the pictures and the style sizes are in pixels."""

    def __init__(self, root, px):
        self.root, self.px = root, px
        self.scale = px(1000)
        u = plat.ui
        display = u["display_font"] if u["display_font"] in tkfont.families(root) else u["font"]
        self.text = (u["font"], u["text_size"])
        self.small = (u["font"], u["small_size"])
        self.value = (u["font"], u["value_size"], "bold")
        self.label = (display, u["label_size"], "bold")
        self.button = (display, u["button_size"], "bold")
        self.keys = (display, u["small_size"])
        self.step = (display, u["step_size"], "bold")
        self.tab = (display, u["tab_size"], "bold")
        grounds = ((bg, on) for bg in (FACE, FIELD) for on in (False, True))
        self.checks, self.radios = {}, {}
        for bg, on in grounds:
            self.checks[bg, on] = ImageTk.PhotoImage(check_image(px(16), on, bg), master=root)
            self.radios[bg, on] = ImageTk.PhotoImage(radio_image(px(16), on, bg), master=root)
        self.icons = {name: ImageTk.PhotoImage(icon_image(name, px(14)), master=root) for name in ICONS}
        self.measured = {}
        self._styles()

    def metrics(self, font):
        """(a font that measures words, the height of a line) for one of this look's fonts, asked
        of Tk once each."""
        if font not in self.measured:
            found = tkfont.Font(root=self.root, font=font)
            self.measured[font] = found, found.metrics("linespace")
        return self.measured[font]

    def _styles(self):
        px = self.px
        style = ttk.Style(self.root)
        style.theme_use("clam")  # drawn by Tk itself: it honors every color, on both systems
        style.configure(".", background=FACE, foreground=INK, font=self.text, bordercolor=RULE, lightcolor=FACE,
                        darkcolor=FACE, troughcolor=FACE, focuscolor=BLUE, selectbackground=BLUE,
                        selectforeground=ON_INK, insertcolor=INK)
        for name in ("TEntry", "TSpinbox"):
            style.configure(name, fieldbackground=FIELD, foreground=INK, bordercolor=MUTED, lightcolor=FIELD,
                            darkcolor=FIELD, insertcolor=INK, padding=(px(6), px(4)))
            style.map(name, bordercolor=[("focus", BLUE)], lightcolor=[("focus", BLUE)], darkcolor=[("focus", BLUE)],
                      fieldbackground=[("disabled", FACE)])
        style.configure("TSpinbox", arrowsize=px(11), arrowcolor=INK, background=FIELD, padding=(px(6), px(3)))
        style.map("TSpinbox", background=[("pressed", RULE), ("active", HOVER)])
        style.layout("TCheckbutton", [("Checkbutton.padding", {"sticky": "nswe", "children": [
            ("Checkbutton.focus", {"side": "left", "sticky": "w", "children": [
                ("Checkbutton.label", {"sticky": "nswe"})]})]})])  # the box is our own picture
        style.configure("TCheckbutton", background=FACE, foreground=INK, padding=(0, px(2)))
        style.map("TCheckbutton", background=[("active", FACE)], foreground=[("disabled", MUTED)])
        style.layout("TRadiobutton", [("Radiobutton.padding", {"sticky": "nswe", "children": [
            ("Radiobutton.focus", {"side": "left", "sticky": "w", "children": [
                ("Radiobutton.label", {"sticky": "nswe"})]})]})])  # the dot is our own picture too
        style.configure("TRadiobutton", background=FACE, foreground=INK, padding=(0, px(2)))
        style.map("TRadiobutton", background=[("active", FACE)], foreground=[("disabled", MUTED)])
        for name in ("Box.TCheckbutton", "Box.TRadiobutton"):  # the same, inside a box
            style.configure(name, background=FIELD)
            style.map(name, background=[("active", FIELD)], foreground=[("disabled", MUTED)])
        style.configure("Vertical.TScrollbar", background=RULE, troughcolor=FACE, bordercolor=FACE, lightcolor=RULE,
                        darkcolor=RULE, arrowcolor=INK, arrowsize=px(14), gripcount=0)
        style.map("Vertical.TScrollbar", background=[("pressed", INK), ("active", MUTED)],
                  lightcolor=[("pressed", INK), ("active", MUTED)], darkcolor=[("pressed", INK), ("active", MUTED)],
                  arrowcolor=[("pressed", ON_INK), ("active", ON_INK)])

    # -- the small parts every window is made of --

    def words(self, parent, text=None, textvariable=None, kind="text", fg=INK, bg=None, wrap=0, **more):
        """A line or paragraph of text: kind is one of this look's fonts (text, small, value, label,
        step, keys, tab). Its background is parent's unless bg says otherwise."""
        return tk.Label(parent, text=text, textvariable=textvariable, font=getattr(self, kind), fg=fg,
                        bg=bg or ground(parent), wraplength=wrap, justify="left", anchor="w", bd=0, padx=0, pady=0,
                        **more)

    def rule(self, parent, color=RULE):
        """A hairline."""
        return tk.Frame(parent, bg=color, height=max(1, self.px(1)))

    def box(self, parent, title=None, icon=None):
        """(box, inside): a flat box, field-white with a hairline edge, for one group of settings.
        title is its heading, with one of ICONS before it if icon names one. Put the rows in inside;
        a row frame in it takes FIELD, as words and checks there do by themselves."""
        px = self.px
        box = tk.Frame(parent, bg=FIELD, highlightthickness=max(1, px(1)), highlightbackground=RULE,
                       highlightcolor=RULE, padx=px(12), pady=px(8))
        if title:
            head = tk.Frame(box, bg=FIELD)
            head.pack(side="top", anchor="w", pady=(0, px(4)))
            if icon:
                tk.Label(head, image=self.icons[icon], bg=FIELD, bd=0).pack(side="left", padx=(0, px(6)))
            self.words(head, text=title, kind="label", fg=MUTED).pack(side="left")
        inside = tk.Frame(box, bg=FIELD)
        inside.pack(side="top", fill="both", expand=True)
        return box, inside

    def box_wrap(self, wrap):
        """How wide a paragraph in a box can be, for one that could be wrap wide outside it."""
        return wrap - 2 * (self.px(12) + max(1, self.px(1)))

    def check(self, parent, text, variable, command):
        """A check box, drawn for the putty or the box it sits on."""
        bg = FIELD if ground(parent) == FIELD else FACE
        return ttk.Checkbutton(parent, text=text, variable=variable, command=command, compound="left",
                               style="Box.TCheckbutton" if bg == FIELD else "TCheckbutton",
                               image=(self.checks[bg, False], "selected", self.checks[bg, True]))

    def radio(self, parent, text, variable, value, command):
        """One of a set of choices that share variable: picking it sets variable to value."""
        bg = FIELD if ground(parent) == FIELD else FACE
        return ttk.Radiobutton(parent, text=text, variable=variable, value=value, command=command, compound="left",
                               style="Box.TRadiobutton" if bg == FIELD else "TRadiobutton",
                               image=(self.radios[bg, False], "selected", self.radios[bg, True]))

    def spin(self, parent, variable, low, high, step, command, width=6):
        return ttk.Spinbox(parent, from_=low, to=high, increment=step, width=width, textvariable=variable,
                           command=command, font=self.text)

    def notice(self, parent, color):
        """(row, inside): a row with a bar of color down its left edge, for something that wants
        attention. The row is what gets shown and hidden; the words and buttons go inside."""
        px = self.px
        row = tk.Frame(parent, bg=FIELD)
        tk.Frame(row, bg=color, width=px(4)).pack(side="left", fill="y")
        inside = tk.Frame(row, bg=FIELD, padx=px(12), pady=px(7))
        inside.pack(side="left", fill="both", expand=True)
        return row, inside


def ground(widget):
    """The background of widget, for what is put on it: FACE when it can't say.

    >>> class Box:
    ...     def cget(self, name):
    ...         return FIELD
    >>> ground(Box()) == FIELD, ground(object()) == FACE
    (True, True)
    """
    try:
        return widget.cget("bg")
    except (AttributeError, tk.TclError):
        return FACE


def check_image(size, on, bg=FACE):
    """A check box as a picture, size pixels square on bg: a muted outline around a field-white
    box, or a blue box with a white tick when on.

    >>> off, ticked = check_image(16, False), check_image(16, True)
    >>> off.size, off.getpixel((8, 8))[:3], ticked.getpixel((1, 8))[:3], off.getpixel((20, 8))[:3]
    ((22, 16), (251, 250, 247), (26, 95, 180), (236, 235, 230))
    >>> check_image(16, True, FIELD).getpixel((20, 8))[:3]
    (251, 250, 247)
    """
    k = 4  # drawn four times too big and shrunk, for smooth edges
    big = size * k
    img = Image.new("RGBA", (big + big * 3 // 8, big), bg)  # room after the box, before the words
    draw = ImageDraw.Draw(img)
    edge = max(k, big // 12)
    if on:
        draw.rectangle((0, 0, big - 1, big - 1), fill=BLUE)
        draw.line((big * 0.22, big * 0.52, big * 0.42, big * 0.72, big * 0.78, big * 0.28), fill=FIELD,
                  width=max(2, big // 7), joint="curve")
    else:
        draw.rectangle((0, 0, big - 1, big - 1), fill=MUTED)
        draw.rectangle((edge, edge, big - 1 - edge, big - 1 - edge), fill=FIELD)
    return img.resize((img.width // k, size), Image.LANCZOS)


def radio_image(size, on, bg=FACE):
    """A choice's round button as a picture, size pixels high on bg: a muted ring, or a blue ring
    with a blue dot when on.

    >>> off, picked = radio_image(16, False), radio_image(16, True)
    >>> off.size, off.getpixel((8, 8))[:3], picked.getpixel((8, 8))[:3], picked.getpixel((20, 8))[:3]
    ((22, 16), (251, 250, 247), (26, 95, 180), (236, 235, 230))
    >>> radio_image(16, False, FIELD).getpixel((20, 8))[:3]
    (251, 250, 247)
    """
    k = 4
    big = size * k
    img = Image.new("RGBA", (big + big * 3 // 8, big), bg)
    draw = ImageDraw.Draw(img)
    edge = max(k, big // 12)
    draw.ellipse((0, 0, big - 1, big - 1), fill=BLUE if on else MUTED)
    draw.ellipse((edge, edge, big - 1 - edge, big - 1 - edge), fill=FIELD)
    if on:
        dot = big * 0.27
        draw.ellipse((dot, dot, big - 1 - dot, big - 1 - dot), fill=BLUE)
    return img.resize((img.width // k, size), Image.LANCZOS)


ICONS = ("watch", "clips", "app", "advanced")  # the small line pictures before the Settings headings


def icon_image(name, size, color=MUTED, bg=FIELD):
    """One of ICONS as a picture, size pixels square, drawn in lines of color on bg: watch is a
    clock with an arrow going back round it, clips a clipboard, app a window, advanced three
    sliders.

    >>> for name in ICONS:
    ...     picture = icon_image(name, 14)
    ...     colors = {picture.getpixel((x, y))[:3] for x in range(14) for y in range(14)}
    ...     print(name, picture.size, max(map(sum, colors)) > 700, min(map(sum, colors)) < 400)
    watch (14, 14) True True
    clips (14, 14) True True
    app (14, 14) True True
    advanced (14, 14) True True
    """
    k = 4
    big = size * k
    img = Image.new("RGBA", (big, big), bg)
    draw = ImageDraw.Draw(img)
    line = max(k, round(big * 0.11))

    def at(*shares):
        return [share * big for share in shares]
    if name == "watch":
        middle, radius = big / 2, big * 0.38
        ring = at(0.12, 0.12, 0.88, 0.88)
        draw.arc(ring, 180, 500, fill=color, width=line)  # round from nine o'clock, a gap low on the left
        x, y, head = middle - radius, middle, big * 0.16
        draw.polygon((x - head, y - head * 0.2, x + head, y - head * 0.2, x, y + head), fill=color)  # going back
        draw.line((middle, middle - radius * 0.55, middle, middle, middle + radius * 0.4, middle + radius * 0.4),
                  fill=color, width=line, joint="curve")
    elif name == "clips":
        draw.rectangle(at(0.18, 0.14, 0.82, 0.94), outline=color, width=line)
        draw.rectangle(at(0.34, 0.04, 0.66, 0.26), fill=color)
        for y in (0.50, 0.71):
            draw.line(at(0.34, y, 0.66, y), fill=color, width=line)
    elif name == "app":
        draw.rectangle(at(0.06, 0.14, 0.94, 0.86), outline=color, width=line)
        draw.rectangle(at(0.06, 0.14, 0.94, 0.36), fill=color)
    elif name == "advanced":
        knob = 0.12
        for y, x in ((0.20, 0.32), (0.50, 0.68), (0.80, 0.44)):
            draw.line(at(0.04, y, 0.96, y), fill=color, width=line)
            draw.ellipse(at(x - knob, y - knob, x + knob, y + knob), fill=bg, outline=color, width=line)
    else:
        raise ValueError(f"no icon called {name!r}")
    return img.resize((size, size), Image.LANCZOS)


def descendants(widget):
    """Every widget inside widget, at any depth, each before the ones inside it.

    >>> class W:
    ...     def __init__(self, name, *inside):
    ...         self.name, self.inside = name, inside
    ...     def winfo_children(self):
    ...         return list(self.inside)
    >>> [w.name for w in descendants(W("page", W("row", W("box")), W("words")))]
    ['row', 'box', 'words']
    """
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


def button_layout(title, keys, pad, inset, gap, stack):
    """The size a button asks for and where its words go: ((width, height), title at, keys at).
    title and keys are the (width, height) of the words in pixels (keys None for a button with no
    shortcut), pad the (across, down) room around them, inset what the edge and the ring take on
    each side. The keys sit at the right end, so their place is measured from the right and their
    height from the top; under the name (gap below it) with stack, measured from the left.

    >>> button_layout((40, 16), None, (10, 4), 3, 1, False)
    ((66, 30), (13, 7), None)
    >>> button_layout((40, 16), (60, 12), (10, 4), 3, 1, False)
    ((136, 30), (13, 7), (-13, 9))
    >>> button_layout((40, 16), (60, 12), (10, 4), 3, 1, True)
    ((86, 43), (13, 7), (13, 24))
    """
    left, top = inset + pad[0], inset + pad[1]
    if keys is None:
        return (title[0] + 2 * left, title[1] + 2 * top), (left, top), None
    if stack:
        return ((max(title[0], keys[0]) + 2 * left, title[1] + gap + keys[1] + 2 * top),
                (left, top), (left, top + title[1] + gap))
    tall = max(title[1], keys[1])
    return ((title[0] + keys[0] + pad[0] + 2 * left, tall + 2 * top),
            (left, top + (tall - title[1]) // 2), (-left, top + (tall - keys[1]) // 2))


def on_change(widget, event, work):
    """Call work() after a <Configure> or <Map> of widget's. On a Mac (plat.ui's event_timer) Tk can
    deliver these, and run its idle callbacks, inside one of AppKit's own calls, where Python aborts
    the app (plat.withdraw_now), so there Tcl takes the event and Python runs from a timer."""
    if not plat.ui["event_timer"]:
        widget.bind(event, lambda _event: work(), add="+")
        return
    name = widget.register(work)  # gone with the widget, maybe before the timer
    widget.tk.call("bind", str(widget), event, f"+after 1 {{if {{[llength [info commands {name}]]}} {{{name}}}}}")


class Face:
    """A button's drawing on a canvas: an edge, a ring inside it for the keyboard, a fill, the name
    and, when it has a shortcut, its keys. Button is one that fills a window of its own; the clip
    history draws many on one canvas. size is the room its words ask for."""

    def __init__(self, canvas, look, text, keys=None, kind="plain", tall=False, small=False, stack=False):
        self.canvas, self.stack = canvas, stack
        self.edge, self.inset, self.gap, self.pad = self._insides(look, tall, small)
        name_font = look.label if small else look.button
        self.fonts = look.metrics(name_font), look.metrics(look.keys)
        self.block, self.ring, self.body = (canvas.create_rectangle(0, 0, 0, 0, width=0) for _ in range(3))
        self.title = canvas.create_text(0, 0, font=name_font, anchor="nw")
        self.keys = canvas.create_text(0, 0, font=look.keys, anchor="nw" if stack else "ne") if keys is not None else None
        self.asked = self.painted = None
        self.word(text, keys)
        self.set_kind(kind)

    @staticmethod
    def _insides(look, tall, small):
        px = look.px
        edge = max(1, px(1))
        return edge, edge + px(2), px(1), (px(7), px(2)) if small else (px(10), px(9) if tall else px(4))

    @classmethod
    def small_room(cls, look, text):
        """The size a small button that says text asks for."""
        _edge, inset, gap, pad = cls._insides(look, False, True)
        font, line = look.metrics(look.label)
        return button_layout((font.measure(text), line), None, pad, inset, gap, False)[0]

    def word(self, text, keys=None):
        """Change what it says. True when that changed anything; place it again then, size may differ."""
        if (text, keys) == self.asked:
            return False
        self.asked = (text, keys)
        (name_font, name_high), (keys_font, keys_high) = self.fonts
        self.canvas.itemconfigure(self.title, text=text)
        if self.keys is not None:
            self.canvas.itemconfigure(self.keys, text=keys)
        self.size, *self.places = button_layout(
            (name_font.measure(text), name_high), None if keys is None else (keys_font.measure(keys), keys_high),
            self.pad, self.inset, self.gap, self.stack)
        return True

    def place(self, x, y, wide, high):
        """Fit it into the box wide by high at x, y."""
        put, edge, inset = self.canvas.coords, self.edge, self.inset
        put(self.block, x, y, x + wide, y + high)
        put(self.ring, x + edge, y + edge, x + wide - edge, y + high - edge)
        put(self.body, x + inset, y + inset, x + wide - inset, y + high - inset)
        (left, top), keys = self.places
        spare = 0 if self.stack else max(0, high - self.size[1]) // 2  # in the middle of one stretched taller
        put(self.title, x + left, y + top + spare)
        if keys is not None:
            put(self.keys, x + (keys[0] if self.stack else wide + keys[0]), y + keys[1] + spare)

    def set_kind(self, kind):
        self.colors, self.ring_color = BUTTONS[kind], ON_INK if kind == "go" else BLUE

    def paint(self, over=False, down=False, ringed=False):
        """Color it: under the mouse, pressed, with the keyboard."""
        edge, fill, text, keys = self.colors[2 if down else 1 if over else 0]
        ring = self.ring_color if ringed and not down else fill
        if (edge, ring, fill, text, keys) == self.painted:
            return
        self.painted = (edge, ring, fill, text, keys)
        for item, color in ((self.block, edge), (self.ring, ring), (self.body, fill), (self.title, text), (self.keys, keys)):
            if item is not None:
                self.canvas.itemconfigure(item, fill=color)

    def erase(self):
        self.canvas.delete(*(item for item in (self.block, self.ring, self.body, self.title, self.keys) if item is not None))


class Button(tk.Canvas):
    """A button drawn here: a square-edged block with its name on the left and, when it has a
    shortcut, the keys on the right (or under the name, with stack). It takes the keyboard when
    clicked (so a number being typed in a field is saved first), Space or Return press it, and a
    ring inside its edge shows when the Tab key has brought the keyboard to it.

    All of it is one drawing (Face) in one window. Tk gives every widget a window of its own, and
    each one takes time to paint however little is in it (2 to 4 ms, measured), so a button built
    out of frames and labels cost five times what it shows."""

    def __init__(self, parent, look, text=None, textvariable=None, command=None, kind="plain", keys=None,
                 tall=False, small=False, stack=False):
        super().__init__(parent, takefocus=1, cursor="hand2", highlightthickness=0, bd=0, bg=FACE)
        self.command = command
        self.over = self.down = self.ringed = self.clicked = False
        self.words, self.words_var, self.keys_var = text or "", textvariable, keys
        self.face = Face(self, look, self.text, None if keys is None else keys.get(), kind, tall, small, stack)
        self.configure(width=self.face.size[0], height=self.face.size[1])
        self.traces = [(var, var.trace_add("write", self._reword)) for var in (textvariable, keys) if var is not None]
        self.face.place(0, 0, *self.face.size)
        on_change(self, "<Configure>", self._fit)
        self.bind("<Enter>", self._moved)
        self.bind("<Leave>", self._moved)
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<ButtonRelease-1>", self._release)
        for key in ("<space>", "<Return>", "<KP_Enter>"):
            self.bind(key, lambda _event: self.invoke())
        self.bind("<FocusIn>", self._focus_in)
        self.bind("<FocusOut>", self._focus_out)
        self._paint()

    def destroy(self):
        for var, trace in self.traces:  # the variables outlive the window: it's built again for a new scaling
            var.trace_remove("write", trace)
        self.traces = []
        super().destroy()

    @property
    def text(self):
        """The name on the button now."""
        return str(self.words_var.get()) if self.words_var is not None else self.words

    def _reword(self, *_trace):
        if self.face.word(self.text, None if self.keys_var is None else self.keys_var.get()):
            self.configure(width=self.face.size[0], height=self.face.size[1])
            self._fit()

    def _fit(self):
        self.face.place(0, 0, self.winfo_width(), self.winfo_height())

    def _inside(self):
        x, y = self.winfo_pointerxy()
        left, top = self.winfo_rootx(), self.winfo_rooty()
        return left <= x < left + self.winfo_width() and top <= y < top + self.winfo_height()

    def _paint(self):
        self.face.paint(self.over, self.down, self.ringed)

    def _moved(self, _event):
        self.over = self._inside()
        self._paint()

    def _focus_in(self, _event):
        """The ring is for the keyboard: a click takes the keyboard too, but shows no ring."""
        self.ringed, self.clicked = not self.clicked, False
        self._paint()

    def _focus_out(self, _event):
        self.ringed = self.clicked = False
        self._paint()

    def _press(self, _event):
        self.clicked = not self.ringed
        self.focus_set()
        self.down = True
        self._paint()

    def _release(self, _event):
        was, self.down = self.down, False
        self.over = self._inside()
        self._paint()
        if was and self.over:
            self.invoke()

    def invoke(self):
        """Press it."""
        self.over = self.down = False  # the window may be hidden by what this does, with no Leave to say so
        self._paint()
        if self.command is not None:
            self.command()

    def take_focus(self, other):
        """Take the keyboard over from other, a button that's going away: the ring too, if it had one."""
        self.clicked = not other.ringed
        self.focus_set()

    def set_text(self, text):
        """Update the button's main label text in place."""
        self.words = text
        self._reword()

    def set_kind(self, kind):
        """Switch the button's visual kind (e.g. plain vs active_green) in place."""
        self.face.set_kind(kind)
        self._paint()


class Tabs:
    """The row of tabs across the top and the pages under it, one shown at a time. select(index)
    and index("current") answer the way a ttk.Notebook's do, which is all the self-test and the
    README pictures ask of the window's tabs.

    Every page has the same cell of the grid, and the cell has room for the biggest, so the window
    is one size whichever tab is open. On Windows only the open page is in the layout: Windows
    paints the pages underneath too, though nobody sees them, which doubled the time the window
    took to open (900 against 414 ms). On a Mac (plat.ui's stack_pages) no page is ever taken out,
    the open one is raised over the rest: Tk 8.6.16 there leaves a page that was taken out and put
    back undrawn, all of it or just its gridded ttk widgets, depending on the order the tabs were
    opened in (measured with the real window). The widgets of the pages underneath stop taking the
    keyboard, so the Tab key never walks into them."""

    def __init__(self, band, holder, look):
        self.band, self.holder, self.look = band, holder, look
        self.stacked = plat.ui["stack_pages"]
        self.tabs, self.bars, self.pages, self.current = [], [], [], 0
        self.on_select = None  # called with the index of a tab each time it is opened
        self.own_takefocus = {}  # path of a widget on a page underneath: its takefocus while its page is open
        holder.grid_columnconfigure(0, weight=1)
        holder.grid_rowconfigure(0, weight=1)

    def add(self, page, name):
        px, index = self.look.px, len(self.pages)
        cell = tk.Frame(self.band, bg=INK, cursor="hand2")  # the tab, and the bar under it that marks the open one
        cell.pack(side="left", padx=(0, px(2)))
        tab = tk.Label(cell, text=name.upper(), font=self.look.tab, bd=0, padx=px(14), pady=px(8), takefocus=1,
                       cursor="hand2", highlightthickness=px(2), highlightcolor=BLUE_ON_INK, highlightbackground=INK)
        tab.pack(side="top", fill="x")
        bar = tk.Frame(cell, bg=INK, height=max(1, px(3)), cursor="hand2")
        bar.pack(side="top", fill="x")
        for part in (cell, tab, bar):
            part.bind("<ButtonPress-1>", lambda _event, i=index: (self.select(i), self.tabs[i].focus_set()))
            part.bind("<Enter>", lambda _event, i=index: self._paint(over=i))
            part.bind("<Leave>", lambda _event: self._paint())
        for key in ("<space>", "<Return>", "<KP_Enter>"):
            tab.bind(key, lambda _event, i=index: self.select(i))
        tab.bind("<Left>", lambda _event, i=index: self._step(i, -1))
        tab.bind("<Right>", lambda _event, i=index: self._step(i, 1))
        page.grid(row=0, column=0, sticky="nsew")
        self.tabs.append(tab)
        self.bars.append(bar)
        self.pages.append(page)
        if index != self.current:
            self._cover(page)
        self._paint()

    def fit(self):
        """Keep room for the biggest page while it's out of the layout, as big as the pages are now."""
        if self.stacked:
            return
        self.holder.update_idletasks()  # what was just written in them may have changed their sizes
        self.holder.grid_columnconfigure(0, minsize=max(page.winfo_reqwidth() for page in self.pages))
        self.holder.grid_rowconfigure(0, minsize=max(page.winfo_reqheight() for page in self.pages))

    def _cover(self, page):
        """Put page out of sight, and keep the keyboard out of it."""
        if not self.stacked:
            page.grid_remove()
            return
        page.lower()
        for widget in descendants(page):
            if str(widget) not in self.own_takefocus:
                own = widget.cget("takefocus")
                if str(own) != "0":  # most take no keyboard anyway, and setting it draws them again
                    self.own_takefocus[str(widget)] = own
                    widget.configure(takefocus=0)

    def _uncover(self, page):
        """Bring page back into sight, its widgets taking the keyboard as they did."""
        if not self.stacked:
            page.grid()
            return
        page.tkraise()
        inside = str(page) + "."
        for path in [path for path in self.own_takefocus if path.startswith(inside)]:
            takefocus = self.own_takefocus.pop(path)
            try:
                page.nametowidget(path).configure(takefocus=takefocus)
            except (KeyError, tk.TclError):  # gone since (the History tab's newest clips are remade)
                pass

    def _step(self, index, by):
        index = (index + by) % len(self.tabs)
        self.select(index)
        self.tabs[index].focus_set()

    def _paint(self, over=None):
        """The open tab a lighter dark with a blue bar under it; the others ink, their words lit
        under the mouse."""
        for index, (tab, bar) in enumerate(zip(self.tabs, self.bars)):
            if index == self.current:
                tab.configure(bg=INK_HOVER, fg=ON_INK, highlightbackground=INK_HOVER)
                bar.configure(bg=BLUE_ON_INK)  # BLUE itself is 2.1:1 on INK_HOVER, too faint to mark the tab
            else:
                tab.configure(bg=INK, fg=ON_INK if index == over else DIM_ON_INK, highlightbackground=INK)
                bar.configure(bg=INK)

    def select(self, index=None):
        if index is None:
            return self.pages[self.current]
        index = int(index)
        self.fit()
        if index != self.current:
            self._cover(self.pages[self.current])
            self.current = index
        self._uncover(self.pages[index])
        try:
            focused = str(self.holder.focus_get() or "")
        except KeyError:  # Tk names a focus window tkinter doesn't know
            focused = ""
        if any(focused.startswith(str(page) + ".") for page in self.pages if page is not self.pages[index]):
            self.tabs[index].focus_set()  # the keyboard was in the page now underneath
        self._paint()
        if self.on_select is not None:
            self.on_select(self.current)
        return None

    def index(self, what):
        return self.current if what == "current" else int(what)
