from __future__ import annotations

import os
from pathlib import Path


# ---------------------------------------------------------------------------
# User-facing configuration
# ---------------------------------------------------------------------------
# These defaults intentionally live in one small module instead of requiring
# a separate configuration file. Every path can also be overridden through an
# environment variable, which is convenient for a one-off invocation.

APP_NAME = "llm-conversations"

BACKUP_DIR_NAME = "backups"
EXPORT_DIR_NAME = "conversations"
CODE_DIR_NAME = "code"

DEFAULT_GLOW_STYLE = os.environ.get("LLM_CONVERSATIONS_GLOW_STYLE", "dark")
DEFAULT_PREVIEW_WINDOW = os.environ.get(
    "LLM_CONVERSATIONS_PREVIEW_WINDOW",
    "right:65%:wrap:border-left",
)
DEFAULT_FZF_HEIGHT = os.environ.get(
    "LLM_CONVERSATIONS_FZF_HEIGHT",
    "100%",
)

XDG_DATA_HOME = Path(
    os.environ.get(
        "XDG_DATA_HOME",
        str(Path.home() / ".local" / "share"),
    )
).expanduser()

DATA_DIR = Path(
    os.environ.get(
        "LLM_CONVERSATIONS_DATA_DIR",
        str(XDG_DATA_HOME / APP_NAME),
    )
).expanduser()

BACKUP_DIR = Path(
    os.environ.get(
        "LLM_CONVERSATIONS_BACKUP_DIR",
        str(DATA_DIR / BACKUP_DIR_NAME),
    )
).expanduser()

EXPORT_DIR = Path(
    os.environ.get(
        "LLM_CONVERSATIONS_EXPORT_DIR",
        str(DATA_DIR / EXPORT_DIR_NAME),
    )
).expanduser()

CODE_DIR = Path(
    os.environ.get(
        "LLM_CONVERSATIONS_CODE_DIR",
        str(DATA_DIR / CODE_DIR_NAME),
    )
).expanduser()
