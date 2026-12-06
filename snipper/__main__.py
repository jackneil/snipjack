"""Start Jacked Magic Snipper: python -m snipper [--hidden] [--selftest [OUT] [--shot PATH]]
[--import-settings PATH] [--instance NAME] [--data-dir PATH]."""
import argparse
import logging
import shutil
import sys
import tempfile
import traceback
from pathlib import Path

from . import APP_NAME, __version__, core

log = logging.getLogger("snipper")


def parse_args(argv=None, default_instance="main"):
    """Read the command line. --selftest implies --instance selftest; otherwise the instance is
    default_instance unless --instance names one (the caller passes plat.default_instance(), "dev"
    for a Mac copy that isn't the release bundle).

    >>> args = parse_args(["--selftest"])
    >>> args.selftest, args.instance, args.data_dir
    (True, 'selftest', None)
    >>> parse_args([]).instance, parse_args(["--selftest", "--instance", "other"]).instance
    ('main', 'other')
    >>> parse_args([], default_instance="dev").instance, parse_args(["--instance", "main"], default_instance="dev").instance
    ('dev', 'main')
    >>> parse_args(["--selftest", "out.txt", "--checks", "base"]).selftest, parse_args(["--selftest", "--shot", "x.png"]).selftest
    ('out.txt', True)
    """
    parser = argparse.ArgumentParser(
        prog=Path(sys.executable).name if getattr(sys, "frozen", False) else "python -m snipper",
        description=f"{APP_NAME} {__version__}: copy an area of the screen, and paste it into another window.")
    parser.add_argument("--hidden", action="store_true", help="start in the tray without opening the window")
    parser.add_argument("--selftest", nargs="?", const=True, default=False, metavar="OUT",
                        help="check everything on this desktop and exit; uses the instance selftest and a "
                             "temporary data folder unless told otherwise. With OUT, the results go to that "
                             "file (a Mac app has no console to print to)")
    parser.add_argument("--shot", metavar="PATH", help="with --selftest, save a picture of the window here")
    parser.add_argument("--checks", metavar="NAMES",
                        help="with --selftest, run only these sections (comma separated)")
    parser.add_argument("--import-settings", metavar="PATH",
                        help="copy the picks from an old settings.json into this copy's settings, and exit")
    parser.add_argument("--instance", metavar="NAME",
                        help='which copy this is (default "main"); each name gets its own lock, tray icon and '
                             "data folder")
    parser.add_argument("--data-dir", metavar="PATH", help="keep settings and the log here instead")
    args = parser.parse_args(argv)
    if args.instance is None:
        args.instance = "selftest" if args.selftest else default_instance
    try:
        core.instance_names(args.instance)
    except ValueError as error:
        parser.error(str(error))
    return args


def import_v1(src, folder):
    """Carry the picks from an old settings file into folder's settings; returns the exit code.

    >>> import json
    >>> folder = Path(tempfile.mkdtemp())
    >>> old = folder / "old.json"
    >>> _ = old.write_text(json.dumps({"box": [1, 2, 30, 40], "spot": [5, 6], "delay": 2}))
    >>> import_v1(old, folder / "new")
    Copied box, spot and delay from old.json.
    0
    >>> json.loads((folder / "new" / "settings.json").read_text())["spot"]
    {'x': 5, 'y': 6}
    >>> _ = old.write_text(json.dumps({"enter": False, "tray_promoted": True}))
    >>> import_v1(old, folder / "new")
    Copied enter from old.json. Left out whether the tray icon was shown: this app's tray icon is new to Windows, so it gets shown once on its own.
    0
    >>> json.loads((folder / "new" / "settings.json").read_text())["tray_promoted"]
    False
    >>> import_v1(folder / "missing.json", folder / "new")
    2
    """
    dest = Path(folder) / core.SETTINGS_FILE
    try:
        carried, left_out = core.import_settings(src, dest)
    except (OSError, ValueError) as error:
        print(f"Couldn't import {src}: {error}", file=sys.stderr)
        return 2
    if not carried:
        print(f"{Path(src).name} had nothing to carry over.")
        return 1
    note = (" Left out whether the tray icon was shown: this app's tray icon is new to Windows, "
            "so it gets shown once on its own." if left_out else "")
    print(f"Copied {core.join_words(carried)} from {Path(src).name}.{note}")
    return 0


def _open_log(folder):
    folder.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(folder / core.LOG_FILE, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%Y-%m-%d %H:%M:%S"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    log.propagate = False


def _close_log():
    for handler in list(log.handlers):
        log.removeHandler(handler)
        handler.close()


def run(args, folder):
    import tkinter as tk

    from . import plat
    from .app import App

    names = core.instance_names(args.instance)
    _open_log(folder)
    plat.set_dpi_aware()
    plat.set_app_id(names["app_id"])
    icon = plat.make_icon(folder)
    if not plat.claim_instance(names["mutex"]):  # one copy of each instance is enough
        if args.selftest:
            print(f"FAIL another copy of the {names['name']} instance is running, so the self-test can't start")
            return 1
        if not args.hidden:
            plat.signal_show(names["show_event"])
        return 0
    root = tk.Tk()
    root.withdraw()
    plat.window_icon(root, icon)
    root.tk.call("tk", "scaling", plat.system_dpi() / 72)
    root.report_callback_exception = lambda *exc: log.error("".join(traceback.format_exception(*exc)))
    core.set_mac_words(plat.ui["mac_words"])
    app = App(root, folder, names, testing=bool(args.selftest))
    plat.tk_started(root, on_quit=lambda: app.events.put("quit"), on_reopen=lambda: app.events.put("panel"))
    plat.serve_show(names["show_event"], lambda: app.events.put("panel"))
    if args.selftest:
        from . import selftest
        try:
            return selftest.run(root, app, args.shot, args.checks)
        finally:
            root.destroy()
    app.start_background()
    app.restore_update()
    if not args.hidden:
        root.after(100, lambda: app.run("panel"))
    root.after(3000, app.promote_later)
    root.after(5000, app.check_updates_daily)
    log.info("started")
    root.mainloop()
    app.stop_background()
    log.info("quit")
    return 0


def _default_instance():
    from . import plat
    return plat.default_instance()


def import_locked(args, folder):
    """--import-settings: only while that copy isn't running, so it can't save over the import.
    Takes the copy's own lock for the moment, or refuses."""
    from . import plat
    names = core.instance_names(args.instance)
    if not plat.claim_instance(names["mutex"]):
        print(f"{names['title']} is running. Quit it first (tray icon, Quit), then import again.", file=sys.stderr)
        return 3
    return import_v1(Path(args.import_settings), folder)


def main(argv=None):
    args = parse_args(argv, default_instance=_default_instance())
    made_temp = False
    if args.data_dir:
        folder = Path(args.data_dir)
    elif args.selftest:
        folder, made_temp = Path(tempfile.mkdtemp(prefix="snipper-selftest-")), True
    else:
        folder = core.instance_dir(core.data_dir(), args.instance)
    out, saved = None, (sys.stdout, sys.stderr)
    if isinstance(args.selftest, str):  # results to a file, for a Mac app's self-test
        out = open(args.selftest, "w", encoding="utf-8", buffering=1)
        sys.stdout = sys.stderr = out
    try:
        if args.import_settings:
            return import_locked(args, folder)
        return run(args, folder)
    finally:
        _close_log()
        if made_temp:
            shutil.rmtree(folder, ignore_errors=True)
        if out is not None:
            sys.stdout, sys.stderr = saved
            out.close()


if __name__ == "__main__":
    sys.exit(main())
