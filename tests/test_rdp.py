#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  test_rdp.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      Check the RDP handoff without contacting real guests or starting desktop clients.
#:: Value:        Catch regressions in Remote Desktop handoff before deployment.
#:: Usage:        Run from the checkout as a normal user, without sudo.
#:: Examples:     .venv/bin/python -m pytest -q tests/test_rdp.py
#:: Dependencies: Workstation test environment, pytest and the dependencies in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""Check the RDP handoff without contacting real guests or starting desktop clients."""

import json
import socket
import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest

from rtd_vw import rdp, transport


def test_port_gate_uses_one_connection_without_credentials():
    # Check port gate uses one connection without credentials.
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        port = server.getsockname()[1]
        with pytest.raises(ValueError, match="Cannot reach"):
            rdp.check_port("qemu:///system", "127.0.0.1", port, False)
        server.listen()
        server.settimeout(2)
        rdp.check_port("qemu:///system", "127.0.0.1", port, False)
        with server.accept()[0] as client:
            client.settimeout(2)
            assert client.recv(1) == b""


def test_remote_port_gate_uses_the_selected_ssh_host(monkeypatch):
    # Check remote port gate uses the selected SSH host.
    uri = "qemu+ssh://alex@lab:2202/system"
    run = Mock(return_value=subprocess.CompletedProcess([], 0, b'["rdp"]\n'))
    monkeypatch.setattr(subprocess, "run", run)
    rdp.check_port(uri, "192.0.2.7", 3390, True)
    assert run.call_args.args[0] == transport.python(uri, transport.CHECK_GUEST_PORTS)
    assert json.loads(run.call_args.kwargs["input"]) == [
        3,
        {"rdp": ["192.0.2.7", 3390]},
    ]
    assert run.call_args.kwargs["timeout"] > 0
    run.side_effect = subprocess.CalledProcessError(255, "ssh")
    with pytest.raises(ValueError, match="SSH access"):
        rdp.check_port(uri, "192.0.2.7", 3390, True)
    run.side_effect = subprocess.TimeoutExpired("ssh", 5)
    with pytest.raises(ValueError, match="Timed out"):
        rdp.check_port(uri, "192.0.2.7", 3390, True)
    with pytest.raises(ValueError, match="SSH host"):
        rdp.check_port("qemu:///session", "192.0.2.7", 3390, True)


@pytest.mark.parametrize(
    "host,port",
    [
        ("", "3389"),
        ("guest\npassword=test", "3389"),
        ("-c", "3389"),
        ("user:secret@guest", "3389"),
        ("host:22", "3389"),
        ("guest", "0"),
        ("guest", "65536"),
        ("guest", "-1"),
    ],
)
def test_bad_rdp_endpoints(host, port):
    # Reject invalid addresses and ports before launching the RDP client.
    with pytest.raises(ValueError):
        rdp.endpoint(host, port)


def test_remmina_tunnel_and_direct_profiles():
    # Check remmina tunnel and direct profiles.
    uri = "qemu+ssh://admin@[2001:db8::1]:2201/system"
    direct = rdp.profile(uri, "2001:db8::10", 3390, False)
    assert "server=[2001:db8::10]:3390" in direct and "ssh_tunnel" not in direct
    tunneled = rdp.profile(uri, "vm.example", 3389, True)

    for line in [
        "protocol=RDP",
        "server=vm.example:3389",
        "ssh_tunnel_enabled=1",
        "ssh_tunnel_server=[2001:db8::1]:2201",
        "ssh_tunnel_username=admin",
        "ssh_tunnel_stricthostkeycheck=1",
        "ssh_tunnel_loopback=0",
        "disablepasswordstoring=1",
    ]:
        assert line in tunneled.splitlines()

    assert "password=" not in tunneled and "cert_ignore=1" not in tunneled
    assert "username=admin" not in tunneled.splitlines()


def test_remmina_launch_private_profile_and_cleanup(monkeypatch):
    # Check remmina launch private profile and cleanup.
    owner = Mock()
    monkeypatch.setattr(rdp.shutil, "which", lambda _: None)
    with pytest.raises(ValueError, match="Remmina"):
        rdp.launch(owner, "qemu:///system", "guest", 3389, False)
    monkeypatch.setattr(rdp.shutil, "which", lambda _: "/usr/bin/remmina")
    spawn = Mock()
    timer = Mock()
    monkeypatch.setattr(rdp.Gio.Subprocess, "new", spawn)
    monkeypatch.setattr(rdp.GLib, "timeout_add_seconds", timer)
    rdp.launch(owner, "qemu:///system", "guest", 3389, False)
    argv = spawn.call_args.args[0]
    assert argv[:2] == ["/usr/bin/remmina", "-c"] and len(argv) == 3
    path = Path(argv[2])
    assert path.stat().st_mode & 0o077 == 0
    assert "server=guest:3389" in path.read_text()
    timer.call_args.args[1]()
    assert not path.parent.exists()


def test_missing_plugin_detected_with_multiarch_install(tmp_path, monkeypatch):
    # Check missing plugin detected with multiarch install.
    client = tmp_path / "bin/remmina"
    monkeypatch.setattr(rdp.shutil, "which", lambda _: str(client))
    assert not rdp.client_ready()
    plugin = tmp_path / "lib/x86_64-linux-gnu/remmina/plugins/remmina-plugin-rdp.so"
    plugin.parent.mkdir(parents=True)
    plugin.touch()
    assert rdp.client_ready()
