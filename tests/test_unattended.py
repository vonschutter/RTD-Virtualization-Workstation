"""Regression checks for prompts and first-boot dependencies seen in installer trials."""

import xml.etree.ElementTree as ET

import pytest

from rtd_vw import profile, providers, services, target


def guest(distribution, version, **options):
    return profile.Profile(
        schema_version=1,
        name="guest01",
        distribution=distribution,
        version=version,
        keyboard="se",
        media="/install.iso",
        sha256="a" * 64,
        **options,
    )


@pytest.mark.parametrize("dist,version", [("debian", "13"), ("kali", "rolling")])
def test_preseed_installer_and_desktop_keyboard(dist, version):
    doc = providers.debian(guest(dist, version), "example")
    assert "d-i keyboard-configuration/xkb-keymap select se" in doc
    assert "keyboard-configuration keyboard-configuration/layoutcode string se" in doc
    assert "keyboard-configuration debian-installer/keymap string se" in doc
    assert "keyboard-configuration/variant select" in doc
    assert "keyboard-configuration/variant seen true" not in doc
    assert "d-i grub-installer/bootdev string /dev/vda" in doc
    assert ("apt-setup/services-select multiselect" in doc) == (dist == "kali")
    assert ("http.kali.org" in doc) == (dist == "kali")


def test_ubiquity_questions():
    doc = providers.zorin(guest("zorin", "18.1"), "example")
    assert "deb.debian.org" not in doc
    for question in ("download_updates", "use_nonfree", "minimal_install"):
        assert f"ubiquity ubiquity/{question} boolean false" in doc
    assert "ubiquity ubiquity/reboot boolean true" in doc
    assert "DEBIAN_FRONTEND=noninteractive" in doc


def test_fedora_generic_vdi_and_server():
    p = guest("fedora", "44", template_role="vdi")
    doc = providers.fedora(p, "example")
    assert "@^workstation-product-environment" in doc
    assert "graphical" in doc
    server = providers.fedora(guest("fedora", "44"), "example")
    assert "cmdline" in server.splitlines()
    for answer in (doc, server):
        assert "firstboot --disable" in answer and "Everything/x86_64/os/" in answer
        assert "eula --agreed" not in answer


@pytest.mark.parametrize(
    "dist,version", [("sles", "15"), ("opensuse", "tumbleweed"), ("opensuse", "15.6")]
)
def test_autoyast_targets_only_the_os_disk(dist, version):
    p = guest(dist, version, bus="sata")
    root = ET.fromstring(providers.suse(p, "example"))
    assert root.findtext(".//{*}confirm") == "false"
    assert root.findtext(".//{*}drive/{*}device") == "/dev/sda"
    assert root.findtext(".//{*}user/{*}user_password") == "!"
    assert (root.findtext(".//{*}do_registration") == "false") == (dist == "sles")
    assert (root.findtext(".//{*}product") == "SLES") == (dist == "sles")
    assert bool(root.findtext(".//{*}media_url")) == (version == "tumbleweed")


@pytest.mark.parametrize(
    "dist,version", [("windows", "11"), ("rhel", "9"), ("sles", "15")]
)
def test_license_requires_explicit_deployment_choice(dist, version, monkeypatch):
    monkeypatch.setattr(services.store, "hosts", lambda: {"local": "qemu:///session"})
    p = guest(dist, version)
    with pytest.raises(ValueError, match="license"):
        services.submit(p)


def test_windows_setup_edition_and_agent(tmp_path, monkeypatch):
    monkeypatch.setattr(providers, "password", lambda _: "Example<&>")
    p = guest(
        "windows",
        "11",
        bus="sata",
        nic="e1000e",
        tpm=True,
        firmware="secure",
        disk_gib=80,
    )
    monkeypatch.setattr(services.store, "hosts", lambda: {"local": "qemu:///session"})
    with pytest.raises(ValueError, match="edition"):
        services.submit(p, accept_license=True)
    with pytest.raises(ValueError, match="virtio-win"):
        services.submit(p, accept_license=True, windows_index=6)
    plan = providers.plan(
        p, tmp_path, accept_license=True, windows_index=6, virtio_iso="/drivers.iso"
    )
    xml = ET.fromstring(plan["answer"])
    assert xml.findtext(".//{*}AcceptEula") == "true"
    assert xml.findtext(".//{*}MetaData/{*}Key") == "/IMAGE/INDEX"
    assert xml.findtext(".//{*}MetaData/{*}Value") == "6"
    assert "rtd-agent.cmd" in xml.findtext(".//{*}RunSynchronousCommand/{*}Path")
    assert "Example<&>" not in plan["answer"]
    assert "AcceptEula" not in providers.plan(p, tmp_path)["answer"]
    plan["virtio_iso"] = str(tmp_path / "missing.iso")
    with pytest.raises(ValueError, match="virtio-win"):
        target.seed_iso(plan, tmp_path)


def test_windows_driver_media_and_setup_key(tmp_path, monkeypatch):
    from pathlib import Path

    from rtd_vw import answers

    media = tmp_path / "trusted.iso"
    media.touch()
    extracted = []

    def extract(args):
        assert args[0] == "xorriso" and args[-3] == "-extract"
        extracted.append(args[-2])
        Path(args[-1]).write_bytes(b"sample")

    monkeypatch.setattr(target, "run", extract)
    files = target.windows_agent_files(
        {"virtio_iso": str(media), "version": "11"}, tmp_path
    )
    assert "/vioserial/w11/amd64/vioser.inf" in extracted
    assert "/guest-agent/qemu-ga-x86_64.msi" in extracted
    script = Path(files[-1]).read_text()
    assert "pnputil /add-driver" in script and "/qn /norestart" in script
    p = guest("windows", "11")
    key = "AAAAA-BBBBB-CCCCC-DDDDD-EEEEE"
    xml = ET.fromstring(answers.windows(p, accepted=True, index=2, product_key=key))
    assert xml.findtext(".//{*}ProductKey/{*}Key") == key
    assert "ProductKey" not in answers.windows(p, accepted=True, index=2)
    with pytest.raises(ValueError, match="five groups"):
        answers.windows(p, accepted=True, index=2, product_key="<bad>")


def test_rhel_consent_not_inferred_from_script_trust(tmp_path, monkeypatch):
    monkeypatch.setattr(providers, "password", lambda _: "example")
    p = guest("rhel", "9", preset="rhel-workstation")
    assert "eula --agreed" not in providers.plan(p, tmp_path, trust=True)["answer"]
    assert "eula --agreed" in providers.plan(p, tmp_path, accept_license=True)["answer"]


def test_tumbleweed_starts_network_before_online_repo(tmp_path, monkeypatch):
    monkeypatch.setattr(providers, "password", lambda _: "example")
    p = guest("opensuse", "tumbleweed", preset="opensuse-kde")
    plan = providers.plan(p, tmp_path)
    args = target.command(plan | {"uri": "qemu:///session"}, p.media, "answer.iso")
    assert "ifcfg=*=dhcp" in args[-1]
    assert "autoyast=label://RTDSETUP/autoyast.xml" in args[-1]
    assert "--noreboot" in args
    assert "touch /etc/rtd-installed" in ET.fromstring(plan["answer"]).findtext(
        ".//{*}post-scripts/{*}script/{*}source"
    )
    assert not target.builtin_autoyast(plan | {"custom_answer": True})


def test_yast_restores_empty_tray_and_checks_second_stage(monkeypatch):
    from unittest.mock import Mock, call

    dom = Mock()
    dom.XMLDesc.return_value = """<domain><devices>
        <disk device="cdrom"><source file="/answers.iso"/></disk>
        <disk device="cdrom"><target dev="sdb"/></disk>
        </devices></domain>"""
    target.restore_install_dvd(dom, "/dvd.iso")
    xml, flags = dom.updateDeviceFlags.call_args.args
    disk = ET.fromstring(xml)
    assert flags == target.libvirt.VIR_DOMAIN_AFFECT_CONFIG
    assert disk.find("target").get("dev") == "sdb"
    assert disk.find("source").get("file") == "/dvd.iso"
    agent = Mock(side_effect=[target.libvirt.libvirtError("not ready"), 5, None])
    monkeypatch.setattr(target, "agent", agent)
    monkeypatch.setattr(target.time, "sleep", lambda _: None)
    target.wait_for_install(
        dom, {"distribution": "opensuse", "answer_name": "autoyast.xml"}, lambda _: None
    )
    opened = call(dom, "file-open", path="/etc/rtd-installed", mode="r")
    assert agent.call_args_list == [opened, opened, call(dom, "file-close", handle=5)]


def test_agent_missing_marker_is_retryable(monkeypatch):
    monkeypatch.setattr(
        target.libvirt_qemu,
        "qemuAgentCommand",
        lambda *_: '{"error":{"class":"GenericError"}}',
    )
    with pytest.raises(target.libvirt.libvirtError):
        target.agent(None, "file-open", path="/etc/rtd-installed", mode="r")


def test_yast_does_not_skip_jobs_when_agent_disables_exec(monkeypatch):
    p = {"answer_name": "autoyast.xml", "post_install": [{"type": "bash"}]}

    def info(dom, action):
        assert action == "info"
        return {"supported_commands": [{"name": "guest-exec", "enabled": False}]}

    monkeypatch.setattr(target, "agent", info)
    with pytest.raises(RuntimeError, match="Post-install scripts were not run"):
        target.verify(None, p, lambda _: None, ready=True)


@pytest.mark.parametrize(
    "dist,version,preset,expected",
    [
        ("ubuntu", "24.04", "ubuntu-graphical", "desktop"),
        ("ubuntu", "24.04", "ubuntu-minecraft", "headless"),
        ("debian", "13", "debian-minimal", "headless"),
        ("fedora", "44", "fedora-kde", "vdi"),
        ("opensuse", "tumbleweed", "opensuse-kde", "vdi"),
        ("opensuse", "16.0", "opensuse-kde", "vdi"),
        ("zorin", "18.1", "zorin-core", "vdi"),
    ],
)
def test_guest_tools_before_template_verification(
    dist, version, preset, expected, tmp_path, monkeypatch
):
    from unittest.mock import Mock
    import base64
    import subprocess

    monkeypatch.setattr(providers, "password", lambda _: "example")
    p = guest(dist, version, preset=preset, rtd_tools="auto")
    plan = providers.plan(p, tmp_path)
    assert plan["tools_profile"] == expected
    command = providers.tools_install(p)
    subprocess.run(["bash", "-n"], input=command, text=True, check=True)
    artifact = plan.get("tools_install") or plan.get("answer") or plan.get("seed")
    if dist == "ubuntu":
        import yaml

        commands = yaml.safe_load(artifact)["autoinstall"]["late-commands"]
        artifact = next(item[-1] for item in commands if isinstance(item, list) and "rtd-me.sh.cmd" in item[-1])
        assert artifact == command
    assert "--profile " + expected in artifact
    assert ("--handoff oem" if expected == "headless" else "guest_setup.py stage") in artifact
    assert "sha256sum" in artifact
    monkeypatch.setattr(target, "execute", lambda *_args: 0)
    monkeypatch.setattr(
        target,
        "agent",
        Mock(side_effect=[1, {"buf-b64": base64.b64encode(b"incorrect")}, None]),
    )
    with pytest.raises(RuntimeError, match="profile"):
        target.verify(None, plan, lambda *_: None, ready=True)


@pytest.mark.parametrize(
    "dist,version,preset",
    [
        ("debian", "13", "debian-gnome"),
        ("debian", "13", "debian-minimal"),
        ("kali", "rolling", "kali-standard"),
    ],
)
def test_preseed_installs_bootstrap_dependencies_before_late_command(
    dist, version, preset
):
    import subprocess

    p = guest(
        dist,
        version,
        preset=preset,
        rtd_tools="auto",
        user_group="sudo",
        ssh_keys=["ssh-ed25519 YWJj lab"],
    )
    answer = providers.debian(p, "test")
    assert answer.count("d-i apt-setup/disable-cdrom-entries boolean true") == 1
    packages = next(
        line.split()[3:]
        for line in answer.splitlines()
        if line.startswith("d-i pkgsel/include ")
    )
    assert set(packages) >= {"git", "python3", "curl", "sudo", "ca-certificates"}
    if p.vdi:
        assert {"libarchive-tools", "gir1.2-gtk-3.0", "python3-gi"} <= set(packages)
    else:
        assert "libarchive-tools" not in packages
    assert len(packages) == len(set(packages))
    late = answer.split("d-i preseed/late_command string ", 1)[1].splitlines()[0]
    assert late.startswith("set -e;") and "apt-get update" not in late
    assert (
        late.index("rtd-me.sh.cmd")
        < late.index("authorized_keys")
        < late.index("touch /target/etc/rtd-installed")
    )
    subprocess.run(["sh", "-n"], input=late, text=True, check=True)
    no_tools = providers.debian(p.model_copy(update={"rtd_tools": "off"}), "test")
    assert "rtd-me.sh.cmd" not in no_tools


@pytest.mark.parametrize(
    "system,version,layout,expected",
    [
        ("debian", "13", "home", "partman-auto/choose_recipe select home"),
        ("debian", "13", "lvm", "partman-auto/method string lvm"),
        ("kali", "rolling", "lvm", "partman-lvm/confirm_nooverwrite boolean true"),
        ("ubuntu", "26.04", "lvm", "name: lvm"),
        ("fedora", "45", "plain", "autopart --type=plain"),
        ("rhel", "9", "lvm", "autopart --type=lvm"),
    ],
)
def test_install_disk_layout(system, version, layout, expected):
    p = guest(system, version, disk_layout=layout)
    assert profile.parse(profile.dump(p)) == p
    assert expected in providers.RENDERERS[system](p)


def test_installer_rejects_unsupported_layout():
    with pytest.raises(ValueError, match="disk layout"):
        guest("windows", "11", disk_layout="lvm")
