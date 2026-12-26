# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-11
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: How cgh starts itself from a client config on Windows.
#              pip and uv generate unsigned `cgh.exe` / `cghw.exe` launchers,
#              and the Microsoft Defender attack surface reduction rule
#              "Block executable files from running unless they meet a
#              prevalence, age, or trusted list criterion" blocks them: every
#              MCP start and every hook then fails. On Windows cgh therefore
#              writes `<absolute python> -P -m cgh ...` and never a launcher.
#                server_command       the command and arguments for the MCP server
#                hook_prefix          the command prefix of a hook
#                shell_path           a path a hook command can start with
#                probe_launcher       does the launcher on PATH start at all
#                asr_rule_state       what the Defender rule is set to
#                explain_block        what to tell the user when it is blocked
#              Every function takes `windows` and `python` so the Windows
#              layout can be simulated on any OS.

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass

# The Defender attack surface reduction rule that blocks the launchers.
ASR_RULE_ID = "01443614-cd74-433a-b99e-2ecdc07bfc25"
ASR_RULE_NAME = (
    "Block executable files from running unless they meet a prevalence, "
    "age, or trusted list criterion"
)

# Windows error codes a blocked executable raises: access denied, a file
# flagged as a virus, "blocked by group policy", and the code-integrity pair.
_BLOCKED_WINERRORS = frozenset({5, 225, 1260, 4551, 4552})

# What the ASR action values mean in Get-MpPreference.
_ASR_ACTIONS = {0: "off", 1: "block", 2: "audit", 6: "warn"}

# The module invocation every client config and hook uses on Windows.
MODULE_ARGS = ["-P", "-m", "cgh"]

_LAUNCHER_NAMES = frozenset({"cgh", "cghw"})
_BARE_PYTHONS = frozenset({"python", "python3", "py"})

Runner = Callable[..., "subprocess.CompletedProcess[str]"]


def is_windows() -> bool:
    return os.name == "nt"


def _win(windows: bool | None) -> bool:
    return is_windows() if windows is None else windows


def is_frozen() -> bool:
    """True in the standalone binary, where sys.executable is cgh itself and
    there is no interpreter to start `-m cgh` with."""
    return bool(getattr(sys, "frozen", False))


def uses_interpreter(windows: bool | None = None) -> bool:
    """True where cgh starts itself through a Python interpreter rather than
    the generated launcher: Windows, outside the standalone binary."""
    return _win(windows) and not is_frozen()


def interpreter(python: str | None = None) -> str:
    """Absolute path of the interpreter cgh is installed in."""
    path = python or sys.executable
    return path if _is_absolute(path) else os.path.abspath(path)


def _is_absolute(path: str) -> bool:
    return os.path.isabs(path) or bool(re.match(r"^[A-Za-z]:[\\/]", path))


def _basename(path: str) -> str:
    return path.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]


def windowless_interpreter(python: str) -> str:
    """`pythonw.exe` beside `python.exe` when it exists, else `python`.

    A hook fires on every tool call; a console interpreter makes Windows open
    a console for each one when the client has none. `pythonw.exe` is the
    same interpreter built for the GUI subsystem, so no window appears, and
    stdin and stdout stay the pipes the hook protocol needs."""
    folder, name = os.path.split(python.replace("\\", "/"))
    if name.lower() == "python.exe":
        twin = f"{folder}/pythonw.exe" if folder else "pythonw.exe"
        if os.path.exists(twin) or os.path.exists(twin.replace("/", os.sep)):
            return twin
    return python


def shell_path(path: str, windows: bool | None = None) -> str:
    """An executable path a hook command can start with on every shell.

    Claude Code on Windows runs hook commands through Git Bash, which reads
    the backslashes of `C:\\Users\\...\\python.exe` as escapes and looks for
    `C:Users...python.exe`. Forward slashes work in Git Bash and cmd alike; a
    path with a space is quoted. Other platforms get the path unchanged."""
    if not _win(windows):
        return path
    path = path.replace("\\", "/")
    return f'"{path}"' if " " in path else path


def server_command(
    windows: bool | None = None, python: str | None = None
) -> tuple[str, list[str]]:
    """The command and arguments a client config starts the MCP server with.

    On Windows that is the interpreter by absolute path, never a launcher."""
    serve = ["serve", "--root", ".", "--watch", "--reindex"]
    if uses_interpreter(windows):
        return interpreter(python), [*MODULE_ARGS, *serve]
    for name in ("cghw", "cgh") if _win(windows) else ("cgh",):
        found = shutil.which(name)
        if found:
            return found, serve
    # -P: the client starts this from inside the repo, which must not be
    # able to shadow the installed `cgh` package.
    return interpreter(python), [*MODULE_ARGS, *serve]


def mcp_entry(windows: bool | None = None, python: str | None = None) -> dict:
    """The `mcpServers` entry `cgh setup` writes.

    Off Windows a `cgh` on PATH stays the bare command, so a config shared
    through git works on every machine."""
    if not uses_interpreter(windows) and shutil.which("cgh"):
        return {
            "command": "cgh",
            "args": ["serve", "--root", ".", "--watch", "--reindex"],
        }
    command, args = server_command(windows, python)
    return {"command": command, "args": args}


def hook_prefix(
    command: str, windows: bool | None = None, python: str | None = None
) -> str:
    """The prefix of a hook command, for an MCP entry whose command is `command`.

    An interpreter command becomes `<python> -P -m cgh`, on Windows the
    windowless twin when there is one; anything else is the launcher path."""
    win = _win(windows)
    own = interpreter(python)
    if command == own:
        exe = windowless_interpreter(command) if win else command
        return f"{shell_path(exe, win)} {' '.join(MODULE_ARGS)}"
    return shell_path(command, win)


# --- detection -------------------------------------------------------------


@dataclass(frozen=True)
class Probe:
    """Whether one launcher starts. `blocked` is True only for a failure that
    looks like policy, so a launcher that is merely absent is not reported."""

    path: str
    ok: bool
    blocked: bool
    detail: str


def find_launchers(windows: bool | None = None) -> list[str]:
    """The cgh launchers on PATH, console one first. Empty off Windows."""
    if not _win(windows):
        return []
    found: list[str] = []
    for name in ("cgh", "cghw"):
        path = shutil.which(name)
        if path and path not in found:
            found.append(path)
    return found


def probe_launcher(path: str, run: Runner | None = None) -> Probe:
    """Start `path --version` and say whether Windows let it run."""
    run = run or subprocess.run
    try:
        done = run(
            [path, "--version"],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return Probe(path, False, False, "did not answer within 20 s")
    except OSError as exc:
        code = getattr(exc, "winerror", None)
        blocked = code in _BLOCKED_WINERRORS or isinstance(exc, PermissionError)
        return Probe(path, False, blocked, str(exc).strip())
    if done.returncode == 0:
        return Probe(path, True, False, "starts")
    return Probe(path, False, False, (done.stderr or done.stdout or "").strip()[:200])


def parse_asr_actions(text: str) -> dict[str, str]:
    """Parse `<guid> <action>` lines into {guid: off|block|audit|warn}."""
    rules: dict[str, str] = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) != 2 or not parts[1].lstrip("-").isdigit():
            continue
        rules[parts[0].lower()] = _ASR_ACTIONS.get(int(parts[1]), "unknown")
    return rules


_ASR_QUERY = (
    "$p = Get-MpPreference; "
    "$ids = @($p.AttackSurfaceReductionRules_Ids); "
    "$acts = @($p.AttackSurfaceReductionRules_Actions); "
    'for ($i = 0; $i -lt $ids.Count; $i++) { "$($ids[$i]) $($acts[$i])" }'
)


def asr_rule_state(run: Runner | None = None, windows: bool | None = None) -> str:
    """What the Defender rule that blocks the launchers is set to:
    `block`, `audit`, `warn`, `off` (not configured), or `unknown` when
    Defender cannot be asked (another antivirus, a policy that hides it)."""
    if not _win(windows):
        return "unknown"
    run = run or subprocess.run
    try:
        done = run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", _ASR_QUERY],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    if done.returncode != 0:
        return "unknown"
    rules = parse_asr_actions(done.stdout or "")
    if not rules:
        return "off" if (done.stdout or "").strip() == "" else "unknown"
    return rules.get(ASR_RULE_ID, "off")


def explain_block(probe: Probe, asr: str, repair: str) -> list[str]:
    """Plain lines that say what blocked the launcher and what to run."""
    lines = [
        f"{probe.path} is blocked from starting: {probe.detail or 'access refused'}",
    ]
    if asr == "block":
        lines.append(
            "Cause: the Microsoft Defender attack surface reduction rule "
            f'"{ASR_RULE_NAME}" ({ASR_RULE_ID}) is set to block. pip and uv '
            "generate an unsigned launcher, which that rule refuses."
        )
    else:
        lines.append(
            "Likely cause: the Microsoft Defender attack surface reduction rule "
            f'"{ASR_RULE_NAME}" ({ASR_RULE_ID}), or another policy that '
            "refuses unsigned launchers."
        )
    lines.append(
        "cgh does not need the launcher: start it through the interpreter, "
        "`python -m cgh <command>`."
    )
    lines.append(f"To repair the configs already written here, run: {repair}")
    return lines


# --- recognising and rewriting a written command ---------------------------

_HOOK_LAUNCHER_RE = re.compile(
    r"""^(?P<exe>"[^"]+"|'[^']+'|\S+)(?P<rest>(?:\s.*)?)$""", re.DOTALL
)


def is_launcher(command: str) -> bool:
    """True for `cgh`, `cghw`, `cgh.exe`, an absolute path to either."""
    name = _basename(command.strip().strip("\"'")).lower()
    return name.removesuffix(".exe") in _LAUNCHER_NAMES


def is_bare_python(command: str) -> bool:
    """True for a `python` that names no path, so PATH decides which one."""
    if _basename(command) != command.strip():
        return False
    return command.strip().lower().removesuffix(".exe") in _BARE_PYTHONS


def rewrite_server(entry: dict, command: str, python_args: list[str]) -> bool:
    """Point one `mcpServers` entry at the interpreter. Returns True if it
    changed. Only an entry that starts cgh through a launcher, or through a
    bare `python -m cgh`, is touched; its other fields (env, cwd, timeout,
    alwaysAllow) stay."""
    current = entry.get("command")
    if not isinstance(current, str):
        return False
    args = entry.get("args")
    args = [str(a) for a in args] if isinstance(args, list) else []
    if is_launcher(current):
        new_args = [*python_args, *args]
    elif is_bare_python(current) and _runs_cgh_module(args):
        new_args = _with_isolation(args)
    else:
        return False
    if current == command and args == new_args:
        return False
    entry["command"] = command
    entry["args"] = new_args
    return True


def _runs_cgh_module(args: list[str]) -> bool:
    return any(a == "-m" for a in args) and "cgh" in args


def _with_isolation(args: list[str]) -> list[str]:
    return args if "-P" in args else ["-P", *args]


def starts_with_launcher(command: str) -> bool:
    """True when a hook command starts with a cgh launcher."""
    match = _HOOK_LAUNCHER_RE.match(command.strip())
    return match is not None and is_launcher(match.group("exe"))


def rewrite_hook_command(command: str, prefix: str) -> str | None:
    """`command` with its leading launcher replaced by `prefix`, or None when
    it does not start with a cgh launcher. Everything after the launcher,
    including a trailing `# marker`, is kept as written."""
    match = _HOOK_LAUNCHER_RE.match(command.strip())
    if match is None or not is_launcher(match.group("exe")):
        return None
    return f"{prefix}{match.group('rest')}"
