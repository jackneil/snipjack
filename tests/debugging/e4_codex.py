"""E4 for the answer loop (docs/plans/2026-12-09-answer-loop.html): does a real GPT model follow the
reply format, and does the reply survive being read off a chat-styled window by OCR?

1. Opens tests/debugging/survey.html in a throwaway Chrome profile, reads its controls through UI
   Automation (as E1), and crops each of the 5 questions with the plan's draw_marks numbers on it.
2. Sends each question, with the plan's message() and a fresh code, through `codex exec` (the Codex
   CLI, on the subscription), read-only and ephemeral, in an empty folder: --rounds per question.
3. Scores every reply twice with the plan's parse_reply and check: on its raw text, and on a Windows
   OCR read of the reply drawn in a chat-styled page (light and dark taking turns), screenshotted by
   headless Chrome.

The answer-loop code comes out of the plan itself, so this tests what the plan says. Run from the
throwaway venv (comtypes, pillow, the app's winrt pins); no mouse or keys. Writes
<out>/e4-results.json and the pictures, and prints a summary.
    python e4_codex.py --out <folder> [--rounds 4] [--model NAME]
"""
import argparse
import html
import importlib.util
import json
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from PIL import ImageGrab

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
PLAN = REPO / "docs" / "plans" / "2026-12-09-answer-loop.html"
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
sys.path.insert(0, str(HERE))
import ocr_boxes_probe  # noqa: E402  (the reader, with word boxes)
import uia_probe  # noqa: E402  (the tree reading of E1)

KIND = {"RadioButton": "one", "CheckBox": "many", "Edit": "text"}
BARE = ["Somewhat agree", "Somewhat disagree"]  # the unlabeled radios' text (the app would OCR it)
QUESTIONS = [  # (name, the controls it holds, by the label's start or, for the bare ones, their order)
    ("pick one", ["Never", "About once a week", "Every day", "Yes, sometimes"]),
    ("pick several", ["Slack", "Teams", "Word", "ChatGPT"]),
    ("typed", ["Your answer"]),
    ("unlabeled", ["", ""]),
    ("drawn radios", ["Very satisfied", "Very dissatisfied"]),
]


def plan_answer_module():
    """answer.py as the plan holds it, loaded as a module."""
    text = PLAN.read_text(encoding="utf-8")
    code = next(html.unescape(b) for b in re.findall(r"<pre><code>(.*?)</code></pre>", text, re.S)
                if html.unescape(b).lstrip().startswith('"""The answer loop'))
    path = Path(tempfile.mkdtemp(prefix="e4-")) / "answer_plan.py"
    path.write_text(code, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("answer_plan", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def question_pictures(answer, out):
    """[(name, picture path, marks)] for the 5 questions, from a live Chrome window."""
    profile = tempfile.mkdtemp(prefix="e4-chrome-")
    browser = subprocess.Popen([CHROME, f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check",
                                "--new-window", "--window-position=80,40", "--window-size=900,1100",
                                (HERE / "survey.html").as_uri()])
    try:
        hwnd = uia_probe.find_hwnd(uia_probe.TITLE)
        rows = []
        for _ in range(10):
            time.sleep(1)
            _total, rows, _s = uia_probe.read(hwnd)
            rows = uia_probe.page_rows(rows)
            if len(rows) >= 14:
                break
        uia_probe.user32.SetForegroundWindow(hwnd)
        time.sleep(0.8)
        win_left, _top, win_right, _bottom = uia_probe.window_rect(hwnd)
        made, bare = [], iter(BARE)
        for name, labels in QUESTIONS:
            controls = []
            for label in labels:
                if label:
                    row = next(r for r in rows if r["type"] in KIND and r["name"].startswith(label))
                else:
                    row = [r for r in rows if r["type"] == "RadioButton" and not r["name"]][len(controls)]
                controls.append({"kind": KIND[row["type"]], "label": row["name"] or next(bare),
                                 "rect": row["rect"], "group": name})
            marks = answer.number_marks(controls)
            top = min(m["rect"][1] for m in marks) - (75 if name == "typed" else 45)
            bottom = max(m["rect"][3] for m in marks) + 14
            area = (win_left + 20, top, win_right - 30, bottom)
            picture = ImageGrab.grab(bbox=area, all_screens=True)
            picture = answer.draw_marks(picture, marks, origin=area[:2])
            path = out / f"question-{len(made) + 1}.png"
            picture.save(path)
            made.append((name, path, marks))
        return made
    finally:
        browser.terminate()


def ask_codex(picture, message, model, folder):
    """The model's final reply text, through codex exec."""
    reply = folder / "reply.txt"
    command = ["codex", "exec", "--ephemeral", "--skip-git-repo-check", "-s", "read-only", "--color", "never",
               "-C", str(folder), "-i", str(picture), "-o", str(reply)]
    if model:
        command += ["-m", model]
    started = time.time()
    done = subprocess.run(command + ["-"], input=message, capture_output=True, text=True, encoding="utf-8",
                          timeout=600)
    text = reply.read_text(encoding="utf-8") if reply.exists() else ""
    return text, time.time() - started, done.returncode, done.stderr[-400:]


def chat_page(reply, dark, message=""):
    """The reply as a chat window shows it: markdown's bold, code and lists, in a reply column with a
    sidebar beside it, and the message that asked for it in a bubble above, as a chat keeps it."""
    def inline(line):
        line = html.escape(line)
        line = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", line)
        return re.sub(r"`([^`]+)`", r"<code>\1</code>", line)
    body, in_code = [], False
    for line in reply.splitlines():
        if line.strip().startswith("```"):
            body.append("</pre>" if in_code else "<pre>")
            in_code = not in_code
        elif in_code:
            body.append(html.escape(line))
        elif line.strip():
            body.append(f"<p>{inline(line)}</p>")
    fg, bg, side = ("#ececec", "#212121", "#171717") if dark else ("#0d0d0d", "#ffffff", "#f9f9f9")
    bubble = ("" if not message else
              f"<div style='margin:0 0 24px 120px;padding:10px 16px;border-radius:18px;background:{side}'>"
              f"<div style='width:120px;height:60px;background:#8899aa;margin-bottom:8px'></div>"
              f"{html.escape(message)}</div>")
    return (f"<html><body style='margin:0;display:flex;font:16px/1.6 \"Segoe UI\",sans-serif;background:{bg};"
            f"color:{fg}'><div style='width:240px;background:{side};padding:16px;font-size:14px'>"
            "<p>New chat</p><p>Recent chats</p><p>Planning notes</p><p>Survey help</p></div>"
            "<div style='flex:1;padding:24px 48px;max-width:700px'>" + bubble + "\n".join(body)
            + "</div></body></html>")


def read_chat(reply, dark, folder, name, message=""):
    """(OCR lines as (top, left, text), picture path) of the reply drawn as a chat window."""
    page = folder / f"{name}.html"
    page.write_text(chat_page(reply, dark, message), encoding="utf-8")
    shot = folder / f"{name}.png"
    subprocess.run([CHROME, "--headless=new", f"--screenshot={shot}", "--window-size=1000,1600",
                    "--hide-scrollbars", page.as_uri()], capture_output=True, timeout=60)
    from PIL import Image
    img = Image.open(shot)
    done = {}  # the reader's blocking wait needs a thread of its own
    worker = threading.Thread(target=lambda: done.update(r=ocr_boxes_probe.ocr_word_boxes(img)), daemon=True)
    worker.start()
    worker.join(120)
    _factor, words = done["r"]
    lines = {}
    for number, text, left, top, _right, _bottom in words:
        line = lines.setdefault(number, {"top": top, "left": left, "words": []})
        line["top"], line["left"] = min(line["top"], top), min(line["left"], left)
        line["words"].append(text)
    return [(l["top"], l["left"], " ".join(l["words"])) for l in lines.values()], shot


def score(answer, lines, code, marks):
    boxes = [m["number"] for m in marks if m["kind"] == "text"]
    found = answer.parse_reply(lines, code, boxes=boxes)
    if found is None:
        return {"parsed": False, "passed": False, "why": "no whole answer line"}
    why = answer.check(found, marks)
    return {"parsed": True, "passed": why is None, "why": why, "answer": found}


KINDS = {"pick one": "one", "pick several": "many", "typed": "text", "unlabeled": "one", "drawn radios": "one"}


def rescore(answer, out):
    """Read the saved replies again, now with the asking message in a bubble above each."""
    results = json.loads((out / "e4-results.json").read_text(encoding="utf-8"))
    passed = 0
    for r in results:
        marks = [{"number": n, "kind": KINDS[r["question"]], "label": label, "rect": (0, 0, 1, 1)}
                 for n, label in enumerate(r["labels"], start=1)]
        lines, _shot = read_chat(r["reply"], r["dark"], out, f"bubble-{r['n']:02d}", answer.message(r["code"]))
        read = score(answer, lines, r["code"], marks)
        passed += read["passed"]
        print(f"{r['n']:2d} {r['question']:13} with the message above: {'PASS' if read['passed'] else 'FAIL'}"
              f"{'' if read['passed'] else ' ' + str(read['why'])}", flush=True)
    print(f"RESULT read off a chat window with the asking message above: {passed} of {len(results)}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    parser.add_argument("--rounds", type=int, default=4)
    parser.add_argument("--model", default="")
    parser.add_argument("--rescore", action="store_true", help="re-read saved replies with the message above")
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    answer = plan_answer_module()
    if args.rescore:
        rescore(answer, out)
        return 0
    questions = question_pictures(answer, out)
    print(f"{len(questions)} question pictures in {out}", flush=True)
    results = []
    for round_number in range(args.rounds):
        for name, picture, marks in questions:
            code = answer.make_code()
            message = answer.message(code)
            folder = Path(tempfile.mkdtemp(prefix="e4-codex-"))
            reply, seconds, status, errors = ask_codex(picture, message, args.model, folder)
            raw = score(answer, [(i * 20, 0, line) for i, line in enumerate(reply.splitlines())], code, marks)
            dark = len(results) % 2 == 1
            lines, shot = read_chat(reply, dark, out, f"reply-{len(results) + 1:02d}")
            read = score(answer, lines, code, marks)
            results.append({"n": len(results) + 1, "question": name, "code": code, "seconds": round(seconds, 1),
                            "exit": status, "stderr_tail": errors if status else "", "reply": reply,
                            "raw": raw, "ocr": read, "dark": dark, "shot": str(shot),
                            "labels": [m["label"] for m in marks]})
            last = (reply.strip().splitlines() or [""])[-1]
            print(f"{len(results):2d} {name:13} raw {'PASS' if raw['passed'] else 'FAIL'} "
                  f"ocr({'dark' if dark else 'light'}) {'PASS' if read['passed'] else 'FAIL'} "
                  f"{seconds:5.1f}s  last line: {last[:90]!r}", flush=True)
            (out / "e4-results.json").write_text(json.dumps(results, indent=1, default=str), encoding="utf-8")
    raw_pass = sum(r["raw"]["passed"] for r in results)
    ocr_pass = sum(r["ocr"]["passed"] for r in results)
    print(f"RESULT raw text: {raw_pass} of {len(results)} parse and pass the check")
    print(f"RESULT read off a chat window by OCR: {ocr_pass} of {len(results)}")
    for r in results:
        for how in ("raw", "ocr"):
            if not r[how]["passed"]:
                print(f"  {r['n']:2d} {r['question']:13} {how}: {r[how]['why']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
