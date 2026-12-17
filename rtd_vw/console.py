"""Embedded displays. Forward a libvirt graphics socket, never a public port."""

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


def graphics(uri, name, uuid=None):
    with closing(transport.connect(uri)) as conn:
        dom = services.domain(conn, name, uuid, "console")
        node = ET.fromstring(dom.XMLDesc()).find("devices/graphics")
        if node is None or node.get("type") not in ("spice", "vnc"):
            raise ValueError("No SPICE or VNC display")
        return node.get("type"), dom.UUIDString()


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
    def __init__(self, uri, uuid, protocol):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.children_ = []
        self.protocol = protocol

        def fd():
            return stream(uri, uuid, self.children_)

        if protocol == "vnc":
            view = GtkVnc.Display.new()
            view.set_scaling(True)
            view.set_force_size(False)
            view.set_pointer_grab(True)
            view.set_keyboard_grab(True)
            view.open_fd(fd())
            self.close_session = view.close
        else:
            self.view = None
            session = SpiceClientGLib.Session.new()
            self.session = session

            def channel_new(session, channel):
                GObject.GObject.connect(
                    channel, "open-fd", lambda ch, tls: ch.open_fd(fd())
                )
                if (
                    isinstance(channel, SpiceClientGLib.DisplayChannel)
                    and self.view is None
                ):
                    self.view = SpiceClientGtk.Display.new(session, 0)
                    self.view.set_property("scaling", True)
                    self.view.set_property("resize-guest", True)
                    self.pack_start(self.view, True, True, 0)
                    self.view.show()

            GObject.GObject.connect(session, "channel-new", channel_new)

            session.open_fd(fd())
            self.close_session = session.disconnect
        if protocol == "vnc":
            self.view = view
            self.pack_start(view, True, True, 0)
        self.connect("destroy", self.stop)

    def stop(self, *_):
        self.close_session()
        for proc in self.children_:
            if proc.poll() is None:
                proc.terminate()

    def fit(self):
        if self.view is None:
            return
        if self.protocol == "vnc":
            self.view.set_scaling(not self.view.get_scaling())
        else:
            self.view.set_property("scaling", not self.view.get_property("scaling"))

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
