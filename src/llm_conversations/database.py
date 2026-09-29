from __future__ import annotations

import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable


class DatabaseError(RuntimeError):
    pass


def table_names(connection: sqlite3.Connection) -> set[str]:
    rows = connection.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
    ).fetchall()
    return {str(row[0]) for row in rows}


def create_sqlite_backup(source: Path, backup: Path) -> None:
    """Create a consistent SQLite backup using the sqlite3 backup API."""
    if not source.exists():
        raise DatabaseError(f"LLM log database does not exist: {source}")

    backup.parent.mkdir(parents=True, exist_ok=True)
    if backup.exists():
        raise DatabaseError(f"Backup already exists: {backup}")

    source_conn = sqlite3.connect(source)
    backup_conn = sqlite3.connect(backup)
    try:
        source_conn.backup(backup_conn)
        backup_conn.commit()
    except sqlite3.Error as exc:
        try:
            backup_conn.rollback()
        except sqlite3.Error:
            pass
        if backup.exists():
            backup.unlink()
        raise DatabaseError(f"Could not create backup: {exc}") from exc
    finally:
        backup_conn.close()
        source_conn.close()


def timestamped_backup_path(directory: Path) -> Path:
    now = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return directory / f"logs-{now}.db"


def delete_conversations(connection: sqlite3.Connection, conversation_ids: Iterable[str]) -> None:
    """Delete selected conversation records without deleting shared messages.

    LLM's current message store deliberately keeps content-addressed messages and
    parts because they may be shared by multiple threads/forks. We therefore remove
    thread/turn records and the legacy response records, but leave shared messages,
    parts, fragments, tools and attachments in place.
    """
    ids = [str(cid) for cid in conversation_ids if str(cid)]
    if not ids:
        return

    tables = table_names(connection)
    placeholders = ", ".join("?" for _ in ids)

    connection.execute("PRAGMA foreign_keys = ON")

    # Do not delete a thread if another thread explicitly records it as its fork
    # parent. Preserving that relationship is safer than silently changing history.
    if "threads" in tables:
        rows = connection.execute(
            f"SELECT id FROM threads WHERE forked_from IN ({placeholders})",
            ids,
        ).fetchall()
        if rows:
            child_ids = ", ".join(str(row[0]) for row in rows)
            raise DatabaseError(
                "Cannot delete a conversation that has forks: " + child_ids
            )

    # New message-store generation.
    if "turns" in tables:
        turn_rows = connection.execute(
            f"SELECT id FROM turns WHERE thread_id IN ({placeholders})",
            ids,
        ).fetchall()
        turn_ids = [str(row[0]) for row in turn_rows]

        if turn_ids:
            tplaceholders = ", ".join("?" for _ in turn_ids)

            for table, column in (
                ("turn_tools", "turn_id"),
                ("turn_fragments", "turn_id"),
                ("tool_instantiations", "turn_id"),
            ):
                if table in tables:
                    connection.execute(
                        f"DELETE FROM {table} WHERE {column} IN ({tplaceholders})",
                        turn_ids,
                    )

            search_ids: list[int] = []
            if "turn_search" in tables:
                rows = connection.execute(
                    f"SELECT id FROM turn_search WHERE turn_id IN ({tplaceholders})",
                    turn_ids,
                ).fetchall()
                search_ids = [int(row[0]) for row in rows]
                connection.execute(
                    f"DELETE FROM turn_search WHERE turn_id IN ({tplaceholders})",
                    turn_ids,
                )

            # Keep FTS content synchronized with the content table.
            if "turn_search_fts" in tables:
                try:
                    if search_ids:
                        for rowid in search_ids:
                            connection.execute(
                                "INSERT INTO turn_search_fts(turn_search_fts, rowid) VALUES ('delete', ?)",
                                (rowid,),
                            )
                    connection.execute(
                        "INSERT INTO turn_search_fts(turn_search_fts) VALUES ('rebuild')"
                    )
                except sqlite3.Error:
                    # Some older schemas do not expose the same FTS maintenance
                    # interface. A rebuild is best effort; core rows are still safe.
                    pass

            connection.execute(
                f"DELETE FROM turns WHERE id IN ({tplaceholders})",
                turn_ids,
            )

        connection.execute(
            f"DELETE FROM threads WHERE id IN ({placeholders})",
            ids,
        )

    # Legacy logging generation.
    if "responses" in tables:
        response_rows = connection.execute(
            f"SELECT id FROM responses WHERE conversation_id IN ({placeholders})",
            ids,
        ).fetchall()
        response_ids = [str(row[0]) for row in response_rows]

        if response_ids:
            rplaceholders = ", ".join("?" for _ in response_ids)

            # Delete children before their responses.
            if "tool_results" in tables and "tool_results_attachments" in tables:
                result_rows = connection.execute(
                    f"SELECT id FROM tool_results WHERE response_id IN ({rplaceholders})",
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
                        f"DELETE FROM {table} WHERE response_id IN ({rplaceholders})",
                        response_ids,
                    )

            response_rowids: list[int] = []
            if "responses_fts" in tables:
                rows = connection.execute(
                    f"SELECT rowid FROM responses WHERE id IN ({rplaceholders})",
                    response_ids,
                ).fetchall()
                response_rowids = [int(row[0]) for row in rows]

            connection.execute(
                f"DELETE FROM responses WHERE id IN ({rplaceholders})",
                response_ids,
            )

            if "responses_fts" in tables:
                try:
                    if response_rowids:
                        for rowid in response_rowids:
                            connection.execute(
                                "INSERT INTO responses_fts(responses_fts, rowid) VALUES ('delete', ?)",
                                (rowid,),
                            )
                    connection.execute(
                        "INSERT INTO responses_fts(responses_fts) VALUES ('rebuild')"
                    )
                except sqlite3.Error:
                    pass

    if "conversations" in tables:
        connection.execute(
            f"DELETE FROM conversations WHERE id IN ({placeholders})",
            ids,
        )


def delete_all_conversations(connection: sqlite3.Connection) -> None:
    """Delete all conversation/thread and response rows, leaving shared content."""
    tables = table_names(connection)

    connection.execute("PRAGMA foreign_keys = ON")

    if "threads" in tables:
        child_forks = connection.execute(
            "SELECT COUNT(*) FROM threads WHERE forked_from IS NOT NULL"
        ).fetchone()[0]
        if child_forks:
            raise DatabaseError(
                "Cannot clear all conversations while fork relationships exist. "
                "Delete or resolve the forked conversations first."
            )

        turn_rows = connection.execute("SELECT id FROM turns").fetchall() if "turns" in tables else []
        turn_ids = [str(row[0]) for row in turn_rows]
        if turn_ids:
            placeholders = ", ".join("?" for _ in turn_ids)
            for table in ("turn_tools", "turn_fragments", "tool_instantiations"):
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
        result_rows = connection.execute("SELECT id FROM tool_results").fetchall() if "tool_results" in tables else []
        result_ids = [int(row[0]) for row in result_rows]
        if result_ids and "tool_results_attachments" in tables:
            placeholders = ", ".join("?" for _ in result_ids)
            connection.execute(
                f"DELETE FROM tool_results_attachments WHERE tool_result_id IN ({placeholders})",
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
                connection.execute(f"DELETE FROM {table}")
        connection.execute("DELETE FROM responses")

    if "conversations" in tables:
        connection.execute("DELETE FROM conversations")

    # Rebuild FTS indexes where supported.
    for fts_table in ("turn_search_fts", "responses_fts"):
        if fts_table in tables:
            try:
                connection.execute(
                    f"INSERT INTO {fts_table}({fts_table}) VALUES ('rebuild')"
                )
            except sqlite3.Error:
                pass


def apply_deletion(db_path: Path, conversation_ids: Iterable[str]) -> None:
    connection = sqlite3.connect(db_path)
    try:
        with connection:
            delete_conversations(connection, conversation_ids)
    finally:
        connection.close()


def apply_clear(db_path: Path) -> None:
    connection = sqlite3.connect(db_path)
    try:
        with connection:
            delete_all_conversations(connection)
    finally:
        connection.close()
