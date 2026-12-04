"""Main window configuration settings."""
from portprotonqt.config.base import BaseConfig, configparser
from portprotonqt.config.validators import validate_int
from portprotonqt.logger import get_logger

logger = get_logger(__name__)
QT_COORDINATE_MAX = (1 << 31) - 1


class MainWindowConfig(BaseConfig):
    """Main window configuration settings."""

    _section = "MainWindow"

    def get_geometry(self) -> tuple[int, int]:
        """Get window width and height."""
        cp = self._read_config()
        if cp is None or not cp.has_section(self._section):
            return (0, 0)
        width = cp.getint(self._section, "width", fallback=0)
        height = cp.getint(self._section, "height", fallback=0)
        return (width, height)

    def set_geometry(self, width: int, height: int):
        """Set window width and height."""
        validate_int(width, "width", min_val=0, max_val=7680)
        validate_int(height, "height", min_val=0, max_val=4320)

        cp = self._read_config() or configparser.ConfigParser()
        if self._section not in cp:
            cp[self._section] = {}
        cp[self._section]["width"] = str(width)
        cp[self._section]["height"] = str(height)
        self._save_config(cp)


class SystemKeyboardConfig(BaseConfig):
    """Saved system keyboard geometry in the shared application config."""

    _section = "SystemKeyboard"

    def get_geometry(self) -> tuple[int, int, int, int] | None:
        """Read the position relative to the screen and the size."""
        cp = self._read_config()
        if cp is None or not cp.has_section(self._section):
            return None
        try:
            x, y, width, height = (cp.getint(self._section, key, raw=True) for key in ('x', 'y', 'width', 'height'))
        except configparser.NoOptionError as error:
            logger.warning('Incomplete system keyboard geometry: %s', error)
        except ValueError as error:
            logger.warning('Invalid system keyboard geometry: %s', error)
        else:
            values = (x, y, width, height, x + width, y + height)
            if width > 0 and height > 0 and all(-QT_COORDINATE_MAX <= value <= QT_COORDINATE_MAX for value in values):
                return x, y, width, height
            logger.warning('Out-of-range system keyboard geometry')
        return None

    def set_geometry(self, geometry: tuple[int, int, int, int]) -> None:
        """Write position and size together without replacing other settings."""
        cp = self._read_config()
        if cp is None:
            raise OSError('Cannot read the shared configuration')
        if not cp.has_section(self._section):
            cp.add_section(self._section)
        for key, value in zip(('x', 'y', 'width', 'height'), geometry, strict=True):
            cp[self._section][key] = str(value)
        self._save_config(cp)
