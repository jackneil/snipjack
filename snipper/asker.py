"""Ask the person's own Claude Code or Codex CLI about a question, in the background: find the CLI,
build its locked-down command, run it with no window and no API keys in its environment, and read
its JSON reply. No screen and no Tk here: answering.py runs Ask.run on a worker thread and calls
Ask.kill from the Tk thread to stop it.

What goes to the CLI is the numbered picture and the prompt, only on stdin or in files in a fresh,
empty folder that is deleted afterwards, never on its command line. Claude runs with no tools but
its answer, no MCP servers and no slash commands; Codex with every tool feature it knows switched
off. Both stream their events as JSON, read as they come: the first sign of a tool, an MCP server
or an API key kills the call (bad_event), so words on a page can't make the model do anything but
answer, whatever a later CLI adds. Claude's --safe-mode also keeps the person's CLAUDE.md out;
Codex has no such switch and always adds the person's own ~/.codex/AGENTS.md (measured on 0.172;
openai/codex#55157), which SnipJack leaves alone. API keys and the switches to a per-token provider
are kept out of its environment, and a CLI signed in with a key is refused, so it only ever uses
the person's plan.
"""
import base64
import json
import ntpath
import os
import posixpath
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import NamedTuple

from . import answer

KINDS = ("claude", "codex")
NAMES = {"claude": "Claude", "codex": "Codex"}
MODELS = {"claude": "sonnet", "codex": "gpt-6-luna"}  # measured: right 10 of 10 each, about 3 s and 6 s
# Keys, and the switches that send a CLI to a provider that bills per token instead of the plan.
SCRUBBED = ("OPENAI_API_KEY", "CODEX_API_KEY", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "XAI_API_KEY",
            "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY", "AWS_BEARER_TOKEN_BEDROCK",
            "ANTHROPIC_BASE_URL", "ANTHROPIC_BEDROCK_BASE_URL", "ANTHROPIC_VERTEX_BASE_URL", "OPENAI_BASE_URL")
# Codex features that give the model a tool (measured with `codex features list` on 0.172, where
# they're on by default). Only the names this Codex knows are passed (an unknown one is an error),
# and the call is stopped at its first tool use anyway (bad_event), whatever a later Codex adds.
CODEX_TOOLS = ("shell_tool", "unified_exec", "apps", "plugins", "remote_plugin", "plugin_sharing", "code_mode",
               "code_mode_host", "multi_agent", "multi_agent_v2", "goals", "image_generation", "view_image",
               "browser_use", "browser_use_external", "browser_use_full_cdp_access", "computer_use", "in_app_browser",
               "in_app_local_automation", "tool_suggest", "skill_search", "skill_mcp_dependency_install", "hooks",
               "sleep_tool", "workspace_dependencies", "memories", "enable_mcp_apps", "request_permissions_tool",
               "standalone_web_search", "artifact")
CODEX_QUIET_ITEMS = ("agent_message", "reasoning", "error")  # the only items a Codex answer may hold
TOOL_USED = "tried to use a tool, so it was stopped"
KEY_SIGN_IN = "is signed in with an API key, not a plan"
SIGNED_OUT = "isn't signed in"
NOT_LOCKED = "couldn't be set to only answer, so it wasn't asked"
ASK_LIMIT_S = 30  # the slowest reply measured took 10.6 s
KILL_WAIT_S = 2.0  # after a kill, how long it waits for the process to be gone
NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW: no console flashes up on Windows
SHIMS = (".cmd", ".bat", ".ps1")  # npm's Windows launchers: they need a shell, so they're never run
REFUSED_MODEL = "refused the model"
WINDOWS = sys.platform == "win32"
MAC_EXTRA_PATH = ("/opt/homebrew/bin", "/usr/local/bin")
_shell_path_cache = None
_shell_path_lock = threading.Lock()


class Found(NamedTuple):
    kind: str
    path: str | None
    state: str  # "found", "shim" (only an npm script, which needs a shell) or "missing"


def install_spots(kind, platform=sys.platform, home=None, env=None):
    """Where each CLI's own installer puts it, beyond the PATH, in the order they're tried.

    >>> [Path(p).as_posix() for p in install_spots("codex", "win32", "C:/Users/a", {"LOCALAPPDATA": "C:/L", "APPDATA": "C:/R"})]
    ['C:/Users/a/.local/bin/codex.exe', 'C:/L/Programs/OpenAI/Codex/bin/codex.exe', 'C:/R/npm/codex.cmd']
    >>> [Path(p).as_posix() for p in install_spots("claude", "darwin", "/Users/a", {})]
    ['/Users/a/.local/bin/claude', '/Users/a/.claude/local/claude', '/opt/homebrew/bin/claude', '/usr/local/bin/claude', '/Users/a/.npm-global/bin/claude']
    """
    home = Path(home or Path.home())
    env = os.environ if env is None else env
    if platform == "win32":
        spots = [home / ".local" / "bin" / f"{kind}.exe"]
        if kind == "codex" and env.get("LOCALAPPDATA"):
            spots.append(Path(env["LOCALAPPDATA"]) / "Programs" / "OpenAI" / "Codex" / "bin" / "codex.exe")
        if env.get("APPDATA"):
            spots.append(Path(env["APPDATA"]) / "npm" / f"{kind}.cmd")
        return [str(p) for p in spots]
    spots = [home / ".local" / "bin" / kind]
    if kind == "claude":
        spots.append(home / ".claude" / "local" / "claude")
    spots += [Path("/opt/homebrew/bin") / kind, Path("/usr/local/bin") / kind, home / ".npm-global" / "bin" / kind]
    return [str(p) for p in spots]


def find_cli(kind, which=shutil.which, exists=os.path.isfile, login_shell=None, platform=sys.platform, home=None,
             env=None):
    """Where kind's CLI is: on the app's own PATH, then in its installers' usual spots, then (on a
    Mac, where an app opened from the Dock gets an empty PATH) where the person's login shell finds
    it. An npm .cmd launcher alone is reported as a shim: it can't be run without a shell.

    >>> there = lambda p: Path(p).as_posix() == "C:/Users/a/.local/bin/claude.exe"
    >>> found = find_cli("claude", which=lambda k: None, exists=there, platform="win32", home="C:/Users/a", env={})
    >>> found.state, Path(found.path).as_posix()
    ('found', 'C:/Users/a/.local/bin/claude.exe')
    >>> find_cli("codex", which=lambda k: "C:/R/npm/codex.CMD", exists=lambda p: False, platform="win32", home="C:/a", env={})
    Found(kind='codex', path='C:/R/npm/codex.CMD', state='shim')
    >>> find_cli("codex", which=lambda k: None, exists=lambda p: False, platform="win32", home="C:/a", env={})
    Found(kind='codex', path=None, state='missing')
    >>> find_cli("codex", which=lambda k: None, exists={"/Users/a/bin/codex"}.__contains__,
    ...          login_shell=lambda k: "/Users/a/bin/codex", platform="darwin", home="/Users/a", env={})
    Found(kind='codex', path='/Users/a/bin/codex', state='found')
    >>> find_cli("grok")
    Traceback (most recent call last):
    ...
    ValueError: not a CLI SnipJack asks: 'grok'
    """
    if kind not in KINDS:
        raise ValueError(f"not a CLI SnipJack asks: {kind!r}")
    shim = None
    on_path = which(kind)
    if on_path and not (ntpath.isabs(on_path) or posixpath.isabs(on_path)) or (
            on_path and os.path.dirname(os.path.abspath(on_path)) == os.getcwd()):
        on_path = None  # never one in the app's own working folder (Windows' which looks there first)
    candidates = [path for path in install_spots(kind, platform, home, env) if exists(path)]
    for path in ([on_path] if on_path else []) + candidates:
        if platform == "win32" and path.lower().endswith(SHIMS):
            shim = shim or path
            continue
        return Found(kind, path, "found")
    if platform == "darwin" and login_shell is not None:
        path = login_shell(kind)
        if path and posixpath.isabs(path) and exists(path):  # a Mac path, on any host the doctests run on
            return Found(kind, path, "found")
    return Found(kind, shim, "shim") if shim else Found(kind, None, "missing")


def shell_lookup(kind):
    """Where the person's login shell finds kind (a Mac app gets no PATH of its own), or None."""
    if kind not in KINDS:
        return None
    shell = os.environ.get("SHELL") or "/bin/zsh"
    try:
        done = subprocess.run([shell, "-lc", f"command -v {kind}"], capture_output=True, text=True, timeout=5,
                              check=False, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None
    lines = [line.strip() for line in done.stdout.splitlines() if line.strip().startswith("/")]
    return lines[-1] if lines else None


_found = {}  # kind -> (Found, when): a found path is kept until a call fails to start
LOOK_AGAIN_S = 300  # a CLI not found is looked for again after this long (it may have been installed)


def locate(kind, clock=time.monotonic, wait=True):
    """find_cli for this machine, remembered; forget(kind) when its path stops working. wait=False
    (the Tk thread): a stale miss is looked for again on a worker thread, this time answered from
    what's remembered, since on a Mac a look runs a login shell that can take seconds."""
    found, when = _found.get(kind, (None, 0.0))
    stale = found is not None and found.state != "found" and clock() - when > LOOK_AGAIN_S
    if found is None or (stale and wait):
        found = find_cli(kind, login_shell=shell_lookup if sys.platform == "darwin" else None)
        _found[kind] = (found, clock())
    elif stale:
        _found[kind] = (found, clock())  # one look at a time

        def again():
            _found[kind] = (find_cli(kind, login_shell=shell_lookup if sys.platform == "darwin" else None),
                            clock())
        threading.Thread(target=again, name="snipjack-find-cli", daemon=True).start()
    return found


def warm():
    """Look for both CLIs on a worker thread, so the first press needn't wait for it."""
    threading.Thread(target=lambda: [locate(kind) for kind in KINDS], name="snipjack-find-cli",
                     daemon=True).start()


def forget(kind):
    _found.pop(kind, None)


SIGN_IN_LIMIT_S = 15  # a status check normally takes under a second


def sign_in_command(kind, exe):
    """The CLI's own read-only "am I signed in" command.

    >>> sign_in_command("claude", "/bin/claude"), sign_in_command("codex", "/bin/codex")
    (['/bin/claude', 'auth', 'status'], ['/bin/codex', 'login', 'status'])
    """
    return [exe, "auth", "status"] if kind == "claude" else [exe, "login", "status"]


def read_sign_in(kind, code, out):
    """True signed in with a plan, "key" signed in with an API key (billed per token, so never
    used), False signed out, None when it can't tell, from the status command's exit code and
    output. Only that answer is kept: the output also names the account.

    >>> read_sign_in("claude", 0, '{"loggedIn": true, "authMethod": "claude.ai", "apiProvider": "firstParty"}')
    True
    >>> read_sign_in("claude", 0, '{"loggedIn": true, "authMethod": "console"}')
    'key'
    >>> read_sign_in("claude", 1, '{"loggedIn": false}'), read_sign_in("claude", 0, "not json")
    (False, None)
    >>> read_sign_in("codex", 0, "Logged in using ChatGPT"), read_sign_in("codex", 1, "Not logged in")
    (True, False)
    >>> read_sign_in("codex", 0, "Logged in using an API key - sk-...")
    'key'
    >>> read_sign_in("codex", 0, "something new")
    """
    if kind == "claude":
        try:
            data = json.loads(out.strip())
        except ValueError:
            return None
        signed = data.get("loggedIn") if isinstance(data, dict) else None
        if signed is True:
            plan = data.get("authMethod") == "claude.ai" and data.get("apiProvider") in (None, "firstParty")
            return True if plan else "key"
        return signed if isinstance(signed, bool) else None
    words = out.lower()
    if "not logged in" in words or (code != 0 and "logged" in words):
        return False
    if code == 0 and "logged in" in words:
        return True if "chatgpt" in words else "key"
    return None


def signed_in(kind, exe, run=subprocess.run):
    """read_sign_in for the CLI at exe, run here with the scrubbed environment and no window; None
    when it can't be run or doesn't answer in time. Slow: call it off the Tk thread.

    >>> seen = {}
    >>> class FakeDone:
    ...     returncode, stdout, stderr = 0, '{"loggedIn": true, "authMethod": "claude.ai"}', ""
    >>> def fake_run(*a, **k):
    ...     seen.update(k["env"])
    ...     return FakeDone()
    >>> signed_in("claude", "/opt/cli/claude", run=fake_run)
    True
    >>> any(k.upper() == "PATH" and "/opt/cli" in v for k, v in seen.items())
    True
    """
    try:
        done = run(sign_in_command(kind, exe), capture_output=True, text=True, encoding="utf-8", errors="replace",
                   timeout=SIGN_IN_LIMIT_S, check=False, stdin=subprocess.DEVNULL,
                   env=_env_for(exe, live=(run is subprocess.run)),
                   cwd=tempfile.gettempdir(), creationflags=NO_WINDOW if WINDOWS else 0)
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None
    out = done.stdout or ""
    if kind == "codex":  # it says it on stderr
        out += "\n" + (done.stderr or "")
    return read_sign_in(kind, done.returncode, out)


def state_words(state, signed):
    """What the options window says beside a CLI: state is Found.state, signed is signed_in's answer.

    >>> state_words("found", True), state_words("found", False), state_words("missing", None)
    ('Found', 'Not signed in', 'Not installed')
    >>> state_words("found", None)
    'Found (its sign-in could not be checked)'
    >>> state_words("shim", None)
    'Found, but only as an npm script; install the native CLI'
    >>> state_words("found", "key")
    'Signed in with an API key; sign in with your plan instead'
    """
    if state == "missing":
        return "Not installed"
    if state == "shim":
        return "Found, but only as an npm script; install the native CLI"
    if signed is False:
        return "Not signed in"
    if signed == "key":
        return "Signed in with an API key; sign in with your plan instead"
    return "Found" if signed else "Found (its sign-in could not be checked)"


_signed = {}  # kind -> signed_in's last answer this session; a run's failure may only lower it


def look_up(kind):
    """(Found, signed in or None) for this machine's kind CLI, looked for afresh (it may have just
    been installed), and remembered for pick_backend. Slow: call it off the Tk thread."""
    found = find_cli(kind, login_shell=shell_lookup if sys.platform == "darwin" else None)
    _found[kind] = (found, time.monotonic())  # replaced, never emptied: a press meanwhile needn't wait
    signed = signed_in(kind, found.path) if found.state == "found" else None
    _signed[kind] = signed
    return found, signed


def note_signed(kind, signed):
    """What a run learned of kind's sign-in, for pick_backend: signed out or on a key. A run that
    answered says nothing about how (a provider set in the CLI's own settings answers too), so
    only signed_in ever records True."""
    if signed in (False, "key"):
        _signed[kind] = signed


def pick_backend(setting, found, signed):
    """(kind, path) to ask, or ("chat", None), or (kind, None) for one chosen by name that can't
    be run. setting: "auto", a CLI kind or "chat"; found: kind -> Found; signed: kind -> what
    signed_in last said (absent: not checked). Auto takes the first CLI that's here and not known
    to be signed out or signed in with a key; a CLI chosen by name is taken as it is.

    >>> F = lambda kind, state: Found(kind, f"/bin/{kind}" if state != "missing" else None, state)
    >>> both = {"claude": F("claude", "found"), "codex": F("codex", "found")}
    >>> pick_backend("auto", both, {}), pick_backend("auto", both, {"claude": False})
    (('claude', '/bin/claude'), ('codex', '/bin/codex'))
    >>> pick_backend("auto", both, {"claude": "key", "codex": False})
    ('chat', None)
    >>> pick_backend("auto", {"claude": F("claude", "shim"), "codex": F("codex", "missing")}, {})
    ('chat', None)
    >>> pick_backend("claude", {"claude": F("claude", "shim")}, {}), pick_backend("codex", both, {"codex": False})
    (('claude', None), ('codex', '/bin/codex'))
    >>> pick_backend("chat", both, {})
    ('chat', None)
    """
    if setting in KINDS:
        here = found.get(setting)
        return setting, (here.path if here is not None and here.state == "found" else None)
    if setting == "auto":
        for kind in KINDS:
            here = found.get(kind)
            if here is not None and here.state == "found" and signed.get(kind) not in (False, "key"):
                return kind, here.path
    return "chat", None


_rechecking = set()  # kinds whose sign-in is being checked again in the background


def backend_for(setting):
    """(kind, path, skipped): pick_backend for this machine, from what's remembered (locate; looked
    for again in the background when stale, never waited on except the first time). skipped: the
    CLIs auto passed over for a sign-out or a key, each checked again in the background, so one
    signed in since is asked on the next press.

    >>> import snipper.asker as me
    >>> kept, real = (dict(me._found), dict(me._signed)), me.signed_in
    >>> now = time.monotonic()
    >>> me._found.update(claude=(Found("claude", "/c", "found"), now), codex=(Found("codex", "/x", "found"), now))
    >>> me._signed.update(claude=False, codex=True)
    >>> me.signed_in = lambda kind, exe: True  # Claude was signed in meanwhile
    >>> me.backend_for("auto")
    ('codex', '/x', ['claude'])
    >>> for _ in range(50):
    ...     if me._signed["claude"] is True:
    ...         break
    ...     time.sleep(0.02)
    >>> me.backend_for("auto")
    ('claude', '/c', [])
    >>> me.signed_in = real; me._found.clear(); me._found.update(kept[0]); me._signed.clear(); me._signed.update(kept[1])
    """
    kinds = [setting] if setting in KINDS else list(KINDS) if setting == "auto" else []
    found = {kind: locate(kind, wait=False) for kind in kinds}
    signed = dict(_signed)
    kind, path = pick_backend(setting, found, signed)
    skipped = [] if setting != "auto" else [
        k for k in KINDS[:KINDS.index(kind) if kind in KINDS else len(KINDS)]
        if found[k].state == "found" and signed.get(k) in (False, "key")]
    for k in skipped:
        if k not in _rechecking:
            _rechecking.add(k)

            def again(k=k, exe=found[k].path):
                try:
                    _signed[k] = signed_in(k, exe)
                finally:
                    _rechecking.discard(k)
            threading.Thread(target=again, name="snipjack-sign-in", daemon=True).start()
    return kind, path, skipped


def bad_event(kind, event):
    """Why a call must stop now, from one event of its JSON stream, or None. Claude's first event
    lists its tools, its MCP servers and where its key came from: anything beyond the answer tool,
    or a key, stops it. Codex is stopped at any item that isn't its message, its reasoning or a
    warning. Either way a page can't make the model do anything but answer.

    >>> init = {"type": "system", "subtype": "init", "tools": ["StructuredOutput"], "mcp_servers": [], "apiKeySource": "none"}
    >>> bad_event("claude", init), bad_event("claude", dict(init, tools=["StructuredOutput", "Bash"]))
    (None, 'tried to use a tool, so it was stopped')
    >>> bad_event("claude", dict(init, mcp_servers=[{"name": "x"}])), bad_event("claude", dict(init, apiKeySource="ANTHROPIC_API_KEY"))
    ('tried to use a tool, so it was stopped', 'is signed in with an API key, not a plan')
    >>> use = lambda name: {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": name}]}}
    >>> bad_event("claude", use("StructuredOutput")), bad_event("claude", use("WebFetch"))
    (None, 'tried to use a tool, so it was stopped')
    >>> item = lambda kind: {"type": "item.started", "item": {"type": kind}}
    >>> [bad_event("codex", item(k)) for k in ("agent_message", "reasoning", "error")]
    [None, None, None]
    >>> bad_event("codex", item("mcp_tool_call")), bad_event("codex", {"type": "turn.started"})
    ('tried to use a tool, so it was stopped', None)
    >>> bad_event("codex", {"type": "item.started", "item": "?"}), bad_event("claude", dict(init, served_by_anthropic=False))
    ('tried to use a tool, so it was stopped', 'is signed in with an API key, not a plan')
    """
    if not isinstance(event, dict):
        return None
    if kind == "claude":
        if event.get("type") == "system" and event.get("subtype") == "init":
            if event.get("apiKeySource") not in (None, "none") or event.get("served_by_anthropic") is False:
                return KEY_SIGN_IN  # a key, or a per-token provider (Bedrock, Vertex) set in its settings
            if any(tool != "StructuredOutput" for tool in event.get("tools") or []) or event.get("mcp_servers"):
                return TOOL_USED
        if event.get("type") == "assistant":
            content = (event.get("message") or {}).get("content")
            for part in content if isinstance(content, list) else []:
                if isinstance(part, dict) and part.get("type") in ("tool_use", "server_tool_use") and (
                        part.get("name") != "StructuredOutput"):
                    return TOOL_USED
        return None
    item = event.get("item")
    if str(event.get("type", "")).startswith("item.") and (
            not isinstance(item, dict) or item.get("type") not in CODEX_QUIET_ITEMS):
        return TOOL_USED
    return None


_features = {}  # codex exe -> the feature names it knows


def codex_features(exe, run=subprocess.run):
    """The feature names `codex features list` shows for the Codex at exe (cached), or () when it
    can't say (a list without shell_tool is one it can't read), and then Codex isn't asked: only
    those of CODEX_TOOLS it knows can be switched off.

    >>> seen = {}
    >>> class Done:
    ...     returncode, stdout = 0, "apps  stable  true\\nshell_tool  stable  true\\nmemories  stable  false\\n"
    >>> def fake_run(*a, **k):
    ...     seen.update(k["env"])
    ...     return Done()
    >>> sorted(codex_features("/opt/cx/codex", run=fake_run))
    ['apps', 'memories', 'shell_tool']
    >>> any(k.upper() == "PATH" and "/opt/cx" in v for k, v in seen.items())
    True
    >>> class Odd:
    ...     returncode, stdout = 0, "| Feature | State |\\n"
    >>> codex_features("/y/codex", run=lambda *a, **k: Odd())
    ()
    """
    if exe in _features:
        return _features[exe]
    try:
        done = run([exe, "features", "list"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                   timeout=SIGN_IN_LIMIT_S, check=False, stdin=subprocess.DEVNULL,
                   env=_env_for(exe, live=(run is subprocess.run)),
                   cwd=tempfile.gettempdir(), creationflags=NO_WINDOW if WINDOWS else 0)
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return ()
    names = frozenset(line.split()[0] for line in (done.stdout or "").splitlines() if line.split())
    if done.returncode != 0 or "shell_tool" not in names:
        return ()
    _features[exe] = names
    return names


def sweep(folder=None, now=None, older_s=3600):
    """Delete the work folders of calls that never finished (the app was quit partway), older than
    older_s. Returns how many went.

    >>> import tempfile as t
    >>> root = Path(t.mkdtemp()); old = root / "snipjack-ask-old"; old.mkdir(); _ = (old / "question.png").write_bytes(b"x")
    >>> os.utime(old, (0, 0)); (root / "snipjack-ask-new").mkdir(); (root / "other").mkdir()
    >>> sweep(root), sorted(p.name for p in root.iterdir())
    (1, ['other', 'snipjack-ask-new'])
    """
    folder = Path(folder or tempfile.gettempdir())
    now = time.time() if now is None else now
    gone = 0
    try:
        for path in folder.glob("snipjack-ask-*"):
            try:
                if path.is_dir() and now - path.stat().st_mtime > older_s:
                    shutil.rmtree(path, ignore_errors=True)
                    gone += 1
            except OSError:
                continue
    except OSError:
        pass
    return gone


def child_env(env):
    """The CLI's environment: this app's, without any API key a CLI would bill instead of the
    person's subscription (named in any case, since Windows doesn't care).

    >>> child_env({"PATH": "/bin", "HOME": "/h", "OPENAI_API_KEY": "k", "anthropic_api_key": "k",
    ...            "CODEX_API_KEY": "k", "ANTHROPIC_AUTH_TOKEN": "t", "XAI_API_KEY": "x", "OPENAI_ORG": "o"})
    {'PATH': '/bin', 'HOME': '/h', 'OPENAI_ORG': 'o'}
    """
    return {key: value for key, value in env.items() if key.upper() not in SCRUBBED}


def _parse_shell_path(stdout):
    """The colon-separated entries of PATH= printed by /usr/bin/env after SNIPJACK_PATH_START,
    ignoring shell banners before it and relative entries such as '.'.

    >>> _parse_shell_path("welcome!\\nPATH=/ignored\\nSNIPJACK_PATH_START\\nHOME=/u\\nPATH=/opt/homebrew/bin:/usr/bin:.:/opt/homebrew/bin\\n")
    ('/opt/homebrew/bin', '/usr/bin')
    >>> _parse_shell_path("nothing here")
    ()
    """
    lines = (stdout or "").splitlines()
    starts = [i for i, line in enumerate(lines) if line.strip() == "SNIPJACK_PATH_START"]
    if not starts:
        return ()
    path_lines = [line for line in lines[starts[-1] + 1:] if line.startswith("PATH=")]
    if not path_lines:
        return ()
    seen, out = set(), []
    for entry in path_lines[-1][len("PATH="):].split(":"):
        if entry.startswith("/") and entry not in seen:
            seen.add(entry)
            out.append(entry)
    return tuple(out)


def _mac_shell_path(run=subprocess.run):
    """The user's login-shell PATH on macOS, cached for the session (GUI apps get only system bins)."""
    global _shell_path_cache
    with _shell_path_lock:
        if _shell_path_cache is not None:
            return _shell_path_cache
    shell = os.environ.get("SHELL") or "/bin/zsh"
    try:
        done = run([shell, "-lc", "echo SNIPJACK_PATH_START; /usr/bin/env"], capture_output=True, text=True,
                   timeout=5, check=False, stdin=subprocess.DEVNULL, env=child_env(os.environ))
        found = _parse_shell_path(done.stdout)
    except (OSError, subprocess.TimeoutExpired):
        found = ()
    with _shell_path_lock:
        if _shell_path_cache is None:
            _shell_path_cache = found
        return _shell_path_cache


def cli_env(env, exe=None, platform=sys.platform, extra_path=()):
    """child_env(env) with exe's folder (and on a Mac, extra_path and MAC_EXTRA_PATH) on PATH,
    preserving Windows' case-insensitive Path key without adding a duplicate PATH.

    >>> out = cli_env({"Path": "C:\\\\Windows\\\\System32", "OPENAI_API_KEY": "k"},
    ...               exe="C:\\\\Users\\\\a\\\\.local\\\\bin\\\\claude.exe", platform="win32")
    >>> "OPENAI_API_KEY" not in out and "PATH" not in out, out["Path"].split(";")
    (True, ['C:\\\\Users\\\\a\\\\.local\\\\bin', 'C:\\\\Windows\\\\System32'])
    >>> mac = cli_env({"PATH": "/usr/bin:/bin", "ANTHROPIC_API_KEY": "k"},
    ...               exe="/Users/a/.npm-global/bin/codex", platform="darwin",
    ...               extra_path=("/Users/a/.nvm/versions/node/v22/bin", "/usr/bin"))
    >>> "ANTHROPIC_API_KEY" not in mac, mac["PATH"].split(":")
    (True, ['/Users/a/.npm-global/bin', '/usr/bin', '/bin', '/Users/a/.nvm/versions/node/v22/bin', '/opt/homebrew/bin', '/usr/local/bin'])
    """
    out = child_env(env)
    path_key = next((key for key in out if key.upper() == "PATH"), "PATH")
    sep = ";" if platform == "win32" else ":"
    parent = (ntpath if platform == "win32" else posixpath).dirname(str(exe)) if exe else ""
    candidates = ([parent] if parent else []) + out.get(path_key, "").split(sep) + list(extra_path)
    if platform == "darwin":
        candidates += list(MAC_EXTRA_PATH)
    seen, merged = set(), []
    for entry in candidates:
        if not entry:
            continue
        key = entry.lower() if platform == "win32" else entry
        if key not in seen:
            seen.add(key)
            merged.append(entry)
    if merged:
        out[path_key] = sep.join(merged)
    return out


def _env_for(exe, live=True):
    extra = _mac_shell_path() if (sys.platform == "darwin" and live) else ()
    return cli_env(os.environ, exe, extra_path=extra)


def command(kind, exe, work, picture, schema, model, features=()):
    """The CLI's command line: the absolute exe, then flags only (no words of the question, the
    instruction or About me, which go on stdin). work is the call's own empty folder, which holds
    the picture and, for Codex, the schema file and the reply file. model None: the CLI's default.
    features: the names this Codex knows (codex_features); those of CODEX_TOOLS among them are
    switched off, or with none known the two every Codex has. Both print a JSON event stream, read
    as it comes by bad_event.

    >>> argv = command("claude", "C:/u/claude.exe", Path("C:/w"), Path("C:/w/q.png"), {"type": "object"}, "sonnet")
    >>> argv[:4], argv[-2:], "--tools" in argv and argv[argv.index("--tools") + 1] == ""
    (['C:/u/claude.exe', '-p', '--model', 'sonnet'], ['--json-schema', '{"type": "object"}'], True)
    >>> all(flag in argv for flag in ("--safe-mode", "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence"))
    True
    >>> argv = command("codex", "/u/codex", Path("/w"), Path("/w/q.png"), {}, None)
    >>> [a.replace("\\\\", "/") for a in argv]  # doctest: +NORMALIZE_WHITESPACE
    ['/u/codex', 'exec', '--ephemeral', '--skip-git-repo-check', '-s', 'read-only', '--color', 'never',
     '--ignore-user-config', '--ignore-rules', '--json', '-c', 'model_reasoning_effort="low"',
     '-c', 'web_search="disabled"', '--disable', 'shell_tool', '--disable', 'unified_exec',
     '--output-schema', '/w/schema.json', '-C', '/w', '-i', '/w/q.png', '-o', '/w/reply.json', '-']
    >>> argv = command("codex", "/u/codex", Path("/w"), Path("/w/q.png"), {}, "gpt-6-luna", {"apps", "hooks", "new_thing"})
    >>> "-m" in argv, [argv[i + 1] for i, a in enumerate(argv) if a == "--disable"]
    (True, ['apps', 'hooks'])
    >>> command("claude", "claude", Path("/w"), Path("/w/q.png"), {}, None)
    Traceback (most recent call last):
    ...
    ValueError: the CLI's path must be absolute: 'claude'
    """
    if not (ntpath.isabs(str(exe)) or posixpath.isabs(str(exe))):  # either form, whatever the host
        raise ValueError(f"the CLI's path must be absolute: {exe!r}")
    exe = str(exe)
    if kind == "claude":
        return [exe, "-p", *(["--model", model] if model else []), "--tools", "", "--no-session-persistence",
                "--safe-mode", "--strict-mcp-config", "--disable-slash-commands", "--input-format", "stream-json",
                "--output-format", "stream-json", "--verbose", "--json-schema", json.dumps(schema)]
    if kind == "codex":
        off = [name for name in CODEX_TOOLS if name in features] if features else ["shell_tool", "unified_exec"]
        return [exe, "exec", "--ephemeral", "--skip-git-repo-check", "-s", "read-only", "--color", "never",
                "--ignore-user-config", "--ignore-rules", "--json", *(["-m", model] if model else []),
                "-c", 'model_reasoning_effort="low"', "-c", 'web_search="disabled"',
                *[flag for name in off for flag in ("--disable", name)],
                "--output-schema", str(work / "schema.json"), "-C", str(work),
                "-i", str(picture), "-o", str(work / "reply.json"), "-"]
    raise ValueError(f"not a CLI SnipJack asks: {kind!r}")


def stdin_for(kind, prompt, png):
    """What the CLI reads on stdin: for Claude one stream-json user message holding the picture
    and the prompt; for Codex the prompt (its picture goes as a file).

    >>> message = json.loads(stdin_for("claude", "Pick one.", b"PNG"))
    >>> [part["type"] for part in message["message"]["content"]], message["message"]["content"][1]["text"]
    (['image', 'text'], 'Pick one.')
    >>> stdin_for("codex", "Pick one.", b"PNG")
    'Pick one.'
    """
    if kind == "claude":
        return json.dumps({"type": "user", "message": {"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                         "data": base64.b64encode(png).decode("ascii")}},
            {"type": "text", "text": prompt}]}}) + "\n"
    return prompt


_SIGNED_OUT = re.compile(r"not logged in|log ?in again|please (run )?/?login|\b401\b|unauthori[sz]ed|"
                         r"invalid api key|authentication (failed|error|required)|token (has )?expired", re.I)


def _signed_out(text):
    """Whether the CLI's own error words say it isn't signed in.

    >>> _signed_out("Invalid API key. Please run /login"), _signed_out("Error: 401 Unauthorized")
    (True, True)
    >>> _signed_out("fill in my login email"), _signed_out("took 1401 ms")
    (False, False)
    """
    return bool(_SIGNED_OUT.search(text or ""))


def _trouble(text):
    """A CLI's own error words, as a few fixed words: never its words.

    >>> _trouble("Claude AI usage limit reached|1765000000"), _trouble("rate_limit_error"), _trouble("Overloaded")
    ('hit its usage limit', 'hit its usage limit', 'is busy right now')
    >>> _trouble("something else broke")
    'had an error'
    """
    text = (text or "").lower()
    if "limit" in text or "quota" in text:
        return "hit its usage limit"
    if "overloaded" in text or "capacity" in text or " 529" in text or " 503" in text:
        return "is busy right now"
    return "had an error"


def refused_model(said):
    """True when Codex's own error words say the model asked for isn't one this account may use.

    >>> refused_model("The 'gpt-6-luna' model is not supported when using Codex with a ChatGPT account.")
    True
    >>> refused_model("stream error: connection reset"), refused_model("")
    (False, False)
    """
    text = (said or "").lower()
    return "model" in text and any(words in text for words in (
        "not supported", "does not exist", "not available", "not found", "unknown model", "no access"))


def codex_errors(stdout):
    """What Codex's JSON stream said went wrong: the messages of its error and turn.failed events
    (its warnings, error items, are left out). Its own words, for refused_model and _signed_out.

    >>> codex_errors('{"type":"item.completed","item":{"type":"error","message":"Model metadata not found"}}\\n'
    ...              '{"type":"error","message":"model is not supported"}\\n'
    ...              '{"type":"turn.failed","error":{"message":"model is not supported"}}')
    'model is not supported\\nmodel is not supported'
    """
    said = []
    for line in (stdout or "").splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") == "error" and isinstance(event.get("message"), str):
            said.append(event["message"])
        elif event.get("type") == "turn.failed" and isinstance(event.get("error"), dict):
            said.append(str(event["error"].get("message") or ""))
    return "\n".join(said)


def read_reply(kind, stdout, reply_file, stderr=""):
    """(the reply's JSON data or text, None), or (None, why in a few words, never the reply's
    own words). Claude's reply is the structured_output of the stream's result event, found by
    reading every line as JSON; Codex's is the file it was told to write. A failure is read from
    the CLI's own error words only (never the prompt, which a CLI may echo), and only when there's
    no reply.

    >>> stream = '{"type":"system","subtype":"init"}\\nnot json\\n{"type":"result","subtype":"success","is_error":false,"structured_output":{"numbers":[2]}}\\n'
    >>> read_reply("claude", stream, None)
    ({'numbers': [2]}, None)
    >>> read_reply("claude", '{"type":"result","subtype":"success","is_error":true,"result":"Invalid API key. Please run /login"}', None)
    (None, "isn't signed in")
    >>> read_reply("claude", '{"type":"result","subtype":"success","is_error":true,"result":"Claude AI usage limit reached"}', None)
    (None, 'hit its usage limit')
    >>> read_reply("claude", '{"type":"result","subtype":"error_max_turns","is_error":true,"result":"x"}', None)
    (None, 'had an error')
    >>> read_reply("claude", "", None), read_reply("claude", '{"type":"result","subtype":"success","result":"hi"}', None)
    ((None, 'gave no reply'), (None, 'replied without the JSON answer'))
    >>> import tempfile
    >>> reply = Path(tempfile.mkdtemp()) / "reply.json"
    >>> _ = reply.write_text('{"numbers": [1]}', encoding="utf-8")
    >>> read_reply("codex", "", reply), read_reply("codex", "", reply.with_name("none.json"))
    (('{"numbers": [1]}', None), (None, 'gave no reply'))
    >>> read_reply("codex", '{"type":"error","message":"model not supported"}', reply)
    ('{"numbers": [1]}', None)
    >>> read_reply("codex", '{"type":"turn.failed","error":{"message":"The model is not supported"}}', reply.with_name("none.json"))
    (None, 'refused the model')
    >>> read_reply("codex", "", reply.with_name("none.json"), stderr="Error: 401 Unauthorized")
    (None, "isn't signed in")
    """
    if kind == "claude":
        result = None
        for line in (stdout or "").splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict) and event.get("type") == "result":
                result = event
        if result is None:
            return None, SIGNED_OUT if _signed_out(stderr) else "gave no reply"
        if result.get("is_error") or result.get("subtype") != "success":
            said = str(result.get("result") or "") + " " + str(result.get("subtype") or "")
            return None, SIGNED_OUT if _signed_out(said) else _trouble(said)
        data = result.get("structured_output")
        if isinstance(data, dict):
            return data, None
        return None, "replied without the JSON answer"
    try:
        text = Path(reply_file).read_text(encoding="utf-8") if reply_file is not None else ""
    except OSError:
        text = ""
    if text.strip():
        return text, None
    said = codex_errors(stdout) + "\n" + (stderr or "")
    if refused_model(said):
        return None, REFUSED_MODEL
    if _signed_out(said):
        return None, SIGNED_OUT
    if said.strip():
        return None, _trouble(said)
    return None, "gave no reply"


class _Job:
    """Windows: a job object holding the CLI and every process it starts. kill() ends them all at
    once; closing it (close) ends any still running, so a finished call leaves nothing behind."""

    def __init__(self, proc):
        import ctypes
        from ctypes import wintypes

        class Basic(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class Extended(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", Basic), ("IoInfo", ctypes.c_ulonglong * 6),
                        ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

        self.k32 = k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
        k32.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
        k32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
        k32.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
        k32.CloseHandle.argtypes = (wintypes.HANDLE,)
        self.handle = k32.CreateJobObjectW(None, None)
        if not self.handle:
            raise OSError(ctypes.get_last_error(), "CreateJobObject failed")
        info = Extended()
        info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not (k32.SetInformationJobObject(self.handle, 9, ctypes.byref(info), ctypes.sizeof(info))
                and k32.AssignProcessToJobObject(self.handle, int(proc._handle))):
            error = ctypes.get_last_error()
            self.close()
            raise OSError(error, "couldn't put the CLI in a job object")

    def kill(self):
        if self.handle:
            self.k32.TerminateJobObject(self.handle, 1)

    def close(self):
        handle, self.handle = self.handle, None
        if handle:
            self.k32.CloseHandle(handle)


class Ask:
    """One question to one CLI. run() (on a worker thread) returns (data, None) or (None, why);
    kill() (from any thread) ends the call and every process it started. Its JSON stream is read
    as it comes, and the call is killed at the first event bad_event refuses. argv, the self-test's
    stand-in, is work -> the command to run in the CLI's place, through the same pipes. After
    run(), model is the one that answered (None: the CLI's default).

    A CLI that starts a tool is stopped at once, not when it's done:
    >>> tool = ("import json, time; print(json.dumps({'type': 'item.started', 'item': {'type': 'mcp_tool_call'}}),"
    ...         " flush=True); time.sleep(20)")
    >>> started = time.monotonic()
    >>> Ask("codex", None, "q", b"x", argv=lambda work: [sys.executable, "-c", tool]).run(), time.monotonic() - started < 5
    ((None, 'tried to use a tool, so it was stopped'), True)
    """

    def __init__(self, kind, exe, prompt, png, limit=ASK_LIMIT_S, argv=None):
        self.kind, self.exe, self.prompt, self.png = kind, exe, prompt, png
        self.model = MODELS.get(kind)
        self.limit, self.argv = limit, argv
        self.proc = None
        self.job = None  # Windows: the job object the CLI runs in
        self.killed = False
        self.refused = None  # why bad_event stopped it
        self.started_ok = True  # False when the CLI couldn't be started at all: its path is forgotten
        self.retried = False  # Codex refused the model and was asked again on its default

    def run(self):
        if self.argv is None:  # how it's signed in, checked before anything goes out
            signed = _signed.get(self.kind)
            if signed is not True:
                signed = _signed[self.kind] = signed_in(self.kind, self.exe)
            if signed == "key":  # billed per token: never
                return None, KEY_SIGN_IN
            if signed is False:
                return None, SIGNED_OUT
            if self.kind == "codex" and not codex_features(self.exe):
                return None, NOT_LOCKED
        work = Path(tempfile.mkdtemp(prefix="snipjack-ask-"))
        try:
            data, why = self._once(work, self.model)
            if why == REFUSED_MODEL and self.kind == "codex" and self.model and not self.killed:
                self.model, self.retried = None, True
                data, why = self._once(work, None)  # the person's default model, once
            if why in (SIGNED_OUT, KEY_SIGN_IN):
                note_signed(self.kind, False if why == SIGNED_OUT else "key")
            return data, why
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def _once(self, work, model):
        picture = work / "question.png"
        if self.kind == "codex":  # Claude gets it on stdin: no copy on disk
            picture.write_bytes(self.png)
            (work / "schema.json").write_text(json.dumps(answer.SCHEMA), encoding="utf-8")
        reply = work / "reply.json"
        if reply.exists():
            reply.unlink()
        argv = self.argv(work) if self.argv is not None else command(
            self.kind, self.exe, work, picture, answer.SCHEMA, model,
            codex_features(self.exe) if self.kind == "codex" else ())
        env = _env_for(self.exe, live=(self.argv is None))
        if self.killed:
            return None, "stopped"
        try:
            self.proc = proc = subprocess.Popen(
                argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=str(work), env=env,
                creationflags=NO_WINDOW if WINDOWS else 0, start_new_session=not WINDOWS)
        except OSError:
            self.started_ok = False
            return None, "couldn't be started"
        if WINDOWS:
            try:
                self.job = _Job(proc)
            except OSError:
                self.job = None  # kill() falls back to taskkill's tree kill
        if self.killed:  # stopped while it was starting
            self.kill()
            return None, "stopped"
        out, err = [], []

        def feed():
            try:
                proc.stdin.write(stdin_for(self.kind, self.prompt, self.png).encode("utf-8"))
                proc.stdin.close()
            except (OSError, ValueError):
                pass

        def watch():
            for raw in iter(proc.stdout.readline, b""):
                out.append(raw)
                try:
                    why = bad_event(self.kind, json.loads(raw))
                except ValueError:
                    why = None
                if why and self.refused is None:
                    self.refused = why
                    self.kill()

        threads = [threading.Thread(target=feed, daemon=True), threading.Thread(target=watch, daemon=True),
                   threading.Thread(target=lambda: err.append(proc.stderr.read()), daemon=True)]
        for thread in threads:
            thread.start()
        try:
            proc.wait(timeout=self.limit)
        except subprocess.TimeoutExpired:
            self.kill()
            return None, f"took more than {self.limit} seconds"
        finally:
            job, self.job = self.job, None
            if job is not None:
                job.close()  # anything the CLI left running goes with it
            elif not WINDOWS:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)  # the same for its process group
                except OSError:
                    pass
            for thread in threads:
                thread.join(timeout=KILL_WAIT_S)
        if self.refused:
            return None, self.refused
        if self.killed:
            return None, "stopped"
        stdout = b"".join(out).decode("utf-8", "replace")
        return read_reply(self.kind, stdout, reply, stderr=b"".join(err).decode("utf-8", "replace"))

    def kill(self):
        """End the call: the CLI and anything it started. Waits up to KILL_WAIT_S for it to go."""
        self.killed = True
        proc = self.proc
        if proc is None:
            return
        try:
            job = self.job
            if job is not None:
                job.kill()
            elif WINDOWS:
                if proc.poll() is None:
                    taskkill = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "taskkill.exe"
                    subprocess.run([str(taskkill), "/T", "/F", "/PID", str(proc.pid)], capture_output=True,
                                   timeout=5, check=False, creationflags=NO_WINDOW)
            else:
                os.killpg(proc.pid, signal.SIGKILL)  # the group, even when the CLI itself is gone
        except (OSError, subprocess.TimeoutExpired):
            pass
        if proc.poll() is None:
            proc.kill()
        try:
            proc.wait(timeout=KILL_WAIT_S)
        except subprocess.TimeoutExpired:
            pass
