# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-04-12
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Ship cgh skills and deploy them per AI tool.
#
# Source: cgh/skills/<name>/SKILL.md (Claude-format with YAML frontmatter)
#
# Deploy targets:
#   - Claude Code:  <project>/.claude/skills/<name>/SKILL.md        (verbatim)
#   - Cursor:       <project>/.cursor/rules/<name>.mdc              (MDC format)
#   - Codex CLI:    <project>/AGENTS.md                             (appended section)
#   - Gemini CLI:   <project>/GEMINI.md                             (appended section)
#
# Single-file agents (Codex/Gemini) get a delimited "cgh skills" block
# so re-installs can update the block in place without clobbering user content.

from __future__ import annotations

import re
import shutil
from pathlib import Path

from cgh.core.utils import ensure_dir as _ensure_dir
from cgh.core.utils import naming_path
from cgh.integrations.tool_guide import SEARCH_GUIDE

_BLOCK_START = "<!-- cgh-skills:start -->"
_BLOCK_END = "<!-- cgh-skills:end -->"

_USAGE_BLOCK_START = "<!-- cgh-usage:start -->"
_USAGE_BLOCK_END = "<!-- cgh-usage:end -->"

# Canonical "when to use cgh" guidance, injected into the agent's
# root rules file (CLAUDE.md / AGENTS.md / GEMINI.md) when the user opts in.
_USAGE_BODY = (
    """## cgh, use MCP tools before Read/Grep

This project is indexed by **cgh**, a local code graph +
Claude Code memory + plans + persistent knowledge, all exposed via
MCP. Always prefer cgh tools over reading files directly.

**Pick the tool by the question**

```
"""
    + SEARCH_GUIDE
    + """```

**Token cost mental model**: MCP tool execution is server-side and
costs ZERO model tokens. The only tokens you spend are on the JSON
response, which is capped, truncated, and structured. Read/Grep,
in contrast, pull the full file into the transcript. Rule of thumb:
when in doubt, call a cgh tool; it's almost always cheaper
than reading.

**Workflow matrix, when to call what**

- **Task kickoff / new feature** (*"how does X work"*, *"where to add Y"*):
  1. `mcp__cgh__context_for_task(task, session_id=<id>)`
, merges graph + memory + plans + knowledge in one call
  2. `mcp__cgh__architecture_overview()` or `domain_map(keyword)`
  3. `mcp__cgh__endpoints(path_pattern)` for API questions
- **Symbol lookup** (*"where is X defined"*, *"what calls Y"*):
  1. `symbol_lookup` / `find_callers` / `find_callees`
  2. `search_symbols` for a half-known name, `fts_search` for code described
     in words (a sentence is fine, French or English)
- **Text/regex pattern search** (*"find every occurrence of X"*):
  1. `pattern_search(pattern, glob?, max_results?)`, INSTEAD of Grep.
     Returns hits grouped by file, with line numbers. Then Read only those lines.
  2. The same holds in the shell: `git grep`, `grep -r`, `rg`, `find -name`
     and `sed -n` / `cat` on a source file are Grep and Read by another
     route. Locate with cgh first; keep shell search for logs and files
     cgh does not index.
- **Known-preference territory** (commit style, naming, workflow):
  1. `memory_search(query, kind="feedback")` BEFORE asking the user
- **User hints at a past plan** (*"the refactor we planned"*):
  1. `plan_search(query)`
- **Problem that might have been solved before**:
  1. `knowledge_search(query)`, notes saved in earlier sessions (not the
     code: for code use the tools above)
  2. `knowledge_terms()` for the glossary of captured topics
- **You learn something worth remembering** (pattern / decision /
  gotcha / style / glossary term):
  1. `knowledge_record(title, body, kind, tags, file_refs?)`
- **A knowledge entry helped or misled you**: record an outcome,
  `knowledge_outcome(verdict="useful"|"dead_end"|"corrected", entry_id, note?)`.
- **Tooling or the environment fails (NOT your code)**: a wedged process, a
  held lock, `SERVICE_DISABLED`, a CI job stuck `queued`, a stale token while
  another credential works, a flag that misbehaves. This is a *papercut*, and
  handling it is not optional:
  1. FIRST, before investigating: `knowledge_search("papercut <symptom>")`.
     Someone may have already paid for the fix.
  2. AFTER you lose time and find the fix: `knowledge_record(title="Papercut:
     <symptom>", body="Symptom ... Fix ...", kind="gotcha", tags="papercut,
     <tool>")`, so the next session does not re-pay it. `cgh papercut add` is
     the no-MCP backup; `cgh papercut` lets the human read the list.
- **About to inspect a file cgh can't parse** (an image, a legacy office file
  such as doc/xls/ppt; pdf, docx, xlsx, pptx and csv ARE parsed, use
  `search_docs` / `doc_outline` for those) and
  **after** you do: it is opaque, so treat it as a cache.
  1. BEFORE reading: the Read hook surfaces any saved summary automatically;
     outside Claude Code, `cgh artifact recall <path>` first. Use a fresh
     summary instead of re-reading.
  2. AFTER reading: `knowledge_record(title="<file>", body="<what it holds>",
     kind="note", tags="artifact", file_refs=["<path>"])`, so the next session
     does not re-pay the read. `cgh artifact note` is the no-MCP backup;
     `cgh artifact recall`/`list` lets the human read them.
- **After `git pull` / `checkout` / `rebase`**:
  1. `scan_status` → `incremental_reindex` if stale
- **Including a sibling repo**: `add_directory(path)` (hot, no restart)

**Federation, multi-repo workspaces**

When this project declares `subrepos = […]` in `.cgh/config.toml`
(check via `cgh federate list`), every read tool above transparently
fans out to each subrepo's read-only DB and aggregates results. You
don't call extra tools, same `symbol_lookup`, same `find_callers`,
same `pattern_search`. What changes is the response shape:

- **Every result has a `scope` field**: `"parent"` or `"<subrepo-name>"`.
  Use it to disambiguate when the same symbol exists in multiple repos
  (common for utility names like `init`, `Config`, `handler`), and to
  know which working tree to pass to `Read`, child symbols live under
  the child's path, not the parent's.
- **Cross-repo edges are NOT inferred**. `find_callers("foo")` in
  subrepo A won't list callers from subrepo B. `subgraph` import edges
  stop at repo boundaries. Treat each scope as an independent island.
  When tracing a call chain across repos, run the tool once per scope
  (the federation already does this, but interpret results accordingly).
- **`find_dead_code` is per-scope**. A symbol marked dead in scope X may
  actually be called from scope Y. The response has an explicit `note`
  field reminding you. Never delete based on a single-scope dead verdict
  in a federated workspace.
- **Partial results**: if a child DB is locked (its own owner is
  reindexing) or schema-mismatched, the response has `partial: true` and
  `warnings: [{scope, error}]`. Results are useful but incomplete for
  that scope. Re-query in a moment if you need full coverage.
- **NOT federated**: `knowledge_*`, `memory_*`, `plan_*`. Each project
  keeps its own. `knowledge_search` from the parent only sees the
  parent's stored entries, to learn from a child's knowledge, you'd
  need to switch context to that child or import explicitly.
- **Setup**: `cgh federate add <path>`, `cgh federate list`,
  `cgh federate verify`. Init auto-detects nested `.cgh/` dirs and
  offers federation when run from a workspace folder.

**Context lifecycle, persist before compaction, reload after**

Your context window is finite. cgh knowledge survives across
sessions and compactions, but only if you write it before the window
shrinks and reload it after.

- **When context usage exceeds ~80%** (you feel the window tightening,
  or the system warns about approaching limits):
  1. Proactively call `knowledge_record(title, body, kind, tags)` for
     every non-trivial insight, decision, or pattern learned this session
     that is NOT already captured. Better to over-record than to lose.
  2. Call `compact_session(session_id, title, digest, tags)` to persist
     a structured summary of the full session into knowledge.
  3. These survive compaction, raw conversation context does not.

- **When you cannot see your context usage** (IBM Bob compacts a task
  around 190k tokens and caps it at 270k, with no warning to you): do
  not wait for a signal. Call `checkpoint(session_id, digest)` after each
  finished step and before any long sub-task, with what is done, the
  decisions and what is still open. The session id is the one the
  SessionStart header gave you. A cgh nudge or a blocked tool call
  asking for a checkpoint means do it now, then go on.

- **Before a `/clear`, or when the user wants to wrap up**: run the
  `cgh-checkpoint` skill (`/cgh-checkpoint` in Claude Code). It writes the
  goal, what is done, the decisions, what is open and the next step. The
  lifecycle hooks only record what changed, not why.

- **Immediately after context compaction / session resume**:
  1. `resume(session_id)`: a short summary. Follow its standing
     instructions. When `last_session` is your own (`own: true`), continue
     from its next step; `resume(section="digests")` has the full checkpoint.
  2. Otherwise: `knowledge_list(limit=20)` for recent learnings,
     `knowledge_search(query)` for the current task, `memory_search(query)`
     for preferences and feedback, `plan_search(query)` for an active plan.
  3. This is CRITICAL: without this step you restart from zero. With it,
     you resume with full cross-session continuity.

- **Session start** (new conversation on this project):
  1. Same reload sequence: `knowledge_list` + `memory_search("feedback")`
  2. `knowledge_terms()` to see the glossary of what's been captured

Only use `Read` on the exact line ranges returned by a cgh tool.
Never `ls`/`find`/`tree` for structure, `architecture_overview` has it.
Never `git grep` / `grep -r` / `rg` / `sed -n` to find what to edit:
`symbol_lookup` and `pattern_search` return the file:line directly.
Never re-derive a fact that could be looked up via `memory_search` or
`knowledge_search`.
"""
)


# ---------------------------------------------------------------------------
# Source discovery
# ---------------------------------------------------------------------------


def _skills_source_dir() -> Path:
    """Directory inside the installed cgh package that holds skills.
    The skills live at cgh/skills/; this module is cgh/
    integrations/skill_installer.py, so the source dir is one level up
    (`.parent` is integrations/, not the package root)."""
    return Path(__file__).parent.parent / "skills"


# A skill directory name: lowercase letters, digits and dashes. On Windows,
# pip and uv stash a directory they are replacing under "~" plus the name
# minus its first letter ("cgh-x" becomes "~gh-x") and can leave it behind
# when a file in it was locked; such a leftover is no skill.
_SKILL_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")


def _is_skill_dir(path: Path) -> bool:
    """A bundled skill: a directory with a valid skill name and a SKILL.md."""
    return (
        bool(_SKILL_NAME_RE.match(path.name))
        and path.is_dir()
        and (path / "SKILL.md").exists()
    )


def list_bundled_skills() -> list[str]:
    """Return names of all skills shipped with cgh."""
    src = _skills_source_dir()
    if not src.exists():
        return []
    return sorted(d.name for d in src.iterdir() if _is_skill_dir(d))


def _parse_skill(path: Path) -> tuple[dict, str]:
    """
    Parse a Claude-format SKILL.md. Returns (frontmatter_dict, body_markdown).
    Frontmatter is a simple YAML-ish dict (name, description).
    """
    text = path.read_text(encoding="utf-8")
    match = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.DOTALL)
    if not match:
        return {}, text
    raw_fm, body = match.groups()
    fm: dict = {}
    for line in raw_fm.splitlines():
        if ":" in line:
            k, _, v = line.partition(":")
            fm[k.strip()] = v.strip()
    return fm, body.lstrip()


def _iter_skills() -> list[tuple[str, dict, str, Path]]:
    """Yield (name, frontmatter, body, skill_dir) for every bundled skill."""
    src = _skills_source_dir()
    if not src.exists():
        return []
    out: list[tuple[str, dict, str, Path]] = []
    for skill_dir in sorted(src.iterdir()):
        if not _is_skill_dir(skill_dir):
            continue
        fm, body = _parse_skill(skill_dir / "SKILL.md")
        out.append((skill_dir.name, fm, body, skill_dir))
    return out


# ---------------------------------------------------------------------------
# Per-tool installers
# ---------------------------------------------------------------------------


def install_claude(
    project_root: str | Path, overwrite_modified: bool = True
) -> list[str]:
    """
    Copy skills verbatim to <project>/.claude/skills/<name>/.

    If overwrite_modified=False, any SKILL.md whose content differs from
    the bundled version is kept as-is (user edits preserved). Identical
    copies and missing files are always written. Defaults to True for
    backwards compatibility with cmd_setup.
    """
    project_root = Path(project_root)
    dest_root = project_root / ".claude" / "skills"
    _ensure_dir(dest_root)

    installed: list[str] = []
    for name, _fm, _body, skill_dir in _iter_skills():
        _remove_stash_copy(dest_root, name)
        target_dir = dest_root / name
        _ensure_dir(target_dir)
        for f in skill_dir.rglob("*"):
            if not f.is_file():
                continue
            rel = f.relative_to(skill_dir)
            dest = target_dir / rel
            _ensure_dir(dest.parent)
            if (
                not overwrite_modified
                and dest.exists()
                and _file_content_differs(f, dest)
            ):
                # Local customization, leave it alone.
                continue
            with naming_path(dest):
                shutil.copy2(f, dest)
        installed.append(name)
    return installed


def _remove_stash_copy(dest_root: Path, name: str) -> None:
    """Drop the copy an older cgh installed from a Windows stash leftover:
    "~gh-x" next to "cgh-x", holding that same skill. Anything else under a
    "~" name is left alone."""
    stash = dest_root / ("~" + name[1:])
    skill_file = stash / "SKILL.md"
    if not skill_file.is_file():
        return
    fm, _body = _parse_skill(skill_file)
    if fm.get("name") == name:
        shutil.rmtree(stash)


def detect_modified_skills(project_root: str | Path) -> list[str]:
    """
    Return the list of skill names whose bundled SKILL.md differs from
    what's on disk under <project>/.claude/skills/. Used by `cgh init`
    to warn before overwriting user edits.
    """
    project_root = Path(project_root)
    dest_root = project_root / ".claude" / "skills"
    if not dest_root.exists():
        return []
    modified: list[str] = []
    for name, _fm, _body, skill_dir in _iter_skills():
        src = skill_dir / "SKILL.md"
        dst = dest_root / name / "SKILL.md"
        if not dst.exists():
            continue
        if _file_content_differs(src, dst):
            modified.append(name)
    return modified


def _file_content_differs(a: Path, b: Path) -> bool:
    """Byte-level diff. Cheap enough for skill files."""
    try:
        return a.read_bytes() != b.read_bytes()
    except OSError:
        return True


def install_cursor(project_root: Path) -> list[str]:
    """
    Emit Cursor MDC rules to <project>/.cursor/rules/<name>.mdc.
    Cursor uses MDC format: YAML frontmatter + markdown body.
    """
    rules_dir = project_root / ".cursor" / "rules"
    _ensure_dir(rules_dir)

    installed: list[str] = []
    for name, fm, body, _skill_dir in _iter_skills():
        # A rule an older cgh wrote from a Windows stash leftover.
        (rules_dir / f"~{name[1:]}.mdc").unlink(missing_ok=True)
        mdc = _format_mdc(fm, body)
        rule = rules_dir / f"{name}.mdc"
        with naming_path(rule):
            rule.write_text(mdc, encoding="utf-8")
        installed.append(name)
    return installed


def install_codex(project_root: Path) -> list[str]:
    """Append/update a cgh-skills block in <project>/AGENTS.md."""
    return _install_agents_md(project_root / "AGENTS.md")


def install_gemini(project_root: Path) -> list[str]:
    """Append/update a cgh-skills block in <project>/GEMINI.md."""
    return _install_agents_md(project_root / "GEMINI.md")


def install_bob(project_root: Path) -> list[str]:
    """Copy skills verbatim to <project>/.bob/skills/<name>/.

    Bob speaks the same Agent Skills standard as Claude Code (a SKILL.md
    with YAML front matter per folder, activated on demand), and its own
    constants join WORKSPACE_BOB_DIR ".bob" with "skills", under a
    SKILL_FILENAME of "SKILL.md". The global equivalent is
    ~/.bob/skills/."""
    project_root = Path(project_root)
    dest_root = project_root / ".bob" / "skills"
    _ensure_dir(dest_root)

    installed: list[str] = []
    for name, _fm, _body, skill_dir in _iter_skills():
        _remove_stash_copy(dest_root, name)
        target_dir = dest_root / name
        _ensure_dir(target_dir)
        for f in skill_dir.rglob("*"):
            if not f.is_file():
                continue
            rel = f.relative_to(skill_dir)
            dest = target_dir / rel
            _ensure_dir(dest.parent)
            with naming_path(dest):
                shutil.copy2(f, dest)
        installed.append(name)
    return installed


# ---------------------------------------------------------------------------
# Formatters
# ---------------------------------------------------------------------------


def _format_mdc(fm: dict, body: str) -> str:
    """Format a skill as a Cursor MDC rule."""
    description = fm.get("description", "").strip()
    name = fm.get("name", "skill")
    lines = [
        "---",
        f"description: {description}",
        "alwaysApply: false",
        f"# cgh-skill: {name}",
        "---",
        "",
        body.rstrip(),
        "",
    ]
    return "\n".join(lines)


def _format_agents_md_section() -> tuple[str, list[str]]:
    """Build the markdown block for AGENTS.md / GEMINI.md."""
    parts = [
        _BLOCK_START,
        "",
        "## cgh skills",
        "",
        "These guidelines come from cgh (auto-maintained, edit via `cgh setup`).",
        "",
    ]
    names: list[str] = []
    for name, fm, body, _skill_dir in _iter_skills():
        description = fm.get("description", "")
        parts.append(f"### {name}")
        parts.append("")
        if description:
            parts.append(f"_{description}_")
            parts.append("")
        parts.append(body.rstrip())
        parts.append("")
        names.append(name)
    parts.append(_BLOCK_END)
    return "\n".join(parts) + "\n", names


def _install_agents_md(target: Path) -> list[str]:
    """Write or update the cgh-skills block in AGENTS.md / GEMINI.md."""
    block, names = _format_agents_md_section()
    if not names:
        return []

    if target.exists():
        # errors="replace": a user AGENTS.md / GEMINI.md may not be UTF-8; we
        # only splice our block in, so a stray byte must not crash init.
        existing = target.read_text(encoding="utf-8", errors="replace")
        pattern = re.compile(
            re.escape(_BLOCK_START) + r".*?" + re.escape(_BLOCK_END) + r"\n?",
            re.DOTALL,
        )
        if pattern.search(existing):
            new = pattern.sub(block, existing)
        else:
            sep = (
                ""
                if existing.endswith("\n\n")
                else ("\n" if existing.endswith("\n") else "\n\n")
            )
            new = existing + sep + block
        with naming_path(target):
            target.write_text(new, encoding="utf-8")
    else:
        header = (
            "# AI agent instructions for this repository\n\n"
            "This file is read by Codex CLI / Gemini CLI at the start of every session.\n\n"
        )
        with naming_path(target):
            target.write_text(header + block, encoding="utf-8")

    return names


# ---------------------------------------------------------------------------
# Convenience: install for a chosen set of tools
# ---------------------------------------------------------------------------


# .claude/rules/ auto-discovery shipped in Claude Code 2.1.x; the
# earliest rules-dir capability the docs pin to a number is 2.1.198.
# Below that (or when the version cannot be determined) the legacy
# CLAUDE.md marker block keeps working.
_RULES_MIN_VERSION = (2, 1, 198)


def _claude_supports_rules() -> bool:
    """Probe `claude --version`; anything unparseable or absent means
    "assume not", which keeps the legacy mechanism."""
    import re as _re
    import subprocess

    from cgh.core.utils import quiet_subprocess_kwargs

    try:
        out = subprocess.run(
            ["claude", "--version"],
            capture_output=True,
            text=True,
            timeout=10,
            **quiet_subprocess_kwargs(),
        ).stdout
        m = _re.search(r"(\d+)\.(\d+)\.(\d+)", out or "")
        if not m:
            return False
        return tuple(int(g) for g in m.groups()) >= _RULES_MIN_VERSION
    except Exception:
        return False


def _remove_legacy_usage_block(project_root: Path) -> None:
    """Drop the marker block from CLAUDE.md when migrating to the rules
    dir, so the guidance is not paid twice per session."""
    import re as _re

    for candidate in (
        project_root / "CLAUDE.md",
        project_root / ".claude" / "CLAUDE.md",
    ):
        if not candidate.exists():
            continue
        try:
            text = candidate.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        pattern = _re.compile(
            _re.escape(_USAGE_BLOCK_START)
            + r".*?"
            + _re.escape(_USAGE_BLOCK_END)
            + r"\n?",
            _re.DOTALL,
        )
        if pattern.search(text):
            with naming_path(candidate):
                candidate.write_text(
                    pattern.sub("", text).rstrip() + "\n", encoding="utf-8"
                )


# The Claude Code rule, short on purpose: Claude Code loads a rules file into
# every session, while a skill's body loads only when its situation arises.
# Measured on real sessions, the full guidance cost about 7 KB per session
# start and was followed by a cgh call one time in five. Here only the tool
# picker and the rules an agent must not miss; the rest lives in the bundled
# skills named below. Agents without skills keep the full _USAGE_BODY.
_USAGE_BODY_CLAUDE = (
    """## cgh: use its MCP tools before Read and Grep

This repo is indexed by cgh: code graph, docs, memory, plans and knowledge,
over MCP. Tool calls run server-side; only their capped answer costs tokens.

```
"""
    + SEARCH_GUIDE
    + """```

- Locate with cgh first. `git grep`, `rg`, `find` and `sed -n` on a source
  file are Grep and Read by another route. Then Read only the lines cgh gave.
- Tooling fails (a wedged process, a held lock, a stale token): first
  `knowledge_search("papercut <symptom>")`; once fixed, record it with
  `knowledge_record(kind="gotcha", tags="papercut, <tool>")`.
- After a compaction or at session start: `resume()` reloads the last
  session's decisions and knowledge.

Details, loaded when the situation arises: the `cgh-use-cgh`
(navigation, federation), `cgh-use-memory` (preferences, plans, knowledge),
`cgh-papercuts`, `cgh-artifacts` (opaque files, `tags="artifact"`),
`cgh-checkpoint` (before /clear or a long sub-task) and
`cgh-scan-after-pull` skills.
"""
)

# What `.claude/rules/cgh-usage.md` holds once written by this version.
CLAUDE_RULE_TEXT = "# When to use the cgh MCP tools\n\n" + _USAGE_BODY_CLAUDE


def _usage_block(tool: str) -> str:
    """The marker block for a root rules file. Claude Code gets the short
    body even here, on a version without the rules directory: its skills are
    installed either way, and the root CLAUDE.md is loaded into every session
    just like a rules file. Codex and Gemini have no skills and keep the full
    text."""
    body = _USAGE_BODY_CLAUDE if tool == "claude" else _USAGE_BODY
    return (
        _USAGE_BLOCK_START + "\n\n" + body.rstrip() + "\n\n" + _USAGE_BLOCK_END + "\n"
    )


def claude_usage_status(project_root: Path) -> dict[str, object]:
    """Where the Claude Code usage guidance sits and whether it is current.

    status is "ok" (one current copy), "missing", or "stale": the rules file
    or the CLAUDE.md block differs from what this version writes (an older,
    longer text), or both are present and the guidance is paid twice per
    session. bytes is what the session start pays for it today."""
    rules_file = project_root / ".claude" / "rules" / "cgh-usage.md"
    block_re = re.compile(
        re.escape(_USAGE_BLOCK_START) + r".*?" + re.escape(_USAGE_BLOCK_END) + r"\n?",
        re.DOTALL,
    )
    block = None
    claude_md = project_root / "CLAUDE.md"
    if claude_md.is_file():
        try:
            # errors="replace": a user CLAUDE.md may not be UTF-8; we only
            # look for our marker block, so never crash on it.
            m = block_re.search(claude_md.read_text(encoding="utf-8", errors="replace"))
            block = m.group(0) if m else None
        except OSError:
            block = None
    rule = None
    if rules_file.is_file():
        try:
            rule = rules_file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            rule = None
    paid = len((rule or "").encode()) + len((block or "").encode())
    if rule is None and block is None:
        return {"status": "missing", "path": ".claude/rules/cgh-usage.md", "bytes": 0}
    if rule is not None:
        current = rule == CLAUDE_RULE_TEXT and block is None
        path = ".claude/rules/cgh-usage.md" + (" + CLAUDE.md" if block else "")
    else:
        current = block == _usage_block("claude")
        path = "CLAUDE.md"
    return {"status": "ok" if current else "stale", "path": path, "bytes": paid}


def install_usage_guidelines(project_root: str | Path, tool: str) -> str | None:
    """
    Inject a "when to use cgh" block into the agent's root rules file.
    The block is marked with delimiters so repeated installs update in place.

    Targets:
      claude  → ./.claude/rules/cgh-usage.md when the installed Claude
                Code supports the rules directory (probed via
                `claude --version`), else the legacy CLAUDE.md block
      codex   → ./AGENTS.md
      gemini  → ./GEMINI.md
      cursor  → ./.cursor/rules/cgh-usage.mdc
      bob     → ./.bob/rules/cgh-usage.md

    Returns the path written (as str) or None if skipped.
    """
    project_root = Path(project_root)
    if tool == "cursor":
        target = project_root / ".cursor" / "rules" / "cgh-usage.mdc"
        _ensure_dir(target.parent)
        mdc = (
            "---\n"
            "description: When and how to use the cgh MCP tools for this repo.\n"
            "alwaysApply: true\n"
            "---\n\n" + _USAGE_BODY
        )
        with naming_path(target):
            target.write_text(mdc, encoding="utf-8")
        return str(target)

    if tool == "bob":
        # Workspace rules live under .bob/rules/; the mode-specific
        # siblings (.bob/rules-agent, -ask, -plan) hold AGENTS.md.
        target = project_root / ".bob" / "rules" / "cgh-usage.md"
        _ensure_dir(target.parent)
        with naming_path(target):
            target.write_text(
                "# When to use the cgh MCP tools\n\n" + _USAGE_BODY,
                encoding="utf-8",
            )
        return str(target)

    if tool == "claude" and _claude_supports_rules():
        # Native rules dir: a file cgh owns outright, auto-discovered by
        # Claude Code, versioned with the repo, overwritten on update.
        target = project_root / ".claude" / "rules" / "cgh-usage.md"
        _ensure_dir(target.parent)
        with naming_path(target):
            target.write_text(CLAUDE_RULE_TEXT, encoding="utf-8")
        _remove_legacy_usage_block(project_root)
        return str(target)

    # Pick the root file per tool
    if tool == "claude":
        target = project_root / "CLAUDE.md"
    elif tool == "codex":
        target = project_root / "AGENTS.md"
    elif tool == "gemini":
        target = project_root / "GEMINI.md"
    else:
        return None

    block = _usage_block(tool)

    if target.exists():
        existing = target.read_text(encoding="utf-8", errors="replace")
        pattern = re.compile(
            re.escape(_USAGE_BLOCK_START)
            + r".*?"
            + re.escape(_USAGE_BLOCK_END)
            + r"\n?",
            re.DOTALL,
        )
        if pattern.search(existing):
            new = pattern.sub(block, existing)
        else:
            sep = "\n" if existing.endswith("\n") else "\n\n"
            new = existing + sep + "\n" + block
        with naming_path(target):
            target.write_text(new, encoding="utf-8")
    else:
        header = "# Agent instructions for this repository\n\n"
        with naming_path(target):
            target.write_text(header + block, encoding="utf-8")

    return str(target)


def install_for_tools(project_root: Path, tools: list[str]) -> dict[str, list[str]]:
    """
    Install skills for each tool in `tools` (subset of: claude, cursor, codex, gemini).
    Returns {tool: [skill_names_installed]}.
    """
    result: dict[str, list[str]] = {}
    if "claude" in tools:
        result["claude"] = install_claude(project_root)
    if "cursor" in tools:
        result["cursor"] = install_cursor(project_root)
    if "codex" in tools:
        result["codex"] = install_codex(project_root)
    if "gemini" in tools:
        result["gemini"] = install_gemini(project_root)
    if "bob" in tools:
        result["bob"] = install_bob(project_root)
    return result
