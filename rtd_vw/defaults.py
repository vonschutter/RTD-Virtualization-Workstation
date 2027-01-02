#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  defaults.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      Global desktop defaults. Store only credential names, never passwords or answer
#::               files.
#:: Value:        Reuse host settings without persisting secrets in profile files.
#:: Usage:        Use through the Workstation launcher as the desktop user.
#:: Examples:     rtd-workstation
#:: Dependencies: Python 3.11+ and the Workstation runtime declared in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""Global desktop defaults. Store only credential names, never passwords or answer files."""

import tempfile
from pathlib import Path

from . import legacy, profile, store, terminal_fonts
from .widgets import (
    Gtk,
    box,
    button,
    combo,
    confirm,
    content,
    detail,
    editor,
    fit_window,
    label,
    message,
    pack,
    read,
    scroll,
    spread,
)

CLASSIC_THEME = "Windows Classic (Compact)"
THEMES = ("System", "Light", "Dark", CLASSIC_THEME)

ACCOUNT = dict(
    username="rtduser",
    full_name="",
    user_group="sudo",
    password_ref="keyring://rtd/guest",
    locale="en_US.UTF-8",
    keyboard="us",
    timezone="Etc/UTC",
    ssh_keys=[],
)


def settings():
    """Build the workstation preferences dialog."""
    saved = store.get("installation", {})
    account = (
        ACCOUNT | saved["account"] if "account" in saved else legacy.account(ACCOUNT)
    )
    return (
        dict(sizes=profile.SIZES, commands="", windows_commands="", unattend={})
        | saved
        | dict(account=account)
    )


def os_options(prefs, system, preset=""):
    """Match the editor, preset sizing and the initial state of a new machine."""
    win = system == "windows"
    recipe = profile.CATALOG.get(preset)
    disk = 80 if win else 40
    if recipe and recipe.size in prefs["sizes"]:
        disk = prefs["sizes"][recipe.size][2]
    return {
        "disk_gib": disk,
        "format": "qcow2",
        "bus": "sata" if win else "virtio",
        "disk_layout": "default",
        "firmware": "secure" if win else "bios",
        "packages": [],
        # New Linux answers use Setup even without a preset. Saved choices win.
        "rtd_tools": "off" if win else "auto",
    } | prefs["unattend"].get(system, {})


def choices():
    """Populate a selector from the available settings."""
    return {
        f"{k}  ·  {cpu} vCPU / {ram / 1024:g} GiB / {disk} GiB disk": [cpu, ram, disk]
        for k, (cpu, ram, disk) in settings()["sizes"].items()
    }


def choose_folder(parent, title, current):
    """Pick a directory for the requested preference."""
    chooser = Gtk.FileChooserNative.new(
        title, parent, Gtk.FileChooserAction.SELECT_FOLDER, "Select", "Cancel"
    )
    try:
        location = Path(current or "~").expanduser()
        if location.is_dir():
            chooser.set_current_folder(str(location))
        if chooser.run() == Gtk.ResponseType.ACCEPT:
            return chooser.get_filename()
    finally:
        chooser.destroy()


def local_host_tab(area, dialog, parent):
    """Use ordinary folder paths here; resolve disk paths to libvirt pools on Save."""
    from . import resources, services, target

    uri = parent.hosts["local"]
    info = parent.info.get("local")
    online = isinstance(info, dict) and "local" not in parent.offline
    paths = store.local_paths()
    folders = {}
    available = info["pools"] if online else []
    preferred = resources.preferred_pool(uri, False)
    active = {
        item["name"]: item["path"]
        for item in available
        if resources.disk_pool(item)
        and item.get("directory", True)
        and item.get("path")
    }
    default = resources.default_disk_pool(available)
    paths["disks"] = (
        active.get(preferred)
        or (paths.get("disks") if preferred else None)
        or active.get(default)
        or "/var/lib/libvirt/images"
    )

    def folder(key, title):
        """Read the folder chooser result."""
        field = Gtk.Entry(text=paths[key], width_chars=34)
        field.get_accessible().set_name(title)
        folders[key] = field

        def browse():
            """Open the appropriate path chooser."""
            selected = choose_folder(dialog, title, read(field))
            if selected:
                field.set_text(selected)

        change = button("Browse…", browse)
        change.get_accessible().set_name("Browse " + title)
        pack(area, spread(label(title), field, change))

    pack(area, label("Local storage", "heading"))
    folder("definitions", "VM definitions")
    pack(
        area,
        detail(
            "Saved YAML profiles and XML copies of local VMs. Libvirt manages the live definitions."
        ),
    )
    folder("disks", "VM disk files (.qcow2)")
    pack(
        area,
        detail(
            "Where new local VM disks and clones are stored. Changing this folder does not move existing disks."
        ),
    )
    folder("iso", "Bootable ISOs")
    pack(
        area,
        detail(
            "Destination for local imports and downloads. The libvirt boot folder is still searched first."
        ),
    )
    pack(area, label("Networking", "heading"))
    network = Gtk.ComboBoxText()
    network.get_accessible().set_name("Default network")
    network.append("auto", "Automatic")
    network.append("user", "User networking")
    saved = store.get("local-network")
    networks = [n["name"] for n in info["networks"] if n["active"]] if online else []

    for name in networks:
        network.append("net:" + name, name)

    if saved and saved not in networks:
        network.append("net:" + saved, saved + " (unavailable)")
    network.set_active_id(
        "auto" if saved is None else "net:" + saved if saved else "user"
    )
    network.set_sensitive(online)
    pack(area, spread(label("Default network"), network))
    if not online:
        pack(
            area,
            detail("Connect Local Computer to change the disk folder and network."),
        )

    def register(folder):
        """Register a location for later use."""
        access = (
            " QEMU will receive traversal access where needed on private folders you own."
            if uri.endswith("/system")
            else ""
        )
        if not confirm(
            dialog,
            "Use this folder for VM disks?",
            f"{folder}\n\nWorkstation will create the folder if needed and register it with libvirt.{access} Existing files will not be moved.",
            "Use Folder",
            False,
        ):
            return

        def create():
            """Start creation of the selected resource."""
            directory = Path(folder)
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            name = target.local_disk_pool(uri, folder)
            return name, services.inventory(uri)["pools"]

        def created(result):
            """Reflect the newly created resource in the form."""
            name, items = result
            if isinstance(parent.info.get("local"), dict):
                parent.info["local"]["pools"] = items
            if dialog.get_visible():
                dialog.set_sensitive(True)
                active[name] = folder
                dialog.response(1)

        def failed(reason):
            """Report why resource creation failed."""
            if dialog.get_visible():
                dialog.set_sensitive(True)
                message(dialog, reason)

        dialog.set_sensitive(False)
        parent.async_call(create, created, failed)

    def validate():
        """Check entered defaults before saving."""
        selected = {}

        for key, field in folders.items():
            raw = read(field).strip()
            path = Path(raw).expanduser()
            if not path.is_absolute():
                raise ValueError(
                    "Choose an absolute folder path or one starting with ~/."
                )
            if raw == paths[key]:
                selected[key] = raw
                continue
            path = path.resolve()
            if key != "disks":
                path.mkdir(mode=0o700, parents=True, exist_ok=True)
                with tempfile.TemporaryFile(dir=path):
                    pass
            selected[key] = str(path)

        folder = selected["disks"]
        if folder != paths["disks"]:
            if not online:
                raise ValueError(
                    "Connect Local Computer before changing its disk folder."
                )
            if resources.reserved_disk_path(folder) or any(
                item.get("path") == folder and item["name"].lower() in {"nvram", "boot"}
                for item in available
            ):
                raise ValueError(
                    "Choose a disk folder, not the host firmware or installer folder."
                )
            if folder in (selected["definitions"], selected["iso"]):
                raise ValueError("Choose a separate folder for virtual disk files.")
            if folder not in active.values():
                register(folder)
                return None
        return selected

    def local_values(selected):
        """Collect values for the local host."""
        values = {"local-paths": selected}
        if online:
            if selected["disks"] != paths["disks"]:
                name = next(
                    name
                    for name, folder in active.items()
                    if folder == selected["disks"]
                )
                values[resources.pool_key(uri, False)] = name
            key = network.get_active_id()
            values["local-network"] = (
                None if key == "auto" else "" if key == "user" else key[4:]
            )
        return values

    return validate, local_values


def preferences(parent):
    """Build the preferences model from current inputs."""
    import keyring

    values = settings()
    dialog = Gtk.Dialog(title="Preferences", transient_for=parent, modal=True)
    dialog.get_style_context().add_class("rtd")
    fit_window(dialog, 740, 650)
    dialog.add_button("Cancel", 0)
    dialog.add_button("Save", 1).get_style_context().add_class("suggested-action")
    tabs = Gtk.Notebook()
    dialog.get_content_area().pack_start(tabs, True, True, 0)

    def page(title):
        """Create a labeled preferences section."""
        area = box(True, 12, 18)
        tabs.append_page(scroll(area), Gtk.Label(label=title))
        return area

    fields = {}

    def entry(area, key, title, value, secret=False):
        """Add a text setting to the form."""
        w = Gtk.Entry(text=value, visibility=not secret, width_chars=25)
        w.get_accessible().set_name(title)
        fields[key] = w
        pack(area, spread(label(title), w))

    account = page("Auto Install")
    pack(
        account,
        spread(
            label("Guest defaults", "heading"),
            button("Load RTD Defaults", lambda: load_rtd()),
        ),
    )

    for k, title in [
        ("username", "Username"),
        ("full_name", "Full name"),
        ("user_group", "Linux group"),
        ("password_ref", "Credential name"),
        ("password", "New password"),
        ("repeat", "Confirm password"),
        ("locale", "Language / locale"),
        ("keyboard", "Keyboard layout"),
        ("timezone", "Time zone"),
    ]:
        entry(
            account,
            k,
            title,
            legacy.credential_label(values["account"][k])
            if k == "password_ref"
            else values["account"].get(k, ""),
            k in ("password", "repeat"),
        )

    pack(
        account,
        detail(
            "Leave both password fields blank to keep the credential. “RTD defaults” uses your RTD build password. To replace it, enter a new keyring name and password."
        ),
    )
    setup = page("Keys & Commands")
    areas = {}

    for k, title, value in [
        (
            "keys",
            "SSH public keys · one per line",
            "\n".join(values["account"]["ssh_keys"]),
        ),
        ("commands", "Linux post-install commands · Bash", values["commands"]),
        (
            "windows_commands",
            "Windows post-install commands · PowerShell",
            values["windows_commands"],
        ),
    ]:
        w = editor(value)
        w.get_accessible().set_name(title)
        areas[k] = w
        frame = scroll(w)
        frame.set_size_request(-1, 85)
        pack(setup, label(title, "heading"), frame)

    pack(
        setup,
        detail(
            "Commands are stored as text. Do not include secrets. Review before running as guest administrator."
        ),
    )

    def load_rtd():
        """Import compatible RTD defaults without copying credentials."""
        if not legacy.preferences():
            return message(
                dialog,
                "No readable RTD build_defaults.inf found in your configuration directory.",
            )
        data = legacy.account(ACCOUNT)

        for key, value in data.items():
            if key == "ssh_keys":
                areas["keys"].get_buffer().set_text("\n".join(value))
            else:
                fields[key].set_text(
                    legacy.credential_label(value) if key == "password_ref" else value
                )

        for k in ("password", "repeat"):
            fields[k].set_text("")

    def add_public_keys():
        """Append selected SSH public keys."""
        keys = legacy.public_keys()
        if not keys:
            return message(dialog, "No supported public keys found in ~/.ssh/*.pub.")
        existing = lines(content(areas["keys"]))
        known = {tuple(k.split()[:2]) for k in existing}
        areas["keys"].get_buffer().set_text(
            "\n".join(existing + [k for k in keys if tuple(k.split()) not in known])
        )

    pack(
        setup,
        button("Add Local Public Keys", add_public_keys),
        detail(
            "Review the keys before saving. Remove any that should not grant guest access."
        ),
    )
    sizes = page("T-Shirt Sizes")
    grid = Gtk.Grid(column_spacing=16, row_spacing=12)
    pack(
        sizes,
        grid,
        detail(
            "New machines use all three values. Clones grow the first virtual disk if needed, never shrink it. Expand partitions inside the guest."
        ),
    )

    for i, title in enumerate(["Size", "vCPUs", "Memory (MiB)", "Disk (GiB)"]):
        grid.attach(label(title, "heading"), i, 0, 1, 1)

    spins = {}

    for row, (name, limits) in enumerate(values["sizes"].items(), 1):
        grid.attach(label(name), 0, row, 1, 1)
        spins[name] = []

        for col, (value, (lo, hi)) in enumerate(
            zip(limits, [(1, 512), (1024, 4194304), (8, 65536)]), 1
        ):
            w = Gtk.SpinButton.new_with_range(lo, hi, 1)
            w.set_value(value)
            w.get_accessible().set_name(
                name + " " + ["", "vCPUs", "Memory", "Disk"][col]
            )
            grid.attach(w, col, row, 1, 1)
            spins[name].append(w)

    validate_local, local_values = local_host_tab(page("Local VM Host"), dialog, parent)
    saved_theme = store.get("theme", "System")
    if saved_theme not in THEMES:
        saved_theme = "System"
    theme = combo(THEMES, saved_theme)
    theme.get_accessible().set_name("Theme")
    theme.connect("changed", lambda selector: parent.theme(read(selector)))
    appearance = page("Appearance")
    pack(
        appearance,
        spread(label("Theme"), theme),
        detail(
            "Windows Classic uses a blue title bar, square buttons and tighter spacing for smaller screens. No additional theme is required."
        ),
        detail(
            "Changes are previewed in Workstation only. Save to keep the new look or Cancel to restore the previous theme."
        ),
    )
    font = terminal_fonts.settings(appearance)
    dialog.show_all()
    try:

        while dialog.run() == 1:
            try:
                data = {k: read(w) for k, w in fields.items()}
                password = data.pop("password")
                if password != data.pop("repeat"):
                    raise ValueError("Passwords must match.")
                ref = data["password_ref"]
                if password and ref == legacy.LABEL:
                    ref = "guest"
                data["password_ref"] = legacy.credential_ref(ref)
                data["ssh_keys"] = lines(content(areas["keys"]))
                profile.Profile(schema_version=1, name="check", **data)
                scripts = {
                    k: content(areas[k]) for k in ("commands", "windows_commands")
                }
                if any(len(s.encode()) > 24576 for s in scripts.values()):
                    raise ValueError("Keep each command list under 24 KiB.")
                selected = validate_local()
                if selected is None:
                    continue
                updates = local_values(selected)
                if password:
                    if keyring.get_password("rtd-vw", ref) is not None and not confirm(
                        dialog,
                        "Replace saved password?",
                        f"All profiles using {ref} will be affected.",
                        "Replace",
                    ):
                        continue
                    keyring.set_password("rtd-vw", ref, password)
                    updates["credentials"] = sorted(
                        set(store.get("credentials", []) + [ref])
                    )
                updates["installation"] = values | dict(
                    account=data,
                    sizes={k: [read(w) for w in row] for k, row in spins.items()},
                    **scripts,
                )
                updates["theme"] = read(theme)
                updates["terminal-font"] = font.get_active_id()
                store.put_many(updates)
                terminal_fonts.apply_to_open(updates["terminal-font"])
                saved_theme = updates["theme"]
                break
            except Exception as exc:
                message(dialog, str(exc))

    finally:
        dialog.destroy()
        parent.theme(saved_theme)


def lines(text):
    """Convert multiline input to individual entries."""
    return [s.strip() for s in text.splitlines() if s.strip()]
