"""Guided provisioning. Keep a draft separate from the validated deployment plan."""

from pathlib import Path

import keyring
from pydantic import ValidationError

from . import profile, providers, services, store, transport
from .widgets import (
    Gtk,
    box,
    button,
    card,
    choose,
    combo,
    confirm,
    detail,
    document,
    editor,
    form,
    label,
    message,
    pack,
    read,
    scroll,
    spread,
)

OS_NAMES = {
    "ubuntu": "Ubuntu Server",
    "debian": "Debian",
    "fedora": "Fedora Server",
    "opensuse": "openSUSE",
    "sles": "SUSE Linux Enterprise",
    "windows": "Windows",
}
VERSIONS = dict(
    ubuntu="24.04", debian="13", fedora="41", opensuse="15.6", sles="15", windows="11"
)
TESTED = {("ubuntu", "24.04"), ("debian", "13")}
LABELS = dict(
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
    network_type="Connection",
    network="Network or bridge",
    nic="Adapter",
    bus="Disk bus",
    format="Disk format",
    cpu="CPU model",
    tpm="Virtual TPM",
    username="Username",
    password_ref="Saved password",
    packages="Additional packages",
    baseline_snapshot="Take a baseline snapshot",
    autostart="Start with the host",
    timezone="Time zone",
)
OPTIONS = {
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
        ["host", "name", "distribution", "version", "media", "sha256"],
        ["description"],
    ),
    (
        "Resources",
        ["cores", "memory_mib", "disk_gib", "pool", "network_type", "network"],
        [
            "sockets",
            "threads",
            "cpu",
            "format",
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
        ["timezone", "locale", "keyboard", "packages", "baseline_snapshot"],
    ),
    ("Review", [], []),
]


def credentials(parent, ref="keyring://rtd/guest"):
    response = form(
        parent,
        "Save Guest Password",
        [
            ("Credential name", ref.split("/")[-1]),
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


class Wizard(Gtk.Dialog):
    def __init__(self, parent, host, initial=None, rerun_target=None):
        super().__init__(
            title="Run Scripts Again" if rerun_target else "New Virtual Machine",
            transient_for=parent,
            modal=True,
        )
        self.get_style_context().add_class("rtd")
        self.parent_window = parent
        self.rerun = rerun_target
        self.set_default_size(710, 520)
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
                for key in keys:
                    self.field(group, key)
                if i == 0:
                    self.qualification = detail("")
                    self.media_buttons = pack(
                        box(),
                        button("Choose ISO…", self.local_iso),
                        button("Target Cache…", self.cached),
                    )
                    pack(
                        page,
                        self.qualification,
                        self.media_buttons,
                    )
                if i == 1:
                    self.capacity = detail("")
                    pack(page, self.capacity)
                if i == 2:
                    pack(
                        group,
                        button("Set Password…", self.password),
                        detail(
                            "Passwords stay in the system keyring. Profiles contain only the saved name."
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
                    self.list = detail("")
                    pack(
                        more,
                        detail(
                            "Separate package names with spaces. Custom packages and localization require Ubuntu, Debian or Fedora."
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
        self.fields["distribution"].connect("changed", self.recommend)
        self.fields["host"].connect("changed", lambda *_: self.resources(True))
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
        suggested = "ubuntu-dev"
        suffix = 2
        while suggested in used:
            suggested = f"ubuntu-dev-{suffix}"
            suffix += 1
        self.apply_profile(
            initial
            or profile.Profile(
                schema_version=1,
                host=host,
                name=suggested,
                password_ref="keyring://rtd/guest",
            ),
            fresh=initial is None,
        )
        self.show_all()
        self.go(0)
        if self.rerun:
            self.go(3)
        elif initial:
            self.advance_to_review()

    def field(self, group, key):
        spec = self.schema[key]
        title = LABELS.get(key, key.capitalize())
        if key == "host":
            w = combo(list(self.parent_window.hosts))
        elif key in ("pool", "network", "password_ref"):
            w = Gtk.ComboBoxText.new_with_entry()
            w.get_child().get_accessible().set_name(title)
            if key == "password_ref":
                for credential in store.get("credentials", []):
                    w.append_text(credential)
        elif "enum" in spec:
            w = Gtk.ComboBoxText()
            for item in spec["enum"]:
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
                label="Download and verify the official installer"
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
        if key == "media" and self.automatic.get_active():
            return "official"
        w = self.fields[key]
        if isinstance(w, Gtk.ComboBoxText) and not w.get_has_entry():
            return w.get_active_id()
        return read(w)

    def set_value(self, key, value):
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
        if self.loading:
            return
        self.dirty.add(key)
        self.errors[key].hide()
        w.get_accessible().set_description("")
        w.get_style_context().remove_class("error")
        self.update_summary()

    def update_summary(self):
        val = self.value
        self.overview.set_text(
            f"{val('host')}   /   {val('name')}     ·     {val('cores') * val('sockets') * val('threads')} vCPU     ·     {val('memory_mib') / 1024:g} GiB memory     ·     {val('disk_gib')} GiB disk"
        )
        tested = (val("distribution"), val("version")) in TESTED and val(
            "media"
        ) == "official"
        self.qualification.set_text(
            "Tested installer family: Ubuntu Server 24.04.5 and Debian 13.8.0 on x86-64. Official downloads are verified; newer point releases may differ."
            if tested
            else "Experimental combination. For custom media, provide a trusted SHA-256 checksum."
        )
        custom = not self.automatic.get_active()
        self.media_buttons.set_visible(custom)
        self.rows["media"].set_visible(custom)
        self.rows["sha256"].set_visible(custom)
        self.rows["network"].set_visible(val("network_type") != "user")

    def resources(self, reset):
        if self.loading:
            return
        self.loading = True
        try:
            host = self.value("host")
            data = self.parent_window.info.get(host)
            data = data if isinstance(data, dict) else {}
            for key, collection in [("pool", "pools"), ("network", "networks")]:
                w = self.fields[key]
                before = self.value(key)
                choices = [x["name"] for x in data.get(collection, []) if x["active"]]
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
                self.set_value(key, before)
            self.capacity.set_text(
                "User networking provides outbound access without a host bridge."
                if self.value("network_type") == "user"
                else "Choose an active network or enter an existing host bridge. Only active storage pools are listed."
            )
        finally:
            self.loading = False
        self.update_summary()

    def recommend(self, w):
        if self.loading:
            return
        system = self.value("distribution")
        win = system == "windows"
        defaults = dict(
            version=VERSIONS[system],
            firmware="secure" if win else "bios",
            tpm=win,
            bus="sata" if win else "virtio",
            nic="e1000e" if win else "virtio",
            disk_gib=80 if win else 40,
            memory_mib=8192 if win else 4096,
            media="official" if system in ("ubuntu", "debian") else "",
        )
        self.loading = True
        try:
            for k, v in defaults.items():
                if k not in self.dirty:
                    self.set_value(k, v)
        finally:
            self.loading = False
        self.update_summary()

    def apply_profile(self, p, fresh=False):
        if p.host not in self.parent_window.hosts:
            raise ValueError("Add the target host before opening this profile.")
        self.loading = True
        for key in self.fields:
            value = getattr(p, key)
            if key == "packages":
                value = " ".join(value)
            if key == "password_ref":
                value = value.split("/")[-1]
            self.set_value(key, value)
        self.dirty = set() if fresh else set(self.fields)
        if not fresh and p.version == VERSIONS[p.distribution]:
            self.dirty.discard("version")
        self.jobs = list(p.post_install)
        self.show_jobs()
        self.loading = False
        self.resources(fresh)

    def password(self):
        try:
            ref = credentials(self, self.value("password_ref"))
            if ref:
                self.set_value("password_ref", ref.split("/")[-1])
                self.problem.hide()
        except Exception as e:
            self.invalid("password_ref", str(e))

    def show_jobs(self):
        self.list.set_text(
            "\n".join(
                f"{i + 1}. {job.type}  ·  {job.source}"
                for i, job in enumerate(self.jobs)
            )
            or "No scripts selected"
        )

    def remove_last(self):
        if self.jobs:
            self.jobs.pop()
        self.show_jobs()

    def script(self):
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
        host = read(self.fields["host"])

        def loaded(rows):
            if not self.get_visible() or read(self.fields["host"]) != host:
                return
            if not rows:
                return message(self, "No managed images on this host")
            labels = [
                f"{r['distribution'] or 'ISO'} {r['version'] or ''}   ·   {r['size'] / 2**30:.2f} GiB   ·   {r['sha256'][:16]}"
                for r in rows
            ]
            choice = form(self, "Cached installation media", [("ISO", labels)])
            if not choice:
                return
            row = rows[labels.index(choice[0])]
            if row["distribution"]:
                self.fields["distribution"].set_active_id(row["distribution"])
                self.fields["version"].set_text(row["version"])
            self.fields["media"].set_text(row["path"])
            self.fields["sha256"].set_text(row["sha256"])

        self.parent_window.async_call(
            lambda: transport.media(store.hosts()[host]), loaded
        )

    def local_iso(self):
        if store.hosts()[read(self.fields["host"])].startswith("qemu+"):
            return message(self, "Enter the path on the remote host or an HTTPS URL.")
        path = choose(self, "Select ISO")
        if path:
            self.fields["media"].set_text(path)

    def draft(self):
        data = {k: self.value(k) for k in self.fields}
        data["packages"] = data["packages"].split()
        data["password_ref"] = "keyring://rtd/" + data["password_ref"]
        if data["network_type"] == "user":
            data["network"] = data["network"] or "default"
        if data["media"] == "official":
            data["sha256"] = ""
        return dict(schema_version=1, post_install=self.jobs, **data)

    def model(self):
        return profile.Profile.model_validate(self.draft())

    def invalid(self, key, reason):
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
        if any(v["name"] == data["name"] for v in info["vms"]):
            self.invalid(
                "name", f"‘{data['name']}’ already exists on {h}. Choose another name."
            )
            return False
        if through >= 1:
            pools = {x["name"]: x for x in info["pools"] if x["active"]}
            if data["pool"] not in pools:
                self.invalid(
                    "pool",
                    f"Choose an active storage pool on {h}, or activate one in Storage Pools.",
                )
                return False
            if pools[data["pool"]]["free"] < data["disk_gib"] * 2**30:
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
                post_install=self.jobs if through >= 2 else [],
                **partial,
            )
        except ValidationError as exc:
            err = exc.errors(include_input=False)[0]
            text = err["msg"].removeprefix("Value error, ")
            key = next(iter(err["loc"]), None)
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
        self.tabs.set_current_page(index)
        self.step_label.set_text(
            f"Step {index + 1} of 4" if not self.rerun else "Existing machine"
        )
        self.back.set_visible(index > 0 and not self.rerun)
        self.forward.set_label(
            ("Run Scripts Again" if self.rerun else "Create Virtual Machine")
            if index == 3
            else "Next"
        )
        self.problem.hide()
        self.update_summary()
        if index == 3:
            self.review()

    def advance_to_review(self):
        if self.validate(2):
            self.go(3)

    def review(self):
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
                f"{p.username} · saved password: {p.password_ref.split('/')[-1]}\n{p.timezone} · {p.locale} · {len(p.packages)} extra packages\nBaseline snapshot: "
                + ("Yes" if p.baseline_snapshot else "No"),
            ),
        ]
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
        if self.jobs:
            pack(
                self.review_area,
                card(
                    label("Run as guest administrator", "heading"),
                    detail(self.list.get_text()),
                ),
            )
        if not self.rerun:
            self.preview.get_buffer().set_text(
                profile.dump(p)
                + "\n"
                + (
                    providers.RENDERERS[p.distribution](p)
                    if p.distribution in providers.RENDERERS
                    else "Target libosinfo creates the answer file."
                )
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
        self.review_area.show_all()

    def edit_yaml(self):
        data = document(self, "Edit Profile", profile.dump(self.model()), True)
        if data is not None:
            try:
                self.apply_profile(profile.parse(data))
                self.advance_to_review()
            except Exception as exc:
                message(self, exc)

    def save_profile(self):
        p = self.model()
        r = form(self, "Save Profile", [("Profile name", p.name)], "Save")
        if not r:
            return
        try:
            dest = store.PROFILES / (services.valid(r[0]) + ".yaml")
            if dest.is_symlink():
                raise ValueError("Choose another profile name.")
            if not dest.exists() or confirm(
                self, "Replace saved profile?", dest.name, "Replace"
            ):
                dest.write_text(profile.dump(p))
                self.problem.set_text("Profile saved: " + dest.name)
                self.problem.show()
        except Exception as exc:
            message(self, exc)

    def submit(self):
        if self.submitting or not self.forward.get_sensitive():
            return
        if not self.rerun and not self.validate(2):
            return
        p = self.model()
        if self.rerun and not self.jobs:
            raise ValueError("This profile has no guest scripts.")
        jobs = providers.script_jobs(p, store.SCRIPTS, True)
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
        self.submitting = True
        self.set_sensitive(False)

        def done(result):
            self.submitting = False
            self.parent_window.started(result)
            self.response(0)

        def fail(reason):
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
                rerun=bool(self.rerun),
                expected_uuid=self.rerun[1] if self.rerun else None,
            ),
            done,
            fail,
        )

    def present_wizard(self):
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
