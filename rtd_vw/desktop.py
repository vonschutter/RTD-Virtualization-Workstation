"""Coordinate GTK workspaces and async host work to keep the console responsive."""

import json
import os
import subprocess
import time
import traceback
import xml.etree.ElementTree as ET
from pathlib import Path

import libvirt

from . import (
    background,
    console,
    defaults,
    icons,
    inventory,
    media,
    presets,
    profile,
    resources,
    rtd,
    services,
    store,
    transport,
    wizard,
)
from .metrics import HostMonitor, Usage
from .navigation import ACTIONS, Navigation
from .widgets import (
    Gdk,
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
    form,
    icon_button,
    label,
    menu_button,
    message,
    pack,
    scroll,
    spread,
)

TITLE = "RTD Virtualization Workstation"


def clear(w):
    for child in w.get_children():
        child.destroy()


def table(columns):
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
        return self.scope.get_active_id(), [
            field.get_text() for field in self.endpoint_fields
        ]

    def name_only(self):
        return (
            self.endpoint() == self.initial_endpoint
            and self.server_name.get_text().strip() != self.owner.host_label(self.host)
        )

    def update_save(self, *_):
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
        field = Gtk.Entry(text=text, width_chars=27, activates_default=True)
        field.get_accessible().set_name(title)
        pack(self.body, spread(label(title), field))
        return field

    def feedback(self, text, busy=False):
        self.body.set_sensitive(not busy)
        for action in (self.OFFLINE, self.CONNECT):
            self.set_response_sensitive(action, not busy)
        self.status.set_text(text)
        self.status.show()

    def respond(self, _, response):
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
        super().__init__(title=TITLE)
        self.get_style_context().add_class("rtd")
        css = Gtk.CssProvider()
        css.load_from_path(str(Path(__file__).with_name("workstation.css")))
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), css, 600)
        self.set_default_size(*store.get("size", [1270, 825]))
        self.set_icon_name("computer")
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
        self.theme(store.get("theme", "System"))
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
        def work():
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
        if not self.get_visible():
            return False
        try:
            done(result)
        except Exception as exc:
            traceback.print_exc()
            self.error(exc)
        return False

    def notice_details(self):
        if self.notice_task:
            self.logs(self.notice_task)
        else:
            document(self, "Details", self.notice_text)

    def notify(self, text, details=None, task=None):
        self.notice_text = details or text
        self.notice_task = task
        self.status.set_text(text)
        self.notice.show_all()

    def error(self, exc):
        reason = str(exc)
        text = reason.splitlines()[0] if reason else "Operation failed. See Details."
        if "libvirt" in reason.lower() or "connect" in reason.lower():
            text = "Could not reach the host. Check the connection and refresh."
        self.notify(text, reason)
        return False

    def acknowledge(self):
        store.put(
            "acknowledged",
            [t["id"] for t in self.tasks if t["state"] in ("failed", "unconfirmed")],
        )
        self.poll()

    def safe(self, fn):
        try:
            fn()
        except Exception as exc:
            self.error(exc)

    def theme(self, mode):
        settings = Gtk.Settings.get_default()
        if mode == "System":
            settings.reset_property("gtk-application-prefer-dark-theme")
        else:
            settings.set_property("gtk-application-prefer-dark-theme", mode == "Dark")
        store.put("theme", mode)

    def fullscreen_toggle(self):
        self.full = not self.full
        if self.full:
            self.fullscreen()
        else:
            self.unfullscreen()

    def poll(self):
        if not self.get_visible():
            return False
        if not self.syncing:
            self.syncing = True

            current = (
                self.install_progress.task["id"] if self.install_progress else None
            )
            endpoints = {uri for h, uri in self.hosts.items() if h not in self.offline}

            def read_activity():
                store.sync(self.journal_poller, endpoints=endpoints)
                return (
                    store.tasks(summary=True),
                    store.tasks(current) if current else [],
                    store.get("acknowledged", []),
                )

            def synced(result):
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
        if not self.get_visible():
            return False
        if self.home.get_mapped():
            for monitor in self.monitors.values():
                monitor.tick()
        return True

    def stop_monitors(self, *_):
        for monitor in self.monitors.values():
            monitor.stop()

    def stop_sessions(self, *_):
        for host in list(self.sessions):
            self.release_session(host)

    def release_session(self, host):
        self.pending.pop(host, None)
        session = self.sessions.pop(host, None)
        if session and not background.operations.submit(session.close):
            GLib.timeout_add_seconds(
                1, lambda: not background.operations.submit(session.close)
            )

    def host_inventory(self, uri, session=None, force=False, foreground=False):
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
        stamp, metadata = self.rtd_cache.get(uri, (0, {}))
        if time.monotonic() - stamp > 60 or not stamp:
            try:
                metadata = rtd.templates(uri)
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
            self.rtd_cache[uri] = (time.monotonic(), metadata)
        for vm in data["vms"]:
            if vm["name"] in metadata:
                item = metadata[vm["name"]]
                vm.setdefault("template_role", str(item.get("role") or "server"))
                if vm["os"] == "unknown":
                    vm["os"] = str(item.get("os_family") or "unknown").lower()
        return data

    def refresh(self):
        self.journal_poller.retry()
        self.poll()
        return self.inventory_tick(force=True)

    def inventory_tick(self, force=False):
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
        host = self.host_view
        machines = [
            (h, v)
            for h, data in self.info.items()
            if isinstance(data, dict) and (not host or h == host)
            for v in data["vms"]
            if not v.get("is_template")
        ]

        def recent(item):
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
                    (data["memory"], data["cpus"], data.get("disk_path"))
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
                    more = menu_button(
                        "Host Options",
                        "view-more-symbolic",
                        [
                            ("SSH Terminal", self.ssh),
                            ("Diagnostics", lambda: self.resources("Resources")),
                            ("Disconnect", lambda: self.connection(False)),
                        ],
                    )
                    pack(
                        item,
                        pack(
                            box(),
                            *[
                                button(k, lambda k=k: self.resources(k))
                                for k in ("Storage pools", "Networks", "Templates")
                            ],
                            more,
                        ),
                    )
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
        self.logs(self.highlight.task_id)

    def show_host(self, h):
        self.host_view = h
        if h:
            self.host = h
        self.pages.set_current_page(0)
        self.dashboard()
        self.sync_selection()
        self.enable()

    def retry_host(self, h):
        self.show_host(h)
        self.info.pop(h, None)
        self.connection(True)

    def add_workspace(self, page):
        def close():
            self.tabs.pop(getattr(page, "pair", None), None)
            page.destroy()

        page.close_tab = close
        self.pages.append_page(page, None)
        page.show_all()
        self.pages.set_current_page(self.pages.page_num(page))

    def describe(self, v, h):
        if v.get("clone_pending"):
            return "Clone setup incomplete · Check Activity before using this machine."
        return f"{v['state']}   ·   {v['cpu']} vCPU   ·   {v['memory'] / 1024:g} GiB memory"

    def stats(self, v):
        return f"CPU time: {v['time_ns'] / 1e9:.1f} s    ·    {v['cpu']} virtual processors"

    def open_vm(self, h, uid, console_now=False):
        pair = (h, uid)
        vm = self.vm(*pair)
        if not vm:
            return
        n = vm["name"]
        self.history = ([list(pair)] + [p for p in self.history if p != list(pair)])[
            :12
        ]
        store.put("recent", self.history)
        if pair in self.tabs:
            page = self.tabs[pair]
            self.pages.set_current_page(self.pages.page_num(page))
            if console_now:
                page.open_display()
            return
        uri = self.hosts[h]
        page = box(True, 4)
        page.pair = pair
        page.name_ = n
        page.heading = label(n, "page-title")
        page.connected = False
        page.controls = {}
        self.tabs[pair] = page
        page.view = Gtk.Stack()
        page.stage = label()
        page.stage.set_ellipsize(3)
        switch = Gtk.StackSwitcher(stack=page.view, halign=Gtk.Align.CENTER, margin=3)
        pack(page, switch, page.stage)
        page.pack_start(page.view, True, True, 0)
        page.summary = label(self.describe(vm, h))
        page.perf = label(self.stats(vm))
        page.chart = Usage()
        page.chart.sample(vm)
        page.settings = button(
            "Settings",
            lambda: self.dispatch("settings", pair),
            "preferences-system-symbolic",
        )
        page.settings.set_sensitive(services.permitted(vm, "settings"))
        page.settings.set_tooltip_text(
            "Shut down the machine to change hardware"
            if vm["state"] != "Stopped"
            else "Machine settings"
        )
        summary = pack(
            box(True, 16, 20),
            card(
                spread(page.heading, page.settings),
                page.summary,
                detail(self.host_label(h) + "   ·   " + uid),
            ),
            card(label("Processor Usage", "heading"), page.chart, page.perf),
        )
        screen = box(True, 4)
        displays = Gtk.Stack()
        serial = box(True)
        graphical = box(True)
        displays.add_named(graphical, "Display")
        displays.add_named(serial, "Serial")
        snapshots = Gtk.TreeView(model=Gtk.TreeStore(str, str, str, str))
        for idx, col in enumerate(("Snapshot", "Created", "Memory", "Description")):
            snapshots.append_column(
                Gtk.TreeViewColumn(col, Gtk.CellRendererText(ypad=6), text=idx)
            )
        notes = editor(store.get("notes:" + h + vm["uuid"], ""))

        def attach():
            if not services.permitted(self.vm(*pair), "serial"):
                return
            if not serial.get_children():
                term = console.terminal(uri, uid)
                term.connect("child-exited", lambda w, *_: w.destroy())
                serial.pack_start(term, True, True, 0)
                serial.show_all()
            displays.set_visible_child_name("Serial")
            page.view.set_visible_child_name("Console")

        page.detached = None
        page.viewer = page.console_body = page.console_controls = None
        page.serial = serial

        def close_console(*_):
            page.connecting = False
            if page.viewer:
                page.viewer.stop()
            if page.detached:
                page.detached.destroy()
                page.detached = None
            else:
                # The toolbar and the display live in separate containers.
                if page.console_controls:
                    page.console_controls.destroy()
                if page.console_body:
                    page.console_body.destroy()
            page.viewer = page.console_body = page.console_controls = None
            page.connected = False
            if "console" in page.controls:
                page.controls["console"].set_label("Connect Display")
            clear(serial)
            displays.set_visible_child_name("Display")

        page.close_console = close_console
        page.connect("destroy", close_console)

        def display(reconnect=False):
            if not services.permitted(self.vm(*pair), "console"):
                return
            if getattr(page, "connecting", False):
                return
            request = page.connecting = object()
            displays.set_visible_child_name("Display")
            page.view.set_visible_child_name("Console")
            if page.connected:
                page.connecting = False
                if page.detached:
                    page.detached.present()
                if reconnect:
                    page.viewer.restart()
                return

            def failed(e):
                if page.connecting is not request:
                    return
                page.connecting = False
                self.error(e)

            def loaded(data):
                if page.connecting is not request:
                    return
                page.connecting = False
                if self.tabs.get(pair) is not page or not self.vm(*pair):
                    return
                protocol, uuid, heads = data
                clear(graphical)
                page.connected = False
                view = page.viewer = console.Display(
                    uri,
                    uuid,
                    protocol,
                    heads,
                    page.name_ + " · " + self.host_label(h),
                    allowed=lambda: (
                        self.tabs.get(pair) is page
                        and services.permitted(self.vm(*pair), "console")
                    ),
                )
                body = box(True, 4)
                controls = box(False, 3)

                def detach():
                    if page.detached:
                        page.detached.close()
                        return
                    window = page.detached = Gtk.Window(
                        title=page.name_ + " · " + self.host_label(h),
                        default_width=1024,
                        default_height=700,
                    )

                    def reattach(*_):
                        page.detached = None
                        window.remove(body)
                        body.remove(controls)
                        bar.pack_start(controls, True, True, 0)
                        bar.show_all()
                        graphical.pack_start(body, True, True, 0)
                        graphical.show_all()
                        describe(move, "Move Display to New Window")
                        self.enable()
                        return False

                    window.connect("delete-event", reattach)
                    bar.remove(controls)
                    pack(body, controls)
                    graphical.remove(body)
                    window.add(body)
                    describe(move, "Return Display to Main Window")
                    window.show_all()
                    self.enable()

                move = icon_button(
                    "window-new-symbolic", "Move Display to New Window", detach
                )
                pack(
                    controls,
                    icon_button(
                        "input-keyboard-symbolic", "Send Ctrl+Alt+Delete", view.cad
                    ),
                    icon_button(
                        "camera-photo-symbolic",
                        "Save Screenshot",
                        lambda: self.safe(
                            lambda: view.screenshot(choose(self, "Save PNG", True))
                        ),
                    ),
                    view.options,
                    move,
                )
                frame = Gtk.ScrolledWindow()
                frame.set_policy(Gtk.PolicyType.EXTERNAL, Gtk.PolicyType.EXTERNAL)
                frame.add(view)
                controls.pack_start(view.status, True, True, 0)
                body.pack_start(frame, True, True, 0)
                bar.pack_start(controls, True, True, 0)
                bar.show_all()
                graphical.pack_start(body, True, True, 0)
                page.controls["console"].set_label("Reconnect")
                page.console_controls = controls
                page.console_body = body
                graphical.show_all()
                page.connected = True
                self.enable()

            self.async_call(
                lambda: console.graphics(uri, page.name_, uid), loaded, failed
            )

        page.open_display = display
        page.open_serial = attach
        page.controls["console"] = button(
            "Connect Display", lambda: display(True), style="flat"
        )
        screen.pack_start(displays, True, True, 0)
        page.controls["serial"] = button("Serial Terminal", attach, style="flat")
        bar = pack(box(False, 3), *page.controls.values())
        bar.pack_end(detail("Release: Ctrl+Alt"), False, False, 4)
        pack(screen, bar)

        def update():
            def loaded(data):
                if self.tabs.get(pair) is not page:
                    return
                xml, snaps = data

                model = snapshots.get_model()
                model.clear()
                by_name = {s["name"]: s for s in snaps}
                nodes = {}

                def add_snapshot(name):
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
                snapshots.expand_all()

            self.async_call(lambda: services.details(uri, page.name_, uid), loaded)

        page.update_details = update
        snap = box(True)
        for op in ("snapshot", "restore", "delete-snapshot"):
            page.controls[op] = button(
                ACTIONS[op], lambda op=op: self.dispatch(op, pair)
            )
        for op, w in page.controls.items():
            w.set_sensitive(services.permitted(vm, op))
        pack(
            snap,
            pack(
                box(),
                *[page.controls[k] for k in ("snapshot", "restore", "delete-snapshot")],
                icon_button("view-refresh-symbolic", "Refresh Snapshots", update),
            ),
        )
        snap.pack_start(scroll(snapshots), True, True, 0)
        note = box(True)
        note.pack_start(scroll(notes), True, True, 0)
        pack(
            note,
            button(
                "Save notes",
                lambda: store.put("notes:" + h + vm["uuid"], content(notes)),
            ),
        )

        notes.set_size_request(-1, 115)
        notes.get_accessible().set_name("Machine Notes")
        pack(summary, card(label("Notes", "heading"), note))
        for title, w in [
            ("Overview", scroll(summary)),
            ("Console", screen),
            ("Snapshots", snap),
        ]:
            page.view.add_titled(w, title, title)

        def changed(*_):
            current = page.view.get_visible_child_name()
            if current == "Snapshots":
                update()
            elif (
                current == "Console"
                and not page.connected
                and displays.get_visible_child_name() != "Serial"
            ):
                display()
            self.enable()

        page.view.connect("notify::visible-child-name", changed)
        self.add_workspace(page)
        page.stage.hide()
        if console_now:
            display()

    def vm_action(self, op, pair=None):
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
        if op == "serial":
            self.open_vm(h, uid)
            return self.tabs[pair].open_serial()
        if op == "automate":
            return self.profiles(pair)

        def run(value=None):
            if pair in self.busy or not services.permitted(self.vm(*pair), op):
                return
            self.busy.add(pair)
            self.enable()

            def finished(result):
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
                    run((new, pools[result[1]]))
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
            if result:
                services.clone_name(result[0])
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
        elif op in ("restore", "delete-snapshot", "settings"):

            def loaded(data):
                xml, snaps = data
                if op == "settings":
                    root = ET.fromstring(xml)
                    key = "backup:" + h + root.findtext("uuid")
                    from .hardware import Hardware

                    value = Hardware(self, xml, store.get(key)).edit()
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

            self.async_call(lambda: services.details(self.hosts[h], n, uid), loaded)
        else:
            run()

    def resources(self, kind):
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
        from .templates import Manager

        self.safe(lambda: Manager(self, host, installed).present_manager())

    def deploy_template(self, host=None):
        self.new_template(host, installed=True)

    def deploy_source(self, h, v):
        if not services.permitted(v, "clone"):
            return message(
                self, "Finish installation and shut down the template before deploying."
            )

        def select(metadata):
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
        self.safe(lambda: wizard.Wizard(self, self.host).present_wizard())

    def add_host(self):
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
        ConnectionEditor(self, host)

    def set_host_label(self, host, name):
        self.host_labels[host] = name
        for page in self.pages.get_children():
            if getattr(page, "ssh_host", None) == host:
                page.ssh_title = "SSH · " + name
                if self.pages.get_nth_page(self.pages.get_current_page()) is page:
                    self.ssh_title = page.ssh_title

    def apply_connection(self, host, original, uri, data, dialog, name):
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
                page.close_tab()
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
                terminals or any(p.serial.get_children() for p in pages)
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

    def ssh(self):
        uri = self.hosts[self.host]
        if not transport.address(uri):
            return message(self, "Select an SSH host first.")
        terminal = console.terminal(uri)
        terminal.ssh_host = self.host
        terminal.ssh_title = "SSH · " + self.host_label(self.host)
        self.add_workspace(terminal)

    def profiles(self, target=None):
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
        path = choose(self, "Import profile")
        if path:
            wizard.Wizard(self, self.host, profile.load(path)).present_wizard()

    def export_profile(self):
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
        media.refresh_releases(self)
        media.Manager(self)

    def started(self, result):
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
        if self.install_progress:
            self.install_progress.destroy()
        progress = InstallProgress(self, task, follow)
        self.install_progress = progress
        progress.connect("destroy", lambda *_: setattr(self, "install_progress", None))
        progress.update()

    def logs(self, i):
        r = store.tasks(i)[0]
        if r["label"].startswith("Deploy "):
            return self.show_install(r)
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
        path = choose(self, "Export tasks", True)
        if path:
            Path(path).write_text(json.dumps(store.tasks(), indent=2))

    def preferences(self):
        defaults.preferences(self)

    def help(self):
        from .help_viewer import Guide

        def open_guide():
            if getattr(self, "guide", None) is None:
                self.guide = Guide(self)
                self.guide.connect("destroy", lambda *_: setattr(self, "guide", None))
            self.guide.present()

        self.safe(open_guide)


def main():
    if os.geteuid() == 0:
        raise SystemExit("Run the workstation as a regular user")
    libvirt.registerErrorHandler(lambda *_: None, None)
    inventory.start_events()
    app = Window()
    app.present()
    media.refresh_releases(app)
    Gtk.main()
