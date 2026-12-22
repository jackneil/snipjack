"""Take the README pictures on Windows: the window's tabs, the clip history window, the picker
and the note by the menu.

    python scripts/readme_shots.py [--out docs/images] [--all] [--scale 2]

Without --all it takes the Snip and Shortcuts tabs only; --scale takes them as a display scaled
that many times would show them. The real window is built from sample settings and sample clips
in a temporary folder. It never claims its hotkeys or puts up a tray icon, so nothing else
running on this PC changes what the pictures show. Each picture is the window's own pixels
(PrintWindow), cut to its visible frame, so nothing behind or around the window can get in. The
picker freezes a made-up desktop, never the real screen.
"""
import argparse
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SAMPLE_BOX = [160, 140, 800, 500]
SAMPLE_SOURCE = {"kind": "window", "window": {"exe": "chrome.exe", "cls": "Chrome_WidgetWin_1",
                                              "title": "Sales dashboard - Google Chrome", "rect": [160, 140, 1100, 760],
                                              "id": None}}
SAMPLE_SPOT = {"x": 1180, "y": 640}
SAMPLE_TARGET = {"exe": "Notepad.exe", "cls": "Notepad", "title": "Team notes - Notepad", "rect": None, "id": None}
SAMPLE_MESSAGE = "Latest numbers as of {time}"


def frame_crop(window_rect, frame_rect):
    """Where the visible frame sits inside the window's full rect (which on Windows 10 and 11
    includes invisible resize borders), as a crop box for the window's picture.

    >>> frame_crop((93, 50, 721, 539), (100, 50, 714, 532))
    (7, 0, 621, 482)
    """
    left, top = frame_rect[0] - window_rect[0], frame_rect[1] - window_rect[1]
    return left, top, left + frame_rect[2] - frame_rect[0], top + frame_rect[3] - frame_rect[1]


def trim_black_edges(picture):
    """Cut off the solid black lines at the left, right and bottom edges: the window border Windows
    draws itself, which PrintWindow leaves black below the title bar.

    >>> from PIL import Image, ImageDraw
    >>> img = Image.new("RGB", (10, 8), (240, 240, 240))
    >>> draw = ImageDraw.Draw(img)
    >>> draw.line((0, 2, 0, 7), fill="black"); draw.line((9, 2, 9, 7), fill="black"); draw.line((0, 7, 9, 7), fill="black")
    >>> trim_black_edges(img).size
    (8, 7)
    >>> trim_black_edges(Image.new("RGB", (4, 4), (240, 240, 240))).size
    (4, 4)
    """
    black = ((0, 0), (0, 0), (0, 0))

    def is_black(box):
        return picture.crop(box).convert("RGB").getextrema() == black
    left, top, right, bottom = 0, 0, picture.width, picture.height
    while bottom - top > 2 and is_black((left, bottom - 1, right, bottom)):
        bottom -= 1
    middle = (top + bottom) // 2  # the side borders run below the title bar, so look at the lower half
    while right - left > 2 and is_black((left, middle, left + 1, bottom)):
        left += 1
    while right - left > 2 and is_black((right - 1, middle, right, bottom)):
        right -= 1
    return picture.crop((left, top, right, bottom))


def sample_windows(width, height):
    """Two made-up windows for the picker's picture, front to back, placed by the main monitor's
    size: a browser window over a notes window."""
    def place(a, b, c, d):
        return [round(width * a), round(height * b), round(width * c), round(height * d)]
    return [{"id": 1, "exe": "chrome.exe", "cls": "Chrome_WidgetWin_1", "title": "Sales dashboard - Google Chrome",
             "rect": place(0.40, 0.20, 0.72, 0.66), "page": "chart"},
            {"id": 2, "exe": "notepad.exe", "cls": "Notepad", "title": "Team notes - Notepad",
             "rect": place(0.28, 0.10, 0.50, 0.46), "page": "notes"}]


PICKER_CROP = (0.25, 0.0, 0.75, 0.72)  # the part of the main monitor the picker's picture shows


def sample_desktop(size, origin, windows):
    """A made-up desktop the size of the virtual screen (whose top-left is origin) for the
    picker's picture: a plain backdrop and the sample windows, so no real screen is ever in it."""
    from PIL import Image, ImageDraw, ImageFont

    def font(px):
        try:
            return ImageFont.truetype("segoeui.ttf", px)
        except OSError:
            return ImageFont.load_default()
    desk = Image.new("RGB", size, "#2f3e4e")
    draw = ImageDraw.Draw(desk)
    for window in reversed(windows):
        left, top, right, bottom = (v - o for v, o in zip(window["rect"], (*origin, *origin)))
        bar = max(28, (bottom - top) // 16)
        draw.rectangle((left, top, right, bottom), fill="white", outline="#9aa4ae", width=2)
        draw.rectangle((left, top, right, top + bar), fill="#e9ecef")
        shown = window["title"].removesuffix(" - Google Chrome")  # Chrome's tab shows the page's title alone
        draw.text((left + bar // 2, top + bar // 2), shown, fill="#222222", font=font(bar // 2), anchor="lm")
        inside = bar // 2
        if window["page"] == "chart":
            draw.text((left + inside, top + bar + inside), "Weekly sign-ups", fill="#222222", font=font(bar * 2 // 3))
            base, step = bottom - inside, (right - left - 2 * inside) // 7
            for i, share in enumerate((0.35, 0.55, 0.45, 0.7, 0.8, 0.62, 0.9)):
                x = left + inside + i * step
                draw.rectangle((x, base - share * (bottom - top - 3 * bar), x + step * 2 // 3, base), fill="#1a5fb4")
        else:
            for row, line in enumerate(("Agenda", "1. Launch date", "2. Pricing page", "3. Support hours")):
                draw.text((left + inside, top + bar + inside + row * bar * 3 // 2), line, fill="#333333",
                          font=font(bar * 2 // 3))
    return desk


def window_picture(window):
    """A PIL image of exactly one window (a Tk toplevel, or a window handle): its own pixels, cut
    to its visible frame."""
    import ctypes
    from ctypes import wintypes

    from PIL import Image

    # own handles with full types, so 64-bit handles pass whole and plat.win's are left as they are
    user32, gdi32, dwmapi = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32"), ctypes.WinDLL("dwmapi")
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetDC.argtypes, user32.GetDC.restype = [wintypes.HWND], wintypes.HDC
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
    dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    gdi32.CreateCompatibleDC.argtypes, gdi32.CreateCompatibleDC.restype = [wintypes.HDC], wintypes.HDC
    gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    gdi32.SelectObject.argtypes, gdi32.SelectObject.restype = [wintypes.HDC, wintypes.HGDIOBJ], wintypes.HGDIOBJ
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
    gdi32.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, ctypes.c_void_p,
                                ctypes.c_void_p, wintypes.UINT]
    hwnd = window if isinstance(window, int) else int(window.wm_frame(), 16)
    rect, frame = wintypes.RECT(), wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    if dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(frame), ctypes.sizeof(frame)) != 0:  # extended frame
        frame = rect
    width, height = rect.right - rect.left, rect.bottom - rect.top
    screen = user32.GetDC(None)
    memory = gdi32.CreateCompatibleDC(screen)
    bitmap = gdi32.CreateCompatibleBitmap(screen, width, height)
    old = gdi32.SelectObject(memory, bitmap)
    try:
        if not user32.PrintWindow(hwnd, memory, 2):  # PW_RENDERFULLCONTENT
            raise OSError("PrintWindow refused")

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                        ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
                        ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
                        ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                        ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]
        header = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
        buffer = ctypes.create_string_buffer(width * height * 4)
        if gdi32.GetDIBits(memory, bitmap, 0, height, buffer, ctypes.byref(header), 0) != height:
            raise OSError("GetDIBits read short")
    finally:
        gdi32.SelectObject(memory, old)
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(memory)
        user32.ReleaseDC(None, screen)
    picture = Image.frombuffer("RGB", (width, height), buffer, "raw", "BGRX", 0, 1)
    whole = (rect.left, rect.top, rect.right, rect.bottom)
    return trim_black_edges(picture.crop(frame_crop(whole, (frame.left, frame.top, frame.right, frame.bottom))))


def sample_clips():
    """Plain made-up pictures for the history window: a chart, a note and a status card."""
    from PIL import Image, ImageDraw, ImageFont

    def font(size):
        try:
            return ImageFont.truetype("segoeui.ttf", size)
        except OSError:
            return ImageFont.load_default()
    clips = []
    chart = Image.new("RGB", (640, 360), "white")
    draw = ImageDraw.Draw(chart)
    draw.text((24, 16), "Weekly sign-ups", fill="#222222", font=font(28))
    for i, value in enumerate((120, 180, 150, 230, 260, 210, 300)):
        x = 50 + i * 80
        draw.rectangle((x, 330 - value, x + 50, 330), fill="#1a5fb4")
    clips.append((chart, None))
    note = Image.new("RGB", (640, 360), "#fffbe6")
    draw = ImageDraw.Draw(note)
    for row, line in enumerate(("Agenda", "1. Launch date", "2. Pricing page", "3. Support hours")):
        draw.text((32, 28 + row * 64), line, fill="#333333", font=font(40 if row == 0 else 32))
    clips.append((note, "Agenda\n1. Launch date\n2. Pricing page\n3. Support hours"))
    card = Image.new("RGB", (640, 360), "#e8f5e9")
    draw = ImageDraw.Draw(card)
    draw.rounded_rectangle((40, 100, 600, 260), radius=24, fill="#2e7d32")
    draw.text((80, 145), "Build passed: 214 tests", fill="white", font=font(36))
    clips.append((card, None))
    line = Image.new("RGB", (640, 360), "white")
    draw = ImageDraw.Draw(line)
    draw.text((24, 16), "Server load", fill="#222222", font=font(28))
    points = [(40 + i * 45, 300 - h) for i, h in enumerate((40, 70, 60, 120, 90, 150, 140, 200, 170, 230, 210, 250, 240))]
    draw.line(points, fill="#c64600", width=6)
    clips.append((line, None))
    todo = Image.new("RGB", (640, 360), "#f3f0ff")
    draw = ImageDraw.Draw(todo)
    for row, (done, item) in enumerate(((True, "Send the slides"), (True, "Book the room"), (False, "Order lunch"))):
        y = 50 + row * 90
        draw.rectangle((40, y, 84, y + 44), outline="#5b4bb7", width=4, fill="#5b4bb7" if done else None)
        draw.text((110, y - 2), item, fill="#333333", font=font(36))
    clips.append((todo, "Send the slides\nBook the room\nOrder lunch"))
    swatches = Image.new("RGB", (640, 360), "white")
    draw = ImageDraw.Draw(swatches)
    for i, color in enumerate(("#1a5fb4", "#26a269", "#e5a50a", "#c64600", "#813d9c")):
        draw.rounded_rectangle((30 + i * 120, 90, 130 + i * 120, 270), radius=16, fill=color)
    clips.append((swatches, None))
    return clips


def picker_picture(app, plat, settle, width=1280):
    """The picker over a made-up desktop (sample_desktop: the real screen is never grabbed), with
    the mouse over the browser window so it's outlined and named: the PICKER_CROP part of the
    main monitor, width pixels wide."""
    from PIL import Image

    from snipper.app import HINT_AREA

    left, top, across, down, _scale = plat.overlay_screens()[0]
    screen_w, screen_h = plat.primary_size()
    windows = sample_windows(screen_w, screen_h)
    desk = sample_desktop((across, down), (left, top), windows)
    real = plat.grab, plat.windows_front_to_back
    plat.grab = lambda bbox: desk.crop(tuple(v - o for v, o in zip(bbox, (left, top, left, top))))
    plat.windows_front_to_back = lambda: [dict(w) for w in windows]
    try:
        app.overlay("box", HINT_AREA, lambda result, crop: None)
        settle(0.5)
        ox, oy = app.canvas_origin
        app.canvas.event_generate("<Motion>", x=round(screen_w * 0.62) - ox, y=round(screen_h * 0.50) - oy)
        settle(0.4)
        overlay = app.canvas.winfo_toplevel()
        whole = window_picture(overlay)
        overlay.event_generate("<Escape>")
        settle(0.3)
    finally:
        plat.grab, plat.windows_front_to_back = real
    a, b, c, d = (round(share * size) for share, size in zip(PICKER_CROP, (screen_w, screen_h, screen_w, screen_h)))
    part = whole.crop((a - left, b - top, c - left, d - top))
    return part.resize((width, round(width * part.height / part.width)), Image.Resampling.LANCZOS)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default=str(REPO / "docs" / "images"))
    parser.add_argument("--all", action="store_true", help="every tab, not only the two the README shows")
    parser.add_argument("--scale", type=float, default=1.0, help="times this display's scaling (2 for 200 percent)")
    args = parser.parse_args(argv)
    sys.path.insert(0, str(REPO))
    import tkinter as tk

    from snipper import __version__, core, plat
    from snipper.app import App

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="snipper-readme-"))
    core.save_settings(folder / core.SETTINGS_FILE, dict(
        core.default_settings(), box=SAMPLE_BOX, source=SAMPLE_SOURCE, spot=SAMPLE_SPOT, target=SAMPLE_TARGET,
        message=SAMPLE_MESSAGE, tray_promoted=True, guide="done", files={"folder": r"C:\Pictures\SnipJack"},
        updates={"check": True, "last": time.time(), "latest": None}))  # on, as it starts, and just checked
    for minute, (image, text) in enumerate(sample_clips()):
        core.save_history(folder / core.HISTORY_DIR, image, text, now=datetime(2026, 12, 4, 9, 10 + minute * 7, 12))

    plat.set_dpi_aware()
    root = tk.Tk()
    root.withdraw()
    plat.window_icon(root, plat.make_icon(folder))
    root.tk.call("tk", "scaling", plat.system_dpi() / 72 * args.scale)
    # its own name, not the installed copy's: the Settings tab shows whether that name starts at sign-in
    app = App(root, folder, core.instance_names("readme"))

    def settle(seconds=0.6):
        end = time.time() + seconds
        while time.time() < end:
            root.update()
            time.sleep(0.02)
    try:
        app.message_var.set(SAMPLE_MESSAGE)
        app.show_panel()
        settle()
        shots = []
        tabs = app.tab_names if args.all else ("Snip", "Shortcuts")
        for tab, name in ((tab, f"{tab.lower()}-tab.png") for tab in tabs):
            app.notebook.select(app.tab_names.index(tab))
            settle()
            shots.append((window_picture(app.panel), name))
        app.panel.withdraw()
        app.show_history()
        settle(1.0)
        shots.append((window_picture(app.history_win), "clip-history.png"))
        app.history_win.withdraw()
        if args.all:
            app.open_advanced()
            settle(0.8)
            shots.append((window_picture(app.advanced_win), "advanced-paste.png"))
            app.advanced_win.withdraw()
        shots.append((picker_picture(app, plat, settle), "picker.png"))
        note = plat.toast(core.check_words("newest", __version__))
        settle(0.5)
        try:
            shots.append((window_picture(note), "note.png"))
        finally:
            plat.untoast(note)
        for picture, name in shots:
            picture.save(out / name, optimize=True)
            print(f"{out / name}  {picture.width} x {picture.height}")
    finally:
        root.destroy()
    return 0


if __name__ == "__main__":
    sys.exit(main())
