"""
CLI entry point for emu-stitch: Command-line interface, terminal visualization,
state-aware setup wizard, smart emulator auditing, device pairing, and system health checks.
"""

import argparse
import logging
import os
import re
import sys

from rich import box
from rich.console import Console
from rich.markup import escape as esc
from rich.table import Table

from . import __version__
from .config import (
    DEFAULT_BACKUP_RETENTION,
    get_synced_profiles,
    is_configured,
    set_backup_retention,
    set_profile_synced,
)
from .detector import detect_active_steam_user, detect_emulation_dir
from .emulators import (
    audit_emulator_saves,
    detect_installed_emulators,
    ryujinx_config_dirs,
)
from .fstab import audit_mount_permissions
from .ryujinx import (
    INDEX_SAVE,
    PROFILE_INDEX,
    apply_reindex,
    check_save_index,
    ensure_counter,
    index_present,
    machine_range_base,
    plan_reindex,
    ryujinx_running,
)
from .switcher import (
    emu_stitch_executable,
    list_profiles,
    quote_exec_arg,
    run_switch,
    setup_systemd_watcher,
    watcher_status,
)
from .syncthing import (
    FOLDER_ID_PREFIX,
    auto_pair_device,
    check_syncthing_installed,
    ensure_syncthing_service,
    get_paired_devices_status,
    get_profile_sync_status,
    get_syncthing_credentials,
    remove_paired_device,
    share_profile_folder,
    shared_folder_ids,
    unshare_opted_out_profiles,
    unshare_profile_folder,
)

console = Console()
error_console = Console(stderr=True)

BANNER_ART = r"""
  _____                        ____   _   _  _   _       _
 | ____|_ __ ___  _   _       / ___| | |_(_)| |_ ___| |__
 |  _| | '_ ` _ \| | | |  ___  \___ \ | __| | __/ __| '_ \
 | |___| | | | | | |_| | |___|  ___) || |_| | || (__| | | |
 |_____|_| |_| |_|\__,_|       |____/  \__|_|\__\___|_| |_|
"""

# A Syncthing Device ID is 8 groups of 7 base32 characters (A-Z, 2-7), joined by hyphens.
_DEVICE_ID_RE = re.compile(r"^[A-Z2-7]{7}(-[A-Z2-7]{7}){7}$")


def _is_valid_syncthing_device_id(device_id: str) -> bool:
    return bool(_DEVICE_ID_RE.match(device_id.upper()))


def cprint(*args, **kwargs):
    """console.print with soft-wrap on by default, so long values (device
    IDs, paths) are never hard-wrapped mid-string on narrow terminals."""
    kwargs.setdefault("soft_wrap", True)
    console.print(*args, **kwargs)


def print_banner():
    cprint(f"[bold cyan]{BANNER_ART}[/]")
    cprint(
        "[yellow]Open-Source Multi-User Emulator Save Synchronizer & Profile Switcher[/]\n"
    )


def print_section_header(number, title):
    """A left-aligned horizontal rule with a numbered title, used to divide
    audit output into scannable sections."""
    console.print()
    console.rule(
        f"[bold cyan]{number}. {esc(str(title))}[/]", style="cyan", align="left"
    )


def print_success(msg: str) -> None:
    cprint(f"[green]✔[/] {esc(msg)}")


def print_warning(msg: str) -> None:
    cprint(f"[yellow]⚠[/] {esc(msg)}")


def print_error(msg: str) -> None:
    error_console.print(f"[bold red]Error:[/] {esc(msg)}", soft_wrap=True)


def prompt_yes_no(question, default=True, auto_yes=False):
    """Interactive helper to ask user confirmation."""
    if auto_yes:
        return True
    suffix = "[Y/n]" if default else "[y/N]"
    try:
        choice = (
            console.input(f"[bold]{esc(question)}[/] {esc(suffix)}: ").strip().lower()
        )
        if not choice:
            return default
        return choice in ("y", "yes")
    except (EOFError, KeyboardInterrupt):
        cprint("")
        return False


def prompt_int(question, default, auto_yes=False):
    """Interactive helper to ask for a non-negative integer, falling back to
    `default` on empty/invalid input or non-interactive mode."""
    if auto_yes:
        return default
    try:
        raw = console.input(f"[bold]{esc(question)}[/] {esc(f'[{default}]')}: ").strip()
        if not raw:
            return default
        value = int(raw)
        if value < 0:
            raise ValueError("negative")
        return value
    except (EOFError, KeyboardInterrupt):
        cprint("")
        return default
    except ValueError:
        print_warning(f"Invalid number entered, using default ({default}).")
        return default


def cmd_setup(args):
    print_banner()
    auto_yes = getattr(args, "yes", False)

    console.rule("[bold]Interactive Configuration Wizard[/]")

    emu_dir = args.dir or detect_emulation_dir()
    cprint(f"[cyan]Emulation directory:[/] {esc(emu_dir)}\n")

    # --- Emulator detection (read-only, shown before any prompts) ---
    installed_emu = detect_installed_emulators()
    any_found = any(installed_emu.values())
    cprint("[cyan]Detected Emulators:[/]")
    for emu_key, emu_name in [
        ("ryujinx", "Ryujinx (Switch)"),
        ("cemu", "Cemu (Wii U)"),
    ]:
        if installed_emu.get(emu_key):
            cprint(f"  [green]✔ {esc(emu_name)}[/] — save routing will be active")
        else:
            cprint(
                f"  [yellow]• {esc(emu_name)}[/] — not installed, routing will be skipped"
            )
    if not any_found:
        cprint(
            "\n  [yellow]⚠ No supported emulators detected. Install Ryujinx or Cemu and re-run setup.[/]"
        )

    # --- Syncthing availability (read-only) ---
    syncthing_available = check_syncthing_installed()
    if not syncthing_available:
        cprint(
            "\n[yellow]⚠ Syncthing not found (neither in PATH nor the SyncThingy Flatpak) — cross-machine save sync unavailable.[/]"
        )
        cprint(
            "  Install Syncthing or SyncThingy and re-run [cyan]emu-stitch setup[/] to configure sync."
        )

    # --- Determine what's already done so we only prompt for what's needed ---
    autostart_dir = os.path.expanduser("~/.config/autostart")
    desktop_file = os.path.join(autostart_dir, "emu_stitch.desktop")
    autostart_done = os.path.exists(desktop_file)
    watcher_state = watcher_status(emu_dir)

    st_active, st_msg = False, ""
    if syncthing_available:
        st_active, st_msg = ensure_syncthing_service(enable=False)

    # --- Collect all answers up front, make no changes yet ---
    console.rule("[bold]Confirm changes[/]")

    do_autostart = False
    if autostart_done:
        print_success("Autostart on login: already configured")
    else:
        do_autostart = prompt_yes_no(
            "Run emu-stitch automatically on login to switch save profiles?",
            default=True,
            auto_yes=auto_yes,
        )

    do_watcher = False
    if watcher_state == "current":
        print_success("Steam account watcher: already configured")
    elif watcher_state == "outdated":
        print_success(
            "Steam account watcher: installed (will be updated to this version)"
        )
        do_watcher = True
    else:
        do_watcher = prompt_yes_no(
            "Switch save profiles automatically whenever the Steam account changes, and pick up "
            "Ryujinx saves synced from other machines (installs a systemd user unit)?",
            default=True,
            auto_yes=auto_yes,
        )

    do_syncthing_enable = False
    do_syncthing_register = False
    if syncthing_available:
        if st_active:
            print_success(f"Syncthing service: {st_msg}")
        else:
            do_syncthing_enable = prompt_yes_no(
                "Enable and start the Syncthing background service?",
                default=True,
                auto_yes=auto_yes,
            )

        do_syncthing_register = prompt_yes_no(
            "Sync the current Steam user's save profile to your other machines with Syncthing? "
            "(Other profiles stay unsynced until you run 'emu-stitch sync <profile> on'.)",
            default=True,
            auto_yes=auto_yes,
        )

    backup_config_done = is_configured()
    backup_retention = None
    if backup_config_done:
        print_success("Backup retention: already configured")
    else:
        backup_retention = prompt_int(
            "How many old backup copies to keep per profile? (0 = keep forever)",
            default=DEFAULT_BACKUP_RETENTION,
            auto_yes=auto_yes,
        )

    # --- Summary of planned changes ---
    changes = []
    if not autostart_done and do_autostart:
        changes.append(f"Create autostart entry: {desktop_file}")
    if do_watcher:
        verb = "Update" if watcher_state == "outdated" else "Install and enable"
        changes.append(f"{verb} systemd user units: emu-stitch-watcher.path / .service")
    if do_syncthing_enable:
        changes.append("Enable and start syncthing.service")
    if do_syncthing_register:
        changes.append("Sync the current save profile via Syncthing")
    if not backup_config_done:
        changes.append(f"Set backup retention to {backup_retention} (0 = keep forever)")
    changes.append("Switch active save profile symlink")

    cprint("\n[bold]The following changes will be made:[/]")
    for c in changes:
        cprint(f"  • {esc(c)}")

    cprint("")
    if not prompt_yes_no("Proceed?", default=True, auto_yes=auto_yes):
        print_warning("Setup cancelled. No changes were made.")
        return

    # --- Apply changes ---
    cprint("")

    if backup_retention is not None:
        set_backup_retention(backup_retention)
        print_success(f"Backup retention set to: {backup_retention} (0 = keep forever)")

    profile, path = run_switch(emu_dir)
    print_success(f"Active save profile: {profile} ({path})")

    if not autostart_done and do_autostart:
        exec_line = f"{quote_exec_arg(emu_stitch_executable())} --dir {quote_exec_arg(emu_dir)} switch"
        os.makedirs(autostart_dir, exist_ok=True)
        with open(desktop_file, "w") as f:
            f.write(
                f"[Desktop Entry]\nType=Application\nName=emu-stitch Save Switcher\nExec={exec_line}\nTerminal=false\nX-GNOME-Autostart-enabled=true\n"
            )
        print_success(f"Autostart entry created: {desktop_file}")

    if do_watcher:
        w_ok, w_msg = setup_systemd_watcher(emu_dir)
        if w_ok:
            print_success(f"Steam User Watcher: {w_msg}")
        else:
            print_warning(f"Steam User Watcher: {w_msg}")

    if do_syncthing_enable:
        ok, msg = ensure_syncthing_service(enable=True)
        if ok:
            print_success(f"Syncthing service: {msg}")
        else:
            print_warning(f"Syncthing service: {msg}")

    if do_syncthing_register:
        set_profile_synced(profile, True)
        st_ok, st_msg = share_profile_folder(profile, path)
        if st_ok:
            print_success(f"Syncthing folder: {st_msg}")
        else:
            print_warning(f"Syncthing folder: {st_msg}")

    for ryujinx_dir in ryujinx_config_dirs():
        if not index_present(os.path.join(ryujinx_dir, INDEX_SAVE)):
            print_warning(
                f"Ryujinx ({ryujinx_dir}) hasn't created its save index yet. Before playing: launch Ryujinx "
                "once without starting a game, close it, then run 'emu-stitch switch'. That lets emu-stitch "
                "give this machine its own save numbers before any saves exist."
            )

    console.rule("[bold green]Setup Complete![/]", style="green")
    cprint(
        "Run [cyan]emu-stitch audit[/] to view your system health and device status."
    )


def cmd_switch(args):
    emu_dir = args.dir or detect_emulation_dir()
    profile, path = run_switch(emu_dir)
    print_success(f"Active save profile set to: {profile}")
    cprint(f"  Target Path: {esc(path)}")


def cmd_sync(args):
    """Opt a profile in to or out of Syncthing sync. Never touches save files."""
    emu_dir = args.dir or detect_emulation_dir()
    profiles = list_profiles(emu_dir)
    # Case-insensitive: Syncthing folder IDs are lower case, and switch never
    # creates two profiles differing only by case.
    profile = next(
        (p for p in profiles if p["name"].lower() == args.profile.lower()), None
    )
    if profile is None:
        known = ", ".join(p["name"] for p in profiles) or "none yet"
        print_error(f"Unknown profile '{args.profile}'. Known profiles: {known}")
        sys.exit(1)
    name = profile["name"]
    folder = f"{FOLDER_ID_PREFIX}{name.lower()}"

    if args.state == "on":
        set_profile_synced(name, True)
        ok, msg = share_profile_folder(name, profile["path"])
        print_success(
            f"Profile '{name}' is now synced (Syncthing folder '{folder}' -> {profile['path']})"
        )
        if not ok:
            print_warning(
                f"Syncthing: {msg}. Re-run this command once Syncthing is running."
            )
        else:
            cprint(f"  {esc(msg)}")
            cprint(
                "  To also share it with a machine that isn't syncing any profile yet, run 'emu-stitch pair <DEVICE-ID>'."
            )
    else:
        set_profile_synced(name, False)
        ok, msg = unshare_profile_folder(name)
        if not ok:
            print_error(
                f"Profile '{name}' is opted out, but '{folder}' is still shared: {msg}. "
                "emu-stitch retries on every switch and sync; re-run this command once Syncthing "
                "is running to be sure. Its save files are untouched."
            )
            sys.exit(1)
        print_success(
            f"Profile '{name}' is no longer synced. Its save files are untouched."
        )
        cprint(f"  {esc(msg)}")
    for msg in unshare_opted_out_profiles():
        cprint(f"  Syncthing: {esc(msg)}")


def cmd_pair(args):
    print_banner()
    device_id = args.device_id.strip().upper()
    console.rule("[bold]Pairing Remote Device[/]")
    cprint(f"Target Device ID: [cyan]{esc(device_id)}[/]\n")

    if not _is_valid_syncthing_device_id(device_id):
        print_warning(
            "Invalid Device ID: expected 8 groups of 7 characters separated by hyphens "
            "(e.g. XXXXXXX-XXXXXXX-XXXXXXX-XXXXXXX-XXXXXXX-XXXXXXX-XXXXXXX-XXXXXXX)."
        )
        return

    auto_accept = getattr(args, "auto_accept", False)
    if auto_accept:
        print_warning(
            "--auto-accept lets this device create new synced folders on this machine "
            "without asking. Only use it for machines you fully control."
        )

    ok, msg = auto_pair_device(device_id, auto_accept=auto_accept)
    if ok:
        print_success("Device Pairing Complete!")
        cprint(f"  {esc(msg)}")
        cprint(
            "  Accept the incoming share request in Syncthing's web UI on the other machine."
        )
    else:
        print_warning(f"Device Pairing Error: {msg}")


def cmd_unpair(args):
    print_banner()
    device_id = args.device_id.strip().upper()
    console.rule("[bold]Unpairing Remote Device[/]")
    cprint(f"Target Device ID: [cyan]{esc(device_id)}[/]\n")

    if not _is_valid_syncthing_device_id(device_id):
        print_warning(
            "Invalid Device ID: expected 8 groups of 7 characters separated by hyphens "
            "(e.g. XXXXXXX-XXXXXXX-XXXXXXX-XXXXXXX-XXXXXXX-XXXXXXX-XXXXXXX-XXXXXXX)."
        )
        return

    ok, msg = remove_paired_device(device_id)
    if ok:
        print_success("Device Unpaired!")
        cprint(f"  {esc(msg)}")
    else:
        print_warning(f"Device Unpairing Error: {msg}")


def cmd_audit(args):
    emu_dir = args.dir or detect_emulation_dir()
    active_link = os.path.join(emu_dir, "saves")
    print_banner()
    cprint("[bold]Auditing Emulation Directory & System Environment...[/]")

    # 1. Emulation Directory
    print_section_header(1, "Emulation Directory")
    cprint(f"   {esc(emu_dir)}")
    is_noexec, mount_pt, msg = audit_mount_permissions(emu_dir)
    if is_noexec:
        cprint(f"   [yellow]⚠ {esc(msg)}[/]")
    else:
        cprint(f"   [green]✔ {esc(msg)}[/]")

    # 2. Save Profiles
    s_id, account_name = detect_active_steam_user()
    profiles = list_profiles(emu_dir)
    print_section_header(2, f"Save Profiles ({len(profiles)} known)")
    if not profiles:
        print_warning(
            "No save profiles found yet. Run 'emu-stitch switch' to create one."
        )
    else:
        table = Table(box=box.ROUNDED, header_style="bold")
        table.add_column("NAME")
        table.add_column("STEAM ID3")
        table.add_column("ACTIVE", justify="center")
        table.add_column("SYNCED", justify="center")
        table.add_column("RYUJINX", justify="right")
        table.add_column("CEMU", justify="right")
        active_profile = None
        synced = {n.lower() for n in get_synced_profiles()}
        shared = shared_folder_ids() or set()
        for p in profiles:
            if p["active"]:
                active_profile = p
            profile_games = audit_emulator_saves(p["path"])
            ryu_count = next(
                (
                    g["count"]
                    for g in profile_games
                    if g["emulator"].startswith("Ryujinx")
                ),
                0,
            )
            cemu_count = next(
                (g["count"] for g in profile_games if g["emulator"].startswith("Cemu")),
                0,
            )
            table.add_row(
                esc(p["name"]),
                str(p["steamid3"]) if p.get("steamid3") else "-",
                "●" if p["active"] else "",
                "✔"
                if p["name"].lower() in synced
                else "[yellow]off (still shared)[/]"
                if f"{FOLDER_ID_PREFIX}{p['name'].lower()}" in shared
                else "",
                str(ryu_count),
                str(cemu_count),
            )
        console.print(table)

        # Steam's currently-logged-in user can diverge from the profile
        # emu-stitch last actually switched to (e.g. the Steam account
        # changed but 'emu-stitch switch' hasn't run yet) — surface that
        # instead of just repeating the same "active profile" info twice.
        if s_id and (active_profile is None or active_profile.get("steamid3") != s_id):
            print_warning(
                f"Steam is currently logged in as '{account_name}' (ID3: {s_id}), but that "
                "isn't the active save profile. Run 'emu-stitch switch' to fix this."
            )

    # 3. Detected System Emulators
    installed_emu = detect_installed_emulators()
    print_section_header(3, "Detected System Emulators")
    for emu_key, emu_name in [
        ("ryujinx", "Ryujinx (Switch)"),
        ("cemu", "Cemu (Wii U)"),
    ]:
        if installed_emu.get(emu_key):
            cprint(
                f"   • [bold]{esc(emu_name)}[/] [green]INSTALLED[/] -> Symlink routing active"
            )
        else:
            cprint(
                f"   • [bold]{esc(emu_name)}[/] [yellow]NOT INSTALLED[/] -> Symlink routing skipped"
            )
    if installed_emu.get("ryujinx"):
        audit_ryujinx_index(profiles)

    # 4. Save Games & Profile Sync Status
    real_profile_path = (
        os.readlink(active_link) if os.path.islink(active_link) else active_link
    )
    sync_status, sync_msg = get_profile_sync_status(real_profile_path)
    status_style = "green" if "100%" in sync_status else "yellow"

    print_section_header(4, "Save Games & Profile Sync Status")
    cprint(f"   [{status_style}]{esc(sync_status)}[/] — {esc(sync_msg)}")

    detected_games = audit_emulator_saves(active_link)
    if not detected_games:
        print_warning("No active emulator save files detected in profile.")
    else:
        for g in detected_games:
            cprint(f"   • [bold]{esc(g['name'])}[/] [cyan]{esc(g['emulator'])}[/]")
            cprint(f"     {esc(g['details'])}")
            if "RetroArch" in g["emulator"]:
                cprint(
                    "     [yellow]Note: RetroArch saves are detected but not auto-routed. See README for setup.[/]"
                )

    # 5. Syncthing & Device Audit
    st_ok, st_msg = ensure_syncthing_service(enable=False)
    if st_ok:
        print_section_header(5, "Syncthing & Paired Devices")
        api_key, dev_id = get_syncthing_credentials()
        if dev_id:
            cprint(f"   This Machine's Device ID: [bold]{esc(dev_id)}[/]")

        devices = get_paired_devices_status()
        cprint(f"\n   Paired Remote Devices ({len(devices)} paired):")
        if not devices:
            print_warning(
                "No remote devices paired yet. (Run 'emu-stitch pair <DEVICE-ID>' to pair)."
            )
        else:
            table = Table(box=box.ROUNDED, header_style="bold")
            table.add_column("NAME")
            table.add_column("STATUS")
            table.add_column("ADDRESS")
            for d in devices:
                table.add_row(
                    esc(d["name"]),
                    "ONLINE" if d["connected"] else "OFFLINE",
                    esc(d["address"]),
                )
            console.print(table)

            # Full IDs are too long to fit as a table column without either
            # truncating them or blowing out the table width, so they're
            # listed separately below — explicitly labeled by device name
            # rather than left to positional order.
            name_width = max(len(d["name"]) for d in devices)
            cprint("\n   [bold]Device IDs:[/]")
            for d in devices:
                cprint(
                    f"     {esc(d['name'].ljust(name_width))}  [dim]{esc(d['id'])}[/]"
                )
    else:
        print_section_header(5, "Syncthing Status")
        cprint(f"   {esc(st_msg)}")


PROBLEM_KEYS = ("mismatched", "orphaned", "reusable")


def audit_ryujinx_index(profiles) -> None:
    """Check the active profile's Ryujinx save folders against Ryujinx's
    save index. Only the active profile is checked: the index is shared by
    the whole machine and is rebuilt for whichever profile is active."""
    active = next((p for p in profiles if p["active"]), None)
    if active is None:
        return
    for ryujinx_dir in ryujinx_config_dirs():
        problems = check_save_index(active["path"], ryujinx_dir)
        if any(problems[k] for k in PROBLEM_KEYS):
            print_warning(
                f"Ryujinx save index doesn't match profile '{active['name']}' ({ryujinx_dir}):"
            )
            for line in problems["mismatched"]:
                cprint(f"     [red]✘ {esc(line)}[/]")
            if problems["orphaned"]:
                cprint(
                    f"     [yellow]• Not in Ryujinx's save index (won't be loaded): {esc(', '.join(problems['orphaned']))}[/]"
                )
            if problems["reusable"]:
                cprint(
                    f"     [yellow]• Above Ryujinx's last issued save ID (a new save may reuse the number): {esc(', '.join(problems['reusable']))}[/]"
                )
            cprint(
                "     [dim]Usually caused by saves created on another machine or in another profile.[/]"
            )
            cprint(
                "     [dim]Fix: close Ryujinx and run 'emu-stitch ryujinx-reindex'.[/]"
            )
        for line in problems["duplicates"]:
            cprint(f"   [dim]• Ryujinx duplicate save: {esc(line)}[/]")


def cmd_ryujinx_reindex(args):
    """Rebuild Ryujinx's save index from the active profile's save folders."""
    auto_yes = getattr(args, "yes", False)
    emu_dir = args.dir or detect_emulation_dir()
    active_link = os.path.join(emu_dir, "saves")
    print_banner()
    console.rule("[bold]Rebuild Ryujinx Save Index[/]")

    if not os.path.islink(active_link):
        print_error("No active save profile yet. Run 'emu-stitch switch' first.")
        sys.exit(1)
    profile_dir = os.path.realpath(active_link)
    cprint(f"Active profile: [cyan]{esc(os.path.basename(profile_dir))}[/]")

    ryujinx_dirs = ryujinx_config_dirs()
    if not ryujinx_dirs:
        print_warning("Ryujinx is not installed; nothing to do.")
        return
    if ryujinx_running():
        print_error(
            "Ryujinx is running. Close it first: it keeps the save index in memory and would overwrite the rebuilt one."
        )
        sys.exit(1)

    for ryujinx_dir in ryujinx_dirs:
        cprint(f"\n[bold]{esc(ryujinx_dir)}[/]")
        if os.path.realpath(os.path.join(ryujinx_dir, INDEX_SAVE)) != os.path.realpath(
            os.path.join(profile_dir, PROFILE_INDEX)
        ):
            print_warning(
                "Ryujinx's save index isn't routed into this profile yet. Run 'emu-stitch switch' first. Skipping."
            )
            continue
        plan = plan_reindex(profile_dir, ryujinx_dir)
        if plan is None:
            print_warning(
                "No save index found (Ryujinx creates it on first launch). Skipping."
            )
            continue
        for note in plan.notes:
            cprint(f"  [yellow]•[/] {esc(note)}")
        if not plan.has_changes:
            print_success("Save index already matches this profile.")
            continue

        cprint("  Changes to Ryujinx's save index:")
        for change in plan.changes:
            cprint(f"    {esc(change)}")
        if not prompt_yes_no(
            "  Apply these changes? (the current index is backed up first)",
            default=True,
            auto_yes=auto_yes,
        ):
            print_warning("Skipped. Nothing was changed.")
            continue

        backup = apply_reindex(ryujinx_dir, plan)
        ensure_counter(
            os.path.join(profile_dir, PROFILE_INDEX),
            profile_dir,
            machine_range_base(ryujinx_dir),
        )
        print_success(f"Save index rebuilt. Previous index backed up to: {backup}")
        remaining = check_save_index(profile_dir, ryujinx_dir)
        if any(remaining[k] for k in PROBLEM_KEYS):
            print_warning(
                "Some save folders still can't be indexed; see the notes above."
            )

    cprint(
        "\nLaunch each affected game once and check it loads the progress you expect."
    )
    cprint(
        "To undo, close Ryujinx and copy the backup folder's contents over this profile's ryujinx/saveIndex folder."
    )


def main():
    parser = argparse.ArgumentParser(
        description="emu-stitch: Open-Source Multi-User Emulator Save Synchronizer"
    )
    parser.add_argument(
        "--dir",
        help="Emulation directory to use (default: ~/Emulation, EmuDeck's layout)",
    )
    parser.add_argument(
        "--version", action="version", version=f"emu-stitch {__version__}"
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Verbose logging and full tracebacks on errors",
    )

    subparsers = parser.add_subparsers(dest="command")

    parser_setup = subparsers.add_parser(
        "setup",
        help="Interactive configuration wizard for autostart & Syncthing services",
    )
    parser_setup.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="Non-interactive setup with default 'Yes' confirmations",
    )
    parser_setup.set_defaults(func=cmd_setup)

    parser_switch = subparsers.add_parser(
        "switch", help="Run active profile switch and emulator link check"
    )
    parser_switch.set_defaults(func=cmd_switch)

    parser_audit = subparsers.add_parser(
        "audit", help="Audit system paths, mount flags, and services"
    )
    parser_audit.set_defaults(func=cmd_audit)

    parser_pair = subparsers.add_parser(
        "pair", help="Pair with a remote machine using its Device ID"
    )
    parser_pair.add_argument(
        "device_id",
        help="The Syncthing Device ID of the remote machine (8 groups of 7 characters, e.g. XXXXXXX-XXXXXXX-...)",
    )
    parser_pair.add_argument(
        "--auto-accept",
        action="store_true",
        help="Also let this device create new synced folders here without asking (only for machines you fully control)",
    )
    parser_pair.set_defaults(func=cmd_pair)

    parser_sync = subparsers.add_parser(
        "sync",
        help="Choose whether a save profile is synced to your other machines via Syncthing",
    )
    parser_sync.add_argument(
        "profile", help="Profile name, as shown by 'emu-stitch audit'"
    )
    parser_sync.add_argument(
        "state",
        choices=["on", "off"],
        help="on: share this profile's folder with paired devices; off: stop sharing it (save files are untouched)",
    )
    parser_sync.set_defaults(func=cmd_sync)

    parser_reindex = subparsers.add_parser(
        "ryujinx-reindex",
        help="Repair tool: rebuild the active profile's Ryujinx save index from its save folders (for issues shown by audit)",
    )
    parser_reindex.add_argument(
        "-y", "--yes", action="store_true", help="Apply without asking for confirmation"
    )
    parser_reindex.set_defaults(func=cmd_ryujinx_reindex)

    parser_unpair = subparsers.add_parser(
        "unpair", help="Remove a previously paired remote machine using its Device ID"
    )
    parser_unpair.add_argument(
        "device_id",
        help="The Syncthing Device ID of the remote machine (8 groups of 7 characters, e.g. XXXXXXX-XXXXXXX-...)",
    )
    parser_unpair.set_defaults(func=cmd_unpair)

    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.WARNING,
        format="%(levelname)s: %(message)s",
    )

    if not args.command:
        print_banner()
        func = cmd_switch
    else:
        func = args.func

    try:
        func(args)
    except KeyboardInterrupt:
        print_warning("Interrupted.")
        sys.exit(130)
    except Exception as e:
        if args.debug:
            raise
        print_error(f"{e} (re-run with --debug for details)")
        sys.exit(1)


if __name__ == "__main__":
    main()
