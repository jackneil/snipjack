"""The Mac app's entry point: run snipper's main. tkinter is imported here, at the top, so
PyInstaller always collects Tcl/Tk (the app itself imports it inside a function). A hidden
`--probe NAME [seconds]` runs a measurement from probes.py instead, with the app's own
permissions, and writes it to the data folder."""
import sys
import tkinter  # noqa: F401

import probes
from snipper.__main__ import main

if __name__ == "__main__":
    args = [arg for arg in sys.argv[1:] if not arg.startswith("-psn_")]  # an old macOS adds its process serial number
    if args[:1] == ["--probe"]:
        sys.exit(probes.main(args[1:]))
    sys.exit(main())
