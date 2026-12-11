"""Installing a newer version, once someone clicks Update: where the release's files are, the
download (https only, capped in size, hashed as it lands) and the check against the release's
SHA256SUMS.txt. What the OS does with the file it got (open the disk image and check Apple's
signature, check the installer's version, run it or swap the app) is in plat.

Nothing here runs on its own. The daily check only asks GitHub which version is newest
(app.check_updates); these steps start from a click on Update and nothing else.
"""
import hashlib
import re
import shutil
import sys
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from . import APP_NAME, REPO, __version__

# Where a release's files are. The self-test points it at a stub on this machine, in its own
# process; a build never reads it from a setting, a flag or the environment.
DOWNLOAD_BASE = f"https://github.com/{REPO}/releases/download"
ALLOW_LOOPBACK = False  # plain http to 127.0.0.1, for the self-test's stub only
SUMS_NAME = "SHA256SUMS.txt"
# The file each OS installs from. The build scripts make them under these names, and
# scripts/release_sums.py (its contract() doctest) keeps them in step: a release is fixed to
# these names for good.
ASSETS = {"win32": f"{APP_NAME}-Setup.exe", "darwin": f"{APP_NAME}-mac.dmg"}
MAX_BYTES = 400 * 1024 * 1024
SUMS_MAX_BYTES = 64 * 1024
_RELEASE_VERSION = re.compile(r"\d+(?:\.\d+){0,3}", re.ASCII)
_SUM_LINE = re.compile(r"([0-9a-fA-F]{64}) [ *](\S.*)")


class UpdateError(Exception):
    """Why an update can't go ahead, in words for the window ("Couldn't install 1.2.0: ...")."""


def asset_url(version, name):
    """Where a release's file is: built from the version, never from anything GitHub sent.

    >>> asset_url("1.2.0", "SnipJack-mac.dmg")
    'https://github.com/jackneil/snipjack/releases/download/v1.2.0/SnipJack-mac.dmg'
    >>> asset_url("1.2.0/../../x", "a")
    Traceback (most recent call last):
    ...
    ValueError: not a release version: '1.2.0/../../x'
    >>> asset_url("\\uff11.2.0", "a")  # a fullwidth 1 is a digit to Python, not to a URL
    Traceback (most recent call last):
    ...
    ValueError: not a release version: '１.2.0'
    """
    if not isinstance(version, str) or not _RELEASE_VERSION.fullmatch(version):
        raise ValueError(f"not a release version: {version!r}")
    return f"{DOWNLOAD_BASE}/v{version}/{name}"


def allowed_url(url):
    """True for an https address. Plain http only to this machine, and only when the self-test
    allows it (ALLOW_LOOPBACK).

    >>> allowed_url("https://github.com/x"), allowed_url("http://github.com/x"), allowed_url("file:///etc/hosts")
    (True, False, False)
    >>> allowed_url("http://127.0.0.1:8000/x"), allowed_url("https:///x")
    (False, False)
    """
    parts = urlsplit(url)
    if parts.scheme == "https":
        return bool(parts.hostname)
    return ALLOW_LOOPBACK and parts.scheme == "http" and parts.hostname == "127.0.0.1"


def parse_sums(text):
    """{file name: sha256} from a SHA256SUMS.txt in sha256sum's format, the way the build scripts
    write it. A name listed twice with two different sums gets None: neither can be trusted.

    >>> sums = parse_sums("AB" * 32 + "  SnipJack-Setup.exe\\r\\n" + "cd" * 32 + " *SnipJack-mac.dmg\\nnot a line\\n")
    >>> sorted(sums), sums["SnipJack-Setup.exe"] == "ab" * 32
    (['SnipJack-Setup.exe', 'SnipJack-mac.dmg'], True)
    >>> parse_sums("ab" * 32 + "  x\\n" + "cd" * 32 + "  x\\n" + "ab" * 32 + "  y\\n" + "ab" * 32 + "  y\\n")
    {'x': None, 'y': 'abababababababababababababababababababababababababababababababab'}
    """
    sums = {}
    for line in text.splitlines():
        match = _SUM_LINE.fullmatch(line.strip())
        if match:
            name, digest = match.group(2), match.group(1).lower()
            sums[name] = digest if sums.get(name, digest) == digest else None
    return sums


class _Redirects(urllib.request.HTTPRedirectHandler):
    """Follows GitHub's redirect to the host its files are on, but only to another https address."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not allowed_url(newurl):
            raise UpdateError(f"GitHub sent the download to {urlsplit(newurl).scheme}://, not https://")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(url, dest, limit, context):
    """Save url to dest, refusing more than limit bytes, and return its sha256 (hex). Raises
    UpdateError, and leaves no part of the file behind, when it can't."""
    dest = Path(dest)
    if not allowed_url(url):
        raise UpdateError(f"won't download {dest.name} from {url}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=context), _Redirects())
    request = urllib.request.Request(url, headers={"User-Agent": f"snipjack/{__version__}"})
    digest, size = hashlib.sha256(), 0
    try:
        with opener.open(request, timeout=30) as answer, open(dest, "wb") as out:
            while chunk := answer.read(1 << 16):
                size += len(chunk)
                if size > limit:
                    raise UpdateError(f"{dest.name} is over {limit:,} bytes")
                digest.update(chunk)
                out.write(chunk)
    except UpdateError:
        dest.unlink(missing_ok=True)
        raise
    except (OSError, ValueError) as error:  # no network, a 404, a dropped connection, a bad answer
        dest.unlink(missing_ok=True)
        raise UpdateError(f"couldn't download {dest.name} ({error})") from error
    return digest.hexdigest()


def sha256_file(path):
    """A file's sha256 (hex), read a MB at a time.

    >>> import tempfile
    >>> path = Path(tempfile.mkdtemp()) / "x"
    >>> _ = path.write_bytes(b"new app")
    >>> sha256_file(path) == hashlib.sha256(b"new app").hexdigest()
    True
    """
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def fetch(version, folder, context, platform=None):
    """Download this OS's installer for version into folder (emptied first) and check it against
    the release's SHA256SUMS.txt; returns (its path, its sha256), so it can be checked again just
    before it's used. The sums come from the same release over the same https, so they catch a
    broken or swapped download, not a release someone else made: on a Mac, plat.prepare_update
    also checks Apple's signature.

    >>> import http.server, tempfile, threading
    >>> import snipper.update as me
    >>> files = {"/v9.9.9/SnipJack-mac.dmg": b"new app",
    ...          "/v9.9.9/SHA256SUMS.txt": (hashlib.sha256(b"new app").hexdigest() + "  SnipJack-mac.dmg\\n").encode()}
    >>> class Stub(http.server.BaseHTTPRequestHandler):
    ...     def do_GET(self):
    ...         body = files.get(self.path)
    ...         self.send_response(200 if body else 404)
    ...         self.end_headers()
    ...         self.wfile.write(body or b"")
    ...     def log_message(self, *args):
    ...         pass
    >>> server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    >>> threading.Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True).start()
    >>> real = me.DOWNLOAD_BASE, me.ALLOW_LOOPBACK
    >>> me.DOWNLOAD_BASE, me.ALLOW_LOOPBACK = f"http://127.0.0.1:{server.server_port}", True
    >>> folder = Path(tempfile.mkdtemp()) / "9.9.9"
    >>> path, digest = fetch("9.9.9", folder, None, "darwin")
    >>> path.read_bytes(), digest == sha256_file(path)
    (b'new app', True)
    >>> files["/v9.9.9/SnipJack-mac.dmg"] = b"something else"
    >>> fetch("9.9.9", folder, None, "darwin")
    Traceback (most recent call last):
    ...
    snipper.update.UpdateError: SnipJack-mac.dmg didn't match the release's checksum
    >>> (folder / "SnipJack-mac.dmg").exists()
    False
    >>> fetch("9.9.9", folder, None, "win32")
    Traceback (most recent call last):
    ...
    snipper.update.UpdateError: the release's SHA256SUMS.txt has no line for SnipJack-Setup.exe
    >>> fetch("9.9.8", folder, None, "darwin")
    Traceback (most recent call last):
    ...
    snipper.update.UpdateError: couldn't download SHA256SUMS.txt (HTTP Error 404: Not Found)
    >>> me.MAX_BYTES, real_max = 4, me.MAX_BYTES
    >>> files["/v9.9.9/SnipJack-mac.dmg"] = b"new app"
    >>> fetch("9.9.9", folder, None, "darwin")
    Traceback (most recent call last):
    ...
    snipper.update.UpdateError: SnipJack-mac.dmg is over 4 bytes
    >>> me.MAX_BYTES, me.ALLOW_LOOPBACK = real_max, False
    >>> fetch("9.9.9", folder, None, "darwin")  # doctest: +ELLIPSIS
    Traceback (most recent call last):
    ...
    snipper.update.UpdateError: won't download SHA256SUMS.txt from http://127.0.0.1:.../v9.9.9/SHA256SUMS.txt
    >>> me.DOWNLOAD_BASE, me.ALLOW_LOOPBACK = real
    >>> server.shutdown()
    >>> server.server_close()
    """
    name = ASSETS[platform or sys.platform]
    sums_url, file_url = asset_url(version, SUMS_NAME), asset_url(version, name)  # the version is checked first
    folder = Path(folder)
    shutil.rmtree(folder, ignore_errors=True)
    sums_file = folder / SUMS_NAME
    download(sums_url, sums_file, SUMS_MAX_BYTES, context)
    want = parse_sums(sums_file.read_text(encoding="utf-8", errors="replace")).get(name)
    if not want:
        raise UpdateError(f"the release's {SUMS_NAME} has no line for {name}")
    path = folder / name
    if download(file_url, path, MAX_BYTES, context) != want:
        path.unlink(missing_ok=True)
        raise UpdateError(f"{name} didn't match the release's checksum")
    return path, want
