# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2027-01-01
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2027 ALTIKVA."
# __contributors__ = ["jndjama (Joy Ndjama)"]
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# __maintainer__ = "jndjama (Joy Ndjama)"
# __email__ = "joy.ndjama@altikva.com"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: What the last files declare stays in memory between two edits, and
#              no more than that.

import os

import pytest

from cgh import indexer
from cgh.core import db
from cgh.parsers import js_types, python_types


@pytest.mark.parametrize(
    "module, suffix, text",
    [
        (python_types, ".py", "def f{}():\n    return 1\n"),
        (js_types, ".js", "exports.f{} = () => 1\n"),
    ],
)
def test_the_last_files_stay(tmp_path, monkeypatch, module, suffix, text):
    monkeypatch.setattr(indexer, "_DECLARATIONS_KEPT", 2)
    (tmp_path / ".cgh").mkdir()
    files = [tmp_path / f"m{n}{suffix}" for n in range(4)]
    for n, file in enumerate(files):
        file.write_text(text.format(n))
    module.forget()
    try:
        for file in files:
            assert indexer.index_file(file, tmp_path)
        assert list(module._READ) == [str(file) for file in files[-2:]]

        # A file that changed is read again.
        before = module.declarations_of(str(files[-1]))
        files[-1].write_text(text.format("other"))
        os.utime(files[-1], (1, 1))
        assert module.declarations_of(str(files[-1])) is not before

        indexer.index_repo(tmp_path)
        assert not module._READ
    finally:
        module.forget()
        db.reset_connection(tmp_path)
