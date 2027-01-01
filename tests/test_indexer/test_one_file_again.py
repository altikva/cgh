# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2027-01-01
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2027 ALTIKVA."
# __contributors__ = ["jndjama (Joy Ndjama)"]
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# __maintainer__ = "jndjama (Joy Ndjama)"
# __email__ = "joy.ndjama@altikva.com"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Indexing one changed file keeps the calls other files make to what
#              did not change in it, and looks again only for the others.

import os

import pytest

from cgh import indexer
from cgh.core import db

LIB = (
    "class Base:\n    def run(self):\n        return 1\n\n\n"
    "class Else:\n    def run(self):\n        return 1\n\n\n"
    "class Lib(Base):\n    def go(self):\n        return 1\n\n\n"
    "def helper():\n    return 1\n\n\ndef other():\n    return 1\n"
)
APP = (
    "from lib import Lib, helper, other\n\n\ndef first():\n    return helper()\n\n\n"
    "def second():\n    return other()\n\n\ndef third():\n    return Lib().run()\n"
)


@pytest.fixture(params=["duckdb", "sqlite"])
def repo(request, tmp_path, monkeypatch):
    if request.param == "duckdb":
        pytest.importorskip("duckdb")
    monkeypatch.setenv("CGH_DB", request.param)
    (tmp_path / ".cgh").mkdir()
    (tmp_path / "lib.py").write_text(LIB)
    (tmp_path / "app.py").write_text(APP)
    indexer.index_repo(tmp_path)
    yield tmp_path
    db.reset_connection(tmp_path)


def _calls(root) -> set[tuple[str, str]]:
    rows = db.get_connection(root).execute("SELECT from_id, to_id FROM edge_calls")
    found = set()
    while rows.has_next():
        found.add(tuple(key.rsplit("::", 1)[-1] for key in rows.get_next()))
    return found


def _change(root, text: str) -> None:
    lib = root / "lib.py"
    later = lib.stat().st_mtime + 10
    lib.write_text(text)
    os.utime(lib, (later, later))
    assert indexer.index_file(lib, root)


BEFORE = {("first", "helper"), ("second", "other"), ("third", "Base.run")}


def test_calls_to_what_did_not_change_stay(repo, monkeypatch):
    assert _calls(repo) == BEFORE
    looked: list[list] = []
    real = indexer._link_rows

    def link(conn, rows, *args, **options):
        looked.append(rows)
        return real(conn, rows, *args, **options)

    monkeypatch.setattr(indexer, "_link_rows", link)
    _change(repo, LIB.replace("return 1", "return 2"))
    assert _calls(repo) == BEFORE
    assert not any(looked)


@pytest.mark.parametrize(
    "old, new, lost, found",
    [
        ("def helper", "def renamed", ("first", "helper"), None),
        ("Lib(Base)", "Lib(Else)", ("third", "Base.run"), ("third", "Else.run")),
        ("Base", "Root", ("third", "Base.run"), ("third", "Root.run")),
    ],
)
def test_calls_to_what_changed_are_looked_for_again(repo, old, new, lost, found):
    _change(repo, LIB.replace(old, new))
    assert _calls(repo) == BEFORE - {lost} | ({found} if found else set())
    _change(repo, LIB)
    assert _calls(repo) == BEFORE


def test_a_file_cut_halfway_has_all_its_calls_again(repo):
    """Its stamp is missing: what the graph has of it says nothing."""
    conn = db.get_connection(repo)
    lib = str(repo / "lib.py")
    conn.purge_file_data(lib)
    assert conn.calls_into(lib) is None
    _change(repo, LIB)
    assert _calls(repo) == BEFORE


def test_an_unchanged_repo_is_not_read_again(repo, monkeypatch):
    def refused(*_args, **_options):
        raise AssertionError("nothing changed")

    monkeypatch.setattr(indexer, "index_file", refused)
    assert indexer.index_repo(repo)["indexed"] == 2
