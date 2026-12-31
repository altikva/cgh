# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-25
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: `cgh init` stopped by a file it cannot write: no traceback,
#              the path and the reason, the files this run left on disk and
#              the command to finish. Failures are simulated or made with a
#              directory in the way, since chmod protects nothing on Windows
#              nor for root.

from __future__ import annotations

import argparse
import errno
import json
import os
import threading
import tomllib
from pathlib import Path

import pytest

from cgh.analysis.federation import add_subrepo
from cgh.cli import commands_init
from cgh.cli.commands_init import _init_children, cmd_init
from cgh.cli.init_report import STOPPED_PREFIX, InitRun, finish_command
from cgh.integrations import skill_installer
from cgh.state import deferred_scan

_NEW_TEXT = (
    STOPPED_PREFIX,
    "left in place",
    "Nothing was written",
    "The index was not built",
    "then finish with",
)
_USER_SERVER = {"command": "other-server"}


@pytest.fixture
def project(tmp_path, monkeypatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    # The index init runs suspends the deferred scanners for the whole
    # process: give it a flag of its own, so later tests still have them.
    monkeypatch.setattr(deferred_scan, "_SUSPENDED", threading.Event())
    # The usage block then goes to CLAUDE.md, whatever this machine runs.
    monkeypatch.setattr(skill_installer, "_claude_supports_rules", lambda: False)
    root = tmp_path / "project"
    for name in (".claude", ".gemini", ".cursor"):
        (root / name).mkdir(parents=True)
    (root / "a.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    (root / ".mcp.json").write_text(
        json.dumps({"mcpServers": {"other": _USER_SERVER}}), encoding="utf-8"
    )
    return root


def _args(root: Path, **options) -> argparse.Namespace:
    values = dict(
        root=str(root),
        yes=True,
        from_="",
        no_children=False,
        secure=False,
        tools="claude,cursor,gemini",
        hide_footprint=True,
    )
    values.update(options)
    return argparse.Namespace(**values)


def _files(root: Path) -> dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in root.rglob("*")
        if p.is_file()
    }


def _listed(err: str) -> list[str]:
    lines = err.splitlines()
    start = lines.index("Created or changed by this run, and left in place:")
    listed = []
    for line in lines[start + 1 :]:
        if not line.startswith("  "):
            break
        listed.append(line.strip())
    return listed


def _fail(root: Path, capsys, **options) -> tuple[str, list[str]]:
    """Run an init that must stop; return stderr and the files it really
    created or changed, read from the disk."""
    before = _files(root)
    with pytest.raises(SystemExit) as stopped:
        cmd_init(_args(root, **options))
    assert stopped.value.code == 1
    captured = capsys.readouterr()
    everything = captured.out + captured.err
    assert "Traceback" not in everything
    assert "cgh is ready" not in everything
    key = root / ".cgh" / "auth.key"
    if key.is_file():
        assert key.read_text(encoding="utf-8").strip() not in everything
    after = _files(root)
    return captured.err, sorted(k for k, v in after.items() if before.get(k) != v)


def _refuse(monkeypatch, method: str, target: Path) -> None:
    """Make Path.<method> raise PermissionError on ``target`` only."""
    real = getattr(Path, method)

    def refused(self, *args, **kwargs):
        if self == target:
            raise PermissionError(errno.EACCES, "Permission denied", str(self))
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, method, refused)


def _retry(root: Path, capsys) -> None:
    """The cause is fixed: the same command completes the setup."""
    cmd_init(_args(root))
    captured = capsys.readouterr()
    assert "cgh is ready!" in captured.out
    servers = json.loads((root / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]
    assert servers["other"] == _USER_SERVER
    assert "cgh" in servers


@pytest.mark.parametrize(
    ("method", "refused"),
    [
        ("write_text", ".mcp.json"),
        ("write_text", ".cursor/mcp.json"),
    ],
)
def test_refused_config_file(project, capsys, monkeypatch, method, refused):
    with monkeypatch.context() as patch:
        _refuse(patch, method, project / refused)
        err, written = _fail(project, capsys)

    assert f"{STOPPED_PREFIX} {refused}: Permission denied" in err
    assert sorted(_listed(err)) == written
    assert ".cgh/config.toml" in written
    assert "The index was not built." in err
    assert "--tools claude,cursor,gemini" in err
    assert "cgh setup repair" not in err
    _retry(project, capsys)


def test_directory_in_the_way_of_claude_md(project, capsys):
    (project / "CLAUDE.md").mkdir()

    err, written = _fail(project, capsys)

    assert f"{STOPPED_PREFIX} CLAUDE.md: " in err
    assert sorted(_listed(err)) == written
    assert ".claude/settings.local.json" in written
    (project / "CLAUDE.md").rmdir()
    _retry(project, capsys)


def test_nothing_written_when_the_state_dir_is_refused(project, capsys, monkeypatch):
    with monkeypatch.context() as patch:
        _refuse(patch, "mkdir", project / ".cgh")
        err, written = _fail(project, capsys)

    assert f"{STOPPED_PREFIX} .cgh: Permission denied" in err
    assert written == []
    assert "Nothing was written." in err
    assert "left in place" not in err
    _retry(project, capsys)


def test_disk_full_names_the_file_and_lists_the_partial_write(
    project, capsys, monkeypatch
):
    target = project / ".cursor" / "mcp.json"
    real = Path.write_text

    def full(self, *args, **kwargs):
        if self == target:
            real(self, "{", encoding="utf-8")
            raise OSError(errno.ENOSPC, "No space left on device")
        return real(self, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "write_text", full)
        err, written = _fail(project, capsys)

    assert f"{STOPPED_PREFIX} .cursor/mcp.json: No space left on device" in err
    assert ".cursor/mcp.json" in _listed(err)
    assert sorted(_listed(err)) == written


def test_snapshot_survives_a_directory_that_cannot_be_searched(project, monkeypatch):
    """A mode 000 .claude/ refuses every stat under it. The state taken before
    init runs must not fail on it: there is nothing to report it yet."""
    real = os.stat
    closed = str(project / ".claude") + os.sep

    def refused(path, *args, **kwargs):
        if str(path).startswith(closed):
            raise PermissionError(errno.EACCES, "Permission denied", str(path))
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", refused)
    monkeypatch.setattr(os, "lstat", refused)

    assert InitRun(project).changes() == []


def test_git_hooks_and_a_new_empty_directory_are_listed(project, capsys, monkeypatch):
    from cgh.state import git_hooks

    # A hooks directory inside the project, without needing a git repo.
    monkeypatch.setattr(git_hooks, "_hooks_dir", lambda root: project / "githooks")
    config = project / ".codex" / "config.toml"

    real = os.replace

    def refused(src, dst, **kwargs):
        if Path(dst) == config:
            raise PermissionError(errno.EACCES, "Permission denied", str(config))
        return real(src, dst, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", refused)
        err, written = _fail(project, capsys, tools="codex")

    assert f"{STOPPED_PREFIX} .codex/config.toml: Permission denied" in err
    assert "githooks/post-merge" in written
    assert sorted(_listed(err)) == sorted([*written, ".codex/"])


def test_init_goes_on_with_codex_servers_written_inline(project, capsys):
    config = project / ".codex" / "config.toml"
    config.parent.mkdir()
    config.write_bytes(b'mcp_servers = { other = { command = "x" } }\n')

    cmd_init(_args(project, tools="codex"))
    assert "cgh is ready!" in capsys.readouterr().out
    servers = tomllib.loads(config.read_text(encoding="utf-8"))["mcp_servers"]
    assert set(servers) == {"other", "cgh"}


def test_removed_leftover_is_listed(project, capsys, monkeypatch):
    from cgh.state import guard

    ignore = project / ".bobignore"
    ignore.write_text("x\n", encoding="utf-8")
    monkeypatch.setattr(
        guard, "_remove_guard_hooks", lambda root: ignore.unlink() or []
    )
    _refuse(monkeypatch, "write_text", project / ".mcp.json")
    monkeypatch.setattr(commands_init, "_setup_ai_tools", lambda *a: None)
    monkeypatch.setattr(
        commands_init,
        "_offer_federation",
        lambda root, *a: (root / ".mcp.json").write_text("{}", encoding="utf-8"),
    )

    err, _written = _fail(project, capsys)

    assert ".bobignore (removed)" in _listed(err)


def test_failure_after_the_index_does_not_say_it_is_missing(
    project, capsys, monkeypatch
):
    def refused(root, assume_yes):
        raise PermissionError(errno.EACCES, "Permission denied", str(root / "x"))

    monkeypatch.setattr(commands_init, "_init_children", refused)

    err, _written = _fail(project, capsys)

    assert f"{STOPPED_PREFIX} x: Permission denied" in err
    assert "index was not built" not in err


def test_success_prints_none_of_the_report(project, capsys):
    cmd_init(_args(project))
    captured = capsys.readouterr()
    for text in _NEW_TEXT:
        assert text not in captured.out + captured.err


def test_an_unexpected_error_is_not_swallowed(project, capsys, monkeypatch):
    def broken(*args):
        raise RuntimeError("a bug")

    monkeypatch.setattr(commands_init, "_setup_ai_tools", broken)

    with pytest.raises(RuntimeError, match="a bug"):
        cmd_init(_args(project))
    assert STOPPED_PREFIX not in capsys.readouterr().err


def test_failed_child_is_named_with_its_cause(tmp_path, capsys, monkeypatch):
    # The child is a real process: keep it away from the user's own settings.
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    parent = tmp_path / "parent"
    (parent / ".cgh").mkdir(parents=True)
    child = tmp_path / "child"
    (child / ".cgh").mkdir(parents=True)
    add_subrepo(parent, child)
    # .gemini/ makes the child's init wire Gemini, whose settings it cannot write.
    (child / ".gemini" / "settings.json").mkdir(parents=True)

    _init_children(parent, assume_yes=True)

    out = " ".join(capsys.readouterr().out.split())
    assert "child: init failed (.gemini/settings.json: " in out


def test_finish_command_repeats_the_options(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    plain = _args(tmp_path, yes=False, tools="")
    assert finish_command(plain) == "cgh init"

    everything = _args(
        Path("other"),
        from_="seed",
        no_children=True,
        secure=True,
        hide_footprint=False,
        tools="bob",
    )
    assert finish_command(everything) == (
        "cgh init --root other --yes --from seed --tools bob "
        "--no-children --no-hide-footprint --secure"
    )
