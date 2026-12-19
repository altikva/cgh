# Install

**Python 3.11, 3.12, 3.13, or 3.14.** The default install pulls the DuckDB
graph backend, which ships wheels on every supported Python. No Python at
all? Run the standalone binary through `npx @altikva/cgh`, or download it from
the [latest release](https://github.com/altikva/cgh/releases/latest).

### One-line install

The install scripts detect your environment (macOS, Linux, WSL, Git Bash, or
native Windows), install cgh, and offer to add the `cgh` command to your PATH.

macOS, Linux, WSL, Git Bash ([install.sh](./install.sh)):

```bash
curl -fsSL https://raw.githubusercontent.com/altikva/cgh/main/install.sh | bash

# Core + the default first-party plugins in one shot:
curl -fsSL https://raw.githubusercontent.com/altikva/cgh/main/install.sh | CGH_PLUGINS=1 bash
```

Windows PowerShell ([install.ps1](./install.ps1)):

```powershell
irm https://raw.githubusercontent.com/altikva/cgh/main/install.ps1 | iex

# Core + the default first-party plugins in one shot:
$env:CGH_PLUGINS = 1; irm https://raw.githubusercontent.com/altikva/cgh/main/install.ps1 | iex
```

`install.sh` tries uv, then pipx, then pip; if no Python is usable it
falls through to the npm wrapper (`@altikva/cgh`), and finally downloads
the prebuilt binary for your platform from the latest release and verifies
its SHA-256. `install.ps1` tries uv, then pipx, then pip. Each moves on to
the next when one fails instead of giving up. Behind a corporate network
(the Python installers honor these):

| Variable | For |
|---|---|
| `CGH_INDEX_URL` | an internal PyPI mirror (Nexus, Artifactory) instead of pypi.org |
| `CGH_TRUSTED_HOST` | that mirror serving a self-signed certificate |
| `CGH_TIMEOUT`, `CGH_RETRIES` | a slow or flaky link (defaults: 120 s, 5 tries) |

```bash
curl -fsSL .../install.sh | CGH_INDEX_URL=https://nexus.corp/repository/pypi/simple bash
```

```powershell
$env:CGH_INDEX_URL = "https://nexus.corp/repository/pypi/simple"; irm .../install.ps1 | iex
```

The variables reach uv, pipx and pip alike; an index you already
export as `PIP_INDEX_URL` is honored and never overwritten.

### With pip, pipx, or uv

```bash
# From PyPI (most users)
pip install cgh

# Isolated install that also handles PATH for you
pipx install cgh        # or: uv tool install cgh

# From source (for development)
git clone https://github.com/altikva/cgh.git
cd cgh
uv pip install -e .     # or: pip install -e .
```

Optional extras (none are required; the core install is lean and works on Python 3.11 through 3.14):

```bash
pip install "cgh[plugins]" # the default first-party plugins (docs, codegen, bugreport)
pip install "cgh[langs]"   # C# and Ruby parsers (tree-sitter grammars, abi3 wheels)
pip install "cgh[lsp]"     # precise cross-file Python call resolution (jedi)

# Combine extras in one bracket, comma-separated:
pip install "cgh[langs,lsp]"

# Or everything above, in one shot:
pip install "cgh[full]"
```

cgh-pii and cgh-vision are not in any extra; install them by name (`pip install cgh-pii`). With a uv tool install, add them with `--with`, and pass `-U` when upgrading so uv re-resolves the plugins it already installed:

```bash
uv tool install --force -U "cgh[plugins]" --with cgh-pii
```

Quote the package spec (`"cgh[...]"`) so zsh and bash do not try to glob the brackets. The same form works with `pipx install`, `uv tool install`, `uv pip install`, and from a source checkout: `pip install -e ".[langs,lsp]"`.

```bash
cgh --version
cgh init           # initialize in any project
cgh serve          # start the MCP server for Claude / Cursor / Codex / Gemini / Bob
cgh stop           # stop this repo's owner + worker (alias of serve --stop)
```

### No Python: the standalone binary

cgh also ships as a self-contained executable, so a machine with no Python can
run it. The quickest path is npm, which fetches the right build for your OS,
verifies its checksum, caches it, and runs it:

```bash
npx @altikva/cgh serve          # start the MCP server for this repo
npx @altikva/cgh --version
npm install -g @altikva/cgh     # or install the `cgh` command globally
```

The binary comes in two variants. The default is **sealed**: the core graph,
the MCP tools, memory, plans and knowledge, and the document parsers (PDF,
Word, Excel, PowerPoint, CSV). It contains no code that can reach the network.

```bash
npx @altikva/cgh --egress serve   # the egress build: adds the plugins that can
                                  # reach the network (code generation, bug
                                  # reports), inert until configured or invoked
```

Neither variant carries cgh-pii or cgh-vision; install cgh with Python for
those.

Prefer a direct download? Each release ships one asset per platform (with a
`.sha256` next to it). Pick yours from the
[latest release](https://github.com/altikva/cgh/releases/latest):

| Platform | Sealed asset | Egress asset |
|---|---|---|
| macOS (Apple Silicon) | [`cgh-macos-arm64`](https://github.com/altikva/cgh/releases/latest/download/cgh-macos-arm64) | [`cgh-egress-macos-arm64`](https://github.com/altikva/cgh/releases/latest/download/cgh-egress-macos-arm64) |
| Linux x64 | [`cgh-linux-x64`](https://github.com/altikva/cgh/releases/latest/download/cgh-linux-x64) | [`cgh-egress-linux-x64`](https://github.com/altikva/cgh/releases/latest/download/cgh-egress-linux-x64) |
| Linux arm64 | [`cgh-linux-arm64`](https://github.com/altikva/cgh/releases/latest/download/cgh-linux-arm64) | [`cgh-egress-linux-arm64`](https://github.com/altikva/cgh/releases/latest/download/cgh-egress-linux-arm64) |
| Windows x64 | [`cgh-windows-x64.exe`](https://github.com/altikva/cgh/releases/latest/download/cgh-windows-x64.exe) | [`cgh-egress-windows-x64.exe`](https://github.com/altikva/cgh/releases/latest/download/cgh-egress-windows-x64.exe) |

macOS and Linux (download, mark executable, run):

```bash
# swap the filename for your platform from the table above
curl -fsSL -o cgh https://github.com/altikva/cgh/releases/latest/download/cgh-linux-x64
chmod +x cgh && ./cgh --version
```

Windows (PowerShell, no chmod needed):

```powershell
curl.exe -fsSL -o cgh.exe https://github.com/altikva/cgh/releases/latest/download/cgh-windows-x64.exe
.\cgh.exe --version
```

The binary uses the SQLite backend; if you want DuckDB's analytical speed or
the heavier `docs` and `vision` plugins, install with Python instead
(`uvx cgh`, or `pip install "cgh[full]"`). On an Intel Mac or any platform
without a prebuilt binary, `npx @altikva/cgh` points you to `uvx cgh`.

### If `cgh` is not found after install

`pip install` drops the `cgh` executable in a Scripts directory that is not
always on PATH (common on Windows). Two fixes:

```bash
# Run it as a module, no PATH change needed
python -m cgh --version

# Or add the cgh command's directory to your PATH
python -m cgh ensurepath
```

`pipx install cgh` and `uv tool install cgh` avoid this by managing PATH
themselves. The PyPI package, the Python import name (e.g.
`from cgh.parsers import ...`) and the CLI are all `cgh`.

---

---

[Back to the README](../README.md)

### Windows: `cgh.exe` blocked by Microsoft Defender

pip and uv generate an unsigned `cgh.exe` (and `cghw.exe`) launcher. Defender's
attack surface reduction rule **Block executable files from running unless they
meet a prevalence, age, or trusted list criterion** (GUID
`01443614-cd74-433a-b99e-2ecdc07bfc25`) refuses to run it when the rule is set
to block. Every MCP server start and every hook that goes through the launcher
then fails, and the agent shows no cgh tools.

cgh itself needs no launcher. On Windows, `cgh init` and
`cgh setup` write `<absolute path to python.exe> -P -m cgh ...` into
`.mcp.json`, `.cursor/mcp.json`, `.gemini/settings.json`, `.codex/config.toml`,
`.bob/mcp.json` and the hook settings (hooks use `pythonw.exe` beside it when
there is one, so no console window opens). `python.exe` is signed, so the rule
lets it run.

If you set cgh up before that, or cgh does not start at all, run these through
the interpreter:

```powershell
python -m cgh doctor            # says whether the launcher is blocked, and by what
python -m cgh setup repair      # rewrites the entries already written in this repo
python -m cgh setup repair --dry-run   # lists them, writes nothing
```

`setup repair` only touches an MCP server entry that starts cgh through a
launcher (or a bare `python -m cgh`) and a hook command that starts with one.
Every other entry, and every other field of the entries it rewrites (`env`,
`cwd`, `timeout`), stays as written.

Not covered by `setup repair`, because they are outside the repo:

- The Claude Code plugin (`.claude-plugin/`) starts the server and its hooks
  with `cgh`, since a plugin file is the same on every OS and cannot name your
  interpreter. On a machine with the rule on, set cgh up with `cgh setup claude`
  instead of enabling the plugin.
- User-level settings (`~/.claude/settings.json`, `~/.claude.json`): replace a
  `cgh` command there with `<path to python.exe> -P -m cgh`.
- The standalone binary (`cgh-windows-x64.exe`) is itself an unsigned
  executable, so the rule applies to it too. Use the Python install, or ask
  your administrator to allow it.

An administrator can also exclude the launcher folder from the rule, or turn
the rule to audit mode; the interpreter route needs neither.
