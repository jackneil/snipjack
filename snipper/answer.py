"""The answer loop's logic: number the controls in a question, write the message to the chat,
read its pick back out of the chat window, and check the pick against what was numbered. No screen,
no clicks: the app gathers the controls and acts.

A control is a dict: kind ("one" radio, "many" checkbox, "text" box to type in), label, rect (left,
top, right, bottom in the units plat.click and the saved copy box use: pixels on Windows, points on
a Mac), group (radios that exclude each other share one) and state.
"""
import difflib
import random
import re

ALPHABET = "acdefhkmnprtwxy34679"  # no 0/o, 1/l/i, 2/z, 5/s, 8/b, g/9 pairs: letters OCR mixes up
MAX_MARKS = 30
COLUMN = 40  # picture pixels: how far a wrapped line of a typed answer may start from its first line
CLEAR_LEAD = 0.15  # how much better the best label must fit the chat's words than the next one


def make_code(rng=random):
    """A fresh 4-character code for one question.

    >>> code = make_code(random.Random(7))
    >>> len(code), set(code) <= set(ALPHABET)
    (4, True)
    """
    return "".join(rng.choice(ALPHABET) for _ in range(4))


def spelled(code):
    """The code as the message gives it, dashes between, so the message never holds it whole.

    >>> spelled("k7qx")
    'k-7-q-x'
    """
    return "-".join(code)


def message(code):
    """What goes to the chat with the numbered picture.

    >>> text = message("k7qx")
    >>> "k7qx" in text, "k-7-q-x" in text, parse_reply([(0, 0, line) for line in text.split(". ")], "k7qx")
    (False, True, None)
    """
    return ("Answer the question in this picture. Each choice, and each box to type in, has a blue number. "
            f"Think it through, then end your reply with one line: the code {spelled(code)} without its "
            "dashes, a space, the number of your choice, a space, a | and the words of that choice as "
            "written (the first eight if it's long). Only where the question says to pick more than one, "
            "give the numbers with commas between them, and their words the same way. For a box to type "
            "in, write the code, its number, a colon, the text to type, and then the code again to show "
            "where the text ends. Keep typed text under 30 words.")


def number_marks(controls):
    """The controls in reading order (rows of 10, then left to right), numbered from 1.

    >>> marks = number_marks([{"kind": "one", "label": "No", "rect": (10, 60, 20, 70)},
    ...                       {"kind": "one", "label": "Yes", "rect": (10, 30, 20, 40)}])
    >>> [(m["number"], m["label"]) for m in marks]
    [(1, 'Yes'), (2, 'No')]
    """
    ordered = sorted(controls, key=lambda c: (round(c["rect"][1] / 10), c["rect"][0]))
    return [dict(control, number=n) for n, control in enumerate(ordered, start=1)]


def stop_reason(marks, area, captcha=False):
    """Why this question can't be answered as it stands, or None.

    >>> radio = lambda label, top, group="q": {"kind": "one", "label": label, "rect": (10, top, 20, top + 10),
    ...                                         "group": group}
    >>> area = (0, 0, 400, 300)
    >>> stop_reason(number_marks([radio("Yes", 30), radio("No", 60)]), area) is None
    True
    >>> stop_reason([], area)
    'No choices or boxes to type in were found in what it copies.'
    >>> stop_reason(number_marks([radio("Yes", 30)]), area, captcha=True)
    "There's a CAPTCHA in what it copies. SnipJack doesn't answer those."
    >>> stop_reason(number_marks([radio("Yes", 295)]), area)
    'A choice is cut off at the edge of what it copies. Scroll it into view or pick a bigger area.'
    >>> stop_reason(number_marks([radio("Yes", 30), radio("Red", 60, "q2")]), area)
    'That holds more than one question. Pick an area around one.'
    >>> stop_reason(number_marks([radio(str(n), 5 + n * 9) for n in range(31)]), (0, 0, 400, 400))
    'Found 31 choices and boxes, more than 30. Pick an area around one question.'
    """
    if captcha:
        return "There's a CAPTCHA in what it copies. SnipJack doesn't answer those."
    if not marks:
        return "No choices or boxes to type in were found in what it copies."
    if len(marks) > MAX_MARKS:
        return f"Found {len(marks)} choices and boxes, more than {MAX_MARKS}. Pick an area around one question."
    left, top, right, bottom = area
    if any(r[0] < left or r[1] < top or r[2] > right or r[3] > bottom for r in (m["rect"] for m in marks)):
        return "A choice is cut off at the edge of what it copies. Scroll it into view or pick a bigger area."
    if len({m.get("group") for m in marks if m["kind"] == "one"}) > 1:
        return "That holds more than one question. Pick an area around one."
    return None


SUBMIT_NAMES = ("submit", "next", "continue", "done", "finish")


def in_area(controls, area):
    """The choices and boxes to type in (not buttons) of a page that lie at least half inside area,
    in reading order and numbered: the marks for one question.

    >>> page = [{"kind": "one", "label": "Yes", "rect": (10, 10, 20, 20)},
    ...         {"kind": "one", "label": "Half out", "rect": (10, 95, 20, 105)},
    ...         {"kind": "one", "label": "Mostly out", "rect": (10, 97, 20, 107)},
    ...         {"kind": "button", "label": "Submit", "rect": (10, 40, 60, 60)},
    ...         {"kind": "many", "label": "Elsewhere", "rect": (500, 10, 510, 20)}]
    >>> [(m["number"], m["label"]) for m in in_area(page, (0, 0, 200, 100))]
    [(1, 'Yes'), (2, 'Half out')]
    """
    def inside(rect):
        left, top, right, bottom = rect
        width, height = max(1, right - left), max(1, bottom - top)
        shared_w = max(0, min(right, area[2]) - max(left, area[0]))
        shared_h = max(0, min(bottom, area[3]) - max(top, area[1]))
        return shared_w * shared_h * 2 >= width * height
    return number_marks([c for c in controls if c["kind"] in ("one", "many", "text") and inside(c["rect"])])


def submit_button(controls):
    """The page's one Submit button: a button whose whole name, apart from case and arrows, is
    Submit, Next, Continue, Done or Finish. None when there are none or more than one, so "Continue
    with Google" or a Back and Next pair never get clicked by guess.

    >>> button = lambda name: {"kind": "button", "label": name, "rect": (0, 0, 9, 9)}
    >>> submit_button([button("Back"), button("Next →")])["label"]
    'Next →'
    >>> submit_button([button("Continue with Google")]), submit_button([button("Next"), button("Submit")])
    (None, None)
    >>> submit_button([{"kind": "one", "label": "Submit", "rect": (0, 0, 9, 9)}]) is None
    True
    """
    found = [c for c in controls if c["kind"] == "button" and _norm(c["label"]) in SUBMIT_NAMES]
    return found[0] if len(found) == 1 else None


def parse_reply(lines, code, boxes=()):
    """The chat's answer, read from the lines OCR found in its window, or None while there's no
    whole one. lines: (top, left, text), built from word boxes so a line never spans two columns;
    boxes: the numbers of the boxes to type in. The last answer line wins. After a box's number, a
    colon starts a typed answer, which runs to the code written again, over as many lines as it
    wraps to, taking only lines that start in its own column. After any other number a colon is
    read as the bar (chats write it either way), and OCR often reads | as l, I, ! or /, so those
    count too.

    >>> parse_reply([(10, 5, "Thinking it over."), (30, 5, "k7qx 3 | Strongly agree")], "k7qx")
    {'numbers': [3], 'words': 'Strongly agree', 'text': None}
    >>> parse_reply([(10, 5, "K7QX 1, 4 l Red, Blue")], "k7qx")
    {'numbers': [1, 4], 'words': 'Red, Blue', 'text': None}
    >>> parse_reply([(10, 5, "k7qx 3: Strongly agree")], "k7qx", boxes=(5,))
    {'numbers': [3], 'words': 'Strongly agree', 'text': None}
    >>> parse_reply([(10, 5, "k7qx 2 | Old"), (30, 5, "k7qx 3 | New")], "k7qx")["numbers"]
    [3]
    >>> parse_reply([(10, 5, "the code k-7-q-x without its dashes")], "k7qx") is None
    True
    >>> parse_reply([(10, 5, "ak7qx 3 | glued")], "k7qx") is None
    True
    >>> parse_reply([(10, 5, "k7qx 5: about twice a week k7qx")], "k7qx", boxes=(5,))
    {'numbers': [5], 'words': '', 'text': 'about twice a week'}
    >>> wrapped = [(10, 200, "k7qx 5: about twice a week, more"), (31, 12, "Recent chats"),
    ...            (32, 201, "in summer k7qx")]
    >>> parse_reply(wrapped, "k7qx", boxes=(5,))
    {'numbers': [5], 'words': '', 'text': 'about twice a week, more in summer'}
    >>> parse_reply(wrapped[:2], "k7qx", boxes=(5,)) is None  # still coming in
    True
    """
    lines = sorted(lines)
    start = re.compile(rf"(?<![a-z0-9]){re.escape(code)}\s+(\d+(?:\s*,\s*\d+)*)\s*(?:(:)|[|!/]|[lI](?=\s))?\s*(.*?)\s*$",
                       re.IGNORECASE)
    end = re.compile(rf"(?<![a-z0-9]){re.escape(code)}(?![a-z0-9])", re.IGNORECASE)
    found = None
    for index, (_top, left, text) in enumerate(lines):
        match = start.search(text)
        if not match:
            continue
        numbers = [int(n) for n in re.findall(r"\d+", match.group(1))]
        if not (match.group(2) and len(numbers) == 1 and numbers[0] in boxes):
            found = {"numbers": numbers, "words": match.group(3), "text": None}
            continue
        found, pieces = None, []
        column = [match.group(3)] + [more for _t, other, more in lines[index + 1:] if abs(other - left) <= COLUMN]
        for piece in column:
            closing = end.search(piece)
            if closing:
                pieces.append(piece[:closing.start()])
                found = {"numbers": numbers, "words": "", "text": " ".join(p.strip() for p in pieces if p.strip())}
                break
            pieces.append(piece)
    return found


def _norm(text):
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


def _fit(words, label):
    """How well the chat's words fit a label: their likeness to its start plus to all of it, 0 to 2."""
    said, name = _norm(words), _norm(label)
    if not said or not name:
        return 0.0
    return (difflib.SequenceMatcher(None, said, name[:len(said)]).ratio()
            + difflib.SequenceMatcher(None, said, name).ratio())


def best_match(words, marks):
    """The one mark whose label the chat's words name, clearly better than any other, or None: when
    no label's start fits (0.8) or the best leads the next by less than CLEAR_LEAD.

    >>> labels = ("Somewhat agree", "Somewhat disagree", "Very satisfied", "Very dissatisfied", "Yes",
    ...           "Yes, sometimes")
    >>> likert = number_marks([{"kind": "one", "label": l, "rect": (0, 20 * i, 9, 20 * i + 9)}
    ...                        for i, l in enumerate(labels)])
    >>> [best_match(l, likert)["label"] for l in labels] == list(labels)
    True
    >>> best_match("somewhat disagre", likert)["label"], best_match("Very satisfed", likert)["label"]
    ('Somewhat disagree', 'Very satisfied')
    >>> best_match("Somewhat", likert), best_match("Maybe", likert), best_match("very disatisfied", likert)
    (None, None, None)
    """
    scored = sorted(((_fit(words, m["label"]), m["number"]) for m in marks), reverse=True)
    said = _norm(words)
    if not scored or not said:
        return None
    top, number = scored[0]
    best = next(m for m in marks if m["number"] == number)
    start_fit = difflib.SequenceMatcher(None, said, _norm(best["label"])[:len(said)]).ratio()
    if start_fit < 0.8 or (len(scored) > 1 and top - scored[1][0] < CLEAR_LEAD):
        return None
    return best


def _numbers(numbers):
    return " and ".join(str(n) for n in numbers)


def _groupings(parts, count):
    """Every way to join consecutive comma pieces back into count choices, since a label can hold
    a comma of its own.

    >>> list(_groupings(["Yes", " sometimes", " No"], 2))
    [['Yes', 'sometimes, No'], ['Yes, sometimes', 'No']]
    >>> list(_groupings(["Red"], 2))
    []
    """
    if count == 1:
        yield [",".join(parts).strip()]
        return
    for cut in range(1, len(parts) - count + 2):
        for rest in _groupings(parts[cut:], count - 1):
            yield [",".join(parts[:cut]).strip(), *rest]


def check(answer, marks):
    """Why the chat's pick can't be done as it says, or None when it can.

    >>> marks = number_marks([{"kind": "one", "label": "Strongly agree", "rect": (0, 0, 9, 9)},
    ...                       {"kind": "one", "label": "Disagree", "rect": (0, 20, 9, 29)},
    ...                       {"kind": "text", "label": "Other", "rect": (0, 40, 99, 49)}])
    >>> check({"numbers": [1], "words": "Strongly agree", "text": None}, marks) is None
    True
    >>> check({"numbers": [7], "words": "x", "text": None}, marks)
    'The chat picked 7, but there are only 3 numbers.'
    >>> check({"numbers": [1, 2], "words": "Strongly agree, Disagree", "text": None}, marks)
    'The chat picked 1 and 2, but only one of those can be chosen.'
    >>> check({"numbers": [2], "words": "Strongly agree", "text": None}, marks)
    "The chat picked 2 ('Strongly agree'), but 2 is 'Disagree'. Nothing was clicked."
    >>> check({"numbers": [1], "words": "Strongly", "text": None}, marks) is None
    True
    >>> check({"numbers": [1], "words": "Agree", "text": None}, marks)
    "The chat picked 1, but its words ('Agree') don't clearly name one choice. Nothing was clicked."
    >>> check({"numbers": [1], "words": "", "text": None}, marks)
    "The chat didn't say the words of 1, so its number can't be checked. Nothing was clicked."
    >>> check({"numbers": [3], "words": "", "text": "blue"}, marks) is None
    True
    >>> check({"numbers": [1], "words": "", "text": "blue"}, marks)
    'The chat gave text to type for 1, which is not a box to type in.'
    >>> check({"numbers": [3], "words": "Other", "text": None}, marks)
    'The chat picked 3, a box to type in, but gave no text for it.'
    >>> boxes = number_marks([{"kind": "many", "label": c, "rect": (0, 20 * i, 9, 20 * i + 9)}
    ...                       for i, c in enumerate(("Red", "Green", "Blue"))])
    >>> check({"numbers": [1, 3], "words": "Red, Blue", "text": None}, boxes) is None
    True
    >>> check({"numbers": [1, 3], "words": "Red", "text": None}, boxes)
    'The chat picked 1 and 3 but named 1 choice. Nothing was clicked.'
    >>> often = number_marks([{"kind": "many", "label": c, "rect": (0, 20 * i, 9, 20 * i + 9)}
    ...                       for i, c in enumerate(("Yes, sometimes", "No", "Never"))])
    >>> check({"numbers": [1, 2], "words": "Yes, sometimes, No", "text": None}, often) is None
    True
    >>> check({"numbers": [1, 3], "words": "Yes, sometimes, No", "text": None}, often)
    "The chat picked 3 ('No'), but 3 is 'Never'. Nothing was clicked."
    >>> check({"numbers": [1], "words": "Yes, sometimes", "text": None}, often) is None
    True
    """
    by_number = {m["number"]: m for m in marks}
    missing = [n for n in answer["numbers"] if n not in by_number]
    if missing:
        return f"The chat picked {_numbers(missing)}, but there are only {len(marks)} numbers."
    picked = [by_number[n] for n in answer["numbers"]]
    if answer["text"] is not None:
        if len(picked) != 1 or picked[0]["kind"] != "text":
            return f"The chat gave text to type for {_numbers(answer['numbers'])}, which is not a box to type in."
        return None
    if any(m["kind"] == "text" for m in picked):
        return f"The chat picked {_numbers(answer['numbers'])}, a box to type in, but gave no text for it."
    if len(picked) > 1 and any(m["kind"] != "many" for m in picked):
        return f"The chat picked {_numbers(answer['numbers'])}, but only one of those can be chosen."
    if not answer["words"].strip():
        return (f"The chat didn't say the words of {_numbers(answer['numbers'])}, so its number can't be "
                "checked. Nothing was clicked.")
    pieces = [p for p in answer["words"].split(",") if p.strip()]
    groupings = list(_groupings(pieces, len(picked)))
    if not groupings:
        return (f"The chat picked {_numbers(answer['numbers'])} but named {len(pieces)} "
                f"choice{'' if len(pieces) == 1 else 's'}. Nothing was clicked.")
    fits = [g for g in groupings
            if all((best_match(words, marks) or {}).get("number") == mark["number"] for mark, words in zip(picked, g))]
    if fits:
        return None
    for mark, words in zip(picked, groupings[-1]):  # one piece per choice when the counts agree
        named = best_match(words, marks)
        if named is None:
            return (f"The chat picked {mark['number']}, but its words ('{words.strip()}') don't clearly name "
                    "one choice. Nothing was clicked.")
        if named["number"] != mark["number"]:
            return (f"The chat picked {mark['number']} ('{words.strip()}'), but {mark['number']} is "
                    f"'{mark['label']}'. Nothing was clicked.")
    return f"The chat's words don't match the choices {_numbers(answer['numbers'])}. Nothing was clicked."


def draw_marks(img, marks, origin, scale=1.0):
    """The picture with a blue numbered badge just left of each control, or over its left edge when
    there's no room. origin: the top-left of the picture in rect units; scale: picture pixels per
    rect unit (1 on Windows, the display's backing scale on a Mac: 2 on Retina).

    >>> from PIL import Image
    >>> img = Image.new("RGB", (200, 100), "white")
    >>> out = draw_marks(img, number_marks([{"kind": "one", "label": "Yes", "rect": (150, 140, 160, 150)}]),
    ...                  origin=(100, 100))
    >>> out.size, img.getpixel((40, 45)), out.getpixel((40, 45)) != (255, 255, 255)
    ((200, 100), (255, 255, 255), True)
    """
    from PIL import ImageDraw, ImageFont
    out = img.convert("RGB").copy()
    draw = ImageDraw.Draw(out)
    side = max(14, round(16 * scale))
    font = ImageFont.load_default(size=round(side * 0.75))
    for mark in marks:
        left, top, right, bottom = (round((v - o) * scale) for v, o in zip(mark["rect"], origin * 2))
        x = max(0, left - side - round(2 * scale))
        y = max(0, min(out.height - side, (top + bottom - side) // 2))
        draw.rounded_rectangle((x, y, x + side, y + side), radius=side // 4, fill=(21, 76, 145))  # BLUE_DEEP
        draw.text((x + side / 2, y + side / 2), str(mark["number"]), fill="white", font=font, anchor="mm")
    return out
