"""Tests for emu_stitch.switcher: profile migration, atomic symlink swap, idempotency."""

import json
import os

import pytest

import emu_stitch.switcher as switcher_mod
from emu_stitch.switcher import run_switch


@pytest.fixture
def fake_steam_user(monkeypatch):
    """Patch detect_active_steam_user to return a fixed, known user."""
    monkeypatch.setattr(
        switcher_mod, "detect_active_steam_user", lambda: ("123", "TestUser")
    )
    # Avoid touching real emulator config directories during tests.
    monkeypatch.setattr(switcher_mod, "configure_all_emulators", lambda *a, **k: None)


def test_run_switch_creates_profile_and_symlink(tmp_path, fake_steam_user):
    emu_dir = tmp_path / "Emulation"
    emu_dir.mkdir()

    profile_name, real_target = run_switch(str(emu_dir))

    assert profile_name == "TestUser"
    active_link = emu_dir / "saves"
    assert active_link.is_symlink()
    assert os.path.realpath(str(active_link)) == real_target
    assert os.path.isdir(real_target)


def test_run_switch_migrates_existing_real_saves_dir(tmp_path, fake_steam_user):
    emu_dir = tmp_path / "Emulation"
    emu_dir.mkdir()
    saves_dir = emu_dir / "saves"
    saves_dir.mkdir()
    (saves_dir / "existing_save.srm").write_text("important save data")

    profile_name, real_target = run_switch(str(emu_dir))

    migrated_file = os.path.join(real_target, "existing_save.srm")
    assert os.path.exists(migrated_file)
    assert open(migrated_file).read() == "important save data"


def test_run_switch_is_idempotent(tmp_path, fake_steam_user):
    emu_dir = tmp_path / "Emulation"
    emu_dir.mkdir()

    profile_name_1, target_1 = run_switch(str(emu_dir))
    profile_name_2, target_2 = run_switch(str(emu_dir))

    assert profile_name_1 == profile_name_2
    assert target_1 == target_2
    active_link = emu_dir / "saves"
    assert active_link.is_symlink()


def test_run_switch_persists_user_map(tmp_path, fake_steam_user):
    emu_dir = tmp_path / "Emulation"
    emu_dir.mkdir()

    run_switch(str(emu_dir))

    map_file = emu_dir / "saves_by_user" / "user_map.json"
    assert map_file.exists()
    user_map = json.loads(map_file.read_text())
    assert user_map["123"] == "TestUser"


def test_user_map_write_does_not_corrupt_existing_file_on_failure(
    tmp_path, fake_steam_user, monkeypatch
):
    """If the final rename step fails, the on-disk map must remain the
    last-known-good JSON, never a partial/corrupted write."""
    emu_dir = tmp_path / "Emulation"
    emu_dir.mkdir()
    saves_base = emu_dir / "saves_by_user"
    saves_base.mkdir()
    map_file = saves_base / "user_map.json"
    map_file.write_text(json.dumps({"999": "OldUser"}, indent=2))

    monkeypatch.setattr(
        switcher_mod.os,
        "replace",
        lambda *a, **k: (_ for _ in ()).throw(OSError("simulated failure")),
    )

    with pytest.raises(OSError):
        run_switch(str(emu_dir))

    assert json.loads(map_file.read_text()) == {"999": "OldUser"}


def test_run_switch_leaves_no_leftover_tmp_symlink(tmp_path, fake_steam_user):
    emu_dir = tmp_path / "Emulation"
    emu_dir.mkdir()

    run_switch(str(emu_dir))

    entries = os.listdir(str(emu_dir))
    tmp_leftovers = [e for e in entries if ".tmp-" in e]
    assert tmp_leftovers == []


def test_run_switch_prunes_old_backups_beyond_configured_retention(
    tmp_path, fake_steam_user, monkeypatch
):
    import emu_stitch.config as config_mod

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setattr(os.path, "expanduser", lambda p: p.replace("~", str(fake_home)))
    config_mod.set_backup_retention(2)

    emu_dir = tmp_path / "Emulation"
    emu_dir.mkdir()
    # Two pre-existing backups from earlier migrations into TestUser's profile.
    profile = emu_dir / "saves_by_user" / "TestUser"
    for name in ("saves.bak-20260101-000000", "saves.bak-20260102-000000"):
        (emu_dir / name).mkdir()
        (emu_dir / name / ".emu-stitch-merged").write_text(str(profile) + "\n")
    saves_dir = emu_dir / "saves"
    saves_dir.mkdir()
    (saves_dir / "existing.srm").write_text("data")

    run_switch(str(emu_dir))

    backups = sorted(
        p.name for p in emu_dir.iterdir() if p.name.startswith("saves.bak-")
    )
    assert len(backups) == 2
    assert "saves.bak-20260101-000000" not in backups
    assert "saves.bak-20260102-000000" in backups


def test_run_switch_migration_leaves_backup_not_deletes(tmp_path, fake_steam_user):
    """Original saves dir must be renamed to a backup, never deleted."""
    emu_dir = tmp_path / "Emulation"
    emu_dir.mkdir()
    saves_dir = emu_dir / "saves"
    saves_dir.mkdir()
    (saves_dir / "precious.srm").write_text("very important save")

    run_switch(str(emu_dir))

    # The original 'saves' real directory must no longer exist at the original path
    assert not saves_dir.exists() or (saves_dir.exists() and saves_dir.is_symlink())

    # A timestamped backup must exist
    backups = [p for p in emu_dir.iterdir() if p.name.startswith("saves.bak-")]
    assert len(backups) == 1
    assert (backups[0] / "precious.srm").read_text() == "very important save"


def test_run_switch_recognizes_correct_relative_symlink(
    tmp_path, fake_steam_user, monkeypatch
):
    """A relative `saves` symlink must be resolved relative to its own
    directory, not the process CWD, when deciding whether it already points
    at the right profile."""
    emu_dir = tmp_path / "Emulation"
    emu_dir.mkdir()
    saves_base = emu_dir / "saves_by_user"
    saves_base.mkdir()
    target_dir = saves_base / "TestUser"
    target_dir.mkdir()

    active_link = emu_dir / "saves"
    relative_target = os.path.join("saves_by_user", "TestUser")
    os.symlink(relative_target, str(active_link))

    # Run from an unrelated CWD so a CWD-relative abspath computation would
    # incorrectly conclude the symlink points elsewhere.
    monkeypatch.chdir(tmp_path)

    run_switch(str(emu_dir))

    assert os.readlink(str(active_link)) == relative_target


def test_setup_systemd_watcher_creates_unit_files(tmp_path, monkeypatch):
    import subprocess

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setattr(os.path, "expanduser", lambda p: p.replace("~", str(fake_home)))
    monkeypatch.setattr(
        subprocess, "run", lambda *a, **k: subprocess.CompletedProcess([], 0, "", "")
    )

    from emu_stitch.switcher import setup_systemd_watcher

    ok, msg = setup_systemd_watcher("/home/deck/Emulation")

    assert ok is True
    path_file = fake_home / ".config" / "systemd" / "user" / "emu-stitch-watcher.path"
    service_file = (
        fake_home / ".config" / "systemd" / "user" / "emu-stitch-watcher.service"
    )

    assert path_file.exists()
    assert service_file.exists()
    assert "loginusers.vdf" in path_file.read_text()
    assert "emu-stitch --dir /home/deck/Emulation switch" in service_file.read_text()
    assert (
        "PathChanged=/home/deck/Emulation/saves/ryujinx/saves" in path_file.read_text()
    )
    assert (
        "PathChanged=/home/deck/Emulation/saves/ryujinx/saveIndex/0"
        in path_file.read_text()
    )


def test_setup_systemd_watcher_survives_a_hung_systemctl(tmp_path, monkeypatch):
    """A hung `systemctl` call must not hang the CLI forever, and must be
    reported as a clean failure rather than an unhandled exception."""
    import subprocess

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setattr(os.path, "expanduser", lambda p: p.replace("~", str(fake_home)))

    captured = {}

    def fake_run(cmd, capture_output=False, text=False, timeout=None):
        captured["timeout"] = timeout
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=timeout or 0)

    monkeypatch.setattr(subprocess, "run", fake_run)

    from emu_stitch.switcher import setup_systemd_watcher

    ok, msg = setup_systemd_watcher("/home/deck/Emulation")

    assert ok is False
    assert captured["timeout"] is not None


class TestListProfiles:
    def test_lists_all_profile_directories_and_marks_active_one(
        self, tmp_path, fake_steam_user
    ):
        emu_dir = tmp_path / "Emulation"
        emu_dir.mkdir()

        run_switch(str(emu_dir))  # creates the "TestUser" profile and activates it
        saves_base = emu_dir / "saves_by_user"
        (saves_base / "bob").mkdir()

        from emu_stitch.switcher import list_profiles

        profiles = list_profiles(str(emu_dir))

        names = {p["name"]: p["active"] for p in profiles}
        assert names == {"TestUser": True, "bob": False}

    def test_includes_steamid3_from_user_map_and_none_when_unmapped(
        self, tmp_path, fake_steam_user
    ):
        emu_dir = tmp_path / "Emulation"
        emu_dir.mkdir()

        run_switch(str(emu_dir))  # maps steamid "123" -> "TestUser" in user_map.json
        saves_base = emu_dir / "saves_by_user"
        (saves_base / "bob").mkdir()  # no user_map entry for bob

        from emu_stitch.switcher import list_profiles

        profiles = list_profiles(str(emu_dir))

        steamids = {p["name"]: p["steamid3"] for p in profiles}
        assert steamids == {"TestUser": "123", "bob": None}

    def test_ignores_user_map_json_and_other_files(self, tmp_path):
        emu_dir = tmp_path / "Emulation"
        saves_base = emu_dir / "saves_by_user"
        saves_base.mkdir(parents=True)
        (saves_base / "user_map.json").write_text("{}")
        (saves_base / "alice").mkdir()

        from emu_stitch.switcher import list_profiles

        profiles = list_profiles(str(emu_dir))

        assert [p["name"] for p in profiles] == ["alice"]

    def test_returns_empty_list_when_no_profiles_exist_yet(self, tmp_path):
        emu_dir = tmp_path / "Emulation"
        emu_dir.mkdir()

        from emu_stitch.switcher import list_profiles

        profiles = list_profiles(str(emu_dir))

        assert profiles == []


class TestProfileNameSafety:
    def test_user_map_values_are_resanitized_on_load(self, tmp_path):
        map_file = tmp_path / "user_map.json"
        map_file.write_text(json.dumps({"1": "../../etc", "2": "alice"}))

        user_map = switcher_mod.load_user_map(str(map_file))

        assert user_map == {"1": "etc", "2": "alice"}

    def test_malformed_user_map_is_ignored(self, tmp_path):
        map_file = tmp_path / "user_map.json"
        map_file.write_text(json.dumps(["not", "a", "dict"]))

        assert switcher_mod.load_user_map(str(map_file)) == {}

    def test_traversal_in_user_map_never_escapes_saves_by_user(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(
            switcher_mod, "detect_active_steam_user", lambda: ("123", "whoever")
        )
        monkeypatch.setattr(
            switcher_mod, "configure_all_emulators", lambda *a, **k: None
        )
        emu_dir = tmp_path / "Emulation"
        (emu_dir / "saves_by_user").mkdir(parents=True)
        (emu_dir / "saves_by_user" / "user_map.json").write_text(
            json.dumps({"123": "../../escaped"})
        )

        _, target = run_switch(str(emu_dir))

        assert os.path.dirname(target) == str(emu_dir / "saves_by_user")

    def test_colliding_names_from_different_steam_accounts_get_distinct_profiles(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(
            switcher_mod, "configure_all_emulators", lambda *a, **k: None
        )
        emu_dir = tmp_path / "Emulation"
        emu_dir.mkdir()

        monkeypatch.setattr(
            switcher_mod, "detect_active_steam_user", lambda: ("1", "Alice")
        )
        first, _ = run_switch(str(emu_dir))
        # Differs only by case: would share the Syncthing folder ID emustitch-alice.
        monkeypatch.setattr(
            switcher_mod, "detect_active_steam_user", lambda: ("2", "alice")
        )
        second, _ = run_switch(str(emu_dir))

        assert first == "Alice"
        assert second == "alice_2"


def test_run_switch_holds_an_exclusive_lock(tmp_path, fake_steam_user, monkeypatch):
    import fcntl

    locked = []
    monkeypatch.setattr(fcntl, "flock", lambda f, op: locked.append((f.name, op)))
    emu_dir = tmp_path / "Emulation"
    emu_dir.mkdir()

    run_switch(str(emu_dir))

    assert locked == [
        (str(emu_dir / "saves_by_user" / ".emu-stitch.lock"), fcntl.LOCK_EX)
    ]


def test_setup_systemd_watcher_uses_installed_binary_and_detected_steam_root(
    tmp_path, monkeypatch
):
    import shutil
    import subprocess

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setattr(os.path, "expanduser", lambda p: p.replace("~", str(fake_home)))
    monkeypatch.setattr(
        subprocess, "run", lambda *a, **k: subprocess.CompletedProcess([], 0, "", "")
    )
    monkeypatch.setattr(shutil, "which", lambda name: "/opt/my tools/emu-stitch")
    flatpak_steam = (
        fake_home
        / ".var"
        / "app"
        / "com.valvesoftware.Steam"
        / ".local"
        / "share"
        / "Steam"
    )
    (flatpak_steam / "config").mkdir(parents=True)
    (flatpak_steam / "config" / "loginusers.vdf").write_text("")

    from emu_stitch.switcher import setup_systemd_watcher

    setup_systemd_watcher("/home/my games/Emulation")

    units = fake_home / ".config" / "systemd" / "user"
    assert (
        'ExecStart="/opt/my tools/emu-stitch" --dir "/home/my games/Emulation" switch'
        in (units / "emu-stitch-watcher.service").read_text()
    )
    assert (
        f"PathModified={flatpak_steam}/config/loginusers.vdf"
        in (units / "emu-stitch-watcher.path").read_text()
    )


@pytest.mark.parametrize(
    "path,expected",
    [
        ("/home/deck/.local/bin/emu-stitch", "/home/deck/.local/bin/emu-stitch"),
        ("/home/my user/bin/emu-stitch", '"/home/my user/bin/emu-stitch"'),
        ("/100%/emu-stitch", "/100%%/emu-stitch"),
    ],
)
def test_quote_exec_arg(path, expected):
    assert switcher_mod.quote_exec_arg(path) == expected


def test_run_switch_prints_emulator_messages(
    tmp_path, fake_steam_user, monkeypatch, capsys
):
    monkeypatch.setattr(
        switcher_mod, "configure_all_emulators", lambda *a: ["Ryujinx is running, ..."]
    )
    emu_dir = tmp_path / "Emulation"
    emu_dir.mkdir()

    run_switch(str(emu_dir))

    assert "Ryujinx is running" in capsys.readouterr().out


def test_watcher_status_detects_missing_outdated_and_current(tmp_path, monkeypatch):
    import subprocess

    monkeypatch.setattr(
        subprocess, "run", lambda *a, **k: subprocess.CompletedProcess([], 0, "", "")
    )
    from emu_stitch.switcher import setup_systemd_watcher, watcher_status

    assert watcher_status("/e") == "missing"
    setup_systemd_watcher("/e")
    assert watcher_status("/e") == "current"
    assert watcher_status("/other/Emulation") == "outdated"


def test_switch_shares_a_profile_only_when_it_is_opted_in(
    tmp_path, fake_steam_user, monkeypatch, capsys
):
    calls = []
    monkeypatch.setattr(
        switcher_mod,
        "share_profile_folder",
        lambda name, path: (
            calls.append(name)
            or (True, f"Successfully auto-registered Syncthing folder for '{name}'")
        ),
    )
    emu_dir = tmp_path / "Emulation"
    emu_dir.mkdir()

    from emu_stitch.config import set_profile_synced

    set_profile_synced("SomeoneElse", True)
    run_switch(str(emu_dir))
    assert calls == []  # new profiles are not synced by default

    set_profile_synced("TestUser", True)
    run_switch(str(emu_dir))
    assert calls == ["TestUser"]
    assert "Syncthing: Successfully auto-registered" in capsys.readouterr().out


def test_switch_retries_unsharing_opted_out_profiles(
    tmp_path, fake_steam_user, monkeypatch, capsys
):
    monkeypatch.setattr(
        switcher_mod,
        "unshare_opted_out_profiles",
        lambda: ["Stopped sharing 'emustitch-bob' with 1 device(s)"],
    )
    emu_dir = tmp_path / "Emulation"
    emu_dir.mkdir()

    run_switch(str(emu_dir))

    assert "Syncthing: Stopped sharing 'emustitch-bob'" in capsys.readouterr().out


def test_new_profile_gets_retroarch_skeleton(tmp_path, fake_steam_user):
    emu_dir = tmp_path / "Emulation"
    emu_dir.mkdir()

    _, real_target = run_switch(str(emu_dir))

    assert os.path.isdir(os.path.join(real_target, "retroarch", "saves"))
    assert os.path.isdir(os.path.join(real_target, "retroarch", "states"))


def test_retroarch_skeleton_leaves_existing_content_untouched(
    tmp_path, fake_steam_user
):
    emu_dir = tmp_path / "Emulation"
    saves_dir = emu_dir / "saves"
    (saves_dir / "retroarch" / "saves").mkdir(parents=True)
    (saves_dir / "retroarch" / "saves" / "game.srm").write_text("save data")
    # EmuDeck makes retroarch/states a symlink into RetroArch's own folder.
    ra_states = tmp_path / "ra_states"
    ra_states.mkdir()
    (saves_dir / "retroarch" / "states").symlink_to(ra_states)

    _, real_target = run_switch(str(emu_dir))

    ra = os.path.join(real_target, "retroarch")
    assert open(os.path.join(ra, "saves", "game.srm")).read() == "save data"
    assert os.readlink(os.path.join(ra, "states")) == str(ra_states)
    # Merge had no conflicts, so the backup is marked safe to prune.
    backup = next(p for p in emu_dir.iterdir() if p.name.startswith("saves.bak-"))
    assert (backup / ".emu-stitch-merged").is_file()


def test_run_switch_without_a_steam_user_uses_default_profile(tmp_path, monkeypatch):
    monkeypatch.setattr(switcher_mod, "detect_active_steam_user", lambda: (None, None))
    monkeypatch.setattr(switcher_mod, "configure_all_emulators", lambda *a, **k: None)
    emu_dir = tmp_path / "Emulation"
    emu_dir.mkdir()

    profile_name, target = run_switch(str(emu_dir))

    assert profile_name == "Default_User"
    assert os.path.realpath(str(emu_dir / "saves")) == target


def test_run_switch_replaces_a_stale_tmp_link_without_touching_profiles(
    tmp_path, monkeypatch, fake_steam_user
):
    """A leftover temp symlink from a crashed switch must not block the next
    one, and switching must leave both profiles' files alone."""
    emu_dir = tmp_path / "Emulation"
    emu_dir.mkdir()
    _, first = run_switch(str(emu_dir))
    (tmp_path / "Emulation" / "saves_by_user" / "TestUser" / "a.sav").write_text("a")

    monkeypatch.setattr(
        switcher_mod, "detect_active_steam_user", lambda: ("456", "Other")
    )
    os.symlink("/nowhere", str(emu_dir / f"saves.tmp-{os.getpid()}"))

    name, second = run_switch(str(emu_dir))

    assert name == "Other" and second != first
    assert os.path.realpath(str(emu_dir / "saves")) == second
    assert not os.path.lexists(str(emu_dir / f"saves.tmp-{os.getpid()}"))
    assert open(os.path.join(first, "a.sav")).read() == "a"


def test_setup_systemd_watcher_reports_a_failing_systemctl(tmp_path, monkeypatch):
    import subprocess

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setattr(os.path, "expanduser", lambda p: p.replace("~", str(fake_home)))
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **k: subprocess.CompletedProcess([], 1, "", "no user bus"),
    )

    from emu_stitch.switcher import setup_systemd_watcher

    ok, msg = setup_systemd_watcher("/home/deck/Emulation")

    assert ok is False
    assert "systemctl failed" in msg and "no user bus" in msg


class TestCorruptUserMap:
    """A map that can't be read must never be replaced: it is the only record
    of which Steam account owns which profile."""

    TRUNCATED = '{"111": "Alice", "222": "Bo'

    def _emu_with_map(self, tmp_path, content):
        emu_dir = tmp_path / "Emulation"
        saves_base = emu_dir / "saves_by_user"
        saves_base.mkdir(parents=True)
        map_file = saves_base / "user_map.json"
        map_file.write_text(content)
        return emu_dir, saves_base, map_file

    @pytest.mark.parametrize("content", [TRUNCATED, "", "[1, 2]", "null"])
    def test_strict_load_raises_leaves_the_file_and_saves_a_copy(
        self, tmp_path, content
    ):
        map_file = tmp_path / "user_map.json"
        map_file.write_text(content)

        with pytest.raises(switcher_mod.UserMapError) as exc:
            switcher_mod.load_user_map(str(map_file), strict=True)

        assert map_file.read_text() == content
        (copy,) = tmp_path.glob("user_map.json.corrupt-*")
        assert copy.read_text() == content
        assert str(copy) in str(exc.value)

    def test_repeated_failures_reuse_the_same_copy(self, tmp_path):
        map_file = tmp_path / "user_map.json"
        map_file.write_text(self.TRUNCATED)

        for _ in range(3):
            with pytest.raises(switcher_mod.UserMapError):
                switcher_mod.load_user_map(str(map_file), strict=True)

        assert len(list(tmp_path.glob("user_map.json.corrupt-*"))) == 1

    def test_a_different_corrupt_map_gets_its_own_copy(self, tmp_path):
        map_file = tmp_path / "user_map.json"
        for content in (self.TRUNCATED, '{"111": '):
            map_file.write_text(content)
            with pytest.raises(switcher_mod.UserMapError):
                switcher_mod.load_user_map(str(map_file), strict=True)

        assert len(list(tmp_path.glob("user_map.json.corrupt-*"))) == 2

    def test_run_switch_refuses_to_overwrite_a_corrupt_map(
        self, tmp_path, fake_steam_user
    ):
        emu_dir, saves_base, map_file = self._emu_with_map(tmp_path, self.TRUNCATED)

        with pytest.raises(switcher_mod.UserMapError):
            run_switch(str(emu_dir))

        assert map_file.read_text() == self.TRUNCATED
        assert not os.path.lexists(emu_dir / "saves")
        assert not (saves_base / "TestUser").exists()

    def test_run_switch_recovers_once_the_map_is_fixed(self, tmp_path, fake_steam_user):
        emu_dir, saves_base, map_file = self._emu_with_map(tmp_path, self.TRUNCATED)
        with pytest.raises(switcher_mod.UserMapError):
            run_switch(str(emu_dir))

        map_file.write_text(json.dumps({"111": "Alice", "123": "TestUser"}))
        name, _ = run_switch(str(emu_dir))

        assert name == "TestUser"
        assert json.loads(map_file.read_text()) == {"111": "Alice", "123": "TestUser"}

    def test_listing_profiles_still_works_and_makes_no_copy(self, tmp_path):
        emu_dir, saves_base, map_file = self._emu_with_map(tmp_path, self.TRUNCATED)
        (saves_base / "Alice").mkdir()

        profiles = switcher_mod.list_profiles(str(emu_dir))

        assert [p["name"] for p in profiles] == ["Alice"]
        assert map_file.read_text() == self.TRUNCATED
        assert not list(saves_base.glob("user_map.json.corrupt-*"))
