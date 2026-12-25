"""Tests for PortProton API helpers."""

from pathlib import Path

import pytest
from typing import Any, cast

import portprotonqt.portproton_api as portproton_api
from portprotonqt.portproton_api import PortProtonAPI


class DummyDownloader:
    def __init__(self) -> None:
        self.downloads: list[tuple[str, str, int]] = []

    def download(self, url: str, local_path: str, timeout: int = 5) -> str:
        self.downloads.append((url, local_path, timeout))
        Path(local_path).write_text("cover", encoding="utf-8")
        return local_path


class FailingDownloader:
    def download(self, url: str, local_path: str, timeout: int = 5) -> str:
        return ""


class DummyResponse:
    text = "new script"

    def raise_for_status(self) -> None:
        return


class DummySession:
    def get(self, url: str, timeout: int = 10) -> DummyResponse:
        return DummyResponse()


def test_api_init_does_not_create_custom_data_dir(tmp_config_dir: Path) -> None:
    PortProtonAPI()

    custom_data_path = tmp_config_dir.parent / "data" / "PortProtonQt" / "custom_data"
    assert not custom_data_path.exists()


def test_autoinstall_description_falls_back_to_english(tmp_config_dir: Path) -> None:
    api = PortProtonAPI()
    game = {
        "name_ru": None,
        "description_en": "Launcher for the VK Play game library.",
    }

    assert api._get_autoinstall_field(game, "description", "ru") == "Launcher for the VK Play game library."


def test_autoinstall_name_falls_back_to_plain_field(tmp_config_dir: Path) -> None:
    api = PortProtonAPI()
    game = {
        "name": "VK Play",
        "name_en": None,
        "name_ru": None,
    }

    assert api._get_autoinstall_field(game, "name", "ru") == "VK Play"


def test_local_autoinstall_metadata_reads_script_comments(
    tmp_config_dir: Path,
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    monkeypatch.setattr(PortProtonAPI, "_get_autoinstall_lang_code", lambda self: "ru")
    script_path = tmp_path / "VK_Play.ppai"
    script_path.write_text(
        "# name: VK Play Games Center\n"
        "# info_en: English description.\n"
        "# info_ru: Русское описание.\n",
        encoding="utf-8",
    )
    api = PortProtonAPI()

    metadata = api.read_local_autoinstall_metadata(str(script_path))

    assert metadata["name"] == "VK Play Games Center"
    assert metadata["description"] == "Русское описание."


def test_autoinstall_script_download_uses_tmp_dir(
    tmp_config_dir: Path,
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    monkeypatch.setattr(portproton_api.tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(portproton_api, "get_requests_session", lambda: DummySession())
    api = PortProtonAPI()

    script_path = Path(api.download_autoinstall_script("https://example.org/game_42_test.ppai"))

    assert script_path == tmp_path / "PortProtonQt" / "autoinstall" / "game_42_test.ppai"
    assert "custom_data" not in script_path.parts
    assert script_path.read_text(encoding="utf-8") == "new script"


def test_autoinstall_script_writes_custom_metadata_for_target_exe(
    tmp_config_dir: Path,
    tmp_path: Path,
) -> None:
    api = PortProtonAPI(downloader=cast(Any, DummyDownloader()))
    game_data = {
        "name": "Test Game",
        "description": "English description",
    }
    script_path = tmp_path / "game_42_test.ppai"
    script_path.write_text(
        'export PW_AUTOINSTALL_EXE="${PORT_DATA_PATH}/data/prefixes/GAME/drive_c/Game.exe"\n',
        encoding="utf-8",
    )

    api.write_autoinstall_custom_data(str(script_path), game_data)

    metadata_path = tmp_config_dir.parent / "data" / "PortProtonQt" / "custom_data"
    metadata_path = metadata_path / "Game" / "metadata.txt"
    assert metadata_path.exists()
    assert "name=Test Game" in metadata_path.read_text(encoding="utf-8")
    assert "description=English description" in metadata_path.read_text(encoding="utf-8")


def test_autoinstall_script_caches_cover_for_target_exe(
    tmp_config_dir: Path,
    tmp_path: Path,
) -> None:
    downloader = DummyDownloader()
    api = PortProtonAPI(downloader=cast(Any, downloader))
    game_data = {
        "name": "Cover Game",
        "description": "Description",
        "cover_path": "https://linux-gaming.ru/covers/game_43.webp",
    }
    script_path = tmp_path / "game_43_test.ppai"
    script_path.write_text(
        'PW_EXE_FILE="$WINEPREFIX/drive_c/users/steamuser/AppData/Local/VKPlayLoader.exe"\n',
        encoding="utf-8",
    )

    api.write_autoinstall_custom_data(str(script_path), game_data)

    cover_path = tmp_config_dir.parent / "data" / "PortProtonQt" / "custom_data"
    cover_path = cover_path / "VKPlayLoader" / "cover.webp"
    assert cover_path.exists()
    assert downloader.downloads[0][1] == str(cover_path)
    assert downloader.downloads[0][0] == game_data["cover_path"]


def test_autoinstall_removes_empty_custom_data_after_cover_failure(
    tmp_config_dir: Path,
    tmp_path: Path,
) -> None:
    api = PortProtonAPI(downloader=cast(Any, FailingDownloader()))
    game_data = {"cover_path": "https://example.org/missing.webp"}
    script_path = tmp_path / "game_45_test.ppai"
    script_path.write_text(
        'PW_EXE_FILE="$WINEPREFIX/drive_c/FailedCover.exe"\n',
        encoding="utf-8",
    )

    api.write_autoinstall_custom_data(str(script_path), game_data)

    custom_data_path = tmp_config_dir.parent / "data" / "PortProtonQt" / "custom_data"
    assert not custom_data_path.exists()


def test_autoinstall_script_uses_cached_card_data(
    tmp_config_dir: Path,
    tmp_path: Path,
) -> None:
    api = PortProtonAPI(downloader=cast(Any, DummyDownloader()))
    game_data = {
        "name": "Cached Game",
        "description": "Cached description",
    }
    script_path = tmp_path / "game_44_test.ppai"
    script_path.write_text(
        'PW_EXE_FILE="$WINEPREFIX/drive_c/CachedLauncher.exe"\n',
        encoding="utf-8",
    )

    api.write_autoinstall_custom_data(str(script_path), game_data)

    metadata_path = tmp_config_dir.parent / "data" / "PortProtonQt" / "custom_data"
    metadata_path = metadata_path / "CachedLauncher" / "metadata.txt"
    assert metadata_path.exists()
    assert "name=Cached Game" in metadata_path.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("unique_call", "shortcut_name", "expected_name"),
    (
        ('pw_create_unique_exe "wosb_launcher_pp"', "World of Sea Battle", "wosb_launcher_pp"),
        ("pw_create_unique_exe", "Anomaly Zone", "Anomaly Zone"),
    ),
)
def test_autoinstall_custom_data_uses_unique_exe_name(
    tmp_config_dir: Path, tmp_path: Path, unique_call: str,
    shortcut_name: str, expected_name: str,
) -> None:
    api = PortProtonAPI(downloader=cast(Any, DummyDownloader()))
    script_path = tmp_path / "game.ppai"
    script_path.write_text(
        f'PORTWINE_CREATE_SHORTCUT_NAME="{shortcut_name}"\n'
        'PW_EXE_FILE="$WINEPREFIX/drive_c/Game/launcher.exe"\n'
        f"{unique_call}\n",
        encoding="utf-8",
    )

    api.write_autoinstall_custom_data(str(script_path), {"name": "Game"})

    custom_root = tmp_config_dir.parent / "data" / "PortProtonQt" / "custom_data"
    assert (custom_root / expected_name / "metadata.txt").exists()
    assert not (custom_root / "launcher").exists()


def test_autoinstall_normalizes_ppdb_cover_urls_from_api_and_disk(
    tmp_config_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("portprotonqt.config.cache.CACHE_DIR", tmp_path / "cache")
    api = PortProtonAPI()
    base = "https://linux-gaming.ru"
    compact = "/static/images/games/game_1459_icon_48x48_manual_abc.webp"
    full = "/static/images/games/game_1459_library_600x900_manual_2ae8d838.jpg?key=a//b"
    script = f"{base}/static/autoinstall/scripts/game_1459.ppai"
    fresh = api._create_autoinstall_game_tuple({
        "id": 1459,
        "name": "Game",
        "ppai_url": script,
        "icon_compact_url": f"{base}/{compact}",
        "icon_full_url": f"{base}/{full}",
    }, "en")

    assert fresh is not None
    assert fresh[2] == fresh[15] == base + full
    assert fresh[14] == base + compact
    assert fresh[5] == f"autoinstall:{script}"

    legacy = list(fresh)
    legacy[2] = legacy[15] = f"{base}/{full}"
    legacy[14] = f"{base}/{compact}"
    api._save_autoinstall_cache([legacy])

    assert api._load_autoinstall_cache() == [list(fresh)]


def test_autoinstall_refresh_clears_cached_ppdb_images(
    tmp_config_dir: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    api = PortProtonAPI()
    cache_dir = tmp_config_dir.parent / "data" / "PortProtonQt" / "cache"
    monkeypatch.setattr("portprotonqt.image_utils.CACHE_DIR", cache_dir)
    image_dir = cache_dir / "images"
    image_dir.mkdir(parents=True)
    compact_cache = image_dir / "43_compat.webp"
    full_cache = image_dir / "43.webp"
    unrelated_cache = image_dir / "999.webp"
    compact_cache.write_text("old compact", encoding="utf-8")
    full_cache.write_text("old full", encoding="utf-8")
    unrelated_cache.write_text("keep", encoding="utf-8")
    api._autoinstall_cache = [
        (
            "Game", "", "", "", "", "autoinstall:https://example/game_43.ppai",
            "Never", "0h 0m", "", "", 0, 0, "autoinstall", "game_43",
            "https://linux-gaming.ru/covers/game_43_icon_abc.webp",
            "https://linux-gaming.ru/covers/game_43_library_abc.webp",
        )
    ]

    api.clear_autoinstall_image_cache()

    assert not compact_cache.exists()
    assert not full_cache.exists()
    assert unrelated_cache.exists()
