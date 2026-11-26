from __future__ import annotations

import curses
import textwrap

from .config import DEFAULT_GLOW_STYLE
from .core import ConversationSummary
from .rendering import StyledLine, StyledSegment, TextStyle, render_markdown
from .runtime import conversation_markdown


MIN_LIST_WIDTH = 20
MIN_PREVIEW_WIDTH = 24
DIVIDER_WIDTH = 1
STATUS_LINES = 2
RESIZE_STEP = 3


def clamp_list_width(
    requested: int,
    terminal_width: int,
    *,
    min_list_width: int = MIN_LIST_WIDTH,
    min_preview_width: int = MIN_PREVIEW_WIDTH,
) -> int:
    """Keep both panes usable while fitting the available terminal width."""
    if terminal_width <= DIVIDER_WIDTH + 1:
        return max(1, terminal_width - DIVIDER_WIDTH)

    usable_width = terminal_width - DIVIDER_WIDTH
    if usable_width < min_list_width + min_preview_width:
        # On narrow terminals, reduce both minimums proportionally.
        list_minimum = max(1, usable_width // 2)
        preview_minimum = max(1, usable_width - list_minimum)
    else:
        list_minimum = min_list_width
        preview_minimum = min_preview_width

    lower_bound = min(list_minimum, usable_width)
    upper_bound = max(lower_bound, usable_width - preview_minimum)
    return max(lower_bound, min(int(requested), upper_bound))


def _resize_delta_for_key(key: int) -> int | None:
    """Return the list-pane width change for a resize shortcut."""
    if key in (curses.KEY_LEFT, ord("[")):
        return -RESIZE_STEP
    if key in (curses.KEY_RIGHT, ord("]")):
        return RESIZE_STEP
    return None


class ResizableUI:
    """Curses browser with a mouse- and keyboard-resizable split view."""

    def __init__(
        self,
        summaries: list[ConversationSummary],
        *,
        status_message: str = "",
    ):
        self.summaries = summaries
        self.selected_indices: set[int] = set()
        self.current_index = 0
        self.list_width = 0
        self.list_scroll_offset = 0
        self.preview_scroll_offset = 0
        self.filter_query = ""
        self.search_mode = False
        self.search_before_edit = ""
        self.is_resizing = False
        self.stdscr: curses.window | None = None
        self.terminal_height = 0
        self.terminal_width = 0
        self.content_height = 0
        self.preview_cache: dict[str, str] = {}
        self.preview_lines: list[StyledLine] = []
        self.preview_cache_width = 0
        self.preview_cache_id = ""
        self.preview_render_cache: dict[tuple[str, int, str], list[StyledLine]] = {}
        self.status_message = status_message
        self.colors_available = False
        self.default_colors_available = False
        self.color_pair_cache: dict[tuple[int, int], int] = {}
        self.next_color_pair = 5  # Pairs 1–4 are reserved for the browser chrome.

    def run(self) -> tuple[str, list[str]] | None:
        """Run the browser and return the selected conversation IDs."""
        return curses.wrapper(self._main_loop)

    def _main_loop(self, stdscr: curses.window):
        self.stdscr = stdscr
        stdscr.keypad(True)
        stdscr.timeout(100)
        try:
            curses.curs_set(0)
        except curses.error:
            pass

        try:
            mouse_events = curses.ALL_MOUSE_EVENTS | getattr(
                curses, "REPORT_MOUSE_POSITION", 0
            )
            curses.mousemask(mouse_events)
            curses.mouseinterval(0)
        except curses.error:
            # Keyboard operation remains fully available on terminals without
            # mouse reporting support.
            pass

        self._initialize_colors()

        self._handle_terminal_resize(initial=True)
        self._refresh_preview()
        self._draw_screen()

        while True:
            key = stdscr.getch()
            if key == -1:
                continue

            if key == curses.KEY_RESIZE:
                self._handle_terminal_resize()
            elif key == curses.KEY_MOUSE:
                self._handle_mouse()
            elif self.search_mode:
                if self._handle_search_key(key):
                    return None
            elif key in (ord("q"), curses.KEY_EXIT, 27, 3):
                return None
            elif key == ord("?"):
                self._show_shortcuts()
            elif key == ord("/"):
                self.search_before_edit = self.filter_query
                self.search_mode = True
                self.status_message = "Type to filter; Enter applies, Esc cancels"
            elif key in (curses.KEY_UP, ord("k")):
                self._move_selection(-1)
            elif key in (curses.KEY_DOWN, ord("j")):
                self._move_selection(1)
            elif key == curses.KEY_PPAGE:
                self._move_selection(-max(1, self._list_rows() - 1))
            elif key == curses.KEY_NPAGE:
                self._move_selection(max(1, self._list_rows() - 1))
            elif key in (curses.KEY_BTAB,):
                self._toggle_selection(reverse=True)
            elif key in (9,):  # Tab
                self._toggle_selection()
            elif key == 1:  # Ctrl-A
                self._select_all_visible()
            elif key == 24:  # Ctrl-X
                ids = self._selected_ids(include_current=True)
                if ids:
                    return "ctrl-x", ids
            elif (resize_delta := _resize_delta_for_key(key)) is not None:
                self._resize_panes(resize_delta)
            elif key in (ord("\n"), ord("\r"), curses.KEY_ENTER):
                ids = self._selected_ids(include_current=True)
                if ids:
                    action = self._show_action_menu(len(ids))
                    if action == "q":
                        return None
                    if action != "b":
                        return action, ids
            elif key in (curses.KEY_BACKSPACE, 127, 8):
                self._toggle_selection(clear=True)
            elif key == 21:  # Ctrl-U
                self._scroll_preview(-max(1, self._preview_rows() // 2))
            elif key == 4:  # Ctrl-D
                self._scroll_preview(max(1, self._preview_rows() // 2))
            elif key == 6:  # Ctrl-F
                self._scroll_preview(max(1, self._preview_rows() - 1))
            elif key == 2:  # Ctrl-B
                self._scroll_preview(-max(1, self._preview_rows() - 1))

            self._draw_screen()

    def _initialize_colors(self) -> None:
        """Initialize browser colors and reserve pairs for pane chrome."""
        if not curses.has_colors():
            return
        try:
            curses.start_color()
            self.colors_available = True
            try:
                curses.use_default_colors()
                self.default_colors_available = True
            except curses.error:
                self.default_colors_available = False

            background = -1 if self.default_colors_available else curses.COLOR_BLACK
            if curses.COLOR_PAIRS > 1:
                curses.init_pair(1, curses.COLOR_CYAN, background)
            if curses.COLOR_PAIRS > 2:
                curses.init_pair(2, curses.COLOR_BLACK, curses.COLOR_CYAN)
            if curses.COLOR_PAIRS > 3:
                curses.init_pair(3, curses.COLOR_CYAN, background)
            if curses.COLOR_PAIRS > 4:
                curses.init_pair(4, curses.COLOR_YELLOW, background)
        except curses.error:
            self.colors_available = False

    def _style_attribute(self, style: TextStyle) -> int:
        """Translate Markdown style metadata into a curses attribute mask."""
        attr = curses.A_NORMAL
        if style.bold:
            attr |= curses.A_BOLD
        if style.dim:
            attr |= curses.A_DIM
        if style.italic:
            attr |= getattr(curses, "A_ITALIC", 0)
        if style.underline:
            attr |= curses.A_UNDERLINE
        if style.reverse:
            attr |= curses.A_REVERSE

        if not self.colors_available or (style.foreground is None and style.background is None):
            return attr

        color_count = max(0, getattr(curses, "COLORS", 0))

        def terminal_color(index: int | None, default: int) -> int:
            if index is None:
                return -1 if self.default_colors_available else default
            base = index % 8
            if index >= 8 and color_count >= 16:
                return base + 8
            return base

        foreground = terminal_color(style.foreground, curses.COLOR_WHITE)
        background = terminal_color(style.background, curses.COLOR_BLACK)
        if (style.foreground is not None and style.foreground >= 8 and color_count < 16):
            attr |= curses.A_BOLD
        key = (foreground, background)
        pair_id = self.color_pair_cache.get(key)
        if pair_id is None:
            if self.next_color_pair < getattr(curses, "COLOR_PAIRS", 0):
                pair_id = self.next_color_pair
                try:
                    curses.init_pair(pair_id, foreground, background)
                except curses.error:
                    return attr
                self.color_pair_cache[key] = pair_id
                self.next_color_pair += 1
            else:
                # Degrade gracefully on terminals with very few color pairs.
                pair_id = 4 if getattr(curses, "COLOR_PAIRS", 0) > 4 else 0
        if pair_id:
            attr |= curses.color_pair(pair_id)
        return attr

    def _handle_terminal_resize(self, *, initial: bool = False) -> None:
        if self.stdscr is None:
            return
        self.terminal_height, self.terminal_width = self.stdscr.getmaxyx()
        self.content_height = max(1, self.terminal_height - STATUS_LINES)

        if initial or not self.list_width:
            requested = round(self.terminal_width * 0.35)
        else:
            requested = self.list_width
        self.list_width = clamp_list_width(requested, self.terminal_width)
        self.preview_cache_width = 0
        self._keep_current_visible()
        self._refresh_preview()

    def _visible_indices(self) -> list[int]:
        query = self.filter_query.casefold().strip()
        if not query:
            return list(range(len(self.summaries)))
        return [
            index
            for index, summary in enumerate(self.summaries)
            if query in " ".join(
                (summary.name, summary.preview, summary.model, summary.date)
            ).casefold()
        ]

    def _move_selection(self, direction: int) -> None:
        visible = self._visible_indices()
        if not visible:
            self.current_index = 0
            return
        try:
            position = visible.index(self.current_index)
        except ValueError:
            position = 0
        position = max(0, min(len(visible) - 1, position + direction))
        self.current_index = visible[position]
        self.preview_scroll_offset = 0
        self._keep_current_visible()
        self._refresh_preview()

    def _keep_current_visible(self) -> None:
        visible = self._visible_indices()
        if not visible:
            self.list_scroll_offset = 0
            return
        try:
            position = visible.index(self.current_index)
        except ValueError:
            self.current_index = visible[0]
            position = 0
        rows = max(1, self._list_rows())
        if position < self.list_scroll_offset:
            self.list_scroll_offset = position
        elif position >= self.list_scroll_offset + rows:
            self.list_scroll_offset = position - rows + 1

    def _toggle_selection(self, *, reverse: bool = False, clear: bool = False) -> None:
        if clear:
            self.selected_indices.clear()
            return
        if self.current_index not in range(len(self.summaries)):
            return
        if self.current_index in self.selected_indices:
            self.selected_indices.remove(self.current_index)
        else:
            self.selected_indices.add(self.current_index)
        if reverse:
            self._move_selection(-1)

    def _select_all_visible(self) -> None:
        self.selected_indices.update(self._visible_indices())
        self.status_message = f"Selected {len(self.selected_indices)} conversation(s)"

    def _selected_ids(self, *, include_current: bool = False) -> list[str]:
        if self.selected_indices:
            return [
                summary.id
                for index, summary in enumerate(self.summaries)
                if index in self.selected_indices
            ]
        if (
            include_current
            and self.current_index in self._visible_indices()
            and self.current_index < len(self.summaries)
        ):
            return [self.summaries[self.current_index].id]
        return []

    def _resize_panes(self, delta: int) -> None:
        self.list_width = clamp_list_width(
            self.list_width + delta,
            self.terminal_width,
        )
        self.preview_cache_width = 0
        self._refresh_preview()

    def _handle_mouse(self) -> None:
        try:
            _, x, y, _, button_state = curses.getmouse()
        except curses.error:
            return

        pressed = button_state & getattr(curses, "BUTTON1_PRESSED", 0)
        released = button_state & getattr(curses, "BUTTON1_RELEASED", 0)
        moved = button_state & getattr(curses, "REPORT_MOUSE_POSITION", 0)
        divider_x = self.list_width

        if pressed and abs(x - divider_x) <= 1 and y < self.content_height:
            self.is_resizing = True
            self._set_divider_from_mouse(x)
            return

        if self.is_resizing:
            if pressed or moved or released:
                self._set_divider_from_mouse(x)
            if released:
                self.is_resizing = False
            return

        if pressed and y >= 2 and y < self.content_height:
            row = self.list_scroll_offset + (y - 2)
            visible = self._visible_indices()
            if 0 <= row < len(visible) and x < self.list_width:
                self.current_index = visible[row]
                self.preview_scroll_offset = 0
                self._keep_current_visible()
                self._refresh_preview()

    def _set_divider_from_mouse(self, x: int) -> None:
        self.list_width = clamp_list_width(x, self.terminal_width)
        self.preview_cache_width = 0
        self._refresh_preview()

    def _handle_search_key(self, key: int) -> bool:
        if key in (27,):
            self.filter_query = self.search_before_edit
            self.search_mode = False
            self.status_message = "Search cancelled"
            self._reset_current_after_filter()
        elif key in (ord("\n"), ord("\r"), curses.KEY_ENTER):
            self.search_mode = False
            self.status_message = (
                f"Filter: {self.filter_query}" if self.filter_query else "Filter cleared"
            )
            self._reset_current_after_filter()
        elif key in (curses.KEY_BACKSPACE, 127, 8):
            self.filter_query = self.filter_query[:-1]
            self._reset_current_after_filter()
        elif 32 <= key <= 0x10FFFF and key not in range(curses.KEY_MIN, curses.KEY_MAX):
            try:
                self.filter_query += chr(key)
                self._reset_current_after_filter()
            except (ValueError, UnicodeEncodeError):
                pass
        return False

    def _reset_current_after_filter(self) -> None:
        visible = self._visible_indices()
        if visible:
            self.current_index = visible[0]
        else:
            self.current_index = 0
        self.list_scroll_offset = 0
        self.preview_scroll_offset = 0
        self._refresh_preview()

    def _refresh_preview(self) -> None:
        visible = self._visible_indices()
        if not visible:
            self.preview_lines = [[StyledSegment("No conversations match this filter.", TextStyle(dim=True))]]
            self.preview_cache_id = ""
            return
        if not self.summaries or self.current_index >= len(self.summaries):
            self.preview_lines = [[StyledSegment("No conversations to preview.", TextStyle(dim=True))]]
            self.preview_cache_id = ""
            return

        summary = self.summaries[self.current_index]
        if summary.id not in self.preview_cache:
            try:
                self.preview_cache[summary.id] = conversation_markdown(summary.id)
            except Exception as exc:  # Keep the browser usable if one preview fails.
                self.preview_cache[summary.id] = f"Preview unavailable: {exc}"

        width = max(8, self.terminal_width - self.list_width - DIVIDER_WIDTH - 2)
        cache_key = (summary.id, width, DEFAULT_GLOW_STYLE)
        if (
            self.preview_cache_width != width
            or self.preview_cache_id != summary.id
            or not self.preview_lines
        ):
            if cache_key not in self.preview_render_cache:
                self.preview_render_cache[cache_key] = render_markdown(
                    self.preview_cache[summary.id],
                    width,
                    DEFAULT_GLOW_STYLE,
                )
            self.preview_lines = self.preview_render_cache[cache_key]
            self.preview_cache_width = width
            self.preview_cache_id = summary.id
        self.preview_scroll_offset = min(
            self.preview_scroll_offset,
            max(0, len(self.preview_lines) - self._preview_rows()),
        )

    @staticmethod
    def _wrap_preview(markdown: str, width: int) -> list[str]:
        lines: list[str] = []
        for raw_line in markdown.expandtabs(4).splitlines():
            # Strip terminal control characters from content before drawing.
            line = "".join(char for char in raw_line if char >= " " or char == "\t")
            if not line:
                lines.append("")
                continue
            wrapped = textwrap.wrap(
                line,
                width=max(8, width),
                replace_whitespace=False,
                drop_whitespace=True,
                break_long_words=True,
                break_on_hyphens=False,
            )
            lines.extend(wrapped or [""])
        return lines or ["(Empty conversation)"]

    def _scroll_preview(self, amount: int) -> None:
        maximum = max(0, len(self.preview_lines) - self._preview_rows())
        self.preview_scroll_offset = max(
            0,
            min(maximum, self.preview_scroll_offset + amount),
        )

    def _list_rows(self) -> int:
        return max(1, self.content_height - 3)

    def _preview_rows(self) -> int:
        return max(1, self.content_height - 3)

    def _draw_screen(self) -> None:
        if self.stdscr is None:
            return
        height, width = self.stdscr.getmaxyx()
        if height <= 0 or width <= 0:
            return

        self.terminal_height, self.terminal_width = height, width
        self.content_height = max(1, height - STATUS_LINES)
        self.list_width = clamp_list_width(self.list_width or round(width * 0.35), width)
        divider_x = min(width - 1, self.list_width)
        preview_x = min(width, divider_x + 1)
        preview_width = max(0, width - preview_x)

        self.stdscr.erase()
        self._draw_pane_headers(divider_x, preview_x, preview_width)
        self._draw_conversation_list(divider_x)
        self._draw_preview(preview_x, preview_width)
        self._draw_divider(divider_x)
        self._draw_status(width, height)
        try:
            self.stdscr.refresh()
        except curses.error:
            pass

    def _draw_pane_headers(self, divider_x: int, preview_x: int, preview_width: int) -> None:
        assert self.stdscr is not None
        visible = self._visible_indices()
        title = f" Conversations ({len(visible)}/{len(self.summaries)}) "
        header_attr = curses.A_BOLD
        if self.colors_available and curses.COLOR_PAIRS > 1:
            header_attr |= curses.color_pair(1)
        else:
            header_attr |= curses.A_REVERSE
        self._safe_addstr(0, 0, title, header_attr, max(0, divider_x))
        if preview_width > 0:
            label = " Preview "
            self._safe_addstr(
                0,
                preview_x,
                label,
                header_attr,
                preview_width,
            )
        if self.content_height > 1:
            self._safe_hline(1, 0, curses.ACS_HLINE, self.terminal_width)

    def _draw_conversation_list(self, divider_x: int) -> None:
        assert self.stdscr is not None
        visible = self._visible_indices()
        rows = self._list_rows()
        available_width = max(0, divider_x - 1)
        for row in range(rows):
            position = self.list_scroll_offset + row
            if position >= len(visible):
                break
            summary_index = visible[position]
            summary = self.summaries[summary_index]
            selected = summary_index in self.selected_indices
            marker = "✓" if selected else " "
            line = (
                f"{marker} {summary.date[:16]:<16} "
                f"{summary.messages:>3}m {summary.model[:12]}  {summary.preview}"
            )
            attr = curses.A_NORMAL
            if summary_index == self.current_index:
                attr = curses.A_BOLD
                if self.colors_available and curses.COLOR_PAIRS > 2:
                    attr |= curses.color_pair(2)
                else:
                    attr |= curses.A_REVERSE
            elif selected:
                attr = curses.A_BOLD
                if self.colors_available and curses.COLOR_PAIRS > 4:
                    attr |= curses.color_pair(4)
            self._safe_addstr(2 + row, 0, line, attr, available_width)

        if not visible and rows > 0:
            message = "No matches. Press / to edit the filter."
            self._safe_addstr(2, 1, message, curses.A_DIM, available_width)

    def _draw_preview(self, preview_x: int, preview_width: int) -> None:
        if preview_width <= 0 or self.stdscr is None:
            return
        if self.preview_cache_width != max(
            8, self.terminal_width - self.list_width - DIVIDER_WIDTH - 2
        ):
            self._refresh_preview()

        rows = self._preview_rows()
        for row in range(rows):
            line_index = self.preview_scroll_offset + row
            if line_index >= len(self.preview_lines):
                break
            x = preview_x
            remaining = preview_width
            for segment in self.preview_lines[line_index]:
                if not segment.text or remaining <= 0:
                    continue
                self._safe_addstr(
                    2 + row,
                    x,
                    segment.text,
                    self._style_attribute(segment.style),
                    remaining,
                )
                # Curses positions text in terminal columns. For most Markdown
                # text len() is an adequate clipping estimate; the safe writer
                # also prevents writes beyond the pane's right edge.
                used = min(remaining, len(segment.text))
                x += used
                remaining -= used

    def _draw_divider(self, divider_x: int) -> None:
        assert self.stdscr is not None
        if not 0 <= divider_x < self.terminal_width:
            return
        attr = curses.A_BOLD
        if self.colors_available and curses.COLOR_PAIRS > 3:
            attr |= curses.color_pair(3)
        else:
            attr |= curses.A_REVERSE
        for y in range(self.content_height):
            try:
                self.stdscr.addch(y, divider_x, curses.ACS_VLINE, attr)
            except curses.error:
                pass

    def _draw_status(self, width: int, height: int) -> None:
        assert self.stdscr is not None
        if height < 1:
            return
        status_y = height - 2
        hint_y = height - 1
        query = f"Filter: {self.filter_query}" if self.filter_query else "Filter: none"
        if self.search_mode:
            query = f"Search: {self.filter_query}_"
        status = (
            f" {query} | Selected: {len(self.selected_indices)}"
            f" | {self.status_message}"
        )
        status_attr = curses.A_NORMAL
        if self.colors_available and curses.COLOR_PAIRS > 4:
            status_attr |= curses.color_pair(4)
        self._safe_addstr(status_y, 0, status, status_attr, width)
        hint = " ? Shortcuts  |  Drag divider or ← / → resize  |  / Search  |  Enter Actions  |  q Quit "
        hint_attr = curses.A_BOLD
        if self.colors_available and curses.COLOR_PAIRS > 2:
            hint_attr |= curses.color_pair(2)
        else:
            hint_attr |= curses.A_REVERSE
        self._safe_addstr(hint_y, 0, hint, hint_attr, width)

    def _show_action_menu(self, selected_count: int) -> str:
        """Show an action picker over the browser and return the chosen key."""
        if self.stdscr is None:
            return "b"

        choices = [
            ("v", "View conversation(s) with Glow"),
            ("s", "Save conversation(s) as Markdown"),
            ("e", "Extract code blocks from last answers"),
            ("x", "Extract and save code blocks"),
            ("d", "Delete selected conversation(s)"),
            ("b", "Back to conversation browser"),
            ("q", "Quit"),
        ]
        height, width = self.stdscr.getmaxyx()
        if height < 8 or width < 24:
            return "b"

        box_width = min(
            width - 2,
            max(42, min(76, max(len(label) + 9 for _, label in choices) + 4)),
        )
        box_height = min(height - 2, len(choices) + 5)
        start_x = max(0, (width - box_width) // 2)
        start_y = max(0, (height - box_height) // 2)
        visible_rows = max(1, box_height - 5)
        selected = 0

        try:
            window = curses.newwin(box_height, box_width, start_y, start_x)
            window.keypad(True)
            while True:
                first_visible = max(
                    0,
                    min(selected - visible_rows + 1, len(choices) - visible_rows),
                )
                window.erase()
                window.border()
                title_attr = curses.A_BOLD
                if self.colors_available and curses.COLOR_PAIRS > 1:
                    title_attr |= curses.color_pair(1)
                else:
                    title_attr |= curses.A_REVERSE
                try:
                    window.addnstr(1, 2, "ACTIONS", box_width - 4, title_attr)
                    window.addnstr(
                        2,
                        2,
                        f"{selected_count} conversation(s) selected",
                        box_width - 4,
                        curses.A_DIM,
                    )
                except curses.error:
                    pass

                for row in range(visible_rows):
                    choice_index = first_visible + row
                    if choice_index >= len(choices):
                        break
                    key_label, description = choices[choice_index]
                    attr = curses.A_NORMAL
                    if choice_index == selected:
                        attr = curses.A_BOLD | curses.A_REVERSE
                        if self.colors_available and curses.COLOR_PAIRS > 2:
                            attr |= curses.color_pair(2)
                    text = f" [{key_label}]  {description}"
                    try:
                        window.addnstr(3 + row, 2, text, box_width - 4, attr)
                    except curses.error:
                        pass

                footer = "↑/↓ move  Enter choose  key shortcut  Esc back"
                try:
                    window.addnstr(
                        box_height - 2,
                        2,
                        footer,
                        box_width - 4,
                        curses.A_DIM,
                    )
                    window.refresh()
                except curses.error:
                    pass

                key = window.getch()
                if key in (curses.KEY_UP, ord("k")):
                    selected = (selected - 1) % len(choices)
                elif key in (curses.KEY_DOWN, ord("j")):
                    selected = (selected + 1) % len(choices)
                elif key in (ord("\n"), ord("\r"), curses.KEY_ENTER):
                    return choices[selected][0]
                elif key in (27,):
                    return "b"
                elif key in (
                    ord("v"), ord("s"), ord("e"), ord("x"),
                    ord("d"), ord("b"), ord("q"),
                ):
                    return chr(key)
                elif key == curses.KEY_MOUSE:
                    try:
                        _, mouse_x, mouse_y, _, button_state = curses.getmouse()
                    except curses.error:
                        continue
                    if button_state & getattr(curses, "BUTTON1_PRESSED", 0):
                        row = mouse_y - start_y - 3
                        choice_index = first_visible + row
                        inside_menu = (
                            start_x + 2 <= mouse_x < start_x + box_width - 2
                            and 0 <= row < visible_rows
                            and choice_index < len(choices)
                        )
                        if inside_menu:
                            selected = choice_index
                            return choices[selected][0]
        except curses.error:
            return "b"
        finally:
            self.stdscr.touchwin()
            self._draw_screen()

    def _show_shortcuts(self) -> None:
        if self.stdscr is None:
            return
        height, width = self.stdscr.getmaxyx()
        lines = [
            "KEYBOARD SHORTCUTS",
            "",
            "Navigation",
            "  Up / Down, j / k       Move through conversations",
            "  Page Up / Page Down    Move the list by one page",
            "  /                      Search/filter; Enter applies, Esc cancels",
            "  Tab / Shift-Tab        Toggle selection / toggle and move up",
            "  Ctrl-A / Backspace     Select all matching / clear selections",
            "",
            "Panes and preview",
            "  Drag the vertical divider with the mouse to resize the panes",
            "  [ / Left  shrink left pane; preview grows",
            "  ] / Right grow left pane; preview shrinks",
            "  Ctrl-U/D half-page | Ctrl-B/F full-page preview scroll",
            "",
            "Actions",
            "  Enter opens the in-browser Actions popup",
            "  v view, s save, e extract, x extract+save, d delete",
            "  b back to browser, q quit | Ctrl-X delete selected/current",
            "  q / Esc / Ctrl-C       Quit browser",
            "",
            "Press any key to close this help.",
        ]
        box_width = min(width - 2, max(36, min(76, max(map(len, lines)) + 4)))
        box_height = min(height - 2, len(lines) + 2)
        if box_width < 1 or box_height < 1:
            return
        start_x = max(0, (width - box_width) // 2)
        start_y = max(0, (height - box_height) // 2)
        try:
            window = curses.newwin(box_height, box_width, start_y, start_x)
            window.keypad(True)
            window.border()
            for index, line in enumerate(lines[: box_height - 2], start=1):
                attr = curses.A_BOLD if index == 1 else curses.A_NORMAL
                try:
                    window.addnstr(index, 2, line, max(0, box_width - 4), attr)
                except curses.error:
                    pass
            window.refresh()
            window.getch()
        except curses.error:
            pass
        self.stdscr.touchwin()
        self._draw_screen()

    def _safe_addstr(self, y: int, x: int, value: str, attr: int, max_width: int) -> None:
        if self.stdscr is None or max_width <= 0:
            return
        try:
            self.stdscr.addnstr(y, x, value, max_width, attr)
        except curses.error:
            # addnstr can fail at the lower-right terminal cell on some curses
            # implementations; that cell is not needed for the interface.
            pass

    def _safe_hline(self, y: int, x: int, character: int, length: int) -> None:
        if self.stdscr is None or length <= 0:
            return
        try:
            self.stdscr.hline(y, x, character, length)
        except curses.error:
            pass
