# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-11
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: On Windows a Defender attack surface reduction rule blocks the
#              unsigned cgh.exe / cghw.exe launchers pip and uv generate, so
#              cgh writes and starts `<python> -P -m cgh` there instead. These
#              tests run on every OS: the Windows layout is simulated with a
#              fake interpreter folder and an os.name switch, never a real
#              Windows API.

from __future__ import annotations

import json
import shutil
import subprocess
import sys

import pytest

from cgh.cli import commands_init as ci
from cgh.integrations import launcher
from cgh.integrations.launcher_repair import repair_repo, scan_repo

WIN_PYTHON = r"C:\Users\dev\AppData\Local\Programs\Python\Python314\python.exe"


@pytest.fixture
def windows(tmp_path, monkeypatch):
    """A simulated Windows install: an interpreter folder with python.exe and
    pythonw.exe, `cgh.exe` / `cghw.exe` on PATH, and os.name switched."""
    scripts = tmp_path / "Scripts"
    scripts.mkdir()
    python = scripts / "python.exe"
    python.write_text("")
    (scripts / "pythonw.exe").write_text("")
    monkeypatch.setattr(sys, "executable", str(python))
    monkeypatch.setattr(launcher, "is_windows", lambda: True)
    monkeypatch.setattr(launcher, "is_frozen", lambda: False)
    monkeypatch.setattr(
        shutil,
        "which",
        lambda name: {
            "cgh": r"C:\Tools\cgh.exe",
            "cghw": r"C:\Tools\cghw.exe",
        }.get(name),
    )
    return scripts


def _text(root, *parts):
    return (root.joinpath(*parts)).read_text(encoding="utf-8")


# --- what cgh writes --------------------------------------------------------


def test_server_command_is_the_interpreter_on_windows(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: r"C:\Tools\cgh.exe")
    command, args = launcher.server_command(windows=True, python=WIN_PYTHON)
    assert command == WIN_PYTHON
    assert args[:3] == ["-P", "-m", "cgh"]
    assert args[3:] == ["serve", "--root", ".", "--watch", "--reindex"]


def test_a_relative_interpreter_is_made_absolute():
    assert launcher.interpreter("python") != "python"


def test_posix_keeps_the_cgh_command_on_path(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/cgh")
    assert launcher.mcp_entry(windows=False)["command"] == "cgh"


def test_posix_without_cgh_on_path_uses_the_interpreter(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: None)
    entry = launcher.mcp_entry(windows=False, python="/usr/bin/python3")
    assert entry["command"] == "/usr/bin/python3"
    assert entry["args"][:3] == ["-P", "-m", "cgh"]


def test_the_standalone_binary_keeps_its_own_exe(monkeypatch):
    """Frozen, sys.executable is cgh itself: `-m cgh` would not start."""
    monkeypatch.setattr(launcher, "is_frozen", lambda: True)
    monkeypatch.setattr(
        shutil, "which", lambda n: r"C:\Tools\cgh.exe" if n == "cgh" else None
    )
    assert launcher.server_command(windows=True)[0] == r"C:\Tools\cgh.exe"


def test_hook_prefix_uses_forward_slashes_and_the_windowless_twin(windows):
    own = str(windows / "python.exe")
    prefix = launcher.hook_prefix(own, windows=True)
    assert prefix.endswith("pythonw.exe -P -m cgh")
    assert "\\" not in prefix


def test_hook_prefix_without_pythonw_uses_python(windows):
    (windows / "pythonw.exe").unlink()
    prefix = launcher.hook_prefix(str(windows / "python.exe"), windows=True)
    assert prefix.endswith("python.exe -P -m cgh")


def test_hook_prefix_quotes_a_path_with_a_space():
    prefix = launcher.hook_prefix(
        r"C:\Program Files\Python\python.exe",
        windows=True,
        python=r"C:\Program Files\Python\python.exe",
    )
    assert prefix == '"C:/Program Files/Python/python.exe" -P -m cgh'


@pytest.mark.parametrize("tool", ["claude", "cursor", "gemini", "bob"])
def test_setup_never_writes_a_launcher_on_windows(tmp_path_factory, windows, tool):
    root = tmp_path_factory.mktemp("repo")
    ci._install_integration(root, tool)
    written = [
        p.read_text(encoding="utf-8")
        for p in root.rglob("*.json")
        if p.parent.name in {".claude", ".cursor", ".gemini", ".bob", root.name}
    ]
    assert written
    for text in written:
        assert "cgh.exe" not in text.lower()
        assert "cghw" not in text.lower()
        assert '"command": "cgh"' not in text


def test_claude_setup_starts_server_and_hooks_through_python(tmp_path, windows):
    ci._install_integration(tmp_path, "claude")
    server = json.loads(_text(tmp_path, ".mcp.json"))["mcpServers"]["cgh"]
    assert server["command"] == str(windows / "python.exe")
    assert server["args"][:3] == ["-P", "-m", "cgh"]

    hooks = json.loads(_text(tmp_path, ".claude", "settings.local.json"))["hooks"]
    commands = [
        h["command"] for groups in hooks.values() for g in groups for h in g["hooks"]
    ]
    assert commands
    assert all("-P -m cgh" in c for c in commands)
    assert all("pythonw.exe" in c for c in commands)


def test_codex_setup_starts_through_python(tmp_path, windows):
    ci._install_integration(tmp_path, "codex")
    text = _text(tmp_path, ".codex", "config.toml")
    assert "cgh.exe" not in text
    assert "-m" in text


def test_a_second_setup_keeps_a_working_python_hook(tmp_path, windows):
    ci._install_integration(tmp_path, "claude")
    first = _text(tmp_path, ".claude", "settings.local.json")
    ci._install_integration(tmp_path, "claude")
    assert _text(tmp_path, ".claude", "settings.local.json") == first


# --- detection --------------------------------------------------------------


def _win_error(code, text):
    """The OSError Windows raises for a blocked executable, built anywhere:
    `winerror` is only a constructor argument there."""
    err = OSError(code, text)
    err.winerror = code  # type: ignore[attr-defined]
    return err


def _raises(exc):
    def run(*args, **kwargs):
        raise exc

    return run


def test_a_policy_block_is_detected():
    err = _win_error(1260, "This program is blocked by group policy")
    probe = launcher.probe_launcher(r"C:\Tools\cgh.exe", run=_raises(err))
    assert probe.blocked and not probe.ok
    assert "blocked by group policy" in probe.detail


def test_an_access_refusal_is_detected():
    probe = launcher.probe_launcher(
        r"C:\Tools\cgh.exe", run=_raises(PermissionError(13, "Access is denied"))
    )
    assert probe.blocked


def test_a_missing_launcher_is_not_a_block():
    probe = launcher.probe_launcher("cgh", run=_raises(FileNotFoundError("cgh")))
    assert not probe.ok and not probe.blocked


def test_a_working_launcher_passes():
    def run(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 0, stdout="cgh 0.21\n", stderr="")

    probe = launcher.probe_launcher(r"C:\Tools\cgh.exe", run=run)
    assert probe.ok and not probe.blocked


def test_parse_asr_actions():
    text = (
        f"{launcher.ASR_RULE_ID.upper()} 1\n"
        "d4f940ab-401b-4efc-aadc-ad5f3c50688a 2\n"
        "garbage line\n"
    )
    rules = launcher.parse_asr_actions(text)
    assert rules[launcher.ASR_RULE_ID] == "block"
    assert rules["d4f940ab-401b-4efc-aadc-ad5f3c50688a"] == "audit"


@pytest.mark.parametrize(
    ("stdout", "returncode", "expected"),
    [
        (f"{launcher.ASR_RULE_ID} 1\n", 0, "block"),
        (f"{launcher.ASR_RULE_ID} 2\n", 0, "audit"),
        (f"{launcher.ASR_RULE_ID} 0\n", 0, "off"),
        ("d4f940ab-401b-4efc-aadc-ad5f3c50688a 1\n", 0, "off"),
        ("", 0, "off"),
        ("", 1, "unknown"),
    ],
)
def test_asr_rule_state(stdout, returncode, expected):
    def run(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, returncode, stdout=stdout, stderr="")

    assert launcher.asr_rule_state(run=run, windows=True) == expected


def test_asr_rule_state_without_powershell_is_unknown():
    assert (
        launcher.asr_rule_state(
            run=_raises(FileNotFoundError("powershell")), windows=True
        )
        == "unknown"
    )


def test_asr_rule_state_off_windows_is_unknown():
    assert launcher.asr_rule_state(windows=False) == "unknown"


def test_the_explanation_names_the_rule_and_the_way_out():
    probe = launcher.Probe(r"C:\Tools\cgh.exe", False, True, "blocked by policy")
    text = "\n".join(
        launcher.explain_block(probe, "block", "python -m cgh setup repair")
    )
    assert launcher.ASR_RULE_ID in text
    assert "attack surface reduction" in text
    assert "python -m cgh" in text
    assert "setup repair" in text


def test_find_launchers_lists_what_is_on_path(windows):
    assert launcher.find_launchers(windows=True) == [
        r"C:\Tools\cgh.exe",
        r"C:\Tools\cghw.exe",
    ]
    assert launcher.find_launchers(windows=False) == []


def test_doctor_reports_a_blocked_launcher(tmp_path, windows, monkeypatch):
    from cgh.cli.commands_monitor import _launcher_findings

    err = _win_error(1260, "blocked")
    monkeypatch.setattr(subprocess, "run", _raises(err))
    monkeypatch.setattr(launcher, "asr_rule_state", lambda *a, **k: "block")
    blocked, lines = _launcher_findings(tmp_path)
    assert blocked is True
    assert any(launcher.ASR_RULE_ID in line for line in lines)
    assert any("setup repair" in line for line in lines)


def test_doctor_says_nothing_off_windows(tmp_path, monkeypatch):
    from cgh.cli.commands_monitor import _launcher_findings

    monkeypatch.setattr(launcher, "is_windows", lambda: False)
    assert _launcher_findings(tmp_path) == (None, [])


def test_doctor_lists_configs_that_still_name_a_launcher(
    tmp_path, windows, monkeypatch
):
    from cgh.cli.commands_monitor import _launcher_findings

    (tmp_path / ".mcp.json").write_text(
        json.dumps({"mcpServers": {"cgh": {"command": "cgh", "args": ["serve"]}}})
    )
    monkeypatch.setattr(
        launcher,
        "probe_launcher",
        lambda path, run=None: launcher.Probe(path, True, False, "starts"),
    )
    blocked, lines = _launcher_findings(tmp_path)
    assert blocked is False
    assert any(".mcp.json" in line for line in lines)


# --- repair -----------------------------------------------------------------


def _old_repo(root):
    """A repo configured by an older cgh: launcher commands everywhere, plus
    entries that belong to the user."""
    (root / ".claude").mkdir()
    (root / ".mcp.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "cgh": {
                        "command": "C:/Tools/cgh.exe",
                        "args": ["serve", "--root", ".", "--watch"],
                        "env": {"TOKEN": "keep-me"},
                    },
                    "other": {"command": "npx", "args": ["-y", "thing"]},
                    "sample": {"command": "python", "args": ["-m", "cgh", "serve"]},
                    "mine": {"command": "python", "args": ["server.py"]},
                }
            }
        )
    )
    (root / ".claude" / "settings.local.json").write_text(
        json.dumps(
            {
                "permissions": {"allow": ["mcp__cgh__*"]},
                "hooks": {
                    "PreToolUse": [
                        {
                            "matcher": "Bash",
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": "C:/Tools/cghw.EXE _hook_precheck_bash  # cgh-precheck-bash",
                                },
                                {"type": "command", "command": "echo mine"},
                            ],
                        }
                    ],
                    "PostToolUse": [
                        {
                            "matcher": "Bash(git commit*)",
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": "cgh index --root . 2>/dev/null || true  # cgh-reindex-on-commit",
                                    "async": True,
                                }
                            ],
                        }
                    ],
                },
            }
        )
    )
    codex = root / ".codex"
    codex.mkdir()
    (codex / "config.toml").write_text(
        '# my notes\n[mcp_servers.cgh]\ncommand = "cgh"\nargs = ["serve"]\n'
        'startup_timeout_sec = 30\n\n[mcp_servers.keep]\ncommand = "node"\n'
    )


def test_repair_rewrites_launcher_entries_and_nothing_else(tmp_path):
    _old_repo(tmp_path)
    result = repair_repo(tmp_path, python=WIN_PYTHON, windows=True)

    servers = json.loads(_text(tmp_path, ".mcp.json"))["mcpServers"]
    assert servers["cgh"]["command"] == WIN_PYTHON
    assert servers["cgh"]["args"] == [
        "-P",
        "-m",
        "cgh",
        "serve",
        "--root",
        ".",
        "--watch",
    ]
    assert servers["cgh"]["env"] == {"TOKEN": "keep-me"}
    assert servers["other"] == {"command": "npx", "args": ["-y", "thing"]}
    assert servers["mine"] == {"command": "python", "args": ["server.py"]}
    # a bare `python -m cgh` is pinned to the interpreter cgh lives in
    assert servers["sample"]["command"] == WIN_PYTHON
    assert servers["sample"]["args"] == ["-P", "-m", "cgh", "serve"]

    settings = json.loads(_text(tmp_path, ".claude", "settings.local.json"))
    assert settings["permissions"] == {"allow": ["mcp__cgh__*"]}
    pre = settings["hooks"]["PreToolUse"][0]["hooks"]
    assert pre[0]["command"].endswith(
        "-P -m cgh _hook_precheck_bash  # cgh-precheck-bash"
    )
    assert "cghw" not in pre[0]["command"].lower()
    assert pre[1]["command"] == "echo mine"
    post = settings["hooks"]["PostToolUse"][0]["hooks"][0]
    assert post["command"].endswith(
        "-P -m cgh index --root . 2>/dev/null || true  # cgh-reindex-on-commit"
    )
    assert post["async"] is True

    toml = _text(tmp_path, ".codex", "config.toml")
    assert "# my notes" in toml
    assert "startup_timeout_sec = 30" in toml
    assert '[mcp_servers.keep]\ncommand = "node"' in toml
    assert 'command = "cgh"' not in toml
    assert "-P" in toml

    assert {r.file for r in result.changed} == {
        ".mcp.json",
        ".claude/settings.local.json",
        ".codex/config.toml",
    }


def test_repair_is_idempotent(tmp_path):
    _old_repo(tmp_path)
    repair_repo(tmp_path, python=WIN_PYTHON, windows=True)
    snapshot = {
        p: p.read_text(encoding="utf-8") for p in tmp_path.rglob("*") if p.is_file()
    }
    again = repair_repo(tmp_path, python=WIN_PYTHON, windows=True)
    assert not again.changed
    assert snapshot == {
        p: p.read_text(encoding="utf-8") for p in tmp_path.rglob("*") if p.is_file()
    }


def test_scan_writes_nothing(tmp_path):
    _old_repo(tmp_path)
    before = {
        p: p.read_text(encoding="utf-8") for p in tmp_path.rglob("*") if p.is_file()
    }
    result = scan_repo(tmp_path, python=WIN_PYTHON, windows=True)
    assert result.changed and not result.written
    assert before == {
        p: p.read_text(encoding="utf-8") for p in tmp_path.rglob("*") if p.is_file()
    }


def test_repair_leaves_an_unreadable_file_alone(tmp_path):
    (tmp_path / ".mcp.json").write_text("{not json")
    result = repair_repo(tmp_path, python=WIN_PYTHON, windows=True)
    assert [r.file for r in result.unreadable] == [".mcp.json"]
    assert _text(tmp_path, ".mcp.json") == "{not json"


def test_repair_in_an_empty_repo_does_nothing(tmp_path):
    assert not repair_repo(tmp_path, python=WIN_PYTHON, windows=True).files


def test_setup_repair_command_on_windows(tmp_path, windows, capsys):
    _old_repo(tmp_path)
    ci._setup_repair(tmp_path)
    servers = json.loads(_text(tmp_path, ".mcp.json"))["mcpServers"]
    assert servers["cgh"]["command"] == str(windows / "python.exe")


def test_setup_repair_command_dry_run(tmp_path, windows):
    _old_repo(tmp_path)
    before = _text(tmp_path, ".mcp.json")
    ci._setup_repair(tmp_path, dry_run=True)
    assert _text(tmp_path, ".mcp.json") == before


def test_setup_repair_command_off_windows_changes_nothing(tmp_path, monkeypatch):
    _old_repo(tmp_path)
    monkeypatch.setattr(launcher, "is_windows", lambda: False)
    before = _text(tmp_path, ".mcp.json")
    ci._setup_repair(tmp_path)
    assert _text(tmp_path, ".mcp.json") == before


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("cgh", True),
        ("cghw", True),
        ("C:/Tools/cgh.exe", True),
        ('"C:/Program Files/cgh/cghw.EXE"', True),
        ("cgh-other", False),
        ("python", False),
        ("C:/Tools/mycgh.exe", False),
    ],
)
def test_is_launcher(command, expected):
    assert launcher.is_launcher(command) is expected


def test_rewrite_hook_keeps_everything_after_the_launcher():
    assert (
        launcher.rewrite_hook_command(
            '"C:/Program Files/cgh/cghw.EXE" _hook_guard  # tag', "py -P -m cgh"
        )
        == "py -P -m cgh _hook_guard  # tag"
    )
    assert launcher.rewrite_hook_command("echo cgh index", "py -P -m cgh") is None


def test_the_sample_mcp_json_names_no_bare_python_and_no_launcher():
    from pathlib import Path

    sample = json.loads(
        (Path(__file__).resolve().parents[2] / "mcp.json").read_text(encoding="utf-8")
    )
    for entry in sample["mcpServers"].values():
        assert not launcher.is_bare_python(entry["command"])
        assert not launcher.is_launcher(entry["command"])
        assert entry["args"][:3] == ["-P", "-m", "cgh"]


def test_setup_replaces_a_hook_an_older_cgh_wrote_through_the_launcher(
    tmp_path, windows
):
    (tmp_path / ".claude").mkdir()
    old = "C:/Tools/cghw.EXE _hook_precheck_bash  # cgh-precheck-bash"
    (tmp_path / ".claude" / "settings.local.json").write_text(
        json.dumps(
            {
                "hooks": {
                    "PreToolUse": [
                        {
                            "matcher": "Bash",
                            "hooks": [{"type": "command", "command": old}],
                        }
                    ]
                }
            }
        )
    )
    ci._install_integration(tmp_path, "claude")
    text = _text(tmp_path, ".claude", "settings.local.json")
    assert "cghw" not in text.lower()
    commands = [
        h["command"]
        for g in json.loads(text)["hooks"]["PreToolUse"]
        for h in g["hooks"]
        if "cgh-precheck-bash" in h["command"]
    ]
    assert len(commands) == 1
    assert "-P -m cgh _hook_precheck_bash" in commands[0]


def test_setup_keeps_a_launcher_hook_off_windows(tmp_path, monkeypatch):
    monkeypatch.setattr(launcher, "is_windows", lambda: False)
    monkeypatch.setattr(shutil, "which", lambda n: "/usr/bin/cgh")
    ci._install_integration(tmp_path, "claude")
    first = _text(tmp_path, ".claude", "settings.local.json")
    assert "cgh _hook_precheck_bash" in first
    ci._install_integration(tmp_path, "claude")
    assert _text(tmp_path, ".claude", "settings.local.json") == first


def test_repair_keeps_the_line_endings_of_the_codex_config(tmp_path):
    path = tmp_path / ".codex" / "config.toml"
    path.parent.mkdir()
    head = '# r\u00e9glages\r\nmodel = "o3"\r\n\r\n[mcp_servers.cgh]\r\n'.encode()
    tail = b'startup_timeout_sec = 30\r\n\r\n[mcp_servers.keep]\r\ncommand = "node"\r\n'
    path.write_bytes(head + b'command = "cgh"\r\nargs = ["serve"]\r\n' + tail)

    assert repair_repo(tmp_path, python=WIN_PYTHON, windows=True).changed
    after = path.read_bytes()
    assert after.startswith(head)
    assert after.endswith(tail)
    assert after.count(b"\r\n") == after.count(b"\n")
