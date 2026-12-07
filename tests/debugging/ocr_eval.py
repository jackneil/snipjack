"""How well Copy as text reads hard pages: a corpus of hard cases with known words, read by this
computer's own text reader, scored per case and per kind.

    python tests/debugging/ocr_eval.py make DIR    write the cases (Windows: headless Chrome renders the
                                                   pages; noise cases are drawn on top with Pillow)
    python tests/debugging/ocr_eval.py run DIR     read every case and print the scores

`run` reads each case with today's single pass (plat.ocr) and, when snipper.core has them, with
core.read_best and with every cleanup in core.ocr_views on its own (the best of those is the
oracle a perfect chooser would reach). Copy DIR to the Mac and `run` it there for Vision's numbers.
The PNGs are generated, never committed.
"""
import json
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

CHROME = Path("C:/Program Files/Google/Chrome/Application/chrome.exe")
LINES = [
    "Quarterly revenue rose 14 percent to 2.3 million dollars.",
    "Please confirm your appointment by Friday, March 12.",
    "The anesthesia team reviewed 48 cases before noon today.",
    "Click the blue button below to download the full report.",
    "Shipping is free on orders over fifty dollars this week.",
    "Our new model reads charts, tables and handwritten notes.",
    "Members save twenty percent on every annual subscription.",
    "Call the front desk at extension 4417 for parking passes.",
]

# kind, name, CSS for the text box, CSS for a layer drawn over the text (or None)
WATERMARK = ("background-image: url(\"data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='180' "
             "height='90'><text x='0' y='60' font-size='34' font-family='Arial' fill='rgba(0,0,0,0.28)' "
             "transform='rotate(-20 90 45)'>SAMPLE</text></svg>\")")
PHOTO = ("background: radial-gradient(circle at 20% 30%, #d94 0, transparent 40%), radial-gradient(circle at 70% 60%, "
         "#38b 0, transparent 45%), radial-gradient(circle at 45% 80%, #6a4 0, transparent 35%), "
         "radial-gradient(circle at 85% 20%, #c36 0, transparent 30%), #776")
CASES = [
    ("plain", "plain-16", "font-size:16px", None),
    ("plain", "plain-13", "font-size:13px", None),
    ("plain", "plain-serif", "font-size:15px; font-family: Georgia, serif", None),
    ("faint", "gray-on-gray-1", "font-size:16px; color:#777; background:#999", None),
    ("faint", "gray-on-gray-2", "font-size:16px; color:#9a9a9a; background:#b2b2b2", None),
    ("faint", "gray-on-gray-3", "font-size:16px; color:#bbb; background:#c9c9c9", None),
    ("faint", "light-on-white-1", "font-size:16px; color:#c4c4c4", None),
    ("faint", "light-on-white-2", "font-size:16px; color:#dedede", None),
    ("faint", "opacity-25", "font-size:16px; opacity:0.25", None),
    ("faint", "opacity-12", "font-size:16px; opacity:0.12", None),
    ("tiny", "tiny-11", "font-size:11px", None),
    ("tiny", "tiny-10", "font-size:10px", None),
    ("tiny", "tiny-9", "font-size:9px", None),
    ("tiny", "tiny-10-gray", "font-size:10px; color:#888", None),
    ("dark", "dark-mode", "font-size:16px; color:#ddd; background:#1e1e1e", None),
    ("dark", "dark-dim", "font-size:16px; color:#666; background:#222", None),
    ("dark", "dark-blue", "font-size:15px; color:#8ab4f8; background:#202124", None),
    ("colored", "red-on-green", "font-size:16px; color:#d05050; background:#4a9a4a", None),
    ("colored", "blue-on-purple", "font-size:16px; color:#4060c0; background:#8050a0", None),
    ("colored", "yellow-on-white", "font-size:16px; color:#e8d84a", None),
    ("colored", "orange-on-red", "font-size:16px; color:#f08a30; background:#c83a2a", None),
    ("layers", "red-veil", "font-size:16px", "background: rgba(255,0,0,0.45)"),
    ("layers", "navy-veil", "font-size:16px", "background: rgba(0,0,80,0.6)"),
    ("layers", "white-veil-75", "font-size:16px", "background: rgba(255,255,255,0.75)"),
    ("layers", "white-veil-88", "font-size:16px", "background: rgba(255,255,255,0.88)"),
    ("layers", "watermark", "font-size:16px", WATERMARK),
    ("layers", "blend-difference", "font-size:16px",
     "background: linear-gradient(90deg, #f0a, #0af); mix-blend-mode: difference"),
    ("pictures", "gradient-black", "font-size:16px; background: linear-gradient(90deg, #111, #eee)", None),
    ("pictures", "gradient-gray-text", "font-size:16px; color:#777; background: linear-gradient(90deg, #222, #ddd)", None),
    ("pictures", "stripes", "font-size:16px; background: repeating-linear-gradient(45deg, #fd5 0 8px, #5cf 8px 16px, "
     "#f6a 16px 24px)", None),
    ("pictures", "photo-white-text", "font-size:16px; color:#fff; " + PHOTO, None),
    ("pictures", "photo-black-text", "font-size:16px; color:#000; " + PHOTO, None),
    ("filters", "blur-0.5", "font-size:16px; filter: blur(0.5px)", None),
    ("filters", "blur-1", "font-size:16px; filter: blur(1px)", None),
    ("filters", "blur-1.5", "font-size:16px; filter: blur(1.5px)", None),
    ("filters", "blur-2", "font-size:16px; filter: blur(2px)", None),
    ("filters", "blur-3", "font-size:16px; filter: blur(3px)", None),
    ("filters", "blur-4", "font-size:16px; filter: blur(4px)", None),
    ("filters", "contrast-30", "font-size:16px; filter: contrast(0.3)", None),
    ("filters", "sepia-hue", "font-size:16px; color:#335; background:#cde; filter: sepia(1) hue-rotate(180deg)", None),
    ("filters", "brightness", "font-size:16px; color:#555; filter: brightness(1.9)", None),
    ("lines", "strike", "font-size:16px; text-decoration: line-through", None),
    ("lines", "underline", "font-size:16px; text-decoration: underline; color:#1a0dab", None),
    ("lines", "grid", "font-size:16px", "background: repeating-linear-gradient(0deg, transparent 0 23px, #000 23px 24px), "
     "repeating-linear-gradient(90deg, transparent 0 199px, #000 199px 200px)"),
    ("pictures", "big-gradient", "font-size:30px; background: linear-gradient(90deg, #111, #eee)", None),
    ("plain", "plain-28", "font-size:28px", None),
]
ACCENTS = ["Größe für Straße, café crème brûlée.", "Zoë and José will review the résumé.", "Ça coûte 12 € à Montréal."]
BULLETS = ["• Review the chart — then sign it", "• Send it to Zoë and José by 5:30", "– Totals: 4 × 3 = 12 & 7 + 8 = 15"]
CODE = ["for (i = 0; i < n; i++) { x = a - b; }", "if (a && b || !c) return x * 2;", "# total = sum(rows) / len(rows)"]
ROWS = ["Status: Pending", "Status: Pending", "Status: Approved", "Status: Pending", "Status: Pending"]
MONO = "font-family: Consolas, 'Courier New', monospace"
MIXED = [  # kind, name, CSS for the text box, its own lines: text a page doesn't hide, that must read as before
    ("mixed", "accents", "font-size:16px", ACCENTS),
    ("mixed", "bullets", "font-size:16px", BULLETS),
    ("mixed", "code", f"font-size:15px; {MONO}", CODE),
    ("mixed", "rows", "font-size:16px", ROWS),
    ("mixed-faint", "accents-faint", "font-size:16px; color:#9a9a9a; background:#b2b2b2", ACCENTS),
    ("mixed-faint", "bullets-faint", "font-size:16px; color:#dedede", BULLETS),
    ("mixed-faint", "code-faint", f"font-size:15px; {MONO}; color:#9a9a9a; background:#b2b2b2", CODE),
    ("mixed-faint", "rows-faint", "font-size:16px; color:#dedede", ROWS),
]
NOISE = [  # kind, name, the plain case drawn on, what's done to it
    ("noise", "speckle-5", "plain-16", "speckle", 0.05),
    ("noise", "speckle-15", "plain-16", "speckle", 0.15),
    ("noise", "dots", "plain-16", "dots", 3),
    ("lines", "scratches", "plain-16", "scratches", 10),
    ("noise", "grain", "plain-16", "grain", 60),
]


def shot_height(text_css, lines=3):
    """How tall a case's shot is: its lines at its font size, line height 1.5, and the padding.

    >>> shot_height("font-size:16px"), shot_height("color:#777; font-size: 30px"), shot_height("font-size:16px", 5)
    (104, 167, 152)
    """
    size = re.search(r"font-size:\s*(\d+)px", text_css)
    return 28 + round(lines * 1.5 * (int(size.group(1)) if size else 16)) + 4


def page(text_css, layer_css, lines):
    """One case as an HTML page: the lines in a box that fills the shot, and a layer over them when
    there is one. The styles sit in a <style> block, so a quote inside one (an SVG layer) can't end
    an attribute early."""
    from html import escape
    layer = "<div class='layer'></div>" if layer_css else ""
    lines = [escape(line) for line in lines]
    return ("<!doctype html><html><head><meta charset='utf-8'><style>"
            "body { margin: 0; background: #fff; }"
            ".box { position: absolute; inset: 0; padding: 14px 18px; font-family: Arial, sans-serif; "
            f"line-height: 1.5; color: #000; background: #fff; {text_css} }}"
            f".layer {{ position: absolute; inset: 0; {layer_css or ''} }}"
            f"</style></head><body><div class='box'>{'<br>'.join(lines)}{layer}</div></body></html>")


def make(out):
    out.mkdir(parents=True, exist_ok=True)
    if not CHROME.exists():
        sys.exit(f"no Chrome at {CHROME}: make the cases on Windows and copy the folder over")
    from PIL import Image
    truth = {}
    every = [(kind, name, text_css, layer_css, [LINES[(index + k) % len(LINES)] for k in range(3)])
             for index, (kind, name, text_css, layer_css) in enumerate(CASES)]
    every += [(kind, name, text_css, None, lines) for kind, name, text_css, lines in MIXED]
    with tempfile.TemporaryDirectory() as tmp:
        for kind, name, text_css, layer_css, lines in every:
            html = Path(tmp) / f"{name}.html"
            html.write_text(page(text_css, layer_css, lines), encoding="utf-8")
            png = out / f"{name}.png"
            subprocess.run([str(CHROME), "--headless=new", "--disable-gpu", "--hide-scrollbars",
                            "--force-device-scale-factor=1", f"--user-data-dir={Path(tmp) / 'profile'}",
                            f"--window-size=840,{shot_height(text_css, len(lines))}", f"--screenshot={png}",
                            html.as_uri()], check=True, capture_output=True, timeout=60)
            truth[name] = {"kind": kind, "text": "\n".join(lines)}
    rng = random.Random(7)
    for kind, name, base, how, amount in NOISE:
        img = Image.open(out / f"{base}.png").convert("RGB")
        noisy = spoil(img, how, amount, rng)
        noisy.save(out / f"{name}.png")
        truth[name] = {"kind": kind, "text": truth[base]["text"]}
    (out / "truth.json").write_text(json.dumps(truth, indent=1), encoding="utf-8")
    print(f"{len(truth)} cases in {out}")


def spoil(img, how, amount, rng):
    """Noise drawn over a clean case: speckle (a share of pixels black or white), a dot grid,
    scratches (random lines) or grain (gaussian noise of that strength)."""
    from PIL import Image, ImageDraw
    img = img.copy()
    pixels = img.load()
    width, height = img.size
    draw = ImageDraw.Draw(img)
    if how == "speckle":
        for _ in range(int(width * height * amount)):
            pixels[rng.randrange(width), rng.randrange(height)] = (0, 0, 0) if rng.random() < 0.5 else (255, 255, 255)
    elif how == "dots":
        for y in range(0, height, amount):
            for x in range(0, width, amount):
                pixels[x, y] = (110, 110, 110)
    elif how == "scratches":
        for _ in range(amount):
            draw.line([(rng.randrange(width), rng.randrange(height)), (rng.randrange(width), rng.randrange(height))],
                      fill=(30, 30, 30), width=rng.choice((1, 2)))
    elif how == "grain":
        noise = Image.effect_noise((width, height), amount).convert("RGB")
        img = Image.blend(img, noise, 0.35)
    return img


def words(text):
    """The words in a text, for scoring: lower case, punctuation off the ends.

    >>> words("Quarterly revenue rose 14 percent, to 2.3 million.")
    ['quarterly', 'revenue', 'rose', '14', 'percent', 'to', '2.3', 'million']
    """
    found = (re.sub(r"^\W+|\W+$", "", token.lower()) for token in text.split())
    return [word for word in found if word]


def score(truth, read):
    """(recall, wrong): the share of the true words read, and how many words read aren't in the truth.

    >>> score("the blue button", "the blue buttom ll")
    (0.667, 2)
    """
    want, got = Counter(words(truth)), Counter(words(read))
    hit = sum((want & got).values())
    return round(hit / max(1, sum(want.values())), 3), sum((got - want).values())


def run(folder):
    from PIL import Image
    from snipper import core, plat
    truth = json.loads((folder / "truth.json").read_text(encoding="utf-8"))
    views = getattr(core, "ocr_views", None)
    best = getattr(core, "read_best", None)
    rows, kinds = [], defaultdict(list)
    for name, case in truth.items():
        img = Image.open(folder / f"{name}.png").convert("RGB")
        start = time.perf_counter()
        today = plat.ocr(img)
        row = {"name": name, "kind": case["kind"], "today": score(case["text"], today),
               "today_ms": round((time.perf_counter() - start) * 1000)}
        if views:
            each = {}
            for view, picture in views(img):
                each[view] = score(case["text"], plat.ocr(picture))
            oracle = max(each, key=lambda v: (each[v][0], -each[v][1]))
            row["oracle"], row["oracle_view"], row["views"] = each[oracle], oracle, each
        if best:
            start = time.perf_counter()
            text, chosen = best(img, plat.ocr, with_view=True)
            row["new"], row["new_view"] = score(case["text"], text), chosen
            row["new_ms"] = round((time.perf_counter() - start) * 1000)
        rows.append(row)
        kinds[case["kind"]].append(row)
        print(json.dumps(row), flush=True)
    print("\nkind        cases  today        new          oracle       today ms  new ms")
    for kind, group in kinds.items():
        def mean(key, part):
            got = [r[key][part] for r in group if key in r]
            return f"{sum(got) / len(got):.2f}" if got else "  - "

        def wrong(key):
            got = [r[key][1] for r in group if key in r]
            return f"{sum(got):3d}" if got else "  -"
        ms_today = sum(r["today_ms"] for r in group) // len(group)
        ms_new = sum(r.get("new_ms", 0) for r in group) // len(group)
        print(f"{kind:10s}  {len(group):5d}  {mean('today', 0)} w{wrong('today')}  {mean('new', 0)} w{wrong('new')}  "
              f"{mean('oracle', 0)} w{wrong('oracle')}  {ms_today:8d}  {ms_new:6d}")


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("make", "run"):
        sys.exit(__doc__)
    target = Path(sys.argv[2])
    if sys.argv[1] == "make":
        if target.exists():
            if not (target / "truth.json").exists():
                sys.exit(f"{target} exists and isn't a case folder: pick a new folder")
            shutil.rmtree(target)
        make(target)
    else:
        run(target)
