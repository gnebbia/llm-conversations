from __future__ import annotations

import shlex
import subprocess
import sys
from pathlib import Path

import click
import llm

from .config import (
    BACKUP_DIR,
    CODE_DIR,
    DEFAULT_FZF_HEIGHT,
    DEFAULT_GLOW_STYLE,
    DEFAULT_PREVIEW_WINDOW,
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
from .runtime import CommandError, conversation_markdown, database_path, glow, load_log_json, require_executable


APP_VERSION = "0.1.0"


def _summary_line(summary: ConversationSummary) -> str:
    return "\t".join(
        (
            summary.id,
            summary.date,
            str(summary.messages),
            summary.model,
            summary.preview,
        )
    )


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


def _require_fzf() -> str:
    return require_executable("fzf")


def _fzf_preview_command() -> str:
    python = shlex.quote(sys.executable)
    style = shlex.quote(DEFAULT_GLOW_STYLE)
    return (
        f"{python} -m llm_conversations.preview "
        f"--cid {{1}} --style {style} 2>/dev/null"
    )


def _run_fzf(summaries: list[ConversationSummary]) -> tuple[str, list[str]] | None:
    _require_fzf()

    input_data = "\n".join(_summary_line(summary) for summary in summaries) + "\n"

    command = [
        "fzf",
        "--ansi",
        "--layout=reverse",
        f"--height={DEFAULT_FZF_HEIGHT}",
        "--border",
        "--multi",
        "--no-mouse",
        "--delimiter=\t",
        "--with-nth=2..",
        "--prompt=> ",
        "--pointer=▶",
        "--marker=✓",
        "--expect=ctrl-x",
        "--header=LLM conversations | Tab select | Ctrl-A select all | Enter open | Ctrl-X delete",
        f"--preview={_fzf_preview_command()}",
        f"--preview-window={DEFAULT_PREVIEW_WINDOW}",
        "--bind=ctrl-u:preview-half-page-up",
        "--bind=ctrl-d:preview-half-page-down",
        "--bind=ctrl-f:preview-page-down",
        "--bind=ctrl-b:preview-page-up",
    ]

    result = subprocess.run(
        command,
        input=input_data,
        text=True,
        stdout=subprocess.PIPE,
        check=False,
    )

    if result.returncode not in (0, 1, 130):
        raise CommandError(f"fzf exited with status {result.returncode}")
    if result.returncode in (1, 130):
        return None

    lines = result.stdout.splitlines()
    if not lines:
        return None

    key = lines[0]
    selected_lines = lines[1:]
    if not selected_lines and key not in ("ctrl-x", ""):
        selected_lines = [key]
        key = ""

    ids = []
    for line in selected_lines:
        if line:
            ids.append(line.split("\t", 1)[0])

    if not ids:
        return None

    return key, ids


def _summaries_by_id(summaries: list[ConversationSummary]) -> dict[str, ConversationSummary]:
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


def _action_menu(selected: list[ConversationSummary]) -> str:
    click.echo()
    click.echo(f"Selected: {len(selected)} conversation(s)")
    click.echo()
    click.echo("[v] View whole conversation(s) with glow")
    click.echo("[s] Save whole conversation(s) as Markdown")
    click.echo("[e] Extract code blocks from last answer(s)")
    click.echo("[x] Extract and save code blocks")
    click.echo("[d] Delete selected conversation(s)")
    click.echo("[b] Back to list")
    click.echo("[q] Quit")
    click.echo()

    action = click.prompt(
        "Choose",
        type=click.Choice(["v", "s", "e", "x", "d", "b", "q"], case_sensitive=False),
        default="b",
        show_default=False,
        prompt_suffix=": ",
    )
    return action.lower()


def _interactive(summaries: list[ConversationSummary]) -> None:
    while True:
        selection = _run_fzf(summaries)
        if selection is None:
            return

        key, ids = selection
        by_id = _summaries_by_id(summaries)
        selected = [by_id[cid] for cid in ids if cid in by_id]
        if not selected:
            continue

        if key == "ctrl-x":
            try:
                deleted = _delete_selected(selected)
            except (CommandError, DatabaseError) as exc:
                raise click.ClickException(str(exc)) from exc
            if deleted:
                # Refresh summaries after deletion.
                logs = load_log_json()
                summaries = conversation_summaries(logs)
                if not summaries:
                    click.echo("No conversations remain.")
                    return
            continue

        while True:
            action = _action_menu(selected)

            if action == "v":
                try:
                    markdown = _combined_markdown(selected)
                    glow(markdown, pager=True, style=DEFAULT_GLOW_STYLE)
                except CommandError as exc:
                    raise click.ClickException(str(exc)) from exc

            elif action == "s":
                try:
                    paths = _save_conversations(selected)
                except CommandError as exc:
                    raise click.ClickException(str(exc)) from exc
                for path in paths:
                    click.echo(f"Saved: {path}")
                if not paths:
                    click.echo("Nothing saved.")

            elif action == "e":
                _print_code_blocks(selected)

            elif action == "x":
                paths = _save_code_blocks(selected)
                for path in paths:
                    click.echo(f"Saved: {path}")
                if not paths:
                    click.echo("No code blocks found in the selected last answers.")

            elif action == "d":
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
                    break

            elif action == "b":
                break

            elif action == "q":
                return


def _show_help_examples() -> str:
    return """
Examples:

  llm conversations
      Open the interactive browser.

  llm conversations -s
      Print a compact conversation list and exit.

  llm conversations -c
      Back up the log database, confirm, then delete all conversations.

Interactive controls:

  ↑ / ↓        Move through conversations
  Tab          Select / unselect a conversation
  Shift-Tab    Reverse selection
  Ctrl-A       Select all visible conversations
  Enter        Open actions for selected conversations
  Ctrl-X       Delete selected conversations

Action menu:

  v            View selected conversation(s) with Glow
  s            Save selected conversation(s) as Markdown
  e            Extract code from selected last answers
  x            Extract and save code blocks
  d            Delete selected conversation(s)
  b            Return to the browser
  q            Quit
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
