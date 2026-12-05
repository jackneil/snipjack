"""The platform layer: the same functions on every OS, from plat.win or plat.mac.

See the module docstring of plat.win for the interface each layer exports.
"""
import sys

if sys.platform == "win32":
    from .win import *  # noqa: F401,F403
elif sys.platform == "darwin":
    from .mac import *  # noqa: F401,F403
else:
    raise ImportError(f"Jacked Magic Snipper runs on Windows and macOS, not on {sys.platform}.")
