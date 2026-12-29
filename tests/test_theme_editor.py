"""Visual theme editor export and preview regressions."""

import runpy
import tarfile
import wave
from configparser import ConfigParser
from pathlib import Path

import orjson
import pytest
from PySide6.QtCore import QAbstractAnimation, QEvent, QPointF, Qt
from PySide6.QtGui import QColor, QEnterEvent, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QInputDialog

from portprotonqt.tabs import theme_store_workers
from portprotonqt.theme_security import check_theme_directory_safety

EDITOR = Path(__file__).resolve().parents[1] / "dev-scripts" / "theme-editor.py"



def test_import_gtk_archive_selects_packaged_variant(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = QApplication.instance() or QApplication([])
    editor = runpy.run_path(str(EDITOR))
    window = editor['ThemeEditor']()
    css = tmp_path / 'gtk.css'
    css.write_text('''
        @define-color theme_bg_color #20222a;
        @define-color theme_base_color #303446;
        @define-color theme_fg_color rgba(255, 255, 255, 0.8);
        @define-color theme_selected_bg_color #8caaee;
        @define-color theme_selected_fg_color #000;
    ''', encoding='utf-8')
    path = tmp_path / 'themes.tar.gz'
    with tarfile.open(path, 'w:gz') as archive:
        archive.add(css, 'usr/share/themes/Pack-dark/gtk-4.0/gtk.css')
        css.write_text('not a palette', encoding='utf-8')
        archive.add(css, 'usr/share/themes/Pack/gtk-4.0/gtk.css')
        archive.add(css, 'usr/share/themes/Pack-dark/gtk-3.0/gtk.css')
        archive.add(css, '../ignored/gtk.css')
    monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *_: (str(path), ''))

    def select_variant(*args: object) -> tuple[str, bool]:
        assert args[3] == ['Pack', 'Pack-dark']
        return 'Pack-dark', True

    monkeypatch.setattr(QInputDialog, 'getItem', select_variant)
    window.import_palette('gtk_archive')

    assert window.palettes['dark'] == {
        'color_bg': '#20222a', 'color_surface': '#303446', 'foreground': '#d6d6da',
        'color_accent': '#8caaee', 'color_text_accent_hover': '#000000',
    }
    window.close()
    app.processEvents()


def test_import_gtk_sass_source_archive(tmp_path: Path) -> None:
    editor = runpy.run_path(str(EDITOR))
    source = tmp_path / '_colors.scss'
    source.write_text('''
        $bg_color: if($variant !='dark', #f5f6f7, #383c4a);
        $base_color: if($variant != 'dark', #ffffff, #404552);
        $fg_color: if($variant == 'dark', #d3dae3, #5c616c);
        $selected_bg_color: #5294e2;
        $selected_fg_color: #ffffff;
    ''', encoding='utf-8')
    path = tmp_path / 'source.tar.xz'
    with tarfile.open(path, 'w:xz') as archive:
        archive.add(source, 'source/common/gtk-4.0/sass/_colors.scss')
    read = editor['read_external_palette']
    assert read(path, 'dark') == {
        'color_bg': '#383c4a', 'color_surface': '#404552', 'foreground': '#d3dae3',
        'color_accent': '#5294e2', 'color_text_accent_hover': '#ffffff',
    }
    assert read(path, 'light') == {
        'color_bg': '#f5f6f7', 'color_surface': '#ffffff', 'foreground': '#5c616c',
        'color_accent': '#5294e2', 'color_text_accent_hover': '#ffffff',
    }


def test_import_betterdiscord(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = QApplication.instance() or QApplication([])
    editor = runpy.run_path(str(EDITOR))
    window = editor['ThemeEditor']()
    path = tmp_path / 'discord.theme.css'
    path.write_text('''
        @import url('https://example.invalid/theme.css');
        :root {
            --background-solid: #161921;
            --background-solid-dark: #101218;
            --accent: 37, 172, 232;
            --accent-alt: 29, 101, 134;
        }
        :is(.theme-dark, .theme-light .theme-dark) { --normal-text: #eeeeee; }
        :is(.theme-light, .theme-dark .theme-light) { --normal-text: #36363c; }
    ''', encoding='utf-8')
    monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *_: (str(path), ''))

    window.import_palette('betterdiscord')

    assert window.palettes['dark'] == {
        'color_bg': '#161921', 'color_surface': '#101218', 'foreground': '#eeeeee',
        'color_accent': '#25ace8', 'color_text_accent_hover': '#000000', 'secondary': '#1d6586',
    }
    assert editor['read_external_palette'](path, 'light')['foreground'] == '#36363c'
    window.close()
    app.processEvents()


def test_betterdiscord_requires_local_colors(tmp_path: Path) -> None:
    editor = runpy.run_path(str(EDITOR))
    path = tmp_path / 'remote.theme.css'
    path.write_text("@import url('https://example.invalid/theme.css'); :root { --accent: var(--accent); }",
                    encoding='utf-8')

    with pytest.raises(ValueError, match='BetterDiscord'):
        editor['read_external_palette'](path)


@pytest.mark.parametrize('modern', [True, False])
def test_import_noctalia(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, modern: bool) -> None:
    app = QApplication.instance() or QApplication([])
    editor = runpy.run_path(str(EDITOR))
    window = editor['ThemeEditor']()
    path = tmp_path / 'palette.json'
    keys = (('surface', 'surface_container', 'on_surface', 'primary', 'on_primary', 'secondary')
            if modern else ('mSurface', 'mSurfaceVariant', 'mOnSurface', 'mPrimary', 'mOnPrimary', 'mSecondary'))
    dark = ('#282828', '#32302f', '#d4be98', '#a9b665', '#282828', '#d8a657')
    light = ('#fbf1c7', '#ebdbb2', '#3c3836', '#79740e', '#fbf1c7', '#b57614')
    data = {'dark': dict(zip(keys, dark, strict=True))}
    if modern:
        data.update(version=2, light=dict(zip(keys, light, strict=True)))
    path.write_bytes(orjson.dumps(data))
    monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *_: (str(path), ''))

    window.import_palette('noctalia')
    window.variants.setCurrentIndex(window.variants.findData('light'))
    window.import_palette('noctalia')

    roles = (*editor['ROLES'], 'secondary')
    assert window.palettes['dark'] == dict(zip(roles, dark, strict=True))
    assert window.palettes['light'] == dict(zip(roles, light if modern else dark, strict=True))
    window.close()
    app.processEvents()


@pytest.mark.parametrize('payload, error', [(b'{', 'JSON'), (b'{"version":3}', 'Noctalia'),
                                           (b'{"dark":{"mSurface":42}}', 'mSurface')])
def test_invalid_noctalia_palette(tmp_path: Path, payload: bytes, error: str) -> None:
    editor = runpy.run_path(str(EDITOR))
    path = tmp_path / 'palette.json'
    path.write_bytes(payload)

    with pytest.raises(ValueError, match=error):
        editor['read_external_palette'](path)


@pytest.mark.parametrize("karoshi", [True, False])
def test_omarchy_palette(tmp_path: Path, karoshi: bool) -> None:
    editor = runpy.run_path(str(EDITOR))
    theme = tmp_path / 'omarchy-theme'
    theme.mkdir()
    path = theme / 'colors.toml'
    extra = ('mode = "dark"\nlighter_background = "#1a282c"\ncyan = "#45c8d0"\n'
             if karoshi else 'color6 = "#449dab"\n')
    path.write_text('background = "#0c1417"\nforeground = "#cfd9d8"\naccent = "#ffab52"\n' + extra,
                    encoding='utf-8')

    assert editor['theme_variants'](tmp_path) == {theme.name: path}
    palette = editor['read_external_palette'](theme)
    assert palette == {
        'color_bg': '#0c1417',
        'color_surface': '#1a282c' if karoshi else editor['mix']('#0c1417', '#cfd9d8', 0.12),
        'foreground': '#cfd9d8',
        'color_accent': '#ffab52',
        'color_text_accent_hover': '#000000',
        'secondary': '#45c8d0' if karoshi else '#449dab',
    }


@pytest.mark.parametrize('accent', ['', 'accent = 42\n', 'accent = "invalid"\n'])
def test_invalid_omarchy_color(tmp_path: Path, accent: str) -> None:
    editor = runpy.run_path(str(EDITOR))
    path = tmp_path / 'colors.toml'
    path.write_text('background = "#0c1417"\nforeground = "#cfd9d8"\n' + accent, encoding='utf-8')

    with pytest.raises(ValueError, match='accent'):
        editor['read_external_palette'](path)


@pytest.mark.parametrize("variants", [("dark", "light"), ("light",)])
def test_export_import(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, variants: tuple[str, ...]) -> None:
    editor = runpy.run_path(str(EDITOR))
    palettes = {mode: dict(zip(editor["ROLES"], editor["BASES"][mode][1], strict=True)) for mode in variants}
    archive = tmp_path / "demo.zip"
    destination = tmp_path / "themes"
    monkeypatch.setattr(theme_store_workers, "THEMES_DIRS", [destination])
    editor["export_theme"](archive, "demo", {"name_en": "100% Demo", "author": "Demo Author"}, palettes)
    assert set(theme_store_workers._install_theme_archive(str(archive))) == (
        {"demo", "demo-light"} if "dark" in variants else {"demo-light"}
    )
    for directory in destination.iterdir():
        assert check_theme_directory_safety(str(directory), allow_absolute_imports=False)
        metadata = ConfigParser()
        metadata.read(directory / "metainfo.ini", encoding="utf-8")
        assert metadata["Metainfo"]["name_en"] == "100% Demo"
        assert metadata["Metainfo"]["author"] == "Demo Author"
        assert metadata["Metainfo"]["light_variant"] == "demo-light"
        assert metadata["Metainfo"]["dark_variant"] == ("demo" if "dark" in variants else "")
    with pytest.raises(FileExistsError):
        editor["export_theme"](archive, "demo", {"name_en": "Other"}, palettes)


def test_workspace_navigation_and_variant_history() -> None:
    app = QApplication.instance() or QApplication([])
    window = runpy.run_path(str(EDITOR))['ThemeEditor']()
    window.show()
    try:
        window.screen_list.setCurrentItem(window.screen_items['downloads'])
        assert window.pages.currentWidget() is window.scenes['downloads']
        QTest.mouseClick(window.tabs['library_bg'], Qt.MouseButton.LeftButton)
        window.games[0].click()
        assert window.screen_list.currentItem() is window.screen_items['detail_bg']

        field = window.color_fields['color_accent']
        original = field.text()
        field.selectAll()
        QTest.keyClicks(field, '#Ab12Cd')
        QTest.keyClick(field, Qt.Key.Key_Return)
        assert window.swatches['color_accent'].text() == '#ab12cd'
        field.selectAll()
        QTest.keyClicks(field, '#oops')
        QTest.keyClick(field, Qt.Key.Key_Return)
        assert field.text() == '#ab12cd'
        assert window.history.count() == 1

        window.variants.setCurrentIndex(window.variants.findData('light'))
        light = field.text()
        layout = window.controls['layout']
        layout.setCurrentIndex(layout.findData('list'))
        window.history.undo()
        assert 'layout' not in window.options['light']
        window.history.undo()
        assert window.variants.currentData() == 'dark'
        assert field.text() == original
        window.history.redo()
        assert field.text() == '#ab12cd'
        window.history.redo()
        assert window.variants.currentData() == 'light'
        assert layout.currentData() == 'list'
        assert field.text() == light
    finally:
        window.close()
        app.processEvents()


def test_switching_preview_preserves_variant_colors() -> None:
    app = QApplication.instance() or QApplication([])
    window = runpy.run_path(str(EDITOR))["ThemeEditor"]()
    window.palettes["dark"]["color_accent"] = "#fedcba"
    window.refresh()
    assert "#fedcba" in window.preview.styleSheet()
    window.variants.setCurrentIndex(1)
    assert "#fedcba" not in window.preview.styleSheet()
    window.variants.setCurrentIndex(0)
    assert "#fedcba" in window.preview.styleSheet()
    window.close()
    app.processEvents()


def test_background_preview_and_export(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = QApplication.instance() or QApplication([])
    editor = runpy.run_path(str(EDITOR))
    window = editor['ThemeEditor']()
    window.show()
    try:
        for key, (_, choices) in editor['OPTIONS'].items():
            combo = window.controls[key]
            for value in choices:
                combo.setCurrentIndex(combo.findData(value))
                app.processEvents()
                assert not window.preview.grab().isNull()
        layout = window.controls['layout']
        layout.setCurrentIndex(layout.findData('horizontal_top'))
        library = window.controls['library_bg']
        library.setCurrentIndex(library.findData('static_leaf'))
        window.variants.setCurrentIndex(1)
        assert library.currentData() == 'default'
        window.variants.setCurrentIndex(0)
        assert library.currentData() == 'static_leaf'
        detail = window.controls['detail_bg']
        detail.setCurrentIndex(detail.findData('click_snow'))
        window.palettes['dark'].update(color_surface='#454545', color_accent='#fb8c00', color_text_accent_hover='#211200')
        archive = tmp_path / 'demo.zip'
        editor['export_theme'](archive, 'demo_theme', {'name_en': 'Demo'}, window.palettes, window.options)
        destination = tmp_path / 'themes'
        monkeypatch.setattr(theme_store_workers, 'THEMES_DIRS', [destination])
        assert set(theme_store_workers._install_theme_archive(str(archive))) == {'demo_theme', 'demo_theme-light'}
        from portprotonqt import theme_manager

        monkeypatch.setattr(theme_manager, 'THEMES_DIRS', [str(destination), str(EDITOR.parents[1] / 'portprotonqt/themes')])
        dark = theme_manager.load_theme('demo_theme')
        combo = editor['QComboBox']()
        combo.setEditable(True)
        combo.addItem('DEFAULT')
        combo.setStyleSheet(dark.COMBOBOX_STYLE)
        combo.show()
        combo.setFocus()
        app.processEvents()
        assert combo.lineEdit().palette().text().color().name() == '#ffffff'
        assert combo.lineEdit().palette().highlightedText().color().name() == '#211200'
        combo.close()
        assert dark.LIBRARY_LAYOUT_MODE == 'horizontal_top'
        assert dark.DETAIL_PAGE_LAYOUT_MODE == 'compact'
        assert dark.LIBRARY_BACKGROUND == {'mode': 'static_leaf', 'margins': (0, 0, 0, 0)}
        assert dark.DETAIL_PAGE_BG_MODE == 'click_snow'
        assert dark.DETAIL_PAGE_BACKGROUNDS['snow']['click']['color'] == window.palettes['dark']['color_accent']
        assert dark.DETAIL_PAGE_BACKGROUNDS['leaf']['type'] == 'maple'
        light = theme_manager.load_theme('demo_theme-light')
        assert not hasattr(light, 'LIBRARY_BACKGROUND')
        assert not hasattr(light, 'DETAIL_PAGE_BACKGROUNDS')
        combo.setStyleSheet(light.COMBOBOX_STYLE)
        combo.show()
        combo.setFocus()
        app.processEvents()
        assert combo.lineEdit().palette().text().color().name() == '#212529'
        assert combo.lineEdit().palette().highlightedText().color().name() == '#161616'
        combo.close()
    finally:
        window.close()
        app.processEvents()


def test_graphite_bundle(tmp_path: Path) -> None:
    editor = runpy.run_path(str(EDITOR))
    bundle = tmp_path / 'Graphite-Dark'
    for name, accent in [('Graphite-Dark', '#E0E0E0'), ('Graphite-blue-Dark', '#5294e2')]:
        folder = bundle / name / 'gtk-4.0'
        folder.mkdir(parents=True)
        (folder / 'gtk.css').write_text(
            '@define-color window_bg_color #2C2C2C; @define-color view_bg_color @window_bg_color;'
            '@define-color window_fg_color white; @define-color borders rgba(255,255,255,0.12);'
            f'@define-color accent_bg_color {accent}; @define-color accent_fg_color rgba(0,0,0,0.87);'
        )
    variants = editor['theme_variants'](bundle)
    assert len(variants) == 2
    read = editor['read_external_palette']
    assert list(read(bundle).values()) == ['#2c2c2c', '#454545', '#ffffff', '#e0e0e0', '#1d1d1d']
    assert read(variants['Graphite-blue-Dark'])['color_accent'] == '#5294e2'


def test_wallpaper_palette(tmp_path: Path) -> None:
    from PySide6.QtGui import QColor, QImage

    editor = runpy.run_path(str(EDITOR))
    image = QImage(400, 200, QImage.Format.Format_RGB32)
    image.fill(QColor('#383838'))
    for y in range(20):
        for x in range(image.width()):
            image.setPixelColor(x, y, QColor('#e0e0e0'))
    path = tmp_path / 'wave.jpg'
    assert image.save(str(path))
    for mode in ('dark', 'light'):
        palette = editor['read_external_palette'](path, mode)
        bg, surface, text, accent, button = map(QColor, palette.values())
        assert (bg.lightness() < 128) == (mode == 'dark')
        assert bg != surface
        assert accent.saturation() == 0
        for first, second in [(bg, text), (surface, text), (accent, button)]:
            assert editor['contrast'](first, second) >= 4.5
    path.write_bytes(b'invalid')
    with pytest.raises(ValueError):
        editor['read_external_palette'](path)


def test_graphite_kde_bundle(tmp_path: Path) -> None:
    editor = runpy.run_path(str(EDITOR))
    kde = tmp_path / 'color-schemes/GraphiteDark.colors'
    kv = tmp_path / 'Kvantum/Graphite/GraphiteDark.kvconfig'
    kde.parent.mkdir()
    kv.parent.mkdir(parents=True)
    kde.write_text(
        '[Colors:Window]\nBackgroundNormal=44,44,44\n[Colors:Button]\nBackgroundNormal=71,71,71\n'
        '[Colors:View]\nBackgroundNormal=48,48,48\nForegroundNormal=223,223,223\n'
        '[Colors:Selection]\nBackgroundNormal=60,60,60\nForegroundNormal=223,223,223\n'
    )
    kv.write_text(
        '[GeneralColors]\nwindow.color=#2c2c2c\nbase.color=#2c2c2c\nbutton.color=#4d4d4d\n'
        'text.color=#dfdfdf\nhighlight.color=#3c3c3c\nhighlight.text.color=#dfdfdf\n'
    )
    variants = editor['theme_variants']
    assert set(variants(tmp_path).values()) == {kde, kv}
    assert list(variants(tmp_path / 'Kvantum').values()) == [kv]
    for path, panel in [(kde, '#474747'), (kv, '#4d4d4d')]:
        palette = editor['read_external_palette'](path.parent)
        assert list(palette.values()) == ['#2c2c2c', panel, '#dfdfdf', '#3c3c3c', '#dfdfdf']


def test_preview_library_navigation() -> None:
    app = QApplication.instance() or QApplication([])
    editor = runpy.run_path(str(EDITOR))
    window = editor['ThemeEditor']()
    window.show()
    try:
        app.processEvents()
        assert list(window.tabs) == ['library_bg', 'autoinstall', 'wine', 'settings', 'system', 'themes', 'downloads']
        assert not window.tabs['system'].isVisible()
        assert not window.tabs['downloads'].isVisible()
        assert window.cards.itemAtPosition(1, 0).widget() is window.games[3]
        assert window.cards.itemAtPosition(0, 2).widget() is window.games[2]
        window.search.setText('missing')
        assert window.empty.isVisible() and not any(card.isVisible() for card in window.games)
        name = editor['PREVIEW_GAMES'][1][0]
        window.search.setText(name)
        card = window.games[1]
        assert window.cards.itemAtPosition(0, 0).widget() is card
        card.setFocus()
        QTest.keyClick(card, Qt.Key.Key_Space)
        assert window.scene == 'detail_bg' and window.game_title.text() == name
        assert not window.details_cover.pixmap().isNull()
        window.play.click()
        page = window.scenes['detail_bg']
        animations = window.detail_transition.animations
        settings = window.preview_theme().GAME_CARD_ANIMATION
        enter = animations[page]
        assert enter.duration() == settings['detail_page_fade_duration']
        enter.setCurrentTime(enter.duration())
        window.back.click()
        assert window.scene == 'detail_bg'
        exit_animation = animations[page]
        assert exit_animation.duration() == settings['detail_page_fade_duration_exit']
        exit_animation.setCurrentTime(exit_animation.duration())
        assert window.search.text() == name and card.isVisible() and card.hasFocus()
        window.search.clear()
        QTest.mouseClick(window.games[2], Qt.MouseButton.LeftButton)
        assert window.scene == 'detail_bg' and not window.play.isChecked()
        for key in ('autoinstall', 'wine', 'settings', 'themes'):
            QTest.mouseClick(window.tabs[key], Qt.MouseButton.LeftButton)
            assert window.pages.currentWidget() is window.scenes[key]
            assert not window.play.isVisible()
            assert sum(tab.isChecked() for tab in window.tabs.values()) == 1
    finally:
        window.close()
        app.processEvents()


def test_preview_vertical_library_uses_theme_columns() -> None:
    app = QApplication.instance() or QApplication([])
    window = runpy.run_path(str(EDITOR))['ThemeEditor']()
    window.show()
    try:
        layout = window.controls['layout']
        layout.setCurrentIndex(layout.findData('vertical'))
        config = window.preview_theme().GAME_CARD_VERTICAL
        card = window.games[0]
        assert window.table_header.isVisible() and card.table_row.isVisible()
        assert not card.cover.isVisible() and not card.table_cover.pixmap().isNull()
        assert card.table_cells[0].text() == card.name
        assert card.table_cells[-1].text() == 'steam'
        for index, stretch in enumerate(config['column_stretches'], 1):
            assert window.table_header_layout.stretch(index) == card.table_layout.stretch(index) == stretch
        layout.setCurrentIndex(layout.findData('horizontal_top'))
        assert not window.table_header.isVisible() and not card.table_row.isVisible()
        assert window.cards.itemAtPosition(0, 1).widget() is window.games[1]
    finally:
        window.close()
        app.processEvents()


@pytest.mark.parametrize('variant', [0, 1])
def test_preview_card_uses_base_theme_hover(variant: int) -> None:
    app = QApplication.instance() or QApplication([])
    window = runpy.run_path(str(EDITOR))['ThemeEditor']()
    window.variants.setCurrentIndex(variant)
    window.show()
    try:
        app.processEvents()
        window.search.setFocus()
        card = window.games[0]
        theme = window.preview_theme()
        settings = theme.GAME_CARD_ANIMATION
        assert card.animations.theme is theme
        point = QPointF(10, 10)
        app.sendEvent(card, QEvent(QEvent.Type.Leave))
        idle = card.grab().toImage()
        app.sendEvent(card, QEnterEvent(point, point, point))
        thickness = card.animations.thickness_anim
        gradient = card.animations.gradient_anim
        assert thickness.endValue() == settings['hover_border_width']
        assert thickness.duration() == settings['thickness_anim_duration']
        assert gradient.state() == QAbstractAnimation.State.Running
        assert gradient.duration() == settings['gradient_anim_duration']
        thickness.setCurrentTime(thickness.duration() // 2)
        assert card.grab().toImage() != idle
        app.sendEvent(card, QEvent(QEvent.Type.Leave))
        assert thickness.endValue() == settings['default_border_width']
        assert thickness.easingCurve().type().name == settings['thickness_easing_curve_out']
        assert card.animations.gradient_anim is None
    finally:
        window.close()
        app.processEvents()


def test_animation_selector_and_demo() -> None:
    app = QApplication.instance() or QApplication([])
    editor = runpy.run_path(str(EDITOR))
    window = editor['ThemeEditor']()
    window.show()
    try:
        app.processEvents()
        window.base.setCurrentIndex(window.base.findData('classic'))
        card = window.games[0]
        assert card.animations._animation_type() == 'glow'
        hover = window.controls['card_animation_type']
        for effect in editor['ANIMATION_OPTIONS']['card_animation_type'][1]:
            hover.setCurrentIndex(hover.findData(effect))
            assert card.animations._animation_type() == ('glow' if effect == 'inherit' else effect)
        transition = window.controls['detail_page_animation_type']
        for effect in editor['ANIMATION_OPTIONS']['detail_page_animation_type'][1]:
            transition.setCurrentIndex(transition.findData(effect))
            window.transition_demo.click()
            page = window.scenes['detail_bg']
            enter = window.detail_transition.animations[page]
            enter.setCurrentTime(enter.duration())
            window.transition_demo.click()
            exit_animation = window.detail_transition.animations[page]
            exit_animation.setCurrentTime(exit_animation.duration())
            assert window.scene == 'library_bg'
            assert page.graphicsEffect() is None
        window.variants.setCurrentIndex(1)
        assert transition.currentData() == 'inherit'
        assert window.base.currentData() == 'standart-light'
        window.variants.setCurrentIndex(0)
        assert transition.currentData() == effect
        assert window.base.currentData() == 'classic'
    finally:
        window.close()
        app.processEvents()


def test_keyboard_and_preloader_previews(monkeypatch: pytest.MonkeyPatch) -> None:
    app = QApplication.instance() or QApplication([])
    editor = runpy.run_path(str(EDITOR))
    keyboard_class = editor['VirtualKeyboard']
    preloader_class = editor['Preloader']
    monkeypatch.setattr(keyboard_class, 'get_layouts_setxkbmap', lambda self: [])
    observed = []

    def inspect_dialog(dialog: QDialog) -> int:
        if (keyboard := dialog.findChild(keyboard_class)) is not None:
            observed.append(keyboard.keyboard_animations._get_animation_type())
        if (preloader := dialog.findChild(preloader_class)) is not None:
            observed.append((preloader._style, preloader._bat_color.name()))
        dialog.close()
        return 0

    monkeypatch.setattr(QDialog, 'exec', inspect_dialog)
    window = editor['ThemeEditor']()
    try:
        keyboard = window.controls['virtual_keyboard_animation_type']
        keyboard.setCurrentIndex(keyboard.findData('slide_bounce'))
        window.preview_keyboard()
        preloader = window.controls['preloader']
        preloader.setCurrentIndex(preloader.findData('dots'))
        window.preview_preloader()
        preloader.setCurrentIndex(preloader.findData('bat'))
        window.palettes['dark']['color_accent'] = '#2878d0'
        window.preview_preloader()
        assert observed[0] == 'slide_bounce'
        assert observed[1][0] == 'dots'
        assert observed[2] == ('bat', '#2878d0')
    finally:
        window.close()
        app.processEvents()


def test_placeholder_resource_preview_and_restore(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = QApplication.instance() or QApplication([])
    window = runpy.run_path(str(EDITOR))['ThemeEditor']()
    source = tmp_path / 'cover.png'
    image = QImage(60, 40, QImage.Format.Format_RGB32)
    color = QColor('#d9218f')
    image.fill(color)
    assert image.save(str(source))
    monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *args: (str(source), ''))
    window.show()
    try:
        window.asset_kind.setCurrentIndex(window.asset_kind.findData('placeholder'))
        window.asset_replace.click()
        assert window.asset_restore.isEnabled()
        window.games[-1].click()
        assert window.details_cover.pixmap().toImage().pixelColor(10, 10) == color
        window.variants.setCurrentIndex(1)
        assert not window.asset_restore.isEnabled()
        assert window.details_cover.pixmap().toImage().pixelColor(10, 10) != color
        window.variants.setCurrentIndex(0)
        assert window.asset_restore.isEnabled()
        window.asset_restore.click()
        assert window.details_cover.pixmap().toImage().pixelColor(10, 10) != color
        window.history.undo()
        assert window.details_cover.pixmap().toImage().pixelColor(10, 10) == color
        window.history.redo()
        assert window.details_cover.pixmap().toImage().pixelColor(10, 10) != color
    finally:
        window.close()
        app.processEvents()


@pytest.mark.parametrize('extension', ['.zip', '.tar.gz'])
def test_export_animation_and_resources(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, extension: str) -> None:
    editor = runpy.run_path(str(EDITOR))
    editor_class = editor['ThemeEditor']
    app = QApplication.instance() or QApplication([])
    window = editor_class()
    archive = tmp_path / f'custom{extension}'
    image_path = tmp_path / 'sample.png'
    image = QImage(60, 40, QImage.Format.Format_RGB32)
    image.fill(QColor('#b085ff'))
    assert image.save(str(image_path))
    sound = tmp_path / 'sample.wav'
    with wave.open(str(sound), 'wb') as stream:
        stream.setparams((1, 2, 8000, 0, 'NONE', 'not compressed'))
        stream.writeframes(bytes(800))
    video = tmp_path / 'sample.mp4'
    video.write_bytes(b'local video fixture')
    assets = {'dark': {('placeholder', 'placeholder'): image_path, ('icon', 'search'): image_path,
                       ('sound', 'click'): sound, ('boot', 'bootanimation'): video}}
    selection = {'dark': {'base': 'classic', 'card_animation_type': 'stripe', 'detail_page_animation_type': 'slide_up',
                          'virtual_keyboard_animation_type': 'fade', 'preloader': 'bat'}}
    window.palettes['dark']['color_accent'] = '#2878d0'
    screenshots = {mode: [image_path] for mode in window.palettes}
    try:
        editor['export_theme'](archive, 'custom', {'name_en': 'Custom'}, window.palettes, selection, screenshots, assets)
        destination = tmp_path / 'themes'
        monkeypatch.setattr(theme_store_workers, 'THEMES_DIRS', [destination])
        assert set(theme_store_workers._install_theme_archive(str(archive))) == {'custom', 'custom-light'}
        from portprotonqt import theme_manager

        monkeypatch.setattr(theme_manager, 'THEMES_DIRS', [str(destination), str(EDITOR.parents[1] / 'portprotonqt/themes')])
        exported = theme_manager.load_theme('custom')
        assert exported.THEME_INHERITS == 'classic'
        assert exported.GAME_CARD_ANIMATION['card_animation_type'] == 'stripe'
        assert exported.GAME_CARD_ANIMATION['detail_page_animation_type'] == 'slide_up'
        assert exported.virtual_keyboard_animation_type == 'fade'
        assert exported.PRELOADER['style'] == 'bat'
        assert exported.PRELOADER['bat_color'] == '#2878d0'
        assert (destination / 'custom/images/icons/placeholder.png').read_bytes() == image_path.read_bytes()
        assert (destination / 'custom/images/icons/search.png').is_file()
        assert (destination / 'custom/sounds/click.wav').read_bytes() == sound.read_bytes()
        assert (destination / 'custom/bootanimation.mp4').read_bytes() == video.read_bytes()
        assert not (destination / 'custom-light/bootanimation.mp4').exists()
    finally:
        window.close()
        app.processEvents()


def test_interactive_controls() -> None:
    app = QApplication.instance() or QApplication([])
    window = runpy.run_path(str(EDITOR))['ThemeEditor']()
    window.show()
    try:
        window.screen_list.setCurrentItem(window.screen_items['widgets'])
        app.processEvents()
        assert window.samples.isVisible() and not window.search.isVisible()
        window.prefix.setEditText('CUSTOM')
        window.renderer.setCurrentIndex(1)
        window.volume.setValue(42)
        assert window.level.value() == 42
        window.sound.click()
        assert not window.volume.isEnabled()
        window.limit.setValue(90)
        assert window.fps.value() == 90
        window.fps.setValue(120)
        assert window.limit.value() == 120
        window.favorite.click()
        window.windowed.click()
        window.variants.setCurrentIndex(1)
        assert window.favorite.isChecked() and window.windowed.isChecked()
        assert window.prefix.currentText() == 'CUSTOM'
        window.reset.click()
        assert window.prefix.currentText() == 'DEFAULT' and window.renderer.currentIndex() == 0
        assert window.volume.isEnabled() and not window.favorite.isChecked()
        window.screen_list.setCurrentItem(window.screen_items['library_bg'])
        window.games[0].click()
        assert window.play.isVisible() and not window.samples.isVisible()
        window.play.click()
        assert window.play.isChecked()
    finally:
        window.close()
        app.processEvents()


def test_site_archive_and_kvantum_colors(tmp_path: Path) -> None:
    from PySide6.QtGui import QImage

    editor = runpy.run_path(str(EDITOR))
    svg = tmp_path / 'Nord.svg'
    svg.write_text('<svg><g id="button-focused"><rect fill="#fff" opacity=".2"/></g>'
                   '<g id="slidercursor-tickless-normal"><rect opacity=".001"/>'
                   '<circle style="fill:#dbdee5"/></g></svg>')
    extra = editor['kvantum_colors'](svg, '#252a33')
    assert extra == {'color_surface_hover': '#51555c', 'color_slider_handle': '#dbdee5'}
    palettes = {key: dict(zip(editor['ROLES'], values, strict=True)) for key, (_, values) in editor['BASES'].items()}
    palettes['dark'].update(extra, secondary='#ffcc55')
    archive = tmp_path / 'nord.tar.gz'
    shot = tmp_path / 'shot.png'
    image = QImage(64, 64, QImage.Format.Format_RGB32)
    image.fill(0)
    assert image.save(str(shot))
    args = (archive, 'nord', {'name_en': 'Nord'}, palettes)
    with pytest.raises(ValueError):
        editor['export_theme'](*args, screenshots={'dark': [shot]})
    assert not archive.exists()
    editor['export_theme'](*args, screenshots={key: [shot] for key in palettes})
    with tarfile.open(archive, 'r:gz') as theme:
        for name in ('nord', 'nord-light'):
            assert theme.getmember(f'{name}/images/screenshots/000.png').size == shot.stat().st_size
            metadata = theme.extractfile(f'{name}/metainfo.ini')
            assert metadata is not None
            config = ConfigParser(interpolation=None)
            config.read_string(metadata.read().decode())
            assert config['Metainfo']['author'] == 'theme-generator'
            source = theme.extractfile(f'{name}/styles.py')
            assert source is not None
            styles = source.read().decode()
            assert 'NAV_WIDGET_STYLE' in styles and 'PLAY_BUTTON_STYLE' in styles
            if name == 'nord':
                assert "color_slider_handle = '#dbdee5'" in styles
                assert "color_favorite_star = '#ffcc55'" in styles


@pytest.mark.parametrize('mode', ['dark', 'light'])
def test_generated_detail_button_palette_follows_state(mode: str) -> None:
    editor = runpy.run_path(str(EDITOR))
    palette = dict(zip(editor['ROLES'], editor['BASES'][mode][1], strict=True))
    colors = editor['theme_colors'](palette, mode)
    foreground = colors['color_text_dark' if mode == 'light' else 'color_text']
    styles = editor['action_styles'](colors, foreground)
    rules = {}
    for block in styles['PLAY_BUTTON_STYLE'].strip().rstrip('}').split('}'):
        selectors, declarations = block.split('{', 1)
        for selector in selectors.split(','):
            rules[selector.strip()] = dict(
                (name.strip(), value.strip())
                for name, value in (item.split(':', 1) for item in declarations.split(';') if item.strip())
            )
    assert rules['QPushButton']['background'] == colors['color_nav_background']
    assert rules['QPushButton']['color'] == foreground
    for icon in ('play', 'stop', 'settings', 'edit', 'search', 'addgame', 'update', 'save'):
        assert styles['ICON_COLORS'][icon] == foreground
    for state in ('hover', 'focus', 'pressed'):
        rule = rules[f'QPushButton:{state}:enabled']
        assert rule['background'] == colors['color_accent']
        icon_state = 'focused' if state == 'focus' else state
        assert rule['color'] == styles['ICON_COLORS'][f'*_{icon_state}'] == colors['color_text_accent_hover']
    assert rules['QPushButton:disabled']['background'] == colors['color_combo_disabled_bg']
    assert rules['QPushButton:disabled']['color'] == colors['color_combo_disabled_text']


def test_secondary_follows_source_colors(tmp_path: Path) -> None:
    from PySide6.QtGui import QColor, QImage

    editor = runpy.run_path(str(EDITOR))
    teal = dict(zip(editor['ROLES'], ('#2c2c2c', '#454545', '#ffffff', '#4db6ac', '#101010'), strict=True))
    colors = editor['theme_colors'](teal, 'dark')
    for key in ('color_favorite_star', 'color_nav_background', 'color_slider_handle'):
        assert abs(QColor(colors[key]).hue() - QColor(teal['color_accent']).hue()) <= 2

    image = QImage(200, 100, QImage.Format.Format_RGB32)
    image.fill(QColor('#201f1d'))
    for x in range(200):
        for y in range(20):
            image.setPixelColor(x, y, QColor('#d0ccb7'))
    image.setPixelColor(0, 50, QColor('#00ffff'))
    for x in range(4):
        image.setPixelColor(x, 60, QColor('#cd4a3b'))
    path = tmp_path / 'details.png'
    assert image.save(str(path))
    palette = editor['read_external_palette'](path)
    assert palette['secondary'] == '#cd4a3b'
    assert editor['theme_colors'](palette, 'dark')['color_favorite_star'] == '#cd4a3b'
