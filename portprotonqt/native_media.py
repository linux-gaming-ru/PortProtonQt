"""SDL3 playback and software-decoded boot frames."""
import ctypes as ct
import os
from functools import cache
from pathlib import Path

from PySide6.QtGui import QImage


@cache
def _library() -> ct.CDLL:
    path = Path(__file__).with_name("libportprotonqt_media.so")
    if not path.is_file():
        path = path.parent.parent / "build-aux" / "lib" / path.name
    lib = ct.CDLL(str(path))
    handle = ct.c_void_p
    lib.media_open.argtypes = [ct.c_char_p, ct.c_bool]
    lib.media_open.restype = handle
    lib.media_close.argtypes = [handle]
    lib.media_close.restype = None
    lib.media_play.argtypes = [handle]
    lib.media_play.restype = ct.c_bool
    lib.media_status.argtypes = [handle]
    lib.media_status.restype = ct.c_int
    lib.media_set_size.argtypes = [handle, ct.c_int, ct.c_int]
    lib.media_set_size.restype = None
    lib.media_frame.argtypes = [handle, ct.POINTER(ct.c_int), ct.POINTER(ct.c_int)]
    lib.media_frame.restype = handle
    lib.media_free_frame.argtypes = [handle]
    lib.media_free_frame.restype = None
    return lib


class MediaPlayer:
    """Own one native playback thread and its decoded data."""

    def __init__(self, video: bool = False) -> None:
        self._lib = _library()
        self._video = video
        self._handle: int | None = None

    def play(self, path: str, width: int = 0, height: int = 0) -> None:
        if not self._handle:
            self._handle = self._lib.media_open(os.fsencode(path), self._video)
        if self._handle and self._video:
            self.set_size(width, height)
        if not self._handle or not self._lib.media_play(self._handle):
            self.stop()
            raise RuntimeError(f"Cannot start playback: {path}")

    def set_size(self, width: int, height: int) -> None:
        if self._handle and self._video:
            self._lib.media_set_size(self._handle, width, height)

    def is_playing(self) -> bool:
        if not self._handle:
            return False
        status = self._lib.media_status(self._handle)
        if status < 0:
            self.stop()
            raise RuntimeError("Media decoding or audio output failed")
        return status == 0

    def frame(self) -> QImage | None:
        if not self._handle or not self._video:
            return None
        width, height = ct.c_int(), ct.c_int()
        data = self._lib.media_frame(self._handle, ct.byref(width), ct.byref(height))
        if not data:
            return None
        try:
            buffer = (ct.c_ubyte * (width.value * height.value * 4)).from_address(data)
            image = QImage(memoryview(buffer), width.value, height.value, QImage.Format.Format_RGB32)
            # Qt can retain the pixels in a pixmap after this call returns.
            return image.copy()
        finally:
            self._lib.media_free_frame(data)

    def stop(self) -> None:
        if self._handle:
            self._lib.media_close(self._handle)
            self._handle = None
