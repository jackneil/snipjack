"""SnipJack: copy an area of the screen, a window or a whole screen, and paste it into another
window.

Shortcuts, from anywhere (the defaults; settings.json can change them):
  Ctrl+Alt+A  pick what to copy: drag over an area, click a window, or press S
              for the whole screen; it's copied and remembered
  Ctrl+Alt+C  copy it again (a quick white flash shows it)
  Ctrl+Alt+S  copy it and save a picture to a folder
  Ctrl+Alt+V  copy it, click the remembered paste spot, paste, and press
              Enter after the wait you set (when that box is ticked)
  Ctrl+Alt+P  open the SnipJack window, where all of this is set up
              (clicking its tray icon does too; right-click it for Quit)

"Show what's picked" (in the window and the tray menu) outlines what it copies
in red and rings the paste spot in blue for a few seconds. Everything picked
is kept in settings.json in the data folder, so it survives restarts.

The paste only happens if the same app is still under the paste spot as when
the spot was picked, and Enter only goes to the window that got the paste, so
a moved or switched window never gets a stray Enter.

    python -m snipper --selftest [--shot panel.png]
        checks it all and exits; it uses its own instance and a temp folder,
        so it runs beside a copy that is already running
"""

__version__ = "1.8.0"
APP_NAME = "SnipJack"
BUNDLE_ID = "com.jackmd.snipjack"
TEAM_ID = "H8935EWUM5"  # the Apple developer team the Mac app is signed by; an update must be too
REPO = "jackneil/snipjack"
