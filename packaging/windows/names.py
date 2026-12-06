"""The names the Windows build needs, taken from the app itself so the installer and the app agree.

Run with the build Python: it prints them as KEY=value lines, which build_windows.ps1 reads and
hands to the Inno Setup compiler. Nothing here is typed twice: the Run value name, the mutex
and the data folder all come from snipper.core.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from snipper import APP_NAME, __version__, core  # noqa: E402

EXE_NAME = f"{APP_NAME}.exe"


def build_names(version=__version__):
    """The values the installer script and the version resource are built from.

    >>> names = build_names("1.0.0.dev0")
    >>> names["AppVersion"], names["AppNumVersion"], names["AppExe"]
    ('1.0.0.dev0', '1.0.0.0', 'SnipJack.exe')
    >>> names["RunValueName"], names["AppMutex"], names["DataFolder"], names["AppUserModelId"]
    ('SnipJack', 'Local\\\\snipjack-main', 'SnipJack', 'com.jackmd.snipjack')
    >>> names["OldAppName"]  # the name before 1.1.0: its exe, sign-in entry and shortcuts
    'Jacked Magic Snipper'
    >>> build_names("2.3")["AppNumVersion"]
    '2.3.0.0'
    >>> build_names("not a version")
    Traceback (most recent call last):
    ...
    ValueError: can't read the version 'not a version'
    """
    key = core.version_key(version)
    if key is None:
        raise ValueError(f"can't read the version {version!r}")
    main = core.instance_names("main")
    return {
        "AppName": APP_NAME,
        "AppVersion": version,
        "AppNumVersion": ".".join(str(n) for n in key[:4]),
        "AppExe": EXE_NAME,
        "AppUserModelId": main["app_id"],
        "RunValueName": main["autostart"],
        "AppMutex": main["mutex"],
        "DataFolder": core.data_dir("win32", {"APPDATA": "X:/"}).name,
        "OldAppName": core.OLD_APP_NAME,
    }


if __name__ == "__main__":
    for name, value in build_names().items():
        print(f"{name}={value}")
