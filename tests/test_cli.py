"""Tests for emu_stitch.cli: argument dispatch and top-level error handling."""

import os
import sys

import pytest

import emu_stitch.cli as cli_mod


def test_cli_version_flag_prints_version_and_exits_cleanly(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["emu-stitch", "--version"])

    with pytest.raises(SystemExit) as exc_info:
        cli_mod.main()

    assert exc_info.value.code == 0
    out = capsys.readouterr().out
    assert "emu-stitch" in out


def test_main_reports_unexpected_errors_cleanly_instead_of_crashing(
    monkeypatch, capsys
):
    """An unexpected exception from a command handler must produce a clean
    error message and exit(1), not a raw traceback to the end user."""
    monkeypatch.setattr(sys, "argv", ["emu-stitch", "switch"])
    monkeypatch.setattr(cli_mod, "detect_emulation_dir", lambda: "/tmp/does-not-matter")

    def boom(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(cli_mod, "run_switch", boom)

    with pytest.raises(SystemExit) as exc_info:
        cli_mod.main()

    assert exc_info.value.code == 1
    captured = capsys.readouterr()
    assert "boom" in captured.err


def test_main_reports_keyboard_interrupt_cleanly(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["emu-stitch", "switch"])
    monkeypatch.setattr(cli_mod, "detect_emulation_dir", lambda: "/tmp/does-not-matter")

    def interrupt(*a, **k):
        raise KeyboardInterrupt()

    monkeypatch.setattr(cli_mod, "run_switch", interrupt)

    with pytest.raises(SystemExit) as exc_info:
        cli_mod.main()

    assert exc_info.value.code == 130


def test_cli_switch_passes_dir_flag_through_to_run_switch(monkeypatch):
    monkeypatch.setattr(
        sys, "argv", ["emu-stitch", "--dir", "/custom/Emulation", "switch"]
    )
    calls = []
    monkeypatch.setattr(
        cli_mod,
        "run_switch",
        lambda emu_dir: (
            calls.append(emu_dir) or ("Alice", "/custom/Emulation/saves_by_user/Alice")
        ),
    )

    cli_mod.main()

    assert calls == ["/custom/Emulation"]


def test_cli_no_command_defaults_to_switch(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["emu-stitch"])
    monkeypatch.setattr(cli_mod, "detect_emulation_dir", lambda: "/detected/Emulation")
    calls = []
    monkeypatch.setattr(
        cli_mod,
        "run_switch",
        lambda emu_dir: (
            calls.append(emu_dir)
            or ("Alice", "/detected/Emulation/saves_by_user/Alice")
        ),
    )

    cli_mod.main()

    assert calls == ["/detected/Emulation"]


VALID_DEVICE_ID = "MFZWI3D-BONSGYC-YLTMK4F-WMZ7IPP-NEEQAIZ-G7JXVJZ-IWNJI4D-YAHOMQ2"


def test_cli_pair_dispatches_device_id_to_auto_pair_device(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["emu-stitch", "pair", VALID_DEVICE_ID])
    calls = []
    monkeypatch.setattr(
        cli_mod,
        "auto_pair_device",
        lambda device_id, auto_accept=False: (
            calls.append((device_id, auto_accept)) or (True, "paired!")
        ),
    )

    cli_mod.main()

    assert calls == [(VALID_DEVICE_ID, False)]
    assert "paired!" in capsys.readouterr().out


def test_cli_pair_normalizes_lowercase_device_id(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["emu-stitch", "pair", VALID_DEVICE_ID.lower()])
    calls = []
    monkeypatch.setattr(
        cli_mod,
        "auto_pair_device",
        lambda device_id, auto_accept=False: calls.append(device_id) or (True, "ok"),
    )

    cli_mod.main()

    assert calls == [VALID_DEVICE_ID]


def test_cli_pair_auto_accept_is_opt_in_and_warns(monkeypatch, capsys):
    monkeypatch.setattr(
        sys, "argv", ["emu-stitch", "pair", "--auto-accept", VALID_DEVICE_ID]
    )
    calls = []
    monkeypatch.setattr(
        cli_mod,
        "auto_pair_device",
        lambda device_id, auto_accept=False: calls.append(auto_accept) or (True, "ok"),
    )

    cli_mod.main()

    assert calls == [True]
    assert "without asking" in capsys.readouterr().out


def test_cli_pair_reports_failure_without_raising(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["emu-stitch", "pair", VALID_DEVICE_ID])
    monkeypatch.setattr(
        cli_mod,
        "auto_pair_device",
        lambda device_id, auto_accept=False: (False, "not found"),
    )

    cli_mod.main()

    assert "not found" in capsys.readouterr().out


def test_cli_pair_rejects_malformed_device_id_without_calling_api(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["emu-stitch", "pair", "not-a-real-device-id"])

    def fail_pair(*a, **k):
        raise AssertionError(
            "auto_pair_device should not be called for a malformed device ID"
        )

    monkeypatch.setattr(cli_mod, "auto_pair_device", fail_pair)

    cli_mod.main()

    assert "Invalid Device ID" in capsys.readouterr().out


def test_cli_unpair_dispatches_device_id_to_remove_paired_device(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["emu-stitch", "unpair", VALID_DEVICE_ID])
    calls = []
    monkeypatch.setattr(
        cli_mod,
        "remove_paired_device",
        lambda device_id: calls.append(device_id) or (True, "unpaired!"),
    )

    cli_mod.main()

    assert calls == [VALID_DEVICE_ID]
    assert "unpaired!" in capsys.readouterr().out


def test_cli_unpair_reports_failure_without_raising(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["emu-stitch", "unpair", VALID_DEVICE_ID])
    monkeypatch.setattr(
        cli_mod, "remove_paired_device", lambda device_id: (False, "not paired")
    )

    cli_mod.main()

    assert "not paired" in capsys.readouterr().out


def test_cli_unpair_rejects_malformed_device_id_without_calling_api(
    monkeypatch, capsys
):
    monkeypatch.setattr(sys, "argv", ["emu-stitch", "unpair", "not-a-real-device-id"])

    def fail_unpair(*a, **k):
        raise AssertionError(
            "remove_paired_device should not be called for a malformed device ID"
        )

    monkeypatch.setattr(cli_mod, "remove_paired_device", fail_unpair)

    cli_mod.main()

    assert "Invalid Device ID" in capsys.readouterr().out


def test_cli_audit_prints_full_paired_device_id(tmp_path, monkeypatch, capsys):
    """The paired-device ID must be shown in full: it's needed to verify or
    re-pair a device, and a truncated ID is useless for that."""
    full_device_id = "GRCJWQE-FENHH3D-YLTMK4F-WMZ7IPP-NEEQAIZ-G7JXVJZ-IWNJI4D-YAHOMQ2"
    emu_dir = tmp_path / "Emulation"
    emu_dir.mkdir()

    monkeypatch.setattr(sys, "argv", ["emu-stitch", "audit"])
    monkeypatch.setattr(cli_mod, "detect_emulation_dir", lambda: str(emu_dir))
    monkeypatch.setattr(
        cli_mod, "audit_mount_permissions", lambda d: (False, "/home", "ok")
    )
    monkeypatch.setattr(cli_mod, "detect_active_steam_user", lambda: ("123", "Alice"))
    monkeypatch.setattr(
        cli_mod, "detect_installed_emulators", lambda: {"ryujinx": False, "cemu": False}
    )
    monkeypatch.setattr(
        cli_mod, "get_profile_sync_status", lambda p: ("UNKNOWN", "n/a")
    )
    monkeypatch.setattr(cli_mod, "audit_emulator_saves", lambda p: [])
    monkeypatch.setattr(
        cli_mod, "ensure_syncthing_service", lambda enable=False: (True, "running")
    )
    monkeypatch.setattr(
        cli_mod, "get_syncthing_credentials", lambda: ("apikey", "SELF-ID")
    )
    monkeypatch.setattr(
        cli_mod,
        "get_paired_devices_status",
        lambda: [
            {
                "id": full_device_id,
                "name": "Device-GRCJWQE",
                "connected": False,
                "address": "offline",
            }
        ],
    )

    cli_mod.main()

    assert full_device_id in capsys.readouterr().out


def test_cli_audit_device_ids_are_explicitly_labeled_by_name(
    tmp_path, monkeypatch, capsys
):
    """Each device's full ID must be paired with its name explicitly (not
    left to positional/row-order inference), since IDs are too long to fit
    as a table column."""
    emu_dir = tmp_path / "Emulation"
    emu_dir.mkdir()

    monkeypatch.setattr(sys, "argv", ["emu-stitch", "audit"])
    monkeypatch.setattr(cli_mod, "detect_emulation_dir", lambda: str(emu_dir))
    monkeypatch.setattr(
        cli_mod, "audit_mount_permissions", lambda d: (False, "/home", "ok")
    )
    monkeypatch.setattr(cli_mod, "detect_active_steam_user", lambda: (None, None))
    monkeypatch.setattr(
        cli_mod, "detect_installed_emulators", lambda: {"ryujinx": False, "cemu": False}
    )
    monkeypatch.setattr(
        cli_mod, "get_profile_sync_status", lambda p: ("UNKNOWN", "n/a")
    )
    monkeypatch.setattr(cli_mod, "audit_emulator_saves", lambda p: [])
    monkeypatch.setattr(
        cli_mod, "ensure_syncthing_service", lambda enable=False: (True, "running")
    )
    monkeypatch.setattr(
        cli_mod, "get_syncthing_credentials", lambda: ("apikey", "SELF-ID")
    )
    monkeypatch.setattr(
        cli_mod,
        "get_paired_devices_status",
        lambda: [
            {
                "id": "AAAAAAA-AAAAAAA-AAAAAAA-AAAAAAA-AAAAAAA-AAAAAAA-AAAAAAA-AAAAAAA",
                "name": "alpha",
                "connected": True,
                "address": "10.0.0.1",
            },
            {
                "id": "BBBBBBB-BBBBBBB-BBBBBBB-BBBBBBB-BBBBBBB-BBBBBBB-BBBBBBB-BBBBBBB",
                "name": "beta",
                "connected": False,
                "address": "offline",
            },
        ],
    )

    cli_mod.main()

    out = capsys.readouterr().out
    assert "Device IDs:" in out

    legend = out.split("Device IDs:")[1]
    alpha_line = next(ln for ln in legend.splitlines() if "alpha" in ln)
    beta_line = next(ln for ln in legend.splitlines() if "beta" in ln)
    assert (
        "AAAAAAA-AAAAAAA-AAAAAAA-AAAAAAA-AAAAAAA-AAAAAAA-AAAAAAA-AAAAAAA" in alpha_line
    )
    assert (
        "BBBBBBB-BBBBBBB-BBBBBBB-BBBBBBB-BBBBBBB-BBBBBBB-BBBBBBB-BBBBBBB" in beta_line
    )
    assert "BBBBBBB" not in alpha_line
    assert "AAAAAAA" not in beta_line


def test_cli_audit_lists_all_profiles_with_per_profile_game_counts(
    tmp_path, monkeypatch, capsys
):
    """The Save Profiles section must list every known profile (not just the
    active one), marking which is active, with its own game counts —
    counts must come from that profile's own save data, not the active
    profile's."""
    emu_dir = tmp_path / "Emulation"
    emu_dir.mkdir()

    monkeypatch.setattr(sys, "argv", ["emu-stitch", "audit"])
    monkeypatch.setattr(cli_mod, "detect_emulation_dir", lambda: str(emu_dir))
    monkeypatch.setattr(
        cli_mod, "audit_mount_permissions", lambda d: (False, "/home", "ok")
    )
    monkeypatch.setattr(cli_mod, "detect_active_steam_user", lambda: ("123", "alice"))
    monkeypatch.setattr(
        cli_mod, "detect_installed_emulators", lambda: {"ryujinx": False, "cemu": False}
    )
    monkeypatch.setattr(
        cli_mod, "get_profile_sync_status", lambda p: ("UNKNOWN", "n/a")
    )
    monkeypatch.setattr(
        cli_mod, "ensure_syncthing_service", lambda enable=False: (False, "not running")
    )
    monkeypatch.setattr(
        cli_mod,
        "list_profiles",
        lambda emu_dir: [
            {
                "name": "alice",
                "path": "/profiles/alice",
                "active": True,
                "steamid3": "123",
            },
            {"name": "bob", "path": "/profiles/bob", "active": False, "steamid3": None},
        ],
    )

    def fake_audit_emulator_saves(path):
        if path == "/profiles/alice":
            return [
                {
                    "emulator": "Ryujinx (Switch)",
                    "name": "5 games tracked",
                    "details": "",
                    "count": 5,
                },
                {
                    "emulator": "Cemu (Wii U)",
                    "name": "1 game tracked",
                    "details": "",
                    "count": 1,
                },
            ]
        return [
            {
                "emulator": "Ryujinx (Switch)",
                "name": "2 games tracked",
                "details": "",
                "count": 2,
            }
        ]

    monkeypatch.setattr(cli_mod, "audit_emulator_saves", fake_audit_emulator_saves)

    cli_mod.main()

    out = capsys.readouterr().out
    assert "Save Profiles (2 known)" in out

    profiles_section = out.split("Save Profiles")[1].split("Detected System Emulators")[
        0
    ]
    lines = profiles_section.splitlines()

    alice_row = next(ln for ln in lines if "alice" in ln)
    assert "123" in alice_row  # steamid3
    assert "●" in alice_row  # active marker
    assert "5" in alice_row  # ryujinx count
    assert "1" in alice_row  # cemu count

    bob_row = next(ln for ln in lines if "bob" in ln)
    assert "●" not in bob_row  # not active
    assert "-" in bob_row  # no known steamid3
    assert "2" in bob_row  # ryujinx count
    assert "0" in bob_row  # cemu count


def _mock_audit_deps(monkeypatch, cli_mod, emu_dir, active_steamid, profiles):
    monkeypatch.setattr(cli_mod, "detect_emulation_dir", lambda: str(emu_dir))
    monkeypatch.setattr(
        cli_mod, "audit_mount_permissions", lambda d: (False, "/home", "ok")
    )
    monkeypatch.setattr(
        cli_mod, "detect_active_steam_user", lambda: (active_steamid, "alice")
    )
    monkeypatch.setattr(
        cli_mod, "detect_installed_emulators", lambda: {"ryujinx": False, "cemu": False}
    )
    monkeypatch.setattr(
        cli_mod, "get_profile_sync_status", lambda p: ("UNKNOWN", "n/a")
    )
    monkeypatch.setattr(
        cli_mod, "ensure_syncthing_service", lambda enable=False: (False, "not running")
    )
    monkeypatch.setattr(cli_mod, "list_profiles", lambda emu_dir: profiles)
    monkeypatch.setattr(cli_mod, "audit_emulator_saves", lambda path: [])
    monkeypatch.setattr(cli_mod, "shared_folder_ids", lambda: None)


def test_cli_audit_warns_when_steam_user_diverges_from_active_profile(
    tmp_path, monkeypatch, capsys
):
    """If Steam is logged in as a different user than the one emu-stitch last
    switched to (e.g. switch hasn't run yet since an account change), that
    must be surfaced as an actionable warning."""
    emu_dir = tmp_path / "Emulation"
    emu_dir.mkdir()
    monkeypatch.setattr(sys, "argv", ["emu-stitch", "audit"])
    _mock_audit_deps(
        monkeypatch,
        cli_mod,
        emu_dir,
        active_steamid="999",
        profiles=[
            {
                "name": "alice",
                "path": "/profiles/alice",
                "active": True,
                "steamid3": "123",
            }
        ],
    )

    cli_mod.main()

    out = capsys.readouterr().out
    assert "Steam is currently logged in as 'alice'" in out
    assert "isn't the active save profile" in out


def test_cli_audit_does_not_warn_when_steam_user_matches_active_profile(
    tmp_path, monkeypatch, capsys
):
    emu_dir = tmp_path / "Emulation"
    emu_dir.mkdir()
    monkeypatch.setattr(sys, "argv", ["emu-stitch", "audit"])
    _mock_audit_deps(
        monkeypatch,
        cli_mod,
        emu_dir,
        active_steamid="123",
        profiles=[
            {
                "name": "alice",
                "path": "/profiles/alice",
                "active": True,
                "steamid3": "123",
            }
        ],
    )

    cli_mod.main()

    out = capsys.readouterr().out
    assert "isn't the active save profile" not in out


def test_cli_audit_does_not_warn_when_steam_detection_fails(
    tmp_path, monkeypatch, capsys
):
    """A failed Steam-user detection (steamid3=None) must not be mistaken
    for a real divergence from the active profile."""
    emu_dir = tmp_path / "Emulation"
    emu_dir.mkdir()
    monkeypatch.setattr(sys, "argv", ["emu-stitch", "audit"])
    _mock_audit_deps(
        monkeypatch,
        cli_mod,
        emu_dir,
        active_steamid=None,
        profiles=[
            {
                "name": "Default_User",
                "path": "/profiles/default",
                "active": True,
                "steamid3": None,
            }
        ],
    )

    cli_mod.main()

    out = capsys.readouterr().out
    assert "isn't the active save profile" not in out


def test_cli_audit_omits_steamid_note_for_unmapped_profile(
    tmp_path, monkeypatch, capsys
):
    """A profile with no user_map.json entry (steamid3=None) must not print
    a bogus 'ID3: None' note."""
    emu_dir = tmp_path / "Emulation"
    emu_dir.mkdir()

    monkeypatch.setattr(sys, "argv", ["emu-stitch", "audit"])
    monkeypatch.setattr(cli_mod, "detect_emulation_dir", lambda: str(emu_dir))
    monkeypatch.setattr(
        cli_mod, "audit_mount_permissions", lambda d: (False, "/home", "ok")
    )
    monkeypatch.setattr(cli_mod, "detect_active_steam_user", lambda: ("123", "alice"))
    monkeypatch.setattr(
        cli_mod, "detect_installed_emulators", lambda: {"ryujinx": False, "cemu": False}
    )
    monkeypatch.setattr(
        cli_mod, "get_profile_sync_status", lambda p: ("UNKNOWN", "n/a")
    )
    monkeypatch.setattr(
        cli_mod, "ensure_syncthing_service", lambda enable=False: (False, "not running")
    )
    monkeypatch.setattr(cli_mod, "audit_emulator_saves", lambda path: [])
    monkeypatch.setattr(
        cli_mod,
        "list_profiles",
        lambda emu_dir: [
            {"name": "bob", "path": "/profiles/bob", "active": False, "steamid3": None}
        ],
    )

    cli_mod.main()

    out = capsys.readouterr().out
    assert "ID3: None" not in out
    assert "bob" in out


class TestPromptYesNo:
    def test_auto_yes_skips_prompt_entirely(self, monkeypatch):
        def fail_input(*a, **k):
            raise AssertionError("input() should not be called when auto_yes=True")

        monkeypatch.setattr("builtins.input", fail_input)

        assert cli_mod.prompt_yes_no("Proceed?", auto_yes=True) is True

    def test_empty_input_returns_default(self, monkeypatch):
        monkeypatch.setattr("builtins.input", lambda: "")

        assert cli_mod.prompt_yes_no("Proceed?", default=True) is True
        assert cli_mod.prompt_yes_no("Proceed?", default=False) is False

    def test_parses_yes_and_no_answers(self, monkeypatch):
        monkeypatch.setattr("builtins.input", lambda: "y")
        assert cli_mod.prompt_yes_no("Proceed?", default=False) is True

        monkeypatch.setattr("builtins.input", lambda: "n")
        assert cli_mod.prompt_yes_no("Proceed?", default=True) is False

    def test_keyboard_interrupt_returns_false(self, monkeypatch):
        def raise_interrupt():
            raise KeyboardInterrupt()

        monkeypatch.setattr("builtins.input", raise_interrupt)

        assert cli_mod.prompt_yes_no("Proceed?", default=True) is False


class TestPromptInt:
    def test_auto_yes_skips_prompt_entirely(self, monkeypatch):
        def fail_input(*a, **k):
            raise AssertionError("input() should not be called when auto_yes=True")

        monkeypatch.setattr("builtins.input", fail_input)

        assert cli_mod.prompt_int("How many?", default=3, auto_yes=True) == 3

    def test_empty_input_returns_default(self, monkeypatch):
        monkeypatch.setattr("builtins.input", lambda: "")

        assert cli_mod.prompt_int("How many?", default=3) == 3

    def test_parses_a_valid_number(self, monkeypatch):
        monkeypatch.setattr("builtins.input", lambda: "5")

        assert cli_mod.prompt_int("How many?", default=3) == 5

    def test_zero_is_a_valid_answer(self, monkeypatch):
        monkeypatch.setattr("builtins.input", lambda: "0")

        assert cli_mod.prompt_int("How many?", default=3) == 0

    def test_non_numeric_input_falls_back_to_default(self, monkeypatch):
        monkeypatch.setattr("builtins.input", lambda: "banana")

        assert cli_mod.prompt_int("How many?", default=3) == 3

    def test_negative_input_falls_back_to_default(self, monkeypatch):
        monkeypatch.setattr("builtins.input", lambda: "-1")

        assert cli_mod.prompt_int("How many?", default=3) == 3

    def test_keyboard_interrupt_returns_default(self, monkeypatch):
        def raise_interrupt():
            raise KeyboardInterrupt()

        monkeypatch.setattr("builtins.input", raise_interrupt)

        assert cli_mod.prompt_int("How many?", default=3) == 3


class TestSetupBackupRetention:
    def _mock_common_setup_deps(self, monkeypatch, tmp_path):
        monkeypatch.setattr(sys, "argv", ["emu-stitch", "setup", "-y"])
        monkeypatch.setattr(
            cli_mod, "detect_emulation_dir", lambda: str(tmp_path / "Emulation")
        )
        monkeypatch.setattr(
            cli_mod,
            "detect_installed_emulators",
            lambda: {"ryujinx": False, "cemu": False},
        )
        monkeypatch.setattr(cli_mod, "check_syncthing_installed", lambda: False)
        monkeypatch.setattr(cli_mod, "run_switch", lambda emu_dir: ("alice", "/path"))
        monkeypatch.setattr(
            cli_mod, "setup_systemd_watcher", lambda emu_dir: (True, "watching")
        )
        monkeypatch.setattr(cli_mod, "watcher_status", lambda emu_dir: "missing")

    def test_prompts_and_persists_default_on_first_run(
        self, tmp_path, monkeypatch, capsys
    ):
        fake_home = tmp_path / "home"
        fake_home.mkdir()
        monkeypatch.setattr(
            os.path, "expanduser", lambda p: p.replace("~", str(fake_home))
        )
        self._mock_common_setup_deps(monkeypatch, tmp_path)

        cli_mod.main()

        from emu_stitch.config import get_backup_retention, is_configured

        assert is_configured() is True
        assert get_backup_retention() == 3
        out = capsys.readouterr().out
        assert "Backup retention set to:" in out
        assert "3 (0 = keep forever)" in out

    def test_skips_prompt_and_keeps_existing_value_when_already_configured(
        self, tmp_path, monkeypatch, capsys
    ):
        fake_home = tmp_path / "home"
        fake_home.mkdir()
        monkeypatch.setattr(
            os.path, "expanduser", lambda p: p.replace("~", str(fake_home))
        )
        from emu_stitch.config import set_backup_retention

        set_backup_retention(7)

        self._mock_common_setup_deps(monkeypatch, tmp_path)

        cli_mod.main()

        from emu_stitch.config import get_backup_retention

        assert get_backup_retention() == 7
        out = capsys.readouterr().out
        assert "Backup retention:" in out
        assert "already configured" in out


class TestSetupWatcherConsent:
    def _run_setup(self, monkeypatch, tmp_path, answers):
        fake_home = tmp_path / "home"
        fake_home.mkdir()
        monkeypatch.setattr(
            os.path, "expanduser", lambda p: p.replace("~", str(fake_home))
        )
        monkeypatch.setattr(sys, "argv", ["emu-stitch", "setup"])
        monkeypatch.setattr(
            cli_mod, "detect_emulation_dir", lambda: str(tmp_path / "Emulation")
        )
        monkeypatch.setattr(
            cli_mod,
            "detect_installed_emulators",
            lambda: {"ryujinx": False, "cemu": False},
        )
        monkeypatch.setattr(cli_mod, "check_syncthing_installed", lambda: False)
        monkeypatch.setattr(cli_mod, "run_switch", lambda emu_dir: ("alice", "/path"))
        monkeypatch.setattr(cli_mod, "watcher_status", lambda emu_dir: "missing")
        calls = []
        monkeypatch.setattr(
            cli_mod,
            "setup_systemd_watcher",
            lambda emu_dir: calls.append(emu_dir) or (True, "watching"),
        )
        replies = iter(answers)
        monkeypatch.setattr("builtins.input", lambda *a: next(replies))
        cli_mod.main()
        return calls

    def test_declining_the_watcher_prompt_installs_nothing(self, tmp_path, monkeypatch):
        # autostart: n, watcher: n, retention: default, proceed: y
        calls = self._run_setup(monkeypatch, tmp_path, ["n", "n", "", "y"])
        assert calls == []

    def test_accepting_the_watcher_lists_it_and_installs_it(
        self, tmp_path, monkeypatch, capsys
    ):
        calls = self._run_setup(monkeypatch, tmp_path, ["n", "y", "", "y"])
        assert calls == [str(tmp_path / "Emulation")]
        assert "emu-stitch-watcher" in capsys.readouterr().out


def test_cli_audit_escapes_markup_in_device_and_profile_names(
    tmp_path, monkeypatch, capsys
):
    emu_dir = tmp_path / "Emulation"
    emu_dir.mkdir()
    monkeypatch.setattr(sys, "argv", ["emu-stitch", "audit"])
    monkeypatch.setattr(cli_mod, "detect_emulation_dir", lambda: str(emu_dir))
    monkeypatch.setattr(
        cli_mod, "audit_mount_permissions", lambda d: (False, "/home", "ok")
    )
    monkeypatch.setattr(cli_mod, "detect_active_steam_user", lambda: (None, None))
    monkeypatch.setattr(
        cli_mod, "detect_installed_emulators", lambda: {"ryujinx": False, "cemu": False}
    )
    monkeypatch.setattr(
        cli_mod, "get_profile_sync_status", lambda p: ("UNKNOWN", "n/a")
    )
    monkeypatch.setattr(cli_mod, "audit_emulator_saves", lambda p: [])
    monkeypatch.setattr(
        cli_mod,
        "list_profiles",
        lambda emu_dir: [
            {
                "name": "bad[/]profile",
                "path": str(emu_dir),
                "active": True,
                "steamid3": None,
            },
        ],
    )
    monkeypatch.setattr(
        cli_mod, "ensure_syncthing_service", lambda enable=False: (True, "running")
    )
    monkeypatch.setattr(
        cli_mod, "get_syncthing_credentials", lambda: ("apikey", "SELF-ID")
    )
    monkeypatch.setattr(
        cli_mod,
        "get_paired_devices_status",
        lambda: [
            {
                "id": "X",
                "name": "evil[/]name",
                "connected": False,
                "address": "[bold]offline",
            },
        ],
    )

    cli_mod.main()

    out = capsys.readouterr().out
    assert "evil[/]name" in out
    assert "bad[/]profile" in out


def test_main_debug_flag_reraises_with_traceback(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["emu-stitch", "--debug", "switch"])
    monkeypatch.setattr(cli_mod, "detect_emulation_dir", lambda: "/tmp/does-not-matter")

    def boom(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(cli_mod, "run_switch", boom)

    with pytest.raises(RuntimeError):
        cli_mod.main()


class TestRyujinxReindexCommand:
    def _setup(self, tmp_path, monkeypatch, running=False):
        fake_home = tmp_path / "home"
        fake_home.mkdir()
        monkeypatch.setattr(
            os.path, "expanduser", lambda p: p.replace("~", str(fake_home))
        )
        emu_dir = tmp_path / "Emulation"
        profile = emu_dir / "saves_by_user" / "alice"
        (profile / "ryujinx" / "saveIndex").mkdir(parents=True)
        os.symlink(str(profile), str(emu_dir / "saves"))
        ryujinx_dir = tmp_path / "Ryujinx"
        (ryujinx_dir / "bis" / "system" / "save").mkdir(parents=True)
        os.symlink(
            str(profile / "ryujinx" / "saveIndex"),
            str(ryujinx_dir / "bis" / "system" / "save" / "8000000000000000"),
        )
        self.ryujinx_dir = str(ryujinx_dir)
        monkeypatch.setattr(cli_mod, "detect_emulation_dir", lambda: str(emu_dir))
        monkeypatch.setattr(cli_mod, "ryujinx_config_dirs", lambda: [self.ryujinx_dir])
        monkeypatch.setattr(cli_mod, "ryujinx_running", lambda: running)
        monkeypatch.setattr(cli_mod, "ensure_counter", lambda *a: None)
        applied = []
        monkeypatch.setattr(
            cli_mod,
            "apply_reindex",
            lambda d, plan: applied.append(d) or "/fake/backup",
        )
        return applied

    def test_refuses_while_ryujinx_is_running(self, tmp_path, monkeypatch, capsys):
        applied = self._setup(tmp_path, monkeypatch, running=True)
        monkeypatch.setattr(sys, "argv", ["emu-stitch", "ryujinx-reindex", "-y"])

        with pytest.raises(SystemExit) as exc_info:
            cli_mod.main()

        assert exc_info.value.code == 1
        assert applied == []
        assert "Close it first" in capsys.readouterr().err

    def test_applies_plan_and_reports_backup(self, tmp_path, monkeypatch, capsys):
        from emu_stitch.ryujinx import ReindexPlan

        applied = self._setup(tmp_path, monkeypatch)
        monkeypatch.setattr(
            cli_mod, "plan_reindex", lambda *a: ReindexPlan([], changes=["x: add"])
        )
        monkeypatch.setattr(
            cli_mod,
            "check_save_index",
            lambda *a: {
                "mismatched": [],
                "orphaned": [],
                "reusable": [],
                "duplicates": [],
            },
        )
        monkeypatch.setattr(sys, "argv", ["emu-stitch", "ryujinx-reindex", "-y"])

        cli_mod.main()

        assert applied == [self.ryujinx_dir]
        assert "/fake/backup" in capsys.readouterr().out

    def test_skips_an_index_not_yet_routed_into_the_profile(
        self, tmp_path, monkeypatch, capsys
    ):
        applied = self._setup(tmp_path, monkeypatch)
        link = os.path.join(
            self.ryujinx_dir, "bis", "system", "save", "8000000000000000"
        )
        os.unlink(link)
        os.mkdir(link)
        monkeypatch.setattr(sys, "argv", ["emu-stitch", "ryujinx-reindex", "-y"])

        cli_mod.main()

        assert applied == []
        assert "Run 'emu-stitch switch' first" in capsys.readouterr().out


def test_reindex_does_not_warn_about_unused_duplicates(tmp_path, monkeypatch, capsys):
    """Leftover duplicate folders are expected after a rebuild and must not
    trigger the "can't be indexed" warning."""
    from emu_stitch.ryujinx import ReindexPlan

    TestRyujinxReindexCommand()._setup(tmp_path, monkeypatch)
    monkeypatch.setattr(
        cli_mod, "plan_reindex", lambda *a: ReindexPlan([], changes=["x: add"])
    )
    monkeypatch.setattr(
        cli_mod,
        "check_save_index",
        lambda *a: {
            "mismatched": [],
            "orphaned": [],
            "reusable": [],
            "duplicates": ["0003 is unused"],
        },
    )
    monkeypatch.setattr(sys, "argv", ["emu-stitch", "ryujinx-reindex", "-y"])

    cli_mod.main()

    assert "can't be indexed" not in capsys.readouterr().out


class TestSyncCommand:
    def _run(self, monkeypatch, tmp_path, *argv, unshare_ok=True):
        monkeypatch.setattr(sys, "argv", ["emu-stitch", "sync", *argv])
        monkeypatch.setattr(cli_mod, "detect_emulation_dir", lambda: str(tmp_path))
        monkeypatch.setattr(
            cli_mod,
            "list_profiles",
            lambda emu_dir: [
                {
                    "name": "alice",
                    "path": "/profiles/alice",
                    "active": True,
                    "steamid3": "1",
                },
                {
                    "name": "Bob",
                    "path": "/profiles/Bob",
                    "active": False,
                    "steamid3": None,
                },
            ],
        )
        calls = []
        monkeypatch.setattr(
            cli_mod,
            "share_profile_folder",
            lambda name, path: (
                calls.append(("share", name, path))
                or (True, "shared with 1 paired device(s)")
            ),
        )
        monkeypatch.setattr(
            cli_mod,
            "unshare_profile_folder",
            lambda name: (
                calls.append(("unshare", name))
                or (
                    (True, "Stopped sharing")
                    if unshare_ok
                    else (False, "Could not reach Syncthing")
                )
            ),
        )
        monkeypatch.setattr(
            cli_mod,
            "unshare_opted_out_profiles",
            lambda: (
                calls.append(("converge",))
                or ["Stopped sharing 'emustitch-carol' with 1 device(s)"]
            ),
        )
        cli_mod.main()
        return calls

    def test_on_opts_in_and_shares_the_profile_folder(
        self, tmp_path, monkeypatch, capsys
    ):
        from emu_stitch.config import get_synced_profiles

        calls = self._run(monkeypatch, tmp_path, "Bob", "on")
        assert calls == [("share", "Bob", "/profiles/Bob"), ("converge",)]
        assert get_synced_profiles() == ["Bob"]
        assert "emustitch-bob" in capsys.readouterr().out

    def test_off_opts_out_and_unshares(self, tmp_path, monkeypatch, capsys):
        from emu_stitch.config import get_synced_profiles, set_profile_synced

        set_profile_synced("alice", True)
        set_profile_synced("Bob", True)
        calls = self._run(monkeypatch, tmp_path, "Bob", "off")
        assert calls == [("unshare", "Bob"), ("converge",)]
        assert get_synced_profiles() == ["alice"]
        out = capsys.readouterr().out
        assert "untouched" in out
        assert "emustitch-carol" in out  # earlier failed opt-outs converge too

    def test_off_fails_loudly_when_unshare_fails(self, tmp_path, monkeypatch, capsys):
        from emu_stitch.config import get_synced_profiles, set_profile_synced

        set_profile_synced("Bob", True)
        with pytest.raises(SystemExit) as exc:
            self._run(monkeypatch, tmp_path, "Bob", "off", unshare_ok=False)
        assert exc.value.code == 1
        assert (
            get_synced_profiles() == []
        )  # still opted out; switch retries the unshare
        out = capsys.readouterr()
        assert "no longer synced" not in out.out
        assert "still shared" in out.err and "Could not reach Syncthing" in out.err

    def test_profile_name_matches_case_insensitively(self, tmp_path, monkeypatch):
        from emu_stitch.config import get_synced_profiles

        calls = self._run(monkeypatch, tmp_path, "bob", "on")
        assert calls[0] == ("share", "Bob", "/profiles/Bob")
        assert get_synced_profiles() == ["Bob"]

    def test_unknown_profile_exits_without_changes(self, tmp_path, monkeypatch, capsys):
        from emu_stitch.config import is_configured

        with pytest.raises(SystemExit):
            self._run(monkeypatch, tmp_path, "carol", "on")
        assert is_configured() is False
        assert "Known profiles: alice, Bob" in capsys.readouterr().err


def test_cli_audit_marks_synced_profiles(tmp_path, monkeypatch, capsys):
    from emu_stitch.config import set_profile_synced

    set_profile_synced("bob", True)
    monkeypatch.setattr(sys, "argv", ["emu-stitch", "audit"])
    _mock_audit_deps(
        monkeypatch,
        cli_mod,
        tmp_path,
        "1",
        [
            {
                "name": "alice",
                "path": "/profiles/alice",
                "active": True,
                "steamid3": "1",
            },
            {"name": "bob", "path": "/profiles/bob", "active": False, "steamid3": None},
        ],
    )

    cli_mod.main()

    lines = capsys.readouterr().out.split("Save Profiles")[1].splitlines()
    assert "SYNCED" in next(ln for ln in lines if "NAME" in ln)
    assert "✔" not in next(ln for ln in lines if "alice" in ln)
    assert "✔" in next(ln for ln in lines if "bob" in ln)


def test_cli_audit_flags_opted_out_profiles_still_shared_in_syncthing(
    tmp_path, monkeypatch, capsys
):
    from emu_stitch.config import set_profile_synced

    set_profile_synced("Bob", True)
    set_profile_synced("alice", False)
    monkeypatch.setattr(sys, "argv", ["emu-stitch", "audit"])
    _mock_audit_deps(
        monkeypatch,
        cli_mod,
        tmp_path,
        "1",
        [
            {
                "name": "alice",
                "path": "/profiles/alice",
                "active": True,
                "steamid3": "1",
            },
            {"name": "bob", "path": "/profiles/bob", "active": False, "steamid3": None},
            {
                "name": "carol",
                "path": "/profiles/carol",
                "active": False,
                "steamid3": None,
            },
        ],
    )
    monkeypatch.setattr(
        cli_mod, "shared_folder_ids", lambda: {"emustitch-alice", "emustitch-bob"}
    )

    cli_mod.main()

    lines = capsys.readouterr().out.split("Save Profiles")[1].splitlines()
    assert "still shared" in next(ln for ln in lines if "alice" in ln)
    assert "✔" in next(ln for ln in lines if "bob" in ln)  # case-insensitive match
    carol = next(ln for ln in lines if "carol" in ln)
    assert "✔" not in carol and "still shared" not in carol


def test_cli_setup_opts_in_only_the_current_profile(tmp_path, monkeypatch):
    from emu_stitch.config import get_synced_profiles

    monkeypatch.setattr(sys, "argv", ["emu-stitch", "setup", "-y"])
    monkeypatch.setattr(
        cli_mod, "detect_emulation_dir", lambda: str(tmp_path / "Emulation")
    )
    monkeypatch.setattr(
        cli_mod, "detect_installed_emulators", lambda: {"ryujinx": False, "cemu": False}
    )
    monkeypatch.setattr(cli_mod, "check_syncthing_installed", lambda: True)
    monkeypatch.setattr(
        cli_mod, "ensure_syncthing_service", lambda enable=False: (True, "running")
    )
    monkeypatch.setattr(cli_mod, "run_switch", lambda emu_dir: ("alice", "/path"))
    monkeypatch.setattr(
        cli_mod, "setup_systemd_watcher", lambda emu_dir: (True, "watching")
    )
    monkeypatch.setattr(cli_mod, "watcher_status", lambda emu_dir: "current")
    shared = []
    monkeypatch.setattr(
        cli_mod,
        "share_profile_folder",
        lambda name, path: shared.append(name) or (True, "ok"),
    )

    cli_mod.main()

    assert get_synced_profiles() == ["alice"]
    assert shared == ["alice"]


def test_cli_setup_syncthingy_only_skips_systemd_step(tmp_path, monkeypatch, capsys):
    import emu_stitch.syncthing as st_mod

    monkeypatch.setattr(sys, "argv", ["emu-stitch", "setup", "-y"])
    monkeypatch.setattr(
        cli_mod, "detect_emulation_dir", lambda: str(tmp_path / "Emulation")
    )
    monkeypatch.setattr(
        cli_mod, "detect_installed_emulators", lambda: {"ryujinx": False, "cemu": False}
    )
    monkeypatch.setattr(st_mod.shutil, "which", lambda name: None)
    monkeypatch.setattr(
        st_mod,
        "is_flatpak_installed",
        lambda app_id: app_id == st_mod.SYNCTHINGY_FLATPAK,
    )
    systemctl = []
    monkeypatch.setattr(
        st_mod.subprocess, "run", lambda cmd, **k: systemctl.append(cmd)
    )
    monkeypatch.setattr(cli_mod, "run_switch", lambda emu_dir: ("alice", "/path"))
    monkeypatch.setattr(
        cli_mod, "setup_systemd_watcher", lambda emu_dir: (True, "watching")
    )
    monkeypatch.setattr(cli_mod, "watcher_status", lambda emu_dir: "current")
    monkeypatch.setattr(
        cli_mod, "share_profile_folder", lambda name, path: (True, "ok")
    )

    cli_mod.main()

    out = capsys.readouterr().out
    assert "managed by SyncThingy" in out
    assert "syncthing.service" not in out
    assert not [c for c in systemctl if "enable" in c]
