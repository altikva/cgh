# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-31
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: .codex/config.toml holds the servers of the user, so the setup
#              and the repair swap it in one go: a write that is cut leaves the
#              old file, a link stays a link, a file changed meanwhile is not
#              overwritten. Servers written as one inline table get an inline
#              entry.

from __future__ import annotations

import builtins
import errno
import os
import shutil
import tomllib
from pathlib import Path

import pytest

from cgh.cli.commands_init import _install_integration
from cgh.integrations import launcher, mcp_name
from cgh.integrations.launcher_repair import repair_repo

_CONFIG = (
    b'# mine\r\nmodel = "o3"\n\r\n[mcp_servers.other]\ncommand = "x"\r\n\r\n'
    b'[mcp_servers.cgh]\r\ncommand = "cgh"\nargs = ["serve"]\r\n'
    b'startup_timeout_sec = 30\n\r\n[tui]\ntheme = "dark"\r\n'
)


@pytest.fixture(autouse=True)
def no_cli_on_path(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: None)


def _setup(root: Path) -> None:
    _install_integration(root, "codex")


def _repair(root: Path):
    return repair_repo(root, python="/opt/python", windows=True)


both = pytest.mark.parametrize("write", [_setup, _repair], ids=["setup", "repair"])


def _config(root: Path, before: bytes) -> Path:
    path = root / ".codex" / "config.toml"
    path.parent.mkdir(parents=True)
    path.write_bytes(before)
    return path


def _servers(data: bytes) -> dict:
    return tomllib.loads(data.decode())["mcp_servers"]


class _FullDisk:
    """A file open for writing that takes half of the data, then fails."""

    def __init__(self, fh):
        self._fh = fh

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self._fh.close()

    def write(self, data):
        self._fh.write(data[: len(data) // 2])
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))


def _fill_disk(monkeypatch, directory: Path) -> None:
    real = builtins.open

    def full(file, mode="r", *args, **kwargs):
        fh = real(file, mode, *args, **kwargs)
        named = isinstance(file, (str, os.PathLike))
        if named and Path(file).parent == directory and set(mode) & set("wxa"):
            return _FullDisk(fh)
        return fh

    monkeypatch.setattr(builtins, "open", full)


def test_a_setup_cut_halfway_leaves_the_old_config(tmp_path, monkeypatch):
    path = _config(tmp_path, _CONFIG)
    with monkeypatch.context() as patch:
        _fill_disk(patch, path.parent)
        with pytest.raises(OSError) as failed:
            _setup(tmp_path)
    assert failed.value.errno == errno.ENOSPC
    assert failed.value.filename == str(path)
    assert path.read_bytes() == _CONFIG
    assert os.listdir(path.parent) == ["config.toml"]


def test_a_repair_cut_halfway_leaves_the_old_config(tmp_path, monkeypatch):
    path = _config(tmp_path, _CONFIG)
    with monkeypatch.context() as patch:
        _fill_disk(patch, path.parent)
        result = _repair(tmp_path)
    assert not result.changed
    assert [item.file for item in result.unreadable] == [".codex/config.toml"]
    assert path.read_bytes() == _CONFIG
    assert os.listdir(path.parent) == ["config.toml"]


@both
def test_a_swap_that_fails_leaves_the_old_config(tmp_path, monkeypatch, write):
    path = _config(tmp_path, _CONFIG)
    real = os.replace
    refused = []

    def refuse(src, dst, **kwargs):
        if Path(dst) == path:
            refused.append(Path(src).read_bytes())
            raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), str(dst))
        return real(src, dst, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", refuse)
        if write is _setup:
            with pytest.raises(PermissionError):
                write(tmp_path)
        else:
            assert [item.file for item in write(tmp_path).unreadable] == [
                ".codex/config.toml"
            ]
    # The new config was whole, next to the old one, when the swap failed.
    [staged] = refused
    assert _servers(staged)["cgh"]["command"] != "cgh"
    assert path.read_bytes() == _CONFIG
    assert os.listdir(path.parent) == ["config.toml"]


@both
def test_only_the_values_of_the_entry_change(tmp_path, write):
    path = _config(tmp_path, _CONFIG)
    os.chmod(path, 0o640)
    mode = path.stat().st_mode

    write(tmp_path)
    after = path.read_bytes()
    head, tail = _CONFIG.split(b'"cgh"\nargs = ["serve"]')
    assert after.startswith(head) and after.endswith(tail)
    assert after != _CONFIG
    assert path.stat().st_mode == mode

    write(tmp_path)
    assert path.read_bytes() == after


@both
def test_a_linked_config_stays_a_link(tmp_path, write):
    root, real = tmp_path / "project", tmp_path / "dotfiles" / "codex.toml"
    path = _config(root, b"")
    real.parent.mkdir()
    real.write_bytes(_CONFIG)
    path.unlink()
    path.symlink_to(real)

    write(root)
    assert path.is_symlink() and path.resolve() == real.resolve()
    assert _servers(real.read_bytes())["cgh"]["command"] != "cgh"
    assert os.listdir(real.parent) == ["codex.toml"]
    assert os.listdir(path.parent) == ["config.toml"]


def test_a_link_to_a_file_not_there_yet_creates_it(tmp_path):
    root, real = tmp_path / "project", tmp_path / "codex.toml"
    path = _config(root, b"")
    path.unlink()
    path.symlink_to(real)

    _setup(root)
    assert path.is_symlink()
    assert list(_servers(real.read_bytes())) == ["cgh"]


def test_a_link_that_loops_is_left_alone_and_named(tmp_path, capsys):
    path = _config(tmp_path, b"")
    path.unlink()
    path.symlink_to(path.name)

    _setup(tmp_path)
    assert path.is_symlink()
    assert f"left {path} as it was" in capsys.readouterr().err
    assert (tmp_path / "AGENTS.md").is_file()


def test_a_config_changed_during_the_setup_is_left_alone(tmp_path, monkeypatch, capsys):
    path, theirs = _config(tmp_path, _CONFIG), b'model = "theirs"\n'
    real = mcp_name.migrate_servers

    def meanwhile(servers):
        path.write_bytes(theirs)
        return real(servers)

    monkeypatch.setattr(mcp_name, "migrate_servers", meanwhile)
    _setup(tmp_path)
    captured = capsys.readouterr()
    assert path.read_bytes() == theirs
    assert f"left {path} as it was: it changed" in captured.err
    assert "MCP server for Codex" not in captured.out
    assert os.listdir(path.parent) == ["config.toml"]


def test_a_config_changed_during_the_repair_is_left_alone(tmp_path, monkeypatch):
    path, theirs = _config(tmp_path, _CONFIG), b'model = "theirs"\n'
    real = launcher.rewrite_server

    def meanwhile(*args):
        path.write_bytes(theirs)
        return real(*args)

    monkeypatch.setattr(launcher, "rewrite_server", meanwhile)
    result = _repair(tmp_path)
    assert path.read_bytes() == theirs
    assert not result.changed
    assert "it changed" in result.unreadable[0].unreadable


@pytest.mark.parametrize(
    ("before", "why"),
    [
        (b'model = "o3"\ntoken = s3cret\n', "it is not valid TOML (line 2, column "),
        (b"x = {s3cret = 1, s3cret = 2}\n", "it is not valid TOML"),
        (b'# r\xe9glages\nmodel = "s3cret"\n', "it is not in UTF-8"),
    ],
    ids=["no-quotes", "inline-key-twice", "latin-1"],
)
def test_the_repair_does_not_quote_a_config_it_cannot_read(tmp_path, before, why):
    path = _config(tmp_path, before)
    [item] = _repair(tmp_path).unreadable
    assert item.unreadable.startswith(why)
    assert "s3cret" not in item.unreadable
    assert path.read_bytes() == before


# --- servers written as one inline table ------------------------------------


@pytest.mark.parametrize(
    "before",
    [
        b'mcp_servers = { other = { command = "x" } } # mine\r\nmodel = "o3" # fast\r\n',
        b'mcp_servers = {a = {command = "x"}, b = {command = "y"}} # mine\n[tui]\nx = 1\n',
        b'mcp_servers = { other.command = "x" } # mine\n',
        b"mcp_servers = {} # mine\n",
    ],
    ids=["one", "two", "dotted", "empty"],
)
def test_inline_servers_get_an_inline_entry(tmp_path, capsys, before):
    path = _config(tmp_path, before)

    _setup(tmp_path)
    after = path.read_bytes()
    servers = _servers(after)
    assert servers.pop("cgh")["command"]
    assert servers == _servers(before)
    assert after.startswith(b"mcp_servers = {")
    assert after.partition(b"} # mine")[2] == before.partition(b"} # mine")[2]
    assert "as it was" not in capsys.readouterr().err

    _setup(tmp_path)
    assert path.read_bytes() == after


@pytest.mark.parametrize(
    "servers",
    [
        b'codegraph = { command = "old", startup_timeout_sec = 90 }',
        b'codegraph = { command = "old", startup_timeout_sec = 90 }, a = { command = "x" }',
        b'a = { command = "x" }, codegraph = { command = "old", startup_timeout_sec = 90 }',
        b'codegraph = { startup_timeout_sec = 90 }, cgh = { command = "old" }',
    ],
    ids=["alone", "first", "last", "both"],
)
def test_an_inline_entry_under_the_old_name_moves(tmp_path, servers):
    path = _config(tmp_path, b"mcp_servers = { " + servers + b" } # mine\n")

    _setup(tmp_path)
    after = path.read_bytes()
    found = _servers(after)
    entry = found.pop("cgh")
    assert entry["command"] != "old"
    assert entry["startup_timeout_sec"] == 90
    assert found == ({"a": {"command": "x"}} if b"a = {" in servers else {})
    assert after.endswith(b"} # mine\n")

    _setup(tmp_path)
    assert path.read_bytes() == after


def test_inline_servers_that_would_not_read_back_are_left_alone(
    tmp_path, monkeypatch, capsys
):
    import tomlkit
    from tomlkit.items import InlineTable

    class Broken(InlineTable):
        def as_string(self) -> str:
            return "{"

    empty = tomlkit.inline_table()
    monkeypatch.setattr(
        tomlkit, "inline_table", lambda: Broken(empty.value, empty.trivia, new=True)
    )
    before = b'mcp_servers = { other = { command = "x" } }\n'
    path = _config(tmp_path, before)

    _setup(tmp_path)
    captured = capsys.readouterr()
    assert path.read_bytes() == before
    assert f"left {path} as it was" in captured.err
    assert "MCP server for Codex" not in captured.out
    assert (tmp_path / "AGENTS.md").is_file()
