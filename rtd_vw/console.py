"""Embedded displays. Forward a libvirt graphics socket, never a public port."""

import os
import socket
import subprocess
import xml.etree.ElementTree as ET
from contextlib import closing

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GtkVnc", "2.0")
gi.require_version("SpiceClientGLib", "2.0")
gi.require_version("SpiceClientGtk", "3.0")
gi.require_version("Vte", "2.91")
from gi.repository import (
    Gdk,
    GLib,
    GObject,
    Gtk,
    GtkVnc,
    SpiceClientGLib,
    SpiceClientGtk,
    Vte,
)

from . import services, transport

BRIDGE = """
import sys,os,libvirt,select,socket
conn=libvirt.open(sys.argv[2])
dom=conn.lookupByUUIDString(sys.argv[1])
s=socket.socket(fileno=dom.openGraphicsFD(0,libvirt.VIR_DOMAIN_OPEN_GRAPHICS_SKIPAUTH))
while True:
    for source in select.select([0,s],[],[])[0]:
        chunk=os.read(0,65536) if source==0 else s.recv(65536)
        if not chunk:sys.exit(0)
        if source==0:s.sendall(chunk)
        else:
            sys.stdout.buffer.write(chunk)
            sys.stdout.buffer.flush()
"""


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


def stream(uri, uuid, children):
    if transport.address(uri):
        a, b = socket.socketpair()
        with b:
            children.append(
                subprocess.Popen(
                    transport.python(uri, BRIDGE, uuid, transport.target_uri(uri)),
                    stdin=b,
                    stdout=b,
                )
            )
        return a.detach()
    with closing(transport.connect(uri)) as conn:
        return conn.lookupByUUIDString(uuid).openGraphicsFD(0, 1)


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
        self.session = self.view = self.gtk_session = self.audio = self.main = None
        self.windows = {}
        self.channels = {}
        self.wanted = set()
        self.timer = self.watchdog = self.attempt = 0
        self.closed = False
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

    def start(self):
        self.timer = 0
        if self.closed:
            return False
        self.cleanup()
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
        return stream(self.uri, self.uuid, self.children_)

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
                if session is self.session and int(code) >= int(S.ChannelEvent.CLOSED):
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
        if self.view and self.view.props.ready and not self.timer:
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
        self.attempt = 0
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

    def lost(self, reason="Disconnected"):
        if self.closed or self.timer:
            return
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

    def restart(self, *_):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        self.attempt = 0
        self.start()

    def cleanup(self):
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
        self.gtk_session = self.audio = None
        for proc in self.children_:
            if proc.poll() is not None:
                continue
            proc.terminate()
            GLib.child_watch_add(
                GLib.PRIORITY_DEFAULT,
                proc.pid,
                lambda pid, status, p=proc: setattr(
                    p, "returncode", os.waitstatus_to_exitcode(status)
                ),
            )
        self.children_.clear()

    def stop(self, *_):
        if self.closed:
            return
        self.closed = True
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


def terminal(uri, name=None):
    term = Vte.Terminal()
    term.set_size(80, 20)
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
        None,
        None,
    )
    return term
