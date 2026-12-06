# Jacked Magic Snipper

Copy the same area of your screen again and again with one key, and paste it straight into another app.

![The Snip tab](docs/images/snip-tab.png)

## What it does

- **Pick an area once.** Drag a box over any part of the screen. It's copied and remembered.
- **Copy it again with a key.** One shortcut copies that same area whenever you want, with a quick flash to show what was taken.
- **Paste it into a chosen spot.** Pick a spot in another app (a chat box, a document), and one shortcut copies the area, clicks that spot, pastes, and presses Enter after the wait you set.
- **Follows that window.** If the window you paste into moves, grows, gets minimized, or is closed and opened again, the paste still finds it. If some other window is in front, nothing is pasted and it tells you why.
- **Copy the words as text.** Reads the words in the area and puts them on the clipboard as plain text.
- **Watch and send on change.** Keeps an eye on the area and sends it to the paste spot when it changes, with a wait you choose between sends.
- **A message with the paste.** Type a line to go in after the picture. `{time}` and `{date}` fill in when it's sent.
- **History.** Every copy is kept (the newest 50 unless you change it), so you can copy or paste an earlier one again.
- **Your own shortcuts.** Change any shortcut on the Shortcuts tab by pressing the keys you want.

![The Shortcuts tab](docs/images/shortcuts-tab.png)

![The clip history window](docs/images/clip-history.png)

## Download

- Windows installer: [JackedMagicSnipper-Setup.exe](https://github.com/jackneil/jacked-magic-snipper/releases/latest/download/JackedMagicSnipper-Setup.exe)
- Windows, no installer: [JackedMagicSnipper-windows.zip](https://github.com/jackneil/jacked-magic-snipper/releases/latest/download/JackedMagicSnipper-windows.zip). Unzip it anywhere and run `Jacked Magic Snipper.exe`.
- Mac: [JackedMagicSnipper-mac.dmg](https://github.com/jackneil/jacked-magic-snipper/releases/latest/download/JackedMagicSnipper-mac.dmg)

It needs Windows 10 or 11 (64-bit), or macOS 12 or later on a Mac with Apple silicon.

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

Clicking the icon in the tray (Windows) or the menu bar (Mac) opens the window too.

## First run on a Mac

macOS asks you to allow two things, in System Settings, Privacy and Security:

- **Accessibility**, so it can click the paste spot and press Command+V and Return in the other app.
- **Screen Recording**, so it can copy what other apps show on screen.

## Privacy

- No account and no telemetry.
- Your clips and settings stay on your computer, in the data folder:
  - Windows: `%APPDATA%\Jacked Magic Snipper`
  - Mac: `~/Library/Application Support/Jacked Magic Snipper`
- The only network request is a check, at most once a day, asking `api.github.com` whether a newer version is out. It never downloads or installs anything; if there is one, Get it opens the release page in your browser. Turn the check off under Settings, Check for new versions.

## Build from source

You need Python 3.11 or later.

```
git clone https://github.com/jackneil/jacked-magic-snipper
cd jacked-magic-snipper
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt -e ".[dev]"
.venv\Scripts\python -m snipper
```

On a Mac, use `.venv/bin/python` in place of `.venv\Scripts\python`.

Run the tests with `python -m pytest tests -q`.

### The self-test

`python -m snipper --selftest` checks everything on your own desktop and prints a line for each check. It takes a minute or two. It moves the mouse and presses keys into its own test windows, so leave the keyboard and mouse alone while it runs. It uses its own copy of the app and a temporary folder, so it can run beside a copy you already have open, and it leaves your settings alone. Add `--shot window.png` to save pictures of the window.

The built Windows app runs the same self-test: `"Jacked Magic Snipper.exe" --selftest`. In PowerShell, add `| Out-Host` so it waits and shows the lines.

### The Windows app and installer

`scripts\build_windows.ps1` builds the app folder, its zip and the installer into `dist\`, and prints the SHA-256 of each. Run it in PowerShell 7 (`pwsh`). It needs Inno Setup 6 (`winget install --id JRSoftware.InnoSetup -e --scope user`). It signs the files with Azure Artifact Signing when that's set up (see `scripts\sign_windows.ps1`), and skips signing otherwise.

## License

MIT. See [LICENSE](LICENSE).
