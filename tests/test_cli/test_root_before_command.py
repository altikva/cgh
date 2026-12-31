# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-31
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: `cgh --root <dir> <command>` works on <dir>, for every command.
#              The parsers are the ones main() builds, plus an invented plugin;
#              the commands that write run for real in invented directories.

from __future__ import annotations

import argparse
import json
import os
import sys

import pytest

import cgh.__main__ as cli
from tests.test_cli.test_index_root import _cgh, _project, _state

BEFORE, AFTER = "before", "after"


class _Parsed(Exception):
    """Raised in place of reading the arguments."""


def _register_demo(sub) -> None:
    """A plugin whose --root have defaults of their own, None included."""

    def show(args) -> None:
        print(json.dumps([args.root, getattr(args, "place", "unset")]))

    demo = sub.add_parser("demo")
    demo.add_argument("--root", default=None)
    demo.set_defaults(func=show)
    nested = demo.add_subparsers(dest="demo_cmd")
    nested.add_parser("other-dest").add_argument("--root", dest="place")
    nested.add_parser("required").add_argument("--root", required=True)
    late = nested.add_parser("set-defaults")
    late.add_argument("--root")
    late.set_defaults(root="its own")


@pytest.fixture
def demo_plugin(monkeypatch):
    monkeypatch.setattr("cgh.plugins.load_plugins", lambda root: [])
    monkeypatch.setattr(
        "cgh.plugins.cli_registrars", lambda: [("demo", _register_demo)]
    )


@pytest.fixture
def build(demo_plugin, monkeypatch):
    """The parser main() is about to use, new each time, with no command run."""
    seen: list[argparse.ArgumentParser] = []

    def stop(self, *_args, **_kwargs):
        seen.append(self)
        raise _Parsed

    def _build() -> argparse.ArgumentParser:
        with monkeypatch.context() as patch:
            patch.setattr(cli._LogoArgumentParser, "parse_args", stop)
            patch.setattr(sys, "argv", ["cgh", "status"])
            with pytest.raises(_Parsed):
                cli.main()
        return seen.pop()

    return _build


def _commands(parser, path=()):
    """Every registered command with its parser, nested ones included."""
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for name, sub in action.choices.items():
                yield (*path, name), sub
                yield from _commands(sub, (*path, name))


def _root_option(parser):
    return next((a for a in parser._actions if "--root" in a.option_strings), None)


def _needed(parser) -> list[str]:
    """A value for each argument the command cannot do without."""
    return [
        str(next(iter(a.choices))) if a.choices else "x"
        for a in parser._actions
        if not a.option_strings
        and a.nargs in (None, "+")
        and not isinstance(a, argparse._SubParsersAction)
    ]


@pytest.mark.parametrize("given", [["--root", BEFORE], [f"--root={BEFORE}"]])
def test_every_command_takes_the_root_given_before_it(build, given):
    lost, overruled = [], []
    commands = dict(_commands(build()))
    assert {("reset",), ("knowledge", "import"), ("demo", "required")} <= set(commands)
    for path, parser in commands.items():
        option = _root_option(parser)
        dest = option.dest if option else "root"
        argv = [*given, *path, *_needed(parser)]
        if getattr(build().parse_args(argv), dest) != BEFORE:
            lost.append(" ".join(path))
        if option:
            args = build().parse_args([*argv, "--root", AFTER])
            if getattr(args, dest) != AFTER:
                overruled.append(" ".join(path))
    assert (lost, overruled) == ([], [])


def test_without_a_root_every_command_keeps_its_default(build):
    changed = []
    for path, parser in _commands(build()):
        option = _root_option(parser)
        if option is None or option.required:
            continue
        args = build().parse_args([*path, *_needed(parser)])
        expected = option.default if path[0] == "demo" else os.getcwd()
        if os.path.abspath(getattr(args, option.dest) or "") != os.path.abspath(
            expected or ""
        ):
            changed.append(" ".join(path))
    assert changed == []


@pytest.mark.parametrize(
    ("argv", "root"),
    [(["demo"], None), (["--root", "there", "demo"], "there")],
)
def test_a_plugin_command_runs_on_the_root(
    demo_plugin, tmp_path, monkeypatch, capsys, argv, root
):
    _project(tmp_path / "there", "there.py")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["cgh", *argv])

    cli.main()

    assert json.loads(capsys.readouterr().out) == [root, "unset"]


def test_reset_leaves_the_current_directory_alone(tmp_path):
    here = _project(tmp_path / "here", "here.py")
    there = _project(tmp_path / "there", "there.py")
    for root in (here, there):
        (root / ".cgh" / "graph.duckdb").write_bytes(b"old")
    before = _state(here)

    run = _cgh(here, "--root", str(there), "reset", "--yes", home=tmp_path / "home")

    assert run.returncode == 0, run.stderr
    assert (there / ".cgh" / "graph.duckdb").read_bytes() != b"old"
    assert (there / ".cgh" / "scan_meta.json").is_file()
    assert _state(here) == before


def test_knowledge_outcome_is_recorded_in_the_root(tmp_path):
    here = _project(tmp_path / "here", "here.py")
    there = _project(tmp_path / "there", "there.py")
    before = _state(here)
    root, home = ["--root", str(there)], tmp_path / "home"

    outcome = ["knowledge", "outcome", "useful", "--file", "there.py"]
    run = _cgh(here, *root, *outcome, home=home)
    listed = _cgh(here, *root, "knowledge", "outcomes", "--json", home=home)

    assert run.returncode == 0, run.stderr
    assert "there.py" in listed.stdout
    assert _state(here) == before


def test_knowledge_promote_reads_the_root_as_given(tmp_path):
    here = _project(tmp_path / "here", "here.py")
    there = _project(tmp_path / "there", "there.py")
    (there / "sub").mkdir()
    home = tmp_path / "home"
    note = ["papercut", "add", "the build hangs", "--fix", "restart it"]
    assert _cgh(there, *note, home=home).returncode == 0

    def promote(root, *source):
        argv = ["knowledge", "promote", *source, "--to", str(here), "--json"]
        return _cgh(here, "--root", str(root), *argv, home=home)

    # --from wins, and a root without a store never means the one above it.
    for run, source in (
        (promote(there, "--from", "."), here),
        (promote(there / "sub"), there / "sub"),
    ):
        assert run.returncode == 1
        error = json.loads(run.stdout)["error"]
        assert error == f"No knowledge store under {source.resolve()}"
    run = promote(there)
    assert run.returncode == 0, run.stdout + run.stderr
    assert json.loads(run.stdout)["promoted"] == 1
