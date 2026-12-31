# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-31
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __contributors__ = ["jndjama (Joy Ndjama)"]
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# __maintainer__ = "jndjama (Joy Ndjama)"
# __email__ = "joy.ndjama@altikva.com"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: A Python call on a value reaches the class of that value, also
#              when another file declares it (parsers/python_types.py and
#              analysis/py_types.py), and an edit that changes a type links
#              again the calls that depend on it.

from __future__ import annotations

from pathlib import Path

import pytest

from cgh import indexer
from cgh.core.db import get_connection, reset_connection
from cgh.indexer import index_file, index_repo


@pytest.fixture(params=["duckdb", "sqlite"])
def backend(request, monkeypatch):
    if request.param == "duckdb":
        pytest.importorskip("duckdb")
    monkeypatch.setenv("CGH_DB", request.param)
    reset_connection()
    yield request.param
    reset_connection()


def _write(root: Path, files: dict[str, str]) -> None:
    for rel, body in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")


def _edges(root: Path) -> set[tuple[str, str]]:
    res = get_connection(root).execute("SELECT from_id, to_id FROM edge_calls")
    out = set()
    while res.has_next():
        a, b = res.get_next()
        out.add((a.replace(f"{root}/", ""), b.replace(f"{root}/", "")))
    return out


def _callees(root: Path, caller: str) -> set[str]:
    return {b for a, b in _edges(root) if a == caller}


# Two classes with the same method names, so a name alone cannot choose.
SHOP = {
    "shop/__init__.py": "from .store import Store, open_store\n",
    "shop/store.py": (
        "from __future__ import annotations\n"
        "from contextlib import contextmanager\n"
        "from typing import Iterator, Self\n\n\n"
        "class Row:\n"
        "    def save(self):\n        return 1\n\n\n"
        "class Store:\n"
        "    def __init__(self):\n        self.row = Row()\n\n"
        "    def save(self):\n        return 2\n\n"
        "    def first(self) -> Row:\n        return self.row\n\n"
        "    def rows(self) -> list[Row]:\n        return [self.row]\n\n"
        "    def with_name(self, name) -> Self:\n        return self\n\n"
        "    @property\n    def last(self) -> Row:\n        return self.row\n\n"
        "    def __enter__(self) -> Store:\n        return self\n\n"
        "    def __exit__(self, *a):\n        pass\n\n\n"
        "class SubStore(Store):\n    pass\n\n\n"
        "def open_store() -> Store:\n    return Store()\n\n\n"
        "@contextmanager\ndef session() -> Iterator[Row]:\n    yield Row()\n"
    ),
    "shop/other.py": (
        "class Decoy:\n"
        "    def save(self):\n        return 3\n\n"
        "    def first(self):\n        return 4\n"
    ),
}
ROW, STORE, DECOY = (
    "shop/store.py::Row.save",
    "shop/store.py::Store.save",
    "shop/other.py::Decoy.save",
)


@pytest.mark.parametrize(
    "body, reached",
    [
        ("    s = open_store()\n    s.save()\n", STORE),
        ("    open_store().first().save()\n", ROW),
        ("    s = Store()\n    s.last.save()\n", ROW),
        ("    s = Store()\n    s.row.save()\n", ROW),
        ("    for r in open_store().rows():\n        r.save()\n", ROW),
        ("    open_store().rows()[0].save()\n", ROW),
        ("    [r.save() for r in Store().rows()]\n", ROW),
        ("    with open_store() as s:\n        s.save()\n", STORE),
        ("    with session() as r:\n        r.save()\n", ROW),
        ("    SubStore().with_name('x').save()\n", STORE),
        ("    s = SubStore()\n    s.save()\n", STORE),
    ],
)
def test_the_type_of_a_value_is_followed_across_files(tmp_path, body, reached):
    _write(tmp_path, SHOP)
    _write(
        tmp_path,
        {
            "app.py": "from shop import Store, open_store\n"
            "from shop.store import SubStore, session\n\n\ndef run():\n" + body
        },
    )
    index_repo(tmp_path)
    saves = {c for c in _callees(tmp_path, "app.py::run") if c.endswith(".save")}
    assert saves == {reached}


@pytest.mark.parametrize(
    "signature, body, reached",
    [
        ("s: Store", "    s.save()\n", {STORE}),
        ("s: 'Store | None'", "    s.save()\n", {STORE}),
        ("s: Store | Row", "    s.save()\n", {STORE, ROW}),
        ("s", "    if isinstance(s, Row):\n        s.save()\n", {ROW}),
    ],
)
def test_annotations_and_isinstance_give_the_type(tmp_path, signature, body, reached):
    _write(tmp_path, SHOP)
    _write(
        tmp_path,
        {
            "app.py": f"from shop.store import Row, Store\n\n\ndef run({signature}):\n{body}"
        },
    )
    index_repo(tmp_path)
    assert _callees(tmp_path, "app.py::run") == reached


def test_a_library_value_reaches_nothing(tmp_path):
    _write(tmp_path, SHOP)
    _write(
        tmp_path,
        {
            "app.py": "from PIL import Image\n\n\nclass Pic(Image.Image):\n    pass\n\n\n"
            "def run():\n    i = Image.open('x')\n    i.save()\n    Pic().first()\n"
        },
    )
    index_repo(tmp_path)
    assert not {c for c in _callees(tmp_path, "app.py::run") if "shop/" in c}


def test_a_library_named_like_a_file_beside_it_is_the_library(tmp_path):
    """`import json` in a package that has its own json.py."""
    _write(
        tmp_path,
        {
            "pkg/__init__.py": "",
            "pkg/json.py": "import json\n\n\ndef dumps(x):\n    return json.dumps(x)\n",
        },
    )
    index_repo(tmp_path)
    assert _callees(tmp_path, "pkg/json.py::dumps") == set()


def test_fixtures_give_their_type_to_the_tests(tmp_path):
    _write(tmp_path, SHOP)
    _write(
        tmp_path,
        {
            "tests/conftest.py": "import pytest\nfrom shop.store import Store\n\n\n"
            "@pytest.fixture\ndef thing():\n    yield Store()\n",
            "tests/unit/test_a.py": "def test_a(thing):\n    thing.save()\n",
            "tests/test_b.py": "import pytest\nfrom shop.store import Row\n\n\n"
            "@pytest.fixture\ndef thing() -> Row:\n    return Row()\n\n\n"
            "def test_b(thing):\n    thing.save()\n",
        },
    )
    index_repo(tmp_path)
    assert _callees(tmp_path, "tests/unit/test_a.py::test_a") == {STORE}
    assert _callees(tmp_path, "tests/test_b.py::test_b") == {ROW}


def test_inner_functions_decorators_and_module_code_are_callers(tmp_path):
    _write(
        tmp_path,
        {
            "deco.py": "def plain(f):\n    return f\n\n\ndef named(n):\n    return plain\n",
            "app.py": "from deco import named, plain\n\n\ndef helper():\n    return 1\n\n\n"
            "@plain\ndef a():\n    def inner():\n        return helper()\n\n"
            "    return inner()\n\n\n@named('b')\ndef b():\n    pass\n\n\nVALUE = helper()\n",
        },
    )
    index_repo(tmp_path)
    edges = _edges(tmp_path)
    for edge in (
        ("app.py::a", "deco.py::plain"),
        ("app.py::b", "deco.py::named"),
        ("app.py::a", "app.py::a/inner"),
        ("app.py::a/inner", "app.py::helper"),
        ("app.py::<module>", "app.py::helper"),
    ):
        assert edge in edges, edge


def test_types_that_loop_end(tmp_path):
    _write(
        tmp_path,
        {
            "a.py": "from b import B, g\n\n\nclass A(B):\n    x = None\n\n\n"
            "def f():\n    return g()\n\n\ndef run():\n    f().save()\n    A().save()\n",
            "b.py": "from a import A, f\n\n\nclass B(A):\n    pass\n\n\n"
            "def g():\n    return f()\n",
            "c.py": "class C:\n    def save(self):\n        pass\n",
        },
    )
    assert index_repo(tmp_path)["errors"] == 0


# ---------------------------------------------------------------------------
# An edit links again the calls whose types it changed
# ---------------------------------------------------------------------------

APP = {
    "app.py": "from shop import open_store\n\n\ndef run():\n    open_store().first().save()\n",
    "far.py": "from shop.other import Decoy\n\n\ndef run():\n    Decoy().save()\n",
}


def _retype(root: Path) -> Path:
    path = root / "shop/store.py"
    text = path.read_text()
    assert "def first(self) -> Row:" in text
    path.write_text(
        text.replace("def first(self) -> Row:", "def first(self) -> Store:")
    )
    return path


@pytest.mark.parametrize("one_file", [True, False])
def test_a_type_that_changes_links_its_callers_again(
    tmp_path, backend, one_file, monkeypatch
):
    _write(tmp_path, SHOP | APP)
    index_repo(tmp_path)
    assert ROW in _callees(tmp_path, "app.py::run")
    done: list[set[str]] = []
    link = indexer._link_rows

    def spy(conn, rows, *args, only=frozenset(), **kwargs):
        done.append({Path(p).name for p in only})
        return link(conn, rows, *args, only=only, **kwargs)

    monkeypatch.setattr(indexer, "_link_rows", spy)
    path = _retype(tmp_path)
    index_file(path, tmp_path) if one_file else index_repo(tmp_path)
    after = _callees(tmp_path, "app.py::run")
    assert STORE in after and ROW not in after
    # The calls that do not depend on it are left alone.
    assert any("app.py" in names for names in done)
    assert not any("far.py" in names for names in done)
    assert _callees(tmp_path, "far.py::run") == {DECOY}


def test_a_comment_links_nothing_again(tmp_path, monkeypatch):
    _write(tmp_path, SHOP | APP)
    index_repo(tmp_path)
    called = []
    monkeypatch.setattr(indexer, "_relink_typed", lambda *a: called.append(a))
    path = tmp_path / "shop/store.py"
    path.write_text(path.read_text() + "\n# a comment\n")
    index_file(path, tmp_path)
    assert called == []


def test_a_module_that_appears_or_leaves_gives_or_takes_the_type(tmp_path, backend):
    _write(tmp_path, SHOP | APP)
    (tmp_path / "shop/store.py").unlink()
    index_repo(tmp_path)
    assert _callees(tmp_path, "app.py::run") <= {DECOY, "shop/other.py::Decoy.first"}
    _write(tmp_path, {"shop/store.py": SHOP["shop/store.py"]})
    index_repo(tmp_path)
    assert {c for c in _callees(tmp_path, "app.py::run") if c.endswith("save")} == {ROW}


def test_an_interrupted_scan_leaves_the_callers_to_the_next(
    tmp_path, backend, monkeypatch
):
    _write(tmp_path, SHOP | APP)
    index_repo(tmp_path)
    _retype(tmp_path)

    def stop(*args):
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(indexer, "_relink_typed", stop)
        with pytest.raises(KeyboardInterrupt):
            index_repo(tmp_path)
    index_repo(tmp_path)
    after = _callees(tmp_path, "app.py::run")
    assert STORE in after and ROW not in after


def test_updates_give_the_graph_of_a_fresh_index(tmp_path):
    root, fresh = tmp_path / "a", tmp_path / "b"
    _write(root, SHOP | APP)
    index_repo(root)
    _retype(root)
    _write(root, {"shop/__init__.py": "from .store import open_store\n"})
    index_repo(root)
    for path in root.rglob("*.py"):
        _write(fresh, {str(path.relative_to(root)): path.read_text()})
    index_repo(fresh)
    assert _edges(root) == _edges(fresh)


def test_the_search_index_of_a_first_build_is_whole(tmp_path):
    """Its commits are grouped (core/fts.py commit_seldom); nothing of the last group is lost."""
    import sqlite3

    _write(tmp_path, {f"m{i}.py": f"def zebra_{i}():\n    pass\n" for i in range(30)})
    index_repo(tmp_path)
    other = sqlite3.connect(tmp_path / ".cgh" / "fts.db")
    tables = [
        name
        for (name,) in other.execute(
            "SELECT name FROM sqlite_master WHERE sql LIKE '%fts5%'"
        )
    ]
    assert any(
        other.execute(f"SELECT count(*) FROM {t} WHERE name LIKE 'zebra_%'").fetchone()[
            0
        ]
        == 30
        for t in tables
    )
    other.close()
