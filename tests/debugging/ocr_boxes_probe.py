"""E3 for the answer loop (docs/plans/2026-12-09-answer-loop.html), Windows: do the text reader's
word boxes, scaled back by core.ocr_scale's factor, land on the words' real screen positions? And
does the reader merge two columns at the same height into one line?

Draws words at known spots in a Tk window on top of everything, grabs that area of the screen, reads
it with Windows.Media.Ocr and compares. No mouse or keys. Run with the app's dev venv (it needs
pillow and winrt), from any folder:
    python tests/debugging/ocr_boxes_probe.py
"""
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import font as tkfont

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from PIL import Image  # noqa: E402

from snipper import core  # noqa: E402
from snipper.plat import win  # noqa: E402

TOLERANCE = 3  # pixels, the plan's bar


def ocr_word_boxes(img):
    """[(line number, text, left, top, right, bottom)] in the picture's own pixels."""
    from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage.streams import DataWriter
    engine = OcrEngine.try_create_from_user_profile_languages()
    factor = core.ocr_scale(img.width, img.height, OcrEngine.max_image_dimension)
    if factor != 1:
        img = img.resize((max(1, round(img.width * factor)), max(1, round(img.height * factor))),
                         Image.Resampling.LANCZOS)
    red, green, blue, alpha = img.convert("RGBA").split()
    writer = DataWriter()
    writer.write_bytes(Image.merge("RGBA", (blue, green, red, alpha)).tobytes())
    bitmap = SoftwareBitmap.create_copy_from_buffer(writer.detach_buffer(), BitmapPixelFormat.BGRA8, img.width,
                                                    img.height, BitmapAlphaMode.PREMULTIPLIED)
    result = engine.recognize_async(bitmap).get()
    out = []
    for number, line in enumerate(result.lines):
        for word in line.words:
            r = word.bounding_rect
            out.append((number, word.text, r.x / factor, r.y / factor, (r.x + r.width) / factor,
                        (r.y + r.height) / factor))
    return factor, out


def case(name, size, points, words):
    """Draw words (text, x, y) on a white window of size at points-size Segoe UI; read it back."""
    root = tk.Tk()
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    width, height = size
    root.geometry(f"{width}x{height}+200+200")
    canvas = tk.Canvas(root, width=width, height=height, bg="white", highlightthickness=0)
    canvas.pack()
    face = tkfont.Font(root=root, family="Segoe UI", size=points)
    for phrase, x, y in words:  # each phrase is one text item, so its words sit at normal spacing
        canvas.create_text(x, y, text=phrase, anchor="nw", font=face, fill="black")
    root.update()
    root.after(600)
    root.update()
    left, top = root.winfo_rootx(), root.winfo_rooty()
    truth, line_height = {}, face.metrics("linespace")
    for phrase, x, y in words:
        start = 0
        for word in phrase.split(" "):
            at = phrase.index(word, start)
            x0 = x + face.measure(phrase[:at])
            truth[word] = (left + x0 + face.measure(word) / 2, top + y + line_height / 2)
            start = at + len(word)
    print(f"  window at ({left}, {top}), asked for (200, 200)")
    img = win.grab((left, top, left + width, top + height))
    root.destroy()
    done = {}  # the reader's blocking wait refuses a single-threaded apartment, which Tk made this thread
    worker = threading.Thread(target=lambda: done.update(result=ocr_word_boxes(img)), daemon=True)
    worker.start()
    worker.join(60)
    factor, found = done["result"]
    print(f"{name}: picture {img.size}, reader scale {factor}, {len(found)} words read")
    worst = 0.0
    for text, (tx, ty) in truth.items():
        hit = next((w for w in found if w[1] == text), None)
        if hit is None:
            print(f"  {text!r}: not read")
            worst = float("inf")
            continue
        cx, cy = left + (hit[2] + hit[4]) / 2, top + (hit[3] + hit[5]) / 2
        dx, dy = cx - tx, cy - ty
        worst = max(worst, abs(dx))
        print(f"  {text!r}: off by x {dx:+.1f}, y {dy:+.1f} (line {hit[0]})")
    print(f"RESULT {name}: worst horizontal miss {worst:.1f} px, within {TOLERANCE}: {worst <= TOLERANCE}")
    return found


def main():
    win.set_dpi_aware()
    case("small area", (320, 70), 10, [("Never", 12, 8), ("Weekly", 120, 8), ("Hourly", 220, 38)])
    case("large area", (1100, 1000), 12, [("Somewhat", 40, 40), ("agree", 400, 300), ("Submit", 900, 900)])
    case("large area, 11 pt", (1100, 1000), 11, [("Somewhat", 40, 40), ("agree", 400, 300), ("Submit", 900, 900)])
    case("large area, fuller", (1100, 1000), 12,
         [("Somewhat agree with it", 40, 40), ("Never", 400, 300), ("Submit", 900, 900),
          ("Weekly report", 40, 900), ("Done", 900, 40), ("Planning notes here", 400, 600)])
    found = case("two columns", (1100, 1000), 11,
                 [("Recent chats", 20, 100), ("Planning notes", 20, 140),
                  ("k7qx 5: about twice a week,", 300, 100), ("mostly in summer k7qx", 300, 140)])
    lines = {}
    for number, text, *_ in found:
        lines.setdefault(number, []).append(text)
    merged = [words for words in lines.values() if {"chats", "k7qx"} <= set(words) or {"notes", "mostly"} <= set(words)]
    print("lines as read:", list(lines.values()))
    print(f"RESULT two columns at the same height read as one line: {bool(merged)}")


if __name__ == "__main__":
    main()
