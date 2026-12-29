#!/usr/bin/env python3
"""Visual palette editor for portable PortProtonQt themes."""

import ast
import re
import sys
import tarfile
import tempfile
import tomllib
from configparser import ConfigParser, Error as ConfigError
from io import BytesIO, StringIO
from pathlib import Path
from pprint import pformat
from types import SimpleNamespace
from weakref import ref
from xml.etree import ElementTree
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile
from zlib import error as CompressionError

from collections import Counter

import orjson
from PySide6.QtCore import QEvent, QSize, Qt, QTimer
from PySide6.QtGui import (
    QColor, QFont, QFontDatabase, QIcon, QImageReader, QKeySequence, QLinearGradient,
    QPainter, QPixmap, QUndoCommand, QUndoStack,
)
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QColorDialog, QComboBox, QDialog, QFileDialog, QFormLayout,
    QFrame, QGridLayout, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMenu, QMessageBox,
    QProgressBar, QPushButton, QRadioButton, QScrollArea, QSizePolicy, QSlider,
    QSpinBox, QSplitter, QStackedWidget, QTableWidget, QTableWidgetItem, QTabWidget, QToolButton, QVBoxLayout, QWidget,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from portprotonqt.animations import DetailPageAnimations
from portprotonqt.custom_widgets import NavLabel
from portprotonqt.detail_pages.utils import _apply_blurred_cover, _setup_wave_background
from portprotonqt.boot_animation import BootAnimation, find_boot_video
from portprotonqt.game_card import AnimatedCard, GameCard
from portprotonqt.input_manager import GamepadType
from portprotonqt.native_media import MediaPlayer
from portprotonqt.preloader import PRELOADER_DEFAULT, Preloader
from portprotonqt.settings_manager import get_toggle_settings
from portprotonqt.sound_manager import SOUND_EVENTS
from portprotonqt.tabs.control_hints import MainWindowControlHintsMixin
from portprotonqt.theme_manager import (
    SUPPORTED_IMAGE_EXTENSIONS, ThemeWrapper, _get_theme_resource_chain, _find_theme_folder,
    _resolve_sound_dirs, build_icon_cache, load_theme,
)
from portprotonqt.theme_security import (
    MAX_SOUND_FILE_SIZE, SOUND_EXTENSIONS, is_safe_font_file, is_safe_image_file, is_safe_sound_file,
)
from portprotonqt.virtual_keyboard import VirtualKeyboard

LAYOUTS = {
    'grid': 'Сетка', 'list': 'Список', 'vertical': 'Вертикальная',
    'horizontal_top': 'Горизонтальные блоки', 'horizontal': 'Бесконечные горизонтальные блоки',
}
EFFECTS = {
    'aurora': {'line_count': 8, 'line_width_ratio': 0.006, 'opacity': 0.35, 'steps': 40,
               'frequency': 5.0, 'speed': 1.2, 'phase_step': 0.8, 'edge_offset': 0.5, 'drift_ratio': 0.06},
    'leaf': {'type': 'maple', 'count': 32, 'seed_offset': 1, 'min_size_ratio': 0.009,
             'size_range': 0.009, 'min_speed': 0.002, 'opacity': 0.65, 'sway_ratio': 0.04,
             'rotation_speed': 40, 'x_seed': 1.31, 'y_seed': 7.13, 'speed_seed': 2.71},
    'metaballs': {'count': 18, 'seed_offset': 1, 'min_radius_ratio': 0.08, 'radius_range': 0.08,
                  'min_speed': 0.004, 'opacity': 0.55, 'x_seed': 1.31, 'y_seed': 7.13, 'speed_seed': 2.71},
    'snow': {'count': 72, 'radius_min': 2.5, 'radius_range': 4.5, 'line_width': 1.0,
             'drift': 0.014, 'fall_speed': 0.10, 'opacity': 0.48},
    'bat': {'count': 40, 'radius_min': 5, 'radius_range': 8, 'drift': 0.025,
            'fall_speed': 0.08, 'opacity': 0.5},
    'veins': {'columns': 9, 'rows': 6, 'seed_offset': 1, 'cell_offset': 0.5,
              'motion_ratio': 0.12, 'line_width': 2, 'opacity': 0.3},
    'diagnostics': {'font_family': 'monospace', 'font_size': 13, 'grid_spacing': 64, 'grid_line_width': 1,
                    'grid_opacity': 0.08, 'trace_baseline': 0.78, 'trace_amplitude': 0.025, 'trace_frequency': 28,
                    'trace_speed': 1.4, 'trace_step_width': 4, 'trace_line_width': 2, 'trace_opacity': 0.45,
                    'text_opacity': 0.7, 'text_x_ratio': 0.025, 'first_line_y_ratio': 0.88, 'second_line_y_ratio': 0.91,
                    'status_text': 'COMPATIBILITY LAYER: OPERATIONAL', 'containment_text': 'WINDOWS CONTAINMENT: ACTIVE',
                    'sweep_offset': 0.25, 'sweep_speed': 0.08, 'sweep_width': 2, 'sweep_opacity': 0.2},
    'waves': {},
    'blur': {},
}
BACKGROUNDS = {'gradient': 'Градиент', 'blur': 'Размытая обложка', 'waves': 'Волны',
               'aurora': 'Северное сияние', 'leaf': 'Кленовые листья', 'metaballs': 'Светящиеся шары',
               'veins': 'Прожилки', 'diagnostics': 'Диагностика', 'snow': 'Снег', 'bat': 'Летучие мыши'}
BACKGROUNDS.update({f'static_{key}': f'{BACKGROUNDS[key]} · без движения' for key in EFFECTS if key != 'blur'})
BACKGROUNDS.update(click_snow='Снег · с реакцией на клик', click_bat='Летучие мыши · с реакцией на клик')
OPTIONS = {
    'layout': ('Библиотека', LAYOUTS),
    'detail': ('Страница игры', {'full': 'Полная', 'compact': 'Компактная'}),
    'library_bg': ('Фон библиотеки', {'default': 'Как в базовой теме', **BACKGROUNDS}),
    'detail_bg': ('Фон игры', BACKGROUNDS),
}

ANIMATION_OPTIONS = {
    'card_animation_type': ('Наведение на карточку', {
        'inherit': 'Как в базовой теме', 'gradient': 'Градиентная рамка', 'glow': 'Свечение',
        'fill': 'Заливка', 'stripe': 'Одноцветная рамка', 'scale': 'Масштаб', 'scale_fill': 'Масштаб и заливка',
    }),
    'detail_page_animation_type': ('Вход и выход со страницы игры', {
        'inherit': 'Как в базовой теме', 'fade': 'Появление и затухание', 'bounce': 'Пружина',
        'slide_left': 'Сдвиг влево', 'slide_right': 'Сдвиг вправо',
        'slide_up': 'Сдвиг вверх', 'slide_down': 'Сдвиг вниз',
    }),
}
EXTRA_ANIMATION_OPTIONS = {
    'virtual_keyboard_animation_type': ('Экранная клавиатура', {
        'inherit': 'Как в базовой теме', 'slide': 'Сдвиг', 'fade': 'Появление и затухание',
        'slide_fade': 'Сдвиг с затуханием', 'slide_bounce': 'Сдвиг с пружиной',
    }),
    'preloader': ('Индикатор загрузки', {
        'inherit': 'Как в базовой теме', 'default': 'Кольцо', 'bat': 'Летучая мышь',
        'pulse': 'Импульсы', 'dots': 'Точки', 'wave': 'Волна',
    }),
}
SOUND_LABELS = {
    'navigate': 'Перемещение фокуса',
    'click': 'Нажатие кнопки',
    'back': 'Возврат назад',
    'toggle': 'Переключение настройки',
    'open': 'Открытие страницы или диалога',
    'tab_switch': 'Смена вкладки',
    'game_launch': 'Запуск игры',
    'gamepad_connect': 'Подключение геймпада',
    'gamepad_off': 'Отключение геймпада',
}
DECK_SOUND_EVENTS = {
    'navigate': ('deck_ui_navigation.wav',),
    'click': ('deck_ui_default_activation.wav',),
    'back': ('deck_ui_out_of_game_detail.wav', 'deck_ui_hide_modal.wav'),
    'toggle': ('deck_ui_switch_toggle_on.wav', 'deck_ui_switch_toggle_off.wav'),
    'open': ('deck_ui_into_game_detail.wav', 'deck_ui_show_modal.wav'),
    'tab_switch': ('deck_ui_tab_transition_01.wav',),
    'game_launch': ('deck_ui_launch_game.wav',),
}
FONT_EXTENSIONS = ('.ttf', '.otf')
BOOT_EXTENSIONS = ('.mp4', '.webm', '.mkv')
ASSET_EXTENSIONS = {'boot': BOOT_EXTENSIONS, 'sound': SOUND_EXTENSIONS, 'font': FONT_EXTENSIONS,
                    'icon': SUPPORTED_IMAGE_EXTENSIONS, 'placeholder': ('.png', '.jpg', '.jpeg', '.webp')}

BASES = {
    "dark": ("standart", ("#282a33", "#3f424d", "#ffffff", "#409eff", "#161616")),
    "light": ("standart-light", ("#f8f9fc", "#f0f2f5", "#212529", "#409eff", "#161616")),
}
BASE_CHOICES = {'dark': ('standart', 'classic'), 'light': ('standart-light', 'classic-light')}
ROLES = ("color_bg", "color_surface", "foreground", "color_accent", "color_text_accent_hover")
LABELS = ("Фон", "Панели", "Текст на панелях", "Акцент", "Текст на акценте")
DEFAULT_AUTHOR = "theme-generator"
FIELDS = {
    "name_en": "Название (EN)", "name_ru": "Название (RU)",
    "description_en": "Описание (EN)", "description_ru": "Описание (RU)",
    "author": "Автор", "author_link": "Ссылка на автора",
}


def theme_options(selection, palette):
    values = {}
    for key, (label, choices) in OPTIONS.items():
        value = selection.get(key, next(iter(choices)))
        if value not in choices:
            raise ValueError(f"Неизвестное значение: {label}.")
        values[key] = value
    settings = {
        'LIBRARY_LAYOUT_MODE': values['layout'], 'DETAIL_PAGE_LAYOUT_MODE': values['detail'],
        'DETAIL_PAGE_BG_MODE': values['detail_bg'],
    }
    if values['library_bg'] != 'default':
        settings['LIBRARY_BACKGROUND'] = {'mode': values['library_bg'], 'margins': (0, 0, 0, 0)}
    effects = {}
    for mode in (values['library_bg'], values['detail_bg']):
        effect = mode.removeprefix('static_').removeprefix('click_')
        if effect not in EFFECTS:
            continue
        params = effects.setdefault(effect, EFFECTS[effect].copy())
        if effect in ('snow', 'bat', 'diagnostics'):
            params['color'] = palette['foreground'] if effect == 'snow' else palette['color_accent']
        if mode in ('click_snow', 'click_bat'):
            params['click'] = {'color': palette['color_accent'], 'hit_padding': 4,
                               'duration_seconds': 0.45, 'spread': 26, 'spark_radius': 3, 'spark_count': 8}
    if effects:
        settings['DETAIL_PAGE_BACKGROUNDS'] = {'animation_interval_ms': 30, 'animation_speed': 0.03, **effects}
    return settings


def editable_combo_style(mode):
    # The theme loader inherits constants, but not the parent's formatted QSS strings.
    base = Path(__file__).resolve().parents[1] / 'portprotonqt/themes' / BASES[mode][0]
    base /= 'styles.py' if mode == 'light' else 'styles/base.py'
    source = base.read_text(encoding='utf-8')
    for node in ast.parse(source).body:
        if not isinstance(node, ast.Assign) or not isinstance(node.targets[0], ast.Name):
            continue
        if node.targets[0].id == 'COMBOBOX_STYLE':
            template = ast.get_source_segment(source, node)
            return '\n'.join((
                'from portprotonqt.theme_manager import ThemeManager',
                'from portprotonqt.config import ui_config',
                'theme_manager = ThemeManager()',
                'current_theme_name = ui_config.get_theme()',
                template + ''' f"""
    QComboBox:editable:enabled, QComboBox:editable:enabled QLineEdit {{
        background: {color_surface};
        color: {color_text};
        selection-background-color: {color_accent};
        selection-color: {color_text_accent_hover};
    }}
    QComboBox QAbstractItemView {{
        color: {color_text};
        selection-background-color: {color_accent};
        selection-color: {color_text_accent_hover};
    }}
"""'''.replace('{color_text}', '{color_text_dark}' if mode == 'light' else '{color_text}'),
            ))
    raise ValueError('В базовой теме не найден COMBOBOX_STYLE.')


def mix(first, second, weight):
    a = QColor(first).getRgb()[:3]
    b = QColor(second).getRgb()[:3]
    return QColor(*(round(x + (y - x) * weight) for x, y in zip(a, b, strict=True))).name()


def theme_colors(palette, mode):
    bg, surface, text, accent, ink = (palette[key] for key in ROLES)
    secondary = palette.get('secondary', mix(accent, text, 0.22))
    nav = mix(bg, secondary, 0.34)
    if contrast(QColor(nav), QColor(text)) < 4.5:
        nav = mix(bg, secondary, 0.12)
    elevated = mix(surface, secondary, 0.12)
    muted = mix(surface, text, 0.76)
    disabled = mix(surface, text, 0.55)
    colors = {
        'color_bg': bg, 'color_surface': surface, 'color_accent': accent, 'color_text_accent_hover': ink,
        'color_text_dark' if mode == 'light' else 'color_text': text,
        'color_text_muted': muted, 'color_bg_darker': QColor(bg).darker(112).name(),
        'color_surface_elevated': elevated, 'color_surface_hover': mix(surface, accent, 0.21),
        'color_nav_background': nav, 'color_nav_inactive': mix(nav, text, 0.83),
        'color_preloader': accent, 'color_favorite_star': secondary,
        'color_border_input': mix(surface, text, 0.43), 'color_border_focus': accent,
        'color_combo_disabled_bg': mix(bg, surface, 0.65), 'color_combo_disabled_border': mix(surface, text, 0.18),
        'color_combo_disabled_text': disabled, 'color_disabled_text': disabled,
        'color_library_gradient_start': mix(bg, accent, 0.13), 'color_library_gradient_end': nav,
        'color_slider_handle': secondary, 'color_slider_groove_bg': mix(surface, text, 0.18),
        'color_checkbox_unchecked_bg': mix(surface, text, 0.26), 'color_checkbox_hover_bg': mix(surface, accent, 0.55),
        'color_scrollbar_handle': mix(text, secondary, 0.56), 'color_separator': mix(surface, text, 0.29),
        'color_overlay': 'rgba(%d, %d, %d, 0.9)' % QColor(bg).getRgb()[:3],
        'color_detail_overlay': 'rgba(%d, %d, %d, 0.9)' % QColor(nav).getRgb()[:3],
    }
    colors.update({key: palette[key] for key in KVANTUM_COLORS.values() if key in palette})
    return colors


def action_styles(colors, foreground):
    accent = colors['color_accent']
    ink = colors['color_text_accent_hover']
    return {
        'NAV_WIDGET_STYLE': f"QWidget {{ background: {colors['color_nav_background']}; border: none; }}",
        'ACTION_BUTTON_STYLE': f"""
            QPushButton {{ background: {colors['color_surface']}; color: {foreground}; padding: 8px 16px;
                border: 1px solid {colors['color_border_input']}; border-radius: 8px; font-weight: bold; }}
            QPushButton:hover:enabled, QPushButton:focus:enabled, QPushButton:checked:enabled,
            QPushButton:pressed:enabled {{ background: {accent}; color: {ink}; border-color: {accent}; }}
            QPushButton:disabled {{ background: {colors['color_combo_disabled_bg']};
                color: {colors['color_combo_disabled_text']}; border-color: {colors['color_combo_disabled_border']}; }}
        """,
        'PLAY_BUTTON_STYLE': f"""
            QPushButton {{ background: {colors['color_nav_background']}; color: {foreground};
                border: 1px solid {colors['color_border_input']}; border-radius: 10px;
                min-width: 120px; min-height: 40px; font-weight: bold; margin-top: 15px; }}
            QPushButton:hover:enabled, QPushButton:focus:enabled, QPushButton:pressed:enabled {{
                background: {accent}; color: {ink}; border-color: {accent}; }}
            QPushButton:disabled {{ background: {colors['color_combo_disabled_bg']};
                color: {colors['color_combo_disabled_text']}; border-color: {colors['color_combo_disabled_border']}; }}
        """,
        'ICON_COLORS': {
            **dict.fromkeys(('play', 'stop', 'settings', 'edit', 'search', 'addgame', 'update', 'save'), foreground),
            '*_hover': ink, '*_focused': ink, '*_pressed': ink,
            '*_disabled': colors['color_combo_disabled_text'],
        },
        'DETAIL_PAGE_GRADIENT': [(0.0, colors['color_library_gradient_start']),
                                 (0.52, colors['color_bg']), (1.0, colors['color_nav_background'])],
    }


def base_theme_name(mode, selection):
    name = selection.get('base', BASES[mode][0])
    if name not in BASE_CHOICES[mode]:
        raise ValueError(f'Неподдерживаемая базовая тема: {name}.')
    return name


def animation_settings(selection, theme, accent=None):
    changes = {}
    for key, (label, choices) in (ANIMATION_OPTIONS | EXTRA_ANIMATION_OPTIONS).items():
        value = selection.get(key, 'inherit')
        if value not in choices:
            raise ValueError(f'Неизвестное значение: {label}.')
        if value != 'inherit':
            changes[key] = value
    settings = {}
    if 'preloader' in changes:
        preloader = {**getattr(theme, 'PRELOADER', {}), 'style': changes.pop('preloader')}
        if preloader['style'] == 'bat' and accent is not None:
            preloader['bat_color'] = accent
        settings['PRELOADER'] = preloader
    if 'virtual_keyboard_animation_type' in changes:
        settings['virtual_keyboard_animation_type'] = changes.pop('virtual_keyboard_animation_type')
    if changes:
        settings['GAME_CARD_ANIMATION'] = {**theme.GAME_CARD_ANIMATION, **changes}
    return settings


def theme_values(mode, palette, selection, base_theme=None):
    colors = theme_colors(palette, mode)
    values = theme_options(selection, palette)
    if any(key in selection for key in (ANIMATION_OPTIONS | EXTRA_ANIMATION_OPTIONS)):
        base_theme = base_theme if base_theme is not None else load_theme(base_theme_name(mode, selection))
        values.update(animation_settings(selection, base_theme, colors['color_accent']))
    return values | colors | action_styles(colors, palette['foreground'])


def asset_destination(slot, source):
    kind, name = slot
    source = Path(source)
    suffix = source.suffix.lower()
    if kind not in ASSET_EXTENSIONS or suffix not in ASSET_EXTENSIONS[kind]:
        raise ValueError(f'Неподдерживаемый формат: {source.name}')
    if source.is_symlink() or not source.is_file() or not source.stat().st_size:
        raise ValueError(f'Файл недоступен: {source.name}')
    if kind == 'boot':
        return f'bootanimation{suffix}'
    if kind == 'sound' and name in SOUND_EVENTS and is_safe_sound_file(str(source)):
        return f'sounds/{name}{suffix}'
    if kind == 'font' and Path(name).name == name and Path(name).suffix.lower() == suffix and is_safe_font_file(str(source)):
        return f'fonts/{name}'
    if kind in ('icon', 'placeholder') and re.fullmatch(r'[\w.-]+', name) and is_safe_image_file(str(source)):
        return f'images/icons/{name}{suffix}'
    raise ValueError(f'Ресурс не прошёл проверку: {source.name}')


def inherited_assets(theme_name):
    catalog = {('boot', 'bootanimation'): find_boot_video(theme_name),
               ('placeholder', 'placeholder'): None}
    for name, path in sorted(build_icon_cache(theme_name).items()):
        if 'screenshots' not in Path(path).parts:
            catalog['placeholder' if name == 'placeholder' else 'icon', name] = path
    sound_dirs = _resolve_sound_dirs(theme_name)
    for name in sorted(SOUND_EVENTS):
        paths = (Path(folder) / f'{name}{suffix}' for folder in sound_dirs for suffix in SOUND_EXTENSIONS)
        catalog['sound', name] = next((str(path) for path in paths if is_safe_sound_file(str(path))), None)
    for parent in _get_theme_resource_chain(theme_name):
        folder = _find_theme_folder(parent)
        if folder:
            for path in sorted((Path(folder) / 'fonts').glob('*')):
                if path.suffix.lower() in FONT_EXTENSIONS:
                    catalog.setdefault(('font', path.name), str(path))
    return catalog


def export_theme(path, slug, metadata, palettes, options=None, screenshots=None, assets=None):
    if not re.fullmatch(r"[a-z0-9]+(?:[-_][a-z0-9]+)*", slug):
        raise ValueError("ID темы: строчные латинские буквы, цифры, дефисы и подчёркивания.")
    if slug in {"standart", "standart-light", "classic", "classic-light"}:
        raise ValueError("Этот ID зарезервирован для встроенной темы.")
    if not metadata.get("name_en", "").strip():
        raise ValueError("Укажите название (EN).")
    if not palettes or any(variant not in BASES for variant in palettes):
        raise ValueError("Выберите хотя бы один вариант оформления.")
    if any(not re.fullmatch(r"#[0-9a-fA-F]{6}", color)
           for palette in palettes.values() for color in palette.values()):
        raise ValueError("Введите цвета в формате #rrggbb.")
    ids = {"dark": slug, "light": f"{slug}-light"}
    info = ConfigParser(interpolation=None)
    info["Metainfo"] = {
        **{key: metadata.get(key, DEFAULT_AUTHOR if key == "author" else "").strip().replace("%", "%%")
           for key in FIELDS},
        **{f"{mode}_variant": ids[mode] if mode in palettes else "" for mode in BASES},
    }
    ini = StringIO()
    info.write(ini)
    payload = {}
    resource_files = {}
    for mode, palette in palettes.items():
        selection = (options or {}).get(mode, {})
        base = base_theme_name(mode, selection)
        styles = [f'THEME_INHERITS = {base!r}']
        values = theme_values(mode, palette, selection)
        for slot, source in (assets or {}).get(mode, {}).items():
            destination = asset_destination(slot, source)
            resource_files[f'{ids[mode]}/{destination}'] = source
        styles.extend(f'{key} = {pformat(value, sort_dicts=False)}' for key, value in values.items())
        styles.append(editable_combo_style(mode))
        payload[f"{ids[mode]}/styles.py"] = "\n".join(styles) + "\n"
        payload[f"{ids[mode]}/metainfo.ini"] = ini.getvalue()
    if str(path).lower().endswith('.tar.gz'):
        if 'dark' in palettes and ('light' in slug or (len(palettes) == 2 and 'dark' in slug)):
            raise ValueError('Для распознавания вариантов на сайте используйте ID без слов dark и light.')
        files = {name: text.encode('utf-8') for name, text in payload.items()}
        screenshots = screenshots or {}
        counts = {len(screenshots.get(mode, [])) for mode in palettes}
        if 0 in counts or len(counts) != 1:
            raise ValueError('Для каждого варианта нужно одинаковое число скриншотов (не менее одного).')
        for mode in palettes:
            for index, image in enumerate(screenshots[mode]):
                reader = QImageReader(str(image))
                fmt = bytes(reader.format()).decode('ascii')
                if fmt not in ('png', 'jpeg', 'webp') or reader.read().isNull():
                    raise ValueError(f'Не удалось прочитать скриншот: {image}')
                files[f'{ids[mode]}/images/screenshots/{index:03d}.{fmt}'] = Path(image).read_bytes()
        with tarfile.open(path, 'x:gz') as archive:
            for name, data in files.items():
                entry = tarfile.TarInfo(name)
                entry.size = len(data)
                archive.addfile(entry, BytesIO(data))
            for name, source in resource_files.items():
                with Path(source).open('rb') as stream:
                    entry = tarfile.TarInfo(name)
                    entry.size = Path(source).stat().st_size
                    archive.addfile(entry, stream)
        return
    with ZipFile(path, "x", compression=ZIP_DEFLATED) as archive:
        for name, text in payload.items():
            archive.writestr(name, text)
        for name, source in resource_files.items():
            archive.write(source, name)


GTK_PALETTE_FILES = ('gtk-4.0/gtk.css', 'gtk-3.0/gtk.css', 'gtk.css',
                     'gtk-4.0/gtk-dark.css', 'gtk-3.0/gtk-dark.css', 'gtk-dark.css',
                     'common/gtk-4.0/sass/_colors.scss', 'common/gtk-3.0/sass/_colors.scss')
PALETTE_MAX_BYTES = 8 * 1024 * 1024


def gtk_archive_variants(path: Path) -> dict[str, tarfile.TarInfo]:
    variants: dict[Path, tuple[int, tarfile.TarInfo]] = {}
    with tarfile.open(path, 'r:*') as archive:
        for member in archive:
            source = Path(member.name)
            if (not member.isfile() or member.size > PALETTE_MAX_BYTES
                    or source.is_absolute() or '..' in source.parts):
                continue
            for priority, relative in enumerate(GTK_PALETTE_FILES):
                parts = Path(relative).parts
                if source.parts[-len(parts):] != parts:
                    continue
                root = source.parents[len(parts) - 1]
                if root not in variants or priority < variants[root][0]:
                    variants[root] = (priority, member)
                break
    if not variants:
        raise ValueError('В архиве не найдены палитры GTK.')
    names = Counter(root.name for root in variants)
    return {root.name if names[root.name] == 1 and root.name else str(root): variants[root][1]
            for root in sorted(variants)}


def theme_variants(folder):
    candidates = ('colors.toml', *GTK_PALETTE_FILES)
    packaged = folder / 'usr/share/themes'
    variants = {}
    for root in (folder, *sorted(folder.iterdir()), *(sorted(packaged.iterdir()) if packaged.is_dir() else ())):
        if not root.is_dir():
            continue
        for relative in candidates:
            if (root / relative).is_file():
                variants[root.name] = root / relative
                break
        if root == folder and variants:
            break
    for pattern in ('color-schemes/*.colors', '*.colors', 'Kvantum/*/*.kvconfig', '*/*.kvconfig', '*.kvconfig'):
        for path in sorted(folder.glob(pattern)):
            if path.is_file():
                variants[str(path.relative_to(folder))] = path
    if not variants:
        raise ValueError('Не найдены темы GTK, KDE (.colors), Kvantum (.kvconfig) или Omarchy (colors.toml).')
    return variants


def wallpaper_palette(path, mode):
    reader = QImageReader(str(path))
    size = reader.size()
    if size.width() * size.height() > 40_000_000:
        raise ValueError('Размер обоев превышает 40 Мп.')
    if max(size.width(), size.height()) > 256:
        reader.setScaledSize(size.scaled(256, 256, Qt.AspectRatioMode.KeepAspectRatio))
    sample = reader.read()
    if sample.isNull():
        raise ValueError(reader.errorString())
    counts = Counter()
    representatives = {}
    for y in range(sample.height()):
        for x in range(sample.width()):
            pixel = sample.pixel(x, y)
            if pixel >> 24 < 128:
                continue
            bucket = pixel & 0xf8f8f8
            counts[bucket] += 1
            representatives[bucket] = pixel
    if not counts:
        raise ValueError('В изображении нет непрозрачных цветов.')
    threshold = min(counts.total() * 0.001, max(counts.values()))
    swatches = [QColor.fromRgb(representatives[key]) for key, count in counts.most_common(32)
                if count >= threshold]
    dark = mode == 'dark'
    bg = next((c for c in swatches if (c.lightness() < 128) == dark), None)
    if bg is None:
        bg = QColor.fromHsl(swatches[0].hslHue(), swatches[0].hslSaturation(), 42 if dark else 235)
    direction = 1 if dark else -1
    surface = next((c for c in swatches if 12 <= direction * (c.lightness() - bg.lightness()) <= 48), None)
    if surface is None:
        surface = QColor.fromHsl(bg.hslHue(), bg.hslSaturation(), bg.lightness() + direction * 22)
    accent = max(swatches, key=lambda c: direction * (c.lightness() - bg.lightness()) + c.saturation() * 0.5)
    if contrast(accent, bg) < 3:
        accent = QColor.fromHsl(accent.hslHue(), accent.hslSaturation(), 220 if dark else 35)
    inks = [*swatches, QColor('white'), QColor('black')]
    text = next((c for c in inks if min(contrast(c, bg), contrast(c, surface)) >= 4.5), None)
    if text is None:
        text = QColor('white' if dark else 'black')
        bg = QColor.fromHsl(bg.hslHue(), bg.hslSaturation(), 42 if dark else 235)
        surface = QColor.fromHsl(bg.hslHue(), bg.hslSaturation(), 62 if dark else 215)
    button = next(c for c in inks if contrast(c, accent) >= 4.5)
    palette = dict(zip(ROLES, (c.name() for c in (bg, surface, text, accent, button)), strict=True))
    # Small vivid details can fall below the dominant swatch threshold. Ignore isolated pixels.
    hues = Counter()
    strongest = {}
    for bucket, count in counts.items():
        color = QColor.fromRgb(representatives[bucket])
        rgb = color.getRgb()[:3]
        chroma = max(rgb) - min(rgb)
        if chroma < 80 or contrast(color, bg) < 2:
            continue
        hue = (color.hue() + 10) % 360 // 20
        hues[hue] += count
        strongest[hue] = max(strongest.get(hue, (0, '')), (chroma, color.name()))
    if hues:
        hue, count = hues.most_common(1)[0]
        if count >= 3:
            palette['secondary'] = strongest[hue][1]
    return palette


def contrast(first, second):
    def luminance(color):
        return sum(weight * (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4)
                   for weight, v in zip((0.2126, 0.7152, 0.0722), color.getRgbF()[:3], strict=True))
    low, high = sorted((luminance(first), luminance(second)))
    return (high + 0.05) / (low + 0.05)


KVANTUM_COLORS = {
    'button-focused': 'color_surface_hover', 'checkbox-normal': 'color_checkbox_unchecked_bg',
    'checkbox-focused': 'color_checkbox_hover_bg', 'slidercursor-tickless-normal': 'color_slider_handle',
    'slider-normal-left': 'color_slider_groove_bg',
}


def kvantum_colors(path, backdrop):
    if not path.is_file():
        return {}
    with path.open(encoding='utf-8-sig') as source:
        text = source.read(4 * 1024 * 1024 + 1)
    if len(text) > 4 * 1024 * 1024 or '<!DOCTYPE' in text:
        return {}
    try:
        root = ElementTree.fromstring(text)
    except ElementTree.ParseError:
        return {}
    colors = {}
    for element in root.iter():
        role = KVANTUM_COLORS.get(element.get('id'))
        if not role:
            continue
        for shape in element.iter():
            if shape.tag.rsplit('}', 1)[-1] not in ('path', 'rect', 'circle'):
                continue
            attrs = dict(shape.attrib)
            for item in shape.get('style', '').split(';'):
                key, _, value = item.partition(':')
                attrs[key.strip()] = value.strip()
            fill = QColor(attrs.get('fill', 'black'))
            try:
                alpha = float(attrs.get('opacity', 1)) * float(attrs.get('fill-opacity', 1))
            except ValueError:
                continue
            if fill.isValid() and 0.01 <= alpha <= 1:
                r, g, b, _ = fill.getRgb()
                colors[role] = portable_color(f'rgba({r},{g},{b},{alpha:.6f})', backdrop)
                break
    return colors


def omarchy_palette(colors: dict) -> dict[str, str]:
    def color(key: str) -> str:
        value = colors[key]
        if not isinstance(value, str) or not re.fullmatch(r'#[0-9a-fA-F]{6}', value):
            raise ValueError(f'Некорректный цвет Omarchy: {key}.')
        return value.lower()

    for key in ('background', 'foreground', 'accent'):
        if key not in colors:
            raise ValueError(f'Отсутствует цвет Omarchy: {key}.')
    bg, text, accent = (color(key) for key in ('background', 'foreground', 'accent'))
    surface = color('lighter_background') if 'lighter_background' in colors else mix(bg, text, 0.12)
    ink = max(('#000000', '#ffffff'), key=lambda value: contrast(QColor(value), QColor(accent)))
    palette = dict(zip(ROLES, (bg, surface, text, accent, ink), strict=True))
    for key in ('cyan', 'color6'):
        if key in colors:
            palette['secondary'] = color(key)
            break
    return palette


def noctalia_palette(data: object, mode: str) -> dict[str, str]:
    if not isinstance(data, dict) or data.get('version', 1) not in (1, 2):
        raise ValueError('Неподдерживаемый формат палитры Noctalia.')
    colors = data.get(mode, data.get('dark') if mode == 'light' else None)
    if not isinstance(colors, dict):
        raise ValueError(f'Не найден вариант палитры Noctalia: {mode}.')
    keys = (('surface', 'surface_container', 'on_surface', 'primary', 'on_primary', 'secondary')
            if data.get('version') == 2 else
            ('mSurface', 'mSurfaceVariant', 'mOnSurface', 'mPrimary', 'mOnPrimary', 'mSecondary'))
    palette = {}
    for role, key in zip((*ROLES, 'secondary'), keys, strict=True):
        value = colors.get(key)
        if not isinstance(value, str) or not re.fullmatch(r'#[0-9a-fA-F]{6}', value):
            raise ValueError(f'Отсутствует или некорректен цвет Noctalia: {key}.')
        palette[role] = value.lower()
    return palette


def betterdiscord_palette(text: str, mode: str, *, deckthemes: bool = False) -> dict[str, str]:
    text = re.sub(r'/\*.*?\*/|@import\b[^;]*;', '', text, flags=re.S)
    colors = {}
    palette_selectors = {':root', f'.theme-{mode}'}
    if deckthemes:
        palette_selectors.add('html')
    for selector, block in re.findall(r'(?:^|(?<=[{}]))([^{}]+)\{([^{}]*)\}', text):
        selectors = {part.strip() for part in selector.strip().removeprefix(':is(').removesuffix(')').split(',')}
        if selectors & palette_selectors:
            colors.update(re.findall(r'(?:^|;)\s*(--[\w-]+)\s*:\s*([^;]+)', block))

    def resolve(keys: tuple[str, ...], backdrop: str | None = None) -> str | None:
        for key in keys:
            value = colors.get(key, '').strip()
            seen = set()
            while (alias := re.fullmatch(r'var\(\s*(--[\w-]+)\s*\)', value)) and value not in seen:
                seen.add(value)
                value = colors.get(alias[1], '').strip()
            if value:
                try:
                    return portable_color(value, backdrop)
                except ValueError:
                    continue
        return None

    defaults = dict(zip(ROLES, BASES[mode][1], strict=True))
    if deckthemes:
        accent_keys = ('--custom-sp-color', '--gpColor-Blue', '--accent-color', '--accent', '--main-color')
        secondary_keys = ('--custom-sp-color2', '--accent-alt', '--hover-color')
        bg_keys = ('--gpBackground-Dark', '--gpSystemDarkGrey', '--background-color', '--background-primary')
        surface_keys = ('--gpSystemDarkerGrey', '--surface-color', '--background-secondary')
        text_keys = ('--gpColor-White', '--gpSystemLightGrey', '--text-color', '--text-primary')
    else:
        accent_keys = ('--main-color', '--accent', '--brand-500', '--brand-experiment')
        secondary_keys = ('--accent-alt', '--hover-color')
        bg_keys = ('--background-solid', '--background-primary', '--background-base-lowest')
        surface_keys = ('--background-solid-dark', '--background-secondary', '--card-shading')
        text_keys = ('--normal-text', '--text-normal', '--text-default')
    accent = resolve(accent_keys)
    bg = resolve(bg_keys)
    if not accent and not bg:
        if deckthemes:
            raise ValueError('В теме DeckThemes нет поддерживаемых цветов фона или акцента. '
                             'Изменения интерфейса Steam, например масштаб карусели, не импортируются.')
        raise ValueError('В файле BetterDiscord нет поддерживаемого цвета фона или акцента.')
    bg = bg or defaults['color_bg']
    surface = resolve(surface_keys, bg)
    foreground = resolve(text_keys, bg) or defaults['foreground']
    accent = accent or defaults['color_accent']
    ink = max(('#000000', '#ffffff'), key=lambda value: contrast(QColor(value), QColor(accent)))
    palette = dict(zip(ROLES, (bg, surface or mix(bg, foreground, 0.12), foreground, accent, ink), strict=True))
    if secondary := resolve(secondary_keys, bg):
        palette['secondary'] = secondary
    return palette


def deckthemes_sounds(path: Path, directory: Path) -> dict[tuple[str, str], str] | None:
    with ZipFile(path) as archive:
        packs = [entry for entry in archive.infolist() if Path(entry.filename).name == 'pack.json']
        if not packs:
            return None
        if len(packs) != 1 or packs[0].file_size > 1024 * 1024:
            raise ValueError('В ZIP должен быть один файл pack.json размером до 1 МиБ.')
        pack = packs[0]
        data = orjson.loads(archive.read(pack))
        if not isinstance(data, dict) or data.get('music') is True:
            raise ValueError('Поддерживаются только пакеты звуков интерфейса DeckThemes.')
        mappings, ignored = data.get('mappings', {}), data.get('ignore', [])
        if not isinstance(mappings, dict) or not isinstance(ignored, list):
            raise ValueError('Некорректные списки mappings или ignore в pack.json.')
        base = Path(pack.filename).parent
        sounds = {}
        for event, names in DECK_SOUND_EVENTS.items():
            for name in names:
                if name in ignored:
                    continue
                alternatives = mappings.get(name, [name])
                if isinstance(alternatives, list):
                    source = deckthemes_sound_file(archive, base, alternatives, directory / event)
                    if source:
                        sounds['sound', event] = source
                        break
        if not sounds:
            raise ValueError('В пакете DeckThemes нет совместимых звуков интерфейса.')
        return sounds


def deckthemes_sound_file(archive: ZipFile, base: Path, alternatives: list, destination: Path) -> str | None:
    for name in alternatives:
        if not isinstance(name, str):
            continue
        relative = Path(name)
        suffix = relative.suffix.lower()
        if suffix not in SOUND_EXTENSIONS or relative.is_absolute() or '..' in relative.parts:
            continue
        try:
            entry = archive.getinfo((base / relative).as_posix())
        except KeyError:
            continue
        if entry.file_size > MAX_SOUND_FILE_SIZE:
            continue
        target = destination.with_suffix(suffix)
        target.write_bytes(archive.read(entry))
        if is_safe_sound_file(str(target)):
            return str(target)
        raise ValueError(f'Некорректный звуковой файл DeckThemes: {name}')
    return None


def deckthemes_palette(path: Path, mode: str) -> dict[str, str]:
    limit = 8 * 1024 * 1024
    try:
        with ZipFile(path) as archive:
            manifests = [entry for entry in archive.infolist() if Path(entry.filename).name == 'theme.json']
            if len(manifests) != 1 or manifests[0].file_size > limit:
                raise ValueError('В ZIP DeckThemes должен быть один файл theme.json размером до 8 МиБ.')
            manifest = manifests[0]
            data = orjson.loads(archive.read(manifest))
            inject = data.get('inject') if isinstance(data, dict) else None
            if not isinstance(inject, dict):
                raise ValueError('В theme.json DeckThemes нет списка стилей inject.')
            styles = list(inject)
            patches = data.get('patches')
            if isinstance(patches, dict):
                for patch in patches.values():
                    if not isinstance(patch, dict):
                        continue
                    values, default = patch.get('values'), patch.get('default')
                    if isinstance(values, dict) and isinstance(default, str):
                        selected = values.get(default)
                        if isinstance(selected, dict):
                            styles.extend(selected)
            css = []
            remaining = limit
            for name in styles:
                relative = Path(name)
                if relative.suffix.lower() != '.css' or relative.is_absolute() or '..' in relative.parts:
                    continue
                entry = archive.getinfo((Path(manifest.filename).parent / relative).as_posix())
                remaining -= entry.file_size
                if remaining < 0:
                    raise ValueError('Стили темы DeckThemes превышают 8 МиБ.')
                css.append(archive.read(entry).decode('utf-8-sig'))
    except (BadZipFile, KeyError, RuntimeError, UnicodeError, orjson.JSONDecodeError) as error:
        raise ValueError(f'Не удалось прочитать ZIP DeckThemes: {error}') from error
    return betterdiscord_palette('\n'.join(css), mode, deckthemes=True)


def read_external_palette(path, mode='dark', *, member: tarfile.TarInfo | None = None):
    if member is not None or path.name.lower().endswith(('.tar.gz', '.tar.xz', '.tgz', '.txz')):
        if member is None:
            member = next(iter(gtk_archive_variants(path).values()))
        with tarfile.open(path, 'r:*') as archive:
            source = archive.extractfile(member)
            if source is None:
                raise ValueError('Не удалось прочитать палитру GTK из архива.')
            with source:
                text = source.read(PALETTE_MAX_BYTES + 1).decode('utf-8-sig')
        return parse_external_palette(Path(member.name), text, mode)
    if path.is_dir():
        variants = theme_variants(path)
        path = variants.get(path.name, next(iter(variants.values())))
    if path.suffix.lower() == '.zip':
        return deckthemes_palette(path, mode)
    if path.suffix.lower() in {'.jpg', '.jpeg', '.png', '.webp'}:
        return wallpaper_palette(path, mode)
    with path.open(encoding="utf-8-sig") as source:
        text = source.read(PALETTE_MAX_BYTES + 1)
    return parse_external_palette(path, text, mode)


def parse_external_palette(path: Path, text: str, mode: str) -> dict[str, str]:
    if len(text) > PALETTE_MAX_BYTES:
        raise ValueError("Файл палитры слишком большой (максимум 8 МиБ).")
    if path.suffix.lower() == '.json':
        try:
            data = orjson.loads(text)
        except orjson.JSONDecodeError as error:
            raise ValueError(f'Некорректный JSON палитры Noctalia: {error}') from error
        return noctalia_palette(data, mode)
    if path.name.lower().endswith('.theme.css'):
        return betterdiscord_palette(text, mode)
    if path.suffix.lower() == '.toml':
        return omarchy_palette(tomllib.loads(text))
    if path.name == '_colors.scss':
        values = sass_palette_values(text, mode)
    elif path.suffix.lower() == ".css":
        text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
        colors = dict(re.findall(r"@define-color\s+([\w-]+)\s+([^;]+);", text))
        def resolve(*keys):
            value = next((colors[key].strip() for key in keys if key in colors), '')
            seen = set()
            while value.startswith('@') and value not in seen:
                seen.add(value)
                value = colors.get(value[1:], '').strip()
            return value

        values = [resolve('theme_bg_color', 'window_bg_color'),
                  resolve('theme_base_color', 'view_bg_color', 'card_bg_color'),
                  resolve('theme_fg_color', 'window_fg_color'),
                  resolve('accent_bg_color', 'theme_selected_bg_color', 'accent_color'),
                  resolve('accent_fg_color', 'theme_selected_fg_color')]
        if values[0].lower() == values[1].lower() and resolve('borders').startswith('rgba('):
            values[1] = resolve('borders')
    else:
        config = ConfigParser(interpolation=None)
        config.read_string(text)
        if path.suffix.lower() == ".kvconfig":
            values = [config.get("GeneralColors", key, fallback="") for key in (
                "window.color", "base.color", "text.color", "highlight.color", "highlight.text.color",
            )]
        elif path.suffix.lower() == ".colors":
            values = [config.get(f"Colors:{group}", key, fallback="") for group, key in (
                ("Window", "BackgroundNormal"), ("View", "BackgroundNormal"),
                ("View", "ForegroundNormal"), ("Selection", "BackgroundNormal"),
                ("Selection", "ForegroundNormal"),
            )]
        else:
            raise ValueError("Выберите GTK CSS, KDE .colors, Kvantum .kvconfig или Omarchy colors.toml.")
        button = (config.get('GeneralColors', 'button.color', fallback='') if path.suffix.lower() == '.kvconfig'
                  else config.get('Colors:Button', 'BackgroundNormal', fallback=''))
        if button:
            bg = portable_color(values[0], None)
            surface = portable_color(values[1], bg)
            if contrast(QColor(bg), QColor(surface)) < 1.1:
                values[1] = button
    palette = {}
    for role, value in zip(ROLES, values, strict=True):
        backdrop = palette.get({
            "color_surface": "color_bg", "foreground": "color_surface",
            "color_text_accent_hover": "color_accent",
        }.get(role))
        palette[role] = portable_color(value, backdrop)
    if path.suffix.lower() == '.kvconfig':
        palette.update(kvantum_colors(path.with_suffix('.svg'), palette['color_bg']))
    return palette


def sass_palette_values(text: str, mode: str) -> list[str]:
    # Read Arc's palette declarations without running a Sass compiler.
    text = re.sub(r'/\*.*?\*/|//[^\n]*', '', text, flags=re.S)
    colors = dict(re.findall(r'^\s*\$([\w-]+):\s*([^;]+);', text, flags=re.M))
    values = []
    for key in ('bg_color', 'base_color', 'fg_color', 'selected_bg_color', 'selected_fg_color'):
        value = colors.get(key, '').strip()
        conditional = re.fullmatch(r'''if\(\s*\$variant\s*(!=|==)\s*['"]dark['"]\s*,\s*([^,]+),\s*([^,()]+)\s*\)''', value)
        if conditional:
            matches = (mode == 'dark') == (conditional[1] == '==')
            value = conditional[2 if matches else 3].strip()
        values.append(value)
    return values


def portable_color(value, backdrop):
    value = value.strip()
    match = re.fullmatch(r"rgb\(\s*([^()]+)\s*\)|rgba\(\s*([^()]+)\s*\)", value)
    components = (match.group(1) or match.group(2)) if match else value
    if re.fullmatch(r"\d{1,3}\s*,\s*\d{1,3}\s*,\s*\d{1,3}(?:\s*,\s*(?:\d{1,3}(?:\.\d+)?|\.\d+))?", components):
        channels = components.split(",")
        rgb = [int(channel) for channel in channels[:3]]
        alpha = (float(channels[3]) if match else int(channels[3]) / 255) if len(channels) == 4 else 1
        if all(0 <= channel <= 255 for channel in rgb) and 0 <= alpha <= 1:
            if alpha == 1:
                return QColor(*rgb).name()
            if backdrop:
                base = QColor(backdrop).getRgb()[:3]
                return QColor(*(round(src * alpha + dst * (1 - alpha))
                                for src, dst in zip(rgb, base, strict=True))).name()
    elif not match:
        color = QColor(value)
        if color.isValid() and color.alpha() == 255:
            return color.name()
    raise ValueError(f"Нет поддерживаемого значения цвета: {value[:80] or 'пустое поле'}.")


PREVIEW_ICONS = Path(__file__).resolve().parents[1] / 'portprotonqt/themes/standart/images/icons'
PREVIEW_GAMES = (
    ('Путешествие', 'Приключения', 'steam', '▲'),
    ('Орбита', 'Космос', 'gog', '◉'),
    ('Горизонт', 'Открытый мир', 'egs', '◆'),
    ('Перевал', 'Гонки', 'portproton', '▼'),
    ('Полярная ночь', 'Выживание', 'steam', '✦'),
    ('Глубина', 'Головоломка', 'native', '≈'),
    ('Маяк', 'Исследование', 'gog', '◈'),
    ('Тихий лес', 'Симулятор', 'native', '♠'),
    ('Сигнал', 'Стратегия', 'egs', '◎'),
)


def preview_icon(name, color, resources=None):
    source = (resources or {}).get(('icon', Path(name).name)) or str(PREVIEW_ICONS / f'{name}.svg')
    icon = QIcon(source)
    if Path(source).suffix.lower() != '.svg':
        return icon
    image = icon.pixmap(24, 24)
    if image.isNull():
        return icon
    with QPainter(image) as painter:
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
        painter.fillRect(image.rect(), QColor(color))
    return QIcon(image)


def preview_cover(index, palette, resources):
    if index == len(PREVIEW_GAMES) - 1 and (source := resources.get(('placeholder', 'placeholder'))):
        placeholder = QIcon(source).pixmap(240, 150)
        if not placeholder.isNull():
            return placeholder
    image = QPixmap(240, 150)
    gradient = QLinearGradient(0, 0, image.width(), image.height())
    gradient.setColorAt(0, QColor(palette['color_surface']))
    gradient.setColorAt(1, QColor(palette['secondary' if index % 2 else 'color_accent']))
    source = PREVIEW_GAMES[index][2]
    badge = preview_icon(f'platforms/badge_{source}', palette['foreground'], resources).pixmap(24, 24)
    with QPainter(image) as painter:
        painter.fillRect(image.rect(), gradient)
        painter.drawPixmap(image.width() - badge.width() - 8, 8, badge)
        painter.setPen(QColor(palette['foreground']))
        font = painter.font()
        font.setPixelSize(64)
        painter.setFont(font)
        painter.drawText(image.rect(), Qt.AlignmentFlag.AlignCenter, PREVIEW_GAMES[index][3])
    return image


class PreviewCard(AnimatedCard):
    def __init__(self, name, theme):
        super().__init__(objectName='card')
        self.name = name
        self.cover = QToolButton(text=name, objectName='cardCover')
        self.cover.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.cover.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.cover)
        self.table_row = QWidget()
        self.table_row.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.table_layout = QHBoxLayout(self.table_row)
        self.table_cover = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.table_layout.addWidget(self.table_cover)
        self.table_cells = [QLabel(text) for text in (name, '—', '—', '')]
        for cell in self.table_cells:
            self.table_layout.addWidget(cell)
        self.table_row.hide()
        layout.addWidget(self.table_row)
        self.cover_size = QSize()
        self.set_animation_theme(theme, 'grid')

    def set_animation_theme(self, theme, layout, effect='inherit'):
        config = GameCard._get_layout_config(theme, f'GAME_CARD_{layout.upper()}')
        if effect != 'inherit':
            config = {**config, 'card_animation_type': effect}
        if hasattr(self, 'animations'):
            if theme is self.theme and config == self.card_layout_cfg:
                return
            self.card_layout_cfg = config
            self.theme = theme
            self.animations.refresh_theme(theme)
        else:
            self.setup_card_animations(theme, config)

    def update_scale(self):
        self.cover.setIconSize(self.cover_size * self._scale)

    def enterEvent(self, event):
        super().enterEvent(event)
        self._hover_sound_pending = False

    def focusInEvent(self, event):
        self.animations.handle_focus_in_event()
        QFrame.focusInEvent(self, event)

    def hideEvent(self, event):
        self._hovered = self._focused = False
        self.animations.refresh_theme(self.theme)
        super().hideEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
            return
        super().keyPressEvent(event)


class PreviewKeyboardDialog(QDialog, MainWindowControlHintsMixin):
    def __init__(self, parent):
        super().__init__(parent, windowTitle='Экранная клавиатура')
        self.input_manager = SimpleNamespace(gamepad_type=GamepadType.XBOX)


class VariantEdit(QUndoCommand):
    def __init__(self, editor, section, values, label):
        super().__init__(label)
        self.editor = ref(editor)
        self.mode = editor.variants.currentData()
        self.section = section
        self.before = section[self.mode].copy()
        self.after = values.copy()
        self.first = True

    def undo(self):
        self.apply(self.before)

    def redo(self):
        if self.first:
            self.first = False
            self.section[self.mode] = self.after.copy()
        else:
            self.apply(self.after)

    def apply(self, values):
        self.section[self.mode] = values.copy()
        editor = self.editor()
        if editor is None:
            return
        if editor.variants.currentData() == self.mode:
            editor.load_variant()
        else:
            editor.variants.setCurrentIndex(editor.variants.findData(self.mode))


class ThemeEditor(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Редактор тем PortProtonQt")
        self.palettes = {mode: dict(zip(ROLES, values, strict=True))
                         for mode, (_, values) in BASES.items()}
        workspace = QVBoxLayout(self)
        toolbar = QHBoxLayout()
        workspace.addLayout(toolbar)
        self.history = QUndoStack(self)
        for action, shortcut in (
            (self.history.createUndoAction(self, 'Отменить'), QKeySequence.StandardKey.Undo),
            (self.history.createRedoAction(self, 'Повторить'), QKeySequence.StandardKey.Redo),
        ):
            action.setShortcuts(shortcut)
            self.addAction(action)
            button = QToolButton()
            button.setDefaultAction(action)
            toolbar.addWidget(button)
        toolbar.addStretch()
        self.workspace = QSplitter()
        self.workspace.setChildrenCollapsible(False)
        workspace.addWidget(self.workspace, 1)
        navigator = QWidget()
        navigation = QVBoxLayout(navigator)
        navigation.addWidget(QLabel('Экраны'))
        self.screen_list = QListWidget()
        self.screen_list.setMinimumWidth(self.fontMetrics().horizontalAdvance('  Автоустановка  '))
        navigation.addWidget(self.screen_list)
        self.workspace.addWidget(navigator)
        canvas = QWidget()
        right = QVBoxLayout(canvas)
        self.workspace.addWidget(canvas)
        inspector = QWidget()
        left = QVBoxLayout(inspector)
        left.addWidget(QLabel('Свойства темы'))
        inspector_scroll = QScrollArea(widgetResizable=True, frameShape=QFrame.Shape.NoFrame)
        inspector_scroll.setWidget(inspector)
        self.workspace.addWidget(inspector_scroll)
        self.workspace.setStretchFactor(1, 1)
        variants = QFormLayout()
        left.addLayout(variants)
        self.editor_tabs = QTabWidget()
        left.addWidget(self.editor_tabs, 1)
        page = QWidget()
        form = QFormLayout(page)
        self.editor_tabs.addTab(page, 'Палитра и экспорт')
        self.slug = QLineEdit(placeholderText="my-theme")
        form.addRow("ID темы", self.slug)
        self.metadata = {key: QLineEdit() for key in FIELDS}
        self.metadata['author'].setText(DEFAULT_AUTHOR)
        for key, label in FIELDS.items():
            form.addRow(label, self.metadata[key])
        self.variants = QComboBox()
        self.variants.addItem('Тёмный', 'dark')
        self.variants.addItem('Светлый', 'light')
        variants.addRow('Вариант', self.variants)
        self.base = QComboBox()
        variants.addRow('Базовая тема', self.base)
        import_button = QToolButton(text='Импорт…', popupMode=QToolButton.ToolButtonPopupMode.InstantPopup)
        imports = QMenu(import_button)
        import_button.setMenu(imports)
        for source, title in [('folder', 'Папка темы…'), ('gtk_archive', 'Архив GTK…'),
                              ('noctalia', 'Палитра Noctalia…'),
                              ('betterdiscord', 'Тема BetterDiscord…'), ('deckthemes', 'DeckThemes ZIP…'),
                              ('image', 'Обои…')]:
            imports.addAction(title, lambda checked=False, source=source: self.import_palette(source))
        form.addRow(import_button)
        self.both = QCheckBox("Экспортировать оба варианта")
        form.addRow(self.both)
        self.swatches = {}
        self.color_fields = {}
        for role, title in zip((*ROLES, 'secondary'), (*LABELS, 'Второй акцент'), strict=True):
            row = QHBoxLayout()
            field = QLineEdit(accessibleName=title, placeholderText='Авто' if role == 'secondary' else '#RRGGBB')
            field.setToolTip('Цвет в формате #RRGGBB; пустое поле второго акцента — авто')
            field.editingFinished.connect(lambda role=role: self.edit_color(role))
            self.color_fields[role] = field
            row.addWidget(field)
            button = QPushButton(accessibleName=f'Выбрать цвет: {title}')
            button.clicked.connect(lambda checked=False, role=role: self.pick(role))
            self.swatches[role] = button
            row.addWidget(button)
            form.addRow(title, row)
        export = QPushButton("Сохранить ZIP…")
        export.clicked.connect(self.save)
        site = QPushButton('Для сайта (.tar.gz)…')
        site.clicked.connect(lambda: self.save(site=True))
        form.addRow(export, site)

        page = QWidget()
        self.editor_tabs.addTab(page, 'Анимации и макет')
        settings = QFormLayout(page)
        self.options = {mode: {} for mode in BASES}
        self.assets = {mode: {} for mode in BASES}
        self.sound_imports = []
        self.asset_catalogs = {}
        self.controls = {}
        for key, (label, choices) in (OPTIONS | ANIMATION_OPTIONS | EXTRA_ANIMATION_OPTIONS).items():
            combo = QComboBox()
            for value, title in choices.items():
                combo.addItem(title, value)
            settings.addRow(label, combo)
            self.controls[key] = combo
            combo.currentIndexChanged.connect(lambda index, key=key: self.change_option(key))
        self.transition_demo = QPushButton('Открыть / закрыть демо-игру')
        self.transition_demo.clicked.connect(self.demo_transition)
        settings.addRow(self.transition_demo)
        keyboard_demo = QPushButton('Показать экранную клавиатуру')
        keyboard_demo.clicked.connect(self.preview_keyboard)
        settings.addRow(keyboard_demo)
        preloader_demo = QPushButton('Показать индикатор загрузки')
        preloader_demo.clicked.connect(self.preview_preloader)
        settings.addRow(preloader_demo)
        self.build_assets_tab()
        self.build_preview(right)
        self.screen_items = {}
        screens = {**self.tab_titles, 'detail_bg': 'Страница игры', 'widgets': 'Образцы виджетов (редактор)'}
        for key, title in screens.items():
            item = QListWidgetItem(title, self.screen_list)
            item.setData(Qt.ItemDataRole.UserRole, key)
            self.screen_items[key] = item
        self.screen_list.currentItemChanged.connect(self.select_screen)
        self.workspace.setSizes([150, 760, 350])
        self.resize(1280, 800)
        self.variants.currentIndexChanged.connect(self.load_variant)
        self.base.currentIndexChanged.connect(lambda: self.change_option('base'))
        self.load_variant()

    def preview_keyboard(self):
        self.preview_game_settings(show_keyboard=True)

    def preview_preloader(self):
        theme = self.preview_theme()
        config = getattr(theme, 'PRELOADER', {})
        dialog = QDialog(self, windowTitle='Индикатор загрузки')
        layout = QVBoxLayout(dialog)
        preloader = Preloader(color=theme.color_preloader, parent=dialog)
        preloader._config = PRELOADER_DEFAULT | config
        preloader._style = preloader._config['style']
        preloader._speed = preloader._config['speed']
        preloader._line_width = preloader._config['line_width']
        preloader._bat_color = QColor(preloader._config['bat_color'])
        layout.addWidget(preloader)
        dialog.exec()
        dialog.deleteLater()

    def build_assets_tab(self):
        page = QWidget()
        self.editor_tabs.addTab(page, 'Ресурсы')
        form = QFormLayout(page)
        self.asset_kind = QComboBox()
        for kind, text in [('boot', 'Видео запуска'), ('sound', 'Звуки интерфейса'),
                           ('icon', 'Иконки'), ('placeholder', 'Обложка-заглушка'), ('font', 'Шрифты')]:
            self.asset_kind.addItem(text, kind)
        form.addRow('Категория', self.asset_kind)
        self.asset_slot = QComboBox()
        self.asset_slot.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.asset_slot.setMinimumContentsLength(20)
        form.addRow('Ресурс', self.asset_slot)
        self.asset_status = QLabel(wordWrap=True)
        form.addRow(self.asset_status)
        self.asset_image = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        form.addRow(self.asset_image)
        self.asset_replace = QPushButton('Выбрать файл…')
        self.asset_restore = QPushButton('Восстановить наследование')
        self.asset_play = QPushButton('Воспроизвести / показать')
        form.addRow(self.asset_replace)
        form.addRow(self.asset_restore)
        stop_sound = QPushButton('Остановить звук')
        stop_sound.clicked.connect(self.stop_asset_sound)
        form.addRow(self.asset_play, stop_sound)
        self.asset_kind.currentIndexChanged.connect(self.load_asset_slots)
        self.asset_slot.currentIndexChanged.connect(self.update_asset_sample)
        self.asset_replace.clicked.connect(self.choose_asset)
        self.asset_restore.clicked.connect(self.restore_asset)
        self.asset_play.clicked.connect(self.play_asset)
        self.sound_player = None

    def variant_assets(self):
        mode = self.variants.currentData()
        base = base_theme_name(mode, self.options[mode])
        if base not in self.asset_catalogs:
            self.asset_catalogs[base] = inherited_assets(base)
        return self.asset_catalogs[base] | self.assets[mode]

    def load_asset_slots(self, preferred=None):
        kind = self.asset_kind.currentData()
        slot = preferred if isinstance(preferred, tuple) else self.asset_slot.currentData()
        self.asset_slot.blockSignals(True)
        self.asset_slot.clear()
        for key in self.variant_assets():
            if key[0] == kind:
                name = key[1]
                label = f'{SOUND_LABELS[name]} ({name})' if kind == 'sound' and name in SOUND_LABELS else name
                self.asset_slot.addItem(label, key)
        if kind == 'font':
            self.asset_slot.addItem('Добавить шрифт…', ('font', ''))
        index = self.asset_slot.findData(slot)
        self.asset_slot.setCurrentIndex(max(0, index))
        self.asset_slot.blockSignals(False)
        self.update_asset_sample()

    def update_asset_sample(self):
        slot = self.asset_slot.currentData()
        source = self.variant_assets().get(slot)
        replaced = slot in self.assets[self.variants.currentData()]
        status = 'Замена' if replaced else 'Унаследовано'
        self.asset_status.setText(f'{status}: {Path(source).name}' if source else 'Файл не задан')
        self.asset_restore.setEnabled(replaced)
        self.asset_replace.setEnabled(slot is not None)
        kind = self.asset_kind.currentData()
        self.asset_play.setEnabled(bool(source) and kind in ('boot', 'sound', 'font'))
        self.asset_image.setPixmap(QIcon(source).pixmap(168, 112) if source and kind in ('icon', 'placeholder') else QPixmap())

    def choose_asset(self):
        kind, name = self.asset_slot.currentData()
        extensions = (Path(name).suffix.lower(),) if kind == 'font' and name else ASSET_EXTENSIONS[kind]
        patterns = ' '.join(f'*{suffix}' for suffix in extensions)
        source, _ = QFileDialog.getOpenFileName(self, 'Ресурс темы', '', f'Ресурсы ({patterns})')
        if not source:
            return
        slot = kind, name or Path(source).name
        try:
            asset_destination(slot, source)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, 'Ресурсы темы', str(error))
            return
        values = self.assets[self.variants.currentData()] | {slot: source}
        self.record_edit(self.assets, values, 'Замена ресурса')
        self.load_asset_slots(slot)
        self.refresh()

    def restore_asset(self):
        values = self.assets[self.variants.currentData()].copy()
        values.pop(self.asset_slot.currentData(), None)
        self.record_edit(self.assets, values, 'Восстановление ресурса')
        self.load_asset_slots()
        self.refresh()

    def stop_asset_sound(self):
        if self.sound_player is not None:
            self.sound_player.stop()

    def play_preview_sound(self, event: str) -> None:
        self.play_asset(slot=('sound', event))

    def play_asset(self, *, slot: tuple[str, str] | None = None):
        if slot is None:
            slot = self.asset_slot.currentData()
        source = self.variant_assets().get(slot)
        if not source:
            return
        self.stop_asset_sound()
        try:
            if slot[0] == 'sound':
                if self.sound_player is None:
                    self.sound_player = MediaPlayer()
                self.sound_player.play(source)
            elif slot[0] == 'boot':
                self.preview_boot(source)
            elif slot[0] == 'font':
                self.preview_font(source)
        except RuntimeError as error:
            QMessageBox.warning(self, 'Предпросмотр ресурса', str(error))

    def preview_boot(self, source):
        dialog = QDialog(self, windowTitle='Видео запуска · Esc для выхода')
        dialog.resize(720, 405)
        layout = QVBoxLayout(dialog)
        player = BootAnimation(self.preview_theme(), source, dialog)
        layout.addWidget(player)
        player.finished.connect(dialog.accept)
        dialog.show()
        player.start()
        if dialog.isVisible():
            dialog.exec()
        player.finish()
        dialog.deleteLater()

    def preview_font(self, source):
        font_id = QFontDatabase.addApplicationFont(source)
        families = QFontDatabase.applicationFontFamilies(font_id)
        if not families:
            raise RuntimeError('Не удалось загрузить шрифт.')
        dialog = QDialog(self, windowTitle=families[0])
        layout = QVBoxLayout(dialog)
        sample = QLabel('Библиотека игр · PortProtonQt · 1234567890')
        sample.setFont(QFont(families[0], 18))
        layout.addWidget(sample)
        dialog.exec()
        dialog.deleteLater()
        QFontDatabase.removeApplicationFont(font_id)

    def build_preview(self, right):
        self.scene = 'library_bg'
        self.game_index = 0
        self.library_layout = None
        self.base_themes = {}
        self.draft_key = None
        self.detail_transition = DetailPageAnimations(self, self.preview_theme())
        self.preview = QFrame(objectName="preview")
        right.addWidget(self.preview, 1)
        layout = QVBoxLayout(self.preview)
        self.nav = QWidget()
        nav = QHBoxLayout(self.nav)
        nav.setContentsMargins(10, 0, 10, 0)
        nav.setSpacing(10)
        self.tabs = {}
        self.tab_titles = {
            'library_bg': 'Библиотека',
            'autoinstall': 'Автоустановка',
            'wine': 'Настройки Wine',
            'settings': 'Настройки PPQT',
            'system': 'Система',
            'themes': 'Темы',
            'downloads': 'Загрузки',
        }
        for key, label in self.tab_titles.items():
            tab = NavLabel(label)
            tab.setCheckable(True)
            tab.clicked.connect(lambda key=key: self.switch_preview_tab(key))
            self.tabs[key] = tab
            nav.addWidget(tab)
        layout.addWidget(self.nav)
        self.pages = self.stackedWidget = QStackedWidget()
        layout.addWidget(self.pages, 1)
        self.scenes = {}
        self.build_library()
        self.build_detail()
        self.build_catalog('autoinstall', ('Образец лаунчера', 'Демо-приложение', 'Тестовая игра'), 'Установить')
        for key in ('wine', 'settings', 'system', 'themes', 'downloads'):
            page = QVBoxLayout(self.add_preview_page(key))
            page.addWidget(QLabel(self.tab_titles[key], objectName='previewTitle'))
            page.addWidget(QLabel('Живой предпросмотр этой страницы пока недоступен.', wordWrap=True))
            page.addStretch()
        self.samples = self.add_preview_page('widgets')
        self.build_samples()
        for widget in self.preview.findChildren(QWidget):
            widget.installEventFilter(self)
        right.addWidget(QLabel('Предпросмотр: игры, загрузки и настройки здесь имитируются.'))

    def eventFilter(self, watched, event: QEvent) -> bool:
        if event.type() == QEvent.Type.FocusIn and event.reason() in (
            Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason,
        ):
            self.play_preview_sound('navigate')
        if watched in (getattr(self, 'play', None), getattr(self, 'configure', None)) and event.type() in (
            QEvent.Type.Enter, QEvent.Type.Leave, QEvent.Type.FocusIn, QEvent.Type.FocusOut,
            QEvent.Type.EnabledChange,
        ):
            QTimer.singleShot(0, self, self.update_detail_icons)
        return super().eventFilter(watched, event)

    def select_screen(self, item: QListWidgetItem | None) -> None:
        if item is not None:
            key = item.data(Qt.ItemDataRole.UserRole)
            if key != self.scene:
                self.switch_preview_tab(key)

    def switch_preview_tab(self, key: str) -> None:
        if key != self.scene:
            self.play_preview_sound('tab_switch')
        self.show_scene(key)

    def add_preview_page(self, key):
        scroll = QScrollArea(widgetResizable=True, frameShape=QFrame.Shape.NoFrame)
        page = QWidget(objectName='previewPage')
        scroll.setWidget(page)
        scroll.viewport().setObjectName('previewViewport')
        self.scenes[key] = scroll
        self.pages.addWidget(scroll)
        return page

    def build_library(self):
        layout = QVBoxLayout(self.add_preview_page('library_bg'))
        self.search = QLineEdit(placeholderText='Поиск игр')
        self.search_action = self.search.addAction(QIcon(), QLineEdit.ActionPosition.LeadingPosition)
        self.search.textChanged.connect(self.filter_games)
        layout.addWidget(self.search)
        self.table_header = QWidget()
        self.table_header_layout = QHBoxLayout(self.table_header)
        self.table_header_cover = QWidget()
        self.table_header_layout.addWidget(self.table_header_cover)
        self.table_headings = [QLabel(text) for text in (
            'НАЗВАНИЕ ИГРЫ', 'ПОСЛЕДНИЙ ЗАПУСК', 'ПРОВЕДЁННОЕ ВРЕМЯ', 'БИБЛИОТЕКА',
        )]
        for heading in self.table_headings:
            self.table_header_layout.addWidget(heading)
        layout.addWidget(self.table_header)
        self.cards = QGridLayout()
        layout.addLayout(self.cards)
        self.games = []
        for index, (name, genre, source, _) in enumerate(PREVIEW_GAMES):
            card = PreviewCard(name, self.preview_theme())
            card.setToolTip(f'{genre} · {source.upper()}')
            card.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            card.clicked.connect(lambda checked=False, index=index: self.open_game(index))
            self.games.append(card)
        self.empty = QLabel('Игры не найдены')
        layout.addWidget(self.empty)
        layout.addStretch()

    def filter_games(self):
        query = self.search.text().strip().casefold()
        horizontal = self.library_layout in ('horizontal', 'horizontal_top')
        columns = len(self.games) if horizontal else 3 if self.library_layout == 'grid' else 1
        visible = 0
        for card, (name, genre, source, _) in zip(self.games, PREVIEW_GAMES, strict=True):
            self.cards.removeWidget(card)
            match = query in f'{name} {genre} {source}'.casefold()
            if match:
                self.cards.addWidget(card, *divmod(visible, columns))
                visible += 1
            card.setVisible(match)
        self.empty.setVisible(not visible)
        self.table_header.setVisible(self.library_layout == 'vertical')

    def build_detail(self):
        layout = QVBoxLayout(self.add_preview_page('detail_bg'))
        self.back = QPushButton('К библиотеке', objectName='nav')
        self.back.clicked.connect(self.exit_detail)
        layout.addWidget(self.back, alignment=Qt.AlignmentFlag.AlignLeft)
        self.details_cover = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.details_cover)
        self.game_title = QLabel(objectName='previewTitle')
        layout.addWidget(self.game_title)
        self.description = QLabel(wordWrap=True)
        layout.addWidget(self.description)
        self.play = QPushButton('Играть')
        self.play.setCheckable(True)
        self.play.toggled.connect(self.update_play)
        self.play.clicked.connect(lambda active: self.play_preview_sound('game_launch' if active else 'click'))
        self.configure = QPushButton('Настроить')
        self.configure.clicked.connect(self.preview_game_settings)
        for button in (self.play, self.configure):
            button.pressed.connect(self.update_detail_icons)
            button.released.connect(self.update_detail_icons)
        actions = QHBoxLayout()
        actions.addWidget(self.play)
        actions.addWidget(self.configure)
        actions.addStretch()
        layout.addLayout(actions)
        layout.addStretch()

    def preview_game_settings(self, *, show_keyboard: bool = False) -> None:
        self.play_preview_sound('open')
        theme = self.preview_theme()
        dialog = PreviewKeyboardDialog(self)
        dialog.setWindowTitle('Настройки игры · предпросмотр')
        dialog.resize(1100, 720)
        dialog.setStyleSheet(theme.MAIN_WINDOW_STYLE + theme.MESSAGE_BOX_STYLE)
        layout = QVBoxLayout(dialog)
        search_row = QHBoxLayout()
        search = QLineEdit(placeholderText='Поиск настроек…')
        search.setStyleSheet(theme.ADDGAME_INPUT_STYLE)
        search_row.addWidget(search, 1)
        keyboard_button = QPushButton('Экранная клавиатура')
        keyboard_button.setStyleSheet(theme.ACTION_BUTTON_STYLE)
        search_row.addWidget(keyboard_button)
        layout.addLayout(search_row)
        self.build_settings_preview_tabs(layout, search, theme)
        buttons = QHBoxLayout()
        for label in ('Закрыть', 'Редактировать PPDB', 'Очистить PPDB'):
            button = QPushButton(label)
            button.setStyleSheet(theme.ACTION_BUTTON_STYLE)
            buttons.addWidget(button)
            if label == 'Закрыть':
                button.clicked.connect(dialog.reject)
            else:
                button.setEnabled(False)
        layout.addLayout(buttons)
        keyboard = VirtualKeyboard(dialog, theme, button_width=50)
        keyboard_button.clicked.connect(lambda: keyboard.hide() if keyboard.isVisible()
                                        else keyboard.show_for_widget(search))
        dialog.setModal(True)
        dialog.show()
        if show_keyboard:
            keyboard.show_for_widget(search)
        dialog.exec()
        keyboard.keyboard_animations.stop()
        dialog.deleteLater()

    def build_settings_preview_tabs(self, layout: QVBoxLayout, search: QLineEdit, theme: ThemeWrapper) -> None:
        tabs = QTabWidget()
        tabs.setStyleSheet(theme.TAB_STYLE)
        layout.addWidget(tabs, 1)
        sections = {
            'Основные': get_toggle_settings(),
            'Дополнительные': {
                'PW_WINE_USE': 'Версия Wine', 'PW_PREFIX_NAME': 'Префикс Wine',
                'PW_GAME_ARGS': 'Параметры запуска',
            },
            'MangoHud': {'PW_MANGOHUD': 'Показывать показатели производительности'},
            'vkBasalt': {'PW_VKBASALT': 'Включить постобработку Vulkan'},
            'ReShade': {'PW_USE_RESHADE': 'Включить эффекты ReShade'},
            'Gamescope': {'PW_GAMESCOPE': 'Запускать игру через Gamescope'},
            'Избранное': {},
        }
        for title, settings in sections.items():
            table = QTableWidget(len(settings), 3)
            table.setHorizontalHeaderLabels(['Настройка', 'Значение', 'Описание'])
            table.setAlternatingRowColors(True)
            table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
            header = table.horizontalHeader()
            header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
            header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
            table.setStyleSheet(theme.WINETRICKS_TABBLE_STYLE + theme.COMBOBOX_STYLE
                                + theme.LINE_EDIT_STYLE + theme.SCROLL_STYLE)
            for row, (key, description) in enumerate(settings.items()):
                table.setItem(row, 0, QTableWidgetItem(key))
                table.setItem(row, 2, QTableWidgetItem(description))
                if title == 'Дополнительные':
                    table.setCellWidget(row, 1, QLineEdit())
                else:
                    value = QComboBox()
                    value.addItems(['Выкл.', 'Вкл.'])
                    table.setCellWidget(row, 1, value)
            tabs.addTab(table, title)
            search.textChanged.connect(lambda text, table=table: self.filter_settings_preview(table, text))

    @staticmethod
    def filter_settings_preview(table: QTableWidget, text: str) -> None:
        query = text.strip().casefold()
        for row in range(table.rowCount()):
            table.setRowHidden(row, not any(query in table.item(row, col).text().casefold() for col in (0, 2)))

    def open_game(self, index):
        self.play_preview_sound('open')
        if self.game_index != index:
            self.play.setChecked(False)
        self.game_index = index
        self.show_scene('detail_bg')
        self.back.setFocus()
        self.scenes['detail_bg'].verticalScrollBar().setValue(0)

    def exit_detail(self):
        if not self.back.isEnabled():
            return
        self.play_preview_sound('back')
        self.reset_detail_transition()
        self.back.setEnabled(False)
        self.detail_transition.animate_detail_page_exit(self.scenes['detail_bg'], self.return_to_library)

    def reset_detail_transition(self):
        self.detail_transition.cleanup()
        page = self.scenes['detail_bg']
        page.setGraphicsEffect(None)
        page.setGeometry(self.pages.contentsRect())
        self.back.setEnabled(True)

    def return_to_library(self):
        self.show_scene('library_bg')
        card = self.games[self.game_index]
        (card if card.isVisible() else self.search).setFocus()

    def update_play(self, active):
        self.play.setText('Остановить' if active else 'Играть')
        self.update_detail_icons()

    def update_detail_icons(self) -> None:
        colors = getattr(self, 'detail_icon_colors', None)
        if colors is None:
            return
        resources = self.variant_assets()
        play_icon = 'stop' if self.play.isChecked() else 'play'
        for button, path in ((self.play, f'actions/{play_icon}'), (self.configure, 'system/settings')):
            if not button.isEnabled():
                color = colors['*_disabled']
            elif button.isDown() or button.hasFocus() or button.underMouse():
                color = colors['*_hover']
            else:
                color = colors[Path(path).name]
            button.setIcon(preview_icon(path, color, resources))

    def build_catalog(self, key, titles, action):
        layout = QVBoxLayout(self.add_preview_page(key))
        for title in titles:
            row = QHBoxLayout()
            row.addWidget(QLabel(title), 1)
            button = QPushButton(action, checkable=True, objectName='nav')
            button.clicked.connect(lambda: self.play_preview_sound('click'))
            button.toggled.connect(lambda active, button=button: button.setText('Готово' if active else action))
            row.addWidget(button)
            layout.addLayout(row)
        layout.addStretch()

    def build_samples(self):
        form = QFormLayout(self.samples)
        self.prefix = QComboBox()
        self.prefix.setEditable(True)
        self.prefix.addItems(['DEFAULT', 'GAMES', 'TEST'])
        form.addRow('Префикс', self.prefix)
        self.renderer = QComboBox()
        self.renderer.addItems(['DXVK', 'WineD3D', 'VKD3D'])
        form.addRow('Графика', self.renderer)
        self.arguments = QLineEdit(placeholderText='Параметры запуска')
        form.addRow('Аргументы', self.arguments)
        self.fullscreen = QRadioButton('На весь экран')
        self.windowed = QRadioButton('В окне')
        form.addRow(self.fullscreen, self.windowed)
        self.sound = QCheckBox('Звук')
        self.overlay = QCheckBox('Показывать FPS')
        form.addRow(self.sound, self.overlay)
        self.volume = QSlider(Qt.Orientation.Horizontal)
        self.volume.setRange(0, 100)
        self.sound.toggled.connect(self.volume.setEnabled)
        self.level = QProgressBar(textVisible=False)
        volume_label = QLabel()
        self.volume.valueChanged.connect(lambda value: volume_label.setText(f'Громкость · {value}%'))
        self.volume.valueChanged.connect(self.level.setValue)
        form.addRow(volume_label, self.volume)
        form.addRow(self.level)
        self.limit = QSlider(Qt.Orientation.Horizontal)
        self.fps = QSpinBox()
        self.limit.setRange(30, 240)
        self.fps.setRange(30, 240)
        self.fps.setSuffix(' FPS')
        self.limit.valueChanged.connect(self.fps.setValue)
        self.fps.valueChanged.connect(self.limit.setValue)
        form.addRow(self.fps, self.limit)
        self.favorite = QPushButton('В избранное', checkable=True)
        self.reset = QPushButton('Сбросить')
        self.reset.clicked.connect(self.reset_samples)
        form.addRow(self.favorite, self.reset)
        for widget in (self.fullscreen, self.windowed, self.sound, self.overlay, self.favorite):
            widget.clicked.connect(lambda: self.play_preview_sound('toggle'))
        self.reset.clicked.connect(lambda: self.play_preview_sound('click'))
        connect = QPushButton('Подключить геймпад')
        disconnect = QPushButton('Отключить геймпад')
        connect.clicked.connect(lambda: self.play_preview_sound('gamepad_connect'))
        disconnect.clicked.connect(lambda: self.play_preview_sound('gamepad_off'))
        form.addRow(connect, disconnect)
        self.reset_samples()

    def reset_samples(self):
        self.prefix.setCurrentIndex(0)
        self.prefix.setEditText(self.prefix.itemText(0))
        self.renderer.setCurrentIndex(0)
        self.arguments.clear()
        self.fullscreen.setChecked(True)
        self.sound.setChecked(True)
        self.overlay.setChecked(False)
        self.volume.setValue(75)
        self.limit.setValue(60)
        self.favorite.setChecked(False)

    def load_variant(self):
        mode = self.variants.currentData()
        options = self.options[mode]
        self.base.blockSignals(True)
        self.base.clear()
        for name in BASE_CHOICES[mode]:
            self.base.addItem(name, name)
        self.base.setCurrentIndex(self.base.findData(base_theme_name(mode, options)))
        self.base.blockSignals(False)
        for key, combo in self.controls.items():
            combo.blockSignals(True)
            combo.setCurrentIndex(combo.findData(options[key]) if key in options else 0)
            combo.blockSignals(False)
        self.stop_asset_sound()
        self.load_asset_slots()
        self.refresh()

    def record_edit(self, section: dict, values: dict, label: str) -> None:
        if section[self.variants.currentData()] != values:
            self.history.push(VariantEdit(self, section, values, label))

    def change_option(self, key):
        control = self.base if key == 'base' else self.controls[key]
        values = self.options[self.variants.currentData()] | {key: control.currentData()}
        label = 'Базовая тема' if key == 'base' else (OPTIONS | ANIMATION_OPTIONS | EXTRA_ANIMATION_OPTIONS)[key][0]
        self.record_edit(self.options, values, label)
        if key == 'base':
            self.load_variant()
            return
        if key in EXTRA_ANIMATION_OPTIONS:
            return
        if key == 'detail_page_animation_type':
            self.refresh()
            return
        scene = 'library_bg' if key in ('layout', 'library_bg', 'card_animation_type') else 'detail_bg'
        self.show_scene(scene)

    def demo_transition(self):
        if self.scene == 'detail_bg':
            self.exit_detail()
        else:
            self.open_game(self.game_index)

    def show_scene(self, scene):
        previous = self.scene
        if previous == 'detail_bg' and scene != previous:
            self.reset_detail_transition()
        self.scene = scene
        self.refresh()
        if scene == 'detail_bg' and scene != previous and self.isVisible():
            self.detail_transition.animate_detail_page(self.scenes[scene], lambda: None, self.reset_detail_transition)

    def closeEvent(self, event):
        self.reset_detail_transition()
        _setup_wave_background(self.preview, [], SimpleNamespace())
        self.stop_asset_sound()
        super().closeEvent(event)

    def import_deckthemes_sounds(self, path: Path) -> bool:
        directory = tempfile.TemporaryDirectory(prefix='portprotonqt-theme-sounds-')
        sounds = None
        try:
            sounds = deckthemes_sounds(path, Path(directory.name))
        finally:
            if not sounds:
                directory.cleanup()
        if not sounds:
            return False
        self.sound_imports.append(directory)
        self.stop_asset_sound()
        values = self.assets[self.variants.currentData()] | sounds
        self.record_edit(self.assets, values, 'Импорт звуков DeckThemes')
        self.asset_kind.setCurrentIndex(self.asset_kind.findData('sound'))
        self.load_asset_slots(next(iter(sounds)))
        self.editor_tabs.setCurrentWidget(self.asset_kind.parentWidget())
        return True

    def import_palette(self, source='folder'):
        if source == 'folder':
            filename = QFileDialog.getExistingDirectory(self, 'Папка тем GTK, KDE, Kvantum или Omarchy')
        elif source == 'gtk_archive':
            filename, _ = QFileDialog.getOpenFileName(self, 'Архив GTK', '', 'TAR (*.tar.gz *.tar.xz *.tgz *.txz)')
        elif source == 'noctalia':
            filename, _ = QFileDialog.getOpenFileName(self, 'Палитра Noctalia', '', 'JSON (*.json *.JSON)')
        elif source == 'betterdiscord':
            filename, _ = QFileDialog.getOpenFileName(self, 'Тема BetterDiscord', '', 'CSS (*.theme.css)')
        elif source == 'deckthemes':
            filename, _ = QFileDialog.getOpenFileName(self, 'Архив DeckThemes', '', 'ZIP (*.zip *.ZIP)')
        else:
            filename, _ = QFileDialog.getOpenFileName(
                self, 'Выберите обои', '', 'Обои (*.jpg *.jpeg *.png *.webp *.JPG *.JPEG *.PNG *.WEBP)')
        if not filename:
            return
        path = Path(filename)
        member = None
        try:
            if source in ('folder', 'gtk_archive'):
                variants = theme_variants(path) if source == 'folder' else gtk_archive_variants(path)
                name = next(iter(variants))
                if len(variants) > 1:
                    name, ok = QInputDialog.getItem(self, 'Тема GTK, KDE, Kvantum или Omarchy', 'Вариант', list(variants), 0, False)
                    if not ok:
                        return
                selected = variants[name]
                if isinstance(selected, tarfile.TarInfo):
                    member = selected
                else:
                    path = selected
            if source == 'deckthemes' and self.import_deckthemes_sounds(path):
                return
            palette = read_external_palette(path, self.variants.currentData(), member=member)
        except (OSError, ValueError, ConfigError, BadZipFile, CompressionError, RuntimeError, tarfile.TarError, EOFError) as error:
            QMessageBox.warning(self, 'Импорт DeckThemes' if source == 'deckthemes' else 'Импорт палитры', str(error))
            return
        self.record_edit(self.palettes, palette, 'Импорт палитры')
        self.refresh()

    def edit_color(self, role: str) -> None:
        field = self.color_fields[role]
        if not field.isModified():
            return
        palette = self.palettes[self.variants.currentData()].copy()
        text = field.text()
        if re.fullmatch(r'#[0-9a-fA-F]{6}', text):
            palette[role] = text.lower()
        elif role == 'secondary' and not text:
            palette.pop(role, None)
        else:
            field.setText(palette.get(role, ''))
            return
        self.record_edit(self.palettes, palette, f'Цвет: {field.accessibleName()}')
        self.refresh()

    def pick(self, role):
        color = QColorDialog.getColor(QColor(self.swatches[role].text()), self)
        if color.isValid():
            palette = self.palettes[self.variants.currentData()] | {role: color.name()}
            self.record_edit(self.palettes, palette, f'Цвет: {self.color_fields[role].accessibleName()}')
            self.refresh()

    def refresh(self):
        palette = self.palettes[self.variants.currentData()]
        for role, field in self.color_fields.items():
            field.setText(palette.get(role, ''))
        colors = theme_colors(palette, self.variants.currentData())
        palette = {**palette, **colors, 'secondary': colors['color_favorite_star']}
        theme = self.preview_theme()
        self.play.setStyleSheet(theme.PLAY_BUTTON_STYLE)
        self.configure.setStyleSheet(theme.PLAY_BUTTON_STYLE)
        self.samples.setStyleSheet(theme.ACTION_BUTTON_STYLE)
        for widgets, style in (
            ((self.prefix, self.renderer), theme.COMBOBOX_STYLE),
            ((self.arguments,), theme.ADDGAME_INPUT_STYLE),
            ((self.sound, self.overlay), theme.CHECKBOX_STYLE),
            ((self.volume, self.limit), theme.SLIDER_SIZE_STYLE),
            ((self.level,), theme.PROGRESS_BAR_STYLE),
        ):
            for widget in widgets:
                widget.setStyleSheet(style)
        for role, button in self.swatches.items():
            button.setText(palette[role])
            ink = max(('black', 'white'), key=lambda name: contrast(QColor(name), QColor(palette[role])))
            button.setStyleSheet(f'background: {palette[role]}; color: {ink};')
        self.update_preview(palette, theme)
        background_theme = theme
        mode = theme.DETAIL_PAGE_BG_MODE
        if self.scene != 'detail_bg':
            library_background = getattr(theme, 'LIBRARY_BACKGROUND', None) or {}
            mode = library_background.get('mode', 'default') if self.scene == 'library_bg' else 'default'
            background_theme = SimpleNamespace(
                DETAIL_PAGE_BG_MODE=mode, DETAIL_PAGE_BACKGROUNDS=getattr(theme, 'DETAIL_PAGE_BACKGROUNDS', {}),
            )
        _setup_wave_background(self.preview, [QColor(palette['color_accent']), QColor(palette['secondary'])], background_theme)
        self.preview.setAutoFillBackground(False)
        background = palette['color_bg']
        if mode not in ('default', 'blur'):
            stops = ','.join(f'stop:{pos} {color}' for pos, color in theme.DETAIL_PAGE_GRADIENT)
            background = f'qlineargradient(x1:0,y1:0,x2:1,y2:1,{stops})'
        frame_style = '' if mode == 'blur' else f'QFrame#preview {{ background: {background}; }}'
        self.preview.setStyleSheet(f"""
            {frame_style}
            QLabel, QCheckBox, QRadioButton {{ color: {palette['foreground']}; }}
            QComboBox, QSpinBox, QComboBox QAbstractItemView, QLineEdit {{
                color: {palette['foreground']}; background: {palette['color_surface']};
                selection-color: {palette['color_text_accent_hover']};
                selection-background-color: {palette['color_accent']};
                border: 2px solid transparent; border-radius: 6px; padding: 5px;
            }}
            QComboBox QLineEdit, QSpinBox QLineEdit {{ padding: 0; border: none; }}
            QComboBox:focus, QComboBox:hover, QLineEdit:focus, QSpinBox:focus {{ border-color: {palette['color_accent']}; }}
            QCheckBox::indicator, QRadioButton::indicator {{
                width: 14px; height: 14px; border-radius: 4px;
                border: 2px solid {palette.get('color_checkbox_unchecked_bg', palette['foreground'])};
            }}
            QRadioButton::indicator {{ border-radius: 9px; }}
            QCheckBox::indicator:hover, QRadioButton::indicator:hover {{
                border-color: {palette.get('color_checkbox_hover_bg', palette['color_accent'])};
            }}
            QCheckBox::indicator:checked, QRadioButton::indicator:checked, QSlider::sub-page:horizontal,
            QProgressBar::chunk {{ background: {palette['color_accent']}; }}
            QSlider::groove:horizontal {{ height: 5px; background: {palette.get('color_slider_groove_bg', palette['color_surface'])}; }}
            QSlider::handle:horizontal {{ width: 16px; margin: -6px 0; border-radius: 8px;
                background: {palette.get('color_slider_handle', palette['foreground'])}; }}
            QSlider::handle:horizontal:disabled {{ background: {palette['color_surface']}; }}
            QProgressBar {{ background: {palette['color_surface']}; color: {palette['foreground']}; text-align: center; }}
            QScrollArea, QWidget#previewPage, QWidget#previewViewport {{ background: transparent; }}
            QLabel#previewTitle {{ font-weight: bold; font-size: 16px; }}
            QFrame#card {{ background: {palette['color_surface']}; border-radius: 8px; }}
            QToolButton#cardCover {{
                color: {palette['foreground']}; background: transparent;
                border: none; padding: 10px;
            }}
            QPushButton#nav {{ background: {palette['color_nav_background']}; color: {palette['color_nav_inactive']};
                border-radius: 6px; padding: 8px; border-bottom: 2px solid transparent; }}
            QPushButton#nav:hover, QPushButton#nav:focus {{ background: {palette['color_surface_hover']}; color: {palette['foreground']}; }}
            QPushButton#nav:checked {{ border-bottom-color: {palette['secondary']}; color: {palette['foreground']}; }}
        """)

        if mode == 'blur':
            _apply_blurred_cover(self.preview, self.details_cover.pixmap(), background_theme)

    def preview_theme(self):
        mode = self.variants.currentData()
        palette = self.palettes[mode]
        selection = self.options[mode]
        key = (mode, palette.copy(), selection.copy())
        if key != self.draft_key:
            name = base_theme_name(mode, selection)
            if name not in self.base_themes:
                self.base_themes[name] = load_theme(name)
            values = theme_values(mode, palette, selection, self.base_themes[name])
            self.draft_theme = ThemeWrapper(SimpleNamespace(
                __name__='editor_preview', THEME_INHERITS=name, _declared_theme_names=set(values), **values,
            ))
            self.draft_key = key
        return self.draft_theme

    def update_table_preview(self, theme, enabled, palette, resources):
        config = theme.GAME_CARD_VERTICAL
        width = config['header_cover_width']
        margins = config['header_margins']
        spacing = config['header_spacing']
        stretches = config['column_stretches']
        self.table_header.setFixedHeight(config['header_height'])
        self.table_header.setStyleSheet(theme.LIBRARY_HEADER_STYLE)
        self.table_header_layout.setContentsMargins(*margins)
        self.table_header_layout.setSpacing(spacing)
        self.table_header_cover.setFixedWidth(width)
        for index, heading in enumerate(self.table_headings):
            heading.setAlignment(Qt.AlignmentFlag.AlignCenter if index else Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
            heading.setStyleSheet(theme.LIBRARY_HEADER_LABEL_STYLE)
            self.table_header_layout.setStretch(index + 1, stretches[index])
        for index, card in enumerate(self.games):
            card.cover.setVisible(not enabled)
            card.table_row.setVisible(enabled)
            card.setMinimumHeight(config['row_height'] if enabled else 0)
            card.setStyleSheet(theme.GAME_CARD_VERTICAL_STYLE if enabled else theme.GAME_CARD_WINDOW_STYLE)
            if not enabled:
                continue
            card.table_layout.setContentsMargins(*margins)
            card.table_layout.setSpacing(spacing)
            card.table_cover.setFixedWidth(width)
            size = config['cover_size']
            card.table_cover.setPixmap(preview_cover(index, palette, resources).scaled(
                size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
            card.table_cells[-1].setText(PREVIEW_GAMES[index][2])
            for column, cell in enumerate(card.table_cells):
                cell.setAlignment(Qt.AlignmentFlag.AlignCenter if column else Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
                cell.setStyleSheet(theme.GAME_CARD_COLUMN_LABEL_STYLE if column else theme.GAME_CARD_VERTICAL_NAME_STYLE)
                card.table_layout.setStretch(column + 1, stretches[column])

    def update_preview(self, palette, theme):
        foreground = palette['foreground']
        resources = self.variant_assets()
        self.nav.setVisible(self.scene != 'widgets')
        self.nav.setStyleSheet(theme.NAV_WIDGET_STYLE)
        nav_style = theme.NAV_BUTTON_STYLE
        for key, tab in self.tabs.items():
            tab.setChecked(key == self.scene or (key == 'library_bg' and self.scene == 'detail_bg'))
            tab.setVisible(key not in ('system', 'downloads') or key == self.scene)
            tab.setStyleSheet(nav_style)
        self.search_action.setIcon(preview_icon('navigation/search', foreground, resources))
        self.search.setStyleSheet(theme.SEARCH_EDIT_STYLE)
        self.back.setIcon(preview_icon('navigation/back', foreground, resources))
        self.back.setStyleSheet(theme.ADDGAME_BACK_BUTTON_STYLE)
        self.detail_icon_colors = theme.ICON_COLORS
        self.update_play(self.play.isChecked())
        selection = self.options[self.variants.currentData()]
        self.detail_transition.theme = theme
        layout = theme.LIBRARY_LAYOUT_MODE
        if self.library_layout != layout:
            self.library_layout = layout
            style = Qt.ToolButtonStyle
            tiled = layout not in ('list', 'vertical')
            sizes = {'grid': (112, 70), 'list': (64, 40), 'vertical': (0, 0)}
            for card in self.games:
                card.cover.setToolButtonStyle(style.ToolButtonTextUnderIcon if tiled else style.ToolButtonTextBesideIcon)
                card.layout().setAlignment(card.cover, Qt.AlignmentFlag.AlignCenter if tiled else Qt.AlignmentFlag.AlignLeft)
                card.cover_size = QSize(*sizes.get(layout, (144, 90)))
                card.update_scale()
            self.filter_games()
        for index, card in enumerate(self.games):
            card.set_animation_theme(theme, 'horizontal' if layout == 'horizontal_top' else layout,
                                     selection.get('card_animation_type', 'inherit'))
            if layout != 'vertical':
                card.cover.setIcon(QIcon(preview_cover(index, palette, resources)))
        self.update_table_preview(theme, layout == 'vertical', palette, resources)
        name, genre, source, _ = PREVIEW_GAMES[self.game_index]
        compact = theme.DETAIL_PAGE_LAYOUT_MODE == 'compact'
        self.game_title.setStyleSheet(theme.COMPACT_DETAIL_PAGE_TITLE_STYLE if compact else theme.DETAIL_PAGE_TITLE_STYLE)
        self.description.setStyleSheet(theme.DETAIL_PAGE_DESC_STYLE)
        cover = preview_cover(self.game_index, palette, resources)
        self.details_cover.setPixmap(cover.scaledToHeight(72) if compact else cover)
        self.game_title.setText(name)
        self.description.setText(f'{genre} · {source.upper()}\nДемонстрационная страница игры. Запуск только имитируется.')
        self.description.setVisible(not compact)
        self.pages.setCurrentWidget(self.scenes[self.scene])
        self.screen_list.setCurrentItem(self.screen_items[self.scene])

    def save(self, site=False):
        slug = self.slug.text().strip()
        suffix = '.tar.gz' if site else '.zip'
        filename, _ = QFileDialog.getSaveFileName(
            self, 'Экспорт темы', f"{slug or 'theme'}{suffix}", f'Архив (*{suffix})',
            options=QFileDialog.Option.DontConfirmOverwrite,
        )
        if not filename:
            return
        path = Path(filename)
        if not path.name.lower().endswith(suffix):
            path = path.with_name(path.name + suffix)
        mode = self.variants.currentData()
        palettes = self.palettes if self.both.isChecked() else {mode: self.palettes[mode]}
        screenshots = {}
        if site:
            for variant in palettes:
                title = 'тёмной' if variant == 'dark' else 'светлой'
                images, _ = QFileDialog.getOpenFileNames(
                    self, f'Скриншоты {title} темы для сайта', '', 'Изображения (*.png *.jpg *.jpeg *.webp)')
                if not images:
                    return
                screenshots[variant] = images
        try:
            export_theme(path, slug, {key: edit.text() for key, edit in self.metadata.items()},
                         palettes, self.options, screenshots, self.assets)
        except FileExistsError:
            QMessageBox.warning(self, "Экспорт темы", "Файл уже существует. Выберите другое имя.")
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Экспорт темы", str(error))
        else:
            QMessageBox.information(self, "Экспорт темы", f"Архив сохранён:\n{path}")


if __name__ == "__main__":
    app = QApplication(sys.argv)
    editor = ThemeEditor()
    editor.show()
    sys.exit(app.exec())
