"""Boot page rendering, startup transition, and shutdown regressions."""
from collections.abc import Generator
from pathlib import Path
from time import monotonic, sleep
from types import MethodType, SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock

from pytest import MonkeyPatch, fixture, mark
from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QColor, QImage, QKeySequence, QShortcut
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMainWindow, QStackedWidget, QWidget

import portprotonqt.boot_animation as boot
from portprotonqt.config import display_config
from portprotonqt.main_window import MainWindow
from portprotonqt.themes.standart.styles import constants
from portprotonqt.themes.standart.styles.base import BOOT_ANIMATION_STYLE


def test_native_boot_without_vaapi_stops_cleanly(tmp_path: Path, monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setenv("SDL_AUDIO_DRIVER", "dummy")
    monkeypatch.setenv("LIBVA_DRIVER_NAME", "nonexistent_test_driver")
    monkeypatch.setenv("LIBVA_DRIVERS_PATH", str(tmp_path))
    video = Path(boot.__file__).parent / "themes" / "standart" / "bootanimation.mp4"
    player = boot.MediaPlayer(video=True)
    timeout_seconds = 5
    try:
        player.play(str(video), 320, 180)
        deadline = monotonic() + timeout_seconds
        frame = None
        while frame is None and player.is_playing() and monotonic() < deadline:
            frame = player.frame()
            sleep(0.01)
        assert frame is not None
        assert (frame.width(), frame.height()) == (320, 180)
    finally:
        player.stop()
    assert not player.is_playing()
    assert player.frame() is None


def test_theme_video_lookup(tmp_path: Path, monkeypatch: MonkeyPatch) -> None:
    child = tmp_path / "child"
    parent = tmp_path / "parent"
    child.mkdir()
    parent.mkdir()
    monkeypatch.setattr(boot, "_find_theme_folder", lambda name: str(tmp_path / name))
    monkeypatch.setattr(boot, "_read_theme_parent_name", lambda _name: "parent")
    assert boot.find_boot_video("child") is None
    parent_video = parent / "bootanimation.mp4"
    parent_video.write_bytes(b"video")
    assert boot.find_boot_video("child") == str(parent_video)
    for extension in ("m4v", "mkv", "avi", "webm"):
        alternative = child / f"bootanimation.{extension}"
        alternative.write_bytes(b"video")
        assert boot.find_boot_video("child") == str(alternative)
        alternative.unlink()
    (child / "bootanimation.webm").write_bytes(b"video")
    child_video = child / "bootanimation.mp4"
    child_video.write_bytes(b"video")
    assert boot.find_boot_video("child") == str(child_video)
    child_video.unlink()
    child_video.symlink_to(parent_video)
    assert boot.find_boot_video("child") is None


@fixture
def startup(tmp_path: Path, monkeypatch: MonkeyPatch) -> Generator[Any, None, None]:
    app = QApplication.instance() or QApplication([])
    player = MagicMock()
    player.frame.return_value = None
    monkeypatch.setattr(boot, "MediaPlayer", MagicMock(return_value=player))
    monkeypatch.setattr(boot, "find_boot_video", lambda _name: str(tmp_path / "video.mp4"))
    monkeypatch.setattr(display_config, "get_boot_animation_enabled", lambda: True)
    window = cast(Any, QMainWindow())
    window.setStyleSheet(f"QWidget {{ background: {constants.color_surface}; }}")
    window.theme = SimpleNamespace(BOOT_ANIMATION_STYLE=BOOT_ANIMATION_STYLE,
                                   bootAnimationFrameIntervalMs=constants.bootAnimationFrameIntervalMs,
                                   bootAnimationTimeoutMs=constants.bootAnimationTimeoutMs)
    window.current_theme_name = "test"
    window.startup_stack = QStackedWidget(window)
    library = QWidget()
    window.startup_stack.addWidget(library)
    window.setCentralWidget(window.startup_stack)
    window.boot_animation = None
    window.game_library_manager = MagicMock()
    loader = MagicMock()
    window.startup_load_timer = QTimer(window)
    window.startup_load_timer.setSingleShot(True)
    window.startup_load_timer.timeout.connect(loader)
    window.startup_load_timer.start()
    window._finish_boot_animation = MethodType(MainWindow._finish_boot_animation, window)
    window.showFullScreen()
    MainWindow.start_boot_animation(window)
    yield SimpleNamespace(app=app, window=window, library=library, player=player, loader=loader)
    if window.boot_animation is not None:
        window.boot_animation.stop()
    window.close()
    window.deleteLater()


def test_startup_renders_black_and_real_video_frames(startup: Any) -> None:
    window = startup.window
    animation = window.boot_animation
    startup.player.play.assert_not_called()
    window.resize(200, 200)
    window.show()
    startup.app.processEvents()
    startup.player.play.assert_called_once_with(
        animation._video_path, 200, 200,
    )
    startup.loader.assert_called_once_with()
    assert not window.startup_load_timer.isActive()
    assert window.startup_stack.currentWidget() is animation
    assert not animation.isWindow()
    assert not startup.library.isVisible()
    black = QColor(constants.color_boot_animation)
    image = animation.grab().toImage()
    assert image.pixelColor(0, 0) == black
    assert image.pixelColor(image.width() // 2, image.height() // 2) == black
    frame = QImage(32, 16, QImage.Format.Format_RGB32)
    color = QColor(constants.color_accent)
    frame.fill(color)
    startup.player.frame.return_value = frame
    animation.frame_timer.timeout.emit()
    assert animation.video.isVisible()
    assert animation.video.geometry().center() == animation.rect().center()
    assert animation.video.width() == animation.width()
    assert animation.video.height() == animation.width() // 2
    assert animation.video.pixmap().toImage().pixelColor(0, 0) == color
    image = animation.grab().toImage()
    assert image.pixelColor(100, 0) == black
    assert image.pixelColor(image.width() // 2, image.height() - 1) == black

    square_frame = QImage(16, 16, QImage.Format.Format_RGB32)
    square_frame.fill(color)
    startup.player.frame.return_value = square_frame
    animation.frame_timer.timeout.emit()
    assert animation.video.geometry() == animation.rect()


@mark.parametrize("reason", ["end", "error", "key", "click", "timeout"])
def test_startup_completion_reveals_library_without_reloading(startup: Any, reason: str) -> None:
    animation = startup.window.boot_animation
    startup.window.show()
    startup.app.processEvents()
    startup.loader.assert_called_once_with()
    assert not startup.library.isVisible()
    startup.window.game_library_manager._schedule_focus_first_card.assert_not_called()
    if reason == "end":
        startup.player.is_playing.return_value = False
        animation.frame_timer.timeout.emit()
    elif reason == "error":
        startup.player.is_playing.side_effect = RuntimeError("invalid MP4")
        animation.frame_timer.timeout.emit()
    elif reason == "key":
        QTest.keyClick(animation, Qt.Key.Key_Space)
    elif reason == "click":
        QTest.mouseClick(animation, Qt.MouseButton.LeftButton)
    else:
        animation.timeout.timeout.emit()
    animation.finish()
    startup.app.processEvents()
    assert startup.window.boot_animation is None
    assert startup.window.startup_stack.currentWidget() is startup.library
    assert startup.library.isVisible()
    startup.player.stop.assert_called_once_with()
    startup.loader.assert_called_once_with()
    startup.window.game_library_manager._schedule_focus_first_card.assert_called_once_with()


def test_boot_blocks_window_shortcuts_until_playback_finishes(startup: Any) -> None:
    shortcut = QShortcut(QKeySequence(Qt.Key.Key_F5), startup.window)
    activated = MagicMock()
    shortcut.activated.connect(activated)
    startup.window.show()
    startup.app.processEvents()
    animation = startup.window.boot_animation

    QTest.keyClick(startup.window, Qt.Key.Key_F5)
    activated.assert_not_called()
    assert startup.window.boot_animation is animation

    animation.finish()
    QTest.keyClick(startup.window, Qt.Key.Key_F5)
    activated.assert_called_once_with()


def test_shutdown_cancels_pending_playback_without_loading(startup: Any) -> None:
    animation = startup.window.boot_animation
    startup.window.startup_load_timer.stop()
    startup.app.aboutToQuit.emit()
    startup.app.processEvents()
    startup.player.play.assert_not_called()
    startup.player.stop.assert_called_once_with()
    startup.loader.assert_not_called()
    assert not animation.timeout.isActive()
    assert not animation.frame_timer.isActive()


def test_gamepad_button_skips_boot_before_normal_routing(startup: Any) -> None:
    from PySide6.QtCore import QObject
    from portprotonqt.input_manager import InputManager
    from portprotonqt.input_manager.constants import PAD_BUTTON_SOUTH

    manager: Any = InputManager.__new__(InputManager)
    QObject.__init__(manager)
    manager._parent = startup.window
    manager._button_states = {}
    manager.mouse_emulation_enabled = True
    manager.emulation_active = True
    manager.emulation_triggered = True
    manager.button_event.connect(manager.handle_button_slot, Qt.ConnectionType.QueuedConnection)
    startup.app.processEvents()
    manager._handle_button_value(0, PAD_BUTTON_SOUTH, 0, 1.0)
    startup.app.processEvents()
    assert startup.window.boot_animation is not None
    manager._handle_button_value(0, PAD_BUTTON_SOUTH, 1, 2.0)
    assert startup.window.boot_animation is not None
    startup.app.processEvents()
    assert startup.window.boot_animation is None
    startup.app.processEvents()
    startup.loader.assert_called_once_with()


def test_boot_polling_only_handles_gamepad_buttons(startup: Any) -> None:
    from portprotonqt.input_manager.runtime import GamepadRuntimeMixin

    manager = MagicMock(running=True, pending_menu_fullscreen_time=1.0)
    manager._parent = startup.window
    manager.gamepad.update.return_value = False
    manager.gamepad.connected.return_value = True

    GamepadRuntimeMixin._poll_gamepad(manager)

    manager._poll_button_events.assert_called_once()
    manager._handle_pending_menu_fullscreen.assert_not_called()
    manager._poll_hat_events.assert_not_called()
    manager._poll_axis_events.assert_not_called()
    manager.update_mouse_position.assert_not_called()
    assert manager.pending_menu_fullscreen_time == 0.0


@mark.parametrize("games", [[], [("Game",)]])
def test_library_populates_during_boot(startup: Any, games: list[tuple], monkeypatch: MonkeyPatch) -> None:
    from portprotonqt.config import game_config

    monkeypatch.setattr(game_config, "get_library_filters", lambda hidden: ("steam", False))
    window = startup.window
    window._loading_games = True
    window.tray_manager = None
    window._get_portproton_desktop_files = MagicMock(return_value=set())
    window.game_library_manager.games = []
    startup.app.processEvents()
    MainWindow.on_games_loaded(window, games)
    assert not window._loading_games
    assert window.boot_animation.isVisible()
    window.game_library_manager.set_games.assert_called_once_with(games, focus_first_card=True)
    window.boot_animation.finish()
    window.game_library_manager.set_games.assert_called_once()
    startup.loader.assert_called_once_with()


def test_runtime_boot_does_not_reload_library(startup: Any) -> None:
    startup.app.processEvents()
    startup.window.boot_animation.finish()
    startup.app.processEvents()
    startup.loader.reset_mock()
    MainWindow.start_boot_animation(startup.window)
    animation = startup.window.boot_animation
    assert animation is not None
    startup.app.processEvents()
    animation.finish()
    startup.app.processEvents()
    startup.loader.assert_not_called()


def test_windowed_launch_does_not_show_boot(startup: Any) -> None:
    startup.app.processEvents()
    startup.window.boot_animation.finish()
    startup.window.showNormal()
    MainWindow.start_boot_animation(startup.window)
    assert startup.window.boot_animation is None


def test_disabled_boot_does_not_start(startup: Any, monkeypatch: MonkeyPatch) -> None:
    startup.app.processEvents()
    startup.window.boot_animation.finish()
    monkeypatch.setattr(display_config, "get_boot_animation_enabled", lambda: False)
    lookup = MagicMock()
    monkeypatch.setattr(boot, "find_boot_video", lookup)
    MainWindow.start_boot_animation(startup.window)
    assert startup.window.boot_animation is None
    lookup.assert_not_called()
