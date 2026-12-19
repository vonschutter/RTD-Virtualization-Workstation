"""Global desktop defaults. Store only credential names, never passwords or answer files."""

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


def preferences(parent):
    import keyring

    values = settings()
    dialog = Gtk.Dialog(title="Preferences", transient_for=parent, modal=True)
    dialog.get_style_context().add_class("rtd")
    dialog.set_default_size(690, 650)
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
                parent.theme(read(theme))
                break
            except Exception as exc:
                message(dialog, str(exc))
    finally:
        dialog.destroy()


def lines(text):
    return [s.strip() for s in text.splitlines() if s.strip()]
