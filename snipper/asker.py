"""Ask the person's own Claude Code or Codex CLI about a question, in the background: find the CLI,
build its locked-down command, run it with no window and no API keys in its environment, and read
its JSON reply. No screen and no Tk here: answering.py runs Ask.run on a worker thread and calls
Ask.kill from the Tk thread to stop it.

What goes to the CLI is the numbered picture and the prompt, only on stdin or in files in a fresh,
empty folder that is deleted afterwards, never on its command line. The CLI runs with its tools,
MCP servers, hooks and slash commands off, so words on a page can't make it read files or run
anything. Claude's --safe-mode also keeps the person's CLAUDE.md out; Codex has no such switch
and always adds the person's own ~/.codex/AGENTS.md (measured on 0.172; openai/codex#55157), which
SnipJack leaves alone. Without API keys in its environment a CLI can only use the person's own
subscription sign-in, never bill a key that happens to be set.
"""
import base64
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import NamedTuple

from . import answer

KINDS = ("claude", "codex")
NAMES = {"claude": "Claude", "codex": "Codex"}
MODELS = {"claude": "sonnet", "codex": "gpt-6-luna"}  # measured: right 10 of 10 each, about 3 s and 6 s
SCRUBBED = ("OPENAI_API_KEY", "CODEX_API_KEY", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "XAI_API_KEY")
ASK_LIMIT_S = 30  # the slowest reply measured took 10.6 s
KILL_WAIT_S = 2.0  # after a kill, how long it waits for the process to be gone
NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW: no console flashes up on Windows
SHIMS = (".cmd", ".bat", ".ps1")  # npm's Windows launchers: they need a shell, so they're never run
REFUSED_MODEL = "refused the model"
WINDOWS = sys.platform == "win32"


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
    candidates = [path for path in install_spots(kind, platform, home, env) if exists(path)]
    for path in ([on_path] if on_path else []) + candidates:
        if platform == "win32" and path.lower().endswith(SHIMS):
            shim = shim or path
            continue
        return Found(kind, path, "found")
    if platform == "darwin" and login_shell is not None:
        path = login_shell(kind)
        if path and os.path.isabs(path) and exists(path):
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


def locate(kind, clock=time.monotonic):
    """find_cli for this machine, remembered; forget(kind) when its path stops working."""
    found, when = _found.get(kind, (None, 0.0))
    if found is None or (found.state != "found" and clock() - when > LOOK_AGAIN_S):
        found = find_cli(kind, login_shell=shell_lookup if sys.platform == "darwin" else None)
        _found[kind] = (found, clock())
    return found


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
    """True signed in, False signed out, None when it can't tell, from the status command's exit
    code and output. Only that answer is kept: the output also names the account.

    >>> read_sign_in("claude", 0, '{"loggedIn": true, "authMethod": "claude.ai"}')
    True
    >>> read_sign_in("claude", 1, '{"loggedIn": false}'), read_sign_in("claude", 0, "not json")
    (False, None)
    >>> read_sign_in("codex", 0, "Logged in using ChatGPT"), read_sign_in("codex", 1, "Not logged in")
    (True, False)
    >>> read_sign_in("codex", 0, "something new")
    """
    if kind == "claude":
        try:
            data = json.loads(out.strip())
        except ValueError:
            return None
        signed = data.get("loggedIn") if isinstance(data, dict) else None
        return signed if isinstance(signed, bool) else None
    words = out.lower()
    if "not logged in" in words or (code != 0 and "logged" in words):
        return False
    if code == 0 and "logged in" in words:
        return True
    return None


def signed_in(kind, exe, run=subprocess.run):
    """read_sign_in for the CLI at exe, run here with the scrubbed environment and no window; None
    when it can't be run or doesn't answer in time. Slow: call it off the Tk thread."""
    try:
        done = run(sign_in_command(kind, exe), capture_output=True, text=True, timeout=SIGN_IN_LIMIT_S,
                   check=False, stdin=subprocess.DEVNULL, env=child_env(os.environ),
                   creationflags=NO_WINDOW if WINDOWS else 0)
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
    """
    if state == "missing":
        return "Not installed"
    if state == "shim":
        return "Found, but only as an npm script; install the native CLI"
    if signed is False:
        return "Not signed in"
    return "Found" if signed else "Found (its sign-in could not be checked)"


def look_up(kind):
    """(Found, signed in or None) for this machine's kind CLI. Slow: call it off the Tk thread."""
    found = locate(kind)
    return found, (signed_in(kind, found.path) if found.state == "found" else None)


def child_env(env):
    """The CLI's environment: this app's, without any API key a CLI would bill instead of the
    person's subscription (named in any case, since Windows doesn't care).

    >>> child_env({"PATH": "/bin", "HOME": "/h", "OPENAI_API_KEY": "k", "anthropic_api_key": "k",
    ...            "CODEX_API_KEY": "k", "ANTHROPIC_AUTH_TOKEN": "t", "XAI_API_KEY": "x", "OPENAI_ORG": "o"})
    {'PATH': '/bin', 'HOME': '/h', 'OPENAI_ORG': 'o'}
    """
    return {key: value for key, value in env.items() if key.upper() not in SCRUBBED}


def command(kind, exe, work, picture, schema, model):
    """The CLI's command line: the absolute exe, then flags only (no words of the question, the
    instruction or About me, which go on stdin). work is the call's own empty folder, which holds
    the picture and, for Codex, the schema file and the reply file. model None: the CLI's default.

    >>> argv = command("claude", "C:/u/claude.exe", Path("C:/w"), Path("C:/w/q.png"), {"type": "object"}, "sonnet")
    >>> argv[:4], argv[-2:], "--tools" in argv and argv[argv.index("--tools") + 1] == ""
    (['C:/u/claude.exe', '-p', '--model', 'sonnet'], ['--json-schema', '{"type": "object"}'], True)
    >>> all(flag in argv for flag in ("--safe-mode", "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence"))
    True
    >>> argv = command("codex", "/u/codex", Path("/w"), Path("/w/q.png"), {}, None)
    >>> [a.replace("\\\\", "/") for a in argv]  # doctest: +NORMALIZE_WHITESPACE
    ['/u/codex', 'exec', '--ephemeral', '--skip-git-repo-check', '-s', 'read-only', '--color', 'never',
     '--ignore-user-config', '--ignore-rules', '-c', 'model_reasoning_effort="low"', '-c', 'web_search="disabled"',
     '--disable', 'shell_tool', '--disable', 'unified_exec', '--output-schema', '/w/schema.json', '-C', '/w',
     '-i', '/w/q.png', '-o', '/w/reply.json', '-']
    >>> "-m" in command("codex", "/u/codex", Path("/w"), Path("/w/q.png"), {}, "gpt-6-luna")
    True
    >>> command("claude", "claude", Path("/w"), Path("/w/q.png"), {}, None)
    Traceback (most recent call last):
    ...
    ValueError: the CLI's path must be absolute: 'claude'
    """
    if not (os.path.isabs(exe) or Path(exe).is_absolute() or str(exe).startswith("/")):
        raise ValueError(f"the CLI's path must be absolute: {exe!r}")
    exe = str(exe)
    if kind == "claude":
        return [exe, "-p", *(["--model", model] if model else []), "--tools", "", "--no-session-persistence",
                "--safe-mode", "--strict-mcp-config", "--disable-slash-commands", "--input-format", "stream-json",
                "--output-format", "stream-json", "--verbose", "--json-schema", json.dumps(schema)]
    if kind == "codex":
        return [exe, "exec", "--ephemeral", "--skip-git-repo-check", "-s", "read-only", "--color", "never",
                "--ignore-user-config", "--ignore-rules", *(["-m", model] if model else []),
                "-c", 'model_reasoning_effort="low"', "-c", 'web_search="disabled"', "--disable", "shell_tool",
                "--disable", "unified_exec", "--output-schema", str(work / "schema.json"), "-C", str(work),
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


def _signed_out(text):
    text = text.lower()
    return any(word in text for word in ("/login", "log in", "login", "not logged", "unauthorized", "401",
                                         "invalid api key", "authentication"))


def refused_model(stderr):
    """True when Codex says the model asked for isn't one this account may use.

    >>> refused_model("ERROR: The 'gpt-6-luna' model is not supported when using Codex with a ChatGPT account.")
    True
    >>> refused_model("stream error: connection reset"), refused_model("")
    (False, False)
    """
    text = (stderr or "").lower()
    return "model" in text and any(words in text for words in (
        "not supported", "does not exist", "not available", "not found", "unknown model", "no access"))


def read_reply(kind, stdout, reply_file, stderr=""):
    """(the reply's JSON data or text, None), or (None, why in a few words, never the reply's
    own words). Claude's reply is the structured_output of the stream's result event, found by
    reading every line as JSON; Codex's is the file it was told to write.

    >>> stream = '{"type":"system","subtype":"init"}\\nnot json\\n{"type":"result","subtype":"success","is_error":false,"structured_output":{"numbers":[2]}}\\n'
    >>> read_reply("claude", stream, None)
    ({'numbers': [2]}, None)
    >>> read_reply("claude", '{"type":"result","subtype":"success","is_error":true,"result":"Invalid API key. Please run /login"}', None)
    (None, "isn't signed in")
    >>> read_reply("claude", '{"type":"result","subtype":"error_max_turns","is_error":true,"result":"x"}', None)
    (None, 'stopped with an error (error_max_turns)')
    >>> read_reply("claude", "", None), read_reply("claude", '{"type":"result","subtype":"success","result":"hi"}', None)
    ((None, 'gave no reply'), (None, 'replied without the JSON answer'))
    >>> import tempfile
    >>> reply = Path(tempfile.mkdtemp()) / "reply.json"
    >>> _ = reply.write_text('{"numbers": [1]}', encoding="utf-8")
    >>> read_reply("codex", "", reply), read_reply("codex", "", reply.with_name("none.json"))
    (('{"numbers": [1]}', None), (None, 'gave no reply'))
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
            return None, "isn't signed in" if _signed_out(stderr or "") else "gave no reply"
        if result.get("is_error") or result.get("subtype") != "success":
            if _signed_out(str(result.get("result") or "")):
                return None, "isn't signed in"
            return None, f"stopped with an error ({result.get('subtype') or 'error'})"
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
    if _signed_out(stderr or ""):
        return None, "isn't signed in"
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
    kill() (from any thread) ends the call and every process it started. argv, the self-test's
    stand-in, is work -> the command to run in the CLI's place, through the same pipes."""

    def __init__(self, kind, exe, prompt, png, model=None, limit=ASK_LIMIT_S, argv=None, env=None):
        self.kind, self.exe, self.prompt, self.png = kind, exe, prompt, png
        self.model = MODELS.get(kind) if model is None else model or None
        self.limit, self.argv = limit, argv
        self.env = child_env(os.environ if env is None else env)
        self.proc = None
        self.job = None  # Windows: the job object the CLI runs in
        self.killed = False
        self.started_ok = True  # False when the CLI couldn't be started at all: its path is forgotten

    def run(self):
        work = Path(tempfile.mkdtemp(prefix="snipjack-ask-"))
        try:
            data, why = self._once(work, self.model)
            if why == REFUSED_MODEL and self.kind == "codex" and self.model and not self.killed:
                data, why = self._once(work, None)  # the person's default model, once
            return data, why
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def _once(self, work, model):
        picture = work / "question.png"
        picture.write_bytes(self.png)
        (work / "schema.json").write_text(json.dumps(answer.SCHEMA), encoding="utf-8")
        reply = work / "reply.json"
        if reply.exists():
            reply.unlink()
        argv = self.argv(work) if self.argv is not None else command(self.kind, self.exe, work, picture,
                                                                      answer.SCHEMA, model)
        env = dict(self.env)
        if self.exe:  # an npm CLI is a node script: let it find the node beside it
            env["PATH"] = str(Path(self.exe).parent) + os.pathsep + env.get("PATH", "")
        if self.killed:
            return None, "stopped"
        try:
            self.proc = subprocess.Popen(
                argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=str(work), env=env,
                creationflags=NO_WINDOW if WINDOWS else 0, start_new_session=not WINDOWS)
        except OSError:
            self.started_ok = False
            return None, "couldn't be started"
        if WINDOWS:
            try:
                self.job = _Job(self.proc)
            except OSError:
                self.job = None  # kill() falls back to taskkill's tree kill
        if self.killed:  # stopped while it was starting
            self.kill()
            return None, "stopped"
        try:
            out, err = self.proc.communicate(stdin_for(self.kind, self.prompt, self.png).encode("utf-8"),
                                             timeout=self.limit)
        except subprocess.TimeoutExpired:
            self.kill()
            return None, f"took more than {self.limit} seconds"
        finally:
            job, self.job = self.job, None
            if job is not None:
                job.close()  # anything the CLI left running goes with it
        if self.killed:
            return None, "stopped"
        stderr = err.decode("utf-8", "replace")
        if self.kind == "codex" and model and refused_model(stderr):
            return None, REFUSED_MODEL
        return read_reply(self.kind, out.decode("utf-8", "replace"), reply, stderr=stderr)

    def kill(self):
        """End the call: the CLI and anything it started. Waits up to KILL_WAIT_S for it to go."""
        self.killed = True
        proc = self.proc
        if proc is None or proc.poll() is not None:
            return
        try:
            job = self.job
            if job is not None:
                job.kill()
            elif WINDOWS:
                taskkill = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "taskkill.exe"
                subprocess.run([str(taskkill), "/T", "/F", "/PID", str(proc.pid)], capture_output=True,
                               timeout=5, check=False, creationflags=NO_WINDOW)
            else:
                os.killpg(proc.pid, signal.SIGKILL)
        except (OSError, subprocess.TimeoutExpired):
            pass
        if proc.poll() is None:
            proc.kill()
        try:
            proc.wait(timeout=KILL_WAIT_S)
        except subprocess.TimeoutExpired:
            pass
