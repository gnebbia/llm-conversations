from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path


class CommandError(RuntimeError):
    pass


def llm_executable() -> str:
    configured = os.environ.get("LLM_CONVERSATIONS_LLM_BINARY")
    if configured:
        return configured

    found = shutil.which("llm")
    if found:
        return found

    raise CommandError("Could not find the 'llm' executable in PATH.")


def require_executable(name: str) -> str:
    found = shutil.which(name)
    if not found:
        raise CommandError(
            f"Required executable '{name}' was not found in PATH."
        )
    return found


def run_llm(args: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
    command = [llm_executable(), *args]
    environment = os.environ.copy()
    # We are already running inside LLM. Child `llm logs` commands do not need
    # plugin discovery; disabling it avoids re-loading this plugin for every
    # preview and log lookup.
    environment["LLM_LOAD_PLUGINS"] = ""
    result = subprocess.run(
        command,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
        env=environment,
    )
    if check and result.returncode:
        detail = result.stderr.strip() or result.stdout.strip()
        raise CommandError(
            f"LLM command failed ({result.returncode}): {detail}"
        )
    return result


def load_log_json() -> list[dict[str, object]]:
    result = run_llm(["logs", "-n", "0", "--json"])
    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise CommandError("LLM returned invalid JSON from 'llm logs'.") from exc

    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if isinstance(data, dict):
        for key in ("logs", "results"):
            value = data.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
    raise CommandError("Unexpected JSON shape returned by 'llm logs --json'.")


def conversation_markdown(cid: str) -> str:
    result = run_llm(["logs", "--cid", cid])
    return result.stdout


def database_path() -> Path:
    result = run_llm(["logs", "path"])
    path = result.stdout.strip().splitlines()[-1].strip()
    if not path:
        raise CommandError("LLM did not return a logs database path.")
    return Path(path).expanduser()


def glow(markdown: str, *, pager: bool = False, style: str = "dark") -> None:
    glow_executable = require_executable("glow")
    args = [glow_executable, "-s", style]
    if pager:
        args.append("-p")
    args.append("-")
    result = subprocess.run(
        args,
        input=markdown,
        text=True,
        check=False,
    )
    if result.returncode not in (0, 1):
        raise CommandError(f"Glow exited with status {result.returncode}.")


def code_blocks(markdown: str) -> list[tuple[str, str]]:
    from .core import extract_code_blocks

    return extract_code_blocks(markdown)


def preview_conversation(cid: str, style: str) -> int:
    """Render a conversation preview as a standalone terminal process."""
    try:
        markdown = conversation_markdown(cid)
        width = os.environ.get("FZF_PREVIEW_COLUMNS", "80")
        glow_executable = require_executable("glow")
        args = [glow_executable, "-s", style, "-w", width, "-"]
        result = subprocess.run(
            args,
            input=markdown,
            text=True,
            check=False,
        )
        return result.returncode
    except CommandError as exc:
        print(f"Preview error: {exc}", file=sys.stderr)
        return 1
