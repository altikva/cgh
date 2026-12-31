# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-06-06
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: find_cgh_root walks up to the nearest .cgh/, the way
#              git finds its repo root, so cgh works from any subdirectory.

from __future__ import annotations

import pytest

from cgh.core.config import find_cgh_root


def test_finds_in_current_dir(tmp_path):
    (tmp_path / ".cgh").mkdir()
    assert find_cgh_root(tmp_path) == tmp_path.resolve()


def test_finds_in_ancestor(tmp_path):
    (tmp_path / ".cgh").mkdir()
    deep = tmp_path / "a" / "b" / "c"
    deep.mkdir(parents=True)
    assert find_cgh_root(deep) == tmp_path.resolve()


def test_returns_none_when_absent(tmp_path):
    deep = tmp_path / "x" / "y"
    deep.mkdir(parents=True)
    assert find_cgh_root(deep) is None


def test_nearest_root_wins(tmp_path):
    # A federated child has its own .cgh/ inside the parent's. From the
    # child's subdir, the nearest (the child) must win, not the parent.
    (tmp_path / ".cgh").mkdir()
    child = tmp_path / "child"
    child.mkdir()
    (child / ".cgh").mkdir()
    sub = child / "sub"
    sub.mkdir()
    assert find_cgh_root(sub) == child.resolve()


@pytest.mark.parametrize("state_dir", [".cgh", ".codegraph"])
@pytest.mark.parametrize("linked", [False, True])
def test_the_global_state_dir_is_not_a_project(
    tmp_path, monkeypatch, state_dir, linked
):
    home = tmp_path / "home"
    deep = home / "a" / "b"
    deep.mkdir(parents=True)
    if linked:
        (tmp_path / "elsewhere").mkdir()
        (home / state_dir).symlink_to(tmp_path / "elsewhere")
    else:
        (home / state_dir).mkdir()
    monkeypatch.setattr("cgh.core.config.GLOBAL_DIR", home / ".cgh")

    assert find_cgh_root(deep) is None
    assert find_cgh_root(home) == home.resolve()
    # A real project above home, or below it, is found as usual.
    (tmp_path / ".cgh").mkdir()
    assert find_cgh_root(deep) == tmp_path.resolve()
    (home / "a" / ".cgh").mkdir()
    assert find_cgh_root(deep) == (home / "a").resolve()


def test_a_missing_global_dir_changes_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr("cgh.core.config.GLOBAL_DIR", tmp_path / "none" / ".cgh")
    (tmp_path / ".cgh").mkdir()
    (tmp_path / "a").mkdir()
    assert find_cgh_root(tmp_path / "a") == tmp_path.resolve()
