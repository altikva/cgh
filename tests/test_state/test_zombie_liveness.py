# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-09-19
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Zombie liveness detection for process monitoring via /proc/stat
#              on Linux and sysctl on macOS, with ps only as a fallback.

from __future__ import annotations

import os
import subprocess
import sys
import time

import pytest

from cgh.state import pidfile
from cgh.state.pidfile import _parse_proc_stat_state, process_alive

darwin_only = pytest.mark.skipif(sys.platform != "darwin", reason="macOS sysctl path")


class TestParseState:
    def test_parse_reads_state_char(self):
        result = _parse_proc_stat_state(b"123 (proc) R 1 0")
        assert result == "R"

    def test_parse_handles_parens_in_comm(self):
        # When the command name contains parens, the parser scans from the
        # LAST close paren to find the state field, not the first.
        result = _parse_proc_stat_state(b"123 (weird ) (name) Z 1 0")
        assert result == "Z"

    def test_parse_returns_none_on_garbage(self):
        result = _parse_proc_stat_state(b"no parens here")
        assert result is None


class TestProcessAlive:
    def test_zombie_is_dead(self, monkeypatch):
        monkeypatch.setattr("os.kill", lambda pid, sig: None)
        monkeypatch.setattr("cgh.state.pidfile._process_state", lambda pid: "Z")
        assert process_alive(4242) is False

    def test_running_is_alive(self, monkeypatch):
        monkeypatch.setattr("os.kill", lambda pid, sig: None)
        monkeypatch.setattr("cgh.state.pidfile._process_state", lambda pid: "S")
        assert process_alive(4242) is True

    def test_missing_pid_is_dead(self, monkeypatch):
        def raise_lookup_error(pid, sig):
            raise ProcessLookupError()

        monkeypatch.setattr("os.kill", raise_lookup_error)
        assert process_alive(4242) is False


def _no_ps(*args, **kwargs):
    raise AssertionError("ps was started")


@darwin_only
class TestDarwinSysctl:
    """The owner probes every worker each second: on macOS that must not
    start a ps process, which cost a fork and exec per worker per second for
    every idle owner."""

    @pytest.fixture(autouse=True)
    def _fresh(self, monkeypatch):
        monkeypatch.setattr(pidfile, "_darwin_sysctl_usable", True)

    def test_live_process_without_ps(self, monkeypatch):
        monkeypatch.setattr(subprocess, "run", _no_ps)
        assert pidfile._process_state(os.getpid()) not in (None, "Z")
        assert process_alive(os.getpid()) is True

    def test_zombie_without_ps(self, monkeypatch):
        # Not waited on until the end, so the exited child stays a zombie.
        proc = subprocess.Popen([sys.executable, "-c", "pass"])
        child = proc.pid
        try:
            monkeypatch.setattr(subprocess, "run", _no_ps)
            deadline = time.monotonic() + 10
            while pidfile._process_state(child) != "Z" and time.monotonic() < deadline:
                time.sleep(0.01)
            assert pidfile._process_state(child) == "Z"
            assert process_alive(child) is False
        finally:
            monkeypatch.undo()
            proc.wait()
        assert pidfile._process_state(child) is None
        assert process_alive(child) is False

    def test_unknown_layout_falls_back_to_ps(self, monkeypatch):
        monkeypatch.setattr(pidfile, "_KINFO_PROC_SIZE", 1024)
        calls = []

        def _fake_ps(cmd, **kwargs):
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, stdout="Ss\n", stderr="")

        monkeypatch.setattr(subprocess, "run", _fake_ps)
        assert pidfile._process_state(os.getpid()) == "S"
        assert pidfile._darwin_sysctl_usable is False
        assert calls and calls[0][0] == "ps"
