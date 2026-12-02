# Changelog

## 1.2.2

### Data safety
- A corrupt, empty or truncated `user_map.json` is no longer overwritten. Before, `switch` treated it as empty and rewrote it with only the current user, losing the other Steam accounts' profile mappings. Now `switch` stops before changing anything, leaves the file as it was, saves a copy beside it as `user_map.json.corrupt-<timestamp>`, and exits with an error naming both. Fix or remove the file and the next `switch` works as before. Read-only commands such as `audit` still treat an unreadable map as empty and write nothing.

### Project
- Test coverage is now measured in CI (Python 3.13) with a coverage badge in the README, and there are new tests for backups, switching, Syncthing sharing and the Ryujinx index.

## 1.2.1

Maintenance release. There are no changes to emu-stitch's behaviour.

### Project
- The tests, `ruff` linting and formatting, and `ty` type checks now run in CI. The code was reformatted and type annotations were tightened to pass them.
- Releases are now published as GitHub Releases automatically when a version tag is pushed, and Dependabot checks for dependency and GitHub Actions updates monthly.

## 1.2.0

### Sync
- You now choose which profiles are synced. Previously, once sync was enabled in `setup`, every profile (every Steam account on a shared Deck) was registered and shared with every paired machine. New profiles are now not synced until you opt them in with `emu-stitch sync <profile> on`; `emu-stitch sync <profile> off` stops sharing one again without touching its save files. `setup` asks about the current profile only. ([#1](https://github.com/R-F-HansenSmith/emu-stitch/issues/1))
- `pair` shares only opted-in profiles' folders, and `switch` never registers or re-shares a profile that isn't opted in.
- `audit` shows which profiles are synced.
- `sync <profile>` matches the profile name regardless of case, like Syncthing's folder IDs.
- Upgrading with sync enabled keeps each profile whose `emustitch-<name>` folder is registered in Syncthing synced. Profiles are matched by folder ID, not by the folder's path, so a folder whose path was changed or that was accepted from another machine still counts. What does change: a profile with no registered folder (e.g. one not switched to since sync was enabled) is no longer shared on its next `switch`; opt it in with `sync <profile> on`. The upgrade runs once, the first time emu-stitch reaches Syncthing, and the old setting is then removed. A profile you turn off before that stays off.
- `sync <profile> off` exits with an error if Syncthing can't be reached to stop sharing the folder (the opt-out is still recorded). Every later `switch` and `sync` quietly retries until the folder is no longer shared. `audit` shows `off (still shared)` for a profile that isn't synced but whose folder Syncthing still shares.
- `sync <profile> off` also adds the folder to the ignored folders of devices paired with `--auto-accept`. Otherwise Syncthing re-shares the folder with such a device as soon as it offers it again.
- Syncthing run by [SyncThingy](https://flathub.org/apps/com.github.zocker_160.SyncThingy) (Flatpak) now works. emu-stitch finds its `config.xml` inside the Flatpak sandbox, counts it as installed, and `setup` skips the systemd service step since SyncThingy starts Syncthing itself. This also applies when a native `syncthing` package is installed but its service isn't running, so emu-stitch never starts a second Syncthing next to SyncThingy. ([#2](https://github.com/R-F-HansenSmith/emu-stitch/issues/2))
- New `SYNCTHING_CONFIG` environment variable points emu-stitch at Syncthing's `config.xml` when it lives somewhere non-standard. ([#2](https://github.com/R-F-HansenSmith/emu-stitch/issues/2))

### RetroArch
- Every profile now gets `retroarch/saves` and `retroarch/states` folders when it's switched to, so RetroArch has somewhere to save for every user, not only the first. Existing folders, files and symlinks are never touched. ([#3](https://github.com/R-F-HansenSmith/emu-stitch/issues/3))
- Docs: the README told users to point RetroArch at `~/Emulation/saves_by_user/<username>/retroarch/…`, which pins every profile to one user's saves. RetroArch should point through the switched symlink, `~/Emulation/saves/retroarch/saves` and `~/Emulation/saves/retroarch/states`. These are EmuDeck's defaults, so EmuDeck users need no RetroArch setup. ([#3](https://github.com/R-F-HansenSmith/emu-stitch/issues/3))

## 1.1.1

### Data safety
- Backups are compared with their profile again, byte for byte, right before they're pruned. Previously the check only happened when the backup was made, so if the profile's copy was later corrupted (or changed), a backup marked safe could still be pruned. A backup is now only pruned if every file in it is still identical in the profile. Backups marked by older versions don't record their profile and are kept.
- `switch` no longer relinks or migrates Cemu's save folder while Cemu is running, so a save that's open or mid-write is never moved or merged. (Ryujinx already had this check.)

## 1.1.0

### Security
- `pair` no longer sets `autoAcceptFolders` on the remote device. Previously any paired device could create synced folders on this machine without asking. It's now opt-in via `pair --auto-accept`, with a warning.
- `setup` now asks before installing the systemd Steam-account watcher and lists it in the change summary. Previously it was always installed.
- Profile names loaded from `user_map.json` are re-sanitized, so a hand-edited or synced map can't point outside `saves_by_user/`.
- Device and profile names are escaped in `audit` output. A name containing `[/]` used to crash it.
- Syncthing folder IDs are URL-encoded in API requests.

### Data safety
- Backups are only pruned if every file in them is also in the profile, byte for byte. Previously a backup holding the only copy of a conflicting save could be pruned after a few migrations.
- An existing Syncthing folder pointing at a different path is no longer silently repointed. Previously profiles differing only by case, or a moved Emulation folder, could merge two users' saves.
- Steam accounts whose names sanitize to the same folder name (or differ only by case) get distinct profiles. Non-Latin names fall back to `User_<steamid>` instead of a shared `Default_User`.
- `switch` takes a lock, so the autostart entry and watcher can't run it concurrently.
- New: Ryujinx's save index is now part of each profile (`ryujinx/saveIndex`) and swapped in on every switch, so a profile's saves and index always match. Previously the index was shared by the whole machine, so switched or synced saves could be loaded for the wrong game or not at all.
- New: each machine numbers new Ryujinx saves from its own range (the counter is excluded from sync), so two machines never give the same folder number to different games.
- New: if both machines added Ryujinx saves while apart, the two copies of the index are merged automatically; a game started on both machines uses the most recently played save, and the other copy is kept.
- New: `audit` checks the active profile against its Ryujinx save index and lists unused duplicate saves. `emu-stitch ryujinx-reindex` repairs a profile's index from its own save folders (for saves from before this version).
- `switch` no longer touches Ryujinx's saves or index while Ryujinx is running.
- Profiles created after `setup` are now registered with Syncthing on their first `switch` and shared with the same devices as existing profiles (if sync was enabled in `setup`). Previously only the profile active during `setup` was ever synced.
- `audit` counts Ryujinx saves in every numbering range.
- The watcher also runs `switch` when Ryujinx saves arrive from another machine, and passes the Emulation directory explicitly. `setup` updates an older watcher.

### Fixes
- Flatpak Ryujinx and Cemu are routed inside their sandbox directories. Previously they were detected but the native paths were linked instead.
- Flatpak Steam and `~/.steam` installs are detected.
- The autostart entry and systemd unit use the actual installed `emu-stitch` path (quoted), not a hard-coded `~/.local/bin`.
- The Syncthing GUI address and TLS setting are read from `config.xml`.
- Syncthing is configured via scoped endpoints (`/rest/config/folders`, `/rest/config/devices`) instead of rewriting the whole config.
- Lowercase device IDs are accepted by `pair`/`unpair`.
- Cemu's EmuDeck `roms/wiiu/mlc01` path is only created if `roms/wiiu` exists.
- `uninstall.sh` always disables the watcher unit and removes `~/.config/emu-stitch`.
- `install.sh` only runs `uv tool update-shell` when `emu-stitch` isn't already on `PATH`.
- New `--debug` flag for verbose logging and full tracebacks.

### Other
- Requires Python 3.9+.
- CI runs the test suite on Python 3.9, 3.11 and 3.13.

## 1.0.0

- Initial release.
