"""The clip history's pictures, drawn on one canvas: a grid of clips, each with its date and its Copy,
Paste to spot and Delete buttons. Only the rows in view are drawn, and only their pictures are read
from the disk, one at a time once the window is up. As widgets, 50 clips were 900 windows and took
6 to 11 seconds to show; drawn, they're one window and a quarter of a second."""
import tkinter as tk
from tkinter import font as tkfont

from PIL import Image, ImageTk

from . import core, ui

COLUMNS = 3
KEPT_PICTURES = 60  # small pictures held in memory; the ones seen longest ago go first
COPIED_MS = 1200  # how long a button says Copied
NAMES = {"text": "Copy text", "copy": "Copy", "paste": "Paste to spot", "delete": "Delete"}
STEPS = {"Left": -1, "Right": 1, "Up": -COLUMNS, "Down": COLUMNS}


def rows_in_view(top, bottom, start, pitch, rows):
    """(first, last) of the rows between top and bottom, one more each way so a small scroll finds
    them drawn; start is where row 0 begins, pitch a row's height. (0, -1) when there are none.

    >>> rows_in_view(0, 600, 10, 230, 17), rows_in_view(1000, 1600, 10, 230, 17), rows_in_view(0, 600, 10, 230, 1)
    ((0, 3), (3, 7), (0, 0))
    >>> rows_in_view(0, 600, 10, 230, 0)
    (0, -1)
    """
    first = max(0, int((top - start) // pitch) - 1)
    return first, min(rows - 1, int((bottom - start) // pitch) + 1)


def clip_after(index, key, count, page):
    """The clip the keyboard goes to from index when key is pressed, of count clips; page is how
    many rows Page Up and Page Down move. Down from above a gap in the last row goes to the last clip.

    >>> [clip_after(4, key, 11, 2) for key in ("Left", "Right", "Up", "Down", "Home", "End", "Prior", "Next")]
    [3, 5, 1, 7, 0, 10, 1, 10]
    >>> clip_after(0, "Left", 11, 2), clip_after(1, "Up", 11, 2), clip_after(8, "Down", 11, 2), clip_after(10, "Down", 11, 2)
    (0, 1, 10, 10)
    """
    last = count - 1
    if key in ("Home", "End"):
        return 0 if key == "Home" else last
    if key in ("Prior", "Next"):
        moved = index + (page if key == "Next" else -page) * COLUMNS
        return min(moved, last) if key == "Next" else moved if moved >= 0 else index % COLUMNS
    moved = index + STEPS[key]
    if key == "Down" and moved > last:
        return last if index // COLUMNS < last // COLUMNS else index
    return moved if 0 <= moved <= last else index


def place_after(old, new, stem):
    """Which clip of new has the keyboard once the list changed from old: the same clip, or the one
    that took its place when it's gone (the last, if it was the last); None with no clips.

    >>> place_after(["c", "b", "a"], ["d", "c", "b", "a"], "b"), place_after(["c", "b", "a"], ["c", "a"], "b")
    ('b', 'a')
    >>> place_after(["c", "b", "a"], ["c", "b"], "a"), place_after(["a"], [], "a"), place_after([], ["a"], None)
    ('b', None, 'a')
    """
    if stem in new or not new:
        return stem if new else None
    return new[min(old.index(stem), len(new) - 1)] if stem in old else new[0]


class Cell:
    """One clip as it is drawn now: the things on the canvas and where each part can be clicked."""

    def __init__(self, index):
        self.index, self.items, self.faces, self.boxes = index, [], {}, {}
        self.tile = self.picture = self.link = self.link_ring = None


class ClipGrid(tk.Canvas):
    """The grid. show(stems, words) puts clips in it (words when there are none). do maps each part
    of a clip ("open" is its picture; see NAMES) to what a click on it calls with the clip's name.
    The keyboard: arrows, Page Up, Page Down, Home and End go from clip to clip, Tab from part to
    part and on to the next clip, Space or Return press the part, and whatever has the keyboard is
    scrolled into view with a ring on it. A click shows no ring."""

    def __init__(self, parent, look, folder, do, on_scroll=None):
        super().__init__(parent, bg=ui.FACE, highlightthickness=0, bd=0, takefocus=1)
        px = look.px
        self.look, self.folder, self.do, self.on_scroll = look, folder, do, on_scroll
        self.stems, self.where, self.words = [], {}, ""
        self.cells, self.pictures = {}, {}  # stem -> Cell in view, stem -> small picture (None: can't be read)
        self.said, self.timers = {}, {}  # (stem, part) -> the word a button says for a moment, and its timer
        self.at, self.part = None, "open"  # the clip and the part the keyboard is on
        self.keyed = self.focused = False
        self.over = self.down = None  # (stem, part) under the mouse, and pressed
        self.drawing = self.loading = None
        self.held = None  # (the clip that keeps its place when others come and go, where it was scrolled to then)
        small, line = ui.Face.room(look, "Copy", small=True)[1], look.metrics(look.keys)[1]
        self.tile = px(244), px(160)
        self.margin = px(18)  # from the window's edge to the first clip
        self.date_top = self.tile[1] + px(5)
        self.buttons_top = self.date_top + line + px(3)
        self.pitch = self.tile[0] + px(16), self.buttons_top + small + px(16)
        self.link_font = tkfont.Font(root=self, font=look.keys)
        self.link_font.configure(underline=True)
        self.configure(yscrollcommand=self._scrolled)
        self.bind("<Configure>", lambda _event: self._resized())
        self.bind("<Motion>", lambda event: self._hover(self._hit(event)))
        self.bind("<Leave>", lambda _event: self._hover(None))
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<FocusIn>", lambda _event: self._focus(True))
        self.bind("<FocusOut>", lambda _event: self._focus(False))
        self.bind("<<TraverseIn>>", lambda _event: self._to_keyboard())
        for key in ("Left", "Right", "Up", "Down", "Home", "End", "Prior", "Next"):
            self.bind(f"<{key}>", lambda _event, k=key: self._go(k))
        for key in ("<space>", "<Return>", "<KP_Enter>"):
            self.bind(key, lambda _event: self._press_key())
        self.bind("<<NextWindow>>", lambda _event: self._step(1))
        self.bind("<<PrevWindow>>", lambda _event: self._step(-1))
        self.winfo_toplevel().bind("<Map>", lambda _event: self._draw_soon(), add="+")

    def destroy(self):
        for timer in (self.drawing, self.loading, *self.timers.values()):
            if timer is not None:
                self.after_cancel(timer)
        super().destroy()

    # -- what's in it --

    def show(self, stems, words=""):
        """Put these clips in, newest first. Where it's scrolled to and what has the keyboard stay
        as they were, unless it's at the top, where a new clip comes into view."""
        top, anchor = self.canvasy(0), None
        if top > 0:
            # the same clip as last time while nobody has scrolled since: picked anew each time, three
            # clips coming one by one would each look like no change and together move all a row down
            held = self.held[0] if self.held is not None and self.held[1] == top else None
            now, below = set(stems), self.stems[self._row_at(top) * COLUMNS:]
            anchor = held if held in now else next((stem for stem in below if stem in now), None)
        shift = self.where[anchor] // COLUMNS if anchor is not None else 0
        self.at = place_after(self.stems, stems, self.at)
        self.stems, self.words = list(stems), words
        self.where = {stem: index for index, stem in enumerate(self.stems)}
        self.pictures = {stem: picture for stem, picture in self.pictures.items() if stem in self.where}
        self.over = self.down = None
        self._resized()
        if anchor is not None:
            self._scroll_to(top + (self.where[anchor] // COLUMNS - shift) * self.pitch[1])
        self.held = anchor, self.canvasy(0)
        self._draw()

    def pictures_in_view(self):
        """How many of the clips drawn now show their picture."""
        return sum(1 for cell in self.cells.values() if cell.picture is not None)

    def say_copied(self, stem, part):
        """The button that copied says so for a moment."""
        spot = (stem, part)
        if spot in self.timers:
            self.after_cancel(self.timers[spot])
        self.said[spot] = "Copied"
        self.timers[spot] = self.after(COPIED_MS, lambda: self._unsay(spot))
        self._redraw(stem)

    def _unsay(self, spot):
        self.said.pop(spot, None)
        self.timers.pop(spot, None)
        self._redraw(spot[0])

    # -- drawing --

    def _rows(self):
        return -(-len(self.stems) // COLUMNS)

    def _row_at(self, y):
        return max(0, int((y - self.margin) // self.pitch[1]))

    def _height(self):
        return 2 * self.margin + self._rows() * self.pitch[1]

    def _resized(self):
        self.configure(scrollregion=(0, 0, self.winfo_width(), max(self._height(), self.winfo_height())))
        self._draw_soon()

    def _scrolled(self, first, last):
        if self.on_scroll is not None:
            self.on_scroll(first, last)
        self._draw_soon()

    def _scroll_to(self, y):
        self.yview_moveto(max(0, y) / max(1, self._height(), self.winfo_height()))

    def _draw_soon(self):
        if self.drawing is None:
            self.drawing = self.after_idle(self._draw)

    def _draw(self):
        """Draw the rows in view, take away the ones that left it, then read the pictures missing.
        Nothing while the window is out of sight: it's drawn when it comes back (<Map>)."""
        if self.drawing is not None:
            self.after_cancel(self.drawing)
            self.drawing = None
        if not self.winfo_viewable():
            return
        self.delete("empty")
        if not self.stems:
            self.create_text(self.margin, self.margin, text=self.words, font=self.look.value, fill=ui.MUTED,
                             anchor="nw", tags="empty")
        top = self.canvasy(0)
        first, last = rows_in_view(top, top + self.winfo_height(), self.margin, self.pitch[1], self._rows())
        wanted = {stem: first * COLUMNS + offset
                  for offset, stem in enumerate(self.stems[first * COLUMNS:(last + 1) * COLUMNS])}
        for stem in [stem for stem, cell in self.cells.items() if wanted.get(stem) != cell.index]:
            self._erase(stem)
        for stem, index in wanted.items():
            if stem not in self.cells:
                self._draw_cell(stem, index)
        if self.loading is None:
            self.loading = self.after(1, self._load_next)

    def _erase(self, stem):
        cell = self.cells.pop(stem)
        self.delete(*cell.items)
        for face in cell.faces.values():
            face.erase()

    def _redraw(self, stem):
        if stem in self.cells:
            index = self.cells[stem].index
            self._erase(stem)
            self._draw_cell(stem, index)

    def _draw_cell(self, stem, index):
        px, look = self.look.px, self.look
        cell = self.cells[stem] = Cell(index)
        left = self.margin + index % COLUMNS * self.pitch[0]
        top = self.margin + index // COLUMNS * self.pitch[1]
        right, bottom = left + self.tile[0], top + self.tile[1]
        cell.tile = self.create_rectangle(left, top, right - 1, bottom - 1, fill=ui.FIELD, outline=ui.RULE)
        cell.boxes["open"] = (left, top, right, bottom)
        date = self.create_text(left, top + self.date_top, text=core.history_label(stem), font=look.keys,
                                fill=ui.MUTED, anchor="nw")
        cell.items += [cell.tile, date]
        if core.history_text(self.folder, stem):
            font, line = look.metrics(look.keys)
            said = self.said.get((stem, "text"))
            wide = font.measure(said or NAMES["text"])
            box = cell.boxes["text"] = (right - wide, top + self.date_top, right, top + self.date_top + line)
            cell.link_ring = self.create_rectangle(box[0] - px(3), box[1] - px(1), box[2] + px(2), box[3] + px(1),
                                                   outline="", width=px(2))
            cell.link = self.create_text(right, box[1], text=said or NAMES["text"], font=look.keys, anchor="ne",
                                         fill=ui.GREEN if said else ui.BLUE)
            cell.items += [cell.link_ring, cell.link]
        at = left
        for part in ("copy", "paste", "delete"):
            said = self.said.get((stem, part))
            face = cell.faces[part] = ui.Face(self, look, said or NAMES[part], small=True,
                                              kind="outline" if said else "quiet" if part == "delete" else "plain")
            wide, high = face.size
            x = right - wide if part == "delete" else at
            face.place(x, top + self.buttons_top, wide, high)
            cell.boxes[part] = (x, top + self.buttons_top, x + wide, top + self.buttons_top + high)
            at = x + wide + px(6)
        self._put_picture(stem)
        self._paint(stem)

    def _put_picture(self, stem):
        cell = self.cells.get(stem)
        if cell is None or stem not in self.pictures:
            return
        left, top, right, bottom = cell.boxes["open"]
        middle, picture = ((left + right) // 2, (top + bottom) // 2), self.pictures[stem]
        if picture is None:
            cell.items.append(self.create_text(*middle, text="Can't show this one", font=self.look.keys, fill=ui.MUTED))
        else:
            cell.picture = self.create_image(*middle, image=picture)
            cell.items.append(cell.picture)

    def _load_next(self):
        """Read one missing picture of the rows in view, then come back for the next, so a click or
        a scroll never waits for more than one."""
        self.loading = None
        if not self.winfo_viewable():
            return
        stem = next((stem for stem in self.cells if stem not in self.pictures), None)
        if stem is None:
            for old in list(self.pictures)[:max(0, len(self.pictures) - KEPT_PICTURES)]:
                if old not in self.cells:
                    del self.pictures[old]
            return
        px = self.look.px
        try:
            with Image.open(self.folder / f"{stem}.png") as picture:
                picture.thumbnail((px(236), px(152)))
                self.pictures[stem] = ImageTk.PhotoImage(picture, master=self)
        except OSError:
            self.pictures[stem] = None
        self._put_picture(stem)
        self.loading = self.after(1, self._load_next)

    def _paint(self, stem):
        """Color a clip's parts for the mouse and the keyboard."""
        cell = self.cells.get(stem)
        if cell is None:
            return
        over = self.over[1] if self.over is not None and self.over[0] == stem else None
        down = self.down[1] if self.down is not None and self.down[0] == stem and self.down == self.over else None
        ring = self.part if self.keyed and self.focused and self.at == stem else None
        self.itemconfigure(cell.tile, outline=ui.BLUE if "open" in (over, ring) else ui.RULE,
                           width=self.look.px(3) if ring == "open" else 1)
        if cell.link is not None:
            self.itemconfigure(cell.link, font=self.link_font if over == "text" else self.look.keys)
            self.itemconfigure(cell.link_ring, outline=ui.BLUE if ring == "text" else "")
        for part, face in cell.faces.items():
            face.paint(over == part, down == part, ring == part)

    # -- the mouse --

    def _hit(self, event):
        """(stem, part) under the mouse, or None."""
        x, y = self.canvasx(event.x), self.canvasy(event.y)
        for stem, cell in self.cells.items():
            for part, (left, top, right, bottom) in cell.boxes.items():
                if left <= x < right and top <= y < bottom:
                    return stem, part
        return None

    def _hover(self, spot):
        if spot == self.over:
            return
        was, self.over = self.over, spot
        self.configure(cursor="hand2" if spot else "")
        for stem in {found[0] for found in (was, spot) if found}:
            self._paint(stem)

    def _press(self, event):
        spot = self._hit(event)
        was, self.keyed = self.at, False
        self.focus_set()
        if spot:
            self.at, self.part = spot
        self.over = self.down = spot
        self._paint(was)
        self._paint(self.at)

    def _release(self, event):
        pressed, self.down = self.down, None
        self.over = self._hit(event)
        if pressed:
            self._paint(pressed[0])
            if pressed == self.over:
                self.do[pressed[1]](pressed[0])

    # -- the keyboard --

    def _focus(self, has):
        self.focused = has
        self._paint(self.at)

    def _to_keyboard(self):
        """The keyboard is being used: put the ring on a clip, the first in view if there was none."""
        if not self.stems:
            return
        if self.at is None or self.at not in self.cells:
            top = self.canvasy(0)
            row = -(-max(0, top - self.margin) // self.pitch[1])  # the first whole row
            self.at = self.stems[min(int(row) * COLUMNS, len(self.stems) - 1)]
        self.keyed = True
        self._see()

    def _parts(self, stem):
        return [part for part in ("open", *NAMES) if part != "text" or core.history_text(self.folder, stem)]

    def _see(self):
        """Scroll the clip that has the keyboard into view, and ring its part."""
        if self.part not in self._parts(self.at):
            self.part = "copy"
        top = self.margin + self.where[self.at] // COLUMNS * self.pitch[1]
        view, high = self.canvasy(0), self.winfo_height()
        if top < view:
            self._scroll_to(top - self.margin)
        elif top + self.pitch[1] > view + high:
            self._scroll_to(top + self.pitch[1] - high)
        self._draw()
        for stem in self.cells:
            self._paint(stem)

    def _go(self, key):
        if self.stems and self.keyed and self.at in self.where:
            page = max(1, self.winfo_height() // self.pitch[1])
            self.at = self.stems[clip_after(self.where[self.at], key, len(self.stems), page)]
            self._see()
        else:
            self._to_keyboard()
        return "break"

    def _step(self, by):
        """Tab (by 1) or Shift+Tab (-1): the next part, then the next clip's; past either end the
        keyboard goes on to the window's other buttons."""
        if not self.stems or not self.keyed:
            return None
        parts = self._parts(self.at)
        spot = parts.index(self.part) + by if self.part in parts else 0
        if not 0 <= spot < len(parts):
            index = self.where[self.at] + by
            if not 0 <= index < len(self.stems):
                return None
            self.at = self.stems[index]
            parts = self._parts(self.at)
            spot = 0 if by > 0 else len(parts) - 1
        self.part = parts[spot]
        self._see()
        return "break"

    def _press_key(self):
        if self.stems and self.keyed and self.at in self.where:
            self.do[self.part](self.at)
        else:
            self._to_keyboard()
        return "break"
