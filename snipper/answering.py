"""Answer it: one run, from the question on screen to the chat and back, made of Tk timer steps
like the paste job, so the shortcuts, and the stop, stay live while it waits. Slow reads (the page's
tree, OCR) run on a worker thread that a timer step polls. The rules it follows are in answer.py;
this is the part that touches the screen.

The order: find the question's window and the chat's (asking first when the chat isn't an AI chat
SnipJack knows, since it presses Enter there), bring the question forward, read its controls (the
page's tree, or OCR lines as choices when there's none), stop on anything answer.stop_reason
names, number them on a picture and send that with the message through the paste job (Send it).
Then grab the chat window once a second until two reads in a row give the same answer line, check
it against what was numbered, wait until no one is using the keyboard or mouse, bring the question
back, check it's still what was sent, act with real clicks (and keystrokes for typed text, one at
a time, never a paste), each one checked just before it goes, read it again to confirm, and press
Submit only when that's on and the tree found exactly one.

With a CLI to ask (Claude Code or Codex, asker.py), there is no chat window: the numbered picture
and the prompt go to the CLI on a worker thread, and its JSON reply is the answer, checked and acted
on the same way from there (chosen). Stopping the run kills the call.

The log gets what happened and why in numbers and kinds, never the page's words or the chat's, nor
the instruction, the About me note or the CLI's reply.
"""
import contextlib
import io
from collections import Counter
import logging
import sys
import threading
import time
import traceback

from PIL import Image

from . import answer, askbox, asker, core, plat

log = logging.getLogger("snipper")

MAC = sys.platform == "darwin"
WAIT_S = 120  # how long the chat gets to answer
GRAB_EVERY_MS = 1000
DRAW_MS = 300  # after a window comes forward, before it's read or grabbed
HIDE_MS = 150  # after this app's own windows are hidden, before what they covered is grabbed
POLL_MS = 50  # how often a worker's result is looked for
WORK_LIMIT_S = 40  # a read (the page's tree, OCR) that takes longer than this ends the run
QUIET_S = 1.0  # no one may have touched the keyboard or mouse for this long before a click
QUIET_WAIT_S = 10.0  # how long it waits for that, at most
KEYS_UP_S = 3.0  # how long the shortcut's own keys get to come up
CLICK_GAP_MS = 150  # between clicks, and between a click and keys
PASTE_SETTLE_MS = 400  # after a paste keystroke, before the clipboard is changed again
CONFIRM_MS = 400  # after the last click, before it's read again to confirm
SAME_PICTURE = 0.0025  # how much of the question may change while the chat answers, at SAME_THUMB wide
# measured at this width: one word changed is 0.7% of a 512 by 422 window on Windows and 0.32% on a
# Retina Mac; an unchanged Chrome quiz with minor focus/hover/timer shift can read up to 0.14%
SAME_THUMB = 320
# how much of the rows of the picked choices (answer.choice_rows) may change, whatever answer.recheck
# says. An estimate, not yet a measurement: a row is a twentieth to a tenth of a window's
# height, so the window figures above read 10 to 20 times larger in it (one changed word 3% or more
# on a Retina Mac), while unchanged text reads near 0. The log gives each run's figure, to tune it by.
SAME_ROW = 0.02
CHANGED_ELSEWHERE = (" Something outside the choice it picked changed: a timer, a progress bar or the question "
                     "itself. If it was a timer or a bar, open Answer it options on the Snip tab and turn on Let a "
                     "countdown or a progress bar move. It still stops if the words or the rows it clicks change.")
ALERT_NOTE_S = 10.0  # how long a note by the menu says why a run stopped, when no window or card shows it
NEAR = 20  # rect units around a fallback click whose picture must change
MARGIN = 16  # picture pixels of margin round a small part before it's read
CHANGED = "The question changed while it was being answered, so nothing was clicked."
ASK_BACK_MAX = 300  # characters of a CLI's question shown to the person


class AnswerRun:
    """One press of Answer it. app is the App; the run ends itself (end), and app.answering is it
    while it runs."""

    def __init__(self, app, went_wrong, *, from_panel=False):
        self.app, self.went_wrong = app, went_wrong
        self.from_panel = from_panel
        # how the window was when Answer it was pressed (app.panel_look): shut stays shut, on top
        # comes back on top, open behind another window comes back behind it
        self.panel_was = "front" if from_panel else app.panel_look()
        self.panel_closed = False
        self.filled = False
        self.timers, self.hidden, self.ended, self.stopped = [], [], False, False
        self.question = self.chat = self.area = self.fixed = None
        self.marks, self.tree, self.scale = [], False, 1.0
        self.sent = self.marked = self.code = self.paste_job = self.sent_origin = None
        self.wait = self.deadline = None
        self.texts, self.reads, self.got = [], 0, None
        self.fresh, self.picked, self.clear, self.steps, self.done_steps = [], [], [], [], []
        self.submitted = None  # the Submit button's label, once it's pressed
        self.near_before = self.back = self.acting_since = self.quiet_by = self.read_at = None
        self.typed = False
        self.typing = []  # (key, wait_ms) left to press, while a box is being typed into
        self.backend, self.exe = "chat", None  # or a CLI kind (asker.KINDS) and its path
        self.asking = self.asked_at = None  # the CLI call under way (asker.Ask), and when it went
        self.instruction = answer.DEFAULT_INSTRUCTION
        self.exchange = []  # (question, answer) pairs already asked back
        self.box = None  # the instruction box while it's open (askbox.AskBox)
        self.site = ""  # answer.site_key of the question's window: its last instruction is kept
        self.read_done = False  # the question is read and numbered: it can be asked about
        self.page_changed = False
        self.on_sent = lambda pasted: self.guarded(lambda: self.sent_off(pasted))

    # -- the plumbing: timers, workers, the end --

    def later(self, ms, step):
        """step() after ms, unless the run has ended; whatever it raises ends the run."""
        self.timers.append(self.app.root.after(int(ms), lambda: self.guarded(step)))

    def guarded(self, step):
        """Run a step; what it raises ends the run, with the reason in words where there is one
        (no text reader, a permission off) and the traceback in the log."""
        if self.ended:
            return
        try:
            step()
        except (core.OcrUnavailable, core.PermissionNeeded) as reason:
            self.end(f"Didn't answer: {reason}" + self.so_far(), alert=True, note=type(reason).__name__)
        except OSError:
            log.error(traceback.format_exc())
            self.end("Didn't answer: the screen or the clipboard couldn't be used just now (is the screen "
                     "locked?). Try again." + self.so_far(), alert=True, note="OSError, traceback above")
        except Exception:
            log.error(traceback.format_exc())
            self.end(self.went_wrong + self.so_far(), alert=True, note="error, traceback above")

    def work(self, read, then, limit=WORK_LIMIT_S, slow="reading the screen took too long"):
        """read() on a worker thread, then then(its result) on the Tk thread; dropped if the run has
        ended by then. What read raises is raised on the Tk thread, where guarded ends the run, and
        a read that takes past limit seconds ends it too, saying slow."""
        got, give_up = {}, time.monotonic() + limit

        def run():
            try:
                got["value"] = read()
            except Exception as error:
                got["error"] = error
        worker = threading.Thread(target=run, name="snipper-answer", daemon=True)
        worker.start()

        def poll():
            if worker.is_alive():
                if time.monotonic() > give_up:
                    return self.end(f"Didn't answer: {slow}." + self.so_far(), alert=True, note=f"too slow: {slow}")
                self.later(POLL_MS, poll)
            elif "error" in got:
                raise got["error"]
            else:
                then(got["value"])
        self.later(POLL_MS, poll)

    def say(self, status, short=None):
        """The status line, and on the orb when short is given."""
        self.app.status.set(status)
        if short:
            self.app.orb.say(short)

    def _chat_short_name(self):
        if not self.chat:
            return "the chat"
        title = core.shown_title(self.chat).lower()
        if "chatgpt" in title:
            return "ChatGPT"
        if "claude" in title:
            return "Claude"
        name = core.app_name(self.chat)
        return "the chat" if name == "the app" else name

    def grab(self, rect):
        """A picture of rect off the screen, with the orb, target frame and instruction box
        see-through first when they're over rect: the question's picture holds none of them."""
        box = self.box
        with (self.app.orb.hidden(rect), self.app.frame.hidden(rect),
              box.hidden(rect) if box is not None else contextlib.nullcontext()):
            return plat.grab(rect)

    def stop_words(self, words="to stop"):
        """" Press Ctrl+Alt+Shift+Q to stop." for the status, or nothing when the shortcut is off."""
        try:
            key = core.display_hotkey(core.parse_hotkey(self.app.settings()["hotkeys"].get("answer") or ""))
        except ValueError:
            return ""
        return f" Press {key} {words}."

    def stop(self):
        self.stopped = True
        self.end("Stopped answering." + self.so_far(), note="stopped by the user")

    def so_far(self):
        """What it already clicked or typed, for a status that ends the run partway."""
        if not self.done_steps:
            return ""
        pressed = f" and pressed {self.submitted}" if self.submitted else ""
        return f" It had already acted on {answer._numbers(self.done_steps)}{pressed}."

    def suggestion(self):
        """The original, checked choices, even when the final on-screen check failed.
        Never expose a typed reply or tell someone to act on a changed page."""
        if not self.got or self.got["text"] is not None or self.filled:
            return ""
        labels = {m["number"]: m["label"] for m in self.marks}
        return "  ·  ".join(f"{n}. {labels[n]}" for n in self.got["numbers"])

    def end(self, status, alert=False, result=None, note=None):
        """The one way out, however it ends: no more steps, a send under way stopped, the picture
        back on the clipboard after a typed answer, this app's windows back, the status said. The
        log gets note when the status holds the page's or the chat's words; asking a CLI, it gets
        note or only how it ended, since any status there can hold the question's or the reply's."""
        if self.ended:
            return
        self.ended = True
        if note:
            told = note
        elif self.backend != "chat":
            told = "stopped, with an alert" if alert else "ended"
        else:
            told = status
        app = self.app
        # for the self-test, set at the end since a paste starts app.trace afresh
        app.trace.update(answer_note=note, answer_panel_was=self.panel_was)
        # the window comes back only if this run took it down, the way it was before (an alert
        # never opens a shut one: the card by the question, or a note by the menu, says why)
        returning = (self.panel_was or "front") if not self.panel_closed and app.panel in self.hidden else None
        log.info(f"answer: ended: {told} (trigger={'button' if self.from_panel else 'shortcut/menu'}, "
                 f"panel_was={self.panel_was}, panel_hidden={app.panel in self.hidden}, panel_return={returning})")
        for timer in self.timers:
            try:
                self.app.root.after_cancel(timer)
            except Exception:
                pass
        self.timers.clear()
        for undo in (lambda s: self.end_ask(s, restore_front=returning != "front"),
                     self.end_paste, self.put_cursor_back, self.put_picture_back,
                     lambda _status: plat.release_pages()):
            try:
                undo(status)
            except Exception:
                log.error(traceback.format_exc())
        app.answering = None
        try:
            app.frame.close()
        except Exception:
            log.error(traceback.format_exc())
        if self.area is not None:
            try:
                if alert:
                    choice = self.suggestion()
                    title = "Answer it stopped"
                    detail = status
                    if choice:
                        title = "Original suggestion" if not self.picked else "Suggested answer"
                        detail = f"{status}\n{choice}"
                    elif self.filled:
                        title = "Check before submitting"
                        words = answer.done_words(self.got, self.picked, self.clear)
                        detail = f"{status.removeprefix(words).strip()}\n{words}"
                    choice_marks = self.picked
                    if not choice_marks and choice and not self.page_changed and self.got and self.marks:
                        source_marks = self.fresh or self.marks
                        by_num = {m["number"]: m for m in source_marks}
                        choice_marks = [by_num[n] for n in dict.fromkeys(self.got["numbers"]) if n in by_num]
                    highlights = [m["rect"] for m in choice_marks] if choice_marks else ()
                    retryable = any(phrase in status.lower() for phrase in (
                        "keyboard or mouse", "couldn't be used just now", "covered",
                        "lost the front", "took too long", "hasn't answered"))
                    on_retry = (lambda: app.root.after(50, lambda: app.run("answer"))) if retryable else None
                    app.orb.finish(self.area, title, detail=detail, sticky=True,
                                   copy_text=choice, on_retry=on_retry, highlights=highlights)
                elif result:
                    app.orb.finish(self.area, result, detail=status, ok=True)
                else:
                    app.orb.finish(self.area, "Stopped" if self.stopped else answer.first_sentence(status))
            except Exception:
                log.error(traceback.format_exc())
        try:
            app.answer_button.set(core.ACTION_NAMES["answer"])
            if getattr(app, "answer_btn", None) is not None:
                app.answer_btn.set_kind("plain")
            if app.tray is not None:
                app.tray.set_menu(app.tray_rows())
            # no card by the question says why (it stopped before reading it), and no window on top
            # will: a note by the menu does
            unseen = alert and self.area is None and (returning or app.panel_look()) != "front"
            # before this app's own windows come back and can take it
            front = app.front_now() if returning == "behind" else None
            panel = app.panel
            for win in self.hidden:
                if win is not panel and win.winfo_exists():
                    win.deiconify()
            if alert:
                plat.beep()
            self.say(status)
            if returning:
                app.return_panel(returning, front)
            if unseen:
                app._show_note(status, ALERT_NOTE_S)
        except Exception:
            log.error(traceback.format_exc())

    def end_ask(self, _status, restore_front=False):
        """A CLI call still under way is killed, with everything it started; an open box goes."""
        box, self.box = self.box, None
        if box is not None:
            box.close(restore_front=restore_front)
        ask, self.asking = self.asking, None
        if ask is not None:
            ask.kill()

    def end_paste(self, status):
        if self.paste_job is not None and not self.paste_job.ended:
            self.app._paste_end(self.paste_job, status)

    def put_cursor_back(self, _status):
        if self.back is not None:
            plat.set_cursor(*self.back)
            self.back = None

    def put_picture_back(self, _status):
        if self.typed and self.marked is not None:
            self.typed = False
            plat.image_to_clipboard(self.marked)  # as a paste leaves it: the picture that went

    # -- 1: what to answer, and where --

    def start(self):
        app = self.app
        granted = plat.permissions()
        for what in ("screen", "access"):
            if not granted.get(what, True):
                return self.end(f"Didn't answer: {core.permission_off(what)}", alert=True, note="a permission is off")
        picked = app.picked_now()
        if picked.kind == "screen":
            return self.end("Answer it needs the question's window, or an area around the question, picked as "
                            "what to copy, not a whole screen.", alert=True, note="a whole screen is picked")
        if picked.why:
            return self.end(f"Didn't answer: {picked.why}", alert=True, note="what it copies can't be copied")
        self.backend, self.exe = app.answer_backend()
        cli = self.backend != "chat"
        if cli and self.exe is None and app.asker_hook is None:
            name = asker.NAMES[self.backend]
            if asker.locate(self.backend, wait=False).state == "shim":
                return self.end(f"Answer it is set to ask {name}, but {name} is only installed as an npm script, "
                                f"which SnipJack can't run. Install the native {name} command line tool, or pick "
                                "another in Answer it options.", alert=True, note=f"{self.backend}: only an npm script")
            return self.end(f"Answer it is set to ask {name}, but {name}'s command line tool isn't on this "
                            "computer. Install it, or pick another in Answer it options.", alert=True,
                            note=f"{self.backend} not found")
        mine = app.own_windows()
        if cli:
            if picked.rect is None:
                return self.end("Pick the question as what to copy first.", alert=True, note="no question picked")
        else:
            spot, target = app.saved_spot()
            if picked.rect is None or spot is None or not target:
                if app.settings()["answer"]["backend"] == "auto":
                    return self.end("Answer it found no Claude or Codex signed in on this computer, so it asks a chat "
                                    "window instead. Pick the question as what to copy and the chat as the paste "
                                    "spot, or see Answer it options.", alert=True, note="auto: no CLI, no chat")
                return self.end("Pick the question as what to copy and the chat as the paste spot first.", alert=True,
                                note="no question or chat picked")
            self.chat = plat.find_window(target, exclude=mine)
            if self.chat is None:
                return self.end(core.not_open_message(target), alert=True, note="the chat window isn't open")
        if picked.kind == "window":
            self.question = picked.window
        else:
            left, top, right, bottom = picked.rect
            self.question = app._window_under(((left + right) // 2, (top + bottom) // 2), mine)
            self.fixed = tuple(picked.rect)
        if self.question is None:
            return self.end("No window shows under what it copies.", alert=True, note="no window under what it copies")
        if cli:  # keys up, question in front and captured active, then the box opens while controls are read
            log.info(f"answer: started, a {picked.kind} pick, asking {self.backend}")
            self.site = answer.site_key(self.question)
            if self.hide(orb=True):
                return self.later(HIDE_MS, lambda: self.keys_up(time.monotonic() + KEYS_UP_S))
            return self.keys_up(time.monotonic() + KEYS_UP_S)
        if self.question["id"] == self.chat["id"]:
            return self.end("The chat's window is over what it copies, or holds the question in another tab. Move "
                            "the chat off the question, or put the question in a window of its own.", alert=True, note="the chat is over the question")
        # the window as it is now: a browser window picked on a ChatGPT tab may show Slack by now. A
        # Yes counts for that window showing that title, so one conversation is asked about once.
        seen = (self.chat["id"], core.normalize_title(self.chat.get("title")))
        known = seen in app.answer_ok or (
            core.is_ai_chat(target) and core.is_ai_chat(dict(target, title=self.chat.get("title"))))
        if not known:
            if not self.ask_to_send():
                return self.end("Didn't answer: the paste spot isn't a chat to ask.", note="not sent: not an AI chat")
            app.answer_ok.add(seen)
        if self.ended:  # stopped while the question was up
            return
        log.info(f"answer: started, a {picked.kind} pick, the chat {'known' if known else 'confirmed'}")
        self.say("Answer it: reading the question...")
        self.hide(orb=True)
        self.later(HIDE_MS, lambda: self.keys_up(time.monotonic() + KEYS_UP_S))

    def ask_what(self):
        """The instruction box by the question, labeled with who is asked about what; the question
        was grabbed while in front and is read meanwhile."""
        app = self.app
        settings = app.settings()["answer"]
        offered = askbox.suggestion(settings["recent"], self.site, default=settings["instruction"])
        w, h = self.area[2] - self.area[0], self.area[3] - self.area[1]
        target = f"this area ({w} x {h})" if self.fixed is not None else core.window_words(self.question)
        title = f"Ask {asker.NAMES[self.backend]} about {target}"
        recent = list(reversed(list((settings.get("recent") or {}).values())))
        self.box = askbox.AskBox(app.root, app.px, lambda text: self.guarded(lambda: self.instructed(text)),
                                 lambda: self.guarded(self.cancelled))
        self.box.open(self.area, offered, title=title, status="Reading...", history=recent)
        self.say("Answer it: what should it do? Enter asks." + self.stop_words("to stop"))

    def ask_to_send(self):
        """Ask before sending to a paste spot that isn't a chat SnipJack knows. The press came from
        a shortcut while another app had the front, so this app's window is brought forward first,
        or the question could open behind it; it goes away again after when it wasn't open."""
        app = self.app
        was_open = app.panel is not None and app.panel.winfo_exists() and app.panel.state() == "normal"
        app.show_panel("Answer it: check where it sends the question.")
        own = plat.window_info(plat.tk_window_id(app.panel))
        if own is not None and not MAC:
            plat.activate(own, timeout=0.5)
        try:
            return app.confirm(f"Answer it sends the question to {core.window_words(self.chat)} and presses Enter "
                               "there, as if sending a chat message. Is that an AI chat you want to ask?")
        finally:
            if not was_open and app.panel.winfo_exists() and not self.ended:
                plat.withdraw_now(app.panel)

    def hide(self, orb=False):
        """This app's windows out of the way of the question (they come back at the end).
        True if any window or card was actually taken down."""
        app = self.app
        hid = bool(app._clear_cards())
        if orb and (app.orb.top is not None or app.frame.at is not None):
            app.orb.close()
            app.frame.close()
            hid = True
        for win in (app.panel, *app.side_windows()):
            if win is not None and win.winfo_exists() and win.state() == "normal":
                if win is app.panel:
                    app._cancel_panel_handback()  # an earlier action's hand-back mustn't put it back now
                plat.withdraw_now(win)
                hid = True
                if win not in self.hidden:
                    self.hidden.append(win)
        return hid

    def keys_up(self, give_up):
        if plat.modifiers_down() or plat.buttons_down():  # the shortcut's own keys are probably still held
            if time.monotonic() < give_up:
                return self.later(30, lambda: self.keys_up(give_up))
            return self.end("Didn't answer: a key or mouse button stayed down.", alert=True, note="a key or button stayed down")
        self.forward(self.read_question)

    def forward(self, then):
        """The question's window to the front, then(), once it has drawn. A browser builds its
        page's tree only for a window that has been in front (measured on Chrome)."""
        already = plat.foreground_window() == self.question["id"]
        if not plat.activate(self.question):
            return self.end(f"Didn't answer: {core.window_words(self.question)} wouldn't come to the front.",
                            alert=True, note="the question's window wouldn't come to the front")
        self.later(0 if already else DRAW_MS, then)

    # -- 2, 3: the question's controls, and the stops --

    def where(self):
        """The question's area on the screen now: the area picked, or the whole window where it is."""
        if self.fixed is not None:
            return self.fixed
        live = plat.window_info(self.question["id"])
        return tuple(live["rect"]) if live else tuple(self.question["rect"])

    def read_question(self):
        self.area = self.where()
        img = self.grab(self.area)
        self.scale = img.width / max(1, self.area[2] - self.area[0])
        self.sent, self.sent_origin = img, self.area[:2]
        self.app.frame.show(self.area)
        read = self.reader()
        self.work(lambda: self.look(img, read), self.looked)
        if self.backend != "chat":
            settings = self.app.settings()["answer"]
            if settings["prompt"]:
                self.ask_what()
            else:
                self.instruction = settings["instruction"].strip() or answer.DEFAULT_INSTRUCTION
                self.app.orb.show(self.area, "Reading the question")
                plat.activate(self.question, timeout=0.5)
                self.say("Answer it: reading the question..." + self.stop_words())
        else:
            self.app.orb.show(self.area, "Reading the question")

    def reader(self):
        """What the worker calls for (controls, captcha) of the question's page: plat.page_controls,
        or the self-test's stand-in, whose answer is taken now, on the Tk thread, since it reads Tk
        widgets."""
        question = self.question
        if self.app.controls_hook is None:  # held live for the run's reads; end() lets go
            return lambda: plat.page_controls(question, hold=True, cancel=lambda: self.ended)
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
        marks = answer.in_area(controls, self.area)
        if marks:
            for index, mark in enumerate(marks):
                if not mark["label"].strip():  # a radio with no name: its words, read from its own row
                    try:
                        words = answer.first_words(self.lines_in(img, answer.label_band(mark, self.area)))
                    except core.OcrUnavailable:
                        words = ""
                    marks[index] = dict(mark, label=words, name=mark["label"])
            return {"marks": marks, "captcha": answer.captcha_in(captcha, self.area), "tree": True}
        if self.fixed is None:  # OCR guesses at choices only in an area someone drew round one question
            return {"marks": [], "captcha": answer.captcha_in(captcha, self.area), "tree": False}
        lines = answer.to_screen(core.ocr_line_boxes(plat.ocr_words(img)), self.area[:2], self.scale)
        return {"marks": answer.ocr_marks(lines), "tree": False,
                "captcha": answer.captcha_in(captcha, self.area)
                or core.names_captcha(" ".join(line[4] for line in lines))}

    def looked(self, found):
        self.marks, self.tree = found["marks"], found["tree"]
        log.info(f"answer: {len(self.marks)} marks from {'the tree' if self.tree else 'OCR'} "
                 f"({', '.join(sorted({m['kind'] for m in self.marks})) or 'none'}), captcha {found['captcha']}, "
                 f"scale {self.scale:g}")
        if not self.tree and self.fixed is None:
            return self.end("Couldn't read this page's choices from its window. Pick an area around the question "
                            "as what to copy, instead of the whole window.", alert=True, note="a window pick with no tree")
        why = answer.stop_reason(self.marks, self.area, found["captcha"])
        if why:
            return self.end(why, alert=True, note="stopped before asking")
        self.read_done = True
        if self.backend == "chat":
            return self.send()
        if self.box is None:  # the instruction came in while it read, or one-press ran straight away
            return self.ask_cli()
        kind_word = "choice" if self.tree else "line"
        n = len(self.marks)
        self.box.set_status(f"{n} {kind_word}{'' if n == 1 else 's'} ready")
        self.say("Answer it: the question is read. What should it do? Enter asks.")

    def instructed(self, text):
        """The box's Enter: text is what to do. It's kept as this site's suggestion, the orb takes
        the box's place, and the CLI is asked as soon as the question is read."""
        self.box = None
        self.instruction = text
        settings = self.app.settings()["answer"]
        self.app.save(answer=dict(settings, recent=core.remember_instruction(settings["recent"], self.site, text)))
        self.app.orb.show(self.where(), "Reading the question")
        plat.activate(self.question, timeout=0.5)
        if self.read_done:
            self.ask_cli()
        else:
            self.say("Answer it: reading the question...", short="Reading the question")

    def cancelled(self):
        """The box's Esc: nothing asked, nothing clicked, and no window comes forward for it."""
        self.box = None
        self.end("Didn't answer: cancelled.", note="cancelled in the box")

    # -- 4: the send --

    def send(self):
        app = self.app
        self.code = answer.make_code()
        self.marked = answer.draw_marks(self.sent, self.marks, self.area[:2], self.scale)
        options = dict(app.options(), kind="send", what="picture", max_width=None, go_back=False)
        self.say("Answer it: sending the question to the chat...", short="Sending to chat")
        app.paste(image=self.marked, on_done=self.on_sent, remember=False, options=options,
                  message=answer.message(self.code))
        if app.job is not None and app.job.on_done is self.on_sent:
            self.paste_job = app.job

    def ask_cli(self):
        """The numbered picture and the prompt to the CLI, on a worker thread (asker.Ask); asked()
        gets its reply. The call has its own limit (asker.ASK_LIMIT_S); the worker's is longer, so
        the call's own reason is the one said."""
        name = asker.NAMES[self.backend]
        self.marked = answer.draw_marks(self.sent, self.marks, self.area[:2], self.scale)
        png = io.BytesIO()
        self.marked.save(png, "PNG")
        prompt = answer.cli_prompt(self.instruction, self.app.settings()["answer"]["about"], self.exchange)
        self.asking = asker.Ask(self.backend, self.exe, prompt, png.getvalue(), argv=self.app.asker_hook)
        if self.app.testing:  # for the self-test, never logged, and never kept otherwise
            self.app.trace["answer_instruction"] = self.instruction
            self.app.trace["answer_exchange"] = list(self.exchange)
        self.asked_at = time.monotonic()
        self.say(f"Answer it: asking {name}..." + self.stop_words(), short=f"Asking {name}")
        tries = 2 if self.backend == "codex" else 1  # Codex may be asked again on its default model
        self.work(self.asking.run, self.asked, limit=tries * asker.ASK_LIMIT_S + 2 * asker.SIGN_IN_LIMIT_S + 10,
                  slow=f"{name} took too long to answer")

    def asked(self, result):
        """The CLI's reply: an answer goes on to chosen; a failure or a question ends the run."""
        data, why = result
        ask, self.asking = self.asking, None
        name = asker.NAMES[self.backend]
        seconds = time.monotonic() - (self.asked_at or time.monotonic())
        model = (ask.model if ask is not None else None) or "its default model"
        if ask is not None and ask.retried:
            log.info(f"answer: {self.backend} refused {asker.MODELS[self.backend]}, so it was asked again on its default")
        if why:
            if ask is not None and not ask.started_ok:
                asker.forget(self.backend)
            code = ask.proc.returncode if ask is not None and ask.proc is not None else None
            log.info(f"answer: {self.backend} ({model}) gave no answer in {seconds:.1f} s: {why} (exit {code})")
            login = "claude" if self.backend == "claude" else "codex login"
            hint = (f" Run {login} in a terminal once to sign in, or pick another in Answer it options."
                    if why in (asker.SIGNED_OUT, asker.KEY_SIGN_IN) else "")
            return self.end(f"Didn't answer: {name} {why}.{hint} Nothing was clicked.", alert=True,
                            note=f"{self.backend}: {why}")
        got = answer.from_json(data)
        if got is None:
            log.info(f"answer: {self.backend} ({model}) replied in {seconds:.1f} s, but not with an answer it can read")
            return self.end(f"Didn't answer: {name}'s reply couldn't be read. Nothing was clicked.", alert=True,
                            note=f"{self.backend}: unreadable reply")
        if not got["numbers"]:
            log.info(f"answer: {self.backend} ({model}) asked a question back in {seconds:.1f} s "
                     f"(round {len(self.exchange) + 1})")
            if self.exchange:  # it had its one question: a second ends the run, the question shown
                return self.end(f"{name} asked again: {got['question'][:ASK_BACK_MAX]} Nothing was clicked.", alert=True,
                                note=f"{self.backend} asked a second question")
            return self.ask_back(got["question"])
        log.info(f"answer: {self.backend} ({model}) answered in {seconds:.1f} s")
        self.chosen(got, who=name)

    def ask_back(self, question):
        """The CLI's one question for the person: the box again, showing it, for their answer;
        that goes back once (cli_prompt's exchange). Esc there ends the run."""
        name = asker.NAMES[self.backend]
        self.app.orb.close()  # the box sits where the orb was
        self.box = askbox.AskBox(self.app.root, self.app.px,
                                 lambda text: self.guarded(lambda: self.answered_back(question, text)),
                                 lambda: self.guarded(self.cancelled_back))
        self.box.open(self.where(), "", question=f"{name} asks: {question[:ASK_BACK_MAX]}")
        self.say(f"Answer it: {name} asks you something first. Enter answers it.")

    def answered_back(self, question, reply):
        self.box = None
        self.exchange.append((question, reply))
        self.app.orb.show(self.where(), f"Asking {asker.NAMES[self.backend]}")
        plat.activate(self.question, timeout=0.5)
        self.ask_cli()

    def cancelled_back(self):
        self.box = None
        self.end("Didn't answer: stopped at its question. Nothing was clicked.", note="stopped at the question back")

    def sent_off(self, _pasted):
        job, self.paste_job = self.paste_job, None
        if job is None or not job.complete:
            return self.end(f"Didn't send the question: {self.app.status.get()}", alert=True,
                            note="the send to the chat didn't go through")
        self.chat = job.window
        first = self.thumb(self.grab_chat())
        if first is None:
            return
        self.wait = answer.ReplyWait(first)
        self.deadline = time.monotonic() + self.app.answer_wait_s
        self.later(GRAB_EVERY_MS, self.tick)

    # -- 5: the wait for the reply --

    def grab_chat(self):
        """A picture of the chat window, or None after ending the run when it's gone."""
        live = plat.window_info(self.chat["id"])
        if live is None:
            self.end("The chat window closed before it answered.", alert=True, note="the chat window closed")
            return None
        try:
            return plat.grab_window(live)
        except core.WindowNotDrawn:
            rect = tuple(live["rect"])
            with self.app.orb.hidden(rect):
                return plat.grab(rect)

    @staticmethod
    def thumb(img):
        return None if img is None else core.thumbnail(img, answer.ReplyWait.THUMB)

    def tick(self):
        left = self.deadline - time.monotonic()
        if left <= 0:
            wait = self.wait
            return self.end(answer.gave_up(self.texts, self.code, round(self.app.answer_wait_s), wait.moved), alert=True,
                            note=f"no answer: changed {wait.moved}, reads {self.reads}, last parse "
                                 f"{'some' if wait.parsed else 'none'}")
        self.say(f"Answer it: waiting for the chat's answer, {round(self.app.answer_wait_s - left)} s."
                 + self.stop_words(), short=f"Waiting for {self._chat_short_name()}")
        img = self.grab_chat()
        if img is None:
            return
        pic = self.thumb(img)
        if not self.wait.see(pic):
            return self.later(GRAB_EVERY_MS, self.tick)
        boxes = tuple(m["number"] for m in self.marks if m["kind"] == "text")
        self.reads += 1

        def read():
            lines = core.ocr_lines(plat.ocr_words(img))
            return lines, answer.parse_reply(lines, self.code, boxes, count=len(self.marks))
        self.work(read, lambda found: self.replied(pic, *found))

    def replied(self, pic, lines, parsed):
        self.texts = [text for _top, _left, text in lines]
        got = self.wait.read(pic, parsed)
        if got is None:
            return self.later(GRAB_EVERY_MS, self.tick)
        self.chosen(got)

    def chosen(self, got, who="The chat"):
        """A checked answer exists from here on, whoever gave it (the chat window or a CLI): check it
        against what was numbered, then wait for quiet and bring the question back to check it."""
        self.app.trace["answer_got"] = dict(got)  # for the self-test and the probes, never logged
        log.info(f"answer: {'the chat' if who == 'The chat' else self.backend} picked {got['numbers']}"
                 f"{' with text to type' if got['text'] is not None else ''}")
        why = answer.check(got, self.marks, who=who)
        if why:
            return self.end(why, alert=True, note="the pick didn't fit the numbered choices")
        self.got = got
        named = "the chat" if who == "The chat" else who
        self.say(f"Answer it: {named} picked {', '.join(str(n) for n in got['numbers'])}. Checking the question...",
                 short="Checking the question")
        self.quiet_by = time.monotonic() + QUIET_WAIT_S
        # still before the question comes forward: keys someone is typing must not land in it
        self.when_quiet(lambda: self.forward(self.recheck))

    # -- 6: the question again, checked before anything is clicked --

    def when_quiet(self, then, again=None, waited=False):
        """then(), once no one has touched the keyboard or mouse for QUIET_S; again() instead when
        it had to wait, or someone touched them since self.read_at (what was read may have
        scrolled since). The run ends when that hasn't settled by self.quiet_by."""
        app = self.app
        idle, now, injected = app.idle(), time.monotonic(), plat.last_injected()
        busy = plat.modifiers_down() or plat.buttons_down() or not core.person_idle(idle, now, QUIET_S, injected)
        if not busy:
            # input while the page was being read (a scroll, say) makes what was read stale too
            stale = waited or (self.read_at is not None and core.person_touched(idle, now, self.read_at, injected))
            if not stale or again is None:
                return then()
            if now < self.quiet_by:
                return again()
        elif now < self.quiet_by:
            self.say("Answer it: waiting for the keyboard and mouse to be still...")
            return self.later(250, lambda: self.when_quiet(then, again, waited=True))
        self.end("You were using the keyboard or mouse, so it didn't click." + self.stop_words("to try again"),
                 alert=True, note="the keyboard or mouse was in use")

    def recheck(self):
        live = plat.window_info(self.question["id"])
        if live is None:
            self.page_changed = True
            return self.end("The question's window closed while it was being answered. Nothing was clicked.", alert=True, note="the question's window closed")
        if core.normalize_title(live.get("title")) != core.normalize_title(self.question.get("title")):
            self.page_changed = True
            return self.end("The question's window changed while it was being answered (another page or tab). "
                            "Nothing was clicked.", alert=True, note="the question's window changed")
        self.question = live
        self.later(HIDE_MS if self.hide() else 0, self.recheck_picture)

    def recheck_picture(self):
        self.read_at = time.monotonic()
        self.area = self.where()
        now = self.grab(self.area)
        # both pictures are placed where the marks were read, even if their window moved since
        before, after = (answer.without_boxes(img, self.marks, self.sent_origin, self.scale) for img in (self.sent, now))
        moved = core.picture_change(before, after, SAME_THUMB)
        rows, counted = self.rows_changed(before, after)
        whole_area = self.app.settings()["answer"]["recheck"] == "area"
        log.info(f"answer: the question's picture changed {moved:.4f} (limit {SAME_PICTURE}"
                 f"{'' if whole_area else ', then its words'}), its {counted} picked row(s) {rows:.4f} "
                 f"(limit {SAME_ROW})")
        if rows > SAME_ROW:
            self.page_changed = True
            return self.end(CHANGED, alert=True, note="the rows of the picked choices changed")
        if moved > SAME_PICTURE:
            if whole_area:
                self.page_changed = True
                return self.end(CHANGED + CHANGED_ELSEWHERE, alert=True, note="the question's picture changed")
            # answer.recheck "choices": a timer or a bar may move, another question's words may not
            return self.work(lambda: self.same_words(before, after), self.words_checked)
        self.picture_checked()

    def picture_checked(self):
        if not self.tree:
            self.fresh = self.marks
            return self.when_quiet(self.act_start, again=self.recheck_picture)
        self.work(self.reader(), self.reread)

    @staticmethod
    def same_words(before, after):
        """On the worker: (whether OCR reads the same words in both pictures, as answer.words_key
        compares them; how many words one has and the other hasn't). With no text reader it raises,
        and the run ends saying so (guarded), with nothing clicked."""
        keys = [Counter(answer.words_key(text for _top, _left, text in core.ocr_lines(plat.ocr_words(img))))
                for img in (before, after)]
        return keys[0] == keys[1], sum(((keys[0] - keys[1]) + (keys[1] - keys[0])).values())

    def words_checked(self, found):
        same, differ = found
        log.info(f"answer: the words read the same: {same} ({differ} differ)")  # a count, never the words
        if not same:
            self.page_changed = True
            return self.end(CHANGED, alert=True, note="the question's words changed")
        self.picture_checked()

    def rows_changed(self, before, after):
        """(the most any picked choice's row changed between the picture sent and the one now, 0 to
        1; how many rows). 1 when the pictures aren't the same size or no row could be placed:
        unsure counts as changed."""
        if before.size != after.size:
            return 1.0, 0
        boxes = answer.choice_rows(self.marks, self.got["numbers"], self.sent_origin, self.scale, before.size)
        moved = [core.picture_change(before.crop(box), after.crop(box), SAME_THUMB) for box in boxes]
        return max(moved, default=1.0), len(boxes)

    def reread(self, found):
        controls, captcha = found
        if not controls:
            return self.end("Couldn't read the page's controls again, so nothing was clicked.", alert=True, note="the controls couldn't be read again")
        if answer.captcha_in(captcha, self.area):
            return self.end(answer.stop_reason([], self.area, True), alert=True, note="a CAPTCHA on the page")
        fresh = answer.in_area(controls, self.area)
        if not answer.same_controls(self.marks, fresh):
            self.page_changed = True
            return self.end(CHANGED, alert=True, note="the question's controls changed")
        # the positions from this read; the labels OCR filled in, carried over by order
        self.fresh = [dict(now, label=then["label"], name=answer.tree_name(then)) for now, then in zip(fresh, self.marks)]
        self.when_quiet(self.act_start, again=self.recheck_picture)

    # -- 7: act, each step checked just before it goes --

    def act_start(self):
        if plat.foreground_window() != self.question["id"] and not plat.activate(self.question):
            return self.end(f"{core.window_words(self.question)} wouldn't come to the front, so nothing was clicked.",
                            alert=True, note="the question's window wouldn't come to the front")
        self.say("Answer it: filling in the answer...", short="Filling in")
        by_number = {m["number"]: m for m in self.fresh}
        self.picked = [by_number[n] for n in dict.fromkeys(self.got["numbers"])]
        if any(m["kind"] == "many" for m in self.picked):  # the question's other boxes: clear the checked ones
            self.clear = [m for m in self.fresh if m["kind"] == "many" and m.get("state") is True
                          and m["number"] not in self.got["numbers"]]
        named = [m for m in self.picked if not (m["kind"] == "many" and m.get("state") is True)]
        self.steps = named + self.clear
        self.back = plat.cursor()
        self.acting_since = time.monotonic()
        self.act(0)

    def input_problem(self):
        """Why the next click or key mustn't go, or None: a key or button held, the question's
        window not in front, or someone using the keyboard or mouse since the clicks began."""
        if plat.modifiers_down() or plat.buttons_down():
            return "A key or mouse button was held down, so it stopped."
        if plat.foreground_window() != self.question["id"]:
            return "The question's window lost the front, so it stopped."
        if core.person_touched(self.app.idle(), time.monotonic(), self.acting_since, plat.last_injected()):
            return "You used the keyboard or mouse, so it stopped."
        return None

    def act(self, index):
        if index == len(self.steps):
            return self.later(CONFIRM_MS, self.confirm)
        why = self.input_problem()
        if why:
            return self.end(why + self.so_far(), alert=True, note="the front or the input changed before a click")
        mark = self.steps[index]
        if mark.get("read"):
            near = (mark["rect"][0] - NEAR, mark["rect"][1] - NEAR, mark["rect"][2] + NEAR, mark["rect"][3] + NEAR)
            band = (self.area[0], max(self.area[1], near[1]), self.area[2], min(self.area[3], near[3]))
            img = self.grab(self.area)

            def look_again():
                return answer.nearest_line(self.lines_in(img, band), mark["label"])

            def found(line):
                if line is None:
                    return self.end(f"Couldn't locate choice {mark['number']} again. "
                                    "Check the question and select the answer manually." + self.so_far(),
                                    alert=True, note=f"choice {mark['number']} not found again")
                why = self.input_problem()  # the read took a moment: anything since then stops it too
                if why:
                    return self.end(why + self.so_far(), alert=True, note="the front or the input changed after reading again")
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
        if self.app.settings()["answer"]["type_like"] == "human":
            for point in answer.pointer_path(plat.cursor(), (x, y), human=True)[:-1]:
                plat.move_pointer(*point)
        log.info(f"answer: click {mark['number']} ({mark['kind']}"
                 f"{', by OCR of the line at ' + str(tuple(mark['rect'])) if mark.get('read') else ''}) at {x}, {y}")
        if not plat.click(x, y, expect=self.question["id"]):
            under = plat.window_at(x, y)
            if under is None or under["id"] != self.question["id"]:
                why = f"Something covered {mark['number']} just before the click, so it didn't click."
            else:
                why = f"{plat.ui['os_name']} refused the click on {mark['number']}."
            return self.end(why + self.so_far(), alert=True, note="the click didn't land")
        self.done_steps.append(mark["number"])
        if mark["kind"] != "text":
            return self.later(CLICK_GAP_MS, lambda: self.act(index + 1))
        self.later(CLICK_GAP_MS, lambda: self.type_text(index))

    def type_text(self, index):
        """Into the box just clicked: select what's in it, then type the chat's text over it, one
        key at a time (no Enter, ever). A paste arrives as one event, which a page can see, so this
        never pastes. Each key is checked as the clicks are."""
        why = self.input_problem()
        if why:
            return self.end(why + " Nothing was typed.", alert=True, note="the front or the input changed before typing")
        if not plat.press_keys("cmd+a" if MAC else "ctrl+a", self.question):
            return self.end(f"{plat.ui['os_name']} refused the key press. Nothing was typed.", alert=True,
                            note="the select-all key was refused")
        human = self.app.settings()["answer"]["type_like"] == "human"
        self.typing = answer.keystrokes(self.got["text"], human=human, waits=self.app.type_waits)
        self.typed = True
        self.later(CLICK_GAP_MS, lambda: self.type_key(index, 0))

    def type_key(self, index, at):
        """One key of the answer, then the next after its own gap. A key the keyboard can't type is
        put in on its own; the rest go as keystrokes."""
        if at == len(self.typing):
            return self.later(PASTE_SETTLE_MS, lambda: self.act(index + 1))
        key, wait = self.typing[at]

        def press():
            problem = self.input_problem()
            if problem:
                return self.end(problem + " Nothing more was typed.", alert=True,
                                note="the front or the input changed while typing")
            if not plat.type_char(key, self.question):
                return self.end(f"{plat.ui['os_name']} refused a key. Nothing more was typed.", alert=True,
                                note="a key was refused while typing")
            self.type_key(index, at + 1)
        self.later(wait, press)

    # -- 8, 9: confirm, then Submit --

    def confirm(self):
        self.put_cursor_back(None)
        try:
            self.put_picture_back(None)
        except OSError:
            log.error(traceback.format_exc())
        if not self.tree:
            before, mark = self.near_before
            after = self.crop(self.grab(self.area), self.around(mark))
            if core.changed_fraction(core.thumbnail(before, 32), core.thumbnail(after, 32)) == 0:
                return self.end(f"Clicked {mark['number']}, but nothing changed there. Check it.", alert=True, note="nothing changed after the click")
            return self.done()
        self.work(self.reader(), self.confirmed)

    def confirmed(self, found):
        controls, captcha = found
        why = answer.confirm(self.got, self.picked, controls, cleared=self.clear)
        if why:
            return self.end(why, alert=True, note="the page didn't show the answer as chosen")
        self.done(controls, captcha)

    def done(self, controls=None, captcha=None):
        self.filled = True
        words = answer.done_words(self.got, self.picked, self.clear)
        note = f"done: {self.got['numbers']}"
        if self.got["text"] is not None:
            return self.end(f"{words} Check it and submit it yourself.", result="Answer typed", note=note + ", typed")
        if not self.app.settings()["answer"]["submit"]:
            return self.end(words, result="Answer selected", note=note)
        if not self.tree:
            return self.end(f"{words} Submit is pressed only where the page's controls can be read, so it "
                            "wasn't. Press it yourself.", alert=True, note=note + ", no Submit: no tree")
        if captcha:
            return self.end(f"{words} There's a CAPTCHA on the page, so Submit wasn't pressed.", alert=True,
                            note=note + ", no Submit: a CAPTCHA on the page")
        others = answer.outside(controls or [], self.area)
        if others:
            return self.end(f"{words} Submit wasn't pressed: the page has {others} more choice"
                            f"{'' if others == 1 else 's'} or box{'' if others == 1 else 'es'} outside what it copies, "
                            "maybe other questions. Press it yourself when they're done.", alert=True,
                            note=note + f", no Submit: {others} controls outside the area")
        button = answer.submit_button(controls or [])
        if button is None:
            return self.end(f"{words} Found no single Submit button, so none was pressed. Press it yourself.",
                            alert=True, note=note + ", no Submit: none or several")
        why = self.input_problem()
        if why:
            return self.end(f"{words} Submit wasn't pressed: {why[0].lower()}{why[1:]}", alert=True,
                            note=note + ", no Submit: input")
        x, y = answer.click_point(button)
        if not core.on_monitors((x, y), [self.question["rect"]]):
            return self.end(f"{words} The {button['label']} button is outside the window, so it wasn't pressed. "
                            "Press it yourself.", alert=True, note=note + ", no Submit: outside the window")
        if not plat.click(x, y, expect=self.question["id"]):
            return self.end(f"{words} Couldn't press {button['label']}: something covered it. Press it yourself.",
                            alert=True, note=note + ", no Submit: covered")
        # the press is only posted (a Mac's is handled later): the end can bring this app's window
        # back, so it waits, as every other click is waited after, or the window could take the press.
        # It's counted now, so a stop in the wait still says Submit went.
        self.submitted = button["label"]
        log.info(f"answer: pressed {button['label']} at {x}, {y}")
        self.later(CONFIRM_MS, lambda: self.end(f"{words} Pressed {button['label']}.", result="Answer entered",
                                                note=note + ", Submit pressed"))
