"""Embedded displays. Forward a libvirt graphics socket, never a public port."""

import inspect
import os
import socket
import time
import threading
import xml.etree.ElementTree as ET
from contextlib import closing

import gi
import libvirt

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GtkVnc", "2.0")
gi.require_version("SpiceClientGLib", "2.0")
gi.require_version("SpiceClientGtk", "3.0")
gi.require_version("Vte", "2.91")
from gi.repository import (
    Gdk,
    Gio,
    GLib,
    GObject,
    Gtk,
    GtkVnc,
    SpiceClientGLib,
    SpiceClientGtk,
    Vte,
)

from . import background, services, terminal_fonts, transport


def _graphics_bridge():
    """Standalone SSH payload. Only the initial SPICE channel owns the lease."""
    import errno
    import os
    import select
    import socket
    import struct
    import sys

    try:
        import libvirt
    except ImportError:
        sys.exit(79)

    uuid, uri, role = sys.argv[1:]
    address = f"\0rtd-vw.spice.{os.getuid()}.{uuid}"
    request = f"take-over {uri} {uuid}\n".encode()

    def same_account(peer):
        # Abstract sockets have no filesystem ACLs. Verify both ends in-kernel.
        credentials = peer.getsockopt(
            socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("iII")
        )
        return struct.unpack("iII", credentials)[1] == os.getuid()

    def receive(peer, expected):
        data = b""
        while len(data) < len(expected):
            part = peer.recv(len(expected) - len(data))
            if not part:
                return False
            data += part
        return data == expected

    lease = None
    transfer = False
    if role in ("spice-main", "spice-takeover"):
        lease = socket.socket(socket.AF_UNIX)
        try:
            lease.bind(address)
        except OSError as exc:
            if exc.errno != errno.EADDRINUSE:
                raise
            if role != "spice-takeover":
                sys.exit(75)
            transfer = True
        else:
            # No cooperating viewer: never turn a takeover into an ordinary
            # connection that can displace an old auto-reconnecting client.
            if role == "spice-takeover":
                sys.exit(78)

    # Check access before asking the previous viewer to release anything.
    # No SPICE handshake is forwarded until the lease belongs to this process.
    conn = libvirt.open(uri)
    dom = conn.lookupByUUIDString(uuid)
    if not hasattr(dom, "openGraphicsFD"):
        sys.exit(79)
    graphics = socket.socket(
        fileno=dom.openGraphicsFD(0, libvirt.VIR_DOMAIN_OPEN_GRAPHICS_SKIPAUTH)
    )
    if transfer:
        try:
            with socket.socket(socket.AF_UNIX) as peer:
                peer.settimeout(3)
                peer.connect(address)
                if not same_account(peer):
                    sys.exit(77)
                peer.sendall(request)
                if not receive(peer, b"released\n"):
                    sys.exit(77)
            # If a third viewer raced us, don't evict it on the same confirmation.
            lease.bind(address)
        except OSError:
            sys.exit(77)
    inputs = [0, graphics]
    if lease is not None:
        lease.listen(1)
        inputs.append(lease)
    while True:
        for source in select.select(inputs, [], [])[0]:
            if source is lease:
                peer, _ = lease.accept()
                with peer:
                    peer.settimeout(1)
                    try:
                        if not same_account(peer) or not receive(peer, request):
                            continue
                    except OSError:
                        continue
                    lease.close()
                    try:
                        peer.sendall(b"released\n")
                    finally:
                        sys.exit(76)
            chunk = os.read(0, 65536) if source == 0 else graphics.recv(65536)
            if not chunk:
                return
            if source == 0:
                graphics.sendall(chunk)
            else:
                sys.stdout.buffer.write(chunk)
                sys.stdout.buffer.flush()


BRIDGE = inspect.getsource(_graphics_bridge) + "\n_graphics_bridge()"


def monitor_layout(root):
    # Virtio uses one SPICE display channel per scanout. QXL multiplexes
    # several monitors on one channel per video device.
    layout = []
    for model in root.findall("devices/video/model"):
        count = max(1, min(16, int(model.get("heads", "1"))))
        if model.get("type") == "virtio":
            layout.extend([1] * count)
        else:
            layout.append(count)
    return tuple(layout) or (1,)


def graphics(uri, name, uuid=None):
    with closing(transport.connect(uri)) as conn:
        dom = services.domain(conn, name, uuid, "console")
        root = ET.fromstring(dom.XMLDesc())
        node = root.find("devices/graphics")
        if node is None or node.get("type") not in ("spice", "vnc"):
            raise ValueError("No SPICE or VNC display")
        return node.get("type"), dom.UUIDString(), monitor_layout(root)


def stream(
    uri,
    uuid,
    children,
    cancelled=None,
    on_exit=None,
    *,
    takeover=False,
    protocol="spice",
):
    if transport.address(uri):
        viewer, peer = socket.socketpair()
        with viewer, peer:
            launcher = Gio.SubprocessLauncher.new(Gio.SubprocessFlags.NONE)
            try:
                launcher.take_stdin_fd(os.dup(peer.fileno()))
                launcher.take_stdout_fd(os.dup(peer.fileno()))
                role = "channel"
                if on_exit and protocol == "spice":
                    role = "spice-takeover" if takeover else "spice-main"
                proc = launcher.spawnv(
                    transport.python(uri, BRIDGE, uuid, transport.target_uri(uri), role)
                )
            finally:
                launcher.close()
            children.append(proc)
            if on_exit:

                def finished(child, result):
                    child.wait_finish(result)
                    if child.get_if_exited() and child.get_exit_status() in (
                        2,
                        75,
                        76,
                        77,
                        78,
                        79,
                        127,
                    ):
                        on_exit(child.get_exit_status())

                proc.wait_async(None, finished)
            return viewer.detach()
    # SPICE must receive its socket during the open-fd signal. Return the
    # viewer end immediately, then pass the peer to libvirt in a worker.
    # No proxy copy loop: QEMU owns its own reference after openGraphics.
    viewer, peer = socket.socketpair()

    def attach():
        with peer:
            if cancelled is not None and cancelled.is_set():
                return
            try:
                with closing(transport.connect(uri)) as conn:
                    dom = conn.lookupByUUIDString(uuid)
                    if cancelled is not None and cancelled.is_set():
                        return
                    dom.openGraphics(
                        0, peer.fileno(), libvirt.VIR_DOMAIN_OPEN_GRAPHICS_SKIPAUTH
                    )
            except (libvirt.libvirtError, OSError):
                # Closing the peer signals failure to this attempt only.
                return

    with viewer:
        if not background.graphics.submit(attach):
            peer.close()
            raise RuntimeError("Display connection queue full")
        return viewer.detach()


class Display(Gtk.Box):
    """One UUID-bound viewer. Replace the whole transport on each retry."""

    def __init__(
        self, uri, uuid, protocol, heads=(1,), title="Console", allowed=lambda: True
    ):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.uri, self.uuid, self.protocol = uri, uuid, protocol
        self.title, self.allowed = title, allowed
        self.heads = heads
        self.children_ = []
        self.cancelled = threading.Event()
        self.session = self.view = self.gtk_session = self.audio = self.main = None
        self.windows = {}
        self.channels = {}
        self.wanted = set()
        self.timer = self.watchdog = self.attempt = 0
        self.closed = False
        self.paused = False
        self.established = self.last_drop = None
        self.problem = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=12,
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
            margin=18,
        )
        self.problem.set_no_show_all(True)
        self.explanation = Gtk.Label(
            wrap=True, max_width_chars=52, justify=Gtk.Justification.CENTER
        )
        self.problem.add(self.explanation)
        retry_button = Gtk.Button(label="Reconnect", halign=Gtk.Align.CENTER)
        retry_button.connect("clicked", self.restart)
        actions = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER)
        actions.add(retry_button)
        self.takeover_button = Gtk.Button(label="Take Over Console…")
        self.takeover_button.connect("clicked", self.take_over)
        actions.add(self.takeover_button)
        self.problem.add(actions)
        actions.show()
        self.explanation.show()
        retry_button.show()
        self.pack_start(self.problem, True, True, 0)
        self.usb_dialog = None
        self.status = Gtk.Label(xalign=0, ellipsize=3)
        self.options = Gtk.MenuButton(label="Console Options")
        menu = Gtk.Menu()

        def option(title, active, handler):
            item = Gtk.CheckMenuItem(label=title, active=active)
            item.connect("toggled", handler)
            menu.append(item)
            return item

        self.resize_timer = 0
        self.last_size = None
        self.scale_modes = {}
        scale = Gtk.MenuItem(label="Scale Display")
        submenu = Gtk.Menu()
        scale.set_submenu(submenu)
        menu.append(scale)
        group = None
        for mode in ("Always", "Only when Fullscreen", "Never"):
            item = Gtk.RadioMenuItem.new_with_label_from_widget(group, mode)
            group = self.scale_modes[mode] = item
            item.connect("toggled", self.update_scaling)
            submenu.append(item)
        if protocol == "spice":
            submenu.append(Gtk.SeparatorMenuItem())
            self.auto_resize = Gtk.CheckMenuItem(
                label="Auto resize VM with window", active=True
            )
            self.auto_resize.connect("toggled", self.resize_changed)
            submenu.append(self.auto_resize)
            self.resize_hint()
        self.connect("size-allocate", self.queue_resolution)
        self.connect("map", self.queue_resolution)
        self.retry = option("Reconnect Automatically", True, self.retry_changed)
        self.takeover_item = None
        if protocol == "spice" and transport.address(uri):
            self.takeover_item = Gtk.MenuItem(label="Take Over Console…")
            self.takeover_item.set_sensitive(False)
            self.takeover_item.connect("activate", self.take_over)
            menu.append(self.takeover_item)
        if protocol == "spice":
            self.clip = option(
                "Share Clipboard While Focused", False, self.sync_clipboard
            )
            self.clip.set_tooltip_text(
                "Requires a graphical guest session with the SPICE agent. Share only with a trusted guest."
            )
            self.sound = option("Guest Audio", True, self.restart)
            self.mic = option("Share Microphone", False, self.restart)
            for item in (self.sound, self.mic):
                item.set_tooltip_text(
                    "Changing audio reconnects the display and releases shared USB devices."
                )
            self.usb = Gtk.MenuItem(label="USB Devices…")
            self.usb.connect("activate", self.choose_usb)
            menu.append(self.usb)
            self.monitors = {}
            for channel, count in enumerate(heads):
                for monitor in range(count):
                    key = (channel, monitor)
                    if key == (0, 0):
                        continue
                    self.monitors[key] = option(
                        f"Show Monitor {len(self.monitors) + 2}",
                        False,
                        lambda w, k=key: self.toggle_monitor(k, w.get_active()),
                    )
            if not self.monitors:
                menu.append(
                    Gtk.MenuItem(label="One monitor configured", sensitive=False)
                )
        menu.show_all()
        self.options.set_popup(menu)
        self.connect("destroy", self.stop)
        self.start()

    def report(self, text):
        self.status.set_text(text)
        self.status.set_tooltip_text(text)

    def start(self, *, takeover=False):
        self.timer = 0
        if self.closed:
            return False
        self.cleanup()
        self.cancelled = threading.Event()
        self.established = None
        self.paused = False
        self.problem.hide()
        self.takeover_button.hide()
        if self.takeover_item is not None:
            self.takeover_item.set_sensitive(False)
        self.requesting_takeover = takeover
        self.takeover_once = takeover
        self.report("Connecting…")
        try:
            if not self.allowed():
                raise RuntimeError("Waiting for the machine")
            self.watchdog = GLib.timeout_add_seconds(25, self.timed_out)
            if self.protocol == "vnc":
                view = self.view = GtkVnc.Display.new()
                self.track_scaling(view)
                view.set_force_size(False)
                view.set_pointer_grab(True)
                view.set_keyboard_grab(True)
                view.connect(
                    "vnc-initialized",
                    lambda w: self.ready() if self.view is w else None,
                )
                view.connect(
                    "vnc-disconnected",
                    lambda w: self.lost() if self.view is w else None,
                )
                self.pack_start(view, True, True, 0)
                view.show()
                if not view.open_fd(self.fd()):
                    raise RuntimeError("VNC connection failed")
            else:
                self.spice()
        except Exception as exc:
            self.lost(str(exc))
        return False

    def fd(self):
        if not self.children_ and transport.address(self.uri):
            attempt = self.cancelled

            def bridge_ended(status):
                if self.closed or attempt is not self.cancelled:
                    return
                if status in (2, 127):
                    self.pause_retries(
                        "Remote Python unavailable",
                        "Check that the SSH account can run python3 -I on the host. "
                        "The console bridge needs Python 3.6 or later.",
                    )
                elif status == 79:
                    self.pause_retries(
                        "Remote libvirt bindings unavailable",
                        "Install the host’s Python 3 libvirt bindings with graphics support. "
                        "Check that python3 -I can import libvirt, then reconnect.",
                    )
                elif status == 75:
                    self.pause_retries(
                        "Console already in use",
                        "This guest is open in another RTD viewer. Close that view or take control here. The VM will keep running.",
                        offer_takeover=True,
                    )
                elif status == 76:
                    self.pause_retries(
                        "Console moved",
                        "Another workstation took control of this console. Automatic reconnect is paused. The VM is still running.",
                    )
                elif status == 78:
                    self.pause_retries(
                        "No compatible viewer found",
                        "Older viewers cannot release the console remotely. "
                        "On the other workstation, choose Views → Close View. "
                        "If it is already closed, reconnect here.",
                    )
                else:
                    self.pause_retries(
                        "Could not take over the console",
                        "The other viewer did not release this console. Close its view or update both workstations, then reconnect.",
                    )

            takeover, self.takeover_once = self.takeover_once, False
            return stream(
                self.uri,
                self.uuid,
                self.children_,
                attempt,
                bridge_ended,
                takeover=takeover,
                protocol=self.protocol,
            )
        return stream(self.uri, self.uuid, self.children_, self.cancelled)

    def spice(self):
        session = self.session = SpiceClientGLib.Session.new()
        session.props.enable_audio = self.sound.get_active() or self.mic.get_active()
        session.props.enable_usbredir = True
        self.gtk_session = SpiceClientGtk.GtkSession.get(session)
        self.gtk_session.props.auto_clipboard = False
        self.gtk_session.props.auto_usbredir = False
        GObject.GObject.connect(session, "channel-new", self.channel_new)
        GObject.GObject.connect(
            session,
            "disconnected",
            lambda s: self.lost() if s is self.session else None,
        )
        if session.props.enable_audio:
            self.audio = SpiceClientGLib.Audio.get(session, None)
        if not session.open_fd(self.fd()):
            raise RuntimeError("SPICE connection failed")

    def channel_new(self, session, channel):
        if session is not self.session:
            return
        S = SpiceClientGLib

        def supply(ch, tls):
            if session is not self.session:
                return
            if isinstance(ch, S.RecordChannel) and not self.mic.get_active():
                return
            if isinstance(ch, S.PlaybackChannel) and not self.sound.get_active():
                return
            try:
                ch.open_fd(self.fd())
            except Exception as exc:
                self.lost(str(exc))

        GObject.GObject.connect(channel, "open-fd", supply)
        if isinstance(channel, (S.MainChannel, S.DisplayChannel)):

            def event(ch, code):
                if session is not self.session:
                    return
                if isinstance(ch, S.MainChannel) and code == S.ChannelEvent.OPENED:
                    self.established = time.monotonic()
                elif int(code) >= int(S.ChannelEvent.CLOSED):
                    self.lost()

            GObject.GObject.connect(channel, "channel-event", event)
        if isinstance(channel, S.MainChannel):
            self.main = channel
            GObject.GObject.connect(channel, "main-agent-update", self.agent_changed)
        if isinstance(channel, S.DisplayChannel):
            cid = channel.props.channel_id
            self.channels[cid] = channel
            if cid == 0 and self.view is None:
                self.view = self.make_view((0, 0))
                self.pack_start(self.view, True, True, 0)
                self.view.connect("notify::ready", self.display_ready)
                self.view.show()
            for key in list(self.wanted):
                if key[0] == cid:
                    self.show_monitor(key)

    def make_view(self, key):
        cid, mid = key
        if cid < len(self.heads) and self.heads[cid] > 1:
            view = SpiceClientGtk.Display.new_with_monitor(self.session, cid, mid)
        else:
            view = SpiceClientGtk.Display.new(self.session, cid)
        self.track_scaling(view)
        view.props.resize_guest = self.auto_resize.get_active()
        for signal in ("notify::has-focus", "map", "unmap"):
            view.connect_after(signal, self.focus_changed)
        return view

    def display_ready(self, view, *_):
        if view is self.view and view.props.ready:
            self.ready()

    def focus_changed(self, *_):
        GLib.idle_add(self.sync_clipboard)
        return False

    def sync_clipboard(self, *_):
        if self.gtk_session:
            views = [self.view] + [w.get_child() for w in self.windows.values()]
            self.gtk_session.props.auto_clipboard = self.clip.get_active() and any(
                v and v.get_mapped() and v.has_focus() for v in views
            )
        return False

    def agent_changed(self, channel, *_):
        if self.main is not channel:
            return
        self.last_size = None
        self.resize_hint()
        if channel.props.agent_connected:
            for key in self.wanted:
                self.request_monitor(key, True)
            self.queue_resolution()

    def resize_hint(self):
        connected = self.main and self.main.props.agent_connected
        hint = (
            "Change the guest resolution to match the console."
            if connected
            else "Waiting for the SPICE agent. Install SPICE Guest Tools or spice-vdagent and sign in to the guest desktop."
        )
        self.auto_resize.set_tooltip_text(hint)
        if self.view and self.view.props.ready and not self.timer and not self.paused:
            self.report(
                "SPICE · Waiting for guest agent"
                if self.auto_resize.get_active() and not connected
                else "SPICE"
            )
            self.status.set_tooltip_text(hint)

    def resize_changed(self, item):
        for view in self.displays():
            view.props.resize_guest = item.get_active()
        self.last_size = None
        self.resize_hint()
        self.queue_resolution()

    def queue_resolution(self, *_):
        # The agent may appear after the last GTK allocation. Explicitly send
        # the viewport size then, not the current guest framebuffer dimensions.
        if self.resize_timer:
            GLib.source_remove(self.resize_timer)
            self.resize_timer = 0
        if (
            self.main
            and self.main.props.agent_connected
            and self.auto_resize.get_active()
        ):
            self.resize_timer = GLib.timeout_add(150, self.send_resolution)

    def send_resolution(self):
        self.resize_timer = 0
        if not (
            self.main
            and self.main.props.agent_connected
            and self.auto_resize.get_active()
            and self.view
            and self.get_mapped()
            and self.view.get_mapped()
        ):
            return False
        viewport = self.get_parent()
        area = viewport if isinstance(viewport, Gtk.Viewport) else self
        size = (area.get_allocated_width(), area.get_allocated_height())
        if min(size) > 1 and size != self.last_size:
            self.main.update_display(0, 0, 0, *size, False)
            self.main.update_display_enabled(0, True, False)
            if self.main.send_monitor_config():
                self.last_size = size
        return False

    def request_monitor(self, key, enabled):
        if not self.main or not self.main.props.agent_connected:
            return
        cid, mid = key
        index = sum(self.heads[:cid]) + mid
        if enabled:
            self.main.update_display(index, 1024 * index, 0, 1024, 768, False)
        self.main.update_display_enabled(index, enabled, True)

    def toggle_monitor(self, key, enabled):
        if enabled:
            self.wanted.add(key)
            self.show_monitor(key)
        else:
            self.wanted.discard(key)
            win = self.windows.pop(key, None)
            if win:
                win.destroy()
        self.request_monitor(key, enabled)

    def show_monitor(self, key):
        if key in self.windows or key[0] not in self.channels:
            return
        win = Gtk.Window(
            title=self.title
            + " · "
            + self.monitors[key].get_label().removeprefix("Show "),
            default_width=1024,
            default_height=768,
        )
        self.windows[key] = win
        view = self.make_view(key)
        win.add(view)

        def update(*_):
            win.set_title(
                self.title
                + " · "
                + self.monitors[key].get_label().removeprefix("Show ")
                + ("" if view.props.ready else " — Enable in guest display settings")
            )

        view.connect("notify::ready", update)
        update()
        win.connect("delete-event", lambda *_: self.monitors[key].set_active(False))
        win.show_all()

    def choose_usb(self, *_):
        from .widgets import message

        parent = self.get_toplevel()
        if not self.session:
            return message(parent, "Connect the display first.")
        try:
            manager = SpiceClientGLib.UsbDeviceManager.get(self.session)
            widget = SpiceClientGtk.UsbDeviceWidget.new(self.session, None)
        except (GLib.Error, TypeError) as exc:
            return message(parent, "USB redirection unavailable: " + str(exc))
        dialog = self.usb_dialog = Gtk.Dialog(
            title="USB Devices · " + self.title, transient_for=parent, modal=True
        )
        dialog.add_button("Close", Gtk.ResponseType.CLOSE)
        area = dialog.get_content_area()
        area.set_border_width(16)
        area.set_spacing(12)
        area.add(
            Gtk.Label(
                label="Selected devices leave this computer and connect to the guest.\nUnmount drives first. Devices are not shared again after reconnect."
            )
        )
        info = Gtk.Label()

        def update(*_):
            info.set_text(f"Free USB redirection slots: {manager.props.free_channels}")

        update()
        handler = manager.connect("notify::free-channels", update)
        area.add(info)
        area.add(widget)
        widget.connect("connect-failed", lambda w, dev, err: message(dialog, str(err)))
        dialog.show_all()
        dialog.run()
        manager.disconnect(handler)
        dialog.destroy()
        self.usb_dialog = None

    def ready(self):
        if self.paused or self.timer or self.closed:
            return
        self.requesting_takeover = False
        if self.protocol == "vnc":
            self.attempt = 0
        elif self.established is None:
            self.established = time.monotonic()
        if self.watchdog:
            GLib.source_remove(self.watchdog)
            self.watchdog = 0
        self.report(self.protocol.upper())
        if self.protocol == "spice":
            self.resize_hint()
            self.queue_resolution()

    def timed_out(self):
        self.watchdog = 0
        self.lost("Display timed out")
        return False

    def retry_changed(self, item):
        if not item.get_active() and self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
            self.report("Disconnected")
        elif item.get_active() and not self.view:
            self.restart()

    def pause_retries(self, title, explanation, *, offer_takeover=False):
        self.paused = True
        if self.takeover_item is not None:
            self.takeover_item.set_sensitive(offer_takeover)
            self.takeover_button.set_visible(offer_takeover)
        for timer in (self.timer, self.watchdog):
            if timer:
                GLib.source_remove(timer)
        self.timer = self.watchdog = 0
        self.report(title)
        self.explanation.set_text(explanation)
        self.problem.show()
        GLib.idle_add(self.cleanup_if_current, self.session, self.view)

    def lost(self, reason="Disconnected"):
        if self.closed or self.timer or self.paused:
            return
        if self.requesting_takeover:
            # The SSH exit callback can supply a more specific reason. Do not
            # automatically fall back to a normal connection in the meantime.
            self.pause_retries(
                "Takeover interrupted",
                "Check the other viewer and the connection before trying again.",
                offer_takeover=True,
            )
            return
        # Older RTD clients and other SPICE viewers do not take a lease.
        # Let one brief interruption recover, but don't fight another viewer
        # for the display by resetting the retry delay on every ready signal.
        if self.established is not None:
            now = time.monotonic()
            if now - self.established >= 15:
                self.attempt = 0
            elif (
                self.protocol == "spice"
                and self.retry.get_active()
                and self.last_drop is not None
                and now - self.last_drop < 20
            ):
                self.pause_retries(
                    "Reconnect paused",
                    "The display disconnected repeatedly. Take over from another updated RTD viewer, or close the older console with Views → Close View and reconnect."
                    if self.takeover_item is not None
                    else "The display disconnected repeatedly. Close any other viewer for this guest and check the host connection, then reconnect.",
                    offer_takeover=True,
                )
                return
            self.established = None
            self.last_drop = now
        if self.watchdog:
            GLib.source_remove(self.watchdog)
            self.watchdog = 0
        if self.retry.get_active():
            delay = min(30, 2 ** min(self.attempt, 5))
            self.attempt += 1
            self.timer = GLib.timeout_add_seconds(delay, self.start)
            self.report(f"Retry in {delay}s · {reason}")
        else:
            self.report(reason)
        # Do not destroy a channel while it is emitting a signal.
        GLib.idle_add(self.cleanup_if_current, self.session, self.view)

    def cleanup_if_current(self, session, view):
        if self.session is session and self.view is view:
            self.cleanup()
        return False

    def take_over(self, *_):
        from .widgets import confirm

        if (
            self.closed
            or not self.paused
            or self.takeover_item is None
            or not self.takeover_item.get_sensitive()
        ):
            return
        attempt = self.cancelled
        if (
            confirm(
                self.get_toplevel(),
                f"Take over {self.title}?",
                "An updated RTD viewer will disconnect and stop retrying. Its redirected USB devices will disconnect too. Older viewers must be closed manually. The VM will keep running.",
                "Take Over Console",
            )
            and not self.closed
            and attempt is self.cancelled
        ):
            self.attempt = 0
            self.last_drop = None
            self.start(takeover=True)

    def restart(self, *_):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        self.attempt = 0
        self.last_drop = None
        self.start()

    def cleanup(self):
        self.cancelled.set()
        if self.resize_timer:
            GLib.source_remove(self.resize_timer)
            self.resize_timer = 0
        self.last_size = None
        if self.watchdog:
            GLib.source_remove(self.watchdog)
            self.watchdog = 0
        if self.usb_dialog:
            self.usb_dialog.response(Gtk.ResponseType.CLOSE)
        session, view = self.session, self.view
        self.session = self.view = self.main = None
        if self.gtk_session:
            self.gtk_session.props.auto_clipboard = False
        self.channels.clear()
        for w in self.windows.values():
            w.destroy()
        self.windows.clear()
        if view:
            if not session:
                view.close()
            view.destroy()
        if session:
            session.disconnect()
            # Channel teardown is asynchronous. Keep the native session alive
            # until queued disconnect and widget notifications have drained.
            GLib.idle_add(lambda _session: False, session, priority=GLib.PRIORITY_LOW)
        self.gtk_session = self.audio = None
        for proc in self.children_:
            proc.force_exit()
        self.children_.clear()

    def stop(self, *_):
        if self.closed:
            return
        self.closed = True
        self.problem.destroy()
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        self.cleanup()

    def displays(self):
        if self.view is not None:
            yield self.view
        for window in self.windows.values():
            yield window.get_child()

    def track_scaling(self, view):
        # A detached display or additional monitor has its own fullscreen state.
        def mapped(widget):
            window = widget.get_toplevel()
            handler = window.connect("window-state-event", state_changed)
            widget.scale_handler = (window, handler)
            self.apply_scaling(widget)

        def state_changed(window, event):
            if event.changed_mask & Gdk.WindowState.FULLSCREEN:
                self.apply_scaling(view, event.new_window_state)

        def unmapped(widget):
            window, handler = widget.scale_handler
            window.disconnect(handler)

        view.connect("map", mapped)
        view.connect("unmap", unmapped)
        self.apply_scaling(view)

    def apply_scaling(self, view, state=None):
        if state is None:
            window = view.get_toplevel().get_window()
            state = window.get_state() if window else 0
        enabled = self.scale_modes["Always"].get_active() or (
            self.scale_modes["Only when Fullscreen"].get_active()
            and bool(state & Gdk.WindowState.FULLSCREEN)
        )
        if self.protocol == "vnc":
            view.set_scaling(enabled)
        else:
            view.props.scaling = enabled

    def update_scaling(self, item):
        if item.get_active():
            for view in self.displays():
                self.apply_scaling(view)

    def screenshot(self, path):
        if path and self.view is not None:
            pix = self.view.get_pixbuf()
            if pix is None:
                raise ValueError("No display frame available")
            pix.savev(path, "png", [], [])

    def cad(self):
        if self.view is None:
            return
        keys = [Gdk.KEY_Control_L, Gdk.KEY_Alt_L, Gdk.KEY_Delete]
        if self.protocol == "vnc":
            self.view.send_keys(keys)
        else:
            self.view.send_keys(keys, SpiceClientGtk.DisplayKeyEvent.CLICK)


def terminal(uri=None, name=None, *, argv=None, started=None):
    term = Vte.Terminal()
    terminal_fonts.configure(term)
    term.set_size(80, 20)
    if argv is None:
        argv = (
            ["virsh", "-c", transport.connect_uri(uri), "console", "--domain", name]
            if name
            else transport.ssh(uri)
        )
    term.spawn_async(
        Vte.PtyFlags.DEFAULT,
        None,
        argv,
        None,
        GLib.SpawnFlags.SEARCH_PATH,
        None,
        None,
        -1,
        None,
        started,
        None,
    )
    return term
