"""Tests for searching MangoHud, vkBasalt, and Gamescope settings."""

import subprocess
from unittest.mock import MagicMock
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from PySide6.QtCore import QByteArray, QEvent, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QKeyEvent
from PySide6.QtNetwork import QNetworkReply
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QBoxLayout,
    QCheckBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QDialog,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from portprotonqt.custom_widgets import CustomComboBox, XkbHotkeyButton
from portprotonqt.tabs.settings_tab import SettingsButtonsLayout
from portprotonqt.dialogs.settings_gamescope import (
    GAMESCOPE_TOGGLE_CATEGORIES,
    GAMESCOPE_TOGGLE_DESCRIPTIONS,
    GamescopeSettingsMixin,
)
from portprotonqt.dialogs.settings_mangohud import (
    MANGOHUD_TOGGLE_CATEGORIES,
    MANGOHUD_TOGGLE_SPECS,
    MANGOHUD_TOGGLE_DESCRIPTIONS,
    MangoHudSettingsMixin,
)
from portprotonqt.dialogs.settings_reshade import ReShadeSettingsMixin
from portprotonqt.dialogs.settings_vkbasalt import VkBasaltSettingsMixin


_application = QApplication.instance() or QApplication([])


@pytest.mark.parametrize("key", ["LAUNCH_PARAMETERS", "PW_RUN_AFTER_EXE"])
def test_ppdb_settings_display_decodes_escaping(monkeypatch: pytest.MonkeyPatch, key: str) -> None:
    from PySide6.QtCore import QProcess
    from portprotonqt.dialogs import settings_dialog as module

    monkeypatch.setattr(module, "_get_numa_nodes", lambda: [])
    dialog = MagicMock(user_conf=False, game_source="local", plugins_ver=None)
    dialog.toggle_settings = {}
    dialog.lg_dist_aliases = {}
    saved = r'\"Z:\\\\My Game\\\\game.exe\" \$HOME \`literal\`'
    dialog.sender.return_value.readAllStandardOutput.return_value = QByteArray(f"{key}={saved}".encode())

    module.ExeSettingsDialog.on_show_ppdb_finished(dialog, 0, QProcess.ExitStatus.NormalExit)

    assert dialog.current_settings[key] == r'"Z:\My Game\game.exe" $HOME `literal`'


@pytest.mark.parametrize("available", [False, True])
@pytest.mark.parametrize("user_conf", [False, True])
def test_nvidia_settings_load(
    monkeypatch: pytest.MonkeyPatch, available: bool, user_conf: bool,
) -> None:
    from PySide6.QtCore import QProcess
    from PySide6.QtWidgets import QTabWidget
    from portprotonqt.dialogs import settings_dialog as module
    from portprotonqt.theme_manager import ThemeWrapper, load_theme

    monkeypatch.setattr(module, "_get_numa_nodes", lambda: [])
    dialog = MagicMock(user_conf=user_conf, game_source="local", plugins_ver=None)
    dialog.toggle_settings = {}
    dialog.lg_dist_aliases = {}
    dialog.theme = ThemeWrapper(load_theme("standart"))
    dialog.tab_widget = QTabWidget()
    dialog.nvidia_form = None
    dialog.nvidia_widgets = {}
    dialog._nvidia_settings = module.ExeSettingsDialog._nvidia_settings
    dialog._populate_nvidia.side_effect = lambda exists: module.ExeSettingsDialog._populate_nvidia(dialog, exists)
    key = "DXVK_NVAPI_DRS_SETTINGS"
    sr_preset = "NGX_DLSS_SR_OVERRIDE_RENDER_PRESET_SELECTION"
    value = f"NGX_DLSS_FG_OVERRIDE=on,{sr_preset}=render_preset_k"
    output = (
        f'{key}="{value}"\nDXVK_NVAPI_VKREFLEX="1"\n'
        'PROTON_DLSS_UPGRADE="310.5.3"\nPROTON_NVIDIA_NVCUDA="1"\nPROTON_NVIDIA_NVML="0"\n'
    )
    if available:
        output += "PPQT_HAS_NVIDIA_GPU=1\n"
    dialog.sender.return_value.readAllStandardOutput.return_value = QByteArray(output.encode())

    module.ExeSettingsDialog.on_show_ppdb_finished(dialog, 0, QProcess.ExitStatus.NormalExit)

    assert dialog.tab_widget.count() == int(available)
    if not available:
        assert not dialog.nvidia_widgets
        return
    assert dialog.tab_widget.tabText(0) == "NVIDIA"
    assert dialog.current_settings[key] == value
    assert dialog.nvidia_widgets[sr_preset].currentData() == "RENDER_PRESET_K"
    assert dialog.nvidia_widgets["NGX_DLSS_RR_OVERRIDE_RENDER_PRESET_SELECTION"].findData("RENDER_PRESET_K") == -1
    assert dialog.nvidia_widgets["NGX_DLSS_FG_OVERRIDE_RENDER_PRESET_SELECTION"].findData("RENDER_PRESET_B") >= 0
    assert dialog.nvidia_widgets["PROTON_DLSS_UPGRADE"].currentData() == "310.5.3"
    assert dialog.nvidia_widgets["DXVK_NVAPI_VKREFLEX"].currentData() == "1"
    assert dialog.nvidia_widgets["PROTON_NVIDIA_NVCUDA"].currentData() == "1"
    assert dialog.nvidia_widgets["PROTON_NVIDIA_NVML"].currentData() == "0"


@pytest.mark.parametrize("machine, blocked", [("aarch64", True), ("arm64", True), ("x86_64", False)])
@pytest.mark.parametrize("user_conf", [False, True])
def test_bundled_dxvk_vkd3d_setting_is_locked_on_arm64(
    monkeypatch: pytest.MonkeyPatch, machine: str, blocked: bool, user_conf: bool,
) -> None:
    from PySide6.QtCore import QProcess
    from portprotonqt.dialogs import settings_dialog as module

    key = "PW_USE_SUPPLIED_DXVK_VKD3D"
    monkeypatch.setattr(module.platform, "machine", lambda: machine)
    monkeypatch.setattr(module, "_get_numa_nodes", lambda: [])
    dialog = MagicMock(user_conf=user_conf, game_source="local", plugins_ver=None)
    dialog.toggle_settings = {key: "Bundled DXVK/VKD3D"}
    dialog.lg_dist_aliases = {}
    dialog.sender.return_value.readAllStandardOutput.return_value = QByteArray(f"{key}=0".encode())

    module.ExeSettingsDialog.on_show_ppdb_finished(dialog, 0, QProcess.ExitStatus.NormalExit)

    assert (key in dialog.blocked_keys) is blocked
    assert dialog.current_settings[key] == ("1" if blocked else "0")
    dialog.populate_table.assert_called_once_with()


@pytest.mark.parametrize("user_conf", [False, True])
def test_bundled_dxvk_locks_vulkan_backend_and_favorite(user_conf: bool) -> None:
    from PySide6.QtWidgets import QComboBox, QTableWidgetItem
    from portprotonqt.dialogs.settings_dialog import ExeSettingsDialog

    key = 'PW_VULKAN_USE'
    bundled = QComboBox() if user_conf else QCheckBox()
    backend = QComboBox()
    backend.addItem('Stable', '2')
    favorites = QTableWidget(1, 2)
    item = QTableWidgetItem()
    item.setData(Qt.ItemDataRole.UserRole, key)
    favorites.setItem(0, 0, item)
    favorite = QComboBox()
    favorites.setCellWidget(0, 1, favorite)
    dialog = MagicMock(game_source='local', favorites_table=favorites, blocked_keys=set())
    dialog.advanced_widgets = {key: backend}
    dialog._find_toggle_widget.return_value = bundled

    if isinstance(bundled, QComboBox):
        bundled.addItem('No', '0')
        bundled.addItem('Yes', '1')
        bundled.setCurrentIndex(1)
    else:
        bundled.setChecked(True)
    ExeSettingsDialog._update_vulkan_backend_enabled(dialog)
    assert not backend.isEnabled()
    assert not favorite.isEnabled()

    if isinstance(bundled, QComboBox):
        bundled.setCurrentIndex(0)
    else:
        bundled.setChecked(False)
    ExeSettingsDialog._update_vulkan_backend_enabled(dialog)
    assert backend.isEnabled()
    assert favorite.isEnabled()
    assert backend.currentData() == '2'


@pytest.mark.parametrize("machine", ["aarch64", "arm64", "x86_64"])
def test_wine_options_exclude_lg_on_arm64(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, machine: str,
) -> None:
    from portprotonqt import config, settings_manager, steam_api

    (tmp_path / "var").write_text(
        'export PW_PROTON_LG_VER="PROTON_LG_10-30"\nexport PW_WINE_LG_VER="WINE_LG_11-10"\n',
        encoding="utf-8",
    )
    dist = tmp_path / "data" / "dist"
    installed_lg = "Proton-LG-9-1"
    compatible = "GE-Proton-aarch64"
    (dist / installed_lg).mkdir(parents=True)
    (dist / compatible).mkdir()
    steam_lg = str(tmp_path / "steam" / "WINE_LG_9-1")
    monkeypatch.setattr(settings_manager.platform, "machine", lambda: machine)
    monkeypatch.setattr(config, "get_portproton_scripts_path", lambda: str(tmp_path))
    monkeypatch.setattr(steam_api, "get_steam_proton_versions", lambda: [steam_lg])

    options = settings_manager.get_available_wine_options(str(tmp_path), include_lg_aliases=True)

    expected = {compatible}
    if machine == "x86_64":
        expected.update({installed_lg, steam_lg, "PROTON_LG", "WINE_LG", "PROTON_LG_10-30", "WINE_LG_11-10"})
    assert set(options) == expected


@pytest.mark.parametrize("machine", ["aarch64", "arm64", "x86_64"])
def test_fex_presets_are_available_on_arm64(monkeypatch: pytest.MonkeyPatch, machine: str) -> None:
    from portprotonqt import settings_manager

    monkeypatch.setattr(settings_manager.platform, "machine", lambda: machine)
    options = settings_manager.get_advanced_settings("disabled", logical_core_options=["1"], locale_options=[])
    preset = next((option for option in options if option["key"] == "PW_FEX_PRESET"), None)
    if machine == "x86_64":
        assert preset is None
        return

    assert preset is not None
    assert preset["default"] == "STOCK"
    assert list(preset["_value_map"].values()) == [
        "STOCK", "STABILITY", "COMPATIBILITY", "INTERMEDIATE", "PERFORMANCE",
        "PERFORMANCE_TSO", "EXTREME", "EXTREME_TSO", "EXTREME_GN", "DENUVO",
    ]


def test_reshade_renodx_catalog_keeps_saved_selection() -> None:
    url = "https://example.github.io/renodx/game.addon64"
    combo = CustomComboBox()
    combo.addItem("game.addon64", url)
    reply = SimpleNamespace(
        deleteLater=lambda: None,
        error=lambda: QNetworkReply.NetworkError.NoError,
        readAll=lambda: QByteArray(f"| Game Title | Author | [Snapshot]({url}) |".encode()),
    )

    settings = SimpleNamespace(reshade_renodx_combo=combo)
    ReShadeSettingsMixin._renodx_catalog_finished(
        cast(ReShadeSettingsMixin, settings), cast(QNetworkReply, reply)
    )
    assert combo.currentData() == url
    assert combo.currentText() == "Game Title"


def test_settings_dialog_search_accepts_typing_without_search_focus() -> None:
    from portprotonqt.dialogs.settings_dialog import ExeSettingsDialog

    dialog = ExeSettingsDialog.__new__(ExeSettingsDialog)
    QDialog.__init__(dialog)
    dialog.search_edit = QLineEdit(dialog)
    dialog.vkbasalt_toggle_key_button = None
    dialog._gamepad_tooltip_map = {}
    dialog.input_manager = None
    dialog.gamepad_tooltip = QLabel(dialog)
    dialog.gamepad_tooltip_timer = QTimer(dialog)
    button = QPushButton(dialog)
    other_input = QLineEdit(dialog)
    dialog.search_edit.show()
    button.show()
    other_input.show()
    dialog.setModal(True)
    dialog.show()
    QApplication.processEvents()
    _application.installEventFilter(dialog)

    try:
        button.setFocus()
        QTest.keyClicks(button, "fps")
        assert dialog.search_edit.text() == "fps"
        assert QApplication.focusWidget() is button

        QTest.keyClick(button, Qt.Key.Key_Backspace)
        assert dialog.search_edit.text() == "fp"
        QTest.keyClick(button, Qt.Key.Key_Backspace)
        QTest.keyClick(button, Qt.Key.Key_Backspace)
        assert dialog.search_edit.text() == ""
        QTest.keyClick(button, Qt.Key.Key_Backspace)
        assert dialog.search_edit.text() == ""
        assert dialog.isVisible()

        other_input.setFocus()
        QTest.keyClicks(other_input, "text")
        assert other_input.text() == "text"
        assert dialog.search_edit.text() == ""
    finally:
        _application.removeEventFilter(dialog)
        dialog.close()
        dialog.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.mark.parametrize(('tool', 'expected'), [('mangohud', 'Shift_R+comma'), ('vkbasalt', 'comma')])
def test_settings_capture_native_hotkeys_without_typing_in_search(tool: str, expected: str) -> None:
    from portprotonqt.dialogs.settings_dialog import ExeSettingsDialog

    dialog = ExeSettingsDialog.__new__(ExeSettingsDialog)
    QDialog.__init__(dialog)
    dialog.init_mangohud_state()
    dialog.init_vkbasalt_state()
    dialog.theme = SimpleNamespace(
        QGROUP_BOX_STYLE='', ACTION_BUTTON_STYLE='', exeSettingsGroupBoxBlockSpacing=0,
        exeSettingsGroupBoxElementVerticalSpacing=0, exeSettingsGroupBoxElementHorizontalSpacing=0,
    )
    dialog.current_settings = {}
    dialog.settings_loading = False
    dialog.save_timer = QTimer(dialog)
    dialog.search_edit = QLineEdit(dialog)
    layout = QVBoxLayout(dialog)
    layout.addWidget(dialog.search_edit)
    if tool == 'mangohud':
        dialog._add_mangohud_hotkeys_group(layout)
        button = dialog.mangohud_widgets['toggle_hud']
    else:
        dialog._add_vkbasalt_actions_group(layout)
        button = dialog.vkbasalt_toggle_key_button
    assert isinstance(button, XkbHotkeyButton)
    dialog._connect_autosave()
    dialog.show()
    QApplication.processEvents()
    _application.installEventFilter(dialog)

    try:
        button.click()
        assert not dialog.save_timer.isActive()
        if tool == 'mangohud':
            QApplication.sendEvent(button, QKeyEvent(
                QEvent.Type.KeyPress, Qt.Key.Key_Shift, Qt.KeyboardModifier.ShiftModifier, 62, 0xFFE2, 0,
            ))
        for kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            QApplication.sendEvent(button, QKeyEvent(kind, Qt.Key.Key_Comma, Qt.KeyboardModifier.NoModifier,
                                                     59, 0x2C, 0, ','))
        assert button.binding == expected
        assert dialog.search_edit.text() == ''
        assert dialog.save_timer.isActive()
        if tool == 'vkbasalt':
            assert dialog.current_settings['PW_VKBASALT_TOOGLE_KEY'] == expected
        button.click()
        dialog.search_edit.setFocus()
        assert not button.capturing
        assert button.binding == expected
    finally:
        _application.removeEventFilter(dialog)
        dialog.save_timer.stop()
        dialog.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_mangohud_hotkey_config_round_trip() -> None:
    from portprotonqt.dialogs.settings_mangohud import MANGOHUD_HOTKEY_SPECS

    settings = MangoHudSettingsMixin()
    spec = MANGOHUD_HOTKEY_SPECS[0]
    button = XkbHotkeyButton(str, combinations=True)
    settings.mangohud_widgets = {spec['key']: button}
    parsed, raw = settings._parse_mangohud_config('toggle_hud=Shift_R+F1,unknown_flag,upload_log=F3')
    assert raw == ['unknown_flag', 'upload_log=F3']
    settings._set_mangohud_value_widget(spec, parsed[spec['key']])
    assert button.binding == 'Shift_R+F1'
    assert settings._build_mangohud_value_token(spec) == 'toggle_hud=Shift_R+F1'
    settings._set_mangohud_value_widget(spec, None)
    assert settings._build_mangohud_value_token(spec) == ''


def test_mangohud_hotkeys_stay_hidden_during_search_with_gamepad() -> None:
    class Settings(MangoHudSettingsMixin):
        input_manager: SimpleNamespace
        search_edit: QLineEdit

    settings = Settings()
    settings.init_mangohud_state()
    settings.current_settings = {'PW_MANGOHUD': '1'}
    settings.input_manager = SimpleNamespace(gamepad=None)
    settings.mangohud_hotkeys_group = QGroupBox('Hotkeys')
    settings.search_edit = QLineEdit()

    settings._update_mangohud_hotkeys_visibility()
    assert not settings.mangohud_hotkeys_group.isHidden()
    settings.input_manager.gamepad = object()
    settings._update_mangohud_hotkeys_visibility()
    assert settings.mangohud_hotkeys_group.isHidden()
    settings._filter_mangohud_settings('hotkeys')
    assert settings.mangohud_hotkeys_group.isHidden()

    settings.input_manager.gamepad = None
    settings.search_edit.setText('not a matching search')
    settings._update_mangohud_hotkeys_visibility()
    assert settings.mangohud_hotkeys_group.isHidden()
    settings._filter_mangohud_settings('')
    assert not settings.mangohud_hotkeys_group.isHidden()
def test_reshade_collects_enable_exe_api_and_font() -> None:
    settings = ReShadeSettingsMixin()
    settings.current_settings = {
        "PW_USE_RESHADE": "1",
        "PW_RESHADE_SCREENSHOT_KEY": "44,0,0,0",
        "PW_RESHADE_OVERLAY_KEY": "36,0,0,0",
    }
    settings.original_values = {"PW_USE_RESHADE": "0"}
    settings.reshade_original_values = {
        "PW_RESHADE_EXE": "",
        "PW_RESHADE_API": "auto",
        "PW_RESHADE_FONT": "",
        "PW_RESHADE_SCREENSHOT_PATH": "",
        "PW_RESHADE_SCREENSHOT_KEY": "44,0,0,0",
        "PW_RESHADE_OVERLAY_KEY": "36,0,0,0",
    }
    settings.reshade_exe_edit = QLineEdit("/games/game.exe")
    settings.reshade_renodx_combo = CustomComboBox()
    settings.reshade_renodx_combo.addItem("Game", "https://example.github.io/renodx/game.addon64")
    settings.reshade_api_combo = CustomComboBox()
    settings.reshade_api_combo.addItems(["Auto", "Vulkan"])
    settings.reshade_api_combo.setCurrentText("Vulkan")
    settings.reshade_font_combo = CustomComboBox()
    settings.reshade_font_combo.addItem("DejaVu Sans", "DejaVu Sans")
    settings.reshade_screenshot_edit = QLineEdit("/screenshots")

    assert settings._collect_reshade_changes() == [
        "PW_USE_RESHADE=1",
        "PW_RESHADE_EXE=/games/game.exe",
        "PW_RESHADE_API=vulkan",
        "PW_RESHADE_RENODX=https://example.github.io/renodx/game.addon64",
        "PW_RESHADE_FONT=DejaVu Sans",
        "PW_RESHADE_SCREENSHOT_PATH=/screenshots",
    ]
    assert settings._reshade_virtual_key(
        Qt.Key.Key_Semicolon.value, Qt.KeyboardModifier.NoModifier
    ) == 186
    assert settings._reshade_virtual_key(
        Qt.Key.Key_1.value, Qt.KeyboardModifier.KeypadModifier
    ) == 97


def test_mangohud_search_ignores_unavailable_categories() -> None:
    settings = MangoHudSettingsMixin()
    settings.mangohud_category_groups = {}

    settings._filter_mangohud_settings("fps")


@pytest.mark.parametrize(('preset', 'expected'), [
    ('fps_only', {'fps_only'}),
    ('compact', {'hud_compact', 'frametime'}),
    ('rivatuner', {'gpu_text=GPU', 'gpu_stats', 'cpu_stats', 'fps', 'frame_timing'}),
])
def test_mangohud_preview_uses_loaded_ppdb_and_live_preset(
    monkeypatch: pytest.MonkeyPatch, preset: str, expected: set[str],
) -> None:
    from unittest.mock import Mock

    settings = MangoHudSettingsMixin()
    settings.init_mangohud_state()
    original = {'MANGOHUD_CONFIG': 'cpu_stats,fps', 'FPS_LIMIT': '60', 'PW_SCREEN_RESOLUTION': '1920x1080'}
    settings.current_settings = original.copy()
    settings.mangohud_toggle_widgets = {key: QCheckBox() for key, _ in MANGOHUD_TOGGLE_SPECS}
    settings.mangohud_fps_widgets = {'60': QCheckBox()}
    settings.mangohud_extra_edit = QPlainTextEdit()
    position = CustomComboBox()
    for corner in ('top-left', 'top-right'):
        position.addItem(corner, corner)
    settings.mangohud_widgets['position'] = position
    monkeypatch.setattr(settings, '_update_mangohud_toggle_buttons', Mock())
    preview = Mock()
    settings.mangohud_preview = preview
    settings.populate_mangohud()
    settings.start_mangohud_preview()

    config, system_layers = preview.start.call_args.args
    assert not system_layers
    assert {'cpu_stats', 'fps', 'fps_limit=60'} <= set(config.splitlines())
    settings.apply_mangohud_button_preset(preset)
    preview.schedule_update.assert_called_once()
    settings._refresh_mangohud_preview()

    (config,) = preview.update_config.call_args.args
    assert expected <= set(config.splitlines())
    if preset == 'fps_only':
        assert config == 'fps_only\n'
    if preset == 'compact':
        assert 'position=' not in config
    settings.mangohud_extra_edit.setPlainText('gpu_text=GPU,\n\n  cpu_text=CPU\nnetwork=eth0,eth1')
    config = settings._build_mangohud_config()
    assert config.endswith('gpu_text=GPU,cpu_text=CPU,network=eth0,eth1')
    assert '\n' not in config
    assert settings.current_settings == original


def test_mangohud_preview_expands_fps_only_when_metrics_are_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = MangoHudSettingsMixin()
    monkeypatch.setattr(settings, '_build_mangohud_config', lambda: 'fps_only,display_server,exec_name,time')
    assert set(settings._mangohud_config_file_text(preview=True).splitlines()) == {
        'fps', 'display_server', 'exec_name', 'time',
    }
    assert 'fps_only' in settings._mangohud_config_file_text().splitlines()
    monkeypatch.setattr(settings, '_build_mangohud_config', lambda: 'fps_only,text_outline,font_size=32')
    assert set(settings._mangohud_config_file_text(preview=True).splitlines()) == {
        'fps_only', 'text_outline', 'font_size=32',
    }


def test_mangohud_extra_editor_wraps_and_backspace_edits(monkeypatch: pytest.MonkeyPatch) -> None:
    from PySide6.QtGui import QTextCursor
    from portprotonqt.input_manager.keyboard import KEY_BACKSPACE, KeyboardInputMixin
    from portprotonqt.theme_manager import ThemeWrapper, load_theme

    class Settings(QWidget, MangoHudSettingsMixin):
        pass

    widget = Settings()
    widget.theme = ThemeWrapper(load_theme('standart'))
    widget._add_mangohud_extra_group(QVBoxLayout(widget))
    widget.resize(420, 240)
    widget.show()
    editor = widget.mangohud_extra_edit
    editor.setPlainText('gpu_text=GPU, cpu_text=CPU, ' * 12)
    editor.moveCursor(QTextCursor.MoveOperation.End)
    editor.setFocus()
    QApplication.processEvents()
    assert editor.document().firstBlock().layout().lineCount() > 1

    keyboard = KeyboardInputMixin()
    monkeypatch.setattr(keyboard, '_focused_widget', lambda: editor)
    assert not keyboard._handle_input_key_press(KEY_BACKSPACE, 0)
    original = editor.toPlainText()
    QTest.keyClick(editor, Qt.Key.Key_Backspace)
    assert editor.toPlainText() == original[:-1]
    assert widget.isVisible()
    widget.close()


def test_mangohud_preview_updates_private_config_and_stops_on_hide(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    from unittest.mock import Mock
    from PySide6.QtCore import QProcess, QTemporaryFile
    from portprotonqt.dialogs import settings_mangohud as module

    monkeypatch.setenv('MANGOHUD_CONFIGFILE', '/game/MangoHud.conf')
    monkeypatch.setenv('MANGOHUD_CONFIG', 'cpu_stats')
    monkeypatch.setattr(module, 'QTemporaryFile', lambda parent: QTemporaryFile(str(tmp_path / 'preview.XXXXXX'), parent))
    monkeypatch.setattr(module.MangoHudPreview, '_find_library', staticmethod(lambda _system: '/mock/libMangoHud.so'))
    parent = QWidget()
    parent.resize(300, 200)
    preview = module.MangoHudPreview(parent, 100, QSize(320, 160))
    settings = MangoHudSettingsMixin()
    settings.theme = SimpleNamespace(
        mangoHudPreviewSize=100, mangoHudPreviewHorizontalHeight=60, mangoHudPreviewRenderWidth=320,
    )
    settings.mangohud_preview = preview
    layout = settings.mangohud_tab_layout = QVBoxLayout(parent)
    button = QPushButton(parent)
    layout.addWidget(preview, alignment=Qt.AlignmentFlag.AlignTop)
    layout.addWidget(button, 1)
    preview.config_changed.connect(settings._layout_mangohud_preview)
    process = preview._renderer
    start = Mock()
    kill = Mock()
    monkeypatch.setattr(process, 'start', start)
    monkeypatch.setattr(process, 'kill', kill)

    parent.show()
    preview.start('fps_only\nposition=bottom-right\n', False)
    env = process.processEnvironment()
    config = Path(env.value('MANGOHUD_CONFIGFILE'))
    assert config.read_text() == 'fps_only\nposition=bottom-right\n'
    assert not env.contains('MANGOHUD_CONFIG')
    assert module.os.environ['MANGOHUD_CONFIGFILE'] == '/game/MangoHud.conf'
    layout.activate()
    assert preview.x() > button.geometry().right()
    assert parent.rect().contains(preview.geometry())
    preview.update_config('fps_only\nhorizontal\n')
    assert config.read_text() == 'fps_only\nhorizontal\n'
    layout.activate()
    assert preview.y() < button.y()
    assert preview.height() == 60
    preview.update_config('fps_only\nhorizontal=0\n')
    layout.activate()
    assert preview.x() > button.geometry().right()
    assert parent.rect().contains(preview.geometry())
    start.assert_called_once_with(module.sys.executable, [
        '-m', 'portprotonqt.dialogs.mangohud_preview_renderer', '/mock/libMangoHud.so',
        '320', '160',
    ])
    monkeypatch.setattr(process, 'state', lambda: QProcess.ProcessState.Running)
    preview.schedule_update()
    parent.hide()
    kill.assert_called_once()
    assert not config.exists()
    assert not preview.update_timer.isActive()


@pytest.mark.parametrize(('width', 'hud_size', 'expected'), [
    (500, QSize(90, 120), QSize(90, 120)),
    (500, QSize(300, 30), QSize(300, 30)),
    (120, QSize(300, 30), QSize(120, 12)),
])
def test_mangohud_preview_fits_visible_hud_instead_of_full_frame(
    monkeypatch: pytest.MonkeyPatch, width: int, hud_size: QSize, expected: QSize,
) -> None:
    from PySide6.QtCore import QTemporaryFile
    from portprotonqt.dialogs.settings_mangohud import MangoHudPreview

    parent = QWidget()
    preview = MangoHudPreview(parent, 160, QSize(320, 160))
    preview.resize(width, preview.height())
    preview._config = QTemporaryFile(preview)
    black, red = b'\x00\x00\x00', b'\xff\x00\x00'
    row = black * 10 + red * hud_size.width() + black * (310 - hud_size.width())
    frame = row * hud_size.height() + black * (320 * (160 - hud_size.height()))
    monkeypatch.setattr(preview._renderer, 'readAllStandardOutput', lambda: QByteArray(frame))

    viewport_size = preview.size()
    preview._read_frames()

    assert preview.size() == viewport_size
    image = preview.pixmap().toImage()
    assert image.size() == expected
    assert image.pixelColor(image.width() - 1, image.height() // 2).red() == 255
    preview.stop()


def test_mangohud_parser_recognizes_font_settings() -> None:
    settings = MangoHudSettingsMixin()

    parsed, raw_tokens = settings._parse_mangohud_config(
        "font_scale=1.25,font_size=28,font_file=/usr/share/fonts/test.ttf"
    )

    assert parsed["font_scale"] == "1.25"
    assert parsed["font_size"] == "28"
    assert parsed["font_file"] == "/usr/share/fonts/test.ttf"
    assert raw_tokens == []


@pytest.mark.parametrize("original_enabled", ["0", "1"])
@pytest.mark.parametrize("original_config", ["", "cpu_stats,font_size=28"])
def test_disabled_mangohud_preserves_config(
    monkeypatch: pytest.MonkeyPatch, original_enabled: str, original_config: str,
) -> None:
    monkeypatch.setenv("MANGOHUD", "1")
    settings = MangoHudSettingsMixin()
    settings.current_settings = {"PW_MANGOHUD": "0", "PW_MANGOHUD_USER_CONF": "1"}
    monkeypatch.setattr(settings, "original_values", {
        "PW_MANGOHUD": original_enabled, "PW_MANGOHUD_USER_CONF": "0",
    }, raising=False)
    settings.mangohud_original_values = {"MANGOHUD_CONFIG": original_config, "FPS_LIMIT": "60"}

    changes = settings._collect_mangohud_changes()

    expected = ["PW_MANGOHUD_USER_CONF=1"]
    if original_enabled == "1":
        expected.insert(0, "PW_MANGOHUD=0")
    assert changes == expected


def test_enabled_mangohud_collects_config_and_fps(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = MangoHudSettingsMixin()
    settings.current_settings = {"PW_MANGOHUD": "1"}
    monkeypatch.setattr(settings, "original_values", {"PW_MANGOHUD": "0"}, raising=False)
    settings.mangohud_original_values = {"MANGOHUD_CONFIG": "", "FPS_LIMIT": ""}
    checkbox = QCheckBox()
    checkbox.setChecked(True)
    settings.mangohud_fps_widgets = {"60": checkbox}
    monkeypatch.setattr(settings, "_build_mangohud_config", lambda: "fps_limit=60")

    assert settings._collect_mangohud_changes() == [
        "PW_MANGOHUD=1", "MANGOHUD_CONFIG=fps_limit=60", "FPS_LIMIT=60",
    ]


def test_mangohud_font_options_use_fc_list(monkeypatch: pytest.MonkeyPatch) -> None:
    output = (
        "Noto Sans Regular\t/usr/share/fonts/NotoSans.ttf\n"
        "Bitmap Regular\t/usr/share/fonts/misc.pcf.gz\n"
    )
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args, 0, output, ""),
    )

    assert MangoHudSettingsMixin()._get_mangohud_font_options() == [
        ("Noto Sans Regular", "/usr/share/fonts/NotoSans.ttf")
    ]


def test_gamescope_search_ignores_unavailable_categories() -> None:
    settings = GamescopeSettingsMixin()
    settings.gamescope_category_groups = {}

    settings._filter_gamescope_settings("fullscreen")


def test_vkbasalt_search_filters_and_moves_matching_shader_first() -> None:
    settings = VkBasaltSettingsMixin()
    settings.theme = SimpleNamespace(mangoHudSwitchesColumns=2)
    settings.current_settings = {"PW_VKBASALT": "1", "PW_VKBASALT_USER_CONF": "0"}
    settings.vkbasalt_tab = QWidget()
    settings.vkbasalt_actions_group = QGroupBox("Actions", settings.vkbasalt_tab)
    settings.vkbasalt_shaders_group = QGroupBox("Shaders", settings.vkbasalt_tab)
    shaders_layout = QGridLayout(settings.vkbasalt_shaders_group)
    settings.vkbasalt_shaders_layout = shaders_layout
    settings.vkbasalt_shader_widgets = {
        "Curves": QCheckBox("Curves"),
        "AdaptiveSharpen": QCheckBox("AdaptiveSharpen"),
    }
    for index, checkbox in enumerate(settings.vkbasalt_shader_widgets.values()):
        shaders_layout.addWidget(checkbox, 0, index * 2 + 1)

    settings._filter_vkbasalt_settings("adaptive")

    assert settings.vkbasalt_shader_widgets["Curves"].isHidden()
    matching = settings.vkbasalt_shader_widgets["AdaptiveSharpen"]
    assert not matching.isHidden()
    row, column, _row_span, _column_span = cast(
        tuple[int, int, int, int],
        shaders_layout.getItemPosition(shaders_layout.indexOf(matching)),
    )
    assert (row, column) == (0, 1)


def test_mangohud_search_uses_description_and_selects_category(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(MANGOHUD_TOGGLE_DESCRIPTIONS, "cpu_efficiency", "Frames/joule")
    monkeypatch.setitem(MANGOHUD_TOGGLE_DESCRIPTIONS, "gpu_efficiency", "Frames/joule")
    settings = MangoHudSettingsMixin()
    settings.theme = SimpleNamespace(mangoHudSwitchesColumns=2)
    settings._update_mangohud_category_stack_height = lambda: None
    settings.current_settings = {"PW_MANGOHUD": "1", "PW_MANGOHUD_USER_CONF": "0"}
    settings.mangohud_tab = QWidget()
    settings.mangohud_actions_group = QGroupBox("Actions", settings.mangohud_tab)
    settings.mangohud_toggle_group = QGroupBox("MangoHud switches", settings.mangohud_tab)
    settings.mangohud_category_combo = CustomComboBox()
    general_name = next(name for name, keys in MANGOHUD_TOGGLE_CATEGORIES.items() if "battery" in keys)
    cpu_gpu_name = next(name for name, keys in MANGOHUD_TOGGLE_CATEGORIES.items() if "cpu_efficiency" in keys)
    settings.mangohud_category_combo.addItems([general_name, cpu_gpu_name])
    general = QWidget()
    cpu_gpu = QWidget()
    battery = QCheckBox("Battery")
    efficiency = QCheckBox("CPU efficiency")
    gpu_efficiency = QCheckBox("GPU efficiency")
    QGridLayout(general).addWidget(battery)
    cpu_gpu_layout = QGridLayout(cpu_gpu)
    cpu_gpu_layout.addWidget(efficiency)
    cpu_gpu_layout.addWidget(gpu_efficiency)
    general.setParent(settings.mangohud_toggle_group)
    cpu_gpu.setParent(settings.mangohud_toggle_group)
    settings.mangohud_category_groups = {general_name: general, cpu_gpu_name: cpu_gpu}
    settings.mangohud_category_stack = QStackedWidget(settings.mangohud_toggle_group)
    settings.mangohud_category_stack.addWidget(general)
    settings.mangohud_category_stack.addWidget(cpu_gpu)
    settings.mangohud_toggle_widgets = {
        "battery": battery,
        "cpu_efficiency": efficiency,
        "gpu_efficiency": gpu_efficiency,
    }
    settings.mangohud_toggle_widget_keys = {
        battery: "battery",
        efficiency: "cpu_efficiency",
        gpu_efficiency: "gpu_efficiency",
    }

    settings._filter_mangohud_settings("frames/joule")
    assert settings.mangohud_category_combo.isHidden()
    assert battery.isHidden()
    assert not efficiency.isHidden()
    result_parent = efficiency.parentWidget()
    assert result_parent is not None
    result_layout = cast(QGridLayout, result_parent.layout())
    positions = set()
    for checkbox in (efficiency, gpu_efficiency):
        row, column, _row_span, _column_span = cast(
            tuple[int, int, int, int],
            result_layout.getItemPosition(result_layout.indexOf(checkbox)),
        )
        positions.add((row, column))
    assert positions == {(0, 1), (0, 3)}


def test_mangohud_search_prefers_hidden_over_arch_for_hid() -> None:
    settings = MangoHudSettingsMixin()
    settings.theme = SimpleNamespace(mangoHudSwitchesColumns=2)
    settings._update_mangohud_category_stack_height = lambda: None
    settings.current_settings = {"PW_MANGOHUD": "1", "PW_MANGOHUD_USER_CONF": "0"}
    settings.mangohud_tab = QWidget()
    settings.mangohud_actions_group = QGroupBox("Actions", settings.mangohud_tab)
    settings.mangohud_toggle_group = QGroupBox("MangoHud switches", settings.mangohud_tab)
    settings.mangohud_category_combo = CustomComboBox()
    keys = ("arch", "hide_fsr_sharpness", "no_display")
    category_names = [
        next(name for name, category_keys in MANGOHUD_TOGGLE_CATEGORIES.items() if key in category_keys)
        for key in keys
    ]
    settings.mangohud_category_combo.addItems(category_names)
    categories = {name: QWidget() for name in category_names}
    arch = QCheckBox("Arch")
    hide_fsr = QCheckBox("Hide FSR sharpness")
    hidden = QCheckBox("Hidden by default")
    for widget, checkbox in zip(categories.values(), (arch, hide_fsr, hidden), strict=True):
        QGridLayout(widget).addWidget(checkbox)
        widget.setParent(settings.mangohud_toggle_group)
    settings.mangohud_category_groups = categories
    settings.mangohud_category_stack = QStackedWidget(settings.mangohud_toggle_group)
    for widget in categories.values():
        settings.mangohud_category_stack.addWidget(widget)
    settings.mangohud_toggle_widgets = {
        "arch": arch,
        "hide_fsr_sharpness": hide_fsr,
        "no_display": hidden,
    }
    settings.mangohud_toggle_widget_keys = {
        arch: "arch",
        hide_fsr: "hide_fsr_sharpness",
        hidden: "no_display",
    }

    settings._filter_mangohud_settings("h")
    assert settings.mangohud_category_combo.isHidden()

    settings._filter_mangohud_settings("hid")
    assert arch.isHidden()
    assert not hide_fsr.isHidden()
    assert not hidden.isHidden()
    assert hide_fsr.parentWidget() is hidden.parentWidget()
    general_layout = cast(QGridLayout, categories[category_names[0]].layout())
    assert general_layout.rowCount() == 1
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    settings._filter_mangohud_settings("")
    assert arch.text() == "Arch"


def test_mangohud_stack_height_expands_after_filtered_results() -> None:
    settings = MangoHudSettingsMixin()
    settings.theme = SimpleNamespace(mangoHudSwitchesColumns=2)
    settings.current_settings = {"PW_MANGOHUD": "1", "PW_MANGOHUD_USER_CONF": "0"}
    settings.mangohud_tab = QWidget()
    settings.mangohud_actions_group = QGroupBox("Actions", settings.mangohud_tab)
    settings.mangohud_toggle_group = QGroupBox("MangoHud switches", settings.mangohud_tab)
    settings.mangohud_category_combo = CustomComboBox()
    general_name = next(name for name, category_keys in MANGOHUD_TOGGLE_CATEGORIES.items() if "arch" in category_keys)
    settings.mangohud_category_combo.addItem(general_name)
    page = QWidget()
    layout = QGridLayout(page)
    settings.mangohud_toggle_widgets = {}
    settings.mangohud_toggle_widget_keys = {}
    keys = [
        "arch", "battery", "battery_icon", "battery_time",
        "battery_watt", "exec_name", "time", "version",
    ]
    for row, key in enumerate(keys):
        checkbox = QCheckBox(f"Option {key}")
        layout.addWidget(checkbox, row, 0)
        settings.mangohud_toggle_widgets[key] = checkbox
        settings.mangohud_toggle_widget_keys[checkbox] = key
    settings.mangohud_category_groups = {general_name: page}
    page.setParent(settings.mangohud_toggle_group)
    settings.mangohud_category_stack = QStackedWidget()
    settings.mangohud_category_stack.addWidget(page)

    settings._filter_mangohud_settings("option arch")
    filtered_height = settings.mangohud_category_stack.maximumHeight()
    settings._filter_mangohud_settings("")

    assert settings.mangohud_category_stack.maximumHeight() > filtered_height


def test_gamescope_search_uses_description_and_selects_category(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(GAMESCOPE_TOGGLE_DESCRIPTIONS, "hdr_debug_heatmap", "Debug view")
    settings = GamescopeSettingsMixin()
    settings._update_gamescope_category_stack_height = lambda: None
    settings.current_settings = {"PW_GAMESCOPE": "1"}
    settings.gamescope_tab = QWidget()
    settings.gamescope_actions_group = QGroupBox("Actions", settings.gamescope_tab)
    settings.gamescope_toggle_group = QGroupBox("Gamescope switches", settings.gamescope_tab)
    settings.gamescope_category_combo = CustomComboBox()
    window_name = next(name for name, keys in GAMESCOPE_TOGGLE_CATEGORIES.items() if "fullscreen" in keys)
    hdr_name = next(name for name, keys in GAMESCOPE_TOGGLE_CATEGORIES.items() if "hdr_debug_heatmap" in keys)
    settings.gamescope_category_combo.addItems([window_name, hdr_name])
    window = QWidget()
    hdr = QWidget()
    fullscreen = QCheckBox("Fullscreen window")
    heatmap = QCheckBox("HDR luminance heatmap")
    QGridLayout(window).addWidget(fullscreen)
    QGridLayout(hdr).addWidget(heatmap)
    window.setParent(settings.gamescope_toggle_group)
    hdr.setParent(settings.gamescope_toggle_group)
    settings.gamescope_category_groups = {window_name: window, hdr_name: hdr}
    settings.gamescope_category_stack = QStackedWidget(settings.gamescope_toggle_group)
    settings.gamescope_category_stack.addWidget(window)
    settings.gamescope_category_stack.addWidget(hdr)
    settings.gamescope_toggle_widgets = {"fullscreen": fullscreen, "hdr_debug_heatmap": heatmap}
    settings.gamescope_toggle_widget_keys = {fullscreen: "fullscreen", heatmap: "hdr_debug_heatmap"}

    settings._filter_gamescope_settings("debug view")
    assert settings.gamescope_category_combo.isHidden()
    assert fullscreen.isHidden()
    assert not heatmap.isHidden()
    result_parent = heatmap.parentWidget()
    assert result_parent is not None
    result_layout = cast(QGridLayout, result_parent.layout())
    row, column, _row_span, _column_span = cast(
        tuple[int, int, int, int],
        result_layout.getItemPosition(result_layout.indexOf(heatmap)),
    )
    assert (row, column) == (0, 1)
    settings._filter_gamescope_settings("full")
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert fullscreen.text() == "Fullscreen window"


@pytest.mark.parametrize("theme_name", ["standart", "standart-light", "classic-light"])
def test_settings_table_descriptions_and_centered_controls(theme_name: str) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor
    from portprotonqt.dialogs.settings_dialog import ExeSettingsDialog
    from portprotonqt.theme_manager import ThemeWrapper, load_theme

    theme = ThemeWrapper(load_theme(theme_name))
    table = QTableWidget()
    table.setStyleSheet(theme.WINETRICKS_TABBLE_STYLE)
    table.viewport().setProperty("ppqt_settings_values", True)
    table.resize(1000, 600)
    table.setColumnCount(3)
    table.setColumnHidden(2, True)
    table.setRowCount(2)
    table.setColumnWidth(0, 700)
    dialog = SimpleNamespace(favorites_table=table, theme=theme)
    for row, description in enumerate(("Short <description> & text", "Long description " * 30)):
        ExeSettingsDialog._set_favorite_text_cells(
            cast(ExeSettingsDialog, dialog), row, "key", "Setting", description,
        )
        combo = CustomComboBox(theme=theme)
        combo.addItem("Value")
        table.setCellWidget(row, 1, combo)
    table.resizeRowsToContents()
    table.show()
    QApplication.processEvents()
    ExeSettingsDialog.eventFilter(
        cast(ExeSettingsDialog, dialog), table.viewport(), QEvent(QEvent.Type.Paint),
    )
    assert table.rowHeight(1) > table.rowHeight(0)
    for row in range(2):
        combo = table.cellWidget(row, 1)
        assert isinstance(combo, CustomComboBox)
        rect = table.visualRect(table.model().index(row, 1))
        assert combo.height() == combo.sizeHint().height()
        assert abs(combo.geometry().center().y() - rect.center().y()) <= 1
        name_item = table.item(row, 0)
        description_item = table.item(row, 2)
        assert name_item is not None and description_item is not None
        label = table.cellWidget(row, 0)
        assert isinstance(label, QLabel)
        from html import escape

        assert label.textFormat() == Qt.TextFormat.RichText
        description_style = (
            theme.SETTINGS_SELECTED_DESCRIPTION_HTML if row == table.currentRow()
            else theme.SETTINGS_DESCRIPTION_HTML
        )
        expected_text = "Setting<br>" + description_style.format(
            description=escape(description_item.text()),
        )
        if row == table.currentRow():
            expected_text = theme.SETTINGS_SELECTED_TEXT_HTML.format(text=expected_text)
        assert label.text() == expected_text
        assert name_item.data(Qt.ItemDataRole.AccessibleTextRole) == f"Setting\n{description_item.text()}"
        expected_color = (
            QColor(theme.color_text_accent_hover) if row == table.currentRow()
            else table.palette().color(label.foregroundRole())
        )
        assert label.palette().color(label.foregroundRole()) == expected_color
        assert name_item.text() == ""
    if theme_name.endswith("-light"):
        from PySide6.QtGui import QPalette

        assert table.palette().color(QPalette.ColorRole.Text) == QColor(theme.color_text_dark)
    table.selectRow(1)
    ExeSettingsDialog.eventFilter(cast(ExeSettingsDialog, dialog), table.viewport(), QEvent(QEvent.Type.Paint))
    assert isinstance(table.cellWidget(1, 0), QLabel)
    label = table.cellWidget(1, 0)
    ExeSettingsDialog._set_favorite_text_cells(
        cast(ExeSettingsDialog, dialog), 1, "key", "Updated", "New <description>",
    )
    ExeSettingsDialog.eventFilter(cast(ExeSettingsDialog, dialog), table.viewport(), QEvent(QEvent.Type.Paint))
    assert table.cellWidget(1, 0) is label
    assert isinstance(label, QLabel)
    assert label.text() == theme.SETTINGS_SELECTED_TEXT_HTML.format(
        text="Updated<br>" + theme.SETTINGS_SELECTED_DESCRIPTION_HTML.format(
            description="New &lt;description&gt;",
        ),
    )
    updated_item = table.item(1, 0)
    assert updated_item is not None
    assert updated_item.data(Qt.ItemDataRole.AccessibleTextRole) == "Updated\nNew <description>"
    assert updated_item.text() == ""
    table.close()


@pytest.mark.parametrize("close_dialog", [False, True])
@pytest.mark.parametrize("themed", [False, True])
def test_combo_tooltip_only_for_clipped_visible_popup(close_dialog: bool, themed: bool) -> None:
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QComboBox, QDialog
    from portprotonqt.dialogs.settings_dialog import ExeSettingsDialog

    dialog = ExeSettingsDialog.__new__(ExeSettingsDialog)
    QDialog.__init__(dialog)
    dialog.vkbasalt_toggle_key_button = None
    dialog.input_manager = None
    dialog.gamepad_tooltip = QLabel(dialog)
    dialog.gamepad_tooltip_timer = QTimer(dialog)
    dialog.gamepad_tooltip_timer.setSingleShot(True)
    combo = QComboBox(dialog)
    if themed:
        from portprotonqt.theme_manager import ThemeWrapper
        from portprotonqt.themes.standart import styles

        combo.setStyleSheet(ThemeWrapper(styles).COMBOBOX_STYLE)
        dialog.gamepad_tooltip.setStyleSheet(ThemeWrapper(styles).TOOLTIP_STYLE)
    combo.addItems(["Proton", "WINE-11.18-AMD64-WOW64" if themed else "Proton " * 40])
    dialog.resize(600, 400)
    dialog.move(20, 20)
    combo.setGeometry(450, 20, 140, 40)
    combo.view().setFixedWidth(180)
    combo.view().installEventFilter(dialog)
    combo.view().selectionModel().currentChanged.connect(
        lambda index, _previous: dialog._on_combo_highlighted(index.row(), combo),
    )
    combo.setCurrentIndex(1)
    dialog.show()
    combo.showPopup()
    QApplication.processEvents()

    assert dialog.gamepad_tooltip.isVisible()
    assert dialog.gamepad_tooltip.text() == combo.itemText(1)
    assert dialog.rect().contains(dialog.gamepad_tooltip.geometry())
    combo.view().setCurrentIndex(combo.model().index(0, 0))
    assert not dialog.gamepad_tooltip.isVisible()
    assert not dialog.gamepad_tooltip_timer.isActive()
    combo.view().setCurrentIndex(combo.model().index(1, 0))
    assert dialog.gamepad_tooltip.isVisible()

    if close_dialog:
        dialog.hide()
    else:
        combo.hidePopup()
    assert not dialog.gamepad_tooltip.isVisible()
    assert not dialog.gamepad_tooltip_timer.isActive()
    dialog._on_combo_highlighted(1, combo)
    assert not dialog.gamepad_tooltip.isVisible()
    combo.hidePopup()
    dialog.close()


def test_favorite_combo_preserves_separator_actions_and_source_updates() -> None:
    from PySide6.QtWidgets import QComboBox
    from portprotonqt.dialogs.settings_dialog import ExeSettingsDialog
    from portprotonqt.theme_manager import ThemeWrapper, load_theme

    table = QTableWidget(1, 2)
    source = QComboBox(table)
    source.addItems(["Wine", "Proton"])
    source.insertSeparator(source.count())
    source.addItem("Download", "download_wine")
    activated = []
    source.activated.connect(activated.append)
    source.activated.connect(lambda _index: source.setCurrentIndex(0))
    highlighted = []
    dialog = ExeSettingsDialog.__new__(ExeSettingsDialog)
    QDialog.__init__(dialog)
    dialog.vkbasalt_toggle_key_button = None
    dialog.input_manager = None
    dialog.theme = ThemeWrapper(load_theme("standart"))
    dialog.favorites_table = table
    dialog._on_combo_highlighted = lambda row, combo: highlighted.append((row, combo))
    dialog._add_favorite_combo(0, source)
    combo = cast(QComboBox, table.cellWidget(0, 1))

    assert combo.model() is source.model()
    assert not combo.model().flags(combo.model().index(2, 0)) & Qt.ItemFlag.ItemIsEnabled
    assert combo.itemData(3) == "download_wine"
    combo.setCurrentIndex(3)
    combo.activated.emit(3)
    assert activated == [3]
    assert combo.currentText() == source.currentText() == "Wine"
    source.addItem("New Wine")
    assert combo.itemText(combo.count() - 1) == "New Wine"
    highlighted.clear()
    combo.view().setCurrentIndex(combo.model().index(1, 0))
    assert highlighted == [(1, combo)]
    table.deleteLater()


@pytest.fixture
def linked_settings_combos() -> tuple:
    from PySide6.QtWidgets import QComboBox
    from portprotonqt.dialogs.settings_dialog import ExeSettingsDialog
    from portprotonqt.theme_manager import ThemeWrapper, load_theme

    dialog = ExeSettingsDialog.__new__(ExeSettingsDialog)
    QDialog.__init__(dialog)
    dialog.vkbasalt_toggle_key_button = None
    dialog.input_manager = None
    dialog.theme = ThemeWrapper(load_theme("standart"))
    dialog.gamepad_tooltip = QLabel(dialog)
    dialog.gamepad_tooltip.setStyleSheet(dialog.theme.TOOLTIP_STYLE)
    dialog.gamepad_tooltip_timer = QTimer(dialog)
    stack = QStackedWidget(dialog)
    stack.setGeometry(0, 0, 600, 400)
    dialog.favorites_table = QTableWidget(1, 2)
    advanced = QTableWidget(1, 2)
    stack.addWidget(dialog.favorites_table)
    stack.addWidget(advanced)
    source = QComboBox()
    source.addItems(["Wine", "WINE-11.18-AMD64-WOW64 " * 3])
    advanced.setCellWidget(0, 1, source)
    source.view().installEventFilter(dialog)
    source.view().setMouseTracking(True)
    source.view().entered.connect(lambda index: dialog._on_combo_highlighted(index.row(), source))
    source.view().selectionModel().currentChanged.connect(
        lambda index, _old: dialog._on_combo_highlighted(index.row(), source),
    )
    dialog._add_favorite_combo(0, source)
    favorite = cast(QComboBox, dialog.favorites_table.cellWidget(0, 1))
    dialog.resize(600, 400)
    dialog.show()
    return dialog, stack, favorite, source


@pytest.mark.parametrize("navigation", ["gamepad", "mouse"])
def test_linked_settings_combos_keep_visible_tooltip_during_navigation(
    linked_settings_combos: tuple, navigation: str,
) -> None:
    from PySide6.QtGui import QMouseEvent

    dialog, stack, favorite, source = linked_settings_combos
    for page, combo in enumerate((favorite, source)):
        stack.setCurrentIndex(page)
        combo.view().setFixedWidth(180)
        combo.showPopup()
        QApplication.processEvents()
        for row in (1, 0):
            if navigation == "mouse":
                rect = combo.view().visualRect(combo.model().index(row, 0))
                point = rect.intersected(combo.view().viewport().rect()).center().toPointF()
                QApplication.sendEvent(combo.view().viewport(), QMouseEvent(
                    QEvent.Type.MouseMove, point, point, Qt.MouseButton.NoButton,
                    Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                ))
            else:
                combo.setCurrentIndex(row)
            assert dialog.gamepad_tooltip.isVisible() == bool(row), page
            if row:
                assert dialog.gamepad_tooltip.text() == combo.itemText(row)
                assert dialog.rect().contains(dialog.gamepad_tooltip.geometry())
                assert not dialog.gamepad_tooltip.isWindow()
        combo.hidePopup()
    dialog.close()


@pytest.mark.parametrize("theme_name", ["standart", "standart-light", "classic", "classic-light"])
def test_settings_selected_row_keeps_text_readable(theme_name: str) -> None:
    from PySide6.QtGui import QColor, QPalette
    from PySide6.QtWidgets import QTableWidgetItem

    from portprotonqt.dialogs.settings_dialog import ExeSettingsDialog
    from portprotonqt.theme_manager import ThemeWrapper, load_theme

    theme = ThemeWrapper(load_theme(theme_name))
    table = QTableWidget(2, 3)
    table.setStyleSheet(theme.WINETRICKS_TABBLE_STYLE)
    table.viewport().setProperty("ppqt_settings_values", True)
    for row in range(2):
        table.setItem(row, 0, QTableWidgetItem("Setting\nDescription"))
    dialog = SimpleNamespace(theme=theme)
    for selected_row in range(2):
        table.setCurrentCell(selected_row, 0)
        table.selectRow(selected_row)
        ExeSettingsDialog.eventFilter(
            cast(ExeSettingsDialog, dialog), table.viewport(), QEvent(QEvent.Type.Paint),
        )
        for row in range(2):
            label = table.cellWidget(row, 0)
            assert isinstance(label, QLabel)
            selected = row == selected_row
            assert label.autoFillBackground() == selected
            if selected:
                assert label.palette().color(QPalette.ColorRole.Window) == QColor(theme.color_accent)
                assert label.palette().color(QPalette.ColorRole.Text) == QColor(theme.color_text_accent_hover)
                expected_text = "Setting<br>" + theme.SETTINGS_SELECTED_DESCRIPTION_HTML.format(
                    description="Description",
                )
                assert label.text() == theme.SETTINGS_SELECTED_TEXT_HTML.format(text=expected_text)
            else:
                assert label.text() == "Setting<br>" + theme.SETTINGS_DESCRIPTION_HTML.format(
                    description="Description",
                )
    table.close()


@pytest.mark.parametrize("closing", [False, True])
def test_gpu_settings_probe_runs_in_background(monkeypatch: pytest.MonkeyPatch, closing: bool) -> None:
    from threading import Event, Timer
    from portprotonqt.tabs import settings_tab
    from portprotonqt.tabs.workers import MainWindowWorkersMixin

    app = QApplication.instance() or QApplication([])
    entered, release = Event(), Event()

    def probe() -> list[str]:
        entered.set()
        assert release.wait(5)
        return ["Integrated", "Discrete"]

    monkeypatch.setattr(settings_tab, "get_selectable_gpu_list", probe)
    monkeypatch.setattr(settings_tab, "get_user_conf_setting", lambda _key: "Discrete")
    worker = settings_tab._GPUSettingsWorker()
    results: list[tuple[list[str], str]] = []
    worker.loaded.connect(lambda names, current: results.append((names, current)), Qt.ConnectionType.QueuedConnection)
    worker.start()
    try:
        assert entered.wait(5)
        ticks: list[bool] = []
        QTimer.singleShot(0, lambda: ticks.append(True))
        app.processEvents()
        assert ticks == [True]
        assert results == []
        if closing:
            owner = cast(Any, MainWindowWorkersMixin())
            owner._gpu_settings_worker = worker
            timer = Timer(0.05, release.set)
            timer.start()
            try:
                owner._stopBackgroundWorkers()
                assert not worker.isRunning()
            finally:
                timer.join()
    finally:
        release.set()
        assert worker.wait(5000)
    app.processEvents()
    assert results == ([] if closing else [(["Integrated", "Discrete"], "Discrete")])


def test_settings_buttons_switch_between_one_and_two_rows() -> None:
    app = QApplication.instance() or QApplication([])
    parent = QWidget()
    layout = SettingsButtonsLayout()
    layout.setSpacing(10)
    parent.setLayout(layout)
    buttons = []
    for _ in range(2):
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addStretch()
        button = QWidget(parent)
        button.setFixedSize(100, 30)
        row.addWidget(button)
        row.addStretch()
        layout.addLayout(row)
        buttons.append(button)
    for width, height in ((210, 30), (200, 70), (300, 30)):
        layout.setGeometry(QRect(0, 0, width, height))
        assert layout.heightForWidth(width) == height
        if height == 30:
            assert layout.direction() == QBoxLayout.Direction.LeftToRight
            assert buttons[0].y() == buttons[1].y()
            assert buttons[1].x() - buttons[0].x() == 110
            assert buttons[0].x() == (width - 210) // 2
        else:
            assert layout.direction() == QBoxLayout.Direction.TopToBottom
            assert buttons[0].x() == buttons[1].x() == 50
            assert buttons[1].y() > buttons[0].y()
    parent.close()
    app.processEvents()


@pytest.mark.parametrize("theme_name", ["standart", "standart-light", "classic", "classic-light"])
def test_winetricks_centered_checkboxes_and_install_selection(
    tmp_path: Path, theme_name: str,
) -> None:
    from unittest.mock import Mock
    from portprotonqt.dialogs.base import DraggableDialog
    from portprotonqt.dialogs.winetricks_dialog import WinetricksDialog
    from portprotonqt.input_manager.dialog_modes import DialogInputModesMixin
    from portprotonqt.input_manager.constants import BUTTONS
    from portprotonqt.theme_manager import ThemeWrapper, load_theme

    theme = ThemeWrapper(load_theme(theme_name))
    dialog = WinetricksDialog.__new__(WinetricksDialog)
    DraggableDialog.__init__(dialog)
    dialog.theme = theme
    dialog.setup_ui()
    dialog.log_path = str(tmp_path / "winetricks.log")
    (tmp_path / "winetricks.log").write_text("amstream\n")
    dialog._start_install_process = Mock()
    dialog.show()
    for index, table in enumerate((dialog.dll_table, dialog.fonts_table, dialog.settings_table)):
        dialog.populate_table(table, "amstream MS amstream.dll\nart2kmin Access", r"^$", dialog.log_path)
        assert table.columnWidth(0) == theme.WINETRICKS_CHECK_COLUMN_WIDTH
        dialog.tab_widget.setCurrentIndex(index)
        cast(QStackedWidget, dialog.tab_widget.currentWidget()).setCurrentWidget(table)
        QApplication.processEvents()
        cell = table.cellWidget(0, 0)
        assert cell is not None
        assert cell.geometry() == table.visualRect(table.model().index(0, 0))
        checkbox = cell.findChild(QCheckBox)
        assert checkbox is not None and checkbox.isChecked()
        assert table.item(0, 0) is None
        assert abs(checkbox.geometry().center().x() - cell.rect().center().x()) <= 1
        assert abs(checkbox.geometry().center().y() - cell.rect().center().y()) <= 1
        table.setCurrentCell(1, 0)
        table.setFocus()
        assert table.focusProxy() is table.cellWidget(1, 0).findChild(QCheckBox)
        assert QApplication.focusWidget() is table.focusProxy()
        manager = cast(DialogInputModesMixin, SimpleNamespace(
            winetricks_dialog=dialog, _handle_common_ui_elements=lambda _code: False,
        ))
        DialogInputModesMixin.handle_winetricks_button(manager, next(iter(BUTTONS["confirm"])), 1)
        cell = table.cellWidget(1, 0)
        assert cell is not None
        checkbox = cell.findChild(QCheckBox)
        assert checkbox is not None and checkbox.isChecked()
    dialog.install_selected(force=True)
    dialog._start_install_process.assert_called_once_with(["art2kmin"], True)
    dialog.deleteLater()


@pytest.fixture
def autosave_dialog(request, monkeypatch, tmp_path) -> tuple[QDialog, list[list[str]], bool]:
    from PySide6.QtCore import QProcess
    from portprotonqt.dialogs import settings_dialog as module

    dialog = module.ExeSettingsDialog.__new__(module.ExeSettingsDialog)
    QDialog.__init__(dialog)
    dialog.saving = False
    dialog.settings_loading = False
    dialog.close_after_save = False
    user_conf = bool(request.param)
    dialog.user_conf = user_conf
    dialog.exe_path = str(tmp_path / 'game.exe')
    dialog.save_timer = QTimer(dialog)
    dialog.clear_ppdb_button = cast(module.AutoSizeButton, QPushButton(dialog))
    dialog.original_values = {'TEST': '0'}
    dialog.original_display_values = {}
    dialog.current_settings = {}
    dialog.blocked_keys = set()
    prefix = CustomComboBox(dialog)
    prefix.setEditable(True)
    prefix.setCurrentText('lower prefix')
    dialog.advanced_widgets = {} if user_conf else {'PW_PREFIX_NAME': prefix}
    dialog.nvidia_widgets = {}
    dialog.value_mapping = {}
    dialog.game_source = ''
    dialog.gamescope_available = False
    dialog.settings_table = QTableWidget(1, 1, dialog)
    from PySide6.QtWidgets import QTableWidgetItem
    item = QTableWidgetItem('TEST')
    item.setData(Qt.ItemDataRole.UserRole, 'TEST')
    dialog.settings_table.setItem(0, 0, item)
    checkbox = QCheckBox(dialog)
    dialog.value_widgets = {(0, 1): checkbox}
    dialog.mangohud_original_values = {}
    dialog.vkbasalt_original_values = {}
    dialog.gamescope_original_values = {}
    dialog.current_settings.update({
        'PW_RESHADE_SCREENSHOT_KEY': '44,0,0,0',
        'PW_RESHADE_OVERLAY_KEY': '36,0,0,0',
    })
    dialog.reshade_original_values = {**dialog.current_settings, 'PW_RESHADE_API': 'auto'}
    dialog.reshade_exe_edit = QLineEdit(dialog)
    dialog.reshade_renodx_combo = CustomComboBox(dialog)
    dialog.reshade_api_combo = CustomComboBox(dialog)
    dialog.reshade_api_combo.addItems(['Auto', 'Vulkan'])
    dialog.reshade_font_combo = CustomComboBox(dialog)
    dialog.reshade_screenshot_edit = QLineEdit(dialog)
    calls: list[list[str]] = []
    monkeypatch.setattr(dialog, '_collect_mangohud_changes', lambda: [])
    monkeypatch.setattr(dialog, '_collect_vkbasalt_changes', lambda: [])
    monkeypatch.setattr(dialog, '_get_process_args', lambda args: ['test-cli', *args])
    monkeypatch.setattr(QProcess, 'start', lambda _self, program, args: calls.append(args))

    return dialog, calls, user_conf


@pytest.mark.parametrize('autosave_dialog', [False, True], indirect=True)
@pytest.mark.parametrize("key", ["DXVK_NVAPI_VKREFLEX", "PROTON_NVIDIA_LIBS", "PROTON_NVIDIA_NVCUDA"])
def test_nvidia_settings_autosave(autosave_dialog: tuple, key: str) -> None:
    from portprotonqt.dialogs.settings_dialog import ExeSettingsDialog

    widget, calls, user_conf = autosave_dialog
    dialog = cast(ExeSettingsDialog, widget)
    dialog.advanced_widgets.clear()
    combo = CustomComboBox(dialog)
    combo.addItem("Default", "")
    combo.addItem("Enabled", "1")
    dialog.nvidia_widgets[key] = combo
    combo.setCurrentIndex(1)

    dialog.apply_changes()

    assert dialog.saved_values == {key: "1"}
    if user_conf:
        assert calls == [["cli", "--set-user-conf", key, "1"]]
    else:
        assert calls == [["cli", "--edit-db", dialog.exe_path, f"{key}=1"]]


@pytest.mark.parametrize('autosave_dialog', [False, True], indirect=True)
def test_dlss_preset_autosave(autosave_dialog: tuple) -> None:
    from portprotonqt.dialogs.settings_dialog import ExeSettingsDialog

    widget, calls, user_conf = autosave_dialog
    dialog = cast(ExeSettingsDialog, widget)
    dialog.advanced_widgets.clear()
    key = "DXVK_NVAPI_DRS_SETTINGS"
    preset_key = "NGX_DLSS_FG_OVERRIDE_RENDER_PRESET_SELECTION"
    extra = "NGX_DLSS_SR_MODE=quality,0x123=1"
    dialog.original_values[key] = extra
    combo = CustomComboBox(dialog)
    combo.addItem("Default", "")
    combo.addItem("B", "RENDER_PRESET_B")
    dialog.nvidia_widgets[preset_key] = combo
    combo.setCurrentIndex(1)

    dialog.apply_changes()

    expected = f"{extra},{preset_key}=RENDER_PRESET_B,NGX_DLSS_FG_OVERRIDE=on,SL_DLSS_OVERRIDE=on"
    assert dialog.saved_values == {key: expected}
    if user_conf:
        assert calls == [["cli", "--set-user-conf", key, expected]]
    else:
        assert calls == [["cli", "--edit-db", dialog.exe_path, f"{key}={expected}"]]
    dialog.original_values[key] = expected
    assert dialog._collect_nvidia_changes() == []
    combo.setCurrentIndex(0)
    assert dialog._collect_nvidia_changes() == [f"{key}={extra},SL_DLSS_OVERRIDE=on"]


@pytest.mark.parametrize('autosave_dialog', [False], indirect=True)
def test_settings_autosave_uses_mangohud_default_returned_by_script(
    autosave_dialog: tuple, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from PySide6.QtCore import QByteArray, QProcess
    from portprotonqt.dialogs.settings_dialog import ExeSettingsDialog

    widget, calls, _ = autosave_dialog
    dialog = cast(ExeSettingsDialog, widget)
    generated = 'cpu_stats,font_size=24'
    applied: list[str] = []
    monkeypatch.setattr(dialog, '_collect_mangohud_changes', lambda: ['PW_MANGOHUD=1'] if not applied else [])
    monkeypatch.setattr(dialog, '_build_mangohud_config', lambda: applied[-1] if applied else '')
    monkeypatch.setattr(dialog, '_apply_mangohud_config_to_widgets', lambda config, _fps: applied.append(config))

    dialog.apply_changes()
    assert 'PW_MANGOHUD=1' in calls[0]
    assert not any(arg.startswith('MANGOHUD_CONFIG=') for arg in calls[0])
    process = dialog.save_process
    monkeypatch.setattr(process, 'readAllStandardOutput', lambda: QByteArray(f'MANGOHUD_CONFIG={generated}\n'.encode()))
    process.finished.emit(0, QProcess.ExitStatus.NormalExit)

    assert applied == [generated]
    assert dialog.current_settings['MANGOHUD_CONFIG'] == generated
    assert len(calls) == 1
    dialog.deleteLater()


@pytest.mark.parametrize('autosave_dialog', [False, True], indirect=True)
def test_reshade_button_autosaves_without_main_checkbox(autosave_dialog: tuple) -> None:
    from PySide6.QtCore import QProcess
    from portprotonqt.dialogs.settings_dialog import ExeSettingsDialog

    widget, calls, user_conf = autosave_dialog
    dialog = cast(ExeSettingsDialog, widget)
    dialog.theme = SimpleNamespace(ACTION_BUTTON_ACTIVE_STYLE='', ACTION_BUTTON_STYLE='')
    dialog.search_edit = QLineEdit(dialog)
    dialog.reshade_settings_group = QGroupBox(dialog)
    dialog.reshade_enable_button = QPushButton(dialog)
    dialog.reshade_enable_button.clicked.connect(dialog.toggle_reshade_enable)
    dialog._connect_autosave()
    dialog.reshade_api_combo.setCurrentText('Vulkan')

    for value in ('1', '0'):
        dialog.reshade_enable_button.click()
        assert dialog.save_timer.isActive()
        dialog.apply_changes()
        expected = ['PW_USE_RESHADE', value] if user_conf else [f'PW_USE_RESHADE={value}']
        if not user_conf and value == '1':
            expected.append('PW_RESHADE_API=vulkan')
        assert calls[-1][-len(expected):] == expected
        process = dialog.user_conf_process if user_conf else dialog.save_process
        process.finished.emit(0, QProcess.ExitStatus.NormalExit)
        if user_conf and value == '1':
            assert calls[-1][-2:] == ['PW_RESHADE_API', 'vulkan']
            dialog.user_conf_process.finished.emit(0, QProcess.ExitStatus.NormalExit)
        assert not dialog.saving
        assert dialog.original_values['PW_USE_RESHADE'] == value
    dialog.deleteLater()


@pytest.mark.parametrize('autosave_dialog', [False], indirect=True)
def test_reshade_key_capture_takes_priority_over_search(
    autosave_dialog: tuple, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from portprotonqt.dialogs.settings_dialog import ExeSettingsDialog

    dialog = cast(ExeSettingsDialog, autosave_dialog[0])
    dialog.search_edit = QLineEdit(dialog)
    button = QPushButton(dialog)
    dialog.reshade_overlay_key_button = button
    dialog.reshade_key_target = 'overlay'
    monkeypatch.setattr(dialog, 'isVisible', lambda: True)
    monkeypatch.setattr(QApplication, 'activeWindow', lambda: dialog)
    monkeypatch.setattr(QApplication, 'focusWidget', lambda: button)
    event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_A, Qt.KeyboardModifier.NoModifier, 'a')

    assert dialog.eventFilter(button, event)
    assert dialog.current_settings['PW_RESHADE_OVERLAY_KEY'] == '65,0,0,0'
    assert not dialog.search_edit.text()
    dialog.deleteLater()


@pytest.mark.parametrize('autosave_dialog', [False, True], indirect=True)
def test_settings_autosave_ignores_download_action(autosave_dialog: tuple) -> None:
    from portprotonqt.dialogs.settings_dialog import ExeSettingsDialog

    widget, calls, user_conf = autosave_dialog
    dialog = cast(ExeSettingsDialog, widget)
    combo = CustomComboBox(dialog)
    combo.addItem("Wine")
    combo.addItem("Download", "download_wine")
    combo.setCurrentIndex(1)
    key = 'PW_DEFAULT_WINE_USE' if user_conf else 'PW_WINE_USE'
    dialog.advanced_widgets = {key: combo}
    dialog.original_display_values = {key: "Wine"}
    dialog.apply_changes()
    assert calls == []
    assert not dialog.saving
    dialog.deleteLater()


@pytest.mark.parametrize('autosave_dialog', [False, True], indirect=True)
def test_settings_autosave_serializes_changes(autosave_dialog) -> None:
    from PySide6.QtCore import QProcess
    from portprotonqt.dialogs.settings_dialog import ExeSettingsDialog

    widget, calls, user_conf = autosave_dialog
    dialog = cast(ExeSettingsDialog, widget)
    checkbox = dialog.value_widgets[(0, 1)]
    assert isinstance(checkbox, QCheckBox)
    checkbox.setChecked(True)
    dialog.apply_changes()
    assert dialog.saving
    assert len(calls) == 1
    checkbox.setChecked(False)
    dialog.apply_changes()
    assert len(calls) == 1
    process = dialog.user_conf_process if user_conf else dialog.save_process
    process.finished.emit(0, QProcess.ExitStatus.NormalExit)
    assert dialog.saving
    assert len(calls) == 2
    expected = ['TEST', '0'] if user_conf else ['TEST=0']
    assert calls[-1][-len(expected):] == expected
    process = dialog.user_conf_process if user_conf else dialog.save_process
    process.finished.emit(0, QProcess.ExitStatus.NormalExit)
    assert not dialog.saving
    assert dialog.original_values['TEST'] == '0'
    assert len(calls) == 2
    dialog.deleteLater()


@pytest.mark.parametrize('autosave_dialog', [True], indirect=True)
def test_global_settings_close_after_saving_defaults(
    autosave_dialog: tuple, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unittest.mock import Mock

    from PySide6.QtCore import QProcess
    from portprotonqt.dialogs import settings_dialog as module

    widget, calls, _ = autosave_dialog
    dialog = cast(module.ExeSettingsDialog, widget)
    monkeypatch.setattr(module, '_', lambda text: text)
    key = 'PW_DEFAULT_WINE_USE'
    combo = CustomComboBox(dialog)
    combo.addItems(['Default', 'Wine'])
    dialog.advanced_widgets = {key: combo}
    dialog.original_display_values = {key: 'Wine'}
    close = Mock()
    monkeypatch.setattr(dialog, 'close', close)

    dialog.reject()
    assert dialog.close_after_save
    assert calls == [['cli', '--delete-user-conf', key]]
    dialog.user_conf_process.finished.emit(0, QProcess.ExitStatus.NormalExit)

    assert not dialog.saving
    assert len(calls) == 1
    close.assert_called_once_with()
    dialog.deleteLater()


def test_settings_autosave_ignores_search_and_initial_loading() -> None:
    from portprotonqt.dialogs.settings_dialog import ExeSettingsDialog

    dialog = ExeSettingsDialog.__new__(ExeSettingsDialog)
    QDialog.__init__(dialog)
    dialog.settings_loading = True
    dialog.save_timer = QTimer(dialog)
    dialog.search_edit = QLineEdit(dialog)
    checkbox = QCheckBox(dialog)
    dialog._connect_autosave()
    checkbox.setChecked(True)
    assert not dialog.save_timer.isActive()
    dialog.settings_loading = False
    dialog.search_edit.setText('search')
    assert not dialog.save_timer.isActive()
    checkbox.setChecked(False)
    assert dialog.save_timer.isActive()
    dialog.save_timer.stop()
    dialog.deleteLater()


def test_settings_close_waits_for_pending_save(monkeypatch) -> None:
    from portprotonqt.dialogs.settings_dialog import ExeSettingsDialog
    from PySide6.QtGui import QCloseEvent

    dialog = ExeSettingsDialog.__new__(ExeSettingsDialog)
    QDialog.__init__(dialog)
    dialog.save_timer = QTimer(dialog)
    dialog.saving = True
    dialog.close_after_save = False
    monkeypatch.setattr(dialog, 'apply_changes', lambda: None)
    event = QCloseEvent()
    dialog.closeEvent(event)
    assert not event.isAccepted()
    assert dialog.close_after_save
    dialog.close_after_save = False
    dialog.reject()
    assert dialog.close_after_save
    dialog.deleteLater()


def test_run_after_normalization_preserves_duplicates(tmp_path: Path) -> None:
    from portprotonqt.dialogs.settings_dialog import ExeSettingsDialog

    dialog = SimpleNamespace(exe_path=str(tmp_path / "Game.exe"))
    dialog._resolve_run_after_exe_path = lambda value: ExeSettingsDialog._resolve_run_after_exe_path(cast(ExeSettingsDialog, dialog), value)
    value = "EVE.exe,EVE.exe,Trainer.exe"
    assert dialog._resolve_run_after_exe_path(value) == ",".join(
        str(tmp_path / name) for name in value.split(",")
    )


def test_run_after_inline_entries_preserve_duplicates(tmp_path: Path) -> None:
    from portprotonqt.dialogs.settings_dialog import ExeSettingsDialog

    owner = cast(Any, QWidget())
    owner.advanced_table = QTableWidget(2, 3)
    owner.theme = SimpleNamespace(ACTION_BUTTON_STYLE="", LINE_EDIT_STYLE="")
    container = QWidget()
    target = QLineEdit(container)
    owner.advanced_table.setCellWidget(0, 1, container)
    from PySide6.QtWidgets import QTableWidgetItem

    owner.advanced_table.setItem(1, 0, QTableWidgetItem("next setting"))
    exe = tmp_path / "Game.exe"
    exe.touch()
    target.setText(f"{exe},{exe}")
    ExeSettingsDialog._toggle_run_after_entries(cast(ExeSettingsDialog, owner), target)
    assert owner.advanced_table.rowCount() == 4
    item = owner.advanced_table.item(1, 0)
    assert item is not None and item.text() == str(exe)
    item = owner.advanced_table.item(2, 0)
    assert item is not None and item.text() == str(exe)
    ExeSettingsDialog._toggle_run_after_entries(cast(ExeSettingsDialog, owner), target)
    assert owner.advanced_table.rowCount() == 2
    item = owner.advanced_table.item(1, 0)
    assert item is not None and item.text() == "next setting"
    owner.advanced_table.deleteLater()


def test_run_after_entry_paint_preserves_text_and_height() -> None:
    from PySide6.QtWidgets import QTableWidgetItem
    from portprotonqt.dialogs.settings_dialog import ExeSettingsDialog

    table = QTableWidget(1, 2)
    table.viewport().setProperty("ppqt_settings_values", True)
    table.setItem(0, 0, QTableWidgetItem("Game.exe"))
    entry = QLineEdit("Game.exe")
    table.setCellWidget(0, 0, entry)
    table.resizeRowsToContents()
    table.show()
    QApplication.processEvents()
    height = table.rowHeight(0)

    for _ in range(2):
        ExeSettingsDialog.eventFilter(
            cast(ExeSettingsDialog, SimpleNamespace()),
            table.viewport(), QEvent(QEvent.Type.Paint),
        )

    assert entry.text() == "Game.exe"
    item = table.item(0, 0)
    assert item is not None and item.text() == "Game.exe"
    assert table.rowHeight(0) == height
    assert entry.height() >= entry.sizeHint().height()
    table.close()
    table.deleteLater()


def test_run_after_removing_only_entry_clears_field(tmp_path: Path) -> None:
    from PySide6.QtWidgets import QTableWidgetItem
    from portprotonqt.dialogs.settings_dialog import ExeSettingsDialog

    owner = cast(Any, QWidget())
    owner.advanced_table = QTableWidget(2, 3)
    owner.theme = SimpleNamespace(ACTION_BUTTON_STYLE="", LINE_EDIT_STYLE="")
    owner._toggle_run_after_entries = lambda target: ExeSettingsDialog._toggle_run_after_entries(cast(ExeSettingsDialog, owner), target)
    container = QWidget()
    target = QLineEdit(container)
    owner.advanced_table.setCellWidget(0, 1, container)
    owner.advanced_table.setItem(1, 0, QTableWidgetItem("next setting"))
    exe = tmp_path / "Game.exe"
    exe.touch()
    target.setText(str(exe))
    owner._toggle_run_after_entries(target)
    ExeSettingsDialog._remove_run_after_entry(cast(ExeSettingsDialog, owner), target, 0)
    assert target.text() == ""
    assert owner.advanced_table.rowCount() == 2
    owner.advanced_table.deleteLater()
