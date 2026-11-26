# llm-conversations

An interactive terminal browser for the
[llm](https://github.com/simonw/llm) tool conversation logs.

It adds an `llm conversations` command with a curses-based split-pane browser.
The conversation list and Markdown preview sit side by side; drag the divider
with the mouse or use the keyboard to resize either pane.

A companion `llm-conversations-bash-script.sh` is also included. It retains
the original fzf-based browser and is useful as a standalone shell alternative;
the resizable mouse divider described below belongs to the Python plugin UI.

## Features

- Browse conversations in a compact list
- Search/filter conversations in the browser
- Live Markdown preview of the conversation under the cursor, rendered with Glow
  formatting and terminal colors
- Browse the complete conversation with Glow
- Save complete conversations as Markdown
- Extract code blocks from the last answer
- Save extracted code blocks as individual files
- Multi-select conversations with `Tab`
- In-browser action popup for viewing, saving, extracting, and deleting conversations
- Bulk save, extract and delete
- Delete conversations with a database backup first
- `-s` for a compact non-interactive list
- `-c` for clearing all conversations
- `-h` for command help

## Requirements

Python 3.10 or newer, Simon Willison's `llm`, and `glow`. The Python browser
uses the standard-library `curses` module; `glow` renders the live preview and
is also used when opening a full conversation. ANSI colors and text styles from
Glow are preserved inside the preview pane. When Glow is unavailable, the
browser falls back to a built-in renderer for common Markdown elements. The
optional Bash companion additionally requires `fzf`.

## Installation on Arch Linux

Install the terminal dependencies:

```bash
sudo pacman -Syu
sudo pacman -S glow
# Optional, only for the companion Bash script:
sudo pacman -S fzf
```

Install LLM itself in the environment you normally use for it. For example, with `pipx`:

```bash
pipx install llm
```

Then install this plugin from the extracted project directory:

```bash
cd llm-conversations
llm install .
```

For development, use editable installation:

```bash
llm install -e .
```

To verify that LLM loaded the plugin:

```bash
llm plugins
```

The command should list `llm-conversations` with the `register_commands` hook.

You can also confirm the command is registered:

```bash
llm conversations -h
```

## Installing from the provided tar.gz

Extract the archive first:

```bash
tar -xzf llm-conversations-0.1.2.tar.gz
cd llm-conversations-0.1.2
```

Then install it into the same environment as LLM:

```bash
llm install .
```

LLM's `install` command is a wrapper around package installation and supports installing local projects as well as editable local projects. See the [LLM plugin installation documentation](https://llm.datasette.io/en/stable/plugins/installing-plugins.html).

## Usage

Start the interactive browser:

```bash
llm conversations
```

Print the compact conversation list and exit:

```bash
llm conversations -s
```

Delete every conversation after creating a backup and asking for confirmation:

```bash
llm conversations -c
```

Skip the confirmation prompt for `-c`:

```bash
llm conversations -c -y
```

Show command help:

```bash
llm conversations -h
```

The command is registered using LLM's documented `register_commands(cli)` plugin hook, which makes it appear in `llm --help` and available as `llm conversations`. See the [LLM plugin hooks documentation](https://llm.datasette.io/en/stable/plugins/plugin-hooks.html).

## Interactive controls

### Conversation browser

The browser has a conversation list on the left and a live Markdown preview on
the right. Drag the vertical divider with the mouse to resize the two panes.
The divider can also be resized from the keyboard. The bottom status area
always shows `? Shortcuts`; press `?` at any time in the browser to open the
complete shortcut reference.

The preview pane uses the configured Glow style (default: `dark`) and keeps
headings, lists, tables, code fences, inline emphasis, and syntax colors. Set
`LLM_CONVERSATIONS_GLOW_STYLE` to another Glow style name to change its theme.

| Key | Action |
|---|---|
| `↑` / `↓` or `j` / `k` | Move through conversations |
| `Page Up` / `Page Down` | Move the list by one page |
| `/` | Search/filter conversations; `Enter` applies and `Esc` cancels |
| `Tab` | Select/unselect the current conversation |
| `Shift-Tab` | Toggle selection and move to the previous conversation |
| `Ctrl-A` | Select all conversations matching the filter |
| `Backspace` | Clear all selections |
| `Enter` | Open an Actions popup over the browser for selected/current conversations |
| `Ctrl-X` | Delete selected/current conversations |
| `[` / `←` | Shrink the left/list pane; preview grows |
| `]` / `→` | Grow the left/list pane; preview shrinks |
| Mouse drag | Drag the vertical divider to resize both panes |
| `?` | Show all keyboard shortcuts |
| `q` / `Esc` / `Ctrl-C` | Quit the browser |

### Preview scrolling

| Key | Action |
|---|---|
| `Ctrl-U` / `Ctrl-D` | Scroll preview half a page up / down |
| `Ctrl-B` / `Ctrl-F` | Scroll preview one page up / down |

### Actions popup

Pressing `Enter` opens a centered action popup over the browser without first
returning to the shell. Use `↑` / `↓` and `Enter` to choose an action, or press
its letter directly. `Esc` or `b` closes the popup and returns to the browser;
`q` quits.

| Key | Action |
|---|---|
| `v` | View selected conversation(s) with Glow |
| `s` | Save selected conversation(s) as Markdown |
| `e` | Extract code blocks from selected last answers |
| `x` | Extract and save code blocks |
| `d` | Delete selected conversation(s) |
| `b` / `Esc` | Close the popup and return to browser |
| `q` | Quit |

## Saved conversations

Saved Markdown conversations go to:

```text
$XDG_DATA_HOME/llm-conversations/conversations/
```

When `XDG_DATA_HOME` is not set, the default is:

```text
~/.local/share/llm-conversations/conversations/
```

Each saved conversation is a separate Markdown file and can be opened directly with Glow:

```bash
glow ~/.local/share/llm-conversations/conversations/example.md
```

## Extracted code

Code extracted from the last answer is stored under:

```text
$XDG_DATA_HOME/llm-conversations/code/
```

A separate directory is created for each conversation. File extensions are inferred from Markdown fence language tags where practical.

## Backups

Before a destructive deletion, the plugin creates a SQLite backup under:

```text
$XDG_DATA_HOME/llm-conversations/backups/
```

The default location is therefore:

```text
~/.local/share/llm-conversations/backups/
```

The paths can be overridden with environment variables:

```bash
export LLM_CONVERSATIONS_BACKUP_DIR=/some/path/backups
export LLM_CONVERSATIONS_EXPORT_DIR=/some/path/conversations
export LLM_CONVERSATIONS_CODE_DIR=/some/path/code
```

`XDG_DATA_HOME` can also be used to move the whole application data directory:

```bash
export XDG_DATA_HOME=/some/path
```

## Configuration

The project deliberately keeps configuration small and code-based. Defaults
are defined near the top of `config.py` rather than requiring a separate
config file.

Current settings include:

- application data location
- backup directory
- Markdown export directory
- extracted-code directory
- Glow style
- initial split ratio (35% list / 65% preview)

The data directories use the XDG data directory convention by default.

## How the plugin uses LLM's logs

Conversation summaries are obtained from:

```bash
llm logs -n 0 --json
```

The plugin uses that information only to construct the compact browser
index. When a conversation needs to be displayed or saved, it asks LLM
for the actual conversation using:

```bash
llm logs --cid CONVERSATION_ID
```

This keeps the UI independent of LLM's internal rendering implementation
while still using LLM's own log output for the complete conversation.

LLM documents `--cid/--conversation` as the way to retrieve
logs for a specific conversation. See the [LLM logging
documentation](https://llm.datasette.io/en/latest/logging.html).

## Deletion behavior

Current versions of LLM use a content-addressed message store with
`threads`, `turns`, `messages` and `parts`. Messages can be shared
between threads, especially when conversations are forked. LLM's
own documentation notes that it does not currently delete shared
message rows when a conversation is removed. See the [LLM logging
documentation](https://llm.datasette.io/en/latest/logging.html).

This plugin follows the same principle: it removes the selected thread/turn
records and legacy response records, but does not delete shared message
and part rows.

A database backup is made immediately before the destructive operation.



## License

This project is distributed under the GNU General Public License, version 3
(GPL-3.0-only). See [LICENSE](LICENSE) for the complete license text.
