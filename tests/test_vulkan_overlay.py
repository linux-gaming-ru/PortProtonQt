"""Opt-in Vulkan/X11 smoke test against the built overlay library."""
import os
import select
import shutil
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import orjson
import pytest
from PIL import Image, ImageGrab, features


CubeSession = tuple[dict[str, str], str, subprocess.Popen[bytes]]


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
    if not features.check_feature('xcb'):
        pytest.skip('Pillow requires XCB screen capture support')
    assert Path(library).is_file(), library
    template = Path('build-aux/portprotonqt_overlay.json.in').read_bytes()
    manifest = orjson.loads(template)
    manifest['layer']['library_path'] = str(Path(library).resolve())
    (tmp_path / 'overlay.json').write_bytes(orjson.dumps(manifest))
    base = {'PATH': os.defpath, 'HOME': str(tmp_path), 'XDG_RUNTIME_DIR': str(tmp_path)}
    with subprocess.Popen(
        ['Xvfb', '-displayfd', '1', '-screen', '0', '800x600x24', '-nolisten', 'tcp', '-noreset', '-extension', 'GLX'],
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


def _wait_for_pixel(env: dict[str, str], expected: object, equals: bool) -> Image.Image:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        image = ImageGrab.grab(xdisplay=env['DISPLAY'])
        if (image.getpixel((635, 3)) == expected) == equals:
            return image
        time.sleep(0.05)
    pytest.fail(f'Overlay did not reach requested visibility; pixel={image.getpixel((635, 3))}')


def test_vulkan_overlay_opens_clicks_and_releases_keyboard(overlay_cube: CubeSession) -> None:
    env, window, cube = overlay_cube
    subprocess.run(['xdotool', 'windowmove', window, '0', '0', 'windowfocus', '--sync', window],
                   env=env, check=True, timeout=3)
    time.sleep(0.3)
    before = ImageGrab.grab(xdisplay=env['DISPLAY'])
    subprocess.run(['xdotool', 'key', 'End'], env=env, check=True, timeout=3)
    opened = _wait_for_pixel(env, before.getpixel((635, 3)), False)
    background = opened.getpixel((635, 3))
    assert isinstance(background, tuple) and background[0] < background[2]
    subprocess.run(['xdotool', 'mousemove', '350', '65', 'click', '1'], env=env, check=True, timeout=3)
    deadline = time.monotonic() + 5
    region = (344, 61, 430, 75)
    while time.monotonic() < deadline:
        image = ImageGrab.grab(xdisplay=env['DISPLAY'])
        if image.crop(region).tobytes() != opened.crop(region).tobytes():
            break
        time.sleep(0.05)
    else:
        pytest.fail('Mouse click did not toggle the FPS row')
    subprocess.run(['xdotool', 'key', 'Escape'], env=env, check=True, timeout=3)
    _wait_for_pixel(env, background, False)
    assert cube.poll() is None
    subprocess.run(['xdotool', 'key', 'Escape'], env=env, check=True, timeout=3)
    assert cube.wait(timeout=3) == 0
