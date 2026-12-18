"""Tests for config/portproton.py — exec_line parsing, icon sanitization, launcher tail extraction."""
import os
import subprocess
from pathlib import Path

from pytest import MonkeyPatch, mark

from portprotonqt.config.portproton import (
    extract_exec_target_path,
    _sanitize_icon_name,
    _extract_launcher_tail,
    LAUNCH_FILE_EXTENSIONS,
    WINDOWS_LAUNCH_EXTENSIONS,
    DISC_IMAGE_EXTENSIONS,
    THEMED_LAUNCH_ICON_NAMES,
    get_portproton_scripts_path,
)


def test_scripts_path_uses_xdg_data_dirs(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    data_dir = tmp_path / "share"
    scripts_dir = data_dir / "portproton" / "scripts"
    scripts_dir.mkdir(parents=True)
    (scripts_dir / "start.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("portprotonqt.config.portproton.__file__", str(tmp_path / "lib/config/portproton.py"))
    monkeypatch.setenv("XDG_DATA_DIRS", str(data_dir))
    monkeypatch.delenv("APPDIR", raising=False)
    monkeypatch.delenv("SHARUN_DIR", raising=False)

    assert get_portproton_scripts_path() == str(scripts_dir)


def test_repository_scripts_path_is_independent_of_working_directory(
    tmp_path: Path, monkeypatch: MonkeyPatch,
) -> None:
    repository = tmp_path / "checkout"
    scripts_dir = repository / "build-aux/share/portproton/scripts"
    scripts_dir.mkdir(parents=True)
    (scripts_dir / "start.sh").touch()
    monkeypatch.setattr(
        "portprotonqt.config.portproton.__file__", str(repository / "portprotonqt/config/portproton.py"),
    )
    monkeypatch.chdir(tmp_path)

    assert get_portproton_scripts_path() == str(scripts_dir)
    assert Path.cwd() == tmp_path


class TestExtractExecTargetPath:
    def test_simple_exe_path(self):
        assert extract_exec_target_path("/tmp/game.exe") == "/tmp/game.exe"

    def test_with_silent_flag(self):
        result = extract_exec_target_path("/usr/bin/app --silent /tmp/game.exe")
        assert result == "/tmp/game.exe"

    def test_with_silent_at_end(self):
        result = extract_exec_target_path("/usr/bin/app --silent")
        assert result is None

    def test_exe_reversed_search(self):
        result = extract_exec_target_path("/usr/bin/portprotonqt --silent /tmp/game.exe")
        assert result == "/tmp/game.exe"

    def test_bat_file(self):
        result = extract_exec_target_path("flatpak run com.app --silent /tmp/setup.bat")
        assert result == "/tmp/setup.bat"

    def test_iso_file(self):
        result = extract_exec_target_path("/usr/bin/portprotonqt --silent /tmp/game.iso")
        assert result == "/tmp/game.iso"

    def test_env_prefix(self):
        result = extract_exec_target_path("env WINEPREFIX=/p /usr/bin/wine /tmp/game.exe")
        assert result == "/tmp/game.exe"

    def test_flatpak_prefix(self):
        result = extract_exec_target_path("flatpak run com.app --silent /tmp/game.exe")
        assert result == "/tmp/game.exe"

    def test_list_input(self):
        parts = ["/usr/bin/portprotonqt", "--silent", "/tmp/game.exe"]
        result = extract_exec_target_path(parts)
        assert result == "/tmp/game.exe"

    def test_empty_string(self):
        assert extract_exec_target_path("") is None

    def test_empty_list(self):
        assert extract_exec_target_path([]) is None

    def test_no_extension_returns_first_part(self):
        result = extract_exec_target_path("/usr/bin/wine64")
        assert result == "/usr/bin/wine64"

    def test_tilde_expansion(self):
        result = extract_exec_target_path("~/game.exe")
        assert result is not None
        assert os.path.expanduser("~") in result

    def test_msi_file_via_reversed_search(self):
        result = extract_exec_target_path("/usr/bin/portprotonqt /tmp/installer.msi")
        assert result == "/tmp/installer.msi"


class TestSanitizeIconName:
    def test_simple_name(self):
        assert _sanitize_icon_name("My Game") == "My_Game"

    def test_removes_special_chars(self):
        result = _sanitize_icon_name("Game! % $ & < Title")
        assert "!" not in result
        assert "%" not in result
        assert "$" not in result
        assert "&" not in result
        assert "<" not in result
        assert result == "Game_____Title"

    def test_preserves_normal_chars(self):
        assert _sanitize_icon_name("Game-2077") == "Game-2077"

    def test_empty_string(self):
        assert _sanitize_icon_name("") == ""

    def test_only_special_chars(self):
        result = _sanitize_icon_name("!%$&")
        assert result == ""


class TestExtractLauncherTail:
    def test_appimage_silent(self):
        parts = ["/path/to/PortProtonQt.AppImage", "--silent", "/tmp/game.exe"]
        result = _extract_launcher_tail(parts)
        assert result == ["/tmp/game.exe"]

    def test_appimage_no_silent(self):
        parts = ["/path/to/PortProtonQt.AppImage", "/tmp/game.exe"]
        result = _extract_launcher_tail(parts)
        assert result == ["/tmp/game.exe"]

    def test_portprotonqt_silent(self):
        parts = ["portprotonqt", "--silent", "/tmp/game.exe"]
        result = _extract_launcher_tail(parts)
        assert result == ["/tmp/game.exe"]

    def test_portprotonqt_no_silent(self):
        parts = ["portprotonqt", "/tmp/game.exe"]
        result = _extract_launcher_tail(parts)
        assert result == ["/tmp/game.exe"]

    def test_start_sh_silent(self):
        parts = ["start.sh", "--silent", "/tmp/game.exe"]
        result = _extract_launcher_tail(parts)
        assert result == ["/tmp/game.exe"]

    def test_flatpak_run_silent(self):
        parts = ["flatpak", "run", "com.app", "--silent", "/tmp/game.exe"]
        result = _extract_launcher_tail(parts)
        assert result == ["/tmp/game.exe"]

    def test_flatpak_run_no_silent(self):
        parts = ["flatpak", "run", "com.app", "/tmp/game.exe"]
        result = _extract_launcher_tail(parts)
        assert result == ["/tmp/game.exe"]

    def test_unknown_command(self):
        parts = ["/usr/bin/wine64", "/tmp/game.exe"]
        assert _extract_launcher_tail(parts) is None

    def test_empty_parts(self):
        assert _extract_launcher_tail([]) is None

    def test_flatpak_too_few_args(self):
        parts = ["flatpak", "run"]
        assert _extract_launcher_tail(parts) is None


class TestLaunchExtensions:
    def test_windows_extensions(self):
        assert ".exe" in WINDOWS_LAUNCH_EXTENSIONS
        assert ".bat" in WINDOWS_LAUNCH_EXTENSIONS
        assert ".cmd" in WINDOWS_LAUNCH_EXTENSIONS
        assert ".msi" in WINDOWS_LAUNCH_EXTENSIONS
        assert ".reg" in WINDOWS_LAUNCH_EXTENSIONS

    def test_disc_extensions(self):
        assert ".iso" in DISC_IMAGE_EXTENSIONS
        assert ".mdf" in DISC_IMAGE_EXTENSIONS
        assert ".nrg" in DISC_IMAGE_EXTENSIONS

    def test_launch_is_combined(self):
        assert LAUNCH_FILE_EXTENSIONS == WINDOWS_LAUNCH_EXTENSIONS + DISC_IMAGE_EXTENSIONS


class TestThemedLaunchIconNames:
    def test_bat_and_cmd_share_icon(self):
        assert THEMED_LAUNCH_ICON_NAMES[".bat"] == THEMED_LAUNCH_ICON_NAMES[".cmd"]

    def test_msi_has_icon(self):
        assert "msi" in THEMED_LAUNCH_ICON_NAMES[".msi"]

    def test_reg_has_icon(self):
        assert "reg" in THEMED_LAUNCH_ICON_NAMES[".reg"]


def test_run_after_batch_is_created_next_to_exe() -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").read_text(
        encoding="utf-8",
    )

    assert 'run_after_dir="$(dirname "${PW_EXE_FILE}")"' in helper
    assert 'pw_exe_file_win="$("${WINELOADER}" winepath -w "${PW_EXE_FILE}"' in helper
    assert "chcp 65001 >nul" in helper
    assert r'start "" "%PW_RUN_AFTER_MAIN_PATH%" ${LAUNCH_PARAMETERS//\\\\/\\}' in helper
    assert 'start "" "%PW_RUN_AFTER_SECOND_PATH%"' in helper
    assert 'PW_RUN_AFTER_MAIN_PATH="${pw_exe_file_win}"' in helper
    assert 'PW_RUN_AFTER_SECOND_PATH="${run_after_first_win}"' in helper
    assert 'PW_RUN_AFTER_EXE="" LAUNCH_PARAMETERS="" \\' in helper
    assert 'pw_run "${PW_VD_TMP[@]}" "${run_after_bat}"' in helper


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


@mark.parametrize("runtime,logging", [("0", "0"), ("0", "1"), ("1", "0"), ("1", "1")])
def test_wine_exit_code_survives_log_output_and_wineserver_wait(
    tmp_path: Path, runtime: str, logging: str,
) -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").read_text()
    definition = helper.split("pw_run () {", 1)[1].split("export -f pw_run", 1)[0]
    script = "pw_run () {" + definition + '''
check_variables () { :; }
pw_launch_wrapper () { return 37; }
wait_wineserver () { return 0; }
print_info () { :; }
PATH_TO_GAME="$1"
PW_TMPFS_PATH="$1"
PW_LOG_FILE="$1/wine.log"
PW_EXE_FILE="$1/game.exe"
PW_USE_RUNTIME="$2"
PW_LOG="$3"
pw_run "$PW_EXE_FILE"
exit $?
'''
    (tmp_path / "game.exe").touch()

    result = subprocess.run(
        ["bash", "-c", script, "bash", str(tmp_path), runtime, logging],
        capture_output=True, text=True, env={"PATH": os.defpath}, check=False,
    )

    assert result.returncode == 37, result.stderr
    assert result.stdout.count("PORTPROTONQT_GAME_EXIT_CODE=37") == 1


def test_vk_gpu_info_uses_build_aux_binary() -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").read_text(
        encoding="utf-8",
    )

    assert '/../../../bin/vk_gpu_info"' in helper
    assert "dev-scripts/vk_gpu_info" not in helper


def test_steam_uses_common_portwine_launch() -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").read_text(
        encoding="utf-8",
    )
    start = Path("build-aux/share/portproton/scripts/start.sh").read_text(
        encoding="utf-8",
    )

    assert "steamplay_launch ()" not in helper
    assert 'export PW_STEAMPLAY="1"' in start


@mark.parametrize("mode", ["uri", "evaluator", "game", "sidecar"])
def test_steam_launch_passes_target_and_workdir_to_proton(tmp_path: Path, mode: str) -> None:
    scripts = Path("build-aux/share/portproton/scripts")
    helper = (scripts / "functions_helper").read_text()
    start = (scripts / "start.sh").read_text()
    target = "vendor+launcher://launch/Some%20Game.exe?x=1&y=2"
    argument = "--tag=two words"
    verb = "run"
    workdir = tmp_path
    if mode != "uri":
        exe_dir = tmp_path / "executables"
        exe_dir.mkdir()
        exe = exe_dir / ("iscriptevaluator.exe" if mode == "evaluator" else "game.exe")
        exe.touch()
        exe.with_suffix(".exe.ppdb").write_text('export PW_MANGOHUD="0"\n')
        target = str(exe)
        if mode == "evaluator":
            argument = r"legacycompat\evaluatorscript_1222700.vdf"
        else:
            verb = "waitforexitandrun"
            workdir = exe_dir

    parse = start[start.index("unset PW_STEAMPLAY_URI"):start.index("# HOTFIX - ModernWarships")]
    init = helper.split("start_portproton () {", 1)[1].split("    pw_check_and_download_plugins", 1)[0]
    launch = helper.split("portwine_launch () {", 1)[1].split('    if [[ -n "${LAUNCH_URI}" ]]', 1)[0]
    dispatch = start[start.rindex("    *)", 0, start.rindex("esac")):start.rindex("esac")]
    steam_scripts = tmp_path / "steam_scripts"
    steam_scripts.mkdir()
    if mode != "sidecar":
        (steam_scripts / "1222700.exe.ppdb").write_text('export PW_MANGOHUD="1"\n')
    runner = tmp_path / "proton"
    runner.write_text(
        '#!/bin/bash\nprintf "%s\\n" "$PWD" "$WINEPREFIX" "${PW_MANGOHUD:-unset}" "$@"\nexit 37\n'
    )
    runner.chmod(0o755)
    script = parse + '\ncd /\nstart_portproton () {' + init + '''
}
get_and_set_reg_file () { :; }
stop_portproton () { exit 0; }
PW_STEAMPLAY=1
PW_LOG=1
portwine_launch () {''' + launch + '''
}
case "$1" in
''' + dispatch + "esac\n"

    result = subprocess.run(
        ["bash", "-c", script, "bash", target, argument], cwd=tmp_path,
        env={"PATH": os.defpath, "PROTON_RUNNER": str(runner), "SteamAppId": "1222700",
             "STEAM_SCRIPTS": str(steam_scripts), "STEAM_COMPAT_DATA_PATH": str(tmp_path / "compatdata")},

        capture_output=True, text=True, check=False,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        "PORTPROTONQT_GAME_LAUNCH_STARTED", str(workdir), str(tmp_path / "compatdata/pfx"),
        {"evaluator": "unset", "sidecar": "0"}.get(mode, "1"), verb, target, argument,
    ]


@mark.parametrize("ready", [False, True])
def test_steam_registry_edit_waits_for_prefix(tmp_path: Path, ready: bool) -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").read_text()
    start = helper.index("get_and_set_reg_file () {")
    end = helper.index("convert_dec_and_hex () {", start)
    prefix = tmp_path / "pfx"
    system_reg = prefix / "system.reg"
    if ready:
        prefix.mkdir()
        system_reg.write_text("[Test]\n\n")
        (prefix / "user.reg").touch()
    script = helper[start:end] + '''
print_info () { :; }
get_and_set_reg_file --add Test Setting REG_SZ value system
'''
    result = subprocess.run(
        ["bash", "-c", script], env={"PATH": os.defpath, "PW_STEAMPLAY": "1", "WINEPREFIX": str(prefix)},
        capture_output=True, text=True, check=False,
    )

    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    if ready:
        assert '"Setting"="value"' in system_reg.read_text()
    else:
        assert not prefix.exists()


def test_steam_skips_database_initialization() -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").read_text(
        encoding="utf-8",
    )
    start = Path("build-aux/share/portproton/scripts/start.sh").read_text(
        encoding="utf-8",
    )
    db_init = helper.index("pw_init_db ()")
    steam_db_return = helper.index("return 0", db_init)
    normal_db = helper.index('[[ -n "${PW_DEFAULT_WINE_USE:-}" ]]', steam_db_return)
    portproton_start = helper.index("start_portproton ()")
    steam_db = helper.index(
        'export PORTWINE_DB_FILE="${PW_EXE_FILE}.ppdb"',
        portproton_start,
    )
    steam_block_end = helper.index("\n    fi\n\n    pw_check_and_download_plugins", steam_db)
    steam_block = helper[steam_db:steam_block_end]
    prefix_guard = helper.index('if [[ "${PW_STEAMPLAY:-}" != "1" ]] ; then')
    normal_prefix = helper.index(
        'data/prefixes/${PW_PREFIX_NAME}"/drive_c/windows',
        prefix_guard,
    )
    api_guard = helper.index('if [[ "${PW_STEAMPLAY:-}" != "1" ]] ; then', normal_prefix)
    api_symlink = helper.index('print_info "Try create symlink DXVK files..."', api_guard)
    winetricks_guard = helper.index('if [[ "${PW_STEAMPLAY:-}" != "1" ]] ; then', api_symlink)
    winetricks_update = helper.index("update_winetricks", winetricks_guard)

    assert steam_db_return < normal_db
    assert portproton_start < steam_db
    assert "unset PW_PREFIX_NAME" in steam_block
    assert 'export WINEPREFIX="${STEAM_COMPAT_DATA_PATH}/pfx"' in steam_block
    assert "PW_PREFIX_NAME=" not in steam_block
    assert prefix_guard < normal_prefix
    assert api_guard < api_symlink
    assert winetricks_guard < winetricks_update
    assert "pw_init_db" in start
def test_reshade_prefers_directx_for_unity() -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").read_text(
        encoding="utf-8",
    )

    assert "source=$(echo \"$detect\" | grep '^SOURCE=' | cut -d= -f2-)" in helper
    assert (
        '[[ "${source##*/}" == UnityPlayer.dll && "$highest" != None ]] '
        "&& vulkan=false"
    ) in helper


def test_reshade_and_optiscaler_are_mutually_exclusive() -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").read_text(
        encoding="utf-8",
    )

    assert (
        '[[ "${PW_USE_RESHADE}" == "1" ]] && DISABLE_EDIT_DB_LIST+=" PW_USE_OPTISCALER"\n'
        '    if [[ "${PW_USE_OPTISCALER}" == "1" ]] ; then\n'
        '        DISABLE_EDIT_DB_LIST+=" PW_USE_RESHADE"\n'
    ) in helper


def test_reshade_repeated_link_does_not_create_nested_shaders(tmp_path: Path) -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").read_text(
        encoding="utf-8",
    )
    link_function = helper.split("try_force_link_dir () {", 1)[1].split("\n}", 1)[0]
    shaders = tmp_path / "shader_pack"
    shaders.mkdir()
    game = tmp_path / "game"
    game.mkdir()
    script = f'try_force_link_dir () {{{link_function}\n}}\n'
    link_call = helper.split('    [[ "$PW_USE_RESHADE" != 1 ]] && return 0', 1)[1]
    link_call = link_call.split('    pw_specialk_set_ini_value', 1)[0]
    script += f'runtime="$1"\nPATH_TO_GAME="$2"\n{link_call * 2}'

    subprocess.run(
        ["bash", "-c", script, "bash", str(tmp_path), str(game)],
        check=True,
    )

    assert (game / "ReShade_shaders").resolve() == shaders
    assert not (shaders / "shader_pack").exists()


def test_reshade_disable_cleans_unreal_shipping_directory(tmp_path: Path) -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").read_text(
        encoding="utf-8",
    )
    sync_function = helper.split("pw_reshade_sync_files () {", 1)[1].split("\n}", 1)[0]
    game_root = tmp_path / "game"
    game_root.mkdir()
    game_exe = game_root / "Praest.exe"
    game_exe.touch()
    game = game_root / "Praest" / "Binaries" / "Win64"
    game.mkdir(parents=True)
    runtime = tmp_path / "plugins" / "reshade_windows" / "reshade" / "6.8.0_Addon"
    runtime.mkdir(parents=True)
    reshade_dll = runtime / "ReShade32.dll"
    reshade_dll.touch()
    (game / "opengl32.dll").symlink_to(reshade_dll)
    (game / "opengl32.dll.b").symlink_to(reshade_dll)
    (game / "ReShadePreset.ini").write_text("[GENERAL]\n")
    (game / "reshade_version").write_text("6.8.0_Addon\nopengl32.dll\n")
    script = f'pw_reshade_sync_files () {{{sync_function}\n}}\n'
    script += 'try_remove_file () { rm -f "$1"; }\npw_reshade_sync_files\n'

    subprocess.run(
        ["bash", "-c", script],
        check=True,
        env={
            **os.environ,
            "PW_EXE_FILE": str(game_exe),
            "PW_PLUGINS_PATH": str(tmp_path / "plugins"),
            "PW_USE_RESHADE": "0",
            "PW_RESHADE_API": "",
            "PW_RESHADE_EXE": "",
            "PATH_TO_GAME": str(game),
        },
    )

    assert not (game / "opengl32.dll").exists()
    assert not (game / "opengl32.dll.b").exists()
    assert not (game / "ReShadePreset.ini").exists()


def test_ini_writer_matches_spaces_around_equals() -> None:
    helper = Path("build-aux/share/portproton/scripts/functions_helper").read_text(
        encoding="utf-8",
    )

    assert '^[[:space:]]*$key[[:space:]]*=' in helper
