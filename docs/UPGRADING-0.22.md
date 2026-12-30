# Upgrading to cgh 0.22

## Update the texts cgh installed in your repos

cgh writes guidance for your agents into a repo: a usage rule, skills, and
blocks in `AGENTS.md`, `GEMINI.md` or `CLAUDE.md`. Upgrading cgh does not change
them, so they can name tools this version removed. In each repo, run:

```sh
cgh setup refresh --dry-run   # lists what is old, writes nothing
cgh setup refresh
```

Then commit the files it lists, if your repo tracks them. A second run changes
nothing.

The command only updates texts that are already there. It creates no file, and
leaves the MCP config, the hooks and the permissions alone. `cgh setup <agent>`
still installs everything, and overwrites the skills you edited.

## What it leaves to you

Each of these is named in the output, with the reason:

| Line | What it means |
|---|---|
| `kept` | You edited the text, it is reached through a symbolic link, or the marks around the block are damaged. cgh does not touch it. To get the new text, delete yours and run `cgh setup <agent>`. That command also overwrites every other skill you edited for that agent: save those first. |
| `not shipped` | cgh no longer ships this text, or ships it under another name. Delete it if you do not need it. |
| `not installed` | A skill this version adds. `cgh setup <agent>` installs it. |
| `failed` | The file could not be read or written. The other files are still updated, and the command exits 2. |

Up to 0.19, the blocks were marked `codegraph-usage` and `codegraph-skills`. An
old block is replaced where it stands. If the file also has a `cgh-usage` or
`cgh-skills` block, the old one is kept and named: delete it by hand.

## In a git worktree

`cgh init` hides its own files from git in a linked worktree. `cgh setup refresh`
updates them there too, and they stay hidden. It never stages a file.
