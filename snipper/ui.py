"""The look of the windows: one palette, the ttk styles, and the few widgets drawn here instead of
taken from the OS. Every color is set, none is left to the OS, so the windows read the same on
Windows and on a Mac in light or dark appearance. Sizes and font names come from plat.ui."""
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

from PIL import Image, ImageDraw, ImageTk

from . import plat

# The faceplate: putty, near-white fields, hairlines, and one ink for text and for the dark strips.
FACE, FIELD, RULE, INK, MUTED = "#ecebe6", "#fbfaf7", "#c4c1b7", "#17191c", "#5a5c5f"
HOVER = "#dddbd2"
# Two colors that mean something: red is where it copies from, blue is where it pastes, the same
# two that Show what's picked draws on the screen. Green is a watch that's on.
RED, BLUE, GREEN = "#e01b4c", "#1a5fb4", "#1f7a3f"
WARN, STOP = "#8f4a00", "#b42318"
# On the dark strips (the tabs, the status line, the little picture of the screens).
ON_INK, DIM_ON_INK, INK_HOVER = "#f4f2ec", "#a4a8ae", "#2c3038"
SCREEN, SCREEN_EDGE, RED_ON_INK, BLUE_ON_INK, LAMP_ON = "#2a2e35", "#555b65", "#ff4d74", "#58a6ff", "#3ddc84"

BUTTONS = {  # kind -> (edge, fill, text, shortcut text), then the same under the mouse, then pressed
    "plain": ((INK, FIELD, INK, MUTED), (INK, HOVER, INK, MUTED), (INK, INK, ON_INK, DIM_ON_INK)),
    "go": ((INK, INK, ON_INK, DIM_ON_INK), (INK, INK_HOVER, ON_INK, DIM_ON_INK), (BLUE, BLUE, ON_INK, ON_INK)),
    "quiet": ((RULE, FACE, STOP, STOP), (STOP, FIELD, STOP, STOP), (STOP, STOP, ON_INK, ON_INK)),  # for Delete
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
        self.checks = {on: ImageTk.PhotoImage(check_image(px(16), on), master=root) for on in (False, True)}
        self.radios = {on: ImageTk.PhotoImage(radio_image(px(16), on), master=root) for on in (False, True)}
        self._styles()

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
        style.configure("Vertical.TScrollbar", background=RULE, troughcolor=FACE, bordercolor=FACE, lightcolor=RULE,
                        darkcolor=RULE, arrowcolor=INK, arrowsize=px(14), gripcount=0)
        style.map("Vertical.TScrollbar", background=[("pressed", INK), ("active", MUTED)],
                  lightcolor=[("pressed", INK), ("active", MUTED)], darkcolor=[("pressed", INK), ("active", MUTED)],
                  arrowcolor=[("pressed", ON_INK), ("active", ON_INK)])

    # -- the small parts every window is made of --

    def words(self, parent, text=None, textvariable=None, kind="text", fg=INK, bg=FACE, wrap=0, **more):
        """A line or paragraph of text: kind is one of this look's fonts (text, small, value, label,
        step, keys, tab)."""
        return tk.Label(parent, text=text, textvariable=textvariable, font=getattr(self, kind), fg=fg, bg=bg,
                        wraplength=wrap, justify="left", anchor="w", bd=0, padx=0, pady=0, **more)

    def rule(self, parent, color=RULE):
        """A hairline."""
        return tk.Frame(parent, bg=color, height=max(1, self.px(1)))

    def check(self, parent, text, variable, command):
        return ttk.Checkbutton(parent, text=text, variable=variable, command=command, compound="left",
                               image=(self.checks[False], "selected", self.checks[True]))

    def radio(self, parent, text, variable, value, command):
        """One of a set of choices that share variable: picking it sets variable to value."""
        return ttk.Radiobutton(parent, text=text, variable=variable, value=value, command=command, compound="left",
                               image=(self.radios[False], "selected", self.radios[True]))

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


def check_image(size, on):
    """A check box as a picture, size pixels square: an ink outline, filled with a white tick when on.

    >>> off, ticked = check_image(16, False), check_image(16, True)
    >>> off.size, off.getpixel((8, 8))[:3] != ticked.getpixel((1, 8))[:3], ticked.getpixel((1, 8))[:3]
    ((22, 16), True, (23, 25, 28))
    """
    k = 4  # drawn four times too big and shrunk, for smooth edges
    big = size * k
    img = Image.new("RGBA", (big + big * 3 // 8, big), FACE)  # room after the box, before the words
    draw = ImageDraw.Draw(img)
    edge = max(k, big // 12)
    draw.rectangle((0, 0, big - 1, big - 1), fill=INK)
    if on:
        draw.line((big * 0.22, big * 0.52, big * 0.42, big * 0.72, big * 0.78, big * 0.28), fill=FIELD,
                  width=max(2, big // 7), joint="curve")
    else:
        draw.rectangle((edge, edge, big - 1 - edge, big - 1 - edge), fill=FIELD)
    return img.resize((img.width // k, size), Image.LANCZOS)


def radio_image(size, on):
    """A choice's round button as a picture, size pixels high: an ink ring, with an ink dot when on.

    >>> off, picked = radio_image(16, False), radio_image(16, True)
    >>> off.size, off.getpixel((8, 8))[:3], picked.getpixel((8, 8))[:3]
    ((22, 16), (251, 250, 247), (23, 25, 28))
    """
    k = 4
    big = size * k
    img = Image.new("RGBA", (big + big * 3 // 8, big), FACE)
    draw = ImageDraw.Draw(img)
    edge = max(k, big // 12)
    draw.ellipse((0, 0, big - 1, big - 1), fill=INK)
    draw.ellipse((edge, edge, big - 1 - edge, big - 1 - edge), fill=FIELD)
    if on:
        dot = big * 0.27
        draw.ellipse((dot, dot, big - 1 - dot, big - 1 - dot), fill=INK)
    return img.resize((img.width // k, size), Image.LANCZOS)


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


class Button(tk.Frame):
    """A button drawn here: a square-edged block with its name on the left and, when it has a
    shortcut, the keys on the right (or under the name, with stack). It takes the keyboard when
    clicked (so a number being typed in a field is saved first), Space or Return press it, and a
    ring inside its edge shows when the Tab key has brought the keyboard to it."""

    def __init__(self, parent, look, text=None, textvariable=None, command=None, kind="plain", keys=None,
                 tall=False, small=False, stack=False):
        px = look.px
        super().__init__(parent, takefocus=1, cursor="hand2")
        self.command, self.colors = command, BUTTONS[kind]
        self.ring_color = BLUE_ON_INK if kind == "go" else BLUE
        self.over = self.down = self.ringed = self.clicked = False
        self.ring = tk.Frame(self)
        self.ring.pack(fill="both", expand=True, padx=max(1, px(1)), pady=max(1, px(1)))
        self.body = tk.Frame(self.ring)
        self.body.pack(fill="both", expand=True, padx=px(2), pady=px(2))
        pad_x, pad_y = (px(7), px(2)) if small else (px(10), px(9) if tall else px(4))
        self.title = tk.Label(self.body, text=text, textvariable=textvariable, bd=0, padx=0, pady=0,
                              font=look.label if small else look.button)
        self.keys = None
        if keys is not None:
            self.keys = tk.Label(self.body, textvariable=keys, font=look.keys, bd=0, padx=0, pady=0)
        if stack:  # the keys under the name, for a narrow button
            self.title.pack(side="top", anchor="w", padx=pad_x, pady=(pad_y, 0 if self.keys is not None else pad_y))
            if self.keys is not None:
                self.keys.pack(side="top", anchor="w", padx=pad_x, pady=(px(1), pad_y))
        else:
            self.title.pack(side="left", padx=pad_x, pady=pad_y)
            if self.keys is not None:
                self.keys.pack(side="right", padx=(0, pad_x), pady=pad_y)
        for part in (self, self.ring, self.body, self.title, self.keys):
            if part is None:
                continue
            part.bind("<Enter>", self._moved)
            part.bind("<Leave>", self._moved)
            part.bind("<ButtonPress-1>", self._press)
            part.bind("<ButtonRelease-1>", self._release)
        for key in ("<space>", "<Return>", "<KP_Enter>"):
            self.bind(key, lambda _event: self.invoke())
        self.bind("<FocusIn>", self._focus_in)
        self.bind("<FocusOut>", self._focus_out)
        self._paint()

    def _inside(self):
        x, y = self.winfo_pointerxy()
        left, top = self.winfo_rootx(), self.winfo_rooty()
        return left <= x < left + self.winfo_width() and top <= y < top + self.winfo_height()

    def _paint(self):
        edge, fill, text, keys = self.colors[2 if self.down else 1 if self.over else 0]
        self.configure(bg=edge)
        self.ring.configure(bg=self.ring_color if self.ringed and not self.down else fill)
        self.body.configure(bg=fill)
        self.title.configure(bg=fill, fg=text)
        if self.keys is not None:
            self.keys.configure(bg=fill, fg=keys)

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


class Tabs:
    """The row of tabs across the top and the pages under it, one shown at a time. select(index)
    and index("current") answer the way a ttk.Notebook's do, which is all the self-test and the
    README pictures ask of the window's tabs.

    Every page sits in the same cell of the grid, the open one raised over the rest, so the window
    is one size whichever tab is open. No page is ever taken out of the layout: on a Mac, Tk 8.6.16
    leaves a page that was taken out and put back undrawn, all of it or just its gridded ttk
    widgets, depending on the order the tabs were opened in (measured with the real window). The
    widgets of the pages underneath stop taking the keyboard, so the Tab key never walks into them."""

    def __init__(self, band, holder, look):
        self.band, self.holder, self.look = band, holder, look
        self.tabs, self.pages, self.current = [], [], 0
        self.on_select = None  # called with the index of a tab each time it is opened
        self.own_takefocus = {}  # path of a widget on a page underneath: its takefocus while its page is open
        holder.grid_columnconfigure(0, weight=1)
        holder.grid_rowconfigure(0, weight=1)

    def add(self, page, name):
        px, index = self.look.px, len(self.pages)
        tab = tk.Label(self.band, text=name.upper(), font=self.look.tab, bd=0, padx=px(14), pady=px(8), takefocus=1,
                       cursor="hand2", highlightthickness=px(2), highlightcolor=BLUE_ON_INK, highlightbackground=INK)
        tab.pack(side="left", padx=(0, px(2)))
        tab.bind("<ButtonPress-1>", lambda _event, i=index: (self.select(i), self.tabs[i].focus_set()))
        for key in ("<space>", "<Return>", "<KP_Enter>"):
            tab.bind(key, lambda _event, i=index: self.select(i))
        tab.bind("<Left>", lambda _event, i=index: self._step(i, -1))
        tab.bind("<Right>", lambda _event, i=index: self._step(i, 1))
        tab.bind("<Enter>", lambda _event, i=index: self._paint(over=i))
        tab.bind("<Leave>", lambda _event: self._paint())
        page.grid(row=0, column=0, sticky="nsew")
        self.tabs.append(tab)
        self.pages.append(page)
        if index != self.current:
            self._cover(page)
        self._paint()

    def _cover(self, page):
        """Put page underneath the open one, and keep the keyboard out of it."""
        page.lower()
        for widget in descendants(page):
            if str(widget) not in self.own_takefocus:
                self.own_takefocus[str(widget)] = widget.cget("takefocus")
                widget.configure(takefocus=0)

    def _uncover(self, page):
        """Raise page over the others, its widgets taking the keyboard as they did."""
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
        for index, tab in enumerate(self.tabs):
            if index == self.current:
                tab.configure(bg=FACE, fg=INK, highlightbackground=FACE)
            else:
                tab.configure(bg=INK_HOVER if index == over else INK, fg=ON_INK if index == over else DIM_ON_INK,
                              highlightbackground=INK_HOVER if index == over else INK)

    def select(self, index=None):
        if index is None:
            return self.pages[self.current]
        index = int(index)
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
