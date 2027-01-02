#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  resources.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      Per-host storage and network actions, bound to named rows.
#:: Value:        Keep operations scoped to the resource selected on the current host.
#:: Usage:        Use through the Workstation launcher as the desktop user.
#:: Examples:     rtd-workstation
#:: Dependencies: Python 3.11+ and the Workstation runtime declared in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""Per-host storage and network actions, bound to named rows."""

from . import services, store, transport
from .widgets import (
    Gtk,
    box,
    button,
    card,
    confirm,
    message,
    describe,
    detail,
    document,
    form,
    label,
    pack,
    scroll,
    spread,
)


class Resources(Gtk.Window):
    def __init__(self, parent, host, kind):
        """Initialize the storage or network browser."""
        super().__init__(
            title=f"{kind} · {host}", transient_for=parent, destroy_with_parent=True
        )
        self.get_style_context().add_class("rtd")
        self.set_default_size(670, 470)
        self.parent_window = parent
        self.host = host
        self.kind = kind
        self.net = kind == "Networks"
        self.items = box(True, 12, 16)
        body = box(True, 4)
        self.add(body)
        self.problem = detail("")
        self.toolbar = spread(
            label(kind, "page-title"),
            button("Refresh", self.refresh),
            button(
                "New Network…" if self.net else "New Pool…",
                self.create,
                "list-add-symbolic",
                "suggested-action",
            ),
        )
        pack(body, pack(box(False, 0, 14), self.toolbar), self.problem)
        body.pack_start(scroll(self.items), True, True, 0)
        self.populate(parent.info[host])
        self.show_all()
        self.problem.hide()

    def populate(self, info):
        """Build resource rows for the selected host."""

        for w in self.items.get_children():
            w.destroy()

        rows = info["networks" if self.net else "pools"]
        if not rows:
            pack(
                self.items,
                detail(
                    "No resources yet. Use the New button to define one on this host."
                ),
            )

        for row in rows:
            name = row["name"]
            state = "Active" if row["active"] else "Inactive"
            if self.net:
                state += "  ·  " + row.get("summary", "Virtual network")
            elif row["active"]:
                state += f"  ·  {row['free'] / 2**30:.1f} GiB free of {row['capacity'] / 2**30:.1f} GiB"
            auto = describe(
                Gtk.Switch(active=row["autostart"], valign=Gtk.Align.CENTER),
                "Start " + name + " automatically",
            )

            def change(w, enabled, n=name):
                """Request an operation on the selected row."""
                self.run(n, "autostart", enabled)
                return True

            auto.connect("state-set", change)
            actions = box()
            if not row["active"]:
                pack(actions, button("Start", lambda n=name: self.run(n, "start")))
            elif not self.net:
                pack(
                    actions,
                    button("Volumes", lambda n=name: self.run(n, "volumes")),
                    button("New Volume…", lambda n=name: self.volume(n)),
                )
            pack(
                actions,
                button("View XML", lambda n=name: self.run(n, "xml"), style="flat"),
            )
            pack(
                self.items,
                card(
                    spread(label(name, "heading"), label("Autostart"), auto),
                    detail(state),
                    actions,
                ),
            )

        self.items.show_all()
        self.set_sensitive(True)

    def fail(self, reason):
        """Show the host operation failure."""
        if not self.get_visible():
            return
        self.set_sensitive(True)
        self.problem.set_text(reason)
        self.problem.show()

    def refresh(self):
        """Request a fresh resource list."""
        def done(info):
            """Apply the refreshed list to the view."""
            if not self.get_visible():
                return
            self.populate(info)
            self.parent_window.refresh()

        self.set_sensitive(False)
        self.problem.hide()
        self.parent_window.async_call(
            lambda: services.inventory(self.parent_window.hosts[self.host]),
            done,
            self.fail,
        )

    def run(self, name, op, value=None):
        """Submit the resource operation in the background."""
        def done(result):
            """Refresh the browser after the action completes."""
            if not self.get_visible():
                return
            self.set_sensitive(True)
            if op in ("xml", "volumes"):
                document(self, name, result)
            else:
                self.refresh()

        self.set_sensitive(False)
        self.problem.hide()
        self.parent_window.async_call(
            lambda: services.resource(self.host, self.kind, name, op, value),
            done,
            self.fail,
        )

    def volume(self, name):
        """Collect a storage volume selection."""
        r = form(
            self,
            "New QCOW2 Volume · " + name,
            [("Name", "disk.qcow2"), ("Size (GiB)", "20")],
            "Create",
        )
        if r:
            self.run(name, "create", r)

    def create(self):
        """Open the resource creation dialog."""
        fields = (
            [
                ("Name", "lab"),
                ("Mode", ["nat", "isolated", "bridge"]),
                ("IPv4 subnet or bridge", "192.168.125.0/24"),
            ]
            if self.net
            else [("Name", "images"), ("Existing directory", "/var/lib/libvirt/images")]
        )
        r = form(
            self, "New Network" if self.net else "New Storage Pool", fields, "Define"
        )
        if r:
            self.run(r[0], "define", r[1:] if self.net else r[1])


def storage_location(parent, owner, host, templates, selected, done):
    """Choose one host's pool; optionally create a home pool and remember the choice."""
    info = owner.info.get(host)
    if not isinstance(info, dict):
        return message(parent, "Connect the target host first.")
    uri = owner.hosts[host]
    kind = "templates" if templates else "virtual machines"
    choices = {
        f"{p['name']}  ·  {p.get('path') or 'Managed storage'}  ·  {p['free'] / 2**30:.1f} GiB free": p[
            "name"
        ]
        for p in info["pools"]
        if disk_pool(p)
    }
    home = "Create a folder in my home on " + host
    options = sorted(choices, key=lambda title: choices[title] != selected)
    fields = [("Location", options + [home])]
    if parent is not owner:
        fields.append(("Remember for new " + kind, True))
    result = form(parent, f"Storage for {kind} · {host}", fields, "Continue")
    if not result:
        return

    def apply(name):
        """Apply the proposed resource settings."""
        if parent is owner or result[1]:
            set_preferred_pool(uri, templates, name)
        done(name)

    if result[0] != home:
        return apply(choices[result[0]])
    suffix = "Templates" if templates else "Machines"
    value = form(
        parent,
        "Home storage · " + host,
        [
            ("Folder under ~/", "Virtual " + suffix),
            ("Pool name", "rtd-" + suffix.lower()),
        ],
        "Create",
    )
    if not value:
        return
    folder, name = value
    if uri.endswith("/system") and not confirm(
        parent,
        "Allow QEMU to reach this folder?",
        f"Create ~/{folder} on {host} and register an autostart storage pool. The QEMU service account will receive directory traversal access to your home and this folder, not permission to list their contents.",
        "Create Pool",
        False,
    ):
        return

    def create():
        """Submit the new resource definition."""
        pool = transport.target_call(uri, "home_pool", name, folder)
        return pool, services.inventory(uri)["pools"]

    def created(result):
        """Show the newly created resource."""
        pool, pools = result
        if isinstance(owner.info.get(host), dict):
            owner.info[host]["pools"] = pools
        if parent.get_visible():
            apply(pool)

    owner.async_call(
        create,
        created,
        lambda reason: message(parent, reason) if parent.get_visible() else None,
    )


def reserved_disk_path(path):
    """Resolve the disk location reserved for a guest."""
    return path.rstrip("/") in {"/var/lib/libvirt/qemu/nvram", "/var/lib/libvirt/boot"}


def disk_pool(item):
    """Exclude firmware and installer stores from virtual disk destinations."""
    return (
        item["active"]
        and item["name"].lower() not in {"nvram", "boot"}
        and not reserved_disk_path(item.get("path") or "")
    )


def default_disk_pool(pools):
    """Choose the default storage pool."""
    available = [p for p in pools if disk_pool(p)]

    for item in available:
        if item.get("path") == "/var/lib/libvirt/images":
            return item["name"]

    return next(
        (p["name"] for p in available if p["name"] == "default"),
        available[0]["name"] if available else "default",
    )


def pool_key(uri, templates):
    """Derive the host-specific pool preference key."""
    return "pool:" + uri + ":" + ("templates" if templates else "virtual machines")


def set_preferred_pool(uri, templates, name):
    """Save the preferred pool for this host."""
    store.put(pool_key(uri, templates), name)


def preferred_pool(uri, templates):
    """Read the host’s saved pool choice."""
    name = store.get(pool_key(uri, templates))
    if templates and not name and uri in ("qemu:///system", "qemu:///session"):
        name = store.get(pool_key(uri, False))
    return None if name and name.lower() in {"nvram", "boot"} else name
