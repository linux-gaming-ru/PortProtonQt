"""Theme boot video rendered inside the application's startup page."""
import os
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QPixmap, QResizeEvent, QWindow
from PySide6.QtWidgets import QApplication, QLabel, QWidget

from portprotonqt.logger import get_logger
from portprotonqt.native_media import MediaPlayer
from portprotonqt.theme_manager import _find_theme_folder, _read_theme_parent_name

logger = get_logger(__name__)


def find_boot_video(theme_name: str) -> str | None:
    """Find the theme's boot video, following its inheritance chain."""
    visited = set()
    while theme_name and theme_name not in visited:
        visited.add(theme_name)
        folder = _find_theme_folder(theme_name)
        if folder is not None:
            candidates = Path(folder).glob("bootanimation.*")
            for path in sorted(candidates, key=lambda item: (item.suffix.lower() != ".mp4", item.name)):
                if path.stem != "bootanimation" or not path.is_file():
                    continue
                if os.path.dirname(os.path.realpath(path)) == os.path.realpath(folder):
                    return str(path)
                logger.warning("Boot video outside theme directory blocked: %s", path)
                return None
        theme_name = _read_theme_parent_name(theme_name) or ""
    return None


class BootAnimation(QWidget):
    finished = Signal()

    def __init__(self, theme: Any, video_path: str, parent: QWidget) -> None:
        player = MediaPlayer(video=True)

        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setStyleSheet(theme.BOOT_ANIMATION_STYLE)
        self._video_path = video_path
        self._stopped = False
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.video = QLabel(self)
        self.video.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.video.setScaledContents(True)
        self.video.hide()
        self.player = player
        self.frame_timer = QTimer(self)
        self.frame_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.frame_timer.setInterval(theme.bootAnimationFrameIntervalMs)
        self.frame_timer.timeout.connect(self._update_frame)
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
        try:
            self.player.play(self._video_path, self.width(), self.height())
            self.frame_timer.start()
        except RuntimeError as error:
            logger.warning("Boot video startup failed: %s", error)
            self.finish()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self.player.set_size(self.width(), self.height())
        self._resize_video()

    def _resize_video(self) -> None:
        size = self.video.pixmap().size()
        if self._stopped or size.isEmpty():
            return
        target = QRect(QPoint(), size.scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio))
        target.moveCenter(self.rect().center())
        self.video.setGeometry(target)
        self.video.show()

    def _update_frame(self) -> None:
        if self._stopped:
            return
        try:
            frame = self.player.frame()
            if frame is not None:
                resize = self.video.isHidden() or self.video.pixmap().size() != frame.size()
                self.video.setPixmap(QPixmap.fromImage(frame))
                if resize:
                    self._resize_video()
            elif not self.player.is_playing():
                self.finish()
        except RuntimeError as error:
            logger.warning("Boot video playback failed: %s", error)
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
        self.frame_timer.stop()
        self.player.stop()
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
