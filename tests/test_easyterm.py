import argparse
import time
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QColor, QKeyEvent, QPalette
from PySide6.QtWidgets import QApplication

from portprotonqt.scripts_utils import easyterm
from portprotonqt.scripts_utils.easyterm import (
    CONF_FALLBACK_SHELL,
    TerminalScreen,
    TerminalWidget,
    build_command,
)

PROCESS_TIMEOUT_SECONDS = 30
HELPER_PATH = "/usr/share/portproton/scripts/functions_helper"
USER_SHELL = "/usr/bin/zsh"


@pytest.mark.parametrize("introducer", ["]", "P", "X", "^", "_"])
def test_terminal_skips_split_control_strings(introducer: str) -> None:
    screen = TerminalScreen(2, 8, [])
    screen.feed(f"A\x1b{introducer}")
    screen.feed("payload" * 1024)
    assert screen.pending_input == ""
    screen.feed("\x1b")
    screen.feed("\\B")

    assert "".join(cell.char for cell in screen.line_cells(0)) == "AB      "
    assert screen.pop_responses() == []


@pytest.mark.parametrize("terminator", ["\a", "\x1b\\"])
def test_terminal_answers_split_background_query(terminator: str) -> None:
    screen = TerminalScreen(2, 8, [])
    for char in f"\x1b]11;?{terminator}":
        screen.feed(char)

    assert screen.pop_responses() == ["\x1b]11;rgb:0000/0000/0000\x1b\\"]


@pytest.mark.parametrize("sequence", ["\x1b[99", "\x1b]11;?", "\x1bPignored"])
@pytest.mark.parametrize("cancel", ["\x18", "\x1a", "\x1b[2G"])
def test_terminal_recovers_after_cancelled_sequence(sequence: str, cancel: str) -> None:
    screen = TerminalScreen(2, 8, [])
    screen.feed(sequence)
    screen.feed(cancel + "X")

    row = "".join(cell.char for cell in screen.line_cells(0))
    assert row.rstrip() == (" X" if cancel.startswith("\x1b") else "X")
    assert screen.pop_responses() == []


@pytest.mark.parametrize(
    "output",
    ["one\r\ntwo\n\nthree\nfour\nfive\nlast", "one\nwraparound\n\x1b[0mnew\n"],
)
def test_terminal_bulk_feed_matches_line_at_a_time(
    output: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(easyterm, "CONF_SCROLLBACK_LINES", 3)
    bulk = TerminalScreen(2, 6, [])
    reference = TerminalScreen(2, 6, [])
    for screen in (bulk, reference):
        screen.feed("old\n\x1b[4mstart")
    bulk.feed(output)
    for line in output.splitlines(keepends=True):
        reference.feed(line)

    assert bulk.display_cursor_row() == reference.display_cursor_row()
    assert bulk.cursor_column == reference.cursor_column
    assert len(bulk.history) == len(reference.history) == 3
    assert [
        [(cell.char, cell.text_format) for cell in row] for row in bulk.display_lines()
    ] == [
        [(cell.char, cell.text_format) for cell in row]
        for row in reference.display_lines()
    ]


def test_terminal_cells_keep_format_after_scroll_and_style_changes() -> None:
    screen = TerminalScreen(2, 6, [])
    screen.feed("\x1b[4mX\n\n")
    screen.feed("\x1b[?1049h\x1b[0mX\x1b[?1049lX\x1b[0mX")

    assert screen.history[0][0].text_format.fontUnderline()
    restored, reset = screen.line_cells(1)[:2]
    assert restored.text_format.fontUnderline()
    assert not reset.text_format.fontUnderline()
    assert screen.line_cells(0)[0].char == " "


def test_terminal_render_keeps_scrollback_when_old_rows_drop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(TerminalWidget, "_start_child", lambda self: None)
    monkeypatch.setattr(easyterm, "load_current_theme", lambda: None)
    monkeypatch.setattr(easyterm, "CONF_SCROLLBACK_LINES", 2)
    terminal = TerminalWidget([], ".", None, False)
    screen = TerminalScreen(2, 8, [])
    terminal.terminal_screen = screen

    screen.feed("one\n\x1b[4mtwo\x1b[0m\nthree\nfour")
    terminal._render_screen()
    screen.feed("\nfive")
    terminal._render_screen()

    expected = ["two     ", "three   ", "four    ", "five    "]
    assert terminal.toPlainText().splitlines() == expected
    block = terminal.document().firstBlock()
    assert block.begin().fragment().charFormat().fontUnderline()
    assert terminal.textCursor().blockNumber() == 3
    assert terminal.textCursor().positionInBlock() == 4

    screen.feed("\x1b[?1049hALT")
    terminal._render_screen()
    assert terminal.toPlainText().splitlines() == ["ALT     ", "        "]
    screen.feed("\x1b[?1049l")
    terminal._render_screen()
    assert terminal.toPlainText().splitlines() == expected

    screen.resize(2, 6)
    terminal._render_screen()
    assert terminal.toPlainText().splitlines() == [line[:6] for line in expected]
    terminal.close()
    app.processEvents()


def test_terminal_applies_scheme_colors_and_themed_scrollbars(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(TerminalWidget, "_start_child", lambda self: None)
    app_theme = SimpleNamespace(SCROLL_STYLE="QScrollBar { border: none; }")
    scheme = easyterm.TerminalScheme(color_f="#aabbcc", color_b="#112233")
    terminal = TerminalWidget([], ".", scheme, False, app_theme)
    easyterm.apply_palette(terminal, scheme)

    palette = terminal.palette()
    assert palette.color(QPalette.ColorRole.Text) == QColor(scheme.color_f)
    assert palette.color(QPalette.ColorRole.Base) == QColor(scheme.color_b)
    assert app_theme.SCROLL_STYLE in terminal.styleSheet()
    screen = terminal.terminal_screen
    assert screen is not None
    screen.feed("\x1b]10;?\a\x1b]11;?\x1b\\")
    assert screen.pop_responses() == [
        "\x1b]10;rgb:aaaa/bbbb/cccc\x1b\\",
        "\x1b]11;rgb:1111/2222/3333\x1b\\",
    ]
    terminal.close()
    app.processEvents()


@pytest.fixture
def user_shell(monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setattr(
        "portprotonqt.scripts_utils.easyterm.default_shell", lambda: USER_SHELL
    )
    monkeypatch.setattr(
        "portprotonqt.scripts_utils.easyterm._portproton_functions_helper_path",
        lambda: HELPER_PATH,
    )
    return USER_SHELL


def test_build_command_uses_bash_for_portproton_functions(user_shell: str) -> None:
    command = build_command(argparse.Namespace(e=["pw_run Game"]))

    assert command == [
        CONF_FALLBACK_SHELL,
        "-lc",
        f"source {HELPER_PATH}; pw_run Game",
    ]


def test_build_command_uses_bash_for_exported_functions(
    user_shell: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BASH_FUNC_launch_game%%", "() { :; }")

    command = build_command(argparse.Namespace(e=["launch_game"]))

    assert command[0] == CONF_FALLBACK_SHELL


def test_build_command_keeps_user_shell_for_plain_commands(user_shell: str) -> None:
    command = build_command(argparse.Namespace(e=["ls -l"]))

    assert command == [user_shell, "-lc", "ls -l"]


def test_terminal_keeps_failed_command_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    application = QApplication.instance() or QApplication([])
    exit_codes = []
    monkeypatch.setattr(QApplication, "exit", exit_codes.append)
    monkeypatch.setattr(
        "portprotonqt.scripts_utils.easyterm.find_gamepad", lambda: None
    )
    terminal = TerminalWidget(
        ["/bin/sh", "-c", "printf 'final failure\\n'; exit 7"],
        ".",
        None,
        False,
    )

    deadline = time.monotonic() + PROCESS_TIMEOUT_SECONDS
    while terminal.exit_code is None and time.monotonic() < deadline:
        application.processEvents()
        terminal._check_child()
        time.sleep(0.01)

    assert terminal.exit_code == 7
    assert "final failure" in terminal.toPlainText()
    assert exit_codes == []
    closed = []
    window = SimpleNamespace(close=lambda: closed.append(True))
    monkeypatch.setattr(terminal, "window", lambda: window)
    event = QKeyEvent(
        QEvent.Type.KeyPress,
        Qt.Key.Key_Return,
        Qt.KeyboardModifier.NoModifier,
    )

    terminal.keyPressEvent(event)
    assert closed == [True]

    closed.clear()
    gamepad = SimpleNamespace(
        connected=lambda: True,
        update=lambda: None,
        get_button=lambda _button: 1,
        close=lambda: None,
    )
    monkeypatch.setattr(terminal, "gamepad", gamepad)
    terminal.gamepad_a_pressed = False
    terminal._poll_close_gamepad()
    assert closed == [True]
    terminal._close_gamepad()
    terminal.close()
