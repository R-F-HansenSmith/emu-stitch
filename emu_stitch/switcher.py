"""
Switcher module for emu-stitch: Generic profile switcher,
save symlink repointing, and profile folder isolation.
"""

from __future__ import annotations

import datetime
import fcntl
import json
import logging
import os
import re
import shutil
import subprocess
from typing import Any, Dict, List, Optional, Tuple

from .backups import migrate_to_backup
from .config import is_profile_synced
from .detector import (
    detect_active_steam_user,
    detect_emulation_dir,
    sanitize_name,
    steam_root,
)
from .emulators import configure_all_emulators
from .syncthing import (
    generate_stignore,
    share_profile_folder,
    unshare_opted_out_profiles,
)


def _atomic_write_json(path: str, data: Dict[str, str]) -> None:
    """Write JSON to `path` via temp-file + os.replace, so a failed or
    interrupted write can never leave `path` truncated or corrupted."""
    tmp_path = f"{path}.tmp-{os.getpid()}"
    with open(tmp_path, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp_path, path)


class UserMapError(Exception):
    """user_map.json exists but can't be used. It is left as it is."""


def _keep_copy_of_corrupt_map(map_file: str) -> str:
    """Save a copy of an unusable map next to it (reusing an identical copy
    from an earlier run) and return the copy's path."""
    with open(map_file, "rb") as f:
        data = f.read()
    folder, base = os.path.split(map_file)
    for name in sorted(os.listdir(folder)):
        copy = os.path.join(folder, name)
        if name.startswith(f"{base}.corrupt-") and os.path.isfile(copy):
            with open(copy, "rb") as f:
                if f.read() == data:
                    return copy
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    copy = f"{map_file}.corrupt-{stamp}"
    n = 1
    while os.path.lexists(copy):
        copy = f"{map_file}.corrupt-{stamp}-{n}"
        n += 1
    with open(copy, "wb") as f:
        f.write(data)
    return copy


def load_user_map(map_file: str, strict: bool = False) -> Dict[str, str]:
    """Load or initialize generic user profile map JSON.

    Every profile name is re-sanitized on load: the file may have been
    edited by hand or synced in from another machine, and its values are
    used as directory names, so they must never contain path separators.

    An unreadable map means every account's profile name is unknown. By
    default that loads as empty (fine for read-only listings). With
    `strict`, the file is left alone, a copy is saved and UserMapError is
    raised, so a caller that goes on to write the map can't replace it with
    one that has lost the other accounts."""
    if not os.path.exists(map_file):
        initial_map: Dict[str, str] = {}
        _atomic_write_json(map_file, initial_map)
        return initial_map
    try:
        with open(map_file, "r") as f:
            raw = json.load(f)
        if not isinstance(raw, dict):
            raise ValueError("expected a JSON object")
    except Exception as e:
        logging.error(f"Error loading map file {map_file}: {e}")
        if not strict:
            return {}
        copy = _keep_copy_of_corrupt_map(map_file)
        raise UserMapError(
            f"{map_file} can't be read ({e}). It was left untouched and a copy "
            f"saved as {copy}. Fix or remove it, then run again."
        ) from e
    user_map: Dict[str, str] = {}
    for steamid3, name in raw.items():
        clean = sanitize_name(str(name), fallback=f"User_{steamid3}")
        if clean != name:
            logging.warning(
                f"Unsafe profile name {name!r} in {map_file}; using {clean!r}"
            )
        user_map[str(steamid3)] = clean
    return user_map


def _unique_profile_name(user_map: Dict[str, str], name: str, steamid3: str) -> str:
    """Disambiguate `name` if another Steam account already owns it. The
    comparison ignores case because Syncthing folder IDs are lowercased."""
    taken = {v.lower() for k, v in user_map.items() if k != steamid3}
    if name.lower() in taken:
        return f"{name}_{steamid3}"
    return name


def run_switch(emu_dir: Optional[str] = None) -> Tuple[str, str]:
    """Perform atomic save profile switch and emulator symlink update generically."""
    if not emu_dir:
        emu_dir = detect_emulation_dir()

    saves_base = os.path.join(emu_dir, "saves_by_user")
    os.makedirs(saves_base, exist_ok=True)

    # The autostart entry and the systemd watcher can both fire at login;
    # serialize runs so they never migrate or relink concurrently.
    with open(os.path.join(saves_base, ".emu-stitch.lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return _run_switch_locked(emu_dir, saves_base)


def _run_switch_locked(emu_dir: str, saves_base: str) -> Tuple[str, str]:
    active_link = os.path.join(emu_dir, "saves")
    map_file = os.path.join(saves_base, "user_map.json")
    user_map = load_user_map(map_file, strict=True)

    steamid3, persona = detect_active_steam_user()
    if not steamid3:
        profile_name = "Default_User"
        print("Warning: Could not determine active Steam ID. Using 'Default_User'")
    elif steamid3 in user_map:
        profile_name = user_map[steamid3]
    else:
        base_name = sanitize_name(persona or "", fallback=f"User_{steamid3}")
        profile_name = _unique_profile_name(user_map, base_name, steamid3)
        user_map[steamid3] = profile_name
        _atomic_write_json(map_file, user_map)

    target_profile_dir = os.path.join(saves_base, profile_name)
    os.makedirs(target_profile_dir, exist_ok=True)
    generate_stignore(target_profile_dir)

    # Initial setup migration if saves is still a real directory: merge it
    # into the profile and keep the original as a backup — never delete it.
    if os.path.exists(active_link) and not os.path.islink(active_link):
        migrate_to_backup(active_link, target_profile_dir)

    # RetroArch saves to saves/retroarch/{saves,states}; give every profile
    # those folders. After the merge, and never touching an existing entry
    # (EmuDeck may have made them symlinks).
    for sub in ("saves", "states"):
        path = os.path.join(target_profile_dir, "retroarch", sub)
        if not os.path.lexists(path):
            try:
                os.makedirs(path)
            except OSError as e:
                print(f"Warning: could not create {path}: {e}")

    # Atomic symlink update: build the new symlink at a temp path, then
    # os.replace() it into place. This is atomic on POSIX and avoids any
    # window where `active_link` doesn't exist.
    real_target = os.path.abspath(target_profile_dir)
    real_current = (
        os.path.realpath(active_link) if os.path.islink(active_link) else None
    )

    if real_current != real_target:
        tmp_link = active_link + f".tmp-{os.getpid()}"
        if os.path.lexists(tmp_link):
            os.unlink(tmp_link)
        os.symlink(real_target, tmp_link)
        os.replace(tmp_link, active_link)
        print(f"Switched active save profile -> {profile_name} ({real_target})")
    else:
        print(f"Active save profile is already set to -> {profile_name}")

    # Route emulators & mirror save payloads
    for msg in configure_all_emulators(emu_dir, active_link, profile_name) or []:
        print(msg)

    # Only profiles the user opted in to (setup / `sync <profile> on`) are
    # registered and shared; never prompt here, switch runs unattended.
    # Syncthing may not be up yet at login; the next switch simply tries again.
    if is_profile_synced(profile_name):
        ok, msg = share_profile_folder(profile_name, real_target)
        if not ok or "shared with" in msg or "auto-registered" in msg:
            print(f"Syncthing: {msg}")
    # Finish any opt-out whose unshare failed earlier (quiet if Syncthing is down).
    for msg in unshare_opted_out_profiles():
        print(f"Syncthing: {msg}")

    return profile_name, real_target


def list_profiles(emu_dir: Optional[str] = None) -> List[Dict[str, Any]]:
    """List all known save profiles under saves_by_user, marking which one
    is currently active. Returns: [{ 'name', 'path', 'active', 'steamid3' }, ...]"""
    if not emu_dir:
        emu_dir = detect_emulation_dir()

    saves_base = os.path.join(emu_dir, "saves_by_user")
    active_link = os.path.join(emu_dir, "saves")
    active_target = (
        os.path.realpath(active_link) if os.path.islink(active_link) else None
    )

    if not os.path.isdir(saves_base):
        return []

    map_file = os.path.join(saves_base, "user_map.json")
    user_map = load_user_map(map_file) if os.path.exists(map_file) else {}
    steamid_by_name: Dict[str, str] = {}
    for steamid3, name in user_map.items():
        steamid_by_name.setdefault(name, steamid3)

    profiles = []
    for name in sorted(os.listdir(saves_base)):
        profile_dir = os.path.join(saves_base, name)
        if not os.path.isdir(profile_dir):
            continue
        profiles.append(
            {
                "name": name,
                "path": profile_dir,
                "active": os.path.realpath(profile_dir) == active_target,
                "steamid3": steamid_by_name.get(name),
            }
        )
    return profiles


def emu_stitch_executable() -> str:
    """Absolute path of the installed emu-stitch command. uv's tool bin
    directory is configurable (UV_TOOL_BIN_DIR, XDG_BIN_HOME), so look it up
    on PATH rather than assuming ~/.local/bin."""
    return shutil.which("emu-stitch") or os.path.expanduser("~/.local/bin/emu-stitch")


def quote_exec_arg(arg: str) -> str:
    """Quote a path for a systemd ExecStart= or .desktop Exec= line. Both
    accept double-quoted arguments with backslash escapes and treat `%` as
    a specifier, so the same escaping works for either."""
    arg = arg.replace("%", "%%")
    if re.fullmatch(r"[A-Za-z0-9_./+%-]+", arg):
        return arg
    return '"' + re.sub(r'(["`$\\])', r"\\\1", arg) + '"'


def _watcher_units(emu_dir: str) -> Dict[str, str]:
    """{unit file path: contents} for the systemd watcher. It runs `switch`
    when the Steam account changes, and when Ryujinx save folders or save
    index files change in the active profile (e.g. synced in from another
    machine), so new saves are picked up and index conflicts merged."""
    user_systemd_dir = os.path.expanduser("~/.config/systemd/user")

    def unit_path(path: str) -> str:
        return path.replace("%", "%%")

    exec_line = f"{quote_exec_arg(emu_stitch_executable())} --dir {quote_exec_arg(emu_dir)} switch"
    active = os.path.join(emu_dir, "saves", "ryujinx")
    watched = [
        f"PathModified={unit_path(os.path.join(steam_root(), 'config', 'loginusers.vdf'))}",
        f"PathChanged={unit_path(os.path.join(active, 'saves'))}",
        f"PathChanged={unit_path(os.path.join(active, 'saveIndex', '0'))}",
        f"PathChanged={unit_path(os.path.join(active, 'saveIndex', '1'))}",
    ]
    path_content = (
        "[Unit]\n"
        "Description=Watch for Steam account changes and synced emulator saves\n\n"
        "[Path]\n"
        + "".join(f"{line}\n" for line in watched)
        + "Unit=emu-stitch-watcher.service\n\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )
    service_content = (
        "[Unit]\n"
        "Description=emu-stitch automatic save profile switcher\n\n"
        "[Service]\n"
        "Type=oneshot\n"
        f"ExecStart={exec_line}\n"
    )
    return {
        os.path.join(user_systemd_dir, "emu-stitch-watcher.path"): path_content,
        os.path.join(user_systemd_dir, "emu-stitch-watcher.service"): service_content,
    }


def watcher_status(emu_dir: str) -> str:
    """ "missing", "outdated" (installed by an older version or for another
    Emulation directory), or "current"."""
    units = _watcher_units(emu_dir)
    if not all(os.path.exists(p) for p in units):
        return "missing"
    for path, content in units.items():
        with open(path) as f:
            if f.read() != content:
                return "outdated"
    return "current"


def setup_systemd_watcher(emu_dir: str) -> Tuple[bool, str]:
    """Create (or update) and enable the systemd user watcher units."""
    try:
        for path, content in _watcher_units(emu_dir).items():
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                f.write(content)

        subprocess.run(
            ["systemctl", "--user", "daemon-reload"], capture_output=True, timeout=10
        )
        res = subprocess.run(
            ["systemctl", "--user", "enable", "--now", "emu-stitch-watcher.path"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if res.returncode != 0:
            return False, f"systemctl failed: {res.stderr.strip()}"
        # An already-running path unit keeps its old watches until restarted.
        subprocess.run(
            ["systemctl", "--user", "restart", "emu-stitch-watcher.path"],
            capture_output=True,
            timeout=10,
        )
        return True, "watching for Steam account changes and synced Ryujinx saves."
    except Exception as e:
        return False, f"Error configuring systemd watcher: {e}"
