"""Global desktop defaults. Store only credential names, never passwords or answer files."""

import tempfile
from pathlib import Path

from . import legacy, profile, store
from .widgets import (
    Gtk,
    box,
    button,
    combo,
    confirm,
    content,
    detail,
    editor,
    label,
    message,
    pack,
    read,
    scroll,
    spread,
)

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
    saved = store.get("installation", {})
    account = (
        ACCOUNT | saved["account"] if "account" in saved else legacy.account(ACCOUNT)
    )
    return (
        dict(sizes=profile.SIZES, commands="", windows_commands="")
        | saved
        | dict(account=account)
    )


def choices():
    return {
        f"{k}  ·  {cpu} vCPU / {ram / 1024:g} GiB / {disk} GiB disk": [cpu, ram, disk]
        for k, (cpu, ram, disk) in settings()["sizes"].items()
    }


def choose_folder(parent, title, current):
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
    """Edit a draft; creating a libvirt pool is a separate, explicit operation."""
    from . import resources, services, target

    uri = parent.hosts["local"]
    info = parent.info.get("local")
    online = isinstance(info, dict) and "local" not in parent.offline
    paths = store.local_paths()
    folders = {}
    pools = {}

    def folder(key, title):
        field = Gtk.Entry(text=paths[key], width_chars=34)
        field.get_accessible().set_name(title)
        folders[key] = field

        def browse():
            selected = choose_folder(dialog, title, read(field))
            if selected:
                field.set_text(selected)

        pack(area, spread(label(title), field, button("Browse…", browse)))

    refreshers = {}
    available = list(info["pools"]) if online else []

    def pool(templates, title):
        choice = Gtk.ComboBoxText()
        choice.get_accessible().set_name(title)
        pools[templates] = choice
        choice.set_sensitive(online)
        path = detail("")
        path.set_ellipsize(3)
        path.set_max_width_chars(55)
        locations = {}

        def update(*_):
            text = locations.get(choice.get_active_id()) or "Use the host default"
            path.set_text(text)
            path.set_tooltip_text(text)

        def refresh(name):
            choice.remove_all()
            choice.append("", "Automatic")
            locations.clear()
            for item in available:
                if item["active"]:
                    locations[item["name"]] = item.get("path") or "Managed storage"
                    name_label = item["name"]
                    if name_label.startswith("rtd-disks-") and item.get("path"):
                        name_label = Path(item["path"]).name
                    choice.append(item["name"], name_label)
            if name and name not in locations:
                choice.append(name, name + " (unavailable)")
            choice.set_active_id(name or "")

        def choose_pool():
            folder = choose_folder(
                dialog, title + " · QCOW2 folder", locations.get(choice.get_active_id())
            )
            if not folder:
                return
            folder = str(Path(folder).resolve())
            for item in available:
                if (
                    item["active"]
                    and item.get("directory")
                    and item.get("path") == folder
                ):
                    refresh(item["name"])
                    return
            access = (
                " QEMU may need traversal access to this folder and private parent folders you own."
                if uri.endswith("/system")
                else ""
            )
            if not confirm(
                dialog,
                "Register this disk folder?",
                f"{folder}\n\nLibvirt will manage this folder as a storage pool immediately, even if you cancel Preferences.{access} Existing disks will not be moved or attached.",
                "Register Folder",
                False,
            ):
                return

            def create():
                name = target.local_disk_pool(uri, folder)
                return name, services.inventory(uri)["pools"]

            def created(result):
                name, items = result
                available[:] = items
                if isinstance(parent.info.get("local"), dict):
                    parent.info["local"]["pools"] = items
                if dialog.get_visible():
                    dialog.set_sensitive(True)
                    for key, update_choices in refreshers.items():
                        update_choices(
                            name if key == templates else pools[key].get_active_id()
                        )

            def failed(reason):
                if dialog.get_visible():
                    dialog.set_sensitive(True)
                    message(dialog, reason)

            dialog.set_sensitive(False)
            parent.async_call(create, created, failed)

        refreshers[templates] = refresh
        choice.connect("changed", update)
        refresh(resources.preferred_pool(uri, templates))
        change = button("Browse…", choose_pool)
        change.get_accessible().set_name("Browse " + title)
        change.set_sensitive(online)
        pack(area, spread(label(title + " · QCOW2"), choice, change), path)

    pack(area, label("Local storage", "heading"))
    folder("definitions", "VM definitions")
    pack(
        area,
        detail(
            "Saved YAML profiles and XML copies of local VMs. Libvirt manages the live definitions."
        ),
    )
    folder("iso", "Bootable ISOs")
    pack(
        area,
        detail(
            "Destination for local imports and downloads. The libvirt boot folder is still searched first."
        ),
    )
    pack(area, label("New machines and templates", "heading"))
    pool(False, "VM disks")
    pool(True, "Template disks")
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
    pack(
        area,
        detail(
            "Browse to a dedicated disk folder on this computer or another drive. Existing disks stay in place."
            if online
            else "Connect Local Computer to change pools and networks."
        ),
    )

    def validate():
        selected = {}
        for key, field in folders.items():
            raw = read(field).strip()
            path = Path(raw).expanduser()
            if not path.is_absolute():
                raise ValueError(
                    "Choose an absolute folder path or one starting with ~/."
                )
            path = path.resolve()
            if str(path) != paths[key]:
                path.mkdir(mode=0o700, parents=True, exist_ok=True)
                with tempfile.TemporaryFile(dir=path):
                    pass
            selected[key] = str(path)
        return selected

    def save(selected):
        store.put("local-paths", selected)
        if online:
            for templates, choice in pools.items():
                resources.set_preferred_pool(
                    uri, templates, choice.get_active_id() or None
                )
            key = network.get_active_id()
            store.put(
                "local-network",
                None if key == "auto" else "" if key == "user" else key[4:],
            )

    return validate, save


def preferences(parent):
    import keyring

    values = settings()
    dialog = Gtk.Dialog(title="Preferences", transient_for=parent, modal=True)
    dialog.get_style_context().add_class("rtd")
    dialog.set_default_size(740, 650)
    dialog.add_button("Cancel", 0)
    dialog.add_button("Save", 1).get_style_context().add_class("suggested-action")
    tabs = Gtk.Notebook()
    dialog.get_content_area().pack_start(tabs, True, True, 0)

    def page(title):
        area = box(True, 12, 18)
        tabs.append_page(scroll(area), Gtk.Label(label=title))
        return area

    fields = {}

    def entry(area, key, title, value, secret=False):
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
    validate_local, save_local = local_host_tab(page("Local VM Host"), dialog, parent)
    theme = combo(["System", "Light", "Dark"], store.get("theme", "System"))
    pack(page("Appearance"), spread(label("Theme"), theme))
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
                if password:
                    if keyring.get_password("rtd-vw", ref) is not None and not confirm(
                        dialog,
                        "Replace saved password?",
                        f"All profiles using {ref} will be affected.",
                        "Replace",
                    ):
                        continue
                    keyring.set_password("rtd-vw", ref, password)
                    store.put(
                        "credentials", sorted(set(store.get("credentials", []) + [ref]))
                    )
                store.put(
                    "installation",
                    dict(
                        account=data,
                        sizes={k: [read(w) for w in row] for k, row in spins.items()},
                        **scripts,
                    ),
                )
                save_local(selected)
                parent.theme(read(theme))
                break
            except Exception as exc:
                message(dialog, str(exc))
    finally:
        dialog.destroy()


def lines(text):
    return [s.strip() for s in text.splitlines() if s.strip()]
