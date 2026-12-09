"""Answer it: one run, from the question on screen to the chat and back, made of Tk timer steps
like the paste job, so the shortcuts, and the stop, stay live while it waits. Slow reads (the page's
tree, OCR) run on a worker thread that a timer step polls. The rules it follows are in answer.py;
this is the part that touches the screen.

The order: find the question's window and the chat's, bring the question forward, read its
controls (the page's tree, or OCR lines as choices when there's none), stop on anything answer.
stop_reason names, number them on a picture and send that with the message through the paste job
(Send it). Then grab the chat window once a second until two reads in a row give the same answer
line, check it against what was numbered, bring the question back, check it's still what was sent
and that no one is using the keyboard or mouse, act with real clicks (and a paste for typed text),
read it again to confirm, and press Submit only when that's on and the tree found exactly one.
"""
import logging
import sys
import threading
import time
import traceback

from PIL import Image

from . import answer, core, plat

log = logging.getLogger("snipper")

MAC = sys.platform == "darwin"
WAIT_S = 120  # how long the chat gets to answer
GRAB_EVERY_MS = 1000
DRAW_MS = 300  # after a window comes forward, before it's read or grabbed
HIDE_MS = 150  # after this app's own windows are hidden, before what they covered is grabbed
POLL_MS = 50  # how often a worker's result is looked for
QUIET_S = 1.0  # no one may have touched the keyboard or mouse for this long before a click
QUIET_WAIT_S = 10.0  # how long it waits for that, at most
KEYS_UP_S = 3.0  # how long the shortcut's own keys get to come up
CLICK_GAP_MS = 150  # between clicks, and between a click and keys
PASTE_SETTLE_MS = 400  # after a paste keystroke, before the clipboard is changed again
CONFIRM_MS = 400  # after the last click, before it's read again to confirm
SAME_PICTURE = 0.003  # how much of the question may change while the chat answers, at SAME_THUMB wide
SAME_THUMB = 320  # measured: one word changed in a 512 by 422 window is 0.7% of it at this width
NEAR = 20  # rect units around a fallback click whose picture must change
MARGIN = 16  # picture pixels of margin round a small part before it's read


class AnswerRun:
    """One press of Answer it. app is the App; the run ends itself (end), and app.answering is it
    while it runs."""

    def __init__(self, app, went_wrong):
        self.app, self.went_wrong = app, went_wrong
        self.timers, self.hidden, self.ended = [], [], False
        self.question = self.chat = self.area = self.fixed = None
        self.marks, self.tree, self.captcha, self.scale = [], False, False, 1.0
        self.sent = self.marked = self.code = self.paste_job = None
        self.wait = self.deadline = None
        self.texts, self.reading, self.got, self.fresh, self.picked = [], False, None, [], []
        self.near_before = self.back = None
        self.typed = False

    # -- the plumbing: timers, workers, the end --

    def later(self, ms, step):
        """step() after ms, unless the run has ended; whatever it raises ends the run."""
        self.timers.append(self.app.root.after(int(ms), lambda: self.guarded(step)))

    def guarded(self, step):
        if self.ended:
            return
        try:
            step()
        except Exception:
            log.error(traceback.format_exc())
            self.end(self.went_wrong, alert=True)

    def work(self, read, then):
        """read() on a worker thread, then then(its result) on the Tk thread; dropped if the run has
        ended by then. What read raises is raised on the Tk thread, where guarded ends the run."""
        got = {}

        def run():
            try:
                got["value"] = read()
            except Exception as error:
                got["error"] = error
        worker = threading.Thread(target=run, name="snipper-answer", daemon=True)
        worker.start()

        def poll():
            if worker.is_alive():
                self.later(POLL_MS, poll)
            elif "error" in got:
                raise got["error"]
            else:
                then(got["value"])
        self.later(POLL_MS, poll)

    def say(self, status):
        self.app.status.set(status)

    def stop(self):
        self.end("Stopped answering.")

    def end(self, status, alert=False, flash=None):
        """The one way out, however it ends: no more steps, a send under way stopped, the picture
        back on the clipboard after a typed answer, this app's windows back, the status said."""
        if self.ended:
            return
        self.ended = True
        for timer in self.timers:
            try:
                self.app.root.after_cancel(timer)
            except Exception:
                pass
        self.timers.clear()
        app = self.app
        try:
            if self.paste_job is not None and not self.paste_job.ended:
                app._paste_end(self.paste_job, status)
            if self.back is not None:
                plat.set_cursor(*self.back)
            if self.typed and self.marked is not None:
                plat.image_to_clipboard(self.marked)  # as a paste leaves it: the picture that went
        except Exception:
            log.error(traceback.format_exc())
        app.answering = None
        app.answer_button.set(core.ACTION_NAMES["answer"])
        if app.tray is not None:
            app.tray.set_menu(app.tray_rows())
        log.info(f"answer: {status}")
        panel = app.panel
        for win in self.hidden:
            if win is not panel and win.winfo_exists():
                win.deiconify()
        if alert:
            plat.beep()
            app.show_panel(status)
            return
        self.say(status)
        if panel in self.hidden and status == "Stopped answering.":
            app.show_panel()
        if flash and self.area is not None:
            app.flash(self.area, flash)

    # -- 1: what to answer, and where --

    def start(self):
        app = self.app
        picked = app.picked_now()
        spot, target = app.saved_spot()
        if picked.kind == "screen":
            return self.end("Answer it needs the question's window, or an area around the question, picked as "
                            "what to copy, not a whole screen.", alert=True)
        if picked.why:
            return self.end(f"Didn't answer: {picked.why}", alert=True)
        if picked.rect is None or spot is None or not target:
            return self.end("Pick the question as what to copy and the chat as the paste spot first.", alert=True)
        mine = app.own_windows()
        self.chat = plat.find_window(target, exclude=mine)
        if self.chat is None:
            return self.end(core.not_open_message(target), alert=True)
        if picked.kind == "window":
            self.question = picked.window
        else:
            left, top, right, bottom = picked.rect
            self.question = app._window_under(((left + right) // 2, (top + bottom) // 2), mine | {self.chat["id"]})
            self.fixed = tuple(picked.rect)
        if self.question is None:
            return self.end("No window shows under what it copies.", alert=True)
        if self.question["id"] == self.chat["id"]:
            return self.end("The question and the chat are in one window. Pick the question as what to copy and "
                            "the chat's message box as the paste spot.", alert=True)
        self.say("Answer it: reading the question...")
        self.hide()
        self.later(HIDE_MS, lambda: self.keys_up(time.monotonic() + KEYS_UP_S))

    def hide(self):
        """This app's windows out of the way of the question (they come back at the end)."""
        app = self.app
        app._clear_cards()
        for win in (app.panel, app.history_win, app.advanced_win):
            if win is not None and win.winfo_exists() and win.state() == "normal":
                plat.withdraw_now(win)
                if win not in self.hidden:
                    self.hidden.append(win)

    def keys_up(self, give_up):
        if plat.modifiers_down() or plat.buttons_down():  # the shortcut's own keys are probably still held
            if time.monotonic() < give_up:
                return self.later(30, lambda: self.keys_up(give_up))
            return self.end("Didn't answer: a key or mouse button stayed down.", alert=True)
        self.forward(self.read_question)

    def forward(self, then):
        """The question's window to the front, then(), once it has drawn. A browser builds its
        page's tree only for a window that has been in front (measured on Chrome)."""
        if not plat.activate(self.question):
            return self.end(f"Didn't answer: {core.window_words(self.question)} wouldn't come to the front.",
                            alert=True)
        self.later(DRAW_MS, then)

    # -- 2, 3: the question's controls, and the stops --

    def where(self):
        """The question's area on the screen now: the area picked, or the whole window where it is."""
        if self.fixed is not None:
            return self.fixed
        live = plat.window_info(self.question["id"])
        return tuple(live["rect"]) if live else tuple(self.question["rect"])

    def read_question(self):
        self.area = self.where()
        img = plat.grab(self.area)
        self.scale = img.width / max(1, self.area[2] - self.area[0])
        self.sent = img
        read = self.reader()
        self.work(lambda: self.look(img, read), self.looked)

    def reader(self):
        """What the worker calls for (controls, captcha) of the question's page: plat.page_controls,
        or the self-test's stand-in, whose answer is taken now, on the Tk thread, since it reads Tk
        widgets."""
        question = self.question
        if self.app.controls_hook is None:
            return lambda: plat.page_controls(question)
        found = self.app.controls_hook(question)
        return lambda: found

    def crop(self, img, rect):
        """The part of img (a picture of self.area) that shows rect (rect units)."""
        x, y = self.area[0], self.area[1]
        box = tuple(round((v - o) * self.scale) for v, o in zip(rect, (x, y, x, y)))
        return img.crop(box)

    def lines_in(self, img, rect):
        """OCR's lines in the part of img that shows rect, in rect units. The part gets a margin of
        its own corner's color first: measured, Windows' reader finds no word at all in a 512 by 65
        band with a word in it, and every word with 10 pixels or more round it."""
        part = self.crop(img, rect).convert("RGB")
        framed = Image.new("RGB", (part.width + 2 * MARGIN, part.height + 2 * MARGIN), part.getpixel((0, 0)))
        framed.paste(part, (MARGIN, MARGIN))
        words = [(w[0], w[1], *(v - MARGIN for v in w[2:])) for w in plat.ocr_words(framed)]
        return answer.to_screen(core.ocr_line_boxes(words), rect[:2], self.scale)

    def look(self, img, read):
        """On the worker: the question's marks, from the tree, or from OCR lines when there's none."""
        controls, captcha = read()
        if controls:
            marks = answer.in_area(controls, self.area)
            for index, mark in enumerate(marks):
                if not mark["label"].strip():  # a radio with no name: its words, read from its own row
                    try:
                        words = answer.first_words(self.lines_in(img, answer.label_band(mark, self.area)))
                    except core.OcrUnavailable:
                        words = ""
                    marks[index] = dict(mark, label=words, name=mark["label"])
            return {"marks": marks, "captcha": captcha, "tree": True}
        lines = answer.to_screen(core.ocr_line_boxes(plat.ocr_words(img)), self.area[:2], self.scale)
        return {"marks": answer.ocr_marks(lines), "tree": False,
                "captcha": core.names_captcha(" ".join(line[4] for line in lines))}

    def looked(self, found):
        self.marks, self.tree, self.captcha = found["marks"], found["tree"], found["captcha"]
        why = answer.stop_reason(self.marks, self.area, self.captcha)
        if why:
            return self.end(why, alert=True)
        log.info(f"answer: {len(self.marks)} marks from {'the tree' if self.tree else 'OCR'}")
        self.send()

    # -- 4: the send --

    def send(self):
        app = self.app
        self.code = answer.make_code()
        self.marked = answer.draw_marks(self.sent, self.marks, self.area[:2], self.scale)
        options = dict(app.options(), kind="send", what="picture", max_width=None, go_back=False)
        self.say("Answer it: sending the question to the chat...")
        app.paste(image=self.marked, on_done=self.sent_off, remember=False, options=options,
                  message=answer.message(self.code))
        if app.job is not None and app.job.on_done == self.sent_off:
            self.paste_job = app.job

    def sent_off(self, _pasted):
        if self.ended:
            return
        job, self.paste_job = self.paste_job, None
        if job is None or not job.complete:  # the paste said why, and brought the window up
            return self.end(f"Answer it stopped: {self.app.status.get()}")
        self.chat = job.window
        first = self.thumb(self.grab_chat())
        if first is None:
            return
        self.wait = answer.ReplyWait(first)
        seconds = self.app.answer_wait_s
        self.deadline = time.monotonic() + seconds
        self.later(GRAB_EVERY_MS, self.tick)

    # -- 5: the wait for the reply --

    def grab_chat(self):
        """A picture of the chat window, or None after ending the run when it's gone."""
        live = plat.window_info(self.chat["id"])
        if live is None:
            self.end("The chat window closed before it answered.", alert=True)
            return None
        try:
            return plat.grab_window(live)
        except core.WindowNotDrawn:
            return plat.grab(tuple(live["rect"]))

    @staticmethod
    def thumb(img):
        return None if img is None else core.thumbnail(img, answer.ReplyWait.THUMB)

    def tick(self):
        left = self.deadline - time.monotonic()
        if left <= 0:
            seconds = self.app.answer_wait_s
            return self.end(answer.gave_up(self.texts, self.code, round(seconds)), alert=True)
        self.say(f"Answer it: waiting for the chat's answer, {round(self.app.answer_wait_s - left)} s. "
                 f"Press {core.display_hotkey_or_off(self.app.settings()['hotkeys'].get('answer'))} to stop.")
        img = self.grab_chat()
        if img is None:
            return
        pic = self.thumb(img)
        if not self.wait.see(pic):
            return self.later(GRAB_EVERY_MS, self.tick)
        boxes = tuple(m["number"] for m in self.marks if m["kind"] == "text")
        rect = self.chat.get("rect") or (0, 0, img.width, img.height)

        def read():
            times = answer.read_scale(img.width, img.height, rect[2] - rect[0])
            big = img if times == 1 else img.resize((img.width * times, img.height * times), Image.Resampling.LANCZOS)
            words = [(w[0], w[1], *(v / times for v in w[2:])) for w in plat.ocr_words(big)]
            lines = core.ocr_lines(words)
            return lines, answer.parse_reply(lines, self.code, boxes)
        self.work(read, lambda found: self.replied(pic, *found))

    def replied(self, pic, lines, parsed):
        self.texts = [text for _top, _left, text in lines]
        got = self.wait.read(pic, parsed)
        if got is None:
            return self.later(GRAB_EVERY_MS, self.tick)
        self.got = got
        log.info(f"answer: the chat picked {got['numbers']}")
        why = answer.check(got, self.marks)
        if why:
            return self.end(why, alert=True)
        self.say(f"Answer it: the chat picked {', '.join(str(n) for n in got['numbers'])}. Checking the question...")
        self.forward(self.recheck)

    # -- 6: the question again, checked before anything is clicked --

    def recheck(self):
        live = plat.window_info(self.question["id"])
        if live is None:
            return self.end("The question's window closed while the chat answered. Nothing was clicked.", alert=True)
        if core.normalize_title(live.get("title")) != core.normalize_title(self.question.get("title")):
            return self.end("The question's window changed while the chat answered (another page or tab). "
                            "Nothing was clicked.", alert=True)
        self.question = live
        self.hide()
        self.later(HIDE_MS, self.recheck_picture)

    def recheck_picture(self):
        self.area = self.where()
        now = plat.grab(self.area)
        if core.changed_fraction(core.thumbnail(self.sent, SAME_THUMB), core.thumbnail(now, SAME_THUMB)) > SAME_PICTURE:
            return self.end("The question changed while the chat answered, so nothing was clicked.", alert=True)
        if not self.tree:
            self.fresh = self.marks
            return self.when_quiet(time.monotonic() + QUIET_WAIT_S)
        self.work(self.reader(), self.reread)

    def reread(self, found):
        controls, _captcha = found
        fresh = answer.in_area(controls, self.area)
        if not answer.same_controls(self.marks, fresh):
            return self.end("The question changed while the chat answered, so nothing was clicked.", alert=True)
        # the positions from this read; the labels OCR filled in, carried over by order
        self.fresh = [dict(now, label=then["label"], name=answer.tree_name(then)) for now, then in zip(fresh, self.marks)]
        self.when_quiet(time.monotonic() + QUIET_WAIT_S)

    def when_quiet(self, give_up):
        app = self.app
        busy = plat.modifiers_down() or plat.buttons_down() or not core.person_idle(
            app.idle(), time.monotonic(), QUIET_S, plat.last_injected())
        if busy:
            if time.monotonic() < give_up:
                self.say("Answer it: waiting for the keyboard and mouse to be still...")
                return self.later(250, lambda: self.when_quiet(give_up))
            key = core.display_hotkey_or_off(app.settings()["hotkeys"].get("answer"))
            return self.end(f"You were using the keyboard or mouse, so it didn't click. Press {key} to try again.",
                            alert=True)
        if plat.foreground_window() != self.question["id"] and not plat.activate(self.question):
            return self.end(f"{core.window_words(self.question)} wouldn't come to the front, so nothing was clicked.",
                            alert=True)
        by_number = {m["number"]: m for m in self.fresh}
        self.picked = [by_number[n] for n in self.got["numbers"]]
        self.back = plat.cursor()
        self.act(0)

    # -- 7: act --

    def act(self, index):
        if index == len(self.picked):
            return self.later(CONFIRM_MS, self.confirm)
        mark = self.picked[index]
        if mark["kind"] == "many" and mark.get("state") is True:  # checked already: a click would clear it
            return self.act(index + 1)
        if mark.get("read"):
            near = (mark["rect"][0] - NEAR, mark["rect"][1] - NEAR, mark["rect"][2] + NEAR, mark["rect"][3] + NEAR)
            band = (self.area[0], max(self.area[1], near[1]), self.area[2], min(self.area[3], near[3]))
            img = plat.grab(self.area)

            def look_again():
                return answer.nearest_line(self.lines_in(img, band), mark["label"])

            def found(line):
                if line is None:
                    log.info(f"answer: {mark['label']!r} not found again near {band}")
                    return self.end(f"Couldn't find {mark['number']} ('{mark['label']}') again on the screen. "
                                    "Nothing was clicked.", alert=True)
                again = dict(mark, rect=line[:4])
                self.near_before = (self.crop(img, self.around(again)), again)
                self.click(again, index)
            return self.work(look_again, found)
        self.click(mark, index)

    @staticmethod
    def around(mark):
        """Where a fallback click's effect shows: round its point, and further left, where a choice's
        circle or box sits in front of its words."""
        x, y = answer.click_point(mark)
        return x - 2 * NEAR, y - NEAR, x + NEAR, y + NEAR

    def click(self, mark, index):
        x, y = answer.click_point(mark)
        if not plat.click(x, y, expect=self.question["id"]):
            under = plat.window_at(x, y)
            covered = under is None or under["id"] != self.question["id"]
            return self.end(f"{'Something covered' if covered else plat.ui['os_name'] + ' refused the click on'} "
                            f"{mark['number']} just before the click, so it didn't click.", alert=True)
        if mark["kind"] != "text":
            return self.later(CLICK_GAP_MS, lambda: self.act(index + 1))
        self.later(CLICK_GAP_MS, lambda: self.type_text(index))

    def type_text(self, index):
        """Into the box just clicked: select what's in it, then paste the chat's text over it (no
        Enter, ever)."""
        if plat.foreground_window() != self.question["id"]:
            return self.end("The question's window lost the front before typing. Nothing was typed.", alert=True)
        if not plat.press_keys("cmd+a" if MAC else "ctrl+a", self.question):
            return self.end(f"{plat.ui['os_name']} refused the key press. Nothing was typed.", alert=True)
        plat.text_to_clipboard(self.got["text"])
        self.typed = True

        def paste():
            if plat.foreground_window() != self.question["id"]:
                return self.end("The question's window lost the front before typing. Nothing was typed.", alert=True)
            if not plat.press_paste(self.question):
                return self.end(f"{plat.ui['os_name']} refused the key press. Nothing was typed.", alert=True)
            self.later(PASTE_SETTLE_MS, lambda: self.act(index + 1))
        self.later(CLICK_GAP_MS, paste)

    # -- 8, 9: confirm, then Submit --

    def confirm(self):
        if self.back is not None:
            plat.set_cursor(*self.back)
            self.back = None
        if self.typed:
            plat.image_to_clipboard(self.marked)
            self.typed = False
        if not self.tree:
            before, mark = self.near_before
            after = self.crop(plat.grab(self.area), self.around(mark))
            if core.changed_fraction(core.thumbnail(before, 32), core.thumbnail(after, 32)) == 0:
                return self.end(f"Clicked {mark['number']}, but nothing changed there. Check it.", alert=True)
            return self.done()
        self.work(self.reader(), self.confirmed)

    def confirmed(self, found):
        controls, _captcha = found
        why = answer.confirm(self.got, self.picked, controls)
        if why:
            return self.end(why, alert=True)
        self.done(controls)

    def done(self, controls=None):
        words = answer.done_words(self.got, self.picked)
        if self.got["text"] is not None:
            return self.end(f"{words} Check it and submit it yourself.", flash="Typed it")
        if not self.app.settings()["answer"]["submit"]:
            return self.end(words, flash=words)
        if not self.tree:
            return self.end(f"{words} Submit is pressed only where the page's controls can be read. Press it "
                            "yourself.", flash=words)
        button = answer.submit_button(controls or [])
        if button is None:
            return self.end(f"{words} Found no single Submit button. Press it yourself.", flash=words)
        x, y = answer.click_point(button)
        if not core.on_monitors((x, y), [self.question["rect"]]) or not plat.click(x, y, expect=self.question["id"]):
            return self.end(f"{words} Couldn't press {button['label']}: something covered it. Press it yourself.",
                            alert=True)
        self.end(f"{words} Pressed {button['label']}.", flash=words)
