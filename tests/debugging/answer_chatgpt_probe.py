"""Answer it end to end against the real ChatGPT: the app's own run, in instance 'probe' with its
data in a temp folder, on tests/debugging/survey.html in a throwaway Chrome profile (left), with a
new ChatGPT window in the person's own Chrome profile (right) as the chat. This SENDS to the
signed-in ChatGPT account: four messages, each a picture of a test question. Real clicks and keys
go into Chrome: hands off the mouse and keyboard while it runs (a few minutes). The ChatGPT window
stays open afterwards. Prints, for each question, the run's status and what the page then shows,
and whether those agree. Run with the app's dev venv: python tests/debugging/answer_chatgpt_probe.py"""
import ctypes
import re
import subprocess
import sys
import tempfile
import time
import tkinter as tk
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from snipper import core, plat  # noqa: E402
from snipper.app import App  # noqa: E402
from snipper.selftest import SURVEY_QUESTIONS  # noqa: E402

CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"


def picked_labels(status):
    """The labels a run's status says it picked.

    >>> picked_labels("Picked 3, Every day."), picked_labels("Picked 1 and 4: Slack, ChatGPT.")
    (['Every day'], ['Slack', 'ChatGPT'])
    >>> picked_labels("Typed the answer into 1. Check it and submit it yourself.")
    []
    """
    one = re.match(r"Picked \d+, (.+?)\.(?: |$)", status)
    if one:
        return [one.group(1)]
    several = re.match(r"Picked [\d, and]+: (.+?)\.(?: |$)", status)
    return [label.strip() for label in several.group(1).split(", ")] if several else []


def message_box(live):
    """The middle of ChatGPT's message box: the lowest box to type in its page shows (it sits in the
    middle of a new chat and at the bottom once the chat has messages), else just above the bottom."""
    controls, _ = plat.page_controls(live, hold=True)
    boxes = [c for c in controls if c["kind"] == "text"]
    if boxes:
        box = max(boxes, key=lambda c: c["rect"][3])
        return ((box["rect"][0] + box["rect"][2]) // 2, (box["rect"][1] + box["rect"][3]) // 2), "from the page"
    return ((live["rect"][0] + live["rect"][2]) // 2, live["rect"][3] - 50), "guessed"


def wait_for(find, seconds=20):
    end = time.time() + seconds
    while time.time() < end:
        found = find()
        if found:
            return found
        time.sleep(0.5)
    return None


def main(only=None):
    """only: a question's name (radio, boxes, typed, unlabeled) to ask that one alone."""
    import logging
    shown = logging.StreamHandler(sys.stdout)
    shown.setFormatter(logging.Formatter("    log: %(message)s"))
    shown.addFilter(lambda record: record.getMessage().startswith("answer:"))  # the run's own lines: no page words
    logging.getLogger("snipper").addHandler(shown)
    logging.getLogger("snipper").setLevel(logging.INFO)
    plat.set_dpi_aware()
    names = core.instance_names("probe")
    assert plat.claim_instance(names["mutex"]), "another probe is running"
    root = tk.Tk()
    root.withdraw()
    root.tk.call("tk", "scaling", plat.system_dpi() / 72)
    app = App(root, Path(tempfile.mkdtemp(prefix="snipprobe-")), names, testing=True)
    asked = []
    app.confirm = lambda question: asked.append(question) or True  # a renamed conversation's title isn't "ChatGPT"
    survey = subprocess.Popen([CHROME, f"--user-data-dir={tempfile.mkdtemp(prefix='snipchrome-')}", "--no-first-run",
                               "--no-default-browser-check", "--new-window", "--window-position=40,40",
                               "--window-size=900,1000", (REPO / "tests" / "debugging" / "survey.html").as_uri()])
    before = {w["id"] for w in plat.windows_front_to_back()}
    subprocess.Popen([CHROME, "--new-window", "https://chatgpt.com/"])  # the person's own profile: signed in

    def pump(seconds, until=lambda: False):
        end = time.time() + seconds
        while time.time() < end and not until():
            root.update()
            time.sleep(0.02)
    try:
        window = wait_for(lambda: next((w for w in plat.windows_front_to_back()
                                        if w["title"].startswith("SnipJack survey test")), None))
        chat = wait_for(lambda: next((w for w in plat.windows_front_to_back() if w["id"] not in before
                                      and w["exe"].lower() == "chrome.exe" and "ChatGPT" in w["title"]), None), 40)
        if window is None or chat is None:
            print("the survey or the ChatGPT window didn't show")
            return
        width = plat.primary_size()[0]
        ctypes.windll.user32.MoveWindow(chat["id"], 960, 40, max(700, width - 980), 1000, True)
        pump(3)  # the page settles
        plat.activate(window)
        pump(0.5)
        page, _ = plat.page_controls(window, hold=True)
        print(f"page: {len(page)} controls; screen {width} wide")
        right = 0
        for name, labels in (("radio", SURVEY_QUESTIONS["radio"]), ("boxes", SURVEY_QUESTIONS["boxes"]),
                             ("typed", SURVEY_QUESTIONS["typed"]), ("unlabeled", SURVEY_QUESTIONS["unlabeled"])):
            if only and name != only:
                continue
            rects = [c["rect"] for c in page if c["kind"] in ("one", "many", "text")
                     and (c["label"] in labels or (not labels and c["label"] == ""))]
            above = 100 if name == "typed" else 45  # the typed question's own line sits above its label
            area = (window["rect"][0] + 12, min(r[1] for r in rects) - above, window["rect"][2] - 40,
                    max(r[3] for r in rects) + 12)
            live = plat.window_info(chat["id"])
            app.save(answer={"submit": False}, source={"kind": "area"}, box=list(area))
            spot, how = message_box(live)
            print(f"{name}: the message box's place {how}")
            app.remember_spot(spot, live)
            plat.activate(window)
            pump(0.5)
            started = time.time()
            app.run("answer")
            pump(app.answer_wait_s + 20, until=lambda: app.answering is None)
            if app.answering is not None:
                app.answering.stop()
                pump(1)
            status = app.status.get()
            plat.activate(window)
            pump(0.5)
            now, _ = plat.page_controls(window, hold=True)
            mine = [c for c in now if c["kind"] in ("one", "many", "text")
                    and (c["label"] in labels or (not labels and c["label"] == ""))]
            chosen = [c["label"] or "(no name)" for c in mine if c["state"] is True]
            typed = [c["state"] for c in mine if c["kind"] == "text"]
            said = picked_labels(status)
            if name == "typed":
                ok = status.startswith("Typed the answer") and bool(typed and typed[0])
            elif name == "unlabeled":
                ok = status.startswith("Picked") and len(chosen) == 1
            else:
                ok = status.startswith("Picked") and sorted(said) == sorted(chosen)
            right += ok
            print(f"{name} ({time.time() - started:.0f} s): {status}")
            print(f"  page shows chosen {chosen}{f', typed {typed[0]!r}' if typed else ''}: {'OK' if ok else 'WRONG'}")
        print(f"{right} agree; the ask-first question came up {len(asked)} times")
    finally:
        plat.release_pages()
        survey.terminate()
        root.destroy()


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None)
