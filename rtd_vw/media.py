#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  media.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      Browse target ISO stores and transfer images without blocking the GTK desktop.
#:: Value:        Select media on the machine where the guest will actually run.
#:: Usage:        Use through the Workstation launcher as the desktop user.
#:: Examples:     rtd-workstation
#:: Dependencies: Python 3.11+ and the Workstation runtime declared in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""Browse target ISO stores and transfer images without blocking the GTK desktop."""

from pathlib import Path
import time

from . import profile, services, target, transport
from .widgets import (
    Gtk,
    box,
    button,
    choose,
    confirm,
    detail,
    fit_window,
    form,
    label,
    pack,
    scroll,
)

FALLBACK = {
    "ubuntu": ["26.04", "24.04", "22.04"],
    "debian": ["13"],
    "fedora": ["45", "44"],
    "opensuse": ["16.1", "16.0", "15.6", "tumbleweed"],
}


def versions(owner, system):
    """Request the supported installer releases."""
    live = getattr(owner, "releases", {}).get(system, [])
    return list(dict.fromkeys(live + FALLBACK.get(system, [])))


def refresh_releases(owner):
    """Refresh suggestions independently so a slow vendor cannot delay other OSes."""
    if time.monotonic() < getattr(owner, "next_release_check", 0):
        return
    owner.next_release_check = time.monotonic() + 3600
    owner.releases = getattr(owner, "releases", {})

    def loaded(system, values):
        """Update release choices after discovery."""
        if values:
            owner.releases[system] = values

            for window in Gtk.Window.list_toplevels():
                if getattr(window, "parent_window", None) is owner and hasattr(
                    window, "update_versions"
                ):
                    window.update_versions(system)

    for system in FALLBACK:
        owner.async_call(
            lambda s=system: target.releases(s),
            lambda values, s=system: loaded(s, values),
            lambda _: None,
        )


class Manager(Gtk.Dialog):
    def __init__(self, owner, picker=None, *, guest=None):
        """Build the media browser for the selected host."""
        super().__init__(
            title="Media Manager",
            transient_for=picker or owner,
            modal=True,
            destroy_with_parent=True,
        )
        self.owner = owner
        self.picker = picker
        self.pair = guest
        self.fixed = bool(guest or picker)
        self.generation = 0
        fit_window(self, 850, 530)
        area = self.get_content_area()
        area.set_border_width(14)
        area.set_spacing(10)
        hosts = [
            h
            for h in owner.hosts
            if h not in owner.offline and isinstance(owner.info.get(h), dict)
        ]
        if guest:
            host, uid = guest
            self.guest = dict(name=owner.vm(*guest)["name"], uuid=uid)
            self.uri = owner.hosts[host]
            self.set_title("Attach ISO · " + self.guest["name"])
            hosts = [host]
            self.drives = []
            self.drive = Gtk.ComboBoxText()
            self.drive.get_cells()[0].set_property("ellipsize", 2)
            self.drive.get_accessible().set_name("CD/DVD drive")
            self.eject = button(
                "Eject", lambda: self.change_disc(""), "media-eject-symbolic"
            )
            self.drive.connect("changed", self.drive_changed)
            drive_row = pack(box(), label("CD/DVD drive"))
            drive_row.pack_start(self.drive, True, True, 0)
            pack(
                area,
                pack(drive_row, self.eject),
                detail(
                    "The disc is read-only. Shutting down the VM restores its saved drives."
                ),
            )
        elif picker:
            hosts = [h for h in hosts if h == picker.value("host")]
        # Keep the stable alias for routing; only the label is user-facing.
        self.host = Gtk.ComboBoxText()

        for host in hosts:
            self.host.append(host, owner.host_label(host))

        if hosts:
            selected = picker.value("host") if picker else owner.host
            self.host.set_active_id(selected if selected in hosts else hosts[0])
        self.host.set_sensitive(not self.fixed)
        self.refresh = button("Refresh", self.load, "view-refresh-symbolic")
        add_title, icon = "Add ISO…", "list-add-symbolic"
        if guest:
            if transport.address(self.uri):
                add_title, icon = "Upload ISO…", "go-up-symbolic"
            else:
                add_title, icon = "Browse…", "document-open-symbolic"
        self.add_iso = button(add_title, self.add_image, icon)
        self.download = button(
            "Download…", self.download_image, "folder-download-symbolic"
        )
        if guest:
            self.download.set_no_show_all(True)
        pack(
            area,
            pack(
                box(),
                label("Host"),
                self.host,
                self.refresh,
                self.add_iso,
                self.download,
            ),
        )
        self.cleanup = button("Clean Up Staged Media…", self.clean_media)
        self.cleanup.set_no_show_all(True)
        pack(area, self.cleanup)
        self.model = Gtk.ListStore(str, str, str, str)
        self.tree = Gtk.TreeView(model=self.model, search_column=0)

        for i, title in enumerate(["Image", "Location", "Size"]):
            cell = Gtk.CellRendererText(ypad=2 if owner.classic else 7, ellipsize=3)
            col = Gtk.TreeViewColumn(title, cell, text=i)
            col.set_min_width([280, 310, 100][i])
            col.set_expand(i == 0)
            col.set_resizable(True)
            col.set_sort_column_id(i)
            self.tree.append_column(col)

        self.tree.set_tooltip_column(3)
        area.pack_start(scroll(self.tree), True, True, 0)
        self.path = label()
        self.path.set_ellipsize(1)
        self.path.set_selectable(True)
        self.status = detail("")
        pack(area, self.path, self.status)
        self.add_button("Close", Gtk.ResponseType.CLOSE)
        self.use = button(
            "Attach ISO" if guest else "Use ISO" if picker else "Calculate SHA-256",
            self.select,
        )
        self.use.get_style_context().add_class("suggested-action")
        self.add_action_widget(self.use, Gtk.ResponseType.APPLY)
        self.tree.get_selection().connect("changed", self.selection)
        self.tree.connect(
            "row-activated",
            lambda *_: self.use.clicked() if self.use.get_sensitive() else None,
        )
        self.host.connect("changed", lambda *_: self.load())
        self.connect(
            "response",
            lambda _, response: (
                self.destroy() if response != Gtk.ResponseType.APPLY else None
            ),
        )
        self.connect("destroy", lambda *_: setattr(self, "generation", -1))
        self.show_all()
        self.load()

    def selection(self, selection):
        """Read the current media selection."""
        model, it = selection.get_selected()
        self.path.set_text(model[it][3] if it is not None else "")
        self.use.set_sensitive(
            it is not None and (not self.pair or self.drive.get_active() >= 0)
        )

    def drive_changed(self, *_):
        """Refresh choices for the selected virtual drive."""
        i = self.drive.get_active()
        occupied = i >= 0 and bool(self.drives[i]["path"])
        self.eject.set_sensitive(occupied)
        self.use.set_label("Replace ISO" if occupied else "Attach ISO")
        self.selection(self.tree.get_selection())

    def change_disc(self, path):
        """Request a checked disc replacement."""
        index = self.drive.get_active()
        if index < 0:
            return
        row = self.drives[index]
        name = self.guest["name"]
        if row["path"] and not confirm(
            self,
            f"Replace ‘{row['label']}’?" if path else f"Eject ‘{row['label']}’?",
            f"Make sure {name} has finished using this disc before removing it.",
            "Replace ISO" if path else "Eject",
            False,
        ):
            return
        host = self.pair[0]
        if (
            self.owner.hosts.get(host) != self.uri
            or self.pair in self.owner.busy
            or not services.permitted(self.owner.vm(*self.pair), "iso")
        ):
            self.status.set_text(
                "Machine or connection changed. Close and reopen this window."
            )
            return
        args = (self.guest, self.instance, row["dev"], row["path"], path)
        action = "Attach ISO" if path else "Eject ISO"

        def changed(warning):
            """Update the dialog after a media change."""
            text = f"Attached {Path(path).name}" if path else "Disc ejected"
            self.owner.notify(f"{name} · {text}" + (" · " + warning if warning else ""))
            self.destroy()

        self.work(
            "Preparing and attaching the ISO…" if path else "Ejecting disc…",
            lambda: services.track(
                host,
                action + " · " + name,
                lambda: transport.target_call(self.uri, "change_media", *args),
            ),
            changed,
            changing=True,
        )

    def work(self, status, fn, done, *, changing=False):
        """Run the host media operation off the UI thread."""
        self.generation += 1
        generation = self.generation
        self.status.set_text(status)
        if self.pair:
            self.drive.set_sensitive(False)
            self.eject.set_sensitive(False)
        if changing:
            self.owner.busy.add(self.pair)
            self.owner.enable()
            self.set_deletable(False)
            self.set_response_sensitive(Gtk.ResponseType.CLOSE, False)

        for w in (
            self.tree,
            self.refresh,
            self.cleanup,
            self.add_iso,
            self.download,
            self.use,
            self.host,
        ):
            w.set_sensitive(False)

        def finish(value, failed=False):
            """Display the completed media operation."""
            if changing:
                self.owner.busy.discard(self.pair)
                self.owner.enable()
            if generation != self.generation:
                return
            if changing:
                self.set_deletable(True)
                self.set_response_sensitive(Gtk.ResponseType.CLOSE, True)

            for w in (
                self.tree,
                self.refresh,
                self.cleanup,
                self.add_iso,
                self.download,
            ):
                w.set_sensitive(True)

            self.host.set_sensitive(not self.fixed)
            if self.pair:
                self.drive.set_sensitive(True)
                self.drive_changed()
            self.selection(self.tree.get_selection())
            if failed:
                self.status.set_text(str(value))
            else:
                done(value)

        self.owner.async_call(fn, finish, lambda reason: finish(reason, True))

    def load(self, selected_path=None):
        """Request the host’s current media inventory."""
        self.model.clear()
        if self.pair:
            self.drive.remove_all()
        self.selection(self.tree.get_selection())
        host = self.host.get_active_id()
        self.cleanup.set_visible(
            not self.fixed and bool(host) and self.owner.hosts[host].endswith("/system")
        )
        if not host:
            self.status.set_text("Connect a host to manage its installation media.")
            self.add_iso.set_sensitive(False)
            self.download.set_sensitive(False)
            return
        uri = self.owner.hosts[host]
        if self.pair and uri != self.uri:
            self.status.set_text(
                "Host connection changed. Close and reopen this window."
            )
            return

        def loaded(rows):
            """Populate the browser from the inventory result."""
            if self.pair:
                self.instance = rows["instance"]
                self.drives = rows["drives"]
                rows = rows["images"]

                for drive in self.drives:
                    self.drive.append_text(
                        drive["dev"] + " · " + (drive["label"] or "Empty")
                    )

                if all(d["path"] for d in self.drives):
                    self.drives.append(dict(dev="", path="", label=""))
                    self.drive.append_text("New temporary CD/DVD drive")
                self.drive.set_active(
                    next(i for i, d in enumerate(self.drives) if not d["path"])
                )
            self.rows = {r["path"]: r for r in rows}

            for r in rows:
                path = Path(r["path"])
                name = (
                    path.name
                    if not r["distribution"] or len(path.stem) != 64
                    else f"{r['distribution']} {r['version']} {r['edition']} · {path.name[:12]}"
                )
                self.add_row(path, name, r["size"], str(path) == selected_path)

            count = "1 image" if len(rows) == 1 else f"{len(rows)} images"
            folder = transport.media_directory(uri) or "~/Virtual-DVDs/Downloaded"
            hint = f"Add ISO copies to {folder}."
            if self.pair:
                hint = (
                    f"Upload ISO copies to {folder}."
                    if transport.address(uri)
                    else "Select an image or browse for a local ISO."
                )
            self.status.set_text(f"{count} on {self.owner.host_label(host)}. {hint}")

        self.work(
            "Looking for installation media…",
            lambda: (
                transport.target_call(
                    uri, "live_media", self.guest, transport.media_directory(uri)
                )
                if self.pair
                else transport.media(uri)
            ),
            loaded,
        )

    def add_row(self, path, name, size, select):
        """Add one image to the media list."""
        amount = (
            f"{size / 2**30:.2f} GiB" if size >= 2**30 else f"{size / 2**20:.2f} MiB"
        )
        it = self.model.append((name, str(path.parent), amount, str(path)))
        if select:
            self.tree.get_selection().select_iter(it)
            self.tree.scroll_to_cell(self.model.get_path(it))

    def clean_media(self):
        """Review media eligible for cleanup."""
        uri = self.owner.hosts[self.host.get_active_id()]

        def choose_copy(rows):
            """Ask which image to copy to the host."""
            if not rows:
                self.status.set_text("No staged media copies on this host.")
                return
            choices = {
                f"{r['guest']} · {r['token'].split('-')[-1]} · {r['size'] / 2**30:.2f} GiB · {r['token'][:12]}": r
                for r in rows
            }
            result = form(
                self, "Staged media copies", [("Copy", list(choices))], "Review"
            )
            if not result:
                return
            row = choices[result[0]]
            live = row["token"].endswith("-live")
            if confirm(
                self,
                "Delete this temporary ISO copy?"
                if live
                else "Eject and delete this installation copy?",
                f"{row['path']}\nThe copy must be unused. The original ISO is kept."
                if live
                else f"{row['path']}\nOnly continue if installation is finished or abandoned. This may eject the CD from the stopped guest {row['guest']}. Original media and VM disks are kept.",
                "Delete Copy",
            ):
                self.work(
                    "Checking attachments…",
                    lambda: transport.target_call(uri, "staged_media", row["token"]),
                    lambda _: self.status.set_text("Media copy removed."),
                )

        self.work(
            "Finding staged media…",
            lambda: transport.target_call(uri, "staged_media"),
            choose_copy,
        )

    def add_image(self):
        """Start an image transfer to the selected store."""
        if self.pair and self.owner.hosts.get(self.pair[0]) != self.uri:
            self.status.set_text(
                "Host connection changed. Close and reopen this window."
            )
            return
        if self.pair and not transport.address(self.uri):
            file = choose(self, "Choose an ISO for " + self.guest["name"])
            if file:
                path = Path(file)
                if path.suffix.lower() != ".iso":
                    self.status.set_text("Choose an ISO image (.iso).")
                    return

                def selected(size):
                    """Accept the local file chooser result."""
                    self.status.set_text(
                        "Local file selected. The original stays in its current folder."
                    )

                    for row in self.model:
                        if row[3] == file:
                            self.tree.get_selection().select_iter(row.iter)
                            self.tree.scroll_to_cell(row.path)
                            return

                    self.add_row(path, path.name, size, True)

                self.work("Checking image…", lambda: path.stat().st_size, selected)
            return
        path = choose(self, "Copy an ISO to " + self.host.get_active_text())
        if path:
            uri = self.owner.hosts[self.host.get_active_id()]
            self.work(
                "Copying and verifying the ISO…",
                lambda: transport.add_media(uri, path),
                self.load,
            )

    def download_image(self):
        """Collect distribution and version for download."""
        options = {}

        for system, title in [
            ("ubuntu", "Ubuntu Server"),
            ("ubuntu", "Ubuntu Desktop"),
            ("debian", "Debian"),
            ("fedora", "Fedora Server"),
            ("opensuse", "openSUSE"),
        ]:

            for release in versions(self.owner, system):
                desktop = title == "Ubuntu Desktop"
                if desktop and release == "22.04":
                    continue
                options[f"{title} {release}"] = (
                    system,
                    release,
                    "ubuntu-gnome" if desktop else "",
                )

        choice = form(
            self, "Download official ISO", [("Installer", list(options))], "Download"
        )
        if choice:
            system, release, preset = options[choice[0]]
            plan = profile.Profile(
                schema_version=1,
                name="media",
                distribution=system,
                version=release,
                preset=preset,
                host=self.host.get_active_id(),
            )

            def started(result):
                """Track the requested media download."""
                self.destroy()
                self.owner.started(result)

            self.work(
                "Submitting download…",
                lambda: services.submit(plan, download=True),
                started,
            )

    def select(self):
        """Return the selected image to the caller."""
        path = self.path.get_text()
        if self.pair:
            if path:
                self.change_disc(path)
            return
        uri = self.owner.hosts[self.host.get_active_id()]

        def loaded(digest):
            """Present the refreshed media choices."""
            if self.picker:
                self.picker.use_media(self.rows[path], digest)
                self.destroy()
            else:
                self.status.set_selectable(True)
                self.status.set_text(f"SHA-256 · {Path(path).name}\n{digest}")

        self.work(
            "Calculating SHA-256 on the host…",
            lambda: transport.target_call(uri, "media_digest", path),
            loaded,
        )
