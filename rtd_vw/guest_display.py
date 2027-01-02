#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  guest_display.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      One-shot GNOME/Wayland display adjustment sent through QGA on request.
#:: Value:        Fit the display without changing saved monitor configuration.
#:: Usage:        Sent by Workstation; do not run directly on the desktop host.
#:: Examples:     rtd-workstation  # Console: fit the guest display
#:: Dependencies: Guest Python, a GNOME session and QEMU guest agent.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""One-shot GNOME/Wayland display adjustment sent through QGA on request.

This module runs inside the guest, independently of its RTD installation.
Do not install daemons, change saved settings or guess a monitor layout.
"""

import os
import pwd
import re
import subprocess
import sys


def temporary_layout(state, width, height):
    """Match only the current SPICE hint; never apply an obsolete resize."""
    serial, monitors, logical, properties = state
    if len(monitors) != 1 or len(logical) != 1:
        return None
    spec, modes, _ = monitors[0]
    x, y, scale, transform, primary, outputs, _ = logical[0]
    if (
        not re.fullmatch(r"Virtual-?\d+", spec[0], re.IGNORECASE)
        or outputs != [spec]
        or not primary
        or transform != 0
    ):
        return None

    for mode, w, h, _, _, scales, flags in modes:
        if (w, h) != (width, height) or not flags.get("is-preferred"):
            continue
        if flags.get("is-current"):
            return ()
        if scale not in scales:
            return None
        return (
            serial,
            [(x, y, scale, transform, primary, [(spec[0], mode, {})])],
            properties,
        )

    return None


def session_uid():
    """Resolve the account running the desktop session."""
    def loginctl(*args):
        """Query session metadata through loginctl."""
        return subprocess.check_output(
            ["/usr/bin/loginctl", *args], timeout=3, universal_newlines=True
        ).strip()

    session = loginctl("show-seat", "seat0", "-p", "ActiveSession", "--value")
    if not re.fullmatch("[a-zA-Z0-9]+", session):
        return None
    info = loginctl("show-session", session)
    values = dict(line.split("=", 1) for line in info.splitlines() if "=" in line)
    required = {
        "Class": "user",
        "Active": "yes",
        "Remote": "no",
        "LockedHint": "no",
        "Type": "wayland",
        "Seat": "seat0",
    }
    if any(values.get(k) != v for k, v in required.items()):
        return None
    return int(values["User"])


def fit(width, height):
    """Request a temporary display size in the guest session."""
    uid = session_uid()
    if not uid:
        return 2
    user = pwd.getpwuid(uid)
    # QGA starts with system privileges. Drop them before loading graphical
    # bindings or contacting the desktop user's D-Bus service.
    os.chdir("/")
    os.setgroups([])
    os.setgid(user.pw_gid)
    os.setuid(uid)
    runtime = f"/run/user/{uid}"
    os.environ.clear()
    os.environ.update(
        HOME=user.pw_dir,
        USER=user.pw_name,
        PATH="/usr/bin:/bin",
        XDG_RUNTIME_DIR=runtime,
        DBUS_SESSION_BUS_ADDRESS="unix:path=" + runtime + "/bus",
    )
    from gi.repository import Gio, GLib

    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    name = "org.gnome.Mutter.DisplayConfig"

    def call(method, params=None):
        """Call the display service in the selected session."""
        return bus.call_sync(
            name,
            "/org/gnome/Mutter/DisplayConfig",
            name,
            method,
            params,
            None,
            Gio.DBusCallFlags.NO_AUTO_START,
            3000,
        ).unpack()

    layout = temporary_layout(call("GetCurrentState"), width, height)
    if layout is None:
        return 3
    if layout:
        serial, logical, properties = layout
        options = {}
        if properties.get("supports-changing-layout-mode"):
            options["layout-mode"] = GLib.Variant("u", properties["layout-mode"])
        # Method 1 is temporary. Mutter rejects stale configuration serials.
        call(
            "ApplyMonitorsConfig",
            GLib.Variant("(uua(iiduba(ssa{sv}))a{sv})", (serial, 1, logical, options)),
        )
    return 0


if __name__ == "__main__":
    sys.exit(fit(int(sys.argv[1]), int(sys.argv[2])))
