"""Exercise the guest-side first-login contract without touching a host login manager."""

import base64
import gzip
import json
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import yaml

from rtd_vw import guest_setup as setup
from rtd_vw import presets, profile, providers, target


@pytest.mark.parametrize(
    "key", [k for k, r in presets.CATALOG.items() if r.distribution != "windows"]
)
def test_linux_handoffs(key, tmp_path, monkeypatch):
    recipe = presets.CATALOG[key]
    version = recipe.version or {"ubuntu": "26.04", "debian": "13", "fedora": "44"}.get(
        recipe.distribution, "10"
    )
    monkeypatch.setattr(providers, "password", lambda _: "only-a-test")
    for role in ("none", recipe.role):
        p = profile.Profile(
            schema_version=1,
            name="lab",
            distribution=recipe.distribution,
            version=version,
            username="alice",
            preset=key,
            template_role=role,
            media="/install.iso",
            sha256="d" * 64,
            rtd_tools="auto",
        )
        plan = providers.plan(p, tmp_path, accept_license=True)
        hook = providers.tools_install(p)
        if "seed" in plan:
            commands = yaml.safe_load(plan["seed"])["autoinstall"]["late-commands"]
            assert any(command[-1] == hook for command in commands)
        else:
            assert hook in plan["answer"]
        subprocess.run(["bash", "-n"], input=hook, text=True, check=True)
        if recipe.role == "server" and key != "ubuntu-graphical":
            assert "--handoff oem --profile headless" in hook
            assert "guest_setup" not in hook and "desktop_setup" not in plan
            continue
        assert plan["desktop_setup"]
        assert "rtd-oem-enable-config.sh headless oem" in hook
        kind = "machine" if role == "none" else "template"
        assert f" stage alice {key} {kind} " in hook
        assert "'" not in hook  # d-i and Ubiquity single-quote the shell command
        encoded = re.search(r"echo (\S+) \| base64 -d \| gzip", hook)[1]
        assert (
            gzip.decompress(base64.b64decode(encoded))
            == Path(setup.__file__).read_bytes()
        )
        assert "zenity" in providers.packages(p) and "yad" not in providers.packages(p)


@pytest.mark.parametrize(
    "service,session,preset,config,expected",
    [
        ("gdm3", "ubuntu", "ubuntu-gnome", "gdm3/custom.conf", "AutomaticLogin"),
        ("gdm3", "gnome", "debian-gnome", "gdm3/daemon.conf", "AutomaticLogin"),
        ("gdm", "gnome", "rhel-workstation", "gdm/custom.conf", "AutomaticLogin"),
        ("sddm", "plasma", "opensuse-kde", "sddm.conf", "User"),
        ("plasmalogin", "plasma", "fedora-kde", "plasmalogin.conf", "User"),
        ("sddm", "Lubuntu", "ubuntu-lxqt", "sddm.conf", "User"),
        (
            "lightdm",
            "cinnamon",
            "debian-cinnamon",
            "lightdm/lightdm.conf",
            "autologin-user",
        ),
        (
            "lightdm",
            "xubuntu",
            "ubuntu-graphical",
            "lightdm/lightdm.conf",
            "autologin-user",
        ),
    ],
)
def test_actual_login_manager(tmp_path, service, session, preset, config, expected):
    etc, share = tmp_path / "etc", tmp_path / "usr/share"
    unit = etc / "systemd/system/display-manager.service"
    unit.parent.mkdir(parents=True)
    unit.symlink_to(service + ".service")
    (etc / config).parent.mkdir(exist_ok=True)
    if "debian" in preset:
        (etc / config).touch()
    sessions = share / "wayland-sessions"
    sessions.mkdir(parents=True)
    (sessions / (session + ".desktop")).touch()
    (sessions / "another.desktop").touch()
    path, section, settings = setup.manager_config(etc, share, "alice", preset)
    assert path == etc / config and settings[expected] == "alice"
    if section == "Autologin":
        assert (
            settings["Relogin"] == "false"
            and settings["Session"] == session + ".desktop"
        )
    if section == "Seat:*":
        assert settings["autologin-session"] == session
        assert "autologin-user-timeout" in settings


LOCAL_SESSION = "User=1000\nActive=yes\nRemote=no\nClass=user\nSeat=seat0\nType=x11"


def oem_launches(guest):
    return [
        call.args[0]
        for call in guest.run.call_args_list
        if call.args[0][0] == "systemd-run"
    ]


@pytest.fixture
def guest(tmp_path, monkeypatch):
    def GuestPath(name):
        path = Path(name)
        if path.is_relative_to(tmp_path):
            return path
        return tmp_path / path.relative_to("/")

    monkeypatch.setattr(setup, "Path", GuestPath)
    for name in ("STATE", "DMI", "USED"):
        monkeypatch.setattr(setup, name, GuestPath(getattr(setup, name)))
    setup.write(setup.DMI, "template-id")
    setup.write(setup.STATE / "components-ready", "vdi")
    dm = GuestPath("/etc/systemd/system/display-manager.service")
    dm.parent.mkdir(parents=True)
    dm.symlink_to("gdm3.service")
    setup.write("/etc/gdm3/custom.conf", "[daemon]\nWaylandEnable=false\n")
    GuestPath("/run/user/1000").mkdir(parents=True)

    def lookup(uid):
        if uid == 29998:
            raise KeyError(uid)
        return SimpleNamespace(pw_name="alice")

    monkeypatch.setattr(
        setup,
        "pwd",
        SimpleNamespace(
            getpwnam=lambda name: SimpleNamespace(pw_uid=1000),
            getpwuid=lookup,
        ),
    )
    monkeypatch.setattr(
        setup,
        "os",
        SimpleNamespace(
            getuid=lambda: 1000,
            getenv=lambda key, default="": {"DISPLAY": ":0"}.get(key, default),
            access=lambda *args: True,
            R_OK=4,
            X_OK=1,
        ),
    )
    monkeypatch.setattr(setup, "shutil", SimpleNamespace(which=lambda name: name))
    monkeypatch.setattr(setup, "time", Mock())
    commands = Mock()
    commands.run.return_value.returncode = 0
    commands.check_output.side_effect = [
        "c1",
        LOCAL_SESSION,
        "DISPLAY=:0\nWAYLAND_DISPLAY=wayland-0",
        b"4321\n",
    ]
    setup.write(
        "/proc/4321/cmdline",
        "/bin/bash\0" + setup.OEM + "\0--first-login-bundle-manager\0",
    )
    setup.write("/proc/4321/task/4321/children", "4322 ")
    setup.write(setup.GTK_PICKER, "# GTK bundle manager")
    setup.write("/proc/4322/cmdline", "python3\0-I\0-B\0" + setup.GTK_PICKER + "\0")
    setup.write("/proc/4322/task/4322/children", "4323 ")
    setup.write("/proc/4323/cmdline", "zenity\0--question\0")
    monkeypatch.setattr(setup, "subprocess", commands)
    return commands


def test_template_then_clone_login_once(guest):
    setup.stage("alice", "ubuntu-gnome", "template", "installer")
    receipt = setup.STATE / "workstation-desktop-ready"
    assert receipt.read_text() == "staged:alice"
    service = setup.Path("/etc/systemd/system/graphical.target.wants") / setup.UNIT
    assert "Before=display-manager.service" in service.read_text()
    assert "boot alice ubuntu-gnome template-id" in service.read_text()
    shortcut = setup.Path("/usr/local/share/applications/rtd-theme-manager.desktop")
    assert "plus-themes.sh --manager" in shortcut.read_text()
    assert "X-RTD;" in shortcut.read_text() and "OnlyShowIn" not in shortcut.read_text()
    if shutil.which("desktop-file-validate"):
        subprocess.run(["desktop-file-validate", shortcut], check=True)

    setup.boot("alice", "ubuntu-gnome", "template-id")
    setup.write(setup.DMI, "clone-id")
    channel = setup.Path("/sys/class/virtio-ports/vport0p2/name")
    setup.write(channel, setup.ISOLATION)
    setup.boot("alice", "ubuntu-gnome", "template-id")
    assert not setup.USED.exists()
    channel.unlink()
    calls = []

    def run(args, **kw):
        calls.append(args[0])
        if args[0] == "systemd-notify":
            override = setup.Path("/run/rtd-first-login.conf").read_text()
            assert (
                "AutomaticLogin=alice" in override and "WaylandEnable=false" in override
            )
            setup.session("other")
            assert not oem_launches(guest)
            setup.session("alice")
        return SimpleNamespace(stdout=b"picture-uri-dark\n")

    guest.run.side_effect = run
    setup.boot("alice", "ubuntu-gnome", "template-id")
    setup.session("alice")
    (launch,) = oem_launches(guest)
    assert launch[-4:] == ["--", "/bin/bash", setup.OEM, "--first-login-bundle-manager"]
    assert "--setenv=SUDO_USER=alice" in launch
    assert "--property=BindsTo=session-c1.scope" in launch and "--collect" in launch
    assert calls.index("mount") < calls.index("umount") < calls.index("systemd-run")
    assert "sudo" not in calls
    assert not setup.Path("/etc/sudoers.d").exists()
    assert receipt.read_text() == "started:alice"
    assert "AutomaticLogin" not in setup.Path("/etc/gdm3/custom.conf").read_text()
    assert not setup.Path("/run/rtd-first-login.conf").exists()
    with pytest.raises(FileExistsError):
        setup.boot("alice", "ubuntu-gnome", "template-id")


def test_login_timeout_disarms_and_never_claims_success(guest):
    setup.stage("alice", "default", "machine", "installer")
    with pytest.raises(RuntimeError, match="two minutes"):
        setup.boot("alice", "default", "-")
    assert guest.run.call_args.args[0][0] == "umount"
    assert setup.USED.exists()
    assert not (setup.STATE / "workstation-desktop-ready").exists()


@pytest.mark.parametrize("timeout", [True, False])
def test_suse_sysconfig_override_only_for_first_login(guest, timeout):
    original = 'DISPLAYMANAGER_AUTOLOGIN=""\nDISPLAYMANAGER_PASSWORD_LESS_LOGIN="no"\n'
    config = setup.Path("/etc/sysconfig/displaymanager")
    temporary = setup.Path("/run/rtd-first-login.sysconfig")
    setup.write(config, original)
    setup.stage("alice", "opensuse-gnome", "machine", "installer")

    def run(args, **kw):
        if args[0] == "systemd-notify":
            assert temporary.read_text() == original.replace('=""', '="alice"')
            assert setup.Path("/run/rtd-first-login.conf").is_file()
            if not timeout:
                setup.session("alice")
        return SimpleNamespace(stdout=b"picture-uri-dark\n")

    guest.run.side_effect = run
    if timeout:
        with pytest.raises(RuntimeError, match="two minutes"):
            setup.boot("alice", "opensuse-gnome", "-")
    else:
        setup.boot("alice", "opensuse-gnome", "-")
    unmounted = [
        c.args[0][-1] for c in guest.run.call_args_list if c.args[0][0] == "umount"
    ]
    assert unmounted == [str(setup.Path("/etc/gdm3/custom.conf")), str(config)]
    assert config.read_text() == original and not temporary.exists()
    assert setup.USED.exists()


@pytest.mark.parametrize(
    "desktop,tool",
    [
        ("ubuntu:GNOME", "gsettings"),
        ("X-Cinnamon", "gsettings"),
        ("Budgie:GNOME", "gsettings"),
        ("MATE", "gsettings"),
        ("KDE", "plasma-apply-wallpaperimage"),
        ("XFCE", "xfconf-query"),
        ("LXQt", "pcmanfm-qt"),
        ("LXDE", "pcmanfm"),
        ("i3", "feh"),
        ("sway", "swaymsg"),
    ],
)
def test_session_wallpaper(monkeypatch, desktop, tool):
    run = Mock(
        return_value=SimpleNamespace(stdout=b"/a/last-image\npicture-uri-dark\n")
    )
    monkeypatch.setattr(setup.subprocess, "run", run)
    setup.wallpaper(desktop.lower())
    assert run.call_args.args[0][0] == tool
    assert any(setup.LIGHT in " ".join(c.args[0]) for c in run.call_args_list)
    if "GNOME" in desktop:
        assert setup.DARK in " ".join(run.call_args.args[0])


def test_verify_rejects_staging_as_success_on_vm(monkeypatch):
    monkeypatch.setattr(target, "guest_receipt", lambda dom, name: b"staged:alice")
    with pytest.raises(RuntimeError, match="not confirmed"):
        target.verify_desktop(None, {"username": "alice"}, lambda msg: None)
    target.verify_desktop(
        None, {"username": "alice", "template_role": "vdi"}, lambda msg: None
    )


@pytest.mark.parametrize(
    "distribution,version",
    [
        ("ubuntu", "22.04"),
        ("ubuntu", "24.04"),
        ("ubuntu", "26.04"),
        ("debian", "13"),
        ("kali", "rolling"),
        ("fedora", "44"),
        ("rhel", "10"),
        ("opensuse", "15.6"),
        ("opensuse", "16.0"),
        ("opensuse", "tumbleweed"),
        ("sles", "15.6"),
        ("zorin", "18.1"),
    ],
)
def test_custom_vdi_without_recipe(distribution, version, tmp_path, monkeypatch):
    monkeypatch.setattr(providers, "password", lambda _: "only-a-test")
    p = profile.Profile(
        schema_version=1,
        name="lab",
        distribution=distribution,
        version=version,
        username="builder",
        template_role="vdi",
        media="/install.iso",
        sha256="d" * 64,
        rtd_tools="auto",
    )
    plan = providers.plan(p, tmp_path, accept_license=True)
    artifact = plan.get("answer") or plan["seed"]
    assert "stage builder default template installer" in " ".join(artifact.split())
    if distribution == "kali":
        assert "kali-desktop-xfce" in artifact
    if distribution == "opensuse" and version == "16.0":
        assert "tools_install" not in plan and plan["first_boot_setup"]
        post = json.loads(plan["answer"])["scripts"]["post"][0]
        assert post["chroot"] and "rtd-bootstrap.service" in post["content"]
        assert providers.tools_install(p) in post["content"]
    for tools in ("off", "headless"):
        p.rtd_tools = tools
        assert "guest_setup" not in providers.tools_install(p)
        assert not providers.desktop_setup(p)


def test_running_guest_does_not_displace_a_session(guest):
    guest.run.return_value.returncode = 0
    guest.check_output.side_effect = [b"3 1000 alice seat0 tty2", b"user\n"]
    with pytest.raises(RuntimeError, match="user signed in"):
        setup.stage("alice", "opensuse-gnome", "machine", "live")
    assert not any("restart" in c.args[0] for c in guest.run.call_args_list)


def test_missing_gtk_manager_cannot_fall_back_to_old_picker(guest):
    setup.Path(setup.GTK_PICKER).unlink()
    with pytest.raises(RuntimeError, match="Software Bundles GTK"):
        setup.stage("alice", "opensuse-gnome", "machine", "installer")
    assert not oem_launches(guest)


@pytest.mark.parametrize(
    "session",
    [
        LOCAL_SESSION.replace("1000", "1001"),
        LOCAL_SESSION.replace("Remote=no", "Remote=yes"),
        LOCAL_SESSION.replace("Active=yes", "Active=no"),
        LOCAL_SESSION.replace("seat0", "seat1"),
        LOCAL_SESSION.replace("user", "greeter"),
        LOCAL_SESSION.replace("x11", "tty"),
    ],
)
def test_oem_requires_matching_active_local_desktop(guest, session):
    guest.check_output.side_effect = ["c1", session]
    with pytest.raises(RuntimeError, match="active RTD desktop"):
        setup.launch_oem("alice", 1000)
    assert not oem_launches(guest)


def test_oem_never_forwards_arbitrary_session_variables(guest):
    guest.check_output.side_effect = [
        "1",
        LOCAL_SESSION.replace("x11", "wayland"),
        (
            "WAYLAND_DISPLAY=wayland-1\nPATH=/user-bin\nSUDO_USER=root\nBASH_ENV=/tmp/file\n"
            "DISPLAY=otherhost:4\nXAUTHORITY=../../foo\nXDG_DATA_DIRS=/user-data\n"
            "DBUS_SESSION_BUS_ADDRESS=tcp:host=invalid\nXDG_RUNTIME_DIR=/home/alice"
        ),
        b"4321",
    ]
    setup.launch_oem("alice", 1000)
    (launch,) = oem_launches(guest)
    assert "--setenv=WAYLAND_DISPLAY=wayland-1" in launch
    assert "--setenv=DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus" in launch
    assert "--setenv=XDG_RUNTIME_DIR=/run/user/1000" in launch
    assert not any(
        x in " ".join(launch)
        for x in ("otherhost", "../", "BASH_ENV", "/user-", "SUDO_USER=root", "tcp:")
    )


def test_recovery_account_is_not_removed(guest, monkeypatch):
    monkeypatch.setattr(
        setup.pwd, "getpwuid", lambda uid: SimpleNamespace(pw_name="existing")
    )
    with pytest.raises(RuntimeError, match="recovery-account"):
        setup.launch_oem("alice", 1000)
    assert not oem_launches(guest)


def test_picker_failure_is_not_reported_as_success(guest):
    setup.stage("alice", "ubuntu-gnome", "machine", "installer")
    # A GUI prompt from the installer alone is not the bundle picker.
    setup.write("/proc/4322/cmdline", "bash\0/unrelated-setup\0")

    def run(args, **kw):
        if args[0] == "systemd-notify":
            setup.session("alice")
        return SimpleNamespace(stdout=b"picture-uri\n")

    guest.run.side_effect = run
    with pytest.raises(RuntimeError, match="OEM picker did not start"):
        setup.boot("alice", "ubuntu-gnome", "-")
    assert not setup.Path("/run/rtd-first-login.conf").exists()
    assert not (setup.STATE / "workstation-desktop-ready").exists()
    assert setup.USED.exists()


@pytest.mark.parametrize(
    "manager,reader",
    [
        ("apt-get", "libarchive-tools"),
        ("dnf", "bsdtar"),
        ("yum", "bsdtar"),
        ("zypper", "bsdtar"),
    ],
)
def test_guest_installs_and_rechecks_theme_backend(monkeypatch, manager, reader):
    installed = {manager}
    installs = []

    def run(args, **kw):
        if args[0] == "/usr/bin/python3":
            return SimpleNamespace(returncode=0 if "Gtk" in args[-1] else 1)
        if args[0] == "bsdtar":
            assert args[1:] == ["--version"]
            return SimpleNamespace(returncode=0)
        installs.append(args)
        installed.add("bsdtar")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(setup.shutil, "which", lambda k: k if k in installed else None)
    monkeypatch.setattr(setup.subprocess, "run", run)
    setup.prepare_themes()
    setup.prepare_themes()
    assert (
        len(installs) == 1 and installs[0][0] == manager and installs[0][-1] == reader
    )


def test_suse_theme_reader_fallback_verifies_capability(monkeypatch):
    commands = []

    def run(args, **kw):
        if args[0] == "zypper":
            commands.append(args[-1])
            return SimpleNamespace(returncode=0)
        return SimpleNamespace(
            returncode=0
            if "Gtk" in args[-1] or "typelib-1_0-GnomeAutoar-0_1" in commands
            else 1
        )

    monkeypatch.setattr(setup.shutil, "which", lambda k: k if k == "zypper" else None)
    monkeypatch.setattr(setup.subprocess, "run", run)
    setup.prepare_themes()
    assert commands == ["bsdtar", "typelib-1_0-GnomeAutoar-0_1"]


def test_suse_modern_picker_needs_no_legacy_bind_mount(guest, monkeypatch):
    setup.write(setup.GTK_PICKER, "# GTK bundle manager")
    monkeypatch.setattr(
        setup.shutil, "which", lambda name: None if name == "yad" else name
    )
    setup.write("/proc/4322/cmdline", "python3\0-I\0-B\0" + setup.GTK_PICKER + "\0")
    setup.Path("/proc/4323/cmdline").unlink()
    setup.stage("alice", "opensuse-gnome", "machine", "installer")
    setup.launch_oem("alice", 1000)
    (launch,) = oem_launches(guest)
    assert not any("-legacy:" in item for item in launch)


def test_theme_studio_replaces_retired_manager_and_suse_keeps_readable_status(guest):
    setup.write("/usr/local/bin/rtd-theme-studio", "# installed")
    setup.write("/usr/share/applications/rtd-theme-studio.desktop", "[Desktop Entry]\nIcon=/test/studio.svg\n")
    setup.write("/etc/rtd-bootstrap-status", "tools")
    setup.stage("alice", "opensuse-gnome", "template", "installer")
    launcher = setup.Path("/usr/local/share/applications/rtd-theme-studio.desktop")
    assert "plus-themes.sh --studio" in launcher.read_text()
    assert "Icon=/test/studio.svg" in launcher.read_text()
    assert not setup.Path(
        "/usr/local/share/applications/rtd-theme-manager.desktop"
    ).exists()
    assert setup.Path("/etc/rtd-desktop-status").read_text() == "staged:alice"
    assert (setup.STATE / "workstation-desktop-ready").read_text() == "staged:alice"


def test_repair_uses_the_same_bootstrap_without_installing_an_os():
    p = profile.Profile(
        schema_version=1,
        name="suse-lab",
        distribution="opensuse",
        version="tumbleweed",
        username="alice",
        preset="opensuse-gnome",
        rtd_tools="auto",
    )
    script = providers.suse_repair(p)
    subprocess.run(["bash", "-n"], input=script, text=True, check=True)
    assert "systemd-detect-virt --vm" in script and "SUDO_USER" in script
    assert "workstation-login-used" in script and "rtd-bootstrap.service" in script
    assert providers.tools_install(p) in script
    refresh = script.split("if [ -e /etc/rtd-installed ]", 1)[1].split("exit 0", 1)[0]
    assert "--update --handoff tools-only" in refresh and "unix-user:alice" in refresh
    assert "rtd-first-login" not in refresh and "rtd-bootstrap.service" not in refresh
    for term in (
        "<partitioning",
        "user_password",
        "sudoers.d",
        "systemctl reboot",
        "keyring://",
    ):
        assert term not in script
    for change in (
        {"template_role": "vdi"},
        {"rtd_tools": "off"},
        {"distribution": "ubuntu"},
    ):
        with pytest.raises(ValueError):
            providers.suse_repair(p.model_copy(update=change))
