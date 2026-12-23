# SPDX-License-Identifier: GPL-3.0-or-later
"""Render the active Vulkan panel without creating a focusable window."""

import ctypes
import fcntl
import mmap
import os
import socket
import struct
from collections import deque
from enum import IntEnum
from typing import Any

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QRect, QSocketNotifier, Qt, QTime, QTimer
from PySide6.QtGui import QColor, QFont, QImage, QPainter

from portprotonqt.input_manager.constants import BUTTONS, SYSTEM_VOLUME_STEP
from portprotonqt.localization import _
from portprotonqt.logger import get_logger

logger = get_logger(__name__)
ADDRESS = f'\0portprotonqt-overlay-v2-{os.getuid()}'
POINT = struct.Struct('=hh')
SAMPLE_MS = 1000
HISTORY_SECONDS = 30
AUDIO_TIMEOUT_MS = 2000
DEFAULT_OUTPUT = '@DEFAULT_AUDIO_SINK@'
STATE = struct.Struct('=II')
CREDENTIALS = struct.Struct('3i')
# Linux UAPI: standalone Python builds may omit os.memfd_create and fcntl seals.
MFD_CLOEXEC = 0x0001
MFD_ALLOW_SEALING = 0x0002
F_ADD_SEALS = 1033
FRAME_SEALS = 0x0002 | 0x0004 | 0x0008  # SHRINK | GROW | WRITE
libc = ctypes.CDLL(None, use_errno=True)


class Tab(IntEnum):
    MENU = 0
    PERFORMANCE = 1
    AUDIO = 2
    CONTROLLER = 3


class VulkanOverlay(QObject):
    """Serve one X11-grabbed panel at a time over a local sequenced socket."""

    def __init__(self, owner: Any) -> None:
        super().__init__(owner)
        self.owner = owner
        self.client: socket.socket | None = None
        self.reader: QSocketNotifier | None = None
        self.listener: QSocketNotifier | None = None
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.state: tuple[int, int] | None = None
        self.selected = 0
        self.direction = self.horizontal = 0
        self.tab = Tab.MENU
        self.history: deque[int] = deque(maxlen=HISTORY_SECONDS)
        self.clock = QTime.currentTime().toString('HH:mm')
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._sample)
        self.volume: int | None = None
        self.muted = False
        self.audio = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        env.insert('LC_ALL', 'C')
        self.audio.setProcessEnvironment(env)
        self.audio.finished.connect(self._audio_finished)
        self.audio.errorOccurred.connect(self._audio_error)
        self.audio_timeout = QTimer(self)
        self.audio_timeout.setSingleShot(True)
        self.audio_timeout.timeout.connect(self.audio.kill)
        try:
            self.server.setblocking(False)
            self.server.bind(ADDRESS)
            self.server.listen(1)
        except OSError as error:
            logger.warning('Vulkan overlay unavailable: %s', error)
            self.server.close()
            return
        self.listener = QSocketNotifier(self.server.fileno(), QSocketNotifier.Type.Read, self)
        self.listener.activated.connect(self._accept)

    def _accept(self) -> None:
        try:
            client, _address = self.server.accept()
            client.setblocking(False)
            credentials = client.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, CREDENTIALS.size)
        except OSError as error:
            logger.warning('Cannot accept Vulkan overlay: %s', error)
            return
        if CREDENTIALS.unpack(credentials)[1] != os.getuid():
            client.close()
            return
        self._disconnect()
        self.client = client
        self.reader = QSocketNotifier(client.fileno(), QSocketNotifier.Type.Read, self)
        self.reader.activated.connect(self._receive)

    def _disconnect(self) -> None:
        if self.reader is not None:
            self.reader.setEnabled(False)
            self.reader.deleteLater()
            self.reader = None
        if self.client is not None:
            self.client.close()
            self.client = None
        self.state = None
        self.timer.stop()
        self.history.clear()
        self.tab = Tab.MENU
        self.selected = self.direction = self.horizontal = 0
        self.volume = None
        self.audio_timeout.stop()
        if self.audio.state() != QProcess.ProcessState.NotRunning:
            self.audio.kill()

    def shutdown(self) -> None:
        if self.listener is not None:
            self.listener.setEnabled(False)
        self._disconnect()
        self.server.close()
        if self.audio.state() != QProcess.ProcessState.NotRunning:
            self.audio.waitForFinished(AUDIO_TIMEOUT_MS)

    def _receive(self) -> None:
        if self.client is None:
            return
        try:
            packet = self.client.recv(STATE.size + 1)
        except OSError as error:
            logger.warning('Vulkan overlay disconnected: %s', error)
            self._disconnect()
            return
        if len(packet) == POINT.size and self.state is not None:
            self._click(*POINT.unpack(packet))
            return
        if packet in (b'N', b'A', b'L', b'R', b'P', b'S') and self.state is not None:
            self._navigate(packet)
            return
        if len(packet) != STATE.size:
            self._disconnect()
            return
        previous = self.state
        self.state = STATE.unpack(packet)
        if previous is None:
            self.clock = QTime.currentTime().toString('HH:mm')
            self.timer.start(SAMPLE_MS)
        if previous is None or previous[0] != self.state[0] or (self.tab == Tab.MENU and self.state[0]):
            self._send(b'F')

    def _sample(self) -> None:
        if not self.state:
            return
        if self.state[1]:
            self.history.append(self.state[1])
        if self.tab == Tab.PERFORMANCE:
            self._send(b'F')

    def _labels(self) -> tuple[str, str]:
        enabled, fps = self.state or (0, 0)
        if self.tab == Tab.PERFORMANCE:
            latency = f'{SAMPLE_MS / fps:.1f} ms' if fps else '—'
            span = f'{min(self.history)} – {max(self.history)}' if self.history else '—'
            return f'FPS: {fps}   ·   {latency}', f'↺   Min / Max: {span}'
        if self.tab == Tab.AUDIO:
            value = f'{self.volume}%' if self.volume is not None else '—'
            mute = ('ON' if self.muted else 'OFF') if self.volume is not None else '—'
            return f'−    {_("Volume")}: {value}    +', f'Mute: {mute}'
        if self.tab == Tab.CONTROLLER:
            mode = 'ON' if self.owner.input_manager.emulation_triggered else 'OFF'
            return _('System Keyboard'), f'{_("Mouse Emulation")}: {mode}'
        return (f'FPS: {fps}' if enabled else 'FPS: —', _('Close'))

    def _render(self) -> QImage:
        theme = self.owner.theme
        image = QImage(*theme.vulkanPanelSize, QImage.Format.Format_RGBA8888)
        image.fill(QColor(theme.color_bg))
        painter = QPainter(image)
        try:
            # Flat colors let the layer batch equal-color spans in its existing render pass.
            font = QFont()
            font.setPixelSize(int(theme.font_size_normal.removesuffix('px')))
            font.setStyleStrategy(QFont.StyleStrategy.NoAntialias)
            painter.setFont(font)
            painter.setPen(QColor(theme.color_text))
            title = QRect(*theme.vulkanPanelTitle)
            center = Qt.AlignmentFlag.AlignCenter
            titles = (_('Menu'), _('Performance'), _('Audio'), _('Gamepad'))
            painter.drawText(title, center, titles[self.tab])
            painter.drawText(QRect(*theme.vulkanPanelClose), center, '×')
            for index, label in enumerate(('‹ LB', 'RB ›')):
                painter.drawText(QRect(*theme.vulkanPanelTabs[index]), center, label)
            for index, label in enumerate(self._labels()):
                rect = QRect(*theme.vulkanPanelRows[index])
                painter.fillRect(rect, QColor(theme.color_accent if index == self.selected else theme.color_surface))
                painter.setPen(QColor(theme.color_bg if index == self.selected else theme.color_text))
                painter.drawText(rect, center, painter.fontMetrics().elidedText(label, Qt.TextElideMode.ElideRight, rect.width()))
            font.setPixelSize(int(theme.font_size_value.removesuffix('px')))
            painter.setFont(font)
            painter.setPen(QColor(theme.color_text))
            self._draw_info(painter)
        finally:
            painter.end()
        return image

    def _draw_info(self, painter: QPainter) -> None:
        theme = self.owner.theme
        rect = QRect(*theme.vulkanPanelInfo)
        center = Qt.AlignmentFlag.AlignCenter
        text = f'PortProtonQt    ·    {QTime.currentTime().toString("HH:mm")}'
        if self.tab == Tab.CONTROLLER:
            pad = self.owner.input_manager.gamepad
            text = pad.name if pad else '—'
        elif self.tab == Tab.AUDIO:
            text = '← / →    ·    − / +' if self.volume is not None else 'wpctl: —'
        elif self.tab == Tab.PERFORMANCE:
            text = ''
            peak = max(self.history, default=1)
            step = rect.width() // HISTORY_SECONDS
            for index, fps in enumerate(reversed(self.history)):
                height = max(1, rect.height() * fps // peak)
                bar = QRect(rect.right() - (index + 1) * step, rect.bottom() - height,
                            step - theme.vulkanPanelBarGap, height)
                painter.fillRect(bar, QColor(theme.color_accent))
        painter.drawText(rect, center, painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, rect.width()))
        hints = f'{self.tab + 1}/{len(Tab)}    ·    PgUp / PgDn    ·    A / Enter    ·    B / Esc'
        painter.drawText(QRect(*theme.vulkanPanelHints), center, hints)

    def _send(self, action: bytes) -> None:
        if self.client is None:
            return
        try:
            if action != b'F':
                self.client.send(action)
                return
            image = self._render()
            fd = libc.memfd_create(b'portprotonqt-panel', MFD_CLOEXEC | MFD_ALLOW_SEALING)
            if fd < 0:
                error_number = ctypes.get_errno()
                raise OSError(error_number, os.strerror(error_number))
            try:
                os.ftruncate(fd, image.sizeInBytes())
                with mmap.mmap(fd, image.sizeInBytes()) as pixels:
                    pixels[:] = image.constBits()
                fcntl.fcntl(fd, F_ADD_SEALS, FRAME_SEALS)
                socket.send_fds(self.client, [action], [fd])
            finally:
                os.close(fd)
        except OSError as error:
            logger.warning('Cannot publish Vulkan panel: %s', error)
            self._disconnect()

    def _volume_step(self, increase: bool) -> None:
        step = f'{SYSTEM_VOLUME_STEP}%{"+" if increase else "-"}'
        self._audio_command(['set-volume', '-l', '1.0', DEFAULT_OUTPUT, step])

    def _audio_command(self, arguments: list[str]) -> None:
        if self.audio.state() != QProcess.ProcessState.NotRunning:
            return
        self.audio_timeout.start(AUDIO_TIMEOUT_MS)
        self.audio.start('wpctl', arguments)

    def _audio_error(self, error: QProcess.ProcessError) -> None:
        if self.tab != Tab.AUDIO:
            return
        logger.warning('Overlay audio: %s (%s)', self.audio.errorString(), error)
        self.volume = None
        self.audio_timeout.stop()
        self._send(b'F')

    def _audio_finished(self, code: int, status: QProcess.ExitStatus) -> None:
        self.audio_timeout.stop()
        output = bytes(self.audio.readAllStandardOutput().data())
        if self.tab != Tab.AUDIO or status == QProcess.ExitStatus.CrashExit:
            return
        if code:
            logger.warning('Overlay audio: wpctl exited with status %d', code)
            self.volume = None
        elif self.audio.arguments()[0] != 'get-volume':
            self._audio_command(['get-volume', DEFAULT_OUTPUT])
            return
        else:
            fields = output.split()
            try:
                self.volume = round(float(fields[1]) * 100) if len(fields) >= 2 else None
            except ValueError:
                self.volume = None
            self.muted = b'[MUTED]' in fields
        self._send(b'F')

    def _click(self, x: int, y: int) -> None:
        theme = self.owner.theme
        if not QRect(0, 0, *theme.vulkanPanelSize).contains(x, y) or QRect(*theme.vulkanPanelClose).contains(x, y):
            self._send(b'C')
            return
        for index, bounds in enumerate(theme.vulkanPanelTabs):
            if QRect(*bounds).contains(x, y):
                self._navigate(b'S' if index else b'P')
                return
        for index, bounds in enumerate(theme.vulkanPanelRows):
            rect = QRect(*bounds)
            if rect.contains(x, y):
                self.selected = index
                if self.tab == Tab.AUDIO and not index:
                    self._navigate(b'L' if x < rect.center().x() else b'R')
                else:
                    self._navigate(b'A')
                return

    def _navigate(self, action: bytes) -> None:
        if action in (b'P', b'S'):
            self.tab = Tab((self.tab + (1 if action == b'S' else -1)) % len(Tab))
            self.selected = 0
            if self.tab == Tab.AUDIO:
                self._audio_command(['get-volume', DEFAULT_OUTPUT])
        elif action in (b'L', b'R') and self.tab == Tab.AUDIO and not self.selected:
            self._volume_step(action == b'R')
        elif action != b'A':
            self.selected = 1 - self.selected
        elif self.tab == Tab.AUDIO:
            if self.selected:
                self._audio_command(['set-mute', DEFAULT_OUTPUT, 'toggle'])
            else:
                self._volume_step(True)
        elif self.tab == Tab.CONTROLLER:
            if self.selected:
                self.owner.input_manager.toggle_mouse_emulation()
            else:
                self._send(b'C')
                self.owner.system_keyboard.toggle()
                return
        elif self.tab == Tab.PERFORMANCE and self.selected:
            self.history.clear()
        else:
            self._send(b'C' if self.selected else b'T')
            return
        self._send(b'F')

    def move(self, direction: int, horizontal: int = 0) -> None:
        if direction and direction != self.direction:
            self._navigate(b'N')
        elif horizontal and horizontal != self.horizontal and self.tab == Tab.AUDIO:
            self._navigate(b'L' if horizontal < 0 else b'R')
        self.direction = direction
        self.horizontal = horizontal

    def button(self, code: int, start_held: bool) -> None:
        if code in BUTTONS['back'] or (start_held and code in BUTTONS['add_game']):
            self._send(b'C')
        elif code in BUTTONS['confirm']:
            self._navigate(b'A')
        elif code in BUTTONS['prev_tab']:
            self._navigate(b'P')
        elif code in BUTTONS['next_tab']:
            self._navigate(b'S')
