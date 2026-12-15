"""SDL3 playback, image decoding and boot video with optional VA-API acceleration."""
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


@cache
def _image_library() -> ct.CDLL:
    lib = _library()
    handle = ct.c_void_p
    integers = ct.POINTER(ct.c_int)
    lib.media_rgb_bounds.argtypes = [ct.c_char_p, ct.c_int, ct.c_int, integers]
    lib.media_rgb_bounds.restype = ct.c_bool
    lib.media_webp_open.argtypes = [ct.c_char_p, ct.c_size_t, integers]
    lib.media_webp_open.restype = handle
    lib.media_jxl_open.argtypes = [ct.c_char_p, ct.c_size_t, integers]
    lib.media_jxl_open.restype = handle
    lib.media_animation_open.argtypes = [ct.c_char_p, ct.c_bool, integers]
    lib.media_animation_open.restype = handle
    lib.media_image_next.argtypes = [handle, integers]
    lib.media_image_next.restype = handle
    lib.media_image_close.argtypes = [handle]
    lib.media_image_close.restype = None
    return lib


def rgb_bounds(frame: bytes, width: int, height: int) -> tuple[int, int, int, int] | None:
    """Return the non-black rectangle of a packed RGB frame."""
    if width <= 0 or height <= 0 or len(frame) != width * height * 3:
        return None
    bounds = (ct.c_int * 4)()
    if not _image_library().media_rgb_bounds(frame, width, height, bounds):
        return None
    return bounds[0], bounds[1], bounds[2], bounds[3]


def image_format(header: bytes) -> str:
    """Recognize native image formats even in extensionless caches."""
    if header.startswith(b"RIFF") and header[8:12] == b"WEBP":
        return "webp"
    if header.startswith((b"\xff\x0a", b"\x00\x00\x00\x0cJXL \r\n\x87\n")):
        return "jxl"
    if header.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    return ""


class MediaImage:
    """Read one frame at a time and retain the input while the decoder uses it."""

    def __init__(self, source: str | bytes, kind: str) -> None:
        self._handle = None
        self._lib = _image_library()
        dimensions = (ct.c_int * 3)()
        if kind in ("webp", "jxl"):
            self._data = source if isinstance(source, bytes) else Path(source).read_bytes()
            decode = self._lib.media_webp_open if kind == "webp" else self._lib.media_jxl_open
            self._handle = decode(self._data, len(self._data), dimensions)
        elif isinstance(source, str) and kind in ("apng", "gif"):
            self._handle = self._lib.media_animation_open(os.fsencode(source), kind == "gif", dimensions)
        if not self._handle:
            raise OSError("Cannot decode media image")
        self.width, self.height, self.animated = dimensions

    def frame(self) -> tuple[QImage, int] | None:
        if not self._handle:
            return None
        delay = ct.c_int()
        pixels = self._lib.media_image_next(self._handle, ct.byref(delay))
        if not pixels:
            return None
        buffer = (ct.c_ubyte * (self.width * self.height * 4)).from_address(pixels)
        image = QImage(memoryview(buffer), self.width, self.height, QImage.Format.Format_RGBA8888)
        return image.copy(), delay.value

    def close(self) -> None:
        if self._handle:
            self._lib.media_image_close(self._handle)
            self._handle = None

    def __del__(self) -> None:
        self.close()


def load_image(source: str | bytes) -> QImage:
    """Decode native formats regardless of filename, leaving built-in formats to Qt."""
    try:
        if isinstance(source, bytes):
            kind = image_format(source)
            if kind not in ("webp", "jxl"):
                return QImage.fromData(source)
        else:
            with open(source, "rb") as stream:
                kind = image_format(stream.read(12))
            if not kind:
                return QImage(source)
        reader = MediaImage(source, kind)
        try:
            frame = reader.frame()
            return frame[0] if frame else QImage()
        finally:
            reader.close()
    except OSError:
        return QImage()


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
