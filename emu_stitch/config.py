"""
Config module for emu-stitch: persistent user preferences stored in
~/.config/emu-stitch/config.json (e.g. backup retention count).
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any, Dict, List

DEFAULT_BACKUP_RETENTION = 3


def _config_path() -> str:
    return os.path.join(os.path.expanduser("~/.config/emu-stitch"), "config.json")


def is_configured() -> bool:
    """Whether the config file has been written at least once."""
    return os.path.exists(_config_path())


def load_config() -> Dict[str, Any]:
    config_path = _config_path()
    if not os.path.exists(config_path):
        return {}
    try:
        with open(config_path, "r") as f:
            return json.load(f)
    except Exception as e:
        logging.error(f"Error loading config file: {e}")
        return {}


def save_config(config: Dict[str, Any]) -> None:
    config_path = _config_path()
    os.makedirs(os.path.dirname(config_path), exist_ok=True)
    tmp_path = f"{config_path}.tmp-{os.getpid()}"
    with open(tmp_path, "w") as f:
        json.dump(config, f, indent=2)
    os.replace(tmp_path, config_path)


def get_backup_retention() -> int:
    """Number of `.bak-*` backups to keep per path. 0 means keep all forever."""
    value = load_config().get("backup_retention", DEFAULT_BACKUP_RETENTION)
    if not isinstance(value, int) or value < 0:
        return DEFAULT_BACKUP_RETENTION
    return value


def set_backup_retention(count: int) -> None:
    config = load_config()
    config["backup_retention"] = count
    save_config(config)


def _names(config: Dict[str, Any], key: str) -> List[str]:
    value = config.get(key)
    return value if isinstance(value, list) else []


def get_synced_profiles() -> List[str]:
    """Profiles the user opted in to syncing. `switch` and `pair` only
    register and share these; new profiles are not synced until opted in."""
    config = load_config()
    profiles = _names(config, "synced_profiles")
    if "syncthing_sync_profiles" not in config:
        return profiles
    if config["syncthing_sync_profiles"] is True:
        # One-time upgrade from the old all-or-nothing setting: every profile
        # folder it already registered stays synced, except any the user
        # turned off since.
        from .syncthing import registered_profiles

        registered = registered_profiles()
        if (
            registered is None
        ):  # Syncthing not reachable yet; keep the flag, retry next time
            return profiles
        opted_out = {p.lower() for p in _names(config, "unsynced_profiles")}
        have = {p.lower() for p in profiles}
        profiles = sorted(
            profiles + [p for p in registered if p.lower() not in opted_out | have]
        )
        config["synced_profiles"] = profiles
    del config["syncthing_sync_profiles"]
    save_config(config)
    return profiles


def get_unsynced_profiles() -> List[str]:
    """Profiles the user explicitly turned off with `sync <profile> off`."""
    return _names(load_config(), "unsynced_profiles")


def is_profile_synced(profile_name: str) -> bool:
    # Case-insensitive, like the Syncthing folder IDs (emustitch-<name lower>).
    return profile_name.lower() in {p.lower() for p in get_synced_profiles()}


def set_profile_synced(profile_name: str, synced: bool) -> None:
    """Opt a profile in or out. Opt-outs are recorded, so the one-time
    migration from the old setting can never turn them back on."""
    profiles = [p for p in get_synced_profiles() if p.lower() != profile_name.lower()]
    config = load_config()
    unsynced = [
        p
        for p in _names(config, "unsynced_profiles")
        if p.lower() != profile_name.lower()
    ]
    (profiles if synced else unsynced).append(profile_name)
    config["synced_profiles"] = sorted(profiles)
    config["unsynced_profiles"] = sorted(unsynced)
    save_config(config)
