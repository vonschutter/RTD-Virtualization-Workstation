#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  unattend.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      One-page editor for reusable defaults and a single VM's installer inputs.
#:: Value:        Review guest-specific answers without overwriting shared defaults.
#:: Usage:        Use through the Workstation launcher as the desktop user.
#:: Examples:     rtd-workstation
#:: Dependencies: Python 3.11+ and the Workstation runtime declared in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""One-page editor for reusable defaults and a single VM's installer inputs.

Use the deployment renderers without credentials. A preview never reads the
keyring, runs a script, contacts a host, or changes the wizard's working copy.
"""

import re
import tempfile
from zoneinfo import available_timezones
from pathlib import Path

import keyring
from pydantic import ValidationError

from . import (
    answers,
    defaults,
    legacy,
    media,
    presets,
    profile,
    providers,
    store,
    wizard,
)
from .widgets import (
    GLib,
    Gtk,
    box,
    button,
    card,
    choose,
    confirm,
    content,
    detail,
    document,
    editor,
    fit_window,
    label,
    message,
    pack,
    read,
    scroll,
    spread,
)

FORMATS = {
    "repair-rtd.sh": "Run with sudo inside the SUSE guest. Update installed RTD tools and administrator prompts, or schedule missing setup. No disk setup.",
    "user-data": "Cloud-config",
    "preseed.cfg": "Preseed",
    "kickstart.cfg": "Kickstart",
    "autoyast.xml": "AutoYaST",
    "agama.json": "Agama",
    "Autounattend.xml": "Windows Setup",
}
# The compressed helper is not useful for reading the surrounding installer.
PAYLOAD = re.compile(r"echo [A-Za-z0-9+/=]{512,} \| base64 -d \| gzip -d")
OS_FIELDS = (
    "disk_gib",
    "format",
    "bus",
    "disk_layout",
    "firmware",
    "packages",
    "rtd_tools",
)


def preview_profile(data):
    """Allow an offline draft before ISO selection; never submit this model."""
    system = data["distribution"]
    if system not in media.FALLBACK or data.get("media", "official") != "official":
        data = data | {"media": "/preview.iso", "sha256": "0" * 64}
    return profile.Profile.model_validate(data)


def previews(p, commands):
    """Return separate stages, not a concatenated file an installer cannot use."""
    name = answers.filename(p)
    docs = {name: providers.RENDERERS[p.distribution](p)}
    if p.tools_profile != "off":
        docs["RTD guest setup"] = providers.tools_install(p)
        if p.distribution in ("opensuse", "sles") and p.template_role == "none":
            docs["repair-rtd.sh"] = providers.suse_repair(p)
    if commands:
        job = providers.command_job(p, commands)
        docs["Post-install · " + job["type"]] = job["content"]
    return docs


def options(widget, values, active):
    """Build the supported installer choices."""
    widget.remove_all()

    for key, title in values.items():
        widget.append(key, title)

    widget.set_active_id(active)


def region_choices():
    """Read guest identifiers, not the host's short list of generated locales.

    Minimal hosts may lack glibc or XKB data. Keep common choices there too,
    and retain imported identifiers even when the host does not know them.
    """
    locales = set("en_US en_GB sv_SE de_DE fr_FR es_ES it_IT pt_BR nl_NL fi_FI da_DK nb_NO ja_JP zh_CN".split())
    layouts = dict(us="English (US)", gb="English (UK)", se="Swedish", de="German",
                   fr="French", es="Spanish", it="Italian", fi="Finnish", no="Norwegian",
                   dk="Danish", br="Portuguese (Brazil)", jp="Japanese")
    try:
        for line in Path("/usr/share/i18n/SUPPORTED").read_text().splitlines():
            match = re.fullmatch(r"([a-z]{2,3}_[A-Z]{2})(?:\.UTF-8)?\s+UTF-8", line)
            if match:
                locales.add(match[1])
    except OSError:
        pass

    try:
        in_layouts = False
        for line in Path("/usr/share/X11/xkb/rules/base.lst").read_text().splitlines():
            if line.startswith("!"):
                in_layouts = line.split() == ["!", "layout"]
            elif in_layouts and line.strip():
                code, title = line.split(None, 1)
                if re.fullmatch(r"[a-z0-9_-]+", code):
                    layouts[code] = title
    except OSError:
        pass

    return {
        "locale": {code + ".UTF-8": code + ".UTF-8" for code in sorted(locales)},
        "keyboard": {code: f"{title} ({code})" for code, title in sorted(layouts.items(), key=lambda i: i[1])},
        "timezone": {zone: zone for zone in sorted(available_timezones() | {"Etc/UTC"})},
    }


class Editor(Gtk.Dialog):
    def __init__(self, parent, *, machine=False):
        """Initialize the answer editor from saved values."""
        super().__init__(title="Auto Unattend Editor", transient_for=parent, modal=True)
        self.get_style_context().add_class("rtd")
        fit_window(self, 1110, 735)
        self.vm = parent if machine else None
        self.owner = parent.parent_window if machine else parent
        self.prefs = defaults.settings()
        self.base = parent.draft() if machine else {"schema_version": 1}
        self.fields, self.rows = {}, {}
        self.loading = True
        self.timer = 0
        self.invalid_field = None
        self.docs = {}
        self.drafts = {}
        self.transfer = None
        self.add_button("Cancel", 0)
        if not machine:
            self.new = self.add_button("Use in New VM…", 2)
        self.accept = self.add_button(
            "Apply to Machine" if machine else "Save Defaults", 1
        )
        self.accept.get_style_context().add_class("suggested-action")
        area = self.get_content_area()
        pane = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        pane.set_position(458)
        area.pack_start(pane, True, True, 0)
        left = box(True, 12)
        left.set_margin_top(12)
        right = box(True, 10, 14)
        controls = box(True, 0, 14)
        self.section = Gtk.ComboBoxText()
        self.section.get_accessible().set_name("Jump to section")
        pack(controls, spread(label("Settings", "page-title"), self.section))
        self.form = scroll(left)
        controls.pack_start(self.form, True, True, 0)
        pane.pack1(controls, False, True)
        pane.pack2(right, True, True)
        if machine:
            pack(
                left,
                label(
                    f"{wizard.OS_NAMES[self.base['distribution']]} {self.base['version']}  ·  This machine only",
                    "heading",
                ),
            )
        else:
            pack(
                left,
                detail(
                    "Save Defaults shares the account, keys and commands. Disk, package and tool defaults apply to the selected OS. Use in New VM also carries over the name, release and preset."
                ),
            )
        source = card(label("Installer", "heading"))
        pack(left, source)
        if not machine:
            self.field(source, "distribution", choices=wizard.OS_NAMES)
            self.field(source, "version", editable=True)
            self.field(source, "preset", choices={})
        self.field(source, "name")
        self.field(source, "rtd_tools", choices=wizard.OPTIONS["rtd_tools"])
        self.notice = detail("")
        pack(source, self.notice)
        account = card(label("Guest account", "heading"))
        pack(left, account)

        for key in ("username", "full_name", "user_group"):
            self.field(account, key)

        self.field(account, "password_ref", "Credential", editable=True)

        for ref in dict.fromkeys(
            [legacy.LABEL, "guest", *store.get("credentials", [])]
        ):
            self.fields["password_ref"].append_text(ref)

        self.field(account, "password", "New password", secret=True)
        self.field(account, "repeat", "Confirm password", secret=True)
        pack(
            account,
            detail(
                "Leave both blank to keep the saved password. Changes to a keyring credential affect every profile using it."
            ),
        )
        disk = card(label("System disk", "heading"))
        pack(left, disk)
        self.field(disk, "disk_gib")
        schema = profile.Profile.model_json_schema()["properties"]

        for key in ("format", "bus", "firmware"):
            choices = schema[key]["enum"]
            self.field(
                disk, key, choices=wizard.OPTIONS.get(key) or {k: k for k in choices}
            )

        self.field(disk, "disk_layout", "Partitioning", choices={})
        self.disk_note = detail("")
        pack(disk, self.disk_note)
        region = card(label("Language & location", "heading"))
        pack(left, region)

        self.regions = region_choices()
        for key, choices in self.regions.items():
            self.field(region, key, choices=choices)

        self.keys = editor()
        self.key_area = card(
            spread(
                label("SSH public keys", "heading"),
                button("Add Local Keys", self.add_keys),
            )
        )
        pack(left, self.key_area)
        self.multiline(self.key_area, self.keys, "SSH public keys · one per line")
        setup = card(label("Software & automation", "heading"))
        pack(left, setup)
        self.field(setup, "packages")
        self.commands = {}

        for key, title in [
            ("commands", "Post-install commands · Bash"),
            ("windows_commands", "Post-install commands · PowerShell"),
        ]:
            view = editor(content(parent.commands[key]) if machine else self.prefs[key])
            self.commands[key] = view
            row = pack(box(True), label(title))
            self.multiline(row, view, title)
            self.rows[key] = row
            pack(setup, row)

        pack(
            setup,
            detail(
                "Package names are space-separated. Commands run separately as guest administrator after verification. Do not put passwords in commands."
            ),
        )
        self.sections = {
            "Installer": source,
            "Guest account": account,
            "System disk": disk,
            "Language & location": region,
            "SSH public keys": self.key_area,
            "Software & automation": setup,
        }
        self.section.connect("changed", self.jump)
        self.output = Gtk.ComboBoxText()
        self.output.get_accessible().set_name("Preview document")
        self.output.connect("changed", self.display)
        self.preview = editor("", False)
        self.preview.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.preview.get_accessible().set_name("Installer preview")
        self.full = Gtk.CheckButton(label="Show embedded data")
        self.full.connect("toggled", self.display)
        self.export = button(
            "Save Draft…", self.save_draft, "document-save-as-symbolic"
        )
        self.edit_copy = button("Edit Copy…", lambda: self.save_draft(edit=True))
        self.caption = detail("")
        pack(right, spread(label("Preview", "page-title"), self.output), self.caption)
        right.pack_start(scroll(self.preview), True, True, 0)
        pack(
            right,
            spread(self.full, self.edit_copy, self.export),
            detail(
                "Installer drafts omit passwords, license acceptance, Windows edition and setup keys. They are not ready to install."
            ),
        )
        self.error = detail("")
        self.error.get_style_context().add_class("warning")
        pack(right, self.error)
        data = self.base if machine else self.prefs["account"]

        for key in defaults.ACCOUNT:
            if key == "ssh_keys":
                self.keys.get_buffer().set_text("\n".join(data[key]))
            else:
                self.set_value(
                    key,
                    legacy.credential_label(data[key])
                    if key == "password_ref"
                    else data[key],
                )

        self.fields["password"].connect("changed", self.password_changed)
        if not machine:
            self.set_value("distribution", self.prefs.get("editor_os", "ubuntu"))
            self.fields["distribution"].connect("changed", self.load_system)
            self.fields["preset"].connect("changed", self.change_preset)
        self.connect("destroy", self.cancel_timer)
        self.show_all()
        self.load_system()

    def jump(self, *_):
        """Navigate to the requested group of installer fields."""
        if self.loading:
            return
        selected = self.sections.get(self.section.get_active_id())
        if selected:
            adjustment = self.form.get_vadjustment()
            adjustment.set_value(
                0 if self.section.get_active() == 0 else selected.get_allocation().y
            )

    def field(
        self, parent, key, title=None, *, choices=None, editable=False, secret=False
    ):
        """Add a labeled installer input."""
        title = title or wizard.LABELS.get(key, key.capitalize())
        if key == "disk_gib":
            widget = Gtk.SpinButton.new_with_range(8, 65536, 1)
        elif editable:
            widget = Gtk.ComboBoxText.new_with_entry()
            widget.get_child().get_accessible().set_name(title)
        elif choices is not None:
            widget = Gtk.ComboBoxText()
            options(widget, choices, next(iter(choices), ""))
        else:
            widget = Gtk.Entry(visibility=not secret)
        widget.get_accessible().set_name(title)
        widget.set_hexpand(True)
        widget.connect("changed", self.changed)
        caption = label(title)
        caption.set_width_chars(17)
        row = pack(box(), caption)
        row.pack_start(widget, True, True, 0)
        pack(parent, row)
        self.fields[key], self.rows[key] = widget, row

    def multiline(self, parent, view, title):
        """Build an editor for multiline installer content."""
        view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        view.get_accessible().set_name(title)
        view.get_buffer().connect("changed", self.changed)
        frame = scroll(view)
        frame.set_size_request(-1, 95)
        pack(parent, frame)

    def set_value(self, key, value):
        """Populate a field from the current draft."""
        w = self.fields[key]
        if isinstance(w, Gtk.ComboBoxText):
            if w.get_has_entry():
                w.get_child().set_text(value)
            elif not w.set_active_id(value) and key in ("locale", "keyboard", "timezone"):
                w.append(value, value)
                w.set_active_id(value)
        elif isinstance(w, Gtk.SpinButton):
            w.set_value(value)
        else:
            w.set_text(value)

    def value(self, key):
        """Read the current installer field value."""
        w = self.fields[key]
        if isinstance(w, Gtk.ComboBoxText) and not w.get_has_entry():
            return w.get_active_id()
        return read(w)

    def load_system(self, *_):
        """Load defaults for the selected distribution."""
        self.cancel_timer()
        if not self.loading and not self.vm:
            # Looking at another format must not throw away the current draft.
            draft = {
                key: self.value(key)
                for key in (*OS_FIELDS, "version", "preset", "name")
            }
            draft["packages"] = draft["packages"].split()
            self.drafts[self.system] = draft
        self.loading = True
        system = self.base["distribution"] if self.vm else self.value("distribution")
        draft = self.drafts.get(system, {})
        self.system = system
        win = system == "windows"
        for key, supported in (("keyboard", answers.WINDOWS_KEYBOARDS), ("timezone", answers.WINDOWS_ZONES)):
            widget = self.fields[key]
            current = widget.get_active_id()
            choices = self.regions[key]
            if win:
                choices = {k: choices.get(k, k) for k in supported}
            options(widget, choices, current or "")
            if current:
                self.set_value(key, current)

        if self.vm:
            self.set_value("name", self.base["name"])
        else:
            versions = media.versions(self.owner, system) or [wizard.VERSIONS[system]]
            release = self.fields["version"]
            release.remove_all()

            for item in versions:
                release.append_text(item)

            self.set_value("version", draft.get("version", versions[0]))
            recipes = {"": "Standard installation"} | {
                k: v.title
                for k, v in presets.CATALOG.items()
                if v.distribution == system
            }
            self.last_preset = draft.get("preset", "")
            options(self.fields["preset"], recipes, self.last_preset)
            self.set_value("name", draft.get("name", system + "-guest"))
        values = (
            self.base if self.vm else draft or defaults.os_options(self.prefs, system)
        )

        for key in OS_FIELDS:
            if key == "disk_layout":
                layouts = profile.disk_layouts(system)
                options(self.fields[key], layouts, values[key])
                self.fields[key].set_sensitive(len(layouts) > 1)
            else:
                self.set_value(
                    key, " ".join(values[key]) if key == "packages" else values[key]
                )

        for key in ("user_group", "packages", "commands", "rtd_tools"):
            self.rows[key].set_visible(not win)

        self.key_area.set_visible(not win)
        self.rows["windows_commands"].set_visible(win)
        options(
            self.section,
            {k: k for k, w in self.sections.items() if w.get_visible()},
            "Installer",
        )
        self.form.get_vadjustment().set_value(0)
        self.loading = False
        self.refresh()

    def change_preset(self, *_):
        """Update the draft from a preset."""
        if self.loading:
            return
        recipe = presets.CATALOG.get(self.value("preset"))
        if recipe and recipe.version:
            self.set_value("version", recipe.version)
        previous = defaults.os_options(self.prefs, self.system, self.last_preset)
        self.last_preset = self.value("preset")
        values = defaults.os_options(self.prefs, self.system, self.last_preset)

        for key in ("rtd_tools", "disk_gib"):
            if self.value(key) == previous[key]:
                self.set_value(key, values[key])

    def password_changed(self, *_):
        """Handle changes to the credential selection."""
        if self.value("password") and self.value("password_ref") == legacy.LABEL:
            self.set_value("password_ref", "guest")

    def add_keys(self):
        """Append selected SSH public keys."""
        existing = defaults.lines(content(self.keys))
        known = {tuple(k.split()[:2]) for k in existing}
        keys = legacy.public_keys()
        if not keys:
            return message(self, "No supported public keys found in ~/.ssh/*.pub.")
        self.keys.get_buffer().set_text(
            "\n".join(existing + [k for k in keys if tuple(k.split()[:2]) not in known])
        )

    def data(self):
        """Collect the current answer settings."""
        changes = {
            k: self.value(k) for k in self.fields if k not in ("password", "repeat")
        }
        changes["password_ref"] = legacy.credential_ref(changes["password_ref"].strip())
        changes["packages"] = changes["packages"].split()
        changes["ssh_keys"] = defaults.lines(content(self.keys))
        if self.system == "windows":
            changes.update(packages=[], ssh_keys=[], rtd_tools="off")
        return preview_profile(self.base | changes)

    def cancel_timer(self, *_):
        """Cancel a deferred preview refresh."""
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0

    def changed(self, *_):
        """Schedule an update after an edit."""
        if not self.loading:
            self.cancel_timer()
            self.timer = GLib.timeout_add(180, self.refresh)

    def refresh(self):
        """Rebuild the installer preview."""
        self.timer = 0
        if self.invalid_field is not None:
            self.invalid_field.get_style_context().remove_class("error")
            self.invalid_field = None
        try:
            p = self.data()
            commands = content(
                self.commands[
                    "windows_commands" if self.system == "windows" else "commands"
                ]
            ).strip()
            self.docs = previews(p, commands)
            self.disk_note.set_text(
                f"{p.disk_gib} GiB {p.format} · {p.bus}. Automatic setup repartitions the system disk."
            )
            self.notice.set_text(
                "First login opens Software Bundles as guest administrator without a password prompt."
                if providers.desktop_setup(p)
                else ""
            )
            self.notice.set_visible(bool(self.notice.get_text()))
            self.error.hide()
        except ValueError as exc:
            self.docs = {}
            reason = str(exc)
            if isinstance(exc, ValidationError):
                error = exc.errors(include_input=False)[0]
                field = next(iter(error["loc"]), "")
                reason = error["msg"].removeprefix("Value error, ")
                if field:
                    self.invalid_field = (
                        self.keys if field == "ssh_keys" else self.fields.get(field)
                    )
                    if self.invalid_field is not None:
                        self.invalid_field.get_style_context().add_class("error")
                    reason = f"{wizard.LABELS.get(field, field.replace('_', ' ').capitalize())}: {reason}"
            self.error.set_text(reason)
            self.error.show()
        if not self.vm:
            self.new.set_sensitive(bool(self.docs))
        self.accept.set_sensitive(bool(self.docs))
        self.export.set_sensitive(bool(self.docs))
        self.edit_copy.set_sensitive(bool(self.docs))
        selected = self.output.get_active_id()
        options(
            self.output,
            {name: name for name in self.docs},
            selected if selected in self.docs else next(iter(self.docs), ""),
        )
        self.display()
        return False

    def display(self, *_):
        """Display the rendered answer document."""
        name = self.output.get_active_id()
        self.export.set_label(
            "Save Repair Script…" if name == "repair-rtd.sh" else "Save Draft…"
        )
        text = self.docs.get(name, "")
        self.full.set_sensitive(bool(PAYLOAD.search(text)))
        if not self.full.get_active():
            text = PAYLOAD.sub(
                "echo [embedded RTD helper omitted] | base64 -d | gzip -d", text
            )
        self.preview.get_buffer().set_text(text)
        self.caption.set_text(
            FORMATS.get(name, "Separate guest command · not part of the installer file")
            if name
            else "Correct the settings below to refresh the preview."
        )

    def save_draft(self, *, edit=False):
        """Store the edited values without deploying."""
        self.cancel_timer()
        self.refresh()
        name = self.output.get_active_id()
        if name not in self.docs:
            return
        text = self.docs[name]
        if edit:
            text = document(
                self, f"Edit a Copy · {name} · Save as a Separate File", text, True
            )
            if text is None:
                return
            if not text.strip() or "\0" in text or len(text.encode()) > 1048576:
                return message(
                    self, "Use a nonempty file up to 1 MiB without NUL characters."
                )
        path = choose(self, "Save a separate draft", save=True)
        if path:
            try:
                dest = Path(path)
                with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
                    draft = Path(tmp) / "draft"
                    draft.touch(mode=0o600)
                    draft.write_text(text)
                    draft.replace(dest)
            except OSError as exc:
                message(self, exc)

    def apply(self, *, new=False):
        """Return the edited settings to the caller."""
        p = self.data()
        raw = p.model_dump()
        account = {k: raw[k] for k in defaults.ACCOUNT}
        if self.system == "windows":
            account["ssh_keys"] = defaults.lines(content(self.keys))
        scripts = {k: content(w) for k, w in self.commands.items()}

        for text in scripts.values():
            if text.strip():
                providers.command_job(p, text.strip())

        password = self.value("password")
        if password != self.value("repeat"):
            raise ValueError("Passwords must match.")
        if password:
            name = legacy.credential_label(p.password_ref)
            if name == legacy.LABEL:
                raise ValueError(
                    "Choose a keyring credential name for the new password."
                )
            if keyring.get_password("rtd-vw", name) is not None and not confirm(
                self,
                "Replace saved password?",
                f"All profiles using {name} will be affected.",
                "Replace",
            ):
                return False
            keyring.set_password("rtd-vw", name, password)
            store.put("credentials", sorted(set(store.get("credentials", []) + [name])))
        if new:
            self.transfer = (p, scripts)
        elif self.vm:
            self.vm.apply_unattend(p, scripts)
        else:
            saved = dict(self.prefs["unattend"])
            previous = defaults.os_options(self.prefs, self.system, p.preset)
            values = dict(saved.get(self.system, {}))

            for key in OS_FIELDS:
                if raw[key] != previous[key]:
                    values[key] = raw[key]

            saved[self.system] = values
            store.put(
                "installation",
                self.prefs
                | scripts
                | {"account": account, "unattend": saved, "editor_os": self.system},
            )
        return True

    def present_editor(self):
        """Open the reusable or per-guest answer editor."""
        try:

            while (response := self.run()) in (1, 2):
                try:
                    if self.apply(new=response == 2):
                        break
                except (ValueError, OSError, keyring.errors.KeyringError) as exc:
                    message(self, str(exc))

        finally:
            self.destroy()
        if self.transfer:
            p, scripts = self.transfer
            vm = wizard.Wizard(self.owner, self.owner.host)
            vm.set_value("distribution", p.distribution)
            vm.set_value("preset", p.preset)
            vm.loading = True
            try:
                vm.set_value("version", p.version)
                vm.dirty.add("version")
            finally:
                vm.loading = False
            vm.apply_unattend(p, scripts)
            vm.present_wizard()
