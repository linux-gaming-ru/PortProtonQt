"""Probe the system GStreamer registry before Wine changes the library path."""

import ctypes
import os
import sys
from ctypes import c_char_p, c_int, c_void_p

from portprotonqt.logger import get_logger

logger = get_logger(__name__)


class _GList(ctypes.Structure):
    _fields_ = [('data', c_void_p), ('next', c_void_p), ('prev', c_void_p)]


def _va_decoder_ranks(gst: ctypes.CDLL, registry: int) -> str:
    gst.gst_registry_get_feature_list_by_plugin.argtypes = [c_void_p, c_char_p]
    gst.gst_registry_get_feature_list_by_plugin.restype = c_void_p
    gst.gst_plugin_feature_list_free.argtypes = [c_void_p]
    gst.gst_plugin_feature_list_free.restype = None
    gst.gst_object_get_name.argtypes = [c_void_p]
    gst.gst_object_get_name.restype = c_void_p
    gst.g_free.argtypes = [c_void_p]
    gst.g_free.restype = None

    features = gst.gst_registry_get_feature_list_by_plugin(registry, b'va')
    ranks = []
    node = features
    while node:
        item = _GList.from_address(node)
        name = gst.gst_object_get_name(item.data)
        if name:
            factory = ctypes.string_at(name)
            gst.g_free(name)
            if factory.endswith(b'dec'):
                ranks.append(f'{os.fsdecode(factory)}:NONE')
        node = item.next
    gst.gst_plugin_feature_list_free(features)
    return ','.join(ranks)


def probe_gstreamer() -> tuple[str, bool, str] | None:
    """Return the core plugin, capssetter availability and VA decoder overrides."""
    try:
        gst = ctypes.CDLL('libgstreamer-1.0.so.0')
    except OSError as exc:
        logger.debug('System GStreamer unavailable: %s', exc)
        return None

    gst.gst_init_check.argtypes = [c_void_p, c_void_p, c_void_p]
    gst.gst_init_check.restype = c_int
    gst.gst_registry_get.argtypes = []
    gst.gst_registry_get.restype = c_void_p
    gst.gst_registry_find_plugin.argtypes = [c_void_p, c_char_p]
    gst.gst_registry_find_plugin.restype = c_void_p
    gst.gst_plugin_get_filename.argtypes = [c_void_p]
    gst.gst_plugin_get_filename.restype = c_char_p
    gst.gst_element_factory_find.argtypes = [c_char_p]
    gst.gst_element_factory_find.restype = c_void_p
    gst.gst_object_unref.argtypes = [c_void_p]
    gst.gst_object_unref.restype = None

    if not gst.gst_init_check(None, None, None):
        return None
    registry = gst.gst_registry_get()
    core = gst.gst_registry_find_plugin(registry, b'coreelements')
    if not core:
        return None
    filename = gst.gst_plugin_get_filename(core)
    gst.gst_object_unref(core)
    if not filename:
        return None
    factory = gst.gst_element_factory_find(b'capssetter')
    if factory:
        gst.gst_object_unref(factory)
    return os.fsdecode(filename), bool(factory), _va_decoder_ranks(gst, registry)


if __name__ == '__main__':
    result = probe_gstreamer()
    if result is None:
        sys.exit(1)
    core, available, ranks = result
    sys.stdout.write(f'{int(available)}\t{core}\t{ranks}\n')
