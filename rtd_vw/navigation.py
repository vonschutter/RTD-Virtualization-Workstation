#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  navigation.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      Inventory navigation and contextual commands. Only an active workspace owns global
#::               VM actions.
#:: Value:        Keep the visible selection and action target aligned.
#:: Usage:        Use through the Workstation launcher as the desktop user.
#:: Examples:     rtd-workstation
#:: Dependencies: Python 3.11+ and the Workstation runtime declared in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""Inventory navigation and contextual commands. Only an active workspace owns global VM actions."""

import shutil

from gi.repository import Gio

from . import services, store, wizard
from .widgets import (
    Gdk,
    GLib,
    Gtk,
    button,
    describe,
    document,
    icon_button,
    menu_button,
    message,
)

ACTIONS = {
    "start": "Start",
    "resume": "Resume",
    "pause": "Pause",
    "console": "Open Console",
    "ssh": "SSH Terminal",
    "rdp": "Remote Desktop (RDP)",
    "serial": "Serial Terminal",
    "iso": "Attach ISO",
    "shutdown": "Shut Down",
    "restart": "Restart",
    "off": "Force Power Off",
    "reset": "Reset",
    "settings": "Machine Settings",
    "snapshot": "Take Snapshot",
    "restore": "Restore Snapshot",
    "delete-snapshot": "Delete Snapshot",
    "clone": "Clone",
    "template-copy": "Create Template Copy",
    "automate": "Run Scripts Again",
    "undefine": "Remove Definition",
}


def machine_menu(target, activate, toggle):
    """Build the contextual actions for a guest."""
    menu = Gtk.Menu()
    buttons = {}

    for title, group in (
        (
            None,
            (
                "console",
                "ssh",
                "rdp",
                "serial",
                "iso",
                "settings",
                "clone",
                "template-copy",
                "automate",
            ),
        ),
        ("Snapshots", ("snapshot", "restore", "delete-snapshot")),
        ("Power", ("start", "resume", "pause", "shutdown", "restart", "off", "reset")),
        (None, ("undefine",)),
    ):
        section = menu
        if title:
            parent = Gtk.MenuItem(label=title)
            section = Gtk.Menu()
            parent.set_submenu(section)
            menu.append(parent)
        elif buttons:
            menu.append(Gtk.SeparatorMenuItem())

        for op in group:
            if op == "off":
                section.append(Gtk.SeparatorMenuItem())
            item = Gtk.MenuItem(
                label=ACTIONS[op]
                + (
                    "…"
                    if op not in ("start", "resume", "pause", "console", "serial")
                    else ""
                )
            )
            item.connect("activate", lambda _, op=op: activate(op, target))
            buttons[op] = item
            section.append(item)

    menu.append(Gtk.SeparatorMenuItem())
    item = Gtk.MenuItem(label="Toggle Favorite")
    item.connect("activate", lambda _: toggle("favorites", target))
    menu.append(item)
    menu.show_all()
    return menu, buttons


class Navigation:
    def host_label(self, host):
        """Choose the display name for a host."""
        return self.host_labels.get(host, "Local Computer" if host == "local" else host)

    def setup_navigation(self):
        """Initialize the host tree and navigation controls."""
        self.history = store.get("recent", [])
        self.collapsed = set(store.get("collapsed", []))
        self.tree_signature = None
        self.refreshing_tree = False
        self.compact = False
        self.ssh_title = None
        self.host_view = None
        self.tasks = []
        self.busy = set()
        self.header = Gtk.HeaderBar(show_close_button=True, title="Virtual Machines")
        self.set_titlebar(self.header)
        self.header.pack_start(
            icon_button("sidebar-show-symbolic", "Toggle Sidebar (F9)", self.toggle_nav)
        )
        self.views = Gtk.MenuButton(label="Views ▾")
        describe(self.views, "Switch views or close the current view")
        menu = Gtk.Menu()
        menu.connect("show", self.populate_views)
        self.views.set_popup(menu)
        self.header.pack_start(self.views)
        self.app_menu = menu_button(
            "Main Menu",
            "open-menu-symbolic",
            [
                ("New Virtual Machine…", self.new),
                ("Create macOS VM…", self.create_macos),
                ("Template Manager…", self.new_template),
                ("Deploy Template…", self.deploy_template),
                ("Add Host…", self.add_host),
                ("Open Profile…", self.profiles),
                ("Import Profile…", lambda: self.safe(self.import_profile)),
                ("Export Profile…", lambda: self.safe(self.export_profile)),
                None,
                ("Media Manager…", self.iso),
                ("Attach ISO…", lambda: self.dispatch("iso", self.selected)),
                ("Storage Locations…", self.storage_locations),
                (
                    "Auto Unattend Editor…",
                    lambda: self.safe(lambda: wizard.open_unattend(self)),
                ),
                ("Guest Scripts…", self.scripts),
                ("Credentials…", lambda: self.safe(lambda: wizard.credentials(self))),
                None,
                ("Refresh", self.refresh),
                ("Full Screen", self.fullscreen_toggle),
                ("Preferences…", self.preferences),
                ("Keyboard Shortcuts", self.shortcuts),
                ("Help", self.help),
                (
                    "About",
                    lambda: message(
                        self,
                        "RTD Virtualization Workstation · 0.4.0\nExperimental KVM workstation",
                    ),
                ),
                ("Quit", self.close),
            ],
        )
        self.macos_entry = self.app_menu.get_popup().get_children()[1]
        self.iso_entry = next(
            item
            for item in self.app_menu.get_popup().get_children()
            if item.get_label() == "Attach ISO…"
        )
        self.iso_entry.set_no_show_all(True)
        self.macos_process = None
        self.header.pack_end(self.app_menu)
        self.activity_button = describe(
            button("Activity", self.toggle_activity, "view-list-symbolic"),
            "Show or Hide Activity (F8)",
        )
        self.header.pack_end(self.activity_button)
        self.machine_actions = Gtk.MenuButton()
        self.machine_actions.set_image(
            Gtk.Image.new_from_icon_name("view-more-symbolic", Gtk.IconSize.BUTTON)
        )
        describe(self.machine_actions, "Machine Actions")
        self.header.pack_end(self.machine_actions)
        self.primary = button("", self.primary_action, style="suggested-action")
        self.header.pack_end(self.primary)
        self.tree.set_activate_on_single_click(True)
        self.tree.set_enable_search(False)
        self.tree.get_accessible().set_name("Hosts and virtual machines")
        self.tree.connect("row-expanded", self.branch, False)
        self.tree.connect("row-collapsed", self.branch, True)
        self.connect("key-press-event", self.key_pressed)
        self.connect("size-allocate", self.adapt)
        self.nav_preference = store.get("nav", True)
        self.activity_preference = store.get("activity", False)
        self.log.set_activate_on_single_click(True)
        self.log.get_accessible().set_name("Recent tasks and results")

    def adapt(self, widget, rect):
        """Adjust navigation to the available window size."""
        compact = rect.width < 940
        if compact != self.compact:
            self.compact = compact
            self.nav.set_visible(not compact and self.nav_preference)
            self.activity.set_visible(not compact and self.activity_preference)
            self.enable()

    def toggle_nav(self):
        """Toggle visibility of the inventory sidebar."""
        self.nav.set_visible(not self.nav.get_visible())
        if not self.compact:
            self.nav_preference = self.nav.get_visible()

    def toggle_activity(self):
        """Toggle the activity panel."""
        self.activity.set_visible(not self.activity.get_visible())
        if self.activity.get_visible():
            self.v.set_position(
                min(
                    self.v.get_position(), max(180, self.v.get_allocated_height() - 180)
                )
            )
        if not self.compact:
            self.activity_preference = self.activity.get_visible()

    def shortcuts(self):
        """Register navigation accelerators."""
        document(
            self,
            "Keyboard Shortcuts",
            "F1    Workstation Help\nCtrl+N    New virtual machine\nCtrl+F    Search inventory\nCtrl+W    Close view\nCtrl+Page Up / Down    Switch views\nF5    Refresh\nF8    Activity\nF9    Sidebar\nF11    Full screen\n\nRelease guest input with Ctrl+Alt before using workstation shortcuts.",
        )

    def key_pressed(self, widget, event):
        """Route a keyboard shortcut to its action."""
        focus = self.get_focus()
        if focus and any(
            type(w).__name__ in ("Display", "Terminal") for w in ancestors(focus)
        ):
            return False
        key = Gdk.keyval_to_lower(event.keyval)
        ctrl = bool(event.state & Gdk.ModifierType.CONTROL_MASK)
        if ctrl and key == Gdk.KEY_f:
            self.nav.show()
            self.search.grab_focus()
        elif ctrl and key == Gdk.KEY_n:
            self.new()
        elif ctrl and key == Gdk.KEY_w and self.pages.get_current_page() > 0:
            self.pages.get_nth_page(self.pages.get_current_page()).close_tab()
        elif ctrl and key == Gdk.KEY_Page_Up:
            self.pages.prev_page()
        elif ctrl and key == Gdk.KEY_Page_Down:
            self.pages.next_page()
        elif key == Gdk.KEY_F1:
            self.help()
        elif key == Gdk.KEY_F5:
            self.refresh()
        elif key == Gdk.KEY_F8:
            self.toggle_activity()
        elif key == Gdk.KEY_F9:
            self.toggle_nav()
        elif key == Gdk.KEY_F11:
            self.fullscreen_toggle()
        else:
            return False
        return True

    def vm(self, h, uuid):
        """Resolve the selected guest."""
        data = self.info.get(h)
        if isinstance(data, dict) and h not in self.offline:
            return next((v for v in data["vms"] if v["uuid"] == uuid), None)

    def macos_available(self):
        """Check availability of macOS guest setup."""
        host = self.selected[0] if self.selected else self.host
        return self.hosts.get(host) == "qemu:///system" and self.macos_process is None

    def create_macos(self):
        """Start the macOS preparation workflow."""
        if not self.macos_available():
            return message(self, "Select a local qemu:///system connection first.")
        executable = shutil.which("rtd-macos-kvm-gui")
        if not executable:
            return message(
                self, "Install RTD Core Admin Tools on this computer to use macOS KVM."
            )
        if not message(
            self, "Open macOS KVM on this computer (qemu:///system)?", confirm=True
        ):
            return

        def finished(process, result):
            """Report completion of guest preparation."""
            self.macos_process = None
            self.refresh()
            self.enable()
            try:
                process.wait_check_finish(result)
            except GLib.Error as exc:
                message(self, f"macOS KVM stopped: {exc.message}")

        def launch():
            """Open the selected navigation target."""
            self.macos_process = Gio.Subprocess.new(
                [executable], Gio.SubprocessFlags.NONE
            )
            self.macos_process.wait_check_async(None, finished)
            self.enable()

        self.safe(launch)

    def enable(self):
        """Set action availability for the current selection."""
        self.macos_entry.set_sensitive(self.macos_available())
        self.macos_entry.set_tooltip_text("Requires a local qemu:///system connection")
        pair = self.selected
        vm = self.vm(*pair) if pair else None
        self.iso_entry.set_visible(services.permitted(vm, "iso"))
        self.iso_entry.set_sensitive(pair not in self.busy)
        self.machine_actions.set_visible(bool(pair))
        self.machine_actions.set_sensitive(bool(vm) and pair not in self.busy)
        if getattr(self, "menu_target", object()) != pair:
            self.menu_target = pair
            menu, self.buttons = machine_menu(pair, self.dispatch, self.toggle)
            self.machine_actions.set_popup(menu)

        for op, w in self.buttons.items():
            w.set_sensitive(services.permitted(vm, op) and pair not in self.busy)

        self.primary.hide()
        if pair:
            page = self.tabs.get(pair)
            self.buttons["ssh"].set_label(
                "Return to SSH" if page and page.ssh_session else "SSH Terminal…"
            )
            title = vm["name"] if vm else "Machine Unavailable"
            subtitle = (
                self.host_label(pair[0])
                + "  ·  "
                + (vm["state"] if vm else "Reconnect or refresh the host")
            )
            if self.classic:
                title = f"{title}  —  {subtitle}"
                subtitle = None
            self.header.set_title(title)
            self.header.set_subtitle(subtitle)
            if not vm:
                return
            op = {"Stopped": "start", "Paused": "resume", "Running": "console"}.get(
                vm["state"]
            )
            if op and services.permitted(vm, op):
                title = (
                    "Full Screen"
                    if op == "console"
                    and page
                    and page.view.get_visible_child_name() == "Console"
                    and page.connected
                    and not page.detached
                    else ACTIONS[op]
                )
                if (
                    op == "console"
                    and page
                    and page.prefer_ssh
                    and (page.ssh_session or "ssh" in page.reachable)
                    and page.view.get_visible_child_name() == "Overview"
                    and services.permitted(vm, "ssh")
                ):
                    title = "Return to SSH" if page.ssh_session else "Open SSH"
                self.primary.set_label(title)
                self.primary.set_sensitive(pair not in self.busy)
                describe(
                    self.primary,
                    f"{title} · {vm['name']} on {self.host_label(pair[0])}",
                )
                self.primary.show()
        else:
            self.header.set_title(
                self.ssh_title or self.host_label(self.host_view) or "Virtual Machines"
            )
            self.header.set_subtitle(None)

    def primary_action(self):
        """Choose the default action for the selected row."""
        if not self.selected:
            return
        vm = self.vm(*self.selected)
        if not vm:
            return
        if self.primary.get_label() == "Full Screen":
            return self.fullscreen_toggle()
        if self.primary.get_label() in ("Open SSH", "Return to SSH"):
            return self.safe(lambda: self.guest_ssh(self.selected, quick=True))
        op = {"Stopped": "start", "Paused": "resume", "Running": "console"}.get(
            vm["state"]
        )
        if op:
            self.dispatch(op, self.selected)

    def dispatch(self, op, pair):
        """Dispatch the requested navigation command."""
        if not pair or pair in self.busy or not services.permitted(self.vm(*pair), op):
            return
        self.safe(lambda: self.vm_action(op, pair))

    def branch(self, tree, it, path, collapsed):
        """Build the child rows of a navigation group."""
        if self.refreshing_tree or self.search.get_text():
            return
        key = tree.get_model()[it][1] or "favorites"
        if collapsed:
            self.collapsed.add(key)
        else:
            self.collapsed.discard(key)

    def sync_selection(self):
        """Keep the tree selection aligned with the workspace."""
        selection = self.tree.get_selection()
        selection.unselect_all()
        host = self.host if self.ssh_title else self.host_view

        def match(m, path, it):
            """Identify the row corresponding to the current target."""
            _, h, kind, uid = m[it]
            if (self.selected and kind == "vm" and (h, uid) == self.selected) or (
                not self.selected
                and ((kind == "host" and h == host) or (kind == "home" and not host))
            ):
                selection.select_iter(it)
                return selection.iter_is_selected(it)

        self.tree.get_model().foreach(match)

    def rebuild(self):
        """Rebuild the tree from the known inventory."""
        query = self.search.get_text().casefold().strip()
        favorites = store.get("favorites", [])
        rows = [(None, "Overview", "", "home", "")]
        groups = []
        starred = []
        templates = []

        for h in self.hosts:
            data = self.info.get(h)
            online = isinstance(data, dict)
            name = self.host_label(h)
            children = []
            if online:

                for v in sorted(data["vms"], key=lambda x: x["name"].casefold()):
                    v["is_template"] = bool(
                        v.get("template_role") not in (None, "none")
                        or v["name"].lower().startswith("template")
                    )
                    if (
                        query
                        not in (v["name"] + " " + name + " " + v["state"]).casefold()
                    ):
                        continue
                    status = (
                        "Setup incomplete" if v.get("clone_pending") else v["state"]
                    )
                    row = (h, v["name"] + "   ·   " + status, h, "vm", v["uuid"])
                    if v["is_template"]:
                        templates.append(
                            (
                                "@templates",
                                v["name"]
                                + " · "
                                + name
                                + " · "
                                + v.get("template_stage", v["state"]),
                                h,
                                "vm",
                                v["uuid"],
                            )
                        )
                        continue
                    children.append(row)
                    if [h, v["uuid"]] in favorites or [h, v["name"]] in favorites:
                        starred.append(
                            ("@star", v["name"] + "   ·   " + name, h, "vm", v["uuid"])
                        )

            if not query or children or query in name.casefold():
                groups.append(
                    (
                        None,
                        name
                        + (
                            ""
                            if online
                            else "   ·   "
                            + (
                                "Offline"
                                if data or h in self.offline
                                else "Connecting…"
                            )
                        ),
                        h,
                        "host",
                        "",
                    )
                )
                groups.extend(children)

        if starred:
            rows.extend([(None, "Favorites", "", "favorites", ""), *starred])
        rows.extend(groups)
        if templates or not query:
            rows.extend(
                [(None, "Templates", "@templates", "templates", ""), *templates]
            )
        if query and not groups and not templates:
            rows.append((None, "No matching machines", "", "empty", ""))
        if rows != self.tree_signature:
            self.tree_signature = rows
            self.refreshing_tree = True
            adj = self.tree.get_property("vadjustment")
            y = adj.get_value() if adj else 0
            model = self.tree.get_model()
            model.clear()
            parents = {}

            for parent, name, h, kind, uid in rows:
                it = model.append(parents.get(parent), [name, h, kind, uid])
                if kind in ("host", "favorites", "templates"):
                    parents[h or "@star"] = it

            for key, it in parents.items():
                if (
                    query
                    or (key if key != "@star" else "favorites") not in self.collapsed
                ):
                    self.tree.expand_row(model.get_path(it), False)

            self.refreshing_tree = False
            self.sync_selection()
            if adj and not query:
                GLib.idle_add(adj.set_value, y)
        self.enable()
        self.dashboard()

        for pair, page in self.tabs.items():
            page.refresh_vm(self.vm(*pair))

    def clicked(self, tree, event):
        """Handle pointer selection in the tree."""
        if event.button != 3:
            return False
        hit = tree.get_path_at_pos(int(event.x), int(event.y))
        if not hit:
            return True
        _, h, kind, uid = tree.get_model()[hit[0]]
        if kind == "host":
            menu = Gtk.Menu()
            edit = Gtk.MenuItem(label="Edit Connection…")
            edit.connect("activate", lambda _: self.edit_connection(h))
            menu.append(edit)
            menu.show_all()
            menu.popup_at_pointer(event)
            return True
        if kind != "vm":
            return True
        pair = (h, uid)
        menu, items = machine_menu(pair, self.dispatch, self.toggle)
        if pair in self.tabs and self.tabs[pair].ssh_session:
            items["ssh"].set_label("Return to SSH")

        for op, w in items.items():
            w.set_sensitive(
                services.permitted(self.vm(*pair), op) and pair not in self.busy
            )

        menu.popup_at_pointer(event)
        return True

    def toggle(self, key, pair):
        """Expand or collapse the selected group."""
        if not pair:
            return
        vm = self.vm(*pair)
        if not vm:
            return
        items = store.get(key, [])
        candidates = [list(pair), [pair[0], vm["name"]]]
        if any(c in items for c in candidates):
            items = [i for i in items if i not in candidates]
        else:
            items.append(list(pair))
        store.put(key, items)
        self.rebuild()

    def activate(self, tree, path, column):
        """Open an activated inventory row."""
        _, h, kind, uid = tree.get_model()[path]
        if kind == "vm":
            if self.selected == (h, uid) and self.selected in self.tabs:
                self.tabs[self.selected].check_services()
            self.open_vm(h, uid)
        elif kind == "templates":
            self.deploy_template()
        elif kind in ("host", "home"):
            self.host_view = h or None
            if h:
                self.host = h
            self.pages.set_current_page(0)
            self.selected = None
            self.dashboard()
            self.enable()
            self.sync_selection()
        if self.compact:
            self.nav.hide()

    def populate_views(self, menu):
        """Bind each action to the workspace displayed when the menu opened."""

        for child in menu.get_children():
            child.destroy()

        def entry(title, action):
            """Build a navigation entry."""
            item = Gtk.MenuItem(label=title)
            item.connect("activate", lambda _: action())
            menu.append(item)

        active = self.pages.get_nth_page(self.pages.get_current_page())
        if hasattr(active, "pair"):

            for name in ("Overview", "Console", "SSH", "Snapshots"):
                if not active.view.get_child_by_name(name):
                    continue
                entry(name, lambda name=name: active.view.set_visible_child_name(name))

            menu.append(Gtk.SeparatorMenuItem())
        entry("All Hosts", lambda: self.show_host(None))

        for page in self.pages.get_children()[1:]:
            title = (
                f"{page.name_} · {self.host_label(page.pair[0])}"
                if hasattr(page, "pair")
                else page.ssh_title
            )
            entry(
                title,
                lambda page=page: self.pages.set_current_page(
                    self.pages.page_num(page)
                ),
            )
            if page is not active and getattr(page, "ssh_session", None):
                entry("SSH · " + title, lambda page=page: self.return_to_ssh(page))

        if hasattr(active, "close_tab"):
            menu.append(Gtk.SeparatorMenuItem())
            closing_ssh = (
                hasattr(active, "pair")
                and active.view.get_visible_child_name() == "SSH"
            )
            entry("Close SSH" if closing_ssh else "Close View", active.close_tab)

        for child in menu.get_children():
            child.show()

    def return_to_ssh(self, page):
        """Restore focus to the SSH workspace."""
        if not page.disposed and page.ssh_session is not None:
            self.pages.set_current_page(self.pages.page_num(page))
            page.show_ssh()

    def switched(self, tabs, page, index):
        """Update navigation after switching workspaces."""
        previous = self.tabs.get(self.selected)
        if previous is not None and previous is not page:
            previous.cancel_service_check()
        self.ssh_title = getattr(page, "ssh_title", None)
        self.selected = getattr(page, "pair", None)
        if self.selected:
            self.host = self.selected[0]
            page.check_services()
        elif hasattr(page, "ssh_host"):
            self.host = page.ssh_host
        elif index == 0 and self.host_view:
            self.host = self.host_view
        self.sync_selection()
        self.enable()


def ancestors(w):
    """Enumerate parent rows for the selected entry."""

    while w:
        yield w
        w = w.get_parent()
