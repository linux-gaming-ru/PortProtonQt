"""Resolve the Steam Linux Runtime required by a Proton installation."""

import os
import subprocess
import sys
from pathlib import Path

from portprotonqt.logger import get_logger
from portprotonqt.steam_api.utils import get_steam_home, get_steam_libs, safe_vdf_load

logger = get_logger(__name__)
INSTALL_REQUEST_TIMEOUT = 10


class MissingSteamRuntime(ValueError):
    """A Proton dependency that Steam has not installed yet."""

    def __init__(self, appid: str) -> None:
        self.install_url = f"steam://install/{appid}"
        super().__init__(f"Steam Linux Runtime {appid} is not available; install it with {self.install_url}")


def get_runtime_entry_point(proton: Path) -> Path | None:
    """Find the installed entry point, or return None if Proton has no dependency."""
    manifest = safe_vdf_load(proton.with_name("toolmanifest.vdf")).get("manifest", {})
    appid = str(manifest.get("require_tool_appid", "0"))
    if appid == "0":
        return None
    if not appid.isdecimal():
        raise ValueError(f"Invalid Steam runtime AppID: {appid}")

    steam_home = get_steam_home()
    if steam_home is not None:
        for library in sorted(get_steam_libs(steam_home)):
            steamapps = library / "steamapps"
            state = safe_vdf_load(steamapps / f"appmanifest_{appid}.acf").get("AppState", {})
            install_dir = state.get("installdir", "")
            if not install_dir or Path(install_dir).name != install_dir or install_dir in (".", ".."):
                continue
            entry_point = steamapps / "common" / install_dir / "_v2-entry-point"
            if entry_point.is_file() and os.access(entry_point, os.X_OK):
                return entry_point
    raise MissingSteamRuntime(appid)


def main(proton: Path) -> int:
    """Print the entry point or ask Steam to install the missing dependency."""
    try:
        entry_point = get_runtime_entry_point(proton)
    except MissingSteamRuntime as error:
        logger.error("%s", error)
        env = os.environ.copy()
        env.pop("LD_LIBRARY_PATH", None)
        try:
            subprocess.run(
                ["xdg-open", error.install_url], env=env, stdout=subprocess.DEVNULL,
                timeout=INSTALL_REQUEST_TIMEOUT, check=True,
            )
        except OSError as exc:
            logger.warning("Could not open the Steam installation URL: %s", exc)
        except subprocess.SubprocessError as exc:
            logger.warning("Could not open the Steam installation URL: %s", exc)
        else:
            logger.info("Requested Steam runtime installation; launch the game again after installation")
            return 2
        return 1
    except ValueError as error:
        logger.error("%s", error)
        return 1
    if entry_point is not None:
        sys.stdout.write(f"{entry_point}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
