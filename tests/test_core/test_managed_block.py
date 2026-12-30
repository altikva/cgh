# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-30
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: cgh adds, replaces and removes its block in a file a person
#              owns without changing a byte around it, and leaves alone, by
#              name, a file it cannot edit safely.

from __future__ import annotations

import builtins
import os
from argparse import Namespace
from pathlib import Path

import pytest

import cgh.integrations.skill_installer as installer
from cgh.core.managed_block import swap_file
from cgh.state.guard import cleanup_guard_leftovers

LATIN_CRLF = b"# R\xe9gles \xe0 moi\r\n"
UTF16 = "# Règles\r\n".encode("utf-16")
START, END = b"<!-- cgh-usage:start -->", b"<!-- cgh-usage:end -->"


def _usage(root, tool="codex"):
    return installer.install_usage_guidelines(root, tool)


INSTALLERS = {"usage": _usage, "skills": installer.install_codex}


@pytest.fixture
def agents(tmp_path):
    return tmp_path / "AGENTS.md"


@pytest.mark.parametrize("kind", INSTALLERS)
@pytest.mark.parametrize(
    "raw",
    [LATIN_CRLF, b"\xef\xbb\xbf# Mine\r\n", b"a\r\nb\r\nc\n", b"a\xe9\nb\nc\r\n", b""],
)
def test_add_then_run_again(tmp_path, agents, kind, raw):
    agents.write_bytes(raw)
    agents.chmod(0o640)
    assert INSTALLERS[kind](tmp_path)
    first, stat = agents.read_bytes(), agents.stat()
    added = first.removeprefix(raw)
    assert first.startswith(raw) and added
    crlf = raw.count(b"\r\n") * 2 > raw.count(b"\n")
    assert added.count(b"\r\n") == (added.count(b"\n") if crlf else 0)
    assert stat.st_mode & 0o777 == 0o640

    INSTALLERS[kind](tmp_path)
    again = agents.stat()
    assert agents.read_bytes() == first
    assert (again.st_ino, again.st_mtime_ns) == (stat.st_ino, stat.st_mtime_ns)


@pytest.mark.parametrize("tail", [b"", b"\r\n", b"\r\napr\xe8s\r\n\r\n\r\n"])
def test_replace_keeps_what_surrounds_the_block(tmp_path, agents, tail):
    agents.write_bytes(LATIN_CRLF + START + b"\r\nold\r\n" + END + tail)
    _usage(tmp_path)
    text = agents.read_bytes()
    assert text.startswith(LATIN_CRLF + START) and b"\r\nold\r\n" not in text
    assert text.endswith(END + (tail or b"\r\n"))


def test_add_and_remove_do_not_pile_up_blank_lines(tmp_path, monkeypatch):
    target = tmp_path / "CLAUDE.md"
    target.write_bytes(LATIN_CRLF)
    seen = {True: set(), False: set()}
    for supported in (False, True) * 3:
        monkeypatch.setattr(installer, "_claude_supports_rules", lambda s=supported: s)
        _usage(tmp_path, "claude")
        seen[supported].add(target.read_bytes())
    assert seen[True] == {LATIN_CRLF + b"\r\n"}
    assert len(seen[False]) == 1


@pytest.mark.parametrize(
    "raw",
    [
        UTF16,
        b"mine\n" + START + b"\nno end\n",
        b"mine\n" + END + b"\n" + START + b"\n",
        (START + b"\nx\n" + END + b"\n") * 2,
    ],
)
def test_a_file_cgh_cannot_edit_safely_is_named(tmp_path, agents, raw, capsys):
    agents.write_bytes(raw)
    assert _usage(tmp_path) is None
    assert agents.read_bytes() == raw
    assert str(agents) in capsys.readouterr().err


def test_a_failed_write_leaves_the_original(tmp_path, agents, monkeypatch):
    agents.write_bytes(LATIN_CRLF)

    def full(*_args):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "replace", full)
    with pytest.raises(OSError, match="No space"):
        _usage(tmp_path)
    assert agents.read_bytes() == LATIN_CRLF
    assert list(tmp_path.iterdir()) == [agents]


@pytest.fixture
def umask_022():
    before = os.umask(0o022)
    yield
    os.umask(before)


@pytest.mark.parametrize("mode", [0o600, 0o640, 0o644, None])
def test_the_copy_takes_no_wider_mode_than_the_file(
    tmp_path, monkeypatch, umask_022, mode
):
    path, old = tmp_path / "config", None if mode is None else b"old"
    if old is not None:
        path.write_bytes(old)
        path.chmod(mode)
    real, copies = builtins.open, []

    def watched(file, *args, **kwargs):
        fh = real(file, *args, **kwargs)
        if str(file).endswith(".tmp"):
            # Open, and nothing written yet.
            stat = os.stat(file)
            copies.append((stat.st_size, stat.st_mode & 0o777))
        return fh

    with monkeypatch.context() as patch:
        patch.setattr(builtins, "open", watched)
        assert swap_file(path, old, b"new") == ""
    # A new file keeps the mode the umask gives.
    final = 0o644 if mode is None else mode
    [(size, copy)] = copies
    assert size == 0 and copy & ~final == 0
    assert path.read_bytes() == b"new"
    assert path.stat().st_mode & 0o777 == final


def test_a_file_changed_meanwhile_is_left_alone(tmp_path, agents, monkeypatch, capsys):
    agents.write_bytes(b"mine\n")
    # The mode is copied onto the new file after the read, before the swap.
    monkeypatch.setattr(os, "chmod", lambda *_a, **_k: agents.write_bytes(b"late\n"))
    assert _usage(tmp_path) is None
    assert agents.read_bytes() == b"late\n"
    assert str(agents) in capsys.readouterr().err


@pytest.mark.parametrize("rules_dir", [False, True])
@pytest.mark.parametrize("order", [("codex", "claude"), ("claude", "codex")])
def test_one_full_block_when_claude_md_is_a_link(
    tmp_path, agents, monkeypatch, order, rules_dir
):
    monkeypatch.setattr(installer, "_claude_supports_rules", lambda: rules_dir)
    agents.write_bytes(LATIN_CRLF)
    link = tmp_path / "CLAUDE.md"
    link.symlink_to("AGENTS.md")
    for tool in order:
        _usage(tmp_path, tool)
    text = agents.read_bytes()
    assert link.is_symlink() and text.startswith(LATIN_CRLF)
    assert text.count(START) == 1 and b"Federation, multi-repo workspaces" in text
    assert installer.claude_usage_status(tmp_path)["status"] == "ok"


def test_a_link_out_of_the_repo_is_not_followed(tmp_path, capsys):
    outside, repo = tmp_path / "shared.md", tmp_path / "repo"
    repo.mkdir()
    outside.write_bytes(b"shared\n")
    (repo / "AGENTS.md").symlink_to(outside)
    assert not _usage(repo) and not installer.install_codex(repo)
    assert outside.read_bytes() == b"shared\n"
    assert str(outside.resolve()) in capsys.readouterr().err


def test_a_link_that_loops_is_named(tmp_path, agents, monkeypatch, capsys):
    monkeypatch.setattr(installer, "_claude_supports_rules", lambda: False)
    agents.symlink_to("AGENTS.md")
    assert _usage(tmp_path) is None
    assert agents.is_symlink() and str(agents) in capsys.readouterr().err
    assert _usage(tmp_path, "claude")  # its own file, compared with the loop


def test_an_unreadable_claude_md_does_not_stop_the_migration(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(installer, "_claude_supports_rules", lambda: True)
    claude_md, real = tmp_path / "CLAUDE.md", Path.read_bytes
    claude_md.write_bytes(LATIN_CRLF)

    def refused(self):
        if self == claude_md:
            raise PermissionError(13, "Permission denied", str(self))
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", refused)
    assert _usage(tmp_path, "claude")
    assert str(claude_md) in capsys.readouterr().err


def test_a_mark_quoted_in_a_sentence_is_not_a_block(tmp_path, agents, monkeypatch):
    monkeypatch.setattr(installer, "_claude_supports_rules", lambda: True)
    raw = b"cgh writes " + START + b" before its block.\n"
    agents.write_bytes(raw)
    (tmp_path / "CLAUDE.md").symlink_to("AGENTS.md")
    _usage(tmp_path, "claude")
    assert agents.read_bytes() == raw


def test_bobignore_block_is_cut_out_exactly(tmp_path):
    block = (
        b"# >>> cgh guard (managed, do not edit) >>>\r\nkey.pem\r\n"
        b"# <<< cgh guard <<<\r\n"
    )
    ignore = tmp_path / ".bobignore"
    ignore.write_bytes(LATIN_CRLF + block + b"dist/\r\n")
    report = cleanup_guard_leftovers(tmp_path, remove_rules=True)
    assert report.bobignore_lines == ["key.pem"]
    assert ignore.read_bytes() == LATIN_CRLF + b"dist/\r\n"


def test_commands_do_not_claim_what_they_left_out(tmp_path, agents, capsys):
    from cgh.cli.commands_init import _print_init_summary, cmd_setup

    agents.write_bytes(UTF16)
    cmd_setup(Namespace(root=str(tmp_path), target="codex"))
    assert "Left as they were" in capsys.readouterr().out
    _print_init_summary()
    assert "cgh is ready!" not in capsys.readouterr().out
