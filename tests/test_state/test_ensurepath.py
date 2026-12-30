# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-06-05
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Tests for the ensurepath helper: PATH detection, Windows to MSYS
#              conversion, environment classification, profile selection, and
#              idempotent profile editing.

from __future__ import annotations

import argparse

import pytest

from cgh.cli.commands_ensurepath import cmd_ensurepath
from cgh.state import ensurepath as ep


class TestIsOnPath:
    def test_present(self):
        assert ep.is_on_path("/opt/bin", path_env="/usr/bin:/opt/bin:/bin") is True

    def test_absent(self):
        assert ep.is_on_path("/opt/bin", path_env="/usr/bin:/bin") is False

    def test_normalizes_trailing_slash(self):
        assert ep.is_on_path("/opt/bin/", path_env="/opt/bin") is True


class TestToMsysPath:
    def test_drive_letter(self):
        assert ep.to_msys_path(r"C:\Users\x\Scripts") == "/c/Users/x/Scripts"

    def test_already_posix(self):
        assert ep.to_msys_path("/usr/local/bin") == "/usr/local/bin"

    def test_lowercases_drive(self):
        assert ep.to_msys_path(r"D:\Tools") == "/d/Tools"


class TestDetectEnv:
    def test_gitbash(self):
        assert ep.detect_env({"MSYSTEM": "MINGW64"}) == "gitbash"

    def test_falls_through_to_posix(self, monkeypatch):
        # No MSYSTEM, not nt -> macos or linux depending on the host.
        assert ep.detect_env({}) in ("macos", "linux", "wsl")


class TestShellProfile:
    def test_zsh(self, tmp_path):
        p = ep.shell_profile({"SHELL": "/bin/zsh"}, home=tmp_path)
        assert p == tmp_path / ".zshrc"

    def test_bash(self, tmp_path):
        p = ep.shell_profile({"SHELL": "/usr/bin/bash"}, home=tmp_path)
        assert p == tmp_path / ".bashrc"

    def test_unknown_falls_back_to_profile(self, tmp_path):
        p = ep.shell_profile({"SHELL": "/bin/fish"}, home=tmp_path)
        assert p == tmp_path / ".profile"


class TestPathValueFor:
    def test_gitbash_converts(self):
        assert ep.path_value_for("gitbash", r"C:\py\Scripts") == "/c/py/Scripts"

    def test_linux_keeps(self):
        assert ep.path_value_for("linux", "/home/x/.local/bin") == "/home/x/.local/bin"


class TestAppendToProfile:
    def test_adds_export_line(self, tmp_path):
        profile = tmp_path / ".bashrc"
        result = ep.append_to_profile(profile, "/c/py/Scripts")
        assert result == "added"
        body = profile.read_text()
        assert 'export PATH="$PATH:/c/py/Scripts"' in body
        assert ep.MARKER in body

    def test_idempotent(self, tmp_path):
        profile = tmp_path / ".bashrc"
        ep.append_to_profile(profile, "/c/py/Scripts")
        first = profile.read_text()
        result = ep.append_to_profile(profile, "/c/py/Scripts")
        assert result == "already"
        assert profile.read_text() == first  # unchanged

    def test_preserves_existing_content(self, tmp_path):
        profile = tmp_path / ".bashrc"
        profile.write_text("# my stuff\nexport FOO=1\n")
        ep.append_to_profile(profile, "/opt/bin")
        body = profile.read_text()
        assert "export FOO=1" in body
        assert "/opt/bin" in body

    def test_creates_missing_profile(self, tmp_path):
        profile = tmp_path / "sub" / ".profile"
        ep.append_to_profile(profile, "/opt/bin")
        assert profile.exists()

    @pytest.mark.parametrize(
        ("before", "separator"),
        [
            (b"# r\xe9glages\nexport FOO=1\n", b"\n"),
            (b"# r\xe9glages\r\nexport FOO=1\r\n", b"\n"),
            (b"# r\xe9glages\r\nexport FOO=1", b"\n\n"),
        ],
        ids=["not-utf8", "not-utf8-crlf", "crlf-open-end"],
    )
    def test_keeps_the_bytes_of_the_profile(self, tmp_path, before, separator):
        """The added lines always end with a line feed: a shell takes the
        carriage return of a blank line for a command."""
        profile = tmp_path / ".zshrc"
        profile.write_bytes(before)
        line = f'export PATH="$PATH:/opt/bin"  {ep.MARKER}\n'.encode()

        assert ep.append_to_profile(profile, "/opt/bin") == "added"
        assert profile.read_bytes() == before + separator + line

        assert ep.append_to_profile(profile, "/opt/bin") == "already"
        assert profile.read_bytes() == before + separator + line

    def test_leaves_a_utf16_profile_alone(self, tmp_path, monkeypatch, capsys):
        """UTF-8 lines at the end of a UTF-16 file would damage it. The command
        then fails, since the PATH is not set, and gives the line to add."""
        profile = tmp_path / ".zshrc"
        before = "export FOO=1\r\n".encode("utf-16")
        profile.write_bytes(before)
        monkeypatch.setattr(ep, "scripts_dir", lambda: "/opt/cgh-bin")
        monkeypatch.setattr(ep, "is_on_path", lambda _dir: False)
        monkeypatch.setattr(ep, "detect_env", lambda: "linux")
        monkeypatch.setattr(ep, "shell_profile", lambda: profile)

        with pytest.raises(SystemExit) as stopped:
            cmd_ensurepath(argparse.Namespace(yes=True))

        captured = capsys.readouterr()
        assert stopped.value.code == 1
        assert profile.read_bytes() == before
        assert f"left {profile} as it was" in captured.err
        assert 'export PATH="$PATH:/opt/cgh-bin"' in captured.out
        assert "added" not in captured.out.replace(ep.MARKER, "")
        assert "Already" not in captured.out
