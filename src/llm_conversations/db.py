from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable


class DatabaseError(RuntimeError):
    """Raised when a destructive database operation cannot be completed safely."""


def _tables(connection: sqlite3.Connection) -> set[str]:
    rows = connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'"
    ).fetchall()
    return {row[0] for row in rows}


def backup_database(source: Path, destination: Path) -> None:
    if not source.exists():
        raise DatabaseError(f"LLM log database not found: {source}")

    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        raise DatabaseError(f"Backup already exists: {destination}")

    source_connection = sqlite3.connect(source)
    destination_connection = sqlite3.connect(destination)
    try:
        source_connection.backup(destination_connection)
        destination_connection.commit()
    except sqlite3.Error as exc:
        if destination.exists():
            destination.unlink()
        raise DatabaseError(f"Could not create database backup: {exc}") from exc
    finally:
        destination_connection.close()
        source_connection.close()


def backup_path(backup_dir: Path) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return backup_dir / f"logs-{stamp}.db"


def _delete_current_generation(
    connection: sqlite3.Connection,
    conversation_ids: list[str],
    tables: set[str],
) -> None:
    if "threads" not in tables or "turns" not in tables:
        return

    placeholders = ", ".join("?" for _ in conversation_ids)

    forked_rows = connection.execute(
        f"SELECT id FROM threads WHERE forked_from IN ({placeholders})",
        conversation_ids,
    ).fetchall()
    if forked_rows:
        ids = ", ".join(str(row[0]) for row in forked_rows)
        raise DatabaseError(
            "Cannot delete a conversation that has child forks: " + ids
        )

    turn_rows = connection.execute(
        f"SELECT id FROM turns WHERE thread_id IN ({placeholders})",
        conversation_ids,
    ).fetchall()
    turn_ids = [str(row[0]) for row in turn_rows]

    if turn_ids:
        turn_placeholders = ", ".join("?" for _ in turn_ids)

        for table in ("turn_tools", "turn_fragments", "tool_instantiations"):
            if table in tables:
                connection.execute(
                    f"DELETE FROM {table} WHERE turn_id IN ({turn_placeholders})",
                    turn_ids,
                )

        if "turn_search" in tables:
            connection.execute(
                f"DELETE FROM turn_search WHERE turn_id IN ({turn_placeholders})",
                turn_ids,
            )

        connection.execute(
            f"DELETE FROM turns WHERE id IN ({turn_placeholders})",
            turn_ids,
        )

    # Messages and parts are deliberately left alone. The current LLM message
    # store uses content-addressed messages that can be shared by multiple
    # threads, including forks.
    connection.execute(
        f"DELETE FROM threads WHERE id IN ({placeholders})",
        conversation_ids,
    )


def _delete_legacy_generation(
    connection: sqlite3.Connection,
    conversation_ids: list[str],
    tables: set[str],
) -> None:
    if "responses" not in tables:
        return

    placeholders = ", ".join("?" for _ in conversation_ids)
    response_rows = connection.execute(
        f"SELECT id FROM responses WHERE conversation_id IN ({placeholders})",
        conversation_ids,
    ).fetchall()
    response_ids = [str(row[0]) for row in response_rows]

    if response_ids:
        response_placeholders = ", ".join("?" for _ in response_ids)

        if "tool_results_attachments" in tables and "tool_results" in tables:
            result_rows = connection.execute(
                f"SELECT id FROM tool_results WHERE response_id IN ({response_placeholders})",
                response_ids,
            ).fetchall()
            result_ids = [int(row[0]) for row in result_rows]
            if result_ids:
                result_placeholders = ", ".join("?" for _ in result_ids)
                connection.execute(
                    f"DELETE FROM tool_results_attachments WHERE tool_result_id IN ({result_placeholders})",
                    result_ids,
                )

        for table in (
            "prompt_attachments",
            "prompt_fragments",
            "system_fragments",
            "tool_responses",
            "tool_calls",
            "tool_results",
        ):
            if table in tables:
                connection.execute(
                    f"DELETE FROM {table} WHERE response_id IN ({response_placeholders})",
                    response_ids,
                )

        connection.execute(
            f"DELETE FROM responses WHERE id IN ({response_placeholders})",
            response_ids,
        )

    if "conversations" in tables:
        connection.execute(
            f"DELETE FROM conversations WHERE id IN ({placeholders})",
            conversation_ids,
        )


def _rebuild_fts(connection: sqlite3.Connection, tables: set[str]) -> None:
    for table in ("turn_search_fts", "responses_fts"):
        if table in tables:
            try:
                connection.execute(
                    f"INSERT INTO {table}({table}) VALUES ('rebuild')"
                )
            except sqlite3.Error:
                # FTS tables differ between some SQLite/LLM generations. The
                # source tables are authoritative and remain correct.
                pass


def delete_conversations(
    db_path: Path,
    conversation_ids: Iterable[str],
) -> None:
    ids = list(dict.fromkeys(str(cid) for cid in conversation_ids if cid))
    if not ids:
        return

    connection = sqlite3.connect(db_path)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        tables = _tables(connection)
        with connection:
            _delete_current_generation(connection, ids, tables)
            _delete_legacy_generation(connection, ids, tables)
            _rebuild_fts(connection, tables)
    finally:
        connection.close()


def clear_conversations(db_path: Path) -> None:
    connection = sqlite3.connect(db_path)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        tables = _tables(connection)

        if "threads" in tables:
            forks = connection.execute(
                "SELECT COUNT(*) FROM threads WHERE forked_from IS NOT NULL"
            ).fetchone()[0]
            if forks:
                raise DatabaseError(
                    "Cannot clear all conversations while fork relationships exist."
                )

        with connection:
            if "threads" in tables:
                if "turn_tools" in tables or "turn_fragments" in tables or "tool_instantiations" in tables:
                    turn_rows = (
                        connection.execute("SELECT id FROM turns").fetchall()
                        if "turns" in tables
                        else []
                    )
                    turn_ids = [str(row[0]) for row in turn_rows]
                    if turn_ids:
                        placeholders = ", ".join("?" for _ in turn_ids)
                        for table in (
                            "turn_tools",
                            "turn_fragments",
                            "tool_instantiations",
                        ):
                            if table in tables:
                                connection.execute(
                                    f"DELETE FROM {table} WHERE turn_id IN ({placeholders})",
                                    turn_ids,
                                )
                if "turn_search" in tables:
                    connection.execute("DELETE FROM turn_search")
                if "turns" in tables:
                    connection.execute("DELETE FROM turns")
                connection.execute("DELETE FROM threads")

            if "responses" in tables:
                if "tool_results_attachments" in tables and "tool_results" in tables:
                    connection.execute("DELETE FROM tool_results_attachments")
                for table in (
                    "prompt_attachments",
                    "prompt_fragments",
                    "system_fragments",
                    "tool_responses",
                    "tool_calls",
                    "tool_results",
                ):
                    if table in tables:
                        connection.execute(f"DELETE FROM {table}")
                connection.execute("DELETE FROM responses")

            if "conversations" in tables:
                connection.execute("DELETE FROM conversations")

            _rebuild_fts(connection, tables)
    finally:
        connection.close()
