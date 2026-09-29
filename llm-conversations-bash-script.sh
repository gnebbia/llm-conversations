#!/usr/bin/env bash
set -euo pipefail

# ============================================================
# Configuration
# ============================================================
#
# Edit these values to customize the tool.
#
# The defaults follow the XDG Base Directory convention. If
# XDG_DATA_HOME is not set, $HOME/.local/share is used.
#
# You can also override the paths without editing this file, e.g.:
#
#   LLM_CONVERSATIONS_BACKUP_DIR=/mnt/backups llm-conversations
#
# ============================================================

APP_NAME="llm-conversations"
XDG_DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"

# SQLite backups created before deleting conversations.
BACKUP_DIR="${LLM_CONVERSATIONS_BACKUP_DIR:-$XDG_DATA_HOME/$APP_NAME/backups}"

# Saved full conversations.
CONVERSATIONS_DIR="${LLM_CONVERSATIONS_DIR:-$XDG_DATA_HOME/$APP_NAME/conversations}"

# Saved code extracted from the last answer.
CODE_DIR="${LLM_CONVERSATIONS_CODE_DIR:-$XDG_DATA_HOME/$APP_NAME/code}"

# Glow style used in the fzf preview.
# Other Glow styles installed on your system can be used here.
GLOW_STYLE="${LLM_CONVERSATIONS_GLOW_STYLE:-dark}"

# Width allocated to the fzf preview pane.
FZF_PREVIEW_WIDTH="${LLM_CONVERSATIONS_PREVIEW_WIDTH:-62%}"

# Make configuration available to helper processes.
export LLM_CONVERSATIONS_BACKUP_DIR="$BACKUP_DIR"
export LLM_CONVERSATIONS_GLOW_STYLE="$GLOW_STYLE"


# ============================================================
# Command-line options
# ============================================================
usage() {
    cat <<'EOF'
Usage: llm-conversations [OPTION]

Browse Simon Willison's `llm` conversations.

Options:
  -h, --help    Show this help and exit
  -s, --show    Show a compact list of conversations and exit
  -c, --clear   Delete all conversations after backup + confirmation

Interactive browser:
  Tab           Select/unselect a conversation
  Ctrl-A        Select all visible conversations
  Enter         Open actions for selected conversations
  Ctrl-X        Delete selected conversations
  Ctrl-U / D    Scroll the preview
  Ctrl-C        Quit

Action menu:
  v             View whole conversation(s) with glow
  s             Save whole conversation(s) as Markdown
  e             Extract code from last answer(s)
  x             Extract + save code from last answer(s)
  d             Delete selected conversation(s)
  b             Back to conversation list
  q             Quit

Configuration is at the top of the script and can also be overridden
with the documented LLM_CONVERSATIONS_* environment variables.
EOF
}

SHOW_ONLY=false
CLEAR_ALL=false

while [[ $# -gt 0 ]]; do
    case "$1" in
        -h|--help)
            usage
            exit 0
            ;;
        -s|--show)
            SHOW_ONLY=true
            ;;
        -c|--clear)
            CLEAR_ALL=true
            ;;
        --)
            shift
            break
            ;;
        *)
            echo "Unknown option: $1" >&2
            echo "Try 'llm-conversations --help'." >&2
            exit 2
            ;;
    esac
    shift
done

if [[ "$SHOW_ONLY" == true && "$CLEAR_ALL" == true ]]; then
    echo "Options --show and --clear cannot be used together." >&2
    exit 2
fi


# llm-conversations
#
# Browse Simon Willison's `llm` conversations with fzf.
#
# Requirements:
#   llm, fzf, glow, python3, less
#
# Keys in the conversation browser:
#   Tab       select/unselect a conversation
#   Enter     open actions for all selected conversations
#   Ctrl-X    delete all selected conversations (with backup + confirmation)
#   Ctrl-U/D  scroll preview
#   Ctrl-C    quit
#
# In the action menu:
#   v         view selected conversation(s) with glow
#   s         save selected conversation(s) as Markdown
#   e         extract code blocks from last answer(s)
#   x         extract + save code blocks from last answer(s)
#   d         delete selected conversation(s)
#   b         back to fzf
#   q         quit

if [[ "$SHOW_ONLY" == true || "$CLEAR_ALL" == true ]]; then
    required_commands=(llm python3)
else
    required_commands=(llm fzf glow python3 less)
fi

for cmd in "${required_commands[@]}"; do
    if ! command -v "$cmd" >/dev/null 2>&1; then
        echo "Error: '$cmd' is required but was not found in PATH." >&2
        exit 1
    fi
done

TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/llm-conversations.XXXXXX")"
trap 'rm -rf "$TMP_DIR"' EXIT INT TERM

LOG_JSON="$TMP_DIR/logs.json"
INDEX_TSV="$TMP_DIR/index.tsv"
PREVIEW_SH="$TMP_DIR/preview.sh"
DELETE_SH="$TMP_DIR/delete.py"
EXTRACT_SH="$TMP_DIR/extract.py"

# ---------------------------------------------------------------------------
# Build a compact index from llm's JSON output.
# ---------------------------------------------------------------------------
build_index() {
    llm logs -n 0 --json > "$LOG_JSON"

    python3 - "$LOG_JSON" "$INDEX_TSV" <<'PY'
import json
import sys
from collections import defaultdict
from datetime import datetime

src, dst = sys.argv[1:]

with open(src, encoding="utf-8") as f:
    data = json.load(f)

if isinstance(data, list):
    logs = data
elif isinstance(data, dict):
    logs = data.get("logs") or data.get("results") or []
else:
    logs = []


def value(entry, *keys, default=""):
    for key in keys:
        v = entry.get(key)
        if v not in (None, ""):
            return v
    return default


def timestamp(entry):
    return str(value(entry, "datetime_utc", "timestamp"))


def compact(text, width=110):
    text = " ".join(str(text).split())
    if len(text) > width:
        return text[:width - 3] + "..."
    return text


groups = defaultdict(list)

for entry in logs:
    if not isinstance(entry, dict):
        continue
    cid = value(entry, "conversation_id", "conversation", "cid")
    if cid:
        groups[str(cid)].append(entry)

rows = []

for cid, entries in groups.items():
    entries.sort(key=timestamp)
    first = entries[0]
    last = entries[-1]

    name = value(first, "conversation_name")
    if not name:
        name = value(
            first,
            "prompt",
            "input",
            "user",
            default="(unnamed conversation)",
        )

    ts = timestamp(last)

    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        date = dt.strftime("%Y-%m-%d %H:%M")
    except Exception:
        date = ts

    model = value(
        last,
        "conversation_model",
        "model",
        default=value(first, "conversation_model", "model"),
    )
    if not model:
        model = "unknown"

    # The first prompt is useful for fzf matching, even when a conversation
    # name exists. Keep both as fields so the whole row is searchable.
    prompt = value(first, "prompt", "input", "user", default="")

    name = compact(name).replace("\t", " ").replace("\n", " ")
    model = compact(model, 25).replace("\t", " ").replace("\n", " ")
    prompt = compact(prompt).replace("\t", " ").replace("\n", " ")

    rows.append((ts, str(cid), date, len(entries), model, name, prompt))

rows.sort(key=lambda row: row[0], reverse=True)

with open(dst, "w", encoding="utf-8") as f:
    for _, cid, date, turns, model, name, prompt in rows:
        f.write(f"{cid}\t{date}\t{turns}\t{model}\t{name}\t{prompt}\n")
PY
}

printf 'Loading conversations...\n' >&2
build_index

count="$(wc -l < "$INDEX_TSV" | tr -d ' ')"

show_list() {
    printf 'Conversations: %s\n\n' "$count"
    printf '%-16s %5s  %-20s  %s\n' 'LAST ACTIVE' 'MSGS' 'MODEL' 'CONVERSATION'
    printf '%-16s %5s  %-20s  %s\n' '----------------' '-----' '--------------------' '------------------------------------------------------------'

    awk -F '\t' '
        {
            printf "%-16s %5s  %-20s  %s\n",
                $2,
                $3,
                $4,
                $5
        }
    ' "$INDEX_TSV"
}

if [[ "$count" == "0" ]]; then
    echo "No conversations found." >&2
    exit 0
fi

if [[ "$SHOW_ONLY" == true ]]; then
    show_list
    exit 0
fi

# ---------------------------------------------------------------------------
# Live preview. {1} from fzf is the conversation ID.
# Force Glow to emit ANSI styling because fzf's preview is not a TTY.
# ---------------------------------------------------------------------------
cat > "$PREVIEW_SH" <<'SH'
#!/usr/bin/env bash
set -euo pipefail

cid="$1"
width="${FZF_PREVIEW_COLUMNS:-80}"

llm logs --cid "$cid" 2>/dev/null |
    glow -s "${LLM_CONVERSATIONS_GLOW_STYLE:-dark}" -w "$width" -
SH
chmod +x "$PREVIEW_SH"

# ---------------------------------------------------------------------------
# Delete helper. Receives one or more conversation IDs.
# It creates ONE backup before deleting the whole selection.
# ---------------------------------------------------------------------------
cat > "$DELETE_SH" <<'PY'
#!/usr/bin/env python3
import os
import sqlite3
import subprocess
import sys
from datetime import datetime

if len(sys.argv) < 3:
    print("Usage: delete.py INDEX_TSV CONVERSATION_ID [CONVERSATION_ID ...]")
    raise SystemExit(2)

index_path = os.path.expanduser(sys.argv[1])
cids = list(dict.fromkeys(sys.argv[2:]))


def get_db_path():
    result = subprocess.run(
        ["llm", "logs", "path"],
        capture_output=True,
        text=True,
        check=True,
    )
    path = result.stdout.strip()
    if not path:
        raise RuntimeError("llm logs path returned an empty path")
    return os.path.expanduser(path)


def table_exists(conn, name):
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (name,),
    ).fetchone()
    return row is not None


def columns(conn, table):
    return {
        row[1]
        for row in conn.execute(f'PRAGMA table_info("{table}")')
    }


def delete_fk_children(conn, parent_table, parent_column, ids):
    if not ids:
        return

    try:
        rows = conn.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
    except sqlite3.DatabaseError:
        return

    for (table,) in rows:
        if table == parent_table:
            continue

        try:
            fk_rows = conn.execute(
                f'PRAGMA foreign_key_list("{table}")'
            ).fetchall()
        except sqlite3.DatabaseError:
            continue

        for fk in fk_rows:
            if len(fk) >= 5 and fk[2] == parent_table and fk[4] == parent_column:
                from_col = fk[3]
                placeholders = ",".join("?" for _ in ids)
                conn.execute(
                    f'DELETE FROM "{table}" '
                    f'WHERE "{from_col}" IN ({placeholders})',
                    ids,
                )
                break


def delete_thread(conn, cid):
    if not table_exists(conn, "threads"):
        return False

    thread_cols = columns(conn, "threads")
    thread = conn.execute(
        "SELECT id FROM threads WHERE id=?",
        (cid,),
    ).fetchone()

    if thread is None:
        return False

    # Avoid accidentally deleting a parent that has forked children.
    if "forked_from" in thread_cols:
        child = conn.execute(
            "SELECT id FROM threads WHERE forked_from=? LIMIT 1",
            (cid,),
        ).fetchone()
        if child is not None:
            raise RuntimeError(
                f"Conversation {cid} has a forked child; refusing to delete it."
            )

    turn_ids = []
    if table_exists(conn, "turns") and "thread_id" in columns(conn, "turns"):
        turn_ids = [
            row[0]
            for row in conn.execute(
                "SELECT id FROM turns WHERE thread_id=?",
                (cid,),
            ).fetchall()
        ]

    if turn_ids:
        delete_fk_children(conn, "turns", "id", turn_ids)

        # Known relationships from current log schemas; harmless when absent.
        for table, col in (
            ("turn_tools", "turn_id"),
            ("turn_fragments", "turn_id"),
            ("turn_search", "turn_id"),
            ("tool_instantiations", "turn_id"),
        ):
            if table_exists(conn, table) and col in columns(conn, table):
                placeholders = ",".join("?" for _ in turn_ids)
                conn.execute(
                    f'DELETE FROM "{table}" WHERE "{col}" IN ({placeholders})',
                    turn_ids,
                )

        placeholders = ",".join("?" for _ in turn_ids)
        conn.execute(
            f'DELETE FROM turns WHERE id IN ({placeholders})',
            turn_ids,
        )

    conn.execute("DELETE FROM threads WHERE id=?", (cid,))
    return True


def delete_legacy(conn, cid):
    if not table_exists(conn, "responses"):
        return False
    if "conversation_id" not in columns(conn, "responses"):
        return False

    response_ids = [
        row[0]
        for row in conn.execute(
            "SELECT id FROM responses WHERE conversation_id=?",
            (cid,),
        ).fetchall()
    ]

    if not response_ids:
        return False

    delete_fk_children(conn, "responses", "id", response_ids)

    for table, col in (
        ("prompt_attachments", "response_id"),
        ("prompt_fragments", "response_id"),
        ("system_fragments", "response_id"),
        ("tool_responses", "response_id"),
        ("tool_calls", "response_id"),
        ("tool_results", "response_id"),
    ):
        if table_exists(conn, table) and col in columns(conn, table):
            placeholders = ",".join("?" for _ in response_ids)
            conn.execute(
                f'DELETE FROM "{table}" WHERE "{col}" IN ({placeholders})',
                response_ids,
            )

    placeholders = ",".join("?" for _ in response_ids)
    conn.execute(
        f'DELETE FROM responses WHERE id IN ({placeholders})',
        response_ids,
    )

    if table_exists(conn, "conversations"):
        conv_cols = columns(conn, "conversations")
        if "id" in conv_cols:
            remaining = conn.execute(
                "SELECT 1 FROM responses WHERE conversation_id=? LIMIT 1",
                (cid,),
            ).fetchone()
            if remaining is None:
                conn.execute(
                    "DELETE FROM conversations WHERE id=?",
                    (cid,),
                )

    return True


def make_backup(db_path):
    backup_dir = os.path.expanduser(
        os.environ.get(
            "LLM_CONVERSATIONS_BACKUP_DIR",
            os.path.join(os.path.expanduser("~/.local/share"), "llm-conversations", "backups"),
        )
    )
    os.makedirs(backup_dir, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")

    candidate = os.path.join(backup_dir, f"logs-{stamp}.db")
    n = 2
    backup = candidate
    while os.path.exists(backup):
        backup = os.path.join(backup_dir, f"logs-{stamp}-{n}.db")
        n += 1

    subprocess.run(
        ["llm", "logs", "backup", backup],
        check=True,
    )
    return backup


try:
    db_path = get_db_path()

    print()
    print(f"Selected conversations: {len(cids)}")
    for cid in cids:
        print(f"  • {cid}")
    print()
    print(f"Database: {db_path}")
    print()
    print("A backup will be created before deletion.")
    answer = input("Delete the selected conversations? [y/N] ").strip().lower()

    if answer != "y":
        print("Cancelled.")
        raise SystemExit(0)

    backup = make_backup(db_path)

    conn = sqlite3.connect(db_path)
    deleted = 0

    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("BEGIN")

        for cid in cids:
            current = delete_thread(conn, cid)
            legacy = delete_legacy(conn, cid)
            if current or legacy:
                deleted += 1

        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    # Remove deleted conversations from the live fzf index.
    deleted_set = set(cids)
    if os.path.exists(index_path):
        with open(index_path, encoding="utf-8") as f:
            lines = f.readlines()
        with open(index_path, "w", encoding="utf-8") as f:
            for line in lines:
                cid = line.split("\t", 1)[0]
                if cid not in deleted_set:
                    f.write(line)

    print()
    print(f"Deleted {deleted} of {len(cids)} selected conversation(s).")
    print(f"Backup: {backup}")
    print()
    input("Press Enter to return to fzf...")

except subprocess.CalledProcessError as exc:
    print(f"Command failed: {exc}", file=sys.stderr)
    raise SystemExit(1)
except Exception as exc:
    print(f"Delete failed: {exc}", file=sys.stderr)
    raise SystemExit(1)
PY
chmod +x "$DELETE_SH"

# ---------------------------------------------------------------------------
# -c / --clear: delete every conversation and exit.
# The delete helper creates the backup and asks for confirmation.
# ---------------------------------------------------------------------------
if [[ "$CLEAR_ALL" == true ]]; then
    ALL_CIDS_FILE="$TMP_DIR/all-cids.txt"
    cut -f1 "$INDEX_TSV" > "$ALL_CIDS_FILE"

    echo
    echo "All $count conversation(s) are selected for deletion."
    echo "A database backup will be created first."
    echo

    mapfile -t ALL_CIDS < "$ALL_CIDS_FILE"
    "$DELETE_SH" "$INDEX_TSV" "${ALL_CIDS[@]}"
    exit 0
fi

# ---------------------------------------------------------------------------
# Extract helper for a single conversation's LAST response.
# Usage: extract.py JSON_FILE [OUTPUT_DIR]
# ---------------------------------------------------------------------------
cat > "$EXTRACT_SH" <<'PY'
#!/usr/bin/env python3
import json
import os
import re
import sys

if len(sys.argv) not in (2, 3):
    print("Usage: extract.py JSON_FILE [OUTPUT_DIR]", file=sys.stderr)
    raise SystemExit(2)

json_path = sys.argv[1]
out_dir = sys.argv[2] if len(sys.argv) == 3 else None

with open(json_path, encoding="utf-8") as f:
    data = json.load(f)

if isinstance(data, list):
    logs = data
elif isinstance(data, dict):
    logs = data.get("logs") or data.get("results") or []
else:
    logs = []

responses = []
for entry in logs:
    if not isinstance(entry, dict):
        continue
    text = entry.get("response") or entry.get("output") or ""
    if text:
        responses.append(str(text))

last_response = responses[-1] if responses else ""

# Supports ```python\n...``` and ```\n...```. Also tolerates CRLF.
blocks = re.findall(
    r"```([^\n`]*)\r?\n(.*?)```",
    last_response,
    flags=re.DOTALL,
)

if not blocks:
    print("No fenced code blocks found in the last answer.")
    raise SystemExit(0)

extensions = {
    "python": "py", "py": "py",
    "bash": "sh", "sh": "sh", "shell": "sh", "zsh": "sh", "fish": "fish",
    "javascript": "js", "js": "js",
    "typescript": "ts", "ts": "ts",
    "json": "json", "yaml": "yaml", "yml": "yml",
    "html": "html", "css": "css", "sql": "sql",
    "go": "go", "rust": "rs", "java": "java",
    "c": "c", "cpp": "cpp", "c++": "cpp",
    "markdown": "md", "md": "md", "xml": "xml",
}

if out_dir:
    os.makedirs(out_dir, exist_ok=True)

for i, (language, code) in enumerate(blocks, 1):
    language = language.strip().lower()
    safe = re.sub(r"[^a-z0-9_-]+", "", language) or "code"
    ext = extensions.get(language, "txt")

    print(f"{'=' * 72}\nCODE BLOCK {i} [{language or 'text'}]\n{'=' * 72}\n")

    if out_dir:
        filename = os.path.join(out_dir, f"{i:02d}-{safe}.{ext}")
        with open(filename, "w", encoding="utf-8") as f:
            f.write(code)
        print(f"Saved: {filename}\n")
    else:
        print(code, end="" if code.endswith("\n") else "\n")
        print()
PY
chmod +x "$EXTRACT_SH"

# ---------------------------------------------------------------------------
# Open selected conversation(s) in Glow.
# For multiple selections we create a temporary combined Markdown document.
# ---------------------------------------------------------------------------
view_selected() {
    local selected_file="$1"
    local count
    count="$(wc -l < "$selected_file" | tr -d ' ')"

    if [[ "$count" == "1" ]]; then
        local cid
        cid="$(cut -f1 < "$selected_file")"
        llm logs --cid "$cid" | glow -p -
        return
    fi

    local combined="$TMP_DIR/selected-conversations.md"
    : > "$combined"

    while IFS=$'\t' read -r cid date turns model name prompt; do
        [[ -n "$cid" ]] || continue

        {
            printf '# %s\n\n' "$name"
            printf '**Date:** %s  \n' "$date"
            printf '**Messages:** %s  \n' "$turns"
            printf '**Model:** %s\n\n' "$model"
            printf -- '---\n\n'
            llm logs --cid "$cid"
            printf '\n\n'
        } >> "$combined"
    done < "$selected_file"

    glow -p "$combined"
}

# ---------------------------------------------------------------------------
# Save selected conversation(s).
# ---------------------------------------------------------------------------
save_selected() {
    local selected_file="$1"
    local out_dir="$CONVERSATIONS_DIR"
    mkdir -p "$out_dir"

    while IFS=$'\t' read -r cid date turns model name prompt; do
        [[ -n "$cid" ]] || continue

        local safe_name safe_date outfile
        safe_name="$(python3 - "$name" <<'PY'
import re, sys
s = sys.argv[1].strip().lower()
s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
print(s[:80] or "conversation")
PY
)"

        safe_date="${date//[-: ]/_}"
        outfile="$out_dir/${safe_date}_${safe_name}.md"

        # Avoid accidental overwrite if two conversations have the same title/date.
        if [[ -e "$outfile" ]]; then
            n=2
            while [[ -e "${outfile%.md}-$n.md" ]]; do
                ((n++))
            done
            outfile="${outfile%.md}-$n.md"
        fi

        llm logs --cid "$cid" > "$outfile"
        echo "Saved: $outfile"
    done < "$selected_file"

    echo
    echo "Saved selected conversation(s) under ./llm-conversations/"
    read -r -p "Press Enter to continue..." _
}

# ---------------------------------------------------------------------------
# Extract code from the LAST answer for each selected conversation.
# ---------------------------------------------------------------------------
extract_selected() {
    local selected_file="$1"
    local count
    count="$(wc -l < "$selected_file" | tr -d ' ')"

    local i=0

    while IFS=$'\t' read -r cid date turns model name prompt; do
        [[ -n "$cid" ]] || continue
        ((i += 1))

        llm logs --cid "$cid" --json > "$TMP_DIR/selected-$i.json"

        echo
        printf '%s\n' '================================================================'
        echo "$name"
        printf '%s\n' '================================================================'
        "$EXTRACT_SH" "$TMP_DIR/selected-$i.json"
    done < "$selected_file"

    echo
    echo "Processed $count conversation(s)."
    read -r -p "Press Enter to continue..." _
}

# ---------------------------------------------------------------------------
# Save extracted code from each selected conversation's LAST answer.
# ---------------------------------------------------------------------------
save_code_selected() {
    local selected_file="$1"
    local root="$CODE_DIR"
    mkdir -p "$root"

    local i=0

    while IFS=$'\t' read -r cid date turns model name prompt; do
        [[ -n "$cid" ]] || continue
        ((i += 1))

        local safe_name out_dir
        safe_name="$(python3 - "$name" <<'PY'
import re, sys
s = sys.argv[1].strip().lower()
s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
print(s[:80] or "conversation")
PY
)"

        out_dir="$root/${date//[-: ]/_}_${safe_name}_${cid}"

        llm logs --cid "$cid" --json > "$TMP_DIR/selected-$i.json"

        echo
        echo "$name"
        "$EXTRACT_SH" "$TMP_DIR/selected-$i.json" "$out_dir" || true
    done < "$selected_file"

    echo
    echo "Code saved under ./$root/"
    read -r -p "Press Enter to continue..." _
}

# ---------------------------------------------------------------------------
# Action menu for one or more selected rows.
# ---------------------------------------------------------------------------
action_menu() {
    local selected_file="$1"
    local count
    count="$(wc -l < "$selected_file" | tr -d ' ')"

    while true; do
        clear
        echo
        if [[ "$count" == "1" ]]; then
            IFS=$'\t' read -r cid date turns model name prompt < "$selected_file"
            echo "$name"
            echo '============================================================'
            echo "Date:     $date"
            echo "Messages: $turns"
            echo "Model:    $model"
            echo "ID:       $cid"
        else
            echo "$count conversations selected"
            echo '============================================================'
            while IFS=$'\t' read -r cid date turns model name prompt; do
                [[ -n "$cid" ]] || continue
                echo "  • $name"
            done < "$selected_file"
        fi

        echo
        echo '[v] View whole conversation(s) with glow'
        echo '[s] Save whole conversation(s) as Markdown'
        echo '[e] Extract code blocks from last answer(s)'
        echo '[x] Extract and save code blocks'
        echo '[d] Delete selected conversation(s)'
        echo '[b] Back to conversation list'
        echo '[q] Quit'
        echo

        read -r -p 'Choose: ' choice

        case "$choice" in
            v|V)
                clear
                view_selected "$selected_file"
                ;;
            s|S)
                save_selected "$selected_file"
                ;;
            e|E)
                clear
                extract_selected "$selected_file"
                ;;
            x|X)
                clear
                save_code_selected "$selected_file"
                ;;
            d|D)
                mapfile -t selected_cids < <(cut -f1 "$selected_file")
                "$DELETE_SH" "$INDEX_TSV" "${selected_cids[@]}"
                return 1
                ;;
            b|B)
                return 1
                ;;
            q|Q)
                exit 0
                ;;
            *)
                echo 'Unknown option.'
                ;;
        esac
    done
}

# ---------------------------------------------------------------------------
# Main fzf browser. Multi-select is native: Tab marks rows.
# The preview always follows the row under the cursor.
# ---------------------------------------------------------------------------
while true; do
    if [[ ! -s "$INDEX_TSV" ]]; then
        clear
        echo 'No conversations remaining.'
        exit 0
    fi

    selected="$({
        cat "$INDEX_TSV"
    } | fzf \
        --ansi \
        --layout=reverse \
        --height=100% \
        --border \
        --multi \
        --delimiter=$'\t' \
        --with-nth='2..7' \
        --nth='2..7' \
        --track \
        --prompt='> ' \
        --pointer='▶' \
        --marker='✓' \
        --header='LLM conversations | Tab select | Ctrl-A all | Enter open | Ctrl-X delete | Ctrl-C quit' \
        --preview="$PREVIEW_SH {1}" \
        --preview-window="right:${FZF_PREVIEW_WIDTH}:wrap:border-left" \
        --preview-label=' WHOLE CONVERSATION ' \
        --preview-label-pos=2 \
        --bind='ctrl-u:preview-half-page-up' \
        --bind='ctrl-d:preview-half-page-down' \
        --bind='ctrl-f:preview-page-down' \
        --bind='ctrl-b:preview-page-up' \
        --bind="ctrl-x:execute($DELETE_SH \"$INDEX_TSV\" {+1})+reload(cat \"$INDEX_TSV\")" \
    )" || exit 0

    # fzf may theoretically return empty output.
    [[ -n "$selected" ]] || continue

    SELECTED_FILE="$TMP_DIR/selected.tsv"
    printf '%s\n' "$selected" > "$SELECTED_FILE"

    # Enter can now operate on one OR many rows.
    action_menu "$SELECTED_FILE" || true

done
