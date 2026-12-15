"""The non-activating Answer it status card and click-through target frame.

A PasserJack-style eight-dot ring indicates work. Only its brightness changes and
reduced motion holds it still. A click stops work or dismisses the result.
It never covers what is read or clicked: place() puts it outside the area when there's room, and
the run copies the screen only inside hidden(), which makes it see-through first. It is made
see-through (alpha 0) rather than taken down, because on a Mac Tk brings the app forward each time
a window of it is shown, which would take the front from the question.

"""
import contextlib
import logging
import math
import time
import tkinter as tk
import traceback

from PIL import Image, ImageDraw, ImageTk

from . import plat, ui

log = logging.getLogger("snipper")

GAP = 8  # rect units between the orb and the area
PULSE_MS = 1600  # one breath of the dot
FRAMES = 16  # dot colors drawn ahead, one breath: a new one every PULSE_MS / FRAMES
HIDE_S = 0.08  # after it goes see-through, before a copy of the screen: the compositor's next frames
DONE_MS, STOPPED_MS = 3200, 4000  # how long the last words stay
MAX_TEXT = 300  # the widest its words run at 100 percent, before they wrap
WORKING, DONE, STOPPED = ui.BLUE_ON_INK, ui.LAMP_ON, "#ffbc66"
WATCHING, PAUSED = ui.LAMP_ON, "#ffbc66"
DIM = "#527ca9"  # the dot at the bottom of a breath: WORKING toward the pill
INK_HOVER_PILL = "#22262e"


def elapsed_label(seconds, after=3):
    """Elapsed seconds shown on a working orb once it reaches after seconds.

    >>> [elapsed_label(s) for s in (0, 2.9, 3, 42, 65)]
    ['', '', '3s', '42s', '1m 5s']
    """
    whole = int(seconds)
    if whole < after:
        return ""
    if whole < 60:
        return f"{whole}s"
    return f"{whole // 60}m {whole % 60}s"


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
        self.started_at = None
        self.elapsed_job = None
        self.hovered = False
        self.copy_text = ""
        self.on_retry = None
        self.copied_timer = None
        self.copied_flag = False
        self.highlights = []
        self.show_elapsed = True
        self._shown_elapsed = ""
        self._copy_failed = False
        self._dot_key = None

    def _active_mode(self):
        return self.state in ("working", "watching", "paused")

    def orb_windows(self):
        """All Tk toplevels owned by this orb (the card and any choice highlights)."""
        return [w for w in (self.top, *(h.top for h in self.highlights)) if w is not None]

    def _close_highlights(self):
        highlights, self.highlights = self.highlights, []
        for frame in highlights:
            frame.close()

    # -- what the run calls --

    def show(self, area, text, *, mode="working", show_elapsed=True):
        """Up by area (rect units), saying text, the dot breathing when working."""
        self._cancel(self.closing)
        self._cancel(self.elapsed_job)
        self._cancel(self.copied_timer)
        self._cancel(self.pulse)
        self.closing = self.elapsed_job = self.copied_timer = self.pulse = None
        self._close_highlights()
        self.area = tuple(area)
        self.state, self.text = mode, text
        self.detail, self.sticky = "", False
        self.copy_text, self.on_retry, self.copied_flag = "", None, False
        self._copy_failed = False
        self.show_elapsed = show_elapsed
        self.started_at = time.monotonic()
        self._shown_elapsed = ""
        self._draw()
        if mode == "working":
            self._breathe()
            if show_elapsed:
                self.elapsed_job = self.root.after(1000, self._tick_elapsed)

    def say(self, text, area=None):
        if self.top is not None and self._active_mode():
            new_area = tuple(area) if area is not None else None
            if text != self.text or (new_area is not None and new_area != self.area):
                self.text = text
                if new_area is not None:
                    self.area = new_area
                self._draw()

    def _tick_elapsed(self):
        self.elapsed_job = None
        if self.top is None or self.state != "working" or not self.show_elapsed:
            return
        now_label = elapsed_label(time.monotonic() - self.started_at) if self.started_at is not None else ""
        if now_label != self._shown_elapsed:
            self._draw()
        self.elapsed_job = self.root.after(1000, self._tick_elapsed)

    def finish(self, area, text, *, detail="", ok=False, sticky=False, copy_text="", on_retry=None, highlights=()):
        """Show the outcome even if we were waiting in a chat or an instruction box."""
        self._cancel(self.pulse)
        self._cancel(self.closing)
        self._cancel(self.elapsed_job)
        self._cancel(self.copied_timer)
        self.pulse = self.closing = self.elapsed_job = self.copied_timer = None
        self._close_highlights()
        self.hovered = False
        self._shown_elapsed = ""
        self.area, self.detail, self.sticky = tuple(area), detail, sticky
        self.copy_text, self.on_retry, self.copied_flag = copy_text or "", on_retry, False
        self._copy_failed = False
        self.offset = 0
        self.state, self.text = ("done" if ok else "stopped"), text
        for rect in highlights:
            frame = AreaFrame(self.root, self.px)
            frame.show(rect, color="#ffbc66")
            self.highlights.append(frame)
        self._draw()
        if not sticky:
            self.closing = self.root.after(DONE_MS if ok else STOPPED_MS, self.close)

    def visible(self):
        return self.top is not None and not self.see_through

    @contextlib.contextmanager
    def hidden(self, rect=None):
        """See-through while the screen is copied: only when it's up and (given rect) over rect."""
        hide_self = (self.top is not None and self.at is not None and not self.see_through
                     and (rect is None or overlaps(self.at, rect)))
        with contextlib.ExitStack() as stack:
            for frame in self.highlights:
                stack.enter_context(frame.hidden(rect))
            if not hide_self:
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
        self._cancel(self.elapsed_job)
        self._cancel(self.copied_timer)
        self.pulse = self.closing = self.restoring = self.elapsed_job = self.copied_timer = None
        self._close_highlights()
        self.hovered = False
        self._shown_elapsed = ""
        top, self.top, self.canvas, self.at = self.top, None, None, None
        self.images.clear()
        self.dots.clear()
        self._dot_key = None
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
        canvas.bind("<Enter>", lambda _e: self._set_hover(True))
        canvas.bind("<Leave>", lambda _e: self._set_hover(False))
        self.top, self.canvas = top, canvas

    def _set_hover(self, over):
        if self.hovered != over and self._active_mode():
            self.hovered = over
            self._draw()

    def _reset_copied(self):
        self.copied_timer = None
        if self.top is not None and (self.copied_flag or self._copy_failed):
            self.copied_flag = self._copy_failed = False
            self._draw()

    def _click(self, event):
        if self._active_mode():
            self.on_click()
            return
        tags = self.canvas.gettags("current") if self.canvas is not None else ()
        if self.more and "more" in tags:
            self.offset = self.more if self.more < len(self.detail) else 0
            self._draw()
        elif self.copy_text and "copy" in tags:
            try:
                plat.text_to_clipboard(self.copy_text)
            except OSError:
                log.error(traceback.format_exc())
                plat.beep()
                self._copy_failed = True
                self.copied_flag = False
                self._cancel(self.copied_timer)
                self.copied_timer = self.root.after(1500, self._reset_copied)
                self._draw()
                return
            self._copy_failed = False
            self.copied_flag = True
            self._cancel(self.copied_timer)
            self.copied_timer = self.root.after(1500, self._reset_copied)
            self._draw()
        elif self.on_retry is not None and "retry" in tags:
            retry = self.on_retry
            self.close()
            retry()
        else:
            self.close()

    def _pill(self, width, height, radius, fill_bg=ui.INK):
        """The pill, drawn 4 times over and shrunk so its edge is smooth, on the see-through color
        where the OS needs a solid one (its fringe then blends into the dark pill)."""
        big = 4
        image = Image.new("RGBA", (width * big, height * big), (0, 0, 0, 0))
        ImageDraw.Draw(image).rounded_rectangle((0, 0, width * big - 1, height * big - 1), radius=radius * big,
                                                fill=fill_bg, outline=ui.SCREEN_EDGE, width=big)  # a hairline: it
        # still has an edge over a dark title bar or a dark page
        image = image.resize((width, height), Image.LANCZOS)
        if self.bg.startswith("#"):
            ground = Image.new("RGBA", image.size, self.bg)
            # A keyed window has no partial alpha. Drop the resize filter's faint outer fringe.
            ground.paste(image, mask=image.getchannel("A").point(lambda a: 255 if a >= 128 else 0))
            image = ground.convert("RGB")
        return ImageTk.PhotoImage(image, master=self.root)

    def _icon(self, size, color, bg_fill=ui.INK):
        """Render the 20-unit inline orb or a still outcome symbol at display scale."""
        image = Image.new("RGB", (100, 100), bg_fill)
        draw = ImageDraw.Draw(image)
        if self.state == "working":
            for i in range(8):
                x = 50 + 37.5 * math.cos(i * math.pi / 4)
                y = 50 + 37.5 * math.sin(i * math.pi / 4)
                draw.ellipse((x - 6, y - 6, x + 6, y + 6), fill=color)
        elif self.state in ("watching", "paused"):
            draw.ellipse((10, 10, 90, 90), fill=_mix(bg_fill, color, .16), outline=color, width=6)
            draw.ellipse((32, 32, 68, 68), fill=color)
        else:
            draw.ellipse((5, 5, 95, 95), fill=_mix(bg_fill, color, .14), outline=color, width=6)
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
        pill_bg = INK_HOVER_PILL if (self.hovered and self._active_mode()) else ui.INK
        if not self.keyed:
            self.bg = pill_bg
            self.top.configure(bg=pill_bg)
            canvas.configure(bg=pill_bg)
        dot, pad = px(20), px(12)
        left = pad + dot + px(10)
        monitors = plat.monitors() or [plat.virtual_screen()]
        screen = screen_of(self.area, monitors)
        active = self._active_mode() and not self.detail
        right = px(38 if self.sticky else (28 if active else 15))
        wrap = max(1, min(px(MAX_TEXT), screen[2] - screen[0] - left - right - px(10)))
        canvas.delete("all")
        font = (plat.ui["font"], plat.ui["text_size"])
        title = canvas.create_text(left, 0, text=self.text, anchor="nw", width=wrap,
                                   fill=ui.ON_INK, font=(*font, "bold") if self.detail else font)
        x0, y0, x1, y1 = canvas.bbox(title)
        text_w, text_h = x1 - x0, y1 - y0
        self._shown_elapsed = ""
        if active and self.state == "working" and self.show_elapsed and self.started_at is not None:
            elapsed = elapsed_label(time.monotonic() - self.started_at)
            self._shown_elapsed = elapsed
            if elapsed:
                e_item = canvas.create_text(x1 + px(6), y0, text=f"· {elapsed}", anchor="nw",
                                            fill="#9aa3b0", font=font)
                ex0, _ey0, ex1, ey1 = canvas.bbox(e_item)
                text_w = max(text_w, ex1 - x0)
                text_h = max(text_h, ey1 - y0)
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
            actions = []
            if self.more:
                actions.append(("more", "More" if self.more < len(self.detail) else "Back to start", ui.BLUE_ON_INK))
            if self.sticky and self.copy_text:
                copy_lbl = "Copy failed" if self._copy_failed else ("Copied" if self.copied_flag else "Copy")
                copy_fg = STOPPED if self._copy_failed else (ui.LAMP_ON if self.copied_flag else ui.BLUE_ON_INK)
                actions.append(("copy", copy_lbl, copy_fg))
            if self.sticky and self.on_retry is not None:
                actions.append(("retry", "Try again", ui.BLUE_ON_INK))
            if actions:
                ax, ay = left, text_h + px(8)
                for tag, label_text, fill in actions:
                    item = canvas.create_text(ax, ay, anchor="nw", tags=tag, text=label_text,
                                              fill=fill, font=(*font, "bold"))
                    ix0, _iy0, ix1, iy1 = canvas.bbox(item)
                    ax = ix1 + px(14)
                    text_w = max(text_w, ix1 - left)
                    text_h = max(text_h, iy1)
        height = max(dot, text_h) + px(20)
        width = left + text_w + right
        canvas.move("all", 0, (height - text_h) // 2)
        canvas.configure(width=width, height=height)
        self.images.clear()
        if self.keyed:
            radius = px(14) if self.detail else height // 2
            self.images.append(self._pill(width, height, radius, pill_bg))
            canvas.tag_lower(canvas.create_image(0, 0, image=self.images[0], anchor="nw"))
        if self.sticky:
            x, y, r = width - px(18), px(20), px(4)
            for sign in (-1, 1):
                canvas.create_line(x-r, y-sign*r, x+r, y+sign*r, fill="#c3ccd7", width=px(2), capstyle="round")
        elif active:
            x, y, r = width - px(14), height // 2, px(3)
            x_fill = ui.ON_INK if self.hovered else "#6b7380"
            for sign in (-1, 1):
                canvas.create_line(x - r, y - sign * r, x + r, y + sign * r, fill=x_fill,
                                   width=max(1, px(2)), capstyle="round")
        color = {"working": WORKING, "done": DONE, "stopped": STOPPED,
                 "watching": WATCHING, "paused": PAUSED}[self.state]
        dot_key = (self.state, dot, pill_bg)
        if dot_key != self._dot_key or not self.dots:
            colors = ([_mix(DIM, WORKING, breath(i)) for i in range(FRAMES)]
                      if self.state == "working" and not plat.reduce_motion() else [color])
            self.dots = [self._icon(dot, c, pill_bg) for c in colors]
            self._dot_key = dot_key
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

    def show(self, area, color=None):
        self.close()
        color = color or ui.BLUE_ON_INK
        outset = max(3, min(self.px(3) + self.px(1), GAP - 1))
        width = max(1, min(self.px(2), outset - 1))
        monitors = plat.monitors() or [plat.virtual_screen()]
        fx0, fy0, fx1, fy1 = frame_rect(tuple(area), screen_of(area, monitors), outset)
        fw, fh = max(4, fx1 - fx0), max(4, fy1 - fy0)
        self.at = (fx0, fy0, fx1, fy1)
        handle = plat.frame_open(self.at, color, width)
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
        canvas.create_rectangle(0, 0, fw - 1, fh - 1, outline=ui.INK, width=1)
        canvas.create_rectangle(1 + inset, 1 + inset, fw - 2 - inset, fh - 2 - inset, outline=color, width=width)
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
