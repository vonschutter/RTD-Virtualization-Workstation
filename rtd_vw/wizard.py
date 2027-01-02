#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  wizard.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      Guided provisioning. Keep a draft separate from the validated deployment plan.
#:: Value:        Review the plan before committing resources on the target.
#:: Usage:        Use through the Workstation launcher as the desktop user.
#:: Examples:     rtd-workstation
#:: Dependencies: Python 3.11+ and the Workstation runtime declared in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""Guided provisioning. Keep a draft separate from the validated deployment plan."""

import tempfile
from pathlib import Path

import keyring
from pydantic import ValidationError

from . import (
    answers,
    defaults,
    legacy,
    media,
    resources,
    presets,
    processors,
    profile,
    providers,
    services,
    store,
)
from .widgets import (
    Gtk,
    box,
    button,
    card,
    choose,
    combo,
    confirm,
    content,
    detail,
    document,
    editor,
    fit_window,
    form,
    label,
    message,
    pack,
    read,
    scroll,
    spread,
)

OS_NAMES = {
    "ubuntu": "Ubuntu",
    "debian": "Debian",
    "fedora": "Fedora",
    "opensuse": "openSUSE",
    "sles": "SUSE Linux Enterprise",
    "rhel": "Red Hat Enterprise Linux",
    "zorin": "Zorin OS Core",
    "kali": "Kali Linux",
    "windows": "Windows",
}
VERSIONS = dict(
    **{key: versions[0] for key, versions in media.FALLBACK.items()},
    sles="15",
    windows="11",
    rhel="9",
    zorin="17",
    kali="rolling",
)
TESTED = {("ubuntu", "24.04"), ("debian", "13")}
LABELS = dict(
    preset="RTD auto-install preset",
    rtd_tools="Guest admin tools",
    full_name="Full name",
    user_group="Linux group",
    install_mode="Installation",
    template_role="Create as",
    host="Host",
    name="Machine name",
    description="Description",
    distribution="Operating system",
    version="Release",
    media="ISO path or HTTPS URL",
    sha256="SHA-256",
    pool="Storage pool",
    cores="Cores per socket",
    memory_mib="Memory (MiB)",
    disk_gib="Disk size (GiB)",
    disk_layout="Partitioning",
    network_type="Connection",
    network="Network or bridge",
    nic="Adapter",
    bus="Disk bus",
    format="Disk format",
    cpu="CPU mode",
    cpu_model="Custom CPU model",
    threads="Threads per core",
    tpm="Virtual TPM",
    username="Username",
    password_ref="Saved password",
    packages="Additional packages",
    baseline_snapshot="Take a baseline snapshot",
    autostart="Start with the host",
    timezone="Time zone",
)
OPTIONS = {
    "rtd_tools": {
        "off": "No RTD suite",
        "auto": "RTD · match preset",
        "headless": "RTD · Core only",
        "desktop": "RTD · Desktop + Themes",
        "vdi": "RTD · VDI + Themes",
    },
    "cpu": processors.MODES,
    "preset": {
        "": "Standard installation",
        **{
            key: ("Server" if item.role == "server" else "VDI") + " · " + item.title
            for key, item in presets.CATALOG.items()
        },
    },
    "install_mode": {"auto": "Auto install", "manual": "Boot ISO · interactive setup"},
    "template_role": {
        "none": "Virtual machine",
        "server": "Server template",
        "vdi": "Desktop template (VDI)",
    },
    "distribution": OS_NAMES,
    "display": {"spice": "SPICE", "vnc": "VNC"},
    "network_type": {
        "network": "Virtual network",
        "user": "User networking",
        "bridge": "Host bridge",
    },
    "firmware": {"bios": "BIOS", "uefi": "UEFI", "secure": "UEFI with Secure Boot"},
}
STEPS = [
    (
        "Machine",
        [
            "host",
            "template_role",
            "preset",
            "name",
            "distribution",
            "version",
            "install_mode",
            "rtd_tools",
            "media",
            "sha256",
        ],
        ["description"],
    ),
    (
        "Resources",
        ["cores", "memory_mib", "disk_gib", "pool", "network_type", "network"],
        [
            "sockets",
            "threads",
            "cpu",
            "cpu_model",
            "format",
            "disk_layout",
            "bus",
            "nic",
            "firmware",
            "tpm",
            "display",
            "monitors",
            "autostart",
        ],
    ),
    (
        "Account & Setup",
        ["username", "password_ref"],
        [
            "full_name",
            "user_group",
            "timezone",
            "locale",
            "keyboard",
            "packages",
            "baseline_snapshot",
        ],
    ),
    ("Review", [], []),
]


def credentials(parent, ref="keyring://rtd/guest"):
    """Collect credential references for the deployment."""
    response = form(
        parent,
        "Save Guest Password",
        [
            ("Credential name", "guest" if ref == legacy.LABEL else ref.split("/")[-1]),
            ("Password", None),
            ("Confirm password", None),
        ],
        "Save",
    )
    if not response:
        return
    name, a, b = response
    ref = "keyring://rtd/" + name
    profile.Profile(schema_version=1, name="check", password_ref=ref)
    if not a or a != b or "\n" in a or "\r" in a:
        raise ValueError("Enter matching, single-line passwords.")
    if keyring.get_password("rtd-vw", name) is not None and not confirm(
        parent,
        "Replace saved password?",
        f"Profiles using ‘{name}’ will use this new password.",
        "Replace",
    ):
        return
    keyring.set_password("rtd-vw", name, a)
    store.put("credentials", sorted(set(store.get("credentials", []) + [name])))
    return ref


def open_unattend(parent, *, machine=False):
    """Open unattended installer settings for this guest."""
    from .unattend import Editor

    Editor(parent, machine=machine).present_editor()


class Wizard(Gtk.Dialog):
    def __init__(self, parent, host, initial=None, rerun_target=None, template=False):
        """Initialize the wizard and its editable draft."""
        super().__init__(
            title="Run Scripts Again"
            if rerun_target
            else "Create Template"
            if template
            else "New Virtual Machine",
            transient_for=parent,
            modal=True,
        )
        self.get_style_context().add_class("rtd")
        self.parent_window = parent
        self.rerun = rerun_target
        self.template_only = template
        fit_window(self, 735, 660)
        self.prefs = defaults.settings()
        self.override = None
        self.devices = []
        self.commands = {
            key: editor("" if initial else self.prefs[key])
            for key in ("commands", "windows_commands")
        }
        self.keys = editor()
        self.sizes = defaults.choices()
        self.fields = {}
        self.rows = {}
        self.errors = {}
        self.jobs = []
        self.expanders = {}
        self.dirty = set()
        self.loading = True
        self.submitting = False
        self.schema = profile.Profile.model_json_schema()["properties"]
        area = self.get_content_area()
        self.step_label = label("", "steps")
        self.overview = label("", "muted")
        self.overview.set_ellipsize(3)
        pack(area, pack(box(False, 15, 12), self.step_label, self.overview))
        self.tabs = Gtk.Notebook(show_border=False, show_tabs=False)
        area.pack_start(self.tabs, True, True, 0)

        for i, (title, keys, extra) in enumerate(STEPS):
            page = box(True, 12, 16)
            pack(page, label(title, "page-title"))
            if i == 3:
                self.review_area = box(True, 10)
                pack(page, self.review_area)
            else:
                group = card()
                pack(page, group)
                if i == 1:
                    self.size = combo(["Custom", *self.sizes])
                    self.size.connect("changed", self.apply_size)
                    pack(group, spread(label("T-Shirt size"), self.size))

                for key in keys:
                    self.field(group, key)

                if i == 0:
                    self.answer_label = detail("")
                    self.answer_bar = pack(
                        box(),
                        button("Custom Answer File…", self.choose_answer),
                        button("Use Built-in", self.use_builtin),
                        self.answer_label,
                    )
                    self.unattend_button = button(
                        "Auto Unattend Editor…",
                        self.edit_unattend,
                        "document-edit-symbolic",
                    )
                    pack(page, self.unattend_button, self.answer_bar)
                    self.qualification = detail("")
                    self.media_buttons = pack(
                        box(),
                        button("Choose ISO…", self.local_iso),
                        button("Media Manager…", self.cached),
                    )
                    pack(
                        page,
                        self.qualification,
                        self.media_buttons,
                    )
                if i == 1:
                    self.capacity = detail("")
                    self.processor_summary = detail("")
                    self.device_list = box(True, 4)
                    pack(
                        page,
                        self.capacity,
                        self.processor_summary,
                        button("Host CPU & Features…", self.show_processor),
                        button("Storage Location…", self.location),
                        self.device_list,
                        button("Add Hardware…", self.add_device),
                    )
                if i == 2:
                    pack(
                        group,
                        button(
                            "Auto Unattend Editor…",
                            self.edit_unattend,
                            "document-edit-symbolic",
                        ),
                        button("Set Password…", self.password),
                        detail(
                            "RTD defaults uses the original build credential. Set Password saves a separate keyring credential. Profiles contain only references."
                        ),
                    )
                exp = Gtk.Expander(
                    label=[
                        "Description",
                        "Advanced Hardware",
                        "Localization, Packages & Snapshot",
                    ][i]
                )
                self.expanders[i] = exp
                more = card()
                exp.add(more)

                for key in extra:
                    self.field(more, key)

                pack(page, exp)
                if i == 2:

                    for title, w in [
                        ("SSH public keys · one per line", self.keys),
                        ("Post-install commands · Bash", self.commands["commands"]),
                        (
                            "Post-install commands · PowerShell",
                            self.commands["windows_commands"],
                        ),
                    ]:
                        frame = scroll(w)
                        frame.set_size_request(-1, 85)
                        w.get_accessible().set_name(title)
                        pack(page, card(label(title, "heading"), frame))

                    self.list = detail("")
                    pack(
                        more,
                        detail(
                            "Separate package names with spaces. Windows uses installer language packs, not Linux packages."
                        ),
                    )
                    pack(
                        page,
                        card(
                            label("Guest Automation", "heading"),
                            self.list,
                            pack(
                                box(),
                                button("Add Script…", self.script),
                                button("Ansible Pull…", self.ansible),
                                button("Remove Last", self.remove_last),
                            ),
                        ),
                    )
            self.tabs.append_page(scroll(page), Gtk.Label(label=title))

        self.problem = detail("")
        self.problem.get_style_context().add_class("warning")
        self.problem.set_margin_start(16)
        self.problem.set_margin_end(16)
        pack(area, self.problem)
        self.preview = editor("", False)
        self.add_button("Cancel", 0)
        self.back = self.add_button("Back", 4)
        self.forward = self.add_button("Next", 1)
        self.forward.get_style_context().add_class("suggested-action")
        self.fields["preset"].connect("changed", self.apply_preset)
        self.fields["distribution"].connect("changed", self.recommend)
        self.fields["network_type"].connect("changed", lambda *_: self.resources(False))
        if self.rerun:
            vm = parent.vm(*self.rerun)
            if not vm:
                raise ValueError("Machine unavailable.")
            initial = initial.model_copy(
                update={"name": vm["name"], "host": self.rerun[0]}
            )
        if initial is None and not isinstance(parent.info.get(host), dict):
            host = next(
                (h for h, d in parent.info.items() if isinstance(d, dict)), host
            )
        data = parent.info.get(host)
        used = {v["name"] for v in data["vms"]} if isinstance(data, dict) else set()
        base = presets.template_name("ubuntu", "server") if template else "ubuntu-dev"
        suggested = presets.suggest(base, used)
        self.apply_profile(
            initial
            or profile.Profile(
                schema_version=1,
                host=host,
                name=suggested,
                template_role="server" if template else "none",
                **self.prefs["account"],
                **defaults.os_options(self.prefs, "ubuntu"),
            ),
            fresh=initial is None,
        )
        self.show_all()
        self.go(0)
        if self.rerun:
            self.go(3)
        elif initial:
            self.advance_to_review()

    def apply_preset(self, w):
        """Populate the draft from a selected preset."""
        if self.loading:
            return
        recipe = presets.CATALOG.get(w.get_active_id())
        if not recipe:
            return
        self.clear_answer()
        self.loading = True
        try:
            if self.value("template_role") != "none":
                self.set_value("template_role", recipe.role)
            changing_os = recipe.distribution != self.value("distribution")
            self.set_value("distribution", recipe.distribution)
            self.set_value("install_mode", "auto")
            self.set_value(
                "rtd_tools",
                defaults.os_options(self.prefs, recipe.distribution, w.get_active_id())[
                    "rtd_tools"
                ],
            )
            if (
                changing_os
                or recipe.version
                and recipe.version != self.value("version")
            ):
                self.fields["media"].set_text("")
                self.set_value("sha256", "")
                self.dirty.discard("media")
            self.dirty.difference_update(("version", "firmware", "tpm", "bus", "nic"))
        finally:
            self.loading = False
        self.recommend(None)
        self.loading = True
        try:
            if recipe.version:
                self.set_value("version", recipe.version)
            self.suggest_name()
        finally:
            self.loading = False

        for index, title in enumerate(self.sizes, 1):
            if title.split()[0] == recipe.size:
                self.size.set_active(index)
                break

        saved = self.prefs["unattend"].get(recipe.distribution, {})
        if "disk_gib" in saved:
            self.set_value("disk_gib", saved["disk_gib"])
        self.update_summary()

    def apply_size(self, w):
        """Apply the requested resource size."""
        size = self.sizes.get(read(w))
        if not size or self.loading:
            return
        self.loading = True
        try:

            for k, v in zip(
                ("cores", "memory_mib", "disk_gib", "sockets", "threads"), [*size, 1, 1]
            ):
                self.set_value(k, v)
                self.dirty.add(k)

        finally:
            self.loading = False
        self.update_summary()

    def add_device(self):
        """Append a device to the draft."""
        names = {
            "Additional disk": "disk",
            "Virtual network": "network",
            "Host bridge": "bridge",
            "User-mode network": "user",
            "Sound card": "sound",
            "Random number generator": "rng",
            "Watchdog": "watchdog",
            "VirtIO SCSI controller": "controller",
        }
        result = form(self, "Add Hardware", [("Device", list(names))], "Continue")
        if not result:
            return
        kind = names[result[0]]
        value = ""
        if kind in ("disk", "network", "bridge"):
            field = {
                "disk": ("Size (GiB)", "20"),
                "network": ("Network", self.value("network")),
                "bridge": ("Bridge", "br0"),
            }[kind]
            result = form(self, "Add Hardware", [field], "Add")
            if not result:
                return
            value = result[0]
        try:
            if kind not in ("disk", "network", "bridge", "user") and any(
                d.kind == kind for d in self.devices
            ):
                raise ValueError("This device is already included.")
            self.devices.append(profile.Device(kind=kind, value=value))
            self.show_devices()
        except ValueError as exc:
            message(self, str(exc))

    def show_devices(self):
        """Refresh the list of guest devices."""

        for row in self.device_list.get_children():
            row.destroy()

        def remove(i):
            """Remove the selected draft device."""
            self.devices.pop(i)
            self.show_devices()

        for i, d in enumerate(self.devices):
            pack(
                self.device_list,
                spread(
                    label(
                        d.kind.title()
                        + " "
                        + d.value
                        + (" GiB" if d.kind == "disk" else "")
                    ),
                    button("Remove", lambda i=i: remove(i)),
                ),
            )

        self.device_list.show_all()

    def edit_unattend(self):
        """Edit guest-specific installer answers."""
        if self.override is not None:
            text = document(
                self, "Edit Custom Answer · This Machine Only", self.override, True
            )
            if text is not None:
                if not text.strip() or len(text.encode()) > 1048576 or "\0" in text:
                    return message(
                        self,
                        "Use a nonempty answer up to 1 MiB without NUL characters.",
                    )
                self.override = text
                self.answer_label.set_text("Edited custom answer")
            return
        open_unattend(self, machine=True)

    def apply_unattend(self, p, scripts):
        """Merge edited answer settings into the draft."""
        # Only the fields shown in the editor belong to this transaction.
        # In particular, never copy a preview ISO, host or checksum back.
        self.loading = True
        try:

            for key in (
                "name",
                "username",
                "full_name",
                "user_group",
                "password_ref",
                "keyboard",
                "timezone",
                "locale",
                "disk_gib",
                "disk_layout",
                "format",
                "firmware",
                "bus",
                "packages",
                "rtd_tools",
            ):
                value = getattr(p, key)
                if key == "password_ref":
                    value = legacy.credential_label(value)
                if key == "packages":
                    value = " ".join(value)
                if self.value(key) != value:
                    self.set_value(key, value)
                    self.dirty.add(key)
                    if key == "disk_gib":
                        self.size.set_active(0)

            if p.distribution != "windows":
                self.keys.get_buffer().set_text("\n".join(p.ssh_keys))

            for key, text in scripts.items():
                self.commands[key].get_buffer().set_text(text)

        finally:
            self.loading = False
        self.update_summary()
        if self.tabs.get_current_page() == 3:
            self.review()

    def choose_answer(self):
        """Choose an external installer answer file."""
        path = choose(self, "Select a trusted UTF-8 installer answer file")
        if not path:
            return
        try:
            with Path(path).open("rb") as f:
                raw = f.read(1048577)
            if not raw.strip() or len(raw) > 1048576 or b"\0" in raw:
                raise ValueError("Choose a nonempty text file up to 1 MiB.")
            self.override = raw.decode("utf-8-sig")
            self.set_value("preset", "")
            self.answer_label.set_text(Path(path).name)
            self.answer_label.set_ellipsize(3)
            self.answer_label.set_max_width_chars(32)
            self.update_summary()
        except (ValueError, OSError) as exc:
            message(self, str(exc))

    def use_builtin(self):
        """Select the built-in answer generator."""
        self.clear_answer()
        self.update_summary()

    def clear_answer(self):
        """Clear the custom answer selection."""
        self.override = None
        self.answer_label.set_text("Built-in definition")

    def skip_setup(self):
        """Skip optional guest setup."""
        return self.value("install_mode") == "manual" or self.override is not None

    def setup_commands(self):
        """Collect additional first-boot commands."""
        if self.skip_setup() or self.rerun:
            return ""
        return content(
            self.commands[
                "windows_commands"
                if self.value("distribution") == "windows"
                else "commands"
            ]
        ).strip()

    def field(self, group, key):
        """Create a labeled wizard field."""
        spec = self.schema[key]
        title = LABELS.get(key, key.capitalize())
        if key == "host":
            w = Gtk.ComboBoxText()

            for host in self.parent_window.hosts:
                w.append(host, self.parent_window.host_label(host))

            w.set_active(0)
        elif key in ("pool", "network", "password_ref", "version", "cpu_model"):
            w = Gtk.ComboBoxText.new_with_entry()
            w.get_child().get_accessible().set_name(title)
            if key == "password_ref":
                if self.prefs["account"]["password_ref"] == legacy.REFERENCE:
                    w.append_text(legacy.LABEL)

                for credential in store.get("credentials", []):
                    w.append_text(credential)

        elif "enum" in spec:
            w = Gtk.ComboBoxText()

            for item in spec["enum"]:
                if key == "template_role" and self.template_only and item == "none":
                    continue
                w.append(item, OPTIONS.get(key, {}).get(item, item))

        elif spec["type"] == "integer":
            w = Gtk.SpinButton.new_with_range(spec["minimum"], spec["maximum"], 1)
        elif spec["type"] == "boolean":
            w = Gtk.CheckButton()
        else:
            w = Gtk.Entry()
        w.get_accessible().set_name(title)
        w.set_size_request(205, -1)
        if key == "media":
            self.automatic = Gtk.CheckButton(
                label="Find or download the verified official installer"
            )
            self.automatic.connect("toggled", self.changed, "media")
            pack(group, self.automatic)
            w.set_placeholder_text("Path on the target host")
        self.fields[key] = w
        row = spread(label(title), w)
        self.rows[key] = row
        error = detail("")
        error.get_style_context().add_class("warning")
        error.set_no_show_all(True)
        self.errors[key] = error
        pack(group, row, error)
        w.connect(
            "toggled" if isinstance(w, Gtk.CheckButton) else "changed",
            self.changed,
            key,
        )

    def value(self, key):
        """Read the selected field from the draft."""
        if key == "media" and self.automatic.get_active():
            return "official"
        w = self.fields[key]
        if isinstance(w, Gtk.ComboBoxText) and not w.get_has_entry():
            return w.get_active_id()
        return read(w)

    def set_value(self, key, value):
        """Update the requested input control."""
        if key == "media":
            self.automatic.set_active(value == "official")
            if value == "official":
                return
        w = self.fields[key]
        if isinstance(w, Gtk.ComboBoxText):
            if w.get_has_entry():
                w.get_child().set_text(value)
            else:
                w.set_active_id(value)
        elif isinstance(w, Gtk.CheckButton):
            w.set_active(value)
        elif isinstance(w, Gtk.SpinButton):
            w.set_value(value)
        else:
            w.set_text(value)

    def changed(self, w, key):
        """Refresh dependent fields after an edit."""
        if self.loading:
            return
        if key in ("cores", "threads", "sockets", "memory_mib", "disk_gib"):
            self.size.set_active(0)
        if key in ("distribution", "install_mode", "version"):
            self.clear_answer()
        recipe = presets.CATALOG.get(self.value("preset"))
        if recipe and (
            key in ("distribution", "install_mode")
            or (key == "template_role" and self.value(key) not in ("none", recipe.role))
            or (key == "version" and recipe.distribution == "windows")
        ):
            self.set_value("preset", "")
        if key == "host":
            self.dirty.discard("pool")
        if key in ("host", "template_role") and "pool" not in self.dirty:
            self.resources(True)
        if key in ("host", "template_role", "preset"):
            self.suggest_name()
        self.dirty.add(key)
        self.errors[key].hide()
        w.get_accessible().set_description("")
        w.get_style_context().remove_class("error")
        self.update_summary()

    def processor(self):
        """Read the chosen processor configuration."""
        data = self.parent_window.info.get(self.value("host"))
        return data.get("processor", {}) if isinstance(data, dict) else {}

    def show_processor(self):
        """Display processor details for review."""
        document(self, "Host CPU & Features", processors.report(self.processor()))

    def update_summary(self):
        """Refresh the proposed machine summary."""
        val = self.value
        self.rows["rtd_tools"].set_visible(
            not self.skip_setup() and val("distribution") != "windows"
        )
        self.rows["preset"].set_visible(val("install_mode") == "auto")
        self.answer_bar.set_visible(val("install_mode") == "auto")
        self.unattend_button.set_visible(
            val("install_mode") == "auto" and not self.rerun
        )
        self.unattend_button.set_label(
            "Edit Custom Answer…"
            if self.override is not None
            else "Auto Unattend Editor…"
        )
        self.rows["disk_layout"].set_visible(
            not self.skip_setup() and len(profile.disk_layouts(val("distribution"))) > 1
        )
        self.automatic.set_sensitive(
            val("distribution") in ("ubuntu", "debian", "opensuse", "fedora")
            or self.automatic.get_active()
        )
        win = val("distribution") == "windows"
        cpu = self.processor()
        self.rows["cpu_model"].set_visible(val("cpu") == "custom")
        summary = processors.HINTS.get(val("cpu"), "")
        if win and val("version") == "11":
            summary += "\n" + processors.windows_check(cpu)[0]
        self.processor_summary.set_text(summary)

        for w, show in [
            (self.keys, not win),
            (self.commands["commands"], not win),
            (self.commands["windows_commands"], win),
        ]:
            w.get_parent().get_parent().set_visible(show)

        self.overview.set_text(
            f"{self.parent_window.host_label(val('host'))}   /   {val('name')}     ·     {val('cores') * val('sockets') * val('threads')} vCPU     ·     {val('memory_mib') / 1024:g} GiB memory     ·     {val('disk_gib')} GiB disk"
        )
        tested = (val("distribution"), val("version")) in TESTED and val(
            "media"
        ) == "official"
        self.qualification.set_text(
            "Tested installer family: Ubuntu Server 24.04.5 and Debian 13.8.0 on x86-64. Official downloads are verified; newer point releases may differ."
            if tested
            else "Experimental combination. For custom media, provide a trusted SHA-256 checksum."
        )
        recipe = presets.CATALOG.get(val("preset"))
        if recipe:
            summary = " · ".join(
                filter(None, [recipe.environment, " ".join(recipe.packages)])
            )
            self.qualification.set_text(
                recipe.title
                + " · "
                + (summary or "Base system")
                + (
                    ". Supply an installer ISO and SHA-256."
                    if not self.automatic.get_active()
                    else ". Check package availability for this release."
                )
            )
        custom = not self.automatic.get_active()
        self.media_buttons.set_visible(custom)
        self.rows["media"].set_visible(custom)
        self.rows["sha256"].set_visible(custom)
        self.rows["network"].set_visible(val("network_type") != "user")

    def resources(self, reset):
        """Collect requested compute and storage resources."""
        if self.loading:
            return
        self.loading = True
        try:
            host = self.value("host")
            data = self.parent_window.info.get(host)
            data = data if isinstance(data, dict) else {}
            models = self.fields["cpu_model"]
            requested = self.value("cpu_model")
            models.remove_all()

            for model in data.get("processor", {}).get("models", []):
                models.append_text(model)

            self.set_value("cpu_model", requested)

            for key, collection in [("pool", "pools"), ("network", "networks")]:
                w = self.fields[key]
                before = self.value(key)
                entries = data.get(collection, [])
                choices = [
                    x["name"]
                    for x in entries
                    if (resources.disk_pool(x) if key == "pool" else x["active"])
                ]
                w.remove_all()

                for choice in choices:
                    w.append_text(choice)

                if reset and key not in self.dirty:
                    if key == "network" and "network_type" not in self.dirty:
                        self.set_value(
                            "network_type",
                            "user"
                            if self.parent_window.hosts[host].endswith("/session")
                            or not choices
                            else "network",
                        )
                    before = (
                        "default" if "default" in choices or not choices else choices[0]
                    )
                    if (
                        key == "network"
                        and host == "local"
                        and "network_type" not in self.dirty
                    ):
                        network = store.get("local-network")
                        if network in choices:
                            before = network
                            self.set_value("network_type", "network")
                        elif network == "":
                            self.set_value("network_type", "user")
                    if key == "pool":
                        preferred = resources.preferred_pool(
                            self.parent_window.hosts[host],
                            self.value("template_role") != "none",
                        )
                        before = preferred or resources.default_disk_pool(entries)
                self.set_value(key, before)

            self.capacity.set_text(
                "User networking provides outbound access without a host bridge."
                if self.value("network_type") == "user"
                else "Choose an active network or enter an existing host bridge. Only active storage pools are listed."
            )
        finally:
            self.loading = False
        self.update_summary()

    def suggest_name(self):
        """Suggest an unused guest name."""
        if "name" in self.dirty:
            return
        system, role, key = map(self.value, ("distribution", "template_role", "preset"))
        base = (
            presets.template_name(system, role, key)
            if role != "none"
            else key or system + "-dev"
        )
        info = self.parent_window.info.get(self.value("host"))
        used = {v["name"] for v in info["vms"]} if isinstance(info, dict) else set()
        previous = self.loading
        self.loading = True
        self.set_value("name", presets.suggest(base, used))
        self.loading = previous

    def update_versions(self, system):
        """Refresh releases for the selected distribution."""
        if self.value("distribution") != system:
            return
        versions = media.versions(self.parent_window, system) or [VERSIONS[system]]
        current = self.value("version")
        recipe = presets.CATALOG.get(self.value("preset"))
        if (
            "version" not in self.dirty
            and not (recipe and recipe.version)
            and self.tabs.get_current_page() <= 0
            and not self.override
            and self.value("media") == "official"
        ):
            current = versions[0]
        self.loading = True
        try:
            field = self.fields["version"]
            field.remove_all()

            for version in versions:
                field.append_text(version)

            self.set_value("version", current)
            field.set_tooltip_text(
                "Published releases · newest first"
                if getattr(self.parent_window, "releases", {}).get(system)
                else "Suggested release · editable"
            )
        finally:
            self.loading = False
        self.update_summary()

    def location(self):
        """Select the installation source location."""
        host = self.value("host")

        def chosen(pool):
            """Accept the chosen installation source."""
            if self.value("host") == host:
                self.resources(False)
                self.set_value("pool", pool)

        resources.storage_location(
            self,
            self.parent_window,
            host,
            self.value("template_role") != "none",
            self.value("pool"),
            chosen,
        )

    def layouts(self, system, selected):
        """List compatible disk layout options."""
        widget = self.fields["disk_layout"]
        layouts = profile.disk_layouts(system)
        widget.remove_all()

        for key, title in layouts.items():
            widget.append(key, title)

        widget.set_active_id(selected if selected in layouts else "default")

    def recommend(self, w):
        """Suggest settings for the selected guest system."""
        if self.loading:
            return
        system = self.value("distribution")
        if w is not None:
            self.dirty.discard("version")
        win = system == "windows"
        self.suggest_name()
        suggested = dict(
            version=(media.versions(self.parent_window, system) or [VERSIONS[system]])[
                0
            ],
            tpm=win,
            nic="e1000e" if win else "virtio",
            memory_mib=8192 if win else 4096,
            media="official"
            if system in ("ubuntu", "debian", "fedora", "opensuse")
            else "",
        )
        self.loading = True
        try:
            options = defaults.os_options(self.prefs, system, self.value("preset"))
            selected = (
                self.value("disk_layout")
                if "disk_layout" in self.dirty
                else options["disk_layout"]
            )
            self.layouts(system, selected)
            options.pop("disk_layout")
            options["packages"] = " ".join(options["packages"])

            for k, v in (suggested | options).items():
                if k not in self.dirty:
                    self.set_value(k, v)

        finally:
            self.loading = False
        self.update_versions(system)

    def apply_profile(self, p, fresh=False):
        """Load a saved profile into the draft."""
        if p.host not in self.parent_window.hosts:
            raise ValueError("Add the target host before opening this profile.")
        self.loading = True
        self.layouts(p.distribution, p.disk_layout)

        for key in self.fields:
            value = getattr(p, key)
            if key == "packages":
                value = " ".join(value)
            if key == "password_ref":
                value = legacy.credential_label(value)
            self.set_value(key, value)

        self.dirty = set() if fresh else set(self.fields)
        self.clear_answer()
        self.devices = list(p.devices)
        self.show_devices()
        self.keys.get_buffer().set_text("\n".join(p.ssh_keys))
        self.size.set_active(0)
        self.jobs = list(p.post_install)
        self.show_jobs()
        self.loading = False
        self.resources(fresh)
        self.update_versions(p.distribution)

    def password(self):
        """Read the installation credential selection."""
        try:
            ref = credentials(self, self.value("password_ref"))
            if ref:
                self.set_value("password_ref", ref.split("/")[-1])
                self.problem.hide()
        except Exception as e:
            self.invalid("password_ref", str(e))

    def show_jobs(self):
        """Display the planned provisioning jobs."""
        self.list.set_text(
            "\n".join(
                f"{i + 1}. {job.type}  ·  {job.source}"
                for i, job in enumerate(self.jobs)
            )
            or "No scripts selected"
        )

    def remove_last(self):
        """Remove the last provisioning step."""
        if self.jobs:
            self.jobs.pop()
        self.show_jobs()

    def script(self):
        """Add a script to the provisioning plan."""
        path = choose(self, "Import a trusted guest script")
        if not path:
            return
        try:
            path = Path(path)
            args = form(
                self,
                "Guest script",
                [
                    ("Interpreter", ["bash", "python", "powershell"]),
                    ("Timeout (s)", "1800"),
                    ("Retries", "0"),
                ],
            )
            if not args:
                return
            job = profile.Script(
                name=path.name,
                type=args[0],
                source="library://scripts/" + path.name,
                timeout_seconds=int(args[1]),
                retries=int(args[2]),
            )
            dest = store.SCRIPTS / path.name
            if path.stat().st_size > 24576:
                raise ValueError("Maximum script size is 24 KiB")
            data = path.read_text()
            if dest.exists() and dest.read_text() != data:
                raise ValueError("Rename script to avoid replacing an existing file")
            if not dest.exists():
                with dest.open("x") as out:
                    out.write(data)
            self.jobs.append(job)
            self.show_jobs()
        except Exception as e:
            message(self, e)

    def ansible(self):
        """Collect an Ansible Pull job."""
        args = form(
            self,
            "Ansible Pull · requires ansible in guest",
            [("Repository", "https://github.com/vonschutter/RTD-Ansible.git")],
        )
        if args:
            try:
                self.jobs.append(
                    profile.Script(name="ansible", type="ansible-pull", source=args[0])
                )
                self.show_jobs()
            except Exception as e:
                message(self, e)

    def cached(self):
        """Look up the selected cached installer."""
        media.Manager(self.parent_window, self)

    def use_media(self, row, digest):
        """Use the selected installation media."""
        if row.get("distribution") and row["distribution"] != self.value(
            "distribution"
        ):
            self.set_value("distribution", row["distribution"])
        if row.get("version") and row["version"] != self.value("version"):
            self.set_value("version", row["version"])
        self.set_value("media", row["path"])
        self.set_value("sha256", digest)

    def local_iso(self):
        """Choose a local ISO file."""
        if store.hosts()[self.value("host")].startswith("qemu+"):
            return message(self, "Enter the path on the remote host or an HTTPS URL.")
        path = choose(self, "Select ISO")
        if path:
            self.set_value("media", path)
            self.set_value("sha256", "")

            def hashed(digest):
                """Record the calculated image checksum."""
                if (
                    self.get_visible()
                    and self.value("media") == path
                    and not self.value("sha256")
                ):
                    self.set_value("sha256", digest)

            self.parent_window.async_call(
                lambda: media.target.checksum(Path(path)), hashed
            )

    def draft(self):
        """Collect the current unvalidated wizard values."""
        data = {k: self.value(k) for k in self.fields}
        if data["cpu"] != "custom":
            data["cpu_model"] = ""
        data["packages"] = data["packages"].split()
        data["password_ref"] = legacy.credential_ref(data["password_ref"])
        if data["network_type"] == "user":
            data["network"] = data["network"] or "default"
        if data["media"] == "official":
            data["sha256"] = ""
        data["ssh_keys"] = (
            defaults.lines(content(self.keys))
            if data["distribution"] != "windows"
            else []
        )
        if self.skip_setup() or data["distribution"] == "windows":
            data["rtd_tools"] = "off"
        if self.skip_setup():
            data.update(
                defaults.ACCOUNT,
                packages=[],
                baseline_snapshot=False,
                preset="",
                disk_layout="default",
            )
        return dict(
            schema_version=1,
            devices=self.devices,
            post_install=[] if self.skip_setup() else self.jobs,
            **data,
        )

    def model(self):
        """Construct the validated deployment model."""
        return profile.Profile.model_validate(self.draft())

    def invalid(self, key, reason):
        """Highlight invalid wizard input."""
        step = next(
            (i for i, (_, keys, extra) in enumerate(STEPS) if key in keys + extra),
            self.tabs.get_current_page(),
        )
        self.go(step)
        if key in self.fields:
            if key in STEPS[step][2]:
                self.expanders[step].set_expanded(True)
            w = self.fields[key]
            if key == "media" and self.automatic.get_active():
                w = self.automatic
            self.errors[key].set_text(reason)
            self.errors[key].show()
            w.get_accessible().set_description(reason)
            w.get_style_context().add_class("error")
            w.grab_focus()
            return
        self.problem.set_text(reason)
        self.problem.show()

    def validate(self, through):
        """Check the current page before proceeding."""

        for key, error in self.errors.items():
            error.hide()
            self.fields[key].get_style_context().remove_class("error")
            self.fields[key].get_accessible().set_description("")

        data = self.draft()
        h = data["host"]
        info = self.parent_window.info.get(h)
        if not isinstance(info, dict) or h in self.parent_window.offline:
            self.invalid(
                "host", "Choose a connected host. Reconnect from the sidebar if needed."
            )
            return False
        if data["template_role"] != "none" and data["name"]:
            data["name"] = presets.template_name(
                data["distribution"], data["template_role"], custom=data["name"]
            )
            if self.value("name") != data["name"]:
                self.set_value("name", data["name"])
        elif data["name"].lower().startswith("template"):
            self.invalid("name", "Choose a name that does not start with Template.")
            return False
        if any(v["name"] == data["name"] for v in info["vms"]):
            self.invalid(
                "name", f"‘{data['name']}’ already exists on {h}. Choose another name."
            )
            return False
        if through >= 1:
            cpu = self.processor()
            if data["cpu"] == "custom" and data["cpu_model"] not in cpu.get(
                "models", []
            ):
                self.invalid(
                    "cpu_model",
                    "Choose a custom CPU model reported as usable by this host.",
                )
                return False
            if cpu.get("modes") and data["cpu"] not in cpu["modes"]:
                self.invalid("cpu", "This host does not support the selected CPU mode.")
                return False
            maximum = min(512, cpu.get("max_vcpus") or 512)
            if data["sockets"] * data["cores"] * data["threads"] > maximum:
                self.invalid(
                    "cores", f"Choose a topology with at most {maximum} vCPUs."
                )
                return False
            pools = {x["name"]: x for x in info["pools"] if x["active"]}
            if data["pool"] not in pools:
                self.invalid(
                    "pool",
                    f"Choose an active storage pool on {h}, or activate one in Storage Pools.",
                )
                return False
            if (
                pools[data["pool"]]["free"]
                < (
                    data["disk_gib"]
                    + sum(int(d.value) for d in self.devices if d.kind == "disk")
                )
                * 2**30
            ):
                self.invalid(
                    "disk_gib",
                    "Not enough free space. Reduce the disk size or choose another pool.",
                )
                return False
            if data["network_type"] == "network" and not any(
                x["active"] and x["name"] == data["network"] for x in info["networks"]
            ):
                self.invalid(
                    "network", "Choose an active network, or use user networking."
                )
                return False
        fields = {k for _, keys, more in STEPS[: through + 1] for k in keys + more}
        partial = {k: data[k] for k in fields}
        partial.setdefault("password_ref", "keyring://rtd/guest")
        try:
            profile.Profile(
                schema_version=1,
                post_install=data["post_install"] if through >= 2 else [],
                devices=self.devices if through >= 1 else [],
                ssh_keys=data["ssh_keys"] if through >= 2 else [],
                **partial,
            )
        except ValidationError as exc:
            err = exc.errors(include_input=False)[0]
            text = err["msg"].removeprefix("Value error, ")
            key = next(iter(err["loc"]), None)
            if key == "ssh_keys":
                self.go(2)
                self.problem.set_text("Enter a valid SSH public key on each line.")
                self.problem.show()
                self.keys.grab_focus()
                return False
            if not key:
                key = next(
                    (
                        k
                        for word, k in [
                            ("monitors", "monitors"),
                            ("username", "username"),
                            ("account", "username"),
                            ("hostname", "name"),
                            ("timezone", "timezone"),
                            ("SHA-256", "sha256"),
                            ("qcow2", "format"),
                            ("packages", "packages"),
                            ("release", "version"),
                            ("catalog", "version"),
                        ]
                        if word in text.lower() or word in text
                    ),
                    "media",
                )
            hint = {
                "name": "Use letters, numbers and internal hyphens only.",
                "password_ref": "Name a saved password or select Set Password.",
                "media": "Use official, an absolute .iso path or an HTTPS .iso URL.",
                "sha256": "Enter the 64-character SHA-256 from the publisher.",
                "username": "Use a non-reserved lowercase account name.",
            }
            self.invalid(
                key, LABELS.get(key, str(key).capitalize()) + ": " + hint.get(key, text)
            )
            return False
        return True

    def go(self, index):
        """Move to the requested wizard page."""
        if index == 2 and self.skip_setup():
            index = 1 if self.tabs.get_current_page() == 3 else 3
        self.tabs.set_current_page(index)
        self.step_label.set_text(
            f"Step {index + 1 - int(index == 3 and self.skip_setup())} of {4 - int(self.skip_setup())}"
            if not self.rerun
            else "Existing machine"
        )
        self.back.set_visible(index > 0 and not self.rerun)
        self.forward.set_label(
            (
                "Run Scripts Again"
                if self.rerun
                else "Create Template"
                if self.value("template_role") != "none"
                else "Create Virtual Machine"
            )
            if index == 3
            else "Next"
        )
        self.problem.hide()
        self.update_summary()
        if index == 3:
            self.review()

    def advance_to_review(self):
        """Validate settings before opening review."""
        if self.validate(2):
            self.go(3)

    def review(self):
        """Display the deployment plan for confirmation."""
        p = self.model()

        for child in self.review_area.get_children():
            child.destroy()

        rows = [
            (
                "Machine",
                f"{p.name} on {p.host}\n{OS_NAMES[p.distribution]} {p.version} · "
                + ("Verified download" if p.media == "official" else p.media),
            ),
            (
                "Resources",
                f"{p.sockets * p.cores * p.threads} vCPU, {p.memory_mib / 1024:g} GiB memory, {p.disk_gib} GiB disk on {p.pool}\n{p.display.upper()} · Monitors: {p.monitors}\n"
                + (
                    "User networking"
                    if p.network_type == "user"
                    else f"{p.network_type}: {p.network}"
                ),
            ),
            (
                "Account & Setup",
                f"{p.username} · saved password: {legacy.credential_label(p.password_ref)}\n{p.timezone} · {p.locale} · {len(p.packages)} extra packages\nBaseline snapshot: "
                + ("Yes" if p.baseline_snapshot else "No"),
            ),
        ]
        rows[1] = (
            rows[1][0],
            rows[1][1]
            + f"\nCPU: {p.cpu_model or p.cpu} · {p.sockets} sockets × {p.cores} cores × {p.threads} threads",
        )
        if p.distribution == "windows" and p.version == "11" and not self.rerun:
            note, warn = processors.windows_check(
                self.processor(), processors.profile_info(p)
            )
            status = detail(note)
            if warn:
                status.get_style_context().add_class("warning")
            pack(self.review_area, status)
        role = OPTIONS["template_role"][p.template_role]
        mode = (
            "Interactive ISO boot"
            if p.install_mode == "manual"
            else "Custom: " + self.answer_label.get_text()
            if self.override
            else answers.filename(p)
        )
        if p.recipe:
            mode += " · " + p.recipe.title
        if p.ubuntu_desktop:
            mode += " · Ubuntu Desktop ISO"
        elif p.vdi and p.install_mode == "auto":
            if p.distribution in ("debian", "kali", "fedora", "rhel"):
                mode += " · Graphical installer"
            elif p.distribution == "ubuntu" and p.media == "official":
                mode += " · Server installer with desktop packages"
        if not self.skip_setup() and p.disk_layout != "default":
            rows[1] = (
                rows[1][0],
                rows[1][1]
                + "\nPartitioning: "
                + profile.disk_layouts(p.distribution)[p.disk_layout],
            )
        if providers.desktop_setup(p):
            first = "Each deployed clone" if p.template_role != "none" else "This VM"
            mode += f"\n{first} signs in as {p.username} once, sets the RTD wallpaper and opens Software Bundles as guest administrator without a password prompt."
        if p.tools_profile != "off":
            mode += f"\nRTD {p.tools_profile} · installs from GitHub as guest root before verification"
        rows[0] = (role, rows[0][1] + "\n" + mode)
        if p.devices:
            rows[1] = (
                "Resources",
                rows[1][1]
                + "\n"
                + ", ".join(d.kind + " " + d.value for d in p.devices),
            )
        if self.skip_setup():
            rows.pop()
        else:
            rows[2] = (rows[2][0], rows[2][1] + f" · {len(p.ssh_keys)} SSH keys")
        if self.rerun:
            pack(
                self.review_area,
                detail(
                    f"Run every step again on {p.name} on {p.host}. This does not reinstall the system."
                ),
            )
        else:

            for i, (name, summary) in enumerate(rows):
                pack(
                    self.review_area,
                    card(
                        spread(
                            label(name, "heading"),
                            button("Edit", lambda i=i: self.go(i), style="flat"),
                        ),
                        detail(summary),
                    ),
                )

        if self.setup_commands():
            pack(
                self.review_area,
                detail(
                    "Post-install commands will be reviewed before launch and are not saved to YAML."
                ),
            )
        if p.post_install:
            pack(
                self.review_area,
                card(
                    label("Run as guest administrator", "heading"),
                    detail(self.list.get_text()),
                ),
            )
        if not self.rerun and self.override is None:
            self.preview.get_buffer().set_text(
                profile.dump(p)
                + "\n"
                + (
                    providers.RENDERERS[p.distribution](p)
                    if p.install_mode == "auto"
                    else "Interactive installation; no answer file."
                )
            )
            if p.install_mode == "auto":
                pack(
                    self.review_area,
                    button(
                        "Auto Unattend Editor…",
                        self.edit_unattend,
                        "document-edit-symbolic",
                    ),
                )
            pack(
                self.review_area,
                pack(
                    box(),
                    button("Save as Profile…", self.save_profile),
                    button(
                        "View Redacted Configuration",
                        lambda: document(
                            self,
                            "Configuration",
                            self.preview.get_buffer().get_text(
                                *self.preview.get_buffer().get_bounds(), True
                            ),
                        ),
                    ),
                    button("Edit YAML…", self.edit_yaml),
                ),
            )
        if self.override is not None:
            pack(self.review_area, button("Edit Custom Answer…", self.edit_unattend))
        self.review_area.show_all()

    def edit_yaml(self):
        """Edit the profile as YAML."""
        data = document(self, "Edit Profile", profile.dump(self.model()), True)
        if data is not None:
            try:
                self.apply_profile(profile.parse(data))
                self.advance_to_review()
            except Exception as exc:
                message(self, exc)

    def save_profile(self):
        """Write the current validated profile to disk."""
        p = self.model()
        r = form(self, "Save Profile", [("Profile name", p.name)], "Save")
        if not r:
            return
        try:
            dest = store.profiles() / (services.valid(r[0]) + ".yaml")
            dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            if dest.is_symlink():
                raise ValueError("Choose another profile name.")
            if not dest.exists() or confirm(
                self, "Replace saved profile?", dest.name, "Replace"
            ):
                with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
                    draft = Path(tmp) / "profile.yaml"
                    draft.touch(mode=0o600)
                    draft.write_text(profile.dump(p))
                    draft.replace(dest)
                self.problem.set_text("Profile saved: " + dest.name)
                self.problem.show()
        except Exception as exc:
            message(self, exc)

    def submit(self):
        """Submit the reviewed deployment."""
        if self.submitting or not self.forward.get_sensitive():
            return
        if not self.rerun and not self.validate(2):
            return
        p = self.model()
        if self.rerun and not self.jobs:
            raise ValueError("This profile has no guest scripts.")
        if not self.rerun and p.distribution == "windows" and p.version == "11":
            note, warn = processors.windows_check(
                self.processor(), processors.profile_info(p)
            )
            if warn and not confirm(
                self, "Review Windows 11 compatibility", note, "Continue Anyway", False
            ):
                return
        jobs = providers.script_jobs(p, store.SCRIPTS, True)
        commands = self.setup_commands()
        override = self.override
        if override is not None and not confirm(
            self,
            "Trust this answer file?",
            f"{self.answer_label.get_text()} replaces all setup defaults and can erase guest disks and execute commands. Use only a file you have reviewed.",
            "Trust and Install",
            False,
        ):
            return
        if commands:
            jobs.insert(0, providers.command_job(p, commands))
        if jobs:

            for job in jobs:
                document(self, job["name"], job.get("content", job["source"]))

            if not confirm(
                self,
                "Trust these scripts?",
                f"Run {len(jobs)} steps as administrator on {p.name} on {p.host}.",
                "Trust and Run",
                False,
            ):
                return
        options = {}
        if (
            not self.rerun
            and p.install_mode == "auto"
            and override is None
            and p.distribution in ("windows", "rhel", "sles")
        ):
            if p.distribution == "windows":
                result = form(
                    self,
                    "Windows installation media",
                    [
                        ("Edition index in install.wim or install.esd", ""),
                        ("Trusted virtio-win ISO on host", ""),
                        ("Setup key (if required by media)", None),
                    ],
                    "Continue",
                )
                if not result:
                    return
                index, path, key = result
                if not index.isdecimal() or not 1 <= int(index) <= 999:
                    raise ValueError(
                        "Enter the numeric image index of the Windows edition you are licensed to install."
                    )
                options.update(
                    windows_index=int(index),
                    virtio_iso=path.strip(),
                    windows_key=key.strip(),
                )
            if not confirm(
                self,
                "Accept the guest OS license?",
                f"Only continue if you have reviewed and accept the {OS_NAMES[p.distribution]} {p.version} license terms for this installation on {p.name}. This choice is not saved.",
                "Accept and Install",
                False,
            ):
                return
            options["accept_license"] = True
        self.submitting = True
        self.set_sensitive(False)

        def done(result):
            """Hand the new task back to the workstation."""
            self.submitting = False
            self.parent_window.started(result)
            self.response(0)

        def fail(reason):
            """Present the submission error without losing edits."""
            self.submitting = False
            self.set_sensitive(True)
            if reason.startswith("Submission unconfirmed"):
                self.problem.set_text(reason)
                self.problem.show()
                self.forward.set_sensitive(False)
                self.back.set_sensitive(False)
                self.review_area.set_sensitive(False)
                self.parent_window.activity.show()
                self.parent_window.poll()
            elif "password" in reason.lower() or "keyring" in reason.lower():
                self.invalid(
                    "password_ref",
                    reason + " Choose Set Password or select another saved password.",
                )
            else:
                self.problem.set_text(reason + " Check Activity before trying again.")
                self.problem.show()

        self.parent_window.async_call(
            lambda: services.submit(
                p,
                True,
                reviewed=jobs,
                commands=commands,
                override=override,
                rerun=bool(self.rerun),
                expected_uuid=self.rerun[1] if self.rerun else None,
                **options,
            ),
            done,
            fail,
        )

    def present_wizard(self):
        """Open the guest creation wizard."""
        if hasattr(self.parent_window, "next_release_check"):
            media.refresh_releases(self.parent_window)
        try:

            while True:
                result = self.run()
                if self.submitting:
                    continue
                if result <= 0:
                    break
                step = self.tabs.get_current_page()
                try:
                    if result == 4:
                        self.go(step - 1)
                    elif step == 3:
                        self.submit()
                    elif self.validate(step):
                        self.go(step + 1)
                except Exception as exc:
                    self.problem.set_text(str(exc))
                    self.problem.show()

        finally:
            self.destroy()
