#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  test_desktop.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      Use an isolated inventory with all hosts disconnected. Never read a live host.
#:: Value:        Catch regressions in desktop workflows before deployment.
#:: Usage:        Run from the checkout as a normal user, without sudo.
#:: Examples:     .venv/bin/python -m pytest -q tests/test_desktop.py
#:: Dependencies: Workstation test environment, pytest and the dependencies in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""Use an isolated inventory with all hosts disconnected. Never read a live host."""

import os

import pytest

pytestmark = pytest.mark.skipif(
    not (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")),
    reason="GTK display needed",
)


@pytest.fixture(autouse=True)
def isolated_account(tmp_path, monkeypatch):
    # Keep desktop settings in the temporary account.
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))
    monkeypatch.delenv("_OEM_USER_VM_PREFERENCES", raising=False)


def test_editor_and_navigation(tmp_path, monkeypatch):
    # Keep navigation synchronized with the guest being edited.
    from rtd_vw import desktop, store, wizard

    for name, value in [
        ("ROOT", tmp_path),
        ("SCRIPTS", tmp_path / "scripts"),
        ("PROFILES", tmp_path / "profiles"),
    ]:
        monkeypatch.setattr(store, name, value)

    store.put("offline", ["local"])
    monkeypatch.setattr(desktop.Window, "poll", lambda *_: True)
    w = desktop.Window()
    try:
        assert w.pages.get_n_pages() == 1
        assert not w.buttons["off"].get_sensitive()
        dlg = wizard.Wizard(w, "local")
        try:
            dlg.fields["distribution"].set_active_id("windows")
            assert dlg.fields["tpm"].get_active()
            dlg.fields["distribution"].set_active_id("ubuntu")
            assert dlg.model().name == "ubuntu-dev"
            dlg.go(3)
            dlg.review()
            assert "[REDACTED]" in desktop.content(dlg.preview)
        finally:
            dlg.destroy()
        w.save()
    finally:
        w.destroy()


def test_hardware_editor():
    # Exercise offline device changes against a synthetic guest definition.
    from rtd_vw.hardware import Hardware, resize
    from rtd_vw.widgets import Gtk

    parent = Gtk.Window()
    w = Hardware(
        parent,
        "<domain><name>test</name><vcpu>2</vcpu><memory>2097152</memory><os/><devices><interface type='user'/></devices></domain>",
        None,
    )
    try:
        resize(w.root, 4, 4096)
        assert w.root.findtext("memory") == "4096"
        w.reset(w.render())
        assert "4096 MiB" in w.panel.get_children()[1].get_text()
        w.list.select_row(w.list.get_row_at_index(2))
        assert w.root.findtext("vcpu") == "4"
    finally:
        w.destroy()
        parent.destroy()


@pytest.fixture
def workstation(tmp_path, monkeypatch):
    # Create a workstation with disconnected test hosts.
    from rtd_vw import desktop, store

    for attr, path in (
        ("ROOT", tmp_path),
        ("SCRIPTS", tmp_path / "scripts"),
        ("PROFILES", tmp_path / "profiles"),
    ):
        monkeypatch.setattr(store, attr, path)

    monkeypatch.setattr(desktop.Window, "inventory_tick", lambda *_, **kw: False)
    monkeypatch.setattr(desktop.Window, "refresh", lambda *_: False)
    monkeypatch.setattr(desktop.Window, "poll", lambda *_: False)
    monkeypatch.setattr(desktop.services, "guest_services", lambda *_: {"ssh", "rdp"})
    w = desktop.Window()
    w.hosts = {"local": "qemu:///system", "lab": "qemu+ssh://lab/system"}

    for host, state in (("local", "Running"), ("lab", "Stopped")):
        w.info[host] = dict(
            vms=[
                dict(
                    name="ubuntu-dev",
                    uuid=host + "-id",
                    state=state,
                    cpu=2,
                    memory=4096,
                    time_ns=1,
                    sample_ns=1,
                )
            ],
            cpus=4,
            free=8192,
            memory=16384,
            pools=[
                dict(
                    name="images",
                    active=True,
                    autostart=False,
                    free=80 * 2**30,
                    capacity=100 * 2**30,
                )
            ],
            networks=[dict(name="nat", active=True, autostart=True)],
        )

    w.rebuild()
    try:
        yield w
    finally:
        w.destroy()


def test_action_target_tracks_tab_not_focus(workstation, monkeypatch):
    # Check action target tracks tab not focus.
    from rtd_vw import desktop

    w = workstation
    calls = []
    monkeypatch.setattr(
        desktop.services,
        "action",
        lambda h, n, op, value, uuid: calls.append((h, n, op, uuid)),
    )
    monkeypatch.setattr(w, "async_call", lambda fn, done, fail: done(fn()))
    monkeypatch.setattr(desktop, "confirm", lambda *args: True)
    w.tree.row_activated(
        desktop.Gtk.TreePath.new_from_string("1:0"), w.tree.get_column(0)
    )
    assert w.selected == ("local", "local-id")
    assert w.primary.get_label() == "Open Console"
    w.tree.set_cursor(desktop.Gtk.TreePath.new_from_string("2:0"))
    w.buttons["off"].activate()
    assert calls == [("local", "ubuntu-dev", "off", "local-id")]
    w.open_vm("lab", "lab-id")
    assert w.primary.get_label() == "Start"
    assert not w.buttons["off"].get_sensitive()
    w.primary_action()
    assert calls[-1] == ("lab", "ubuntu-dev", "start", "lab-id")
    w.pages.set_current_page(1)
    w.search.set_text("lab")
    w.rebuild()
    assert w.selected == ("local", "local-id")
    assert "Local Computer" in w.header.get_subtitle()
    w.info["local"]["vms"][0]["uuid"] = "replacement"
    w.rebuild()
    assert not w.primary.get_visible()
    w.dispatch("off", w.selected)
    w.tabs[w.selected].close_tab()
    assert w.selected == ("lab", "lab-id")
    w.offline.add("lab")
    w.rebuild()
    w.dispatch("start", w.selected)
    assert len(calls) == 2


def test_setup_draft_and_retry(workstation, monkeypatch):
    # Retain the user’s setup choices across a failed submission.
    from rtd_vw.wizard import Wizard

    w = workstation
    d = Wizard(w, "local")
    try:
        assert d.model().name == "ubuntu-dev-2"
        assert d.model().pool == "images" and d.model().network == "nat"
        d.set_value("name", "ubuntu-dev")
        assert not d.validate(0) and "already exists" in d.errors["name"].get_text()
        d.set_value("name", "dev-2")
        d.set_value("memory_mib", 6144)
        d.set_value("distribution", "debian")
        assert d.model().memory_mib == 6144 and d.model().version == "13"
        d.automatic.set_active(False)
        assert d.rows["sha256"].get_visible() and not d.validate(0)
        d.automatic.set_active(True)
        w.info["local"]["pools"][0]["active"] = False
        assert not d.validate(1) and d.tabs.get_current_page() == 1
        w.info["local"]["pools"][0]["active"] = True
        d.advance_to_review()
        assert d.tabs.get_current_page() == 3
        attempts = []
        monkeypatch.setattr(
            w, "async_call", lambda fn, done, fail: attempts.append(fail)
        )
        d.submit()
        d.submit()
        assert len(attempts) == 1
        attempts[0]("Missing keyring password")
        assert d.get_sensitive() and d.tabs.get_current_page() == 2
        assert d.model().name == "dev-2" and d.model().memory_mib == 6144
    finally:
        d.destroy()


def test_resource_switch_is_host_specific(workstation, monkeypatch):
    # Check resource switch is host specific.
    from rtd_vw.resources import Resources
    from rtd_vw.widgets import Gtk

    def descendants(widget):
        # Walk the widget hierarchy.
        yield widget
        if isinstance(widget, Gtk.Container):

            for child in widget.get_children():
                yield from descendants(child)

    dialog = Resources(workstation, "lab", "Networks")
    try:
        calls = []
        monkeypatch.setattr(
            dialog, "run", lambda *args: calls.append((dialog.host, *args))
        )
        switch = next(w for w in descendants(dialog) if isinstance(w, Gtk.Switch))
        switch.emit("state-set", False)
        assert calls == [("lab", "nat", "autostart", False)]
    finally:
        dialog.destroy()


def test_setup_accepts_once_and_shows_pending_activity(workstation, monkeypatch):
    # Check setup accepts once and shows pending activity.
    from rtd_vw import wizard
    from rtd_vw.widgets import GLib

    accepted = []

    def record(plan, *args, **kwargs):
        # Capture the requested operation.
        accepted.append(plan)
        return {"task": 7}

    def schedule(fn, done, fail):
        # Queue a callback for deterministic execution.
        GLib.idle_add(done, fn())

    w = workstation
    monkeypatch.setattr(wizard.services, "submit", record)
    monkeypatch.setattr(w, "async_call", schedule)
    d = wizard.Wizard(w, "local")
    steps = []

    def advance():
        # Advance the simulated event loop.
        steps.append(d.tabs.get_current_page())
        if len(steps) > 4:
            d.response(0)
            return False
        d.forward.clicked()
        return len(steps) < 4

    GLib.idle_add(advance)
    d.present_wizard()
    assert steps == [0, 1, 2, 3]
    assert len(accepted) == 1 and accepted[0].name == "ubuntu-dev-2"
    assert w.activity.get_visible() and w.pending_task == "7"


def test_closing_or_disconnecting_cancels_console_retries(workstation, monkeypatch):
    # Check closing or disconnecting cancels console retries.
    from rtd_vw import console

    w = workstation
    monkeypatch.setattr(w, "async_call", lambda fn, done, fail: done(fn()))
    monkeypatch.setattr(
        console, "graphics", lambda uri, name, uid: ("spice", uid, (1, 1))
    )

    def interrupted(*args):
        # Simulate interruption of the pending operation.
        raise OSError("test stream interrupted")

    monkeypatch.setattr(console, "stream", interrupted)
    pair = ("local", "local-id")
    w.open_vm(*pair, console_now=True)
    page = w.tabs[pair]
    viewer = page.viewer
    assert viewer.timer
    page.close_tab()
    assert viewer.closed and not viewer.timer
    w.open_vm(*pair, console_now=True)
    page = w.tabs[pair]
    viewer = page.viewer
    assert viewer.timer
    w.connection(False)
    assert viewer.closed and not viewer.timer and page.viewer is None


def test_templates_sizes_and_custom_setup(workstation, monkeypatch, tmp_path):
    # Check templates sizes and custom setup.
    from rtd_vw import defaults, store, wizard

    w = workstation
    store.put(
        "installation",
        dict(
            account=defaults.ACCOUNT | dict(username="alice"),
            commands="echo installed",
            sizes={"M": [3, 5120, 48]},
        ),
    )
    w.info["lab"]["vms"][0]["name"] = "Template_Debian_Server_Lab"
    w.rebuild()
    rows = [row for row in w.tree_signature if row[4] == "lab-id"]
    assert len(rows) == 1 and rows[0][0] == "@templates"
    assert w.vm("lab", "lab-id")["is_template"]
    d = wizard.Wizard(w, "local", template=True)
    try:
        assert d.model().template_role == "server" and d.model().username == "alice"
        assert d.setup_commands() == "echo installed"
        d.size.set_active(1)
        assert [d.value(k) for k in ("cores", "memory_mib", "disk_gib")] == [
            3,
            5120,
            48,
        ]
        d.set_value("distribution", "fedora")
        assert d.model().media == "official" and d.model().disk_gib == 48
        path = tmp_path / "answer.cfg"
        path.write_text("custom setup")
        monkeypatch.setattr(wizard, "choose", lambda *_: str(path))
        d.choose_answer()
        path.write_text("unreviewed")
        assert d.override == "custom setup" and not d.setup_commands()
        d.go(1)
        d.go(2)
        assert d.tabs.get_current_page() == 3
        d.go(2)
        assert d.tabs.get_current_page() == 1
        d.set_value("install_mode", "manual")
        assert d.override is None and d.skip_setup() and not d.model().post_install
    finally:
        d.destroy()


def test_preferences_separate_password_from_global_defaults(workstation, monkeypatch):
    # Check preferences separate password from global defaults.
    import keyring
    from rtd_vw import defaults, store
    from rtd_vw.widgets import Gtk

    secrets = {}
    monkeypatch.setattr(keyring, "get_password", lambda *_: None)
    monkeypatch.setattr(
        keyring,
        "set_password",
        lambda service, ref, value: secrets.update({ref: value}),
    )

    def save(dialog):
        # Capture the submitted settings.
        def fill(widget):
            # Populate the form with fixture values.
            name = widget.get_accessible().get_name()
            if isinstance(widget, Gtk.Entry):
                if name in ("New password", "Confirm password"):
                    widget.set_text("temporary-test-secret")
                if name == "Username":
                    widget.set_text("tester")
                if name == "M vCPUs":
                    widget.set_value(6)
            if isinstance(widget, Gtk.Container):

                for child in widget.get_children():
                    fill(child)

        fill(dialog)
        return 1

    monkeypatch.setattr(Gtk.Dialog, "run", save)
    monkeypatch.setattr(defaults, "message", lambda parent, reason: pytest.fail(reason))
    workstation.preferences()
    prefs = store.get("installation", {})
    assert secrets == {"guest": "temporary-test-secret"}
    assert "temporary-test-secret" not in str(prefs)
    assert prefs["account"]["username"] == "tester" and prefs["sizes"]["M"][0] == 6


def test_offline_help_and_search(workstation, monkeypatch):
    # Find a bundled topic without opening a browser or contacting a server.
    from types import SimpleNamespace
    from rtd_vw.widgets import Gdk, Gtk
    from rtd_vw import help_viewer

    window = workstation
    window.help()
    guide = window.guide
    assert not guide.get_modal()
    assert window.key_pressed(window, SimpleNamespace(keyval=Gdk.KEY_F1, state=0))
    assert window.guide is guide
    assert guide.index.get_selected_row().topic[0] == "Start here"
    link = next(
        w
        for w in guide.page.get_children()
        if isinstance(w, Gtk.Label) and "Make a first test VM" in w.get_text()
    )
    assert link.emit("activate-link", "#build-your-first-lab-from-start-to-finish")
    assert (
        guide.index.get_selected_row().topic[0]
        == "Build your first lab from start to finish"
    )
    guide.search.set_text("attach a data disk")
    assert guide.key_pressed(
        guide, SimpleNamespace(keyval=Gdk.KEY_Home, state=Gdk.ModifierType.CONTROL_MASK)
    )
    assert (
        not guide.search.get_text()
        and guide.index.get_selected_row().topic[0] == "Start here"
    )
    guide.search.set_text("DEPLOY template")
    assert guide.index.get_selected_row().topic[0] == "Deploy a template or clone"
    preview = next(w for w in guide.page.get_children() if isinstance(w, Gtk.Button))
    opened = []
    monkeypatch.setattr(Gtk.Dialog, "run", lambda d: opened.append(d.get_title()))
    preview.clicked()
    assert opened and "Deployment" in opened[0]
    guide.search.set_text("no-such-topic")
    assert not guide.index.get_children()
    assert guide.page.get_children()[0].get_text() == "No matching topics"
    assert guide.key_pressed(guide, SimpleNamespace(keyval=Gdk.KEY_Escape, state=0))
    assert len(guide.index.get_children()) == len(guide.topics)
    assert help_viewer.inline("**A & B** <tag>") == "<b>A &amp; B</b> &lt;tag&gt;"
    assert help_viewer.inline("[A & B](#local)") == '<a href="#local">A &amp; B</a>'
    assert "<a " not in help_viewer.inline("[Outside](https://example.com)")
    guide.destroy()
    assert window.guide is None


def test_preset_switches_and_overrides(workstation, monkeypatch, tmp_path):
    # Distinguish preset defaults from explicit user choices.
    from rtd_vw import presets, wizard

    d = wizard.Wizard(workstation, "local", template=True)
    try:

        for key, item in presets.CATALOG.items():
            d.set_value("preset", key)
            assert d.value("template_role") == item.role
            assert d.value("distribution") == item.distribution
            if d.value("media") != "official":
                d.set_value("media", "/install.iso")
                d.set_value("sha256", "c" * 64)
            assert d.model().preset == key

        d.set_value("preset", "ubuntu-lamp")
        assert d.model().media == "official" and d.model().template_role == "server"
        path = tmp_path / "answer"
        path.write_text("override")
        monkeypatch.setattr(wizard, "choose", lambda *_: str(path))
        d.choose_answer()
        assert not d.model().preset and d.override == "override"
        d.set_value("preset", "ubuntu-kde")
        assert d.override is None
        d.set_value("install_mode", "manual")
        assert not d.model().preset
    finally:
        d.destroy()


def test_manager_recipes_and_custom(workstation, monkeypatch):
    # Present predefined recipes separately from custom template choices.
    from rtd_vw import templates, presets, wizard

    drafts = []
    monkeypatch.setattr(
        wizard.Wizard,
        "present_wizard",
        lambda d: (drafts.append(d.model()), d.destroy()),
    )

    for index, action in [(0, 1), (1, 1), (1, 2)]:
        manager = templates.Manager(workstation)
        manager.tabs.set_current_page(index)
        assert sum(len(t.get_model()) for t in manager.views[:2]) == len(
            presets.CATALOG
        )
        assert not manager.remove.get_sensitive()
        monkeypatch.setattr(manager, "run", lambda: action)
        manager.present_manager()

    assert drafts[0].name == "Template_Ubuntu_Server"
    assert drafts[1].name == "Template_Ubuntu_VDI_GNOME"
    assert drafts[0].preset and drafts[1].preset
    assert drafts[2].install_mode == "manual" and not drafts[2].preset
    assert drafts[2].template_role == "vdi"


def test_manager_targets_stopped_template(workstation, monkeypatch):
    # Check manager targets stopped template.
    from rtd_vw import templates

    w = workstation

    for host in w.hosts:
        w.info[host]["vms"][0]["name"] = "Template_Debian_Server_Print"

    w.rebuild()
    calls = []
    monkeypatch.setattr(w, "dispatch", lambda *args: calls.append(args))
    monkeypatch.setattr(w, "deploy_source", lambda h, vm: calls.append((h, vm["uuid"])))

    for action in (templates.Manager.REMOVE, templates.Manager.DEPLOY):
        manager = templates.Manager(w, installed=True)
        assert not manager.remove.get_sensitive() and not manager.deploy.get_sensitive()
        manager.views[2].get_selection().select_path(1)
        assert manager.remove.get_sensitive() and manager.deploy.get_sensitive()
        monkeypatch.setattr(manager, "run", lambda: action)
        manager.present_manager()

    assert calls == [("undefine", ("lab", "lab-id")), ("lab", "lab-id")]


def test_deployment_console_follows_only_its_guest(workstation, monkeypatch):
    # Check deployment console follows only its guest.
    from rtd_vw import store
    from rtd_vw.widgets import content

    w = workstation
    opened = []
    monkeypatch.setattr(
        w, "open_vm", lambda h, uid, console_now: opened.append((h, uid, console_now))
    )
    i = store.start("local", "Deploy ubuntu-dev", "a" * 32, vm_uuid="new-id")
    w.started({"task": i})
    dialog = w.install_progress
    assert dialog.follow.get_active() and not dialog.open_button.get_sensitive()
    store.finish(i, "running", "Preparing media\nInstalling")
    dialog.update(store.tasks(i)[0])
    assert content(dialog.log).endswith("Installing")
    assert not opened  # A running VM with the same name is not the new guest.
    vm = w.info["local"]["vms"][0]
    vm["uuid"] = "new-id"
    dialog.update()
    assert w.install_progress is None
    assert opened == [("local", "new-id", True)]
    w.logs(i)
    assert w.install_progress.open_button.get_sensitive()
    w.install_progress.open_button.clicked()
    assert len(opened) == 2 and w.install_progress is None


def test_background_and_legacy_install_console(workstation, monkeypatch):
    # Check background and legacy install console.
    from rtd_vw import store

    w = workstation
    opened = []
    monkeypatch.setattr(w, "open_vm", lambda *a, **k: opened.append(a))
    i = store.start("local", "Deploy ubuntu-dev", "b" * 32, vm_uuid="new-id")
    w.started({"task": i})
    w.install_progress.background.clicked()
    assert not w.install_progress and not opened
    legacy = store.start("local", "Deploy ubuntu-dev", "c" * 32)
    w.logs(legacy)
    dialog = w.install_progress
    assert not dialog.follow.get_active() and dialog.open_button.get_sensitive()
    w.offline.add("local")
    dialog.update()
    assert not dialog.open_button.get_sensitive()
    w.offline.clear()
    w.hosts["local"] = "qemu:///session"
    dialog.update()
    assert not dialog.open_button.get_sensitive()
    dialog.background.clicked()
    assert not opened


def test_debian_template_progress_enters_console_tab(workstation, monkeypatch):
    # Check Debian template progress enters console tab.
    from rtd_vw import console, store

    w = workstation
    name = "Template_Debian_VDI_Cinnamon"
    vm = w.info["lab"]["vms"][0]
    vm.update(name=name, template_role="vdi", template_stage="building")
    w.rebuild()
    connections = []
    monkeypatch.setattr(store, "hosts", lambda: w.hosts)
    monkeypatch.setattr(console, "graphics", lambda *args: connections.append(args))
    monkeypatch.setattr(w, "async_call", lambda fn, *_: fn())
    i = store.start("lab", "Deploy " + name, "d" * 32, vm_uuid="lab-id")
    w.started({"task": i})
    assert not connections
    vm["state"] = "Running"
    w.install_progress.update()
    assert w.tabs[("lab", "lab-id")].view.get_visible_child_name() == "Console"
    assert connections == [(w.hosts["lab"], name, "lab-id")]


def test_latest_release_and_separate_storage_defaults(workstation):
    # Check latest release and separate storage defaults.
    from rtd_vw import store, wizard

    w = workstation
    w.releases = {"ubuntu": ["26.10", "26.04"], "debian": ["13"]}
    w.info["local"]["pools"].append(dict(name="home", active=True, free=100 * 2**30))
    store.put("pool:qemu:///system:templates", "home")
    d = wizard.Wizard(w, "local")
    try:
        assert d.value("version") == "26.10" and d.value("pool") == "images"
        d.set_value("version", "26.04")
        d.update_versions("ubuntu")
        assert d.value("version") == "26.04"
        d.set_value("template_role", "vdi")
        assert d.value("pool") == "home"
        d.set_value("host", "lab")
        assert d.value("pool") == "images"
        d.set_value("distribution", "debian")
        assert d.value("version") == "13"
    finally:
        d.destroy()


def test_media_manager_picker(workstation, monkeypatch):
    # Return the chosen host image to the requesting dialog.
    from rtd_vw import media, wizard, transport

    w = workstation
    w.host_labels["lab"] = "Isis (test)"
    monkeypatch.setattr(w, "async_call", lambda fn, done, fail: done(fn()))
    monkeypatch.setattr(
        transport,
        "media",
        lambda uri: [
            dict(
                path="/var/lib/libvirt/boot/test.iso",
                size=5000,
                distribution=None,
                version=None,
            )
        ],
    )
    monkeypatch.setattr(transport, "target_call", lambda *args: "a" * 64)
    d = wizard.Wizard(w, "lab")
    try:
        d.automatic.set_active(False)
        m = media.Manager(w, d)
        assert not m.host.get_sensitive() and m.host.get_active_id() == "lab"
        assert m.host.get_active_text() == "Isis (test)"
        assert "on Isis (test)" in m.status.get_text()
        m.tree.get_selection().select_path(0)
        m.use.clicked()
        assert d.value("media") == "/var/lib/libvirt/boot/test.iso"
        assert d.value("sha256") == "a" * 64
    finally:
        d.destroy()


def test_machine_switcher_without_workspace_tabs(workstation):
    # Check machine switcher without workspace tabs.
    from rtd_vw import desktop

    w = workstation
    w.open_vm("local", "local-id")
    w.open_vm("lab", "lab-id")
    assert not w.pages.get_show_tabs()
    page = w.tabs[w.selected]
    (switch,) = (
        c for c in page.get_children() if isinstance(c, desktop.Gtk.StackSwitcher)
    )
    assert switch.get_visible() and switch.get_stack() == page.view
    controls = {b.get_child().get_text(): b for b in switch.get_children()}
    assert list(controls) == ["Overview", "Console", "Snapshots"]
    controls["Console"].clicked()
    assert page.view.get_visible_child_name() == "Console"
    controls["Overview"].clicked()
    assert page.view.get_visible_child_name() == "Overview"

    def select(title):
        # Choose a fixture entry.
        menu = w.views.get_popup()
        menu.show()
        items = {item.get_label(): item for item in menu.get_children()}
        menu.hide()
        items[title].activate()

    select("Console")
    assert page.view.get_visible_child_name() == "Console"
    select("Overview")
    assert page.view.get_visible_child_name() == "Overview"
    select("ubuntu-dev · Local Computer")
    assert w.selected == ("local", "local-id")
    select("Close View")
    assert w.selected == ("lab", "lab-id")
    select("All Hosts")
    assert w.pages.get_current_page() == 0 and w.host == "lab"


def test_local_host_preferences(workstation, monkeypatch, tmp_path):
    # Store the selected defaults for the local host.
    from rtd_vw import defaults, resources, store, wizard
    from rtd_vw.widgets import Gtk

    w = workstation
    disks = tmp_path / "My VM disks"
    disks.mkdir()
    w.info["local"]["pools"].append(
        dict(
            name="home", active=True, path=str(disks), directory=True, free=100 * 2**30
        )
    )
    resources.set_preferred_pool(w.hosts["local"], True, "images")
    folders = {
        "VM definitions": tmp_path / "My Definitions",
        "Bootable ISOs": tmp_path / "My DVDs",
        "VM disk files (.qcow2)": disks,
    }

    def change(dialog):
        # Simulate a user edit.
        tabs = dialog.get_content_area().get_children()[0]
        area = next(
            page
            for page in tabs.get_children()
            if tabs.get_tab_label_text(page) == "Local VM Host"
        )

        def fill(widget):
            # Populate the selected controls.
            name = widget.get_accessible().get_name()
            if isinstance(widget, Gtk.Entry) and name in folders:
                widget.set_text(str(folders[name]))
            if isinstance(widget, Gtk.ComboBoxText):
                assert name == "Default network"
                assert widget.set_active_id("user")
            if isinstance(widget, Gtk.Container):

                for child in widget.get_children():
                    fill(child)

        fill(area)
        return response

    monkeypatch.setattr(Gtk.Dialog, "run", change)
    monkeypatch.setattr(defaults, "message", lambda parent, reason: pytest.fail(reason))
    response = 0
    w.preferences()
    assert not store.get("local-paths") and not folders["VM definitions"].exists()
    response = 1
    w.preferences()
    assert store.profiles() == folders["VM definitions"]
    assert store.local_paths()["iso"] == str(folders["Bootable ISOs"])
    assert all(f.is_dir() for f in folders.values())
    assert resources.preferred_pool(w.hosts["local"], True) == "images"
    draft = wizard.Wizard(w, "local")
    try:
        assert draft.value("pool") == "home"
        assert draft.value("network_type") == "user"
        monkeypatch.setattr(wizard, "form", lambda *_: ["new-machine"])
        draft.save_profile()
        assert (store.profiles() / "new-machine.yaml").is_file()
        draft.set_value("host", "lab")
        assert (
            draft.value("pool") == "images" and draft.value("network_type") == "network"
        )
    finally:
        draft.destroy()


def test_browse_qcow_folder(workstation, monkeypatch, tmp_path):
    # Exercise the disk directory chooser without provisioning storage.
    from pathlib import Path

    from rtd_vw import defaults, resources, services, target, wizard
    from rtd_vw.widgets import Gtk, GLib

    w = workstation
    path = str(tmp_path / "QCOW disks")
    pool = dict(
        name="rtd-disks-123", path=path, active=True, directory=True, free=100 * 2**30
    )
    items = w.info["local"]["pools"]
    items[0]["path"] = "/var/lib/libvirt/images"
    items.insert(
        0,
        dict(
            name="nvram",
            active=True,
            directory=True,
            path="/var/lib/libvirt/qemu/nvram",
        ),
    )
    calls = []
    monkeypatch.setattr(defaults, "choose_folder", lambda *_: path)
    monkeypatch.setattr(defaults, "confirm", lambda *_: True)
    monkeypatch.setattr(
        target,
        "local_disk_pool",
        lambda uri, folder: calls.append((uri, folder)) or pool["name"],
    )
    monkeypatch.setattr(services, "inventory", lambda uri: dict(pools=items + [pool]))
    monkeypatch.setattr(defaults, "message", lambda parent, reason: pytest.fail(reason))

    def descendants(widget):
        # Enumerate descendant widgets.
        yield widget
        if isinstance(widget, Gtk.Container):

            for child in widget.get_children():
                yield from descendants(child)

    def browse():
        # Simulate the chooser interaction.
        dialog = next(
            win
            for win in Gtk.Window.list_toplevels()
            if win.get_title() == "Preferences"
        )
        widgets = {
            child.get_accessible().get_name(): child for child in descendants(dialog)
        }
        entry = widgets["VM disk files (.qcow2)"]
        calls.append(entry.get_text())
        widgets["Browse VM disk files (.qcow2)"].clicked()
        calls.append(entry.get_text())
        calls.append(Path(path).exists())
        dialog.response(1)
        return False

    GLib.idle_add(browse)
    w.preferences()
    assert calls == ["/var/lib/libvirt/images", path, False, (w.hosts["local"], path)]
    assert Path(path).is_dir()
    assert resources.preferred_pool(w.hosts["local"], False) == pool["name"]
    draft = wizard.Wizard(w, "local")
    try:
        assert draft.value("pool") == pool["name"]
        assert "nvram" not in [row[0] for row in draft.fields["pool"].get_model()]
    finally:
        draft.destroy()


def test_host_graphs_and_visibility(workstation, monkeypatch):
    # Update host metrics only when the relevant view is visible.
    from rtd_vw import metrics

    w = workstation
    running = set()
    monkeypatch.setattr(metrics.HostMonitor, "tick", lambda m: running.add(m.uri))
    monkeypatch.setattr(metrics.HostMonitor, "stop", lambda m: running.discard(m.uri))

    for data in w.info.values():
        data["disk_path"] = "/var/lib/libvirt/images"

    w.dashboard()
    assert running == set(w.hosts.values())
    monitor = w.monitors["local"]
    gib = 2**30

    for i in range(40):
        monitor.sample([i * 3, i * 10], [4 * gib, 16 * gib], [5 * gib, 10 * gib])

    assert [v for v, _ in monitor.values] == [0.3, 0.25, 0.5]
    assert all(len(series) == 31 for series in monitor.history)
    assert monitor.widgets[0][0].get_text() == "30%"
    w.show_host("local")
    assert running == {w.hosts["local"]}
    assert w.monitors["local"] is monitor
    monitor.sample([0, 0], None, None)
    assert all(pair[0] is None for pair in monitor.values)
    w.open_vm("local", "local-id")
    assert not running
    w.show_host("local")
    assert running == {w.hosts["local"]}
    w.info["local"]["disk_path"] = "/home/alex/Virtual Machines"
    w.dashboard()
    assert w.monitors["local"] is not monitor
    assert w.monitors["local"].path == "/home/alex/Virtual Machines"
    w.info.pop("local")
    w.dashboard()
    assert not running


def test_host_stream_receives_and_stops(tmp_path):
    # Receive a host sample and release the stream when the view closes.
    from rtd_vw import metrics
    from rtd_vw.widgets import GLib

    monitor = metrics.HostMonitor("qemu:///session", str(tmp_path))
    panel = monitor.panel(2)
    loop = GLib.MainLoop()

    def check():
        # Check the current interface state.
        if len(monitor.history[0]) >= 2:
            loop.quit()
            return False
        return True

    monitor.tick()
    process = monitor.process
    timer = GLib.timeout_add(50, check)
    deadline = GLib.timeout_add_seconds(6, loop.quit)
    try:
        loop.run()
        assert monitor.process is process and process is not None
        assert all(value is not None and 0 <= value <= 1 for value, _ in monitor.values)
        monitor.failed()
        monitor.tick()
        assert not monitor.process
        assert all(value is None for value, _ in monitor.values)
    finally:
        monitor.stop()
        panel.destroy()

        for source in (timer, deadline):
            if loop.get_context().find_source_by_id(source):
                GLib.source_remove(source)


def test_template_copy_requests_real_clone(workstation, monkeypatch):
    # Check template copy requests real clone.
    from rtd_vw import desktop, store

    w = workstation
    w.info["lab"]["pools"][0].update(directory=True, path="/vm/images")
    calls = []
    monkeypatch.setattr(
        desktop, "form", lambda *args: ["template-Test", "images · /vm/images"]
    )
    monkeypatch.setattr(w, "async_call", lambda work, done, fail: done(work()))
    monkeypatch.setattr(
        desktop.services, "action", lambda *args, **kw: calls.append((args, kw))
    )
    w.dispatch("template-copy", ("lab", "lab-id"))
    assert calls == [
        (
            ("lab", "ubuntu-dev", "template-copy", ("Template_Test", "images")),
            {"uuid": "lab-id"},
        )
    ]
    assert not store.get("templates", [])
    assert not w.vm("lab", "lab-id")["is_template"]


def test_fix_legacy_template_name(workstation, monkeypatch):
    # Normalize an older template label before creating a new definition.
    from rtd_vw import templates, services

    w = workstation
    vm = w.info["lab"]["vms"][0]
    vm["name"] = "Template_Fedora_VDI"
    vm.update(
        services.attributes(
            "<domain><title>RTD:vdi:fedora:ready</title></domain>", vm["name"]
        )
    )
    w.rebuild()
    manager = templates.Manager(w, installed=True)
    assert manager.repair.get_visible() and manager.repair.get_sensitive()
    calls = []
    monkeypatch.setattr(w, "dispatch", lambda *args: calls.append(args))
    monkeypatch.setattr(manager, "run", lambda: manager.REPAIR)
    manager.present_manager()
    assert calls == [("repair-title", ("lab", "lab-id"))]


def test_edit_offline_connection_and_reconnect(workstation, monkeypatch):
    # Check edit offline connection and reconnect.
    from rtd_vw import desktop, store
    from rtd_vw.widgets import Gtk

    w = workstation
    original = w.hosts["lab"] = "qemu+ssh://alex@OldLab:2222/system"
    store.add("lab", original)
    info = w.info.pop("lab")
    w.offline.add("lab")
    w.show_host("lab")

    def children(widget):
        # Collect child widgets.
        yield widget
        if isinstance(widget, Gtk.Container):

            for child in widget.get_children():
                yield from children(child)

    edit = next(
        c
        for c in children(w.home)
        if isinstance(c, Gtk.Button) and c.get_label() == "Edit Connection…"
    )
    edit.clicked()
    d = next(
        c
        for c in Gtk.Window.list_toplevels()
        if isinstance(c, desktop.ConnectionEditor)
    )
    assert d.address.get_text() == "OldLab" and d.user.get_text() == "alex"
    assert d.port.get_text() == "2222"
    d.address.set_text("192.0.2.34")
    d.scope.set_active_id("session")
    d.port.set_text("99999")
    d.response(d.OFFLINE)
    assert d.get_visible() and "65535" in d.status.get_text()
    d.port.set_text("")
    monkeypatch.setattr(w, "async_call", lambda work, done, fail: fail("Offline"))
    d.response(d.CONNECT)
    assert "Offline" in d.status.get_text() and store.hosts()["lab"] == original
    d.response(d.OFFLINE)
    assert not d.get_visible() and "lab" in w.offline and "lab" not in w.info
    assert store.hosts()["lab"] == "qemu+ssh://alex@192.0.2.34/session"
    d = desktop.ConnectionEditor(w, "lab")
    d.address.set_text("lab.example")
    d.user.set_text("")
    monkeypatch.setattr(w, "host_inventory", lambda uri: info)
    monkeypatch.setattr(w, "async_call", lambda work, done, fail: done(work()))
    d.response(d.CONNECT)
    assert store.hosts()["lab"] == "qemu+ssh://lab.example/session"
    assert "lab" not in w.offline and w.info["lab"] is info
    assert w.host_view == "lab"


def test_cancel_connection_test_and_close_stale_views(workstation, monkeypatch):
    # Check cancel connection test and close stale views.
    from rtd_vw import desktop, store
    from rtd_vw.widgets import Gtk

    w = workstation
    original = w.hosts["lab"]
    store.add("lab", original)
    w.open_vm("lab", "lab-id")
    pending = []
    monkeypatch.setattr(w, "async_call", lambda work, done, fail: pending.append(done))
    d = desktop.ConnectionEditor(w, "lab")
    d.address.set_text("newhost")
    d.response(d.CONNECT)
    d.response(Gtk.ResponseType.CANCEL)
    pending[0](w.info["lab"])
    assert store.hosts()["lab"] == original
    d = desktop.ConnectionEditor(w, "lab")
    d.address.set_text("newhost")
    monkeypatch.setattr(desktop, "confirm", lambda *_: False)
    d.response(d.OFFLINE)
    assert d.get_visible() and ("lab", "lab-id") in w.tabs
    monkeypatch.setattr(desktop, "confirm", lambda *_: True)
    d.response(d.OFFLINE)
    assert ("lab", "lab-id") not in w.tabs and "lab" not in w.info
    assert store.hosts()["lab"] == "qemu+ssh://newhost/system"


def test_scope_edit_ignores_old_inventory(tmp_path, monkeypatch):
    # Check scope edit ignores old inventory.
    from rtd_vw import desktop, store

    monkeypatch.setattr(store, "ROOT", tmp_path)
    monkeypatch.setattr(store, "SCRIPTS", tmp_path / "scripts")
    monkeypatch.setattr(store, "PROFILES", tmp_path / "profiles")
    callbacks = []
    monkeypatch.setattr(desktop.Window, "poll", lambda *_: False)
    monkeypatch.setattr(
        desktop.Window,
        "async_call",
        lambda self, work, done, fail: callbacks.append(done),
    )
    w = desktop.Window()
    try:
        old_inventory = callbacks.pop()
        d = desktop.ConnectionEditor(w, "local")
        assert d.address is None
        d.scope.set_active_id("session")
        d.response(d.CONNECT)
        session = dict(vms=[], cpus=4, free=4096, memory=8192, pools=[], networks=[])
        callbacks.pop()(session)
        old_inventory("Old system connection failed")
        assert store.hosts()["local"] == "qemu:///session"
        assert w.info["local"] is session
    finally:
        w.destroy()


@pytest.mark.parametrize("offline", [True, False])
def test_server_name_is_independent_of_connection(workstation, monkeypatch, offline):
    # Check server name is independent of connection.
    from rtd_vw import desktop, store

    w = workstation
    uri = w.hosts["lab"]
    store.add("lab", uri)
    if offline:
        w.offline.add("lab")
        w.info.pop("lab")
        store.put("offline", ["lab"])
    else:
        w.open_vm("lab", "lab-id")
    w.show_host("lab")
    monkeypatch.setattr(
        w, "async_call", lambda *_: pytest.fail("Unexpected connection")
    )
    d = desktop.ConnectionEditor(w, "lab")
    assert d.server_name.get_text() == "lab"

    for invalid in ("   ", "Local Computer"):
        d.server_name.set_text(invalid)
        d.response(d.OFFLINE)
        assert d.get_visible() and d.status.get_visible()

    d.server_name.set_text("isis")
    assert d.save_button.get_label() == "Save Name"
    d.save_button.clicked()
    assert not d.get_visible()
    assert w.header.get_title() == "isis"
    assert any(
        row[0].startswith("isis") and row[1] == "lab" for row in w.tree.get_model()
    )
    assert store.host_labels()["lab"] == "isis"
    assert store.hosts()["lab"] == uri
    assert ("lab" in w.offline) == offline
    assert ("lab" in store.get("offline", [])) == offline
    assert (("lab", "lab-id") in w.tabs) != offline
    d = desktop.ConnectionEditor(w, "lab")
    assert d.server_name.get_text() == "isis" and d.address.get_text() == "lab"
    d.destroy()


def test_repeated_disconnect_releases_viewers_and_controls(workstation, monkeypatch):
    # Check repeated disconnect releases viewers and controls.
    import gc
    import weakref
    from rtd_vw import console

    w = workstation
    monkeypatch.setattr(w, "async_call", lambda work, done, fail: done(work()))
    monkeypatch.setattr(
        console, "graphics", lambda uri, name, uid: ("spice", uid, (1,))
    )
    monkeypatch.setattr(
        console, "stream", lambda *_: (_ for _ in ()).throw(OSError("offline"))
    )
    original = w.info["local"]
    retained = []

    for _ in range(100):
        w.info["local"] = original
        w.open_vm("local", "local-id", True)
        page = w.tabs["local", "local-id"]
        retained.append(weakref.ref(page.viewer))
        bar = page.controls["console"].get_parent()
        assert page.ssh_shortcut in bar.get_children()
        assert page.rdp_shortcut in bar.get_children()
        assert len(bar.get_children()) == 6
        w.connection(False)
        assert len(bar.get_children()) == 5
        w.connection(True)

    # Let queued native teardown complete before checking weak references.
    loop = console.GLib.MainLoop()
    console.GLib.idle_add(loop.quit, priority=console.GLib.PRIORITY_LOW + 1)
    loop.run()
    gc.collect()
    assert not any(ref() is not None for ref in retained)


def test_disconnecting_closes_only_selected_host_terminals(workstation, monkeypatch):
    # Check disconnecting closes only selected host terminals.
    from rtd_vw import desktop

    w = workstation
    w.open_vm("local", "local-id")
    page = w.tabs["local", "local-id"]
    page.serial.add(desktop.Gtk.Label(label="serial"))
    terminals = []

    for name in ("local", "lab"):
        term = desktop.Gtk.Box()
        term.ssh_host = name
        term.ssh_title = name
        w.add_workspace(term)
        terminals.append(term)

    w.host = "local"
    monkeypatch.setattr(desktop, "confirm", lambda *_: False)
    w.connection(False)
    assert page.serial.get_children() and "local" not in w.offline
    monkeypatch.setattr(desktop, "confirm", lambda *_: True)
    w.connection(False)
    assert not page.serial.get_children()
    assert w.pages.page_num(terminals[0]) == -1
    assert w.pages.page_num(terminals[1]) >= 0


def test_activity_preserves_unchanged_rows_and_selection(workstation):
    # Check activity preserves unchanged rows and selection.
    w = workstation
    w.tasks = [
        dict(
            id=i,
            started=0,
            updated=1,
            host="local",
            label="sample",
            state="completed",
            detail="ok",
        )
        for i in [3, 2, 1]
    ]
    w.render_activity()
    model = w.log.get_model()
    writes = []

    for signal in ("row-deleted", "row-inserted", "row-changed"):
        model.connect(signal, lambda *_: writes.append(1))

    w.log.get_selection().select_path(1)
    w.render_activity()
    assert not writes
    w.tasks.insert(0, w.tasks[0] | {"id": 4})
    w.tasks.pop()
    w.render_activity()
    assert [row[0] for row in model] == ["4", "3", "2"]
    _, it = w.log.get_selection().get_selected()
    assert model[it][0] == "2"


def test_workspace_discards_late_results_after_disconnect(workstation, monkeypatch):
    # Check workspace discards late results after disconnect.
    from rtd_vw import console
    from rtd_vw.workspace import VMWorkspace

    w = workstation
    pair = ("local", "local-id")
    w.open_vm(*pair)
    page = w.tabs[pair]
    assert isinstance(page, VMWorkspace)
    callbacks = []
    monkeypatch.setattr(w, "async_call", lambda work, done, *_: callbacks.append(done))
    monkeypatch.setattr(
        console,
        "Display",
        lambda *_args, **_kwargs: pytest.fail("Stale display attached"),
    )
    page.open_display()
    page.update_details()
    page.close_console()
    callbacks[0](("spice", pair[1], (1,)))
    callbacks[1](("", [{"name": "stale snapshot"}]))
    assert page.viewer is None and not len(page.snapshots.get_model())
    page.close_tab()
    assert page.disposed and pair not in w.tabs


def test_workspace_disposes_detached_display(workstation, monkeypatch):
    # Check workspace disposes detached display.
    from rtd_vw import console

    w = workstation
    monkeypatch.setattr(w, "async_call", lambda work, done, fail: done(work()))
    monkeypatch.setattr(
        console, "graphics", lambda uri, name, uid: ("spice", uid, (1,))
    )
    monkeypatch.setattr(console.Display, "start", lambda self: None)
    w.open_vm("local", "local-id", True)
    page = w.tabs["local", "local-id"]
    viewer = page.viewer
    page.toggle_detach()
    window = page.detached
    assert window.get_child() is page.console_body
    assert page.console_controls.get_parent() is page.console_body
    page.close_console()
    assert not window.get_visible() and viewer.closed and not page.connected
    assert page.console_controls is None and page.detached is None
    page.open_display()
    assert page.viewer is not viewer and len(page.bar.get_children()) == 6
    page.close_tab()
    assert page.disposed and not page.viewer


def test_classic_preview_cancel_save_and_restore(workstation, monkeypatch):
    # Check classic preview cancel save and restore.
    from rtd_vw import defaults, store
    from rtd_vw.widgets import Gtk

    w = workstation
    settings = Gtk.Settings.get_default()
    original_theme = settings.props.gtk_theme_name
    font = settings.props.gtk_font_name
    w.open_vm("local", "local-id")
    page = w.tabs[("local", "local-id")]
    caption = w.tree.get_column(0).get_cells()[1]
    normal = (caption.props.ypad, w.home.props.margin, page.switch.props.margin)
    answer = 0

    def choose_classic(dialog):
        # Select the classic desktop style.
        tabs = dialog.get_content_area().get_children()[0]
        area = tabs.get_nth_page(-1).get_child().get_child()
        selector = area.get_children()[0].get_children()[-1]
        assert selector.get_accessible().get_name() == "Theme"
        assert selector.get_active_id() == "System"
        assert selector.set_active_id(defaults.CLASSIC_THEME)
        assert w.classic and w.classic_css is not None
        assert settings.props.gtk_theme_name == "Adwaita"
        assert not settings.props.gtk_application_prefer_dark_theme
        assert settings.props.gtk_font_name == font
        assert caption.props.ypad < normal[0]
        assert w.home.props.margin < normal[1]
        assert page.switch.props.margin < normal[2]
        assert w.header.get_subtitle() is None
        assert "Local Computer" in w.header.get_title()
        assert store.get("theme", "System") == "System"
        return answer

    monkeypatch.setattr(Gtk.Dialog, "run", choose_classic)
    monkeypatch.setattr(
        defaults, "message", lambda parent, reason: pytest.fail(str(reason))
    )
    w.preferences()
    assert not w.classic and w.classic_css is None
    assert settings.props.gtk_theme_name == original_theme
    assert "Local Computer" in w.header.get_subtitle()
    assert (caption.props.ypad, w.home.props.margin, page.switch.props.margin) == normal
    assert store.get("theme", "System") == "System"
    answer = 1
    w.preferences()
    assert store.get("theme") == defaults.CLASSIC_THEME
    assert w.classic
    w.theme("Dark")
    assert settings.props.gtk_theme_name == original_theme
    assert settings.props.gtk_application_prefer_dark_theme
    assert not w.classic and w.classic_css is None
    w.theme("Light")
    assert not settings.props.gtk_application_prefer_dark_theme
    w.theme("System")


def test_saved_classic_applies_to_new_workspaces(workstation):
    # Check saved classic applies to new workspaces.
    from rtd_vw import defaults, desktop, store
    from rtd_vw.widgets import Gtk

    workstation.destroy()
    original = Gtk.Settings.get_default().props.gtk_theme_name
    store.put("theme", defaults.CLASSIC_THEME)
    w = desktop.Window()
    try:
        assert w.classic and w.classic_css is not None
        assert w.tree.get_column(0).get_cells()[1].props.ypad == 2
        w.info["local"] = workstation.info["local"]
        w.open_vm("local", "local-id")
        page = w.tabs[("local", "local-id")]
        assert page.snapshots.get_column(0).get_cells()[0].props.ypad == 2
        assert page.switch.props.margin == 0
    finally:
        w.destroy()
    assert Gtk.Settings.get_default().props.gtk_theme_name == original


def test_small_screen_window_size_uses_parent_monitor():
    # Check small screen window size uses parent monitor.
    from unittest.mock import Mock
    from rtd_vw.widgets import fit_window

    dialog = Mock()
    display = dialog.get_display.return_value
    area = display.get_monitor_at_window.return_value.get_workarea.return_value
    area.width, area.height = 800, 600
    fit_window(dialog, 1270, 825)
    dialog.set_default_size.assert_called_once_with(768, 536)
    fit_window(dialog, 530, 400)
    dialog.set_default_size.assert_called_with(530, 400)


def test_cpu_editor_updates_draft_only(workstation):
    # Keep processor changes in the draft until submission.
    from rtd_vw.hardware import Hardware, ProcessorEditor
    from rtd_vw import processors

    xml = """<domain type="kvm"><name>lab</name><vcpu>2</vcpu><memory>4194304</memory><os/>
    <cpu mode="host-passthrough"/><devices/></domain>"""
    host = dict(modes=list(processors.MODES), models=["Haswell-v4"], max_vcpus=8)
    dialog = Hardware(workstation, xml, None, host)
    editor = ProcessorEditor(dialog, dialog.root, host)
    try:
        assert not editor.model_row.get_visible()
        editor.mode.set_active_id("custom")
        assert editor.model_row.get_visible() and editor.draft is None
        editor.model.set_active_id("Haswell-v4")
        editor.topology[2].set_value(2)
        assert editor.draft.findtext("vcpu") == "4"
        assert dialog.root.findtext("vcpu") == "2"
        editor.topology[0].set_value(4)
        assert (
            editor.draft is None
            and not editor.get_widget_for_response(1).get_sensitive()
        )
    finally:
        editor.destroy()
        dialog.destroy()


def test_wizard_cpu_model_changes_with_host(workstation):
    # Check wizard CPU model changes with host.
    from rtd_vw import wizard, processors

    w = workstation

    for host, model in [("local", "Haswell-v4"), ("lab", "EPYC-Rome")]:
        w.info[host]["processor"] = dict(
            modes=list(processors.MODES), models=[model], max_vcpus=8
        )

    dialog = wizard.Wizard(w, "local")
    try:
        dialog.go(1)
        dialog.set_value("cpu", "custom")
        assert dialog.rows["cpu_model"].get_visible()
        assert not dialog.validate(1)
        dialog.set_value("cpu_model", "Haswell-v4")
        assert dialog.validate(1)
        saved = dialog.model()
        assert saved.cpu_model == "Haswell-v4"
        dialog.set_value("host", "lab")
        assert not dialog.validate(1)
        dialog.set_value("cpu_model", "EPYC-Rome")
        assert dialog.validate(1)
        dialog.set_value("cpu", "host-model")
        assert (
            not dialog.rows["cpu_model"].get_visible() and not dialog.model().cpu_model
        )
        dialog.apply_profile(saved)
        assert dialog.model() == saved
    finally:
        dialog.destroy()


def test_windows_template_compatibility_before_submission(workstation, monkeypatch):
    # Check Windows template compatibility before submission.
    from rtd_vw import wizard

    w = workstation
    w.info["local"]["processor"] = dict(
        brand="Intel(R) Core(TM) i5-4460S CPU @ 2.90GHz"
    )
    dialog = wizard.Wizard(w, "local", template=True)
    prompts = []
    monkeypatch.setattr(
        wizard,
        "confirm",
        lambda parent, title, body, *args: prompts.append((title, body)) or False,
    )
    monkeypatch.setattr(
        w, "async_call", lambda *_: pytest.fail("Unexpected submission")
    )
    try:
        dialog.set_value("preset", "windows-11")
        dialog.set_value("media", "/Windows.iso")
        dialog.set_value("sha256", "1" * 64)
        dialog.go(3)
        assert "generation 4" in dialog.processor_summary.get_text()
        dialog.submit()
        assert len(prompts) == 1 and "Windows 11 compatibility" in prompts[0][0]
        assert "generation 4" in prompts[0][1]
    finally:
        dialog.destroy()


def test_windows_template_clone_compatibility_warning(workstation, monkeypatch):
    # Check Windows template clone compatibility warning.
    from rtd_vw import desktop

    w = workstation
    vm = w.info["lab"]["vms"][0]
    vm.update(
        name="Template_Windows11",
        is_template=True,
        processor=dict(
            windows11=True,
            mode="host-passthrough",
            vcpus=4,
            memory=4096,
            tpm2=True,
            secure=True,
        ),
    )
    w.info["lab"]["processor"] = dict(brand="Intel(R) Core(TM) i5-4460S CPU @ 2.90GHz")
    monkeypatch.setattr(
        desktop,
        "form",
        lambda *a, **k: ["new-win", "Unchanged", "Keep source size", "Same as source"],
    )
    prompts = []
    monkeypatch.setattr(
        desktop,
        "confirm",
        lambda parent, title, body, *args: prompts.append(body) or False,
    )

    def review(uri, name, uid, size, host):
        # Capture the review request.
        assert uri == w.hosts["lab"] and uid == "lab-id" and name == vm["name"]
        return desktop.processors.clone_check(host, vm["processor"], size)

    monkeypatch.setattr(desktop.services, "clone_review", review)
    monkeypatch.setattr(w, "async_call", lambda read, done: done(read()))
    w.vm_action("clone", ("lab", "lab-id"))
    assert len(prompts) == 1 and "generation 4" in prompts[0]


def test_guest_ssh_dialog_preserves_manual_edits(workstation, monkeypatch):
    # Check guest SSH dialog preserves manual edits.
    from rtd_vw import ssh_terminal

    w = workstation
    calls = []
    monkeypatch.setattr(w, "async_call", lambda work, done, fail: calls.append(done))
    d = ssh_terminal.GuestLogin(w, ("local", "local-id"), "server")
    assert not d.jump.get_visible()
    d.address.set_text("custom.example")
    calls[0](["192.0.2.1"])
    assert d.address.get_text() == "custom.example"
    assert "differs" in d.hint.get_text()
    d.destroy()
    calls[0](["192.0.2.2"])
    d = ssh_terminal.GuestLogin(w, ("lab", "lab-id"), "server")
    assert d.jump.get_active()
    calls[1](["192.0.2.5", "2001:db8::2"])
    assert d.address.get_text() == "192.0.2.5"
    d.destroy()


def test_guest_ssh_opens_without_display_and_remembers_route(workstation, monkeypatch):
    # Check guest SSH opens without display and remembers route.
    from rtd_vw import console, desktop, ssh_terminal, store

    w = workstation
    pair = ("lab", "lab-id")
    w.open_vm(*pair)
    page = w.tabs[pair]
    assert not page.controls["ssh"].get_sensitive()
    w.vm(*pair)["state"] = "Running"
    page.refresh_vm(w.vm(*pair))
    w.enable()
    monkeypatch.setattr(
        console, "graphics", lambda *_: pytest.fail("Unexpected console")
    )
    monkeypatch.setattr(desktop.services, "guest_addresses", lambda *_: ["192.0.2.4"])
    monkeypatch.setattr(w, "async_call", lambda work, done, fail: done(work()))
    page.cancel_service_check()
    page._check_selected()
    calls = []

    def login(d):
        # Simulate guest login.
        assert d.address.get_text() == "192.0.2.4"
        d.primary.set_active(True)
        d.user.set_text("guest")
        calls.append("login")
        return desktop.Gtk.ResponseType.OK

    monkeypatch.setattr(ssh_terminal.GuestLogin, "run", login)
    spawn = console.terminal

    def terminal(*, argv, started):
        # Record the requested terminal session.
        calls.append(argv)
        return spawn(argv=["/bin/true"], started=started)

    monkeypatch.setattr(console, "terminal", terminal)
    page.controls["ssh"].clicked()
    term = page.ssh_session
    assert w.pages.get_nth_page(w.pages.get_current_page()) is page
    assert page.view.get_visible_child() is term
    assert w.selected == pair
    model, it = w.tree.get_selection().get_selected()
    assert tuple(model[it])[1:] == ("lab", "vm", "lab-id")
    assert not page.connected and not page.connecting
    assert calls[1][-4:] == ["-l", "guest", "--", "192.0.2.4"] and "-J" in calls[1]
    key = ssh_terminal.preference_key(w.hosts["lab"], "lab-id")
    assert store.get(key) == dict(
        primary=True, host="192.0.2.4", jump=True, user="guest", port=""
    )
    w.set_host_label("lab", "New Name")
    w.rebuild()
    assert "New Name" in w.header.get_subtitle()
    term.destroy()
    assert page.ssh_session is None and page.view.get_visible_child_name() == "Overview"
    assert w.primary.get_label() == "Open SSH"
    w.primary_action()
    assert len(calls) == 3 and calls[1] == calls[2]
    assert page.ssh_session is not None
    monkeypatch.setattr(desktop, "confirm", lambda *_: False)
    w.connection(False)
    assert page.ssh_session is not None and "lab" not in w.offline
    monkeypatch.setattr(desktop, "confirm", lambda *_: True)
    w.connection(False)
    assert page.ssh_session is None


def test_ssh_returns_to_same_terminal_across_console_and_hosts(
    workstation, monkeypatch
):
    # Check SSH returns to same terminal across console and hosts.
    from rtd_vw import console, desktop, ssh_terminal

    w = workstation
    pair = ("local", "local-id")
    w.open_vm(*pair)
    page = w.tabs[pair]
    calls = []

    def launch(*, argv, started):
        # Capture the launch without starting an external program.
        calls.append(argv)
        return console.Vte.Terminal()

    monkeypatch.setattr(console, "terminal", launch)
    monkeypatch.setattr(w, "async_call", lambda *_: None)

    def choose(dialog):
        # Choose the fixture entry.
        dialog.destroy()
        return dict(host="192.0.2.1", user="alex", port="", jump=False, primary=True)

    monkeypatch.setattr(ssh_terminal.GuestLogin, "choose", choose)
    w.buttons["ssh"].activate()
    session = page.ssh_session
    terminal = session.term

    def select(name):
        # Set the selected row.
        buttons = {b.get_child().get_text(): b for b in page.switch.get_children()}
        assert list(buttons) == ["Overview", "Console", "SSH", "Snapshots"]
        buttons[name].clicked()

    select("Console")
    assert page.view.get_visible_child_name() == "Console"
    monkeypatch.setattr(desktop, "confirm", lambda *_: False)
    page.close_tab()
    assert not page.disposed and page.ssh_session is session
    assert page.ssh_shortcut.get_label() == "Show SSH"
    page.ssh_shortcut.clicked()
    assert page.view.get_visible_child() is session
    select("Overview")
    assert w.primary.get_label() == "Return to SSH"
    w.primary_action()
    assert page.view.get_visible_child() is session
    select("Console")
    select("SSH")
    select("Console")
    w.open_vm("lab", "lab-id")
    menu = desktop.Gtk.Menu()
    w.populate_views(menu)
    next(
        i
        for i in menu.get_children()
        if i.get_label() == "SSH · ubuntu-dev · Local Computer"
    ).activate()
    assert w.selected == pair and page.view.get_visible_child() is session
    w.show_host(None)
    w.dispatch("ssh", pair)
    assert page.ssh_session.term is terminal and len(calls) == 1
    page.close_tab()
    assert page.ssh_session is None and session.term is None
    assert w.tabs[pair] is page and page.view.get_child_by_name("SSH") is None
    assert page.controls["ssh"].get_label() == "SSH Terminal…"
    assert page.ssh_shortcut.get_label() == "SSH…"


def test_ssh_login_rechecks_vm_and_host(workstation, monkeypatch):
    # Validate both endpoints immediately before launching OpenSSH.
    from rtd_vw import console, ssh_terminal

    w = workstation
    pair = ("local", "local-id")
    w.open_vm(*pair)
    monkeypatch.setattr(w, "async_call", lambda *_: None)
    monkeypatch.setattr(
        console, "terminal", lambda **_: pytest.fail("Unexpected connection")
    )

    def changed(d):
        # Record the control change.
        w.vm(*pair)["state"] = "Stopped"
        d.address.set_text("server")
        return ssh_terminal.Gtk.ResponseType.OK

    monkeypatch.setattr(ssh_terminal.GuestLogin, "run", changed)
    w.buttons["ssh"].activate()
    assert "changed" in w.notice_text


def test_host_ssh_shortcut_targets_the_server(workstation, monkeypatch):
    # Check host SSH shortcut targets the server.
    from rtd_vw import console, transport
    from rtd_vw.widgets import Gtk, GLib

    w = workstation

    def buttons(widget):
        # Collect available action buttons.
        if isinstance(widget, Gtk.Button) and widget.get_label() in (
            "SSH Terminal",
            "Return to SSH",
        ):
            yield widget
        elif isinstance(widget, Gtk.Container):

            for child in widget.get_children():
                yield from buttons(child)

    w.show_host("local")
    assert not list(buttons(w.home))
    w.show_host("lab")
    calls = []
    spawn = console.terminal

    def launch(*, argv, started):
        # Record the requested launch.
        calls.append(argv)
        return spawn(argv=["/bin/sh", "-c", "exit 17"], started=started)

    monkeypatch.setattr(console, "terminal", launch)
    next(buttons(w.home)).clicked()
    page = w.pages.get_nth_page(w.pages.get_current_page())
    assert page.ssh_title == "SSH · lab" and page.ssh_host == "lab"
    assert calls == [transport.ssh(w.hosts["lab"])]
    w.show_host(None)
    w.pages.set_current_page(w.pages.page_num(page))
    model, it = w.tree.get_selection().get_selected()
    assert tuple(model[it])[1:3] == ("lab", "host")
    w.show_host("lab")
    resume = next(buttons(w.home))
    assert resume.get_label() == "Return to SSH"
    resume.clicked()
    assert w.pages.get_nth_page(w.pages.get_current_page()) is page and len(calls) == 1
    loop = GLib.MainLoop()

    def ready(*_):
        # Simulate a ready session.
        if page.retry.get_sensitive():
            loop.quit()

    page.retry.connect("notify::sensitive", ready)
    if not page.retry.get_sensitive():
        timeout = GLib.timeout_add_seconds(4, loop.quit)
        loop.run()
        if page.retry.get_sensitive():
            GLib.source_remove(timeout)
    assert page.retry.get_sensitive() and "17" in page.status.get_text()
    page.retry.clicked()
    assert len(calls) == 2 and len(page.screen.get_children()) == 1
    page.close_tab()
    assert page.term is None


def test_rdp_checks_before_launch_and_rejects_stale_results(workstation, monkeypatch):
    # Check RDP checks before launch and rejects stale results.
    from rtd_vw import rdp, store

    monkeypatch.setattr(rdp, "client_ready", lambda: True)
    w = workstation
    pair = ("lab", "lab-id")
    w.open_vm(*pair)
    page = w.tabs[pair]
    assert (
        not page.controls["rdp"].get_sensitive()
        and not page.rdp_shortcut.get_sensitive()
    )
    w.vm(*pair)["state"] = "Running"
    w.rebuild()
    assert w.buttons["rdp"].get_sensitive() and page.rdp_shortcut.get_sensitive()
    callbacks = []
    monkeypatch.setattr(
        w, "async_call", lambda work, done, fail: callbacks.append((done, fail))
    )
    d = rdp.RemoteDesktop(w, pair, "ubuntu-dev")
    assert not d.accept.get_sensitive()
    callbacks.pop()[0](["192.0.2.4"])
    assert d.pending and not d.accept.get_sensitive() and d.jump.get_active()
    callbacks.pop()[1]("Port closed")
    assert d.status.get_text() == "Port closed" and not d.accept.get_sensitive()
    d.retry.clicked()
    callbacks.pop()[0](None)
    assert d.accept.get_sensitive()
    d.jump.set_active(False)
    assert not d.accept.get_sensitive()
    d.port.set_text("3390")
    d.retry.clicked()
    callbacks.pop()[0](None)
    assert d.accept.get_sensitive()
    d.address.set_text("vm.example")
    assert not d.accept.get_sensitive()
    d.retry.clicked()
    w.hosts["lab"] = "qemu+ssh://changed/system"
    callbacks.pop()[0](None)
    assert not d.accept.get_sensitive() and "changed" in d.status.get_text()
    assert store.get(d.key) is None
    d.destroy()


def test_rdp_dialog_dispatch_no_graphical_console(workstation, monkeypatch):
    # Check RDP dialog dispatch no graphical console.
    from unittest.mock import Mock
    from rtd_vw import rdp, store, console

    monkeypatch.setattr(rdp, "client_ready", lambda: True)
    w = workstation
    pair = ("local", "local-id")
    w.open_vm(*pair)
    page = w.tabs[pair]
    launch = Mock()
    check = Mock()
    monkeypatch.setattr(
        console, "graphics", lambda *_: pytest.fail("Unexpected console")
    )
    monkeypatch.setattr(rdp.services, "guest_addresses", lambda *_: ["192.0.2.8"])
    monkeypatch.setattr(rdp.transport, "connect", lambda _: Mock())
    monkeypatch.setattr(rdp.services, "domain", lambda *_: None)
    monkeypatch.setattr(rdp, "check_port", check)
    monkeypatch.setattr(rdp, "launch", launch)
    monkeypatch.setattr(w, "async_call", lambda work, done, fail: done(work()))

    def choose(dialog):
        # Select the requested fixture.
        assert dialog.accept.get_sensitive() and not dialog.jump.get_visible()
        return rdp.Gtk.ResponseType.OK

    monkeypatch.setattr(rdp.RemoteDesktop, "run", choose)
    page.controls["rdp"].clicked()
    check.assert_called_once_with("qemu:///system", "192.0.2.8", 3389, False)
    launch.assert_called_once_with(w, "qemu:///system", "192.0.2.8", 3389, False)
    assert store.get("rdp:qemu:///system/local-id") == {
        "host": "192.0.2.8",
        "port": 3389,
        "tunnel": False,
    }
    assert not page.connected and not page.connecting


def test_rdp_cancel_drops_late_lookup(workstation, monkeypatch):
    # Ignore address discovery that completes after closing the RDP dialog.
    from rtd_vw import rdp

    w = workstation
    callbacks = []
    monkeypatch.setattr(
        w, "async_call", lambda work, done, fail: callbacks.append(done)
    )
    d = rdp.RemoteDesktop(w, ("local", "local-id"), "ubuntu-dev")
    d.destroy()
    callbacks.pop()(["192.0.2.20"])
    assert not callbacks


def test_rdp_missing_client_offers_install_and_rechecks(workstation, monkeypatch):
    # Check RDP missing client offers install and rechecks.
    from rtd_vw import rdp

    w = workstation
    pending = []
    ready = False

    def install(parent):
        # Capture the requested installation.
        nonlocal ready
        ready = True
        return True

    monkeypatch.setattr(rdp, "client_ready", lambda: ready)
    monkeypatch.setattr(w, "async_call", lambda work, done, fail: pending.append(done))
    d = rdp.RemoteDesktop(w, ("local", "local-id"), "ubuntu-dev")
    pending.pop()(["192.0.2.1"])
    pending.pop()(None)
    assert d.install.get_visible() and not d.accept.get_sensitive()
    monkeypatch.setattr(rdp, "install_client", lambda parent: False)
    d.install.clicked()
    assert not pending and not d.accept.get_sensitive()
    monkeypatch.setattr(rdp, "install_client", install)
    d.install.clicked()
    assert d.pending and not d.accept.get_sensitive()
    pending.pop()(None)
    assert d.accept.get_sensitive() and not d.install.get_visible()
    d.destroy()


def test_rdp_package_prompt_requires_consent(workstation, monkeypatch):
    # Check RDP package prompt requires consent.
    from rtd_vw import rdp

    calls = []
    monkeypatch.setattr(
        rdp.platform, "freedesktop_os_release", lambda: {"ID": "ubuntu"}
    )
    monkeypatch.setattr(rdp.os, "geteuid", lambda: 1000)
    monkeypatch.setattr(rdp.os, "access", lambda path, mode: path == "/usr/bin/pkexec")
    monkeypatch.setattr(rdp, "confirm", lambda *_: False)
    monkeypatch.setattr(rdp.console, "terminal", lambda **kw: calls.append(kw["argv"]))
    assert not rdp.install_client(workstation) and not calls
    monkeypatch.setattr(rdp, "confirm", lambda *_: True)
    monkeypatch.setattr(rdp, "client_ready", lambda: True)

    def terminal(*, argv, started):
        # Simulate an embedded terminal.
        calls.append(argv)
        term = rdp.console.Vte.Terminal()

        def finish():
            # Complete the outstanding operation.
            term.emit("child-exited", 0)
            term.get_toplevel().response(rdp.Gtk.ResponseType.CLOSE)

        rdp.GLib.idle_add(finish)
        return term

    monkeypatch.setattr(rdp.console, "terminal", terminal)
    assert rdp.install_client(workstation)
    assert calls == [
        [
            "/usr/bin/pkexec",
            "/usr/bin/apt-get",
            "install",
            "-y",
            "--no-remove",
            "remmina",
            "remmina-plugin-rdp",
        ]
    ]


def test_guest_address_polling_and_refresh(workstation, monkeypatch):
    # Check guest address polling and refresh.
    from rtd_vw import guest_address, ssh_terminal

    w = workstation
    pending = []
    timers = {}

    def later(seconds, cb):
        # Defer a callback for the test.
        assert seconds == 4
        timers[99] = cb
        return 99

    monkeypatch.setattr(guest_address.GLib, "timeout_add_seconds", later)
    monkeypatch.setattr(
        guest_address.GLib, "source_remove", lambda token: timers.pop(token)
    )
    monkeypatch.setattr(w, "async_call", lambda work, done, fail: pending.append(done))
    d = ssh_terminal.GuestLogin(w, ("local", "local-id"), "ubuntu-dev")
    d.picker.lookup()
    assert len(pending) == 1
    pending.pop()([])
    assert not timers.pop(99)()
    pending.pop()(["192.0.2.1"])
    assert not timers and d.address.get_text() == "192.0.2.1"
    d.picker.refresh.clicked()
    pending.pop()(["192.0.2.2"])
    assert d.address.get_text() == "192.0.2.2" and len(d.picker.combo.get_model()) == 1
    d.address.set_text("custom")
    d.picker.refresh.clicked()
    pending.pop()(["192.0.2.3"])
    assert d.address.get_text() == "custom"
    d.address.set_text("")
    d.picker.refresh.clicked()
    pending.pop()([])
    assert timers
    d.destroy()
    assert not timers


def test_rdp_new_address_rechecks_port_and_preserves_manual_input(
    workstation, monkeypatch
):
    # Check RDP new address rechecks port and preserves manual input.
    from rtd_vw import rdp

    w = workstation
    pending = []
    monkeypatch.setattr(w, "async_call", lambda work, done, fail: pending.append(done))
    monkeypatch.setattr(rdp, "client_ready", lambda: True)
    d = rdp.RemoteDesktop(w, ("local", "local-id"), "ubuntu-dev")
    pending.pop()(["192.0.2.1"])
    pending.pop()(None)
    assert d.accept.get_sensitive()
    d.picker.refresh.clicked()
    pending.pop()(["192.0.2.2"])
    assert d.pending and not d.accept.get_sensitive()
    pending.pop()(None)
    assert d.checked[0] == ("192.0.2.2", 3389, False)
    d.picker.refresh.clicked()
    d.address.set_text("manual.example")
    pending.pop()(["192.0.2.3"])
    assert not pending and not d.accept.get_sensitive()
    assert d.address.get_text() == "manual.example"
    d.destroy()


@pytest.mark.parametrize("available", [set(), {"ssh"}, {"rdp"}, {"ssh", "rdp"}])
def test_sidebar_only_shows_reachable_guest_services(
    workstation, monkeypatch, available
):
    # Check sidebar only shows reachable guest services.
    from rtd_vw import desktop, store, ssh_terminal

    w = workstation
    pair = ("local", "local-id")
    store.put(ssh_terminal.preference_key(w.hosts["local"], pair[1]), {"primary": True})
    checks = []

    def probe(uri, name, uid, ssh, rdp, cancelled):
        # Return the simulated probe result.
        checks.append((name, uid))
        return available.copy()

    monkeypatch.setattr(desktop.services, "guest_services", probe)
    monkeypatch.setattr(w, "async_call", lambda work, done, fail: done(work()))
    w.tree.row_activated(
        desktop.Gtk.TreePath.new_from_string("1:0"), w.tree.get_column(0)
    )
    page = w.tabs[pair]
    assert page.service_timer and not page.remote_actions.get_visible()
    page.cancel_service_check()
    page._check_selected()
    page.show_all()

    for service, shortcut in (("ssh", page.ssh_shortcut), ("rdp", page.rdp_shortcut)):
        assert (
            page.controls[service].get_visible()
            == shortcut.get_visible()
            == (service in available)
        )
        assert w.buttons[
            service
        ].get_sensitive()  # manual configuration remains available

    assert page.remote_actions.get_visible() == bool(available)
    assert w.primary.get_label() == (
        "Open SSH" if "ssh" in available else "Open Console"
    )
    w.rebuild()
    assert checks == [("ubuntu-dev", "local-id")] and not page.service_timer
    w.vm(*pair)["state"] = "Stopped"
    w.rebuild()
    assert not page.remote_actions.get_visible() and not page.service_timer
    w.vm(*pair)["state"] = "Running"
    w.rebuild()
    assert page.service_timer


def test_late_service_result_does_not_follow_selection(workstation, monkeypatch):
    # Check late service result does not follow selection.
    w = workstation
    w.open_vm("local", "local-id")
    first = w.tabs[w.selected]
    w.open_vm("lab", "lab-id")
    second = w.tabs[w.selected]
    assert not first.service_timer and not second.service_timer
    pending = []
    monkeypatch.setattr(w, "async_call", lambda fn, done, fail: pending.append(done))
    w.open_vm("local", "local-id")
    first.cancel_service_check()
    first._check_selected()
    w.open_vm("lab", "lab-id")
    pending.pop()({"ssh", "rdp"})
    assert (
        not first.remote_actions.get_visible()
        and not second.remote_actions.get_visible()
    )
    w.open_vm("local", "local-id")
    first.cancel_service_check()
    first._check_selected()
    first.close_tab()
    pending.pop()({"ssh"})
    assert first.disposed and not first.reachable


def test_terminal_font_auto_checks_glyphs_and_preserves_size():
    # Check terminal font auto checks glyphs and preserves size.
    from unittest.mock import Mock
    from rtd_vw import terminal_fonts as fonts

    context = Mock()

    def family(name, mono=True):
        # Supply the test distribution family.
        f = Mock()
        f.get_name.return_value = name
        f.is_monospace.return_value = mono
        return f

    context.list_families.return_value = [
        family("Hack Nerd Font"),
        family("SauceCodePro Nerd Font"),
        family("JetBrainsMono Nerd Font", False),
        family("Symbols Nerd Font Mono"),
    ]

    def load(desc):
        # Read the fixture data.
        f = Mock()
        f.has_char.side_effect = lambda char: (
            char != "\ue0b0" or desc.get_family() == "Hack Nerd Font"
        )
        return f

    context.load_font.side_effect = load
    base = fonts.Pango.FontDescription.from_string("Monospace 13")
    assert fonts.candidates(context) == ["SauceCodePro Nerd Font", "Hack Nerd Font"]
    selected = fonts.resolve(context, "auto", base)
    assert (
        selected.get_family() == "Hack Nerd Font"
        and selected.get_size() == base.get_size()
    )
    assert fonts.resolve(context, "system", base).get_family() == "Monospace"
    context.list_families.return_value = []
    assert fonts.resolve(context, "Missing Nerd Font", base) is base


def test_terminal_font_preferences_apply_without_reconnecting(workstation, monkeypatch):
    # Check terminal font preferences apply without reconnecting.
    from rtd_vw import console, store, terminal_fonts as fonts
    from rtd_vw.widgets import Gtk

    terminal = console.Vte.Terminal()
    fonts.configure(terminal)
    original = terminal.get_font().to_string()
    answer = 0

    def select(dialog):
        # Set the selection for the test.
        tabs = dialog.get_content_area().get_children()[0]
        area = tabs.get_nth_page(-1).get_child().get_child()
        selector = next(
            child
            for row in area.get_children()
            if isinstance(row, Gtk.Box)
            for child in row.get_children()
            if child.get_accessible().get_name() == "Terminal font"
            and isinstance(child, Gtk.ComboBoxText)
        )
        assert selector.set_active_id("system")
        assert terminal.get_font().to_string() == original
        return answer

    monkeypatch.setattr(Gtk.Dialog, "run", select)
    try:
        workstation.preferences()
        assert terminal.get_font().to_string() == original and not store.get(
            "terminal-font"
        )
        answer = 1
        workstation.preferences()
        assert store.get("terminal-font") == "system"
        assert terminal.get_font().to_string() == terminal.rtd_base_font.to_string()
    finally:
        terminal.destroy()
    assert terminal not in fonts._terminals


def test_macos_launcher_only_on_system_connection(workstation, monkeypatch):
    # Check macOS launcher only on system connection.
    from rtd_vw import navigation
    from unittest.mock import Mock

    w = workstation
    w.selected = None
    monkeypatch.setattr(navigation, "message", lambda *_args, **_kw: True)
    monkeypatch.setattr(
        navigation.shutil, "which", lambda _: "/usr/local/bin/rtd-macos-kvm-gui"
    )
    process = Mock()
    start = Mock(return_value=process)
    monkeypatch.setattr(navigation.Gio.Subprocess, "new", start)
    w.hosts["session"] = "qemu:///session"

    for host in ("lab", "session"):
        w.host = host
        w.enable()
        assert not w.macos_entry.get_sensitive()
        w.create_macos()

    start.assert_not_called()
    w.host = "local"
    w.enable()
    assert w.macos_entry.get_sensitive()
    w.create_macos()
    assert start.call_args.args[0] == ["/usr/local/bin/rtd-macos-kvm-gui"]
    assert not w.macos_entry.get_sensitive()
    callback = process.wait_check_async.call_args.args[1]
    callback(process, object())
    assert w.macos_entry.get_sensitive()


def test_unattend_editor_formats_and_private_draft(workstation, monkeypatch, tmp_path):
    # Check unattend editor formats and private draft.
    import json
    from xml.etree import ElementTree
    from rtd_vw import unattend, providers, store, widgets

    monkeypatch.setattr(
        providers, "password", lambda *args: pytest.fail("preview read a password")
    )
    monkeypatch.setattr(
        unattend.keyring,
        "get_password",
        lambda *args: pytest.fail("preview read keyring"),
    )
    before = store.get("installation", {})
    d = unattend.Editor(workstation)
    try:
        for key, value in (("locale", "sv_SE.UTF-8"), ("keyboard", "se"), ("timezone", "Europe/Stockholm")):
            field = d.fields[key]
            assert isinstance(field, widgets.Gtk.ComboBoxText) and not field.get_has_entry()
            assert field.set_active_id(value)
            assert d.value(key) == value
        d.set_value("locale", "imported.UTF-8")
        assert d.value("locale") == "imported.UTF-8"
        d.set_value("locale", "en_US.UTF-8")
        d.full.set_active(True)  # Standard Linux answers now include the RTD hook too.

        for system, version, filename in [
            ("ubuntu", "26.04", "user-data"),
            ("debian", "13", "preseed.cfg"),
            ("kali", "rolling", "preseed.cfg"),
            ("zorin", "18.1", "preseed.cfg"),
            ("opensuse", "16.0", "agama.json"),
            ("opensuse", "tumbleweed", "autoyast.xml"),
            ("sles", "15.6", "autoyast.xml"),
            ("rhel", "9", "kickstart.cfg"),
            ("fedora", "44", "kickstart.cfg"),
            ("windows", "11", "Autounattend.xml"),
        ]:
            d.set_value("distribution", system)
            d.set_value("version", version)
            d.set_value("username", "alex")
            d.set_value("password", "not-a-real-password")
            d.cancel_timer()
            d.refresh()
            text = widgets.content(d.preview)
            assert d.output.get_active_id() == filename
            assert text == providers.RENDERERS[system](d.data())
            assert (
                "alex" in text
                and "not-a-real-password" not in text
                and "[REDACTED]" in text
            )
            if filename.endswith(".xml"):
                ElementTree.fromstring(text)
            if filename.endswith(".json"):
                json.loads(text)

        d.full.set_active(False)
        d.set_value("distribution", "opensuse")
        d.set_value("preset", "opensuse-gnome")
        d.set_value("version", "tumbleweed")
        d.set_value("rtd_tools", "auto")
        d.cancel_timer()
        d.refresh()
        assert d.output.set_active_id("repair-rtd.sh")
        assert d.export.get_label() == "Save Repair Script…"
        script = tmp_path / "repair-rtd.sh"
        monkeypatch.setattr(unattend, "choose", lambda *a, **kw: str(script))
        d.save_draft()
        assert script.read_text() == providers.suse_repair(d.data())
        assert "not-a-real-password" not in script.read_text()
        d.set_value("distribution", "debian")
        d.set_value("preset", "debian-gnome")
        d.set_value("disk_layout", "home")
        d.cancel_timer()
        d.refresh()
        assert "embedded RTD helper omitted" in widgets.content(d.preview)
        d.full.set_active(True)
        assert widgets.content(d.preview) == d.docs["preseed.cfg"]
        assert "choose_recipe select home" in widgets.content(d.preview)
        draft = tmp_path / "answer.cfg"
        monkeypatch.setattr(unattend, "choose", lambda *a, **kw: str(draft))
        d.save_draft()
        assert draft.read_text() == d.docs["preseed.cfg"]
        assert draft.stat().st_mode & 0o777 == 0o600
        monkeypatch.setattr(unattend, "document", lambda *a: "edited copy")
        d.save_draft(edit=True)
        assert (
            draft.read_text() == "edited copy"
            and d.docs["preseed.cfg"] != "edited copy"
        )
        assert store.get("installation", {}) == before
    finally:
        d.destroy()


def test_unattend_defaults_and_per_machine_changes(workstation, monkeypatch, tmp_path):
    # Check unattend defaults and per machine changes.
    from rtd_vw import defaults, store, wizard, unattend, widgets

    secret = {}
    monkeypatch.setattr(unattend.keyring, "get_password", lambda *a: None)
    monkeypatch.setattr(
        unattend.keyring,
        "set_password",
        lambda service, name, value: secret.update({name: value}),
    )
    d = unattend.Editor(workstation)
    try:
        d.set_value("distribution", "debian")
        d.set_value("username", "sam")
        d.set_value("disk_gib", 93)
        d.set_value("disk_layout", "home")
        d.set_value("packages", "tmux vim")
        d.set_value("password_ref", "testguest")
        d.set_value("password", "test-keyring-secret")
        d.keys.get_buffer().set_text("ssh-ed25519 YWJj test")
        d.commands["commands"].get_buffer().set_text("echo first")
        with pytest.raises(ValueError, match="match"):
            d.apply()
        assert not secret
        d.set_value("repeat", "test-keyring-secret")
        assert d.apply()
        assert secret == {"testguest": "test-keyring-secret"}
    finally:
        d.destroy()
    saved = store.get("installation", {})
    assert "test-keyring-secret" not in str(saved)
    monkeypatch.setattr(widgets.Gtk.Dialog, "run", lambda *_: 1)
    monkeypatch.setattr(defaults, "message", lambda parent, reason: pytest.fail(reason))
    workstation.preferences()
    assert store.get("installation", {})["unattend"] == saved["unattend"]
    w = wizard.Wizard(workstation, "local", template=True)
    try:
        assert w.model().username == "sam" and w.model().disk_gib != 93
        w.set_value("preset", "debian-gnome")
        assert w.model().disk_gib == 93 and w.model().disk_layout == "home"
        assert (
            w.model().packages == ["tmux", "vim"] and w.setup_commands() == "echo first"
        )
        assert w.model().ssh_keys == ["ssh-ed25519 YWJj test"]
        initial = w.model()
        d = unattend.Editor(w, machine=True)
        try:
            d.set_value("username", "alice")
            d.set_value("disk_gib", 75)
            d.set_value("disk_layout", "lvm")
            d.commands["commands"].get_buffer().set_text("echo local")
            d.cancel_timer()
            d.refresh()
            assert d.docs, d.error.get_text()
            assert "partman-auto/method string lvm" in d.docs["preseed.cfg"]
            assert d.docs["Post-install · bash"] == "echo local"
            assert w.model() == initial
            assert d.apply()
        finally:
            d.destroy()
        assert w.model().media == initial.media and w.model().username == "alice"
        assert w.model().disk_gib == 75 and w.model().disk_layout == "lvm"
        assert w.setup_commands() == "echo local"
        assert store.get("installation", {})["account"]["username"] == "sam"
        assert store.get("installation", {})["commands"] == "echo first"
        source = tmp_path / "original.cfg"
        source.write_text("custom")
        monkeypatch.setattr(wizard, "choose", lambda *_: str(source))
        w.choose_answer()
        monkeypatch.setattr(wizard, "document", lambda *a: "new custom")
        w.edit_unattend()
        assert w.override == "new custom" and source.read_text() == "custom"
        assert not w.setup_commands() and w.model().disk_layout == "default"
        w.use_builtin()
        assert not w.skip_setup() and w.model().disk_layout == "lvm"
    finally:
        w.destroy()


def test_unattend_open_new_machine_without_changing_defaults(workstation, monkeypatch):
    # Check unattend open new machine without changing defaults.
    from rtd_vw import store, unattend, wizard, widgets

    original = store.get("installation", {})
    d = unattend.Editor(workstation)
    d.set_value("distribution", "debian")
    d.set_value("preset", "debian-gnome")
    d.set_value("disk_layout", "lvm")
    d.set_value("disk_gib", 87)
    d.set_value("username", "testguest")
    d.set_value("name", "preview-test")
    d.set_value("distribution", "windows")
    assert not d.key_area.get_visible() and "Autounattend.xml" in d.docs
    d.set_value("distribution", "debian")
    assert d.value("disk_layout") == "lvm" and d.value("preset") == "debian-gnome"
    d.commands["commands"].get_buffer().set_text("echo ready")
    actual = {}

    def capture(vm):
        # Record the supplied operation.
        try:
            actual.update(vm.model().model_dump(), commands=vm.setup_commands())
        finally:
            vm.destroy()

    monkeypatch.setattr(wizard.Wizard, "present_wizard", capture)
    monkeypatch.setattr(widgets.Gtk.Dialog, "run", lambda *_: 2)
    monkeypatch.setattr(unattend, "message", lambda parent, reason: pytest.fail(reason))
    d.present_editor()
    assert actual["distribution"] == "debian" and actual["version"] == "13"
    assert actual["media"] == "official" and not actual["sha256"]
    assert actual["disk_layout"] == "lvm" and actual["disk_gib"] == 87
    assert actual["preset"] == "debian-gnome" and actual["username"] == "testguest"
    assert actual["name"] == "preview-test" and actual["commands"] == "echo ready"
    assert store.get("installation", {}) == original


def test_running_vm_iso_menu(workstation, monkeypatch, tmp_path):
    """The machine menu targets the chosen guest, not the last host page."""
    from rtd_vw import media, services, transport

    w = workstation
    calls = []
    iso = tmp_path / "repair.iso"
    iso.write_bytes(b"test")

    def target_call(uri, op, *args):
        # Simulate a remote worker call.
        calls.append((uri, op, *args))
        if op == "live_media":
            return dict(
                instance=42,
                drives=[
                    dict(dev="sda", path="/start.iso", label="start.iso"),
                    dict(dev="sdb", path="", label=""),
                ],
                images=[],
            )
        return ""

    monkeypatch.setattr(transport, "target_call", target_call)
    monkeypatch.setattr(w, "async_call", lambda fn, done, fail: done(fn()))
    monkeypatch.setattr(services, "track", lambda host, label, fn: fn())
    monkeypatch.setattr(media, "choose", lambda *_: str(iso))
    w.open_vm("lab", "lab-id")
    assert not w.buttons["iso"].get_sensitive()
    assert not w.iso_entry.get_visible()
    w.open_vm("local", "local-id")
    assert w.buttons["iso"].get_label() == "Attach ISO…"
    assert w.buttons["iso"].get_sensitive()
    assert w.iso_entry.get_visible()
    w.buttons["iso"].activate()
    (dialog,) = [
        t for t in media.Gtk.Window.list_toplevels() if isinstance(t, media.Manager)
    ]
    assert not dialog.host.get_sensitive() and not dialog.cleanup.get_visible()
    assert dialog.drive.get_active() == 1 and not dialog.eject.get_sensitive()
    assert not dialog.use.get_sensitive()
    dialog.add_iso.clicked()
    assert dialog.use.get_sensitive()
    assert dialog.path.get_text() == str(iso)
    dialog.use.clicked()
    assert calls[-1] == (
        "qemu:///system",
        "change_media",
        {"uuid": "local-id", "name": "ubuntu-dev"},
        42,
        "sdb",
        "",
        str(iso),
    )
    assert not w.busy and not dialog.get_visible()


def test_remote_live_disc_upload_and_eject(workstation, monkeypatch):
    # Check remote live disc upload and eject.
    from rtd_vw import media, services, transport

    w = workstation
    pair = ("lab", "lab-id")
    w.vm(*pair)["state"] = "Paused"
    image = "/home/guest/Virtual-DVDs/Downloaded/setup.iso"
    uri = w.hosts["lab"]
    images = []
    changes = []

    def upload(host, path):
        # Capture a transfer without contacting a host.
        assert host == uri and path == "/client/setup.iso"
        images.append(dict(path=image, size=8192, distribution=None))
        return image

    def target_call(host, op, guest, *args):
        # Record the target request and return fixture data.
        assert host == uri and guest["uuid"] == "lab-id"
        if op == "live_media":
            return dict(
                instance=4,
                drives=[dict(dev="hda", path="/old.iso", label="old.iso")],
                images=images,
            )
        changes.append(args)
        return ""

    monkeypatch.setattr(transport, "target_call", target_call)
    monkeypatch.setattr(transport, "add_media", upload)
    monkeypatch.setattr(w, "async_call", lambda fn, done, fail: done(fn()))
    monkeypatch.setattr(services, "track", lambda host, label, fn: fn())
    monkeypatch.setattr(media, "choose", lambda *_: "/client/setup.iso")
    dialog = w.vm_action("iso", pair)
    dialog.add_iso.clicked()
    assert dialog.path.get_text() == image
    assert "temporary" in dialog.drive.get_active_text()
    dialog.drive.set_active(0)
    assert dialog.use.get_label() == "Replace ISO"
    monkeypatch.setattr(media, "confirm", lambda *_: False)
    dialog.use.clicked()
    assert not changes
    monkeypatch.setattr(media, "confirm", lambda *_: True)
    dialog.use.clicked()
    assert changes == [(4, "hda", "/old.iso", image)]
    dialog = w.vm_action("iso", pair)
    dialog.drive.set_active(0)
    dialog.eject.clicked()
    assert changes[-1] == (4, "hda", "/old.iso", "")
