"""Per-host storage and network actions, bound to named rows."""

from . import services
from .widgets import (
    Gtk,
    box,
    button,
    card,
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
        if not self.get_visible():
            return
        self.set_sensitive(True)
        self.problem.set_text(reason)
        self.problem.show()

    def refresh(self):
        def done(info):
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
        def done(result):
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
        r = form(
            self,
            "New QCOW2 Volume · " + name,
            [("Name", "disk.qcow2"), ("Size (GiB)", "20")],
            "Create",
        )
        if r:
            self.run(name, "create", r)

    def create(self):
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
