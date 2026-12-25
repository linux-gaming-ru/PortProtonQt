#!/usr/bin/env python3
"""Child process for bench_runtime.py; not a standalone benchmark."""

import os
import signal
import sys
from pathlib import Path

if __name__ == '__main__' and sys.argv[1:2] == ['--test-launcher']:
    if len(sys.argv) >= 3 and sys.argv[2] == os.environ.get('PPQT_BENCH_TARGET'):
        target = sys.argv[2]
        Path(f'{target}.pid').write_text(str(os.getpid()))
        os.execv(target, [target, '1800'])
    sys.exit(0)


def main():
    import requests
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    def offline(*args, **kwargs):
        raise requests.ConnectionError('benchmark: external HTTP disabled')

    requests.sessions.Session.request = offline

    from portprotonqt import app, main_window
    from portprotonqt.config.game import GameConfig
    from portprotonqt.config.portproton import save_portdata_path_to_config
    from portprotonqt.config.window import MainWindowConfig

    main_window_type = main_window.MainWindow
    mode = os.environ['PPQT_BENCH_MODE']
    target = os.getenv('PPQT_BENCH_TARGET')
    expected_count = int(os.environ['PPQT_BENCH_GAMES'])
    marker = Path(os.environ['PPQT_BENCH_READY'])
    if not save_portdata_path_to_config(os.environ['PPQT_BENCH_LIBRARY']):
        raise RuntimeError('Cannot configure the temporary library')
    GameConfig().set_display_filter('portproton')
    MainWindowConfig().set_geometry(1280, 720)

    def test_launcher():
        return [sys.executable, str(Path(__file__).resolve()), '--test-launcher']

    app.get_portproton_start_command = test_launcher
    main_window.get_portproton_start_command = test_launcher
    if target:
        main_window_type._check_alt_i586_dependencies_before_launch = lambda self: True
        main_window_type._check_missing_prefix_before_launch = lambda *args: None
    if mode == 'game':
        from shlex import quote

        handle_launch_exe = main_window_type.handle_launch_exe

        def open_and_play(window, path, *args, **kwargs):
            handle_launch_exe(window, path, *args, **kwargs)
            QTimer.singleShot(1000, window, lambda: window.toggleGame(quote(path)))

        main_window_type.handle_launch_exe = open_and_play

    class BenchmarkApplication(QApplication):
        def __init__(self, argv):
            super().__init__(argv)
            timer = QTimer(self)
            timer.setInterval(250)

            def ready():
                for window in self.topLevelWidgets():
                    if not isinstance(window, main_window_type):
                        continue
                    if target:
                        if not Path(f'{target}.pid').exists() or window.isVisible() != (mode == 'game'):
                            continue
                        cards = 0
                    else:
                        manager = window.game_library_manager
                        cards = len(manager.game_card_cache)
                        if (not window.isVisible() or window.tray_manager is None
                                or getattr(window, 'boot_animation', None) is not None
                                or window.startup_load_timer.isActive() or window._loading_games
                                or getattr(manager, '_incremental_add_queue', ())
                                or len(window.games) != expected_count or cards != expected_count):
                            continue
                        if mode == 'tray':
                            window.tray_manager.toggle_window_action()
                            if window.isVisible():
                                raise RuntimeError('Tray action did not hide the window')
                    marker.write_text(f'{os.getpid()} {cards} {window.width()}x{window.height()}')
                    timer.stop()
                    return

            timer.timeout.connect(ready)
            timer.start()
            signal.signal(signal.SIGTERM, lambda *_: self.quit())
            heartbeat = QTimer(self)
            heartbeat.timeout.connect(lambda: None)
            heartbeat.start(1000)

    app.QApplication = BenchmarkApplication
    sys.argv = ['portprotonqt']
    if mode in ('silent-flag', 'silent-game'):
        sys.argv.append('--silent')
    if target:
        sys.argv.append(target)
    app.main()


if __name__ == '__main__':
    sys.exit(main())
