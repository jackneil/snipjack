"""Write and check the SHA256SUMS.txt a release carries:  python scripts/release_sums.py DIR

DIR holds the release's files (SnipJack-Setup.exe, SnipJack-windows.zip, SnipJack-mac.dmg). This
writes DIR/SHA256SUMS.txt with a line for each, reads it back the way the app's updater does
(snipper.update.parse_sums), and checks the build scripts still make the files under the names
the updater downloads. An installed copy updates itself from exactly these names and this file,
so a release that's missing one, or whose sums don't read back, stops here and not on someone's
machine. Exit 0 when all is well, 1 with the problems listed otherwise.
"""
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from snipper import APP_NAME, TEAM_ID  # noqa: E402
from snipper.update import ASSETS, SUMS_NAME, parse_sums, sha256_file  # noqa: E402

RELEASE_FILES = (ASSETS["win32"], f"{APP_NAME}-windows.zip", ASSETS["darwin"])


def write_sums(folder, names=RELEASE_FILES):
    """Write folder/SHA256SUMS.txt for names and check it reads back right: the problems, [] when
    there are none. Nothing is written while a file is missing.

    >>> import tempfile
    >>> folder = Path(tempfile.mkdtemp())
    >>> for name in RELEASE_FILES: _ = (folder / name).write_bytes(name.encode())
    >>> write_sums(folder)
    []
    >>> sorted(parse_sums((folder / SUMS_NAME).read_text()))
    ['SnipJack-Setup.exe', 'SnipJack-mac.dmg', 'SnipJack-windows.zip']
    >>> (folder / "SnipJack-mac.dmg").unlink()
    >>> write_sums(folder)
    ['SnipJack-mac.dmg is missing']
    """
    folder = Path(folder)
    missing = [f"{name} is missing" for name in names if not (folder / name).is_file()]
    if missing:
        return missing
    sums = {name: sha256_file(folder / name) for name in names}
    (folder / SUMS_NAME).write_text("".join(f"{digest}  {name}\n" for name, digest in sums.items()), encoding="ascii")
    read = parse_sums((folder / SUMS_NAME).read_text(encoding="ascii"))
    return [f"{name}: {SUMS_NAME} doesn't read back right" for name, digest in sums.items() if read.get(name) != digest]


def contract():
    """Where the build scripts and the updater have to agree, checked against the scripts as they
    are now: the problems, [] when there are none. The updater downloads ASSETS by name, finds
    the Windows install by Setup's AppId, has Setup start the app again with /UPDATE=1, and only
    takes a Mac app signed by TEAM_ID. And this script is the one writer of SHA256SUMS.txt.

    >>> contract()
    []
    """
    problems = []
    iss = (REPO / "packaging" / "windows" / "installer.iss").read_text(encoding="utf-8")
    base = re.search(r"^OutputBaseFilename=(\S+)\s*$", iss, re.M)
    if not base or f"{base.group(1)}.exe" != ASSETS["win32"]:
        problems.append(f"installer.iss makes {base and base.group(1)}.exe, the updater wants {ASSETS['win32']}")
    app_id = re.search(r"^AppId=\{(\{[0-9A-F-]{36}\})\s*$", iss, re.M)
    win = (REPO / "snipper" / "plat" / "win.py").read_text(encoding="utf-8")
    key = re.search(r"\\Uninstall\\(\{[0-9A-F-]{36}\})_is1", win)
    if not app_id or not key or app_id.group(1) != key.group(1):
        problems.append(f"installer.iss's AppId is {app_id and app_id.group(1)}, win.py looks for "
                        f"{key and key.group(1)}")
    if '"/UPDATE=1"' not in win or "{param:UPDATE|0}" not in iss:
        problems.append("win.py's start_update and installer.iss no longer agree on /UPDATE=1, which starts the app again")
    ps1 = (REPO / "scripts" / "build_windows.ps1").read_text(encoding="utf-8")
    if f'"{SUMS_NAME}"' in ps1:
        problems.append(f"build_windows.ps1 writes a {SUMS_NAME} of its own: only this script writes the release's")
    mac = (REPO / "packaging" / "mac" / "build_mac.sh").read_text(encoding="utf-8")
    if f'DMG_NAME="{ASSETS["darwin"]}"' not in mac:
        problems.append(f"build_mac.sh never names its notarized disk image {ASSETS['darwin']}")
    team = re.search(r'TEAM_ID="\$\{SNIPPER_TEAM_ID:-(\w+)\}"', mac)
    if not team or team.group(1) != TEAM_ID:
        problems.append(f"build_mac.sh signs for team {team and team.group(1)}, the updater wants {TEAM_ID}")
    return problems


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__.splitlines()[0])
    found = contract() + write_sums(sys.argv[1])
    for line in found:
        print(f"PROBLEM {line}")
    if not found:
        print((Path(sys.argv[1]) / SUMS_NAME).read_text(encoding="ascii"), end="")
    sys.exit(1 if found else 0)
