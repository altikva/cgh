# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-30
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: The JavaScript and TypeScript edges checked against the
#              TypeScript compiler: CommonJS require(), functions named by the
#              property they are assigned to, tsconfig paths with "*" in the
#              middle, and calls to names nothing in the file binds.

from __future__ import annotations

import json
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

    def rel(value):
        return str(value).replace(f"{root}/", "")

    def calls(caller):
        rows = conn.find_neighbors(
            "CALLS", src_key=f"{root}/{caller}", return_dst=["id"]
        )
        return {rel(r["dst_id"]) for r in rows}

    def imports(path):
        rows = conn.find_neighbors(
            "IMPORTS", src_key=f"{root}/{path}", return_dst=["path"]
        )
        return {rel(r["dst_path"]) for r in rows}

    return calls, imports


def test_require_is_an_import_and_binds_its_names(tmp_path):
    calls, imports = _index(
        tmp_path,
        {
            "lib/utils.js": "exports.etag = function () {};\nexports.other = () => 1;\n",
            "lib/view.js": "module.exports = { render: function () {} };\n",
            "lib/far.js": "function etag() {}\nmodule.exports = etag;\n",
            "app.js": (
                "var utils = require('./lib/utils');\n"
                "var { etag } = require('./lib/utils');\n"
                "var fs = require('fs');\n"
                "function a() { return utils.other(); }\n"
                "function b() { return etag(); }\n"
                "function c() { return require('./lib/view'); }\n"
                "function d(name) { return require(name); }\n"
            ),
        },
    )
    assert imports("app.js") == {"lib/utils.js", "lib/view.js"}
    assert calls("app.js::a") == {"lib/utils.js::other"}
    assert calls("app.js::b") == {"lib/utils.js::etag"}


def test_star_in_the_middle_of_a_tsconfig_path(tmp_path):
    config = {
        "compilerOptions": {
            "baseUrl": ".",
            "paths": {
                "@acme/*": ["./packages/*/src"],
                "@acme/special": ["./special/entry.ts"],
            },
        }
    }
    calls, imports = _index(
        tmp_path,
        {
            "tsconfig.json": json.dumps(config),
            "packages/core/src/index.ts": "export function core() {}\n",
            "special/entry.ts": "export function sp() {}\n",
            "app.ts": (
                "import { core } from '@acme/core';\n"
                "import { sp } from '@acme/special';\n"
                "export function run() { core(); sp(); }\n"
            ),
        },
    )
    assert imports("app.ts") == {"packages/core/src/index.ts", "special/entry.ts"}
    assert calls("app.ts::run") == {
        "packages/core/src/index.ts::core",
        "special/entry.ts::sp",
    }


UNBOUND = {
    "src/other.ts": "export function notify() {}\nexport function test() {}\n",
    "src/dep.ts": "export const x = 1;\n",
    "src/a.ts": (
        "import { x } from './dep';\nexport function run(notify) { notify(x); }\n"
    ),
}


def test_a_name_the_module_does_not_bind_links_nowhere(tmp_path):
    calls, _ = _index(tmp_path, UNBOUND)
    assert calls("src/a.ts::run") == set()


@pytest.mark.parametrize("marker", ["nuxt.config.ts", "src/auto-imports.d.ts"])
def test_auto_imported_names_still_link(tmp_path, marker):
    calls, _ = _index(tmp_path, {**UNBOUND, marker: "export {}\n"})
    assert calls("src/a.ts::run") == {"src/other.ts::notify"}


def test_a_test_runner_global_is_not_a_repo_function(tmp_path):
    calls, _ = _index(
        tmp_path,
        {
            "src/other.ts": "export function test() {}\n",
            "src/a.test.ts": "function suite1() { test('x', () => {}); }\n",
        },
    )
    assert calls("src/a.test.ts::suite1") == set()


DECLARED = "function format() { one(); }\n"


@pytest.mark.parametrize(
    "other",
    [
        "const o = { format: function () { two(); } };\n",
        "const o = { format() { two(); } };\n",
        "exports.format = () => two();\n",
    ],
)
@pytest.mark.parametrize("declared_first", [True, False])
def test_a_property_never_hides_a_declared_function(tmp_path, other, declared_first):
    parts = [DECLARED, other] if declared_first else [other, DECLARED]
    calls, _ = _index(
        tmp_path,
        {"a.js": "function one() {}\nfunction two() {}\n" + "".join(parts)},
    )
    assert calls("a.js::format") == {"a.js::one"}


def _formats(root):
    """Start line of each function called format."""
    rows = get_connection(root).find_nodes(
        "Function", where={"name": "format"}, return_fields=["start_line"]
    )
    return [r["start_line"] for r in rows]


NAMED = "function format() { two(); }"
HELPERS = "function one() {}\nfunction two() {}\nfunction run() { format(); }\n"


@pytest.mark.parametrize(
    "other",
    [
        f"const o = {{ format: {NAMED} }};\n",
        f"exports.format = {NAMED};\n",
        f"module.exports = {NAMED};\n",
        f"const o = {{ print: {NAMED} }};\n",
        f"const print = {NAMED};\n",
        f"let print = {NAMED};\n",
        f"var print = {NAMED};\n",
        f"on({NAMED});\n",
        f"exports.format = ({NAMED});\n",
        f"exports.format = async {NAMED};\n",
        "exports.format = function* format() { two(); };\n",
    ],
)
@pytest.mark.parametrize("declared_first", [True, False])
@pytest.mark.parametrize("name", ["a.js", "a.ts"])
def test_a_named_expression_never_hides_a_declared_function(
    tmp_path, other, declared_first, name
):
    parts = [DECLARED, other] if declared_first else [other, DECLARED]
    calls, _ = _index(tmp_path, {name: HELPERS + "".join(parts)})
    assert _formats(tmp_path) == [4 if declared_first else 5]
    assert calls(f"{name}::format") == {f"{name}::one"}
    assert calls(f"{name}::run") == {f"{name}::format"}


@pytest.mark.parametrize(
    "alone",
    [
        f"const o = {{ format: {NAMED} }};\n",
        f"exports.format = {NAMED};\n",
        f"const format = {NAMED};\n",
    ],
)
def test_a_named_expression_alone_keeps_its_id(tmp_path, alone):
    calls, _ = _index(tmp_path, {"a.js": HELPERS + alone})
    assert _formats(tmp_path) == [4]
    assert calls("a.js::format") == {"a.js::two"}
    assert calls("a.js::run") == {"a.js::format"}


@pytest.mark.parametrize(
    "binding",
    ["const format = ", "let format = ", "var format = ", "let format;\nformat = "],
)
@pytest.mark.parametrize("bound_first", [True, False])
def test_a_variable_of_the_same_name_declares_the_function(
    tmp_path, binding, bound_first
):
    parts = [f"{binding}{NAMED};\n", "on(function format() { one(); });\n"]
    text = HELPERS + "".join(parts if bound_first else parts[::-1])
    calls, _ = _index(tmp_path, {"a.js": text})
    assert len(_formats(tmp_path)) == 1
    assert calls("a.js::format") == {"a.js::two"}


@pytest.mark.parametrize(
    "export",
    [
        "exports = module.exports = create;\nfunction create() {}\n",
        "module.exports = function create() {};\n",
        "const create = () => {};\nmodule.exports = create;\n",
        "export default function create() {}\n",
        "function create() {}\nexport default create;\n",
    ],
)
def test_a_module_that_is_a_function(tmp_path, export):
    calls, _ = _index(
        tmp_path,
        {
            "lib/app.js": export,
            "index.js": "module.exports = require('./lib/app');\n",
            "test/a.js": "var app = require('..');\nfunction run() { app(); }\n",
            "test/b.js": "import make from '../lib/app';\nfunction run() { make(); }\n",
        },
    )
    assert calls("test/a.js::run") == {"lib/app.js::create"}
    assert calls("test/b.js::run") == {"lib/app.js::create"}


def test_a_module_that_becomes_another_function(tmp_path):
    lib = "function one() {}\nfunction two() {}\nmodule.exports = "
    calls, _ = _index(
        tmp_path,
        {
            "lib.js": lib + "one;\n",
            "index.js": "module.exports = require('./lib');\n",
            "a.js": "const f = require('./index');\nfunction run() { f(); }\n",
        },
    )
    assert calls("a.js::run") == {"lib.js::one"}
    path = tmp_path / "lib.js"
    before = path.stat().st_mtime
    path.write_text(lib + "two;\n", encoding="utf-8")
    os.utime(path, (before + 10, before + 10))
    index_file(path, tmp_path)
    assert calls("a.js::run") == {"lib.js::two"}


@pytest.mark.parametrize("cut_at", ["lib.js", "index.js"])
def test_a_scan_cut_before_the_importers_is_finished_by_the_next(
    tmp_path, monkeypatch, cut_at
):
    from cgh import indexer

    lib = "function one() {}\nfunction two() {}\nmodule.exports = "
    calls, _ = _index(
        tmp_path,
        {
            "lib.js": lib + "one;\n",
            "index.js": "module.exports = require('./lib');\n",
            "a.js": "const f = require('./index');\nfunction run() { f(); }\n",
        },
    )
    path = tmp_path / "lib.js"
    before = path.stat().st_mtime
    path.write_text(lib + "two;\n", encoding="utf-8")
    os.utime(path, (before + 10, before + 10))

    def cut(_root, file, *_args):
        if file.name == cut_at:
            raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(indexer, "_run_scanners", cut)
        with pytest.raises(KeyboardInterrupt):
            index_repo(tmp_path, verbose=False)
    index_repo(tmp_path, verbose=False)
    assert calls("a.js::run") == {"lib.js::two"}
    assert not indexer.older_writer_pending(tmp_path)


@pytest.mark.parametrize("how", ["path", "main", "linked", "folder", "large"])
def test_a_module_outside_the_repo_or_too_large_is_not_read(tmp_path, monkeypatch, how):
    from cgh.analysis import js_exports

    outside = tmp_path / "outside"
    outside.mkdir()
    big = "// " + "x" * 600_000 + "\n" if how == "large" else ""
    (outside / "x.js").write_text(f"{big}module.exports = function out() {{}};\n")
    (outside / "package.json").write_text('{"main": "x.js"}')
    root = tmp_path / "repo"
    asked = {
        "path": "../outside/x",
        "main": "./pkg",
        "linked": "./linked/x",
        "folder": "../outside",
        "large": "./x",
    }
    files = {"a.js": f"const f = require('{asked[how]}');\nfunction run() {{ f(); }}\n"}
    root.mkdir()
    if how == "main":
        files["pkg/package.json"] = '{"main": "../../outside/x.js"}'
    elif how == "linked":
        (root / "linked").symlink_to(outside)
    elif how == "large":
        (root / "x.js").write_text((outside / "x.js").read_text())
    read = []
    parse = js_exports.module_export
    monkeypatch.setattr(
        js_exports, "module_export", lambda path: read.append(path) or parse(path)
    )
    _index(root, files)
    assert {os.path.basename(path) for path in read} == {"a.js"}


@pytest.mark.parametrize("content", [b"[]", b'"app.js"', b'{"main": "\xff"}', b"{"])
def test_a_package_json_that_is_no_object_leaves_the_import_open(tmp_path, content):
    (tmp_path / "package.json").write_bytes(content)
    (tmp_path / "test").mkdir()
    (tmp_path / "test" / "a.js").write_text(
        "const app = require('..');\nconst x = require('some-package');\n"
        "function run() { app(); here(); }\nfunction here() {}\n"
    )
    calls, imports = _index(tmp_path, {})
    assert calls("test/a.js::run") == {"test/a.js::here"}
    assert imports("test/a.js") == set()


def test_modules_that_export_each_other_end(tmp_path):
    calls, _ = _index(
        tmp_path,
        {
            "a.js": "module.exports = require('./b');\n",
            "b.js": "module.exports = require('./a');\n",
            "c.js": "const f = require('./a');\nfunction run() { f(); }\n",
        },
    )
    assert calls("c.js::run") == set()


def test_the_code_wins_over_the_types_that_describe_it(tmp_path):
    calls, _ = _index(
        tmp_path,
        {
            "package.json": '{"name": "app", "main": "app.js"}',
            "app.js": "function create() {}\nmodule.exports = create;\n",
            "app.d.ts": "declare function create(): void;\nexport default create;\n",
            "test/a.js": "const app = require('../app');\nfunction run() { app(); }\n",
            "test/b.js": "const app = require('..');\nfunction run() { app(); }\n",
        },
    )
    assert calls("test/a.js::run") == {"app.js::create"}
    assert calls("test/b.js::run") == {"app.js::create"}


def test_a_dot_in_a_module_name_is_not_an_extension(tmp_path):
    calls, _ = _index(
        tmp_path,
        {
            "a.js": "exports.go = function () {};\n",
            "a.helper.js": "exports.go = function () {};\n",
            "b.js": "const h = require('./a.helper');\nfunction run() { h.go(); }\n",
            "c.ts": "import { go } from './d.js';\nfunction run() { go(); }\n",
            "d.ts": "export function go() {}\n",
        },
    )
    assert calls("b.js::run") == {"a.helper.js::go"}
    assert calls("c.ts::run") == {"d.ts::go"}
