"""Markdown rendering for the curses conversation preview.

Glow is the preferred renderer because it already provides the same Markdown
appearance used by the standalone conversation viewer. Its ANSI output is
translated into curses attributes so color and emphasis survive inside panes.
A small standard-library fallback keeps the browser useful when Glow is absent.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import textwrap
from dataclasses import dataclass
from typing import TypeAlias


@dataclass(frozen=True)
class TextStyle:
    foreground: int | None = None  # ANSI color index, 0..15
    background: int | None = None  # ANSI color index, 0..15
    bold: bool = False
    dim: bool = False
    italic: bool = False
    underline: bool = False
    reverse: bool = False


@dataclass(frozen=True)
class StyledSegment:
    text: str
    style: TextStyle = TextStyle()


StyledLine: TypeAlias = list[StyledSegment]

_SGR_RE = re.compile(r"\x1b\[([0-9:;]*)m")
_TERMINAL_ESCAPE_RE = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))"
)
_INLINE_RE = re.compile(
    r"(\*\*.+?\*\*|__.+?__|~~.+?~~|`[^`]+`|\*[^*]+\*|_[^_]+_|\[[^]]+\]\([^)]+\))"
)
_ANSI16_RGB = (
    (0, 0, 0),
    (205, 49, 49),
    (13, 188, 121),
    (229, 229, 16),
    (36, 114, 200),
    (188, 63, 188),
    (17, 168, 205),
    (229, 229, 229),
    (102, 102, 102),
    (241, 76, 76),
    (35, 209, 139),
    (245, 245, 67),
    (59, 142, 234),
    (214, 112, 214),
    (41, 184, 219),
    (255, 255, 255),
)


def _nearest_ansi16(red: int, green: int, blue: int) -> int:
    """Map a 24-bit or 256-color ANSI value to a portable 16-color index."""
    return min(
        range(16),
        key=lambda index: (
            (_ANSI16_RGB[index][0] - red) ** 2
            + (_ANSI16_RGB[index][1] - green) ** 2
            + (_ANSI16_RGB[index][2] - blue) ** 2
        ),
    )


def _ansi_index_to_rgb(index: int) -> tuple[int, int, int]:
    if index < 16:
        return _ANSI16_RGB[max(0, index)]
    if index < 232:
        value = index - 16
        levels = (0, 95, 135, 175, 215, 255)
        return (
            levels[value // 36],
            levels[(value % 36) // 6],
            levels[value % 6],
        )
    gray = 8 + (index - 232) * 10
    return gray, gray, gray


def _color_from_sgr(value: int, mode: int, values: list[int]) -> tuple[int | None, int]:
    """Decode an ANSI 38/48 extended color sequence."""
    if mode == 5 and values:
        red, green, blue = _ansi_index_to_rgb(max(0, min(255, values[0])))
        return _nearest_ansi16(red, green, blue), 2
    if mode == 2 and len(values) >= 3:
        red, green, blue = (max(0, min(255, channel)) for channel in values[:3])
        return _nearest_ansi16(red, green, blue), 4
    return None, 2


def _apply_sgr(style: TextStyle, parameters: str) -> TextStyle:
    # Colon-delimited SGR colors are normalized to the semicolon form.
    raw_values = parameters.replace(":", ";").split(";") if parameters else ["0"]
    values: list[int] = []
    for value in raw_values:
        try:
            values.append(int(value or "0"))
        except ValueError:
            values.append(0)

    state = {
        "foreground": style.foreground,
        "background": style.background,
        "bold": style.bold,
        "dim": style.dim,
        "italic": style.italic,
        "underline": style.underline,
        "reverse": style.reverse,
    }
    index = 0
    while index < len(values):
        code = values[index]
        if code == 0:
            state = {
                "foreground": None,
                "background": None,
                "bold": False,
                "dim": False,
                "italic": False,
                "underline": False,
                "reverse": False,
            }
        elif code == 1:
            state["bold"] = True
        elif code == 2:
            state["dim"] = True
        elif code == 3:
            state["italic"] = True
        elif code == 4:
            state["underline"] = True
        elif code == 7:
            state["reverse"] = True
        elif code == 22:
            state["bold"] = state["dim"] = False
        elif code == 23:
            state["italic"] = False
        elif code == 24:
            state["underline"] = False
        elif code == 27:
            state["reverse"] = False
        elif code == 39:
            state["foreground"] = None
        elif code == 49:
            state["background"] = None
        elif 30 <= code <= 37:
            state["foreground"] = code - 30
        elif 40 <= code <= 47:
            state["background"] = code - 40
        elif 90 <= code <= 97:
            state["foreground"] = code - 90 + 8
        elif 100 <= code <= 107:
            state["background"] = code - 100 + 8
        elif code in (38, 48) and index + 1 < len(values):
            mode = values[index + 1]
            color, consumed = _color_from_sgr(
                code,
                mode,
                values[index + 2 : index + (6 if mode == 2 else 4)],
            )
            if color is not None:
                state["foreground" if code == 38 else "background"] = color
            index += consumed
        index += 1
    return TextStyle(**state)


def parse_ansi(text: str) -> list[StyledLine]:
    """Parse ANSI SGR styling into text segments that curses can draw."""
    lines: list[StyledLine] = []
    current_line: StyledLine = []
    current_style = TextStyle()
    buffer: list[str] = []

    def flush() -> None:
        if buffer:
            value = "".join(buffer)
            if current_line and current_line[-1].style == current_style:
                previous = current_line[-1]
                current_line[-1] = StyledSegment(previous.text + value, current_style)
            else:
                current_line.append(StyledSegment(value, current_style))
            buffer.clear()

    position = 0
    while position < len(text):
        char = text[position]
        if char == "\x1b":
            match = _SGR_RE.match(text, position)
            if match:
                flush()
                current_style = _apply_sgr(current_style, match.group(1))
                position = match.end()
                continue
            # Drop non-SGR terminal controls (OSC, cursor movement, etc.).
            if text.startswith("\x1b]", position):
                bell = text.find("\x07", position + 2)
                terminator = text.find("\x1b\\", position + 2)
                ends = [end for end in (bell, terminator) if end >= 0]
                position = min(ends) + (1 if min(ends) == bell else 2) if ends else len(text)
            else:
                position += 1
            continue
        if char == "\n":
            flush()
            lines.append(current_line)
            current_line = []
        elif char == "\r":
            pass
        elif char == "\t":
            buffer.append("    ")
        elif char >= " " and char != "\x7f":
            buffer.append(char)
        position += 1

    flush()
    if current_line or not lines or (text and not text.endswith("\n")):
        lines.append(current_line)
    return lines or [[]]


def _inline_segments(text: str) -> StyledLine:
    """Apply useful inline Markdown emphasis in the dependency-free fallback."""
    segments: StyledLine = []
    cursor = 0
    for match in _INLINE_RE.finditer(text):
        if match.start() > cursor:
            segments.append(StyledSegment(text[cursor : match.start()]))
        token = match.group(0)
        if token.startswith(("**", "__")):
            segments.append(StyledSegment(token[2:-2], TextStyle(bold=True, foreground=14)))
        elif token.startswith("~~"):
            segments.append(StyledSegment(token[2:-2], TextStyle(dim=True)))
        elif token.startswith("`"):
            segments.append(StyledSegment(token[1:-1], TextStyle(foreground=10, background=0)))
        elif token.startswith(("*", "_")):
            segments.append(StyledSegment(token[1:-1], TextStyle(italic=True)))
        else:
            label, url = re.match(r"\[([^]]+)\]\(([^)]+)\)", token).groups()  # type: ignore[union-attr]
            segments.append(StyledSegment(label, TextStyle(foreground=12, underline=True)))
            segments.append(StyledSegment(f" ({url})", TextStyle(dim=True)))
        cursor = match.end()
    if cursor < len(text):
        segments.append(StyledSegment(text[cursor:]))
    return segments or [StyledSegment("")]


def _wrap_markdown_text(text: str, width: int) -> list[str]:
    return textwrap.wrap(
        text,
        width=max(8, width),
        replace_whitespace=True,
        drop_whitespace=True,
        break_long_words=True,
        break_on_hyphens=False,
    ) or [""]


def _fallback_markdown(markdown: str, width: int) -> list[StyledLine]:
    """Render common Markdown constructs when Glow is not installed."""
    result: list[StyledLine] = []
    source_lines = markdown.expandtabs(4).splitlines()
    index = 0
    in_code = False
    code_language = ""

    while index < len(source_lines):
        raw = source_lines[index].rstrip()
        stripped = raw.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            if not in_code:
                code_language = stripped[3:].strip()
                if code_language:
                    result.append(
                        [StyledSegment(f"  {code_language}", TextStyle(bold=True, foreground=13))]
                    )
                in_code = True
            else:
                in_code = False
                code_language = ""
            index += 1
            continue

        if in_code:
            for line in _wrap_markdown_text(raw, max(8, width - 2)):
                result.append([StyledSegment(f"  {line}", TextStyle(foreground=10))])
            index += 1
            continue

        if not stripped:
            result.append([])
            index += 1
            continue

        heading = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if heading:
            level, title = len(heading.group(1)), heading.group(2).strip()
            result.append(
                [StyledSegment(title, TextStyle(bold=True, foreground=14 if level <= 2 else 12))]
            )
            if level == 1 and width > 12:
                result.append([StyledSegment("─" * min(width, max(8, len(title))), TextStyle(foreground=6, dim=True))])
            index += 1
            continue

        if re.fullmatch(r"(?:[-*_]\s*){3,}", stripped):
            result.append([StyledSegment("─" * max(1, width - 1), TextStyle(foreground=8))])
            index += 1
            continue

        quote = re.match(r"^>\s?(.*)$", stripped)
        if quote:
            for wrapped in _wrap_markdown_text(quote.group(1), max(8, width - 3)):
                result.append(
                    [
                        StyledSegment("│ ", TextStyle(foreground=6, bold=True)),
                        *_inline_segments(wrapped),
                    ]
                )
            index += 1
            continue

        bullet = re.match(r"^(?:[-+*]|\d+[.)])\s+(.*)$", stripped)
        if bullet:
            prefix_match = re.match(r"^((?:[-+*]|\d+[.)]))\s+", stripped)
            prefix = f"{prefix_match.group(1)} "
            for part_index, wrapped in enumerate(
                _wrap_markdown_text(bullet.group(1), max(8, width - len(prefix)))
            ):
                result.append(
                    [
                        StyledSegment(prefix if part_index == 0 else " " * len(prefix), TextStyle(foreground=11, bold=True)),
                        *_inline_segments(wrapped),
                    ]
                )
            index += 1
            continue

        if stripped.startswith("|") and "|" in stripped[1:]:
            cells = [cell.strip() for cell in stripped.strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", cell) for cell in cells if cell):
                index += 1
                continue
            formatted = "  │  ".join(cells)
            for wrapped in _wrap_markdown_text(formatted, width):
                result.append([StyledSegment(wrapped, TextStyle(foreground=14))])
            index += 1
            continue

        # Join soft-wrapped source lines into one Markdown paragraph.
        paragraph = [stripped]
        index += 1
        while index < len(source_lines):
            candidate = source_lines[index].strip()
            if (
                not candidate
                or candidate.startswith(("#", ">", "```", "~~~", "|"))
                or re.match(r"^(?:[-+*]|\d+[.)])\s+", candidate)
            ):
                break
            paragraph.append(candidate)
            index += 1
        for wrapped in _wrap_markdown_text(" ".join(paragraph), width):
            result.append(_inline_segments(wrapped))

    return result or [[StyledSegment("(Empty conversation)", TextStyle(dim=True))]]


def _clean_markdown(markdown: str) -> str:
    """Remove terminal control characters from conversation content."""
    markdown = _TERMINAL_ESCAPE_RE.sub("", markdown)
    return "".join(
        char for char in markdown
        if char in "\n\r\t" or (char.isprintable() and char != "\x7f")
    )


def render_markdown(markdown: str, width: int, style: str = "dark") -> list[StyledLine]:
    """Render Markdown to styled terminal lines, preferring Glow when present."""
    markdown = _clean_markdown(markdown)
    glow = shutil.which("glow")
    if glow:
        environment = os.environ.copy()
        # Glow/Glamour can suppress ANSI when stdout is a pipe. The pane needs
        # those sequences so we can map them to curses colors ourselves.
        environment.pop("NO_COLOR", None)
        environment["CLICOLOR_FORCE"] = "1"
        environment["FORCE_COLOR"] = "1"
        environment.setdefault("TERM", "xterm-256color")
        try:
            rendered = subprocess.run(
                [glow, "-s", style, "-w", str(max(8, width)), "-"],
                input=markdown,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
                env=environment,
                timeout=15,
            )
            if rendered.returncode in (0, 1) and rendered.stdout.strip():
                # Older Glow builds can still select a plain style when embedded
                # in a pipe. Fall back to semantic formatting rather than silently
                # showing unstyled Markdown in the preview pane.
                if _SGR_RE.search(rendered.stdout):
                    parsed = parse_ansi(rendered.stdout)
                    if any(segment.text for line in parsed for segment in line):
                        return parsed
        except (OSError, subprocess.SubprocessError):
            # The fallback should still make the preview readable if Glow
            # cannot be started or returns unexpectedly.
            pass
    return _fallback_markdown(markdown, width)
