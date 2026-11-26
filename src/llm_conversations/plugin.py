from __future__ import annotations

from pathlib import Path

import click
import llm

from .config import (
    BACKUP_DIR,
    CODE_DIR,
    DEFAULT_GLOW_STYLE,
    EXPORT_DIR,
)
from .core import (
    ConversationSummary,
    conversation_summaries,
    extract_code_blocks,
    filename_for_conversation,
    safe_extension,
    slugify,
)
from .db import DatabaseError, backup_database, backup_path, clear_conversations, delete_conversations
from .runtime import CommandError, conversation_markdown, database_path, glow, load_log_json
from .ui import ResizableUI


APP_VERSION = "0.1.2"


def _display_line(summary: ConversationSummary) -> str:
    return (
        f"{summary.date:<16}  "
        f"{summary.messages:>4} msgs  "
        f"{summary.model[:22]:<22}  "
        f"{summary.preview}"
    )


def _print_summary_list(summaries: list[ConversationSummary]) -> None:
    click.echo(f"{len(summaries)} conversations")
    click.echo()
    for summary in summaries:
        click.echo(_display_line(summary))


def _run_browser(
    summaries: list[ConversationSummary],
    *,
    status_message: str = "",
) -> tuple[str, list[str]] | None:
    """Run the interactive curses browser."""
    return ResizableUI(summaries, status_message=status_message).run()


def _summaries_by_id(
    summaries: list[ConversationSummary],
) -> dict[str, ConversationSummary]:
    return {summary.id: summary for summary in summaries}


def _combined_markdown(selected: list[ConversationSummary]) -> str:
    chunks: list[str] = []
    for index, summary in enumerate(selected):
        if index:
            chunks.append("\n\n---\n\n")
        chunks.append(f"# {summary.name}\n\n")
        chunks.append(conversation_markdown(summary.id))
    return "".join(chunks)


def _save_conversations(selected: list[ConversationSummary]) -> list[Path]:
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    saved: list[Path] = []

    for summary in selected:
        destination = EXPORT_DIR / filename_for_conversation(summary)
        destination.write_text(
            conversation_markdown(summary.id),
            encoding="utf-8",
        )
        saved.append(destination)

    return saved


def _print_code_blocks(selected: list[ConversationSummary]) -> None:
    found_any = False

    for summary in selected:
        blocks = extract_code_blocks(summary.last_response)
        if not blocks:
            continue

        found_any = True
        click.echo()
        click.echo(f"## {summary.name}")

        for number, (language, code) in enumerate(blocks, 1):
            language = language or "text"
            click.echo()
            click.echo(f"--- Code block {number} [{language}] ---")
            click.echo(code, nl=not code.endswith("\n"))

    if not found_any:
        click.echo("No fenced code blocks found in the selected last answers.")


def _save_code_blocks(selected: list[ConversationSummary]) -> list[Path]:
    saved: list[Path] = []

    for summary in selected:
        blocks = extract_code_blocks(summary.last_response)
        if not blocks:
            continue

        conversation_dir = CODE_DIR / f"{slugify(summary.name)}-{summary.id[:10]}"
        conversation_dir.mkdir(parents=True, exist_ok=True)

        for number, (language, code) in enumerate(blocks, 1):
            language_tag = slugify(language, max_length=24) if language else "code"
            extension = safe_extension(language)
            destination = conversation_dir / (
                f"{number:02d}-{language_tag}.{extension}"
            )
            destination.write_text(code, encoding="utf-8")
            saved.append(destination)

    return saved


def _delete_selected(
    selected: list[ConversationSummary],
    *,
    assume_yes: bool = False,
) -> bool:
    click.echo()
    click.echo("The following conversations will be deleted:")
    for summary in selected:
        click.echo(f"  - {summary.name} [{summary.id}]")

    if not assume_yes and not click.confirm("Continue?", default=False):
        click.echo("Deletion cancelled.")
        return False

    db_path = database_path()
    destination = backup_path(BACKUP_DIR)
    backup_database(db_path, destination)
    click.echo(f"Backup created: {destination}")

    try:
        delete_conversations(db_path, [summary.id for summary in selected])
    except DatabaseError:
        # The backup remains available even when the deletion is rejected.
        raise

    click.echo(f"Deleted {len(selected)} conversation(s).")
    return True


def _clear_all(*, assume_yes: bool = False) -> None:
    try:
        logs = load_log_json()
        summaries = conversation_summaries(logs)
    except CommandError as exc:
        raise click.ClickException(str(exc)) from exc

    if not summaries:
        click.echo("No conversations found.")
        return

    click.echo(f"This will delete all {len(summaries)} conversations.")
    if not assume_yes and not click.confirm(
        "Create a backup and continue?",
        default=False,
    ):
        click.echo("Clear cancelled.")
        return

    try:
        db_path = database_path()
        destination = backup_path(BACKUP_DIR)
        backup_database(db_path, destination)
        click.echo(f"Backup created: {destination}")
        clear_conversations(db_path)
    except (CommandError, DatabaseError) as exc:
        raise click.ClickException(str(exc)) from exc

    click.echo(f"Deleted {len(summaries)} conversation(s).")


def _interactive(summaries: list[ConversationSummary]) -> None:
    """Run the browser and dispatch actions selected in its in-TUI popup."""
    status_message = ""
    while True:
        selection = _run_browser(summaries, status_message=status_message)
        status_message = ""
        if selection is None:
            return

        action, ids = selection
        by_id = _summaries_by_id(summaries)
        selected = [by_id[cid] for cid in ids if cid in by_id]
        if not selected:
            continue

        if action in ("ctrl-x", "d"):
            try:
                deleted = _delete_selected(selected)
            except (CommandError, DatabaseError) as exc:
                raise click.ClickException(str(exc)) from exc
            if deleted:
                logs = load_log_json()
                summaries = conversation_summaries(logs)
                if not summaries:
                    click.echo("No conversations remain.")
                    return
                status_message = f"Deleted {len(selected)} conversation(s)"
            else:
                status_message = "Deletion cancelled"
            click.pause("\nPress any key to return to the conversation browser...")
            continue

        if action == "v":
            try:
                markdown = _combined_markdown(selected)
                glow(markdown, pager=True, style=DEFAULT_GLOW_STYLE)
            except CommandError as exc:
                raise click.ClickException(str(exc)) from exc
            status_message = "Returned from Glow viewer"

        elif action == "s":
            try:
                paths = _save_conversations(selected)
            except CommandError as exc:
                raise click.ClickException(str(exc)) from exc
            for path in paths:
                click.echo(f"Saved: {path}")
            if not paths:
                click.echo("Nothing saved.")
            status_message = f"Saved {len(paths)} conversation(s) as Markdown"
            click.pause("\nPress any key to return to the conversation browser...")

        elif action == "e":
            _print_code_blocks(selected)
            status_message = "Code block extraction complete"
            click.pause("\nPress any key to return to the conversation browser...")

        elif action == "x":
            paths = _save_code_blocks(selected)
            for path in paths:
                click.echo(f"Saved: {path}")
            if not paths:
                click.echo("No code blocks found in the selected last answers.")
            status_message = f"Saved {len(paths)} extracted code block(s)"
            click.pause("\nPress any key to return to the conversation browser...")


def _show_help_examples() -> str:
    return """
Examples:

  llm conversations
      Open the interactive, mouse-resizable split-pane browser.

  llm conversations -s
      Print a compact conversation list and exit.

  llm conversations -c
      Back up the log database, confirm, then delete all conversations.

Interactive browser shortcuts:

  ↑ / ↓ or j / k     Move through conversations
  Page Up / Down    Move the list by one page
  /                  Search/filter conversations
  Tab                Select / unselect the current conversation
  Backspace          Clear all selections
  Shift-Tab           Select and move to the previous conversation
  Ctrl-A             Select all conversations matching the filter
  Enter              Open actions for selected/current conversations
  Ctrl-X             Delete selected/current conversations
  [ / ←              Shrink the left/list pane; preview grows
  ] / →              Grow the left/list pane; preview shrinks
  Mouse drag         Drag the vertical divider to resize both panes
  ?                  Show the complete shortcut reference
  q / Esc / Ctrl-C   Quit

In-browser Actions popup (press Enter):

  v                  View selected conversation(s) with Glow
  s                  Save selected conversation(s) as Markdown
  e                  Extract code blocks from last answer(s)
  x                  Extract and save code blocks
  d                  Delete selected conversation(s)
  b                  Close the popup and return to the browser
  q                  Quit

Preview scrolling:

  Ctrl-U / Ctrl-D    Scroll preview half a page up / down
  Ctrl-B / Ctrl-F    Scroll preview one page up / down
""".strip()


@llm.hookimpl
def register_commands(cli):
    @cli.command(
        name="conversations",
        context_settings={"help_option_names": ["-h", "--help"]},
    )
    @click.option(
        "-s",
        "--show",
        is_flag=True,
        help="Print a compact conversation list and exit.",
    )
    @click.option(
        "-c",
        "--clear",
        is_flag=True,
        help="Back up the logs database, then delete all conversations.",
    )
    @click.option(
        "-y",
        "--yes",
        is_flag=True,
        help="Skip confirmation for --clear.",
    )
    def conversations(show: bool, clear: bool, yes: bool):
        """Browse, preview, save, extract and delete LLM conversations."""
        if show and clear:
            raise click.UsageError("--show and --clear cannot be used together.")

        if show:
            try:
                summaries = conversation_summaries(load_log_json())
            except CommandError as exc:
                raise click.ClickException(str(exc)) from exc
            _print_summary_list(summaries)
            return

        if clear:
            _clear_all(assume_yes=yes)
            return

        try:
            logs = load_log_json()
            summaries = conversation_summaries(logs)
        except CommandError as exc:
            raise click.ClickException(str(exc)) from exc

        if not summaries:
            click.echo("No conversations found.")
            return

        try:
            _interactive(summaries)
        except (CommandError, DatabaseError) as exc:
            raise click.ClickException(str(exc)) from exc


def main() -> None:
    """Development entry point; installed users should use `llm conversations`."""
    # This is intentionally minimal. The LLM CLI owns command registration.
    print(_show_help_examples())


if __name__ == "__main__":
    main()
