#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  desktop.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      Coordinate GTK workspaces and async host work to keep the console responsive.
#:: Value:        Keep host probes independent of the visible workspace.
#:: Usage:        Use through the Workstation launcher as the desktop user.
#:: Examples:     rtd-workstation
#:: Dependencies: Python 3.11+ and the Workstation runtime declared in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""Coordinate GTK workspaces and async host work to keep the console responsive.

Run rtd-workstation as the desktop user. The GTK 3 frontend uses the bundled
artwork, PyGObject, libvirt and the configured local or remote host connection.
"""

import json
import os
import subprocess
import sys
import time
import traceback
import xml.etree.ElementTree as ET
from contextlib import closing
from pathlib import Path

import libvirt

from . import (
    background,
    defaults,
    icons,
    inventory,
    media,
    presets,
    processors,
    profile,
    rdp,
    resources,
    rtd,
    services,
    ssh_terminal,
    store,
    transport,
    wizard,
)
from .metrics import HostMonitor
from .workspace import VMWorkspace
from .navigation import ACTIONS, Navigation
from .widgets import (
    GLib,
    Gtk,
    box,
    button,
    card,
    choose,
    combo,
    confirm,
    content,
    describe,
    detail,
    document,
    editor,
    fit_window,
    form,
    icon_button,
    label,
    menu_button,
    message,
    pack,
    scroll,
    spread,
    table_density,
)

TITLE = "RTD Virtualization Workstation"


def clear(w):
    """Remove the current child widgets."""

    for child in w.get_children():
        child.destroy()


def table(columns):
    """Build a table with the requested columns."""
    model = Gtk.ListStore(*([str] * len(columns)))
    tree = Gtk.TreeView(model=model)

    for i, name in enumerate(columns):
        cell = Gtk.CellRendererText(ypad=6, ellipsize=3)
        column = Gtk.TreeViewColumn(name, cell, text=i)
        column.set_resizable(True)
        column.set_min_width([50, 155, 100, 107, 80, 170][i])
        column.set_expand(i == len(columns) - 1)
        tree.append_column(column)

    return tree


class ConnectionEditor(Gtk.Dialog):
    """Edit a saved endpoint without redirecting open consoles or in-flight jobs."""

    OFFLINE, CONNECT = 1, 2

    def __init__(self, owner, host):
        """Populate a host connection editor from saved settings."""
        super().__init__(
            title="Edit Connection · " + owner.host_label(host),
            transient_for=owner,
            modal=True,
            destroy_with_parent=True,
        )
        self.owner, self.host = owner, host
        self.original = owner.hosts[host]
        remote = transport.address(self.original)
        self.get_style_context().add_class("rtd")
        self.set_default_size(535, -1)
        self.add_button("Cancel", Gtk.ResponseType.CANCEL)
        self.save_button = self.add_button("Save Offline", self.OFFLINE)
        self.add_button("Test and Connect", self.CONNECT).get_style_context().add_class(
            "suggested-action"
        )
        self.set_default_response(self.CONNECT)
        self.body = box(True, 12, 18)
        self.get_content_area().add(self.body)
        pack(
            self.body,
            label("SSH connection" if remote else "Local connection", "heading"),
        )
        self.server_name = self.field("Server name", owner.host_label(host))
        self.server_name.set_max_length(63)
        pack(
            self.body,
            detail(f"Display name only. Saved profiles use the alias “{host}”."),
        )
        self.address = None
        if remote:
            # Preserve the spelling of case-sensitive SSH configuration aliases.
            hostname = remote.netloc.split("@")[-1]
            if remote.port:
                hostname = hostname.rsplit(":", 1)[0]
            self.address = self.field("Hostname or IP address", hostname.strip("[]"))
            self.user = self.field("SSH username", remote.username or "")
            self.port = self.field("SSH port", str(remote.port or ""))
            self.user.set_placeholder_text("SSH default")
            self.port.set_placeholder_text("SSH default")
            pack(
                self.body,
                detail(
                    "An SSH alias also works. Leave username and port blank to use your SSH configuration."
                ),
            )
        self.scope = combo(["system", "session"], self.original.rsplit("/", 1)[1])
        self.scope.get_accessible().set_name("Libvirt scope")
        pack(
            self.body,
            spread(label("Libvirt scope"), self.scope),
            detail(
                "System shows host-wide VMs. Session shows the login account’s VMs."
            ),
        )
        self.endpoint_fields = [self.address, self.user, self.port] if remote else []
        self.initial_endpoint = self.endpoint()

        for field in [self.server_name, self.scope, *self.endpoint_fields]:
            field.connect("changed", self.update_save)

        self.status = detail("")
        self.status.set_selectable(True)
        pack(self.body, self.status)
        self.connect("response", self.respond)
        self.show_all()
        self.status.hide()

    def endpoint(self):
        """Read the proposed connection endpoint."""
        return self.scope.get_active_id(), [
            field.get_text() for field in self.endpoint_fields
        ]

    def name_only(self):
        """Check whether only the display label changed."""
        return (
            self.endpoint() == self.initial_endpoint
            and self.server_name.get_text().strip() != self.owner.host_label(self.host)
        )

    def update_save(self, *_):
        """Enable saving only for a valid edit."""
        rename = self.name_only()
        self.save_button.set_label("Save Name" if rename else "Save Offline")
        default = self.OFFLINE if rename else self.CONNECT

        for action in (self.OFFLINE, self.CONNECT):
            style = self.get_widget_for_response(action).get_style_context()
            if action == default:
                style.add_class("suggested-action")
            else:
                style.remove_class("suggested-action")

        self.set_default_response(default)

    def field(self, title, text):
        """Build a labeled connection field."""
        field = Gtk.Entry(text=text, width_chars=27, activates_default=True)
        field.get_accessible().set_name(title)
        pack(self.body, spread(label(title), field))
        return field

    def feedback(self, text, busy=False):
        """Display connection feedback and busy state."""
        self.body.set_sensitive(not busy)

        for action in (self.OFFLINE, self.CONNECT):
            self.set_response_sensitive(action, not busy)

        self.status.set_text(text)
        self.status.show()

    def respond(self, _, response):
        """Validate the edit before committing changes."""
        if response not in (self.OFFLINE, self.CONNECT):
            self.destroy()
            return
        try:
            name = self.server_name.get_text().strip()
            if not name or not name.isprintable():
                raise ValueError("Enter a server name.")
            if any(
                name.casefold() == self.owner.host_label(h).casefold()
                for h in self.owner.hosts
                if h != self.host
            ):
                raise ValueError("Another connection already uses that server name.")
            if response == self.OFFLINE and self.name_only():
                store.edit_host(self.host, self.original, self.original, None, name)
                self.owner.set_host_label(self.host, name)
                self.owner.rebuild()
                self.destroy()
                return
            scope = self.scope.get_active_id()
            uri = (
                transport.ssh_uri(
                    self.address.get_text(),
                    self.user.get_text(),
                    self.port.get_text(),
                    scope,
                )
                if self.address
                else "qemu:///" + scope
            )
        except Exception as exc:
            self.feedback(str(exc))
            return

        def save(data):
            """Persist the successfully probed connection."""
            if not self.get_visible():
                return
            try:
                if self.owner.apply_connection(
                    self.host, self.original, uri, data, self, name
                ):
                    self.destroy()
                else:
                    self.feedback("Connection unchanged.")
            except Exception as exc:
                self.feedback(str(exc))

        def failed(reason):
            """Show the failed probe without discarding the edit."""
            if self.get_visible():
                self.feedback("Test failed. Saved connection unchanged.\n" + reason)

        if response == self.OFFLINE:
            save(None)
        else:
            self.feedback("Testing connection…", True)
            self.owner.async_call(lambda: self.owner.host_inventory(uri), save, failed)


class InstallProgress(Gtk.Dialog):
    """Follow a deployment using the window's existing task and inventory polls."""

    def __init__(self, parent, task, follow=False):
        """Initialize progress tracking for a deployment task."""
        super().__init__(
            title=task["label"],
            transient_for=parent,
            modal=True,
            destroy_with_parent=True,
        )
        self.owner = parent
        self.task = task
        self.set_default_size(720, 440)
        area = self.get_content_area()
        area.set_border_width(14)
        area.set_spacing(10)
        self.stage = label("", "heading")
        self.stage.set_hexpand(True)
        self.stage.set_ellipsize(3)
        self.spinner = Gtk.Spinner()
        self.hint = detail("")
        self.log = editor("", False)
        self.log.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        pack(area, pack(box(), self.spinner, self.stage), self.hint)
        area.pack_start(scroll(self.log), True, True, 0)
        self.follow = Gtk.CheckButton(
            label="Open the console automatically when the guest starts"
        )
        self.follow.set_active(follow)
        pack(area, self.follow)
        self.background = self.add_button("Run in Background", Gtk.ResponseType.CLOSE)
        self.open_button = self.add_button("Open Console", Gtk.ResponseType.ACCEPT)
        self.open_button.get_style_context().add_class("suggested-action")
        self.connect("response", self.respond)
        self.show_all()

    def guest(self):
        """Locate the guest associated with this installation."""
        host = self.task["host"]
        if self.owner.hosts.get(host) != self.task["uri"] or host in self.owner.offline:
            return None
        uid = self.task.get("vm_uuid")
        if uid:
            return self.owner.vm(host, uid)
        # Older jobs recorded the deployment name and URI but no domain UUID.
        data = self.owner.info.get(host)
        if isinstance(data, dict) and self.task["state"] == "running":
            name = self.task["label"].removeprefix("Deploy ")
            return next((v for v in data["vms"] if v["name"] == name), None)

    def update(self, task=None):
        """Refresh the visible task state and progress."""
        if task:
            self.task = task
        text = self.task["detail"]
        state = self.task["state"]
        running = state == "running"
        vm = self.guest()
        ready = services.permitted(vm, "console")
        self.open_button.set_sensitive(ready)
        self.follow.set_visible(running and not ready)
        self.background.set_label("Run in Background" if running else "Close")
        self.spinner.props.active = running
        self.spinner.set_visible(running)
        latest = text.splitlines()[-1] if text else state.capitalize()
        self.stage.set_text(latest[10:] if latest[8:10] == "  " else latest)
        if content(self.log) != text:
            buf = self.log.get_buffer()
            buf.set_text(text)
            buf.place_cursor(buf.get_end_iter())
            self.log.scroll_mark_onscreen(buf.get_insert())
        if (
            self.task["host"] in self.owner.offline
            or self.owner.hosts.get(self.task["host"]) != self.task["uri"]
        ):
            hint = "Reconnect the original host to view this guest."
        elif ready:
            hint = "Open the console to watch the installer or respond to prompts."
        elif vm and vm["state"] in ("Running", "Paused"):
            hint = "This connection does not allow console access."
        elif vm and vm.get("template_stage") == "ready" and vm["state"] == "Stopped":
            hint = "Template ready. Choose Deploy Template to create a VM from it."
        elif running:
            hint = "Waiting for the guest to start. You can return here from Activity."
        elif state == "completed":
            hint = "Installation task finished. The console is available while the guest is running."
        else:
            hint = "Check the events below and the guest state before retrying."
        self.hint.set_text(f"{self.task['host']}  ·  {hint}")
        if ready and self.follow.get_active() and state in ("running", "completed"):
            self.response(Gtk.ResponseType.ACCEPT)

    def respond(self, _, response):
        """Handle the selected installation dialog action."""
        if response == Gtk.ResponseType.ACCEPT:
            vm = self.guest()
            if not services.permitted(vm, "console"):
                return
            self.destroy()
            self.owner.open_vm(self.task["host"], vm["uuid"], console_now=True)
        else:
            self.destroy()


class Window(Navigation, Gtk.Window):
    def __init__(self):
        """Create host navigation, workspace views and background state."""
        GLib.set_prgname("rtd-vw")
        super().__init__(title=TITLE)
        self.get_style_context().add_class("rtd")
        self.base_css = self._stylesheet(
            "workstation.css", Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        self.classic_css = None
        self.classic = False
        self.connect("destroy", self._remove_styles)
        fit_window(self, *store.get("size", [1270, 825]))
        Gtk.IconTheme.get_default().prepend_search_path(str(Path(__file__).parent))
        self.set_icon_name("rtd-vw")
        self.hosts = store.hosts()
        self.host_labels = store.host_labels()
        self.host = store.get("last", "local")
        self.offline = set(store.get("offline", []))
        self.info = {}
        self.rtd_cache = {}
        self.pending = {}
        self.sessions = {}
        self.install_progress = None
        self.tabs = {}
        self.restore_tabs = store.get("uuid-tabs", [])
        self.syncing = False
        self.journal_poller = store.JournalPoller()
        self.tasks = []
        self.full = False
        self.buttons = {}
        self.selected = None
        root = box(True, 0)
        self.add(root)
        self.h = Gtk.Paned()
        self.v = Gtk.Paned(orientation=Gtk.Orientation.VERTICAL)
        self.pages = Gtk.Notebook(scrollable=True)
        self.monitors = {}
        self.home = box(True, 12, 22)
        self.home.connect("map", lambda *_: self.sample_hosts())
        self.home.connect("unmap", self.stop_monitors)
        self.connect("destroy", self.stop_monitors)
        self.connect("destroy", self.stop_sessions)
        self.pages.append_page(scroll(self.home), None)
        self.pages.set_show_tabs(False)
        self.pages.set_show_border(False)
        self.pages.connect("switch-page", self.switched)
        self.nav = box(True, 8)
        self.nav.get_style_context().add_class("rail")
        self.search = Gtk.SearchEntry(placeholder_text="Filter inventory", margin=10)
        self.search.connect("search-changed", lambda *_: self.rebuild())
        self.tree = Gtk.TreeView(
            model=Gtk.TreeStore(str, str, str, str), headers_visible=False
        )
        self.tree.get_style_context().add_class("rail")
        column = Gtk.TreeViewColumn("Inventory")
        icon = Gtk.CellRendererPixbuf(xpad=3)
        column.pack_start(icon, False)
        column.set_cell_data_func(icon, self.inventory_icon)
        caption = Gtk.CellRendererText(ypad=7, xpad=4, ellipsize=3)
        column.pack_start(caption, True)
        column.add_attribute(caption, "text", 0)
        self.tree.append_column(column)
        self.tree.set_tooltip_column(0)
        self.tree.connect("row-activated", self.activate)
        self.tree.connect("button-press-event", self.clicked)
        pack(self.nav, self.search)
        self.nav.pack_start(scroll(self.tree), True, True, 0)
        pack(
            self.nav,
            button("Add Host…", self.add_host, "network-server-symbolic", "flat"),
        )
        self.activity = box(True, 3)
        self.activity.set_size_request(-1, 140)
        self.log = table(["ID", "Task", "Target", "State", "Duration", "Latest event"])
        self.activity.connect("map", lambda *_: self.render_activity())
        self.log.connect(
            "row-activated", lambda t, p, c: self.logs(int(t.get_model()[p][0]))
        )
        pack(
            self.activity,
            pack(
                box(),
                label("  Activity", "heading"),
                button("Acknowledge Alerts", self.acknowledge, style="flat"),
                button("Export…", self.export_logs, style="flat"),
                icon_button(
                    "window-close-symbolic", "Close Activity", self.toggle_activity
                ),
            ),
        )
        self.activity.pack_start(scroll(self.log), True, True, 0)
        self.setup_navigation()
        self.notice_task = None
        self.status = label()
        self.status.set_ellipsize(3)
        self.notice = spread(
            self.status,
            button("Details", self.notice_details, style="flat"),
            icon_button("window-close-symbolic", "Dismiss", lambda: self.notice.hide()),
        )
        self.notice.get_style_context().add_class("notice")
        pack(root, self.notice)
        root.pack_start(self.h, True, True, 0)
        self.h.pack1(self.nav, False, True)
        self.h.pack2(self.v, True, True)
        self.v.pack1(self.pages, True, True)
        self.v.pack2(self.activity, False, False)
        self.h.set_position(store.get("left", 264))
        self.v.set_position(store.get("bottom", 530))
        self.v.set_wide_handle(True)
        self.theme(store.get("theme", "System"))
        self.connect("delete-event", self.save)
        self.connect(
            "destroy", lambda *_: Gtk.main_quit() if Gtk.main_level() else None
        )
        self.show_all()
        self.nav.set_visible(self.nav_preference)
        self.activity.set_visible(self.activity_preference)
        self.notice.hide()
        self.rebuild()
        self.refresh()
        GLib.timeout_add_seconds(2, self.sample_hosts)
        GLib.timeout_add_seconds(1, self.inventory_tick)
        GLib.timeout_add_seconds(3, self.poll)

    def save(self, *_):
        """Persist the current window preferences."""
        store.put_many(
            dict(
                [
                    ("size", list(self.get_size())),
                    ("left", self.h.get_position()),
                    ("bottom", self.v.get_position()),
                    (
                        "uuid-tabs",
                        [
                            p.pair
                            for p in self.pages.get_children()
                            if hasattr(p, "pair")
                        ],
                    ),
                    ("collapsed", sorted(self.collapsed)),
                    ("last", self.host),
                    ("offline", list(self.offline)),
                    ("nav", self.nav_preference),
                    ("activity", self.activity_preference),
                ]
            )
        )
        return False

    def async_call(self, fn, done=None, fail=None):
        """Schedule a blocking operation away from the GTK thread."""
        def work():
            """Run the operation and post its result back to GTK."""
            try:
                result = fn()
            except Exception as exc:
                GLib.idle_add(fail or self.error, str(exc))
            else:
                if done:
                    GLib.idle_add(self.deliver, done, result)

        if not background.operations.submit(work):
            GLib.idle_add(fail or self.error, "Work queue full. Please retry shortly.")

    def deliver(self, done, result):
        """Deliver a completed operation to its callback."""
        if not self.get_visible():
            return False
        try:
            done(result)
        except Exception as exc:
            traceback.print_exc()
            self.error(exc)
        return False

    def notice_details(self):
        """Build the details view for a notification."""
        if self.notice_task:
            self.logs(self.notice_task)
        else:
            document(self, "Details", self.notice_text)

    def notify(self, text, details=None, task=None):
        """Display a workstation notification."""
        self.notice_text = details or text
        self.notice_task = task
        self.status.set_text(text)
        self.notice.show_all()

    def error(self, exc):
        """Present the diagnostic for a failed action."""
        reason = str(exc)
        text = reason.splitlines()[0] if reason else "Operation failed. See Details."
        if "libvirt" in reason.lower() or "connect" in reason.lower():
            text = "Could not reach the host. Check the connection and refresh."
        self.notify(text, reason)
        return False

    def acknowledge(self):
        """Dismiss the active notification."""
        store.put(
            "acknowledged",
            [t["id"] for t in self.tasks if t["state"] in ("failed", "unconfirmed")],
        )
        self.poll()

    def safe(self, fn):
        """Guard a UI callback against operation failures."""
        try:
            fn()
        except Exception as exc:
            self.error(exc)

    def _stylesheet(self, name, priority):
        """Load the selected workstation stylesheet."""
        provider = Gtk.CssProvider()
        provider.load_from_path(str(Path(__file__).with_name(name)))
        Gtk.StyleContext.add_provider_for_screen(self.get_screen(), provider, priority)
        return provider

    def _remove_styles(self, *_):
        """Detach styles previously applied to the screen."""
        if self.classic_css is not None:
            Gtk.StyleContext.remove_provider_for_screen(
                self.get_screen(), self.classic_css
            )
            Gtk.Settings.get_default().reset_property("gtk-theme-name")
        Gtk.Settings.get_default().reset_property("gtk-application-prefer-dark-theme")
        Gtk.StyleContext.remove_provider_for_screen(self.get_screen(), self.base_css)

    def theme(self, mode):
        """Apply immediately within this process. Preferences owns persistence."""
        settings = Gtk.Settings.get_default()
        classic = mode == defaults.CLASSIC_THEME
        if classic != self.classic:
            if classic:
                # Use GTK's bundled light theme under the compact controls, even
                # on a desktop with a dark-only theme or no Redmond installation.
                self.classic_css = self._stylesheet(
                    "classic.css", Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1
                )
                settings.set_property("gtk-theme-name", "Adwaita")
            else:
                Gtk.StyleContext.remove_provider_for_screen(
                    self.get_screen(), self.classic_css
                )
                self.classic_css = None
                settings.reset_property("gtk-theme-name")
            self.classic = classic
            self.header.set_has_subtitle(not classic)
            self.home.set_property("margin", 9 if classic else 22)
            self.home.set_spacing(6 if classic else 12)
            self.nav.set_spacing(3 if classic else 8)
            self.search.set_property("margin", 4 if classic else 10)
            self.activity.set_size_request(-1, 100 if classic else 140)
            table_density(self.tree, classic, 7)
            table_density(self.log, classic, 6)

            for page in self.tabs.values():
                page.set_density(classic)

            self.enable()
        if mode not in defaults.THEMES or mode == "System":
            settings.reset_property("gtk-application-prefer-dark-theme")
        else:
            settings.set_property("gtk-application-prefer-dark-theme", mode == "Dark")

    def fullscreen_toggle(self):
        """Switch the workspace between normal and full-screen modes."""
        self.full = not self.full
        if self.full:
            self.fullscreen()
        else:
            self.unfullscreen()

    def poll(self):
        """Refresh pending task and host activity."""
        if not self.get_visible():
            return False
        if not self.syncing:
            self.syncing = True

            current = (
                self.install_progress.task["id"] if self.install_progress else None
            )
            endpoints = {uri for h, uri in self.hosts.items() if h not in self.offline}

            def read_activity():
                """Read the latest task activity from storage."""
                store.sync(self.journal_poller, endpoints=endpoints)
                return (
                    store.tasks(summary=True),
                    store.tasks(current) if current else [],
                    store.get("acknowledged", []),
                )

            def synced(result):
                """Apply the completed task synchronization."""
                rows, detail_rows, ack = result
                self.syncing = False
                self.tasks = rows
                if (
                    self.install_progress
                    and detail_rows
                    and self.install_progress.task["id"] == current
                ):
                    self.install_progress.update(detail_rows[0])
                active = [t for t in rows if t["state"] == "running"]
                if self.notice.get_visible():
                    deployment = next(
                        (
                            r
                            for r in rows
                            if r["id"] == self.notice_task and r.get("vm_uuid")
                        ),
                        None,
                    )
                    if deployment and deployment["detail"]:
                        self.status.set_text(
                            deployment["label"]
                            + "  ·  "
                            + deployment["detail"].splitlines()[-1]
                        )
                failed = [
                    t
                    for t in rows
                    if t["state"] in ("failed", "unconfirmed") and t["id"] not in ack
                ]
                self.activity_button.set_label(
                    "Activity"
                    + (f" · {len(active)}" if active else "")
                    + (f" · {len(failed)} alerts" if failed else "")
                )
                self.activity_button.set_tooltip_text(
                    active[0]["detail"].splitlines()[-1]
                    if active and active[0]["detail"]
                    else "Show or Hide Activity (F8)"
                )
                self.update_highlight()

                for pair, page in self.tabs.items():
                    task = next(
                        (
                            r
                            for r in active + failed
                            if r["host"] == pair[0]
                            and r.get("uri") == self.hosts.get(pair[0])
                            and (
                                r["vm_uuid"] == pair[1]
                                if r.get("vm_uuid")
                                else r["label"].endswith(" " + page.name_)
                            )
                        ),
                        None,
                    )
                    vm = self.vm(*pair)
                    stage = (
                        task["detail"].splitlines()[-1]
                        if task and task["detail"]
                        else ""
                    )
                    if (
                        not task
                        and vm
                        and vm.get("template_stage") == "ready"
                        and vm["state"] == "Stopped"
                    ):
                        stage = "Template ready · Shut down after verification. Choose Deploy Template to create a VM."
                    page.stage.set_text(stage)
                    page.stage.set_visible(bool(stage))

                if self.activity.get_mapped():
                    self.render_activity()

            def failed(e):
                """Show a task synchronization failure."""
                self.syncing = False
                self.error(e)

            self.async_call(read_activity, synced, failed)
        return True

    def render_activity(self):
        """Keep selection and scroll position; only touch rows that changed."""
        model = self.log.get_model()
        now = time.time()
        previous = getattr(self, "_activity_rows", [])

        for index, row in enumerate(self.tasks):
            duration = (now if row["state"] == "running" else row["updated"]) - row[
                "started"
            ]
            values = [
                str(row["id"]),
                row["label"],
                row["host"],
                row["state"],
                f"{max(0, int(duration))}s",
                row["detail"].splitlines()[-1] if row["detail"] else "",
            ]
            if index >= len(previous) or previous[index][0] != values[0]:
                model.insert(index, values)
                previous.insert(index, values)
            elif previous[index] != values:
                model[index] = values
                previous[index] = values
            if getattr(self, "pending_task", None) == values[0]:
                self.log.get_selection().select_path(index)
                self.log.scroll_to_cell(model[index].path)
                self.pending_task = None

        while len(previous) > len(self.tasks):
            model.remove(model[-1].iter)
            previous.pop()

        self._activity_rows = previous

    def sample_hosts(self):
        """Request a fresh metrics sample for connected hosts."""
        if not self.get_visible():
            return False
        if self.home.get_mapped():

            for monitor in self.monitors.values():
                monitor.tick()

        return True

    def stop_monitors(self, *_):
        """Cancel active performance monitors."""

        for monitor in self.monitors.values():
            monitor.stop()

    def stop_sessions(self, *_):
        """Stop host and guest sessions before closing."""

        for host in list(self.sessions):
            self.release_session(host)

    def release_session(self, host):
        """Release the selected connection and its resources."""
        self.pending.pop(host, None)
        session = self.sessions.pop(host, None)
        if session and not background.operations.submit(session.close):
            GLib.timeout_add_seconds(
                1, lambda: not background.operations.submit(session.close)
            )

    def host_inventory(self, uri, session=None, force=False, foreground=False):
        """Read guest inventory for one host."""
        data = session.read(force, foreground) if session else services.inventory(uri)
        # Multiple libvirt pools can share one filesystem. Measure only the
        # default VM destination, not a sum of possibly duplicated capacities.
        preferred = resources.preferred_pool(uri, False)
        pool = preferred or resources.default_disk_pool(data["pools"])
        data["disk_path"] = next(
            (
                p["path"]
                for p in data["pools"]
                if p["name"] == pool
                and resources.disk_pool(p)
                and p.get("directory")
                and p.get("path")
            ),
            "" if preferred else "/",
        )
        # Read RTD-Setup metadata once per host per minute, not every UI tick.
        stamp, metadata, physical = self.rtd_cache.get(uri, (0, {}, {}))
        if time.monotonic() - stamp > 60 or not stamp:
            try:
                metadata, physical = rtd.snapshot(uri)
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
            self.rtd_cache[uri] = (time.monotonic(), metadata, physical)
        data["processor"] = data.get("processor", {}) | physical

        for vm in data["vms"]:
            if vm["name"] in metadata:
                item = metadata[vm["name"]]
                vm.setdefault("template_role", str(item.get("role") or "server"))
                if vm["os"] == "unknown":
                    vm["os"] = str(item.get("os_family") or "unknown").lower()

        return data

    def refresh(self):
        """Request an inventory update."""
        if self.selected in self.tabs:
            self.tabs[self.selected].check_services()
        self.journal_poller.retry()
        self.poll()
        return self.inventory_tick(force=True)

    def inventory_tick(self, force=False):
        """Schedule inventory work for eligible hosts."""
        if not self.get_visible():
            return False

        for host, uri in self.hosts.items():
            if host in self.offline:
                continue
            if host in self.pending:
                if force and host in self.sessions:
                    self.sessions[host].changed()
                continue
            session = self.sessions.get(host)
            if session is None:
                session = self.sessions[host] = inventory.HostSession(uri)
            if not force and not session.ready():
                continue
            foreground = bool(self.selected and self.selected[0] == host)
            token = self.pending[host] = object()

            def got(data, h=host, request=token):
                """Apply only the current host inventory response."""
                if self.pending.get(h) is not request:
                    return
                self.pending.pop(h)
                if h not in self.offline:
                    self.info[h] = data
                self.rebuild()
                if self.install_progress and self.install_progress.task["host"] == h:
                    self.install_progress.update()

                for pair in list(self.restore_tabs):
                    if pair[0] == h and isinstance(data, dict):
                        self.restore_tabs.remove(pair)
                        if any(v["uuid"] == pair[1] for v in data["vms"]):
                            self.open_vm(*pair)

            self.async_call(
                lambda uri=uri, session=session, fg=foreground: self.host_inventory(
                    uri, session, force, fg
                ),
                got,
                got,
            )

        return True

    def inventory_icon(self, column, cell, model, it, *_):
        """Choose an inventory icon for the displayed row."""
        _, h, kind, uid = model[it]
        if kind == "vm":
            vm = self.vm(h, uid) or {}
            cell.set_property(
                "pixbuf",
                icons.guest(vm.get("os", "unknown"), vm.get("is_template", False)),
            )
        else:
            cell.set_property(
                "icon-name",
                {
                    "home": "view-grid-symbolic",
                    "favorites": "starred-symbolic",
                    "templates": "folder-templates-symbolic",
                    "host": "computer-symbolic"
                    if h == "local"
                    else "network-server-symbolic",
                }.get(kind, "system-search-symbolic"),
            )

    def dashboard(self):
        """Build the workstation overview."""
        host = self.host_view
        machines = [
            (h, v)
            for h, data in self.info.items()
            if isinstance(data, dict) and (not host or h == host)
            for v in data["vms"]
            if not v.get("is_template")
        ]

        def recent(item):
            """Render a recent task entry."""
            h, v = item
            pair = [h, v["uuid"]]
            return (
                self.history.index(pair) if pair in self.history else len(self.history),
                v["name"].casefold(),
            )

        machines.sort(key=recent)
        # Keep controls and sample streams alive across inventory refreshes.
        signature = (
            host,
            bool(host and self.host_terminal(host)),
            tuple(
                (h, v["uuid"], v["name"], v["state"], v["cpu"], v["memory"])
                for h, v in machines
            ),
            tuple(
                (
                    h,
                    self.host_label(h),
                    uri,
                    h in self.offline,
                    (
                        data["memory"],
                        data["cpus"],
                        data.get("disk_path"),
                        data.get("processor", {}).get("brand"),
                    )
                    if isinstance(data := self.info.get(h), dict)
                    else str(data),
                )
                for h, uri in self.hosts.items()
            ),
        )
        if signature == getattr(self, "dashboard_signature", None):
            return
        self.dashboard_signature = signature
        previous, self.monitors = self.monitors, {}
        clear(self.home)
        pack(
            self.home,
            spread(
                label(self.host_label(host) or "Virtual Machines", "page-title"),
                pack(
                    box(),
                    icon_button(
                        "preferences-system-symbolic",
                        "Template Manager",
                        self.new_template,
                    ),
                    button(
                        "Deploy Template",
                        self.deploy_template,
                        "folder-templates-symbolic",
                    ),
                    button(
                        "New Virtual Machine",
                        self.new,
                        "list-add-symbolic",
                        "suggested-action",
                    ),
                ),
            ),
        )
        self.highlight = button("", self.show_highlight, style="flat")
        self.highlight_text = label()
        self.highlight_text.set_ellipsize(3)
        self.highlight.add(self.highlight_text)
        pack(self.home, self.highlight)
        if not host:
            pack(
                self.home,
                spread(
                    label("Hosts", "heading"),
                    button(
                        "Add Host…", self.add_host, "network-server-symbolic", "flat"
                    ),
                ),
            )

        for h in [host] if host else self.hosts:
            data = self.info.get(h)
            edit = button(
                "Edit Connection…", lambda h=h: self.edit_connection(h), style="flat"
            )
            if isinstance(data, dict):
                uri = self.hosts[h]
                path = data.get("disk_path", "")
                monitor = previous.get(h)
                if monitor and (monitor.uri, monitor.path) == (uri, path):
                    previous.pop(h)
                else:
                    monitor = HostMonitor(uri, path)
                if "disk_path" in data and h not in self.offline:
                    self.monitors[h] = monitor
                count = sum(not vm.get("is_template") for vm in data["vms"])
                summary = detail(f"{count} machine" + ("" if count == 1 else "s"))
                title = label(self.host_label(h), "heading")
                item = card(
                    spread(
                        title,
                        summary,
                        button("Manage", lambda h=h: self.show_host(h), style="flat"),
                    )
                    if not host
                    else spread(detail(uri), summary, edit),
                    monitor.panel(data["cpus"]),
                )
                if host:
                    processor = data.get("processor", {})
                    if processor.get("brand") or processor.get("model"):
                        pack(
                            item,
                            spread(
                                detail(processor.get("brand") or processor["model"]),
                                button(
                                    "Processor Compatibility…",
                                    lambda h=h: self.host_processors(h),
                                ),
                            ),
                        )
                    more = menu_button(
                        "Host Options",
                        "view-more-symbolic",
                        [
                            ("Diagnostics", lambda: self.resources("Resources")),
                            ("Disconnect", lambda: self.connection(False)),
                        ],
                    )
                    actions = box()
                    if transport.address(uri):
                        pack(
                            actions,
                            button(
                                "Return to SSH"
                                if self.host_terminal(h)
                                else "SSH Terminal",
                                lambda h=h: self.ssh(h),
                                "utilities-terminal-symbolic",
                            ),
                        )

                    for kind in ("Storage pools", "Networks", "Templates"):
                        pack(actions, button(kind, lambda k=kind: self.resources(k)))

                    pack(item, pack(actions, more))
            elif data or h in self.offline:
                item = card(
                    label(
                        self.host_label(h)
                        + " · "
                        + (
                            "Disconnected" if h in self.offline else "Connection Failed"
                        ),
                        "heading",
                    ),
                    detail(
                        "Connect to browse machines."
                        if h in self.offline
                        else "Check host access and the virtualization service, then retry."
                    ),
                    pack(
                        box(),
                        button(
                            "Connect" if h in self.offline else "Retry",
                            lambda h=h: self.retry_host(h),
                        ),
                        edit,
                        button(
                            "Connection Details",
                            lambda h=h, data=data: document(
                                self,
                                self.host_label(h),
                                self.hosts[h] + "\n" + str(data or "Disconnected"),
                            ),
                        ),
                    ),
                )
            else:
                item = card(
                    spread(label("Connecting to " + self.host_label(h) + "…"), edit)
                )
            pack(self.home, item)

        for monitor in previous.values():
            monitor.stop()

        self.sample_hosts()
        if machines:
            pack(self.home, label("Machines" if host else "Recent Machines", "heading"))
            listing = card()

            for h, v in machines if host else machines[:6]:
                row = button(
                    "", lambda h=h, u=v["uuid"]: self.open_vm(h, u), style="flat"
                )
                describe(
                    row, f"Open {v['name']} on {self.host_label(h)} · {v['state']}"
                )
                title = label(v["name"], "heading")
                title.set_ellipsize(3)
                inner = spread(
                    pack(
                        box(True, 3),
                        pack(
                            box(),
                            Gtk.Image.new_from_pixbuf(
                                icons.guest(v.get("os", "unknown"))
                            ),
                            title,
                        ),
                        label(
                            f"{self.host_label(h)}   ·   {v['cpu']} vCPU   ·   {v['memory'] / 1024:g} GiB",
                            "muted",
                        ),
                    ),
                    label(v["state"]),
                    Gtk.Image.new_from_icon_name(
                        "go-next-symbolic", Gtk.IconSize.BUTTON
                    ),
                )

                for w in inner.get_children() + inner.get_children()[0].get_children():
                    if isinstance(w, Gtk.Label):
                        w.set_selectable(False)

                row.add(inner)
                row.get_style_context().add_class("machine-row")
                pack(listing, row)

            pack(self.home, listing)
        elif any(
            isinstance(self.info.get(h), dict) for h in ([host] if host else self.hosts)
        ):
            pack(
                self.home,
                card(
                    label("Create your first virtual machine", "heading"),
                    detail(
                        "Choose an operating system and a name. The setup assistant can download and verify the installer for you."
                    ),
                    button("Use a Saved Profile…", self.profiles),
                ),
            )
        self.home.show_all()
        self.update_highlight()

    def update_highlight(self):
        """Update the current dashboard highlight."""
        task = next(
            (
                t
                for t in self.tasks
                if t["state"] in ("running", "unconfirmed")
                and (
                    not self.host_view
                    or (
                        t["host"] == self.host_view
                        and t.get("uri") == self.hosts.get(self.host_view)
                    )
                )
            ),
            None,
        )
        self.highlight.set_visible(bool(task))
        if task:
            self.highlight.task_id = task["id"]
            stage = task["detail"].splitlines()[-1] if task["detail"] else task["state"]
            self.highlight_text.set_text(
                f"{task['label']} on {task['host']}  ·  {stage}"
            )
            describe(self.highlight, "View task: " + self.highlight_text.get_text())

    def show_highlight(self):
        """Open the highlighted dashboard item."""
        self.logs(self.highlight.task_id)

    def host_processors(self, h):
        """Inspect host processor capabilities."""
        info = self.info.get(h)
        if isinstance(info, dict):
            document(
                self,
                "Processor Compatibility · " + self.host_label(h),
                processors.report(info.get("processor", {})),
            )

    def compare_processors(self, pair):
        """Compare processor capabilities without moving a guest."""
        h, uid = pair
        vm = self.vm(*pair)
        if not vm:
            return self.error("Reconnect the source host first.")
        candidates = {
            f"{self.host_label(key)} · {key}": key
            for key, info in self.info.items()
            if isinstance(info, dict)
            and key not in self.offline
            and self.hosts[key] != self.hosts[h]
        }
        dest = None
        if candidates:
            answer = form(
                self,
                "Processor Compatibility · " + vm["name"],
                [("Compare with", ["Current host only", *candidates])],
                "Check",
            )
            if not answer:
                return
            dest = candidates.get(answer[0])
        source = self.hosts[h]
        destination = self.hosts[dest] if dest else None
        title = self.host_label(h) + (" → " + self.host_label(dest) if dest else "")
        progress = "Checking processor compatibility · " + title
        self.notify(progress)

        def done(report):
            """Display the completed compatibility report."""
            if self.hosts.get(h) != source or (
                dest and self.hosts.get(dest) != destination
            ):
                return self.error(
                    "Connection changed. Run the compatibility check again."
                )
            if self.notice_text == progress:
                self.notice.hide()
            document(self, "Processor Compatibility · " + title, report)

        self.async_call(
            lambda: processors.compatibility(source, vm["name"], uid, destination), done
        )

    def show_host(self, h):
        """Open the selected host overview."""
        self.host_view = h
        if h:
            self.host = h
        self.pages.set_current_page(0)
        self.dashboard()
        self.sync_selection()
        self.enable()

    def retry_host(self, h):
        """Retry inventory for a disconnected host."""
        self.show_host(h)
        self.info.pop(h, None)
        self.connection(True)

    def add_workspace(self, page):
        """Register a new workspace page."""
        def close():
            """Close this workspace and release its resources."""
            session = getattr(page, "ssh_session", None)
            if session is not None:
                if page.view.get_visible_child() is session:
                    session.destroy()
                    return
                if not session.retry.get_sensitive() and not confirm(
                    self,
                    "Close this machine view?",
                    "This also ends the SSH session for " + page.name_ + ".",
                    "Close View",
                ):
                    return
            page.destroy()

        page.close_tab = close
        self.pages.append_page(page, None)
        page.show_all()
        self.pages.set_current_page(self.pages.page_num(page))

    def describe(self, v, h):
        """Describe the selected guest and host."""
        if v.get("clone_pending"):
            return "Clone setup incomplete · Check Activity before using this machine."
        return f"{v['state']}   ·   {v['cpu']} vCPU   ·   {v['memory'] / 1024:g} GiB memory"

    def stats(self, v):
        """Summarize the guest resource counters."""
        return f"CPU time: {v['time_ns'] / 1e9:.1f} s    ·    {v['cpu']} virtual processors"

    def open_vm(self, h, uid, console_now=False):
        """Select or create the workspace for a guest."""
        pair = (h, uid)
        vm = self.vm(*pair)
        if not vm:
            return
        self.history = ([list(pair)] + [p for p in self.history if p != list(pair)])[
            :12
        ]
        store.put("recent", self.history)
        page = self.tabs.get(pair)
        if page is None:
            page = self.tabs[pair] = VMWorkspace(self, pair, vm)
            self.add_workspace(page)
            page.stage.hide()
        else:
            self.pages.set_current_page(self.pages.page_num(page))
        if console_now:
            page.open_display()

    def vm_action(self, op, pair=None):
        """Validate and dispatch a guest management action."""
        pair = pair or self.selected
        if not pair:
            return
        h, uid = pair
        vm = self.vm(*pair)
        if not services.permitted(vm, op):
            return
        n = vm["name"]
        if op == "console":
            return self.open_vm(h, uid, True)
        if op == "ssh":
            return self.guest_ssh(pair)
        if op == "rdp":
            return rdp.RemoteDesktop(self, pair, n).present_connection()
        if op == "serial":
            self.open_vm(h, uid)
            return self.tabs[pair].open_serial()
        if op == "iso":
            return media.Manager(self, guest=pair)
        if op == "automate":
            return self.profiles(pair)

        def run(value=None):
            """Submit the selected guest operation."""
            if pair in self.busy or not services.permitted(self.vm(*pair), op):
                return
            self.busy.add(pair)
            self.enable()

            def finished(result):
                """Refresh the view after successful completion."""
                self.busy.discard(pair)
                if isinstance(result, dict) and "task" in result:
                    self.started(result)
                self.enable()
                self.refresh()
                if pair in self.tabs and op in (
                    "snapshot",
                    "restore",
                    "delete-snapshot",
                ):
                    self.tabs[pair].update_details()

            def fail(reason):
                """Report the guest operation failure."""
                self.busy.discard(pair)
                self.enable()
                self.error(reason)
                self.refresh()

            self.async_call(
                lambda: services.action(h, n, op, value, uuid=uid), finished, fail
            )

        if op in ("off", "reset", "undefine", "restart", "shutdown"):
            verb = ACTIONS[op]
            body = {
                "undefine": "The definition will be removed. Its storage will be retained.",
                "shutdown": "The guest will be asked to shut down.",
                "restart": "The guest will be asked to restart.",
            }.get(op, "Unsaved work will be lost.")
            removing_template = op == "undefine" and vm.get("is_template")
            if removing_template:
                verb = "Remove Template"
                body = (
                    "Remove the definition and its snapshot metadata? "
                    "Disk files and deployed VMs will be retained."
                )
            if not confirm(
                self,
                f"{verb} ‘{n}’ on ‘{h}’?",
                body,
                verb,
                op in ("off", "reset", "undefine"),
            ):
                return
            if removing_template:
                return run("template")
        if op == "repair-title":
            if vm.get("legacy_title") and confirm(
                self,
                f"Show {n} in virt-manager?",
                f"On {h}, replace the old RTD status title with the domain name. The template status is retained in metadata. No disks will change.",
                "Fix Display Name",
                False,
            ):
                run()
        elif op == "snapshot":
            result = form(
                self,
                "Snapshot " + n,
                [("Name", time.strftime("snapshot-%Y%m%d-%H%M%S"))],
            )
            if result:
                run(result[0])
        elif op in ("clone", "template-copy"):
            if vm.get("template_stage") == "manual" and not confirm(
                self,
                "Installation complete?",
                "Check that setup is finished and the installer ISO is ejected.",
                "Continue",
                False,
            ):
                return
            sizes = defaults.choices()
            template = vm.get("is_template")
            preferred = resources.preferred_pool(self.hosts[h], op == "template-copy")
            pools = {
                f"{p['name']} · {p['path']}": p["name"]
                for p in self.info[h]["pools"]
                if resources.disk_pool(p) and p.get("directory")
            }

            uri = self.hosts[h]
            cpu = self.info[h].get("processor", {})

            def review_clone(proceed, size=None):
                """Request a review of the proposed clone."""
                if not vm.get("processor", {}).get("windows11"):
                    return proceed()

                def reviewed(result):
                    """Display the resulting clone plan."""
                    if self.hosts.get(h) != uri or not services.permitted(
                        self.vm(*pair), op
                    ):
                        return self.error(
                            "Connection or machine changed. Refresh and retry."
                        )
                    note, warn = result
                    if not warn or confirm(
                        self,
                        "Review Windows 11 compatibility",
                        note,
                        "Continue Anyway",
                        False,
                    ):
                        proceed()

                self.async_call(
                    lambda: services.clone_review(uri, n, uid, size, cpu), reviewed
                )

            if op == "template-copy":
                if not pools:
                    return message(
                        self,
                        "Connect an active directory pool for template disks first.",
                    )
                names = {v["name"] for v in self.info[h]["vms"]}
                base = presets.suggest(presets.template_copy_name(n), names)
                result = form(
                    self,
                    f"Create a full template copy of {n} · {h}",
                    [
                        ("Template name", base),
                        (
                            "Store disks in",
                            sorted(pools, key=lambda key: pools[key] != preferred),
                        ),
                    ],
                    "Create Copy",
                )
                if result:
                    new = services.valid(
                        presets.template_copy_name(services.valid(result[0]))
                    )
                    if new in names:
                        return message(
                            self, "That template already exists on this host."
                        )
                    review_clone(lambda: run((new, pools[result[1]])))
                return
            locations = sorted(
                ["Same as source", *pools],
                key=lambda key: bool(preferred) and pools.get(key) != preferred,
            )
            result = form(
                self,
                ("Deploy Template · " if template else "Full clone · ") + n,
                [
                    (
                        "New VM",
                        presets.suggest(
                            n, {v["name"] for v in self.info[h]["vms"]}, clone=True
                        )
                        if template
                        else n + "-copy",
                    ),
                    (
                        "Guest identity",
                        [
                            "Choose an identity policy…",
                            "Isolated Linux guest-agent boot",
                            "Offline virt-sysprep",
                            "Unchanged",
                        ],
                    ),
                    ("T-Shirt size", ["Keep source size", *sizes]),
                    ("Store disks in", locations),
                ],
                "Deploy" if template else "Clone",
                required_choice=1,
            )

            def confirm_clone():
                """Ask for final confirmation of the clone."""
                if not confirm(
                    self,
                    "Keep the source accounts and passwords?",
                    (
                        "Unchanged copies the machine ID, hostname and SSH host keys. Keep the clone off shared networks until these are unique. "
                        if result[1] == "Unchanged"
                        else "Personalization changes machine identity, not user credentials. "
                    )
                    + "Change shared passwords and review authorized keys before use.",
                    "Keep and Clone",
                    result[1] == "Unchanged",
                ):
                    return
                if any(v["name"] == result[0] for v in self.info[h]["vms"]):
                    return message(self, "That VM name already exists on this host.")
                run(
                    (
                        result[0],
                        {
                            "Unchanged": False,
                            "Isolated Linux guest-agent boot": "agent",
                            "Offline virt-sysprep": "sysprep",
                        }[result[1]],
                        sizes.get(result[2]),
                        pools.get(result[3]),
                    )
                )

            if result:
                services.clone_name(result[0])
                review_clone(confirm_clone, sizes.get(result[2]))
        elif op in ("restore", "delete-snapshot", "settings"):
            uri = self.hosts[h]

            def details():
                """Request the selected guest definition."""
                if op != "settings":
                    xml, snaps = services.details(uri, n, uid)
                    return xml, snaps, None, {}
                with closing(transport.connect(uri)) as conn:
                    dom = services.domain(conn, n, uid, "settings")
                    xml = dom.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE)
                    cpu = processors.host_details(conn, uri, ET.fromstring(xml))
                return xml, [], store.get("backup:" + h + uid), cpu

            def loaded(data):
                """Display the loaded guest details."""
                if self.hosts.get(h) != uri or not self.vm(*pair):
                    return self.error("Connection changed. Refresh and retry.")
                xml, snaps, backup, cpu = data
                if op == "settings":
                    from .hardware import Hardware

                    value = Hardware(self, xml, backup, cpu).edit()
                    if value and message(
                        self, f"Apply hardware changes to {h} / {n}?", True
                    ):
                        run(value)
                else:
                    if not snaps:
                        return message(self, "No snapshots")
                    result = form(
                        self, op + " · " + n, [("Snapshot", [s["name"] for s in snaps])]
                    )
                    if result and confirm(
                        self,
                        f"{ACTIONS[op]} ‘{result[0]}’ on {h} / {n}?",
                        "Changes can be lost.",
                        ACTIONS[op],
                    ):
                        run(result[0])

            self.async_call(details, loaded)
        else:
            run()

    def resources(self, kind):
        """Open the resource browser for the selected type."""
        h = self.host
        data = self.info.get(h)
        if not isinstance(data, dict):
            return message(self, data or "Connect to this host first")
        if kind == "Resources":
            return document(self, h, json.dumps(data, indent=2))
        if kind == "Templates":
            return self.new_template(h, installed=True)
        from .resources import Resources

        Resources(self, h, kind).present()

    def new_template(self, host=None, installed=False):
        """Start a new template definition."""
        from .templates import Manager

        self.safe(lambda: Manager(self, host, installed).present_manager())

    def deploy_template(self, host=None):
        """Choose a template for deployment."""
        self.new_template(host, installed=True)

    def deploy_source(self, h, v):
        """Create a deployment from the selected guest."""
        if not services.permitted(v, "clone"):
            return message(
                self, "Finish installation and shut down the template before deploying."
            )

        def select(metadata):
            """Pass selected template metadata to the deployment flow."""
            if v["name"] in metadata and not message(
                self,
                "RTD template metadata\n"
                + json.dumps(metadata[v["name"]], indent=2)
                + "\nContinue cloning?",
                True,
            ):
                return
            self.dispatch("clone", (h, v["uuid"]))

        self.async_call(lambda: rtd.templates(self.hosts[h]), select)

    def new(self):
        """Open the VM creation wizard."""
        self.safe(lambda: wizard.Wizard(self, self.host).present_wizard())

    def add_host(self):
        """Collect a new host connection."""
        r = form(
            self,
            "Add host · OpenSSH agent or configured alias",
            [
                ("Friendly alias", "server"),
                ("Hostname or SSH alias", ""),
                ("Username (optional)", ""),
                ("SSH port (optional)", ""),
                ("Scope", ["system", "session"]),
                ("Override libvirt URI", ""),
            ],
            "Test and add",
        )
        if not r:
            return

        name, hostname, user, port, scope, override = r
        try:
            uri = override or transport.ssh_uri(hostname, user, port, scope)
            transport.address(uri)
        except ValueError as exc:
            return message(self, str(exc))

        def success(data):
            """Register a newly verified connection."""
            store.add(name, uri)
            self.hosts = store.hosts()
            self.offline.discard(name)
            self.info[name] = data
            self.show_host(name)
            self.rebuild()
            message(
                self,
                f"Connected • {data['cpus']} CPUs • {data['memory']} MiB • KVM: {data['kvm']}",
            )

        self.async_call(lambda: self.host_inventory(uri), success)

    def edit_connection(self, host):
        """Open the editor for an existing connection."""
        ConnectionEditor(self, host)

    def set_host_label(self, host, name):
        """Store the host’s display label."""
        self.host_labels[host] = name

        for page in self.pages.get_children():
            if getattr(page, "ssh_host", None) == host:
                page.ssh_title = "SSH · " + name
                if self.pages.get_nth_page(self.pages.get_current_page()) is page:
                    self.ssh_title = page.ssh_title

    def apply_connection(self, host, original, uri, data, dialog, name):
        """Replace connection settings after validation."""
        if any(h == host for h, _ in self.busy):
            raise ValueError("Wait for the current machine operation to finish.")
        offline = data is None
        reset = original != uri or offline
        views = [
            page
            for page in self.pages.get_children()
            if getattr(page, "pair", (None,))[0] == host
            or getattr(page, "ssh_host", None) == host
        ]
        if (
            reset
            and views
            and not confirm(
                dialog,
                "Close views on " + self.host_label(host) + "?",
                "This closes the host’s open consoles and SSH terminals. VMs keep running.",
                "Close Views",
                False,
            )
        ):
            return False
        disconnected = self.offline | {host} if offline else self.offline - {host}
        store.edit_host(host, original, uri, disconnected, name)
        self.set_host_label(host, name)
        self.release_session(host)
        self.offline = disconnected
        self.hosts[host] = uri
        if reset:

            for page in views:
                page.destroy()  # Closing all of this host's views was confirmed above.

            for window in Gtk.Window.list_toplevels():
                if (
                    isinstance(window, resources.Resources)
                    and window.parent_window is self
                    and window.host == host
                ):
                    window.destroy()

            self.restore_tabs = [pair for pair in self.restore_tabs if pair[0] != host]
        if offline:
            self.info.pop(host, None)
        else:
            self.info[host] = data
        self.show_host(host)
        self.rebuild()
        self.notify(f"{name} · " + ("Saved offline" if offline else "Connected"))
        return True

    def connection(self, enabled):
        """Enable or disable the selected host connection."""
        if enabled:
            self.offline.discard(self.host)
        else:
            host = self.host
            terminals = [
                p
                for p in self.pages.get_children()
                if getattr(p, "ssh_host", None) == host
            ]
            pages = [page for (h, _), page in self.tabs.items() if h == host]
            if (
                terminals
                or any(
                    p.ssh_session is not None or p.serial.get_children() for p in pages
                )
            ) and not confirm(
                self,
                "Disconnect " + self.host_label(host) + "?",
                "This closes the host’s SSH and serial terminals. Interactive work may be lost. Detached deployments continue.",
                "Disconnect",
            ):
                return
            self.offline.add(host)
            self.release_session(host)

            for page in terminals:
                page.close_tab()

            for page in pages:
                page.close_console()

            self.info.pop(host, None)
        self.rebuild()
        self.refresh()

    def host_terminal(self, host):
        """Open an interactive terminal on a host."""
        return next(
            (
                page
                for page in self.pages.get_children()
                if getattr(page, "ssh_host", None) == host
            ),
            None,
        )

    def ssh(self, host):
        """Request an SSH workspace for the host."""
        uri = self.hosts.get(host)
        if not uri or host in self.offline or not transport.address(uri):
            return message(self, "Connect to an SSH host first.")
        existing = self.host_terminal(host)
        if existing is not None:
            self.pages.set_current_page(self.pages.page_num(existing))
            return
        terminal = ssh_terminal.SSHWorkspace(transport.ssh(uri))
        terminal.ssh_host = host
        terminal.ssh_title = "SSH · " + self.host_label(host)
        self.add_workspace(terminal)

    def guest_ssh(self, pair, quick=False):
        """Open a guest SSH session with the selected options."""
        h, uid = pair
        vm = self.vm(h, uid)
        if pair in self.busy or not services.permitted(vm, "ssh"):
            return
        page = self.tabs.get(pair)
        if page and page.ssh_session is not None:
            return self.return_to_ssh(page)
        uri, name = self.hosts[h], vm["name"]
        key = ssh_terminal.preference_key(uri, uid)
        saved = store.get(key, {})
        if quick and saved.get("primary"):
            options = saved
        else:
            options = ssh_terminal.GuestLogin(self, pair, name).choose()
            if not options:
                return
        current = self.vm(h, uid)
        if (
            self.hosts.get(h) != uri
            or not services.permitted(current, "ssh")
            or current["name"] != name
            or pair in self.busy
        ):
            return self.error("Guest or host changed. Refresh and retry.")
        argv = transport.guest_ssh(
            uri, uid, options["host"], options["user"], options["port"], options["jump"]
        )
        if options != saved:
            store.put(key, options)
            if pair in self.tabs:
                self.tabs[pair].prefer_ssh = options["primary"]
        self.open_vm(h, uid)
        self.tabs[pair].show_ssh(argv)

    def profiles(self, target=None):
        """Browse saved deployment profiles."""
        names = sorted(p.name for p in store.profiles().glob("*.yaml"))
        if not names:
            return message(self, "Save a profile in New VM or import YAML from File.")
        r = form(self, "Quick deployment", [("Profile", names)], "Review")
        if r:
            self.safe(
                lambda: wizard.Wizard(
                    self,
                    self.host,
                    profile.load(store.profiles() / r[0]),
                    rerun_target=target,
                ).present_wizard()
            )

    def import_profile(self):
        """Read a profile into the workstation."""
        path = choose(self, "Import profile")
        if path:
            wizard.Wizard(self, self.host, profile.load(path)).present_wizard()

    def export_profile(self):
        """Write the selected profile to a user-chosen path."""
        names = sorted(p.name for p in store.profiles().glob("*.yaml"))
        if not names:
            return message(self, "Save a profile first.")
        r = form(self, "Export profile", [("Profile", names)])
        if r:
            path = choose(self, "Export YAML", True)
            if path:
                Path(path).write_text(
                    profile.dump(profile.load(store.profiles() / r[0]))
                )

    def scripts(self):
        """Open the management view for provisioning scripts."""
        names = sorted(
            p.name
            for p in store.SCRIPTS.iterdir()
            if p.is_file() and not p.is_symlink()
        )
        if not names:
            return message(
                self, "Choose New Virtual Machine → Account & Setup → Add Script."
            )
        r = form(self, "Scripts", [("Script", names)])
        if r:
            document(self, r[0], (store.SCRIPTS / r[0]).read_text())

    def storage_locations(self):
        """Edit storage paths used for deployment."""
        hosts = [
            h
            for h, data in self.info.items()
            if isinstance(data, dict) and h not in self.offline
        ]
        if not hosts:
            return message(self, "Connect a host to choose a storage location.")
        options = form(
            self,
            "Storage Locations",
            [
                ("Host", sorted(hosts, key=lambda h: h != self.host)),
                ("Use for", ["Virtual machines", "Templates"]),
            ],
            "Continue",
        )
        if options:
            host, kind = options
            templates = kind == "Templates"
            resources.storage_location(
                self,
                self,
                host,
                templates,
                resources.preferred_pool(self.hosts[host], templates),
                lambda name: self.notify(f"{kind} · {host} · {name}"),
            )

    def iso(self):
        """Open installation media management."""
        media.refresh_releases(self)
        media.Manager(self)

    def started(self, result):
        """Track the newly submitted task."""
        task = result["task"]
        self.pending_task = str(task)
        self.activity.show()
        self.v.set_position(max(180, self.v.get_allocated_height() - 180))
        self.notify(f"Task {task} submitted. Follow progress in Activity.", task=task)
        rows = store.tasks(task)
        if rows and rows[0].get("vm_uuid"):
            self.show_install(rows[0], follow=True)
        self.poll()

    def show_install(self, task, follow=False):
        """Open deployment progress with optional follow mode."""
        if self.install_progress:
            self.install_progress.destroy()
        progress = InstallProgress(self, task, follow)
        self.install_progress = progress
        progress.connect("destroy", lambda *_: setattr(self, "install_progress", None))
        progress.update()

    def logs(self, i):
        """View the selected task log."""
        r = store.tasks(i)[0]
        if r["label"].startswith("Deploy "):
            return self.show_install(r)
        if r["state"] == "running" and r.get("clone_source"):
            choice = form(
                self, "Clone control", [("Action", ["Show details", "Cancel clone…"])]
            )
            if not choice:
                return
            if choice[0] == "Cancel clone…":
                if confirm(
                    self,
                    f"Cancel {r['label']} on {r['host']}?",
                    "The current disk or identity operation will finish first. "
                    "Keep the source stopped until Activity confirms cancellation. "
                    "Incomplete copies and disks are retained.",
                    "Cancel Clone",
                ):
                    self.async_call(
                        lambda: services.cancel_task(i),
                        lambda _: self.notify(
                            "Cancellation requested. Check Activity for the final result.",
                            task=i,
                        ),
                    )
                return
        if r["state"] == "running" and r["label"].startswith("Download "):
            choice = form(
                self,
                "Download control",
                [("Action", ["Show details", "pause", "resume", "cancel"])],
            )
            if not choice:
                return
            if choice[0] != "Show details":
                self.async_call(
                    lambda: transport.control(r["uri"], r["job"], choice[0])
                )
                return
        document(self, r["label"], r["detail"])

    def export_logs(self):
        """Save task diagnostics to a chosen file."""
        path = choose(self, "Export tasks", True)
        if path:
            Path(path).write_text(json.dumps(store.tasks(), indent=2))

    def preferences(self):
        """Open workstation settings."""
        defaults.preferences(self)

    def help(self):
        """Show the local help interface."""
        from .help_viewer import Guide

        def open_guide():
            """Open the bundled workstation handbook."""
            if getattr(self, "guide", None) is None:
                self.guide = Guide(self)
                self.guide.connect("destroy", lambda *_: setattr(self, "guide", None))
            self.guide.present()

        self.safe(open_guide)


def main():
    """Start the desktop application and load preferences."""
    if os.geteuid() == 0:
        raise SystemExit("Run the workstation as a regular user")
    libvirt.registerErrorHandler(lambda *_: None, None)
    inventory.start_events()

    def preference_error(reason):
        """Explain a failure to load startup settings."""
        print(reason, file=sys.stderr)
        GLib.idle_add(app.error, reason)

    with store.desktop_preferences(preference_error):
        app = Window()
        app.present()
        media.refresh_releases(app)
        Gtk.main()
