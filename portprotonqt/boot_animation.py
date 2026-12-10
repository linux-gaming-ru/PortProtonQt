"""Theme boot video rendered inside the application's startup page."""
import os
from typing import Any

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QPalette, QResizeEvent, QWindow
from PySide6.QtWidgets import QApplication, QWidget

from portprotonqt.logger import get_logger
from portprotonqt.theme_manager import _find_theme_folder, _read_theme_parent_name

logger = get_logger(__name__)


def find_boot_video(theme_name: str) -> str | None:
    """Find the theme's boot video, following its inheritance chain."""
    visited = set()
    while theme_name and theme_name not in visited:
        visited.add(theme_name)
        folder = _find_theme_folder(theme_name)
        if folder is not None:
            path = os.path.join(folder, "bootanimation.mp4")
            if os.path.isfile(path):
                if os.path.dirname(os.path.realpath(path)) == os.path.realpath(folder):
                    return path
                logger.warning("Boot video outside theme directory blocked: %s", path)
                return None
        theme_name = _read_theme_parent_name(theme_name) or ""
    return None


class BootAnimation(QWidget):
    finished = Signal()

    def __init__(self, theme: Any, video_path: str, parent: QWidget) -> None:
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
        from PySide6.QtMultimediaWidgets import QVideoWidget

        super().__init__(parent)
        palette = self.palette()
        palette.setColor(QPalette.ColorRole.Window, QColor(theme.color_boot_animation))
        self.setPalette(palette)
        self.setAutoFillBackground(True)
        self._video_path = video_path
        self._stopped = False
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.video = QVideoWidget(self)
        self.video.hide()
        self.sink = self.video.videoSink()
        self.sink.videoSizeChanged.connect(self._resize_video)
        self.audio = QAudioOutput(self)
        self.player = QMediaPlayer(self)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(self.video)
        self.player.mediaStatusChanged.connect(self._media_status_changed)
        self.player.errorOccurred.connect(self._playback_error)
        self.timeout = QTimer(self)
        self.timeout.setSingleShot(True)
        self.timeout.setInterval(theme.bootAnimationTimeoutMs)
        self.timeout.timeout.connect(self.finish)

    def start(self) -> None:
        if self._stopped:
            return
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
        self.setFocus(Qt.FocusReason.OtherFocusReason)
        self.timeout.start()
        self.player.setSource(QUrl.fromLocalFile(self._video_path))
        if not self._stopped:
            self.player.play()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._resize_video()

    def _resize_video(self) -> None:
        size = self.sink.videoSize()
        if self._stopped or size.isEmpty():
            return
        target = QRect(QPoint(), size.scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio))
        target.moveCenter(self.rect().center())
        self.video.setGeometry(target)
        self.video.show()

    def _media_status_changed(self, status: object) -> None:
        from PySide6.QtMultimedia import QMediaPlayer

        if status == QMediaPlayer.MediaStatus.EndOfMedia:
            self.finish()

    def _playback_error(self, error: object, message: str) -> None:
        logger.warning("Boot video playback failed: %s", message)
        self.finish()

    def finish(self) -> None:
        if not self._stopped:
            self.stop()
            self.finished.emit()

    def stop(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        self.timeout.stop()
        self.player.stop()
        # Qt accepts None to detach the output; the PySide6 stub omits it.
        self.player.setVideoOutput(None)  # pyright: ignore[reportArgumentType]
        self.video.hide()
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        event_type = event.type()
        if event_type in (QEvent.Type.KeyPress, QEvent.Type.MouseButtonPress):
            window = self.window().windowHandle()
            if watched is self or watched is self.video or (
                window is not None and isinstance(watched, QWindow)
                and (watched is window or window.isAncestorOf(watched))
            ):
                self.finish()
            return True
        if event_type in (
            QEvent.Type.ShortcutOverride, QEvent.Type.Shortcut,
            QEvent.Type.KeyRelease, QEvent.Type.MouseButtonRelease,
            QEvent.Type.MouseButtonDblClick, QEvent.Type.MouseMove, QEvent.Type.Wheel,
            QEvent.Type.ContextMenu, QEvent.Type.TouchBegin, QEvent.Type.TouchUpdate,
            QEvent.Type.TouchEnd, QEvent.Type.TabletPress, QEvent.Type.TabletMove,
            QEvent.Type.TabletRelease, QEvent.Type.NativeGesture,
            QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop,
        ):
            event.accept()
            return True
        return super().eventFilter(watched, event)
