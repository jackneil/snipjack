# SnipJack

Copy part of your screen, a whole window or a whole screen with one key. Save it to a folder or paste it straight into another app.

![The Snip tab](docs/images/snip-tab.png)

## What it does

- **Pick what to copy once.** Drag over an area, click a window, or press S for a whole screen. It's copied right away and remembered.
- **Copy it again with a key.** One shortcut copies the same thing again whenever you want, with a quick flash to show what was taken.
- **Copy and save.** Keep a full-size PNG or JPEG in a folder you choose and put the same picture on the clipboard.
- **Copy a window even when it's covered.** A picked window is copied as itself, even while other windows are on top of it, and it's followed when it moves or changes size.
- **Paste it into a chosen spot.** Pick a spot in another app (a chat box, a document), and one shortcut copies, clicks that spot and pastes. Each paste is sent like a chat message, added under the last one like a document's next line, or just put in, and picking a spot in a well-known chat or document app picks the one that fits it.
- **Follows the window you paste into.** If it moves, grows, gets minimized, or is closed and opened again, the paste still finds it. If some other window is in front, nothing is pasted and it tells you why.
- **Copy the words as text.** Reads the words in what you picked and puts them on the clipboard as plain text, even text that's hard to see.
- **Watch for changes.** Save each change to a folder while you work, or send it to the paste spot.
- **Answer a question.** Sends a question on the screen to Claude Code, Codex, or a chat like ChatGPT, reads which choice it names, and clicks it (or types its answer) back in the question's window. Submit is pressed only if you turn that on.
- **A message with the paste.** Type a line to go in with the picture. `{time}` and `{date}` fill in when it's sent.
- **Advanced paste settings for the odd app.** The key that sends, keys to press before or after each paste, pasting the words instead of the picture, and more, out of the way until you need them. [What do you want it to do?](#what-do-you-want-it-to-do) lists which to set for what.
- **History.** Every copy is kept (the newest 50 unless you change it), so you can copy or paste an earlier one again.
- **Your own shortcuts.** Change any shortcut on the Shortcuts tab by pressing the keys you want.

## Download

- Windows installer: [SnipJack-Setup.exe](https://github.com/jackneil/snipjack/releases/latest/download/SnipJack-Setup.exe). It's signed by Jack Neil.
- Windows, no installer: [SnipJack-windows.zip](https://github.com/jackneil/snipjack/releases/latest/download/SnipJack-windows.zip). Unzip it anywhere and run `SnipJack.exe`.
- Mac: [SnipJack-mac.dmg](https://github.com/jackneil/snipjack/releases/latest/download/SnipJack-mac.dmg). Open it and drag SnipJack to Applications. It's signed and notarized by Apple.

It needs Windows 10 or 11 (64-bit), or macOS 12 or later on a Mac with Apple silicon.

SnipJack used to be called Jacked Magic Snipper. Install SnipJack over it: the Windows installer upgrades it where it is, takes away the old Start menu entry, and keeps it starting when you sign in if it did before. The first start moves your settings, keyboard shortcuts and clip history over.

The Windows installer is for you alone, so it never asks for an administrator. It adds a Start menu entry, and it can add a desktop shortcut and start the app when you sign in. You can turn that on or off later under Settings, Start when I sign in. To remove the app, use Settings, Apps, Installed apps in Windows. It asks before it deletes your settings and clip history.

## Picking what to copy

Press Ctrl+Alt+A (Control+Option+A on a Mac), or click Pick on the Snip tab. The screen freezes and dims slightly so the bright cutout under the mouse stands out, with a rounded hint bar near the top of each monitor (and a faint dashed outline where the previous pick was):

- **Drag over an area** to copy that part of the screen, with a live pixel size label beside the cursor.
- **Click a window** to copy the whole window. As you move the mouse, the window under it lights up and is outlined in red with its name.
- **Click where there's no window** (the desktop), or **press S**, to copy that whole screen; hovering over the desktop outlines that monitor with its size.
- **Esc or a right-click** cancels and keeps what you had. (An accidental tiny drag resets without closing the picker.)

![Picking a window: the window under the mouse is outlined and named](docs/images/picker.png)

Whatever you pick is copied to the clipboard at once, kept in the history, and remembered for next time, even after a restart.

**A window** is copied as its app draws it, so other windows on top of it don't get in the picture, and neither does anything of SnipJack's own. It's followed by itself: moved, resized, or with a new title (a browser's title changes with its tab), it's still the same window. If it's closed and opened again with the same title, it's found again. While it's minimized, hidden away (to the tray, say) or on another desktop, nothing can be copied, and it says so. A few apps draw their window only on the screen; such a window is copied from the screen when nothing covers it, and otherwise it tells you to bring it to the front. On a Mac, an app can stop drawing its window while that window is completely covered, and Chrome does: copies of such a window stop changing until it's uncovered.

**A screen** is remembered by where its top-left corner is, so it's found again after the main screen's resolution changes. If no screen starts there any more (unplugged, or moved in the display settings), it says so, and you pick it again.

**An area** stays where you drew it, whatever window is there.

Copying never changes anything on the screen, and a web page you copy can't tell: the picture comes from the system, the way a screenshot does, and the page gets no event for it. On Windows, copying a whole window asks its app to draw it, the same request the app gets whenever its window needs drawing again. If that app isn't answering, SnipJack doesn't wait on it: it copies the window from the screen when nothing covers it, and otherwise says so.

If SnipJack moves an open panel out of the way, it brings it back when the action ends the way it was, including when you use a shortcut: on top if it was on top, behind your other windows if it was behind them. When Answer it, a copy or a paste stops partway, a shut panel stays shut and the reason shows beside the question or in a note by the menu. During a watch it can stay hidden until you stop watching.

## The Snip tab

The first time you open SnipJack, **First steps** is at the top right: pick something, copy it again with its shortcut, and pick a paste spot if you want one. Each step ticks itself off when you do it, and after the last one the picture of your screens takes its place. **Skip** puts it away sooner, and **Show first steps** under Settings brings it back.

- **1, Copy from:** what it copies (an area's size and place, the window, or the screen) and the Pick button.
- **2, Paste into:** the paste spot's app and window, and the Pick paste spot button. Click the spot where pastes should go: a chat box, a field, a document. As you move the mouse over windows, a blue crosshair and hint badge show the target window, whether it will switch **Each paste** for that app, or warn if a window floats or is the same window as Copy from. On a Mac, a window that floats over the others (a palette, a launcher) can't be a paste spot, and it says so.
- **The picture of your screens:** what it copies as a red box and the paste spot as a blue ring. Click the picture or **Show what's picked** to outline them on the real screens for a few seconds without blocking hotkeys or clicks; click **Show what's picked** (or the picture) again, or press Esc in the window, to clear them sooner.
- **Message to send with it:** an optional line that goes in with the picture, as text. `{time}` and `{date}` fill in when it's sent.
- **Each paste:** what happens to each paste (see Pasting), with an **Advanced...** link on the right to open Advanced paste settings:
  - **Send it** (to start with): the picture, the message, then Enter, like sending a chat message.
  - **Add it under the last one:** for a document. It goes to the end, pastes the picture, puts the message on the line under it, and starts a new line, so the next paste goes under this one.
  - **Just put it in:** the picture and the message, and no key after.

  Picking a paste spot sets this from its app: a document (Word, OneNote, Google Docs, Notes, TextEdit, Pages) gets Add it under the last one, and a chat (Slack, Teams, Discord, Messages, WhatsApp, Telegram, Signal, ChatGPT, Claude, and Messenger in a browser) gets Send it. Any other app, or a spot picked again in the same kind of app (a chat after a chat), keeps what was set. The line at the bottom says when it set it. When an advanced paste setting changes what a paste does, a clickable summary line under the choice opens Advanced paste settings.
- **Save to** shows the folder for saved pictures. Choose the format and what Watch should do under **On change**.
- **3, Copy and paste now** pastes the way Each paste says. **Copy and save** copies and writes a file. You can skip the paste spot when saving.
- **Copy again, Copy as text, Watch for changes, Answer it** each show their shortcut. **Stop watching** turns green and **Stop answering** turns blue while active. A green light beside the count shows when Watch is running.
- **Answer it options...:** shows a one-line summary of the current setup beside the button (Claude, Codex, or Chat window, whether it asks before each run, Submit on or off, and Timers allowed when it lets a countdown move). In its window you pick what Answer it asks (each marked Found, Not signed in or Not installed), a saved instruction, whether to ask what to do before each run (off to start with), About me, whether it presses Submit after a choice (off to start with), how it types an answer, and whether it lets a countdown or a progress bar move (see [Answer it](#answer-it)).

The dark line at the bottom of the window shows `Ready` when idle, or a colored status dot beside what the last action did or why it didn't.

## Saving pictures

On the Snip tab, click **Choose folder...** or use the default `Pictures/SnipJack` in your home folder. Choose **PNG** for sharp text or **JPEG** for smaller photos. Click **Copy and save** or press **Ctrl+Alt+S** (**Control+Option+S** on a Mac). If you haven't picked anything yet, the picker opens first.

Each press copies a fresh picture and saves it at full size. **Open folder** shows the files. Names include the date and time, like `SnipJack 2026-12-05 14-05-00.png`. A second picture in the same second gets ` (2)` before the extension. Files stay there even if you turn off or clear clip history.

To keep a record as the screen changes, choose **On change → Save to folder** and click **Watch and save**. Use **Copy and save** for an immediate snapshot before or during a watch.

## Pasting

Copy and paste now (Ctrl+Alt+V) goes in this order:

1. It copies what you picked, puts it on the clipboard and in the history. When the words are pasted (an advanced setting), it reads them first.
2. It finds the paste spot's window wherever it went, brings it to the front, and follows the spot to where it is in the window now.
3. It checks that the spot is on a screen and that the window is what's under it, then clicks it. (With Keep my cursor on, it doesn't click.)
4. It pastes, the way Each paste says:
   - **Send it:** the picture, then the message, then Enter after the wait (1 second to start with).
   - **Add it under the last one:** the key that goes to the end of a document (Ctrl+End on Windows; Command+Down on a Mac, Command+End in Word), the picture, Shift+Enter, the message, then Enter for a new line.
   - **Just put it in:** the picture, then the message.
5. It puts the mouse back where it was, and the picture back on the clipboard.

Before each keystroke, the window must still have the keyboard, no key or mouse button may be held, and the clipboard must still hold this paste. If anything else happens, it stops there and the line at the bottom says what went in and what was skipped. Nothing that can send (Enter, or Ctrl+Enter and the like) is ever pressed before the paste, and it never presses Enter in a window that didn't get the paste. A new line inside a paste is Shift+Enter, which starts a line in a chat box instead of sending.

## What do you want it to do?

Each job below says what to set: the Each paste choice on the Snip tab, and any advanced paste settings (Settings tab, Advanced). Pick the paste spot first, then set Each paste: picking a spot in a chat or document app can set Each paste from that app. "Tested" names where it was tried for real, pasting into that app; anything else is untested there.

| To do this | Set this | Tested |
| --- | --- | --- |
| Keep a log of pictures in a document, each under the last, with the time | Each paste: Add it under the last one. Message: `{time}`. Then Copy and paste now, or Watch for changes. | Word and Google Docs on Windows; Word, TextEdit and Google Docs on a Mac |
| Send a picture to a chat when something on the screen changes | Each paste: Send it. Pick the chat's message box as the paste spot, then Watch for changes. | The self-test's own window |
| Send in a chat where Enter only starts a new line | Each paste: Send it. Advanced, Send with: Ctrl+Enter (Command+Enter on a Mac), whatever the chat sends with. | The self-test's own window |
| Put each picture on a new PowerPoint slide | Pick the paste spot on the slide itself (not the list of slides). Each paste: Just put it in. Advanced, Before each paste, press: Ctrl+M. | PowerPoint on Windows |
| Log a number from the screen down an Excel column | Pick the paste spot in the Excel window, then click the first empty cell. Each paste: Send it (Enter moves down a row). Advanced: Paste: the words in it; Keep my cursor on; Wait before sending: 0. No message (in Excel, Shift+Enter moves up a cell). | Excel on Windows |
| Paste into an app that takes only text (Notepad, a plain text box) | Advanced, Paste: the words in it. Each paste: Just put it in. | The self-test's own window |
| Paste where the cursor already is in a document, not at a spot | Advanced, Keep my cursor on. Each paste: Just put it in. | Word on Windows |
| Paste without leaving the window you're working in | Advanced, Go back to the window I was in after a paste on. (Watch always does.) | The self-test's own window |
| Smaller pictures, for a chat or a narrow page | Advanced, Make pictures at most: the width in pixels. | Not tested in an app |
| The picture and its words together | Advanced, Paste: both. | Not tested in an app |

Two things to know:

- **Send it in a document puts every picture on the same line.** The click lands on the same place each time, which in Word is the first line once a picture is there. Add it under the last one goes to the end first.
- **A terminal runs what's pasted when Enter goes in.** For a terminal or a command box, use Just put it in, never Send it.

## Copy as text

Copy as text (Ctrl+Alt+T) reads the words in what you picked and puts them on the clipboard as plain text. It also reads text that's hard to see: faint or tiny text, colored text on a background of the same brightness, and text behind a see-through layer, under a watermark or over a picture. It reads what's on the screen, so a page that blocks selecting or copying its text can't stop it, and a picked window is read even while it's covered. The cleanup it does to read hard text works on its own copy, never on your screen.

Text blurred until the letters run together can't be read back, and on Windows neither can text with a line struck through it. The words are kept in the history with the picture.

## Watching for changes

Watch (Ctrl+Alt+W) uses the first picture as a starting point. It checks every few seconds and acts once a change holds for one more look. Choose what happens under **On change** on the Snip tab.

- **Save to folder** saves a new picture for each change. You can keep typing. Watch leaves your clipboard alone and needs no paste spot. If it can't save a file, it stops and tells you why.
- **Paste** sends the change to your paste spot. This is the default.

Both modes use the same timing, change threshold and limit in Settings. They pause while the screen is locked or SnipJack covers the area. Switching modes, or changing the folder or format during a file watch, stops the watch. Press the shortcut again to start with the new settings.

Watch sends only when it's safe to:

- It won't start without something to copy, a paste spot, and the window it pastes into open. It won't watch a window it also pastes into, or a whole screen the window it pastes into is on (so on a computer with one screen, watch an area or a window, not the whole screen).
- While the window it pastes into, or SnipJack's own window, covers a watched area, it pauses instead of sending a picture of itself. So does a watched screen while the window it pastes into is moved onto it. A watched window is copied as itself, so other windows over it don't matter, except on a Mac with an app that stops drawing a covered window, like Chrome: there Watch sees no change until the window is uncovered.
- It waits until you've left the keyboard and mouse alone for a few seconds, and leaves out the key that sends (Enter, to start with) if you touch them during a send. With Add it under the last one, its Enter only starts the next line, so that one still goes in.
- Afterwards it puts back on top the window that showed a watched area, and gives the keyboard back to the window you were in.
- It waits at least the time you set between sends. A change in that time goes out, once, when the wait is over.
- While a watched window is minimized or its app isn't answering, or the screen is locked, it pauses, and goes on when it can see again.

It stops, and says why, when the window it pastes into closes or its title changes (a chat that renames itself right after a send is fine), when the window it watches closes, after 100 sends (change that under Settings, Stop after), and when you pick something new to copy or a new paste spot. While it watches, the tray icon (the menu bar icon on a Mac) gets a red dot and a small on-screen pill beside what's watched shows Watching, the sent count, or Paused (click the pill to stop watching). If Watch stops unexpectedly while the main window is shut, the pill stays up with the reason until clicked.

## Answer it

Answer it (Ctrl+Alt+Shift+Q) answers one question on the screen. It asks Claude or Codex on your computer, signed in as you, or else a chat you keep open in a browser, like ChatGPT. Either way, pick the question's window, or an area around one question, as what to copy.

### Asking Claude or Codex

When Claude Code (`claude`) or Codex (`codex`) is installed and signed in, Answer it asks it in the background, with no window and no paste spot. With both installed it asks Claude; pick one under **Answer it options...** on the Snip tab. Install either with its own installer and sign in once in a terminal (`claude`, or `codex login`). On Windows an npm-only install isn't run, since it needs a shell: install the native one. Then each press:

1. Outlines the picked area or window on the screen with a blue frame and a small pill by it (Reading the question, Asking Claude, Sending to chat, Waiting for the chat, Filling in). After 3 seconds, the pill shows elapsed seconds, and hovering highlights a close mark; click the pill, or press the shortcut again, to stop.
2. Uses your saved instruction from **Answer it options...** right away (or Answer the question when blank). Turn on **Ask what to do before each run** there if you'd rather type per question in a small labeled card beside it (Right arrow or Tab takes the grey suggestion, Up/Down cycles recent instructions, **Ask** or Enter asks, Esc cancels).
3. Finds the question's choices and the boxes to type in, and numbers them, as for a chat (below). If the CLI needs one clarification, a small card asks back once; Enter answers it and Esc stops. If it asks a second time, it stops and shows the question.
4. Checks the reply and fills in the answer the same way as for a chat (steps 4 to 6 below). A card shows which answer was selected.

What goes out: the numbered picture of the question, your instruction and About me (from Answer it options), to Anthropic or OpenAI under your own account. Nothing else is sent. Neither can use a tool: Claude runs with its tools, its MCP servers and your CLAUDE.md off, Codex read-only with every tool feature off, and a call that starts a tool anyway is stopped on the spot, so words on a page can only change the answer. Codex always reads your own `~/.codex/AGENTS.md`, which SnipJack leaves alone. Only your plan is used: API keys are kept from them, and a CLI signed in with an API key isn't asked at all (Answer it options says so). Each question gets 30 seconds. The log records only which one it asked, the model, the seconds and how it ended, never the question, your words or the reply.

### Asking a chat window

Choose The chat window I picked under Answer it options, or install neither CLI. Set it up once: the chat's message box is the paste spot. Keep the chat in a window of its own, not a tab beside the question. When the paste spot isn't ChatGPT or Claude, it asks before sending, since it presses Enter there. Then each press:

1. Finds the question's choices and the boxes to type in. In a web page it reads them from the page itself; where it can't, and what it copies is an area, each line of words it reads becomes a choice to pick one of (never a line that's only a button's word, like Submit or Pay). Password boxes are never filled in.
2. Sends the chat a picture of the question with a blue number beside each choice, and a message that asks it to end its reply with one line: a short code, the number, a bar and the choice's words, like `k7qx 3 | Strongly agree`. For several choices it's `k7qx 1, 4 | Red, Blue`, and for a box to type in, `k7qx 5: the text k7qx`.
3. Waits up to 2 minutes for that line, reading the chat's window, so the line must be in view there. You can use the mouse and keyboard while it waits; before it brings the question back, it waits for them to be still.
4. Checks the line before it does anything: the number must be there, and the words must name that choice better than any other, so a misread number never clicks the choice beside it.
5. Brings the question back to the front, checks it's still the same question, and clicks the choice (or each box it names, clearing any other box in the question that was checked), or types the text into the box, one key at a time. A paste arrives all at once, which a page can see, so it never pastes an answer. It never presses Enter.
6. Reads the page again to check the choice shows as chosen.

If SnipJack can't finish, the card stays on screen with the reason. If it checked a choice against the original question, the card includes the number and label, highlights the suggested choices in amber when the page is still the same, and offers **Copy** (and **Try again** when a temporary interruption stopped it) so you can finish cleanly. If the page changed, check the original suggestion against the current question first. Click the card to dismiss it. Starting another capture also clears it.

### Submit, and when it stops

**Submit is off to start with.** With Press Submit after a choice on (in Answer it options), it presses the page's Submit button after a choice, but only when the page has exactly one button named Submit, Next, Continue, Done or Finish, and no choices or boxes outside what it copies (so it never sends a form with other questions unanswered). It never presses Submit after a typed answer: check what it typed, then submit it yourself.

**Typing is quick to start with.** Under When it types an answer, Like a person typing adds the pauses and the odd corrected key a page sees from someone at a keyboard. Quick keystrokes is the same keys, just faster.

**It checks everything it copies to start with.** Before it clicks, the question has to look the same as when it was asked, or it stops. A page with a countdown timer or a progress bar never does. Turn on Let a countdown or a progress bar move (in Answer it options, on the Snip tab) to answer that page: numbers, colors and pictures may change, but it still stops when the words in what it copies change (read again from the screen, in any order) or the rows of the choices it clicks change. So a page that moved on to another question stops it, unless the new question uses exactly the same words, numbers and a timer's units (1m 5s) aside. A question that shows only a new picture with the same words doesn't stop it, so leave this off for a quiz like that.

It stops, says why, and clicks nothing when:

- what it copies is a whole screen, or the chat's window is over the question or holds it in another tab;
- there's a CAPTCHA, or a check that you're a person, in what it copies (it doesn't answer those);
- it finds no choices, more than 30, or the choices of more than one question;
- a choice is cut off at the edge of what it copies;
- the chat's line doesn't fit the numbered choices, or doesn't come in 2 minutes;
- Claude or Codex isn't signed in, doesn't answer in 30 seconds, gives an answer that doesn't fit the numbered choices, or asks a second question;
- the question changed or closed while the chat answered (anywhere in what it copies; with Let a countdown or a progress bar move turned on, in its words or the rows it would click);
- you're using the mouse or keyboard when it's about to click (it waits up to 10 seconds for them to be still).

Press Ctrl+Alt+Shift+Q again, or Stop answering in the tray menu, to stop it at any step. Anything that needs you, like Submit it didn't press, beeps and stays in a card beside the question until you click it (or, when it stopped before reading the question, shows in a note by the menu); the window comes back only if it was open. While it runs, Copy and paste now and Watch for changes don't start, and it doesn't start while a watch is on. When asking a chat window, the clipboard holds the numbered picture afterwards, as after any paste.

It's for forms and checklists you'd fill in yourself. It checks that it did what the chat said, not that the chat was right. Tested with Chrome and with SnipJack's own test windows on Windows and macOS.

## Clip history

![The clip history window](docs/images/clip-history.png)

History keeps copies, pastes and changes saved or sent by Watch. The History tab shows how many there are and the newest few (marked `· Text` when saved text exists). Click a recent clip to copy it right away, or click Open clip history to see them all.

The clip history window shows each clip with the time it was taken (and a **Copy text** link when text was saved from Copy as text or a text paste), three buttons (**Copy** puts it back on the clipboard, **Paste to spot** pastes it into the paste spot the way Copy and paste now does, and **Delete** removes it), plus a status line at the bottom. Click a clip thumbnail to open a larger preview with selectable saved text, press **Open folder** to open the clips folder, **Clear all** to delete them all after asking, or press Esc to close the window.

It works from the keyboard too. The arrow keys, Page Up, Page Down, Home and End move from clip to clip, Tab moves through a clip's picture and buttons and on to the next clip, and Space or Enter presses the one with the ring. After a Delete you're on the clip that took its place.

![The History tab](docs/images/history-tab.png)

## Shortcuts

![The Shortcuts tab](docs/images/shortcuts-tab.png)

These work from any app.

| What it does | Windows | Mac |
| --- | --- | --- |
| Pick what to copy | Ctrl+Alt+A | Control+Option+A |
| Copy again | Ctrl+Alt+C | Control+Option+C |
| Copy and save | Ctrl+Alt+S | Control+Option+S |
| Copy and paste now | Ctrl+Alt+V | Control+Option+V |
| Copy as text | Ctrl+Alt+T | Control+Option+T |
| Watch for changes | Ctrl+Alt+W | Control+Option+W |
| Answer it | Ctrl+Alt+Shift+Q | Control+Option+Shift+Q |
| Open the window | Ctrl+Alt+P | Control+Option+P |

For a Corsair G key on Windows, use **iCUE > your keyboard > Key Assignments > + > Keystroke**. Select the G key and enter the shortcut shown for the action in SnipJack. Keep that iCUE profile active.

To change one, click it or its Change button on the Shortcuts tab and press the new keys, holding Ctrl, Alt or Win (Control, Option or Command on a Mac). On Windows, if another SnipJack action already uses those keys, SnipJack asks whether to move them. Choose Yes, then press a replacement for the other action. Press the first action's old shortcut to swap them, or Esc to keep both unchanged. If another app holds a shortcut, SnipJack keeps the old one. If a shortcut can't be claimed when the app starts, a line on the window says which.

## Settings

![The Settings tab](docs/images/settings-tab.png)

| Setting | What it does | Starts at |
| --- | --- | --- |
| Watching for changes: Look at it every | How often Watch looks, in seconds (1 or more). | 5 seconds |
| Watching for changes: Wait at least | The shortest time between saves or sends, in seconds (5 or more). | 30 seconds |
| Watching for changes: Capture when | How much has to change, in percent (0.1 to 100). | 2 percent |
| Watching for changes: Stop after | Watch stops by itself after this many saves or sends. | 100 |
| Clip history: Keep a history of clips | Keep copies, pastes and changes saved or sent by Watch. | On |
| Clip history: Keep the newest | How many clips to keep (1 to 1000). Keeping fewer than you have asks before it deletes the oldest. | 50 clips |
| This app: Start when I sign in | Start SnipJack when you sign in to your computer. | Off |
| This app: Check for new versions | Once a day, ask GitHub whether a newer version is out. | On |

Check for updates asks right then and says what it found on the line under the button. The version is at the bottom of the tab.

### Advanced paste settings

![The Advanced paste settings window](docs/images/advanced-paste.png)

Under Settings, Advanced, or **Advanced...** beside Each paste on the Snip tab, the Advanced paste settings window holds settings most people never need. They change what each paste does, on top of the Each paste choice on the Snip tab, and every one saves as you change it (Esc closes the window). When any of them changes what a paste does, the clickable line under Each paste on the Snip tab says so. Reset advanced settings puts them all back (it keeps the Each paste choice).

| Setting | What it does | Starts at |
| --- | --- | --- |
| Wait before sending | For Send it: how long after the paste it presses the key that sends, in seconds (0 to 60). A chat that takes a moment to load a picture needs this. | 1 second |
| Send with | For Send it: the key that sends. Click Change and press it, with any keys you hold for it, like Ctrl+Enter for a chat where Enter only starts a new line. | Enter |
| Before each paste, press | Up to 4 keys to press after the click and before the paste. Click Add a key and press one; Clear takes them all away. Enter (and Ctrl+Enter and the like) can't go here: in a chat box it would send whatever's already typed there. Shift+Enter can. | Nothing |
| After it, press | Up to 4 keys to press after the paste and the message, before the key that sends. | Nothing |
| Paste | The picture; the words in it (what Copy as text reads), as text; or both, the words on the line under the picture. If no words can be read, nothing is pasted, and the line at the bottom says so. | The picture |
| The message goes | Where it fits the choice (right after the picture for Send it and Just put it in, on the line under it for Add it under the last one), right after the picture, on the line under it, or on the line above it. A new line here is Shift+Enter, which doesn't send in a chat box. | Where it fits the choice |
| Make pictures at most | The widest a pasted picture can be, in pixels (100 or more, so a smaller number counts as 100; 0 for any width). It's made smaller to fit, the same shape. The clip history keeps the whole picture. | Any width |
| Keep my cursor | Don't click the paste spot: bring its window forward and paste wherever its typing cursor already is. The paste spot only says which window. | Off |
| Go back to the window I was in after a paste | After a paste from a shortcut, give the keyboard back to the window you were in, the way Watch does after each send. | Off |

Everything you pick and set is kept in `settings.json` in the data folder (see Privacy). The app writes that file itself, so change settings in the app. [The settings file](#the-settings-file) lists the settings in it.

## The settings file

`settings.json` in the data folder holds everything you pick and set. The app writes it whole each time something changes, so change settings in the app: an edit made while it runs is written over. This table is for reading it, or for an assistant working out what's set. A key it doesn't list is the app's own note to itself.

| Key | What it is | On screen |
| --- | --- | --- |
| `version` | The file's layout: 3 since 1.3.0. The app reads an older file the new way and writes it in the new layout the next time it saves (until then it can still hold `enter` and `delay`, which became `paste.kind` and `paste.wait`). | |
| `source` | What it copies: `{"kind": "area"}` (the box), `{"kind": "window", "window": {...}}` or `{"kind": "screen", "screen": {"rect": [left, top, right, bottom]}}`. | Snip tab, 1 |
| `box` | The area, `[left, top, right, bottom]` in screen pixels (points on a Mac). | Snip tab, 1 |
| `spot`, `target` | The paste spot `{"x", "y"}` and the window it's in (its app, class and title, and where it was). | Snip tab, 2 |
| `message` | The message to send with it; `{time}` and `{date}` fill in when it's sent. | Snip tab |
| `paste.kind` | `"send"` (Send it), `"under"` (Add it under the last one) or `"plain"` (Just put it in). | Snip tab, Each paste |
| `paste.wait` | Seconds before the key that sends, 0 to 60. | Advanced, Wait before sending |
| `paste.send_key` | The key that sends, like `"enter"` or `"ctrl+enter"`. | Advanced, Send with |
| `paste.before`, `paste.after` | Lists of up to 4 keys, like `["ctrl+m"]`. | Advanced, Before each paste, After it |
| `paste.what` | `"picture"`, `"words"` or `"both"`. | Advanced, Paste |
| `paste.message_at` | `"auto"` (where it fits the choice), `"after"`, `"under"` or `"above"`. | Advanced, The message goes |
| `paste.max_width` | The widest a pasted picture can be, in pixels, or `null` for any width. | Advanced, Make pictures at most |
| `paste.keep_cursor`, `paste.go_back` | `true` or `false`. | Advanced, Keep my cursor; Go back |
| `hotkeys` | Each action's shortcut, like `"ctrl+alt+v"` (`pick`, `again`, `paste`, `panel`, `text`, `watch`, `answer`, `save`). | Shortcuts tab |
| `files.folder`, `files.format`, `files.watch` | Folder (empty uses Pictures/SnipJack), `PNG` or `JPEG`, and whether Watch saves changes to files. | Snip tab, Save to, Format, On change |
| `answer.submit` | Answer it presses Submit after a choice: `true` or `false`. | Answer it options, Press Submit after a choice |
| `answer.type_like` | How a typed answer goes in: `"fast"` (quick keystrokes) or `"human"` (like a person typing). | Answer it options, When it types an answer |
| `answer.recheck` | What has to stay the same before Answer it clicks: `"area"` (anything in what it copies) or `"choices"` (its words and the rows of the choices it clicks, for a page with a timer). | Answer it options, Let a countdown or a progress bar move |
| `answer.backend` | What Answer it asks: `"auto"` (Claude if it's here, else Codex, else the chat), `"claude"`, `"codex"` or `"chat"`. | Answer it options, Ask with |
| `answer.about` | About me: up to 1000 characters sent with each question to Claude or Codex. | Answer it options, About me |
| `answer.recent` | The last instruction used on each site, for the box's grey words (the newest 20 sites). | The instruction box |
| `history.on`, `history.keep` | Keep a history of clips; how many. | Settings, Clip history |
| `watch.interval`, `watch.cooldown`, `watch.threshold`, `watch.max_sends` | Seconds between looks, seconds between captures, how much has to change (0.02 is 2 percent), and saves or sends before it stops. | Settings, Watching for changes |
| `updates.check` | Ask GitHub once a day for a newer version. (The rest of `updates` is the app's own notes.) | Settings, Check for new versions |
| `autostart` | Start when you sign in. | Settings, Start when I sign in |

## The tray icon and its menu

On Windows, SnipJack sits in the tray at the bottom right; clicking its icon opens the window. On a Mac it lives in the menu bar only, with no Dock icon. Its menu has:

- Open SnipJack, Show what's picked
- Copy and paste now, Copy and save, Copy again, Copy as text, Watch for changes or Watch and save (Stop watching while it watches), Answer it (Stop answering while it runs), Pick what to copy, each with its shortcut
- Clip history
- The version, or Update to the newer one when there is one, and when it last looked
- Check for updates
- Quit SnipJack

Check for updates and Update, chosen in the menu, say how they're going in a small note by the menu (at the bottom right above the taskbar on Windows, at the top right under the menu bar on a Mac) and leave the window shut. The note goes away by itself.

![A note by the menu](docs/images/note.png)

## First run on a Mac

The app needs two permissions, which you turn on in System Settings, Privacy and Security. First steps on the Snip tab starts with them:

- **Accessibility**, so it can click the paste spot and press Command+V and Return in the other app.
- **Screen Recording**, so it can copy what other apps show on screen.

Until each one is on, the app's window shows a line saying what doesn't work yet, with a button that asks macOS and opens the right page of System Settings. After you turn on Screen Recording, click Quit and Reopen when macOS offers it: the app sees the change only after it starts again.

Drag the app from the disk image to Applications, and open it from there, before you turn on Settings, Start when I sign in. Started from the disk image, it would point at a disk that's gone after a restart, so it says to move it first and leaves the setting off.

## Privacy

- No account and no telemetry.
- Pictures you save go to the folder shown on the Snip tab. If you choose a shared or synced folder, anyone with access to it can see those pictures.
- SnipJack keeps your clip history and settings in the data folder
  - Windows: `%APPDATA%\SnipJack`
  - Mac: `~/Library/Application Support/SnipJack`
- Reading text happens on your computer, with the text reader built into Windows or macOS. Nothing is sent anywhere.
- Answer it sends a question only where you point it. Asking Claude or Codex, it sends the picture of the question, your instruction and About me to Anthropic or OpenAI under your own account, through their command line tool on your computer. Asking a chat, it pastes into the chat you picked. Nothing else is sent.
- SnipJack's own network requests are only about new versions:
  - At most once a day it asks `api.github.com` whether a newer version is out. Turn that off under Settings, Check for new versions. Check for updates, in the menu or in Settings, asks right then.
  - Nothing is downloaded until you click Update. Then it gets the new version from its GitHub release and checks it against the release's `SHA256SUMS.txt`. On a Mac it also checks that Apple's signature names this app and its developer and that Gatekeeper accepts it. Then it installs it and starts it again, keeping your settings.
  - A copy that can't replace itself opens the release page instead: the zip's copy, one run from source, or a Mac copy still on its disk image.

## Build from source

You need Python 3.11 or later.

```
git clone https://github.com/jackneil/snipjack
cd snipjack
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt -e ".[dev]"
.venv\Scripts\python -m snipper
```

On a Mac, use `.venv/bin/python` in place of `.venv\Scripts\python`. Run that way, macOS gives the permissions to the terminal app you started it from, not to SnipJack.

Run the tests with `python -m pytest tests -q`.

### The self-test

`python -m snipper --selftest` checks everything on your own desktop and prints a line for each check. It takes a few minutes. It moves the mouse and presses keys into its own test windows, so leave the keyboard and mouse alone while it runs. It uses its own copy of the app and a temporary folder, so it can run beside a copy you already have open, and it leaves your settings alone. Add `--checks source,text` to run only some of its sections, and `--shot window.png` to save pictures of the window.

The built Windows app runs the same self-test: `"SnipJack.exe" --selftest`. In PowerShell, add `| Out-Host` so it waits and shows the lines.

A Mac app has no console, so give the self-test a file to write to: `open -n "/Applications/SnipJack.app" --args --selftest ~/snipper-selftest.txt`. On a Mac, a check that can't run because a permission is off says NEEDS and names the permission, rather than FAIL.

`python scripts/readme_shots.py --all` remakes the pictures in this README from sample settings and sample clips.

### The Windows app and installer

`scripts\build_windows.ps1` builds the app folder, its zip and the installer into `dist\`, and prints the SHA-256 of each. Run it in PowerShell 7 (`pwsh`). It needs Inno Setup 6 (`winget install --id JRSoftware.InnoSetup -e --scope user`). It installs its Python packages from `packaging\windows\requirements-lock.txt`, which pins every file by its hash. After you change `requirements.txt` or `packaging\windows\build-requirements.txt`, remake the lock with the uv command at its top; the build stops while they disagree. Every build starts the new app once with `--smoke` and stops unless it answers ok.

A plain build signs the files with Azure Artifact Signing when that's set up (see `scripts\sign_windows.ps1`), and skips signing otherwise. For a release, add `-Release`: it starts from a new build venv and stops unless the app, the installer and the uninstaller are signed. `-Release -AllowUnsigned` makes an unsigned release on purpose and says RELEASE IS UNSIGNED; Windows warns whoever runs an unsigned app.

### The Mac app and disk image

`packaging/mac/build_mac.sh` builds into `dist/mac/`. It makes its own venv (`build/mac/venv`) from Python 3.13 (python.org's, with Tk; `SNIPPER_PYTHON` picks another) and installs exactly what `packaging/mac/requirements-lock.txt` pins, every file checked against its hash. After you change `requirements.txt` or `packaging/mac/build-requirements.txt`, remake that lock with the uv command at the top of `build-requirements.txt`; the tests fail while they disagree.

- With no options it makes a test build, `SnipJack Dev.app` and `SnipJack-mac-dev.dmg`. It has its own bundle id (`com.jackmd.snipjack.dev`), so it never mixes up the permissions macOS keeps for the real app.
- `build_mac.sh --sign` makes the release: `SnipJack.app`, signed with your Developer ID Application certificate (every piece of code in it is checked for your team id), and `SnipJack-mac.dmg` with the app and an Applications link. Both are notarized and stapled, then checked with `spctl` and `stapler validate`. Notarizing needs a notarytool profile called `snipper-notary`; without it the build stops and prints the command that makes it (`xcrun notarytool store-credentials snipper-notary ...`). Any failed step stops the build.
- `--sign --no-notarize` signs without notarizing, for a test on your own Mac; its disk image is called `SnipJack-mac-unnotarized.dmg`, so it's never mistaken for a release. `--no-dmg` stops after the app.

Signing needs your login keychain, which an ssh session can't reach. Run it in a Terminal window on the Mac, or start it there with `open -a Terminal packaging/mac/release.command`. Its output goes to `build/mac/release.log` too. `SNIPPER_SIGN_IDENTITY` picks the certificate when you have more than one.

For development, the Mac app also has a hidden measurement mode, `--probe NAME [seconds]` (see `packaging/mac/probes.py`). It runs inside the signed app, so it has the app's own permissions, and it writes its findings to `probe-NAME.txt` in the data folder.

### A release

Put `SnipJack-Setup.exe`, `SnipJack-windows.zip` and `SnipJack-mac.dmg` in one folder and run `python scripts/release_sums.py FOLDER`. It writes the release's `SHA256SUMS.txt` and stops if a file is missing or the build scripts no longer make the names an installed copy's Update downloads. Attach all four files to a release tagged `vX.Y.Z`. Installed copies update themselves from exactly these names, so they can never change. (The Windows build's own `SHA256SUMS-windows.txt` covers its files only and is not for the release.)

## License

MIT. See [LICENSE](LICENSE).
