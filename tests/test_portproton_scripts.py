"""Tests for the bundled PortProton shell scripts."""
import ctypes
import os
import shutil
import subprocess
from pathlib import Path
from unittest.mock import Mock, patch

from pytest import mark, skip


@mark.parametrize("enabled", ["0", "1"])
def test_steamplay_runtime_follows_game_settings(tmp_path: Path, enabled: str) -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").resolve()
    (tmp_path / "123.exe.ppdb").write_text(f'export PW_USE_RUNTIME="{enabled}"\n')
    result = subprocess.run(
        ["bash", "-c", '''
source "$1"
pw_check_and_download_plugins() { :; }
pw_skip_get_info() { :; }
var_winedlloverride_update() { :; }
pw_list_install_dll_in_prefix() { :; }
gui_proton_downloader() { :; }
init_wine_ver() { PROTON_RUNNER=/fake/proton; }
check_wayland_session() { return 1; }
python_module() {
    [[ "$*" == 'steam_runtime /fake/proton' ]] || return 1
    echo '/fake/runtime'
}
pw_init_runtime() {
    printf '%s\\n' "$PW_USE_RUNTIME" "$PW_STEAM_RUNTIME_ENTRY"
    exit 0
}
start_portproton
''', "bash", str(helper)],
        env={"PATH": os.defpath, "PW_STEAMPLAY": "1", "SteamAppId": "123",
             "PW_EXE_FILE": str(tmp_path / "game.exe"), "STEAM_SCRIPTS": str(tmp_path),
             "PW_USE_RUNTIME": "0" if enabled == "1" else "1"},
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == ["0", "/fake/runtime" if enabled == "1" else ""]


@mark.parametrize("steamplay", ["0", "1"])
def test_steamplay_stop_skips_local_prefix_cleanup(tmp_path: Path, steamplay: str) -> None:
    drive_c = tmp_path / "data/prefixes/local/drive_c"
    drive_c.mkdir(parents=True)
    temporary = drive_c / "test.tmp"
    temporary.touch()
    result = subprocess.run(
        ["bash", "-c", '''
source "$1"
pw_remove_session_env() { :; }
check_wayland_session() { return 0; }
kill_portwine() { :; }
pw_auto_create_shortcut() { echo shortcut; }
add_in_stop_portproton() { :; }
pw_restore_power_profile() { :; }
stop_portproton
''', "bash", "build-aux/share/portproton/scripts/functions_helper"],
        env={"PATH": os.defpath, "PORT_DATA_PATH": str(tmp_path), "PW_STEAMPLAY": steamplay,
             "PW_PREFIX_NAME": "" if steamplay == "1" else "local", "PW_LOG": "1"},
        capture_output=True, text=True, check=True,
    )
    assert result.stderr == ""
    assert result.stdout.strip() == ("" if steamplay == "1" else "shortcut")
    assert temporary.exists() is (steamplay == "1")


@mark.parametrize("verb", ["run", "waitforexitandrun"])
def test_steamplay_launch_uses_runtime_entry_point(tmp_path: Path, verb: str) -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").resolve()
    runtime = tmp_path / "Steam Linux Runtime entry point"
    runtime.write_text('#!/bin/bash\n[[ ! -v LD_LIBRARY_PATH ]] || exit 2\nprintf "%s\\n" "$@"\nexit 37\n')
    runtime.chmod(0o755)
    result = subprocess.run(
        ["bash", "-c", '''
source "$1"
start_portproton() { :; }
get_and_set_reg_file() { :; }
portwine_launch 'game argument'
''', "bash", str(helper)],
        env={"PATH": os.defpath, "PW_LOG": "1", "PW_STEAMPLAY": "1",
             "PATH_TO_GAME": str(tmp_path), "PW_STEAM_RUNTIME_ENTRY": str(runtime),
             "PW_STEAMPLAY_WORKDIR": str(tmp_path) if verb == "run" else "",
             "PROTON_RUNNER": "/fake proton", "PW_EXE_FILE": "/fake game.exe",
             "LD_LIBRARY_PATH": "/host-only"},
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 37, result.stderr
    assert result.stdout.splitlines()[-6:] == [
        f"--verb={verb}", "--", "/fake proton", verb, "/fake game.exe", "game argument",
    ]


def test_steamplay_without_container_keeps_portable_libraries(tmp_path: Path) -> None:
    proton = tmp_path / "proton"
    proton.write_text('#!/bin/bash\nprintf "%s\\n" "$LD_LIBRARY_PATH" "$PATH"\n')
    proton.chmod(0o755)
    result = subprocess.run(
        ["bash", "-c", '''
source "$1"
start_portproton() { :; }
get_and_set_reg_file() { :; }
portwine_launch
''', "bash", "build-aux/share/portproton/scripts/functions_helper"],
        env={"PATH": os.defpath, "PW_LOG": "1", "PW_STEAMPLAY": "1",
             "PATH_TO_GAME": str(tmp_path), "PROTON_RUNNER": str(proton),
             "PW_PLUGINS_PATH": "/plugins", "LD_LIBRARY_PATH": "/host",
             "STEAM_RUNTIME_LIBRARY_PATH": "/steam-client"},
        capture_output=True, text=True, check=True,
    )
    assert result.stdout.splitlines()[-2:] == [
        "/host:/plugins/portable/lib/lib64:/plugins/portable/lib/lib32",
        f"/plugins/portable/bin:{os.defpath}",
    ]


@mark.parametrize("platform,stack,expected", [
    ((b"apple,arm-platform", "16384"), (True, "", True), "muvm"),
    ((b"apple,arm-platform", "65536"), (True, "", True), "muvm"),
    ((b"apple,arm-platform", "16384"), (True, "userpages", True), "userpages"),
    ((b"apple,arm-platform", "16384"), (False, "aurora/userpages", True), "userpages"),
    ((b"apple,arm-platform", "16384"), (True, "steam/steam-4k-pages", True), "steam-4k-pages"),
    ((b"apple,arm-platform", "16384"), (True, "userpages", False), "muvm"),
    ((b"apple,arm-platform", "4096"), (True, "userpages", True), ""),
    ((b"apple,arm-platform", ""), (True, "userpages", True), ""),
    ((b"apple,arm-platform-extra", "16384"), (True, "userpages", True), ""),
    ((None, "16384"), (True, "", True), ""),
    ((b"apple,arm-platform", "16384"), (False, "", True), ""),
])
def test_start_script_page_size(
    tmp_path: Path, platform: tuple[bytes | None, str],
    stack: tuple[bool, str, bool], expected: str,
) -> None:
    compatible, page_size = platform
    has_muvm, helper, supports_4k = stack
    device_tree = tmp_path / "compatible"
    if compatible is not None:
        device_tree.write_bytes(b"apple,test\0" + compatible + b"\0")
    script = tmp_path / "start.sh"
    source = Path("build-aux/share/portproton/scripts/start.sh").read_text()
    bootstrap = source.split('\nPORT_CONF_PATH=', 1)[0]
    script.write_text(
        bootstrap.replace('/proc/device-tree/compatible', f'"{device_tree}"')
        .replace('/usr/libexec/aurora/userpages', f'{tmp_path}/aurora/userpages')
        .replace('/usr/lib/steam/steam-4k-pages', f'{tmp_path}/steam/steam-4k-pages')
        + '\nprintf "%s\\n" "$@"\nexit 23\n'
    )
    for command in ("bash", "realpath", "dirname", "grep"):
        executable = shutil.which(command)
        assert executable is not None
        (tmp_path / command).symlink_to(executable)
    fake_id = tmp_path / "id"
    fake_id.write_text('#!/bin/bash\necho 1000\n')
    fake_id.chmod(0o755)
    getconf = tmp_path / "getconf"
    getconf.write_text('#!/bin/bash\n[[ "$1" == PAGESIZE ]] && echo "$PAGE_SIZE"\n')
    getconf.chmod(0o755)
    if helper:
        launcher = tmp_path / helper
        launcher.parent.mkdir(exist_ok=True)
        launcher.write_text(
            '#!/bin/bash\n'
            'if [[ "${0##*/}" == userpages ]]; then [[ "$1" == 4k ]] || exit 2; shift; fi\n'
            + ('export PAGE_SIZE=4096\n' if supports_4k else 'exit 1\n')
            + '[[ "$1" == getconf ]] || echo "${0##*/}"\nexec "$@"\n'
        )
        launcher.chmod(0o755)
    if has_muvm:
        muvm = tmp_path / "muvm"
        muvm.write_text(
            '#!/bin/bash\n[[ "$1 $2" == "-i --" && "$PAGE_SIZE" != 4096 ]] || exit 1\n'
            'echo muvm\nexport PAGE_SIZE=4096\nshift 2\nexec "$@"\n'
        )
        muvm.chmod(0o755)
    args = ["gui", str(tmp_path / "Game with spaces.exe"), "--flag=two words"]
    result = subprocess.run(
        [str(tmp_path / "bash"), str(script), *args],
        env={"PATH": str(tmp_path), "PAGE_SIZE": page_size},
        capture_output=True, text=True, timeout=5,
    )
    assert result.returncode == 23, result.stderr
    assert result.stdout.splitlines() == ([expected] if expected else []) + args


@mark.parametrize("case", [
    ("0", "0", "", ""),
    ("1", "1", "", ""),
    ("1", "0", "", 'export MANGOHUD_CONFIG="cpu_stats,font_size=24"\n'),
    ("1", "0", "gpu_stats", ""),
])
def test_gui_edit_db_only_creates_enabled_mangohud_config(
    tmp_path: Path, case: tuple[str, str, str, str],
) -> None:
    enabled, user_conf, existing, expected = case
    helper = Path("build-aux/share/portproton/scripts/functions_helper").read_text()
    block = helper.split('pw_init_mangohud_config () {', 1)[1].split(
        '# Gamescope configuration and processing', 1,
    )[0]
    ppdb = tmp_path / "game.exe.ppdb"
    ppdb.touch()
    script = '''
edit_db_from_gui () {
    printf 'export MANGOHUD_CONFIG="%s"\\n' "$MANGOHUD_CONFIG" >> "$PORTWINE_DB_FILE"
}
gui_config () {
''' + block + '\ngui_config\n'

    result = subprocess.run(
        ["bash", "-c", script], capture_output=True, text=True, check=False,
        env={"PATH": os.defpath, "PORTWINE_DB_FILE": str(ppdb), "MANGOHUD": "1",
             "PW_MANGOHUD": enabled, "PW_MANGOHUD_USER_CONF": user_conf,
             "MANGOHUD_CONFIG": existing, "DEFAULT_MANGOHUD_CONFIG": "cpu_stats",
             "PW_SCREEN_RESOLUTION": "1920x1080"},
    )

    assert result.returncode == 0, result.stderr
    assert ppdb.read_text() == expected


@mark.parametrize("enabled", ["0", "1", ""])
@mark.parametrize("inherited", [None, "0", "1"])
def test_video_fix_controls_dxgi_device_manager(
    tmp_path: Path, enabled: str, inherited: str | None,
) -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").read_text()
    block = '    if [[ "${PW_FIX_VIDEO_IN_GAME}" == 1 ]]' + helper.split(
        '    if [[ "${PW_FIX_VIDEO_IN_GAME}" == 1 ]]', 1,
    )[1].split("    fi", 1)[0] + "    fi\n"
    env = {"PATH": os.defpath, "PW_FIX_VIDEO_IN_GAME": enabled}
    if inherited is not None:
        env["WINE_DO_NOT_CREATE_DXGI_DEVICE_MANAGER"] = inherited

    result = subprocess.run(
        ["bash", "-c", block
         + 'printf "%s" "${WINE_DO_NOT_CREATE_DXGI_DEVICE_MANAGER-unset}"'],
        cwd=tmp_path, env=env, capture_output=True, text=True, check=False,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout == ("1" if enabled == "1" else "unset")


@mark.parametrize("second_name", ["Game.exe", "Trainer.exe"])
@mark.parametrize("copies", [1, 3])
def test_run_after_accepts_same_exe(tmp_path: Path, second_name: str, copies: int) -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").read_text()
    condition = helper.split('        local -a run_after_exes=', 1)[1].split(
        "        then", 1,
    )[0]
    condition = '        local -a run_after_exes=' + condition
    main_exe = tmp_path / "Game.exe"
    second_exe = tmp_path / second_name
    main_exe.touch()
    second_exe.touch()
    result = subprocess.run(
        ["bash", "-c", 'check_run_after() {\n' + condition
         + "then return 0; else return 1; fi; }; check_run_after"],
        env={**os.environ, "PW_EXE_FILE": str(main_exe),
             "PW_RUN_AFTER_EXE": ",".join([str(second_exe)] * copies)},
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stderr


def test_run_after_batch_is_created_next_to_exe() -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").read_text(
        encoding="utf-8",
    )

    assert 'run_after_dir="$(dirname "${PW_EXE_FILE}")"' in helper
    assert 'pw_exe_file_win="$("${WINELOADER}" winepath -w "${PW_EXE_FILE}"' in helper
    assert "chcp 65001 >nul" in helper
    assert r'start "" "%PW_RUN_AFTER_MAIN_PATH%" ${LAUNCH_PARAMETERS//\\\\/\\}' in helper
    assert 'start "" "%PW_RUN_AFTER_SECOND_PATH%"' in helper
    assert 'PW_RUN_AFTER_EXE="" LAUNCH_PARAMETERS="" \\' in helper
    assert 'pw_run "${PW_VD_TMP[@]}" "${run_after_bat}"' in helper


@mark.parametrize("mapped_path", [
    "D:\\Загрузки\\Trainer.exe",
    "E:\\Тестовые файлы\\Утилиты\\Папка 123 @тест\\Test Trainer.exe",
    "",
])
def test_run_after_exe_windows_path(tmp_path: Path, mapped_path: str) -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").read_text()
    conversion = helper.split('            run_after_exe_win="$(', 1)[1].split(
        '\n\n            cat >', 1,
    )[0]
    exe_path = (
        tmp_path / "mnt" / "test-drive" / "Тестовые файлы" / "Утилиты"
        / "Папка 123 @тест" / "Test Trainer.exe"
    )
    result = subprocess.run(
        ["bash", "-c", 'loader() { printf "%s\\r\\n" "$MAPPED_PATH"; }\n'
         'WINELOADER=loader\nwine_drive_c="$WINEPREFIX/drive_c"\n'
         'run_after_exe_win="$(' + conversion + '\nprintf "%s" "$run_after_exe_win"'],
        env={**os.environ, "PW_RUN_AFTER_EXE": str(exe_path),
             "WINEPREFIX": str(tmp_path / "prefix"), "MAPPED_PATH": mapped_path},
        capture_output=True, text=True, check=True,
    )
    assert result.stdout == (mapped_path or "z:" + str(exe_path).replace("/", "\\"))


@mark.parametrize("trainer_path", [
    "H:\\Загрузки\\Trainer.exe",
    "E:\\Тестовые файлы\\Утилиты\\Папка 123 @тест\\Test Trainer.exe",
])
def test_run_after_paths_are_passed_in_environment(tmp_path: Path, trainer_path: str) -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").read_text()
    block = helper.split('            cat > "${run_after_bat}" <<EOF\n', 1)[1].split(
        '            try_remove_file "${run_after_bat}"', 1,
    )[0]
    main_path = "D:\\Games\\Test Game\\Test Game.exe"
    result = subprocess.run(
        ["bash", "-c", 'pw_run() { env; }\nlaunch() {\n'
         'local -a run_after_exes=(unused) run_after_environment=()\n'
         'cat > "$run_after_bat" <<EOF\n' + block + '\n}; launch'],
        env={**os.environ, "run_after_bat": str(tmp_path / "launch.bat"),
             "pw_exe_file_win": main_path, "run_after_exe_win": trainer_path,
             "wait_delay_int": "3", "LAUNCH_PARAMETERS": ""},
        capture_output=True, text=True, check=True,
    )
    assert f"PW_RUN_AFTER_MAIN_PATH={main_path}" in result.stdout
    assert f"PW_RUN_AFTER_SECOND_PATH={trainer_path}" in result.stdout
    assert "PW_RUN_AFTER_EXE=\n" in result.stdout
    batch = (tmp_path / "launch.bat").read_text(encoding="ascii")
    assert 'start "" "%PW_RUN_AFTER_SECOND_PATH%"' in batch


def test_game_launch_marker_is_emitted_for_wine_and_proton() -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").read_text(
        encoding="utf-8",
    )

    marker = "printf '%s\\n' 'PORTPROTONQT_GAME_LAUNCH_STARTED'"
    assert helper.count(marker) == 1


def test_user_conf_get_without_name_lists_active_values(tmp_path: Path) -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").read_text()
    definition = helper.split("manage_user_conf_value () {", 1)[1].split(
        "use_exiftool () {", 1
    )[0]
    user_conf = tmp_path / "user.conf"
    user_conf.write_text(
        '# comment\nexport PW_USE_ESYNC="1"\n# export PW_USE_FSYNC="1"\n',
        encoding="utf-8",
    )
    script = "manage_user_conf_value () {" + definition + '\nmanage_user_conf_value get\n'

    result = subprocess.run(
        ["bash", "-c", script], capture_output=True, text=True,
        env={"PATH": os.defpath, "USER_CONF": str(user_conf)}, check=False,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout == 'PW_USE_ESYNC="1"\n'


@mark.parametrize("existing", [False, True])
def test_gui_launch_arguments_round_trip(tmp_path: Path, existing: bool) -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").read_text()
    writer = helper.split("edit_db_from_gui () {", 1)[1].split("\n}", 1)[0]
    runner = helper.split("pw_run () {", 1)[1].split("export -f pw_run", 1)[0]
    ppdb = tmp_path / "larp.exe.ppdb"
    ppdb.write_text('export LAUNCH_PARAMETERS="old"\nexport FILE_DESCRIPTION="old"\n' if existing else "")
    game = r"Z:\Games\Игра с пробелами\game_scarlett_master.exe"
    (tmp_path / "larp.exe").touch()
    script = "edit_db_from_gui () {" + writer + "\n}\npw_run () {" + runner + '''
check_variables () { :; }
print_info () { :; }
wait_wineserver () { :; }
pw_launch_wrapper () { printf '%s\\0' "$@" > "$PATH_TO_GAME/argv"; }
PATH_TO_GAME="$1"
PW_TMPFS_PATH="$1"
PW_LOG_FILE="$1/wine.log"
WINELOADER=wine
PORTWINE_DB_FILE="$1/larp.exe.ppdb"
LAUNCH_PARAMETERS="$2"
FILE_DESCRIPTION="$3"
edit_db_from_gui LAUNCH_PARAMETERS FILE_DESCRIPTION && . "$PORTWINE_DB_FILE" && pw_run larp.exe || exit $?
printf '%s' "$FILE_DESCRIPTION" > "$PATH_TO_GAME/description"
'''
    description = 'Larp "$HOME & | `literal`"'
    result = subprocess.run(
        ["bash", "-c", script, "bash", str(tmp_path),
         f'run "{game}" --execute "$HOME & | `literal`" "" *.exe', description],
        env={"PATH": os.defpath}, capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "description").read_text() == description
    argv = (tmp_path / "argv").read_text().split("\0")
    assert argv[argv.index("wine") + 1:-1] == [
        "larp.exe", "run", game, "--execute", "$HOME & | `literal`", "", "*.exe",
    ]


@mark.parametrize("runtime,logging,outcome", [
    ("0", "0", "exit"), ("0", "1", "exit"), ("1", "0", "exit"), ("1", "1", "exit"),
    ("1", "0", "glibc"), ("1", "0", "warning"),
])
def test_wine_exit_code_survives_log_output_and_wineserver_wait(
    tmp_path: Path, runtime: str, logging: str, outcome: str,
) -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").read_text()
    definition = helper.split("pw_run () {", 1)[1].split("export -f pw_run", 1)[0]
    script = "pw_run () {" + definition + '''
check_variables () { :; }
pw_launch_wrapper () {
    case "$outcome" in
        exit) return 37 ;;
        glibc) echo "/dist/files/lib/wine/i386-unix/wine: /lib/i386-linux-gnu/libc.so.6: version 'GLIBC_2.34' not found (required by /dist/files/lib/wine/i386-unix/wine)" >&2 ;;
        warning) echo 'pressure-vessel-wrap: W: Cannot determine ld.so for i386-linux-gnu' >&2 ;;
    esac
}
wait_wineserver () { return 0; }
print_info () { :; }
PATH_TO_GAME="$1"
PW_TMPFS_PATH="$1"
PW_LOG_FILE="$1/wine.log"
PW_EXE_FILE="$1/game.exe"
PW_USE_RUNTIME="$2"
PW_LOG="$3"
outcome="$4"
pw_run "$PW_EXE_FILE"
exit $?
'''
    (tmp_path / "game.exe").touch()

    result = subprocess.run(
        ["bash", "-c", script, "bash", str(tmp_path), runtime, logging, outcome],
        capture_output=True, text=True, env={"PATH": os.defpath}, check=False,
    )

    expected = 37 if outcome == "exit" else 0
    assert result.returncode == expected, result.stderr
    assert result.stdout.count(f"PORTPROTONQT_GAME_EXIT_CODE={expected}") == 1


def test_vk_gpu_info_uses_build_aux_binary() -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").read_text(
        encoding="utf-8",
    )

    assert '/../../../bin/vk_gpu_info"' in helper
    assert "dev-scripts/vk_gpu_info" not in helper


@mark.parametrize("filename,pe_status,expected_calls", [
    ("Game [one].EXE", "0", ["pe"]),
    ("Game [one].exe", "1", ["pe", "exiftool"]),
    ("Game [one].lnk", "0", ["exiftool"]),
])
def test_executable_metadata_uses_pefile_and_preserves_lnk_fallback(
    tmp_path: Path, filename: str, pe_status: str, expected_calls: list[str],
) -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").read_text()
    definition = helper.split("use_exiftool () {", 1)[1].split("\npw_create_gui_png () {", 1)[0]
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    exiftool = bin_dir / "exiftool"
    exiftool.write_text('#!/bin/sh\nprintf "exiftool\\n" >> "$CALLS"\nprintf "Product Name: Fallback\\n"\n')
    exiftool.chmod(0o755)
    calls = tmp_path / "calls"
    script = '''python_module () {
    printf 'pe\\n' >> "$CALLS"
    if [[ "$PE_STATUS" == 0 ]]; then
        printf 'Product Name: Game\\nFile Description: Description\\nCompany Name: Sony\\n'
    fi
    return "$PE_STATUS"
}
'''
    script += 'use_exiftool () {' + definition + '\nuse_exiftool "$TARGET"\nuse_exiftool "$TARGET"\n'
    result = subprocess.run(
        ["bash", "-c", script], capture_output=True, text=True, check=False,
        env={**os.environ, "PATH": f"{bin_dir}:{os.defpath}", "PW_TMPFS_PATH": str(tmp_path),
             "CALLS": str(calls), "PE_STATUS": pe_status, "TARGET": str(tmp_path / filename)},
    )
    assert result.returncode == 0, result.stderr
    assert calls.read_text().splitlines() == expected_calls
    metadata = (tmp_path / "exiftool.tmp").read_text()
    assert metadata.splitlines()[0] == str(tmp_path / filename)
    assert "Product Name:" in metadata
    if expected_calls == ["pe"]:
        assert "File Description: Description" in metadata
        assert "Company Name: Sony" in metadata


def test_run_after_batch_preserves_duplicate_entries(tmp_path: Path) -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").read_text()
    block = helper.split('            cat > "${run_after_bat}" <<EOF\n', 1)[1].split(
        '            try_remove_file "${run_after_bat}"', 1,
    )[0]
    exe = tmp_path / "EVE online.exe"
    exe.touch()
    script = '''
loader() { printf 'Z:%s' "$3"; }
pw_run() { env; }
launch() {
local -a run_after_exes=("$EXE" "$EXE" "$EXE") run_after_environment=()
local run_after_index run_after_entry
WINELOADER=loader
cat > "$run_after_bat" <<EOF
''' + block + '\n}; launch'
    batch_path = tmp_path / "launch.bat"
    result = subprocess.run(
        ["bash", "-c", script], capture_output=True, text=True, check=True,
        env={**os.environ, "EXE": str(exe), "run_after_bat": str(batch_path),
             "pw_exe_file_win": "Z:\\EVE online.exe",
             "run_after_exe_win": "Z:\\EVE online.exe", "wait_delay_int": "3"},
    )
    batch = batch_path.read_text()
    assert batch.count('start ""') == 4
    assert '%PW_RUN_AFTER_PATH_1%' in batch
    assert '%PW_RUN_AFTER_PATH_2%' in batch
    expected = "Z:" + str(exe).replace("/", "\\")
    assert f"PW_RUN_AFTER_PATH_1={expected}" in result.stdout
    assert f"PW_RUN_AFTER_PATH_2={expected}" in result.stdout


def test_run_after_wrapper_runs_script_list_with_duplicates(tmp_path: Path) -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").read_text()
    wrapper = helper.split("pw_launch_wrapper () {", 1)[1].split(
        "export -f pw_launch_wrapper", 1,
    )[0]
    first = tmp_path / "first script.sh"
    second = tmp_path / "second.sh"
    for script, message in [(first, "first"), (second, "second")]:
        script.write_text(f"#!/bin/bash\nprintf '{message}\\n'\n")
        script.chmod(0o700)
    result = subprocess.run(
        ["bash", "-c", "pw_launch_wrapper () {" + wrapper
         + "\npw_launch_wrapper printf 'game\\n'"],
        env={**os.environ, "PW_RUN_AFTER_EXE": f"{first},{second},{first}"},
        capture_output=True, text=True, check=True,
    )
    assert result.stdout.splitlines() == ["first", "second", "first", "game"]


def test_run_after_wrapper_preserves_command_with_comma(tmp_path: Path) -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").read_text()
    wrapper = helper.split("pw_launch_wrapper () {", 1)[1].split(
        "export -f pw_launch_wrapper", 1,
    )[0]
    result = subprocess.run(
        ["bash", "-c", "pw_launch_wrapper () {" + wrapper
         + "\npw_launch_wrapper printf 'game\\n'"],
        cwd=tmp_path,
        env={**os.environ, "PW_RUN_AFTER_EXE": "printf '%s\\n' first,second"},
        capture_output=True, text=True, check=True,
    )
    assert result.stdout.splitlines() == ["first,second", "game"]


def test_wine_gpu_name_lookup(tmp_path: Path) -> None:
    compiler = shutil.which("cc")
    if compiler is None:
        skip("C compiler is unavailable")
    source = tmp_path / "wine_names.c"
    source.write_text(
        '#include <stdio.h>\n#include "wine_gpu_names.h"\n'
        'int main(void) {\n'
        'puts(wine_device_name(0x1002, 0x163f, "AMD Custom GPU 0405 (RADV VANGOGH)"));\n'
        'puts(wine_device_name(0x10de, 0x249d, "NVIDIA GeForce RTX 3070 Laptop GPU"));\n'
        'puts(wine_device_name(0x8086, 0x5912, "Intel native name"));\n'
        'puts(wine_device_name(0xffff, 0x163f, "Unknown vendor"));\n'
        'puts(wine_device_name(0x1002, 0xffff, "Unknown device"));\n'
        'puts(wine_device_name(0x11002, 0x163f, "Non-PCI vendor"));\n'
        'return 0;\n}\n',
    )
    binary = tmp_path / "wine_names"
    subprocess.run(
        [compiler, "-std=c99", "-Wall", "-Wextra", "-Werror", "-I",
         str(Path("build-aux/src").resolve()), str(source), "-o", str(binary)],
        capture_output=True, text=True, check=True,
    )
    result = subprocess.run([str(binary)], capture_output=True, text=True, check=True)
    assert result.stdout.splitlines() == [
        "AMD VANGOGH", "NVIDIA GeForce RTX 3070 (mobile)", "Intel(R) HD Graphics 630",
        "Unknown vendor", "Unknown device", "Non-PCI vendor",
    ]


@mark.parametrize("names", [
    ("AMD Custom GPU 0405 (RADV VANGOGH)", "AMD VANGOGH"),
    ("NVIDIA GeForce RTX 3070 Laptop GPU", "NVIDIA GeForce RTX 3070 (mobile)"),
    ("Unknown GPU", "Unknown GPU"),
])
@mark.parametrize("override", [
    {}, {"DXVK_FILTER_DEVICE_NAME": "custom-dxvk"},
    {"VKD3D_FILTER_DEVICE_NAME": "custom-vkd3d"},
    {"DXVK_FILTER_DEVICE_NAME": "", "VKD3D_FILTER_DEVICE_NAME": ""},
])
def test_gpu_selection_uses_wine_name_for_both_filters(
    tmp_path: Path, names: tuple[str, str], override: dict[str, str],
) -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").read_text()
    function = "pw_select_gpu () {" + helper.split("pw_select_gpu () {", 1)[1].split(
        "\npw_check_vulkan_extensions () {", 1,
    )[0]
    binary = tmp_path / "vk_gpu_info"
    binary.write_text('#!/bin/bash\nprintf "%s" "$GPU_OUTPUT"\n')
    binary.chmod(0o755)
    native, wine = names
    output = (
        "GPU #0\ndevice_name: Other GPU\nwine_device_name: Other Wine GPU\n\n"
        f"GPU #1\ndevice_name: {native}\nwine_device_name: {wine}\n\n"
        "GPU #2\ndevice_name: Last GPU\nwine_device_name: Last Wine GPU\n"
    )
    result = subprocess.run(
        ["bash", "-c", function + '\npw_select_gpu\n'
         'printf "%s\\n" "$DXVK_FILTER_DEVICE_NAME" "$VKD3D_FILTER_DEVICE_NAME" '
         '"$PW_GPU_USE" "$MESA_VK_DEVICE_SELECT" "$MESA_VK_DEVICE_SELECT_FORCE_DEFAULT_DEVICE"'],
        cwd=tmp_path, capture_output=True, text=True, check=True,
        env={"PATH": f"{tmp_path}:{os.defpath}", "GPU_OUTPUT": output, "PW_GPU_USE": native,
             "PW_vendorID": "0x1002", "PW_deviceID": "0x163f", **override},
    )
    assert result.stdout.splitlines() == [
        override.get("DXVK_FILTER_DEVICE_NAME", wine),
        override.get("VKD3D_FILTER_DEVICE_NAME", wine), native, "0x1002:0x163f", "1",
    ]


@mark.parametrize("case", [
    ("GPU #0\ndevice_name: Selected GPU\n", 0),
    ("GPU #0\ndevice_name: Selected GPU\nwine_device_name: \n", 0),
    ("GPU #0\ndevice_name: Other GPU\nwine_device_name: Other Wine GPU\n", 0),
    ("GPU #0\ndevice_name: Selected GPU\nwine_device_name: Wine GPU\n", 1),
])
@mark.parametrize("selected", ["Selected GPU", "disabled", ""])
def test_gpu_selection_falls_back_to_native_name(
    tmp_path: Path, case: tuple[str, int], selected: str,
) -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").read_text()
    function = "pw_select_gpu () {" + helper.split("pw_select_gpu () {", 1)[1].split(
        "\npw_check_vulkan_extensions () {", 1,
    )[0]
    output, status = case
    binary = tmp_path / "vk_gpu_info"
    binary.write_text(
        '#!/bin/bash\ntouch probe-ran\nprintf "%s" "$GPU_OUTPUT"\n'
        f'exit {status}\n',
    )
    binary.chmod(0o755)
    result = subprocess.run(
        ["bash", "-c", function + '\nprint_warning () { echo "$*" >&2; }\npw_select_gpu\n'
         'printf "%s\\n" "${DXVK_FILTER_DEVICE_NAME-unset}" '
         '"${VKD3D_FILTER_DEVICE_NAME-unset}"'],
        cwd=tmp_path, capture_output=True, text=True, check=True,
        env={"PATH": f"{tmp_path}:{os.defpath}", "GPU_OUTPUT": output,
             "PW_GPU_USE": selected, "PW_vendorID": "0x1002", "PW_deviceID": "0x163f"},
    )
    expected = selected if selected == "Selected GPU" else "unset"
    assert result.stdout.splitlines() == [expected, expected]
    assert (tmp_path / "probe-ran").exists() == (selected == "Selected GPU")
    assert ("vk_gpu_info failed" in result.stderr) == (status != 0 and selected == "Selected GPU")


@mark.parametrize("exit_code", [0, 37])
def test_run_after_command_placeholder_preserves_arguments_and_status(
    tmp_path: Path, exit_code: int,
) -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").read_text()
    wrapper = helper.split("pw_launch_wrapper () {", 1)[1].split(
        "export -f pw_launch_wrapper", 1,
    )[0]
    launcher = tmp_path / "Обёртка с пробелами"
    launcher.write_text(
        '#!/bin/bash\nexport WRAPPER_ACTIVE=yes\nexec "$@"\n',
    )
    launcher.chmod(0o755)
    result = subprocess.run(
        ["bash", "-c", "pw_launch_wrapper () {" + wrapper
         + '\npw_launch_wrapper bash -c \'printf "%s\\n" "$WRAPPER_ACTIVE" "$@"; '
         + 'exit "$EXIT_CODE"\' game "аргумент с пробелами" \'$(false)\' ""'],
        env={"PATH": os.defpath, "PW_RUN_AFTER_EXE": f'"{launcher}" %command%',
             "EXIT_CODE": str(exit_code)},
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == exit_code, result.stderr
    assert result.stdout == "yes\nаргумент с пробелами\n$(false)\n\n"


def test_wine_session_missing_returns_distinct_status(tmp_path: Path) -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").read_text()
    definition = helper.split("pw_session_tool () {", 1)[1].split("pw_launch_wrapper () {", 1)[0]
    script = "pw_session_tool () {" + definition + '''
print_error () { echo "$@" >&2; }
sleep () { return 0; }
pw_session_tool taskmgr 1
'''
    result = subprocess.run(
        ["bash", "-c", script], cwd=tmp_path, capture_output=True, text=True, check=False,
        env={"PATH": os.defpath, "PORT_DATA_PATH": str(tmp_path)},
    )

    assert result.returncode == 2


@mark.parametrize("tool", ["winecfg", "regedit", "winefile", "cmd", "uninstaller", "taskmgr"])
def test_wine_session_tool_standalone_uses_selected_wine_and_prefix(tmp_path: Path, tool: str) -> None:
    start = Path("build-aux/share/portproton/scripts/start.sh").read_text()
    block = start.split("    --wine-session-tool)\n", 1)[1].split("    --winetricks-list-all)", 1)[0]
    script = '''
get_wine_and_pfx () { printf '%s\\n' "$@"; }
start_portproton () { mkdir -p "$PORT_DATA_PATH/data/prefixes/$PW_PREFIX_NAME/drive_c"; echo start; }
pw_run () { printf '%s\\n' "$@"; }
stop_portproton () { echo stop; }
''' + 'case "$1" in --wine-session-tool)\n' + block + '\nesac\n'
    result = subprocess.run(
        ["bash", "-c", script, "bash", "--wine-session-tool", tool, "WINE_LG", "MY_PREFIX"],
        cwd=tmp_path, capture_output=True, text=True, check=False,
        env={"PATH": os.defpath, "PORT_DATA_PATH": str(tmp_path), "PW_PREFIX_NAME": "MY_PREFIX"},
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == ["WINE_LG", "MY_PREFIX", "start", tool, "stop"]


@mark.parametrize("tool", ["winefile", "taskmgr", "winecfg", "regedit", "cmd", "uninstaller"])
@mark.parametrize("tool_exit_code", [0, 2])
def test_wine_session_tools_reuse_prefix_without_game_options(
    tmp_path: Path, tool: str, tool_exit_code: int,
) -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").read_text()
    definitions = helper.split("pw_save_session_env () {", 1)[1].split("pw_launch_wrapper () {", 1)[0]
    script = "pw_save_session_env () {" + definitions + '''
print_error () { echo "$@" >&2; }
pw_run () {
    printf '%s\\n' "$1" "$WINEPREFIX" "${PW_USE_TERMINAL:-0}" "${LAUNCH_PARAMETERS:-}" \\
        "${PW_RUN_AFTER_EXE:-}" "${PW_RUN_GAMESCOPE:-}" "$PW_TMPFS_PATH"
    stat -c %a "$PW_TMPFS_PATH" || return 3
    touch "$PW_LOG_FILE" || return 3
    return "$TOOL_EXIT_CODE"
}
PW_TERM="test-terminal"
export PW_START_PID="$$" WINEPREFIX="$PORT_DATA_PATH/prefix with spaces"
export LAUNCH_PARAMETERS="--game-only" PW_RUN_AFTER_EXE=trainer.exe PW_RUN_GAMESCOPE=gamescope
pw_save_session_env || exit 2
pw_session_tool "$1"
'''
    (tmp_path / "prefix with spaces/drive_c").mkdir(parents=True)
    result = subprocess.run(
        ["bash", "-c", script, "bash", tool], capture_output=True, text=True,
        env={"PATH": os.defpath, "PORT_DATA_PATH": str(tmp_path),
             "TOOL_EXIT_CODE": str(tool_exit_code)}, check=False,
    )

    assert result.returncode == int(tool_exit_code != 0), result.stderr
    lines = result.stdout.splitlines()
    assert lines[:6] == [tool, str(tmp_path / "prefix with spaces"), "1" if tool == "cmd" else "0", "", "", ""]
    assert lines[7] == "700"
    assert not Path(lines[6]).exists()
    session = next((tmp_path / "data/tmp").glob("wine-session-*/session.env"))
    assert session.stat().st_mode & 0o777 == 0o600
    assert 'declare -x PW_TERM="test-terminal"' in session.read_text()


@mark.parametrize("ready, exit_code, expected", [(False, 0, 2), (True, 0, 0), (True, 2, 1)])
def test_wine_session_tool_uses_existing_runtime_container(
    tmp_path: Path, ready: bool, exit_code: int, expected: int,
) -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").read_text()
    definitions = helper.split("pw_save_session_env () {", 1)[1].split("pw_launch_wrapper () {", 1)[0]
    runtime = tmp_path / "pressure-vessel/bin"
    runtime.mkdir(parents=True)
    launcher = runtime / "steam-runtime-launch-client"
    launcher.write_text('''#!/bin/bash
if [[ "$*" == *'/usr/bin/true' ]]; then exit "$NOT_READY"; fi
printf '%s\\n' "$@" > "$PORT_DATA_PATH/request"
exit "$TOOL_EXIT_CODE"
''')
    launcher.chmod(0o700)
    (runtime / "steam-runtime-launcher-service").touch(mode=0o700)
    prefix = tmp_path / "prefix with spaces"
    (prefix / "drive_c").mkdir(parents=True)
    script = "pw_save_session_env () {" + definitions + '''
export PW_START_PID="$$" WINEPREFIX="$PORT_DATA_PATH/prefix with spaces"
export PW_USE_RUNTIME=1 PW_WINE_USE=TEST_WINE pw_runtime="pressure-vessel-unruntime -- env"
export WINELOADER=/test/wine
pw_run () { exit 99; }
pw_save_session_env || exit 99
pw_session_tool taskmgr 1
'''
    result = subprocess.run(
        ["bash", "-c", script], capture_output=True, text=True, check=False,
        env={"PATH": os.defpath, "PORT_DATA_PATH": str(tmp_path), "PW_WINELIB": str(tmp_path),
             "NOT_READY": str(int(not ready)), "TOOL_EXIT_CODE": str(exit_code)},
    )

    assert result.returncode == expected, result.stderr
    request = tmp_path / "request"
    if ready:
        args = request.read_text().splitlines()
        assert args[0].startswith("--bus-name=ru.linux_gaming.PortProton.WineSession.p")
        assert args[1] == f"--directory={prefix / 'drive_c'}"
        assert args[-2:] == ["/test/wine", "taskmgr"]
    else:
        assert not request.exists()
    assert not list((tmp_path / "data/tmp").glob("wine-session-*/tool.*"))


@mark.parametrize("unsafe_directory", [False, True])
def test_wine_session_save_does_not_follow_symlinks(tmp_path: Path, unsafe_directory: bool) -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").read_text()
    definition = helper.split("pw_save_session_env () {", 1)[1].split("pw_remove_session_env () {", 1)[0]
    session_dir = tmp_path / "data/tmp" / f"wine-session-{os.getuid()}"
    session_dir.parent.mkdir(parents=True)
    victim = tmp_path / "victim"
    victim.write_text("keep this")
    if unsafe_directory:
        target = tmp_path / "other-directory"
        target.mkdir(mode=0o700)
        session_dir.symlink_to(target, target_is_directory=True)
    else:
        session_dir.mkdir(mode=0o700)
        (session_dir / "session.env").symlink_to(victim)
    result = subprocess.run(
        ["bash", "-c", "pw_save_session_env () {" + definition + "\npw_save_session_env"],
        capture_output=True, text=True,
        env={"PATH": os.defpath, "PORT_DATA_PATH": str(tmp_path)}, check=False,
    )

    assert victim.read_text() == "keep this"
    assert result.returncode == (1 if unsafe_directory else 0), result.stderr
    if not unsafe_directory:
        assert not (session_dir / "session.env").is_symlink()


def test_wine_session_tool_rejects_unknown_tool_before_reading_environment(tmp_path: Path) -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").read_text()
    definition = helper.split("pw_session_tool () {", 1)[1].split("pw_launch_wrapper () {", 1)[0]
    script = "pw_session_tool () {" + definition + '''
print_error () { echo "$@" >&2; }
sleep () { exit 99; }
pw_session_tool '../../other-command'
'''
    result = subprocess.run(
        ["bash", "-c", script], capture_output=True, text=True,
        env={"PATH": os.defpath, "PORT_DATA_PATH": str(tmp_path)}, check=False,
    )

    assert result.returncode == 1
    assert "Unsupported Wine tool" in result.stderr


def test_wine_session_cleanup_preserves_newer_session(tmp_path: Path) -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").read_text()
    definitions = helper.split("pw_save_session_env () {", 1)[1].split("pw_session_tool () {", 1)[0]
    script = "pw_save_session_env () {" + definitions + '''
export PW_START_PID="$$"
pw_save_session_env || exit 2
PW_START_PID=99999999
pw_remove_session_env
[[ -f "$PORT_DATA_PATH/data/tmp/wine-session-$(id -u)/session.env" ]] || exit 3
PW_START_PID="$$"
pw_remove_session_env
[[ ! -e "$PORT_DATA_PATH/data/tmp/wine-session-$(id -u)/session.env" ]]
'''
    result = subprocess.run(
        ["bash", "-c", script], capture_output=True, text=True,
        env={"PATH": os.defpath, "PORT_DATA_PATH": str(tmp_path)}, check=False,
    )

    assert result.returncode == 0, result.stderr
@mark.parametrize("arch", [32, 64])
def test_reshade_switches_between_proxy_and_specialk_plugin(tmp_path: Path, arch: int) -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").read_text()
    functions = "".join(
        name + " () {" + helper.split(name + " () {", 1)[1].split("\n}\n", 1)[0] + "\n}\n"
        for name in ("pw_specialk_sync_files", "pw_reshade_sync_files")
    )
    prepare = "pw_reshade_prepare_runtime () ("
    functions += prepare + helper.split(prepare, 1)[1].split("\n)\n", 1)[0] + "\n)\n"
    game = tmp_path / "game"
    game.mkdir()
    exe = game / "game.exe"
    exe.touch()
    runtime = tmp_path / "reshade_windows/reshade/1_full"
    (runtime / "shader_pack/Shaders").mkdir(parents=True)
    for path in ("ReShade32.dll", "ReShade64.dll", "ReShade32.json", "ReShade64.json"):
        (runtime / path).write_text("reshade")
    for path in ("d3dcompiler_47.dll", "d3d8.dll"):
        (runtime / path).touch()
    (game / "reshade_version").write_text("1_Addon\nd3d9.dll\n")
    (game / "ReShadePreset.ini").write_text("preset")
    sk = tmp_path / "specialk/specialk-1"
    sk.mkdir(parents=True)
    (sk / f"SpecialK{arch}.dll").write_text("specialk")
    launch_calls = helper.split("    pw_optiscaler_sync_files\n", 1)[1].split("\n\n", 1)[0]
    script = functions + "sync_files() {\n" + launch_calls + "\n}\n" + '''
file() { [[ "$TEST_ARCH" != 64 ]] || echo x86-64; }
python_module() { printf 'HIGHEST_DX=DirectX 9\\nUSES_OGL=false\\nUSES_VULKAN=false\\n'; }
try_remove_file() { rm -f -- "$1"; }
try_force_link_file() { ln -sfnT -- "$1" "$2"; }
try_force_link_dir() { try_force_link_file "$@"; }
pw_specialk_set_ini_value() { :; }
var_winedlloverride_update() { :; }
plugin="$PATH_TO_GAME/ReShade${TEST_ARCH}.dll"
proxy="$PATH_TO_GAME/d3d9.dll"
PW_USE_SPECIALK=0 sync_files
[[ $(<"$PATH_TO_GAME/ReShadePreset.ini") == preset ]] || exit 5
[[ -f "$proxy" && ! -L "$proxy" && $(<"$proxy") == reshade && ! -e "$plugin" ]] || exit 1
PW_USE_SPECIALK=1 sync_files
[[ $(<"$proxy") == specialk && -f "$plugin" && ! -L "$plugin" && $(<"$plugin") == reshade ]] || exit 2
PW_USE_SPECIALK=0 sync_files
[[ -f "$proxy" && ! -L "$proxy" && $(<"$proxy") == reshade && ! -e "$plugin" ]] || exit 3
printf manual > "$plugin"
PW_USE_SPECIALK=1 sync_files
PW_USE_SPECIALK=0 sync_files
[[ $(<"$plugin") == manual ]] || exit 4
'''
    result = subprocess.run(
        ["bash", "-c", script], capture_output=True, text=True, check=False,
        env={"PATH": os.defpath, "PATH_TO_GAME": str(game), "PW_EXE_FILE": str(exe),
             "PW_PLUGINS_PATH": str(tmp_path), "TEST_ARCH": str(arch),
             "PW_USE_RESHADE": "1", "PW_RESHADE_VER": "1", "PW_SPECIALK_VER": "1"},
    )
    assert result.returncode == 0, result.stderr


def test_epic_wrapper_uses_configured_cloud_mirror(tmp_path: Path) -> None:
    script = r'''
source "$1"
PORT_WINE_TMP_PATH="$2"
PW_EPIC_WRAPPER_VER=0.4
MIRROR=CLOUD
url_cloud=https://cloud.linux-gaming.ru/portproton
check_gamescope_session() { return 1; }
curl() {
    [[ "${@: -3:1}" == "$url_cloud/EGS_WRAPPER_0.4.exe" && "${@: -2:1}" == -o ]] || return 2
    [[ "${@: -1}" == "$PW_EPIC_WRAPPER_EXE" ]] || return 2
    printf wrapper > "$PW_EPIC_WRAPPER_EXE"
}
try_check_sha256sum() { [[ "$1" == "$url_cloud/EGS_WRAPPER_0.4.exe" ]]; }
fatal() { exit 1; }
prepare_epic_wrapper || exit 2
[[ $(<"$PW_EPIC_WRAPPER_EXE") == wrapper ]]
'''
    result = subprocess.run(
        ["bash", "-c", script, "bash", "build-aux/share/portproton/scripts/functions_helper", str(tmp_path)],
        capture_output=True, text=True, check=False,
        env={"PATH": os.defpath, "HOME": str(tmp_path)},
    )
    assert result.returncode == 0, (result.returncode, result.stdout, result.stderr)


@mark.parametrize('arch, system_7zip, expected', [
    ('aarch64', '', 'missing'),
    ('aarch64', '7zz', '7zz'),
    ('x86_64', '', 'portable'),
])
def test_unpack_selects_compatible_7zip(tmp_path: Path, arch: str, system_7zip: str, expected: str) -> None:
    portable = tmp_path / 'plugins/portable/lib/p7zip/7z'
    portable.parent.mkdir(parents=True)
    portable.write_text('#!/bin/sh\nprintf portable', encoding='utf-8')
    portable.chmod(0o755)
    if system_7zip:
        executable = tmp_path / system_7zip
        executable.write_text(f'#!/bin/sh\nprintf {system_7zip}', encoding='utf-8')
        executable.chmod(0o755)
    script = r'''
source "$1"
PATH="$2"
PW_PLUGINS_PATH="$2/plugins"
ARCH="$3"
check_arm() { [[ "$ARCH" == aarch64 ]]; }
check_gamescope_session() { return 1; }
print_error() { printf missing; }
unpack archive.7z "$2" silent
'''
    result = subprocess.run(
        ['bash', '-c', script, 'bash', 'build-aux/share/portproton/scripts/functions_helper', str(tmp_path), arch],
        capture_output=True, text=True, check=False, env={'PATH': os.defpath, 'HOME': str(tmp_path)},
    )
    assert (result.returncode, result.stdout) == (int(expected == 'missing'), expected)


@mark.parametrize('logging', ['0', '1'])
def test_idle_inhibit_keeps_host_libraries(tmp_path: Path, logging: str) -> None:
    (tmp_path / 'inhibit').write_text('echo "$LD_LIBRARY_PATH" > host-libs\nexec "$@"\n')
    (tmp_path / 'wine').write_text('echo "$LD_LIBRARY_PATH" > game-libs\n')
    script = r'''
source "$1"
PATH_TO_GAME="$HOME" PW_EXE_FILE="$HOME/game.exe" PW_LOG_FILE="$HOME/game.log"
PW_INHIBIT_SLR="bash inhibit" WINELOADER=bash
PW_LD_LIBRARY_PATH=/system:/portable WINE_LIBRARY_PATH=/wine
wait_wineserver() { return 0; }
pw_run wine
'''
    subprocess.run(
        ['bash', '-c', script, 'bash', 'build-aux/share/portproton/scripts/functions_helper'],
        env={'PATH': os.defpath, 'HOME': str(tmp_path), 'PW_TMPFS_PATH': str(tmp_path),
             'PW_LOG': logging, 'LD_LIBRARY_PATH': '/host'},
        capture_output=True, check=True,
    )
    assert (tmp_path / 'host-libs').read_text().strip() == '/host'
    assert (tmp_path / 'game-libs').read_text().strip() == '/system:/portable:/wine'


@mark.parametrize('available', [True, False])
def test_gstreamer_registry(tmp_path: Path, available: bool) -> None:
    from portprotonqt.scripts_utils.gstreamer import probe_gstreamer

    core = tmp_path / 'libgstcoreelements.so'
    gst = Mock()
    gst.gst_plugin_get_filename.return_value = os.fsencode(core)
    gst.gst_element_factory_find.return_value = 123 if available else None
    gst.gst_registry_get_feature_list_by_plugin.return_value = None
    with patch('ctypes.CDLL', return_value=gst):
        assert probe_gstreamer() == (str(core), available, '')
    gst.gst_element_factory_find.assert_called_once_with(b'capssetter')
    assert gst.gst_object_unref.call_count == 1 + int(available)


def test_gstreamer_skips_only_va_decoders() -> None:
    from portprotonqt.scripts_utils.gstreamer import _GList, _va_decoder_ranks

    gst = Mock()
    names = [ctypes.create_string_buffer(name) for name in (b'vah264dec', b'vapostproc', b'vah265enc', b'vavp9dec')]
    nodes = [_GList(ctypes.addressof(name), None, None) for name in names]
    for index, node in enumerate(nodes[:-1]):
        node.next = ctypes.addressof(nodes[index + 1])
    gst.gst_registry_get_feature_list_by_plugin.return_value = ctypes.addressof(nodes[0])
    gst.gst_object_get_name.side_effect = [node.data for node in nodes]
    assert _va_decoder_ranks(gst, 1) == 'vah264dec:NONE,vavp9dec:NONE'
    gst.gst_registry_get_feature_list_by_plugin.assert_called_once_with(1, b'va')
    gst.gst_plugin_feature_list_free.assert_called_once_with(ctypes.addressof(nodes[0]))
    assert gst.g_free.call_count == len(names)


@mark.parametrize('ranks', ['', 'vah264dec:NONE'])
def test_gstreamer_preserves_user_ranks(tmp_path: Path, ranks: str) -> None:
    core = tmp_path / 'libgstcoreelements.so'
    core.touch()
    script = r'''
source "$1"
python_module() { printf '1\t%s\t%s\n' "$CORE" "$RANKS"; }
pw_use_system_gstreamer
printenv GST_PLUGIN_FEATURE_RANK
'''
    user = 'vah264dec:MAX,other:PRIMARY'
    result = subprocess.run(
        ['bash', '-c', script, 'bash', 'build-aux/share/portproton/scripts/functions_helper'],
        env={'PATH': os.defpath, 'HOME': str(tmp_path), 'CORE': str(core), 'RANKS': ranks,
             'GST_PLUGIN_FEATURE_RANK': user}, capture_output=True, text=True, check=True,
    )
    assert result.stdout.strip() == (f'{ranks},{user}' if ranks else user)


@mark.parametrize("steamplay", ["0", "1"])
def test_system_gstreamer_survives_proton_plugin_path_override(tmp_path: Path, steamplay: str) -> None:
    plugins = tmp_path / "host/gstreamer-1.0"
    plugins.mkdir(parents=True)
    core = plugins / "libgstcoreelements.so"
    core.touch()
    host_library = plugins.parent / "libavformat.so.63"
    (plugins.parent / "libavformat.so.63.0").touch()
    host_library.symlink_to("libavformat.so.63.0")
    wine = tmp_path / "wine"
    bundled = wine / "lib/x86_64-linux-gnu"
    bundled.mkdir(parents=True)
    (bundled / host_library.name).touch()
    script = r'''
source "$1"
python_module() { printf '1\t%s\t\n' "$CORE"; }
pw_use_system_gstreamer
printf '%s\n' "$GST_PLUGIN_PATH_1_0" "$PW_LD_PRELOAD"
'''
    result = subprocess.run(
        ["bash", "-c", script, "bash", "build-aux/share/portproton/scripts/functions_helper"],
        env={"PATH": os.defpath, "CORE": str(core), "WINEDIR": str(wine), "PW_STEAMPLAY": steamplay,
             "GST_PLUGIN_PATH_1_0": "/custom/plugins", "PW_LD_PRELOAD": "/custom/library.so"},
        capture_output=True, text=True, check=True,
    )
    expected = ["/custom/plugins", "/custom/library.so"]
    if steamplay == "1":
        expected = [f"{expected[0]}:{plugins}", f"{expected[1]}:{host_library}"]
    assert result.stdout.splitlines() == expected


def test_gstreamer_unavailable() -> None:
    from portprotonqt.scripts_utils.gstreamer import probe_gstreamer

    with patch('ctypes.CDLL', side_effect=OSError('missing library')):
        assert probe_gstreamer() is None
    gst = Mock()
    gst.gst_registry_find_plugin.return_value = None
    with patch('ctypes.CDLL', return_value=gst):
        assert probe_gstreamer() is None
    gst.gst_element_factory_find.assert_not_called()


@mark.parametrize(('plugin_override', 'generic_path'), [
    (None, None),
    ('', None),
    ('/custom/gstreamer-1.0', '/app/lib/gstreamer-1.0'),
    (None, '/app/lib/gstreamer-1.0:/usr/lib/extensions/gstreamer-1.0'),
    (None, ''),
])
@mark.parametrize('has_capssetter', [True, False])
def test_gstreamer_capssetter_fallback(
    tmp_path: Path, plugin_override: str | None, generic_path: str | None, has_capssetter: bool,
) -> None:
    wine = tmp_path / 'wine'
    wine_plugins = wine / 'lib/x86_64-linux-gnu/gstreamer-1.0'
    wine_plugins.mkdir(parents=True)
    debug_plugin = wine_plugins / 'libgstdebug.so'
    debug_plugin.touch()
    (wine_plugins / 'libgstlibav.so').touch()
    system = tmp_path / 'system lib' / 'gstreamer-1.0'
    system.mkdir(parents=True)
    core = system / 'libgstcoreelements.so'
    core.touch()
    env = {'PATH': os.defpath, 'HOME': str(tmp_path), 'PW_TMPFS_PATH': str(tmp_path),
           'WINEDIR': str(wine), 'GST_PLUGIN_PATH': '/custom', 'AVAILABLE': str(int(has_capssetter)),
           'CORE': str(core)}
    if plugin_override is not None:
        env['GST_PLUGIN_SYSTEM_PATH_1_0'] = plugin_override
    if generic_path is not None:
        env['GST_PLUGIN_SYSTEM_PATH'] = generic_path
    script = r'''
source "$1"
python_module() { [[ $1 == gstreamer ]] && printf '%s\t%s\n' "$AVAILABLE" "$CORE"; }
PW_LD_LIBRARY_PATH=/portable
pw_use_system_gstreamer
printf '%s\n' "$GST_PLUGIN_SYSTEM_PATH_1_0" "${GST_PLUGIN_PATH_1_0-unset}"
PATH_TO_GAME="$HOME" PW_EXE_FILE="$HOME/game.exe" PW_LOG_FILE="$HOME/game.log"
WINE_LIBRARY_PATH="$WINEDIR/lib" WINELOADER=printenv
wait_wineserver() { return 0; }
pw_run LD_LIBRARY_PATH | grep '^/'
'''
    result = subprocess.run(
        ['bash', '-c', script, 'bash', 'build-aux/share/portproton/scripts/functions_helper'],
        env=env, capture_output=True, text=True, check=True,
    )
    system_path, plugins, libs = result.stdout.splitlines()
    assert system_path == env.get('GST_PLUGIN_SYSTEM_PATH_1_0', env.get('GST_PLUGIN_SYSTEM_PATH', str(system)))
    assert libs == f'{system.parent}:/portable:{wine}/lib'
    compat = tmp_path / 'gst-compat/x86_64-linux-gnu'
    if has_capssetter or plugin_override == '' or generic_path == '':
        assert plugins == 'unset'
        assert not compat.exists()
    else:
        assert plugins == f'/custom:{compat}'
        assert list(compat.iterdir()) == [compat / 'libgstdebug.so']
        assert (compat / 'libgstdebug.so').resolve() == debug_plugin


def test_arm64_skips_lsfg_plugin(tmp_path: Path) -> None:
    script = r'''
source "$1"
check_arm() { return 0; }
create_new_dir() { exit 2; }
try_download() { exit 3; }
PW_USE_LS_FRAME_GEN=1
pw_lsfg_vk_check && [[ "$DISABLE_LSFGVK" == 1 ]]
'''
    subprocess.run(
        ['bash', '-c', script, 'bash', 'build-aux/share/portproton/scripts/functions_helper'],
        check=True, env={'PATH': os.defpath, 'HOME': str(tmp_path)},
    )


def test_arm64_downloads_plugins_without_resetting_prefix(tmp_path: Path) -> None:
    script = r'''
source "$1"
PORT_WINE_TMP_PATH="$2"
PW_PLUGINS_VER=_v20
PW_PLUGINS_PATH="$2/plugins$PW_PLUGINS_VER"
check_arm() { return 0; }
print_info() { :; }
try_download() {
    [[ "$1" == */plugins_v20/plugins_v20.tar.xz && "$2" == "$PW_PLUGINS_PATH.tar.xz" ]] || exit 2
    touch "$2"
}
unpack() {
    [[ -f "$1" && "$2" == "$PORT_WINE_TMP_PATH" ]] || exit 3
    mkdir -p "$PW_PLUGINS_PATH/d3d_extras/x64" "$PW_PLUGINS_PATH/portable/lib/lib64"
    touch "$PW_PLUGINS_PATH/d3d_extras/x64/d3dx9_43.dll" \
          "$PW_PLUGINS_PATH/portable/lib/lib64/libvkbasalt.so"
}
try_remove_file() { rm -f -- "$1"; }
pw_clear_pfx() { exit 4; }
lsbash() { return 1; }
fatal() { exit 5; }
pw_check_and_download_plugins
[[ -f "$PW_PLUGINS_PATH/d3d_extras/x64/d3dx9_43.dll" ]] || exit 6
try_download() { exit 7; }
pw_check_and_download_plugins
'''
    result = subprocess.run(
        ["bash", "-c", script, "bash", "build-aux/share/portproton/scripts/functions_helper", str(tmp_path)],
        capture_output=True, text=True, check=False,
        env={"PATH": os.defpath, "HOME": str(tmp_path)},
    )
    assert result.returncode == 0, (result.returncode, result.stdout, result.stderr)


def test_reshade_bundle_is_cached_only_after_both_extractions(tmp_path: Path) -> None:
    script = r'''
source "$1"
PW_RESHADE_VER=6.8.0
package=ReShade_6.8.0_full
runtime="$2/reshade/6.8.0_full"
try_download() {
    [[ "$#" == 2 && "$1" == "https://github.com/Castro-Fidel/vulkan/releases/download/$package/$package.tar.xz" ]] || return 1
    touch "$2"
    echo download >> "$download_log"
}
unpack() {
    [[ "$3" == silent && -f "$1" ]] || return 1
    if [[ "$1" == "$2/$package.tar.xz" ]]; then
        mkdir -p "$2/$package/shader_pack/"{Shaders,Textures}
        touch "$2/$package/ReShade_Setup_6.8.0_Addon.exe"
        printf x | tee "$2/$package/"{d3d8.dll,d3dcompiler_47.dll} >/dev/null
    elif [[ "$1" == "$2/ReShade_Setup_6.8.0_Addon.exe" ]]; then
        printf x | tee "$2/"ReShade{32,64}.{dll,json} >/dev/null
        [[ "$fail_extract" != 1 ]]
    else
        return 1
    fi
}
download_log="$2/downloads"
fail_extract=1 pw_reshade_prepare_runtime "$runtime" && exit 1
[[ ! -e "$runtime" && -z $(find "${runtime%/*}" -mindepth 1 -print) ]] || exit 2
pw_reshade_prepare_runtime "$runtime" || exit 3
pw_reshade_prepare_runtime "$runtime" || exit 4
[[ $(wc -l < "$download_log") == 2 ]] || exit 5
[[ -s "$runtime/ReShade64.json" && -d "$runtime/shader_pack/Textures" ]] || exit 6
[[ ! -e "$runtime/ReShade_Setup_6.8.0_Addon.exe" ]] || exit 7
'''
    result = subprocess.run(
        ["bash", "-c", script, "bash", "build-aux/share/portproton/scripts/functions_helper", str(tmp_path)],
        capture_output=True, text=True, check=False, env={"PATH": os.defpath},
    )
    assert result.returncode == 0, (result.returncode, result.stdout, result.stderr)


def test_reshade_renodx_download_and_disable(tmp_path: Path) -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").read_text()
    marker = '    local renodx_url='
    block = marker + helper.split(marker, 1)[1].split('\n    [[ "$PW_USE_RESHADE" != 1 ]]', 1)[0]
    manual = tmp_path / "renodx-manual.addon64"
    manual.write_bytes(b"manual")
    script = (
        'try_download() { [[ "$1" == "$PW_RESHADE_RENODX" && "$3" == no_mirror ]] && printf test-addon > "$2"; }\n'
        'print_warning() { echo "$*" >&2; }\n'
        'try_remove_file() { rm -f -- "$1"; }\n'
        'sync_files() { local arch=64;\n' + block + '\n}\n'
        'PW_USE_RESHADE=1 sync_files\n'
        'files=("$PATH_TO_GAME"/PortProton-RenoDX-*.addon64)\n'
        '[[ ${#files[@]} == 1 && $(<"${files[0]}") == test-addon ]]\n'
        'PW_USE_RESHADE=0 sync_files\n'
        '[[ ! -e "${files[0]}" ]]\n'
    )
    result = subprocess.run(
        ["bash", "-ec", script],
        env={"PATH": os.defpath, "PATH_TO_GAME": str(tmp_path),
             "PW_RESHADE_RENODX": "https://example.github.io/renodx/game.addon64"},
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stderr
    assert manual.read_bytes() == b"manual"


@mark.parametrize("steam_play", [False, True])
def test_reshade_font_link_stays_inside_prefix(tmp_path: Path, steam_play: bool) -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").read_text()
    ini_setter = helper.split("pw_specialk_set_ini_value () {", 1)[1].split("\n}\n", 1)[0]
    copy_file = helper.split("try_copy_file () {", 1)[1].split("\n}\n", 1)[0]
    marker = '    if [[ -f "$reshade_font" ]] ; then'
    font_block = marker + helper.split(marker, 1)[1].split("\n    screenshot_path=", 1)[0]
    source = tmp_path / "host font.ttf"
    source.write_bytes(b"test font")
    ini = tmp_path / "ReShade.ini"
    ini.write_text("[STYLE]\nFont=Z:\\old.ttf\nEditorFont=Z:\\old.ttf\n")
    wine_prefix = tmp_path / "wine prefix"
    prefix = tmp_path / "Steam prefix" if steam_play else wine_prefix
    result = subprocess.run(
        ["bash", "-ec", "pw_specialk_set_ini_value () {" + ini_setter + "\n}\n"
         + "try_copy_file () {" + copy_file + "\n}\n"
         + "stage_font () {\n" + font_block + '\n}\nstage_font "$@"',
         "bash", *([str(prefix)] if steam_play else [])],
        env={"PATH": os.defpath, "WINEPREFIX": str(wine_prefix),
             "reshade_font": str(source), "PATH_TO_GAME": str(tmp_path)},
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stderr
    font, editor_font = ini.read_text().splitlines()[1:]
    assert font.startswith("Font=C:/PortProton/reshade-fonts/")
    assert editor_font == f"Editor{font}"
    link = prefix / "drive_c" / font.removeprefix("Font=C:/")
    assert link.is_symlink()
    assert not link.readlink().is_absolute()
    assert link.resolve().is_relative_to(prefix)
    source.unlink()
    assert link.read_bytes() == b"test font"


@mark.parametrize(("preset", "default", "options"), [
    ("", "", ""),
    ("", "STABILITY", "111100"),
    ("STOCK", "STABILITY", ""),
    ("UNKNOWN", "", ""),
    ("STABILITY", "", "111100"),
    ("COMPATIBILITY", "PERFORMANCE", "111101"),
    ("INTERMEDIATE", "", "100111"),
    ("PERFORMANCE", "", "000011"),
    ("PERFORMANCE_TSO", "", "100011"),
    ("EXTREME", "", "000011"),
    ("EXTREME_TSO", "", "100011"),
    ("EXTREME_GN", "", "000011"),
    ("DENUVO", "", "000011"),
])
@mark.parametrize("library", ["libwow64fex.so", "libarm64ecfex.so"])
def test_fex_preset_environment(
    tmp_path: Path, preset: str, default: str, options: str, library: str,
) -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").resolve()
    fex = tmp_path / "lib/wine/aarch64-unix" / library
    fex.parent.mkdir(parents=True)
    fex.touch()
    config = tmp_path / "share/fex-emu/Config.json"
    config.parent.mkdir(parents=True)
    config.write_text("{}", encoding="utf-8")
    keys = ("TSOENABLED VECTORTSOENABLED MEMCPYSETTSOENABLED HALFBARRIERTSOENABLED "
            "X87REDUCEDPRECISION MULTIBLOCK").split()
    env = {"PATH": os.defpath, "PORT_DATA_PATH": str(tmp_path), "PW_WINE_USE": str(tmp_path),
           "PW_FEX_PRESET": preset, "PW_DEFAULT_FEX_PRESET": default}
    cmd = ["bash", "-ec", 'source "$1"; init_wine_ver; env', "bash", str(helper)]
    expected = {"FEX_APP_CONFIG": str(config), "FEX_APP_CONFIG_LOCATION": str(config.parent)}
    if options:
        expected = dict(zip((f"FEX_{key}" for key in keys), options, strict=True))
    if preset in ("EXTREME", "EXTREME_TSO"):
        expected.update(FEX_SMCCHECKS="none", FEX_DISABLEL2CACHE="1", FEX_DYNAMICL1CACHE="1",
                        FEX_DYNAMICL1CACHEINCREASECOUNTHEURISTIC="250",
                        FEX_DYNAMICL1CACHEDECREASECOUNTHEURISTIC="50")
    elif preset == "EXTREME_GN":
        expected.update(FEX_SMALLTSCSCALE="1", FEX_VOLATILEMETADATA="1")
    elif preset == "DENUVO":
        expected.update(FEX_SMCCHECKS="full", FEX_HIDEHYPERVISORBIT="1")

    for scenario in ("bundled", "inherited", "no_config", "no_fex"):
        if scenario == "inherited":
            env.update(FEX_APP_CONFIG=str(tmp_path / "custom.json"), FEX_APP_CONFIG_LOCATION=str(tmp_path))
            if not options:
                expected = {key: value for key, value in env.items() if key.startswith("FEX_")}
        elif scenario == "no_config":
            config.unlink()
            del env["FEX_APP_CONFIG"], env["FEX_APP_CONFIG_LOCATION"]
            if not options:
                expected = {}
        elif scenario == "no_fex":
            config.touch()
            fex.unlink()
            expected = {}
        result = subprocess.run(cmd, env=env, capture_output=True, text=True, check=True)
        entries = (line.partition("=") for line in result.stdout.splitlines())
        actual = {key: value for key, _, value in entries if key.startswith("FEX_")}
        assert actual == expected
