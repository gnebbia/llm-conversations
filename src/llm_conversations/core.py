from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class ConversationSummary:
    id: str
    name: str
    preview: str
    model: str
    messages: int
    timestamp: str
    date: str
    last_response: str


def first_nonempty(*values: Any) -> str:
    for value in values:
        if value is not None and str(value):
            return str(value)
    return ""


def parse_logs(data: Any) -> list[dict[str, Any]]:
    """Normalize JSON returned by `llm logs --json`."""
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if isinstance(data, dict):
        for key in ("logs", "results"):
            value = data.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
    return []


def conversation_summaries(data: Any) -> list[ConversationSummary]:
    """Group log rows by conversation and create a compact index."""
    logs = parse_logs(data)
    groups: dict[str, list[dict[str, Any]]] = {}

    for entry in logs:
        cid = first_nonempty(
            entry.get("conversation_id"),
            entry.get("conversation"),
            entry.get("cid"),
        )
        if cid:
            groups.setdefault(cid, []).append(entry)

    summaries: list[ConversationSummary] = []

    for cid, entries in groups.items():
        entries.sort(
            key=lambda item: first_nonempty(
                item.get("datetime_utc"),
                item.get("timestamp"),
            )
        )

        first = entries[0]
        last = entries[-1]

        prompt = " ".join(
            first_nonempty(
                first.get("prompt"),
                first.get("input"),
                first.get("user"),
            ).split()
        )

        name = first_nonempty(
            last.get("conversation_name"),
            first.get("conversation_name"),
            prompt,
            "(unnamed conversation)",
        )

        preview = " ".join(name.split())
        if len(preview) > 110:
            preview = preview[:107] + "..."

        timestamp = first_nonempty(
            last.get("datetime_utc"),
            last.get("timestamp"),
        )

        summaries.append(
            ConversationSummary(
                id=cid,
                name=name,
                preview=preview,
                model=first_nonempty(
                    last.get("model"),
                    first.get("model"),
                    "unknown",
                ),
                messages=len(entries),
                timestamp=timestamp,
                date=format_timestamp(timestamp),
                last_response=first_nonempty(
                    last.get("response"),
                    last.get("output"),
                ),
            )
        )

    summaries.sort(key=lambda item: item.timestamp, reverse=True)
    return summaries


def format_timestamp(value: str) -> str:
    if not value:
        return ""
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return value
    return dt.strftime("%Y-%m-%d %H:%M")


def extract_code_blocks(markdown: str) -> list[tuple[str, str]]:
    """Extract fenced Markdown code blocks with optional language tags."""
    pattern = re.compile(r"```([^\n`]*)\n(.*?)```", re.DOTALL)
    return [
        (language.strip(), code)
        for language, code in pattern.findall(markdown)
    ]


def slugify(value: str, max_length: int = 72) -> str:
    """Turn arbitrary text into a filesystem-friendly filename component."""
    normalized = unicodedata.normalize("NFKD", value)
    ascii_value = normalized.encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^A-Za-z0-9]+", "-", ascii_value).strip("-").lower()
    slug = slug[:max_length].rstrip("-")
    return slug or "conversation"


def safe_extension(language: str) -> str:
    extensions = {
        "py": "py",
        "python": "py",
        "bash": "sh",
        "sh": "sh",
        "shell": "sh",
        "zsh": "sh",
        "fish": "fish",
        "js": "js",
        "javascript": "js",
        "ts": "ts",
        "typescript": "ts",
        "json": "json",
        "yaml": "yaml",
        "yml": "yml",
        "html": "html",
        "css": "css",
        "sql": "sql",
        "go": "go",
        "rust": "rs",
        "rs": "rs",
        "java": "java",
        "c": "c",
        "cpp": "cpp",
        "c++": "cpp",
        "md": "md",
        "markdown": "md",
        "xml": "xml",
    }
    return extensions.get(language.lower().strip(), "txt")


def filename_for_conversation(summary: ConversationSummary) -> str:
    if summary.timestamp:
        stamp = (
            summary.timestamp[:16]
            .replace("-", "")
            .replace(":", "")
            .replace("T", "_")
            .replace(" ", "_")
        )
    else:
        stamp = "unknown-date"

    return f"{stamp}_{slugify(summary.name)}_{summary.id[:10]}.md"
