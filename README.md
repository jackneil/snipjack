# SnipJack

Copy part of your screen, a whole window or a whole screen again and again with one key, and paste it straight into another app.

![The Snip tab](docs/images/snip-tab.png)

## What it does

- **Pick what to copy once.** Drag over an area, click a window, or press S for a whole screen. It's copied right away and remembered.
- **Copy it again with a key.** One shortcut copies the same thing again whenever you want, with a quick flash to show what was taken.
- **Copy a window even when it's covered.** A picked window is copied as itself, even while other windows are on top of it, and it's followed when it moves or changes size.
- **Paste it into a chosen spot.** Pick a spot in another app (a chat box, a document), and one shortcut copies, clicks that spot, pastes, and presses Enter after the wait you set.
- **Follows the window you paste into.** If it moves, grows, gets minimized, or is closed and opened again, the paste still finds it. If some other window is in front, nothing is pasted and it tells you why.
- **Copy the words as text.** Reads the words in what you picked and puts them on the clipboard as plain text, even text that's hard to see.
- **Watch and send on change.** Keeps an eye on what you picked and sends it to the paste spot when it changes, with a wait you choose between sends.
- **A message with the paste.** Type a line to go in after the picture. `{time}` and `{date}` fill in when it's sent.
- **History.** Every copy is kept (the newest 50 unless you change it), so you can copy or paste an earlier one again.
- **Your own shortcuts.** Change any shortcut on the Shortcuts tab by pressing the keys you want.

## Download

- Windows installer: [SnipJack-Setup.exe](https://github.com/jackneil/snipjack/releases/latest/download/SnipJack-Setup.exe)
- Windows, no installer: [SnipJack-windows.zip](https://github.com/jackneil/snipjack/releases/latest/download/SnipJack-windows.zip). Unzip it anywhere and run `SnipJack.exe`.
- Mac: [SnipJack-mac.dmg](https://github.com/jackneil/snipjack/releases/latest/download/SnipJack-mac.dmg). Open it and drag SnipJack to Applications. It's signed and notarized by Apple.

It needs Windows 10 or 11 (64-bit), or macOS 12 or later on a Mac with Apple silicon.

SnipJack used to be called Jacked Magic Snipper. Install SnipJack over it: the Windows installer upgrades it where it is, takes away the old Start menu entry, and keeps it starting when you sign in if it did before. The first start moves your settings, keyboard shortcuts and clip history over.

The Windows installer is for you alone, so it never asks for an administrator. It adds a Start menu entry, and it can add a desktop shortcut and start the app when you sign in. You can turn that on or off later under Settings, Start when I sign in. To remove the app, use Settings, Apps, Installed apps in Windows. It asks before it deletes your settings and clip history.

## Picking what to copy

Press Ctrl+Alt+A (Control+Option+A on a Mac), or click Pick on the Snip tab. The screen freezes, and a line at the top says what you can do:

- **Drag over an area** to copy that part of the screen.
- **Click a window** to copy the whole window. As you move the mouse, the window under it is outlined in red with its name.
- **Click where there's no window** (the desktop), or **press S**, to copy that whole screen.
- **Esc or a right-click** cancels and keeps what you had.

![Picking a window: the window under the mouse is outlined and named](docs/images/picker.png)

Whatever you pick is copied to the clipboard at once, kept in the history, and remembered for next time, even after a restart.

**A window** is copied as its app draws it, so other windows on top of it don't get in the picture, and neither does anything of SnipJack's own. It's followed by itself: moved, resized, or with a new title (a browser's title changes with its tab), it's still the same window. If it's closed and opened again with the same title, it's found again. While it's minimized, hidden away (to the tray, say) or on another desktop, nothing can be copied, and it says so. A few apps draw their window only on the screen; such a window is copied from the screen when nothing covers it, and otherwise it tells you to bring it to the front. On a Mac, an app can stop drawing its window while that window is completely covered, and Chrome does: copies of such a window stop changing until it's uncovered.

**A screen** is remembered by where its top-left corner is, so it's found again after the main screen's resolution changes. If no screen starts there any more (unplugged, or moved in the display settings), it says so, and you pick it again.

**An area** stays where you drew it, whatever window is there.

Copying never changes anything on the screen, and a web page you copy can't tell: the picture comes from the system, the way a screenshot does, and the page gets no event for it. On Windows, copying a whole window asks its app to draw it, the same request the app gets whenever its window needs drawing again. If that app isn't answering, SnipJack doesn't wait on it: it copies the window from the screen when nothing covers it, and otherwise says so.

## The Snip tab

- **1, Copy from:** what it copies (an area's size and place, the window, or the screen) and the Pick button.
- **2, Paste into:** the paste spot's app and window, and the Pick paste spot button. Click the spot where pastes should go: a chat box, a field, a document. On a Mac, a window that floats over the others (a palette, a launcher) can't be a paste spot, and it says so.
- **The picture of your screens:** what it copies as a red box and the paste spot as a blue ring. **Show what's picked** outlines them on the real screens for a few seconds; click or press Esc to close it sooner.
- **Message to send with it:** an optional line that goes in after the picture, as text. `{time}` and `{date}` fill in when it's sent.
- **Press Enter, and seconds after pasting:** whether to press Enter after the paste (on by default), and how long to wait first (1 second by default, up to 60).
- **3, Copy and paste now:** copies, clicks the paste spot, pastes, then the message and Enter.
- **Copy again, Copy as text, Watch for changes:** each with its shortcut under it. While watching, a green light shows beside the line that says how many were sent.

The dark line at the bottom of the window says what the last action did, or why it didn't.

## Pasting

Copy and paste now (Ctrl+Alt+V) goes in this order:

1. It copies what you picked, puts it on the clipboard and in the history.
2. It finds the paste spot's window wherever it went, brings it to the front, and follows the spot to where it is in the window now.
3. It checks that the spot is on a screen and that the window is what's under it, then clicks it.
4. It pastes, types the message if you have one, and presses Enter after the wait.
5. It puts the mouse back where it was, and the picture back on the clipboard.

Before each keystroke, the window must still have the keyboard, no key or mouse button may be held, and the clipboard must still hold this paste. If anything else happens, it stops there and the line at the bottom says what happened. It never presses Enter in a window that didn't get the paste.

## Copy as text

Copy as text (Ctrl+Alt+T) reads the words in what you picked and puts them on the clipboard as plain text. It also reads text that's hard to see: faint or tiny text, colored text on a background of the same brightness, and text behind a see-through layer, under a watermark or over a picture. It reads what's on the screen, so a page that blocks selecting or copying its text can't stop it, and a picked window is read even while it's covered. The cleanup it does to read hard text works on its own copy, never on your screen.

Text blurred until the letters run together can't be read back, and on Windows neither can text with a line struck through it. The words are kept in the history with the picture.

## Watching for changes

Watch for changes (Ctrl+Alt+W) looks at what you picked every few seconds and sends it to the paste spot when it changes, once the change has held for one more look.

Watch sends only when it's safe to:

- It won't start without something to copy, a paste spot, and the window it pastes into open. It won't watch a window it also pastes into, or a whole screen the window it pastes into is on (so on a computer with one screen, watch an area or a window, not the whole screen).
- While the window it pastes into, or SnipJack's own window, covers a watched area, it pauses instead of sending a picture of itself. So does a watched screen while the window it pastes into is moved onto it. A watched window is copied as itself, so other windows over it don't matter, except on a Mac with an app that stops drawing a covered window, like Chrome: there Watch sees no change until the window is uncovered.
- It waits until you've left the keyboard and mouse alone for a few seconds, and leaves out Enter if you touch them during a send.
- Afterwards it puts back on top the window that showed a watched area, and gives the keyboard back to the window you were in.
- It waits at least the time you set between sends. A change in that time goes out, once, when the wait is over.
- While a watched window is minimized or its app isn't answering, or the screen is locked, it pauses, and goes on when it can see again.

It stops, and says why, when the window it pastes into closes or its title changes (a chat that renames itself right after a send is fine), when the window it watches closes, after 100 sends (change that under Settings, Stop after), and when you pick something new to copy or a new paste spot. While it watches, the tray icon (the menu bar icon on a Mac) gets a red dot.

## Clip history

![The clip history window](docs/images/clip-history.png)

Every copy, paste and watch send is kept. The History tab shows how many there are and the newest few; click one, or Open clip history, to see them all.

The clip history window shows each clip with the time it was taken, and three buttons: **Copy** puts it back on the clipboard, **Paste to spot** pastes it into the paste spot the way Copy and paste now does, and **Delete** removes it. **Open folder** opens the folder the clips are kept in, and **Clear all** deletes them all, after asking.

![The History tab](docs/images/history-tab.png)

## Shortcuts

![The Shortcuts tab](docs/images/shortcuts-tab.png)

These work from any app.

| What it does | Windows | Mac |
| --- | --- | --- |
| Pick what to copy | Ctrl+Alt+A | Control+Option+A |
| Copy again | Ctrl+Alt+C | Control+Option+C |
| Copy and paste now | Ctrl+Alt+V | Control+Option+V |
| Copy as text | Ctrl+Alt+T | Control+Option+T |
| Watch for changes | Ctrl+Alt+W | Control+Option+W |
| Open the window | Ctrl+Alt+P | Control+Option+P |

To change one, click it or its Change button on the Shortcuts tab and press the new keys, holding Ctrl, Alt or Win (Control, Option or Command on a Mac). If another app already uses those keys, or another SnipJack shortcut does, the old shortcut stays and the line at the bottom says why. If a shortcut can't be claimed when the app starts, a line on the window says which.

## Settings

![The Settings tab](docs/images/settings-tab.png)

| Setting | What it does | Starts at |
| --- | --- | --- |
| Watching for changes: Look at it every | How often Watch looks, in seconds (1 or more). | 5 seconds |
| Watching for changes: Wait at least | The shortest time between two sends, in seconds (5 or more). | 30 seconds |
| Watching for changes: Send when | How much has to change before it sends, in percent (0.1 to 100). | 2 percent |
| Watching for changes: Stop after | Watch stops by itself after this many sends. | 100 sends |
| Clip history: Keep a history of clips | Keep every copy, paste and watch send. | On |
| Clip history: Keep the newest | How many clips to keep (1 to 1000). Keeping fewer than you have asks before it deletes the oldest. | 50 clips |
| This app: Start when I sign in | Start SnipJack when you sign in to your computer. | Off |
| This app: Check for new versions | Once a day, ask GitHub whether a newer version is out. | On |

Check for updates asks right then and says what it found on the line under the button. The version is at the bottom of the tab.

Everything you pick and set is kept in `settings.json` in the data folder (see Privacy).

## The tray icon and its menu

On Windows, SnipJack sits in the tray at the bottom right; clicking its icon opens the window. On a Mac it lives in the menu bar only, with no Dock icon. Its menu has:

- Open SnipJack, Show what's picked
- Copy and paste now, Copy again, Copy as text, Watch for changes (Stop watching while it watches), Pick what to copy, each with its shortcut
- Clip history
- The version, or Update to the newer one when there is one, and when it last looked
- Check for updates
- Quit SnipJack

Check for updates and Update, chosen in the menu, say how they're going in a small note by the menu (at the bottom right above the taskbar on Windows, at the top right under the menu bar on a Mac) and leave the window shut. The note goes away by itself.

![A note by the menu](docs/images/note.png)

## First run on a Mac

The app needs two permissions, which you turn on in System Settings, Privacy and Security:

- **Accessibility**, so it can click the paste spot and press Command+V and Return in the other app.
- **Screen Recording**, so it can copy what other apps show on screen.

Until each one is on, the app's window shows a line saying what doesn't work yet, with a button that asks macOS and opens the right page of System Settings. After you turn on Screen Recording, click Quit and Reopen when macOS offers it: the app sees the change only after it starts again.

Drag the app from the disk image to Applications, and open it from there, before you turn on Settings, Start when I sign in. Started from the disk image, it would point at a disk that's gone after a restart, so it says to move it first and leaves the setting off.

## Privacy

- No account and no telemetry.
- Your clips and settings stay on your computer, in the data folder:
  - Windows: `%APPDATA%\SnipJack`
  - Mac: `~/Library/Application Support/SnipJack`
- Reading text happens on your computer, with the text reader built into Windows or macOS. Nothing is sent anywhere.
- The only network requests are about new versions:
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

A plain build signs the files with Azure Artifact Signing when that's set up (see `scripts\sign_windows.ps1`), and skips signing otherwise. For a release, add `-Release`: it starts from a new build venv and stops unless the app and the installer carry a valid signature. `-Release -AllowUnsigned` makes an unsigned release on purpose and says RELEASE IS UNSIGNED; Windows warns whoever runs an unsigned app.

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
