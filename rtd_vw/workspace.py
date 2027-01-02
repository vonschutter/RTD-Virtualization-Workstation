#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  workspace.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      Own the views, pending requests and display lifetime of one host/guest pair.
#:: Value:        Keep outstanding requests tied to the correct guest.
#:: Usage:        Use through the Workstation launcher as the desktop user.
#:: Examples:     rtd-workstation
#:: Dependencies: Python 3.11+ and the Workstation runtime declared in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""Own the views, pending requests and display lifetime of one host/guest pair."""

import threading
import time

from . import console, processors, rdp, services, ssh_terminal, store
from .metrics import Usage
from .navigation import ACTIONS
from .widgets import (
    GLib,
    Gtk,
    box,
    button,
    card,
    choose,
    content,
    describe,
    detail,
    editor,
    icon_button,
    label,
    pack,
    scroll,
    spread,
    table_density,
)


class VMWorkspace(Gtk.Box):
    def __init__(self, owner, pair, vm):
        """Initialize views and pending requests for the host or guest."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.owner, self.pair = owner, pair
        self.host, self.uuid = pair
        self.uri = owner.hosts[self.host]
        self.prefer_ssh = store.get(
            ssh_terminal.preference_key(self.uri, self.uuid), {}
        ).get("primary", False)
        self.name_ = vm["name"]
        self.ssh_session = None
        self.reachable = set()
        self.service_timer = self.service_request = None
        self.service_ready = None
        self.disposed = False
        self.connected = False
        self.connecting = self.snapshot_request = None
        self.detached = self.viewer = self.console_body = self.console_controls = None
        self.controls = {}
        self.view = Gtk.Stack()
        self.stage = label()
        self.stage.set_ellipsize(3)
        self.switch = Gtk.StackSwitcher(
            stack=self.view, halign=Gtk.Align.CENTER, margin=3
        )
        pack(self, self.switch, self.stage)
        self.pack_start(self.view, True, True, 0)
        self.view.add_titled(self._overview(), "Overview", "Overview")
        self.view.add_titled(self._screen(), "Console", "Console")
        self.view.add_titled(self._snapshots(), "Snapshots", "Snapshots")
        # Notebook and display reattachment both call show_all(). Only a
        # completed check or an existing SSH session should reveal shortcuts.

        for control in (
            self.controls["ssh"],
            self.controls["rdp"],
            self.ssh_shortcut,
            self.rdp_shortcut,
            self.remote_actions,
        ):
            control.show_all()
            control.set_no_show_all(True)

        self.set_density(owner.classic)
        self.refresh_vm(vm)
        self.view.connect("notify::visible-child-name", self._changed)
        self.connect("destroy", self._dispose)

    def _overview(self):
        """Build the overview page."""
        self.heading = label(self.name_, "page-title")
        self.summary = label()
        self.perf = label()
        self.cpu_summary = detail("")
        self.cpu_check = button(
            "Processor Compatibility…", lambda: self.owner.compare_processors(self.pair)
        )
        self.chart = Usage()
        self.settings = button(
            "Settings",
            lambda: self.owner.dispatch("settings", self.pair),
            "preferences-system-symbolic",
        )
        self.controls["ssh"] = button(
            "SSH Terminal…", self.open_ssh, "utilities-terminal-symbolic"
        )
        self.controls["rdp"] = button(
            "Remote Desktop (RDP)…", self.open_rdp, "computer-symbolic"
        )
        self.remote_actions = pack(box(), self.controls["ssh"], self.controls["rdp"])
        self.notes_key = "notes:" + self.host + self.uuid
        self.notes = editor()
        self.notes.set_sensitive(False)
        self.notes.set_size_request(-1, 115)
        self.notes.get_accessible().set_name("Machine Notes")
        note = box(True)
        note.pack_start(scroll(self.notes), True, True, 0)
        save = button("Save notes", self._save_notes)
        save.set_sensitive(False)
        pack(note, save)

        def loaded(text):
            """Apply the loaded overview data."""
            if not self.disposed:
                self.notes.get_buffer().set_text(text)
                self.notes.set_sensitive(True)
                save.set_sensitive(True)

        self.owner.async_call(
            lambda: store.get(self.notes_key, ""), loaded, self.owner.error
        )
        return scroll(
            pack(
                box(True, 16, 20),
                card(
                    spread(self.heading, self.settings),
                    self.summary,
                    detail(self.owner.host_label(self.host) + "   ·   " + self.uuid),
                    self.remote_actions,
                ),
                card(
                    spread(label("Processor Usage", "heading"), self.cpu_check),
                    self.cpu_summary,
                    self.chart,
                    self.perf,
                ),
                card(label("Notes", "heading"), note),
            )
        )

    def _save_notes(self):
        """Persist notes for the current workspace."""
        store.put(self.notes_key, content(self.notes))

    def set_density(self, classic):
        """Adjust the workspace layout density."""
        self.set_spacing(2 if classic else 4)
        self.switch.set_property("margin", 0 if classic else 3)
        table_density(self.snapshots, classic, 6)

    def refresh_vm(self, vm):
        """Refresh the active guest information."""
        renamed = vm and vm["name"] != self.name_
        if renamed:
            self.name_ = vm["name"]
            self.heading.set_text(self.name_)
        self.summary.set_text(
            self.owner.describe(vm, self.host)
            if vm
            else "Machine unavailable. Reconnect or refresh this host."
        )
        self.cpu_check.set_sensitive(bool(vm))
        self.cpu_summary.set_text(
            processors.guest_summary(vm["processor"])
            if vm and vm.get("processor")
            else ""
        )
        self.chart.sample(vm)
        self.perf.set_text(self.owner.stats(vm) if vm else "Unavailable")
        editable = services.permitted(vm, "settings")
        self.settings.set_sensitive(editable)
        self.settings.set_tooltip_text(
            "Machine Settings"
            if editable
            else "Shut down this machine before changing hardware."
        )

        for operation, control in self.controls.items():
            control.set_sensitive(services.permitted(vm, operation))

        self.ssh_shortcut.set_sensitive(services.permitted(vm, "ssh"))
        self.rdp_shortcut.set_sensitive(services.permitted(vm, "rdp"))
        ready = services.permitted(vm, "ssh")
        if renamed or ready != self.service_ready:
            self.service_ready = ready
            self.check_services()

    def _show_services(self):
        """Display the guest service controls."""
        ssh = self.service_ready and (
            self.ssh_session is not None or "ssh" in self.reachable
        )
        desktop = "rdp" in self.reachable
        self.remote_actions.set_visible(ssh or desktop)
        self.controls["ssh"].set_visible(ssh)
        self.ssh_shortcut.set_visible(ssh)
        self.controls["rdp"].set_visible(desktop)
        self.rdp_shortcut.set_visible(desktop)

    def cancel_service_check(self):
        """Cancel the pending service probe."""
        if self.service_timer is not None:
            GLib.source_remove(self.service_timer)
            self.service_timer = None
        if self.service_request is not None:
            self.service_request.set()
            self.service_request = None

    def check_services(self):
        """Check guest services on request."""
        self.cancel_service_check()
        reset_primary = self.prefer_ssh and "ssh" in self.reachable
        self.reachable = set()
        self._show_services()
        if reset_primary and self.owner.selected == self.pair:
            self.owner.enable()
        if self.owner.selected != self.pair or not self._allowed("ssh"):
            return
        # Coalesce rapid selection changes, including workspace restoration.
        self.service_timer = GLib.timeout_add(180, self._check_selected)

    def _check_selected(self):
        """Probe only the selected service."""
        self.service_timer = None
        if self.owner.selected != self.pair or not self._allowed("ssh"):
            return False
        cancelled = self.service_request = threading.Event()
        uri, name, uid = self.uri, self.name_, self.uuid
        ssh = store.get(ssh_terminal.preference_key(uri, uid), {})
        desktop = store.get(rdp.preference_key(uri, uid), {})

        def done(available):
            """Display the service probe result."""
            if cancelled.is_set():
                return
            self.service_request = None
            if (
                self.owner.selected == self.pair
                and self._allowed("ssh")
                and self.owner.vm(*self.pair)["name"] == name
            ):
                self.reachable = available
                self._show_services()
                self.owner.enable()

        self.owner.async_call(
            lambda: services.guest_services(uri, name, uid, ssh, desktop, cancelled),
            done,
            lambda _: done(set()),
        )
        return False

    def open_rdp(self):
        """Open the guest Remote Desktop dialog."""
        self.owner.dispatch("rdp", self.pair)

    def open_ssh(self):
        """Open the guest SSH terminal."""
        self.owner.dispatch("ssh", self.pair)

    def show_ssh(self, argv=None):
        """Switch back to this VM's existing PTY, creating it only on login."""
        if self.disposed:
            return
        if self.ssh_session is None:
            if not argv:
                return
            session = ssh_terminal.SSHWorkspace(argv)
            self.ssh_session = session
            self._show_services()
            session.connect("destroy", self._ssh_closed)
            self.view.add_titled(session, "SSH", "SSH")
            self.view.child_set_property(session, "position", 2)
            self.controls["ssh"].set_label("Return to SSH")
            describe(self.ssh_shortcut, "Return to this guest’s SSH terminal")
            self.ssh_shortcut.set_label("Show SSH")
            session.show_all()
        self.view.set_visible_child(self.ssh_session)
        if self.ssh_session.term:
            self.ssh_session.term.grab_focus()

    def _ssh_closed(self, session):
        """Release the closed SSH session."""
        self.ssh_session = None
        if self.disposed:
            return
        if self.view.get_visible_child() is session:
            self.view.set_visible_child_name("Overview")
        self.controls["ssh"].set_label("SSH Terminal…")
        self._show_services()
        self.ssh_shortcut.set_label("SSH…")
        describe(self.ssh_shortcut, "SSH Terminal to Guest")
        self.owner.enable()

    def _screen(self):
        """Build the display container."""
        screen = box(True, 4)
        self.displays = Gtk.Stack()
        self.serial = box(True)
        self.graphical = box(True)
        self.displays.add_named(self.graphical, "Display")
        self.displays.add_named(self.serial, "Serial")
        self.controls["console"] = button(
            "Connect Display", lambda: self.open_display(True), style="flat"
        )
        self.controls["serial"] = button(
            "Serial Terminal", self.open_serial, style="flat"
        )
        self.ssh_shortcut = describe(
            button("SSH…", self.open_ssh, style="flat"), "SSH Terminal to Guest"
        )
        self.rdp_shortcut = describe(
            button("RDP…", self.open_rdp, style="flat"), "Remote Desktop to Guest"
        )
        self.bar = pack(
            box(False, 3),
            self.controls["console"],
            self.controls["serial"],
            self.ssh_shortcut,
            self.rdp_shortcut,
        )
        self.bar.pack_end(detail("Release: Ctrl+Alt"), False, False, 4)
        screen.pack_start(self.displays, True, True, 0)
        return pack(screen, self.bar)

    def _changed(self, *_):
        """Refresh actions after a state change."""
        current = self.view.get_visible_child_name()
        if current == "Snapshots":
            self.update_details()
        elif (
            current == "Console"
            and not self.connected
            and self.displays.get_visible_child_name() != "Serial"
        ):
            self.open_display()
        self.owner.enable()

    def _allowed(self, op="console"):
        """Check whether the requested action is available."""
        return (
            not self.disposed
            and self.owner.tabs.get(self.pair) is self
            and self.owner.hosts.get(self.host) == self.uri
            and services.permitted(self.owner.vm(*self.pair), op)
        )

    def open_serial(self):
        """Open the guest serial console."""
        if not self._allowed("serial"):
            return
        if not self.serial.get_children():
            term = console.terminal(self.uri, self.uuid)
            term.connect("child-exited", lambda w, *_: w.destroy())
            self.serial.pack_start(term, True, True, 0)
            self.serial.show_all()
        self.displays.set_visible_child_name("Serial")
        self.view.set_visible_child_name("Console")

    def open_display(self, reconnect=False):
        """Connect the graphical guest display."""
        if self.connecting or not self._allowed():
            return
        # Switching the stack can synchronously re-enter this method.
        request = self.connecting = object()
        self.displays.set_visible_child_name("Display")
        self.view.set_visible_child_name("Console")
        if self.connected:
            self.connecting = None
            if self.detached:
                self.detached.present()
            if reconnect:
                self.viewer.restart()
            return

        def failed(reason):
            """Report a display connection failure."""
            if self.connecting is request:
                self.connecting = None
                self.owner.error(reason)

        def loaded(data):
            """Attach the completed display connection."""
            if self.connecting is request:
                self.connecting = None
                if self._allowed():
                    self._attach(*data)

        name = self.name_
        self.owner.async_call(
            lambda: console.graphics(self.uri, name, self.uuid), loaded, failed
        )

    def _title(self):
        """Format the display title."""
        return self.name_ + " · " + self.owner.host_label(self.host)

    def _attach(self, protocol, uuid, heads):
        """Connect the active console to the workspace."""
        if uuid != self.uuid:
            raise ValueError("Guest identity changed while connecting the display")
        guest_os = (self.owner.vm(*self.pair) or {}).get("os")
        view = self.viewer = console.Display(
            self.uri,
            uuid,
            protocol,
            heads,
            self._title(),
            allowed=self._allowed,
            allow_gnome=guest_os not in ("windows", "freebsd", "macos"),
        )
        self.move = icon_button(
            "window-new-symbolic", "Move Display to New Window", self.toggle_detach
        )
        self.console_controls = pack(
            box(False, 3),
            icon_button("input-keyboard-symbolic", "Send Ctrl+Alt+Delete", view.cad),
            icon_button("camera-photo-symbolic", "Save Screenshot", self._screenshot),
            view.options,
            self.move,
        )
        frame = Gtk.ScrolledWindow()
        frame.set_policy(Gtk.PolicyType.EXTERNAL, Gtk.PolicyType.EXTERNAL)
        frame.add(view)
        self.console_controls.pack_start(view.status, True, True, 0)
        self.console_body = box(True, 4)
        self.console_body.pack_start(frame, True, True, 0)
        self._embed()
        self.controls["console"].set_label("Reconnect")
        self.connected = True
        self.owner.enable()

    def _screenshot(self):
        """Capture a screenshot of the current display."""
        view = self.viewer
        self.owner.safe(lambda: view.screenshot(choose(self.owner, "Save PNG", True)))

    def _embed(self):
        """Place the console in its embedded container."""
        self.bar.pack_start(self.console_controls, True, True, 0)
        self.graphical.pack_start(self.console_body, True, True, 0)
        describe(self.move, "Move Display to New Window")
        self.bar.show_all()
        self.graphical.show_all()

    def toggle_detach(self):
        """Move the console between embedded and detached views."""
        if self.detached:
            self.detached.close()
            return
        window = self.detached = Gtk.Window(
            title=self._title(), default_width=1024, default_height=700
        )
        window.connect("delete-event", self._reattach)
        self.bar.remove(self.console_controls)
        pack(self.console_body, self.console_controls)
        self.graphical.remove(self.console_body)
        window.add(self.console_body)
        describe(self.move, "Return Display to Main Window")
        window.show_all()
        self.owner.enable()

    def _reattach(self, window, *_):
        """Restore the detached console to the workspace."""
        if window is self.detached:
            self.detached = None
            window.remove(self.console_body)
            self.console_body.remove(self.console_controls)
            self._embed()
            self.owner.enable()
        return False

    def close_console(self):
        """Cancel stale callbacks and release the owned widgets in either layout."""
        self.cancel_service_check()
        self.reachable.clear()
        self.connecting = self.snapshot_request = None
        self.connected = False
        if self.viewer:
            self.viewer.stop()
        window, self.detached = self.detached, None
        if window:
            window.destroy()  # Owns both the body and its controls.
        else:

            for widget in (self.console_controls, self.console_body):
                if widget:
                    widget.destroy()

        self.viewer = self.console_body = self.console_controls = self.move = None

        for term in self.serial.get_children():
            term.destroy()

        if self.ssh_session is not None:
            self.ssh_session.destroy()
        if not self.disposed:
            self._show_services()
            self.controls["console"].set_label("Connect Display")
            self.displays.set_visible_child_name("Display")

    def _dispose(self, *_):
        """Release pending work and display resources."""
        self.disposed = True
        self.close_console()
        if self.owner.tabs.get(self.pair) is self:
            self.owner.tabs.pop(self.pair)

    def _snapshots(self):
        """Build the guest snapshot browser."""
        self.snapshots = Gtk.TreeView(model=Gtk.TreeStore(str, str, str, str))

        for idx, col in enumerate(("Snapshot", "Created", "Memory", "Description")):
            self.snapshots.append_column(
                Gtk.TreeViewColumn(col, Gtk.CellRendererText(ypad=6), text=idx)
            )

        actions = box()

        for op in ("snapshot", "restore", "delete-snapshot"):
            self.controls[op] = button(
                ACTIONS[op], lambda op=op: self.owner.dispatch(op, self.pair)
            )
            pack(actions, self.controls[op])

        pack(
            actions,
            icon_button(
                "view-refresh-symbolic", "Refresh Snapshots", self.update_details
            ),
        )
        page = pack(box(True), actions)
        page.pack_start(scroll(self.snapshots), True, True, 0)
        return page

    def update_details(self):
        """Request updated guest details."""
        request = self.snapshot_request = object()
        name = self.name_

        def loaded(data):
            """Apply the loaded guest details."""
            if self.snapshot_request is request:
                self._populate_snapshots(data[1])

        self.owner.async_call(
            lambda: services.details(self.uri, name, self.uuid), loaded
        )

    def _populate_snapshots(self, snaps):
        """Populate the snapshot list from libvirt."""
        model = self.snapshots.get_model()
        model.clear()
        by_name = {s["name"]: s for s in snaps}
        nodes = {}

        def add_snapshot(name):
            """Ask for a snapshot name before creating it."""
            if name not in by_name:
                return None
            if name in nodes:
                return nodes[name]
            nodes[name] = None
            entry = by_name[name]
            parent = add_snapshot(entry["parent"])
            nodes[name] = model.append(
                parent,
                [
                    ("● " if entry["current"] else "") + name,
                    time.ctime(int(entry["created"])),
                    entry["memory"],
                    entry["description"] or "",
                ],
            )
            return nodes[name]

        for name in by_name:
            add_snapshot(name)

        self.snapshots.expand_all()
