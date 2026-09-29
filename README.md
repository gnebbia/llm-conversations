# llm-conversations

An interactive terminal browser for the
[llm](https://github.com/simonw/llm) tool conversation logs.

It adds an `llm conversations` command using `fzf` for navigation and
multi-selection and `glow` for Markdown rendering.

NOTE: This plugin also has a similar companion bash script
`llm-conversations-bash-script.sh` which does exactly the same thing
in case for any reason you do not want to install an llm plugin.

## Features

- Browse conversations in a compact list
- Search with `fzf`
- Live Glow-rendered preview of the conversation under the cursor
- Browse the complete conversation with Glow
- Save complete conversations as Markdown
- Extract code blocks from the last answer
- Save extracted code blocks as individual files
- Multi-select conversations with `Tab`
- Bulk save, extract and delete
- Delete conversations with a database backup first
- `-s` for a compact non-interactive list
- `-c` for clearing all conversations
- `-h` for command help

## Requirements

Python 3.10 or newer, Simon Willison's `llm`, `fzf` and `glow`.

The plugin itself is Python-only. `fzf` and `glow` are external terminal
programs used by the interactive UI.

## Installation on Arch Linux

Install the terminal dependencies:

```bash
sudo pacman -Syu
sudo pacman -S fzf glow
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
tar -xzf llm-conversations-0.1.0.tar.gz
cd llm-conversations-0.1.0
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

| Key | Action |
|---|---|
| `↑` / `↓` | Move through conversations |
| Type | Search/filter |
| `Tab` | Select/unselect conversation |
| `Shift-Tab` | Reverse selection |
| `Ctrl-A` | Select all visible conversations |
| `Enter` | Open actions for selected conversations |
| `Ctrl-X` | Delete selected conversations |
| `Ctrl-C` | Quit |

The preview always follows the conversation currently under the cursor, even when several conversations are selected.

### Preview scrolling

| Key | Action |
|---|---|
| `Ctrl-U` | Scroll preview up |
| `Ctrl-D` | Scroll preview down |
| `Ctrl-F` | Page down |
| `Ctrl-B` | Page up |

### Action menu

After pressing `Enter`:

| Key | Action |
|---|---|
| `v` | View selected conversation(s) with Glow |
| `s` | Save selected conversation(s) as Markdown |
| `e` | Extract code from selected last answers |
| `x` | Extract and save code blocks |
| `d` | Delete selected conversation(s) |
| `b` | Return to browser |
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
- fzf preview layout
- fzf height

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

