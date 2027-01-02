"""Resolve the Steam Linux Runtime required by a Proton installation."""

import os
import sys
from pathlib import Path

from portprotonqt.steam_api.utils import get_steam_home, get_steam_libs, safe_vdf_load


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
    runtime_name = {
        "1070560": "Steam Linux Runtime 1.0 (scout)",
        "1391110": "Steam Linux Runtime 2.0 (soldier)",
        "1628350": "Steam Linux Runtime 3.0 (sniper)",
        "4183110": "Steam Linux Runtime 4.0",
    }.get(appid, "Steam Linux Runtime")
    raise ValueError(
        f"This Proton build requires {runtime_name} (AppID {appid}). "
        "Install it in Steam, then launch the game again.",
    )


def main(proton: Path) -> int:
    """Return the entry point or an error message for the launch script."""
    try:
        entry_point = get_runtime_entry_point(proton)
    except ValueError as error:
        sys.stdout.write(f"{error}\n")
        return 1
    if entry_point is not None:
        sys.stdout.write(f"{entry_point}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
