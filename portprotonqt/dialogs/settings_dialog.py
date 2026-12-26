"""Settings dialog for PortProtonQt."""

import os
import platform
import re
import subprocess
from html import escape
from typing import cast, TYPE_CHECKING

from PySide6.QtCore import Qt, QObject, QEvent, QPoint, QProcess, QProcessEnvironment, QTimer, QUrl
from PySide6.QtGui import (
    QColor,
    QContextMenuEvent,
    QDesktopServices,
    QGuiApplication,
    QHideEvent,
    QIcon,
    QKeyEvent,
    QPalette,
)
from PySide6.QtWidgets import (
    QApplication,
    QAbstractItemView,
    QAbstractSpinBox,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QSlider,
    QPushButton,
    QStackedWidget,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
    QTextEdit,
)

if TYPE_CHECKING:
    from portprotonqt.main_window import MainWindow

from portprotonqt.config import (
    get_portproton_location,
    get_portproton_scripts_path,
    get_portproton_start_command,
    exe_settings_favorites_config,
    ui_config,
)
from portprotonqt.custom_widgets import AutoSizeButton, CustomComboBox, XkbHotkeyButton
from portprotonqt.dialogs.base import DraggableDialog
from portprotonqt.dialogs.dialog_utils import create_dialog_hints_widget, update_dialog_hints
from portprotonqt.dialogs.proton_manager import show_proton_manager
from portprotonqt.dialogs.settings_mangohud import MANGOHUD_ENV_KEYS, MangoHudSettingsMixin
from portprotonqt.dialogs.settings_gamescope import GAMESCOPE_ENV_KEYS, GamescopeSettingsMixin
from portprotonqt.dialogs.settings_reshade import RESHADE_ENV_KEYS, ReShadeSettingsMixin
from portprotonqt.dialogs.settings_vkbasalt import VKBASALT_ENV_KEYS, VkBasaltSettingsMixin
from portprotonqt.localization import _, format_setting_name_for_display
from portprotonqt.logger import get_logger
from portprotonqt.native_games import NATIVE_TOGGLE_KEYS, NATIVE_ADVANCED_KEYS, load_native_settings, save_native_settings, get_native_ppdb_path
from portprotonqt.preloader import Preloader
from portprotonqt.qt_utils import get_screen_info, get_system_dpi_for_wine
from portprotonqt.settings_manager import (
    ADVANCED_SETTING_KEYS,
    get_available_prefix_options,
    get_available_wine_options,
    get_advanced_settings,
    get_toggle_settings,
    is_unsupported_lg_wine,
    read_lg_dist_versions_from_var,
)
from portprotonqt.theme_manager import ThemeManager
from portprotonqt.virtual_keyboard import VirtualKeyboard

logger = get_logger(__name__)
theme_manager = ThemeManager()
NVIDIA_DRS_KEY = "DXVK_NVAPI_DRS_SETTINGS"
NVIDIA_PRESET_SUFFIX = "_RENDER_PRESET_SELECTION"
TOGGLE_BOOL_KEYS = {
    'PW_USE_RESHADE',
    'PW_MANGOHUD',
    'PW_MANGOHUD_USER_CONF',
    'PW_GAMESCOPE',
    'PW_VKBASALT',
    'PW_VKBASALT_USER_CONF',
}
DEFAULT_WINE_SETTING_KEYS = {
    'PW_WINE_USE': 'PW_DEFAULT_WINE_USE',
    'PW_PREFIX_NAME': 'PW_DEFAULT_PREFIX_NAME',
    'PW_VULKAN_USE': 'PW_DEFAULT_VULKAN_USE',
    'PW_FEX_PRESET': 'PW_DEFAULT_FEX_PRESET',
}


def _normalize_prefix_directories(prefixes_dir):
    if not os.path.isdir(prefixes_dir):
        return

    for prefix_name in os.listdir(prefixes_dir):
        current_path = os.path.join(prefixes_dir, prefix_name)
        if not os.path.isdir(current_path):
            continue

        normalized_name = re.sub(r"[ \t]", "_", prefix_name).upper()
        if normalized_name == prefix_name:
            continue

        normalized_path = os.path.join(prefixes_dir, normalized_name)
        if os.path.isdir(normalized_path):
            logger.warning(
                "Cannot rename prefix %s to %s: target already exists",
                prefix_name,
                normalized_name
            )
            continue

        try:
            os.rename(current_path, normalized_path)
        except OSError as exc:
            logger.warning("Failed to rename prefix %s: %s", prefix_name, exc)


def _format_setting_value_for_display(value: str) -> str:
    """Decode PPDB escaping for display in GUI fields."""
    return re.sub(r'\\{4}|\\([\\"$`])', lambda match: match[1] or '\\', value)


def _get_numa_nodes() -> dict[str, str]:
    """Read NUMA nodes from lscpu output."""
    try:
        result = subprocess.run(
            ["lscpu"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (subprocess.SubprocessError, OSError):
        return {}

    if result.returncode != 0:
        return {}

    numa_nodes: dict[str, str] = {}
    for line in result.stdout.splitlines():
        match = re.match(r"NUMA node(\d+) CPU\(s\):\s*(.+)$", line.strip())
        if not match:
            continue
        node_id, node_cpus = match.groups()
        if node_cpus:
            numa_nodes[node_id] = node_cpus
    return numa_nodes


class ExeSettingsDialog(
    DraggableDialog,
    MangoHudSettingsMixin,
    GamescopeSettingsMixin,
    ReShadeSettingsMixin,
    VkBasaltSettingsMixin,
):
    """Dialog for configuring executable-specific settings."""

    def __init__(self, parent=None, theme=None, exe_path=None, appid=None, game_source=None,
                 user_conf=False):
        super().__init__(parent)
        self.theme = theme if theme else theme_manager.apply_theme(ui_config.get_theme())
        self.exe_path = exe_path
        self.appid = appid
        self.game_source = str(game_source).lower() if game_source else ""
        self.user_conf = user_conf
        if not self.user_conf and not self.exe_path and not self.appid:
            return
        self.portproton_path = get_portproton_location()
        if self.portproton_path is None and self.game_source != "native":
            logger.error("PortProton location not found")
            return
        self.start_sh = get_portproton_start_command()
        if self.start_sh is None and self.game_source != "native":
            logger.error("PortProton start command not found")
            return

        self.dist_options = []
        self.lg_dist_aliases = {}
        self.plugins_ver = ""
        self.prefix_options = []
        if self.portproton_path and self.game_source != "native":
            scripts_path = get_portproton_scripts_path()
            if scripts_path:
                var_path = os.path.join(scripts_path, "var")
                self.lg_dist_aliases = read_lg_dist_versions_from_var(var_path)
                try:
                    with open(var_path, encoding="utf-8") as var_file:
                        for line in var_file:
                            if line.startswith('export PW_PLUGINS_VER='):
                                self.plugins_ver = line.split('=', 1)[1].strip().strip('"\'')
                                break
                except OSError as exc:
                    logger.warning("Failed to read PW_PLUGINS_VER: %s", exc)
            system_wine_label = "" if self.game_source == "steam" else _('System WINE')
            self.dist_options = get_available_wine_options(
                self.portproton_path, system_wine_label, self.game_source == "steam"
            )
            prefixes_dir = os.path.join(self.portproton_path, 'prefixes')
            if os.path.exists(prefixes_dir):
                _normalize_prefix_directories(prefixes_dir)
            self.prefix_options = get_available_prefix_options(self.portproton_path)

        self.saving = False
        self.settings_loading = True
        self.close_after_save = False
        self.save_timer = QTimer(self)
        self.save_timer.setSingleShot(True)
        self.save_timer.timeout.connect(self.apply_changes)
        self.current_settings = {}
        self.value_widgets = {}
        self.original_values = {}
        self.advanced_widgets = {}
        self.original_display_values = {}
        self.exe_setting_favorites = exe_settings_favorites_config.get_keys()
        self.advanced_settings_by_key = {}
        self.init_mangohud_state()
        self.init_gamescope_state()
        self.nvidia_form: QFormLayout | None = None
        self.nvidia_widgets: dict[str, QComboBox] = {}
        self.init_reshade_state()
        self.init_vkbasalt_state()
        self.blocked_keys = set()
        self.numa_nodes = {}
        self.locale_options = []
        self.logical_core_options = []
        self._gamepad_tooltip_map = {}

        self.setWindowTitle(_("Global Game Settings") if self.user_conf else _("Exe Settings"))
        self.setModal(True)
        self.resize(1100, 720)
        self.setStyleSheet(self.theme.MAIN_WINDOW_STYLE + self.theme.MESSAGE_BOX_STYLE)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self.toggle_settings = get_toggle_settings()
        self.toggle_settings.pop('PW_USE_RESHADE', None)
        if platform.machine().lower() in ('aarch64', 'arm64'):
            self.toggle_settings.pop('PW_USE_LS_FRAME_GEN', None)
        if self.game_source == "native":
            self.toggle_settings = {key: description for key, description in self.toggle_settings.items() if key in NATIVE_TOGGLE_KEYS}
            self.setWindowTitle(_("Native") + " — " + _("Settings"))

        self.setup_ui()
        if self.user_conf:
            self.open_ppdb_button.clicked.disconnect()
            self.open_ppdb_button.setText(_("Edit user.conf"))
            self.open_ppdb_button.clicked.connect(self.open_user_conf)
            self.clear_ppdb_button.clicked.disconnect()
            self.clear_ppdb_button.setText(_("Clear All"))
            self.clear_ppdb_button.clicked.connect(self.clear_user_conf)
            self.settings_table.horizontalHeader().setSectionResizeMode(
                1, QHeaderView.ResizeMode.ResizeToContents
            )
        app = QApplication.instance()
        if isinstance(app, QApplication):
            app.focusChanged.connect(self._on_focus_changed)
            app.installEventFilter(self)

        self.input_manager = None
        self.main_window = None
        parent_obj = self.parent()
        while parent_obj:
            if hasattr(parent_obj, 'input_manager'):
                self.input_manager = cast("MainWindow", parent_obj).input_manager
                self.main_window = parent_obj
            parent_obj = parent_obj.parent()

        self.current_theme_name = ui_config.get_theme()

        if self.input_manager:
            self.input_manager.enable_settings_mode(self)
            self.input_manager.connect_surface_signal(
                'settings_dialog',
                self.input_manager.gamepad_hotplug,
                self._update_vkbasalt_toggle_key_visibility,
            )
            self.input_manager.connect_surface_signal(
                'settings_dialog',
                self.input_manager.gamepad_hotplug,
                lambda _action: self._update_mangohud_hotkeys_visibility(),
            )

        self.hints_widget, self.hints_labels = create_dialog_hints_widget(
            self.theme, self.main_window, self.input_manager, context='settings'
        )
        self.main_layout.addWidget(self.hints_widget)

        if self.input_manager:
            def update_hints(*_args: object) -> None:
                update_dialog_hints(
                    self.hints_labels, self.main_window, self.input_manager,
                    theme_manager, self.current_theme_name,
                )
            self.input_manager.connect_surface_updates('settings_dialog', update_hints)
            update_dialog_hints(self.hints_labels, self.main_window, self.input_manager, theme_manager, self.current_theme_name)

        self.init_virtual_keyboard()
        self.load_current_settings()

    def _get_process_args(self, subcommand_args):
        """Get the full arguments for QProcess.start."""
        return self.start_sh + subcommand_args

    def _resolve_run_after_exe_path(self, exe_path: str) -> str:
        """Resolve run-after executable relative to the main executable."""
        if not exe_path:
            return exe_path
        if "," in exe_path and not os.path.isfile(os.path.expanduser(exe_path)):
            return ",".join(
                self._resolve_run_after_exe_path(path.strip())
                for path in exe_path.split(",") if path.strip()
            )
        normalized = os.path.normpath(os.path.expanduser(exe_path))
        if os.path.isabs(normalized):
            return normalized
        if " " in exe_path:
            return exe_path
        game_dir = os.path.dirname(self.exe_path or "")
        if not game_dir:
            return normalized
        return os.path.normpath(os.path.join(game_dir, normalized))

    def _toggle_run_after_entries(self, target: QLineEdit) -> None:
        table = self.advanced_table
        row = next(index for index in range(table.rowCount())
                   if table.cellWidget(index, 1) is target.parentWidget())
        expanded = bool(target.property("ppqt_run_after_expanded"))
        target.setProperty("ppqt_run_after_expanded", not expanded)
        if expanded:
            while row + 1 < table.rowCount():
                item = table.item(row + 1, 0)
                if item is None or item.data(Qt.ItemDataRole.UserRole) != "run_after_entry":
                    break
                table.removeRow(row + 1)
            return
        entries = [target.text()] if os.path.isfile(target.text()) else target.text().split(",")
        if not target.text():
            entries = [""]
        for index, path in enumerate(entries):
            entry_row = row + index + 1
            table.insertRow(entry_row)
            item = QTableWidgetItem(path)
            item.setData(Qt.ItemDataRole.UserRole, "run_after_entry")
            item.setFlags(Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled)
            table.setItem(entry_row, 0, item)
            entry_edit = QLineEdit(path)
            entry_edit.setStyleSheet(self.theme.LINE_EDIT_STYLE)
            entry_edit.installEventFilter(self)
            entry_edit.textChanged.connect(
                lambda value, offset=index, widget=target: self._update_run_after_entry(widget, offset, value)
            )
            table.setCellWidget(entry_row, 0, entry_edit)
            button = AutoSizeButton("", icon=ThemeManager().get_icon("delete", as_path=True))
            button.setStyleSheet(self.theme.ACTION_BUTTON_STYLE)
            button.clicked.connect(
                lambda _checked=False, offset=index, widget=target: self._remove_run_after_entry(widget, offset)
            )
            table.setCellWidget(entry_row, 1, button)
        table.resizeRowsToContents()

    def _update_run_after_entry(self, target: QLineEdit, index: int, value: str) -> None:
        entries = target.text().split(",")
        if index < len(entries):
            entries[index] = value
            target.setText(",".join(entries))

    def _remove_run_after_entry(self, target: QLineEdit, index: int) -> None:
        entries = [target.text()] if os.path.isfile(target.text()) else target.text().split(",")
        entries.pop(index)
        self._toggle_run_after_entries(target)
        target.setText(",".join(entries))
        if entries:
            self._toggle_run_after_entries(target)
        target.setFocus(Qt.FocusReason.OtherFocusReason)

    def _clear_run_after_entries(self, target: QLineEdit) -> None:
        table = self.advanced_table
        for row in reversed(range(table.rowCount())):
            item = table.item(row, 0)
            if item and item.data(Qt.ItemDataRole.UserRole) == "run_after_entry":
                table.removeRow(row)
        target.setProperty("ppqt_run_after_expanded", False)
        target.clear()
        if target.isVisible():
            target.setFocus(Qt.FocusReason.OtherFocusReason)

    def _get_setting_file_selector_path(self, current_path: str) -> str:
        """Get initial path for setting file selectors."""
        initial_path = os.path.expanduser("~")
        if not current_path:
            return initial_path
        normalized = self._resolve_run_after_exe_path(current_path)
        if os.path.isfile(normalized):
            return os.path.dirname(normalized)
        if os.path.isdir(normalized):
            return normalized
        return initial_path

    def setup_ui(self):
        """Set up the user interface."""
        self.main_layout = QVBoxLayout(self)
        self.main_layout.setContentsMargins(10, 10, 10, 10)
        self.main_layout.setSpacing(10)

        search_layout = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setStyleSheet(self.theme.ADDGAME_INPUT_STYLE)
        self.search_edit.setPlaceholderText(_("Search settings…"))
        self.search_edit.textChanged.connect(self.filter_settings)
        self.search_edit.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.search_edit.installEventFilter(self)
        search_layout.addWidget(self.search_edit)
        self.main_layout.addLayout(search_layout)

        self.tab_widget = QTabWidget()
        self.tab_widget.setStyleSheet(self.theme.TAB_STYLE)
        self.favorites_tab = QWidget()
        self.favorites_tab_layout = QVBoxLayout(self.favorites_tab)
        self.main_tab = QWidget()
        self.main_tab_layout = QVBoxLayout(self.main_tab)
        self.advanced_tab = QWidget()
        self.advanced_tab_layout = QVBoxLayout(self.advanced_tab)
        self.mangohud_tab = QWidget(self.tab_widget)
        self.mangohud_tab_layout = QVBoxLayout(self.mangohud_tab)
        self.vkbasalt_tab = QWidget(self.tab_widget)
        self.vkbasalt_tab_layout = QVBoxLayout(self.vkbasalt_tab)
        self.reshade_tab = QWidget()
        self.reshade_tab_layout = QVBoxLayout(self.reshade_tab)
        self.gamescope_tab = QWidget()
        self.gamescope_tab_layout = QVBoxLayout(self.gamescope_tab)

        self.tab_widget.addTab(self.main_tab, _("Main"))
        self.tab_widget.addTab(self.advanced_tab, _("Advanced"))
        if platform.machine().lower() in ('aarch64', 'arm64'):
            self.mangohud_tab.hide()
            self.vkbasalt_tab.hide()
        else:
            self.tab_widget.addTab(self.mangohud_tab, "MangoHud")
            self.tab_widget.addTab(self.vkbasalt_tab, "vkBasalt")
        self.tab_widget.addTab(self.reshade_tab, "ReShade")
        if self.gamescope_available:
            self.tab_widget.addTab(self.gamescope_tab, "Gamescope")

        self.settings_table = QTableWidget()
        self.settings_table.setAlternatingRowColors(True)
        self.settings_table.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.settings_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.settings_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.settings_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.settings_table.setColumnCount(3)
        self.settings_table.setHorizontalHeaderLabels([_("Setting"), _("Value"), _("Description")])
        self.settings_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.settings_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.settings_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.settings_table.horizontalHeader().resizeSection(1, 100)
        self.settings_table.setWordWrap(True)
        self.settings_table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.settings_table.setTextElideMode(Qt.TextElideMode.ElideNone)
        settings_combo_style = getattr(self.theme, "SETTINGS_TABLE_COMBOBOX_STYLE", "")
        self.settings_table.setStyleSheet(self.theme.WINETRICKS_TABBLE_STYLE + self.theme.COMBOBOX_STYLE + settings_combo_style + self.theme.LINE_EDIT_STYLE + self.theme.SCROLL_STYLE)
        self.settings_table.setMouseTracking(True)
        self.settings_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.settings_table.customContextMenuRequested.connect(
            lambda pos: self.show_setting_context_menu(self.settings_table, pos)
        )

        self.settings_preloader = Preloader()
        settings_preloader_container = QWidget()
        settings_preloader_layout = QVBoxLayout(settings_preloader_container)
        settings_preloader_layout.addStretch()
        settings_preloader_hlayout = QHBoxLayout()
        settings_preloader_hlayout.addStretch()
        settings_preloader_hlayout.addWidget(self.settings_preloader)
        settings_preloader_hlayout.addStretch()
        settings_preloader_layout.addLayout(settings_preloader_hlayout)
        settings_preloader_layout.addStretch()
        settings_preloader_layout.setContentsMargins(0, 0, 0, 0)
        settings_preloader_layout.setSpacing(0)

        self.settings_container = QStackedWidget()
        self.settings_container.addWidget(settings_preloader_container)
        self.settings_container.addWidget(self.settings_table)
        self.main_tab_layout.addWidget(self.settings_container)
        self.settings_table.installEventFilter(self)

        self.advanced_table = QTableWidget()
        self.advanced_table.setAlternatingRowColors(True)
        self.advanced_table.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.advanced_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.advanced_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.advanced_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.advanced_table.setColumnCount(3)
        self.advanced_table.setHorizontalHeaderLabels([_("Setting"), _("Value"), _("Description")])
        self.advanced_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.advanced_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.advanced_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.advanced_table.horizontalHeader().resizeSection(1, self.theme.RUN_AFTER_VALUE_WIDTH)
        self.advanced_table.setWordWrap(True)
        self.advanced_table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.advanced_table.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.advanced_table.setStyleSheet(self.theme.WINETRICKS_TABBLE_STYLE + self.theme.COMBOBOX_STYLE + settings_combo_style + self.theme.LINE_EDIT_STYLE + self.theme.SCROLL_STYLE)
        self.advanced_table.setMouseTracking(True)
        self.advanced_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.advanced_table.customContextMenuRequested.connect(
            lambda pos: self.show_setting_context_menu(self.advanced_table, pos)
        )

        self.favorites_table = QTableWidget()
        self.favorites_table.setAlternatingRowColors(True)
        self.favorites_table.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.favorites_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.favorites_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.favorites_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.favorites_table.setColumnCount(3)
        self.favorites_table.setHorizontalHeaderLabels([_("Setting"), _("Value"), _("Description")])
        self.favorites_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.favorites_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.favorites_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.favorites_table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.favorites_table.setWordWrap(True)
        self.favorites_table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.favorites_table.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.favorites_table.setStyleSheet(
            self.theme.WINETRICKS_TABBLE_STYLE
            + self.theme.COMBOBOX_STYLE
            + settings_combo_style
            + self.theme.LINE_EDIT_STYLE
            + self.theme.SCROLL_STYLE
        )
        self.favorites_table.setMouseTracking(True)
        self.favorites_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.favorites_table.customContextMenuRequested.connect(
            lambda pos: self.show_setting_context_menu(self.favorites_table, pos)
        )
        for table in (self.settings_table, self.advanced_table, self.favorites_table):
            table.viewport().setProperty("ppqt_settings_values", True)
            table.viewport().installEventFilter(self)
            table.setColumnHidden(2, True)
            table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
            table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.favorites_tab_layout.addWidget(self.favorites_table)

        self.advanced_preloader = Preloader()
        advanced_preloader_container = QWidget()
        advanced_preloader_layout = QVBoxLayout(advanced_preloader_container)
        advanced_preloader_layout.addStretch()
        advanced_preloader_hlayout = QHBoxLayout()
        advanced_preloader_hlayout.addStretch()
        advanced_preloader_hlayout.addWidget(self.advanced_preloader)
        advanced_preloader_hlayout.addStretch()
        advanced_preloader_layout.addLayout(advanced_preloader_hlayout)
        advanced_preloader_layout.addStretch()
        advanced_preloader_layout.setContentsMargins(0, 0, 0, 0)
        advanced_preloader_layout.setSpacing(0)

        self.advanced_container = QStackedWidget()
        self.advanced_container.addWidget(advanced_preloader_container)
        self.advanced_container.addWidget(self.advanced_table)
        self.advanced_tab_layout.addWidget(self.advanced_container)
        self.advanced_table.installEventFilter(self)

        self.setup_mangohud_tab()
        self.setup_vkbasalt_tab()
        self.setup_reshade_tab()
        if self.gamescope_available:
            self.setup_gamescope_tab()

        self.main_layout.addWidget(self.tab_widget)

        self.gamepad_tooltip = QLabel()
        self.gamepad_tooltip.setWordWrap(True)
        self.gamepad_tooltip.setStyleSheet(self.theme.TOOLTIP_STYLE)
        self.gamepad_tooltip.setVisible(False)
        self.gamepad_tooltip.setParent(self)
        self.gamepad_tooltip.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.gamepad_tooltip.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.gamepad_tooltip_timer = QTimer(self)
        self.gamepad_tooltip_timer.setSingleShot(True)
        self.gamepad_tooltip_timer.timeout.connect(lambda: self.gamepad_tooltip.setVisible(False))

        button_layout = QHBoxLayout()
        self.cancel_button = AutoSizeButton(_("Close"), icon=ThemeManager().get_icon("cancel", as_path=True))
        self.open_ppdb_button = AutoSizeButton(_("Edit PPDB"), icon=ThemeManager().get_icon("folder", as_path=True))
        self.clear_ppdb_button = AutoSizeButton(_("Clear PPDB"), icon=ThemeManager().get_icon("delete", as_path=True))
        self.cancel_button.setStyleSheet(self.theme.ACTION_BUTTON_STYLE)
        self.open_ppdb_button.setStyleSheet(self.theme.ACTION_BUTTON_STYLE)
        self.clear_ppdb_button.setStyleSheet(self.theme.ACTION_BUTTON_STYLE)
        self.cancel_button.installEventFilter(self)
        self.open_ppdb_button.installEventFilter(self)
        self.clear_ppdb_button.installEventFilter(self)
        button_layout.addWidget(self.cancel_button)
        button_layout.addWidget(self.open_ppdb_button)
        button_layout.addWidget(self.clear_ppdb_button)
        self.main_layout.addLayout(button_layout)

        self.cancel_button.clicked.connect(self.reject)
        self.open_ppdb_button.clicked.connect(self.open_ppdb_file)
        self.clear_ppdb_button.clicked.connect(self.clear_ppdb_file)
        self._install_line_edit_event_filters()

    def _populate_nvidia(self, available: bool) -> None:
        if not available:
            return
        if self.nvidia_form is None:
            tab = QWidget(self.tab_widget)
            self.nvidia_form = QFormLayout(tab)
            self.tab_widget.addTab(tab, "NVIDIA")
            for key, (label, options) in self._nvidia_settings().items():
                widget = CustomComboBox(theme=self.theme)
                widget.addItem(_("Default"), "")
                for text, value in options:
                    widget.addItem(text, value)
                self.nvidia_widgets[key] = widget
                self.nvidia_form.addRow(label, widget)
            self.nvidia_form.addRow(QLabel(_(
                "Requires a compatible NVIDIA driver and Wine/Proton build. "
                "Enable NVAPI / DLSS in Main for games that need it. "
                "NVIDIA Libraries requires a Proton build with nvidia-libs, such as Proton-CachyOS. "
                "The All NVIDIA libraries option enables every library regardless of the individual options."
            ), wordWrap=True))
        drs = {
            entry.partition("=")[0].strip().upper(): entry.partition("=")[2].strip().upper()
            for entry in self.current_settings.get(NVIDIA_DRS_KEY, "").split(",")
        }
        for key, widget in self.nvidia_widgets.items():
            value = drs.get(key, "") if key.endswith(NVIDIA_PRESET_SUFFIX) else self.current_settings.get(key, "")
            index = widget.findData(value)
            if index < 0:
                widget.addItem(value, value)
                index = widget.count() - 1
            widget.setCurrentIndex(index)

    @staticmethod
    def _nvidia_settings() -> dict[str, tuple[str, list[tuple[str, str]]]]:
        toggles = [(_("Enabled"), "1"), (_("Disabled"), "0")]
        settings = {
            "DXVK_NVAPI_VKREFLEX": (_("NVIDIA Reflex (Vulkan layer)"), toggles),
            "DXVK_NVAPI_D3D12_NV_SHADER_EXTN": (_("D3D12 NVIDIA shader extensions"), toggles),
            "PROTON_ENABLE_NGX_UPDATER": (_("NVIDIA NGX updater"), toggles),
            "PROTON_DLSS_INDICATOR": (_("DLSS indicator"), toggles),
            "NVPRESENT_ENABLE_SMOOTH_MOTION": (_("NVIDIA Smooth Motion"), toggles),
            "PROTON_DLSS_UPGRADE": (_("DLSS upgrade"), [(_("Latest version"), "1")]),
        }
        for kind, label, presets in (
            ("SR", _("DLSS Super Resolution preset"), "MLKJFEDCBA"),
            ("RR", _("DLSS Ray Reconstruction preset"), "FED"),
            ("FG", _("DLSS Frame Generation preset"), "CBA"),
        ):
            options = [(_("Recommended"), "RENDER_PRESET_LATEST")]
            options.extend((letter, f"RENDER_PRESET_{letter}") for letter in presets)
            settings[f"NGX_DLSS_{kind}_OVERRIDE{NVIDIA_PRESET_SUFFIX}"] = (label, options)
        settings.update({
            "PROTON_NVIDIA_LIBS": (_("All NVIDIA libraries"), toggles),
            "PROTON_NVIDIA_LIBS_NO_32BIT": (_("64-bit NVIDIA libraries only"), toggles),
            "PROTON_NVIDIA_NVCUDA": (_("NVIDIA CUDA (nvcuda.dll)"), toggles),
            "PROTON_NVIDIA_NVENC": (_("NVIDIA NVENC (video encoding)"), toggles),
            "PROTON_NVIDIA_NVML": (_("NVIDIA NVML (GPU management)"), toggles),
            "PROTON_NVIDIA_NVOPTIX": (_("NVIDIA OptiX (ray tracing)"), toggles),
        })
        return settings

    def _collect_nvidia_changes(self) -> list[str]:
        changes: list[str] = []
        drs = {
            entry.partition("=")[0].strip().upper(): entry
            for entry in self.original_values.get(NVIDIA_DRS_KEY, "").split(",") if entry
        }
        drs_changed = False
        for key, widget in self.nvidia_widgets.items():
            value = str(widget.currentData())
            if not key.endswith(NVIDIA_PRESET_SUFFIX):
                if value != self.original_values.get(key, ""):
                    changes.append(f"{key}={value}")
                continue
            if value == drs.get(key, "").partition("=")[2].strip().upper():
                continue
            drs_changed = True
            override = key.removesuffix(NVIDIA_PRESET_SUFFIX)
            if value:
                drs[key] = f"{key}={value}"
                drs[override] = f"{override}=on"
                drs["SL_DLSS_OVERRIDE"] = "SL_DLSS_OVERRIDE=on"
            else:
                drs.pop(key, None)
                prefix = override.removesuffix("OVERRIDE")
                related_prefixes = (prefix, "NGX_DLSSG_") if prefix == "NGX_DLSS_FG_" else (prefix,)
                if not any(other != override and other.startswith(related_prefixes) for other in drs):
                    if drs.get(override, "").partition("=")[2].strip().lower() == "on":
                        drs.pop(override)
        if drs_changed:
            if not any(key.startswith(("NGX_DLSS_", "NGX_DLSSG_")) for key in drs):
                if drs.get("SL_DLSS_OVERRIDE", "").partition("=")[2].strip().lower() == "on":
                    drs.pop("SL_DLSS_OVERRIDE")
            changes.append(f"{NVIDIA_DRS_KEY}={','.join(drs.values())}")
        return changes

    def load_current_settings(self):
        """Load available toggles and current settings."""
        self.settings_loading = True
        self.settings_container.setCurrentIndex(0)
        self.advanced_container.setCurrentIndex(0)

        if self.game_source == "native":
            self.on_show_ppdb_finished(0, QProcess.ExitStatus.NormalExit)
            return

        process = QProcess(self)
        process.finished.connect(self.on_show_ppdb_finished)
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert("PPQT_REPORT_NVIDIA_GPU", "1")
        process.setProcessEnvironment(environment)
        command = ["cli", "--get-user-conf"] if self.user_conf else [
            "cli", "--show-ppdb", f"{self.exe_path}"
        ]
        args = self._get_process_args(command)
        process.start(args[0], args[1:])

    def on_show_ppdb_finished(self, exit_code, exit_status):
        """Populate shared settings controls from the selected game's data."""
        process = cast(QProcess, self.sender())
        self.current_settings = {}
        self.blocked_keys = set()
        self.numa_nodes = _get_numa_nodes()
        self.logical_core_options = []
        self.locale_options = []

        if self.user_conf and (
            exit_code != 0 or exit_status != QProcess.ExitStatus.NormalExit
        ):
            QMessageBox.warning(self, _("Error"), _("Failed to load global game settings."))
            self.reject()
            return

        nvidia_available = False
        if self.game_source == "native":
            try:
                self.current_settings = load_native_settings(cast(str, self.exe_path))
            except Exception as error:
                logger.warning("Cannot load native settings: %s", error)
                QMessageBox.warning(self, _("Error"), str(error))
                self.reject()
                return
        elif exit_code == 0 and exit_status == QProcess.ExitStatus.NormalExit:
            output = bytes(process.readAllStandardOutput().data()).decode('utf-8', 'ignore')
            nvidia_keys = self._nvidia_settings().keys()
            for line in output.splitlines():
                if line == "PPQT_HAS_NVIDIA_GPU=1":
                    nvidia_available = True
                    continue
                line_stripped = line.strip()
                if not line_stripped:
                    continue

                if line_stripped.startswith('PW_') and '=' not in line_stripped:
                    parts = line_stripped.split(maxsplit=1)
                    key = parts[0]
                    if len(parts) > 1 and 'blocked' in parts[1]:
                        self.blocked_keys.add(key)
                    continue

                if '=' in line_stripped:
                    try:
                        key, val = line_stripped.split('=', 1)
                        if (
                            key in self.toggle_settings
                            or key in ADVANCED_SETTING_KEYS
                            or key in DEFAULT_WINE_SETTING_KEYS.values()
                            or key in MANGOHUD_ENV_KEYS
                            or key in GAMESCOPE_ENV_KEYS
                            or key in nvidia_keys
                            or key == NVIDIA_DRS_KEY
                            or key in VKBASALT_ENV_KEYS
                            or key in RESHADE_ENV_KEYS
                            or key in TOGGLE_BOOL_KEYS
                        ):
                            if val.startswith('"') and val.endswith('"') and len(val) >= 2:
                                val = val[1:-1]
                            val = _format_setting_value_for_display(val)
                            self.current_settings[key] = val
                    except ValueError:
                        continue
        if self.user_conf and self.plugins_ver:
            self.current_settings['PW_PLUGINS_VER'] = self.plugins_ver

        if self.game_source == "steam":
            self.blocked_keys.update({
                "PW_USE_GSTREAMER",
                "PW_USE_RUNTIME",
                "PW_DGVOODOO2",
                "PW_USE_D3D_EXTRAS",
                "PW_USE_GALLIUM_NINE",
                "PW_USE_SUPPLIED_DXVK_VKD3D",
                "PW_USE_INHIBIT_SLEEP",
                "PW_FIX_VIDEO_IN_GAME",
                "PW_USE_D7VK",
                "PW_USE_WINE_DXGI",
                "PW_USE_WINED3D_VULKAN",
                "PW_USE_GALLIUM_ZINK",
            })
        if exit_code != 0 or exit_status != QProcess.ExitStatus.NormalExit:
            for key in self.toggle_settings:
                self.current_settings[key] = '0'
            for adv_key in ADVANCED_SETTING_KEYS:
                self.current_settings[adv_key] = 'disabled' if any(
                    x in adv_key for x in ['TOPOLOGY', 'SELECT', 'MODE', 'LEVEL', 'GL_VERSION', 'NUMA', 'DRIVER']
                ) else ''
            for key in MANGOHUD_ENV_KEYS:
                self.current_settings[key] = ''
            for key in GAMESCOPE_ENV_KEYS:
                self.current_settings[key] = ''
            for key in VKBASALT_ENV_KEYS:
                self.current_settings[key] = ''
            for key in RESHADE_ENV_KEYS:
                self.current_settings[key] = ''
        elif not self.user_conf:
            self.current_settings.setdefault('PW_MANGOHUD', '0')
            self.current_settings.setdefault('PW_VKBASALT', '0')

        for key in self.blocked_keys:
            self.current_settings[key] = '0'

        if self.game_source != 'native' and platform.machine().lower() in ('aarch64', 'arm64'):
            self.blocked_keys.add('PW_USE_SUPPLIED_DXVK_VKD3D')
            self.current_settings['PW_USE_SUPPLIED_DXVK_VKD3D'] = '1'

        wine_key = 'PW_DEFAULT_WINE_USE' if self.user_conf else 'PW_WINE_USE'
        current_wine_version = self.current_settings.get(wine_key)
        if current_wine_version in self.lg_dist_aliases:
            self.current_settings[wine_key] = self.lg_dist_aliases[current_wine_version]
            current_wine_version = self.current_settings[wine_key]
        if (
            current_wine_version
            and not is_unsupported_lg_wine(current_wine_version)
            and current_wine_version not in self.dist_options
            and self.game_source != "steam"
            and current_wine_version != 'USE_SYSTEM_WINE'
        ):
            self.dist_options.append(current_wine_version)

        self.original_values = self.current_settings.copy()
        for key in set(self.toggle_settings.keys()):
            self.original_values.setdefault(key, '' if self.user_conf else '0')

        self.populate_table()
        self.populate_advanced()
        bundled_dxvk = self._find_toggle_widget('PW_USE_SUPPLIED_DXVK_VKD3D')
        if isinstance(bundled_dxvk, QCheckBox):
            bundled_dxvk.toggled.connect(self._update_vulkan_backend_enabled)
        elif isinstance(bundled_dxvk, QComboBox):
            bundled_dxvk.currentIndexChanged.connect(self._update_vulkan_backend_enabled)
        self._update_vulkan_backend_enabled()
        self.populate_mangohud()
        self.populate_vkbasalt()
        self.populate_reshade()
        self.reshade_enable_button.setEnabled('PW_USE_RESHADE' not in self.blocked_keys)
        if self.gamescope_available:
            self.populate_gamescope()
        self._populate_nvidia(nvidia_available)
        self.populate_favorites(select_tab=True)

        self.settings_container.setCurrentIndex(1)
        self.advanced_container.setCurrentIndex(1)
        self.settings_loading = False
        self._connect_autosave()

    def open_ppdb_file(self):
        """Open the PPDB file for the current executable."""
        if not self.exe_path:
            QMessageBox.critical(self, _("Error"), _("Executable path is not available."))
            return

        db_path = self.exe_path + ".ppdb"
        if self.game_source == "native":
            try:
                settings = load_native_settings(self.exe_path)
                db_path = str(get_native_ppdb_path(self.exe_path, settings))
                if not os.path.exists(db_path):
                    save_native_settings(self.exe_path, {})
            except Exception as error:
                logger.warning("Cannot create native PPDB: %s", error)
                QMessageBox.critical(self, _("Error"), str(error))
                return

        if not os.path.exists(db_path):
            QMessageBox.critical(self, _("Error"), _("PPDB file does not exist at: ") + db_path)
            return

        if not QDesktopServices.openUrl(QUrl.fromLocalFile(db_path)):
            QMessageBox.critical(self, _("Error"), _("Failed to open PPDB file:\n") + db_path)

    def open_user_conf(self) -> None:
        user_conf = os.path.join(cast(str, self.portproton_path), "data", "user.conf")
        if not os.path.exists(user_conf):
            QMessageBox.critical(self, _("Error"), _("Failed to open file:\n") + user_conf)
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(user_conf)):
            QMessageBox.critical(self, _("Error"), _("Failed to open file:\n") + user_conf)

    def clear_ppdb_file(self):
        """Remove the PPDB file and reload settings."""
        if not self.exe_path:
            QMessageBox.critical(self, _("Error"), _("Executable path is not available."))
            return

        db_path = self.exe_path + ".ppdb"
        if self.game_source == "native":
            try:
                settings = load_native_settings(self.exe_path)
                db_path = str(get_native_ppdb_path(self.exe_path, settings))
            except Exception as error:
                logger.warning("Cannot resolve native PPDB: %s", error)
                QMessageBox.critical(self, _("Error"), str(error))
                return
        if not os.path.exists(db_path):
            QMessageBox.information(self, _("Information"), _("PPDB file does not exist at: ") + db_path)
            self.load_current_settings()
            return

        msg_box = QMessageBox(self)
        msg_box.setIcon(QMessageBox.Icon.Question)
        msg_box.setWindowTitle(_("Confirm PPDB Clear"))
        msg_box.setText(_("Are you sure you want to clear settings? This action cannot be undone."))
        msg_box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        msg_box.setDefaultButton(QMessageBox.StandardButton.No)
        msg_box.button(QMessageBox.StandardButton.Yes).setText(_("Yes"))
        msg_box.button(QMessageBox.StandardButton.No).setText(_("No"))
        if msg_box.exec() != QMessageBox.StandardButton.Yes:
            return

        try:
            os.remove(db_path)
        except OSError as exc:
            logger.warning("Failed to remove PPDB file %s: %s", db_path, exc)
            QMessageBox.warning(self, _("Error"), _("Failed to remove PPDB file:\n") + db_path)
            return

        self.load_current_settings()

    def clear_user_conf(self) -> None:
        msg_box = QMessageBox(self)
        msg_box.setIcon(QMessageBox.Icon.Question)
        msg_box.setWindowTitle(_("Confirm Clear"))
        msg_box.setText(_("Are you sure you want to clear settings? This action cannot be undone."))
        msg_box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        msg_box.setDefaultButton(QMessageBox.StandardButton.No)
        msg_box.button(QMessageBox.StandardButton.Yes).setText(_("Yes"))
        msg_box.button(QMessageBox.StandardButton.No).setText(_("No"))
        if msg_box.exec() != QMessageBox.StandardButton.Yes:
            return

        user_conf = os.path.join(cast(str, self.portproton_path), "data", "user.conf")
        try:
            os.remove(user_conf)
        except FileNotFoundError:
            pass
        except OSError as exc:
            logger.warning("Failed to remove user.conf: %s", exc)
            QMessageBox.warning(self, _("Error"), _("Failed to apply changes. Check logs."))
            return
        screen_resolution, screen_primary, refresh_rate = get_screen_info()
        self.user_conf_changes = [
            screen_resolution,
            screen_primary,
            refresh_rate,
            f"PW_WINE_DPI_VALUE={get_system_dpi_for_wine()}",
        ]
        self.user_conf_changes = [
            change for change in self.user_conf_changes if change.split('=', 1)[1]
        ]
        self.saving = True
        self.close_after_user_conf_changes = False
        self._apply_next_user_conf_change()

    def populate_table(self):
        """Populate the table with settings."""
        self.settings_table.setRowCount(0)
        self.value_widgets.clear()
        self.settings_table.verticalHeader().setVisible(False)

        visible_keys = list(self.toggle_settings.keys())

        for toggle in visible_keys:
            description = self.toggle_settings.get(toggle)
            if not description:
                continue

            row = self.settings_table.rowCount()
            self.settings_table.insertRow(row)

            name_item = QTableWidgetItem(format_setting_name_for_display(toggle))
            name_item.setData(Qt.ItemDataRole.UserRole, toggle)
            name_item.setFlags(Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled)

            current_val = self.current_settings.get(toggle, '') if self.user_conf else (
                self.current_settings.get(toggle, '0')
            )
            is_blocked = toggle in self.blocked_keys
            if self.user_conf:
                value_widget = CustomComboBox(theme=self.theme)
                value_widget.setObjectName("settingsTableCombo")
                value_widget.view().window().setWindowFlags(
                    Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint
                )
                value_widget.view().window().setAttribute(
                    Qt.WidgetAttribute.WA_TranslucentBackground
                )
                value_widget.addItem(_("Default"), "")
                value_widget.addItem(_("Yes"), "1")
                value_widget.addItem(_("No"), "0")
                value_widget.setCurrentIndex(max(0, value_widget.findData(current_val)))
            else:
                value_widget = QCheckBox()
                value_widget.setStyleSheet(self.theme.CHECKBOX_STYLE)
                value_widget.setChecked(current_val == '1')
            value_widget.setEnabled(not is_blocked)
            value_widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            value_widget.installEventFilter(self)
            if is_blocked:
                name_item.setForeground(QColor(self.theme.color_disabled_text))
            if self.user_conf:
                self.settings_table.setCellWidget(row, 1, value_widget)
            else:
                checkbox_container = QWidget()
                checkbox_container.setStyleSheet(self.theme.CHECKBOX_STYLE + self.theme.TRANSPARENT_BACKGROUND_STYLE)
                checkbox_layout = QHBoxLayout(checkbox_container)
                checkbox_layout.setContentsMargins(0, 0, 0, 0)
                checkbox_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
                checkbox_layout.addWidget(value_widget)
                checkbox_container.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                checkbox_item = QTableWidgetItem()
                checkbox_item.setFlags(Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled)
                self.settings_table.setItem(row, 1, checkbox_item)
                self.settings_table.setCellWidget(row, 1, checkbox_container)

            desc_item = QTableWidgetItem(description)
            desc_item.setFlags(Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled)
            desc_item.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            if is_blocked:
                desc_item.setForeground(QColor(self.theme.color_disabled_text))
            self.settings_table.setItem(row, 2, desc_item)

            name_item.setText(f"{name_item.text()}\n{description}")
            self.settings_table.setItem(row, 0, name_item)
            self.value_widgets[(row, 1)] = value_widget

        self.settings_table.resizeRowsToContents()
        if self.settings_table.rowCount() > 0:
            self.settings_table.setCurrentCell(0, 1)
            self.settings_table.selectRow(0)
            first_widget = self.value_widgets.get((0, 1))
            if isinstance(first_widget, QCheckBox):
                first_widget.setFocus(Qt.FocusReason.OtherFocusReason)
            else:
                self.settings_table.setFocus(Qt.FocusReason.OtherFocusReason)


    def populate_advanced(self):
        """Populate the advanced tab with table format."""
        self.advanced_table.setRowCount(0)
        self.advanced_widgets.clear()
        self.original_display_values = {}
        self.value_mapping = {}
        self.advanced_table.verticalHeader().setVisible(False)

        current = self.current_settings
        disabled_text = _('disabled')

        advanced_settings = get_advanced_settings(
            disabled_text=disabled_text,
            logical_core_options=self.logical_core_options,
            numa_nodes=self.numa_nodes,
            dist_options=self.dist_options,
            prefix_options=self.prefix_options
        )
        if self.game_source == "native":
            advanced_settings = [setting for setting in advanced_settings if setting['key'] in NATIVE_ADVANCED_KEYS]
            for setting in advanced_settings:
                if setting["key"] == "PW_WINE_CPU_TOPOLOGY":
                    setting["options"] = [disabled_text] + [str(count) for count in range(1, len(os.sched_getaffinity(0)) + 1)]
            for setting in advanced_settings:
                if setting['key'] == 'LAUNCH_PARAMETERS':
                    setting['description'] = _("Launch Arguments")
        if self.user_conf:
            for setting in advanced_settings:
                setting['key'] = DEFAULT_WINE_SETTING_KEYS.get(setting['key'], setting['key'])
                if setting['type'] == 'combo':
                    setting['options'] = [_('Default')] + setting['options']
        self.advanced_settings_by_key = {
            setting['key']: setting for setting in advanced_settings
        }

        for setting in advanced_settings:
            row = self.advanced_table.rowCount()
            self.advanced_table.insertRow(row)
            is_blocked = setting.get("type") == "combo" and len(setting.get("options", [])) == 1

            name_item = QTableWidgetItem(setting['name'])
            name_item.setData(Qt.ItemDataRole.UserRole, setting['key'])
            name_item.setFlags(Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled)
            self.advanced_table.setItem(row, 0, name_item)

            if setting['type'] == 'combo':
                combo = CustomComboBox(theme=self.theme)
                combo.setObjectName("settingsTableCombo")
                combo.view().window().setWindowFlags(
                    Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint
                )
                combo.view().window().setAttribute(
                    Qt.WidgetAttribute.WA_TranslucentBackground
                )
                combo.addItems(setting['options'])
                if setting['key'] in ('PW_WINE_USE', 'PW_DEFAULT_WINE_USE'):
                    combo.insertSeparator(combo.count())
                    combo.addItem(_('Download Wine/Proton...'), 'download_wine')
                    combo.activated.connect(
                        lambda index, c=combo, k=setting['key']: self._open_wine_manager_from_combo(
                            index, c, k
                        )
                    )
                if setting['key'] in ('PW_PREFIX_NAME', 'PW_DEFAULT_PREFIX_NAME'):
                    combo.setEditable(True)
                    combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
                    prefix_line_edit = combo.lineEdit()
                    if prefix_line_edit is not None:
                        prefix_line_edit.setPlaceholderText(_("Enter prefix name"))
                    combo.view().setMouseTracking(True)
                    combo.view().installEventFilter(self)
                    combo.view().selectionModel().currentChanged.connect(
                        lambda index, _previous, c=combo: self._on_combo_highlighted(index.row(), c),
                    )
                    combo.view().entered.connect(lambda index, c=combo: self._on_combo_highlighted(index.row(), c))
                elif setting['key'] in ('PW_WINE_USE', 'PW_DEFAULT_WINE_USE'):
                    combo.view().setMouseTracking(True)
                    combo.view().installEventFilter(self)
                    combo.view().selectionModel().currentChanged.connect(
                        lambda index, _previous, c=combo: self._on_combo_highlighted(index.row(), c),
                    )
                    combo.view().entered.connect(lambda index, c=combo: self._on_combo_highlighted(index.row(), c))

                current_raw = current.get(setting['key'], '') if self.user_conf else (
                    current.get(setting['key'], setting['default'])
                )
                unsupported_lg = (
                    setting['key'] in ('PW_WINE_USE', 'PW_DEFAULT_WINE_USE')
                    and isinstance(current_raw, str)
                    and is_unsupported_lg_wine(current_raw)
                )
                if unsupported_lg:
                    current_raw = ''
                if self.user_conf and not current_raw:
                    current_val = _('Default')
                elif setting['key'] == 'PW_WINE_CPU_TOPOLOGY':
                    current_val = disabled_text if current_raw == 'disabled' else (
                        current_raw.split(':')[0] if isinstance(current_raw, str) and ':' in current_raw else current_raw
                    )
                elif setting['key'] in ('PW_WINE_USE', 'PW_DEFAULT_WINE_USE'):
                    current_val = _('System WINE') if current_raw == 'USE_SYSTEM_WINE' else current_raw
                else:
                    current_val = disabled_text if current_raw == 'disabled' else current_raw

                if '_value_map' in setting:
                    reverse_map = {v: k for k, v in setting['_value_map'].items()}
                    if current_raw in reverse_map:
                        current_val = reverse_map[current_raw]

                current_val_text = current_val if isinstance(current_val, str) else ''
                if setting['key'] in ('PW_WINE_USE', 'PW_DEFAULT_WINE_USE') and current_val_text == _('Download Wine/Proton...'):
                    current_val_text = setting['options'][0]
                if current_val_text and combo.findText(current_val_text) < 0:
                    combo.addItem(current_val_text)
                if unsupported_lg and not self.user_conf:
                    combo.setCurrentIndex(-1)
                else:
                    combo.setCurrentText(current_val_text)

                if setting['key'] in ('PW_PREFIX_NAME', 'PW_VULKAN_USE') and self.game_source == "steam":
                    combo.setEnabled(False)
                    name_item.setForeground(QColor(self.theme.color_disabled_text))
                elif is_blocked:
                    combo.setEnabled(False)
                    name_item.setForeground(QColor(self.theme.color_disabled_text))

                combo.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

                self.advanced_table.setCellWidget(row, 1, combo)
                self.advanced_widgets[setting['key']] = combo

                if '_value_map' in setting:
                    reverse_map = {v: k for k, v in setting['_value_map'].items()}
                    if current_raw in reverse_map:
                        self.original_display_values[setting['key']] = reverse_map[current_raw]
                    else:
                        self.original_display_values[setting['key']] = current_val_text
                else:
                    self.original_display_values[setting['key']] = current_val_text

                if self.user_conf and not current_raw:
                    self.original_display_values[setting['key']] = ''

                if '_value_map' in setting:
                    reverse_map = {v: k for k, v in setting['_value_map'].items()}
                    self.value_mapping[setting['key']] = {
                        'forward': setting['_value_map'],
                        'reverse': reverse_map
                    }

            elif setting['type'] == 'text':
                line_edit = QLineEdit()
                current_val = current.get(setting['key'], '') if self.user_conf else (
                    current.get(setting['key'], setting['default'])
                )
                line_edit.setText(current_val)
                if not current_val and not setting['default']:
                    line_edit.setPlaceholderText(_("Default value"))

                if is_blocked:
                    line_edit.setEnabled(False)
                    line_edit.setStyleSheet(self.theme.SETTINGS_DISABLED_INPUT_STYLE)

                if setting['key'] == 'PW_RUN_AFTER_EXE':
                    text_container = QWidget()
                    text_container.setProperty("ppqt_run_after_exe_widget", True)
                    container_layout = QVBoxLayout(text_container)
                    container_layout.setContentsMargins(0, 0, 0, 0)
                    container_layout.addWidget(line_edit)
                    line_edit.hide()
                    text_layout = QHBoxLayout()
                    container_layout.addLayout(text_layout)

                    browse_button = AutoSizeButton("...", icon=ThemeManager().get_icon("folder", as_path=True))
                    browse_button.setStyleSheet(self.theme.ACTION_BUTTON_STYLE)
                    browse_button.setFixedWidth(56)
                    browse_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
                    if is_blocked:
                        browse_button.setEnabled(False)

                    def open_run_after_exe_selector(
                        _checked: bool = False,
                        target_line_edit=line_edit,
                        file_filter=lambda path: path.lower().endswith(".exe") or os.access(path, os.X_OK),
                    ):
                        from portprotonqt.dialogs.file_explorer import FileExplorer

                        file_explorer = FileExplorer(
                            self,
                            theme=self.theme,
                            file_filter=file_filter,
                            initial_path=self._get_setting_file_selector_path(
                                target_line_edit.text().rsplit(",", 1)[-1].strip()
                            ),
                        )
                        file_explorer.file_signal.file_selected.connect(
                            lambda path, target=target_line_edit: target.setText(
                                ",".join(filter(None, [target.text().strip(), os.path.normpath(path)]))
                            )
                        )
                        file_explorer.exec()

                    browse_button.clicked.connect(open_run_after_exe_selector)
                    expand_button = AutoSizeButton("≡")
                    expand_button.setStyleSheet(self.theme.ACTION_BUTTON_STYLE)
                    expand_button.clicked.connect(
                        lambda _checked=False, target=line_edit: self._toggle_run_after_entries(target)
                    )
                    clear_button = AutoSizeButton("", icon=ThemeManager().get_icon("delete", as_path=True))
                    clear_button.setStyleSheet(self.theme.ACTION_BUTTON_STYLE)
                    clear_button.clicked.connect(
                        lambda _checked=False, target=line_edit: self._clear_run_after_entries(target)
                    )
                    text_layout.addWidget(clear_button)
                    text_layout.addWidget(expand_button)
                    text_layout.addWidget(browse_button)
                    self.advanced_table.setCellWidget(row, 1, text_container)
                else:
                    self.advanced_table.setCellWidget(row, 1, line_edit)
                self.advanced_widgets[setting['key']] = line_edit
                self.original_display_values[setting['key']] = current_val

            name_item.setText(f"{setting['name']}\n{setting['description']}")
            desc_item = QTableWidgetItem(setting['description'])
            desc_item.setFlags(Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled)
            desc_item.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            if is_blocked:
                desc_item.setForeground(QColor(self.theme.color_disabled_text))
            self.advanced_table.setItem(row, 2, desc_item)

        self.advanced_table.resizeRowsToContents()
        self._install_line_edit_event_filters()

    def _get_current_settings_table(self) -> QTableWidget | None:
        current_widget = self.tab_widget.currentWidget()
        if current_widget == self.favorites_tab:
            return self.favorites_table
        if current_widget == self.main_tab:
            return self.settings_table
        if current_widget == self.advanced_tab:
            return self.advanced_table
        return None

    def show_setting_context_menu(self, table: QTableWidget, pos: QPoint) -> None:
        """Show favorite actions for a settings row."""
        row = table.rowAt(pos.y())
        if row < 0:
            return

        item = table.item(row, 0)
        if item is None:
            return

        key = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(key, str) or not key:
            return

        is_favorite = key in self.exe_setting_favorites
        icon_name = "star" if is_favorite else "star_full"
        raw_icon = theme_manager.get_icon(icon_name)
        if isinstance(raw_icon, QIcon):
            icon = raw_icon
        elif isinstance(raw_icon, str):
            icon = QIcon(raw_icon)
        else:
            icon = QIcon()
        menu = QMenu(table)
        menu.setWindowFlags(
            menu.windowFlags()
            | Qt.WindowType.Popup
            | Qt.WindowType.FramelessWindowHint
        )
        menu.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        menu.setStyleSheet(self.theme.CONTEXT_MENU_STYLE)
        menu.setParent(table, Qt.WindowType.Popup)
        text = _("Remove from Favorites") if is_favorite else _("Add to Favorites")
        action = menu.addAction(icon, text)
        action.triggered.connect(lambda: self.toggle_setting_favorite(key, not is_favorite))
        menu.setActiveAction(action)
        menu.setFocus(Qt.FocusReason.OtherFocusReason)
        QTimer.singleShot(0, lambda: menu.setActiveAction(action))
        menu.exec(table.viewport().mapToGlobal(pos))

    def handle_settings_context_menu(self) -> bool:
        """Open favorite context menu for the current settings row."""
        table = self._get_current_settings_table()
        if table is None or table.currentRow() < 0:
            return False

        column = table.currentColumn()
        if column < 0:
            column = 0
        index = table.model().index(table.currentRow(), column)
        if not index.isValid():
            return False

        point = table.visualRect(index).center()
        self.show_setting_context_menu(table, point)
        return True

    def toggle_setting_favorite(self, key: str, add: bool) -> None:
        """Toggle favorite state for an executable setting."""
        favorites = list(self.exe_setting_favorites)
        if add and key not in favorites:
            favorites.append(key)
        elif not add and key in favorites:
            favorites.remove(key)
        else:
            return

        self.exe_setting_favorites = favorites
        exe_settings_favorites_config.set_keys(favorites)
        self.populate_favorites()

    def populate_favorites(self, select_tab: bool = False) -> None:
        """Populate the favorites tab with selected settings."""
        self.favorites_table.setRowCount(0)
        self.favorites_table.verticalHeader().setVisible(False)
        for key in self.exe_setting_favorites:
            if key in self.toggle_settings:
                self._add_favorite_toggle_row(key)
            elif key in self.advanced_widgets:
                self._add_favorite_advanced_row(key)
        self.favorites_table.resizeRowsToContents()
        self._sync_favorites_table_columns()
        self._sync_favorites_tab_visibility(select_tab)
        if self.search_edit.text():
            self.filter_settings(self.search_edit.text())

    def _sync_favorites_table_columns(self) -> None:
        source_table = self.settings_table
        for key in self.exe_setting_favorites:
            if key in self.advanced_widgets and key not in self.toggle_settings:
                source_table = self.advanced_table
                break

        source_header = source_table.horizontalHeader()
        if source_header.sectionResizeMode(1) == QHeaderView.ResizeMode.ResizeToContents:
            source_table.resizeColumnToContents(1)
        target_header = self.favorites_table.horizontalHeader()
        target_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        target_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        target_header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        target_header.resizeSection(0, source_header.sectionSize(0))
        target_header.resizeSection(1, source_header.sectionSize(1))

    def _sync_favorites_tab_visibility(self, select_tab: bool) -> None:
        favorites_index = self.tab_widget.indexOf(self.favorites_tab)
        has_favorites = self.favorites_table.rowCount() > 0
        if has_favorites and favorites_index < 0:
            self.tab_widget.insertTab(0, self.favorites_tab, _("Favorites"))
            if not select_tab:
                return
            self.tab_widget.setCurrentIndex(0)
            self.favorites_table.setCurrentCell(0, 1)
            self.favorites_table.setFocus(Qt.FocusReason.OtherFocusReason)
        elif has_favorites and select_tab:
            self.tab_widget.setCurrentIndex(0)
            self.favorites_table.setCurrentCell(0, 1)
            self.favorites_table.setFocus(Qt.FocusReason.OtherFocusReason)
        elif not has_favorites and favorites_index >= 0:
            self.tab_widget.removeTab(favorites_index)

    def _add_favorite_toggle_row(self, key: str) -> None:
        row = self.favorites_table.rowCount()
        self.favorites_table.insertRow(row)
        self._set_favorite_text_cells(
            row,
            key,
            format_setting_name_for_display(key),
            self.toggle_settings[key],
        )

        source_widget = self._find_toggle_widget(key)
        checkbox = QCheckBox()
        checkbox.setStyleSheet(self.theme.CHECKBOX_STYLE)
        if isinstance(source_widget, QComboBox):
            self.favorites_table.removeCellWidget(row, 1)
            self._add_favorite_combo(row, source_widget)
            return
        checkbox.setChecked(source_widget.isChecked() if source_widget else False)
        checkbox.setEnabled(source_widget.isEnabled() if source_widget else False)
        checkbox.stateChanged.connect(
            lambda _state, widget=source_widget, cb=checkbox: self._sync_checkbox(widget, cb)
        )
        checkbox_container = QWidget()
        checkbox_container.setStyleSheet(
            self.theme.CHECKBOX_STYLE + self.theme.TRANSPARENT_BACKGROUND_STYLE
        )
        checkbox_layout = QHBoxLayout(checkbox_container)
        checkbox_layout.setContentsMargins(0, 0, 0, 0)
        checkbox_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        checkbox_layout.addWidget(checkbox)
        checkbox_container.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        checkbox_item = QTableWidgetItem()
        checkbox_item.setFlags(Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled)
        self.favorites_table.setItem(row, 1, checkbox_item)
        self.favorites_table.setCellWidget(row, 1, checkbox_container)

    def _add_favorite_advanced_row(self, key: str) -> None:
        setting = self.advanced_settings_by_key.get(key)
        source_widget = self.advanced_widgets.get(key)
        if setting is None or source_widget is None:
            return

        row = self.favorites_table.rowCount()
        self.favorites_table.insertRow(row)
        self._set_favorite_text_cells(row, key, setting['name'], setting['description'])
        if isinstance(source_widget, QComboBox):
            self._add_favorite_combo(row, source_widget)
        elif isinstance(source_widget, QLineEdit):
            self._add_favorite_line_edit(row, source_widget)

    def _set_favorite_text_cells(self, row: int, key: str, name: str, description: str) -> None:
        name_item = QTableWidgetItem(f"{name}\n{description}")
        name_item.setData(Qt.ItemDataRole.UserRole, key)
        name_item.setFlags(Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled)
        desc_item = QTableWidgetItem(description)
        desc_item.setFlags(Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled)
        desc_item.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.favorites_table.setItem(row, 0, name_item)
        self.favorites_table.setItem(row, 2, desc_item)

    def _find_toggle_widget(self, key: str) -> QCheckBox | QComboBox | None:
        for (row, _column), widget in self.value_widgets.items():
            item = self.settings_table.item(row, 0)
            if item and item.data(Qt.ItemDataRole.UserRole) == key:
                return widget
        return None

    def _update_vulkan_backend_enabled(self) -> None:
        key = 'PW_VULKAN_USE'
        backend = self.advanced_widgets.get(key)
        if backend is None:
            return

        bundled = self._find_toggle_widget('PW_USE_SUPPLIED_DXVK_VKD3D')
        if isinstance(bundled, QCheckBox):
            using_bundled = bundled.isChecked()
        elif isinstance(bundled, QComboBox):
            using_bundled = bundled.currentData() == '1'
        else:
            using_bundled = self.current_settings.get('PW_USE_SUPPLIED_DXVK_VKD3D') == '1'
        enabled = not using_bundled and self.game_source != 'steam' and key not in self.blocked_keys
        backend.setEnabled(enabled)
        for row in range(self.favorites_table.rowCount()):
            item = self.favorites_table.item(row, 0)
            if item and item.data(Qt.ItemDataRole.UserRole) == key:
                favorite = self.favorites_table.cellWidget(row, 1)
                if favorite is not None:
                    favorite.setEnabled(enabled)
                break

    def _sync_checkbox(self, source_widget: QCheckBox | None, checkbox: QCheckBox) -> None:
        if source_widget is not None and source_widget.checkState() != checkbox.checkState():
            source_widget.setCheckState(checkbox.checkState())

    def _add_favorite_combo(self, row: int, source_widget: QComboBox) -> None:
        combo = CustomComboBox(theme=self.theme)
        combo.setObjectName("settingsTableCombo")
        combo.view().window().setWindowFlags(
            Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint
        )
        combo.view().window().setAttribute(
            Qt.WidgetAttribute.WA_TranslucentBackground
        )
        combo.setEditable(source_widget.isEditable())
        combo.setInsertPolicy(source_widget.insertPolicy())
        combo.setModel(source_widget.model())
        combo.setCurrentText(source_widget.currentText())
        combo.setEnabled(source_widget.isEnabled())
        settings_combo_style = getattr(self.theme, "SETTINGS_TABLE_COMBOBOX_STYLE", "")
        combo.setStyleSheet(
            self.theme.COMBOBOX_STYLE
            + settings_combo_style
            + self.theme.SCROLL_STYLE
        )
        combo.currentTextChanged.connect(source_widget.setCurrentText)
        source_widget.currentTextChanged.connect(combo.setCurrentText)
        combo.activated.connect(source_widget.activated.emit)
        combo.view().setMouseTracking(True)
        combo.view().installEventFilter(self)
        combo.view().selectionModel().currentChanged.connect(
            lambda index, _previous, c=combo: self._on_combo_highlighted(index.row(), c),
        )
        combo.view().entered.connect(lambda index, c=combo: self._on_combo_highlighted(index.row(), c))
        self.favorites_table.setCellWidget(row, 1, combo)

    def _add_favorite_line_edit(self, row: int, source_widget: QLineEdit) -> None:
        line_edit = QLineEdit()
        line_edit.setText(source_widget.text())
        line_edit.setPlaceholderText(source_widget.placeholderText())
        line_edit.setEnabled(source_widget.isEnabled())
        line_edit.setStyleSheet(source_widget.styleSheet() or self.theme.ADDGAME_INPUT_STYLE)
        line_edit.textChanged.connect(source_widget.setText)
        line_edit.installEventFilter(self)
        self.favorites_table.setCellWidget(row, 1, line_edit)

    def init_virtual_keyboard(self):
        """Initialize virtual keyboard."""
        self.keyboard = VirtualKeyboard(self, theme=self.theme, button_width=50)
        self.keyboard.hide()
        self.keyboard.current_input_widget = None

    def show_virtual_keyboard(self, widget=None):
        """Show virtual keyboard for search or text input."""
        if not widget:
            widget = self.search_edit

        if not widget or not widget.isVisible():
            return

        self.keyboard.show_for_widget(widget)

    def register_gamepad_tooltip(self, widget: QWidget, text: str) -> None:
        """Register tooltip text for a focusable widget."""
        if text:
            self._gamepad_tooltip_map[widget] = text

    def _on_combo_highlighted(self, row: int, combo: QComboBox) -> None:
        view = combo.view()
        if not self.isVisible() or not combo.isVisible() or not view.isVisible():
            return
        index = view.model().index(row, 0)
        if not index.isValid():
            self.gamepad_tooltip.hide()
            return
        text = view.model().data(index, Qt.ItemDataRole.DisplayRole) or ''
        if not text:
            self.gamepad_tooltip.hide()
            return
        fm = view.fontMetrics()
        item_rect = view.visualRect(index)
        text_width = max(fm.horizontalAdvance(text), view.sizeHintForIndex(index).width())
        if text_width <= item_rect.intersected(view.viewport().rect()).width():
            self.show_gamepad_tooltip(show=False)
            return
        self.gamepad_tooltip.setText(text)
        self.gamepad_tooltip.setWordWrap(False)
        w = min(500, self.gamepad_tooltip.sizeHint().width())
        self.gamepad_tooltip.setWordWrap(True)
        h = min(300, self.gamepad_tooltip.heightForWidth(w))
        item_center_y = view.viewport().mapToGlobal(item_rect.center()).y()
        combo_right_x = combo.mapToGlobal(combo.rect().topRight()).x()
        pos = QPoint(combo_right_x + 4, item_center_y - h // 2)
        screen = combo.screen()
        if screen:
            ar = screen.availableGeometry().intersected(self.rect().translated(self.mapToGlobal(QPoint())))
            w, h = min(w, ar.width()), min(h, ar.height())
            if pos.x() + w > ar.right():
                pos.setX(combo.mapToGlobal(combo.rect().topLeft()).x() - w)
            if pos.x() < ar.left():
                pos.setX(ar.left())
            if pos.y() + h > ar.bottom():
                pos.setY(ar.bottom() - h)
            if pos.y() < ar.top():
                pos.setY(ar.top())
        self.gamepad_tooltip.hide()
        self.gamepad_tooltip.setFixedSize(w, h)
        self.gamepad_tooltip.move(self.mapFromGlobal(pos))
        self.gamepad_tooltip.setVisible(True)
        self.gamepad_tooltip.raise_()
        self.gamepad_tooltip_timer.start(max(2500, min(12000, 1500 + len(text) * 30)))

    def _open_wine_manager_from_combo(self, index: int, combo: QComboBox, key: str) -> None:
        if combo.itemData(index) != 'download_wine':
            return
        combo.setCurrentText(self.original_display_values.get(key, ''))
        show_proton_manager(
            self, self.portproton_path, input_manager=self.input_manager
        )

    def refresh_wine_combo(self) -> None:
        wine_key = 'PW_DEFAULT_WINE_USE' if self.user_conf else 'PW_WINE_USE'
        combo = self.advanced_widgets.get(wine_key)
        if not self.portproton_path or not isinstance(combo, QComboBox):
            return

        current_text = combo.currentText()
        self.dist_options = get_available_wine_options(
            self.portproton_path,
            '' if self.game_source == 'steam' else _('System WINE'),
            self.game_source == 'steam',
        )
        options = next(setting['options'] for setting in get_advanced_settings(
            disabled_text=_('disabled'),
            logical_core_options=self.logical_core_options,
            numa_nodes=self.numa_nodes,
            dist_options=self.dist_options,
            prefix_options=self.prefix_options,
        ) if setting['key'] == 'PW_WINE_USE')
        if self.user_conf:
            options = [_('Default')] + options
        combo.blockSignals(True)
        combo.clear()
        combo.addItems(options)
        if current_text and current_text not in options:
            combo.addItem(current_text)
        combo.insertSeparator(combo.count())
        combo.addItem(_('Download Wine/Proton...'), 'download_wine')
        combo.setCurrentIndex(combo.findText(current_text) if current_text else -1)
        combo.blockSignals(False)

    def _select_checkbox_row(self, widget: QCheckBox) -> bool:
        for (row, column), checkbox in self.value_widgets.items():
            if checkbox != widget:
                continue
            self.settings_table.setCurrentCell(row, column)
            self.settings_table.selectRow(row)
            return True
        return False

    def show_registered_gamepad_tooltip(self, widget: QWidget) -> bool:
        """Show registered tooltip for the provided widget."""
        text = self._gamepad_tooltip_map.get(widget, "")
        if not text:
            return False
        self.show_gamepad_tooltip(show=True, text=text, anchor_widget=widget)
        return True

    def _install_line_edit_event_filters(self) -> None:
        """Install event filter for all line edits in the dialog."""
        for line_edit in self.findChildren(QLineEdit):
            if line_edit.property("ppqt_ctx_menu_filter_installed"):
                continue
            line_edit.setProperty("ppqt_ctx_menu_filter_installed", True)
            line_edit.installEventFilter(self)

    def filter_settings(self, text):
        """Filter settings based on search text."""
        search_text = text.lower()
        for row in range(self.favorites_table.rowCount()):
            name_item = self.favorites_table.item(row, 0)
            desc_item = self.favorites_table.item(row, 2)
            should_show = False

            if name_item and search_text in (name_item.data(Qt.ItemDataRole.AccessibleTextRole) or name_item.text()).lower():
                should_show = True
            elif desc_item and search_text in desc_item.text().lower():
                should_show = True

            self.favorites_table.setRowHidden(row, not should_show)

        for row in range(self.settings_table.rowCount()):
            name_item = self.settings_table.item(row, 0)
            desc_item = self.settings_table.item(row, 2)
            should_show = False

            if name_item and search_text in (name_item.data(Qt.ItemDataRole.AccessibleTextRole) or name_item.text()).lower():
                should_show = True
            elif desc_item and search_text in desc_item.text().lower():
                should_show = True

            self.settings_table.setRowHidden(row, not should_show)

        for row in range(self.advanced_table.rowCount()):
            name_item = self.advanced_table.item(row, 0)
            desc_item = self.advanced_table.item(row, 2)
            should_show = False

            if name_item and search_text in (name_item.data(Qt.ItemDataRole.AccessibleTextRole) or name_item.text()).lower():
                should_show = True
            elif desc_item and search_text in desc_item.text().lower():
                should_show = True

            self.advanced_table.setRowHidden(row, not should_show)

        self._filter_mangohud_settings(search_text)
        self._filter_vkbasalt_settings(search_text)
        self._filter_reshade_settings(search_text)
        self._filter_gamescope_settings(search_text)
        if self.nvidia_form is not None:
            for key, widget in self.nvidia_widgets.items():
                label = self.nvidia_form.labelForField(widget)
                if isinstance(label, QLabel):
                    matches = search_text in f"{key} {label.text()}".lower()
                    self.nvidia_form.setRowVisible(widget, matches)

    def _connect_autosave(self) -> None:
        for widget in self.findChildren(QWidget):
            if widget.property("ppqt_autosave") or widget is self.search_edit:
                continue
            if isinstance(widget, QLineEdit):
                if isinstance(widget.parent(), QComboBox):
                    continue
                widget.textChanged.connect(self._schedule_save)
            elif isinstance(widget, QPlainTextEdit):
                widget.textChanged.connect(self._schedule_save)
            elif isinstance(widget, QComboBox):
                widget.currentTextChanged.connect(self._schedule_save)
            elif isinstance(widget, QCheckBox):
                widget.toggled.connect(self._schedule_save)
            elif isinstance(widget, QSlider):
                widget.valueChanged.connect(self._schedule_save)
            elif isinstance(widget, XkbHotkeyButton):
                widget.binding_changed.connect(self._schedule_save)
            elif isinstance(widget, QPushButton):
                widget.clicked.connect(self._schedule_save)
            else:
                continue
            widget.setProperty("ppqt_autosave", True)

    def _schedule_save(self) -> None:
        if not self.settings_loading:
            self.save_timer.start(0)

    def _on_save_error(self, error: QProcess.ProcessError) -> None:
        if error != QProcess.ProcessError.FailedToStart:
            return
        self.saving = False
        self.close_after_save = False
        self.clear_ppdb_button.setEnabled(True)
        logger.error("Failed to start settings save process: %s", cast(QProcess, self.sender()).errorString())
        QMessageBox.warning(self, _("Error"), _("Failed to apply changes. Check logs."))

    def _finish_save(self) -> None:
        for key, value in self.saved_values.items():
            if self.current_settings.get(key) == self.saved_current_settings.get(key):
                self.current_settings[key] = value
        self.original_values.update(self.saved_values)
        self.original_display_values.update(self.saved_display_values)
        self.mangohud_original_values.update(self.saved_values)
        self.vkbasalt_original_values.update(self.saved_values)
        self.reshade_original_values.update(self.saved_values)
        self.gamescope_original_values.update(self.saved_values)
        self.clear_ppdb_button.setEnabled(True)
        self.saving = False
        self.apply_changes()
        if self.close_after_save and not self.saving:
            self.close()

    def apply_changes(self):
        """Apply changes by collecting diffs from both main and advanced tabs."""
        if self.settings_loading or self.saving:
            return
        self.save_timer.stop()
        changes = []

        for key, orig_val in self.original_values.items():
            if key in self.blocked_keys:
                continue
            row = -1
            for r in range(self.settings_table.rowCount()):
                item0 = self.settings_table.item(r, 0)
                if item0 and item0.data(Qt.ItemDataRole.UserRole) == key:
                    row = r
                    break
            if row == -1:
                continue

            widget = self.value_widgets.get((row, 1))
            if isinstance(widget, QComboBox) and self.user_conf:
                new_val = str(widget.currentData() or '')
            elif isinstance(widget, QCheckBox):
                new_val = '1' if widget.isChecked() else '0'
            else:
                continue
            if new_val != orig_val:
                changes.append(f"{key}={new_val}")

        display_changes: dict[str, str] = {}
        for key, widget in self.advanced_widgets.items():
            orig_val = self.original_display_values.get(key, '')
            if isinstance(widget, QComboBox):
                if widget.currentData() == 'download_wine':
                    continue
                new_val = widget.currentText()
                if self.user_conf and new_val == _('Default'):
                    new_val = ''
                if key == 'PW_VULKAN_USE' and not widget.isEnabled():
                    continue
                if key == 'PW_PREFIX_NAME' and self.game_source == "steam":
                    continue
                if key in ('PW_PREFIX_NAME', 'PW_DEFAULT_PREFIX_NAME'):
                    new_val = re.sub(r"[ \t]", "_", new_val.strip()).upper()

                if new_val == orig_val:
                    continue
                display_changes[key] = new_val
                if key in self.value_mapping and 'forward' in self.value_mapping[key]:
                    value_map = self.value_mapping[key]['forward']
                    new_val = value_map.get(new_val, new_val)

                if key in ('PW_WINE_USE', 'PW_DEFAULT_WINE_USE') and new_val == _('System WINE'):
                    new_val = 'USE_SYSTEM_WINE'

                if new_val.lower() == _('disabled').lower():
                    new_val = 'disabled'

                changes.append(f"{key}={new_val}")

            elif isinstance(widget, QLineEdit):
                new_val = widget.text().strip()
                if key == 'PW_RUN_AFTER_EXE':
                    new_val = self._resolve_run_after_exe_path(new_val)
                if new_val != orig_val:
                    display_changes[key] = new_val
                    changes.append(f"{key}={new_val}")
            else:
                continue

        changes.extend(self._collect_nvidia_changes())

        mangohud_changes = self._collect_mangohud_changes()
        gamescope_changes = []
        if self.gamescope_available:
            gamescope_changes = self._collect_gamescope_changes()
        vkbasalt_changes = self._collect_vkbasalt_changes()
        reshade_changes = self._collect_reshade_changes()
        if self.user_conf:
            if self.current_settings.get('PW_MANGOHUD') != '1':
                mangohud_changes = [
                    change for change in mangohud_changes
                    if change.startswith(('PW_MANGOHUD=', 'PW_MANGOHUD_USER_CONF='))
                ]
            if self.current_settings.get('PW_VKBASALT') != '1':
                vkbasalt_changes = [
                    change for change in vkbasalt_changes
                    if change.startswith(('PW_VKBASALT=', 'PW_VKBASALT_USER_CONF='))
                ]
            if self.current_settings.get('PW_GAMESCOPE') != '1':
                gamescope_changes = [
                    change for change in gamescope_changes
                    if change.startswith('PW_GAMESCOPE=')
                ]
            if self.current_settings.get('PW_USE_RESHADE') != '1':
                reshade_changes = [
                    change for change in reshade_changes
                    if change.startswith('PW_USE_RESHADE=')
                ]
        specialized_changes = (
            mangohud_changes + vkbasalt_changes + reshade_changes + gamescope_changes
        )
        if self.user_conf:
            defaults = ('', '0', '0.00', 'Home')
            specialized_changes = [
                change for change in specialized_changes
                if change.split('=', 1)[0] in self.original_values
                or change.startswith('PW_USE_RESHADE=')
                or change.split('=', 1)[1] not in defaults
            ]
        changes.extend(specialized_changes)

        # Check if PW_GAMESCOPE toggle changes are already in the list
        has_gamescope_toggle = any(change.startswith("PW_GAMESCOPE=") for change in gamescope_changes)

        if gamescope_changes and not has_gamescope_toggle:
            changes = [change for change in changes if not change.startswith("PW_GAMESCOPE=")]
            changes.append("PW_GAMESCOPE=1")

        has_mangohud_config_change = any(change.startswith("MANGOHUD_CONFIG=") for change in changes)
        if ((self.user_conf or self.game_source == 'native') and 'PW_MANGOHUD=1' in changes
                and self.current_settings.get('PW_MANGOHUD_USER_CONF') != '1'
                and not self.current_settings.get('MANGOHUD_CONFIG') and not has_mangohud_config_change):
            default_config = self._get_default_mangohud_config()
            if default_config:
                changes.append(f"MANGOHUD_CONFIG={default_config}")
                logger.info("Added MANGOHUD_CONFIG from var file: %s", default_config)

        if not changes:
            return

        if self.game_source == "native":
            try:
                values = dict(change.split('=', 1) for change in changes)
                save_native_settings(cast(str, self.exe_path), values)
            except Exception as error:
                logger.warning("Cannot save native settings: %s", error)
                QMessageBox.warning(self, _("Error"), str(error))
                return
            self.load_current_settings()
            return

        self.saving = True
        self.clear_ppdb_button.setEnabled(False)
        self.saved_current_settings = self.current_settings.copy()
        self.saved_values = dict(change.split('=', 1) for change in changes)
        self.saved_display_values = display_changes
        if self.user_conf:
            self.user_conf_changes = changes
            self.close_after_user_conf_changes = True
            self._apply_next_user_conf_change()
            return

        self.save_process = QProcess(self)
        process = self.save_process
        process.finished.connect(self.on_edit_db_finished)
        process.errorOccurred.connect(self._on_save_error)
        process_args = ["cli", "--edit-db", self.exe_path] + changes
        args = self._get_process_args(process_args)
        process.start(args[0], args[1:])

    def _apply_next_user_conf_change(self) -> None:
        if not self.user_conf_changes:
            if self.close_after_user_conf_changes:
                self._finish_save()
            else:
                self.saving = False
                self.load_current_settings()
            return

        key, value = self.user_conf_changes.pop(0).split('=', 1)
        action = "--set-user-conf" if value else "--delete-user-conf"
        command = ["cli", action, key]
        if value:
            command.append(value)
        self.user_conf_process = QProcess(self)
        self.user_conf_process.finished.connect(self._on_user_conf_change_finished)
        self.user_conf_process.errorOccurred.connect(self._on_save_error)
        args = self._get_process_args(command)
        self.user_conf_process.start(args[0], args[1:])

    def _on_user_conf_change_finished(self, exit_code, exit_status) -> None:
        if exit_code != 0 or exit_status != QProcess.ExitStatus.NormalExit:
            self.saving = False
            self.close_after_save = False
            self.clear_ppdb_button.setEnabled(True)
            error_output = bytes(self.user_conf_process.readAllStandardError().data()).decode(
                'utf-8', 'ignore'
            )
            QMessageBox.warning(self, _("Error"), _("Failed to apply changes. Check logs."))
            logger.error("Failed to update user.conf: %s", error_output)
            return
        self.user_conf_process.deleteLater()
        self._apply_next_user_conf_change()

    def on_edit_db_finished(self, exit_code, exit_status):
        """Handle --edit-db output."""
        process = cast(QProcess, self.sender())
        process.deleteLater()
        if exit_code != 0 or exit_status != QProcess.ExitStatus.NormalExit:
            self.saving = False
            self.close_after_save = False
            self.clear_ppdb_button.setEnabled(True)
            error_output = bytes(process.readAllStandardError().data()).decode('utf-8', 'ignore')
            QMessageBox.warning(self, _("Error"), _("Failed to apply changes. Check logs."))
            logger.error(f"Failed to apply changes: {error_output}")
        else:
            if self.saved_values.get('PW_MANGOHUD') == '1' and 'MANGOHUD_CONFIG' not in self.saved_values:
                output = bytes(process.readAllStandardOutput().data()).decode('utf-8', 'replace')
                for line in output.splitlines():
                    key, _separator, value = line.partition('=')
                    if key != 'MANGOHUD_CONFIG' or not value:
                        continue
                    if not self._build_mangohud_config():
                        self._apply_mangohud_config_to_widgets(value, '')
                        value = self._build_mangohud_config()
                    self.saved_values[key] = value
                    break
            self._finish_save()

    def closeEvent(self, event):
        if hasattr(self, 'save_timer'):
            self.apply_changes()
            if self.saving:
                self.close_after_save = True
                event.ignore()
                return
        app = QApplication.instance()
        if isinstance(app, QApplication):
            app.removeEventFilter(self)
        if hasattr(self, 'keyboard') and self.keyboard.isVisible():
            self.keyboard.hide()
        if self.input_manager:
            self.input_manager.disable_settings_mode()
        super().closeEvent(event)

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if (
            isinstance(event, QKeyEvent)
            and isinstance(obj, QWidget)
            and self._handle_reshade_key_button_event(obj, event)
        ):
            return True
        if isinstance(obj, XkbHotkeyButton) and obj.capturing and isinstance(event, QKeyEvent):
            return False
        if (
            event.type() == QEvent.Type.KeyPress
            and self.isVisible()
            and QApplication.activeWindow() is self
        ):
            focused_widget = QApplication.focusWidget()
            if focused_widget is None or focused_widget.window() is self:
                text_input = isinstance(
                    focused_widget,
                    (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox, QComboBox),
                )
                if focused_widget is not self.search_edit and not text_input:
                    key_event = cast(QKeyEvent, event)
                    modifiers = (
                        Qt.KeyboardModifier.ControlModifier
                        | Qt.KeyboardModifier.AltModifier
                        | Qt.KeyboardModifier.MetaModifier
                    )
                    if not key_event.modifiers() & modifiers:
                        if key_event.key() == Qt.Key.Key_Backspace:
                            search_text = self.search_edit.text()
                            if search_text:
                                self.search_edit.setText(search_text[:-1])
                            return True
                        if key_event.text() and key_event.text().isprintable():
                            self.search_edit.setText(self.search_edit.text() + key_event.text())
                            return True

        if isinstance(obj, QAbstractItemView) and event.type() == QEvent.Type.Show:
            combo = obj.window().parentWidget()
            if isinstance(combo, QComboBox):
                self._on_combo_highlighted(obj.currentIndex().row(), combo)
            return False

        if isinstance(obj, QAbstractItemView) and event.type() == QEvent.Type.Hide:
            self.show_gamepad_tooltip(show=False)
            return False

        if event.type() == QEvent.Type.MouseButtonPress and obj.property("ppqt_settings_values"):
            cast(QTableWidget, obj.parent()).clearFocus()
            return False

        if event.type() == QEvent.Type.Paint and obj.property("ppqt_settings_values"):
            table = cast(QTableWidget, obj.parent())
            for row in range(table.rowCount()):
                item = table.item(row, 0)
                if item is None:
                    continue
                widget = table.cellWidget(row, 0)
                if widget is not None and not isinstance(widget, QLabel):
                    continue
                text = item.data(Qt.ItemDataRole.AccessibleTextRole)
                if text is None:
                    text = item.text()
                    item.setData(Qt.ItemDataRole.AccessibleTextRole, text)
                    item.setText("")
                label = cast(QLabel | None, table.cellWidget(row, 0))
                if label is None:
                    label = QLabel()
                    label.setTextFormat(Qt.TextFormat.RichText)
                    label.setWordWrap(True)
                    label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                    table.setCellWidget(row, 0, label)
                    label.setAutoFillBackground(False)
                    label.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
                selected = row == table.currentRow()
                palette = table.palette()
                if selected:
                    palette.setColor(QPalette.ColorRole.Text, QColor(self.theme.color_text_accent_hover))
                    palette.setColor(QPalette.ColorRole.Window, QColor(self.theme.color_accent))
                elif item.data(Qt.ItemDataRole.ForegroundRole) is not None:
                    palette.setBrush(QPalette.ColorRole.Text, item.foreground())
                label.setAutoFillBackground(selected)
                label.setPalette(palette)
                if label.foregroundRole() != QPalette.ColorRole.Text:
                    label.setForegroundRole(QPalette.ColorRole.Text)
                name, separator, description = text.partition("\n")
                formatted_text = escape(name)
                if separator:
                    description_style = (
                        self.theme.SETTINGS_SELECTED_DESCRIPTION_HTML if selected
                        else self.theme.SETTINGS_DESCRIPTION_HTML
                    )
                    formatted_text += "<br>" + description_style.format(
                        description=escape(description).replace("\n", "<br>"),
                    )
                if selected:
                    formatted_text = self.theme.SETTINGS_SELECTED_TEXT_HTML.format(text=formatted_text)
                if label.text() != formatted_text:
                    label.setText(formatted_text)
                width = max(1, table.columnWidth(0))
                height_key = [width, formatted_text, label.font().toString()]
                if label.property("ppqt_height_key") != height_key:
                    height = label.heightForWidth(width) + table.fontMetrics().height()
                    label.setProperty("ppqt_height_key", height_key)
                    table.setRowHeight(row, height)
            for row in range(table.rowCount()):
                widget = table.cellWidget(row, 1)
                if widget is None:
                    continue
                rect = table.visualRect(table.model().index(row, 1))
                height = widget.sizeHint().height()
                widget.setFixedHeight(height)
                widget.setGeometry(
                    rect.left(), rect.top() + (rect.height() - height) // 2,
                    rect.width(), height,
                )
            return False

        action_buttons = (
            getattr(self, "cancel_button", None),
            getattr(self, "open_ppdb_button", None),
            getattr(self, "clear_ppdb_button", None),
        )
        if obj in action_buttons:
            if event.type() in (
                QEvent.Type.Enter,
                QEvent.Type.FocusIn,
                QEvent.Type.MouseButtonPress,
            ):
                self.show_gamepad_tooltip(show=False)

        if isinstance(obj, QLineEdit) and event.type() == QEvent.Type.ContextMenu:
            context_event = cast(QContextMenuEvent, event)
            from portprotonqt.context_menu_manager import show_themed_line_edit_context_menu

            show_themed_line_edit_context_menu(obj, context_event.globalPos(), self.theme)
            return True

        if isinstance(obj, QCheckBox) and obj in self._gamepad_tooltip_map:
            if event.type() in (QEvent.Type.Enter, QEvent.Type.FocusIn):
                self.show_registered_gamepad_tooltip(obj)
            elif event.type() in (QEvent.Type.Leave, QEvent.Type.FocusOut):
                focused_widget = QApplication.focusWidget()
                if focused_widget not in self._gamepad_tooltip_map:
                    self.show_gamepad_tooltip(show=False)

        if isinstance(obj, QCheckBox) and event.type() == QEvent.Type.FocusIn:
            self._select_checkbox_row(obj)

        return super().eventFilter(obj, event)

    def show_gamepad_tooltip(self, show=True, text="", anchor_widget=None, anchor_global_pos=None):
        """Show or hide the gamepad tooltip with the provided text."""
        if show and text:
            tooltip_x_offset = self.theme.settings_tooltip_offset_x
            tooltip_y_offset = self.theme.settings_tooltip_offset_y
            tooltip_timeout_ms = max(2500, min(12000, 1500 + len(text) * 30))
            self.gamepad_tooltip.setText(text)
            self.gamepad_tooltip.setFixedSize(500, 300)

            font_metrics = self.gamepad_tooltip.fontMetrics()
            max_width = 500

            text_rect = font_metrics.boundingRect(
                0, 0, max_width - 20, 1000,
                Qt.TextFlag.TextWordWrap | Qt.TextFlag.TextExpandTabs,
                text
            )

            required_width = min(max_width, text_rect.width() + 25)
            required_height = min(300, text_rect.height() + 25)

            def _show_tooltip_at(anchor_pos):
                x = anchor_pos.x() + tooltip_x_offset
                y_below = anchor_pos.y() + tooltip_y_offset
                y = y_below

                screen = QGuiApplication.screenAt(anchor_pos) or QGuiApplication.primaryScreen()
                if screen:
                    available_rect = screen.availableGeometry()
                    y_above = anchor_pos.y() - required_height - tooltip_y_offset
                    fits_below = y_below + required_height <= available_rect.bottom()
                    fits_above = y_above >= available_rect.top()
                    if not fits_below and fits_above:
                        y = y_above

                    if x + required_width > available_rect.right():
                        x = max(available_rect.left(), available_rect.right() - required_width)
                    if x < available_rect.left():
                        x = available_rect.left()
                    if y + required_height > available_rect.bottom():
                        y = max(available_rect.top(), available_rect.bottom() - required_height)
                    if y < available_rect.top():
                        y = available_rect.top()

                self.gamepad_tooltip.setFixedSize(required_width, required_height)
                self.gamepad_tooltip.move(self.mapFromGlobal(QPoint(x, y)))
                self.gamepad_tooltip.setVisible(True)
                self.gamepad_tooltip.raise_()
                self.gamepad_tooltip_timer.start(tooltip_timeout_ms)

            if anchor_global_pos is not None:
                _show_tooltip_at(anchor_global_pos)
                return

            if anchor_widget and anchor_widget.isVisible():
                widget_rect = anchor_widget.rect()
                _show_tooltip_at(anchor_widget.mapToGlobal(widget_rect.bottomLeft()))
                return

            current_table = self._get_current_settings_table()
            if current_table and current_table.currentRow() >= 0 and current_table.currentColumn() >= 0:
                row = current_table.currentRow()
                col = current_table.currentColumn()
                item_rect = current_table.visualRect(current_table.model().index(row, col))
                _show_tooltip_at(current_table.mapToGlobal(item_rect.bottomLeft()))
            else:
                self.gamepad_tooltip_timer.stop()
                self.gamepad_tooltip.setVisible(False)
        else:
            self.gamepad_tooltip_timer.stop()
            self.gamepad_tooltip.setVisible(False)

    def hideEvent(self, event: QHideEvent) -> None:
        self.show_gamepad_tooltip(show=False)
        super().hideEvent(event)

    def reject(self):
        if hasattr(self, 'save_timer'):
            self.apply_changes()
            if self.saving:
                self.close_after_save = True
                return
        if hasattr(self, 'keyboard') and self.keyboard.isVisible():
            self.keyboard.hide()
        self.gamepad_tooltip.setVisible(False)
        if self.input_manager:
            self.input_manager.disable_settings_mode()
        super().reject()

    def accept(self):
        if hasattr(self, 'keyboard') and self.keyboard.isVisible():
            self.keyboard.hide()
        self.gamepad_tooltip.setVisible(False)
        if self.input_manager:
            self.input_manager.disable_settings_mode()
        super().accept()
