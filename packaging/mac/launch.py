"""The Mac app's entry point: run snipper's main. tkinter is imported here, at the top, so
PyInstaller always collects Tcl/Tk (the app itself imports it inside a function)."""
import sys
import tkinter  # noqa: F401

from snipper.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
