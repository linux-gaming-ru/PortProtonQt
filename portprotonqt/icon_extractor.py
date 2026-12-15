"""Unified icon extractor for NE, PE and type-2 AppImages."""

import os
import hashlib
import re
import shlex
import struct
import io
import subprocess
import tarfile
import posixpath
import glob
import pefile
from PySide6.QtCore import QByteArray, QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage, QImageWriter, qRgba
from portprotonqt.native_media import load_image
from portprotonqt.config.base import CACHE_DIR
from portprotonqt.config.portproton import get_custom_icon_path
from portprotonqt.logger import get_logger

logger = get_logger(__name__)

RT_ICON = 3
RT_GROUP_ICON = 14
THUMBNAIL_SIZE = 128
APPIMAGE_EXTRACT_TIMEOUT = 10
ELF_SECTION_LAYOUTS = {1: (32, "I", 46), 2: (40, "Q", 58)}


def _read_dwarfs_icon(path: str, offset: int) -> bytes:
    """Read an icon and resolve archive-local links without extracting to disk."""
    filename = ".DirIcon"
    seen: set[str] = set()
    while filename not in seen:
        seen.add(filename)
        result = subprocess.run(
            ["dwarfsextract", "-i", os.path.abspath(path), "-O", str(offset),
             "-f", "pax", "-o", "-", "--pattern", ":" + glob.escape(filename),
             "--skip-devices", "--skip-specials", "--log-level", "error"],
            capture_output=True, check=True, timeout=APPIMAGE_EXTRACT_TIMEOUT,
        )
        with tarfile.open(fileobj=io.BytesIO(result.stdout)) as archive:
            member = next((item for item in archive if item.name.removeprefix("./") == filename), None)
            if member is None:
                return b""
            if member.issym() or member.islnk():
                target = member.linkname
                base = posixpath.dirname(filename) if member.issym() else ""
                filename = posixpath.normpath(target.lstrip("/") if target.startswith("/")
                                             else posixpath.join(base, target))
                if filename == ".." or filename.startswith("../"):
                    return b""
                continue
            if not member.isfile():
                return b""
            stream = archive.extractfile(member)
            return stream.read() if stream is not None else b""
    return b""


def _get_appimage_icon(path: str) -> io.BytesIO | None:
    """Read .DirIcon from a type-2 AppImage without executing its runtime."""
    with open(path, "rb") as source:
        header = source.read(64)
        if len(header) < 64 or header[:4] != b"\x7fELF" or header[8:11] != b"AI\x02":
            return None
        layout = ELF_SECTION_LAYOUTS.get(header[4])
        if layout is None or header[5] not in (1, 2):
            return None
        endian = "<" if header[5] == 1 else ">"
        section_offset, offset_format, size_offset = layout
        offset = struct.unpack_from(endian + offset_format, header, section_offset)[0]
        entry_size, entry_count = struct.unpack_from(endian + "HH", header, size_offset)
        offset += entry_size * entry_count
        source.seek(offset)
        magic = source.read(6)
        if not magic.startswith(b"hsqs") and magic != b"DWARFS":
            return None
    try:
        if magic == b"DWARFS":
            data = _read_dwarfs_icon(path, offset)
        else:
            result = subprocess.run(
                ["unsquashfs", "-cat", "-o", str(offset), os.path.abspath(path), ".DirIcon"],
                capture_output=True, check=True, timeout=APPIMAGE_EXTRACT_TIMEOUT,
            )
            data = result.stdout
    except OSError as error:
        logger.warning("Cannot read AppImage icon from %s: %s", path, error)
        return None
    except subprocess.SubprocessError as error:
        logger.warning("Cannot extract AppImage icon from %s: %s", path, error)
        return None
    return _png_stream(load_image(data))


def _png_stream(image: QImage) -> io.BytesIO | None:
    if image.isNull():
        return None
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not QImageWriter(buffer, QByteArray(b"PNG")).write(image):
        return None
    return io.BytesIO(buffer.data().data())


def _resolve_batch_icon_target(inputfile: str) -> str | None:
    """Return an executable launched by a neighboring command file."""
    input_dir = os.path.dirname(inputfile)
    try:
        command_files = sorted(
            filename for filename in os.listdir(input_dir)
            if filename.lower().endswith((".bat", ".cmd"))
        )
    except (OSError, ValueError) as error:
        logger.warning("Failed to inspect command files in %s: %s", input_dir, error)
        return None

    for filename in command_files:
        batch_path = os.path.join(input_dir, filename)
        try:
            with open(batch_path, encoding="utf-8") as batch_file:
                for line in batch_file:
                    for token in shlex.split(line, posix=False):
                        exe_name = token.strip('"')
                        exe_path = os.path.join(input_dir, exe_name)
                        if (
                            exe_name.lower().endswith(".exe")
                            and os.path.isfile(exe_path)
                        ):
                            return exe_path
        except (OSError, UnicodeError, ValueError) as error:
            logger.warning("Failed to process command file %s: %s", batch_path, error)
    return None


def get_exe_icon_cache_path(exe_path: str) -> str:
    """Return the shared cache path for an executable icon."""
    custom_icon = get_custom_icon_path(exe_path)
    if custom_icon:
        return custom_icon
    icon_name = re.sub(r"[^A-Za-z0-9._-]", "_", os.path.basename(exe_path))
    if exe_path.lower().endswith(".appimage"):
        icon_name += "-" + hashlib.sha256(os.fsencode(os.path.abspath(exe_path))).hexdigest()
    return os.path.join(
        CACHE_DIR,
        "images",
        "exe_icons",
        f"{icon_name}.png",
    )


def generate_thumbnail(inputfile: str, outfile: str, size: int = 128, force_resize: bool = True) -> bool:
    """
    Generates a thumbnail for a Windows executable or type-2 AppImage.

    inputfile: the input file path
    outfile: output filename
    size: determines the thumbnail output size
    """
    logger.debug("Starting thumbnail generation: %s → %s, size=%s, force=%s", inputfile, outfile, size, force_resize)

    try:
        extractor = IconExtractor(inputfile)
        data = extractor.get_icon()
        if data is None:
            target_path = _resolve_batch_icon_target(inputfile)
            if target_path:
                data = IconExtractor(target_path).get_icon()
        if data is None:
            return False

        im = load_image(data.getvalue())
        if im.isNull():
            return False
        if force_resize or im.width() != size or im.height() != size:
            logger.debug("Resizing icon to %sx%s", size, size)
            im = im.scaled(size, size, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)

        if not QImageWriter(outfile, QByteArray(b"PNG")).write(im):
            raise OSError(f"Cannot save thumbnail to {outfile}")
        logger.info("Thumbnail successfully saved to %s", outfile)
        return True
    except IconExtractorError as error:
        logger.warning("Icon extraction failed: %s", error)
        return False
    except Exception as error:
        logger.error("Error generating thumbnail: %s", error)
        return False


class IconExtractorError(Exception):
    """Base exception for icon extraction errors."""


class IconExtractor:
    """Extracts icons from NE and PE files."""

    def __init__(self, file_path: str):
        self.file_path = file_path
        self._icons = {}  # ID -> bytes
        self._groups = [] # List of group icon data

    def get_icon(self) -> io.BytesIO | None:
        """Extract the best quality icon and return it as image data.

        Raises IconExtractorError when the source cannot be read or parsed.
        """
        try:
            with open(self.file_path, "rb") as f:
                if f.read(4) == b"\x7fELF":
                    return _get_appimage_icon(self.file_path)
                if not self._parse_file(f):
                    return None

            if not self._groups or not self._icons:
                return None

            best_group = self._groups[0]
            data = self._select_best_icon_data(best_group)
            if data is None:
                return None
            return self._icon_data_to_image(data)
        except Exception as error:
            raise IconExtractorError(
                f"Failed to extract icon from {self.file_path}: {error}"
            ) from error

    def _parse_file(self, f) -> bool:
        """Identify file type and call appropriate parser."""
        f.seek(0)
        if f.read(2) != b"MZ":
            return False
        f.seek(0x3C)
        e_lfanew = struct.unpack("<I", f.read(4))[0]
        f.seek(e_lfanew)
        sig = f.read(2)
        if sig == b"NE":
            logger.debug("Detected NE file")
            return self._parse_ne(f, e_lfanew)
        if sig == b"PE":
            logger.debug("Detected PE file")
            return self._parse_pe()
        return False

    def _parse_ne(self, f, e_lfanew: int) -> bool:
        """Parse NE resource table."""
        f.seek(e_lfanew + 0x24)
        rt_offset = struct.unpack("<H", f.read(2))[0]
        if rt_offset == 0:
            logger.debug("No resource table in NE")
            return False

        f.seek(e_lfanew + rt_offset)
        shift = struct.unpack("<H", f.read(2))[0]
        while True:
            type_id = struct.unpack("<H", f.read(2))[0]
            if type_id == 0:
                break
            count = struct.unpack("<H", f.read(2))[0]
            f.seek(4, 1)
            for _ in range(count):
                off = struct.unpack("<H", f.read(2))[0] << shift
                size = struct.unpack("<H", f.read(2))[0] << shift
                f.seek(2, 1)
                res_id = struct.unpack("<H", f.read(2))[0] & 0x7FFF
                f.seek(4, 1)

                curr = f.tell()
                f.seek(off)
                data = f.read(size)
                t_id = type_id & 0x7FFF
                if t_id == RT_ICON:
                    self._icons[res_id] = data
                elif t_id == RT_GROUP_ICON:
                    self._groups.append(data)
                f.seek(curr)
        return True

    def _parse_pe(self) -> bool:
        """Parse PE resources with pefile."""
        try:
            pe = pefile.PE(name=self.file_path, fast_load=True)
            pe.parse_data_directories(pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_RESOURCE"])
        except pefile.PEFormatError as e:
            logger.debug("PE parse failed: %s", e)
            return False

        resource_directory = getattr(pe, "DIRECTORY_ENTRY_RESOURCE", None)
        if resource_directory is None:
            logger.debug("No resource directory in PE")
            return False

        resources = {}
        for resource_entry in reversed(resource_directory.entries):
            resource_key = resource_entry.id if resource_entry.id is not None else resource_entry.struct.Name
            resources[resource_key] = resource_entry

        group_res = resources.get(pefile.RESOURCE_TYPE["RT_GROUP_ICON"])
        icon_res = resources.get(pefile.RESOURCE_TYPE["RT_ICON"])
        if not group_res or not icon_res:
            return False

        self._groups = self._read_group_resources(pe, group_res)
        self._icons = self._read_icon_resources(pe, icon_res)
        return bool(self._groups and self._icons)

    def _read_group_resources(self, pe, group_res) -> list[bytes]:
        """Read RT_GROUP_ICON blobs."""
        groups = []
        for group_entry in group_res.directory.entries:
            data_entry = group_entry.directory.entries[0] if group_entry.struct.DataIsDirectory else group_entry
            rva = data_entry.data.struct.OffsetToData
            data = pe.get_data(rva, data_entry.data.struct.Size)
            if data is not None:
                groups.append(data)
        return groups

    def _read_icon_resources(self, pe, icon_res) -> dict[int, bytes]:
        """Read RT_ICON blobs keyed by resource ID."""
        icons: dict[int, bytes] = {}
        for icon_entry in icon_res.directory.entries:
            data_entry = icon_entry.directory.entries[0] if icon_entry.struct.DataIsDirectory else icon_entry
            rva = data_entry.data.struct.OffsetToData
            resource_id = int(icon_entry.id if icon_entry.id is not None else icon_entry.struct.Name)
            data = pe.get_data(rva, data_entry.data.struct.Size)
            if data is not None:
                icons[resource_id] = data
        return icons

    def _select_best_icon_data(self, group_data: bytes) -> bytes | None:
        """Return raw icon bytes for the best entry."""
        if len(group_data) < 6:
            return None

        count = struct.unpack("<H", group_data[4:6])[0]
        best: tuple[int, int, int, int, bytes] | None = None
        for i in range(count):
            ge = group_data[6 + i * 14 : 20 + i * 14]
            if len(ge) != 14:
                continue

            width = ge[0] or 256
            height = ge[1] or 256
            bitcount = struct.unpack("<H", ge[6:8])[0]
            bytes_in_res = struct.unpack("<I", ge[8:12])[0]
            res_id = struct.unpack("<H", ge[12:14])[0]

            data = self._icons.get(res_id)
            if data is None:
                continue

            candidate = (width, height, bitcount, bytes_in_res, data)
            if best is None or candidate[:4] > best[:4]:
                best = candidate

        if best is None:
            return None
        return best[4]

    def _icon_data_to_image(self, data: bytes) -> io.BytesIO | None:
        """Convert raw icon data to a 128x128 PNG stream."""
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            image = load_image(data)
        else:
            image = self._decode_dib_icon(data)
        if image is None or image.isNull():
            return None
        image = image.convertToFormat(QImage.Format.Format_RGBA8888)
        return _png_stream(image.scaled(
            THUMBNAIL_SIZE, THUMBNAIL_SIZE, Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        ))

    def _decode_dib_icon(self, data: bytes) -> QImage | None:
        """Decode a DIB icon image and apply its transparency mask."""
        if len(data) < 40:
            return None

        header = struct.unpack("<IIIHHIIIIII", data[:40])
        _, width, height, _, bitcount, compression, _, _, _, colors_used, _ = header
        if compression != 0 or width == 0 or height == 0:
            return None

        image_height = height // 2
        palette_size = colors_used or (1 << bitcount if bitcount <= 8 else 0)
        palette_offset = 40
        palette_bytes = palette_size * 4
        pixel_offset = palette_offset + palette_bytes
        row_bits = width * bitcount
        xor_stride = ((row_bits + 31) // 32) * 4
        and_stride = ((width + 31) // 32) * 4
        xor_size = xor_stride * image_height
        and_offset = pixel_offset + xor_size
        if len(data) < and_offset:
            return None

        palette = []
        for index in range(palette_size):
            entry = data[palette_offset + index * 4 : palette_offset + (index + 1) * 4]
            if len(entry) != 4:
                return None
            blue, green, red, _ = entry
            palette.append((red, green, blue))

        image = QImage(width, image_height, QImage.Format.Format_ARGB32)
        if image.isNull():
            return None
        for y in range(image_height):
            src_row = image_height - 1 - y
            xor_row = data[pixel_offset + src_row * xor_stride : pixel_offset + (src_row + 1) * xor_stride]
            mask_row = data[and_offset + src_row * and_stride : and_offset + (src_row + 1) * and_stride]
            for x in range(width):
                pixel = self._read_pixel(xor_row, mask_row, x, bitcount, palette)
                if pixel is None:
                    return None
                image.setPixel(x, y, qRgba(*pixel))

        return image

    def _read_pixel(
        self, row: bytes, mask_row: bytes, x: int, bitcount: int, palette: list[tuple[int, int, int]]
    ) -> tuple[int, int, int, int] | None:
        """Read one icon pixel in RGBA."""
        transparent = bool(mask_row[x // 8] & (0x80 >> (x % 8)))
        if bitcount in (1, 2, 4, 8):
            pixels_per_byte = 8 // bitcount
            byte = row[x // pixels_per_byte]
            shift = (pixels_per_byte - 1 - (x % pixels_per_byte)) * bitcount
            index = (byte >> shift) & ((1 << bitcount) - 1)
            if index >= len(palette):
                return None
            red, green, blue = palette[index]
            return red, green, blue, 0 if transparent else 255

        base = x * (bitcount // 8)
        if bitcount == 16:
            value = struct.unpack_from("<H", row, base)[0]
            red = ((value >> 10) & 0x1F) * 255 // 31
            green = ((value >> 5) & 0x1F) * 255 // 31
            blue = (value & 0x1F) * 255 // 31
            return red, green, blue, 0 if transparent else 255
        if bitcount == 24:
            return row[base + 2], row[base + 1], row[base], 0 if transparent else 255
        if bitcount == 32:
            alpha = row[base + 3]
            return row[base + 2], row[base + 1], row[base], 0 if transparent else alpha
        return None
