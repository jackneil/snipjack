"""Check that requirements-lock.txt pins what requirements.txt (on a Mac) and build-requirements.txt
pin, so a version bump can't miss the Mac build: build_mac.sh installs only the lock. Standard
library only. usage: python lock_check.py  (exit 1 with the differences when the lock is stale)"""
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
_PIN = re.compile(r"([A-Za-z0-9][A-Za-z0-9_.-]*)==([^\s;\\]+)\s*(?:;\s*([^\\]*?))?\s*\\?$")
_PLATFORM = re.compile(r"""sys_platform\s*==\s*['"](\w+)['"]""")


def normalize(name):
    """A package name the way the index compares them.

    >>> normalize("pyobjc-framework-ApplicationServices"), normalize("Foo_Bar.baz")
    ('pyobjc-framework-applicationservices', 'foo-bar-baz')
    """
    return re.sub(r"[-_.]+", "-", name).lower()


def pins(text, platform="darwin"):
    """{name: version} of the name==version lines of a requirements file that apply on platform.

    >>> text = 'pillow==13.0.0\\nwinrt-runtime==4.2.1; sys_platform == "win32"\\nobjc==13.1; sys_platform == "darwin"'
    >>> pins(text)
    {'pillow': '13.0.0', 'objc': '13.1'}
    >>> pins("# made by uv\\npyinstaller==6.22.3 \\\\\\n    --hash=sha256:00ff\\n    # via -r build-requirements.txt")
    {'pyinstaller': '6.22.3'}
    """
    found = {}
    for line in text.splitlines():
        match = _PIN.match(line.strip())
        if not match:
            continue
        name, version, marker = match.groups()
        platform_wanted = _PLATFORM.search(marker or "")
        if platform_wanted and platform_wanted.group(1) != platform:
            continue
        found[normalize(name)] = version
    return found


def stale(lock, wanted):
    """What the lock ({name: version}) gets wrong about the wanted pins, in words; [] when none.

    >>> stale({"pillow": "13.0.0", "altgraph": "0.17.5"}, {"pillow": "13.0.1", "pyinstaller": "6.22.3"})
    ['pillow: the lock has 13.0.0, the requirements want 13.0.1', 'pyinstaller: not in the lock']
    """
    problems = []
    for name, version in sorted(wanted.items()):
        if name not in lock:
            problems.append(f"{name}: not in the lock")
        elif lock[name] != version:
            problems.append(f"{name}: the lock has {lock[name]}, the requirements want {version}")
    return problems


def check(root=ROOT):
    """The repo's own files: [] when the lock agrees with them.

    >>> check()
    []
    """
    root = Path(root)
    wanted = {**pins((root / "requirements.txt").read_text(encoding="utf-8")),
              **pins((root / "packaging" / "mac" / "build-requirements.txt").read_text(encoding="utf-8"))}
    return stale(pins((root / "packaging" / "mac" / "requirements-lock.txt").read_text(encoding="utf-8")), wanted)


if __name__ == "__main__":
    problems = check()
    for problem in problems:
        print(problem, file=sys.stderr)
    if problems:
        print("requirements-lock.txt is stale: make it again with the command in build-requirements.txt",
              file=sys.stderr)
    sys.exit(1 if problems else 0)
