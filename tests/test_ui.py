from llm_conversations.core import ConversationSummary
from llm_conversations.ui import ResizableUI, clamp_list_width, _resize_delta_for_key


def test_clamp_list_width_keeps_both_panes_within_terminal():
    assert clamp_list_width(35, 100) == 35
    assert clamp_list_width(5, 100) == 20
    assert clamp_list_width(95, 100) == 75


def test_clamp_list_width_adapts_to_narrow_terminal():
    width = clamp_list_width(100, 40)
    assert width >= 1
    assert width < 40
    assert width + 1 < 40  # A visible preview pane remains.


def test_preview_wraps_long_lines_and_preserves_blank_lines():
    rendered = ResizableUI._wrap_preview("first line\n\n" + "x" * 25, 10)
    assert rendered[0] == "first line"[:10]
    assert "" in rendered
    assert all(len(line) <= 10 for line in rendered)


def _summary(conversation_id: str, name: str) -> ConversationSummary:
    return ConversationSummary(
        id=conversation_id,
        name=name,
        preview=name,
        model="test-model",
        messages=1,
        timestamp="2026-01-01T00:00:00+00:00",
        date="2026-01-01 00:00",
        last_response="answer",
    )


def test_keyboard_resize_and_filter_select_correct_conversation(monkeypatch):
    monkeypatch.setattr(
        "llm_conversations.ui.conversation_markdown",
        lambda conversation_id: f"# {conversation_id}\npreview",
    )
    browser = ResizableUI([_summary("alpha", "Alpha"), _summary("beta", "Beta")])
    browser.terminal_width = 100
    browser.content_height = 20
    browser.list_width = 35

    browser._resize_panes(-3)
    assert browser.list_width == 32

    browser.filter_query = "beta"
    browser._reset_current_after_filter()
    assert browser.current_index == 1
    assert browser._selected_ids(include_current=True) == ["beta"]

    browser.filter_query = "no match"
    browser._reset_current_after_filter()
    assert browser._selected_ids(include_current=True) == []


def test_mouse_drag_resizes_the_divider(monkeypatch):
    import curses

    browser = ResizableUI([])
    browser.terminal_width = 100
    browser.content_height = 30
    browser.list_width = 35

    monkeypatch.setattr(
        curses,
        "getmouse",
        lambda: (0, 35, 5, 0, curses.BUTTON1_PRESSED),
    )
    browser._handle_mouse()
    assert browser.is_resizing is True
    assert browser.list_width == 35

    monkeypatch.setattr(
        curses,
        "getmouse",
        lambda: (
            0,
            52,
            5,
            0,
            curses.BUTTON1_PRESSED | curses.REPORT_MOUSE_POSITION,
        ),
    )
    browser._handle_mouse()
    assert browser.list_width == 52

    monkeypatch.setattr(
        curses,
        "getmouse",
        lambda: (0, 52, 5, 0, curses.BUTTON1_RELEASED),
    )
    browser._handle_mouse()
    assert browser.is_resizing is False


def test_ansi_markdown_colors_and_emphasis_are_parsed():
    from llm_conversations.rendering import parse_ansi

    lines = parse_ansi("\x1b[1;38;5;39mHeading\x1b[0m\n\x1b[3mItalic\x1b[23m")

    assert lines[0][0].text == "Heading"
    assert lines[0][0].style.bold is True
    assert lines[0][0].style.foreground is not None
    assert lines[1][0].text == "Italic"
    assert lines[1][0].style.italic is True


def test_fallback_markdown_formats_headings_lists_inline_code_and_fences():
    from llm_conversations.rendering import _fallback_markdown

    lines = _fallback_markdown(
        "# Title\n\nA **bold** word and `inline` code.\n\n- first item\n\n```python\nprint('hello')\n```",
        50,
    )
    rendered = [[segment.text for segment in line] for line in lines]
    flat = [part for line in rendered for part in line]

    assert any("Title" in part for part in flat)
    assert any("bold" in part for part in flat)
    assert any("inline" in part for part in flat)
    assert any("first item" in part for part in flat)
    assert any("python" in part for part in flat)
    assert any("print('hello')" in part for part in flat)


def test_glow_renderer_forces_ansi_and_uses_markdown_width(monkeypatch):
    import subprocess
    from llm_conversations import rendering

    captured = {}

    def fake_run(command, **kwargs):
        captured["command"] = command
        captured["env"] = kwargs["env"]
        captured["width"] = kwargs["args"] if "args" in kwargs else None
        return subprocess.CompletedProcess(command, 0, "\x1b[1;36mTitle\x1b[0m\n", "")

    monkeypatch.setattr(rendering.shutil, "which", lambda name: "/usr/bin/glow")
    monkeypatch.setattr(rendering.subprocess, "run", fake_run)

    lines = rendering.render_markdown("# Title", 42, "dark")

    assert captured["command"] == ["/usr/bin/glow", "-s", "dark", "-w", "42", "-"]
    assert captured["env"]["CLICOLOR_FORCE"] == "1"
    assert captured["env"]["FORCE_COLOR"] == "1"
    assert "NO_COLOR" not in captured["env"]
    assert lines[0][0].text == "Title"
    assert lines[0][0].style.bold is True


def test_plain_glow_pipe_output_uses_colored_markdown_fallback(monkeypatch):
    import subprocess
    from llm_conversations import rendering

    monkeypatch.setattr(rendering.shutil, "which", lambda name: "/usr/bin/glow")
    monkeypatch.setattr(
        rendering.subprocess,
        "run",
        lambda command, **kwargs: subprocess.CompletedProcess(command, 0, "Title\nplain text\n", ""),
    )

    lines = rendering.render_markdown("# Title\n\nplain text", 40)
    title = next(segment for line in lines for segment in line if "Title" in segment.text)

    assert title.style.bold is True
    assert title.style.foreground is not None


def test_control_sequences_are_removed_from_markdown_content(monkeypatch):
    from llm_conversations import rendering

    monkeypatch.setattr(rendering.shutil, "which", lambda name: None)
    lines = rendering.render_markdown("# Title\x1b[31m\x1b]0;bad title\x07\nVisible", 40)
    rendered = "\n".join(segment.text for line in lines for segment in line)

    assert "\x1b" not in rendered
    assert "bad title" not in rendered
    assert "Title" in rendered
    assert "Visible" in rendered


def test_left_and_right_resize_shortcuts_have_reversed_intuitive_direction():
    import curses

    assert _resize_delta_for_key(curses.KEY_LEFT) == -3
    assert _resize_delta_for_key(ord("[")) == -3
    assert _resize_delta_for_key(curses.KEY_RIGHT) == 3
    assert _resize_delta_for_key(ord("]")) == 3
    assert _resize_delta_for_key(ord("x")) is None


def test_action_popup_accepts_direct_shortcut_and_redraws_browser(monkeypatch):
    import curses

    class FakeScreen:
        def getmaxyx(self):
            return 24, 80

        def touchwin(self):
            self.touched = True

    class FakeWindow:
        def __init__(self):
            self.keys = iter([ord("s")])
            self.drawn = []

        def keypad(self, enabled):
            self.keypad_enabled = enabled

        def erase(self):
            pass

        def border(self):
            pass

        def addnstr(self, *args):
            self.drawn.append(args)

        def refresh(self):
            pass

        def getch(self):
            return next(self.keys)

    screen = FakeScreen()
    window = FakeWindow()
    browser = ResizableUI([_summary("alpha", "Alpha")])
    browser.stdscr = screen
    redraws = []
    browser._draw_screen = lambda: redraws.append(True)
    monkeypatch.setattr(curses, "newwin", lambda *args: window)

    assert browser._show_action_menu(2) == "s"
    assert redraws == [True]
    assert screen.touched is True
    assert any("ACTIONS" in call[2] for call in window.drawn)


def test_action_popup_keyboard_navigation_selects_highlighted_action(monkeypatch):
    import curses

    class FakeScreen:
        def getmaxyx(self):
            return 24, 80

        def touchwin(self):
            pass

    class FakeWindow:
        def __init__(self):
            self.keys = iter([curses.KEY_DOWN, curses.KEY_ENTER])

        def keypad(self, enabled):
            pass

        def erase(self):
            pass

        def border(self):
            pass

        def addnstr(self, *args):
            pass

        def refresh(self):
            pass

        def getch(self):
            return next(self.keys)

    browser = ResizableUI([_summary("alpha", "Alpha")])
    browser.stdscr = FakeScreen()
    browser._draw_screen = lambda: None
    monkeypatch.setattr(curses, "newwin", lambda *args: FakeWindow())

    # The first Down key moves the highlight from View to Save.
    assert browser._show_action_menu(1) == "s"
