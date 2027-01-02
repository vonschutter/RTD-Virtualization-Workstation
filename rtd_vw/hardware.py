#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  hardware.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      Offline editor for existing persistent libvirt definitions.
#:: Value:        Review changes before replacing the persistent guest XML.
#:: Usage:        Use through the Workstation launcher as the desktop user.
#:: Examples:     rtd-workstation
#:: Dependencies: Python 3.11+ and the Workstation runtime declared in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""Offline editor for existing persistent libvirt definitions."""

import xml.etree.ElementTree as ET

from . import processors
from .cloning import memory_mib, resize
from .widgets import (
    Gtk,
    box,
    button,
    confirm,
    detail,
    document,
    fit_window,
    form,
    label,
    message,
    pack,
    scroll,
    spread,
)


def title(device):
    """Format the device label for the editor."""
    if device.tag == "disk":
        target = device.find("target")
        return (
            ("CD/DVD" if device.get("device") == "cdrom" else "Disk")
            + "   "
            + (target.get("dev", "") if target is not None else "")
        )
    if device.tag == "interface":
        mac = device.find("mac")
        return "Network   " + (mac.get("address", "")[-8:] if mac is not None else "")
    return device.tag.capitalize() + "   " + device.get("type", "")


def spice_devices(root, heads, agent, audio, usb):
    """Prepare a copy for review, preserving the existing graphics security policy."""
    from copy import deepcopy

    changed = deepcopy(root)
    devices = changed.find("devices")
    if devices.find("graphics[@type='spice']") is None:
        raise ValueError("This machine does not have a SPICE display.")
    model = devices.find("video/model")
    if heads is not None:
        if (
            model is None
            or model.get("type") not in ("virtio", "qxl")
            or len(devices.findall("video")) != 1
        ):
            raise ValueError(
                "Use one Virtio or QXL video device to change the monitor count."
            )
        if not 1 <= heads <= 4:
            raise ValueError("Choose one to four monitors.")
        model.set("heads", str(heads))
    if agent and devices.find("channel/target[@name='com.redhat.spice.0']") is None:
        channel = ET.SubElement(devices, "channel", type="spicevmc")
        ET.SubElement(channel, "target", type="virtio", name="com.redhat.spice.0")
    if audio:
        if any(a.get("type") != "spice" for a in devices.findall("audio")):
            raise ValueError(
                "A different audio backend is configured. Clear Add SPICE audio or review Advanced XML."
            )
        if devices.find("audio") is None:
            ET.SubElement(devices, "audio", type="spice", id="1")
        if devices.find("sound") is None:
            ET.SubElement(devices, "sound", model="ich9")
    if usb:
        controller = devices.find("controller[@type='usb']")
        if controller is None:
            ET.SubElement(devices, "controller", type="usb", model="qemu-xhci")
        elif controller.get("model") == "none":
            raise ValueError(
                "USB is disabled on this machine. Enable a USB controller first."
            )
        slots = devices.findall("redirdev[@bus='usb'][@type='spicevmc']")

        for _ in range(2 - len(slots)):
            ET.SubElement(devices, "redirdev", bus="usb", type="spicevmc")

    return changed


class ProcessorEditor(Gtk.Dialog):
    """Edit a stopped guest's CPU in a draft. Apply remains the commit point."""

    def __init__(self, parent, root, host):
        """Initialize the hardware editor for the selected domain."""
        super().__init__(
            title="Processor Compatibility", transient_for=parent, modal=True
        )
        self.root, self.host = root, host
        current = processors.guest_info(root)
        layout = current["topology"]
        area = self.get_content_area()
        area.set_border_width(16)
        area.set_spacing(10)
        self.add_button("Cancel", 0)
        self.add_button("Update Draft", 1).get_style_context().add_class(
            "suggested-action"
        )
        pack(area, label("Host processor", "heading"), detail(processors.summary(host)))
        self.mode = Gtk.ComboBoxText()
        if current["mode"] not in processors.MODES:
            self.mode.append(current["mode"], "Keep current · " + current["mode"])

        for mode, title in processors.MODES.items():
            if mode == current["mode"] or mode in host.get("modes", []):
                self.mode.append(mode, title)

        self.mode.set_active_id(current["mode"])
        self.mode.get_accessible().set_name("CPU mode")
        self.model = Gtk.ComboBoxText()
        self.model.append("", "Choose a usable model…")

        for model in host.get("models", []):
            self.model.append(model, model)

        self.model.set_active(0)
        if current["mode"] == "custom" and current["model"]:
            if not self.model.set_active_id(current["model"]):
                self.model.append(current["model"], current["model"] + " · current")
                self.model.set_active_id(current["model"])
        self.model.get_accessible().set_name("Custom CPU model")
        self.model_row = spread(label("Custom CPU model"), self.model)
        self.hint = detail("")
        pack(area, spread(label("CPU mode"), self.mode), self.model_row, self.hint)
        self.topology = []
        grid = Gtk.Grid(column_spacing=12, row_spacing=4)

        for i, (name, title, maximum, default) in enumerate(
            [
                ("sockets", "Sockets", 16, 1),
                ("cores", "Cores per socket", 512, current["vcpus"]),
                ("threads", "Threads per core", 8, 1),
            ]
        ):
            initial = int(layout.get(name, default))
            field = Gtk.SpinButton.new_with_range(1, max(maximum, initial), 1)
            field.set_value(initial)
            field.get_accessible().set_name(title)
            self.topology.append(field)
            grid.attach(label(title), i, 0, 1, 1)
            grid.attach(field, i, 1, 1, 1)
            field.connect("value-changed", self.update_summary)

        self.total = label("", "heading")
        self.problem = detail("")
        self.problem.get_style_context().add_class("warning")
        pack(area, grid, self.total, self.problem)
        self.mode.connect("changed", self.update_summary)
        self.model.connect("changed", self.update_summary)
        self.show_all()
        self.update_summary()

    def update_summary(self, *_):
        """Refresh the summary of pending hardware changes."""
        mode = self.mode.get_active_id()
        self.model_row.set_visible(mode == "custom")
        self.hint.set_text(
            processors.HINTS.get(mode, "Retain the existing CPU definition.")
        )
        sockets, cores, threads = [w.get_value_as_int() for w in self.topology]
        self.total.set_text(
            f"{sockets} × {cores} × {threads} = {sockets * cores * threads} vCPUs"
        )
        try:
            self.draft = processors.edit_cpu(
                self.root,
                self.host,
                mode,
                self.model.get_active_id(),
                sockets,
                cores,
                threads,
            )
        except ValueError as exc:
            self.draft = None
            self.problem.set_text(str(exc))
        self.problem.set_visible(self.draft is None)
        self.set_response_sensitive(1, self.draft is not None)

    def edit(self):
        """Open the selected device for editing."""
        try:
            if self.run() == 1:
                return self.draft
        finally:
            self.destroy()


class Hardware(Gtk.Dialog):
    def __init__(self, parent, xml, backup, processor=None):
        """Populate the offline domain definition editor."""
        super().__init__(
            title="Hardware settings · powered off", transient_for=parent, modal=True
        )
        self.get_style_context().add_class("rtd")
        fit_window(self, 835, 595)
        self.processor = processor or {}
        self.xml = xml
        self.root = ET.fromstring(xml)
        self.list = Gtk.ListBox()
        self.list.connect("row-selected", self.select)
        self.panel = box(True, 12, 16)
        body = box(False, 10, 12)
        left = scroll(self.list)
        left.set_size_request(230, -1)
        pack(body, left)
        body.pack_start(scroll(self.panel), True, True, 0)
        area = self.get_content_area()
        area.pack_start(body, True, True, 0)
        controls = pack(
            box(False, 8, 12),
            button("Add hardware", self.add_device),
            button("Advanced XML", lambda: self.replace(self.render())),
            button("Discard edits", lambda: self.reset(xml)),
        )
        if backup:
            pack(controls, button("Load backup", lambda: self.replace(backup)))
        pack(area, controls)
        self.add_button("Cancel", 0)
        self.add_button("Apply", 1)
        self.reset(xml)
        self.show_all()

    def render(self):
        """Rebuild the visible hardware list."""
        return ET.tostring(self.root, encoding="unicode")

    def reset(self, xml):
        """Discard changes and restore the loaded definition."""
        self.root = ET.fromstring(xml)

        for row in self.list.get_children():
            row.destroy()

        self.devices = list(self.root.find("devices"))

        for name in ["Processors and memory", "Firmware and boot"] + [
            title(node) for node in self.devices
        ]:
            text = label(name)
            text.set_margin_top(7)
            text.set_margin_bottom(7)
            text.set_selectable(False)
            self.list.add(text)

        self.list.show_all()
        self.list.select_row(self.list.get_row_at_index(0))

    def select(self, _, row):
        """Display the controls for the selected device."""
        if not row:
            return

        for child in self.panel.get_children():
            child.destroy()

        idx = row.get_index()
        pack(self.panel, label(row.get_child().get_text(), "heading"))
        if idx == 0:
            guest = processors.guest_info(self.root)
            pack(
                self.panel,
                label(
                    f"{self.root.findtext('vcpu')} vCPU    ·    {memory_mib(self.root)} MiB"
                ),
                button("Change allocation…", self.allocation),
                label("Processor Compatibility", "heading"),
                detail(processors.guest_summary(guest)),
                button("CPU Model & Topology…", self.processors),
                button(
                    "Host CPU & Features…",
                    lambda: document(
                        self, "Host CPU & Features", processors.report(self.processor)
                    ),
                ),
            )
            if guest["windows11"]:
                pack(
                    self.panel,
                    detail(processors.windows_check(self.processor, guest)[0]),
                )
        else:
            node = self.root.find("os") if idx == 1 else self.devices[idx - 2]

            for field, value in attributes(node):
                pack(self.panel, label(field, "heading"), detail(value))

            if node.tag == "graphics" and node.get("type") == "spice":
                pack(self.panel, button("SPICE Devices…", self.spice_settings))
            if node.tag in ("disk", "interface", "sound", "video", "filesystem", "os"):
                pack(
                    self.panel, button("Change Settings…", lambda: self.configure(node))
                )
            pack(
                self.panel,
                button("Advanced XML…", lambda: self.component(node), style="flat"),
            )
            if idx > 1 and node.tag not in ("emulator", "controller"):
                pack(
                    self.panel,
                    button("Remove from definition", lambda: self.remove_device(node)),
                )
        self.panel.show_all()

    def processors(self):
        """Edit processor allocation and topology."""
        draft = ProcessorEditor(self, self.root, self.processor).edit()
        if draft is not None:
            self.reset(ET.tostring(draft, encoding="unicode"))

    def spice_settings(self):
        """Collect the guest graphics settings."""
        r = form(
            self,
            "SPICE Devices · Existing devices are retained",
            [
                ("Monitors", ["Keep current", "1", "2", "3", "4"]),
                ("Add guest agent channel", True),
                ("Add SPICE audio", True),
                ("Provide two USB slots", True),
            ],
            "Update Draft",
        )
        if r:
            try:
                draft = spice_devices(
                    self.root, None if r[0] == "Keep current" else int(r[0]), *r[1:]
                )
                self.reset(ET.tostring(draft, encoding="unicode"))
            except ValueError as exc:
                message(self, exc)

    def configure(self, node):
        """Apply selected options to the domain definition."""
        try:
            if configure(self, node):
                self.reset(self.render())
        except ValueError as exc:
            message(self, exc)

    def allocation(self):
        """Read the current resource allocation."""
        r = form(
            self,
            "Allocation",
            [
                ("vCPUs", self.root.findtext("vcpu")),
                ("Memory MiB", str(memory_mib(self.root))),
            ],
        )
        if r:
            try:
                resize(self.root, int(r[0]), int(r[1]))
                self.reset(self.render())
            except ValueError as exc:
                message(self, exc)

    def replace(self, xml):
        """Replace a component in the draft XML."""
        result = document(
            self, "Trusted libvirt XML · validated when applied", xml, True
        )
        if result is None:
            return
        try:
            root = ET.fromstring(result)
            if (
                root.tag != "domain"
                or root.find("devices") is None
                or root.find("os") is None
            ):
                raise ValueError("Missing domain, devices or OS")
            int(root.findtext("vcpu"))
            memory_mib(root)
            self.reset(result)
        except (ValueError, TypeError, ET.ParseError) as exc:
            message(self, exc)

    def component(self, node):
        """Locate the requested domain component."""
        result = document(
            self, "Trusted component XML", ET.tostring(node, encoding="unicode"), True
        )
        if not result:
            return
        try:
            new = ET.fromstring(result)
            if new.tag != node.tag:
                raise ValueError("Cannot change component type")
            parent = self.root if node.tag == "os" else self.root.find("devices")
            parent.insert(list(parent).index(node), new)
            parent.remove(node)
            self.reset(self.render())
        except (ValueError, ET.ParseError) as exc:
            message(self, exc)

    def remove_device(self, node):
        """Remove a selected device from the draft."""
        if confirm(
            self, "Detach this device?", "Storage contents are retained.", "Detach"
        ):
            self.root.find("devices").remove(node)
            self.reset(self.render())

    def add_device(self):
        """Add a device to the draft definition."""
        choices = {
            "Network": "<interface type='network'><source network='default'/><model type='virtio'/></interface>",
            "CD/DVD": "<disk type='file' device='cdrom'><target dev='sdc' bus='sata'/><readonly/></disk>",
            "Existing disk": "<disk type='file' device='disk'><driver name='qemu' type='qcow2'/><source file='/var/lib/libvirt/images/data.qcow2'/><target dev='vdb' bus='virtio'/></disk>",
            "Sound": "<sound model='ich9'/>",
            "TPM": "<tpm model='tpm-crb'><backend type='emulator' version='2.0'/></tpm>",
            "Shared folder": "<filesystem type='mount' accessmode='passthrough'><driver type='virtiofs'/><source dir='/srv/share'/><target dir='shared'/></filesystem>",
        }
        r = form(self, "Add hardware", [("Device", list(choices))])
        if not r:
            return
        node = ET.fromstring(choices[r[0]])
        try:
            if node.tag == "tpm" or configure(self, node, adding=True):
                self.root.find("devices").append(node)
                self.reset(self.render())
        except ValueError as exc:
            message(self, exc)

    def edit(self):
        """Open the controls for the selected component."""
        try:
            return self.render() if self.run() == 1 else None
        finally:
            self.destroy()


def attributes(node):
    """Collect device attributes for editing."""
    if node.tag == "os":
        yield (
            "Firmware",
            node.get("firmware")
            or ("UEFI" if node.find("loader") is not None else "BIOS"),
        )
        yield (
            "Boot order",
            ", ".join(b.get("dev", "") for b in node.findall("boot")) or "Per device",
        )

    for key, value in node.attrib.items():
        yield key.replace("_", " ").capitalize(), value

    for child in node:
        if child.tag in ("address", "alias", "seclabel", "auth", "secret"):
            continue
        value = ", ".join(
            f"{k}: {v}"
            for k, v in child.attrib.items()
            if k not in ("passwd", "password")
        )
        yield child.tag.capitalize(), value or child.text or "Enabled"

    if not len(node) and node.text:
        yield "Path", node.text


def configure(parent, node, adding=False):
    """Edit only the fields exposed here; retain unknown attributes and children."""

    def choices(current, *values):
        """Build a selector from supported options."""
        return list(dict.fromkeys([current, *values]))

    def child(key):
        """Find the relevant XML child element."""
        elem = node.find(key)
        return elem if elem is not None else ET.SubElement(node, key)

    def ask(fields):
        """Request a value for the selected property."""
        return form(
            parent, title(node) + " · target host", fields, "Add" if adding else "Apply"
        )

    if node.tag == "disk":
        if node.get("type") != "file":
            raise ValueError(
                "This disk uses managed or block storage. Use Advanced XML."
            )
        src = node.find("source")
        fields = [
            ("Disk path", src.get("file", "") if src is not None else ""),
            ("Read only", node.find("readonly") is not None),
        ]
        if adding:
            fields.append(("Device", node.find("target").get("dev")))
        r = ask(fields)
        if not r:
            return False
        if r[0]:
            if not r[0].startswith("/") or ".." in r[0].split("/"):
                raise ValueError("Use an absolute path on this host.")
            child("source").set("file", r[0])
        elif node.get("device") != "cdrom":
            raise ValueError("Choose a disk file.")
        elif src is not None:
            node.remove(src)
        if r[1]:
            child("readonly")
        elif node.find("readonly") is not None:
            node.remove(node.find("readonly"))
        if adding:
            node.find("target").set("dev", r[2])
    elif node.tag == "interface":
        typ = node.get("type")
        if typ not in ("network", "bridge", "user"):
            raise ValueError("Use Advanced XML for this interface type.")
        source = node.find("source")
        current = source.get(typ, "") if source is not None else ""
        model = node.find("model")
        r = ask(
            [
                ("Connection", choices(typ, "network", "bridge", "user")),
                ("Network or bridge", current),
                (
                    "Adapter",
                    choices(
                        model.get("type") if model is not None else "virtio",
                        "virtio",
                        "e1000e",
                    ),
                ),
            ]
        )
        if not r:
            return False
        if r[0] != "user" and not r[1]:
            raise ValueError("Enter the name of the network or bridge.")
        if r[0] != typ and source is not None:
            node.remove(source)
        node.set("type", r[0])
        if r[0] != "user":
            child("source").set(r[0], r[1])
        child("model").set("type", r[2])
    elif node.tag == "filesystem":
        if node.get("type") != "mount":
            raise ValueError("Use Advanced XML for this filesystem.")
        r = ask(
            [
                ("Host directory", node.find("source").get("dir", "")),
                ("Guest tag", node.find("target").get("dir", "")),
            ]
        )
        if not r:
            return False
        if not r[0].startswith("/") or not r[1]:
            raise ValueError("Enter a host path and guest tag.")
        child("source").set("dir", r[0])
        child("target").set("dir", r[1])
    elif node.tag == "os":
        boot = node.findall("boot")
        if not boot:
            raise ValueError(
                "This definition uses per-device boot ordering. Use Advanced XML."
            )
        r = ask(
            [
                (
                    "First boot device",
                    choices(boot[0].get("dev"), "hd", "cdrom", "network"),
                )
            ]
        )
        if not r:
            return False

        for other in boot[1:]:
            if other.get("dev") == r[0]:
                other.set("dev", boot[0].get("dev"))

        boot[0].set("dev", r[0])
    else:
        video = node.tag == "video"
        model = node.find("model") if video else node
        if model is None:
            raise ValueError("No configurable model.")
        key = "type" if video else "model"
        r = ask(
            [
                (
                    "Model",
                    choices(
                        model.get(key, "virtio"),
                        *(["virtio", "qxl", "vga"] if video else ["ich9", "ac97"]),
                    ),
                )
            ]
        )
        if not r:
            return False
        if video and model.get("type") == "qxl" and r[0] != "qxl":
            # QXL memory regions are not valid settings on Virtio video.

            for attribute in ("ram", "vram", "vram64", "vgamem"):
                model.attrib.pop(attribute, None)

        model.set(key, r[0])
    return True
