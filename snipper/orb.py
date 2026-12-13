"""The non-activating Answer it status card and click-through target frame.

A PasserJack-style eight-dot ring indicates work. Only its brightness changes and
reduced motion holds it still. A click stops work or dismisses the result.
It never covers what is read or clicked: place() puts it outside the area when there's room, and
the run copies the screen only inside hidden(), which makes it see-through first. It is made
see-through (alpha 0) rather than taken down, because on a Mac Tk brings the app forward each time
a window of it is shown, which would take the front from the question.

"""
import contextlib
import math
import time
import tkinter as tk

from PIL import Image, ImageDraw, ImageTk

from . import plat, ui

GAP = 8  # rect units between the orb and the area
PULSE_MS = 1600  # one breath of the dot
FRAMES = 16  # dot colors drawn ahead, one breath: a new one every PULSE_MS / FRAMES
HIDE_S = 0.08  # after it goes see-through, before a copy of the screen: the compositor's next frames
DONE_MS, STOPPED_MS = 3200, 4000  # how long the last words stay
MAX_TEXT = 300  # the widest its words run at 100 percent, before they wrap
WORKING, DONE, STOPPED = ui.BLUE_ON_INK, ui.LAMP_ON, "#ffbc66"
DIM = "#527ca9"  # the dot at the bottom of a breath: WORKING toward the pill


def place(area, screen, size, gap=GAP):
    """Where the orb's top-left goes: just above the area's top-right corner, right-aligned with
    it; where the screen's top leaves no room, beside the area at its top (right, else left);
    then below it; and only when none of those fit, inside the area's top-right corner. It never
    leaves the screen. area and screen: (left, top, right, bottom); size: (width, height).

    >>> place((400, 300, 900, 700), (0, 0, 1920, 1080), (200, 30))
    (700, 262)
    >>> place((400, 20, 900, 700), (0, 0, 1920, 1080), (200, 30))  # no room above: to the right
    (908, 20)
    >>> place((1500, 20, 1910, 700), (0, 0, 1920, 1080), (200, 30))  # nor right: to the left
    (1292, 20)
    >>> place((0, 10, 1920, 600), (0, 0, 1920, 1080), (200, 30))  # nor beside: below
    (1720, 608)
    >>> place((0, 0, 1920, 1080), (0, 0, 1920, 1080), (200, 30))  # a full-screen window: inside
    (1712, 8)
    >>> place((-1500, 300, -1000, 700), (-1920, 0, 0, 1080), (200, 30))  # a monitor left of the main one
    (-1200, 262)
    """
    left, top, right, bottom = area
    s_left, s_top, s_right, s_bottom = screen
    width, height = size

    def fits(x, y):
        return s_left <= x and x + width <= s_right and s_top <= y and y + height <= s_bottom

    def clamp(x, y):
        return min(max(x, s_left), s_right - width), min(max(y, s_top), s_bottom - height)

    for x, y in ((max(right - width, left), top - gap - height), (right + gap, top), (left - gap - width, top),
                 (max(right - width, left), bottom + gap)):
        if fits(x, y):
            return x, y
    return clamp(right - width - gap, top + gap)


def screen_of(area, monitors):
    """The monitor showing most of area (the first when it shows on none).

    >>> screen_of((1900, 100, 2300, 400), [(0, 0, 1920, 1080), (1920, 0, 4480, 1440)])
    (1920, 0, 4480, 1440)
    >>> screen_of((5000, 0, 5100, 10), [(0, 0, 1920, 1080)])
    (0, 0, 1920, 1080)
    """
    def overlap(screen):
        width = min(area[2], screen[2]) - max(area[0], screen[0])
        height = min(area[3], screen[3]) - max(area[1], screen[1])
        return max(0, width) * max(0, height)
    return max(monitors, key=overlap) if any(overlap(m) for m in monitors) else monitors[0]


def breath(step, steps=FRAMES):
    """How far through a breath (0 dim, 1 bright) frame step of steps is: a sine, so it eases in
    and out at both ends.

    >>> [round(breath(i, 4), 2) for i in range(5)]
    [0.0, 0.5, 1.0, 0.5, 0.0]
    """
    return (1 - math.cos(2 * math.pi * step / steps)) / 2


def _mix(a, b, t):
    """The color t of the way from a to b.

    >>> _mix("#000000", "#ffffff", 0.5), _mix("#102030", "#102030", 0.3)
    ('#808080', '#102030')
    """
    ca, cb = (tuple(int(c[i:i + 2], 16) for i in (1, 3, 5)) for c in (a, b))
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(ca, cb))


def overlaps(a, b):
    """
    >>> overlaps((0, 0, 10, 10), (5, 5, 20, 20)), overlaps((0, 0, 10, 10), (10, 0, 20, 10))
    (True, False)
    """
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def frame_rect(area, screen, pad):
    """Outer rect for the target highlight frame: area expanded outward by pad, clamped to screen.

    >>> frame_rect((100, 100, 300, 200), (0, 0, 1920, 1080), 4)
    (96, 96, 304, 204)
    >>> frame_rect((0, 0, 300, 200), (0, 0, 1920, 1080), 4)
    (0, 0, 304, 204)
    """
    return (max(screen[0], area[0] - pad), max(screen[1], area[1] - pad),
            min(screen[2], area[2] + pad), min(screen[3], area[3] + pad))


class Orb:
    """The orb's window. root: the app's Tk root; px(n): n at 100 percent in this screen's units;
    on_click(): what a click on it does (stop the run)."""

    def __init__(self, root, px, on_click):
        self.root, self.px, self.on_click = root, px, on_click
        self.top = self.canvas = None
        self.images = []  # PhotoImages the canvas shows, kept alive
        self.dots = []
        self.keyed = False
        self.pulse = self.closing = self.restoring = None
        self.step = 0
        self.state = "working"
        self.text = self.detail = ""
        self.sticky = False
        self.offset = self.more = 0
        self.area = None
        self.at = None  # (left, top, right, bottom) on the screen while shown
        self.see_through = False

    # -- what the run calls --

    def show(self, area, text):
        """Up by area (rect units), saying text, the dot breathing."""
        self._cancel(self.closing)
        self.closing = None
        self.area = tuple(area)
        self.state, self.text = "working", text
        self.detail, self.sticky = "", False
        self._draw()
        self._breathe()

    def say(self, text):
        if self.top is not None and text != self.text and self.state == "working":
            self.text = text
            self._draw()

    def finish(self, area, text, *, detail="", ok=False, sticky=False):
        """Show the outcome even if we were waiting in a chat or an instruction box."""
        self._cancel(self.pulse)
        self._cancel(self.closing)
        self.pulse = self.closing = None
        self.area, self.detail, self.sticky = tuple(area), detail, sticky
        self.offset = 0
        self.state, self.text = ("done" if ok else "stopped"), text
        self._draw()
        if not sticky:
            self.closing = self.root.after(DONE_MS if ok else STOPPED_MS, self.close)

    def visible(self):
        return self.top is not None and not self.see_through

    @contextlib.contextmanager
    def hidden(self, rect=None):
        """See-through while the screen is copied: only when it's up and (given rect) over rect."""
        if self.top is None or self.at is None or self.see_through or (rect is not None and not overlaps(self.at, rect)):
            yield
            return
        self.see_through = True
        try:
            plat.overlay_visible(self.top, False)
            time.sleep(HIDE_S)
            yield
        finally:
            self.see_through = False
            if self.top is not None:
                plat.overlay_visible(self.top, True)

    def cancel_handback(self):
        """Opening the main panel supersedes a scheduled return to the question app."""
        self._cancel(self.restoring)
        self.restoring = None

    def close(self):
        self._cancel(self.pulse)
        self._cancel(self.closing)
        self._cancel(self.restoring)
        self.pulse = self.closing = self.restoring = None
        top, self.top, self.canvas, self.at = self.top, None, None, None
        self.images.clear()
        self.dots.clear()
        if top is not None and top.winfo_exists():
            top.destroy()


    # -- drawing --

    def _cancel(self, job):
        if job is not None:
            try:
                self.root.after_cancel(job)
            except tk.TclError:
                pass

    def _build(self):
        top = tk.Toplevel(self.root)
        top.withdraw()
        top.title("SnipJack answering")
        key = plat.overlay_window(top, "orb")
        self.keyed = key is not None
        self.bg = key or ui.INK
        if not self.keyed:
            top.configure(bg=self.bg)
        canvas = tk.Canvas(top, bg=self.bg, highlightthickness=0, bd=0, cursor="hand2")
        canvas.pack(fill="both", expand=True)
        canvas.bind("<Button-1>", self._click)
        self.top, self.canvas = top, canvas

    def _click(self, event):
        if self.state == "working":
            self.on_click()
        elif self.more and "more" in self.canvas.gettags("current"):
            self.offset = self.more if self.more < len(self.detail) else 0
            self._draw()
        else:
            self.close()

    def _pill(self, width, height, radius):
        """The pill, drawn 4 times over and shrunk so its edge is smooth, on the see-through color
        where the OS needs a solid one (its fringe then blends into the dark pill)."""
        big = 4
        image = Image.new("RGBA", (width * big, height * big), (0, 0, 0, 0))
        ImageDraw.Draw(image).rounded_rectangle((0, 0, width * big - 1, height * big - 1), radius=radius * big,
                                                fill=ui.INK, outline=ui.SCREEN_EDGE, width=big)  # a hairline: it
        # still has an edge over a dark title bar or a dark page
        image = image.resize((width, height), Image.LANCZOS)
        if self.bg.startswith("#"):
            ground = Image.new("RGBA", image.size, self.bg)
            # A keyed window has no partial alpha. Drop the resize filter's faint outer fringe.
            ground.paste(image, mask=image.getchannel("A").point(lambda a: 255 if a >= 128 else 0))
            image = ground.convert("RGB")
        return ImageTk.PhotoImage(image, master=self.root)

    def _icon(self, size, color):
        """Render the 20-unit inline orb or a still outcome symbol at display scale."""
        image = Image.new("RGB", (100, 100), ui.INK)
        draw = ImageDraw.Draw(image)
        if self.state == "working":
            for i in range(8):
                x = 50 + 37.5 * math.cos(i * math.pi / 4)
                y = 50 + 37.5 * math.sin(i * math.pi / 4)
                draw.ellipse((x - 6, y - 6, x + 6, y + 6), fill=color)
        else:
            draw.ellipse((5, 5, 95, 95), fill=_mix(ui.INK, color, .14), outline=color, width=6)
            if self.state == "done":
                draw.line([(27, 51), (44, 67), (74, 34)], fill=color, width=9, joint="curve")
            else:
                draw.rounded_rectangle((45, 24, 55, 57), radius=5, fill=color)
                draw.ellipse((44, 65, 56, 77), fill=color)
        return ImageTk.PhotoImage(image.resize((size, size), Image.LANCZOS), master=self.root)

    def _draw(self):
        if self.top is None:
            self._build()
        px, canvas = self.px, self.canvas
        dot, pad = px(20), px(12)
        left = pad + dot + px(10)
        monitors = plat.monitors() or [plat.virtual_screen()]
        screen = screen_of(self.area, monitors)
        right = px(38 if self.sticky else 15)
        wrap = max(1, min(px(MAX_TEXT), screen[2] - screen[0] - left - right - px(10)))
        canvas.delete("all")
        font = (plat.ui["font"], plat.ui["text_size"])
        title = canvas.create_text(left, 0, text=self.text, anchor="nw", width=wrap,
                                   fill=ui.ON_INK, font=(*font, "bold") if self.detail else font)
        x0, y0, x1, y1 = canvas.bbox(title)
        text_w, text_h = x1 - x0, y1 - y0
        self.more = 0
        if self.detail:
            page = self.detail[self.offset:]
            body = canvas.create_text(left, text_h + px(5), text=page, anchor="nw", width=wrap, tags="detail",
                                      fill="#d4dbe5", font=font)
            # Keep unusually long page labels and replies within the display.
            limit = min(px(320), screen[3] - screen[1] - px(80))
            if canvas.bbox(body)[3] > limit:
                low, high = 0, len(page)
                while high - low > 1:
                    mid = (low + high) // 2
                    canvas.itemconfigure(body, text=page[:mid] + "...")
                    if canvas.bbox(body)[3] <= limit:
                        low = mid
                    else:
                        high = mid
                cut = page.rfind(" ", low // 2, low)
                count = cut + 1 if cut >= 0 else max(1, low)
                canvas.itemconfigure(body, text=page[:count].rstrip() + "...")
                if self.sticky:
                    self.more = self.offset + count
            elif self.offset:
                self.more = len(self.detail)
            x0, _, x1, text_h = canvas.bbox(body)
            text_w = max(text_w, x1 - x0)
            if self.more:
                link = canvas.create_text(left, text_h + px(8), anchor="nw", tags="more",
                                          text="More" if self.more < len(self.detail) else "Back to start",
                                          fill=ui.BLUE_ON_INK, font=(*font, "bold"))
                text_w, text_h = wrap, canvas.bbox(link)[3]
        height = max(dot, text_h) + px(20)
        width = left + text_w + right
        canvas.move("all", 0, (height - text_h) // 2)
        canvas.configure(width=width, height=height)
        self.images.clear()
        if self.keyed:
            radius = px(14) if self.detail else height // 2
            self.images.append(self._pill(width, height, radius))
            canvas.tag_lower(canvas.create_image(0, 0, image=self.images[0], anchor="nw"))
        if self.sticky:
            x, y, r = width - px(18), px(20), px(4)
            for sign in (-1, 1):
                canvas.create_line(x-r, y-sign*r, x+r, y+sign*r, fill="#c3ccd7", width=px(2), capstyle="round")
        color = {"working": WORKING, "done": DONE, "stopped": STOPPED}[self.state]
        colors = ([_mix(DIM, WORKING, breath(i)) for i in range(FRAMES)]
                  if self.state == "working" and not plat.reduce_motion() else [color])
        self.dots = [self._icon(dot, c) for c in colors]
        self.dot_item = canvas.create_image(pad, px(10) if self.detail else (height - dot) // 2,
                                            image=self.dots[self.step % len(self.dots)], anchor="nw")
        x, y = place(self.area, screen, (width, height))
        self.at = (x, y, x + width, y + height)
        self.top.geometry(f"{width}x{height}+{x}+{y}")
        was_withdrawn = self.top.state() == "withdrawn"
        front = plat.remember_front() if was_withdrawn else None
        if was_withdrawn:
            self.top.deiconify()
        plat.overlay_shown(self.top, (x, y, width, height), "orb")
        if front is not None:
            plat.return_front(front)
            self._cancel(self.restoring)

            def give_back(token=front):
                self.restoring = None
                if self.top is not None:
                    plat.return_front(token)
            self.restoring = self.root.after(50, give_back)

    def _breathe(self):
        self._cancel(self.pulse)
        self.pulse = None
        seq = self.dots
        if self.top is None or self.state != "working" or len(seq) < 2:
            return
        self.step = (self.step + 1) % len(seq)
        self.canvas.itemconfigure(self.dot_item, image=seq[self.step])
        self.pulse = self.root.after(PULSE_MS // FRAMES, self._breathe)


class AreaFrame:
    """A click-through outline right round the picked target while Answer it runs, so it's always
    clear which box or window it screenshotted and is about to click in."""

    def __init__(self, root, px):
        self.root, self.px = root, px
        self.top = self.canvas = self.handle = self.at = None
        self.see_through = False

    def show(self, area):
        self.close()
        outset = max(3, min(self.px(3) + self.px(1), GAP - 1))
        width = max(1, min(self.px(2), outset - 1))
        monitors = plat.monitors() or [plat.virtual_screen()]
        fx0, fy0, fx1, fy1 = frame_rect(tuple(area), screen_of(area, monitors), outset)
        fw, fh = max(4, fx1 - fx0), max(4, fy1 - fy0)
        self.at = (fx0, fy0, fx1, fy1)
        handle = plat.frame_open(self.at, ui.BLUE, width)
        if handle is not None:
            self.handle = handle
            return
        top = self.top = tk.Toplevel(self.root)
        top.withdraw()
        top.title("SnipJack target")
        key = plat.overlay_window(top, "frame")
        canvas = self.canvas = tk.Canvas(top, bg=key, highlightthickness=0, bd=0, width=fw, height=fh)
        canvas.pack(fill="both", expand=True)
        inset = width // 2
        canvas.create_rectangle(inset, inset, fw - 1 - inset, fh - 1 - inset, outline=ui.BLUE, width=width)
        top.geometry(f"{fw}x{fh}+{fx0}+{fy0}")
        top.deiconify()
        plat.overlay_shown(top, (fx0, fy0, fw, fh), "frame")

    def visible(self):
        return self.at is not None and not self.see_through

    @contextlib.contextmanager
    def hidden(self, rect=None):
        """See-through while the screen is copied, when up and overlapping rect."""
        if self.at is None or self.see_through or (rect is not None and not overlaps(self.at, rect)):
            yield
            return
        self.see_through = True
        try:
            if self.handle is not None:
                plat.frame_visible(self.handle, False)
            elif self.top is not None:
                plat.overlay_visible(self.top, False)
            time.sleep(HIDE_S)
            yield
        finally:
            self.see_through = False
            if self.handle is not None:
                plat.frame_visible(self.handle, True)
            elif self.top is not None:
                plat.overlay_visible(self.top, True)

    def close(self):
        handle, self.handle = self.handle, None
        top, self.top, self.canvas, self.at = self.top, None, None, None
        if handle is not None:
            plat.frame_close(handle)
        if top is not None and top.winfo_exists():
            top.destroy()
