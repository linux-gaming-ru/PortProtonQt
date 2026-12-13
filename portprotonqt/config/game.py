"""Game-related configuration settings."""
from portprotonqt.config.base import BaseConfig, configparser
from portprotonqt.config.validators import validate_bool, validate_string


class GameConfig(BaseConfig):
    """Game-related configuration settings."""

    _section = "Games"

    def get_sort_method(self) -> str:
        """Get game sort method."""
        return self._get_str("sort_method", "last_launch")

    def set_sort_method(self, method: str):
        """Set game sort method."""
        validate_string(method, "sort_method", min_len=1, max_len=50)
        self._save_value("sort_method", method, "str")

    def get_display_filter(self) -> str:
        """Get game display filter."""
        return self._get_str("display_filter", "all")

    def set_display_filter(self, filter_value: str):
        """Set game display filter."""
        validate_string(filter_value, "display_filter", min_len=1, max_len=50)
        self._save_value("display_filter", filter_value, "str")

    def get_library_filters(self, show_hidden: bool) -> tuple[str, bool]:
        """Return the source and installation filters for the current library view."""
        return ("all", False) if show_hidden else (self.get_display_filter(), self.get_only_installed())

    def get_hidden_cards(self) -> set[str]:
        """Return the persistent identifiers of hidden library cards."""
        cp = self._read_config()
        if cp is None:
            return set()
        return set(cp.get(self._section, "hidden_cards", fallback="", raw=True).split())

    def set_hidden_cards(self, cards: set[str]) -> None:
        """Save the persistent identifiers of hidden library cards."""
        cp = self._read_config() or configparser.ConfigParser()
        if not cp.has_section(self._section):
            cp.add_section(self._section)
        cp.set(self._section, "hidden_cards", " ".join(sorted(cards)))
        self._save_config(cp)

    def get_only_installed(self) -> bool:
        """Get whether only installed games are displayed."""
        return self._get_bool("only_installed", False)

    def set_only_installed(self, enabled: bool) -> None:
        """Set whether only installed games are displayed."""
        validate_bool(enabled, "only_installed")
        self._save_value("only_installed", enabled, "bool")

    def get_steam_account_id(self) -> str:
        """Get selected Steam account ID or automatic selection."""
        return self._get_str("steam_account_id", "auto")

    def set_steam_account_id(self, account_id: str) -> None:
        """Set selected Steam account ID or automatic selection."""
        validate_string(account_id, "steam_account_id", min_len=1, max_len=20)
        self._save_value("steam_account_id", account_id, "str")
