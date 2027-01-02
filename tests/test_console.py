#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  test_console.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      No host connections or USB transfers: use only XML and isolated GTK sessions.
#:: Value:        Catch regressions in console before deployment.
#:: Usage:        Run from the checkout as a normal user, without sudo.
#:: Examples:     .venv/bin/python -m pytest -q tests/test_console.py
#:: Dependencies: Workstation test environment, pytest and the dependencies in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""No host connections or USB transfers: use only XML and isolated GTK sessions."""

import os
import xml.etree.ElementTree as ET

import pytest

from rtd_vw import profile, providers, target


def test_spice_guest_configuration():
    # Verify the guest definition includes the SPICE display and channel settings.
    p = profile.Profile(
        schema_version=1, name="lab", password_ref="keyring://rtd/lab", monitors=3
    )
    args = target.command(
        p.model_dump() | {"uri": "qemu:///session"}, "/tmp/image.iso", "seed"
    )
    assert "virtio,heads=3" in args
    assert "type=spice,id=1" in args and "ich9" in args
    assert args.count("usb,type=spicevmc") == 2
    assert "spicevmc,target.type=virtio,target.name=com.redhat.spice.0" in args
    assert "spice-vdagent" in providers.packages(p)
    with pytest.raises(ValueError, match="require SPICE"):
        profile.Profile.model_validate(p.model_dump() | dict(display="vnc"))
    vnc = p.model_copy(update=dict(display="vnc", monitors=1))
    args = target.command(
        vnc.model_dump() | {"uri": "qemu:///session"}, "/tmp/image.iso", "seed"
    )
    assert "--redirdev" not in args and "--audio" not in args
    assert "spice-vdagent" not in providers.packages(vnc)


def test_existing_guest_spice_draft_preserves_devices():
    # Check existing guest SPICE draft preserves devices.
    from rtd_vw.hardware import spice_devices
    from rtd_vw.console import monitor_layout

    original = ET.fromstring("""<domain><devices><graphics type='spice'><listen type='none'/></graphics>
      <video><model type='virtio' heads='1'/></video><sound model='ac97'/>
      <channel type='unix'><target name='org.qemu.guest_agent.0'/></channel>
      <redirdev type='spicevmc' bus='usb'/></devices></domain>""")
    draft = spice_devices(original, 2, True, True, True)
    assert monitor_layout(original) == (1,)
    assert monitor_layout(draft) == (1, 1)
    assert ET.tostring(draft) == ET.tostring(spice_devices(draft, 2, True, True, True))
    assert len(draft.findall("devices/channel")) == 2
    assert len(draft.findall("devices/redirdev")) == 2
    assert draft.find("devices/sound").get("model") == "ac97"
    assert draft.find("devices/graphics/listen").get("type") == "none"
    draft.find("devices/video/model").set("type", "qxl")
    assert monitor_layout(draft) == (2,)
    draft.find("devices/audio").set("type", "pipewire")
    with pytest.raises(ValueError, match="different audio"):
        spice_devices(draft, 2, True, True, True)


@pytest.mark.skipif(
    not (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")),
    reason="GTK display needed",
)
@pytest.mark.parametrize("protocol", ["spice", "vnc"])
def test_console_retry_lifecycle(monkeypatch, protocol):
    # Track reconnect attempts through session teardown.
    from rtd_vw import console

    attempts = []

    def failed(uri, uid, children, cancelled):
        # Simulate a failed console connection.
        attempts.append((uri, uid))
        raise OSError("isolated test")

    monkeypatch.setattr(console, "stream", failed)
    d = console.Display("qemu:///session", "test-id", protocol, (1, 1))
    try:
        assert d.timer and len(attempts) == 1
        first = d.timer
        d.lost()
        assert d.timer == first
        if protocol == "spice":
            assert not d.clip.get_active() and not d.mic.get_active()
            assert not d.gtk_session.props.auto_usbredir
            assert d.sound.get_active()
            d.monitors[(1, 0)].set_active(True)
            assert d.wanted == {(1, 0)}
        d.retry.set_active(False)
        assert not d.timer
        d.restart()
        assert attempts == [("qemu:///session", "test-id")] * 2
        assert not d.timer
        d.allowed = lambda: False
        d.restart()
        d.retry.set_active(True)
        assert d.timer and len(attempts) == 2
    finally:
        d.destroy()
    assert d.closed and not d.timer and not d.watchdog


@pytest.mark.skipif(
    not (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")),
    reason="GTK display needed",
)
@pytest.mark.parametrize("protocol", ["spice", "vnc"])
def test_scaling_independent_of_guest_resolution(monkeypatch, protocol):
    # Check scaling independent of guest resolution.
    from rtd_vw import console

    monkeypatch.setattr(console.Display, "start", lambda self: None)
    d = console.Display("qemu:///session", "test-id", protocol)
    try:
        assert d.scale_modes["Always"].get_active()
        if protocol == "spice":
            d.session = console.SpiceClientGLib.Session.new()
            d.view = d.make_view((0, 0))
            # Single-head geometry belongs to Workstation. The widget's built-in
            # resize mode also unplugs a monitor on loss of its primary surface.
            assert d.auto_resize.get_active() and not d.view.props.resize_guest
            scaled = lambda: d.view.props.scaling
        else:
            d.view = console.GtkVnc.Display.new()
            d.track_scaling(d.view)
            scaled = d.view.get_scaling
            assert not hasattr(d, "auto_resize")
        assert scaled()
        d.scale_modes["Only when Fullscreen"].set_active(True)
        assert not scaled()
        d.apply_scaling(d.view, console.Gdk.WindowState.FULLSCREEN)
        assert scaled()
        d.scale_modes["Never"].set_active(True)
        assert not scaled()
        if protocol == "spice":
            assert d.auto_resize.get_active() and not d.view.props.resize_guest
            d.auto_resize.set_active(False)
            d.scale_modes["Always"].set_active(True)
            assert scaled() and not d.view.props.resize_guest
            assert not d.make_view((0, 0)).props.resize_guest
    finally:
        d.destroy()


@pytest.mark.skipif(
    not (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")),
    reason="GTK display needed",
)
def test_spice_sends_viewport_resolution_on_agent_connect_and_resize(monkeypatch):
    # Check SPICE sends viewport resolution on agent connect and resize.
    from unittest.mock import Mock

    from rtd_vw import console

    monkeypatch.setattr(console.Display, "start", lambda self: None)
    d = console.Display("qemu:///session", "test-id", "spice")
    win = console.Gtk.Window()
    frame = console.Gtk.ScrolledWindow()
    frame.set_policy(console.Gtk.PolicyType.EXTERNAL, console.Gtk.PolicyType.EXTERNAL)
    win.add(frame)
    frame.add(d)
    d.session = console.SpiceClientGLib.Session.new()
    d.view = d.make_view((0, 0))
    d.pack_start(d.view, True, True, 0)
    channel = d.main = Mock()
    channel.props.agent_connected = False
    win.set_default_size(850, 620)
    win.show_all()

    def flush():
        # Drain queued display callbacks.
        assert d.resize_timer
        console.GLib.source_remove(d.resize_timer)
        d.send_resolution()

    try:
        assert not d.resize_timer
        channel.props.agent_connected = True
        d.agent_changed(channel)
        flush()
        channel.update_display.assert_called_once_with(0, 0, 0, 850, 620, False)
        channel.send_monitor_config.assert_called_once()
        d.scale_modes["Never"].set_active(True)
        rect = frame.get_allocation()
        rect.width, rect.height = 760, 504
        frame.size_allocate(rect)
        flush()
        channel.update_display.assert_called_with(0, 0, 0, 760, 504, False)
        d.auto_resize.set_active(False)
        d.queue_resolution()
        assert not d.resize_timer
        d.auto_resize.set_active(True)
        flush()
        assert channel.send_monitor_config.call_count == 3
        d.queue_resolution()
        flush()
        assert channel.send_monitor_config.call_count == 3
        channel.props.agent_connected = False
        d.agent_changed(channel)
        d.queue_resolution()
        assert not d.resize_timer
        channel.props.agent_connected = True
        d.agent_changed(channel)
        flush()
        assert channel.send_monitor_config.call_count == 4
        d.queue_resolution()
        d.cleanup()
        assert not d.resize_timer
    finally:
        win.destroy()


def test_local_graphics_does_not_wait_for_libvirt(monkeypatch):
    # Check local graphics does not wait for libvirt.
    from unittest.mock import Mock
    from rtd_vw import console

    pending = []
    conn = Mock()
    monkeypatch.setattr(
        console.background.graphics, "submit", lambda fn: pending.append(fn) or True
    )
    monkeypatch.setattr(console.transport, "connect", lambda _: conn)
    fd = console.stream("qemu:///session", "id", [])
    conn.lookupByUUIDString.assert_not_called()
    os.close(fd)  # A stale viewer can disappear before the worker gets a turn.
    pending.pop()()
    conn.lookupByUUIDString.assert_called_once_with("id")
    graphics = conn.lookupByUUIDString.return_value.openGraphics
    graphics.assert_called_once()
    with pytest.raises(OSError):
        os.fstat(graphics.call_args.args[1])
    conn.close.assert_called_once()


def test_remote_graphics_bridge_supports_leap_python():
    # Check remote graphics bridge supports leap Python.
    import ast
    import shlex
    from rtd_vw import console, transport

    uri = "qemu+ssh://root@lab/system"
    command = shlex.split(
        transport.python(uri, console.BRIDGE, "id", "qemu:///system", "channel")[-1]
    )
    assert command[:3] == ["python3", "-I", "-c"]
    ast.parse(command[3], feature_version=(3, 6))
    assert command[4:] == ["id", "qemu:///system", "channel"]


def test_remote_spice_lease_blocks_only_a_second_main_channel():
    """Exercise the SSH payload against an isolated driver, never a user's VM."""
    import socket
    import subprocess
    import sys
    import uuid

    from rtd_vw.console import BRIDGE

    uid = str(uuid.uuid4())
    cmd = [sys.executable, "-P", "-c", BRIDGE, uid, "test:///default"]

    def attempt(role):
        # Record a connection attempt.
        return subprocess.run([*cmd, role], capture_output=True, timeout=5).returncode

    with socket.socket(socket.AF_UNIX) as lease:
        lease.bind(f"\0rtd-vw.spice.{os.getuid()}.{uid}")
        assert attempt("spice-main") == 75
        # The test UUID doesn't exist, but these must reach libvirt, not the lease.
        assert attempt("channel") == 1
    assert attempt("spice-main") == 1
    # Without a lease, takeover must stop before contacting libvirt.
    assert attempt("spice-takeover") == 78


@pytest.mark.skipif(
    not (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")),
    reason="GTK display needed",
)
def test_remote_busy_shows_reconnect_without_retry_loop(monkeypatch):
    # Check remote busy shows reconnect without retry loop.
    import sys
    from rtd_vw import console

    roles = []

    def competing(uri, script, uid, scope, role):
        # Simulate a competing viewer.
        roles.append(role)
        return [sys.executable, "-P", "-c", "raise SystemExit(75)"]

    monkeypatch.setattr(console.transport, "python", competing)
    viewer = console.Display("qemu+ssh://lab/session", "lab-id", "spice")
    loop = console.GLib.MainLoop()
    try:
        viewer.status.connect(
            "notify::label", lambda *_: loop.quit() if viewer.paused else None
        )
        timeout = console.GLib.timeout_add_seconds(3, loop.quit)
        loop.run()
        assert viewer.paused and not viewer.timer and not viewer.watchdog
        console.GLib.source_remove(timeout)
        assert viewer.problem.get_visible()
        assert roles == ["spice-main"]
        assert viewer.status.get_text() == "Console already in use"
        assert (
            viewer.takeover_item.get_sensitive()
            and viewer.takeover_button.get_visible()
        )
    finally:
        viewer.destroy()
        viewer.options.destroy()
        viewer.status.destroy()


@pytest.mark.skipif(
    not (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")),
    reason="GTK display needed",
)
def test_spice_retry_storm_pauses_but_stable_sessions_recover(monkeypatch):
    # Check SPICE retry storm pauses but stable sessions recover.
    from rtd_vw import console

    monkeypatch.setattr(console.Display, "spice", lambda self: None)
    viewer = console.Display("qemu:///session", "lab-id", "spice")
    try:
        viewer.ready()
        viewer.lost()
        assert viewer.timer and viewer.attempt == 1
        console.GLib.source_remove(viewer.timer)
        viewer.start()
        viewer.ready()
        viewer.lost()
        viewer.lost()
        assert viewer.paused and not viewer.timer and viewer.problem.get_visible()
        assert viewer.takeover_item is None and not viewer.takeover_button.get_visible()
        viewer.restart()
        assert viewer.last_drop is None and not viewer.problem.get_visible()
        viewer.ready()
        viewer.attempt = 5
        viewer.established -= 60
        viewer.lost()
        assert not viewer.paused and viewer.timer and viewer.attempt == 1
    finally:
        viewer.destroy()
        viewer.options.destroy()
        viewer.status.destroy()


def test_spice_bridge_handoff_is_guest_scoped_and_explicit():
    """Run the actual bridge on real Unix sockets, with a fake graphics backend."""
    from contextlib import ExitStack
    import select
    import subprocess
    import sys
    import uuid

    from rtd_vw.console import BRIDGE

    guest = str(uuid.uuid4())
    stub = """
import socket, sys, types
client, server = socket.socketpair()
server.sendall(b'ready')
dom = types.SimpleNamespace(openGraphicsFD=lambda *_: client.detach())
conn = types.SimpleNamespace(lookupByUUIDString=lambda _: dom)
sys.modules['libvirt'] = types.SimpleNamespace(open=lambda _: conn,
    VIR_DOMAIN_OPEN_GRAPHICS_SKIPAUTH=1)
"""
    with ExitStack() as stack:

        def launch(role, scope="qemu:///session"):
            # Record the viewer launch request.
            proc = stack.enter_context(
                subprocess.Popen(
                    [sys.executable, "-P", "-c", stub + BRIDGE, guest, scope, role],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                )
            )
            stack.callback(proc.kill)
            assert select.select([proc.stdout], [], [], 5)[0]
            return proc

        first = launch("spice-main")
        assert first.stdout.read(5) == b"ready"
        assert launch("spice-main").wait(timeout=3) == 75
        assert launch("spice-takeover", "qemu:///system").wait(timeout=3) == 77
        assert first.poll() is None
        second = launch("spice-takeover")
        assert second.stdout.read(5) == b"ready"
        assert first.wait(timeout=3) == 76
        assert launch("spice-main").wait(timeout=3) == 75
        assert second.poll() is None


@pytest.mark.skipif(
    not (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")),
    reason="GTK display needed",
)
def test_takeover_is_confirmed_once_not_replayed_on_retry(monkeypatch):
    # Check takeover is confirmed once not replayed on retry.
    from rtd_vw import console, widgets

    pending = []

    def connect(viewer):
        # Stand in for the display connection.
        viewer.fd()

    def stream(uri, uuid, children, token, callback, *, takeover, protocol):
        # Simulate the display stream.
        assert protocol == "spice"
        pending.append((takeover, callback))
        return -1

    monkeypatch.setattr(console.Display, "spice", connect)
    monkeypatch.setattr(console, "stream", stream)
    viewer = console.Display("qemu+ssh://lab/session", "test-id", "spice")
    try:
        assert not pending[0][0]
        pending[0][1](75)
        assert viewer.paused and viewer.takeover_button.get_visible()
        monkeypatch.setattr(widgets, "confirm", lambda *_: False)
        viewer.takeover_button.clicked()
        assert viewer.paused and len(pending) == 1
        monkeypatch.setattr(widgets, "confirm", lambda *_: True)
        viewer.takeover_button.clicked()
        assert pending[1][0] and not viewer.paused
        pending[0][1](76)  # A late callback from the previous bridge.
        assert not viewer.paused
        viewer.start()
        assert not pending[2][0]
        pending[2][1](76)
        assert (
            viewer.paused
            and not viewer.timer
            and not viewer.takeover_button.get_visible()
        )
        assert viewer.status.get_text() == "Console moved"
    finally:
        viewer.destroy()
        viewer.options.destroy()
        viewer.status.destroy()


@pytest.mark.skipif(
    not (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")),
    reason="GTK display needed",
)
def test_remote_repeated_disconnect_offers_takeover_but_refuses_legacy_loop(
    monkeypatch,
):
    # Check remote repeated disconnect offers takeover but refuses legacy loop.
    from rtd_vw import console, widgets

    pending = []

    def stream(uri, uuid, children, token, callback, *, takeover, protocol):
        # Capture stream arguments instead of contacting a guest.
        assert protocol == "spice"
        pending.append((takeover, callback))
        return -1

    monkeypatch.setattr(console.Display, "spice", lambda viewer: viewer.fd())
    monkeypatch.setattr(console, "stream", stream)
    monkeypatch.setattr(widgets, "confirm", lambda *_: True)
    viewer = console.Display("qemu+ssh://lab/session", "test-id", "spice")
    try:
        assert not viewer.takeover_item.get_sensitive()
        viewer.ready()
        viewer.lost()
        console.GLib.source_remove(viewer.timer)
        viewer.start()
        viewer.ready()
        viewer.lost()
        assert viewer.status.get_text() == "Reconnect paused"
        assert viewer.takeover_button.get_visible()
        assert viewer.takeover_item.get_sensitive()
        assert viewer.takeover_item in viewer.options.get_popup().get_children()
        viewer.takeover_item.activate()
        assert [flag for flag, _ in pending] == [False, False, True]
        viewer.lost()
        assert viewer.paused and not viewer.timer
        pending[-1][1](78)
        assert viewer.status.get_text() == "No compatible viewer found"
        assert "Views → Close View" in viewer.explanation.get_text()
        assert not viewer.timer and not viewer.takeover_item.get_sensitive()
        viewer.restart()
        assert not pending[-1][0]
    finally:
        viewer.destroy()
        viewer.options.destroy()
        viewer.status.destroy()


@pytest.mark.skipif(
    not (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")),
    reason="GTK display needed",
)
@pytest.mark.parametrize(
    "protocol,status,expected",
    [
        ("spice", 2, "Remote Python unavailable"),
        ("vnc", 127, "Remote Python unavailable"),
        ("spice", 79, "Remote libvirt bindings unavailable"),
    ],
)
def test_remote_missing_runtime_pauses_retries(monkeypatch, protocol, status, expected):
    # Check remote missing runtime pauses retries.
    import sys
    from rtd_vw import console

    roles = []

    def missing_runtime(uri, script, uid, scope, role):
        # Simulate an unavailable console dependency.
        roles.append(role)
        return [sys.executable, "-I", "-c", f"raise SystemExit({status})"]

    monkeypatch.setattr(console.transport, "python", missing_runtime)
    viewer = console.Display("qemu+ssh://lab/system", "id", protocol)
    loop = console.GLib.MainLoop()
    try:
        viewer.status.connect(
            "notify::label", lambda *_: loop.quit() if viewer.paused else None
        )
        timeout = console.GLib.timeout_add_seconds(3, loop.quit)
        loop.run()
        assert viewer.status.get_text() == expected
        console.GLib.source_remove(timeout)
        assert viewer.paused and not viewer.timer and not viewer.watchdog
        assert roles == ["spice-main" if protocol == "spice" else "channel"]
        assert not viewer.takeover_button.get_visible()
    finally:
        viewer.destroy()
        viewer.options.destroy()
        viewer.status.destroy()


def test_single_linux_spice_video_does_not_depend_on_osinfo():
    # Check single linux SPICE video does not depend on osinfo.
    p = profile.Profile(
        schema_version=1,
        name="desk",
        distribution="ubuntu",
        version="26.10",
        preset="ubuntu-gnome",
    )

    def command(**values):
        # Capture the requested command.
        return target.command(
            p.model_dump() | {"uri": "qemu:///session"} | values, "/media.iso", "seed"
        )

    assert "virtio,heads=1" in command()
    assert "--video" not in command(display="vnc")
    assert "--video" not in command(distribution="windows")
    assert "--video" not in command(install_mode="manual")


def test_change_qxl_to_virtio_preserves_address_and_heads(monkeypatch):
    # Check change qxl to virtio preserves address and heads.
    from rtd_vw import hardware

    node = ET.fromstring(
        """<video><model type="qxl" ram="65536" vram="65536" vram64="128" vgamem="16384" heads="1" primary="yes"/><address type="pci" slot="0x02"/></video>"""
    )
    monkeypatch.setattr(hardware, "form", lambda *args: ["virtio"])
    assert hardware.configure(None, node)
    assert node.find("model").attrib == {
        "type": "virtio",
        "heads": "1",
        "primary": "yes",
    }
    assert node.find("address").get("slot") == "0x02"


def test_wayland_fit_only_accepts_current_single_virtual_hint():
    # Check Wayland fit only accepts current single virtual hint.
    from rtd_vw.guest_display import temporary_layout

    spec = ("Virtual-1", "unknown", "unknown", "unknown")
    preferred = (
        "2232x1239@59.973",
        2232,
        1239,
        59.973,
        1.0,
        [1.0, 1.5],
        {"is-preferred": True},
    )
    current = ("1024x768@60", 1024, 768, 60, 1, [1], {"is-current": True})
    monitors = [(spec, [preferred, current], {})]
    logical = [(0, 0, 1.5, 0, True, [spec], {})]
    state = (4, monitors, logical, {})
    assert temporary_layout(state, 2232, 1239) == (
        4,
        [(0, 0, 1.5, 0, True, [("Virtual-1", preferred[0], {})])],
        {},
    )
    assert temporary_layout(state, 1024, 768) is None
    assert temporary_layout((4, monitors * 2, logical, {}), 2232, 1239) is None
    assert temporary_layout((4, monitors, [], {}), 2232, 1239) is None

    for scale, rotation in [(2.0, 0), (1.0, 1)]:
        assert (
            temporary_layout(
                (4, monitors, [(0, 0, scale, rotation, True, [spec], {})], {}),
                2232,
                1239,
            )
            is None
        )

    preferred[-1]["is-current"] = True
    assert temporary_layout(state, 2232, 1239) == ()
    physical = ("HDMI-1", *spec[1:])
    assert (
        temporary_layout(
            (
                4,
                [(physical, [preferred], {})],
                [(0, 0, 1, 0, True, [physical], {})],
                {},
            ),
            2232,
            1239,
        )
        is None
    )


def test_fit_rejects_locked_remote_and_greeter_sessions(monkeypatch):
    # Check fit rejects locked remote and greeter sessions.
    from rtd_vw import guest_display

    state = "User=1000\nClass=user\nActive=yes\nRemote=no\nLockedHint=no\nType=wayland\nSeat=seat0"

    for old, new in (
        ("LockedHint=no", "LockedHint=yes"),
        ("Class=user", "Class=greeter"),
        ("Remote=no", "Remote=yes"),
        ("Type=wayland", "Type=x11"),
        ("Active=yes", "Active=no"),
    ):
        results = iter(["c1", state.replace(old, new)])
        monkeypatch.setattr(
            guest_display.subprocess, "check_output", lambda *a, **kw: next(results)
        )
        assert guest_display.session_uid() is None


def test_gnome_fit_validates_guest_and_cancellation(monkeypatch):
    # Check GNOME fit validates guest and cancellation.
    import threading
    from unittest.mock import Mock
    from rtd_vw import services

    connection, vm = Mock(), Mock()
    connection.lookupByUUIDString.return_value = vm
    vm.name.return_value = "desktop"
    vm.info.return_value = (1,)
    vm.UUIDString.return_value = "id"
    xml = """<domain><devices><graphics type="spice"/><video><model type="qxl" heads="1"/></video>
    <channel><target name="org.qemu.guest_agent.0" state="connected"/></channel></devices></domain>"""
    vm.XMLDesc.return_value = xml
    monkeypatch.setattr(services.transport, "connect", lambda uri: connection)
    execute = Mock(return_value=0)
    monkeypatch.setattr(target, "execute", execute)
    cancel = threading.Event()

    def fit():
        # Simulate the guest fit request.
        services.fit_gnome("qemu:///system", "id", (1280, 768), cancel)

    fit()
    assert execute.call_args.args[1] == "/usr/bin/python3"
    assert execute.call_args.args[2][-2:] == ["1280", "768"]

    for change in (
        xml.replace('heads="1"', 'heads="2"'),
        xml.replace("connected", "disconnected"),
        xml.replace("spice", "vnc"),
    ):
        vm.XMLDesc.return_value = change
        with pytest.raises(ValueError):
            fit()

    vm.XMLDesc.return_value = xml
    vm.UUIDString.return_value = "other"
    with pytest.raises(ValueError):
        fit()
    cancel.set()
    fit()
    execute.assert_called_once()


@pytest.mark.skipif(
    not (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")),
    reason="GTK display needed",
)
def test_blank_surface_wakes_without_reconnect_and_fit_requires_approval(monkeypatch):
    # Check blank surface wakes without reconnect and fit requires approval.
    from unittest.mock import Mock
    from types import SimpleNamespace
    from rtd_vw import console, widgets

    monkeypatch.setattr(console.Display, "start", lambda self: None)
    d = console.Display("qemu:///session", "id", "spice")
    queue = Mock(return_value=True)
    monkeypatch.setattr(console.background.operations, "submit", queue)
    try:
        d.main = Mock()
        d.main.props.agent_connected = True
        d.session = object()
        d.view = Mock()
        d.view.props.ready = False
        d.view.get_mapped.return_value = True
        monitor = SimpleNamespace(width=1376, height=823)
        d.channels[0] = SimpleNamespace(
            props=SimpleNamespace(width=1408, height=832, monitors=[monitor])
        )
        d.timed_out()
        assert "Wake Display" in d.status.get_text() and not d.timer
        d.view.send_keys.assert_not_called()
        d.wake_display()
        d.main.update_display_enabled.assert_called_once_with(0, True, True)
        d.view.send_keys.assert_called_once_with(
            [console.Gdk.KEY_Shift_L], console.SpiceClientGtk.DisplayKeyEvent.CLICK
        )
        d.view.props.ready = True
        d.resize_hint()
        assert d.frame_size() == (1376, 823)
        d.last_size = (1200, 731)
        d.check_fit(d.last_size)
        queue.assert_not_called()
        monkeypatch.setattr(widgets, "confirm", lambda *a: False)
        d.gnome_fit.set_active(True)
        assert not d.gnome_fit.get_active()
        queue.assert_not_called()
        monkeypatch.setattr(widgets, "confirm", lambda *a: True)
        d.gnome_fit.set_active(True)
        d.last_size = d.frame_size()
        d.check_fit(d.last_size)
        queue.assert_not_called()
        d.last_size = (1200, 731)
        d.check_fit(d.last_size)
        queue.assert_called_once()
        job = d.fit_request
        d.auto_resize.set_active(False)
        assert job.is_set() and not d.gnome_fit.get_active()
        assert d.fit_session is None
    finally:
        d.view = d.session = None
        d.destroy()
