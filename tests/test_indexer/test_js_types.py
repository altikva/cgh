# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2027-01-01
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2027 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: JS and TS calls followed through what other files export: classes
#              written as values, objects a function returns, members given after
#              the fact, inheritance across files, and the same links after an
#              edit as after a fresh index. Each case has another function of the
#              same name that a guess would pick.

from __future__ import annotations

import os

import pytest

from cgh.core.db import get_connection, reset_connection
from cgh.indexer import index_file, index_repo

DECOY = "class Decoy { go() {} }\nexports.go = function () {};\nexports.D = Decoy;\n"


@pytest.fixture(autouse=True, params=["duckdb", "sqlite"])
def backend(request, monkeypatch):
    monkeypatch.setenv("CGH_DB", request.param)
    reset_connection()
    yield
    reset_connection()


def _index(root, files):
    for name, text in {"decoy.js": DECOY, **files}.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    (root / ".cgh").mkdir()
    index_repo(root, verbose=False)
    return lambda caller="a.js::run": _calls(root, caller)


def _calls(root, caller):
    rows = get_connection(root).find_neighbors(
        "CALLS", src_key=f"{root}/{caller}", return_dst=["id"]
    )
    return {str(r["dst_id"]).replace(f"{root}/", "") for r in rows}


def _edit(root, name, text):
    path = root / name
    before = path.stat().st_mtime if path.exists() else 0
    path.write_text(text, encoding="utf-8")
    os.utime(path, (before + 10, before + 10))
    index_file(path, root)


@pytest.mark.parametrize(
    "lib",
    [
        "module.exports = class A { go() {} };\n",
        "exports = module.exports = class A { go() {} };\n",
        "const inner = {};\nexports = module.exports = inner.A = class { go() {} };\n",
        "const A = class { go() {} };\nmodule.exports = A;\n",
        "class A {}\nA.prototype.go = function go() {};\nmodule.exports = A;\n",
        "function A() {}\nA.prototype = { go: function () {} };\nmodule.exports = A;\n",
        "function A() {}\nObject.assign(A.prototype, { go() {} });\n"
        "module.exports = A;\n",
    ],
)
def test_a_method_of_a_class_another_file_exports(tmp_path, lib):
    use = "const A = require('./lib');\nfunction run() { const a = new A(); a.go(); }\n"
    calls = _index(tmp_path, {"lib.js": lib, "a.js": use})
    (found,) = calls()
    assert found.startswith("lib.js::") and found.endswith("go")


def test_this_in_a_class_written_as_a_value(tmp_path):
    lib = "module.exports = class A { go() { this.step(); } step() {} };\n"
    other = "class B { step() {} }\n"
    calls = _index(tmp_path, {"lib.js": lib, "b.js": other})
    assert calls("lib.js::A.go") == {"lib.js::A.step"}


@pytest.mark.parametrize(
    "child",
    [
        "class B extends Base {}\n",
        "function B() {}\nrequire('util').inherits(B, Base);\n",
        "function B() {}\nB.prototype = Object.create(Base.prototype);\n",
        "function B() {}\nObject.setPrototypeOf(B.prototype, Base.prototype);\n",
    ],
)
def test_a_method_inherited_from_another_file(tmp_path, child):
    calls = _index(
        tmp_path,
        {
            "base.js": "class Base { go() {} }\nmodule.exports = { Base };\n",
            "b.js": "const { Base } = require('./base');\n"
            f"{child}module.exports.B = B;\n",
            "index.js": "module.exports.B = require('./b').B;\n",
            "a.js": "const { B } = require('.');\n"
            "function run() { const b = new B(); b.go(); }\n",
        },
    )
    assert calls() == {"base.js::Base.go"}


@pytest.mark.parametrize(
    "lib",
    [
        "function make() {\n  function go() {}\n  return { go };\n}\n",
        "function make() {\n  const it = { go() {} };\n  return it;\n}\n",
        "function make() {\n  const it = {};\n  it.go = () => {};\n  return it;\n}\n",
        "async function make() {\n  return { go: function () {} };\n}\n",
    ],
)
def test_a_function_of_the_object_another_one_returns(tmp_path, lib):
    calls = _index(
        tmp_path,
        {
            "lib.js": f"{lib}module.exports = make;\n",
            "a.js": "const make = require('./lib');\n"
            "async function run() { const it = await make(); it.go(); }\n",
        },
    )
    assert calls() == {"lib.js::make", "lib.js::make/go"}


def test_a_function_known_by_another_name(tmp_path):
    lib = (
        "module.exports = { go: function _go() {}, now: later };\nfunction later() {}\n"
    )
    use = "const lib = require('./lib');\nfunction run() { lib.go(); lib.now(); }\n"
    calls = _index(tmp_path, {"lib.js": lib, "a.js": use})
    assert calls() == {"lib.js::_go", "lib.js::later"}


def test_a_followed_link_is_reported_as_sure(tmp_path):
    from cgh.analysis.provenance import RESOLVED, EdgeProvenance

    lib = "module.exports = { go: function _go() {}, B: class { go() {} } };\n"
    use = "const { B, go } = require('./lib');\nconst b = new B();\n"
    use += "function run() { go(); }\nfunction far() { b.go(); }\n"
    calls = _index(tmp_path, {"lib.js": lib, "a.js": use})
    assert calls() == {"lib.js::_go"}
    (method,) = calls("a.js::far")
    sure = EdgeProvenance(get_connection(tmp_path))
    for caller, target in (("run", "lib.js::_go"), ("far", method)):
        edge = (f"{tmp_path}/a.js::{caller}", f"{tmp_path}/{target}")
        assert sure.of(*edge) == RESOLVED


def test_a_required_function_called_at_once(tmp_path):
    calls = _index(
        tmp_path,
        {
            "routes.js": "module.exports = function (app) { return app; };\n",
            "a.js": "function run(app) { require('./routes')(app); }\n",
        },
    )
    assert calls() == {"routes.js::exports"}


def test_modules_that_only_pass_on_what_they_import(tmp_path):
    calls = _index(
        tmp_path,
        {
            "deep/go.ts": "export class Box { go() {} }\nexport const box = new Box();\n",
            "deep/index.ts": "export * from './go';\n",
            "index.ts": "export { box as thing } from './deep';\n"
            "export * as deep from './deep';\n",
            "a.ts": "import { thing, deep } from '.';\n"
            "function run() { thing.go(); }\nfunction far() { deep.box.go(); }\n",
        },
    )
    assert calls("a.ts::run") == {"deep/go.ts::Box.go"}
    assert calls("a.ts::far") == {"deep/go.ts::Box.go"}


def test_a_value_of_the_language_is_no_guess(tmp_path):
    use = "function run() { [].go(); JSON.go(); const s = 'x'; s.go(); }\n"
    assert _index(tmp_path, {"a.js": use})() == set()


@pytest.mark.parametrize(
    "use",
    [
        "let x = y;\nlet y = x;\nfunction run() { x.go(); }\n",
        "const x = {};\nx.x = x;\nObject.assign(x, x);\nfunction run() { x.x.nope(); }\n",
        "class A extends A {}\nfunction run() { new A().nope(); }\n",
        "function f() { return f(); }\nfunction run() { f().nope(); }\n",
    ],
)
def test_ways_that_come_back_to_themselves_end(tmp_path, use):
    assert _index(tmp_path, {"a.js": use})() <= {"a.js::f", "decoy.js::Decoy.go"}


def test_a_change_in_the_file_between_moves_the_links(tmp_path):
    lib = "exports.one = { go: function first() {} };\n"
    lib += "exports.two = { go: function second() {} };\n"
    calls = _index(
        tmp_path,
        {
            "lib.js": lib,
            "index.js": "module.exports = require('./lib').one;\n",
            "a.js": "const it = require('.');\nfunction run() { it.go(); }\n",
        },
    )
    assert calls() == {"lib.js::first"}
    _edit(tmp_path, "index.js", "module.exports = require('./lib').two;\n")
    assert calls() == {"lib.js::second"}
    # The same after the file of the function itself is read again.
    _edit(tmp_path, "lib.js", f"// moved\n{lib}")
    assert calls() == {"lib.js::second"}
    _edit(tmp_path, "lib.js", lib.replace("second", "third"))
    assert calls() == {"lib.js::third"}


def test_a_module_that_appears_later(tmp_path):
    use = "const it = require('./lib');\nfunction run() { it.go(); }\n"
    calls = _index(tmp_path, {"a.js": use})
    assert "lib.js::_go" not in calls()
    _edit(tmp_path, "lib.js", "module.exports = { go: function _go() {} };\n")
    assert calls() == {"lib.js::_go"}


def test_only_what_a_file_exports_counts_for_the_others(tmp_path):
    from cgh.parsers.js_types import declarations_of

    path = tmp_path / "lib.js"
    digests = []
    for n, text in enumerate(
        (
            "const A = class { go() {} };\nmodule.exports = A;\n",
            "// moved\nconst hidden = 1;\nconst A = class { go() {} };\n"
            "module.exports = A;\n",
            "const A = class { go() {} back() {} };\nmodule.exports = A;\n",
        )
    ):
        path.write_text(text, encoding="utf-8")
        os.utime(path, (1000 + n, 1000 + n))
        digests.append(declarations_of(str(path)).digest)
    assert digests[0] == digests[1] != digests[2]
