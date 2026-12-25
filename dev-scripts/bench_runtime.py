#!/usr/bin/env python3
"""Compare PortProtonQt revisions in isolated Xvfb sessions.

Run from a checkout using its Python environment, for example:
  .venv/bin/python dev-scripts/bench_runtime.py --output runtime.csv
  .venv/bin/python dev-scripts/bench_runtime.py --modes all --output matrix.csv

Each round starts a fresh profile. CPU is reported as a percentage of one
core; PSS and CPU include the application's descendants (not Xvfb or D-Bus).
The focus/background/tray modes use the same synthetic library. silent-flag
starts the library with --silent but no target. game and silent-game launch a
sleeping stand-in with an empty library, not Wine or a real game.
Only tracked files from the selected Git revisions are used. The Python
environment must have compatible dependencies for both revisions. For less
interference between instances, use --jobs 1.
"""

import argparse
import csv
import math
import os
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack
from pathlib import Path
from statistics import median

import psutil
from PySide6.QtGui import QColor, QImage, QPainter

MODES = ('focus', 'background', 'tray', 'silent-flag', 'game', 'silent-game')
GAME_MODES = ('game', 'silent-game')
SCRIPTS = Path(__file__).resolve().parent
REPO = SCRIPTS.parent


def export_revision(root, label, ref):
    commit = subprocess.check_output(
        ['git', 'rev-parse', '--verify', '--end-of-options', f'{ref}^{{commit}}'], cwd=REPO, text=True
    ).strip()
    dest = root / label
    dest.mkdir()
    with subprocess.Popen(['git', 'archive', commit], cwd=REPO, stdout=subprocess.PIPE) as archive:
        subprocess.run(['tar', '-xf', '-', '-C', str(dest)], stdin=archive.stdout, check=True)
        if archive.wait() != 0:
            raise RuntimeError(f'Could not export {ref}')
    return commit


def make_art(root, count):
    art = root / 'art'
    art.mkdir()
    for index in range(count):
        image = QImage(250, 375, QImage.Format.Format_RGB32)
        image.fill(QColor(index % 256, index * 5 % 256, index * 17 % 256))
        with QPainter(image) as painter:
            for y in range(0, 375, 8):
                painter.setPen(QColor((index + y) % 256, index * y % 256, y % 256))
                painter.drawLine(0, y, 249, 374 - y)
        if not image.save(str(art / f'{index}.jpg'), 'JPG', 88):
            raise RuntimeError('Could not save synthetic artwork')


def make_profile(root, profile, rev, mode, count):
    env = {key: os.environ[key] for key in ('PATH', 'LANG', 'USER') if key in os.environ}
    for key in ('HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_CACHE_HOME', 'XDG_STATE_HOME',
                'XDG_RUNTIME_DIR', 'TMPDIR'):
        dest = profile / key.lower()
        dest.mkdir(mode=0o700)
        env[key] = str(dest)
    library = profile / 'library'
    library.mkdir()
    for index in range(count):
        (library / f'{index:04}.desktop').write_text(
            f'[Desktop Entry]\nType=Application\nName=Benchmark Game {index:04}\n'
            f'Exec=portproton "{library}/game{index:04}.exe"\nIcon={root}/art/{index}.jpg\n'
        )
    if mode in GAME_MODES:
        target = library / 'game0000.exe'
        shutil.copy2(shutil.which('sleep'), target)
        env['PPQT_BENCH_TARGET'] = str(target)
    env.update(PYTHONPATH=str(root / rev), PYTHONDONTWRITEBYTECODE='1', QT_QPA_PLATFORM='xcb',
               XDG_SESSION_TYPE='x11', QT_SCALE_FACTOR='1', PPQT_BENCH_MODE=mode,
               PPQT_BENCH_GAMES=str(count), PPQT_BENCH_LIBRARY=str(library),
               PPQT_BENCH_READY=str(profile / 'ready'))
    return env


def stop_subprocess(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def stop_session(wrapper):
    if wrapper.poll() is not None:
        return
    try:
        os.killpg(wrapper.pid, signal.SIGTERM)
        wrapper.wait(timeout=5)
    except ProcessLookupError:
        wrapper.wait()
    except subprocess.TimeoutExpired:
        os.killpg(wrapper.pid, signal.SIGKILL)
        wrapper.wait()


def start_display(stack, log):
    reader, writer = os.pipe()
    with os.fdopen(reader, 'rb') as pipe:
        try:
            xvfb = subprocess.Popen(
                ['Xvfb', '-displayfd', str(writer), '-screen', '0', '1920x1080x24',
                 '-nolisten', 'tcp', '-extension', 'GLX'], pass_fds=(writer,), stdout=log, stderr=log
            )
        finally:
            os.close(writer)
        stack.callback(stop_subprocess, xvfb)
        if not select.select([pipe], [], [], 10)[0]:
            raise RuntimeError('Xvfb startup timed out')
        number = pipe.readline().decode().strip()
    if not number.isdecimal():
        raise RuntimeError('Xvfb did not report a display number')
    return f':{number}'


def wait_ready(wrapper, marker, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and wrapper.poll() is None:
        fields = marker.read_text().split() if marker.exists() else []
        if len(fields) == 3:
            pid, cards, geometry = fields
            return psutil.Process(int(pid)), int(cards), geometry
        time.sleep(0.2)
    raise RuntimeError('Application did not reach the requested state')


def stop_app(process):
    try:
        process.terminate()
        process.wait(timeout=8)
    except psutil.NoSuchProcess:
        return
    except psutil.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def set_focus(stack, env, log, process, mode):
    def xdotool(*args):
        return subprocess.check_output(['xdotool', *args], env=env, text=True, timeout=5).split()

    xdotool('mousemove', '1919', '1079')
    if mode not in ('focus', 'background', 'silent-flag', 'game'):
        return
    window = xdotool('search', '--onlyvisible', '--pid', str(process.pid))[0]
    xdotool('windowfocus', '--sync', window)
    if mode == 'background':
        other = subprocess.Popen(['xmessage', '-title', 'Benchmark foreground', 'Foreground'],
                                 env=env, stdout=log, stderr=log)
        stack.callback(stop_subprocess, other)
        other_window = xdotool('search', '--sync', '--onlyvisible', '--name', '^Benchmark foreground$')[0]
        xdotool('windowfocus', '--sync', other_window)


def sample(process):
    clocks = {}
    pss = 0
    for child in [process, *process.children(recursive=True)]:
        try:
            cpu = child.cpu_times()
            rollup = Path(f'/proc/{child.pid}/smaps_rollup').read_text()
        except (FileNotFoundError, ProcessLookupError, psutil.NoSuchProcess):
            if child == process:
                raise
            continue
        clocks[child.pid, child.create_time()] = cpu.user + cpu.system
        pss += next(int(line.split()[1]) for line in rollup.splitlines() if line.startswith('Pss:'))
    return time.monotonic(), clocks, pss / 1024


def measure_idle(process, idle):
    start, before, _ = sample(process)
    for _ in range(3):
        time.sleep(idle)
        end, after, pss = sample(process)
        if before.keys() == after.keys():
            cpu = 100 * sum(after[key] - before[key] for key in after) / (end - start)
            return pss, len(after), cpu
        start, before = end, after
    raise RuntimeError('Process tree did not stabilize during the CPU measurement')


def run_case(root, options, job):
    mode, count, round_number, rev, commit = job
    profile = root / f'{rev}-{mode}-{count}-{round_number}'
    profile.mkdir()
    env = make_profile(root, profile, rev, mode, count)
    try:
        with (profile / 'log').open('w') as log, ExitStack() as stack:
            env['DISPLAY'] = start_display(stack, log)
            wrapper = subprocess.Popen(
                ['dbus-run-session', '--', sys.executable, str(SCRIPTS / 'bench_runtime_probe.py')],
                cwd=root / rev, env=env, stdout=log, stderr=log, start_new_session=True,
            )
            stack.callback(stop_session, wrapper)
            process, cards, geometry = wait_ready(wrapper, Path(env['PPQT_BENCH_READY']), options.timeout)
            stack.callback(stop_app, process)
            if geometry != '1280x720' or cards != count:
                raise RuntimeError(f'Unexpected window size or card count: {geometry}, {cards}')
            game = None
            if mode in GAME_MODES:
                pid = int(Path(f'{env["PPQT_BENCH_TARGET"]}.pid').read_text())
                game = next(child for child in process.children(recursive=True) if child.pid == pid)
                stack.callback(stop_app, game)
            set_focus(stack, env, log, process, mode)
            time.sleep(options.settle)
            pss, processes, cpu = measure_idle(process, options.idle)
            if game is not None:
                if not game.is_running():
                    raise RuntimeError('The test game exited before the measurement finished')
                game.terminate()
                if mode == 'silent-game' and wrapper.wait(timeout=30) != 0:
                    raise RuntimeError('Silent launch did not exit cleanly after the test game')
            return (*job, pss, processes, cpu)
    except Exception as error:
        raise RuntimeError(f'{mode}/{count}/{rev}: {error}; see {profile / "log"}') from error


def parse_options():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--base', default='v1.5.0', help='Git revision to compare against')
    parser.add_argument('--head', default='HEAD', help='Git revision to benchmark')
    parser.add_argument('--modes', default='focus', help=f'Comma-separated modes or all: {", ".join(MODES)}')
    parser.add_argument('--library-sizes', default='0,300,1000', help='Comma-separated counts; game modes use 0')
    parser.add_argument('--rounds', type=int, default=3)
    parser.add_argument('--settle', type=float, default=45)
    parser.add_argument('--idle', type=float, default=30)
    parser.add_argument('--timeout', type=float, default=240, help='Readiness timeout in seconds')
    parser.add_argument('--jobs', type=int, default=2, help='Maximum instances measured concurrently')
    parser.add_argument('--output', type=Path, default=Path('runtime-bench.csv'))
    parser.add_argument('--keep', action='store_true', help='Keep temporary profiles and logs on success')
    options = parser.parse_args()
    options.modes = MODES if options.modes == 'all' else tuple(dict.fromkeys(options.modes.split(',')))
    try:
        options.sizes = tuple(dict.fromkeys(map(int, options.library_sizes.split(','))))
    except ValueError:
        parser.error('--library-sizes must contain integers separated by commas')
    if (not all(mode in MODES for mode in options.modes) or min(options.sizes) < 0
            or min(options.jobs, options.rounds) < 1 or min(options.idle, options.timeout) <= 0
            or options.settle < 0 or not all(map(math.isfinite, (options.settle, options.idle, options.timeout)))):
        parser.error('Invalid modes, library sizes, jobs, rounds, or timing')
    required = ['git', 'tar', 'Xvfb', 'dbus-run-session', 'xdotool']
    if 'background' in options.modes:
        required.append('xmessage')
    if any(mode in GAME_MODES for mode in options.modes):
        required.append('sleep')
    missing = [command for command in required if shutil.which(command) is None]
    if missing:
        parser.error(f'Missing commands: {", ".join(missing)}')
    return options


def main():
    options = parse_options()
    root = Path(tempfile.mkdtemp(prefix='ppqt-bench-', dir='/tmp'))
    print(f'Benchmark profiles and logs: {root}', flush=True)
    complete = False
    try:
        with options.output.open('x', newline='', buffering=1) as output:
            commits = {label: export_revision(root, label, ref)
                       for label, ref in (('base', options.base), ('head', options.head))}
            if any(mode not in GAME_MODES for mode in options.modes):
                make_art(root, max(options.sizes))
            writer = csv.writer(output)
            writer.writerow(('scenario', 'games', 'round', 'revision', 'commit', 'pss_mib', 'processes', 'cpu_pct'))
            failed = False
            measurements = defaultdict(list)
            for index in range(1, options.rounds + 1):
                with ThreadPoolExecutor(max_workers=options.jobs) as pool:
                    futures = [pool.submit(run_case, root, options, (mode, count, index, label, commit))
                               for mode in options.modes
                               for count in ((0,) if mode in GAME_MODES else options.sizes)
                               for label, commit in commits.items()]
                    for future in as_completed(futures):
                        try:
                            row = future.result()
                        except RuntimeError as error:
                            print(error, file=sys.stderr, flush=True)
                            failed = True
                            continue
                        writer.writerow(row)
                        mode, count, _, rev, _, pss, processes, cpu = row
                        measurements[mode, count, rev].append((pss, cpu))
                        print(f'{mode} / {count} games / {rev}: {pss:.1f} MiB, '
                              f'{cpu:.2f}% CPU, {processes} process(es)', flush=True)
            if not failed and options.rounds > 1:
                print('Medians across rounds:')
                for (mode, count, rev), values in sorted(measurements.items()):
                    pss, cpu = zip(*values, strict=True)
                    print(f'{mode} / {count} games / {rev}: {median(pss):.1f} MiB, {median(cpu):.2f}% CPU')
            complete = not failed
        return 0 if complete else 1
    finally:
        if complete and not options.keep:
            shutil.rmtree(root)


if __name__ == '__main__':
    sys.exit(main())
