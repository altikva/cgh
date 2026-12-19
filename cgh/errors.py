# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-08-01
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: The public exception hierarchy. Entrypoints (CLI, MCP,
#              SDK consumers) catch CghError to shape exit codes
#              and responses; everything else is a bug and rises. New
#              raise sites in cgh use these subclasses, never a
#              bare RuntimeError; existing sites migrate as they are
#              touched.

from __future__ import annotations


class CghError(Exception):
    """Expected error originating from cgh."""


class ConfigurationError(CghError):
    """Configuration is missing, unreadable, or invalid."""


class BackendError(CghError):
    """The graph backend failed or is unavailable."""


class IndexingError(CghError):
    """Indexing a file or repository failed in an expected way."""


class SharedStoreUnavailable(CghError):
    """A shared knowledge store under ``~/.cgh/shared/`` cannot be opened for
    writing: its directory is denied (a mode, a sandbox) or not creatable. The
    message is one line naming the store and its directory, so an entrypoint
    prints it as is instead of a traceback."""

    def __init__(self, name: str, directory: object, reason: str) -> None:
        self.name = name
        self.directory = directory
        self.reason = reason
        super().__init__(
            f"shared store {name!r}: directory {directory} is not accessible ({reason})"
        )


class CapabilityMissing(CghError, RuntimeError):
    """A requested capability has no installed provider. The message
    names the package that supplies it. Inherits RuntimeError for
    backward compatibility with early SDK consumers."""

    def __init__(self, capability: str, package: str) -> None:
        self.capability = capability
        self.package = package
        super().__init__(
            f"no installed provider for {capability!r}: pip install {package}"
        )
