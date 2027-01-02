#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  templates.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      Browse RTD recipes and manage actual libvirt templates separately from recipes.
#:: Value:        Distinguish reusable recipes from existing guest disks.
#:: Usage:        Use through the Workstation launcher as the desktop user.
#:: Examples:     rtd-workstation
#:: Dependencies: Python 3.11+ and the Workstation runtime declared in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""Browse RTD recipes and manage actual libvirt templates separately from recipes."""

from gi.repository import GdkPixbuf

from . import answers, icons, presets, services, wizard
from .widgets import Gtk, box, fit_window, label, pack, scroll


WORKLOADS = {
    "server": "Base server with command-line tools",
    "lamp": "Apache web server with MySQL and PHP",
    "postfix": "Mail server with Postfix",
    "bind": "DNS server with BIND 9",
    "dhcp": "Network address assignment with Kea",
    "samba": "Windows-compatible file sharing",
    "print": "Network printing with CUPS",
    "graphical": "Server with a lightweight Xfce desktop",
    "docker": "Container host with Docker",
    "minecraft": "Minecraft server with Java",
    "minimal": "Minimal server installation",
    "ansible": "Automation and network administration",
    "kvm": "Virtualization host with KVM and libvirt",
}


def description(key, recipe):
    """Describe the selected template recipe."""
    if recipe.role == "server":
        return WORKLOADS[key.partition("-")[2]]
    if recipe.distribution == "windows":
        return "Virtual desktop · supply your own Windows ISO"
    label = recipe.title.split(" · ")[-1]
    return label if label.endswith("desktop") else label + " desktop"


class Manager(Gtk.Dialog):
    CREATE, CUSTOM, DEPLOY, REMOVE, REPAIR = range(1, 6)

    def __init__(self, parent, host=None, installed=False):
        """Initialize the template browser."""
        super().__init__(title="Template Manager", transient_for=parent, modal=True)
        self.parent_window = parent
        self.host = host or parent.host
        fit_window(self, 850, 580)
        area = self.get_content_area()
        area.set_border_width(12)
        self.tabs = Gtk.Notebook()
        area.pack_start(self.tabs, True, True, 0)
        self.views = []
        self.targets = {}

        for role, title in (("server", "Servers"), ("vdi", "Desktops (VDI)")):
            tree = self.page(
                title,
                ("Template", "Installation", "Details"),
                "Choose a preset to review its unattended setup, or start with a custom template.",
            )

            for key, recipe in presets.CATALOG.items():
                if recipe.role != role:
                    continue
                tree.get_model().append(
                    (
                        icons.guest(recipe.distribution),
                        recipe.title,
                        answers.filename(recipe),
                        f"{recipe.size}  ·  {description(key, recipe)}",
                        key,
                    )
                )

            tree.get_selection().select_path(0)

        tree = self.page(
            "Installed",
            ("Template", "Host", "Status"),
            "Deploy a stopped template or remove its definition. Disks are retained.",
        )

        for h, data in parent.info.items():
            if not isinstance(data, dict) or (host and host != h):
                continue

            for vm in data["vms"]:
                if not vm.get("is_template"):
                    continue
                key = str(len(self.targets))
                self.targets[key] = (h, vm["uuid"])
                status = " · ".join(
                    filter(None, (vm["state"], vm.get("template_stage")))
                )
                tree.get_model().append(
                    (icons.guest(vm.get("os"), True), vm["name"], h, status, key)
                )

        if self.targets:
            tree.get_selection().select_path(0)
        else:
            self.tabs.get_nth_page(2).pack_start(
                label("No templates yet. Choose Servers or Desktops to create one."),
                False,
                False,
                8,
            )
        self.add_button("Close", Gtk.ResponseType.CLOSE)
        self.custom = self.add_button("Custom Template…", self.CUSTOM)
        self.repair = self.add_button("Fix Display Name…", self.REPAIR)
        self.remove = self.add_button("Remove…", self.REMOVE)
        self.remove.get_style_context().add_class("destructive-action")
        self.deploy = self.add_button("Deploy…", self.DEPLOY)
        self.create = self.add_button("Create Template…", self.CREATE)

        for action in (self.create, self.deploy):
            action.get_style_context().add_class("suggested-action")

        self.show_all()
        self.tabs.set_current_page(2 if installed else 0)
        self.tabs.connect("switch-page", lambda _, page, index: self.update(index))

        for view in self.views:
            view.get_selection().connect(
                "changed", lambda *_: self.update(self.tabs.get_current_page())
            )

        self.update(self.tabs.get_current_page())

    def page(self, title, columns, hint):
        """Build a category of template choices."""
        model = Gtk.ListStore(GdkPixbuf.Pixbuf, str, str, str, str)
        tree = Gtk.TreeView(model=model, search_column=1)

        for i, heading in enumerate(columns, 1):
            col = Gtk.TreeViewColumn(heading)
            if i == 1:
                icon = Gtk.CellRendererPixbuf(xpad=6)
                col.pack_start(icon, False)
                col.add_attribute(icon, "pixbuf", 0)
            cell = Gtk.CellRendererText(
                ypad=2 if self.parent_window.classic else 7, ellipsize=3
            )
            col.pack_start(cell, True)
            col.add_attribute(cell, "text", i)
            col.set_min_width([245, 155, 160][i - 1])
            col.set_expand(i == 3)
            col.set_resizable(True)
            col.set_sort_column_id(i)
            tree.append_column(col)

        tree.set_tooltip_column(1 if title == "Installed" else 3)
        tree.connect(
            "row-activated",
            lambda *_: (
                self.deploy if tree == self.views[2] else self.create
            ).activate(),
        )
        page = pack(box(True, margin=12), label(hint))
        area = scroll(tree)
        page.pack_start(area, True, True, 0)
        self.tabs.append_page(page, Gtk.Label(label=title))
        self.views.append(tree)
        return tree

    def selected(self, index):
        """Resolve the selected template row."""
        model, it = self.views[index].get_selection().get_selected()
        return model[it][4] if it is not None else None

    def update(self, index):
        """Refresh the template details."""
        installed = index == 2
        key = self.selected(index)
        pair = self.targets.get(key)
        vm = (
            self.parent_window.vm(*pair)
            if pair and pair not in self.parent_window.busy
            else None
        )
        self.custom.set_visible(not installed)
        self.create.set_visible(not installed)
        self.create.set_sensitive(bool(key))
        self.deploy.set_visible(installed)
        self.remove.set_visible(installed)
        self.repair.set_visible(bool(installed and vm and vm.get("legacy_title")))
        self.repair.set_sensitive(services.permitted(vm, "repair-title"))
        self.deploy.set_sensitive(services.permitted(vm, "clone"))
        self.remove.set_sensitive(services.permitted(vm, "undefine"))

    def present_manager(self):
        """Open the template manager for this host."""
        try:
            response = self.run()
            index = self.tabs.get_current_page()
            key = self.selected(index)
        finally:
            self.destroy()
        if response in (self.CREATE, self.CUSTOM):
            dialog = wizard.Wizard(self.parent_window, self.host, template=True)
            if response == self.CUSTOM:
                dialog.set_value("template_role", "vdi" if index == 1 else "server")
                dialog.set_value("install_mode", "manual")
            else:
                dialog.set_value("preset", key)
            dialog.present_wizard()
        elif (
            response in (self.REMOVE, self.DEPLOY, self.REPAIR) and key in self.targets
        ):
            pair = self.targets[key]
            vm = self.parent_window.vm(*pair)
            if vm and vm.get("is_template"):
                if response == self.REPAIR:
                    self.parent_window.dispatch("repair-title", pair)
                elif response == self.REMOVE:
                    self.parent_window.dispatch("undefine", pair)
                else:
                    self.parent_window.deploy_source(pair[0], vm)
