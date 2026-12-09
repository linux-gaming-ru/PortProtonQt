"""Render real MangoHud frames to stdout using a headless OpenGL surface."""

import os
import sys
import time
from ctypes import CDLL, POINTER, byref, c_float, c_int, c_ubyte, c_uint, c_void_p
from typing import Any, BinaryIO

from portprotonqt.logger import get_logger, setup_logger

logger = get_logger(__name__)

EGL_PLATFORM_SURFACELESS_MESA = 0x31DD
EGL_OPENGL_API = 0x30A2
EGL_SURFACE_TYPE = 0x3033
EGL_PBUFFER_BIT = 0x0001
EGL_RENDERABLE_TYPE = 0x3040
EGL_OPENGL_BIT = 0x0008
EGL_NONE = 0x3038
EGL_WIDTH = 0x3057
EGL_HEIGHT = 0x3056
GL_COLOR_BUFFER_BIT = 0x4000
GL_RGB = 0x1907
GL_UNSIGNED_BYTE = 0x1401
GL_PACK_ALIGNMENT = 0x0D05
PREVIEW_FPS = 12


def _function(library: CDLL, name: str, result: Any, *args: Any) -> Any:
    function = getattr(library, name)
    function.restype, function.argtypes = result, args
    return function


def _surface(egl: CDLL, width: int, height: int) -> tuple[int, int]:
    int_ptr = POINTER(c_int)
    display = _function(egl, 'eglGetPlatformDisplay', c_void_p, c_uint, c_void_p, int_ptr)(
        EGL_PLATFORM_SURFACELESS_MESA, None, None,
    )
    if not display or not _function(egl, 'eglInitialize', c_uint, c_void_p, int_ptr, int_ptr)(display, None, None):
        raise RuntimeError('Could not initialize surfaceless EGL')
    if not _function(egl, 'eglBindAPI', c_uint, c_uint)(EGL_OPENGL_API):
        raise RuntimeError('Could not bind the EGL OpenGL API')
    config, count = c_void_p(), c_int()
    attributes = (c_int * 5)(EGL_SURFACE_TYPE, EGL_PBUFFER_BIT, EGL_RENDERABLE_TYPE, EGL_OPENGL_BIT, EGL_NONE)
    choose = _function(egl, 'eglChooseConfig', c_uint, c_void_p, int_ptr, POINTER(c_void_p), c_int, int_ptr)
    if not choose(display, attributes, byref(config), 1, byref(count)) or not count.value:
        raise RuntimeError('No EGL pixel-buffer configuration found')
    dimensions = (c_int * 5)(EGL_WIDTH, width, EGL_HEIGHT, height, EGL_NONE)
    surface = _function(egl, 'eglCreatePbufferSurface', c_void_p, c_void_p, c_void_p, int_ptr)(
        display, config, dimensions,
    )
    context = _function(egl, 'eglCreateContext', c_void_p, c_void_p, c_void_p, c_void_p, int_ptr)(
        display, config, None, None,
    )
    make_current = _function(egl, 'eglMakeCurrent', c_uint, c_void_p, c_void_p, c_void_p, c_void_p)
    if not surface or not context or not make_current(display, surface, surface, context):
        raise RuntimeError('Could not create an EGL pixel buffer and OpenGL context')
    return display, surface


def _render(library: str, width: int, height: int, output: BinaryIO) -> None:
    egl, gl, hud = CDLL('libEGL.so.1'), CDLL('libGL.so.1'), CDLL(library)
    display, surface = _surface(egl, width, height)
    swap = _function(hud, 'eglSwapBuffers', c_uint, c_void_p, c_void_p)
    clear_color = _function(gl, 'glClearColor', None, c_float, c_float, c_float, c_float)
    clear = _function(gl, 'glClear', None, c_uint)
    read = _function(gl, 'glReadPixels', None, c_int, c_int, c_int, c_int, c_uint, c_uint, c_void_p)
    _function(gl, 'glViewport', None, c_int, c_int, c_int, c_int)(0, 0, width, height)
    _function(gl, 'glPixelStorei', None, c_uint, c_int)(GL_PACK_ALIGNMENT, 1)
    frame = (c_ubyte * (width * height * 3))()
    clear_color(0, 0, 0, 1)
    interval = 1 / PREVIEW_FPS
    while True:
        start = time.monotonic()
        clear(GL_COLOR_BUFFER_BIT)
        if not swap(display, surface):
            raise RuntimeError('MangoHud could not present the OpenGL frame')
        read(0, 0, width, height, GL_RGB, GL_UNSIGNED_BYTE, frame)
        output.write(frame)
        output.flush()
        time.sleep(max(0, interval - (time.monotonic() - start)))


def main() -> int:
    """Run the isolated frame renderer."""
    setup_logger('WARNING')
    try:
        with os.fdopen(os.dup(sys.stdout.fileno()), 'wb') as output:
            os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
            _render(sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), output)
    except BrokenPipeError:
        return 0
    except Exception:
        logger.exception('MangoHud OpenGL preview failed')
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
