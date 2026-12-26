# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-05
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: A write into a shared knowledge store whose directory is denied
#              (a mode 000 ~/.cgh/, a sandbox) fails the same way on every
#              supported Python: SharedStoreUnavailable, one line naming the
#              store, and for `cgh knowledge promote` exit 1 without a
#              traceback. Path.mkdir surfaced the denial from is_dir() up to
#              Python 3.13 and from mkdir on 3.14, so the denial is simulated
#              at os.mkdir and os.stat for both errnos (EACCES from a mode,
#              EPERM from a sandbox) and checked once against a real mode 000
#              directory.
from __future__ import annotations

import errno
import json
import os
import sys
from argparse import Namespace
from pathlib import Path

import pytest

from cgh.cli.commands_knowledge import cmd_knowledge
from cgh.errors import SharedStoreUnavailable
from cgh.state.call_log import (
    knowledge_record,
    promote_knowledge,
    reset_for_tests,
    shared_store_path,
)

ERRNOS = pytest.mark.parametrize(
    "code", [errno.EACCES, errno.EPERM], ids=["EACCES", "EPERM"]
)

STORE = "org-platform"


@pytest.fixture
def global_dir(tmp_path, monkeypatch):
    """A redirected ~/.cgh/ so shared stores land under the test's tmp dir."""
    gdir = tmp_path / "home" / ".cgh"
    gdir.mkdir(parents=True)
    monkeypatch.setattr("cgh.core.config.GLOBAL_DIR", gdir)
    reset_for_tests()
    yield gdir
    reset_for_tests()


def _repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / ".cgh").mkdir(parents=True)
    knowledge_record("a decision", "body", kind="decision", repo_root=root)
    return root


def _deny(monkeypatch: pytest.MonkeyPatch, denied: Path, code: int) -> None:
    """Make every stat and mkdir of a path under ``denied`` raise
    PermissionError(code), the way a directory that refuses the lookup does."""
    prefix = str(denied)

    def _under(path) -> bool:
        if isinstance(path, int):
            return False
        text = os.fspath(path)
        if isinstance(text, bytes):
            text = os.fsdecode(text)
        return text == prefix or text.startswith(prefix + os.sep)

    real_stat, real_mkdir = os.stat, os.mkdir

    def stat(path, *args, **kwargs):
        if _under(path):
            raise PermissionError(code, os.strerror(code), os.fspath(path))
        return real_stat(path, *args, **kwargs)

    def mkdir(path, *args, **kwargs):
        if _under(path):
            raise PermissionError(code, os.strerror(code), os.fspath(path))
        return real_mkdir(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", stat)
    monkeypatch.setattr(os, "mkdir", mkdir)


def _promote_args(src: Path, **kw) -> Namespace:
    base = dict(
        knowledge_cmd="promote", from_=str(src), to=STORE, since="", tags="",
        kinds="", no_notes=False, pr="", branch="b", commit="c", session="",
        archive="", dry_run=False, json=False,
    )  # fmt: skip
    base.update(kw)
    return Namespace(**base)


def _assert_one_line_naming_the_store(text: str) -> None:
    assert "\n" not in text.strip()
    assert repr(STORE) in text
    assert "not accessible" in text
    assert "Traceback" not in text


@ERRNOS
def test_promote_into_a_denied_shared_store_raises_one_line(
    tmp_path, global_dir, monkeypatch, code
):
    repo = _repo(tmp_path)
    _deny(monkeypatch, global_dir, code)

    with pytest.raises(SharedStoreUnavailable) as info:
        promote_knowledge(repo, to_namespace=STORE)
    assert info.value.name == STORE
    assert isinstance(info.value.__cause__, PermissionError)
    _assert_one_line_naming_the_store(str(info.value))
    assert os.strerror(code) in str(info.value)


@ERRNOS
def test_record_into_a_denied_shared_store_raises_one_line(
    tmp_path, global_dir, monkeypatch, code
):
    _deny(monkeypatch, global_dir, code)

    with pytest.raises(SharedStoreUnavailable) as info:
        knowledge_record("x", "y", kind="gotcha", repo_root=tmp_path, namespace=STORE)
    _assert_one_line_naming_the_store(str(info.value))


@ERRNOS
def test_cli_promote_into_a_denied_shared_store_exits_1_on_one_line(
    tmp_path, global_dir, monkeypatch, capsys, code
):
    repo = _repo(tmp_path)
    _deny(monkeypatch, global_dir, code)

    with pytest.raises(SystemExit) as info:
        cmd_knowledge(_promote_args(repo))
    assert info.value.code == 1
    out = capsys.readouterr()
    assert out.out == ""
    assert out.err.startswith("cgh knowledge promote: ")
    _assert_one_line_naming_the_store(out.err)


@ERRNOS
def test_cli_promote_json_into_a_denied_shared_store_exits_1(
    tmp_path, global_dir, monkeypatch, capsys, code
):
    repo = _repo(tmp_path)
    _deny(monkeypatch, global_dir, code)

    with pytest.raises(SystemExit) as info:
        cmd_knowledge(_promote_args(repo, json=True))
    assert info.value.code == 1
    out = capsys.readouterr().out
    _assert_one_line_naming_the_store(json.loads(out)["error"])


def test_promote_still_writes_when_nothing_is_denied(tmp_path, global_dir):
    repo = _repo(tmp_path)
    assert promote_knowledge(repo, to_namespace=STORE)["copied"] == 1
    assert shared_store_path(STORE).is_file()


@pytest.mark.skipif(
    sys.platform == "win32" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="a mode 000 directory denies nothing on Windows or to root",
)
@pytest.mark.parametrize("store_exists", [False, True], ids=["new", "existing"])
def test_cli_promote_with_global_dir_in_mode_000(
    tmp_path, global_dir, capsys, store_exists
):
    """The real thing, no simulation: EACCES from the directory's mode, for a
    store promote would create and for one that is already there."""
    repo = _repo(tmp_path)
    if store_exists:
        promote_knowledge(repo, to_namespace=STORE)
        reset_for_tests()
        knowledge_record("another", "body", kind="decision", repo_root=repo)
    global_dir.chmod(0o000)
    try:
        with pytest.raises(SystemExit) as info:
            cmd_knowledge(_promote_args(repo))
    finally:
        global_dir.chmod(0o700)
    assert info.value.code == 1
    _assert_one_line_naming_the_store(capsys.readouterr().err)
