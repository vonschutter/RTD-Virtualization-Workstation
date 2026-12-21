"""No host connections or USB transfers: use only XML and isolated GTK sessions."""

import os
import xml.etree.ElementTree as ET

import pytest

from rtd_vw import profile, providers, target


def test_spice_guest_configuration():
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
    from rtd_vw import console

    attempts = []

    def failed(uri, uid, children):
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
    from rtd_vw import console

    monkeypatch.setattr(console.Display, "start", lambda self: None)
    d = console.Display("qemu:///session", "test-id", protocol)
    try:
        assert d.scale_modes["Always"].get_active()
        if protocol == "spice":
            d.session = console.SpiceClientGLib.Session.new()
            d.view = d.make_view((0, 0))
            assert d.view.props.resize_guest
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
            assert d.view.props.resize_guest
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
