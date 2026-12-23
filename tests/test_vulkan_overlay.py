"""Opt-in Vulkan/X11 smoke test against the built overlay library."""
import ctypes
import mmap
import os
import socket
import struct
import select
import shutil
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import orjson
import pytest
from PySide6.QtGui import QColor, QImage
from PySide6.QtCore import QObject
from PySide6.QtWidgets import QApplication, QWidget

from portprotonqt import vulkan_overlay
from portprotonqt.input_manager import InputManager
from portprotonqt.input_manager.constants import (
    SDL_GAMEPAD_BUTTON_DPAD_DOWN, SDL_GAMEPAD_BUTTON_EAST, SDL_GAMEPAD_BUTTON_SOUTH,
    SDL_GAMEPAD_BUTTON_START, SDL_GAMEPAD_BUTTON_WEST,
)
from portprotonqt.theme_manager import load_theme


CubeSession = tuple[dict[str, str], str, subprocess.Popen[bytes]]


@pytest.fixture
def panel_manager() -> Iterator[Any]:
    app = QApplication.instance() or QApplication([])
    owner: Any = QWidget()
    owner.theme = load_theme('standart')
    manager: Any = InputManager.__new__(InputManager)
    QObject.__init__(manager)
    manager._parent = owner
    owner.input_manager = manager
    owner.system_keyboard = MagicMock()
    manager.emulation_triggered = False
    manager._button_states = {}
    manager.running = manager._gamepad_polling_suspended = True
    manager.start_held = False
    manager.dead_zone = 4000
    manager.gamepad = MagicMock()
    manager.gamepad.update.return_value = False
    manager.gamepad.get_button.return_value = 0
    manager.gamepad.get_axis.return_value = 0
    yield manager
    owner.vulkan_overlay.shutdown()
    owner.close()
    app.processEvents()


def _frame(peer: socket.socket) -> bytes:
    data, fds, _, _address = socket.recv_fds(peer, 1, 1)
    assert data == b'F' and len(fds) == 1
    try:
        with mmap.mmap(fds[0], 0, access=mmap.ACCESS_READ) as image:
            assert len(image) == 320 * 200 * 4
            return image[:]
    finally:
        os.close(fds[0])


@pytest.mark.parametrize('close', [(SDL_GAMEPAD_BUTTON_EAST,), (SDL_GAMEPAD_BUTTON_START, SDL_GAMEPAD_BUTTON_WEST)])
def test_gamepad_panel_frames_and_release(panel_manager: Any, monkeypatch: pytest.MonkeyPatch,
                                          tmp_path: Path, close: tuple[int, ...]) -> None:
    monkeypatch.setattr(vulkan_overlay, 'ADDRESS', str(tmp_path / 'panel'))
    manager = panel_manager
    owner = manager._parent
    panel = owner.vulkan_overlay = vulkan_overlay.VulkanOverlay(owner)
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as peer:
        peer.settimeout(1)
        peer.connect(vulkan_overlay.ADDRESS)
        peer.send(struct.pack('=II', 0, 0))
        QApplication.processEvents()
        QApplication.processEvents()
        first = _frame(peer)
        manager.gamepad.get_button.side_effect = lambda index: int(index == SDL_GAMEPAD_BUTTON_DPAD_DOWN)
        manager._poll_gamepad()
        second = _frame(peer)
        assert first != second and panel.selected == 1
        manager._poll_gamepad()
        assert panel.selected == 1
        manager.gamepad.get_button.side_effect = None
        manager.gamepad.get_axis.return_value = -manager.dead_zone - 1
        manager._poll_gamepad()
        assert _frame(peer) == first
        manager.gamepad.get_button.side_effect = lambda index: int(index == SDL_GAMEPAD_BUTTON_SOUTH)
        manager._poll_gamepad()
        assert peer.recv(1) == b'T'
        peer.send(struct.pack('=II', 1, 60))
        QApplication.processEvents()
        assert _frame(peer) != first
        manager.gamepad.get_button.side_effect = lambda index: int(index in close)
        manager._poll_gamepad()
        assert peer.recv(1) == b'C'
    QApplication.processEvents()
    assert panel.state is None and panel.reader is None


def _cube_window(env: dict[str, str], cube: subprocess.Popen[bytes]) -> str:
    deadline = time.monotonic() + 10
    while cube.poll() is None and time.monotonic() < deadline:
        tree = subprocess.check_output(['xwininfo', '-root', '-tree'], env=env, timeout=3, text=True)
        for line in tree.splitlines():
            if ' 640x480+' in line:
                return line.split()[0]
        time.sleep(0.05)
    pytest.fail(f'vkcube did not create a window, returncode={cube.poll()}')


@pytest.fixture(params=['xcb', 'xlib'])
def overlay_cube(tmp_path: Path, request: pytest.FixtureRequest) -> Iterator[CubeSession]:
    library = os.environ.get('PORTPROTONQT_TEST_OVERLAY_LIBRARY')
    if not library or not all(shutil.which(tool) for tool in ('Xvfb', 'vkcube', 'xdotool', 'xwininfo')):
        pytest.skip('Needs a built overlay library, Xvfb, vkcube, xdotool and xwininfo')
    assert Path(library).is_file(), library
    template = Path('build-aux/portprotonqt_overlay.json.in').read_bytes()
    manifest = orjson.loads(template)
    manifest['layer']['library_path'] = str(Path(library).resolve())
    (tmp_path / 'overlay.json').write_bytes(orjson.dumps(manifest))
    base = {'PATH': os.defpath, 'HOME': str(tmp_path), 'XDG_RUNTIME_DIR': str(tmp_path)}
    with subprocess.Popen(
        ['Xvfb', '-displayfd', '1', '-screen', '0', '800x600x24', '-nolisten', 'tcp', '-noreset',
         '-extension', 'GLX', '-fbdir', str(tmp_path)],
        stdout=subprocess.PIPE, env=base,
    ) as server:
        try:
            assert server.stdout is not None
            assert select.select([server.stdout], [], [], 5)[0], 'Xvfb startup timed out'
            display = server.stdout.readline().decode().strip()
            assert display, server.poll()
            env = dict(base, DISPLAY=f':{display}')
            cube_env = dict(env, VK_IMPLICIT_LAYER_PATH=str(tmp_path), PORTPROTONQT_INGAME_OVERLAY='1')
            with subprocess.Popen(
                ['vkcube', '--wsi', request.param, '--width', '640', '--height', '480'], env=cube_env,
            ) as cube:
                try:
                    yield env, _cube_window(env, cube), cube
                finally:
                    cube.terminate()
        finally:
            server.terminate()


def _screen(env: dict[str, str]) -> QImage:
    # Xvfb -fbdir writes XWD: big-endian header and color table, then native pixels.
    data = (Path(env['XDG_RUNTIME_DIR']) / 'Xvfb_screen0').read_bytes()
    header = struct.unpack_from('>25I', data)
    size, version, _, depth, width, height = header[:6]
    bits, stride, colors = header[11], header[12], header[19]
    assert (version, depth, bits) == (7, 24, 32)
    offset = size + colors * struct.calcsize('>IHHHBB')
    assert len(data) >= offset + stride * height
    return QImage(memoryview(data)[offset:], width, height, stride, QImage.Format.Format_RGB32).copy()


def _wait_for_pixel(env: dict[str, str], expected: QColor, equals: bool) -> QImage:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        image = _screen(env)
        if (image.pixelColor(635, 3) == expected) == equals:
            return image
        time.sleep(0.05)
    pytest.fail(f'Overlay did not reach requested visibility; pixel={image.pixelColor(635, 3)}')


def test_vulkan_waits_for_first_qt_frame(overlay_cube: CubeSession, panel_manager: Any) -> None:
    env, window, _cube = overlay_cube
    owner = panel_manager._parent
    panel = owner.vulkan_overlay = vulkan_overlay.VulkanOverlay(owner)
    assert panel.listener is not None
    subprocess.run(['xdotool', 'windowmove', window, '0', '0', 'windowfocus', '--sync', window],
                   env=env, check=True, timeout=3)
    time.sleep(0.3)
    before = _screen(env).pixelColor(635, 3)
    subprocess.run(['xdotool', 'key', 'End'], env=env, check=True, timeout=3)
    assert select.select([panel.server], [], [], 1)[0]
    # Delay Qt delivery for several frames: the legacy panel must not flash.
    time.sleep(0.12)
    assert _screen(env).pixelColor(635, 3) == before
    QApplication.processEvents()
    QApplication.processEvents()
    assert panel.state is not None
    opened = _wait_for_pixel(env, before, False)
    assert opened.pixelColor(340, 65) != opened.pixelColor(340, 104)
    panel_manager.gamepad.get_button.side_effect = lambda index: int(index == SDL_GAMEPAD_BUTTON_DPAD_DOWN)
    panel_manager._poll_gamepad()
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        if _screen(env).pixelColor(340, 104) == opened.pixelColor(340, 65):
            break
        time.sleep(0.02)
    else:
        pytest.fail('Vulkan did not show the selected Close row')
    panel_manager.gamepad.get_button.side_effect = lambda index: int(index == SDL_GAMEPAD_BUTTON_SOUTH)
    panel_manager._poll_gamepad()
    _wait_for_pixel(env, before, True)


def test_qt_overlay_keyboard_navigation(overlay_cube: CubeSession, panel_manager: Any) -> None:
    env, window, _cube = overlay_cube
    owner = panel_manager._parent
    panel = owner.vulkan_overlay = vulkan_overlay.VulkanOverlay(owner)
    subprocess.run(['xdotool', 'windowfocus', '--sync', window], env=env, check=True, timeout=3)
    time.sleep(0.3)
    for key, selected, enabled in [('End', 0, 0), ('Down', 1, 0), ('Up', 0, 0), ('Return', 0, 1),
                                   ('Left', 1, 1), ('Right', 0, 1), ('Down', 1, 1), ('Return', 0, None)]:
        subprocess.run(['xdotool', 'key', key], env=env, check=True, timeout=3)
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            QApplication.processEvents()
            current = panel.state[0] if panel.state is not None else None
            if current == enabled and panel.selected == selected:
                break
            time.sleep(0.01)
        else:
            pytest.fail(f'{key}: state={panel.state}, selected={panel.selected}')
        if key == 'Up':
            _check_screenshot_grabs(env)


def _check_screenshot_grabs(env: dict[str, str]) -> None:
    # A screenshot tool must be able to grab both devices for region selection.
    x11 = ctypes.CDLL('libX11.so.6')
    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XDefaultRootWindow.restype = ctypes.c_ulong
    display = ctypes.c_void_p(x11.XOpenDisplay(env['DISPLAY'].encode()))
    assert display.value
    try:
        root = ctypes.c_ulong(x11.XDefaultRootWindow(display))
        async_mode, current_time, grab_success = 1, 0, 0
        assert x11.XGrabKeyboard(display, root, False, async_mode, async_mode, current_time) == grab_success
        assert x11.XGrabPointer(display, root, False, 0, async_mode, async_mode, 0, 0, current_time) == grab_success
    finally:
        x11.XCloseDisplay(display)


def test_vulkan_overlay_opens_clicks_and_releases_keyboard(overlay_cube: CubeSession) -> None:
    env, window, cube = overlay_cube
    subprocess.run(['xdotool', 'windowmove', window, '0', '0', 'windowfocus', '--sync', window],
                   env=env, check=True, timeout=3)
    time.sleep(0.3)
    before = _screen(env)
    subprocess.run(['xdotool', 'key', 'End'], env=env, check=True, timeout=3)
    opened = _wait_for_pixel(env, before.pixelColor(635, 3), False)
    background = opened.pixelColor(635, 3)
    assert background.isValid() and background.red() < background.blue()
    _check_screenshot_grabs(env)
    subprocess.run(['xdotool', 'mousemove', '350', '65', 'click', '1'], env=env, check=True, timeout=3)
    deadline = time.monotonic() + 5
    region = (344, 61, 86, 14)
    while time.monotonic() < deadline:
        image = _screen(env)
        if image.copy(*region) != opened.copy(*region):
            break
        time.sleep(0.05)
    else:
        pytest.fail('Mouse click did not toggle the FPS row')
    subprocess.run(['xdotool', 'key', 'Escape'], env=env, check=True, timeout=3)
    _wait_for_pixel(env, background, False)
    assert cube.poll() is None
    subprocess.run(['xdotool', 'key', 'Escape'], env=env, check=True, timeout=3)
    assert cube.wait(timeout=3) == 0
