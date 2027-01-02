#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  rdp.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      Check one guest endpoint on demand and hand the session to Remmina.
#:: Value:        Avoid scanning unrelated hosts when opening a guest session.
#:: Usage:        Use through the Workstation launcher as the desktop user.
#:: Examples:     rtd-workstation
#:: Dependencies: Python 3.11+ and the Workstation runtime declared in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""Check one guest endpoint on demand and hand the session to Remmina."""

import os
import platform
import shutil
import subprocess
import tempfile
import time
from contextlib import closing
from pathlib import Path

from gi.repository import Gio

from . import console, services, store, transport
from .guest_address import GuestAddress
from .widgets import (
    GLib,
    Gtk,
    button,
    confirm,
    detail,
    fit_window,
    label,
    message,
    pack,
    scroll,
    spread,
)


def preference_key(uri, uid):
    """Derive the per-guest connection preference key."""
    return f"rdp:{uri}/{uid}"


def client_ready():
    """Split packages can leave the Remmina executable without an RDP plugin."""
    client = shutil.which("remmina")
    if not client:
        return False
    prefix = Path(client).resolve().parent.parent
    return any(
        plugin.is_file()
        for pattern in ("lib*/remmina/plugins", "lib/*/remmina/plugins")
        for plugin in prefix.glob(pattern + "/remmina-plugin-rdp.so")
    )


def package_command(release):
    """Only allow fixed system package transactions, never guest-provided input."""
    family = (release.get("ID", "") + " " + release.get("ID_LIKE", "")).lower().split()

    for distro in family:
        if distro in ("debian", "ubuntu", "linuxmint", "pop", "raspbian"):
            return [
                "/usr/bin/apt-get",
                "install",
                "-y",
                "--no-remove",
                "remmina",
                "remmina-plugin-rdp",
            ]
        if distro in ("fedora", "rhel", "centos", "rocky", "almalinux", "ol", "nobara"):
            return ["/usr/bin/dnf", "install", "-y", "remmina", "remmina-plugins-rdp"]
        if distro.startswith(("suse", "opensuse", "sles", "sled")):
            return [
                "/usr/bin/zypper",
                "--non-interactive",
                "install",
                "remmina",
                "remmina-plugin-rdp",
            ]

    raise ValueError(
        "Install Remmina with its RDP plugin using your distribution’s package manager."
    )


def install_client(parent):
    """Request consent before launching a package manager in a local PTY."""
    command = package_command(platform.freedesktop_os_release())
    prefix = []
    if os.geteuid() != 0:
        helper = next(
            (p for p in ("/usr/bin/pkexec", "/usr/bin/sudo") if os.access(p, os.X_OK)),
            None,
        )
        if not helper:
            raise ValueError("Run as administrator in a terminal: " + " ".join(command))
        prefix = [helper]
    if not confirm(
        parent,
        "Install Remote Desktop support?",
        "Remmina or its RDP plugin is missing on this workstation. Install the following packages from your configured repositories?\n\n"
        + " ".join(command[-2:])
        + "\n\nAdministrator authentication may be required. The guest will not be changed.",
        "Install",
        False,
    ):
        return False
    dialog = Gtk.Dialog(
        title="Installing Remote Desktop support", transient_for=parent, modal=True
    )
    fit_window(dialog, 740, 420)
    close = dialog.add_button("Close", Gtk.ResponseType.CLOSE)
    close.set_sensitive(False)
    dialog.set_deletable(False)
    status = detail("Waiting for the package manager…")
    status.set_margin_start(10)

    def finished(error=None):
        """Handle completion of the RDP handoff."""
        if close.get_sensitive():
            return
        status.set_text(
            error
            or (
                "Remote Desktop support is ready."
                if client_ready()
                else "RDP support is still missing. Check the package output above."
            )
        )
        dialog.set_deletable(True)
        close.set_sensitive(True)

    def started(term, pid, error, *_):
        """Track the launched desktop client."""
        if error:
            finished(str(error))

    try:
        terminal = console.terminal(argv=prefix + command, started=started)
        terminal.connect(
            "child-exited",
            lambda _term, code: finished(
                "Installation cancelled or failed. Check the output above."
                if code
                else None
            ),
        )
        area = dialog.get_content_area()
        area.pack_start(scroll(terminal), True, True, 0)
        pack(area, status)
        dialog.show_all()
        terminal.grab_focus()
        dialog.connect("delete-event", lambda *_: not close.get_sensitive())
        dialog.run()
        return client_ready()
    finally:
        dialog.destroy()


def endpoint(host, port):
    """Validate the address and port before using them in a command or profile."""
    port = port.strip()
    if not (
        port.isascii()
        and port.isdecimal()
        and len(port) <= 5
        and 1 <= int(port) <= 65535
    ):
        raise ValueError("Enter an RDP port between 1 and 65535 (usually 3389).")
    try:
        dest = transport.address(transport.ssh_uri(host, "", port, "system"))
    except ValueError as exc:
        raise ValueError(
            "Enter a guest IP address or hostname without a port or username."
        ) from exc
    return dest.hostname, dest.port


def check_port(uri, host, port, tunnel):
    """Probe the chosen Remote Desktop endpoint."""
    if tunnel and not transport.address(uri):
        raise ValueError("Select an SSH host to use a tunnel.")
    route = uri if tunnel else "qemu:///system"
    source = "the virtualization host" if tunnel else "this workstation"
    try:
        available = transport.check_guest_ports(route, {"rdp": (host, port)})
    except subprocess.TimeoutExpired as exc:
        raise ValueError(
            f"Timed out checking {host} from {source}. Check the address and network route."
        ) from exc
    except (subprocess.CalledProcessError, ValueError, OSError) as exc:
        raise ValueError(
            f"Could not run the port check from {source}. Check SSH access and Python 3."
            if tunnel
            else "Could not run the local port check."
        ) from exc
    if "rdp" not in available:
        raise ValueError(
            f"Cannot reach {host} on TCP port {port} from {source}. Check Remote Desktop, the port and the guest firewall."
        )


def profile(uri, host, port, tunnel):
    """Let Remmina own the tunnel lifetime, including when a client is already open."""
    address, number = endpoint(host, str(port))
    target = f"[{address}]:{number}" if ":" in address else f"{address}:{number}"
    settings = GLib.KeyFile()
    settings.set_string("remmina", "name", f"RTD · {target}")
    settings.set_string("remmina", "protocol", "RDP")
    settings.set_string("remmina", "server", target)
    settings.set_integer("remmina", "disablepasswordstoring", 1)
    if tunnel:
        remote = transport.address(uri)
        if not remote:
            raise ValueError("Select an SSH host to use a tunnel.")
        settings.set_integer("remmina", "ssh_tunnel_enabled", 1)
        settings.set_string(
            "remmina", "ssh_tunnel_server", remote.netloc.split("@")[-1]
        )
        if remote.username:
            settings.set_string("remmina", "ssh_tunnel_username", remote.username)
        settings.set_integer("remmina", "ssh_tunnel_auth", 3)  # automatic public key
        settings.set_integer("remmina", "ssh_tunnel_stricthostkeycheck", 1)
        settings.set_integer("remmina", "ssh_tunnel_loopback", 0)
    return settings.to_data()[0]


def launch(owner, uri, host, port, tunnel):
    """Open the guest connection with Remmina."""
    client = shutil.which("remmina")
    if not client:
        raise ValueError(
            "Install Remmina and its RDP plugin on this workstation, then try again."
        )
    # A running Remmina may delegate via D-Bus and exit before the profile is
    # read. Keep it briefly in a private directory, not the user's saved profiles.
    folder = tempfile.TemporaryDirectory(prefix="rtd-rdp-")
    try:
        path = Path(folder.name) / "guest.remmina"
        path.touch(mode=0o600)
        path.write_text(profile(uri, host, port, tunnel), encoding="utf-8")
        process = Gio.Subprocess.new(
            [client, "-c", str(path)], Gio.SubprocessFlags.NONE
        )
    except Exception:
        folder.cleanup()
        raise
    GLib.timeout_add_seconds(60, folder.cleanup)

    def finished(proc, result):
        """Report the result of the launch request."""
        try:
            proc.wait_check_finish(result)
        except GLib.Error as exc:
            if owner.get_visible():
                owner.notify(
                    "Remmina exited with an error. Check its RDP plugin.", str(exc)
                )

    process.wait_check_async(None, finished)


class RemoteDesktop(Gtk.Dialog):
    """Only enable Connect after the selected address, port and route respond."""

    def __init__(self, owner, pair, name):
        """Initialize the connection form from guest settings."""
        h, uid = pair
        super().__init__(
            title="Remote Desktop (RDP)",
            transient_for=owner,
            modal=True,
            destroy_with_parent=True,
        )
        self.owner, self.pair, self.name_ = owner, pair, name
        self.uri = owner.hosts[h]
        self.key = preference_key(self.uri, uid)
        saved = store.get(self.key, {})
        self.closed = False
        self.pending = False
        self.checked = None
        self.connect("destroy", self._closed)
        self.add_button("Cancel", Gtk.ResponseType.CANCEL)
        self.accept = self.add_button("Connect", Gtk.ResponseType.OK)
        self.accept.get_style_context().add_class("suggested-action")
        self.accept.set_sensitive(False)
        area = self.get_content_area()
        area.set_border_width(18)
        area.set_spacing(12)
        self.picker = GuestAddress(owner, pair, name, "rdp", saved.get("host", ""))
        self.address = self.picker.entry
        self.address.set_placeholder_text("Guest IP address or hostname")
        self.port = Gtk.Entry(text=str(saved.get("port", 3389)), width_chars=7)
        self.port.get_accessible().set_name("RDP port")
        self.jump = Gtk.CheckButton(
            label="Use SSH tunnel through " + owner.host_label(h)
        )
        pack(
            area,
            detail(f"Guest: {name}  ·  Host: {owner.host_label(h)}"),
            spread(label("Guest address"), self.picker),
            self.picker.hint,
            spread(label("RDP port"), self.port),
        )
        if transport.address(self.uri):
            self.jump.set_active(saved.get("tunnel", True))
            pack(area, self.jump)
        self.status = detail("Waiting for a guest address.")
        self.status.set_max_width_chars(43)
        self.retry = button("Check port", self.check)
        self.install = button("Install RDP Support…", self.install_support)
        self.install.set_no_show_all(True)
        self.install.set_visible(not client_ready())
        pack(
            area,
            spread(self.status, self.retry),
            self.install,
            detail(
                "Opens Remmina in a separate window. Verify the guest certificate and sign in there."
            ),
        )
        self.address.connect("changed", self.changed)
        self.port.connect("changed", self.changed)
        self.jump.connect("toggled", self.changed)
        self.show_all()
        self.address.grab_focus()
        self.edited = False
        self.picker.on_suggestion = self.suggest
        self.picker.lookup()

    def _closed(self, *_):
        """Cancel work when the connection window closes."""
        self.closed = True

    def install_support(self):
        """Offer installation of missing RDP support."""
        try:
            if not client_ready() and not install_client(self):
                return
        except (ValueError, OSError, GLib.Error) as exc:
            message(self, exc)
            return
        self.install.hide()
        if not self.pending and self.address.get_text():
            self.check()

    def current(self):
        """Read the current endpoint selection."""
        h, _ = self.pair
        vm = self.owner.vm(*self.pair)
        return (
            self.owner.hosts.get(h) == self.uri
            and services.permitted(vm, "rdp")
            and vm["name"] == self.name_
            and self.pair not in self.owner.busy
        )

    def suggest(self, addresses):
        """Suggest a discovered guest address."""
        if self.closed or self.pending or self.edited:
            return
        value = self.address.get_text().strip()
        if value and (not addresses or value in addresses):
            self.check()
        else:
            self.status.set_text("Confirm the guest address and check the port.")

    def changed(self, *_):
        """Invalidate previous connection checks after an edit."""
        if self.picker.updating:
            return
        self.edited = True
        self.checked = None
        self.accept.set_sensitive(False)
        self.status.set_text("Check this address and port before connecting.")

    def values(self):
        """Validate and collect the connection fields."""
        return (
            *endpoint(self.address.get_text(), self.port.get_text()),
            self.jump.get_active(),
        )

    def check(self, connect=False):
        """Request a reachability check."""
        if self.pending or self.closed:
            return
        if not self.current():
            self.status.set_text("Guest or host changed. Close this window and retry.")
            return
        try:
            target = self.values()
        except ValueError as exc:
            self.status.set_text(str(exc))
            return
        self.pending = True
        self.checked = None
        self.accept.set_sensitive(False)
        self.status.set_text(f"Checking TCP port {target[1]}…")
        fields = (self.picker, self.port, self.jump, self.retry)

        for field in fields:
            field.set_sensitive(False)

        uri, name, uid = self.uri, self.name_, self.pair[1]

        def work():
            """Probe the endpoint outside the GTK thread."""
            with closing(transport.connect(uri)) as conn:
                services.domain(conn, name, uid, "rdp")
            check_port(uri, *target)

        def finish(error=None):
            """Display the connection result."""
            if self.closed:
                return
            self.pending = False

            for field in fields:
                field.set_sensitive(True)

            if not self.current():
                self.status.set_text(
                    "Guest or host changed. Close this window and retry."
                )
            elif error:
                self.status.set_text(error)
            elif self.values() == target:
                self.checked = (target, time.monotonic())
                self.status.set_text(f"TCP port {target[1]} is reachable.")
                available = client_ready()
                self.install.set_visible(not available)
                self.accept.set_sensitive(available)
                if connect and available:
                    self.response(Gtk.ResponseType.OK)

        self.owner.async_call(
            work, finish, lambda error: finish(error or "Port check failed.")
        )

    def present_connection(self):
        """Open the guest’s Remote Desktop dialog."""
        try:

            while self.run() == Gtk.ResponseType.OK:
                if not self.current():
                    self.status.set_text(
                        "Guest or host changed. Close this window and retry."
                    )
                    self.accept.set_sensitive(False)
                    continue
                target = self.values()
                if (
                    not self.checked
                    or self.checked[0] != target
                    or time.monotonic() - self.checked[1] > 10
                ):
                    self.check(connect=True)
                    continue
                try:
                    if not client_ready():
                        self.install.show()
                        self.accept.set_sensitive(False)
                        continue
                    launch(self.owner, self.uri, *target)
                except (OSError, ValueError, GLib.Error) as exc:
                    self.status.set_text(str(exc))
                    continue
                host, port, tunnel = target
                store.put(self.key, {"host": host, "port": port, "tunnel": tunnel})
                return

        finally:
            self.destroy()
