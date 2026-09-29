import sqlite3

from llm_conversations.db import delete_conversations


def make_db(path):
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        PRAGMA foreign_keys = ON;
        CREATE TABLE conversations (id TEXT PRIMARY KEY, name TEXT, model TEXT);
        CREATE TABLE responses (
            id TEXT PRIMARY KEY,
            conversation_id TEXT REFERENCES conversations(id),
            response TEXT
        );
        CREATE TABLE threads (
            id TEXT PRIMARY KEY,
            name TEXT,
            tip_message_hash TEXT,
            forked_from TEXT REFERENCES threads(id)
        );
        CREATE TABLE turns (
            id TEXT PRIMARY KEY,
            thread_id TEXT REFERENCES threads(id),
            parent_message_hash TEXT,
            tip_message_hash TEXT
        );
        CREATE TABLE turn_tools (turn_id TEXT REFERENCES turns(id), tool_id INTEGER);
        CREATE TABLE turn_fragments (turn_id TEXT REFERENCES turns(id), fragment_id INTEGER);
        CREATE TABLE tool_instantiations (turn_id TEXT REFERENCES turns(id), instance_id INTEGER);
        CREATE TABLE turn_search (id INTEGER PRIMARY KEY, turn_id TEXT REFERENCES turns(id), prompt TEXT, response TEXT);
        CREATE TABLE messages (hash TEXT PRIMARY KEY, parent_hash TEXT, role TEXT);
        CREATE TABLE parts (id INTEGER PRIMARY KEY, message_hash TEXT REFERENCES messages(hash), text TEXT);
        INSERT INTO conversations VALUES ('legacy-1', 'Legacy one', 'm');
        INSERT INTO responses VALUES ('r1', 'legacy-1', 'hello');
        INSERT INTO threads VALUES ('thread-1', 'New one', NULL, NULL);
        INSERT INTO turns VALUES ('turn-1', 'thread-1', NULL, NULL);
        INSERT INTO turn_tools VALUES ('turn-1', 1);
        INSERT INTO turn_fragments VALUES ('turn-1', 1);
        INSERT INTO tool_instantiations VALUES ('turn-1', 1);
        INSERT INTO turn_search VALUES (1, 'turn-1', 'hello', 'world');
        INSERT INTO messages VALUES ('m1', NULL, 'user');
        INSERT INTO parts VALUES (1, 'm1', 'hello');
        """
    )
    connection.commit()
    connection.close()


def test_delete_selected_conversations(tmp_path):
    path = tmp_path / "logs.db"
    make_db(path)

    delete_conversations(path, ["legacy-1", "thread-1"])

    connection = sqlite3.connect(path)
    assert connection.execute("SELECT COUNT(*) FROM responses").fetchone()[0] == 0
    assert connection.execute("SELECT COUNT(*) FROM conversations").fetchone()[0] == 0
    assert connection.execute("SELECT COUNT(*) FROM turns").fetchone()[0] == 0
    assert connection.execute("SELECT COUNT(*) FROM threads").fetchone()[0] == 0
    assert connection.execute("SELECT COUNT(*) FROM turn_tools").fetchone()[0] == 0
    assert connection.execute("SELECT COUNT(*) FROM turn_fragments").fetchone()[0] == 0
    assert connection.execute("SELECT COUNT(*) FROM tool_instantiations").fetchone()[0] == 0
    assert connection.execute("SELECT COUNT(*) FROM turn_search").fetchone()[0] == 0
    # Shared message rows are intentionally retained.
    assert connection.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 1
    assert connection.execute("SELECT COUNT(*) FROM parts").fetchone()[0] == 1
    connection.close()
