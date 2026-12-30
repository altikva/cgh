# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-30
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: `cgh setup refresh` updates the texts a released cgh wrote and
#              nothing else: a text a person edited, what surrounds a block,
#              the MCP config, the hooks and the permissions keep every byte.
#              release_0_14_5/ holds texts copied from that release.

from __future__ import annotations

import importlib.util
import json
import os
from argparse import Namespace
from pathlib import Path

import pytest

import cgh.core.managed_block as managed_block
import cgh.integrations.skill_installer as installer
from cgh.cli.commands_init import cmd_setup

REPO = Path(__file__).resolve().parents[2]
RELEASE = Path(__file__).parent / "release_0_14_5"
USAGE = (RELEASE / "usage.md").read_text(encoding="utf-8")
SKILL = (RELEASE / "record-knowledge.md").read_text(encoding="utf-8")

START, END = "<!-- codegraph-usage:start -->", "<!-- codegraph-usage:end -->"
OLD_RULE = "# When to use the codegraph MCP tools\n\n" + USAGE
OLD_BLOCK = f"{START}\n\n{USAGE.rstrip()}\n\n{END}\n"
NEW_BLOCK = installer._usage_block("codex")

CLAUDE_RULE = ".claude/rules/cgh-usage.md"
CLAUDE_SKILL = ".claude/skills/cgh-record-knowledge/SKILL.md"
BOB_SKILL = ".bob/skills/cgh-record-knowledge/SKILL.md"
CURSOR_SKILL = ".cursor/rules/cgh-record-knowledge.mdc"

# What the command must never touch. The content only has to survive.
SETTINGS = (
    ".mcp.json",
    ".claude/settings.json",
    ".claude/settings.local.json",
    ".cursor/mcp.json",
    ".gemini/settings.json",
    ".codex/config.toml",
    ".bob/mcp.json",
    ".bob/settings.json",
    ".cgh/config.toml",
    ".gitignore",
    ".git/hooks/post-commit",
)


def put(root: Path, rel: str, text: str | bytes) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode() if isinstance(text, str) else text)
    return path


def snapshot(root: Path) -> dict[str, tuple[bytes, int]]:
    return {
        path.relative_to(root).as_posix(): (path.read_bytes(), path.stat().st_mode)
        for path in root.rglob("*")
        if path.is_file()
    }


@pytest.fixture
def refresh(tmp_path, capsys):
    """Run the command on tmp_path: (exit code, what it printed)."""

    def run(dry_run: bool = False) -> tuple[int, str]:
        code = 0
        try:
            args = Namespace(root=str(tmp_path), target="refresh", dry_run=dry_run)
            cmd_setup(args)
        except SystemExit as stop:
            code = stop.code
        return code, capsys.readouterr().out

    return run


def old_repo(root: Path) -> None:
    """A repo set up by 0.14.5 for every client, with the user's own text."""
    fm, body = installer._parse_skill(RELEASE / "record-knowledge.md")
    mdc = (
        f"---\ndescription: {fm['description']}\nalwaysApply: false\n"
        f"# codegraph-skill: {fm['name']}\n---\n\n{body.rstrip()}\n"
    )
    put(root, CLAUDE_RULE, OLD_RULE)
    put(root, ".bob/rules/cgh-usage.md", OLD_RULE)
    put(root, CLAUDE_SKILL, SKILL)
    put(root, BOB_SKILL, SKILL)
    put(root, CURSOR_SKILL, mdc)
    put(root, "AGENTS.md", f"# Mine\n\n{OLD_BLOCK}\nAfter.\n")
    put(root, "GEMINI.md", OLD_BLOCK)


def test_an_old_release_is_brought_up_to_date(tmp_path, refresh):
    old_repo(tmp_path)
    for rel in SETTINGS:
        put(tmp_path, rel, b'{"mcp__codegraph": "caf\xe9"}\r\n')
    before = snapshot(tmp_path)

    code, out = refresh()
    after = snapshot(tmp_path)
    assert code == 0 and "7 updated." in out
    assert after.keys() == before.keys()  # nothing is created
    for rel in SETTINGS:
        assert after[rel] == before[rel]

    skill = REPO / "cgh" / "skills" / "cgh-record-knowledge" / "SKILL.md"
    fm, body = installer._parse_skill(skill)
    assert after[CLAUDE_RULE][0] == installer.CLAUDE_RULE_TEXT.encode()
    assert after[".bob/rules/cgh-usage.md"][0] == installer.BOB_RULE_TEXT.encode()
    assert after[CLAUDE_SKILL][0] == after[BOB_SKILL][0] == skill.read_bytes()
    assert after[CURSOR_SKILL][0] == installer._format_mdc(fm, body).encode()
    assert after["AGENTS.md"][0] == f"# Mine\n\n{NEW_BLOCK}\nAfter.\n".encode()
    assert after["GEMINI.md"][0] == NEW_BLOCK.encode()

    code, out = refresh()
    assert code == 0 and "Installed texts are up to date." in out
    assert snapshot(tmp_path) == after


def test_a_replaced_file_keeps_its_line_endings_and_mode(tmp_path, refresh):
    rule = put(tmp_path, CLAUDE_RULE, OLD_RULE.replace("\n", "\r\n"))
    rule.chmod(0o640)
    mode = rule.stat().st_mode
    assert refresh()[0] == 0
    expected = installer.CLAUDE_RULE_TEXT.replace("\n", "\r\n").encode()
    assert rule.read_bytes() == expected and rule.stat().st_mode == mode
    assert "Installed texts are up to date." in refresh()[1]


@pytest.mark.parametrize(
    ("before", "after", "eol"),
    [
        (b"# R\xe9gles\r\n\r\n", b"\r\nFin \xe0 moi", "\r\n"),
        ("# Règles\n\n".encode(), "\n# Après\n".encode(), "\n"),
        (b"\xef\xbb\xbf# Mine\r\n", b"last\r\n", "\r\n"),
        (b"caf\xe9\n", b"", "\n"),
    ],
)
def test_the_bytes_around_a_block_never_change(tmp_path, refresh, before, after, eol):
    raw = before + OLD_BLOCK.replace("\n", eol).encode() + after
    agents = put(tmp_path, "AGENTS.md", raw)
    assert refresh()[0] == 0
    assert agents.read_bytes() == (
        before + NEW_BLOCK.replace("\n", eol).encode() + after
    )


@pytest.mark.parametrize(
    ("rel", "raw"),
    [
        (CLAUDE_SKILL, SKILL.encode() + b"caf\xe9\r\n"),
        (CLAUDE_RULE, OLD_RULE.replace("\n", "\r\n").encode() + b"\r\n"),
        (CURSOR_SKILL, b"mine"),
        ("AGENTS.md", OLD_BLOCK.encode().replace(b"local code", b"caf\xe9 code")),
        ("GEMINI.md", NEW_BLOCK.replace("Read", "read", 1).encode()),
    ],
)
def test_an_edited_text_is_kept_and_named(tmp_path, refresh, rel, raw):
    path = put(tmp_path, rel, raw)
    for dry_run in (True, False):
        code, out = refresh(dry_run)
        assert code == 0 and "1 kept" in out
        assert f"  kept           {rel}" in out and "it was edited" in out
    assert path.read_bytes() == raw


@pytest.mark.parametrize(
    ("raw", "why"),
    [
        (OLD_BLOCK + "\n" + NEW_BLOCK, "delete the older one"),
        (OLD_BLOCK + "\n" + OLD_BLOCK, "exactly one pair"),
        (OLD_BLOCK.replace(END, ""), "exactly one pair"),
        (NEW_BLOCK.replace("<!-- cgh-usage:start -->", ""), "exactly one pair"),
    ],
)
def test_a_block_cgh_cannot_tell_apart_is_kept(tmp_path, refresh, raw, why):
    agents = put(tmp_path, "AGENTS.md", raw)
    code, out = refresh()
    assert code == 0 and "1 kept" in out and why in out
    assert agents.read_bytes() == raw.encode()


def test_two_old_blocks_of_one_file_are_both_updated(tmp_path, refresh, monkeypatch):
    from cgh.integrations import text_refresh

    start, end = text_refresh.marks("codegraph", "skills")
    skills = f"{start}\n\n## Skills of an older version\n\n{end}\n"
    released = {
        kind: {text_refresh.digest(block.rstrip().encode()): "v0.0.1"}
        for kind, block in (("usage", OLD_BLOCK), ("skills", skills))
    }
    listed = tmp_path / "released.json"
    listed.write_text(json.dumps(released), encoding="utf-8")
    monkeypatch.setattr(text_refresh, "RELEASED", listed)

    agents = put(tmp_path, "AGENTS.md", f"# Mine\n\n{skills}\nMid.\n\n{OLD_BLOCK}")
    assert "2 updated." in refresh()[1]
    new_skills = installer._format_agents_md_section()[0]
    expected = f"# Mine\n\n{new_skills}\nMid.\n\n{NEW_BLOCK}"
    assert agents.read_bytes() == expected.encode()


@pytest.mark.parametrize(
    "now",
    [
        OLD_BLOCK.replace("local code", "my code", 1),
        OLD_BLOCK.replace(END, ""),
        "# The block is gone\n",
    ],
)
def test_a_block_changed_after_the_scan_is_kept(tmp_path, now):
    from cgh.integrations.text_refresh import Scan

    agents = put(tmp_path, "AGENTS.md", OLD_BLOCK)
    scan = Scan(tmp_path)
    assert scan.count("old") == 1
    agents.write_bytes(now.encode())
    scan.refresh()
    assert agents.read_bytes() == now.encode()
    (text,) = scan.texts
    assert text.state == "kept" and "it changed" in text.why


def test_the_exit_codes_of_a_dry_run(tmp_path, refresh, monkeypatch):
    rule = put(tmp_path, CLAUDE_RULE, installer.CLAUDE_RULE_TEXT)
    code, out = refresh(dry_run=True)
    assert code == 0 and "Installed texts are up to date. Nothing was written." in out

    rule.write_text(OLD_RULE, encoding="utf-8")
    put(tmp_path, "AGENTS.md", OLD_BLOCK)
    before = snapshot(tmp_path)
    code, out = refresh(dry_run=True)
    assert code == 1 and "2 to update. Nothing was written." in out
    assert f"  would update   {CLAUDE_RULE}\n" in out
    assert snapshot(tmp_path) == before

    read = Path.read_bytes

    def refuse(path):
        if path.name == "AGENTS.md":
            raise PermissionError(13, "Permission denied", str(path))
        return read(path)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_bytes", refuse)
        code, out = refresh(dry_run=True)
    assert code == 2 and "1 to update, 1 failed. Nothing was written." in out
    assert "  failed         AGENTS.md: cannot be read (Permission denied)" in out
    assert snapshot(tmp_path) == before


def test_a_failed_write_does_not_stop_the_others(tmp_path, refresh, monkeypatch):
    skill = put(tmp_path, CLAUDE_SKILL, SKILL)
    rule = put(tmp_path, CLAUDE_RULE, OLD_RULE)
    put(tmp_path, "AGENTS.md", OLD_BLOCK)
    replace = os.replace

    def refuse(source, target):
        if Path(target).name == "SKILL.md":
            raise OSError(28, "No space left on device")
        replace(source, target)

    monkeypatch.setattr(managed_block.os, "replace", refuse)
    code, out = refresh()
    assert code == 2 and "2 updated, 1 failed." in out
    assert f"failed         {CLAUDE_SKILL}: cannot be written (No space left" in out
    assert skill.read_text(encoding="utf-8") == SKILL
    assert rule.read_text(encoding="utf-8") == installer.CLAUDE_RULE_TEXT
    assert [p.name for p in skill.parent.iterdir()] == ["SKILL.md"]


def test_no_cgh_text_in_the_repo(tmp_path, refresh):
    put(tmp_path, "AGENTS.md", "# Mine\n")
    put(tmp_path, ".claude/skills/cgh-of-mine/SKILL.md", "mine")
    before = snapshot(tmp_path)
    for dry_run in (True, False):
        code, out = refresh(dry_run)
        assert code == 0 and "No cgh text in this repo." in out
    assert snapshot(tmp_path) == before


@pytest.mark.parametrize("where", ["inside", "outside"])
@pytest.mark.parametrize(
    ("link", "rel", "text"),
    [
        ("AGENTS.md", "AGENTS.md", OLD_BLOCK),
        (CLAUDE_RULE, CLAUDE_RULE, OLD_RULE),
        (".claude/skills", CLAUDE_SKILL, SKILL),
    ],
)
def test_a_link_is_not_followed(
    tmp_path, tmp_path_factory, refresh, where, link, rel, text
):
    away = tmp_path / "shared" if where == "inside" else tmp_path_factory.mktemp("x")
    target = away / "real"
    inside = Path(rel).relative_to(link)
    real = put(away, (Path("real") / inside).as_posix(), text)
    (tmp_path / link).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / link).symlink_to(target, target_is_directory=target.is_dir())
    code, out = refresh()
    assert code == 0 and "1 kept" in out
    assert f"  kept           {link}: it is a link" in out
    assert (tmp_path / link).is_symlink()
    assert real.read_text(encoding="utf-8") == text


def test_a_claude_md_linked_to_agents_md(tmp_path, refresh):
    agents = put(tmp_path, "AGENTS.md", OLD_BLOCK)
    (tmp_path / "CLAUDE.md").symlink_to("AGENTS.md")
    out = refresh()[1]
    assert "1 updated, 1 kept." in out and "CLAUDE.md: it is a link" in out
    assert agents.read_text(encoding="utf-8") == NEW_BLOCK


def test_a_text_cgh_no_longer_ships_is_named(tmp_path, refresh):
    put(tmp_path, ".claude/skills/cgh-use-codegraph/SKILL.md", "mine now")
    put(tmp_path, ".claude/skills/cgh-use-cgh/SKILL.md", "mine too")
    put(tmp_path, ".bob/rules/00-codegraph-usage.md", OLD_RULE)
    before = snapshot(tmp_path)
    code, out = refresh()
    assert code == 0 and snapshot(tmp_path) == before
    assert "0 updated, 1 kept, 2 not shipped." in out
    assert (
        "  not shipped    .claude/skills/cgh-use-codegraph: it was edited; "
        ".claude/skills/cgh-use-cgh replaced it"
    ) in out
    assert "  not shipped    .bob/rules/00-codegraph-usage.md: " in out
    assert (
        "`cgh setup bob` adds .bob/rules/cgh-usage.md in its place, but it also "
        "writes the MCP config"
    ) in out


def test_a_new_skill_is_named_not_installed(tmp_path, refresh):
    put(tmp_path, CLAUDE_SKILL, SKILL)
    out = refresh()[1]
    assert "  not installed  .claude/skills/cgh-checkpoint: `cgh setup claude`" in out
    assert "overwrites the skills you edited" in out
    assert ".bob/" not in out and ".cursor/" not in out
    assert not (tmp_path / ".claude/skills/cgh-checkpoint").exists()


@pytest.mark.parametrize("linked", [True, False])
def test_the_worktree_line(tmp_path, refresh, monkeypatch, linked):
    from cgh.integrations import worktree

    monkeypatch.setattr(worktree, "in_git_worktree", lambda root: linked)
    put(tmp_path, CLAUDE_RULE, OLD_RULE)
    assert ("In this worktree" in refresh()[1]) is linked
    assert "In this worktree" not in refresh()[1]  # nothing left to update


def test_every_text_of_today_is_in_the_released_list(tmp_path):
    """Changing a text without running scripts/released_texts.py fails here.
    The version before the change was in the list by the same rule, so the
    next one still recognises it."""
    path = REPO / "scripts" / "released_texts.py"
    spec = importlib.util.spec_from_file_location("released_texts", path)
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)

    listed = json.loads(script.RELEASED.read_text(encoding="utf-8"))
    today = script.install(REPO, "cgh.integrations.skill_installer", tmp_path / "work")
    assert {"usage", "skills", CLAUDE_RULE, CLAUDE_SKILL, CURSOR_SKILL} <= today.keys()
    unknown = [key for key, new in today.items() if new - listed.get(key, {}).keys()]
    assert not unknown, "run: uv run python scripts/released_texts.py"


class TestTellingThePerson:
    @pytest.fixture
    def header(self, tmp_path, monkeypatch, capsys):
        from cgh.cli.commands_session import print_resume_header

        def run() -> str:
            print_resume_header(tmp_path, {})
            return capsys.readouterr().out

        return run

    def test_a_session_start_says_it_in_one_line(self, tmp_path, header):
        put(tmp_path, "GEMINI.md", OLD_BLOCK)
        out = header()
        assert out.count("\n") == 1 and "`cgh setup refresh`" in out

    def test_a_session_start_is_silent_otherwise(self, tmp_path, header, monkeypatch):
        put(tmp_path, "GEMINI.md", NEW_BLOCK)
        put(tmp_path, CLAUDE_RULE, "mine")
        assert header() == ""

        from cgh.integrations import text_refresh

        put(tmp_path, "GEMINI.md", OLD_BLOCK)
        monkeypatch.setattr(text_refresh, "RELEASED", tmp_path / "gone.json")
        assert header() == ""

    def test_a_session_start_reads_each_text_once(self, tmp_path, monkeypatch):
        from cgh.integrations.text_refresh import session_line

        root, read, reads = tmp_path.resolve(), Path.read_bytes, []

        def counted(path):
            if path.is_relative_to(root):
                reads.append(path.relative_to(root).as_posix())
            return read(path)

        put(tmp_path, "src/app.py", "x = 1\n")
        put(tmp_path, ".claude/skills/mine/SKILL.md", "mine")
        with monkeypatch.context() as patch:
            patch.setattr(Path, "read_bytes", counted)
            assert session_line(tmp_path) == ""
        assert reads == []

        others = snapshot(tmp_path).keys()
        for tool in ("codex", "gemini", "cursor", "bob"):
            installer.install_usage_guidelines(tmp_path, tool)
        installer.install_for_tools(
            tmp_path, ["claude", "cursor", "codex", "gemini", "bob"]
        )
        texts = snapshot(tmp_path).keys() - others
        with monkeypatch.context() as patch:
            patch.setattr(Path, "read_bytes", counted)
            assert session_line(tmp_path) == ""
        assert sorted(reads) == sorted(texts)

    def test_doctor_names_the_old_texts_of_every_client(self, tmp_path, capsys):
        from cgh.cli.commands_monitor import cmd_doctor

        old_repo(tmp_path)
        cmd_doctor(Namespace(root=str(tmp_path), strict=False))
        out = capsys.readouterr().out
        for name in (
            CLAUDE_RULE,
            BOB_SKILL,
            CURSOR_SKILL,
            "AGENTS.md (",
            "GEMINI.md (",
        ):
            assert f"would update   {name}" in out
        assert "cgh setup refresh" in out
