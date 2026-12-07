import os
import zlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import orjson
import pytest

from portprotonqt.gog_api import GOGAPI, GOGDL_UPDATE_INTERVAL, GOG_PRODUCT_LOCALES
from portprotonqt.localization import LOCALE_MAP


@pytest.mark.parametrize("generation", [1, 2])
def test_prepare_repair_manifest_restores_imported_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, generation: int
) -> None:
    api = GOGAPI()
    api.config_dir = tmp_path / "gogdl"
    game_path = tmp_path / "game"
    game_path.mkdir()
    (game_path / "goggame-123.info").write_bytes(orjson.dumps({
        "buildId": "old", "languages": ["fr-FR"],
    }))
    (game_path / "goggame-123.id").write_bytes(orjson.dumps({"buildId": "installed"}))
    (game_path / "goggame-456.info").write_text("{}")
    manifest_data = orjson.dumps({"version": generation, "buildId": "installed"})
    builds_response = Mock()
    builds_response.json.return_value = {"items": [
        {"build_id": "other", "branch": None, "urls": [{"url": "other"}]},
        {"build_id": "installed", "generation": generation,
         "urls": [{"url": "https://content-system.gog.com/manifest"}]},
    ]}
    manifest_response = Mock()
    manifest_response.content = zlib.compress(manifest_data) if generation == 2 else manifest_data
    request = Mock(side_effect=[builds_response, manifest_response])
    monkeypatch.setattr(api, "get_credentials", lambda: {"access_token": "token"})
    monkeypatch.setattr("portprotonqt.gog_api.requests.get", request)

    api.prepare_repair_manifest("123", game_path)

    manifest_path = api.config_dir / "heroic_gogdl/manifests/123"
    assert orjson.loads(manifest_path.read_bytes()) == {
        "version": generation, "buildId": "installed", "HGLPlatform": "windows",
        "HGLInstallLanguage": "fr-FR", "HGLdlcs": [{"id": "456"}],
    }
    assert request.call_args.args[0] == "https://content-system.gog.com/manifest"
    assert request.call_args_list[0].kwargs["params"] == {"generation": 2, "_version": 2}


def test_prepare_repair_manifest_uses_public_build_when_installed_build_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    api = GOGAPI()
    api.config_dir = tmp_path / "gogdl"
    (tmp_path / "goggame-123.info").write_bytes(orjson.dumps({"buildId": "removed"}))
    builds_response = Mock()
    builds_response.json.return_value = {"items": [
        {"build_id": "private", "branch": "beta", "urls": [{"url": "private"}]},
        {"build_id": "public", "branch": None, "generation": 2,
         "urls": [{"url": "https://content-system.gog.com/public"}]},
    ]}
    manifest_response = Mock()
    manifest_response.content = zlib.compress(orjson.dumps({"version": 2, "buildId": "public"}))
    request = Mock(side_effect=[builds_response, manifest_response])
    monkeypatch.setattr(api, "get_credentials", lambda: {"access_token": "token"})
    monkeypatch.setattr("portprotonqt.gog_api.requests.get", request)

    api.prepare_repair_manifest("123", tmp_path)

    manifest = orjson.loads((api.config_dir / "heroic_gogdl/manifests/123").read_bytes())
    assert manifest["buildId"] == "public"
    assert request.call_args.args[0] == "https://content-system.gog.com/public"


def test_prepare_repair_manifest_rejects_unavailable_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    api = GOGAPI()
    api.config_dir = tmp_path / "gogdl"
    response = Mock()
    response.json.return_value = {"items": []}
    monkeypatch.setattr(api, "get_credentials", lambda: {"access_token": "token"})
    monkeypatch.setattr("portprotonqt.gog_api.requests.get", lambda *_args, **_kwargs: response)

    with pytest.raises(OSError, match="GOG build not found"):
        api.prepare_repair_manifest("123", tmp_path)

    assert not (api.config_dir / "heroic_gogdl/manifests/123").exists()


def test_default_games_directory_is_user_games_folder() -> None:
    api = GOGAPI()

    assert api.games_dir == Path.home() / "Games"


def test_extract_auth_code() -> None:
    url = "https://embed.gog.com/on_login_success?origin=client&code=test%20code"

    assert GOGAPI.extract_auth_code(url) == "test code"
    assert GOGAPI.extract_auth_code("https://example.com/?code=test") == ""


def test_load_installed_uses_isolated_data_dir(tmp_path: Path) -> None:
    api = GOGAPI()
    api.installed_path = tmp_path / "installed.json"
    api.installed_path.write_bytes(orjson.dumps({"123": {"title": "Game"}}))

    assert api.load_installed() == {"123": {"title": "Game"}}


def test_remove_installed_game_keeps_other_records(tmp_path: Path) -> None:
    api = GOGAPI()
    api.installed_path = tmp_path / "installed.json"
    api.installed_path.write_bytes(orjson.dumps({"123": {}, "456": {}}))

    api.remove_installed_game("123")

    assert api.load_installed() == {"456": {}}


def test_clear_library_cache_removes_gog_metadata(tmp_path: Path) -> None:
    api = GOGAPI()
    api.library_path = tmp_path / "library.json"
    api.library_path.write_bytes(orjson.dumps([
        {"app_id": "123", "cover": "cover.webp", "description": "Description"}
    ]))

    api.clear_library_cache()

    assert not api.library_path.exists()


def test_get_launch_target_reads_primary_task(tmp_path: Path) -> None:
    api = GOGAPI()
    api.installed_path = tmp_path / "installed.json"
    game_dir = tmp_path / "game"
    executable = game_dir / "BIN/Game.exe"
    executable.parent.mkdir(parents=True)
    executable.touch()
    api.installed_path.write_bytes(orjson.dumps({"123": {"install_path": str(game_dir)}}))
    info = {
        "playTasks": [{
            "type": "FileTask", "path": "bin\\game.exe",
            "arguments": '-conf "..\\game.conf"', "isPrimary": True,
        }]
    }
    (game_dir / "goggame-123.info").write_bytes(orjson.dumps(info))

    assert api.get_launch_target("123") == str(executable)

    api.ensure_launch_parameters("123")
    assert 'export LAUNCH_PARAMETERS="-conf ../game.conf"' in Path(
        f"{executable}.ppdb"
    ).read_text()


def test_launch_parameters_keep_gog_relative_paths(tmp_path: Path) -> None:
    api = GOGAPI()
    api.config_dir = tmp_path / "gogdl"
    api.installed_path = tmp_path / "installed.json"
    game_dir = tmp_path / "game"
    executable = game_dir / "DOSBOX/DOSBox.exe"
    executable.parent.mkdir(parents=True)
    executable.touch()
    api.installed_path.write_bytes(orjson.dumps({"123": {"install_path": str(game_dir)}}))
    info = {"playTasks": [{
        "type": "FileTask", "path": "DOSBOX\\DOSBox.exe",
        "arguments": '-conf "..\\game.conf"', "isPrimary": True,
    }]}
    (game_dir / "goggame-123.info").write_bytes(orjson.dumps(info))

    api.ensure_launch_parameters("123")

    assert 'export LAUNCH_PARAMETERS="-conf ../game.conf"' in Path(
        f"{executable}.ppdb"
    ).read_text()


def test_install_support_reuses_and_runs_isi(
    tmp_path: Path, monkeypatch
) -> None:
    api = GOGAPI()
    api.data_dir = tmp_path / "gog"
    api.config_dir = api.data_dir / "gogdl"
    api.installed_path = api.data_dir / "installed.json"
    game_dir = tmp_path / "game"
    game_dir.mkdir()
    executable = game_dir / "DOSBOX/DOSBox.exe"
    executable.parent.mkdir()
    executable.touch()
    Path(f"{executable}.ppdb").write_text(
        'export PW_USE_FSYNC="1"\n'
        'export LAUNCH_PARAMETERS="-old"\n'
        'export FILE_SHA256SUM="old"\n',
        encoding="utf-8",
    )
    (game_dir / "goggame-123.info").write_bytes(orjson.dumps({
        "playTasks": [{
            "type": "FileTask",
            "path": "DOSBOX\\DOSBox.exe",
            "arguments": '-conf "..\\game.conf"',
            "isPrimary": True,
        }],
    }))
    api.save_installed_game("123", {"install_path": str(game_dir)})
    manifest_path = api.config_dir / "heroic_gogdl/manifests/123"
    manifest_path.parent.mkdir(parents=True)
    manifest_path.write_bytes(orjson.dumps({
        "scriptInterpreter": True,
        "products": [{"productId": "123"}],
        "buildId": "build",
        "versionName": "version",
    }))
    interpreter = api.data_dir / "redist/gog/__redist/ISI/scriptinterpreter.exe"
    interpreter.parent.mkdir(parents=True)
    interpreter.touch()
    calls = []
    process = SimpleNamespace(wait=lambda **_kwargs: 0)

    def run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=0, stderr=b"")

    monkeypatch.setattr(api, "build_command", lambda arguments: ["gogdl", *arguments])
    monkeypatch.setattr("portprotonqt.gog_api.subprocess.run", run)
    monkeypatch.setattr(
        "portprotonqt.gog_api.subprocess.Popen",
        lambda command, **kwargs: calls.append((command, kwargs)) or process,
    )
    launched = []
    api.install_support("123", ["start.sh"], launched.append)

    assert calls[0][0] == ["start.sh", str(interpreter)]
    ppdb = Path(f"{interpreter}.ppdb").read_text()
    setup_path = api.data_dir / "setup/123"
    assert f"/DIR=Z:{str(setup_path).replace('/', chr(92))}" in ppdb
    assert setup_path.resolve() == game_dir
    assert "PW_PREFIX_NAME" not in ppdb
    assert 'export PW_USE_FSYNC="1"' in ppdb
    assert 'export LAUNCH_PARAMETERS="-old"' not in ppdb
    assert "FILE_SHA256SUM" not in ppdb
    assert "PW_RUN_AFTER_EXE" not in ppdb
    assert calls[0][1]["start_new_session"] is True
    assert launched == [process]


def test_is_game_installed_requires_gogdl_metadata(tmp_path: Path) -> None:
    api = GOGAPI()
    api.installed_path = tmp_path / "installed.json"
    game_dir = tmp_path / "game"
    game_dir.mkdir()
    api.installed_path.write_bytes(orjson.dumps({"123": {"install_path": str(game_dir)}}))

    assert api.is_game_installed("123") is False

    (game_dir / "goggame-123.info").write_text("{}")
    assert api.is_game_installed("123") is True


def test_find_install_path_returns_gogdl_directory(tmp_path: Path) -> None:
    api = GOGAPI()
    game_dir = tmp_path / "Game created by gogdl"
    game_dir.mkdir()
    (game_dir / "goggame-123.info").write_text("{}")

    assert api.find_install_path("123", tmp_path) == game_dir


def test_is_game_installed_discovers_default_gogdl_directory(tmp_path: Path) -> None:
    api = GOGAPI()
    api.installed_path = tmp_path / "installed.json"
    api.games_dir = tmp_path / "games"
    game_dir = api.games_dir / "Game created by gogdl"
    game_dir.mkdir(parents=True)
    (game_dir / "goggame-123.info").write_text("{}")

    assert api.is_game_installed("123") is True


def test_localized_value_prefers_current_language(monkeypatch) -> None:
    monkeypatch.setattr("portprotonqt.gog_api.get_metadata_language", lambda: "ru")

    assert GOGAPI._localized_value({"*": "English", "ru-RU": "Русский"}) == "Русский"


def test_product_locales_cover_supported_languages() -> None:
    assert set(GOG_PRODUCT_LOCALES) == {language.lower() for language in LOCALE_MAP}


def test_parse_download_sizes_includes_language_data() -> None:
    output = (
        b'{"size":{"*":{"download_size":100,"disk_size":200},'
        b'"en-US":{"download_size":30,"disk_size":40}},'
        b'"languages":["en-US"]}'
    )

    assert GOGAPI.parse_download_sizes(output) == (130, 240)


def test_download_sizes_cache(tmp_path: Path) -> None:
    api = GOGAPI()
    api.sizes_path = tmp_path / "sizes.json"

    assert api.get_cached_download_sizes("123") is None
    api.save_download_sizes("123", (100, 200))

    assert api.get_cached_download_sizes("123") == (100, 200)


GOG_SECTIONED_DESCRIPTION = (
    "<h4>Industrial revolution</h4>\n<p>\n<br>\nMagic meets technology.</p>"
    "<p>&nbsp;</p><h4>Features<br></h4><ul><li>Character development</li></ul>"
)


def test_load_library_shortens_cached_description(tmp_path: Path) -> None:
    api = GOGAPI()
    api.library_path = tmp_path / "library.json"
    games = [{"app_id": "1207658829", "description": GOG_SECTIONED_DESCRIPTION}]
    api._save_json(api.library_path, games)
    original = api.library_path.read_bytes()

    assert api.load_library() == [{"app_id": "1207658829", "description": "Magic meets technology."}]
    assert api.library_path.read_bytes() == original


@pytest.mark.parametrize(
    ("lead", "expected"),
    [
        (GOG_SECTIONED_DESCRIPTION, "Magic meets technology."),
        pytest.param(
            '<div><a href="/game/hellpoint"><img src="banner.jpg"></a>'
            '<span>The full version of Hellpoint is available on GOG.com. You can buy it '
            '<a href="/game/hellpoint"><b>here</b></a></span></div><hr>\n<br>\n'
            'The Thespian Feast — бесплатная глава Hellpoint.',
            "The Thespian Feast — бесплатная глава Hellpoint.",
            id="hellpoint-full-version-promo",
        ),
        pytest.param(
            "<b><i>Я пишу это в состоянии значительного душевного напряжения.</i></b>"
            "<br><br>Dagon — трехмерная история по рассказу <b>Лавкрафта</b>.",
            "Dagon — трехмерная история по рассказу <b>Лавкрафта</b>.",
            id="dagon-epigraph-before-synopsis",
        ),
        ("<i>Only available description.</i>", "<i>Only available description.</i>"),
        pytest.param(
            '<p class="module">Discover <a href="https://example.com">more games</a>.</p>'
            '<br><hr><b><h4>Game Description</h4></b>\nShortly after landing…\n<br>\n'
            '<b><h4>About Quake II RTX</h4> </b>Technical details.',
            "Shortly after landing…",
            id="quake-rtx-promo",
        ),
        pytest.param(
            '<p><img src="banner.jpg"></p><p class="module">В издание входит дополнение.</p>'
            '<p>&nbsp;</p><p>Реалистичный психологический триллер.&nbsp;',
            "Реалистичный психологический триллер.",
            id="postal-edition-module",
        ),
        pytest.param(
            '<b>Внимание! В этой игре нет русской локализации.</b><br><br>Описание игры.',
            "Описание игры.",
            id="sang-froid-localization-notice",
        ),
        pytest.param(
            '<img src="logo.png" />\n<br>\n<b>Martial Law</b> — визуальная новелла.'
            '<h4>Особенности:</h4><ul><li>Много вариантов исхода.</li></ul><i>GameJam</i>',
            "<b>Martial Law</b> — визуальная новелла.",
            id="martial-law-logo-and-features",
        ),
        ("<p>&nbsp;</p>", "English description"),
        ("Intro\n<strong>War Wind</strong> continues.", "Intro<br><b>War Wind</b> continues."),
        pytest.param(
            '<div style="overflow: hidden;"> <a href="/game/demo"><img src="cover.jpg"></a>'
            '<span>Demo</span></div><hr>Game synopsis.',
            "Game synopsis.",
            id="linked-cover-cross-sell",
        ),
        pytest.param(
            {
                "lead": '<div><a href="/game/shores_unknown"><img src="banner.jpg"></a><span>',
                "full": '<div><span>The full version of Shores Unknown is available on GOG.com. '
                'You can purchase it <a href="/game/shores_unknown">here</a></span></div><hr>'
                '<i>Shores Unknown: Arrival</i> is a free demo.<br><br>Game features.',
            },
            "<i>Shores Unknown: Arrival</i> is a free demo.",
            id="shores-unknown-truncated-lead",
        ),
        (
            "Description française.<br><br>Deuxième paragraphe.",
            "Description française.",
        ),
        (
            "<b>Avertissement.</b><br><br>Description.<br><br>Troisième paragraphe.",
            "<b>Avertissement.</b><br><br>Description.",
        ),
    ],
)
def test_get_game_loads_localized_product_description(
    monkeypatch: pytest.MonkeyPatch, lead: str | dict[str, str], expected: str
) -> None:
    gamesdb_response = Mock()
    gamesdb_response.json.return_value = {
        "type": "game",
        "game": {
            "title": {"*": "Game"},
            "visible_in_library": True,
            "releases": [{"platform_id": "steam", "external_id": "358180"}],
        },
        "summary": {"*": "English description"},
    }
    product_response = Mock()
    product_response.json.return_value = {
        "description": {"lead": lead} if isinstance(lead, str) else lead,
    }
    request = Mock(side_effect=[gamesdb_response, product_response])
    monkeypatch.setattr("portprotonqt.gog_api.get_metadata_language", lambda: "fr")
    monkeypatch.setattr("portprotonqt.gog_api.requests.get", request)

    game = GOGAPI()._get_game(
        {"platform_id": "gog", "external_id": "1207666073"}, "token"
    )

    assert game["description"] == expected
    assert game["steam_appid"] == "358180"
    assert request.call_args_list[1].kwargs["params"]["locale"] == "fr-FR"


@pytest.mark.parametrize("entry_type", ["game", "mod", "dlc", "pack", None])
def test_get_game_filters_library_types(
    monkeypatch: pytest.MonkeyPatch, entry_type: str | None
) -> None:
    response = Mock()
    response.json.return_value = {
        "type": entry_type,
        "game": {"title": {"*": "Game"}, "visible_in_library": True},
    }
    request = Mock(return_value=response)
    monkeypatch.setattr("portprotonqt.gog_api.requests.get", request)

    game = GOGAPI()._get_game(
        {"platform_id": "gog", "external_id": "123"}, "token"
    )

    assert bool(game) == (entry_type in {"game", "mod"})
    assert request.call_count == (2 if game else 1)


def test_is_authenticated_requires_token_and_user_id(monkeypatch) -> None:
    api = GOGAPI()

    monkeypatch.setattr(api, "get_credentials", lambda: {"access_token": "token"})
    assert api.is_authenticated() is False

    monkeypatch.setattr(
        api, "get_credentials", lambda: {"access_token": "token", "user_id": "123"}
    )
    assert api.is_authenticated() is True


@pytest.mark.parametrize(("machine", "arch"), [("x86_64", "x86_64"), ("aarch64", "arm64"), ("arm64", "arm64")])
def test_ensure_gogdl_downloads_matching_architecture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, machine: str, arch: str
) -> None:
    api = GOGAPI()
    api.data_dir = tmp_path
    api.bin_dir = tmp_path / "bin"
    assets = [{"name": "gogdl_linux_x86_64"}, {"name": "gogdl_linux_arm64"}]
    response = Mock()
    response.json.return_value = {"assets": assets, "tag_name": "v1.2.1"}
    monkeypatch.setattr("portprotonqt.gog_api.platform.machine", lambda: machine)
    monkeypatch.setattr("portprotonqt.gog_api.requests.get", lambda *args, **kwargs: response)
    monkeypatch.setattr(
        api, "_install_gogdl_release",
        lambda selected, tag: f'{selected["name"]}:{tag}',
    )

    monkeypatch.setattr(api, "get_gogdl_path", lambda: None)
    assert api.ensure_gogdl() == f"gogdl_linux_{arch}:v1.2.1"


def test_update_gogdl_skips_current_release(tmp_path: Path, monkeypatch) -> None:
    api = GOGAPI()
    api.data_dir = tmp_path
    api.bin_dir = tmp_path / "bin"
    api.gogdl_version_path = tmp_path / "bin/gogdl.version"
    gogdl_path = tmp_path / "bin/gogdl"
    gogdl_path.parent.mkdir()
    gogdl_path.touch()
    gogdl_path.chmod(0o755)
    api.gogdl_version_path.write_text("v1.2.1", encoding="utf-8")
    latest_release = Mock(return_value=({}, "v1.2.1"))
    monkeypatch.setattr(api, "_get_latest_gogdl_release", latest_release)
    install = Mock()
    monkeypatch.setattr(api, "_install_gogdl_release", install)

    assert api.update_gogdl() == str(gogdl_path)
    latest_release.assert_not_called()
    install.assert_not_called()


def test_update_gogdl_checks_release_after_month(tmp_path: Path, monkeypatch) -> None:
    api = GOGAPI()
    api.data_dir = tmp_path
    api.bin_dir = tmp_path / "bin"
    api.gogdl_version_path = tmp_path / "bin/gogdl.version"
    gogdl_path = tmp_path / "bin/gogdl"
    gogdl_path.parent.mkdir()
    gogdl_path.touch()
    gogdl_path.chmod(0o755)
    api.gogdl_version_path.write_text("v1.2.1", encoding="utf-8")
    os.utime(api.gogdl_version_path, (1, 1))
    last_check = api.gogdl_version_path.stat().st_mtime
    monkeypatch.setattr(
        "portprotonqt.gog_api.time.time",
        lambda: last_check + GOGDL_UPDATE_INTERVAL,
    )
    latest_release = Mock(return_value=({}, "v1.2.1"))
    monkeypatch.setattr(api, "_get_latest_gogdl_release", latest_release)

    assert api.update_gogdl() == str(gogdl_path)
    latest_release.assert_called_once_with()


def test_update_gogdl_records_failed_monthly_check(tmp_path: Path, monkeypatch) -> None:
    api = GOGAPI()
    api.data_dir = tmp_path
    api.bin_dir = tmp_path / "bin"
    api.gogdl_version_path = tmp_path / "bin/gogdl.version"
    gogdl_path = tmp_path / "bin/gogdl"
    gogdl_path.parent.mkdir()
    gogdl_path.touch()
    gogdl_path.chmod(0o755)
    api.gogdl_version_path.write_text("v1.2.1", encoding="utf-8")
    os.utime(api.gogdl_version_path, (1, 1))
    last_check = api.gogdl_version_path.stat().st_mtime
    monkeypatch.setattr(
        "portprotonqt.gog_api.time.time",
        lambda: last_check + GOGDL_UPDATE_INTERVAL,
    )
    monkeypatch.setattr(
        api, "_get_latest_gogdl_release", Mock(side_effect=OSError("offline"))
    )

    with pytest.raises(OSError, match="offline"):
        api.update_gogdl()

    assert api.gogdl_version_path.stat().st_mtime > last_check


def test_update_gogdl_installs_new_release(tmp_path: Path, monkeypatch) -> None:
    api = GOGAPI()
    api.data_dir = tmp_path
    api.bin_dir = tmp_path / "bin"
    api.gogdl_version_path = tmp_path / "bin/gogdl.version"
    asset = {"name": "gogdl_linux_x86_64"}
    monkeypatch.setattr(api, "_get_latest_gogdl_release", lambda: (asset, "v1.2.1"))
    monkeypatch.setattr(
        api, "_install_gogdl_release",
        lambda selected, tag: f'{selected["name"]}:{tag}',
    )

    assert api.update_gogdl() == "gogdl_linux_x86_64:v1.2.1"


def test_install_gogdl_release_records_version(tmp_path: Path, monkeypatch) -> None:
    api = GOGAPI()
    api.gogdl_version_path = tmp_path / "bin/gogdl.version"
    api.gogdl_version_path.parent.mkdir()
    monkeypatch.setattr(api, "_download_gogdl_asset", lambda _asset: "/bin/gogdl")

    assert api._install_gogdl_release({}, "v1.2.1") == "/bin/gogdl"
    assert api.gogdl_version_path.read_text(encoding="utf-8") == "v1.2.1"


def test_authenticate_returns_gogdl_error(monkeypatch) -> None:
    api = GOGAPI()
    result = Mock(returncode=1, stdout=b"", stderr=b"authorization failed")
    monkeypatch.setattr(api, "ensure_gogdl", lambda: "/bin/gogdl")
    monkeypatch.setattr(api, "build_command", lambda arguments: ["gogdl", *arguments])
    monkeypatch.setattr("portprotonqt.gog_api.subprocess.run", lambda *args, **kwargs: result)

    assert api.authenticate("code") == (False, "authorization failed")
