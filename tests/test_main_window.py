"""Tests for main window library data processing."""

import shlex
import signal
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Queue
import threading
from types import MethodType, SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock, patch

import psutil
from pytest import MonkeyPatch, fixture, mark, raises
from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QObject, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QAction, QCloseEvent, QIcon, QMouseEvent, QPixmap, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QStyle,
    QStyleOptionComboBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from portprotonqt.animations.library_controls import _animation_duration
from portprotonqt.animations.game_card import GameCardAnimations
from portprotonqt.config import game_config
from portprotonqt.custom_widgets import AutoHideScrollArea, AutoSizeButton, CustomComboBox
from portprotonqt.detail_pages import DetailPageManager
from portprotonqt.game_card import GameCard, SourceCorner
from portprotonqt.game_library_manager import FullLibraryTile, GameLibraryManager
from portprotonqt.input_manager import InputManager
from portprotonqt.main_window import MainWindow
from portprotonqt.search_utils import SearchOptimizer, search_index
from portprotonqt.tray_manager import TrayManager, create_wine_tools_menu, launch_session_wine_tool
from portprotonqt.themes.standart.styles.constants import GAME_CARD_ANIMATION
from portprotonqt.portproton_api import remove_empty_custom_data_dirs
import portprotonqt.tabs.autoinstall_tab as autoinstall_tab_module
import portprotonqt.tabs.download_tab as download_tab_module
import portprotonqt.tabs.library_tab as library_tab_module
import portprotonqt.tabs.system_tab as system_tab_module
import portprotonqt.steam_api.api as steam_api_module
import portprotonqt.main_window as main_window_module

from portprotonqt.tabs import (
    MainWindowAutoInstallTabMixin,
    MainWindowLibraryTabMixin,
    MainWindowSettingsTabMixin,
    MainWindowSystemTabMixin,
    MainWindowThemeTabMixin,
    MainWindowWineTabMixin,
)
from portprotonqt.tabs.autoinstall_tab import MainWindowAutoInstallTabMixin as AutoInstallMixin
from portprotonqt.tabs.download_tab import MainWindowDownloadTabMixin as GOGMixin
from portprotonqt.tabs.library_tab import MainWindowLibraryTabMixin as LibraryMixin
from portprotonqt.tabs.settings_tab import MainWindowSettingsTabMixin as SettingsMixin
from portprotonqt.tabs.theme_store import THEME_STORE_ITEM, ThemeStoreMixin
from portprotonqt.tabs.theme_tab import (
    MainWindowThemeTabMixin as ThemeMixin,
)
from portprotonqt.tabs.workers import MainWindowWorkersMixin
from portprotonqt.tabs.wine_tab import MainWindowWineTabMixin as WineMixin
from portprotonqt.tabs.control_hints import MainWindowControlHintsMixin
import portprotonqt.localization as localization


@mark.parametrize("game_path,script_path,expected", [
    ("/games/Game.exe", "/opt/PortProton/start.sh", False),
    ("/games/Игра/Game.exe", "/opt/PortProton/start.sh", True),
    ("/games/Ґра.exe", "/opt/PortProton/start.sh", True),
    ("/games/Game.exe", "/home/Игрок/PortProton/start.sh", True),
    ("/games/日本語/Game.exe", "/opt/PortProton/start.sh", False),
])
def test_cyrillic_launch_warning(
    monkeypatch: MonkeyPatch, game_path: str, script_path: str, expected: bool,
) -> None:
    message_box = MagicMock()
    message_box.addButton.return_value = object()
    message_box_type = MagicMock(return_value=message_box)
    message_box_type.Icon = QMessageBox.Icon
    message_box_type.StandardButton = QMessageBox.StandardButton
    message_box_type.ButtonRole = QMessageBox.ButtonRole
    window = SimpleNamespace(start_sh=[script_path])
    monkeypatch.setattr(main_window_module.ui_config, "get_disable_cyrillic_path_check", lambda: False)
    monkeypatch.setattr(main_window_module, "QMessageBox", message_box_type)

    assert MainWindow._warn_cyrillic_launch_paths(cast(Any, window), game_path) is expected

    assert message_box.exec.call_count == int(expected)
    if expected:
        assert (game_path if "games/" in game_path and game_path != "/games/Game.exe"
                else script_path) in message_box.setText.call_args.args[0]


def test_cyrillic_launch_warning_resolves_symlinks(
    monkeypatch: MonkeyPatch, tmp_path: Path,
) -> None:
    target = tmp_path / "Игры"
    target.mkdir()
    link = tmp_path / "games"
    link.symlink_to(target, target_is_directory=True)
    message_box = MagicMock()
    message_box.addButton.return_value = object()
    message_box_type = MagicMock(return_value=message_box)
    message_box_type.Icon = QMessageBox.Icon
    message_box_type.StandardButton = QMessageBox.StandardButton
    message_box_type.ButtonRole = QMessageBox.ButtonRole
    window = SimpleNamespace(start_sh=[])
    monkeypatch.setattr(main_window_module.ui_config, "get_disable_cyrillic_path_check", lambda: False)
    monkeypatch.setattr(main_window_module, "QMessageBox", message_box_type)

    MainWindow._warn_cyrillic_launch_paths(cast(Any, window), str(link / "game.exe"))

    message_box.exec.assert_called_once()
    assert str(target / "game.exe") in message_box.setText.call_args.args[0]


def test_cyrillic_launch_warning_can_be_disabled(monkeypatch: MonkeyPatch) -> None:
    set_disabled = MagicMock()
    disable_button = object()
    message_box = MagicMock()
    message_box.addButton.return_value = disable_button
    message_box.clickedButton.return_value = disable_button
    message_box_type = MagicMock(return_value=message_box)
    message_box_type.Icon = QMessageBox.Icon
    message_box_type.StandardButton = QMessageBox.StandardButton
    message_box_type.ButtonRole = QMessageBox.ButtonRole
    window = SimpleNamespace(start_sh=[])
    monkeypatch.setattr(main_window_module.ui_config, "get_disable_cyrillic_path_check", lambda: False)
    monkeypatch.setattr(main_window_module.ui_config, "set_disable_cyrillic_path_check", set_disabled)
    monkeypatch.setattr(main_window_module, "QMessageBox", message_box_type)

    MainWindow._warn_cyrillic_launch_paths(cast(Any, window), "/games/Игра.exe")

    set_disabled.assert_called_once_with(True)


@mark.parametrize("source", ["local", "gog", "egs"])
def test_cyrillic_paths_continue_launch(
    monkeypatch: MonkeyPatch, tmp_path: Path, source: str,
) -> None:
    target = tmp_path / "Игры" / "Breach.exe"
    target.parent.mkdir()
    target.touch()
    window: Any = MainWindow.__new__(MainWindow)
    window.start_sh = ["/opt/PortProton/start.sh"]
    window.game_processes = []
    window.target_exe = None
    window.current_play_button = None
    window._check_alt_i586_dependencies_before_launch = lambda: True
    window._check_missing_prefix_before_launch = MagicMock()
    window._finish_silent_launch = MagicMock()
    window._start_gog_support_setup = MagicMock()
    api = SimpleNamespace(
        ensure_launch_parameters=lambda _app_id: None,
        get_installed_path=lambda _app_id: target.parent,
        get_launch_target=lambda _app_id: str(target),
        needs_support_setup=lambda _app_id: True,
        build_command=lambda arguments: arguments,
        get_environment=lambda: {},
    )
    window.gog_api = api
    window.egs_api = api
    warning = MagicMock(return_value=True)
    popen = MagicMock(side_effect=RuntimeError("launch reached"))
    window._warn_cyrillic_launch_paths = warning
    monkeypatch.setattr(main_window_module.subprocess, "Popen", popen)
    monkeypatch.setattr(main_window_module.SoundManager, "play", MagicMock())
    monkeypatch.setattr(main_window_module.QMessageBox, "warning", MagicMock())

    if source == "local":
        window.toggleGame(shlex.quote(str(target)), game_name="Breach")
    elif source == "egs":
        with raises(RuntimeError, match="launch reached"):
            window._launch_egs_game("123")
    else:
        window._launch_gog_game("123")

    warning.assert_called_once()
    if source == "gog":
        window._start_gog_support_setup.assert_called_once_with("123", None)
    else:
        popen.assert_called_once()


@mark.parametrize("fullscreen, enabled", [(False, True), (True, True), (True, False)])
def test_fullscreen_cursor_hides_after_inactivity(monkeypatch: MonkeyPatch, fullscreen: bool, enabled: bool) -> None:
    app = QApplication.instance() or QApplication([])
    window = MainWindow.__new__(MainWindow)
    QMainWindow.__init__(window)
    monkeypatch.setattr(window, "_update_animated_covers_activity", lambda: None)
    monkeypatch.setattr(window, "_set_animated_covers_suspended", lambda value: None)
    monkeypatch.setattr(QApplication, "applicationState", lambda: Qt.ApplicationState.ApplicationActive)
    monkeypatch.setattr(main_window_module.display_config, "get_hide_cursor", lambda: enabled)
    should_hide = fullscreen and enabled
    window.theme = SimpleNamespace(cursorHideTimeoutMs=5000)
    window._cursor_hidden = False
    window._cursor_timer = QTimer(window)
    window._cursor_timer.setSingleShot(True)
    window._cursor_timer.timeout.connect(window._hide_cursor)
    app.installEventFilter(window)
    child = QWidget(window)
    child.setCursor(Qt.CursorShape.PointingHandCursor)
    try:
        window.showFullScreen() if fullscreen else window.show()
        assert QApplication.overrideCursor() is None
        assert window._cursor_timer.isActive() == should_hide
        window._cursor_timer.stop()
        window._cursor_timer.timeout.emit()
        assert window._cursor_hidden == should_hide
        event = QMouseEvent(
            QEvent.Type.MouseMove, QPointF(1, 1), QPointF(1, 1),
            Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
        )
        app.sendEvent(child, event)
        assert QApplication.overrideCursor() is None
        assert child.cursor().shape() == Qt.CursorShape.PointingHandCursor
        assert window._cursor_timer.isActive() == should_hide
        if should_hide:
            assert window._cursor_timer.interval() == 5000
        window._cursor_timer.stop()
        window._cursor_timer.timeout.emit()
        assert window._cursor_hidden == should_hide
        monkeypatch.setattr(QApplication, "applicationState", lambda: Qt.ApplicationState.ApplicationInactive)
        window._on_application_state_changed(Qt.ApplicationState.ApplicationInactive)
        assert QApplication.overrideCursor() is None
        monkeypatch.setattr(QApplication, "applicationState", lambda: Qt.ApplicationState.ApplicationActive)
        window._on_application_state_changed(Qt.ApplicationState.ApplicationActive)
        assert window._cursor_timer.isActive() == should_hide
        window.hide()
        assert QApplication.overrideCursor() is None
        assert not window._cursor_timer.isActive()
    finally:
        window.hide()
        window._update_cursor_visibility()
        app.removeEventFilter(window)


def test_disabling_cursor_hiding_restores_cursor(monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setattr(main_window_module.display_config, "get_hide_cursor", lambda: False)
    restore = MagicMock()
    monkeypatch.setattr(QApplication, "restoreOverrideCursor", restore)
    window = SimpleNamespace(
        _cursor_hidden=True, _cursor_timer=MagicMock(),
        isFullScreen=lambda: True, isVisible=lambda: True, isMinimized=lambda: False,
    )
    MainWindow._update_cursor_visibility(cast(Any, window))
    restore.assert_called_once_with()
    window._cursor_timer.stop.assert_called_once_with()
    assert not window._cursor_hidden


@mark.parametrize("initial_english", [True, False])
def test_gamepad_hint_defaults_follow_language_change(
    monkeypatch: MonkeyPatch, initial_english: bool
) -> None:
    force_english = initial_english
    monkeypatch.setattr(
        "portprotonqt.config.ui_config.get_force_english", lambda: force_english
    )
    translations = {"Select": "Выбрать", "Volume": "Громкость"}
    monkeypatch.setattr(localization.translate, "gettext", lambda text: translations.get(text, text))
    monkeypatch.setattr(localization, "_translation_sources", {})
    window = SimpleNamespace(
        gamepadHintDefaultTexts={
            "confirm": localization._("Select"),
            "decrease_size": localization._("Volume") + " -",
            "increase_size": localization._("Volume") + " +",
        },
        _setGamepadHintText=MagicMock(),
        _setGamepadHintVisible=MagicMock(),
        stackedWidget=SimpleNamespace(currentIndex=lambda: 0),
        system_tab_index=1,
    )

    for english_enabled in (not initial_english, initial_english):
        force_english = english_enabled
        MainWindowControlHintsMixin._updateSystemGamepadHintTexts(cast(Any, window))
        window._setGamepadHintText.assert_any_call("confirm", localization._("Select"))
        window._setGamepadHintText.assert_any_call("decrease_size", localization._("Volume") + " -")
        window._setGamepadHintText.assert_any_call("increase_size", localization._("Volume") + " +")
        window._setGamepadHintText.reset_mock()


@fixture(autouse=True)
def use_theme_library_layout(monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setattr(
        "portprotonqt.config.ui_config.get_library_layout_mode",
        lambda theme_mode: theme_mode.lower(),
    )
    monkeypatch.setattr(
        "portprotonqt.config.ui_config.get_horizontal_card_orientation",
        lambda theme_mode: theme_mode,
    )

def _tile_theme() -> Any:
    return SimpleNamespace(
        fullLibraryTileSize=(180, 180),
        fullLibraryTileColumns=2,
        fullLibraryTileRows=2,
        fullLibraryTileRadius=10,
        GAME_CARD_HORIZONTAL={},
        GAME_CARD_ANIMATION=GAME_CARD_ANIMATION,
    )


@mark.parametrize(
    "worker_name",
    ("egs_library_worker", "gog_library_worker", "gog_metadata_worker", "native_library_worker", "gog_repair_worker", "gog_delete_worker", "store_dlc_worker", "appimageUpdateWorker"),
)
def test_shutdown_waits_without_timeout_for_workers(worker_name: str) -> None:
    worker = MagicMock()
    worker.isRunning.side_effect = [True, False]
    input_manager = MagicMock()
    window = SimpleNamespace(
        input_manager=input_manager,
        **{worker_name: worker},
    )
    window._stopWorkerThread = MethodType(
        MainWindowWorkersMixin._stopWorkerThread, window
    )
    window._stopWorkerThreads = MethodType(
        MainWindowWorkersMixin._stopWorkerThreads, window
    )
    window._stopWorker = MethodType(MainWindowWorkersMixin._stopWorker, window)

    MainWindowWorkersMixin._stopBackgroundWorkers(cast(Any, window))

    worker.requestInterruption.assert_called_once_with()
    worker.wait.assert_called_once_with()
    assert getattr(window, worker_name) is None
    input_manager.cleanup.assert_called_once_with()


def test_shutdown_waits_for_retained_theme_workers() -> None:
    worker = MagicMock()
    worker.isRunning.side_effect = [True, False]
    window = SimpleNamespace(_imageWorkerPool=[worker])
    window._stopWorker = MethodType(MainWindowWorkersMixin._stopWorker, window)

    MainWindowWorkersMixin._stopWorkerThreads(
        cast(Any, window), "_imageWorkerPool"
    )

    worker.cancel.assert_called_once_with()
    worker.wait.assert_called_once_with()
    assert window._imageWorkerPool == []


def test_shutdown_waits_for_compatibility_analysis() -> None:
    worker = MagicMock()
    window = SimpleNamespace(
        compatibility_workers=[worker],
        _stopWorkerThread=MagicMock(), _stopWorkerThreads=MagicMock(),
    )

    MainWindowWorkersMixin._stopBackgroundWorkers(cast(Any, window))

    worker.join.assert_called_once_with()
    assert window.compatibility_workers == []


def test_tray_exit_shuts_down_after_minimizing(monkeypatch: MonkeyPatch) -> None:
    from portprotonqt import main_window as window_module

    monkeypatch.setattr(window_module.display_config, "get_minimize_to_tray", lambda: True)
    monkeypatch.setattr(window_module.display_config, "get_fullscreen", lambda: True)
    watcher = MagicMock()
    window = SimpleNamespace(
        hide=MagicMock(), system_theme_watcher=watcher, startup_load_timer=MagicMock(),
        theme=SimpleNamespace(), game_library_manager=SimpleNamespace(sizeSlider=object()),
        game_processes={}, install_process=None, disc_image_manager=MagicMock(),
        detail_page_manager=MagicMock(), _stopBackgroundWorkers=MagicMock(),
    )
    monkeypatch.setattr(window_module.ui_config, "get_library_layout_mode", lambda _: "list")
    manager = TrayManager.__new__(TrayManager)
    manager.main_window = cast(Any, window)
    tray_icon = MagicMock()
    manager.tray_icon = tray_icon
    window.tray_manager = manager

    def close() -> bool:
        event = QCloseEvent()
        MainWindow.closeEvent(cast(Any, window), event)
        return event.isAccepted()

    def quit_application() -> None:
        watcher.wait.assert_called_once_with()
        window._stopBackgroundWorkers.assert_called_once_with()
        assert close()  # aboutToQuit closes the window again.

    window.close = close
    quit_mock = MagicMock(side_effect=quit_application)
    monkeypatch.setattr(QApplication, "quit", quit_mock)

    assert not close()
    window.hide.assert_called_once_with()
    watcher.wait.assert_not_called()
    window.startup_load_timer.stop.assert_not_called()
    switch_timer = MagicMock()
    switch_process = MagicMock()
    switch_process.state.return_value = window_module.QProcess.ProcessState.Running
    window._game_switch_timer = switch_timer
    window._game_switch_stop_process = switch_process
    manager.force_exit()
    window.startup_load_timer.stop.assert_called_once_with()
    switch_timer.stop.assert_called_once_with()
    switch_process.kill.assert_called_once_with()
    switch_process.waitForFinished.assert_called_once_with()
    watcher.requestInterruption.assert_called_once_with()
    watcher.wait.assert_called_once_with()
    window.detail_page_manager.stop_store_size_requests.assert_called_once_with()
    window._stopBackgroundWorkers.assert_called_once_with()
    tray_icon.hide.assert_called_once_with()
    tray_icon.deleteLater.assert_called_once_with()
    quit_mock.assert_called_once_with()


def test_tray_exports_complete_menu_before_first_open(monkeypatch: MonkeyPatch) -> None:
    _application = QApplication.instance() or QApplication([])
    from portprotonqt import tray_manager as tray_module

    icon = MagicMock()
    theme = MagicMock()
    theme.get_icon.return_value = None
    monkeypatch.setattr(tray_module, "QSystemTrayIcon", lambda _parent: icon)
    monkeypatch.setattr(tray_module, "ThemeManager", lambda: theme)
    monkeypatch.setattr(tray_module.ui_config, "get_theme", lambda: "standart")
    monkeypatch.setattr(tray_module.display_config, "get_tray_menu_mode", lambda: "detailed")
    window = cast(Any, QWidget())
    window.games = []
    window.start_sh = ["portproton"]

    def check_export(menu: QMenu) -> None:
        actions = [action for action in menu.actions() if not action.isSeparator()]
        assert [action.text() for action in actions] == [
            tray_module._("Pause Game"), tray_module._("Stop Game"),
            tray_module._("No recent games"), "Wine", tray_module._("Exit"),
        ]
        assert actions[3].menu() is not None
        assert not actions[3].isEnabled()

    icon.setContextMenu.side_effect = check_export
    manager = TrayManager(window)
    icon.setContextMenu.assert_called_once_with(manager.tray_menu)


def test_tray_refresh_releases_dynamic_actions_and_submenus(monkeypatch: MonkeyPatch) -> None:
    _application = QApplication.instance() or QApplication([])
    from portprotonqt import tray_manager as tray_module

    icon = MagicMock()
    theme = MagicMock()
    theme.get_icon.return_value = None
    theme.get_available_themes.return_value = ["standart"]
    monkeypatch.setattr(tray_module, "QSystemTrayIcon", lambda _parent: icon)
    monkeypatch.setattr(tray_module, "ThemeManager", lambda: theme)
    monkeypatch.setattr(tray_module.ui_config, "get_theme", lambda: "standart")
    monkeypatch.setattr(tray_module.display_config, "get_tray_menu_mode", lambda: "compact")
    monkeypatch.setattr(tray_module.favorites_config, "get_games", lambda: ["Game"])
    window = cast(Any, QWidget())
    window.games = [("Game", "", "", "", "", "/games/game.exe", "", "", "", "", 1, 0, "portproton")]
    window.start_sh = ["portproton"]
    window.stackedWidget = MagicMock()
    window.stackedWidget.currentIndex.return_value = 0
    window.tabButtons = {0: SimpleNamespace(text=lambda: "Library", isHidden=lambda: False)}
    window.system_keyboard = SimpleNamespace(toggle=lambda: None)

    manager = TrayManager(window)
    manager.refresh_tray_menu()
    _application.processEvents()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    action_count = len(manager.tray_menu.findChildren(QAction))
    menu_count = len(manager.tray_menu.findChildren(QMenu))

    for _ in range(5):
        manager.refresh_tray_menu()
    _application.processEvents()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    _application.processEvents()

    assert len(manager.tray_menu.findChildren(QAction)) == action_count
    assert len(manager.tray_menu.findChildren(QMenu)) == menu_count
    assert len(window.findChildren(QAction)) == 2
    assert not window.findChildren(QMenu)


def test_minimal_tray_contains_game_actions() -> None:
    _application = QApplication.instance() or QApplication([])
    manager = TrayManager.__new__(TrayManager)
    manager.tray_menu = QMenu()
    owner = QWidget()
    manager.pause_game_action = QAction("Pause Game", owner)
    manager.stop_game_action = QAction("Stop Game", owner)
    manager.wine_tools_menu = create_wine_tools_menu(manager.tray_menu, ["portproton"])
    manager.minimal_mode = True
    manager.update_game_actions = MagicMock()

    manager.refresh_tray_menu()
    manager.refresh_tray_menu()

    assert manager.tray_menu.actions() == [
        manager.pause_game_action,
        manager.stop_game_action,
        manager.wine_tools_menu.menuAction(),
    ]
    assert manager.update_game_actions.call_count == 2


@mark.parametrize("tool_index,tool", list(enumerate(
    ("winefile", "taskmgr", "winecfg", "regedit", "cmd", "uninstaller")
)))
def test_wine_tools_menu_launches_session_tool(
    monkeypatch: MonkeyPatch, tool_index: int, tool: str,
) -> None:
    _application = QApplication.instance() or QApplication([])
    parent = QMenu()
    start = MagicMock(return_value=(True, 123))
    monkeypatch.setattr("portprotonqt.tray_manager.QProcess.startDetached", start)
    menu = create_wine_tools_menu(parent, ["bash", "/path with spaces/start.sh"])

    assert len(menu.actions()) == 6
    menu.actions()[tool_index].trigger()

    start.assert_called_once_with(
        "bash", ["/path with spaces/start.sh", "cli", "--wine-session-tool", tool]
    )


def test_wine_tool_start_failure_is_reported(monkeypatch: MonkeyPatch) -> None:
    _application = QApplication.instance() or QApplication([])
    warning = MagicMock()
    monkeypatch.setattr("portprotonqt.tray_manager.QMessageBox.warning", warning)
    monkeypatch.setattr(
        "portprotonqt.tray_manager.QProcess.startDetached", lambda *args: (False, 0)
    )

    launch_session_wine_tool(["portproton"], "winefile")

    warning.assert_called_once()


@mark.parametrize("running", [False, True])
def test_wine_tools_menu_requires_running_game(running: bool) -> None:
    _application = QApplication.instance() or QApplication([])
    manager = TrayManager.__new__(TrayManager)
    manager.main_window = SimpleNamespace(game_processes=[], target_exe="game.exe" if running else None)
    manager.stop_game_action = QAction()
    manager.pause_game_action = QAction()
    manager.wine_tools_menu = QMenu()
    manager._game_process_tree = MagicMock(return_value=[])

    manager.update_game_actions()

    assert manager.wine_tools_menu.isEnabled() is running


def test_tray_pauses_game_process_tree(monkeypatch: MonkeyPatch) -> None:
    child = MagicMock(pid=12)
    child.status.return_value = "running"
    parent = MagicMock(pid=11)
    parent.children.return_value = [child]
    manager = TrayManager.__new__(TrayManager)
    manager.main_window = SimpleNamespace(
        game_processes=[SimpleNamespace(pid=11)], target_exe=None,
    )
    manager.update_game_actions = MagicMock()
    monkeypatch.setattr("portprotonqt.tray_manager.psutil.Process", lambda _pid: parent)

    manager.toggle_game_pause()

    child.send_signal.assert_called_once_with(signal.SIGSTOP)
    manager.update_game_actions.assert_called_once_with()

def test_tray_resumes_target_process(monkeypatch: MonkeyPatch) -> None:
    process = MagicMock(pid=21, info={"name": "game.exe"})
    process.status.return_value = psutil.STATUS_STOPPED
    process.children.return_value = []
    manager = TrayManager.__new__(TrayManager)
    manager.main_window = SimpleNamespace(game_processes=[], target_exe="GAME.EXE")
    manager.update_game_actions = MagicMock()
    monkeypatch.setattr(
        "portprotonqt.tray_manager.psutil.process_iter", lambda attrs: [process]
    )

    manager.toggle_game_pause()

    process.send_signal.assert_called_once_with(signal.SIGCONT)
    manager.update_game_actions.assert_called_once_with()

def test_minimal_tray_exits_after_stopping_game(monkeypatch: MonkeyPatch) -> None:
    manager = TrayManager.__new__(TrayManager)
    manager.main_window = SimpleNamespace(stop_running_game=lambda: True)
    manager.minimal_mode = True
    manager.tray_icon = MagicMock()
    manager.update_game_actions = MagicMock()
    quit_app = MagicMock()
    monkeypatch.setattr("portprotonqt.tray_manager.QApplication.quit", quit_app)

    manager.stop_game()

    manager.tray_icon.hide.assert_called_once_with()
    quit_app.assert_called_once_with()

@mark.parametrize(("vertical_layout", "ribbon_visible"), [(False, True), (True, True)])
@mark.parametrize("source", ["portproton", "native"])
def test_source_ribbon_visibility(
    monkeypatch: MonkeyPatch,
    vertical_layout: bool,
    ribbon_visible: bool,
    source: str,
) -> None:
    card = MagicMock()
    card.coverLabel = MagicMock()
    card.game_source = source
    card.ppdb_id = "report-id"
    card.protondb_tier = "Platinum"
    card.anticheat_status = "Supported"
    card.badge_view_mode = "hidden"
    card.vertical_layout = vertical_layout
    card.coverWidget.width.return_value = 300
    card.getAntiCheatText.return_value = "Supported"
    card.parentWidget.return_value = None
    monkeypatch.setattr("portprotonqt.game_card.ui_config.get_economy_mode", lambda: False)

    GameCard.update_badge_visibility(card, source)

    getattr(card, f"{source}Label").setVisible.assert_called_with(ribbon_visible)
    card.ppdbLabel.setVisible.assert_called_with(False)
    card.protondbLabel.setVisible.assert_called_with(False)
    card.anticheatLabel.setVisible.assert_called_with(False)

def test_cached_metadata_index_is_reused(tmp_path: Path) -> None:
    cache_file = tmp_path / "games.json"
    cache_file.write_text('[{"normalized_name": "game"}]', encoding="utf-8")
    build_index = MagicMock(return_value={"game": {"normalized_name": "game"}})
    steam_api_module._load_cached_data_and_index.cache_clear()

    first = steam_api_module._get_cached_data_and_index(cache_file, build_index)
    second = steam_api_module._get_cached_data_and_index(cache_file, build_index)

    assert first == second
    build_index.assert_called_once_with([{"normalized_name": "game"}])

def test_cached_metadata_index_is_built_once_concurrently(tmp_path: Path) -> None:
    cache_file = tmp_path / "games.json"
    cache_file.write_text('[{"normalized_name": "game"}]', encoding="utf-8")
    build_barrier = threading.Barrier(5)

    def build_index(data: list) -> dict:
        try:
            build_barrier.wait(timeout=0.05)
        except threading.BrokenBarrierError:
            pass
        return {"game": data[0]}

    build_index_mock = MagicMock(side_effect=build_index)
    steam_api_module._load_cached_data_and_index.cache_clear()

    with ThreadPoolExecutor(max_workers=5) as executor:
        futures = [
            executor.submit(
                steam_api_module._get_cached_data_and_index,
                cache_file,
                build_index_mock,
            )
            for _ in range(5)
        ]
        results = [future.result() for future in futures]

    assert all(result == results[0] for result in results)
    build_index_mock.assert_called_once_with([{"normalized_name": "game"}])

TAB_METHODS = {
    AutoInstallMixin: (
        "createAutoInstallTab",
        "_open_autoinstall_card_after_script_download",
        "_setup_autoinstall_search_animation",
        "_wrap_autoinstall_search_focus_event",
        "_wrap_autoinstall_search_resize_event",
        "_center_collapsed_autoinstall_search_icon",
        "_start_autoinstall_load",
        "_refresh_autoinstall_games",
        "on_auto_slider_released",
        "filterAutoInstallGames",
    ),
    LibraryMixin: (
        "_load_empty_library_on_tab_enter",
        "_set_combo_current_key",
        "_create_library_combo",
        "_on_library_sort_changed",
        "_on_library_filter_changed",
        "_on_only_installed_changed",
        "_on_library_badge_view_changed",
        "_toggle_library_controls",
        "_close_library_controls",
        "_create_library_controls_widget",
        "_add_library_action_buttons",
        "_add_library_search",
        "_add_library_refresh_button",
        "_add_library_delete_missing_button",
        "_add_library_controls_button",
        "_setup_library_search_animation",
        "_wrap_search_focus_event",
        "_wrap_search_resize_event",
        "_center_collapsed_search_icon",
        "_add_library_filter_controls",
        "_delay_library_controls_hover_close",
        "_allow_library_controls_hover_close",
        "createSearchWidget",
        "refreshGames",
        "_get_games_without_exe",
        "updateDeleteMissingExeButton",
        "deleteMissingExeCards",
        "quickLaunch",
        "on_search_text_changed",
        "on_search_changed",
        "startSearchDebounce",
        "createInstalledTab",
        "resizeEvent",
        "dragEnterEvent",
        "dropEvent",
        "openAddGameDialog",
        "_sync_game_shortcuts_from_dialog",
    ),
    WineMixin: (
        "createWineTab",
        "launch_generic_tool",
        "_start_wine_process_monitor",
        "_check_wine_process",
        "_on_wine_tool_finished",
        "_on_wine_tool_error",
        "show_proton_manager",
        "clear_prefix",
        "_on_clear_prefix_finished",
        "_on_clear_prefix_error",
        "create_prefix_backup",
        "_perform_backup",
        "load_prefix_backup",
        "_perform_restore",
        "_perform_legacy_restore",
        "_on_backup_finished",
        "_on_restore_finished",
        "delete_prefix",
        "refresh_wine_combo",
        "refresh_prefix_combo",
        "_normalize_prefix_directories",
        "open_winetricks",
    ),
    SettingsMixin: (
        "createPortProtonTab",
        "resetSettings",
        "migrateLegacyShortcuts",
        "clearCache",
        "applySettingsDelayed",
        "_format_game_tuple_playtime",
        "_refresh_loaded_playtime_format",
        "_refresh_current_detail_time",
        "savePortProtonSettings",
        "_apply_gamepad_type_setting",
    ),
    ThemeMixin: (
        "createThemeTab",
        "_refresh_theme_store_visibility",
        "restart_application",
        "restore_state",
    ),
}

THEME_STORE_METHODS = (
    "_create_theme_store_page",
    "_show_theme_store",
    "_load_theme_store",
    "_on_theme_store_slider_released",
    "_set_theme_store_preview_variant",
    "_download_current_store_theme",
)

def test_main_window_inherits_all_tab_mixins() -> None:
    expected_mixins = (
        MainWindowAutoInstallTabMixin,
        MainWindowLibraryTabMixin,
        MainWindowSettingsTabMixin,
        MainWindowThemeTabMixin,
        MainWindowWineTabMixin,
    )

    for mixin in expected_mixins:
        assert issubclass(MainWindow, mixin)

def test_settings_retranslate_existing_interface(monkeypatch: MonkeyPatch) -> None:
    _application = QApplication.instance() or QApplication([])
    label = QLabel("Настройки")
    combo = QComboBox()
    combo.addItem("Системный")
    table = QTableWidget(0, 1)
    table.setHorizontalHeaderItem(0, QTableWidgetItem("Профиль"))
    mixin = MainWindowSettingsTabMixin()
    mixin.steamAccountTitle = QLabel("Аккаунт Steam:")
    mixin.gogAccountTitle = QLabel("Аккаунт GOG:")
    mixin.egsAccountTitle = QLabel("Аккаунт Epic Games:")
    mixin.autoDownloadPPDBTitle = QLabel("Автозагрузка PPDB с linux-gaming.ru")
    mixin.enableThemeStoreTitle = QLabel("Магазин тем linux-gaming.ru")
    wireless_title = QLabel("Enable Wi-Fi")
    bluetooth_title = QLabel("Enable Bluetooth")
    typed_mixin = cast(Any, mixin)
    typed_mixin.wirelessEnabledTitle = wireless_title
    typed_mixin.bluetoothEnabledTitle = bluetooth_title
    mixin.findChildren = MagicMock(return_value=[label, combo, table])
    translations = {
        "Настройки": "Settings",
        "Системный": "System",
        "Профиль": "Profile",
        "Account": "Account",
        "Auto download PPDB from": "Auto download PPDB from",
        "Enable/Disable": "Включить/Выключить",
        "Enable Theme Store from %(source)s (%(warning)s)": (
            "Enable Theme Store from %(source)s (%(warning)s)"
        ),
        "third-party themes may be unsafe": "third-party themes may be unsafe",
    }
    monkeypatch.setattr(
        "portprotonqt.tabs.settings_tab.retranslate",
        lambda text: translations.get(text, text),
    )
    monkeypatch.setattr(
        "portprotonqt.tabs.settings_tab._",
        lambda text: translations.get(text, text),
    )

    mixin._retranslate_interface()

    assert label.text() == "Settings"
    assert combo.itemText(0) == "System"
    header_item = table.horizontalHeaderItem(0)
    assert header_item is not None
    assert header_item.text() == "Profile"
    assert mixin.steamAccountTitle.text() == "Account Steam:"
    assert mixin.gogAccountTitle.text() == "Account GOG:"
    assert mixin.egsAccountTitle.text() == "Account Epic Games:"
    assert mixin.autoDownloadPPDBTitle.text() == (
        "Auto download PPDB from linux-gaming.ru"
    )
    assert mixin.enableThemeStoreTitle.text() == (
        "Enable Theme Store from linux-gaming.ru "
        "(third-party themes may be unsafe)"
    )
    assert wireless_title.text() == "Включить Wi-Fi"
    assert bluetooth_title.text() == "Включить Bluetooth"

def test_tray_initialization_runs_once(monkeypatch: MonkeyPatch) -> None:
    tray_manager = MagicMock()
    create_tray = MagicMock(return_value=tray_manager)
    window = cast(
        Any,
        SimpleNamespace(tray_manager=None, current_theme_name="standart"),
    )
    monkeypatch.setattr(main_window_module, "TrayManager", create_tray)

    MainWindow._initialize_tray(window, "PortProtonQt")
    MainWindow._initialize_tray(window, "PortProtonQt")

    create_tray.assert_called_once_with(window, "PortProtonQt", "standart")
    assert window.tray_manager is tray_manager


def test_tray_theme_switch_applies_theme_without_restart(
    monkeypatch: MonkeyPatch,
) -> None:
    manager = TrayManager.__new__(TrayManager)
    manager.main_window = SimpleNamespace(_apply_theme_live=MagicMock())
    restart = MagicMock()
    monkeypatch.setattr("portprotonqt.tray_manager.restart_application_process", restart)

    manager.switch_theme("console")

    manager.main_window._apply_theme_live.assert_called_once_with("console")
    restart.assert_not_called()


def test_theme_carousel_reuses_scaled_images_on_resize(monkeypatch: MonkeyPatch) -> None:
    from portprotonqt.image_utils import ImageCarousel

    _application = QApplication.instance() or QApplication([])
    monkeypatch.setattr("portprotonqt.image_utils.get_device_pixel_ratio", lambda: 1.0)
    image = QPixmap(80, 40)
    image.fill(Qt.GlobalColor.red)
    carousel = ImageCarousel([(image, "first")], theme=SimpleNamespace())
    carousel.show()
    try:
        item = carousel.image_items[0]
        key = item.pixmap().cacheKey()
        carousel.resize(carousel.width() + 50, carousel.height())
        assert carousel.image_items[0] is item
        assert item.pixmap().cacheKey() == key
        assert carousel.nextArrow.x() > carousel.prevArrow.x()

        monkeypatch.setattr("portprotonqt.image_utils.get_device_pixel_ratio", lambda: 2.0)
        carousel.resize(carousel.width() + 50, carousel.height())
        scaled = carousel.image_items[0].pixmap()
        assert scaled.devicePixelRatio() == 2.0
        assert scaled.height() == carousel.max_height * 2

        carousel.max_height //= 2
        carousel.resize(carousel.width() + 50, carousel.height())
        assert carousel.image_items[0].pixmap().height() == carousel.max_height * 2
        image.fill(Qt.GlobalColor.blue)
        carousel.update_images([(image, "second")])
        assert carousel.image_items[0].pixmap().toImage().pixelColor(0, 0) == Qt.GlobalColor.blue
        carousel.update_images([])
        assert not carousel.image_items
    finally:
        carousel.close()


def test_live_theme_style_replacement_does_not_rewrite_new_paths() -> None:
    mixin = MainWindowThemeTabMixin()
    style = "url(/themes/standart/images/check.svg)"
    replacements = [
        ("/themes/standart/", "/themes/standart-light/"),
        ("standart", "standart-light"),
    ]

    result = mixin._theme_style_replacer(replacements, {style})(style)

    assert result == "url(/themes/standart-light/images/check.svg)"

def test_live_theme_style_replacement_handles_exact_styles() -> None:
    mixin = MainWindowThemeTabMixin()
    style = "QWidget { color: #ffffff; }"
    replacements = [(style, "QWidget { color: #000000; }")]

    result = mixin._theme_style_replacer(replacements, {style})(style)

    assert result == "QWidget { color: #000000; }"

def test_live_theme_exact_styles_skip_partial_search() -> None:
    mixin = MainWindowThemeTabMixin()
    style = "QWidget { color: #ffffff; }"
    replacements = [(style, "none"), ("#ffffff", "#000000")]
    with patch("portprotonqt.tabs.theme_tab.re.compile") as compile_pattern:
        replace = mixin._theme_style_replacer(replacements, {style, ""})
        compile_pattern.assert_not_called()
    assert replace(style) == "none"
    composite = style + " QLabel { color: #ffffff; }"
    replace = mixin._theme_style_replacer(replacements, {style, composite})
    assert replace(composite) == "none QLabel { color: #000000; }"

def test_live_theme_style_replacements_skip_ambiguous_values() -> None:
    mixin = MainWindowThemeTabMixin()
    old_theme = SimpleNamespace(FIRST_STYLE="same", SECOND_STYLE="same")
    new_theme = SimpleNamespace(FIRST_STYLE="first", SECOND_STYLE="second")

    replacements = mixin._theme_style_replacements(old_theme, new_theme)

    assert replacements == []

def test_live_theme_joins_named_composite_styles() -> None:
    mixin = MainWindowThemeTabMixin()
    widget = SimpleNamespace(
        property=lambda name: (
            ("OTHER_PAGES_WIDGET_STYLE", "THEME_TAB_FOCUS_STYLE")
            if name == "theme_style_names"
            else None
        )
    )
    theme = SimpleNamespace(
        OTHER_PAGES_WIDGET_STYLE="page",
        THEME_TAB_FOCUS_STYLE="focus",
    )

    style = mixin._get_named_theme_style(cast(Any, widget), theme)

    assert style == "pagefocus"


def test_live_theme_refreshes_auto_size_button_padding() -> None:
    _application = QApplication.instance() or QApplication([])
    button = AutoSizeButton("Test", padding=None)

    button.refresh_theme(SimpleNamespace(autoSizeButtonPadding=(10, 20)))

    assert button._pad_top == 10
    assert button._pad_bottom == 10
    assert button._pad_left == 20
    assert button._pad_right == 20


def test_live_theme_component_scan_does_not_load_parent() -> None:
    from portprotonqt.theme_manager import ThemeWrapper

    mixin = cast(Any, MainWindowThemeTabMixin())
    mixin.theme = ThemeWrapper(SimpleNamespace(__name__="child", HINT_BAR_STYLE="", HINTS_LABEL_STYLE=""))
    mixin.component = SimpleNamespace(theme=None, current_theme_name="old")
    with patch("portprotonqt.theme_manager.load_theme") as load:
        mixin._update_theme_components(mixin.theme, "child")
        load.assert_not_called()
    assert mixin.component.theme is mixin.theme
    assert mixin.component.current_theme_name == "child"


def test_live_theme_only_updates_changed_control_hint_styles() -> None:
    _application = QApplication.instance() or QApplication([])
    mixin = cast(Any, MainWindowThemeTabMixin())
    container = QWidget()
    label = QWidget(container)
    unchanged_style = "QWidget { padding: 1px; }"
    changed_style = "QWidget { padding: 2px; }"
    container.setStyleSheet(unchanged_style)
    with patch.object(container, "setStyleSheet", wraps=container.setStyleSheet) as setter:
        mixin.controlHintsWidget = container
        mixin.hintTextLabels = [label]
        mixin._update_theme_components(
            SimpleNamespace(HINT_BAR_STYLE=unchanged_style, HINTS_LABEL_STYLE=changed_style),
            "standart",
        )
        setter.assert_not_called()
    assert label.styleSheet() == changed_style


def test_live_theme_rebuilds_library_when_layout_mode_changes() -> None:
    mixin = cast(Any, MainWindowThemeTabMixin())
    mixin.refresh_autoinstall_layout = MagicMock()
    layout = object()
    manager = SimpleNamespace(
        gamesListLayout=layout,
        games=[("Game",)],
        rebuild_library_layout=MagicMock(),
    )
    mixin.game_library_manager = manager

    mixin._refresh_theme_library_layout(
        SimpleNamespace(LIBRARY_LAYOUT_MODE="list"),
        SimpleNamespace(LIBRARY_LAYOUT_MODE="grid"),
    )

    manager.rebuild_library_layout.assert_called_once_with("grid")
    mixin.refresh_autoinstall_layout.assert_called_once_with()


def test_vertical_theme_rebuilds_autoinstall_layout() -> None:
    window = cast(Any, AutoInstallMixin())
    window.theme = SimpleNamespace(LIBRARY_LAYOUT_MODE="vertical")
    window.autoInstallContainer = MagicMock()
    window.autoInstallStatusHeader = MagicMock()
    window._set_autoinstall_container_layout = MagicMock()
    window.auto_size_slider = MagicMock()
    window.auto_size_slider.maximum.return_value = 250
    window.autoInstallLoading = False
    window._start_autoinstall_load = MagicMock()
    window.auto_install_tab_index = 1
    window.stackedWidget = MagicMock()
    window.stackedWidget.currentIndex.return_value = 1

    window.refresh_autoinstall_layout()

    window._set_autoinstall_container_layout.assert_called_once_with("vertical")
    window.autoInstallStatusHeader.setVisible.assert_called_once_with(True)
    window.auto_size_slider.setVisible.assert_called_once_with(False)
    assert window.auto_card_width == 250
    assert window.autoInstallLoaded is False
    window._start_autoinstall_load.assert_called_once_with()


def test_vertical_autoinstall_uses_vertical_layout() -> None:
    _application = QApplication.instance() or QApplication([])
    window = cast(Any, AutoInstallMixin())
    window.theme = SimpleNamespace(
        GAME_CARD_VERTICAL={"layout_margins": (1, 2, 3, 4), "layout_spacing": 5}
    )
    window.autoInstallContainer = QWidget()
    window.autoInstallScrollArea = MagicMock()

    window._set_autoinstall_container_layout("vertical")

    assert isinstance(window.autoInstallContainerLayout, QVBoxLayout)
    assert window.autoInstallContainer.property("library_layout_mode") == "vertical"
    assert window.autoInstallContainerLayout.spacing() == 5


def test_horizontal_autoinstall_uses_horizontal_layout() -> None:
    _application = QApplication.instance() or QApplication([])
    window = cast(Any, AutoInstallMixin())
    window.theme = SimpleNamespace(
        GAME_CARD_HORIZONTAL={"layout_margins": (1, 2, 3, 4), "layout_spacing": 6}
    )
    window.autoInstallContainer = QWidget()
    window.autoInstallScrollArea = MagicMock()

    window._set_autoinstall_container_layout("horizontal")

    assert isinstance(window.autoInstallContainerLayout, QHBoxLayout)
    assert window.autoInstallContainer.property("library_layout_mode") == "horizontal"
    assert window.autoInstallContainerLayout.spacing() == 6
    window.autoInstallScrollArea.setVerticalScrollBarPolicy.assert_called_once_with(
        Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    )
    window.autoInstallScrollArea.setHorizontalScrollBarPolicy.assert_called_once_with(
        Qt.ScrollBarPolicy.ScrollBarAsNeeded
    )


def test_autoinstall_card_updates_its_background() -> None:
    window = cast(Any, AutoInstallMixin())
    card = SimpleNamespace(name="Game")
    window.allAutoInstallCards = [card]
    window.autoInstallBackgroundLabel = QLabel()
    window.game_library_manager = SimpleNamespace(
        render_library_background=MagicMock()
    )

    window._on_autoinstall_card_active("Game", True)

    window.game_library_manager.render_library_background.assert_called_once_with(
        window.autoInstallBackgroundLabel, card
    )


def test_library_background_is_removed_when_live_theme_has_no_config(
    monkeypatch: MonkeyPatch,
) -> None:
    _application = QApplication.instance() or QApplication([])
    manager: Any = GameLibraryManager.__new__(GameLibraryManager)
    manager.full_library_open = False
    manager.libraryBackgroundLabel = QLabel()
    manager.theme = SimpleNamespace()
    cover_label = QLabel()
    cover_label.setPixmap(QPixmap(1, 1))
    remove_background = MagicMock()
    monkeypatch.setattr(
        "portprotonqt.game_library_manager.remove_cover_background",
        remove_background,
    )

    manager._update_library_background(SimpleNamespace(coverLabel=cover_label))

    remove_background.assert_called_once_with(manager.libraryBackgroundLabel)


def test_library_creates_background_layer_for_live_theme_switch() -> None:
    _application = QApplication.instance() or QApplication([])
    theme = SimpleNamespace(
        LIBRARY_LAYOUT_MODE="grid",
        LIBRARY_WIDGET_STYLE="",
        LIST_WIDGET_STYLE="",
        SCROLL_STYLE="",
        SLIDER_SIZE_STYLE="",
        TRANSPARENT_BACKGROUND_STYLE="",
    )
    main_window: Any = SimpleNamespace(
        createSearchWidget=lambda: (QWidget(), QLabel()),
        on_slider_released=lambda: None,
        _register_gamepad_tooltip=lambda _widget, _text: None,
    )
    manager = GameLibraryManager(main_window, theme, None)

    manager.create_games_library_widget()

    assert manager.libraryBackgroundLabel is not None
    assert isinstance(manager.gamesLibraryWidget.layout(), QGridLayout)


def test_auto_hide_scroll_area_tracks_horizontal_overflow() -> None:
    _application = QApplication.instance() or QApplication([])
    theme = SimpleNamespace(TRANSPARENT_BACKGROUND_STYLE="", SCROLL_STYLE="")
    scroll_area = AutoHideScrollArea(theme=theme)
    scroll_area.resize(100, 100)
    content = QWidget()
    content_layout = QVBoxLayout(content)
    child = QWidget()
    child.setFixedSize(200, 50)
    content_layout.addWidget(child)
    scroll_area.setWidget(content)
    scroll_area.show()
    QApplication.processEvents()

    scroll_area._update_scroll_needed()
    scroll_area._on_horizontal_scroll(1)

    assert scroll_area._h_scroll_needed is True
    assert scroll_area._h_is_visible is True
    assert scroll_area._h_hide_timer.isActive()


@mark.parametrize("layout_mode", [None, "horizontal", "horizontal_top", "grid"])
@mark.parametrize("content_height", [50, 300])
def test_auto_hide_scroll_area_uses_wheel_for_horizontal_overflow(
    layout_mode: str | None, content_height: int,
) -> None:
    _application = QApplication.instance() or QApplication([])
    theme = SimpleNamespace(TRANSPARENT_BACKGROUND_STYLE="", SCROLL_STYLE="")
    scroll_area = AutoHideScrollArea(theme=theme)
    scroll_area.resize(100, 100)
    content = QWidget()
    content.setMinimumSize(300, content_height)
    content.setProperty("library_layout_mode", layout_mode)
    scroll_area.setWidget(content)
    scroll_area.show()
    QApplication.processEvents()
    scroll_area.horizontalScrollBar().setValue(100)
    scroll_area.verticalScrollBar().setValue(100)
    vertical_value = scroll_area.verticalScrollBar().value()
    event = QWheelEvent(
        QPointF(), QPointF(), QPoint(), QPoint(0, 120),
        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.ScrollUpdate, False,
    )

    scroll_area.wheelEvent(event)

    if content_height == 50 or layout_mode in {"horizontal", "horizontal_top"}:
        assert scroll_area.horizontalScrollBar().value() < 100
        assert scroll_area.verticalScrollBar().value() == vertical_value
    else:
        assert scroll_area.horizontalScrollBar().value() == 100
        assert scroll_area.verticalScrollBar().value() < vertical_value
    scroll_area.close()


@mark.parametrize("layout_mode", ["vertical", "horizontal", "horizontal_top"])
def test_vertical_library_uses_column_layout(layout_mode: str) -> None:
    _application = QApplication.instance() or QApplication([])
    manager: Any = GameLibraryManager.__new__(GameLibraryManager)
    manager.gamesListWidget = QWidget()
    manager.gamesListLayout = QGridLayout(manager.gamesListWidget)
    manager._incremental_add_timer = None
    manager._incremental_add_queue = []
    manager._incremental_new_games_map = {}
    manager._incremental_search_text = ""
    manager.game_card_cache = {}
    manager.pending_images = {}
    manager.theme = SimpleNamespace(
        LIBRARY_LAYOUT_MODE="vertical",
        GAME_CARD_VERTICAL={"layout_margins": (1, 2, 3, 4), "layout_spacing": 5},
        GAME_CARD_HORIZONTAL={"layout_margins": (1, 2, 3, 4), "layout_spacing": 5},
    )
    manager.fullLibraryTile = None
    manager.full_library_open = False
    manager.libraryBackgroundLabel = None
    manager.libraryHeaderWidget = None
    manager.libraryContentLayout = None
    manager.gamesScrollArea = None
    manager.sizeSlider = None
    manager.games = []
    manager.set_games = MagicMock()

    manager.rebuild_library_layout(layout_mode)

    expected_layout = QVBoxLayout if layout_mode == "vertical" else QHBoxLayout
    expected_alignment = (
        Qt.AlignmentFlag.AlignTop if layout_mode == "vertical" else Qt.AlignmentFlag.AlignLeft
    )
    assert isinstance(manager.gamesListLayout, expected_layout)
    assert manager.gamesListLayout.alignment() == expected_alignment
    assert manager.gamesListLayout.contentsMargins().left() == 1
    assert manager.gamesListLayout.spacing() == 5


@mark.parametrize("layout_mode", ["vertical", "horizontal"])
def test_library_search_keeps_results_packed(
    layout_mode: str, monkeypatch: MonkeyPatch,
) -> None:
    application = QApplication.instance() or QApplication([])
    config = {"layout_margins": (0, 0, 0, 0), "layout_spacing": 5}
    theme = SimpleNamespace(
        LIBRARY_LAYOUT_MODE=layout_mode, GAME_CARD_VERTICAL=config,
        GAME_CARD_HORIZONTAL=config, LIBRARY_WIDGET_STYLE="", LIST_WIDGET_STYLE="",
        SCROLL_STYLE="", SLIDER_SIZE_STYLE="", TRANSPARENT_BACKGROUND_STYLE="",
    )
    main_window: Any = SimpleNamespace(
        createSearchWidget=lambda: (QWidget(), QLabel()),
        on_slider_released=lambda: None,
    )
    monkeypatch.setattr(GameLibraryManager, "_create_library_header", lambda _self: QWidget())
    manager = GameLibraryManager(main_window, theme, None)
    manager.create_games_library_widget()
    manager.force_update_cards_library = MagicMock()
    manager.load_visible_images = MagicMock()
    content = manager.gamesListWidget
    assert content is not None
    content.setFixedSize(600, 600)
    cards = [QWidget(content) for _ in range(4)]
    for index, card in enumerate(cards):
        card.setFixedSize(50, 50)
        cast(Any, card).set_animated_cover_paused = MagicMock()
        manager.game_card_cache[(str(index), "")] = card
        assert manager.gamesListLayout is not None
        manager.gamesListLayout.addWidget(card)
    manager.gamesLibraryWidget.show()
    for indices in ([1, 3], [], [0, 1, 2, 3]):
        manager.filtered_games = [(str(index), "", "", "", "", "") for index in indices]
        manager._update_search_results()
        application.processEvents()
        visible_cards = [card for card in cards if card.isVisible()]
        assert visible_cards == [cards[index] for index in indices]
        positions = [card.y() if layout_mode == "vertical" else card.x() for card in visible_cards]
        assert positions == [index * 55 for index in range(len(indices))]
    manager.gamesLibraryWidget.close()

def test_full_library_tile_accepts_async_cover_result() -> None:
    application = QApplication.instance() or QApplication([])
    assert application is not None
    manager: Any = GameLibraryManager.__new__(GameLibraryManager)
    theme = _tile_theme()
    tile = FullLibraryTile(theme)
    manager.fullLibraryTile = tile
    manager._full_library_tile_pixmaps = {}
    manager.theme = theme
    cover = QPixmap(60, 90)
    cover.fill(Qt.GlobalColor.red)

    manager._set_full_library_tile_cover(tile, 0, cover)

    assert not tile.tile_pixmap.isNull()

def test_full_library_tile_uses_card_scale() -> None:
    application = QApplication.instance() or QApplication([])
    assert application is not None
    theme = _tile_theme()
    tile = FullLibraryTile(theme)

    tile.setScale(1.1)

    assert tile.size().toTuple() == (198, 198)

def test_close_full_library_restores_top_layout() -> None:
    manager: Any = GameLibraryManager.__new__(GameLibraryManager)
    manager.full_library_open = True
    manager.rebuild_library_layout = MagicMock()

    assert manager.close_full_library()
    manager.rebuild_library_layout.assert_called_once_with("horizontal_top")

def test_live_theme_reopens_visible_detail_page() -> None:
    mixin = cast(Any, MainWindowThemeTabMixin())
    manager = SimpleNamespace(
        _can_rebuild_after_resize=lambda: True,
        _reopen_current_detail_page=MagicMock(),
    )
    mixin.detail_page_manager = manager

    mixin._refresh_open_detail_page()

    manager._reopen_current_detail_page.assert_called_once_with()

def test_qt_color_scheme_change_applies_confirmed_system_theme(
    monkeypatch: MonkeyPatch,
) -> None:
    mixin = cast(Any, MainWindowThemeTabMixin())
    mixin.system_theme_watcher = SimpleNamespace(_last_light=False)
    mixin._on_system_theme_detected = MagicMock()
    monkeypatch.setattr(
        "portprotonqt.tabs.theme_tab.ui_config.get_theme_variant", lambda: "auto"
    )
    monkeypatch.setattr(
        "portprotonqt.tabs.theme_tab._is_system_light_theme", lambda: True
    )

    mixin._on_qt_color_scheme_changed(Qt.ColorScheme.Light)

    assert mixin.system_theme_watcher._last_light is True
    mixin._on_system_theme_detected.assert_called_once_with(True)

def test_qt_color_scheme_change_ignores_theme_repolish(
    monkeypatch: MonkeyPatch,
) -> None:
    mixin = cast(Any, MainWindowThemeTabMixin())
    mixin._theme_change_in_progress = True
    mixin._on_system_theme_detected = MagicMock()
    monkeypatch.setattr(
        "portprotonqt.tabs.theme_tab.ui_config.get_theme_variant", lambda: "auto"
    )

    mixin._on_qt_color_scheme_changed(Qt.ColorScheme.Light)

    mixin._on_system_theme_detected.assert_not_called()

def test_live_theme_defers_only_hidden_widgets_with_work(monkeypatch: MonkeyPatch) -> None:
    window = MagicMock()
    old_theme = SimpleNamespace()
    theme = SimpleNamespace()
    window.theme = old_theme
    window.current_theme_name = "standart"
    window.theme_manager.get_cached_icon_names.return_value = ({}, {})
    window.theme_manager.apply_theme.return_value = theme
    window.styleSheet.return_value = ""
    window._theme_replacement_cache = {}
    window._theme_update_generation = 0
    window._theme_style_replacements.return_value = []
    window._theme_icon_path_replacements.return_value = []
    window._theme_style_replacer.return_value = lambda style: style
    window._get_named_theme_style.return_value = None
    unchanged = SimpleNamespace(isVisible=lambda: False, styleSheet=lambda: "")
    changed = SimpleNamespace(isVisible=lambda: False, styleSheet=lambda: "old")
    refreshed = SimpleNamespace(
        isVisible=lambda: False, styleSheet=lambda: "", refresh_theme=MagicMock(),
    )
    window.findChildren.return_value = [unchanged, changed, refreshed]
    window._get_named_theme_style.side_effect = (
        lambda widget, _theme: "new" if widget is changed else None
    )
    schedule = MagicMock()
    monkeypatch.setattr("portprotonqt.tabs.theme_tab.QTimer.singleShot", schedule)

    MainWindowThemeTabMixin._apply_theme_live(window, "standart-light")

    schedule.assert_called_once()
    delay, callback = schedule.call_args.args
    assert delay > 0
    window.setUpdatesEnabled.assert_called_with(True)
    window.update.assert_called_once_with()
    window._apply_deferred_theme_updates.assert_not_called()
    callback()
    window._apply_deferred_theme_updates.assert_called_once_with(
        [(changed, "new", None), (refreshed, "", refreshed.refresh_theme)], theme, 1,
    )


@mark.parametrize("child", [False, True])
@mark.parametrize("active", [False, True])
def test_live_theme_restores_input_filters_on_failure(
    monkeypatch: MonkeyPatch, child: bool, active: bool,
) -> None:
    app = MagicMock(spec=QApplication)
    window = MagicMock()
    widget = MagicMock(spec=QWidget) if child else window
    app.activeWindow.return_value = window if active else None
    monkeypatch.setattr(QApplication, "instance", lambda: app)
    widget.setStyleSheet.side_effect = RuntimeError("style failed")

    with raises(RuntimeError, match="style failed"):
        MainWindowThemeTabMixin._set_widget_theme_style(window, widget, "new")

    assert [args[0] for args, _ in app.removeEventFilter.call_args_list] == [window.input_manager, window]
    assert [args[0] for args, _ in app.installEventFilter.call_args_list] == [window, window.input_manager]


def test_live_theme_preserves_filters_with_active_dialog(monkeypatch: MonkeyPatch) -> None:
    app = MagicMock(spec=QApplication)
    app.activeWindow.return_value = MagicMock(spec=QMessageBox)
    monkeypatch.setattr(QApplication, "instance", lambda: app)
    window = MagicMock()
    widget = MagicMock(spec=QWidget)

    MainWindowThemeTabMixin._set_widget_theme_style(window, widget, "new")

    widget.setStyleSheet.assert_called_once_with("new")
    app.removeEventFilter.assert_not_called()
    app.installEventFilter.assert_not_called()


def test_live_theme_rapid_switch_uses_pending_style(monkeypatch: MonkeyPatch) -> None:
    window = MagicMock()
    window.theme = SimpleNamespace(CARD_STYLE="middle")
    window.current_theme_name = "middle"
    window.theme_manager.apply_theme.return_value = SimpleNamespace(CARD_STYLE="last")
    window.theme_manager.get_cached_icon_names.return_value = ({}, {})
    window._theme_update_generation = 1
    window._theme_replacement_cache = {}
    window._theme_style_replacements.return_value = [("middle", "last")]
    window._theme_icon_path_replacements.return_value = []
    window._theme_style_replacer = MainWindowThemeTabMixin()._theme_style_replacer
    window._get_named_theme_style.return_value = None
    window.styleSheet.return_value = ""
    widget = MagicMock(spec=QWidget)
    widget.styleSheet.return_value = "first"
    widget.isVisible.return_value = False
    window.findChildren.return_value = [widget]
    window._pending_theme_updates = [(widget, "middle", None)]
    monkeypatch.setattr(QTimer, "singleShot", MagicMock())

    MainWindowThemeTabMixin._apply_theme_live(window, "last")

    assert window._pending_theme_updates == [(widget, "last", None)]
    widget.setStyleSheet.assert_not_called()


def test_deferred_theme_update_yields_after_expensive_widget(monkeypatch: MonkeyPatch) -> None:
    mixin = cast(Any, MainWindowThemeTabMixin())
    mixin._theme_update_generation = 1
    first, second = MagicMock(), MagicMock()
    schedule = MagicMock()
    monkeypatch.setattr(QTimer, "singleShot", schedule)
    monkeypatch.setattr("portprotonqt.tabs.theme_tab.THEME_STYLE_BATCH_BUDGET_MS", 0)
    monkeypatch.setattr("portprotonqt.tabs.theme_tab.isValid", lambda _widget: True)
    updates = [(first, "a", None), (second, "b", None)]

    mixin._apply_deferred_theme_updates(updates, object(), 1)

    first.setStyleSheet.assert_called_once_with("a")
    second.setStyleSheet.assert_not_called()
    schedule.assert_called_once()
    schedule.call_args.args[1]()
    second.setStyleSheet.assert_called_once_with("b")
    assert not updates


def test_deferred_theme_update_applies_current_generation(
    monkeypatch: MonkeyPatch,
) -> None:
    mixin = cast(Any, MainWindowThemeTabMixin())
    mixin._theme_update_generation = 2
    widget = MagicMock()
    widget.styleSheet.return_value = "old"
    refresh_theme = MagicMock()
    theme = object()
    monkeypatch.setattr("portprotonqt.tabs.theme_tab.isValid", lambda _widget: True)

    mixin._apply_deferred_theme_updates(
        [(widget, "new", refresh_theme)], theme, 2
    )

    refresh_theme.assert_called_once_with(theme)
    widget.setStyleSheet.assert_called_once_with("new")

def test_deferred_theme_update_ignores_old_generation() -> None:
    mixin = cast(Any, MainWindowThemeTabMixin())
    mixin._theme_update_generation = 2
    widget = MagicMock()

    mixin._apply_deferred_theme_updates([(widget, "new", None)], object(), 1)

    widget.setStyleSheet.assert_not_called()

def test_deferred_theme_update_skips_deleted_widget(
    monkeypatch: MonkeyPatch,
) -> None:
    mixin = cast(Any, MainWindowThemeTabMixin())
    mixin._theme_update_generation = 1
    widget = MagicMock()
    refresh_theme = MagicMock()
    monkeypatch.setattr("portprotonqt.tabs.theme_tab.isValid", lambda _widget: False)

    mixin._apply_deferred_theme_updates(
        [(widget, "new", refresh_theme)], object(), 1
    )

    refresh_theme.assert_not_called()
    widget.setStyleSheet.assert_not_called()

def test_game_card_animation_refresh_supports_all_modes() -> None:
    config = {
        "default_border_width": 1,
        "hover_border_width": 4,
        "focus_border_width": 6,
        "pulse_min_border_width": 3,
        "pulse_max_border_width": 5,
        "thickness_anim_duration": 10,
        "pulse_anim_duration": 10,
        "gradient_anim_duration": 10,
        "gradient_start_angle": 360,
        "gradient_end_angle": 0,
        "default_scale": 1.0,
        "hover_scale": 1.1,
        "focus_scale": 1.05,
        "scale_anim_duration": 10,
    }
    card = cast(Any, QObject())
    card._hovered = True
    card._focused = False
    card.update = MagicMock()
    card.card_layout_cfg = {}
    animations = GameCardAnimations(card, SimpleNamespace(GAME_CARD_ANIMATION=config))

    for animation_type in ("gradient", "glow", "fill", "stripe", "scale", "scale_fill"):
        card.card_layout_cfg = {"card_animation_type": animation_type}
        theme = SimpleNamespace(
            GAME_CARD_ANIMATION={**config, "card_animation_type": animation_type}
        )
        animations.refresh_theme(theme)
        expected_scale = 1.1 if animation_type in {"scale", "scale_fill"} else 1.0
        assert card._scale == expected_scale
        assert animations.theme is theme

    animations.cleanup()

def test_game_card_animation_type_uses_layout_override() -> None:
    card = SimpleNamespace(
        card_layout_cfg={
            "card_animation_type": "scale",
            "hover_scale": 1.055,
            "hover_border_width": 6,
            "fill_alpha": 40,
        }
    )
    theme = SimpleNamespace(
        GAME_CARD_ANIMATION={
            "card_animation_type": "gradient",
            "hover_scale": 1.1,
            "hover_border_width": 8,
            "fill_alpha": 90,
            "focus_scale": 1.05,
        }
    )

    animations = GameCardAnimations(card, theme)

    assert animations._animation_type() == "scale"
    assert animations._config_value("hover_scale") == 1.055
    assert animations._config_value("hover_border_width") == 6
    assert animations._optional_config_value("fill_alpha", 0) == 40
    assert animations._config_value("focus_scale") == 1.05


def test_game_card_animation_type_defaults_to_gradient() -> None:
    card = SimpleNamespace(card_layout_cfg={})
    theme = SimpleNamespace(
        GAME_CARD_ANIMATION={"card_animation_type": "scale_fill"}
    )

    assert GameCardAnimations(card, theme)._animation_type() == "gradient"


def test_inherited_card_layout_uses_theme_card_animation() -> None:
    overrides = {
        "GAME_CARD_LIST": {"card_animation_type": "glow"},
    }
    theme = SimpleNamespace(
        GAME_CARD_GRID={"cover_radius": 15, "border_radius": 18},
        border_radius_card="4px",
        get_theme_override=lambda name: overrides.get(name),
    )

    config = GameCard._get_layout_config(theme, "GAME_CARD_GRID")

    assert config["card_animation_type"] == "glow"
    assert config["cover_radius"] == 4
    assert config["border_radius"] == 4


def test_inherited_card_layout_uses_global_animation_as_last_fallback() -> None:
    theme = SimpleNamespace(
        GAME_CARD_GRID={},
        GAME_CARD_ANIMATION={"card_animation_type": "glow"},
        border_radius_card="4px",
        get_theme_override=lambda _name: None,
    )

    assert GameCard._get_layout_config(
        theme, "GAME_CARD_GRID"
    )["card_animation_type"] == "glow"

def test_game_card_click_uses_select_callback() -> None:
    select_callback = MagicMock()
    card = SimpleNamespace(
        name="Game",
        description="Description",
        cover_path="cover.png",
        appid="1",
        controller_support="full",
        exec_line="game.exe",
        last_launch="today",
        formatted_playtime="1 hour",
        playtime_seconds=3600,
        protondb_tier="gold",
        game_source="steam",
        anticheat_status="supported",
        anticheat_slug="anti-cheat",
        ppdb_id="report",
        ppdb_rating="platinum",
        protondb_appid="1",
        autoinstall_exe_name="",
        select_callback=select_callback,
        _get_missing_executable_path=lambda: "",
        context_menu_manager=None,
    )

    GameCard.click(cast(Any, card))

    select_callback.assert_called_once()
    assert select_callback.call_args.args[0]["name"] == "Game"


def test_missing_game_card_click_offers_repair() -> None:
    card = SimpleNamespace(
        _get_missing_executable_path=lambda: "/missing/game.exe",
        context_menu_manager=MagicMock(),
        select_callback=MagicMock(),
    )

    GameCard.click(cast(Any, card))

    card.context_menu_manager.handle_missing_executable.assert_called_once_with(card)
    card.select_callback.assert_not_called()

def test_game_card_theme_refresh_updates_hidden_badge_styles() -> None:
    card = MagicMock()
    card.list_layout = False
    card.protondb_tier = "gold"
    card.ppdb_id = "report"
    card.ppdb_rating = "Platinum"
    card.anticheat_status = "Supported"
    card.getAntiCheatText.return_value = "Supported"
    card.current_theme_name = "new-theme"
    animation_config = {"card_animation_type": "gradient"}
    card.theme = SimpleNamespace(
        GAME_CARD_ANIMATION=animation_config,
        COMPACT_CARD={},
        favoriteLabelSize=(24, 24),
        favoriteLabelIconSize=18,
    )
    card.card_layout_cfg = {}
    card._get_layout_config.side_effect = lambda selected_theme, name: getattr(
        selected_theme, name, {}
    )
    theme = SimpleNamespace(
        GAME_CARD_GRID={},
        GAME_CARD_ANIMATION=animation_config,
        COMPACT_CARD={},
        favoriteLabelSize=(24, 24),
        favoriteLabelIconSize=18,
        shadow_blur_radius=10,
        color_shadow_card="#000000",
        shadow_offset=(0, 1),
        GAME_CARD_WINDOW_STYLE="card",
        COVER_LABEL_STYLE="cover",
        GAME_CARD_NAME_LABEL_STYLE="name",
        STEAM_BADGE_STYLE="steam",
        missing_exe_cover_opacity=0.5,
        get_protondb_badge_style=lambda _tier: "protondb",
        get_ppdb_badge_style=lambda _rating: "ppdb",
        get_anticheat_badge_style=lambda _status: "anticheat",
        get_source_corner_config=lambda: {},
    )

    GameCard.refresh_theme(card, theme)

    card.protondbLabel.setStyleSheet.assert_called_once_with("protondb")
    card.ppdbLabel.setStyleSheet.assert_called_once_with("ppdb")
    card.anticheatLabel.setStyleSheet.assert_called_once_with("anticheat")
    card.animations.refresh_theme.assert_not_called()
    card.update_scale.assert_not_called()


def test_horizontal_card_can_use_vertical_geometry() -> None:
    card = SimpleNamespace(
        horizontal_layout=True,
        card_layout_cfg={"card_orientation": "vertical"},
    )
    grid_config = {"cover_aspect_ratio": 1.5, "card_height_ratio": 1.8}

    config = GameCard._get_card_geometry_config(
        cast(Any, card), SimpleNamespace(GAME_CARD_GRID=grid_config)
    )

    assert config is grid_config
    card.card_layout_cfg = {"cover_aspect_ratio": 0.62}
    assert GameCard._get_card_geometry_config(
        cast(Any, card), SimpleNamespace(GAME_CARD_GRID=grid_config)
    ) is card.card_layout_cfg


def test_vertical_horizontal_card_does_not_require_grid_config() -> None:
    card = SimpleNamespace(
        horizontal_layout=True,
        card_layout_cfg={"card_orientation": "vertical"},
    )

    assert GameCard._get_card_geometry_config(
        cast(Any, card), SimpleNamespace()
    ) == {}


def test_horizontal_card_orientation_overrides_theme(
    monkeypatch: MonkeyPatch,
) -> None:
    card = SimpleNamespace(
        horizontal_layout=True,
        card_layout_cfg={"card_orientation": "vertical"},
    )
    monkeypatch.setattr(
        library_tab_module.ui_config,
        "get_horizontal_card_orientation",
        lambda _theme_mode: "horizontal",
    )

    assert GameCard._get_card_geometry_config(
        cast(Any, card), SimpleNamespace(GAME_CARD_GRID={})
    ) is card.card_layout_cfg


def test_source_corner_does_not_shadow_generic_theme_refresh() -> None:
    assert hasattr(SourceCorner, "refresh_source_theme")
    assert not hasattr(SourceCorner, "refresh_theme")

def test_source_corner_refresh_updates_ribbon_colors() -> None:
    _application = QApplication.instance() or QApplication([])
    corner = SourceCorner(
        config={"ribbon_color": "#111111", "ribbon_fold_color": "#222222"}
    )

    corner.refresh_source_theme(
        {"ribbon_color": "#eeeeee", "ribbon_fold_color": "#dddddd"}, None
    )

    assert corner._color.name() == "#eeeeee"
    assert corner._fold_color.name() == "#dddddd"

def test_library_source_filter_stays_top_aligned_without_checkbox(
    monkeypatch: MonkeyPatch,
) -> None:
    _application = QApplication.instance() or QApplication([])
    window = MainWindow.__new__(MainWindow)
    test_window = cast(Any, window)
    test_window.theme = SimpleNamespace(CHECKBOX_STYLE="", SOURCE_FILTER_STYLE="")
    test_window._create_library_combo = lambda labels, _tooltip: QComboBox()
    test_window._set_combo_current_key = lambda *_args: None
    test_window._register_gamepad_tooltip = lambda *_args: None
    monkeypatch.setattr(game_config, "get_sort_method", lambda: "last_launch")
    monkeypatch.setattr(game_config, "get_display_filter", lambda: "gog")
    monkeypatch.setattr(game_config, "get_only_installed", lambda: False)
    monkeypatch.setattr(library_tab_module.ui_config, "get_badge_view_mode", lambda: "detailed")
    monkeypatch.setattr(library_tab_module.ui_config, "get_economy_mode", lambda: False)
    controls_widget = QWidget()
    controls_layout = QGridLayout(controls_widget)

    LibraryMixin._add_library_filter_controls(window, controls_layout)

    display_filter_item = controls_layout.itemAtPosition(1, 0)
    assert display_filter_item is not None
    assert display_filter_item.widget() is test_window.gamesDisplayCombo
    assert controls_layout.columnCount() == 1
    for row, widget in enumerate((
        test_window.gamesSortCombo, test_window.gamesDisplayCombo,
        test_window.gamesBadgeViewCombo, test_window.gamesLayoutCombo,
        test_window.onlyInstalledCheckBox,
    )):
        assert controls_layout.indexOf(widget) >= 0
        assert controls_layout.getItemPosition(controls_layout.indexOf(widget)) == (row, 0, 1, 1)
    controls_widget.show()
    _application.processEvents()
    expanded_height = controls_widget.sizeHint().height()
    test_window.onlyInstalledCheckBox.hide()
    position_target = SimpleNamespace(
        libraryControlsWidget=controls_widget,
        libraryControlsButton=SimpleNamespace(
            height=lambda: 30,
            width=lambda: 30,
            mapTo=lambda _parent, point: point,
        ),
        width=lambda: 1000,
    )

    LibraryMixin._position_library_controls_widget(cast(Any, position_target))

    assert controls_widget.height() < expanded_height

def test_downloads_tab_is_hidden_without_downloads() -> None:
    tab_button = SimpleNamespace(setVisible=MagicMock())
    window = SimpleNamespace(
        downloadActiveCard=SimpleNamespace(isHidden=lambda: True),
        downloadQueuedTable=SimpleNamespace(rowCount=lambda: 0),
        downloadCompletedTable=SimpleNamespace(rowCount=lambda: 0),
        tabButtons={6: tab_button},
        stackedWidget=SimpleNamespace(currentIndex=lambda: 0),
        switchTab=MagicMock(),
    )

    GOGMixin._update_downloads_tab_visibility(cast(Any, window))

    tab_button.setVisible.assert_called_once_with(False)

def test_downloads_tab_is_visible_with_completed_download() -> None:
    tab_button = SimpleNamespace(setVisible=MagicMock())
    window = SimpleNamespace(
        downloadActiveCard=SimpleNamespace(isHidden=lambda: True),
        downloadQueuedTable=SimpleNamespace(rowCount=lambda: 0),
        downloadCompletedTable=SimpleNamespace(rowCount=lambda: 1),
        tabButtons={6: tab_button},
        stackedWidget=SimpleNamespace(currentIndex=lambda: 0),
        switchTab=MagicMock(),
    )

    GOGMixin._update_downloads_tab_visibility(cast(Any, window))

    tab_button.setVisible.assert_called_once_with(True)

def test_library_controls_animation_ignores_game_card_scale_duration() -> None:
    theme = SimpleNamespace(GAME_CARD_ANIMATION={"scale_anim_duration": 10})

    assert _animation_duration(theme, 150) == 150

def test_library_controls_animation_uses_own_duration() -> None:
    theme = SimpleNamespace(
        GAME_CARD_ANIMATION={
            "library_controls_anim_duration": 220,
            "scale_anim_duration": 10,
        },
    )

    assert _animation_duration(theme, 150) == 220

def test_switch_tab_closes_library_controls_when_leaving_library() -> None:
    class Button:
        def __init__(self) -> None:
            self.checked = False

        def isVisible(self) -> bool:
            return True

        def setChecked(self, checked: bool) -> None:
            self.checked = checked

    class Stack:
        def __init__(self) -> None:
            self.index = 0

        def setCurrentIndex(self, index: int) -> None:
            self.index = index

        def currentIndex(self) -> int:
            return self.index

    window = SimpleNamespace(
        tabButtons={0: Button(), 1: Button()},
        stackedWidget=Stack(),
        auto_install_tab_index=-1,
        system_tab_index=-1,
        library_controls_closed=False,
    )
    window._close_library_controls = lambda: setattr(
        window,
        "library_controls_closed",
        True,
    )

    MainWindow.switchTab(cast(Any, window), 1)

    assert window.library_controls_closed is True

def test_library_search_keeps_expanded_for_active_virtual_keyboard(monkeypatch: MonkeyPatch) -> None:
    class Window(LibraryMixin):
        pass

    search_edit = object()
    animation = SimpleNamespace(expanded=False, collapsed=False)
    keyboard = SimpleNamespace(
        current_input_widget=search_edit,
        isVisible=lambda: True,
    )
    window: Any = Window()
    window.searchEdit = search_edit
    window.searchAnimation = animation
    window.keyboard = keyboard
    window._center_collapsed_search_icon = lambda: None
    animation.expand = lambda: setattr(animation, "expanded", True)
    animation.collapse = lambda: setattr(animation, "collapsed", True)
    monkeypatch.setattr(library_tab_module.QTimer, "singleShot", lambda _ms, callback: callback())

    handler = window._wrap_search_focus_event(lambda _event: None, False)
    handler(object())

    assert animation.collapsed is False

def test_autoinstall_search_keeps_expanded_for_active_virtual_keyboard(monkeypatch: MonkeyPatch) -> None:
    class Window(AutoInstallMixin):
        pass

    search_edit = object()
    animation = SimpleNamespace(expanded=False, collapsed=False)
    keyboard = SimpleNamespace(
        current_input_widget=search_edit,
        isVisible=lambda: True,
    )
    window: Any = Window()
    window.autoInstallSearchLineEdit = search_edit
    window.autoInstallSearchAnimation = animation
    window.keyboard = keyboard
    window._center_collapsed_autoinstall_search_icon = lambda: None
    animation.expand = lambda: setattr(animation, "expanded", True)
    animation.collapse = lambda: setattr(animation, "collapsed", True)
    monkeypatch.setattr(autoinstall_tab_module.QTimer, "singleShot", lambda _ms, callback: callback())

    handler = window._wrap_autoinstall_search_focus_event(lambda _event: None, False)
    handler(object())

    assert animation.collapsed is False

def test_autoinstall_search_uses_card_names() -> None:
    class Window(AutoInstallMixin):
        pass

    class FakeSearchEdit:
        def __init__(self, text: str) -> None:
            self._text = text

        def text(self) -> str:
            return self._text

    class FakeCard:
        def __init__(self, name: str, description: str) -> None:
            self.name = name
            self.description = description
            self.visible = False

        def setVisible(self, visible: bool) -> None:
            self.visible = visible

    window: Any = Window()
    target_card = FakeCard("VK Play", "Launcher for the VK Play game library.")
    other_card = FakeCard("Another Game", "Different installer.")
    window.allAutoInstallCards = [target_card, other_card]
    window.autoInstallSearchLineEdit = FakeSearchEdit("vk")
    window.autoInstallContainerLayout = SimpleNamespace(invalidate=lambda: None)
    window.autoInstallContainer = SimpleNamespace(updateGeometry=lambda: None)
    window.autoInstallScrollArea = SimpleNamespace(updateGeometry=lambda: None)

    window.filterAutoInstallGames()

    assert target_card.visible is True
    assert other_card.visible is False

def test_tab_methods_resolve_from_expected_modules() -> None:
    for mixin, method_names in TAB_METHODS.items():
        for method_name in method_names:
            assert getattr(MainWindow, method_name) is getattr(mixin, method_name)
            assert method_name not in MainWindow.__dict__

def test_theme_store_methods_resolve_from_store_mixin() -> None:
    assert issubclass(ThemeMixin, ThemeStoreMixin)
    for method_name in THEME_STORE_METHODS:
        assert getattr(MainWindow, method_name) is getattr(ThemeStoreMixin, method_name)
        assert method_name not in ThemeMixin.__dict__


def test_custom_theme_file_change_reloads_active_theme() -> None:
    manager = MagicMock()
    manager.is_custom_theme.return_value = True
    window = SimpleNamespace(
        current_theme_name="console",
        theme_manager=manager,
        _apply_theme_live=MagicMock(),
        _watch_active_theme_files=MagicMock(),
    )

    ThemeMixin._reload_active_theme(cast(Any, window))

    manager.invalidate_theme.assert_called_once_with("console")
    window._apply_theme_live.assert_called_once_with("console")
    window._watch_active_theme_files.assert_called_once_with()

def test_tabs_package_exports_tab_mixins() -> None:
    import portprotonqt.tabs as tabs

    for mixin in TAB_METHODS:
        assert getattr(tabs, mixin.__name__) is mixin

def test_autoinstall_script_name_supports_spaced_paths(tmp_path: Path) -> None:
    script_path = tmp_path / "Game Installer.ppai"
    script_path.touch()
    manager = DetailPageManager.__new__(DetailPageManager)

    script_name = manager._extract_script_name(f"autoinstall:{shlex.quote(str(script_path))}")

    assert script_name == str(script_path)

def test_open_local_autoinstall_card_uses_autoinstall_page(tmp_path: Path) -> None:
    script_path = tmp_path / "Game Installer.ppai"
    script_path.touch()
    opened = []

    class FakePortProtonAPI:
        def read_local_autoinstall_metadata(self, path: str) -> dict[str, str]:
            assert path == str(script_path)
            return {"name": "Game", "description": "Description"}

    class FakeThemeManager:
        def get_icon(self, *args: Any, **kwargs: Any) -> str:
            return ""

    class FakeDetailPageManager:
        def openAutoInstallDetailPage(self, game_data: dict, return_tab_index: int = 1) -> None:
            opened.append((game_data, return_tab_index))

    window: Any = MainWindow.__new__(MainWindow)
    window.portproton_api = FakePortProtonAPI()
    window.theme_manager = FakeThemeManager()
    window.detail_page_manager = FakeDetailPageManager()

    window.open_local_autoinstall_card(str(script_path))

    game_data, return_tab_index = opened[0]
    assert game_data["name"] == "Game"
    assert game_data["exec_line"] == f"autoinstall:{shlex.quote(str(script_path))}"
    assert return_tab_index == 0

@mark.parametrize("native", [False, True])
def test_open_game_detail_starts_pending_log(tmp_path: Path, native: bool) -> None:
    exe_path = tmp_path / "Game.exe"
    exe_path.touch()
    started = []

    class FakeDetailPageManager:
        _debug_log_button = object()

        def openGameDetailPage(self, _game_data: dict) -> None:
            return

        def _start_debug_log(self, path: str, button: object) -> None:
            started.append((path, button))

    class FakeStackedWidget:
        def currentIndex(self) -> int:
            return 0

        def currentWidget(self) -> None:
            return None

    window: Any = MainWindow.__new__(MainWindow)
    window.detail_page_manager = FakeDetailPageManager()
    window.stackedWidget = FakeStackedWidget()
    window.currentDetailPage = None
    target = "native://" + str(tmp_path / "Native Game.desktop") if native else str(exe_path)
    window._pending_log_exe = target

    window.openGameDetailPage({"name": "Game", "exec_line": target})

    assert started == [(target, window.detail_page_manager._debug_log_button)]
    assert window._pending_log_exe is None

def test_launch_exe_skips_library_load_for_ppai() -> None:
    window: Any = MainWindow.__new__(MainWindow)
    window._loading_games = False
    window.launch_exe = "/tmp/Game Installer.ppai"

    window.loadGames()

    assert window._loading_games is False

def test_meson_installs_tab_modules() -> None:
    meson_build = Path("portprotonqt/meson.build").read_text(encoding="utf-8")
    expected_files = (
        "tabs/autoinstall_tab.py",
        "tabs/library_tab.py",
        "tabs/settings_tab.py",
        "tabs/theme_store.py",
        "tabs/theme_store_workers.py",
        "tabs/theme_tab.py",
        "tabs/wine_tab.py",
    )

    for file_name in expected_files:
        assert file_name in meson_build

class FakeComboBox:
    def __init__(self, items: list[tuple[str, object]], current_index: int = 0) -> None:
        self.items = items
        self.current_index = current_index

    def findData(self, value: object) -> int:
        return next(
            (index for index, item in enumerate(self.items) if item[1] == value),
            -1,
        )

    def addItem(self, text: str, data: object) -> None:
        self.items.append((text, data))

    def currentIndex(self) -> int:
        return self.current_index

    def setCurrentIndex(self, index: int) -> None:
        self.current_index = index

    def removeItem(self, index: int) -> None:
        self.items.pop(index)

class FakeInputManager:
    def __init__(self) -> None:
        self.suspended = False

    def suspend_gamepad_polling(self) -> None:
        self.suspended = True

    def resume_gamepad_polling(self) -> None:
        self.suspended = False

class FakeButton:
    def __init__(self) -> None:
        self.text = ""
        self.icon = None

    def setText(self, text: str) -> None:
        self.text = text

    def setIcon(self, icon: object) -> None:
        self.icon = icon

class FakeThemeManager:
    def get_icon(self, _name: str, as_path: bool = False) -> str:
        return "icon.svg"

class FakeTimer:
    def __init__(self, _parent: object) -> None:
        self.interval = 0

    @property
    def timeout(self) -> "FakeTimer":
        return self

    def connect(self, _callback: object) -> None:
        pass

    def start(self, interval: int) -> None:
        self.interval = interval

class FakeSignal:
    def __init__(self) -> None:
        self._callbacks: list[Any] = []

    def connect(self, callback: Any) -> None:
        self._callbacks.append(callback)

    def emit(self) -> None:
        for callback in self._callbacks:
            callback()

class FakeWorker:
    def __init__(self) -> None:
        self.finished = FakeSignal()

class FakeDetailPageManager:
    def __init__(self) -> None:
        self.opened_data: dict | None = None

    def openAutoInstallDetailPage(self, game_data: dict) -> None:
        self.opened_data = dict(game_data)

def test_stop_running_game_analyzes_before_stop_command_failure(
    monkeypatch: MonkeyPatch,
) -> None:
    window: Any = MainWindow.__new__(MainWindow)
    events = []
    window.current_running_button = None
    window.game_processes = [MagicMock()]
    window.checkProcessTimer = None
    monkeypatch.setattr(window, "_analyze_short_launch", lambda: events.append("analyze"))
    monkeypatch.setattr(window, "_terminate_game_processes", lambda: events.append("terminate"))
    monkeypatch.setattr(
        window, "_run_portproton_stop_command",
        lambda: events.append("portproton-stop") or False,
    )
    monkeypatch.setattr(window, "resetPlayButton", lambda: events.append("reset"))

    assert window.stop_running_game() is False
    assert events == ["analyze", "terminate", "portproton-stop", "reset"]
    assert window.game_processes == []

@mark.parametrize("confirm, exit_code", [(False, 0), (True, 0), (True, 1)])
def test_switch_game_from_exe_dialog(
    monkeypatch: MonkeyPatch, tmp_path: Path, confirm: bool, exit_code: int,
) -> None:
    window: Any = MainWindow.__new__(MainWindow)
    window.start_sh = ["portproton"]
    window.game_processes = [MagicMock()]
    window.target_exe = "previous.exe"
    window.checkProcessTimer = None
    _application = QApplication.instance() or QApplication([])
    icon = QIcon(QPixmap(16, 16))
    window.theme_manager = MagicMock()
    window.theme_manager.get_icon.side_effect = lambda _name, as_path=False: str(tmp_path / "play.svg") if as_path else icon
    executable = tmp_path / "next.exe"
    executable.touch()

    message_box = MagicMock(spec=QMessageBox)
    switch, cancel = QPushButton(), MagicMock()
    message_box.return_value.addButton.side_effect = [switch, cancel]
    message_box.return_value.clickedButton.return_value = switch if confirm else cancel
    monkeypatch.setattr(main_window_module, "QMessageBox", message_box)
    process = MagicMock(spec=main_window_module.QProcess)
    process_type = MagicMock(spec=main_window_module.QProcess, return_value=process)
    monkeypatch.setattr(main_window_module, "QProcess", process_type)
    timer = MagicMock()
    monkeypatch.setattr(main_window_module, "QTimer", lambda _: timer)
    terminate = MagicMock()
    monkeypatch.setattr(window, "_terminate_game_processes", terminate)
    monkeypatch.setattr(window, "_has_running_game_process", lambda: False)
    monkeypatch.setattr(window, "resetPlayButton", MagicMock())

    window.toggleGame(str(executable))
    assert switch.icon().cacheKey() == icon.cacheKey()
    message_box.return_value.setDefaultButton.assert_called_once_with(cancel)
    launch = MagicMock()
    monkeypatch.setattr(window, "toggleGame", launch)
    assert terminate.call_count == int(confirm)
    if confirm:
        process.start.assert_called_once_with("portproton", ["cli", "--stop"])
        check = timer.timeout.connect.call_args.args[0]
        process.state.return_value = process_type.ProcessState.Running
        check()
        launch.assert_not_called()
        process.state.return_value = process_type.ProcessState.NotRunning
        process.exitStatus.return_value = process_type.ExitStatus.NormalExit
        process.exitCode.return_value = exit_code
        check()
    assert message_box.warning.call_count == int(exit_code != 0)
    if confirm and not exit_code:
        launch.assert_called_once_with(str(executable), None, None)
    else:
        launch.assert_not_called()


def test_terminate_game_processes_kills_launcher(monkeypatch: MonkeyPatch) -> None:
    process = MagicMock(pid=1234)
    process.poll.return_value = None
    window: Any = MainWindow.__new__(MainWindow)
    window.game_processes = [process]
    kill_group = MagicMock()
    monkeypatch.setattr("portprotonqt.main_window.os.getpgid", lambda _pid: 4321)
    monkeypatch.setattr("portprotonqt.main_window.os.killpg", kill_group)

    window._terminate_game_processes()

    kill_group.assert_called_once_with(4321, main_window_module.signal.SIGTERM)
    process.kill.assert_called_once_with()

def test_dxvk_incompatibility_reports_after_manual_stop(
    monkeypatch: MonkeyPatch,
) -> None:
    window: Any = MainWindow.__new__(MainWindow)
    reports = []
    launch = SimpleNamespace(executable="/games/game.exe", duration=60.0)
    window.portproton_location = "/portproton"
    window.compatibility_report_ready = SimpleNamespace(emit=lambda *args: reports.append(args))
    monkeypatch.setattr(
        "portprotonqt.main_window.has_dxvk_vulkan_incompatibility",
        lambda _path: True,
    )
    monkeypatch.setattr(
        "portprotonqt.main_window.analyze_launch",
        lambda _launch, _path, _loaders: "forced report",
    )

    window._build_compatibility_report(launch, stopped_by_user=True)

    assert reports == [("forced report", launch.executable)]

def test_disabled_crash_reports_skip_launch_analysis(
    monkeypatch: MonkeyPatch,
) -> None:
    window: Any = MainWindow.__new__(MainWindow)
    started = []
    monkeypatch.setattr(
        "portprotonqt.main_window.ui_config.get_crash_reports_enabled",
        lambda: False,
    )
    monkeypatch.setattr(
        "portprotonqt.main_window.Thread",
        lambda **_kwargs: SimpleNamespace(start=lambda: started.append(True)),
    )

    window._analyze_short_launch()

    assert started == []

def test_launch_marker_starts_crash_timer(monkeypatch: MonkeyPatch) -> None:
    window: Any = MainWindow.__new__(MainWindow)
    window.launch_output_queue = Queue()
    window.game_launch_started = False
    window.game_launch_monotonic = None
    window.wine_download_seen = False
    monkeypatch.setattr("portprotonqt.main_window.time.monotonic", lambda: 90.0)

    state = window._parse_process_status_line("PORTPROTONQT_GAME_LAUNCH_STARTED")
    window.launch_output_queue.put(state)
    window._drain_launch_output_progress()

    assert window.game_launch_monotonic == 90.0
    assert window.game_launch_started is True


def test_exit_marker_does_not_become_download_progress() -> None:
    window: Any = MainWindow.__new__(MainWindow)
    window.launch_output_queue = Queue()
    window.wine_download_seen = False
    window.game_launch_started = True
    window.launch_output_queue.put(window._parse_process_status_line("PORTPROTONQT_GAME_EXIT_CODE=5"))

    assert not window._drain_launch_output_progress()
    assert window.game_command_exit_code == 5
    assert not window.wine_download_seen


def test_launch_report_retains_wine_diagnostics_after_cleanup(monkeypatch: MonkeyPatch) -> None:
    window: Any = MainWindow.__new__(MainWindow)
    window.launch_output_queue = Queue()
    window.game_wine_environment = {}
    window.wine_download_seen = False
    window.game_start_exe = "/games/game.exe"
    window.game_launch_monotonic = 1.0
    window.game_processes = []
    process = SimpleNamespace(stdout=[
        "WINELOADER=/runtime/with spaces/wine\n", "WINE_LIBRARY_PATH=/runtime/lib\n",
        "PORTPROTONQT_GAME_EXIT_CODE=1\n",
    ])
    threads = []
    monkeypatch.setattr("portprotonqt.main_window.ui_config.get_crash_reports_enabled", lambda: True)
    monkeypatch.setattr(
        "portprotonqt.main_window.Thread",
        lambda **kwargs: SimpleNamespace(start=lambda: threads.append(kwargs["args"])),
    )

    window._read_launch_output(process)
    assert not window._drain_launch_output_progress()
    window._analyze_short_launch()
    window.game_wine_environment.clear()

    launch, _stopped = threads[0]
    assert launch.exit_code == 1
    assert launch.wine_environment == {"WINELOADER": "/runtime/with spaces/wine"}


def test_game_lifetime_excludes_launcher_cleanup(monkeypatch: MonkeyPatch) -> None:
    window: Any = MainWindow.__new__(MainWindow)
    window.game_start_exe = "/games/Game.exe"
    window.game_start_time = main_window_module.datetime.now()
    window.game_process_search_started = 1.0
    window.game_processes = [SimpleNamespace(poll=lambda: None)]
    scan = MagicMock(side_effect=[{(123, 1.0): "/games/Game.exe"},
                                  {(124, 2.0): "/games/Engine.exe"}, {}, {}])
    primary = MagicMock()
    primary.create_time.return_value = 1.0
    primary.status.return_value = "running"
    engine = MagicMock()
    engine.create_time.return_value = 2.0
    engine.status.return_value = "running"
    tracked = {123: primary, 124: engine}
    times = iter([100.0, 102.0])
    monkeypatch.setattr(main_window_module, "get_running_game_processes", scan)
    monkeypatch.setattr(main_window_module.psutil, "Process", tracked.__getitem__)
    monkeypatch.setattr(main_window_module.time, "monotonic", lambda: next(times))

    assert window._has_running_game_process()
    assert window._has_running_game_process()
    scan.assert_called_once_with("/games/Game.exe", 1.0)
    primary.status.return_value = main_window_module.psutil.STATUS_ZOMBIE
    assert window._has_running_game_process()
    assert window.game_observed_processes == {(124, 2.0): "/games/Engine.exe"}
    assert window._has_running_game_process()
    assert scan.call_count == 2
    engine.create_time.return_value = 3.0
    assert window._has_running_game_process()
    assert window._has_running_game_process()
    assert window.game_observed_started == 100.0
    assert window.game_process_exit_monotonic == 102.0


def test_running_button_updates_only_on_state_or_theme_change() -> None:
    window: Any = MainWindow.__new__(MainWindow)
    button = MagicMock()
    window.current_running_button = button
    window.current_theme_name = "standart"
    window.theme_manager = MagicMock()
    window.wine_download_status = "Downloading"
    window.wine_download_percent = 0.0

    window._set_running_button_stop()
    window._set_running_button_stop()
    button.setIcon.assert_called_once()
    window.current_theme_name = "classic"
    window._set_running_button_stop()
    assert button.setIcon.call_count == 2
    window._set_running_button_progress()
    window._set_running_button_stop()
    window._set_running_button_stop()
    assert button.setIcon.call_count == 4
    assert [call.args[0] for call in window.theme_manager.get_icon.call_args_list] == [
        "stop", "stop", "save", "stop",
    ]


def test_nonzero_wine_exit_reports_after_long_game(monkeypatch: MonkeyPatch) -> None:
    window: Any = MainWindow.__new__(MainWindow)
    window.portproton_location = "/portproton"
    reports = []
    window.compatibility_report_ready = SimpleNamespace(emit=lambda *args: reports.append(args))
    launch = main_window_module.CompatibilityLaunch("/games/Game.exe", 5, 120.0)
    monkeypatch.setattr(main_window_module, "has_dxvk_vulkan_incompatibility", lambda _path: False)
    monkeypatch.setattr(main_window_module.os.path, "isfile", lambda _path: True)
    monkeypatch.delenv("PORTPROTONQT_COMPATIBILITY_ALWAYS_REPORT", raising=False)
    monkeypatch.setattr(main_window_module, "analyze_launch", lambda *_args: "crash report")

    window._build_compatibility_report(launch, stopped_by_user=False)
    window._build_compatibility_report(launch, stopped_by_user=True)

    assert reports == [("crash report", launch.executable)]

def test_missing_wine_interpreter_reports_even_after_zero_exit(
    tmp_path: Path, monkeypatch: MonkeyPatch,
) -> None:
    window: Any = MainWindow.__new__(MainWindow)
    window.portproton_location = str(tmp_path)
    window.compatibility_report_ready = SimpleNamespace(emit=MagicMock())
    executable = tmp_path / "game.exe"
    executable.touch()
    interpreter = tmp_path / "ld.so"
    environment = {"WINELOADER": str(tmp_path / "wine")}
    launch = main_window_module.CompatibilityLaunch(str(executable), 0, 1.0, environment)
    monkeypatch.delenv("PORTPROTONQT_COMPATIBILITY_ALWAYS_REPORT", raising=False)
    monkeypatch.setattr(main_window_module, "has_dxvk_vulkan_incompatibility", lambda _path: False)
    inspect = MagicMock(return_value={"Wine": str(executable), "i386 Wine": str(interpreter)})
    monkeypatch.setattr(main_window_module, "get_wine_elf_loaders", inspect)
    monkeypatch.setattr(main_window_module, "analyze_launch", lambda *_args: "interpreter report")

    window._build_compatibility_report(launch, stopped_by_user=False)
    inspect.assert_called_once_with(environment)
    window.compatibility_report_ready.emit.assert_called_once_with("interpreter report", str(executable))

    interpreter.touch()
    window._build_compatibility_report(launch, stopped_by_user=False)
    assert window.compatibility_report_ready.emit.call_count == 1


def test_update_prefix_log_does_not_mark_wine_launch_start() -> None:
    window: Any = MainWindow.__new__(MainWindow)

    state = window._parse_process_status_line("[INFO] Info: Update prefix log:")

    assert state is None

def test_show_compatibility_report_uses_report_dialog(monkeypatch: MonkeyPatch) -> None:
    calls = []
    window: Any = MainWindow.__new__(MainWindow)
    window.theme = object()

    class ReportDialog:
        def __init__(self, parent: object, theme: object, report: str) -> None:
            calls.append((parent, theme, report))

        def check_ppdb(self, executable: str) -> None:
            calls.append(executable)

        def exec(self) -> None:
            calls.append("exec")

    monkeypatch.setattr("portprotonqt.main_window.CompatibilityReportDialog", ReportDialog)

    window._show_compatibility_report("report text", "/games/Game.exe")

    assert calls == [(window, window.theme, "report text"), "/games/Game.exe", "exec"]

def test_refresh_theme_store_visibility_adds_store(monkeypatch: Any) -> None:
    window: Any = MainWindow.__new__(MainWindow)
    window.themesCombo = FakeComboBox([("Standard", None)])
    monkeypatch.setattr(
        "portprotonqt.tabs.theme_tab.ui_config.get_enable_theme_store",
        lambda: True,
    )

    window._refresh_theme_store_visibility()

    assert window.themesCombo.findData(THEME_STORE_ITEM) == 1

def test_refresh_theme_store_visibility_removes_selected_store(monkeypatch: Any) -> None:
    window: Any = MainWindow.__new__(MainWindow)
    window.themesCombo = FakeComboBox(
        [("Standard", None), (THEME_STORE_ITEM, THEME_STORE_ITEM)],
        current_index=1,
    )
    monkeypatch.setattr(
        "portprotonqt.tabs.theme_tab.ui_config.get_enable_theme_store",
        lambda: False,
    )

    window._refresh_theme_store_visibility()

    assert window.themesCombo.findData(THEME_STORE_ITEM) == -1
    assert window.themesCombo.currentIndex() == 0

def test_autoinstall_script_thread_reference_clears_after_thread_finished() -> None:
    class FakePortProtonAPI:
        def __init__(self) -> None:
            self.script_callback: Any = None
            self.script_worker = FakeWorker()
            self.custom_data_worker = FakeWorker()

        def start_autoinstall_script_download(
            self,
            _url: str,
            callback: Any,
        ) -> FakeWorker:
            self.script_callback = callback
            return self.script_worker

        def start_autoinstall_custom_data_write(
            self,
            _path: str,
            _game_data: dict,
        ) -> FakeWorker:
            return self.custom_data_worker

    api = FakePortProtonAPI()
    window: Any = MainWindow.__new__(MainWindow)
    window.portproton_api = api
    window.detail_page_manager = FakeDetailPageManager()
    game_data = {"exec_line": "autoinstall:https://example.org/game.ppai"}

    window._open_autoinstall_card_after_script_download(
        game_data,
        "https://example.org/game.ppai",
    )
    api.script_callback("/tmp/game.ppai")

    assert window.autoInstallScriptLoadThread is api.script_worker
    assert window.detail_page_manager.opened_data == {
        "exec_line": "autoinstall:/tmp/game.ppai",
    }
    assert window.autoInstallCustomDataThread is api.custom_data_worker

    api.script_worker.finished.emit()
    api.custom_data_worker.finished.emit()

    assert window.autoInstallScriptLoadThread is None
    assert window.autoInstallCustomDataThread is None

def test_launch_autoinstall_checks_alt_i586_dependencies() -> None:
    window: Any = MainWindow.__new__(MainWindow)
    window.installing = False
    window._check_alt_i586_dependencies_before_launch = lambda: False

    window.launch_autoinstall("/tmp/game.ppai")

    assert window.installing is False

@mark.parametrize("returncode, expected", [(0, False), (1, True)])
def test_alt_package_check_uses_install_script(
    monkeypatch: MonkeyPatch,
    returncode: int,
    expected: bool,
) -> None:
    process_events = MagicMock()
    monkeypatch.setattr("portprotonqt.main_window.QApplication.processEvents", process_events)
    monkeypatch.setattr("portprotonqt.main_window.time.sleep", lambda _seconds: None)
    run = MagicMock(return_value=SimpleNamespace(returncode=returncode))
    monkeypatch.setattr("portprotonqt.main_window.subprocess.run", run)
    window: Any = MainWindow.__new__(MainWindow)
    window.start_sh = ["/tmp/scripts/start.sh"]

    assert window._has_missing_alt_i586_packages() is expected
    run.assert_called_once_with(
        ["/tmp/scripts/start.sh", "cli", "--alt-i586-dependencies"],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    process_events.assert_called()


def test_alt_dependency_check_can_be_disabled(monkeypatch: MonkeyPatch) -> None:
    window: Any = MainWindow.__new__(MainWindow)
    window._is_alt_x86_64 = lambda: True
    window._has_alt_biarch_repo = MagicMock()
    monkeypatch.setattr(
        "portprotonqt.main_window.ui_config.get_disable_alt_i586_dependency_check",
        lambda: True,
    )

    assert window._check_alt_i586_dependencies_before_launch()
    window._has_alt_biarch_repo.assert_not_called()

def test_initial_library_card_focus_does_not_use_navigation_reason() -> None:
    focus_reasons: list[Qt.FocusReason] = []
    card = SimpleNamespace(
        isVisible=lambda: True,
        isEnabled=lambda: True,
        setFocus=lambda reason: focus_reasons.append(reason),
    )
    manager: Any = GameLibraryManager.__new__(GameLibraryManager)
    manager.main_window = SimpleNamespace(
        stackedWidget=SimpleNamespace(currentIndex=lambda: 0),
    )
    manager.gamesListWidget = SimpleNamespace(findChildren=lambda _type: [card])
    manager.gamesScrollArea = None
    manager._focus_first_card_after_update = True

    manager._focus_first_visible_card()

    assert focus_reasons == [Qt.FocusReason.ActiveWindowFocusReason]

def test_launch_dependency_percent_updates_button_before_status() -> None:
    window: Any = MainWindow.__new__(MainWindow)
    button = FakeButton()
    window.current_running_button = button
    window.theme_manager = FakeThemeManager()
    window.launch_output_queue = Queue()
    window.launch_output_queue.put((None, 0.1, False))
    window.wine_download_seen = False
    window.wine_download_percent = 0.0
    window.wine_download_status = "Downloading Wine…"
    window.game_launch_started = False

    assert window._drain_launch_output_progress()
    window._set_running_button_progress()

    assert button.text == "Downloading Wine… 0.1%"

def test_reset_play_button_refreshes_new_portproton_shortcuts() -> None:
    window: Any = MainWindow.__new__(MainWindow)
    reloads = []
    shortcut_refreshes = []
    window.current_running_button = None
    window.game_start_time = None
    window.game_start_exe = None
    window.target_exe = "Game.exe"
    window.wine_download_seen = False
    window.wine_download_percent = 0.0
    window.wine_download_status = ""
    window.game_launch_started = True
    window.game_processes = []
    window._animated_covers_suspended = False
    window.input_manager = FakeInputManager()
    window.loadGames = lambda **kwargs: reloads.append(kwargs)
    window._refresh_portproton_shortcuts = lambda: shortcut_refreshes.append(True)

    window.resetPlayButton()

    assert reloads == []
    assert shortcut_refreshes == [True]
    assert window.target_exe is None

def test_toggle_game_replaces_invalid_launch_output_bytes(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    exe_path = tmp_path / "Game.exe"
    exe_path.write_text("", encoding="utf-8")
    process = SimpleNamespace(pid=123)
    process_started = 1.0
    monkeypatch.setattr(main_window_module.psutil, "Process", lambda pid: SimpleNamespace(
        create_time=lambda: process_started,
    ))
    popen_kwargs: dict[str, object] = {}
    launch_events: list[str] = []
    launch_button_states: list[str] = []
    window: Any = MainWindow.__new__(MainWindow)
    window.start_sh = ["portproton"]
    window.game_processes = []
    window.target_exe = None
    window.current_play_button = None
    button = FakeButton()
    window.theme_manager = FakeThemeManager()
    window.input_manager = FakeInputManager()
    window.games = []

    def fake_popen(_command: list[str], **kwargs: object) -> object:
        launch_events.append("popen")
        popen_kwargs.update(kwargs)
        return process

    def check_alt_dependencies() -> bool:
        launch_button_states.append(button.text)
        launch_events.append("dependencies")
        return True

    monkeypatch.setattr("portprotonqt.main_window.subprocess.Popen", fake_popen)
    monkeypatch.setattr(
        "portprotonqt.main_window.SoundManager",
        lambda: SimpleNamespace(play=launch_events.append),
    )
    monkeypatch.setattr("portprotonqt.main_window.QTimer", FakeTimer)
    monkeypatch.setattr("portprotonqt.main_window.save_last_launch", lambda *_args: None)
    monkeypatch.setattr(
        window,
        "_check_alt_i586_dependencies_before_launch",
        check_alt_dependencies,
    )
    monkeypatch.setattr(window, "_check_missing_prefix_before_launch", lambda *_args: None)
    monkeypatch.setattr(window, "_start_launch_output_reader", lambda _process: None)
    monkeypatch.setattr(window, "_update_last_launch_after_start", lambda *_args: None)

    window.toggleGame(str(exe_path), button)

    assert window.game_processes == [process]
    assert window.game_process_search_started == process_started
    assert window.game_start_time.timestamp() > process_started
    assert popen_kwargs["text"] is True
    assert popen_kwargs["errors"] == "replace"
    assert window.input_manager.suspended
    assert launch_button_states == [""]
    assert launch_events == ["dependencies", "game_launch", "popen"]

def test_steam_launch_plays_game_launch_sound(monkeypatch: MonkeyPatch) -> None:
    launch_events: list[str] = []
    window: Any = MainWindow.__new__(MainWindow)
    monkeypatch.setattr(
        "portprotonqt.main_window.get_steam_launch_commands",
        lambda _appid: [["steam", "-applaunch", "1"]],
    )
    monkeypatch.setattr(
        "portprotonqt.main_window.subprocess.Popen",
        lambda _command: launch_events.append("popen"),
    )
    monkeypatch.setattr(
        "portprotonqt.main_window.SoundManager",
        lambda: SimpleNamespace(play=launch_events.append),
    )

    window._launch_steam_game("steam://rungameid/1")

    assert launch_events == ["popen", "game_launch"]

@mark.parametrize("custom_name", [None, "Edited Local Game"])
def test_process_portproton_desktop_calls_callback_without_asset_download(
    tmp_config_dir: Path,
    tmp_path: Path,
    monkeypatch: Any,
    custom_name: str | None,
) -> None:
    exe_path = tmp_path / "Game.exe"
    exe_path.write_text("", encoding="utf-8")
    desktop_path = tmp_path / "Game.desktop"
    desktop_path.write_text(
        "[Desktop Entry]\n"
        "Name=Test Game\n"
        f"Exec=portproton {exe_path}\n"
        "Icon=\n",
        encoding="utf-8",
    )

    window = MainWindow.__new__(MainWindow)
    window.portproton_location = str(tmp_path)
    results: list[tuple | None] = []
    custom_data_path = tmp_config_dir.parent / "data" / "PortProtonQt" / "custom_data"
    if custom_name:
        from portprotonqt.config import get_custom_data_dir_name
        game_dir = custom_data_path / get_custom_data_dir_name(str(exe_path))
        game_dir.mkdir(parents=True)
        (game_dir / "metadata.txt").write_text(f"name={custom_name}\n", encoding="utf-8")

    def fake_steam_info(_name: str, _exec_line: str, callback: Any) -> None:
        assert _name == "Test Game"
        callback({})

    monkeypatch.setattr(
        "portprotonqt.main_window.generate_thumbnail",
        lambda *_args, **_kwargs: False,
    )
    monkeypatch.setattr("portprotonqt.main_window.get_steam_game_info_async", fake_steam_info)
    monkeypatch.setattr("portprotonqt.main_window.get_last_launch", lambda _exe_name: "Never")
    monkeypatch.setattr(
        "portprotonqt.main_window.get_last_launch_timestamp",
        lambda _exe_name: 0,
    )
    monkeypatch.setattr("portprotonqt.main_window.get_playtime_for_exe", lambda *_args: None)
    monkeypatch.setattr("portprotonqt.main_window.ui_config.get_economy_mode", lambda: False)

    window._process_desktop_file_async(str(desktop_path), results.append)

    assert len(results) == 1
    assert results[0] is not None
    assert results[0][0] == (custom_name or "Test Game")
    assert results[0][5] == f"portproton {exe_path}"
    assert custom_data_path.exists() == bool(custom_name)

def test_remove_empty_custom_data_dirs_keeps_non_empty_dirs(tmp_config_dir: Path) -> None:
    custom_data_path = tmp_config_dir.parent / "data" / "PortProtonQt" / "custom_data"
    (custom_data_path / "praest").mkdir(parents=True)
    (custom_data_path / "Akalabeth - World of Doom").mkdir()
    kept_dir = custom_data_path / "Edited Game"
    kept_dir.mkdir()
    (kept_dir / "metadata.txt").write_text("name=Edited Game\n", encoding="utf-8")

    remove_empty_custom_data_dirs(str(custom_data_path))

    assert not (custom_data_path / "praest").exists()
    assert not (custom_data_path / "Akalabeth - World of Doom").exists()
    assert kept_dir.exists()

def test_get_games_without_exe_only_includes_portproton(tmp_path: Path) -> None:
    exe_path = tmp_path / "Game.exe"
    exe_path.write_text("", encoding="utf-8")
    window = MainWindow.__new__(MainWindow)
    test_window = cast(Any, window)
    test_window.game_library_manager = SimpleNamespace(
        games=[
            ("Existing", "", "", "", "", str(exe_path), "", "", "", "", 0, 0, "portproton"),
            (
                "Missing",
                "",
                "",
                "",
                "",
                str(tmp_path / "Missing.exe"),
                "",
                "",
                "",
                "",
                0,
                0,
                "portproton",
            ),
            ("Steam", "", "", "", "", "steam://rungameid/1", "", "", "", "", 0, 0, "steam"),
            ("GOG", "", "", "", "", "gog://install/1", "", "", "", "", 0, 0, "gog"),
        ]
    )

    missing_games = MainWindowLibraryTabMixin._get_games_without_exe(window)

    assert [game[0] for game in missing_games] == ["Missing"]

def test_update_delete_missing_exe_button_visibility(tmp_path: Path) -> None:
    exe_path = tmp_path / "Game.exe"
    exe_path.write_text("", encoding="utf-8")
    window = MainWindow.__new__(MainWindow)
    test_window = cast(Any, window)
    button = SimpleNamespace(visible=None)
    button.setVisible = lambda visible: setattr(button, "visible", visible)
    test_window.deleteMissingExeButton = button
    test_window.game_library_manager = SimpleNamespace(
        games=[
            ("Existing", "", "", "", "", str(exe_path), "", "", "", "", 0, 0, "portproton"),
            ("Steam", "", "", "", "", "steam://rungameid/1", "", "", "", "", 0, 0, "steam"),
        ]
    )

    MainWindowLibraryTabMixin.updateDeleteMissingExeButton(window)
    assert button.visible is False

    test_window.game_library_manager.games.append(
        (
            "Missing",
            "",
            "",
            "",
            "",
            str(tmp_path / "Missing.exe"),
            "",
            "",
            "",
            "",
            0,
            0,
            "portproton",
        )
    )
    MainWindowLibraryTabMixin.updateDeleteMissingExeButton(window)

    assert button.visible is True

def test_system_action_uses_systemctl_with_systemd(monkeypatch: MonkeyPatch) -> None:
    calls: list[tuple[str, list[str]]] = []
    process = SimpleNamespace(startDetached=lambda *args: calls.append(args) or True)
    window = cast(MainWindowSystemTabMixin, SimpleNamespace())
    monkeypatch.setattr(system_tab_module.os.path, "isdir", lambda path: True)
    monkeypatch.setattr(system_tab_module, "QProcess", process)

    MainWindowSystemTabMixin._runSystemAction(window, "reboot")

    assert calls == [("systemctl", ["reboot"])]

def test_system_action_uses_loginctl_with_elogind(monkeypatch: MonkeyPatch) -> None:
    calls: list[tuple[str, list[str]]] = []
    process = SimpleNamespace(startDetached=lambda *args: calls.append(args) or True)
    window = cast(MainWindowSystemTabMixin, SimpleNamespace())
    monkeypatch.setattr(system_tab_module.os.path, "isdir", lambda path: False)
    monkeypatch.setattr(system_tab_module, "QProcess", process)

    MainWindowSystemTabMixin._runSystemAction(window, "suspend")

    assert calls == [("loginctl", ["suspend"])]

@mark.parametrize("show_desktop_button", [False, True])
def test_system_power_focus_targets_first_button(show_desktop_button: bool) -> None:
    window = MagicMock(spec=MainWindowSystemTabMixin)
    window.wirelessEnabledCheckBox = MagicMock()
    window.vpnTable = MagicMock()
    window.bluetoothEnabledCheckBox = MagicMock()
    window.storageTable = MagicMock()
    window.audioSinksTable = MagicMock()
    window.systemSectionStack = MagicMock()
    window.systemScrollArea = MagicMock()
    window.systemLogoutButton = MagicMock()
    first_button = window.systemLogoutButton
    if show_desktop_button:
        window.systemReturnToDesktopButton = first_button = MagicMock()

    MainWindowSystemTabMixin._finalizeSystemTabLayout(
        window, MagicMock(), MagicMock(), MagicMock(), MagicMock()
    )

    assert window.systemSectionFocusTargets[window.systemSectionPowerIndex] is first_button


@mark.parametrize(
    ("command", "expected"),
    [
        (
            "/path/return script --user player",
            ("/path/return", ["script", "--user", "player"]),
        ),
        (
            '"/usr/bin/scripts/return to desktop" --user player',
            ("/usr/bin/scripts/return to desktop", ["--user", "player"]),
        ),
        (
            'python "/usr/bin/scripts/return to desktop.py" --user player',
            ("python", ["/usr/bin/scripts/return to desktop.py", "--user", "player"]),
        ),
    ],
)
def test_return_to_desktop_runs_configured_command(
    monkeypatch: MonkeyPatch,
    command: str,
    expected: tuple[str, list[str]],
) -> None:
    calls: list[tuple[str, list[str]]] = []
    process = SimpleNamespace(startDetached=lambda *args: calls.append(args) or True)
    window = cast(MainWindowSystemTabMixin, SimpleNamespace())
    monkeypatch.setenv("PORTPROTONQT_RETURN_TO_DESKTOP_SCRIPT", command)
    monkeypatch.setattr(system_tab_module, "QProcess", process)

    MainWindowSystemTabMixin.returnToDesktop(window)

    assert calls == [expected]

def test_return_to_desktop_rejects_invalid_command(monkeypatch: MonkeyPatch) -> None:
    process = SimpleNamespace(startDetached=MagicMock())
    window = cast(MainWindowSystemTabMixin, SimpleNamespace())
    monkeypatch.setenv("PORTPROTONQT_RETURN_TO_DESKTOP_SCRIPT", 'bash "unterminated')
    monkeypatch.setattr(system_tab_module, "QProcess", process)

    MainWindowSystemTabMixin.returnToDesktop(window)

    process.startDetached.assert_not_called()

def test_logout_uses_current_session_id(monkeypatch: MonkeyPatch) -> None:
    calls: list[tuple[str, list[str]]] = []
    process = SimpleNamespace(startDetached=lambda *args: calls.append(args) or True)
    window = cast(MainWindowSystemTabMixin, SimpleNamespace())
    monkeypatch.setenv("XDG_SESSION_ID", "session-1")
    monkeypatch.setattr(system_tab_module, "QProcess", process)

    MainWindowSystemTabMixin.logoutSystem(window)

    assert calls == [("loginctl", ["terminate-session", "session-1"])]

def test_logout_skips_without_session_id(monkeypatch: MonkeyPatch) -> None:
    calls: list[tuple[str, list[str]]] = []
    process = SimpleNamespace(startDetached=lambda *args: calls.append(args) or True)
    window = cast(MainWindowSystemTabMixin, SimpleNamespace())
    monkeypatch.delenv("XDG_SESSION_ID", raising=False)
    monkeypatch.setattr(system_tab_module, "QProcess", process)

    MainWindowSystemTabMixin.logoutSystem(window)

    assert calls == []

def test_delayed_system_adapters_appear_on_retry() -> None:
    application = QApplication.instance() or QApplication([])
    assert application is not None
    event_loop = QEventLoop()
    network_timer = QTimer()
    bluetooth_timer = QTimer()
    network_timer.setInterval(1)
    bluetooth_timer.setInterval(1)
    available_sections: list[str] = []
    window = cast(
        MainWindowSystemTabMixin,
        SimpleNamespace(
            networkRetryTimer=network_timer,
            bluetoothRetryTimer=bluetooth_timer,
            networkRetryCount=0,
            bluetoothRetryCount=0,
            _setBluetoothScanPreloaderVisible=lambda _visible: None,
            populateSystemNetworks=lambda payload: (
                available_sections.append("wifi") if payload["available"] else None
            ),
            populateSystemBluetoothDevices=lambda payload: (
                available_sections.append("bluetooth") if payload["available"] else None
            ),
            setNetworkBusy=lambda _busy: None,
            setBluetoothBusy=lambda _busy: None,
        ),
    )

    def make_adapters_available() -> None:
        MainWindowSystemTabMixin.onNetworkOperationFinished(window, "load", {"available": True})
        MainWindowSystemTabMixin.onBluetoothOperationFinished(window, "load", {"available": True})
        event_loop.quit()

    network_timer.timeout.connect(make_adapters_available)
    MainWindowSystemTabMixin.onNetworkOperationFinished(window, "load", {"available": False})
    MainWindowSystemTabMixin.onBluetoothOperationFinished(window, "load", {"available": False})

    QTimer.singleShot(100, event_loop.quit)
    event_loop.exec()

    assert available_sections == ["wifi", "bluetooth"]
    assert not network_timer.isActive()
    assert not bluetooth_timer.isActive()

def test_available_system_section_stays_hidden_when_not_current() -> None:
    application = QApplication.instance() or QApplication([])
    stack = QStackedWidget()
    pages = [QWidget(), QWidget()]
    for page in pages:
        stack.addWidget(page)
    buttons = [QPushButton(pages[0]), QPushButton(pages[1])]
    window = cast(
        MainWindowSystemTabMixin,
        SimpleNamespace(
            systemSectionStack=stack,
            systemSectionButtons=buttons,
            _switchToFirstVisibleSystemSection=MagicMock(),
        ),
    )
    stack.show()
    application.processEvents()

    MainWindowSystemTabMixin._setSystemSectionVisible(window, 1, True)
    application.processEvents()

    assert stack.currentIndex() == 0
    assert pages[0].isVisible()
    assert not pages[1].isVisible()


def test_missing_system_adapters_stop_after_retries() -> None:
    _application = QApplication.instance() or QApplication([])
    network_timer = QTimer()
    bluetooth_timer = QTimer()
    window = cast(
        MainWindowSystemTabMixin,
        SimpleNamespace(
            networkRetryTimer=network_timer,
            bluetoothRetryTimer=bluetooth_timer,
            networkRetryCount=0,
            bluetoothRetryCount=0,
            networkRows=[],
            vpnRows=[],
            bluetoothRows=[],
            populateSystemNetworks=lambda _payload: None,
            populateSystemBluetoothDevices=lambda _payload: None,
            setNetworkBusy=lambda _busy: None,
            setBluetoothBusy=lambda _busy: None,
            _setBluetoothScanPreloaderVisible=lambda _visible: None,
        ),
    )

    for _attempt in range(system_tab_module.SYSTEM_DEVICE_RETRY_LIMIT):
        MainWindowSystemTabMixin.onNetworkOperationFinished(window, "load", {"available": False})
        MainWindowSystemTabMixin.onBluetoothOperationFinished(window, "load", {"available": False})
        assert network_timer.isActive()
        assert bluetooth_timer.isActive()
        network_timer.stop()
        bluetooth_timer.stop()

    MainWindowSystemTabMixin.onNetworkOperationFinished(window, "load", {"available": False})
    MainWindowSystemTabMixin.onBluetoothOperationFinished(window, "load", {"available": False})

    assert window.networkRetryCount == system_tab_module.SYSTEM_DEVICE_RETRY_LIMIT
    assert window.bluetoothRetryCount == system_tab_module.SYSTEM_DEVICE_RETRY_LIMIT
    assert not network_timer.isActive()
    assert not bluetooth_timer.isActive()


def test_installed_filter_reuses_loaded_store_games(monkeypatch: MonkeyPatch) -> None:
    installed = ("Installed", "", "", "1", "", "egs://launch/1")
    uninstalled = ("Uninstalled", "", "", "2", "", "egs://install/2")
    manager = SimpleNamespace(
        games=[], filtered_games=[], _build_search_indices=MagicMock(),
        update_game_grid=MagicMock(),
    )
    window = cast(Any, SimpleNamespace(
        searchEdit=SimpleNamespace(clear=MagicMock()),
        games=[installed, uninstalled],
        game_library_manager=manager,
        _loaded_library_cache={"egs": [installed, uninstalled]},
        loadGames=MagicMock(),
    ))
    monkeypatch.setattr(game_config, "set_only_installed", lambda _checked: None)
    monkeypatch.setattr(game_config, "get_display_filter", lambda: "egs")

    LibraryMixin._on_only_installed_changed(window, True)

    assert manager.games == [installed]
    assert manager.filtered_games == [installed]
    manager._build_search_indices.assert_called_once_with([installed])
    manager.update_game_grid.assert_called_once_with(
        is_filter=True, focus_first_card=False
    )

    LibraryMixin._on_only_installed_changed(window, False)

    assert manager.games == [installed, uninstalled]
    assert manager.filtered_games == [installed, uninstalled]
    window.loadGames.assert_not_called()


@mark.parametrize("index, mode", [
    (4, "horizontal_top"), (5, "horizontal_top_vertical"),
    (6, "horizontal"), (7, "horizontal_vertical"),
])
def test_horizontal_layout_menu_maps_endless_modes(
    index: int, mode: str, monkeypatch: MonkeyPatch,
) -> None:
    application = QApplication.instance() or QApplication([])
    assert application is not None
    monkeypatch.setattr(library_tab_module.ui_config, "get_economy_mode", lambda: False)
    monkeypatch.setattr(library_tab_module.ui_config, "get_library_layout_mode", lambda _: "theme")
    window = cast(Any, SimpleNamespace(
        theme=SimpleNamespace(CHECKBOX_STYLE="", SOURCE_FILTER_STYLE=""),
        _create_library_combo=lambda labels, tooltip: QComboBox(),
        _set_combo_current_key=MagicMock(),
        _register_gamepad_tooltip=MagicMock(),
        _on_library_sort_changed=MagicMock(),
        _on_library_filter_changed=MagicMock(),
        _on_only_installed_changed=MagicMock(),
        _on_library_badge_view_changed=MagicMock(),
        _on_library_layout_changed=MagicMock(),
        _delay_library_controls_hover_close=MagicMock(),
    ))
    controls = QWidget()

    LibraryMixin._add_library_filter_controls(window, QGridLayout(controls))

    assert window.library_layout_keys[index] == mode


def test_library_layout_control_rebuilds_both_libraries(
    monkeypatch: MonkeyPatch,
) -> None:
    manager = SimpleNamespace(rebuild_library_layout=MagicMock())
    window = cast(Any, SimpleNamespace(
        library_layout_keys=["theme", "grid", "horizontal"],
        theme=SimpleNamespace(LIBRARY_LAYOUT_MODE="horizontal"),
        game_library_manager=manager,
        refresh_autoinstall_layout=MagicMock(),
    ))
    set_mode = MagicMock()
    set_orientation = MagicMock()
    monkeypatch.setattr(
        library_tab_module.ui_config, "set_library_layout_mode", set_mode
    )
    monkeypatch.setattr(
        library_tab_module.ui_config,
        "set_horizontal_card_orientation",
        set_orientation,
    )
    monkeypatch.setattr(
        library_tab_module.ui_config,
        "get_library_layout_mode",
        MagicMock(side_effect=["list", "grid", "grid"]),
    )

    LibraryMixin._on_library_layout_changed(window, 1)

    set_mode.assert_called_once_with("grid")
    set_orientation.assert_called_once_with("theme")
    manager.rebuild_library_layout.assert_called_once_with("grid")
    window.refresh_autoinstall_layout.assert_called_once_with()


@mark.parametrize("layout_mode", ["horizontal", "horizontal_top"])
def test_vertical_horizontal_layout_saves_card_orientation(
    layout_mode: str, monkeypatch: MonkeyPatch,
) -> None:
    manager = SimpleNamespace(rebuild_library_layout=MagicMock())
    window = cast(Any, SimpleNamespace(
        library_layout_keys=[layout_mode, f"{layout_mode}_vertical"],
        theme=SimpleNamespace(LIBRARY_LAYOUT_MODE="grid"),
        game_library_manager=manager,
        refresh_autoinstall_layout=MagicMock(),
    ))
    set_mode = MagicMock()
    set_orientation = MagicMock()
    monkeypatch.setattr(
        library_tab_module.ui_config, "set_library_layout_mode", set_mode
    )
    monkeypatch.setattr(
        library_tab_module.ui_config,
        "set_horizontal_card_orientation",
        set_orientation,
    )
    monkeypatch.setattr(
        library_tab_module.ui_config,
        "get_library_layout_mode",
        lambda _theme_mode: layout_mode,
    )

    LibraryMixin._on_library_layout_changed(window, 1)

    set_mode.assert_called_once_with(layout_mode)
    set_orientation.assert_called_once_with("vertical")
    manager.rebuild_library_layout.assert_called_once_with(layout_mode)


@mark.parametrize("shared_lists", [False, True])
def test_incremental_game_add_updates_search_index(shared_lists: bool) -> None:
    game = ("New Game", "", "", "", "", "/games/new.exe")
    manager = GameLibraryManager.__new__(GameLibraryManager)
    manager.games = []
    manager.filtered_games = manager.games if shared_lists else []
    manager.search_optimizer = SearchOptimizer()
    manager.update_game_grid = MagicMock()
    manager._update_missing_exe_button = MagicMock()

    manager.add_game_incremental(game)

    assert manager.games == [game]
    assert manager.filtered_games == [game]
    assert search_index(manager.search_optimizer, "new") == [game]


def test_add_game_dialog_does_not_reprocess_its_shortcut(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    desktop_path = tmp_path / "Praest.desktop"
    entry = "[Desktop Entry]\nName=Praest\nExec=/games/praest.exe\n"
    callbacks = []
    dialog = SimpleNamespace(
        isVisible=lambda: False,
        setFocus=lambda *_: None,
        finished=SimpleNamespace(connect=lambda *_: None),
        exec=lambda: 1,
        nameEdit=SimpleNamespace(text=lambda: "Praest"),
        exeEdit=SimpleNamespace(text=lambda: "/games/praest.exe"),
        coverEdit=SimpleNamespace(text=lambda: ""),
        getDesktopEntryData=lambda: (entry, str(desktop_path)),
        native_checkbox=SimpleNamespace(isChecked=lambda: False),
        last_cover_path="",
    )
    window: Any = MainWindow.__new__(MainWindow)
    window.current_add_game_dialog = None
    window.theme = None
    window.portproton_location = str(tmp_path)
    window._known_portproton_desktops = set()
    window.game_library_manager = SimpleNamespace(
        games=[("Existing", "", "", "", "", "/games/existing.exe")],
        add_game_incremental=MagicMock(),
        load_visible_images=MagicMock(),
    )
    window._write_desktop_file = lambda content, path: Path(path).write_text(content)
    window._sync_game_shortcuts_from_dialog = MagicMock()
    window._process_desktop_file_async = MagicMock()
    monkeypatch.setattr(library_tab_module, "AddGameDialog", lambda *_: dialog)
    monkeypatch.setattr(library_tab_module.ui_config, "get_auto_download_ppdb", lambda: False)
    monkeypatch.setattr(library_tab_module.ui_config, "get_economy_mode", lambda: False)
    monkeypatch.setattr("portprotonqt.steam_api.get_steam_game_info_async", lambda *_args: callbacks.append(_args[-1]))

    window.openAddGameDialog()
    window._refresh_portproton_shortcuts()
    callbacks[0]({"name": "GRAVEN", "appid": "1371690"})

    window._process_desktop_file_async.assert_not_called()
    window.game_library_manager.add_game_incremental.assert_called_once()
    assert window.game_library_manager.add_game_incremental.call_args.args[0][0] == "Praest"


def test_gog_account_state_detects_saved_auth(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    class Control:
        def __init__(self) -> None:
            self.text = ""
            self.enabled = False

        def setText(self, text: str) -> None:
            self.text = text

        def setEnabled(self, enabled: bool) -> None:
            self.enabled = enabled

    auth_path = tmp_path / "auth.json"
    auth_path.write_text("{}")
    window = SimpleNamespace(
        gog_api=SimpleNamespace(
            auth_path=auth_path,
            get_account_name=lambda: "gog-user",
        ),
        gogAccountStatus=Control(),
        gogLoginButton=Control(),
    )
    monkeypatch.setattr(download_tab_module, "_", lambda text: text)

    GOGMixin._update_gog_account_state(cast(Any, window))

    assert window.gogAccountStatus.text == "gog-user"
    assert window.gogLoginButton.text == "Log out"

def test_gog_account_action_logs_out_and_reloads_library(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    auth_path = tmp_path / "auth.json"
    auth_path.write_text("{}")
    calls = []

    def logout() -> bool:
        calls.append("logout")
        auth_path.unlink()
        return True

    window = SimpleNamespace(
        gog_api=SimpleNamespace(
            auth_path=auth_path,
            get_account_name=lambda: "",
            logout=logout,
        ),
        gogAccountStatus=SimpleNamespace(setText=lambda text: calls.append(text)),
        gogLoginButton=SimpleNamespace(
            setEnabled=lambda enabled: calls.append(("enabled", enabled)),
            setText=lambda text: calls.append(("button", text)),
        ),
        loadGames=lambda **kwargs: calls.append(("load", kwargs)),
    )
    window._update_gog_account_state = lambda: GOGMixin._update_gog_account_state(
        cast(Any, window)
    )
    monkeypatch.setattr(download_tab_module, "_", lambda text: text)

    GOGMixin._handle_gog_account_action(cast(Any, window))

    assert "logout" in calls
    assert ("button", "Open login page") in calls
    assert ("load", {"force_load": True}) in calls

def test_gog_account_name_callback_updates_status() -> None:
    values = []
    window = SimpleNamespace(
        gogAccountStatus=SimpleNamespace(setText=values.append),
    )

    GOGMixin._on_gog_account_name_loaded(cast(Any, window), "gog-user")

    assert values == ["gog-user"]

def test_gog_library_refresh_restores_account_status() -> None:
    calls = []
    window = SimpleNamespace(
        _update_gog_account_state=lambda: calls.append("account"),
        loadGames=lambda **kwargs: calls.append(("load", kwargs)),
    )

    GOGMixin._on_gog_library_loaded(cast(Any, window), [])

    assert calls == ["account", ("load", {"force_load": True})]

def test_library_refresh_updates_connected_gog_library(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    auth_path = tmp_path / "auth.json"
    auth_path.touch()
    monkeypatch.setattr(game_config, "get_display_filter", lambda: "gog")
    monkeypatch.setattr(
        library_tab_module.QTimer,
        "singleShot",
        lambda _delay, callback: callback(),
    )
    calls = []
    refresh_button = MagicMock()
    refresh_button.setEnabled.side_effect = lambda enabled: calls.append(enabled)
    window = SimpleNamespace(
        _refresh_in_progress=False,
        searchEdit=SimpleNamespace(clear=lambda: calls.append("clear")),
        refreshButton=refresh_button,
        _gamepad_tooltip_map={},
        game_library_manager=None,
        gog_api=SimpleNamespace(auth_path=auth_path),
        gog_library_worker=None,
        _load_gog_games_async=lambda callback: callback([]),
        _refresh_gog_library=lambda: calls.append("gog"),
        loadGames=lambda **kwargs: calls.append(("load", kwargs)),
    )

    LibraryMixin.refreshGames(cast(Any, window))

    assert calls == [
        "clear",
        False,
        "gog",
        ("load", {"force_load": True}),
    ]

@mark.parametrize("display_filter, stores", [
    ("all", ["gog", "egs"]),
    ("gog,portproton", ["gog"]),
    ("steam,portproton", []),
])
def test_library_refresh_updates_connected_stores_for_all_filter(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    display_filter: str,
    stores: list[str],
) -> None:
    gog_auth_path = tmp_path / "gog_auth.json"
    egs_user_path = tmp_path / "egs_user.json"
    gog_auth_path.touch()
    egs_user_path.touch()
    monkeypatch.setattr(game_config, "get_display_filter", lambda: display_filter)
    monkeypatch.setattr(
        library_tab_module.QTimer,
        "singleShot",
        lambda _delay, callback: callback(),
    )
    calls = []
    window = SimpleNamespace(
        _refresh_in_progress=False,
        searchEdit=SimpleNamespace(clear=lambda: None),
        refreshButton=MagicMock(),
        _gamepad_tooltip_map={},
        game_library_manager=None,
        gog_api=SimpleNamespace(auth_path=gog_auth_path),
        egs_api=SimpleNamespace(user_path=egs_user_path),
        _refresh_gog_library=lambda: calls.append("gog"),
        _refresh_egs_library=lambda: calls.append("egs"),
        loadGames=lambda **kwargs: calls.append(("load", kwargs)),
    )

    LibraryMixin.refreshGames(cast(Any, window))

    assert calls == [*stores, ("load", {"force_load": True})]

def test_library_refresh_skips_gog_for_portproton_filter(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    auth_path = tmp_path / "auth.json"
    auth_path.touch()
    calls = []
    monkeypatch.setattr(game_config, "get_display_filter", lambda: "portproton")
    monkeypatch.setattr(
        library_tab_module.QTimer,
        "singleShot",
        lambda _delay, callback: callback(),
    )
    window = SimpleNamespace(
        _refresh_in_progress=False,
        searchEdit=SimpleNamespace(clear=lambda: None),
        refreshButton=MagicMock(),
        _gamepad_tooltip_map={},
        game_library_manager=None,
        gog_api=SimpleNamespace(auth_path=auth_path),
        gog_library_worker=None,
        _load_portproton_games_async=lambda callback: callback([]),
        _refresh_gog_library=lambda: calls.append("gog"),
        loadGames=lambda **kwargs: calls.append(("load", kwargs)),
    )

    LibraryMixin.refreshGames(cast(Any, window))

    assert calls == [("load", {"force_load": True})]

def test_library_refresh_uses_selected_source_refresh(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    auth_path = tmp_path / "auth.json"
    auth_path.touch()
    calls = []
    monkeypatch.setattr(game_config, "get_display_filter", lambda: "custom")
    window = SimpleNamespace(
        _refresh_in_progress=False,
        searchEdit=SimpleNamespace(clear=lambda: None),
        refreshButton=MagicMock(),
        _gamepad_tooltip_map={},
        game_library_manager=None,
        gog_api=SimpleNamespace(auth_path=auth_path),
        gog_library_worker=None,
        _load_custom_games_async=lambda callback: callback([]),
        _refresh_custom_library=lambda: calls.append("custom"),
        _refresh_gog_library=lambda: calls.append("gog"),
    )

    LibraryMixin.refreshGames(cast(Any, window))

    assert calls == ["custom"]

def test_gog_library_refresh_failure_reloads_cached_games(
    monkeypatch: MonkeyPatch,
) -> None:
    calls = []
    window = SimpleNamespace(
        gogAccountStatus=SimpleNamespace(setText=lambda text: calls.append(text)),
        loadGames=lambda **kwargs: calls.append(kwargs),
    )
    monkeypatch.setattr(download_tab_module, "_", lambda text: text)

    GOGMixin._on_gog_library_failed(cast(Any, window), "network error")

    assert calls == [
        "Failed to refresh GOG library: network error",
        {"force_load": True},
    ]

def test_gog_login_shows_cached_games_before_refresh(monkeypatch: MonkeyPatch) -> None:
    calls = []
    window = SimpleNamespace(
        gog_api=SimpleNamespace(get_account_name=lambda: "gog-user"),
        gogAccountStatus=SimpleNamespace(setText=lambda text: calls.append(text)),
        loadGames=lambda **kwargs: calls.append(("load", kwargs)),
        _refresh_gog_library=lambda: calls.append("refresh"),
    )
    monkeypatch.setattr(download_tab_module, "_", lambda text: text)

    GOGMixin._on_gog_authenticated(cast(Any, window), True, "")

    assert calls == [
        "gog-user",
        ("load", {"force_load": True}),
        "refresh",
    ]

def test_egs_library_progress_shows_game_count(monkeypatch: MonkeyPatch) -> None:
    values = []
    window = SimpleNamespace(
        egsAccountStatus=SimpleNamespace(setText=values.append),
    )
    monkeypatch.setattr(download_tab_module, "_", lambda text: text)

    GOGMixin._on_egs_library_progress(cast(Any, window), 7, 12)

    assert values == ["Refreshing Epic library… 7/12"]


@mark.parametrize("source_kind, active, current_name, refresh", [
    ("game", True, "Old", True),
    ("game", True, "Other", False),
    ("game", False, "Old", False),
    ("autoinstall", True, "Old", False),
])
def test_replace_game_refreshes_matching_detail_page(
    source_kind: str, active: bool, current_name: str, refresh: bool,
) -> None:
    detail_data = {"name": current_name, "exec_line": "old.exe", "appid": "42"}
    detail_manager = SimpleNamespace(
        _current_detail_source=(source_kind, detail_data),
        _detail_page_active=active,
        _reopen_current_detail_page=MagicMock(),
    )
    manager: Any = GameLibraryManager.__new__(GameLibraryManager)
    manager.main_window = SimpleNamespace(detail_page_manager=detail_manager)
    manager.games = [("Old", "", "", "42", "", "old.exe")]
    manager.filtered_games = list(manager.games)
    manager.game_card_cache = {}
    manager.update_game_grid = MagicMock()
    manager._update_missing_exe_button = MagicMock()
    updated = ("New", "Description", "cover.png", "42", "", "new.exe")

    manager.replace_game_incremental("Old", "old.exe", updated)

    assert manager.games == [updated]
    assert detail_manager._reopen_current_detail_page.call_count == int(refresh)
    if refresh:
        assert detail_data == {
            "name": "New", "description": "Description", "cover_path": "cover.png",
            "exec_line": "new.exe", "appid": "42",
        }
    else:
        assert detail_data == {"name": current_name, "exec_line": "old.exe", "appid": "42"}


def test_shutdown_waits_for_autoinstall_status_workers() -> None:
    worker = MagicMock()
    worker.isRunning.side_effect = [True, False]
    window = SimpleNamespace(autoInstallStatusWorkers=[worker])
    window._stopWorkerThread = MethodType(MainWindowWorkersMixin._stopWorkerThread, window)
    window._stopWorkerThreads = MethodType(MainWindowWorkersMixin._stopWorkerThreads, window)
    window._stopWorker = MethodType(MainWindowWorkersMixin._stopWorker, window)

    MainWindowWorkersMixin._stopBackgroundWorkers(cast(Any, window))

    worker.requestInterruption.assert_called_once_with()
    worker.wait.assert_called_once_with()
    assert window.autoInstallStatusWorkers == []


@mark.parametrize("mode", ("list", "vertical"))
def test_autoinstall_table_columns_match_header(
    monkeypatch: MonkeyPatch, tmp_config_dir: Path, mode: str,
) -> None:
    from PySide6.QtWidgets import QMainWindow, QStackedWidget
    from portprotonqt.theme_manager import ThemeManager, load_theme

    _application = QApplication.instance() or QApplication([])
    window_type = type("AutoInstallWindow", (QMainWindow, cast(Any, AutoInstallMixin)), {})
    window = cast(Any, window_type())
    window.theme = load_theme("standart")
    window.theme_manager = ThemeManager()
    window.auto_card_width = 250
    window.stackedWidget = QStackedWidget()
    window.setCentralWidget(window.stackedWidget)
    window._gamepad_tooltip_map = {}
    for method in ("_register_gamepad_tooltip", "_setup_autoinstall_search_animation",
                   "_build_autoinstall_search_indices", "filterAutoInstallGames",
                   "_load_autoinstall_statuses"):
        setattr(window, method, MagicMock())
    monkeypatch.setattr(autoinstall_tab_module.ui_config, "get_library_layout_mode", lambda _: mode)
    monkeypatch.setattr("portprotonqt.game_card.load_pixmap_async", lambda *args, **kwargs: None)
    window.createAutoInstallTab()
    window._on_autoinstall_games_loaded([
        ("Game", "", "", "", "", "autoinstall:/tmp/game.ppai", "Never", "0h 0m",
         "", "", 0, 0, "autoinstall", "game_1"),
    ])
    card = window.autoInstallGameCards["game_1"]
    header = window.autoInstallStatusHeader.layout()
    assert header.count() == 5
    assert card.layout_.count() == 4
    assert card.layout_.itemAt(1).widget() is card.nameLabel
    assert card.layout_.itemAt(2).widget().text() == "autoinstall"
    assert card.layout_.itemAt(3).widget() is window.autoInstallStatusLabels["game_1"]
    window.resize(1200, 500)
    window.show()
    _application.processEvents()
    for index, stretch in enumerate(window.theme.autoinstallColumnStretches, start=1):
        assert header.stretch(index) == card.layout_.stretch(index) == stretch
        heading = header.itemAt(index).widget()
        assert heading.text() == heading.text().upper()
        if index > 1:
            value = card.layout_.itemAt(index).widget()
            assert heading.alignment() == value.alignment() == Qt.AlignmentFlag.AlignCenter
            assert abs(heading.mapTo(window, heading.rect().center()).x()
                       - value.mapTo(window, value.rect().center()).x()) <= 1
    window.stackedWidget.deleteLater()


def test_shutdown_stops_batch_before_store_processes() -> None:
    calls: list[str] = []
    process = MagicMock()
    process.terminate.side_effect = lambda: calls.append("terminate")
    process.waitForFinished.side_effect = [False, True]
    menu = SimpleNamespace(stop_card_actions=lambda: calls.append("stop_batch"))
    window = SimpleNamespace(
        context_menu_manager=menu, egs_process=process, store_download_queue=[("egs", {})],
        _stopWorkerThread=MagicMock(), _stopWorkerThreads=MagicMock(),
    )
    MainWindowWorkersMixin._stopBackgroundWorkers(cast(Any, window))
    assert calls == ["stop_batch", "terminate"]
    process.kill.assert_called_once_with()
    assert process.waitForFinished.call_count == 2
    assert window.store_download_queue == []


@mark.parametrize("mode", ["grid", "list", "horizontal", "horizontal_top"])
def test_hidden_autoinstall_defers_layout_rebuild(mode: str, monkeypatch: MonkeyPatch) -> None:
    window = cast(Any, AutoInstallMixin())
    window.theme = SimpleNamespace(LIBRARY_LAYOUT_MODE=mode)
    window.autoInstallContainer = MagicMock()
    window.stackedWidget = MagicMock()
    window.stackedWidget.currentIndex.return_value = 0
    window.auto_install_tab_index = 1
    window.autoInstallLoaded = True
    window._set_autoinstall_container_layout = MagicMock()
    window._start_autoinstall_load = MagicMock()
    monkeypatch.setattr(autoinstall_tab_module.ui_config, "get_library_layout_mode", lambda _: mode)

    window.refresh_autoinstall_layout()
    window.refresh_autoinstall_layout()

    assert window._autoinstall_layout_pending is True
    assert window.autoInstallLoaded is False
    window._set_autoinstall_container_layout.assert_not_called()
    window._start_autoinstall_load.assert_not_called()


def test_autoinstall_load_applies_pending_layout_before_loading() -> None:
    window = cast(Any, AutoInstallMixin())
    window._autoinstall_layout_pending = True
    window.autoInstallLoaded = True
    window.refresh_autoinstall_layout = MagicMock()
    window.portproton_api = MagicMock()

    window._start_autoinstall_load()

    window.refresh_autoinstall_layout.assert_called_once_with()
    window.portproton_api.start_autoinstall_games_load.assert_not_called()


def test_library_theme_grid_switch_preserves_cards(
    monkeypatch: MonkeyPatch, tmp_config_dir: Path,
) -> None:
    window = cast(Any, SimpleNamespace(
        library_layout_keys=["theme", "grid"],
        theme=SimpleNamespace(LIBRARY_LAYOUT_MODE="grid"),
        game_library_manager=SimpleNamespace(rebuild_library_layout=MagicMock()),
        refresh_autoinstall_layout=MagicMock(),
    ))
    monkeypatch.setattr(library_tab_module.ui_config, "get_library_layout_mode", lambda _: "grid")
    monkeypatch.setattr(library_tab_module.ui_config, "set_library_layout_mode", MagicMock())
    monkeypatch.setattr(library_tab_module.ui_config, "set_horizontal_card_orientation", MagicMock())

    LibraryMixin._on_library_layout_changed(window, 1)
    LibraryMixin._on_library_layout_changed(window, 0)

    window.game_library_manager.rebuild_library_layout.assert_not_called()
    window.refresh_autoinstall_layout.assert_not_called()


def test_deferred_autoinstall_layout_loads_latest_mode_once(
    monkeypatch: MonkeyPatch,
) -> None:
    window = cast(Any, AutoInstallMixin())
    window.theme = SimpleNamespace(LIBRARY_LAYOUT_MODE="grid")
    window.autoInstallContainer = MagicMock()
    window.autoInstallStatusHeader = MagicMock()
    window.auto_size_slider = MagicMock()
    window.auto_size_slider.maximum.return_value = 250
    window.stackedWidget = MagicMock()
    window.stackedWidget.currentIndex.return_value = 0
    window.auto_install_tab_index = 1
    window.autoInstallLoaded = True
    window.autoInstallLoading = False
    window._set_autoinstall_container_layout = MagicMock()
    window._on_autoinstall_games_loaded = MagicMock()
    window.portproton_api = MagicMock()
    mode = ["list"]
    monkeypatch.setattr(autoinstall_tab_module.ui_config, "get_library_layout_mode", lambda _: mode[0])

    window.refresh_autoinstall_layout()
    mode[0] = "vertical"
    window.refresh_autoinstall_layout()
    window.stackedWidget.currentIndex.return_value = 1
    window._start_autoinstall_load()

    window._set_autoinstall_container_layout.assert_called_once_with("vertical")
    window.portproton_api.start_autoinstall_games_load.assert_called_once_with(
        window._on_autoinstall_games_loaded, force_refresh=False,
    )
    assert window._autoinstall_layout_pending is False
    assert window.autoInstallLoading is True


@mark.parametrize("initial, index, expected", [
    ("all", 2, "gog"),
    ("gog", 4, "gog,portproton"),
    ("gog,portproton", 2, "portproton"),
    ("portproton", 4, "all"),
    ("gog,portproton", 0, "all"),
    ("gog,portproton", 5, "favorites"),
    ("favorites", 2, "gog"),
])
def test_library_source_multiselection(
    initial: str, index: int, expected: str, monkeypatch: MonkeyPatch,
) -> None:
    _application = QApplication.instance() or QApplication([])
    combo = QComboBox()
    labels = ["All", "Steam", "GOG", "Epic Games", "PortProton", "Favorites"]
    combo.addItems(labels)
    combo.setEditable(True)
    saved = MagicMock()
    monkeypatch.setattr(game_config, "get_display_filter", lambda: initial)
    monkeypatch.setattr(game_config, "set_display_filter", saved)
    window = cast(Any, SimpleNamespace(
        filter_keys=["all", "steam", "gog", "egs", "portproton", "favorites"],
        filter_labels=labels, gamesDisplayCombo=combo,
        onlyInstalledCheckBox=MagicMock(),
        _position_library_controls_widget=MagicMock(),
        _on_only_installed_changed=MagicMock(),
    ))

    combo.activated.connect(lambda row: LibraryMixin._on_library_filter_changed(window, row))
    combo.view().setCurrentIndex(combo.model().index(index, 0))
    manager = InputManager.__new__(InputManager)
    manager._activate_list_view_selection(combo.view())

    saved.assert_called_once_with(expected)
    assert combo.currentText() == " + ".join(
        label for key, label in zip(window.filter_keys, labels, strict=True)
        if key in expected.split(",")
    )
    for row, key in enumerate(window.filter_keys):
        assert combo.itemData(row, Qt.ItemDataRole.CheckStateRole) == (
            Qt.CheckState.Checked if key in expected.split(",") else Qt.CheckState.Unchecked
        )


@mark.parametrize("store, app_id, title", [
    ("egs", "skull-and-bones", "Skull and Bones"),
    ("gog", "12345", "The Witcher 3"),
])
def test_store_purchase_appears_after_one_refresh(
    monkeypatch: MonkeyPatch, store: str, app_id: str, title: str,
) -> None:
    library = [{"app_id": "existing", "title": "Existing game"}]
    metadata = []
    monkeypatch.setattr(game_config, "get_library_filters", lambda hidden: (store, False))
    monkeypatch.setattr(game_config, "get_only_installed", lambda: False)
    monkeypatch.setattr(library_tab_module.QTimer, "singleShot", lambda delay, callback: callback())
    monkeypatch.setattr(MainWindow, "_get_custom_store_data", lambda source, app_id, title: (title, ""))
    monkeypatch.setattr(
        "portprotonqt.main_window.get_steam_game_info_async",
        lambda title, url, callback: metadata.append(callback),
    )
    monkeypatch.setattr(
        "portprotonqt.main_window._queue_metadata_lookup",
        lambda lookup, callback, _fallback: callback(lookup()),
    )
    window = cast(Any, SimpleNamespace(
        _loading_games=False, launch_exe=None, _refresh_in_progress=False,
        searchEdit=MagicMock(), refreshButton=MagicMock(), _gamepad_tooltip_map={},
        _upgrade_legacy_gog_library=MagicMock(return_value=False),
        detail_page_manager=SimpleNamespace(_current_detail_source=None),
        game_library_manager=MagicMock(), tray_manager=None, _get_portproton_desktop_files=MagicMock(),
    ))
    api = SimpleNamespace(
        load_library=lambda: library, load_installed=dict,
        is_game_installed=lambda *args: False, get_launch_target=lambda *args: None,
    )
    setattr(window, f"{store}_api", api)
    refresh = MagicMock()
    setattr(window, f"_refresh_{store}_library", refresh)
    setattr(window, f"_update_{store}_account_state", MagicMock())
    window.loadGames = MainWindow.loadGames.__get__(window)
    loader = f"_load_{store}_games_async"
    setattr(window, loader, getattr(MainWindow, loader).__get__(window))
    window.games_loaded = SimpleNamespace(emit=MainWindow.on_games_loaded.__get__(window))
    window.loadGames()
    metadata.pop(0)({})
    assert [game[0] for game in window.games] == ["Existing game"]

    LibraryMixin.refreshGames(window)
    refresh.assert_called_once_with()
    library.append({"app_id": app_id, "title": title})
    getattr(GOGMixin, f"_on_{store}_library_loaded")(window, library)
    metadata.pop(0)({})  # Complete the pre-purchase snapshot last.
    for callback in metadata:
        callback({})

    displayed = window.game_library_manager.set_games.call_args.args[0]
    assert [game[0] for game in displayed] == ["Existing game", title]
    assert displayed[1][5] == f"{store}://install/{app_id}"
    assert window._loaded_library_cache[store] == displayed


def test_egs_refresh_during_library_load_reloads_once(monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setattr(game_config, "get_library_filters", lambda hidden: ("egs", False))
    callbacks = []
    window = cast(Any, SimpleNamespace(
        _loading_games=False, launch_exe=None, _refresh_in_progress=True,
        _load_egs_games_async=callbacks.append, _update_egs_account_state=MagicMock(),
        detail_page_manager=SimpleNamespace(_current_detail_source=None),
        game_library_manager=MagicMock(), tray_manager=None,
        _get_portproton_desktop_files=MagicMock(), _loaded_library_cache={},
    ))
    window.loadGames = MainWindow.loadGames.__get__(window)
    window.games_loaded = SimpleNamespace(emit=MainWindow.on_games_loaded.__get__(window))
    window.loadGames(force_load=True)
    GOGMixin._on_egs_library_loaded(window, [{"app_id": "new"}])
    window.loadGames(force_load=True)
    callbacks[0]([("old",)])
    window.game_library_manager.set_games.assert_not_called()
    assert window._loaded_library_cache == {}
    assert window._refresh_in_progress

    callbacks[1]([("new",)])
    assert len(callbacks) == 2
    assert window._loaded_library_cache == {"egs": [("new",)]}
    assert window.games == [("new",)]
    assert not window._refresh_in_progress


@mark.parametrize("economy_mode, outcome", [(True, "loaded"), (False, "loaded"),
                                               (False, "failed"), (False, "shutdown")])
def test_native_metadata_lookup_keeps_disk_reads_off_gui(
    monkeypatch: MonkeyPatch, economy_mode: bool, outcome: str,
) -> None:
    app = QApplication.instance() or QApplication([])
    window = cast(Any, QMainWindow())
    window.native_library_worker = SimpleNamespace(
        games=[("Game", "Original", "", "", "", "native:///game.desktop")],
        deleteLater=MagicMock(),
    )
    ui_thread = threading.get_ident()
    read_threads: list[int] = []
    deliveries: list[tuple[int, list[tuple]]] = []
    window._native_games_callback = lambda games: deliveries.append((threading.get_ident(), games))
    monkeypatch.setattr(main_window_module.ui_config, "get_economy_mode", lambda: economy_mode)

    def cached_info(_name: str, _path: str) -> dict:
        read_threads.append(threading.get_ident())
        if outcome == "failed":
            raise OSError("unreadable metadata")
        return {"appid": "123", "description": "Updated"}

    monkeypatch.setattr(main_window_module, "get_cached_steam_game_info", cached_info)
    monkeypatch.setattr(main_window_module, "get_steam_game_info_async",
                        lambda name, path, callback: callback(cached_info(name, path)))
    MainWindow._on_native_games_loaded(window)
    if outcome == "shutdown":
        window._shutdown_started = True
    assert main_window_module._METADATA_LOOKUPS.waitForDone(5000)
    app.processEvents()
    assert len(read_threads) == 1 and read_threads[0] != ui_thread
    if outcome == "shutdown":
        assert not deliveries
    else:
        assert len(deliveries) == 1
        thread, games = deliveries[0]
        assert thread == ui_thread
        assert games[0][1] == ("Original" if outcome == "failed" else "Updated")
    window.deleteLater()


@mark.parametrize("source", ["portproton", "native"])
def test_library_loads_only_selected_sources(monkeypatch: MonkeyPatch, source: str) -> None:
    _application = QApplication.instance() or QApplication([])
    monkeypatch.setattr(game_config, "get_display_filter", lambda: f"gog,{source}")
    monkeypatch.setattr(game_config, "get_only_installed", lambda: False)
    callbacks = {}
    loaded = MagicMock()
    window = cast(Any, SimpleNamespace(
        _loading_games=False, launch_exe=None, games_loaded=SimpleNamespace(emit=loaded),
        _load_gog_games_async=lambda callback: callbacks.update(gog=callback),
        _load_portproton_games_async=MagicMock(), _load_native_games_async=MagicMock(),
        _load_steam_games_async=MagicMock(), _load_egs_games_async=MagicMock(),
    ))
    setattr(window, f"_load_{source}_games_async", lambda callback: callbacks.update({source: callback}))

    MainWindow.loadGames(window, force_load=True)
    pp_game = ("PP", "", "", "", "", "pp.exe")
    gog_game = ("GOG", "", "", "", "", "gog://launch/1")
    callbacks["gog"]([gog_game])
    loaded.assert_not_called()
    callbacks[source]([pp_game])

    loaded.assert_called_once_with([pp_game, gog_game] if source == "portproton" else [gog_game, pp_game])
    getattr(window, f"_load_{'native' if source == 'portproton' else 'portproton'}_games_async").assert_not_called()
    window._load_steam_games_async.assert_not_called()
    window._load_egs_games_async.assert_not_called()


@mark.parametrize("click_target", ["text", "arrow"])
def test_library_source_filter_opens_across_entire_field(
    click_target: str, monkeypatch: MonkeyPatch,
) -> None:
    application = QApplication.instance() or QApplication([])
    window = MainWindow.__new__(MainWindow)
    test_window = cast(Any, window)
    source_style = "QListView::indicator { image: none; }"
    test_window.theme = SimpleNamespace(
        CHECKBOX_STYLE="", SOURCE_FILTER_STYLE=source_style,
        COMBOBOX_STYLE="QComboBox { combobox-popup: 0; }", SCROLL_STYLE="",
    )
    test_window._register_gamepad_tooltip = lambda *_args: None
    test_window._delay_library_controls_hover_close = lambda: None
    test_window._position_library_controls_widget = lambda: None
    test_window._on_only_installed_changed = lambda _checked: None
    saved = MagicMock()
    monkeypatch.setattr(game_config, "get_display_filter", lambda: "gog")
    monkeypatch.setattr(game_config, "set_display_filter", saved)
    monkeypatch.setattr(game_config, "get_only_installed", lambda: False)
    monkeypatch.setattr(library_tab_module.ui_config, "get_economy_mode", lambda: False)
    controls = QWidget()
    LibraryMixin._add_library_filter_controls(window, QGridLayout(controls))
    controls.show()
    application.processEvents()
    combo = test_window.gamesDisplayCombo
    line_edit = combo.lineEdit()
    option = QStyleOptionComboBox()
    combo.initStyleOption(option)
    arrow = combo.style().subControlRect(
        QStyle.ComplexControl.CC_ComboBox, option, QStyle.SubControl.SC_ComboBoxArrow, combo
    )
    global_point = combo.mapToGlobal(
        line_edit.geometry().center() if click_target == "text" else arrow.center()
    )
    target = QApplication.widgetAt(global_point)
    assert isinstance(target, QWidget) and target is (line_edit if click_target == "text" else combo)
    assert source_style in combo.styleSheet()

    QTest.mouseMove(target, target.mapFromGlobal(global_point))
    QTest.mouseClick(target, Qt.MouseButton.LeftButton, pos=target.mapFromGlobal(global_point))
    application.processEvents()
    assert combo.view().isVisible()
    index = combo.model().index(test_window.filter_keys.index("portproton"), 0)
    QTest.mouseMove(combo.view().viewport(), combo.view().visualRect(index).center())
    QTest.mouseClick(combo.view().viewport(), Qt.MouseButton.LeftButton,
                     pos=combo.view().visualRect(index).center())
    application.processEvents()
    saved.assert_called_once_with("gog,portproton")
    assert combo.currentText() == "GOG + PortProton"
    controls.close()


@mark.parametrize("readonly", [True, False])
def test_custom_combo_opens_readonly_field_on_mouse_release(readonly: bool) -> None:
    application = QApplication.instance() or QApplication([])
    combo = CustomComboBox()
    combo.addItems(["GOG", "PortProton"])
    combo.setEditable(True)
    line_edit = combo.lineEdit()
    assert line_edit is not None
    line_edit.setReadOnly(readonly)
    line_edit.installEventFilter(combo)
    combo.show()
    application.processEvents()

    QTest.mousePress(line_edit, Qt.MouseButton.LeftButton, pos=line_edit.rect().center())
    assert not combo.view().isVisible()
    QTest.mouseRelease(line_edit, Qt.MouseButton.LeftButton, pos=line_edit.rect().center())
    application.processEvents()
    assert combo.view().isVisible() is readonly
    combo.hidePopup()
    combo.close()


def _steam_snapshot(text: str | bytes, created: float = 1.0) -> list[dict[str, Any]]:
    if isinstance(text, bytes):
        text = text.decode()
    snapshot = []
    for line in text.splitlines():
        pid, parent, name, args = line.split(maxsplit=3)
        snapshot.append({
            "pid": int(pid), "ppid": int(parent), "name": name,
            "cmdline": args.split(), "create_time": created,
        })
    return snapshot


@mark.parametrize(
    ("command", "running"),
    [
        ("123 789 reaper /steam/reaper SteamLaunch AppId=620 -- /game", True),
        ("123 789 reaper /steam/reaper SteamLaunch AppId=6200 -- /game", False),
        ("123 1 steam steam SteamLaunch AppId=620", False),
        ("123 789 reaper /steam/reaper SteamLaunch AppId=1 -- AppId=620", False),
    ],
)
def test_steam_watch_matches_exact_game(command: str, running: bool) -> None:
    process = MagicMock()
    process.error = None
    process.result = MainWindow._collect_steam_processes("620", _steam_snapshot(command.encode()), {})
    button = MagicMock()
    watch = {
        "process": process, "button": button, "running": False,
        "stop": False,
    }
    window = SimpleNamespace(
        _steam_watches={"620": watch}, theme_manager=MagicMock(),
        _finish_steam_watch=MagicMock(),
    )
    MainWindow._steam_scan_finished(cast(Any, window), "620")
    assert watch["running"] is running
    button.setEnabled.assert_called_once_with(running)
    window._finish_steam_watch.assert_not_called()


def test_steam_stop_signals_only_selected_reaper(monkeypatch: MonkeyPatch) -> None:
    snapshot = _steam_snapshot(
        "123 789 reaper /steam/reaper SteamLaunch AppId=620 -- /game\n"
        "456 789 reaper /steam/reaper SteamLaunch AppId=730 -- /other\n"
        "789 1 steam steam\n"
    )
    process = MagicMock()
    process.create_time.return_value = 1.0
    factory = MagicMock(return_value=process)
    monkeypatch.setattr(main_window_module.psutil, "Process", factory)
    monkeypatch.setattr(main_window_module.psutil, "process_iter", lambda _attrs: [
        SimpleNamespace(info=info) for info in snapshot
    ])
    parent = QObject()
    worker = main_window_module.SteamGameScanWorker("620", parent)
    worker.stop_started = main_window_module.time.monotonic()
    worker.run()
    factory.assert_called_once_with(123)
    process.send_signal.assert_called_once_with(signal.SIGTERM)


@mark.parametrize("was_running", [False, True])
def test_steam_watch_waits_until_game_has_run(was_running: bool) -> None:
    process = MagicMock()
    process.error = None
    process.result = MainWindow._collect_steam_processes("620", _steam_snapshot(b""), {})
    window = SimpleNamespace(
        _steam_watches={"620": {
            "process": process, "button": None, "running": was_running,
            "stop": False,
        }},
        _finish_steam_watch=MagicMock(),
    )
    MainWindow._steam_scan_finished(cast(Any, window), "620")
    window._finish_steam_watch.assert_not_called()
    assert window._steam_watches["620"]["running"] is False
    if was_running:
        assert window._steam_watches["620"]["launch_requested"] is False


def test_steam_watch_cleanup_waits_for_scan_and_restores_button() -> None:
    process, timer, button = MagicMock(), MagicMock(), MagicMock()
    window = SimpleNamespace(
        _steam_watches={"620": {"process": process, "timer": timer, "button": button}},
        theme_manager=MagicMock(),
    )
    MainWindow._finish_steam_watch(cast(Any, window), "620")
    assert window._steam_watches == {}
    timer.stop.assert_called_once()
    process.blockSignals.assert_called_once_with(True)
    process.requestInterruption.assert_called_once()
    process.wait.assert_called_once()
    process.deleteLater.assert_called_once()
    button.setEnabled.assert_called_once_with(True)


def test_steam_watch_rebinds_detail_button_without_stopping() -> None:
    button = MagicMock()
    watch = {"running": True, "launch_requested": True, "stop": False, "button": None}
    window = SimpleNamespace(
        _steam_watches={"620": watch}, _scan_steam_game=MagicMock(),
        _launch_steam_game=MagicMock(),
    )
    MainWindow._toggle_steam_game(cast(Any, window), "steam://rungameid/620", button, False)
    assert watch["button"] is button
    assert watch["stop"] is False
    window._launch_steam_game.assert_not_called()
    window._scan_steam_game.assert_called_once_with("620")
    MainWindow._toggle_steam_game(cast(Any, window), "steam://rungameid/620", button)
    assert watch["stop"] is True


def test_steam_watch_launches_previously_observed_idle_game() -> None:
    button = MagicMock()
    watch = {"running": False, "launch_requested": False, "stop": False}
    window = SimpleNamespace(
        _steam_watches={"620": watch}, _scan_steam_game=MagicMock(),
        _launch_steam_game=MagicMock(),
    )
    MainWindow._toggle_steam_game(cast(Any, window), "steam://rungameid/620", button)
    window._launch_steam_game.assert_called_once_with("steam://rungameid/620")
    assert watch["launch_requested"] is True
    button.setEnabled.assert_called_once_with(False)


def test_steam_watch_retains_orphaned_game_but_not_reused_pid() -> None:
    output = (
        "100 1 steam steam\n"
        "123 100 reaper /steam/reaper SteamLaunch AppId=620 -- /game\n"
        "124 123 wine wine /game.exe\n"
        "125 124 game.exe /game.exe\n"
        "200 100 reaper /steam/reaper SteamLaunch AppId=730 -- /other\n"
    )
    known = MainWindow._collect_steam_processes("620", _steam_snapshot(output), {})
    assert set(known) == {123, 124, 125}
    orphaned = "124 1 wine wine /game.exe\n125 1 game.exe /game.exe\n"
    known = MainWindow._collect_steam_processes("620", _steam_snapshot(orphaned), known)
    assert set(known) == {124, 125}
    assert MainWindow._collect_steam_processes("620", _steam_snapshot("124 1 other /other\n", created=2.0), known) == {}


def test_steam_stop_signals_descendants_and_escalates(monkeypatch: MonkeyPatch) -> None:
    processes = {123: MagicMock(), 124: MagicMock()}
    for process in processes.values():
        process.create_time.return_value = 1.0
    monkeypatch.setattr(main_window_module.psutil, "Process", lambda pid: processes[pid])
    monkeypatch.setattr(main_window_module.time, "monotonic", lambda: 10.0)
    watch = {"known": {123: {"create_time": 1.0}, 124: {"create_time": 1.0}}}
    MainWindow._stop_steam_processes("620", watch)
    for process in processes.values():
        process.send_signal.assert_called_once_with(signal.SIGTERM)
        process.send_signal.reset_mock()
    monkeypatch.setattr(main_window_module.time, "monotonic", lambda: 14.0)
    MainWindow._stop_steam_processes("620", watch)
    for process in processes.values():
        process.send_signal.assert_called_once_with(signal.SIGKILL)


def test_steam_watch_keeps_stop_during_preparation_gap(monkeypatch: MonkeyPatch) -> None:
    process = MagicMock()
    process.error = None
    process.result = MainWindow._collect_steam_processes("620", _steam_snapshot(b"123 1 reaper /steam/reaper SteamLaunch AppId=620 Install=1 -- /setup\n"), {})
    watch = {"process": process, "button": None, "running": False, "stop": False}
    window = SimpleNamespace(_steam_watches={"620": watch})
    monkeypatch.setattr(main_window_module.time, "monotonic", lambda: 10.0)
    MainWindow._steam_scan_finished(cast(Any, window), "620")
    process.error = None
    process.result = MainWindow._collect_steam_processes("620", _steam_snapshot(b""), {})
    monkeypatch.setattr(main_window_module.time, "monotonic", lambda: 1000.0)
    MainWindow._steam_scan_finished(cast(Any, window), "620")
    assert watch["running"] is True
    process.error = None
    process.result = MainWindow._collect_steam_processes("620", _steam_snapshot(b"456 1 reaper /steam/reaper SteamLaunch AppId=620 -- /game\n"), {})
    MainWindow._steam_scan_finished(cast(Any, window), "620")
    assert watch["preparing"] is False
    process.error = None
    process.result = MainWindow._collect_steam_processes("620", _steam_snapshot(b""), {})
    MainWindow._steam_scan_finished(cast(Any, window), "620")
    assert watch["running"] is True
    monkeypatch.setattr(main_window_module.time, "monotonic", lambda: 1004.0)
    MainWindow._steam_scan_finished(cast(Any, window), "620")
    assert watch["running"] is False


def test_system_keyboard_control_hint_opens_keyboard() -> None:
    window = SimpleNamespace(system_keyboard=SimpleNamespace(toggle=MagicMock()))

    MainWindowControlHintsMixin._triggerControlHintAction(cast(Any, window), "system_keyboard")

    window.system_keyboard.toggle.assert_called_once_with()


@mark.parametrize("tool", ["winecfg", "regedit", "winefile", "cmd", "uninstaller", "taskmgr"])
@mark.parametrize("running", [False, True])
def test_wine_settings_tools_use_unified_command(
    monkeypatch: MonkeyPatch, tool: str, running: bool,
) -> None:
    process = MagicMock()
    monkeypatch.setattr("portprotonqt.tabs.wine_tab.QProcess", MagicMock(return_value=process))
    window = MagicMock()
    window.game_processes = [MagicMock()] if running else []
    window.target_exe = "game.exe" if running else None
    window.start_sh = ["bash", "/path with spaces/start.sh"]
    window.wineCombo.currentText.return_value = "WINE_LG"
    window.prefixCombo.currentText.return_value = "my prefix"

    WineMixin.launch_generic_tool(window, tool)

    process.start.assert_called_once_with(
        "bash", ["/path with spaces/start.sh", "cli", "--wine-session-tool", tool, "WINE_LG", "MY_PREFIX"],
    )
    window._start_wine_process_monitor.assert_called_once_with(tool)



def test_silent_tray_includes_wine_tools_menu(monkeypatch: MonkeyPatch) -> None:
    _application = QApplication.instance() or QApplication([])
    manager = TrayManager.__new__(TrayManager)
    manager.tray_menu = QMenu()
    owner = QWidget()
    manager.pause_game_action = QAction("Pause Game", owner)
    manager.stop_game_action = QAction("Stop Game", owner)
    manager.wine_tools_menu = create_wine_tools_menu(manager.tray_menu, ["portproton"])
    manager.update_game_actions = MagicMock()
    start = MagicMock(return_value=(True, 123))
    monkeypatch.setattr("portprotonqt.tray_manager.QProcess.startDetached", start)

    manager.set_minimal_mode()

    tools = manager.tray_menu.actions()[2].menu()
    assert isinstance(tools, QMenu)
    assert len(tools.actions()) == 6
    tools.actions()[1].trigger()
    start.assert_called_once_with("portproton", ["cli", "--wine-session-tool", "taskmgr"])
