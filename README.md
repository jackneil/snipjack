# SnipJack

Copy the same area of your screen again and again with one key, and paste it straight into another app.

![The Snip tab](docs/images/snip-tab.png)

## What it does

- **Pick an area once.** Drag a box over any part of the screen. It's copied and remembered.
- **Copy it again with a key.** One shortcut copies that same area whenever you want, with a quick flash to show what was taken.
- **Paste it into a chosen spot.** Pick a spot in another app (a chat box, a document), and one shortcut copies the area, clicks that spot, pastes, and presses Enter after the wait you set.
- **Follows that window.** If the window you paste into moves, grows, gets minimized, or is closed and opened again, the paste still finds it. If some other window is in front, nothing is pasted and it tells you why.
- **Copy the words as text.** Reads the words in the area and puts them on the clipboard as plain text. It also reads text that's hard to see: faint or tiny text, colored text on a background of the same brightness, and text behind a see-through layer, under a watermark or over a picture. It reads what's on the screen, so a page that blocks selecting or copying its text can't stop it. Text blurred until the letters run together can't be read back, and on Windows neither can text with a line struck through it.
- **Watch and send on change.** Keeps an eye on the area and sends it to the paste spot when it changes, with a wait you choose between sends.
- **A message with the paste.** Type a line to go in after the picture. `{time}` and `{date}` fill in when it's sent.
- **History.** Every copy is kept (the newest 50 unless you change it), so you can copy or paste an earlier one again.
- **Your own shortcuts.** Change any shortcut on the Shortcuts tab by pressing the keys you want.

Watch sends only when it's safe to. It won't start without an area, a paste spot and the window it pastes into. While that window, or this app's own, covers the area, it pauses instead of sending a picture of itself. It waits until you've left the keyboard and mouse alone for a few seconds, leaves out Enter if you touch them during a send, and afterwards puts the window that showed the area back on top and gives the keyboard back to the window you were in. It stops, and says why, when the window it pastes into closes or its title changes (a chat that renames itself right after a send is fine), after 100 sends (change that under Settings, Stop after), and when you pick a new area or paste spot.

![The Shortcuts tab](docs/images/shortcuts-tab.png)

![The clip history window](docs/images/clip-history.png)

## Download

- Windows installer: [SnipJack-Setup.exe](https://github.com/jackneil/snipjack/releases/latest/download/SnipJack-Setup.exe)
- Windows, no installer: [SnipJack-windows.zip](https://github.com/jackneil/snipjack/releases/latest/download/SnipJack-windows.zip). Unzip it anywhere and run `SnipJack.exe`.
- Mac: [SnipJack-mac.dmg](https://github.com/jackneil/snipjack/releases/latest/download/SnipJack-mac.dmg). Open it and drag SnipJack to Applications. It's signed and notarized by Apple.

It needs Windows 10 or 11 (64-bit), or macOS 12 or later on a Mac with Apple silicon.

SnipJack used to be called Jacked Magic Snipper. Install SnipJack over it: the Windows installer upgrades it where it is, takes away the old Start menu entry, and keeps it starting when you sign in if it did before. The first start moves your settings, keyboard shortcuts and clip history over.

The Windows installer is for you alone, so it never asks for an administrator. It adds a Start menu entry, and it can add a desktop shortcut and start the app when you sign in. You can turn that on or off later under Settings, Start when I sign in. To remove the app, use Settings, Apps, Installed apps in Windows. It asks before it deletes your settings and clip history.

## Shortcuts

These work from any app. Change them on the Shortcuts tab.

| What it does | Windows | Mac |
| --- | --- | --- |
| Pick a new area | Ctrl+Alt+A | Control+Option+A |
| Copy the area again | Ctrl+Alt+C | Control+Option+C |
| Copy and paste now | Ctrl+Alt+V | Control+Option+V |
| Copy as text | Ctrl+Alt+T | Control+Option+T |
| Watch the area | Ctrl+Alt+W | Control+Option+W |
| Open the window | Ctrl+Alt+P | Control+Option+P |

On Windows, clicking the icon in the tray opens the window too. On a Mac, click the icon in the menu bar and choose Open SnipJack. The Mac app lives in the menu bar only, with no Dock icon.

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
- The only network requests are about new versions:
  - At most once a day it asks `api.github.com` whether a newer version is out. Turn that off under Settings, Check for new versions. Check for updates, in the menu or in Settings, asks right then and says what it found: chosen in the menu, in a small note by the menu (the window stays shut); in Settings, on the line under the button.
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

`python -m snipper --selftest` checks everything on your own desktop and prints a line for each check. It takes a minute or two. It moves the mouse and presses keys into its own test windows, so leave the keyboard and mouse alone while it runs. It uses its own copy of the app and a temporary folder, so it can run beside a copy you already have open, and it leaves your settings alone. Add `--shot window.png` to save pictures of the window.

The built Windows app runs the same self-test: `"SnipJack.exe" --selftest`. In PowerShell, add `| Out-Host` so it waits and shows the lines.

A Mac app has no console, so give the self-test a file to write to: `open -n "/Applications/SnipJack.app" --args --selftest ~/snipper-selftest.txt`. On a Mac, a check that can't run because a permission is off says NEEDS and names the permission, rather than FAIL.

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
