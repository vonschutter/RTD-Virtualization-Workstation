"""One-shot Workstation desktop setup, run *inside* the installed Linux guest.

The installer can run before cloud-init creates the account. Stage files as
root, apply branding as the user, and launch one privileged OEM action.
Keep this module standalone: it travels in the answer, not via a second URL.
"""

import configparser
import os
import pwd
import re
import shutil
import subprocess
import sys
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path

SCRIPT = "/usr/local/lib/rtd-workstation/guest_setup.py"
STATE = Path("/var/lib/rtd")
UNIT = "rtd-first-login.service"
THEMES = "/opt/rtd/themes/plus-themes.sh"
OEM = "/opt/rtd/core/rtd-oem-linux-config.sh"
BUNDLES = "/opt/rtd/modules/oem-bundle-manager.mod/rtd-oem-bundle-manager"
GTK_PICKER = "/opt/rtd/modules/oem-bundle-manager.mod/bundle_manager.py"
LIGHT = "/opt/rtd/wallpaper/Wayland.jpg"
DARK = "/opt/rtd/wallpaper/Wayland-dark.jpg"
USED = STATE / "workstation-login-used"
DMI = Path("/sys/class/dmi/id/product_uuid")
ISOLATION = "org.rtd.personalizing.0"


def write(path, content):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    path.chmod(0o644)


def prepare_themes():
    """Check the release's actual readers, including offline SUSE installs."""

    def available(namespace, version):
        # A fresh interpreter sees typelibs added during the repair.
        return (
            subprocess.run(
                [
                    "/usr/bin/python3",
                    "-I",
                    "-c",
                    f"import gi; gi.require_version('{namespace}', '{version}'); from gi.repository import {namespace}",
                ],
                stderr=subprocess.DEVNULL,
                check=False,
            ).returncode
            == 0
        )

    def reader_ready():
        binary = shutil.which("bsdtar")
        if (
            binary
            and subprocess.run(
                [binary, "--version"], stdout=subprocess.DEVNULL, check=False
            ).returncode
            == 0
        ):
            return True
        return available("GnomeAutoar", "0.1")

    gtk = available("Gtk", "3.0")
    if gtk and reader_ready():
        return
    if shutil.which("zypper"):
        installer = ["zypper", "--non-interactive", "install", "-y"]
        gtk_packages = ["python3-gobject-Gdk", "typelib-1_0-Gtk-3_0"]
        readers = ("bsdtar", "typelib-1_0-GnomeAutoar-0_1")
    elif shutil.which("apt-get"):
        installer = ["apt-get", "-y", "--no-remove", "install"]
        gtk_packages = ["python3-gi", "gir1.2-gtk-3.0"]
        readers = ("libarchive-tools", "gir1.2-gnomeautoar-0.1")
    else:
        installer = ["dnf" if shutil.which("dnf") else "yum", "-y", "install"]
        gtk_packages = ["python3-gobject", "gtk3"]
        readers = ("bsdtar", "gnome-autoar")
    if not gtk:
        subprocess.run(installer + gtk_packages, check=True)
        if not available("Gtk", "3.0"):
            raise RuntimeError(
                "GTK 3 bindings still unavailable after installing "
                + ", ".join(gtk_packages)
            )
    if not gtk and reader_ready():
        return
    for reader in readers:
        subprocess.run(installer + [reader], check=False)
        if reader_ready():
            return
    raise RuntimeError(
        "Check guest repositories: no working theme reader after trying "
        + ", ".join(readers)
    )


def desktop_receipt(value):
    write(STATE / "workstation-desktop-ready", value)
    # SUSE's confined guest agent can read etc_t but not RTD's state tree.
    if Path("/etc/rtd-bootstrap-status").is_file():
        write("/etc/rtd-desktop-status", value)


def stage(user, preset, kind, phase):
    if (
        not re.fullmatch(r"[a-z][a-z0-9_-]{0,30}", user)
        or user == "root"
        or not re.fullmatch(r"[a-z0-9-]+", preset)
    ):
        raise ValueError("Invalid first-login account or desktop")
    if USED.exists():
        raise RuntimeError("RTD first login already consumed")
    # Current RTD Themes consolidated the old Plus! manager into Theme Studio.
    # Preserve the old launcher when repairing a previous installation.
    studio = Path("/usr/local/bin/rtd-theme-studio").is_file()
    launcher = "rtd-theme-studio" if studio else "rtd-theme-manager"
    for path in (THEMES, OEM, BUNDLES, "/usr/local/bin/" + launcher, LIGHT, DARK):
        if not os.access(path, os.R_OK if path.endswith(".jpg") else os.X_OK):
            raise RuntimeError("Missing RTD desktop component: " + path)
    if (
        not Path(GTK_PICKER).is_file()
        and not shutil.which("yad")
        and not (shutil.which("zenity") and os.access(BUNDLES + "-legacy", os.X_OK))
    ):
        raise RuntimeError("RTD Software Bundles requires YAD or Zenity")

    prepare_themes()
    # Same desktop ID as the Core-managed entry: one searchable launcher, no
    # GNOME/KDE-only filter, no changes to the updater's managed files.
    write(
        "/usr/local/share/applications/" + launcher + ".desktop",
        f"""[Desktop Entry]
Type=Application
Name={"RTD Theme Studio" if studio else "RTD Plus! Theme Manager"}
Comment=Choose a desktop theme with RTD Plus!
Keywords=plus-themes;Themes;Wallpaper;Appearance;
Exec={THEMES} {"--studio" if studio else "--manager"}
TryExec={THEMES}
Icon=preferences-desktop-theme
Terminal=false
Categories=Settings;DesktopSettings;X-RTD;
""",
    )
    launch = f"/usr/bin/python3 -I {SCRIPT} session {user}"
    write(
        "/etc/xdg/autostart/rtd-first-login.desktop",
        f"""[Desktop Entry]
Type=Application
Name=RTD first login
Exec={launch}
Terminal=false
X-GNOME-Autostart-enabled=true
""",
    )
    # Standalone window managers need not implement XDG autostart.
    if preset == "fedora-sway":
        write("/etc/sway/config.d/95-rtd.conf", f"exec {launch}\n")
    if preset == "fedora-i3":
        config = Path("/etc/i3/config")
        if launch not in config.read_text():
            with config.open("a") as stream:
                stream.write(f"\nexec --no-startup-id {launch}\n")

    # Templates boot for verification. A clone has a new libvirt UUID even
    # when the user chooses to keep its original hostname and machine-id.
    source = DMI.read_text().strip() if kind == "template" else "-"
    unit = Path("/etc/systemd/system") / UNIT
    write(
        unit,
        f"""[Unit]
Description=Prepare one RTD desktop login
After=systemd-user-sessions.service cloud-config.service
Before=display-manager.service display-manager-legacy.service
ConditionPathExists=!{USED}

[Service]
Type=notify
NotifyAccess=all
TimeoutStartSec=30
ExecStart=/usr/bin/python3 -I {SCRIPT} boot {user} {preset} {source}
""",
    )
    link = unit.parent / "graphical.target.wants" / UNIT
    link.parent.mkdir(parents=True, exist_ok=True)
    if not link.is_symlink():
        link.symlink_to("../" + UNIT)
    if kind == "template":
        desktop_receipt("staged:" + user)
    elif phase == "live":
        # Compatibility for older live setup callers. Current SUSE installers
        # stage before the greeter, so they never have to restart it.
        subprocess.run(["systemctl", "daemon-reload"], check=True)
        if (
            subprocess.run(
                ["systemctl", "is-active", "--quiet", "display-manager.service"],
                check=False,
            ).returncode
            == 0
        ):
            sessions = subprocess.check_output(
                ["loginctl", "list-sessions", "--no-legend"]
            ).splitlines()
            for line in sessions:
                if (
                    subprocess.check_output(
                        [
                            "loginctl",
                            "show-session",
                            line.split()[0],
                            "-p",
                            "Class",
                            "--value",
                        ]
                    ).strip()
                    == b"user"
                ):
                    raise RuntimeError(
                        "Not restarting the display manager with a user signed in"
                    )
            subprocess.run(
                ["systemctl", "restart", "--no-block", UNIT, "display-manager.service"],
                check=True,
            )
        else:
            subprocess.run(
                ["systemctl", "start", "--no-block", UNIT, "graphical.target"],
                check=True,
            )


def manager_config(etc, share, user, preset):
    """Select the actual installed DM and session, not a distro-wide guess."""
    service = (etc / "systemd/system/display-manager.service").resolve().stem
    default = etc / "X11/default-display-manager"
    if (
        service in ("display-manager", "display-manager-legacy", "xdm")
        and default.exists()
    ):
        service = Path(default.read_text().strip()).name
    if service in ("display-manager", "display-manager-legacy", "xdm"):
        for name in ("plasmalogin", "sddm", "lightdm", "gdm3", "gdm"):
            if shutil.which(name):
                service = name
                break
    if service in ("gdm", "gdm3"):
        path = etc / "gdm/custom.conf"
        if (etc / "gdm3").is_dir():
            path = etc / "gdm3/daemon.conf"
            if not path.exists():
                path = etc / "gdm3/custom.conf"
        return path, "daemon", {"AutomaticLoginEnable": "True", "AutomaticLogin": user}

    sessions = {}
    for folder in ("wayland-sessions", "xsessions"):
        for path in sorted((share / folder).glob("*.desktop")):
            sessions.setdefault(path.stem.lower(), path.stem)
    key = preset.split("-", 1)[-1]
    choices = {
        "kde": ["plasma", "plasmawayland", "plasmax11"],
        "xfce": ["xubuntu", "xfce"],
        "graphical": ["xubuntu", "xfce"],
        "lxqt": ["lubuntu", "lxqt"],
        "gnome": ["ubuntu", "gnome"],
    }
    session = next(
        (sessions[s] for s in choices.get(key, [key]) if s in sessions), None
    )
    if not session:
        if not sessions:
            raise RuntimeError("No desktop session is installed")
        session = next(iter(sessions))
    if service == "lightdm":
        return (
            etc / "lightdm/lightdm.conf",
            "Seat:*",
            {
                "autologin-user": user,
                "autologin-user-timeout": "0",
                "autologin-session": session,
            },
        )
    if service in ("sddm", "plasmalogin", "plasma-login-manager"):
        path = "sddm.conf" if service == "sddm" else "plasmalogin.conf"
        return (
            etc / path,
            "Autologin",
            {"User": user, "Session": session + ".desktop", "Relogin": "false"},
        )
    raise RuntimeError("Unsupported display manager: " + service)


def login_config(path, section, settings):
    from io import StringIO

    config = configparser.RawConfigParser(strict=False, allow_no_value=True)
    config.optionxform = str
    if path.exists():
        with path.open() as stream:
            config.read_file(stream)
    if not config.has_section(section):
        config.add_section(section)
    config[section].update(settings)
    output = StringIO()
    config.write(output, space_around_delimiters=False)
    return output.getvalue()


@contextmanager
def login_override(path, temp, text):
    """Expose a runtime-only copy and unwind it on failure or session start."""
    original = path.exists()
    if not original:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch(exist_ok=False)
    with temp.open("x") as stream:
        temp.chmod(path.stat().st_mode & 0o777)
        stream.write(text)
    try:
        if Path("/sys/fs/selinux/enforce").exists():
            subprocess.run(["chcon", "--reference=" + str(path), str(temp)], check=True)
        subprocess.run(["mount", "--bind", str(temp), str(path)], check=True)
        try:
            yield
        finally:
            subprocess.run(["umount", "-l", str(path)], check=True)
    finally:
        temp.unlink()
        if not original:
            path.unlink()


def boot(user, preset, source):
    if (source != "-" and DMI.read_text().strip().lower() == source.lower()) or any(
        p.read_text().strip() == ISOLATION
        for p in Path("/sys/class/virtio-ports").glob("*/name")
    ):
        subprocess.run(["systemd-notify", "--ready"], check=True)
        return
    uid = pwd.getpwnam(user).pw_uid
    if uid == 0:
        raise ValueError("Refusing automatic root login")
    path, section, settings = manager_config(
        Path("/etc"), Path("/usr/share"), user, preset
    )
    # Consume before exposing the override. Even a power loss, broken session
    # or cancelled authentication cannot leave an auto-login setting on disk.
    USED.touch(exist_ok=False)
    runtime = Path(f"/run/user/{uid}")
    with ExitStack() as mounts:
        # SUSE patches its greeters to consult sysconfig before their own
        # INI files. Keep the chosen session in the DM's native configuration.
        sysconfig = Path("/etc/sysconfig/displaymanager")
        if sysconfig.is_file():
            text = sysconfig.read_text()
            key = f'DISPLAYMANAGER_AUTOLOGIN="{user}"'
            text, count = re.subn(
                r"(?m)^[ \t]*DISPLAYMANAGER_AUTOLOGIN[ \t]*=.*$", key, text
            )
            if not count:
                text += "\n" + key + "\n"
            mounts.enter_context(
                login_override(sysconfig, Path("/run/rtd-first-login.sysconfig"), text)
            )
        mounts.enter_context(
            login_override(
                path,
                Path("/run/rtd-first-login.conf"),
                login_config(path, section, settings),
            )
        )
        subprocess.run(["systemd-notify", "--ready"], check=True)
        # Drop the override as soon as the session starts, even if the user
        # cancels the wizard or the wallpaper/picker fails later.
        for _ in range(120):
            if (runtime / "rtd-first-login").exists():
                break
            time.sleep(1)
        else:
            raise RuntimeError(
                "Desktop did not start RTD first login within two minutes"
            )
    # The marker is only a readiness signal. Check the actual seat separately.
    for _ in range(60):
        if (runtime / "rtd-desktop-started").exists():
            launch_oem(user, uid)
            desktop_receipt("started:" + user)
            return
        time.sleep(1)
    raise RuntimeError("RTD wallpaper or bundle manager failed to start")


def desktop_environment(user, uid):
    """Authorize only the configured account's active, local graphical seat."""

    def query(*args):
        return subprocess.check_output(
            args, timeout=10, universal_newlines=True
        ).strip()

    session_id = query("loginctl", "show-user", str(uid), "-p", "Display", "--value")
    if not re.fullmatch(r"[a-zA-Z0-9]+", session_id):
        raise RuntimeError("No local desktop session")
    info = query("loginctl", "show-session", session_id)
    properties = dict(line.split("=", 1) for line in info.splitlines() if "=" in line)
    required = {
        "User": str(uid),
        "Active": "yes",
        "Remote": "no",
        "Class": "user",
        "Seat": "seat0",
    }
    if properties.get("Type") not in ("wayland", "x11") or any(
        properties.get(k) != v for k, v in required.items()
    ):
        raise RuntimeError("Not the active RTD desktop user")

    # Read the session environment without root privileges. Never import it:
    # in particular do not inherit PATH, BASH_ENV, XDG_DATA_DIRS or LD_*.
    runtime = f"/run/user/{uid}"
    env = {
        "XDG_RUNTIME_DIR": runtime,
        "DBUS_SESSION_BUS_ADDRESS": "unix:path=" + runtime + "/bus",
    }
    values = query(
        "runuser",
        "-u",
        user,
        "--",
        "/usr/bin/env",
        *[k + "=" + v for k, v in env.items()],
        "/usr/bin/systemctl",
        "--user",
        "--no-pager",
        "show-environment",
    )
    for line in values.splitlines():
        key, _, value = line.partition("=")
        if (
            key == "DISPLAY"
            and re.fullmatch(r":[0-9]+(?:\.[0-9]+)?", value)
            or key == "WAYLAND_DISPLAY"
            and re.fullmatch(r"wayland-[0-9]+", value)
        ):
            env[key] = value
        elif key == "XAUTHORITY" and re.fullmatch(r"/[a-zA-Z0-9_./-]+", value):
            auth = Path(value)
            if auth.resolve() == auth and auth.is_file() and auth.stat().st_uid == uid:
                env[key] = value
    if not ("DISPLAY" in env or "WAYLAND_DISPLAY" in env):
        raise RuntimeError("Missing local desktop display")
    return "session-" + session_id + ".scope", env


def picker_running(pid):
    """Do not confuse package preparation or a failed shell with an open picker."""
    pending = [(str(pid), False)]
    while pending:
        current, in_manager = pending.pop()
        process = Path("/proc") / current
        try:
            if in_manager and (process / "comm").read_text().strip() in (
                "yad",
                "zenity",
            ):
                return True
            args = (process / "cmdline").read_bytes().split(b"\0")
            if GTK_PICKER.encode() in args:
                # The GTK launcher execs Python instead of spawning YAD.
                return True
            in_manager = in_manager or BUNDLES.encode() in args
            children = (process / "task" / current / "children").read_text().split()
            pending.extend((child, in_manager) for child in children)
        except (FileNotFoundError, ProcessLookupError):
            continue
    return False


def launch_oem(user, uid):
    """Start one fixed OEM action from the root service, never a sudoers grant."""
    scope, env = desktop_environment(user, uid)
    # The OEM action interprets UID 29998 as its disposable recovery
    # account on resealed images. Workstation never creates such an account.
    try:
        pwd.getpwuid(29998)
    except KeyError:
        pass
    else:
        raise RuntimeError(
            "Refusing OEM recovery-account cleanup on a Workstation guest"
        )
    unit = "rtd-first-bundles.service"
    args = [
        "systemd-run",
        "--collect",
        "--unit=" + unit,
        "--property=Type=exec",
        "--property=BindsTo=" + scope,
        "--property=After=" + scope,
        "--setenv=HOME=/root",
        "--setenv=USER=root",
        "--setenv=TERM=dumb",
        "--setenv=SUDO_USER=" + user,
        "--setenv=DEBIAN_FRONTEND=noninteractive",
    ]
    if not Path(GTK_PICKER).is_file() and not shutil.which("yad"):
        # The release calls a fixed module name. On Zenity-only media select
        # its companion in this unit's private mount namespace, not on disk.
        args.append(f"--property=BindReadOnlyPaths={BUNDLES}-legacy:{BUNDLES}")
    args.extend("--setenv=" + k + "=" + v for k, v in env.items())
    # No shell interpolation, caller-selected arguments or persistent grant.
    subprocess.run(
        args + ["--", "/bin/bash", OEM, "--first-login-bundle-manager"],
        check=True,
        timeout=30,
    )
    pid = int(
        subprocess.check_output(
            ["systemctl", "show", unit, "-p", "MainPID", "--value"], timeout=10
        )
    )
    for _ in range(120):
        if pid <= 1 or not Path(f"/proc/{pid}").exists():
            break
        if picker_running(pid):
            return
        time.sleep(1)
    subprocess.run(["systemctl", "stop", "--no-block", unit], check=False, timeout=10)
    raise RuntimeError("OEM picker did not start; see journalctl -b -u " + unit)


def wallpaper(desktop):
    def run(*args):
        return subprocess.run(
            args, check=True, timeout=10, stdout=subprocess.PIPE
        ).stdout.decode()

    if "kde" in desktop or "plasma" in desktop:
        run("plasma-apply-wallpaperimage", LIGHT)
    elif "xfce" in desktop:
        keys = run("xfconf-query", "-c", "xfce4-desktop", "-l").splitlines()
        images = [key for key in keys if key.endswith(("/last-image", "/image-path"))]
        # A fresh xfdesktop can use its compiled default with no keys yet.
        if not images and shutil.which("xrandr"):
            outputs = run("xrandr", "--listactivemonitors").splitlines()[1:]
            images = [
                f"/backdrop/screen0/monitor{line.split()[-1]}/workspace0/last-image"
                for line in outputs
                if line.strip()
            ]
        if not images:
            raise RuntimeError("Waiting for xfdesktop")
        for key in images:
            run(
                "xfconf-query",
                "-c",
                "xfce4-desktop",
                "-p",
                key,
                "--create",
                "-t",
                "string",
                "-s",
                LIGHT,
            )
    elif "lxqt" in desktop:
        run("pcmanfm-qt", "--set-wallpaper=" + LIGHT)
    elif "lxde" in desktop:
        run("pcmanfm", "--set-wallpaper=" + LIGHT)
    elif "sway" in desktop:
        run("swaymsg", "output", "*", "bg", LIGHT, "fill")
    elif "i3" in desktop:
        run("feh", "--bg-fill", LIGHT)
    elif "mate" in desktop:
        run("gsettings", "set", "org.mate.background", "picture-filename", LIGHT)
    else:
        schema = (
            "org.cinnamon.desktop.background"
            if "cinnamon" in desktop
            else "org.gnome.desktop.background"
        )
        run("gsettings", "set", schema, "picture-uri", "file://" + LIGHT)
        if "picture-uri-dark" in run("gsettings", "list-keys", schema).splitlines():
            run("gsettings", "set", schema, "picture-uri-dark", "file://" + DARK)


def session(user):
    if (
        os.getuid() == 0
        or pwd.getpwuid(os.getuid()).pw_name != user
        or not Path("/run/rtd-first-login.conf").exists()
        or not (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY"))
    ):
        return
    runtime = Path(f"/run/user/{os.getuid()}")
    try:
        (runtime / "rtd-first-login").touch(exist_ok=False)
    except FileExistsError:
        return
    desktop = ":".join(
        os.getenv(k, "") for k in ("XDG_CURRENT_DESKTOP", "DESKTOP_SESSION")
    ).lower()
    branded = False
    for _ in range(5):
        try:
            wallpaper(desktop)
            branded = True
            break
        except (OSError, RuntimeError, subprocess.SubprocessError) as error:
            print("RTD wallpaper:", error, file=sys.stderr)
            time.sleep(2)
    if branded:
        # Some minimal desktops do not import the graphical environment into
        # their user manager. Export only the display keys used by the helper.
        keys = [k for k in ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY") if os.getenv(k)]
        subprocess.run(
            ["systemctl", "--user", "import-environment", *keys], check=True, timeout=10
        )
        (runtime / "rtd-desktop-started").touch()


if __name__ == "__main__":
    {"stage": stage, "boot": boot, "session": session}[sys.argv[1]](*sys.argv[2:])
