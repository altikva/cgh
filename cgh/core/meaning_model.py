# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-31
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Which multilingual model cgh uses and where it is on this machine.
#              Apart from core/embedder.py because every knowledge_search asks,
#              and a machine without the model must not load numpy for that.

from __future__ import annotations

import os
from pathlib import Path

MULTILINGUAL_MODEL = "ibm-granite/granite-embedding-107m-multilingual"
# The one the threshold was measured on; docs/MEMORY.md downloads it.
MULTILINGUAL_REVISION = "d6cffd338414d6a1c1f5decfad5fec62eebc90d5"
_MULTILINGUAL_FILES = ("model.onnx", "tokenizer.json")
_MULTILINGUAL_FOLDER = "models--ibm-granite--granite-embedding-107m-multilingual"


def multilingual_model_dir() -> Path:
    """Where the model is looked for: FASTEMBED_CACHE_PATH, else ~/.cgh/models.
    The Hugging Face layout, so its own download command fills it."""
    from cgh.core import config

    chosen = os.getenv("FASTEMBED_CACHE_PATH")
    return Path(chosen).expanduser() if chosen else config.GLOBAL_DIR / "models"


def cached_multilingual_model() -> Path | None:
    """The folder of the multilingual model already on this machine, or None.
    Only looks at files: nothing is imported, created or downloaded."""
    try:
        for folder in sorted(multilingual_model_dir().iterdir()):
            if folder.name.lower() != _MULTILINGUAL_FOLDER:
                continue
            for snapshot in sorted((folder / "snapshots").iterdir()):
                if all((snapshot / name).is_file() for name in _MULTILINGUAL_FILES):
                    return snapshot
    except OSError:
        return None
    return None
