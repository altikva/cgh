# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-30
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Go CALLS and IMPORTS edges checked against the Go compiler: a
#              name belongs to one package, a method to the type of its
#              receiver as the file declares it, and an import to a module of
#              the repo wherever its go.mod is.

from __future__ import annotations

import os

import pytest

from cgh.core.db import get_connection, reset_connection
from cgh.indexer import index_file, index_repo


@pytest.fixture(autouse=True, params=["duckdb", "sqlite"])
def backend(request, monkeypatch):
    monkeypatch.setenv("CGH_DB", request.param)
    reset_connection()
    yield
    reset_connection()


def _index(root, files):
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    (root / ".cgh").mkdir()
    index_repo(root, verbose=False)
    conn = get_connection(root)

    def calls(caller):
        rows = conn.find_neighbors(
            "CALLS", src_key=f"{root}/{caller}", return_dst=["id"]
        )
        return {str(r["dst_id"]).replace(f"{root}/", "") for r in rows}

    return calls


BASE = {
    "go.mod": "module example.com/app\n",
    "store/a.go": (
        "package store\n\ntype DB struct{}\n\nfunc Open() *DB { return nil }\n"
    ),
    "store/b.go": "package store\n\nfunc (d *DB) Save() {}\nfunc helper() {}\n",
    "cache/cache.go": (
        "package cache\n\ntype DB struct{}\n\nfunc Open() *DB { return nil }\n"
        "func (d *DB) Save() {}\nfunc helper() {}\n"
    ),
}


def _main(body, imports='"example.com/app/store"'):
    return {**BASE, "main.go": f"package main\n\nimport (\n{imports}\n)\n\n{body}\n"}


def test_a_function_is_looked_up_in_one_package(tmp_path):
    calls = _index(
        tmp_path,
        {
            **_main("func run() { store.Open(); helper() }"),
            "store/c.go": "package store\n\nfunc use() { helper(); Open() }\n",
        },
    )
    assert calls("main.go::run") == {"store/a.go::Open"}
    assert calls("store/c.go::use") == {"store/b.go::helper", "store/a.go::Open"}


def test_an_import_alias_and_a_foreign_package(tmp_path):
    imports = 's "example.com/app/cache"\n"os"\n"github.com/x/store"'
    calls = _index(
        tmp_path, _main("func run() { s.Open(); os.Open(); store.Open() }", imports)
    )
    assert calls("main.go::run") == {"cache/cache.go::Open"}


@pytest.mark.parametrize(
    "body",
    [
        "func run(d *store.DB) { d.Save() }",
        "func run() { d := &store.DB{}; d.Save() }",
        "func run() { d := new(store.DB); d.Save() }",
        "func run() { var d store.DB; d.Save() }",
        "func run(l []*store.DB) { for _, d := range l { d.Save() } }",
        "func run(m map[string]store.DB) { m[k].Save() }",
        "func run(x any) { if d, ok := x.(*store.DB); ok { d.Save() } }",
        "func run(x any) { switch d := x.(type) { case *store.DB: d.Save() } }",
        "func run() { func(d *store.DB) { d.Save() }(nil) }",
        "type S struct { db *store.DB }\nfunc run(s *S) { s.db.Save() }",
        "func get() (*store.DB, error) { return nil, nil }\n"
        "func run() { d, _ := get(); d.Save() }",
        "var d = &store.DB{}\nfunc run() { d.Save() }",
        "type S struct { *store.DB }\nfunc run(s *S) { s.DB.Save() }",
    ],
)
def test_a_method_is_the_one_of_the_receiver_type(tmp_path, body):
    calls = _index(tmp_path, _main(body))
    assert calls("main.go::run") - {"main.go::get"} == {"store/b.go::DB.Save"}


def test_a_variable_hides_a_function_or_a_package(tmp_path):
    calls = _index(
        tmp_path,
        _main(
            "func work() {}\n"
            "func run(work func()) { work() }\n"
            "func two(store Local) { store.Open() }\ntype Local struct{}\n"
        ),
    )
    assert calls("main.go::run") == set()
    assert calls("main.go::two") == set()


def test_a_scope_ends_with_its_block(tmp_path):
    calls = _index(
        tmp_path,
        _main("func work() {}\nfunc run() { if x { work := 1; _ = work }; work() }"),
    )
    assert calls("main.go::run") == {"main.go::work"}


def test_an_embedded_method_is_found(tmp_path):
    calls = _index(
        tmp_path,
        _main(
            "type S struct { Base }\ntype Base struct{}\n"
            "func (b Base) Ping() {}\nfunc run(s S) { s.Ping() }"
        ),
    )
    assert calls("main.go::run") == {"main.go::Base.Ping"}


def test_a_method_common_to_every_type_is_not_guessed(tmp_path):
    calls = _index(
        tmp_path,
        {
            **_main("func run() { v := missing(); v.Close(); v.Rebuild() }"),
            "store/d.go": (
                "package store\n\nfunc (d *DB) Close() {}\nfunc (d *DB) Rebuild() {}\n"
            ),
        },
    )
    assert calls("main.go::run") == {"store/d.go::DB.Rebuild"}


@pytest.mark.parametrize(
    "files",
    [
        # go.mod below the repo root.
        {"svc/go.mod": "module example.com/svc\n", "svc/lib/l.go": "", "at": "svc"},
        # Two modules, joined by go.work or by a replace.
        {
            "go.work": "go 1.22\n\nuse (\n\t./svc\n\t./lib\n)\n",
            "svc/go.mod": "module example.com/other\n",
            "lib/go.mod": "module example.com/svc/lib // shared\n",
            "lib/l.go": "",
            "at": "svc",
        },
        {
            "svc/go.mod": (
                "module example.com/other\n\n"
                "replace example.com/svc/lib v1.0.0 => ../lib\n"
            ),
            "lib/l.go": "",
            "at": "svc",
        },
    ],
)
def test_modules_below_the_root(tmp_path, files):
    files = dict(files)
    at = files.pop("at")
    lib = next(name for name in files if name.endswith("l.go"))
    files[lib] = "package lib\n\nfunc Do() {}\n"
    files[f"{at}/main.go"] = (
        'package main\n\nimport "example.com/svc/lib"\n\nfunc run() { lib.Do() }\n'
    )
    calls = _index(tmp_path, files)
    assert calls(f"{at}/main.go::run") == {f"{lib}::Do"}


def test_a_switch_without_a_variable_leaves_the_outer_one_alone(tmp_path):
    calls = _index(
        tmp_path,
        _main(
            "type A struct{}\nfunc (a *A) Save() {}\n"
            "func run(x any, y any) {\nswitch d := x.(type) {\ncase *A:\n"
            "switch y.(type) {\ncase *store.DB:\nd.Save()\n}\n}\n}"
        ),
    )
    assert calls("main.go::run") == {"main.go::A.Save"}


@pytest.mark.parametrize("how", ["replace", "use", "link"])
def test_a_module_outside_the_repo_is_not_read(tmp_path, how):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "go.mod").write_text("module example.com/lib\n", encoding="utf-8")
    (outside / "l.go").write_text("package lib\n\nfunc Do() {}\n", encoding="utf-8")
    root = tmp_path / "repo"
    files = {
        "go.mod": "module example.com/app\n",
        "main.go": (
            'package main\n\nimport "example.com/lib"\n\nfunc run() { lib.Do() }\n'
        ),
    }
    if how == "replace":
        files["go.mod"] += "\nreplace example.com/lib => ../outside\n"
    elif how == "use":
        files["go.work"] = "use (\n\t.\n\t../outside\n)\n"
    else:
        root.mkdir()
        (root / "linked").symlink_to(outside)
        files["go.mod"] += "\nreplace example.com/lib => ./linked\n"
    _index(root, files)
    conn = get_connection(root)
    rows = conn.find_neighbors(
        "IMPORTS", src_key=f"{root}/main.go", return_dst=["path"]
    )
    assert not rows


STORE = {
    "go.mod": "module example.com/app\n",
    "store/store.go": (
        "package store\n\n"
        "type Row struct { Owner *User }\n"
        "type Rows []Row\n"
        "type Alias = Row\n"
        "type DB struct { base; Main Row }\n"
        "type base struct{}\n"
        "type Saver interface { Save() }\n"
        "var Default = Open()\n"
        "func Open() *DB { return nil }\n"
        "func (d *DB) Get() (Row, error) { return Row{}, nil }\n"
        "func (d *DB) All() Rows { return nil }\n"
        "func (d *DB) Any() Saver { return nil }\n"
        "func (b base) Close() {}\n"
        "func (r Row) Save() {}\n"
    ),
    "store/user.go": "package store\n\ntype User struct{}\n\nfunc (u *User) Save() {}\n",
    "other/other.go": (
        "package other\n\ntype Row struct{}\n\nfunc (r Row) Save() {}\n"
        "func (r Row) Close() {}\n"
    ),
}


def _typed(body, imports='"example.com/app/store"'):
    return {**STORE, "main.go": f"package main\n\nimport (\n{imports}\n)\n\n{body}\n"}


@pytest.mark.parametrize(
    ("body", "target"),
    [
        ("r, _ := store.Open().Get(); r.Save()", "store.go::Row"),
        ("d := store.Open(); r, err := d.Get(); r.Save()", "store.go::Row"),
        ("store.Default.Main.Save()", "store.go::Row"),
        ("store.Default.Main.Owner.Save()", "user.go::User"),
        ("for _, r := range store.Open().All() { r.Save() }", "store.go::Row"),
        ("store.Open().All()[0].Save()", "store.go::Row"),
        ("var a store.Alias; a.Owner.Save()", "user.go::User"),
        ("store.Row(x).Save()", "store.go::Row"),
    ],
)
def test_a_type_declared_in_another_file(tmp_path, body, target):
    calls = _index(tmp_path, _typed(f"func run() {{ {body} }}"))
    saves = {c for c in calls("main.go::run") if c.endswith(".Save")}
    assert saves == {f"store/{target}.Save"}


def test_a_method_of_a_type_embedded_in_another_file(tmp_path):
    calls = _index(tmp_path, _typed("func run() { store.Default.Close() }"))
    assert calls("main.go::run") == {"store/store.go::base.Close"}


def test_a_value_of_another_library_calls_nothing_here(tmp_path):
    files = _typed(
        "func run() { f := wrap(); f.Save() }",
        '"example.com/app/store"\n"github.com/x/lib"',
    )
    files["wrap.go"] = (
        'package main\n\nimport "github.com/x/lib"\n\n'
        "func wrap() *lib.File { return nil }\n"
    )
    assert _index(tmp_path, files)("main.go::run") == {"wrap.go::wrap"}


def test_types_that_go_in_circles_end(tmp_path):
    files = _typed("func run() { a.Save(); store.Loop{}.Save() }")
    files["vars.go"] = "package main\n\nvar a = b\nvar b = a\n"
    files["store/loop.go"] = (
        "package store\n\ntype Loop struct { *Pool }\ntype Pool struct { *Loop }\n"
    )
    assert "store/loop.go::Loop.Save" not in _index(tmp_path, files)("main.go::run")


def _edit(root, name, text):
    path = root / name
    if text is None:
        path.unlink()
        return
    before = path.stat().st_mtime if path.exists() else 0
    path.write_text(text, encoding="utf-8")
    os.utime(path, (before + 10, before + 10))


@pytest.mark.parametrize("scan", ["file", "repo"])
def test_a_changed_declaration_moves_the_calls_of_other_files(tmp_path, scan):
    files = _typed("func run() { make1().Save() }")
    files["make.go"] = (
        'package main\n\nimport "example.com/app/store"\n\n'
        "func make1() store.Row { return store.Row{} }\n"
    )
    calls = _index(tmp_path, files)
    assert "store/store.go::Row.Save" in calls("main.go::run")
    _edit(tmp_path, "make.go", files["make.go"].replace("Row", "User"))
    if scan == "file":
        index_file(tmp_path / "make.go", tmp_path)
    else:
        index_repo(tmp_path, verbose=False)
    assert calls("main.go::run") == {"make.go::make1", "store/user.go::User.Save"}


def test_a_guess_and_a_known_type_are_told_apart(tmp_path):
    from cgh.analysis.provenance import NAME, RESOLVED, EdgeProvenance

    _index(
        tmp_path,
        {
            **_typed("func run() { store.Open(); store.Default.Main.Save() }"),
            "guess.go": "package main\n\nfunc guess(x Unknown) { x.y().Close() }\n",
            "other/other.go": "package other\n",
        },
    )
    prov = EdgeProvenance(get_connection(tmp_path))
    run = f"{tmp_path}/main.go::run"
    store = f"{tmp_path}/store/store.go::"
    assert prov.of(run, f"{store}Row.Save") == RESOLVED
    assert prov.of(run, f"{store}Open") == RESOLVED
    assert prov.of(f"{tmp_path}/guess.go::guess", f"{store}base.Close") == NAME


@pytest.mark.parametrize("change", ["edit", "delete"])
def test_a_scan_cut_before_the_links_is_finished_by_the_next(
    tmp_path, monkeypatch, change
):
    from cgh import indexer

    files = _typed("func run() { make1().Save() }")
    row = (
        'package main\n\nimport "example.com/app/store"\n\n'
        "func make1() store.Row { return store.Row{} }\n"
    )
    files |= {"make.go": row}
    calls = _index(tmp_path, files)
    assert "store/store.go::Row.Save" in calls("main.go::run")

    def cut(*_args):
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(indexer, "_purge_fts_orphans", cut)
        if change == "delete":
            _edit(tmp_path, "make.go", None)
            with pytest.raises(KeyboardInterrupt), indexer._type_links_once(tmp_path):
                conn = get_connection(tmp_path)
                indexer._delete_file_relinking(conn, f"{tmp_path}/make.go", tmp_path)
                cut()
            assert calls("main.go::run") == {"store/store.go::Row.Save"}
        else:
            _edit(tmp_path, "make.go", row.replace("Row", "User"))
            with pytest.raises(KeyboardInterrupt):
                index_repo(tmp_path, verbose=False)
    assert indexer.older_writer_pending(tmp_path)
    index_repo(tmp_path, verbose=False)
    if change == "edit":
        assert calls("main.go::run") == {"make.go::make1", "store/user.go::User.Save"}
    else:  # the type is not known any more: every Save, as after a full scan
        named = {"store/store.go::Row", "store/user.go::User", "other/other.go::Row"}
        assert calls("main.go::run") == {f"{owner}.Save" for owner in named}
    assert not indexer.older_writer_pending(tmp_path)
