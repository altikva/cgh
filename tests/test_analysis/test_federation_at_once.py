# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2027-01-01
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2027 ALTIKVA."
# __contributors__ = ["jndjama (Joy Ndjama)"]
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# __maintainer__ = "jndjama (Joy Ndjama)"
# __email__ = "joy.ndjama@altikva.com"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Linked repos are asked at the same time, and answer in order.

import threading
from contextvars import ContextVar
from pathlib import Path

import pytest

from cgh.analysis.federation import at_once

_CALL: ContextVar[str] = ContextVar("call", default="")


def test_repos_answer_together_in_order():
    roots = [Path(name) for name in "abc"]
    # Passes only when the three are running at once.
    together = threading.Barrier(3, timeout=10)
    _CALL.set("mine")

    def one(root):
        together.wait()
        return root.name, _CALL.get()

    assert at_once(one, roots) == [("a", "mine"), ("b", "mine"), ("c", "mine")]


def test_one_repo_needs_no_thread():
    caller = threading.get_ident()
    assert at_once(lambda _: threading.get_ident(), [Path("a")]) == [caller]
    assert at_once(lambda _: 1, []) == []


def test_an_error_is_raised():
    def one(root):
        raise ValueError(root.name)

    with pytest.raises(ValueError, match="a"):
        at_once(one, [Path("a"), Path("b")])
