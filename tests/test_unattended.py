#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  test_unattended.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      Regression checks for prompts and first-boot dependencies seen in installer
#::               trials.
#:: Value:        Catch regressions in unattended before deployment.
#:: Usage:        Run from the checkout as a normal user, without sudo.
#:: Examples:     .venv/bin/python -m pytest -q tests/test_unattended.py
#:: Dependencies: Workstation test environment, pytest and the dependencies in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""Regression checks for prompts and first-boot dependencies seen in installer trials."""

import xml.etree.ElementTree as ET

import pytest

from rtd_vw import profile, providers, services, target


def guest(distribution, version, **options):
    # Build an unattended guest profile.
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
    # Check preseed installer and desktop keyboard.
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
    # Supply installer answers that prevent interactive Ubiquity prompts.
    doc = providers.zorin(guest("zorin", "18.1"), "example")
    assert "deb.debian.org" not in doc

    for question in ("download_updates", "use_nonfree", "minimal_install"):
        assert f"ubiquity ubiquity/{question} boolean false" in doc

    assert "ubiquity ubiquity/reboot boolean true" in doc
    assert "DEBIAN_FRONTEND=noninteractive" in doc


def test_fedora_generic_vdi_and_server():
    # Compare Fedora defaults for ordinary, VDI and server deployments.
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
    # Check autoyast targets only the os disk.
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
    # Check license requires explicit deployment choice.
    monkeypatch.setattr(services.store, "hosts", lambda: {"local": "qemu:///session"})
    p = guest(dist, version)
    with pytest.raises(ValueError, match="license"):
        services.submit(p)


def test_windows_setup_edition_and_agent(tmp_path, monkeypatch):
    # Select the intended Windows edition and prepare guest agent setup.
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
    # Check Windows driver media and setup key.
    from pathlib import Path

    from rtd_vw import answers

    media = tmp_path / "trusted.iso"
    media.touch()
    extracted = []

    def extract(args):
        # Extract the generated installer content.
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
    # Check rhel consent not inferred from script trust.
    monkeypatch.setattr(providers, "password", lambda _: "example")
    p = guest("rhel", "9", preset="rhel-workstation")
    assert "eula --agreed" not in providers.plan(p, tmp_path, trust=True)["answer"]
    assert "eula --agreed" in providers.plan(p, tmp_path, accept_license=True)["answer"]


def test_tumbleweed_starts_network_before_online_repo(tmp_path, monkeypatch):
    # Check tumbleweed starts network before online repo.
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
    # Check yast restores empty tray and checks second stage.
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
    # Check agent missing marker is retryable.
    monkeypatch.setattr(
        target.libvirt_qemu,
        "qemuAgentCommand",
        lambda *_: '{"error":{"class":"GenericError"}}',
    )
    with pytest.raises(target.libvirt.libvirtError):
        target.agent(None, "file-open", path="/etc/rtd-installed", mode="r")


def test_yast_does_not_skip_jobs_when_agent_disables_exec(monkeypatch):
    # Check yast does not skip jobs when agent disables exec.
    p = {"answer_name": "autoyast.xml", "post_install": [{"type": "bash"}]}

    def info(dom, action):
        # Supply the requested guest information.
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
    # Check guest tools before template verification.
    import base64
    import subprocess
    from unittest.mock import Mock

    monkeypatch.setattr(providers, "password", lambda _: "example")
    p = guest(dist, version, preset=preset, rtd_tools="auto")
    plan = providers.plan(p, tmp_path)
    assert plan["tools_profile"] == expected
    command = providers.tools_install(p)
    subprocess.run(["bash", "-n"], input=command, text=True, check=True)
    artifact = plan.get("answer") or plan.get("seed")
    if dist == "ubuntu":
        import yaml

        commands = yaml.safe_load(artifact)["autoinstall"]["late-commands"]
        artifact = next(
            item[-1]
            for item in commands
            if isinstance(item, list) and "rtd-me.sh.cmd" in item[-1]
        )
        assert artifact == command
    assert "--profile " + expected in artifact
    assert (
        "--handoff oem" if expected == "headless" else "guest_setup.py stage"
    ) in artifact
    assert (
        command.count(
            "https://raw.githubusercontent.com/vonschutter/RTD-Setup/main/rtd-me.sh.cmd"
        )
        == 1
    )
    assert "curl " in command and "bash rtd-me.sh.cmd --auto" in command
    assert all(
        token not in command
        for token in ("git ", "RTD-Setup.git", "sha256sum", "rev-parse")
    )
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
    # Check preseed installs bootstrap dependencies before late command.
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
    assert set(packages) >= {"curl", "sudo", "ca-certificates"}
    assert not {"git", "python3"} & set(packages)
    # Setup resolves runtime capabilities, not the distribution answer.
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
    # Match the unattended partition instructions to the requested layout.
    p = guest(system, version, disk_layout=layout)
    assert profile.parse(profile.dump(p)) == p
    assert expected in providers.RENDERERS[system](p)


def test_installer_rejects_unsupported_layout():
    # Check installer rejects unsupported layout.
    with pytest.raises(ValueError, match="disk layout"):
        guest("windows", "11", disk_layout="lvm")


@pytest.mark.parametrize(
    "dist,release,preset",
    [
        ("opensuse", "tumbleweed", "opensuse-gnome"),
        ("opensuse", "tumbleweed", "opensuse-kde"),
        ("opensuse", "15.6", ""),
        ("sles", "15.6", ""),
        ("opensuse", "16.0", "opensuse-gnome"),
        ("opensuse", "16.1", "opensuse-kde"),
    ],
)
@pytest.mark.parametrize("role", ["none", "vdi"])
def test_suse_tools_run_after_boot_not_during_install(
    dist, release, preset, role, tmp_path, monkeypatch
):
    # Check SUSE tools run after boot not during install.
    import json
    import subprocess

    monkeypatch.setattr(providers, "password", lambda _: "only-a-test")
    p = guest(
        dist,
        release,
        preset=preset,
        template_role=role,
        rtd_tools="auto",
        username="tester",
    )
    plan = providers.plan(p, tmp_path, accept_license=True)
    assert plan["first_boot_setup"] and "tools_install" not in plan
    if plan["answer_name"] == "agama.json":
        obj = json.loads(plan["answer"])
        (post,) = obj["scripts"]["post"]
        assert post["chroot"]
        script = post["content"]
        assert "git-core" not in obj["software"]["packages"]
    else:
        xml = ET.fromstring(plan["answer"])
        assert xml.findtext(".//{*}second_stage") == "false"
        assert xml.find(".//{*}post-scripts") is None
        assert xml.findtext(".//{*}chrooted") == "true"
        script = xml.findtext(".//{*}chroot-scripts/{*}script/{*}source")
        selected = {x.text for x in xml.findall(".//{*}packages/{*}package")}
        assert {
            "curl",
            "ca-certificates",
            "qemu-guest-agent",
            "spice-vdagent",
        } <= selected
        assert not {"git-core", "python3", "python3-gobject-Gdk"} & selected
        if release == "tumbleweed" and preset == "opensuse-gnome":
            assert not {"sassc", "glib2-devel"} & selected
            assert "arc-theme" not in selected
    assert not target.needs_yast_dvd(plan)
    assert "polkit.addAdminRule(" in script
    assert 'subject.local && subject.active && subject.user === "tester"' in script
    assert 'return ["unix-user:tester"]' in script
    assert "polkit.Result.YES" not in script and "NOPASSWD" not in script
    before, boot = script.split("<<'RTD_BOOT'\n")
    bootstrap, after = boot.split("\nRTD_BOOT\n")

    for code in (script, bootstrap):
        subprocess.run(["bash", "-n"], input=code, text=True, check=True)

    assert "git " not in before + after
    assert (
        "After=network-online.target" in after
        and "Before=display-manager.service" in after
    )
    assert "ConditionPathExists=!/etc/rtd-installed" in after
    assert "id tester" in bootstrap and "RTD-Setup/main/rtd-me.sh.cmd" in bootstrap
    assert "git-core" not in bootstrap and "zypper " not in bootstrap
    assert ("start --no-block rtd-first-login.service" in bootstrap) == (
        role == "none" and plan.get("desktop_setup", False)
    )
    assert bootstrap.index("rtd-me.sh.cmd") < bootstrap.index("/etc/rtd-installed")
    assert "failed:$phase" in bootstrap


def test_suse_reads_only_boot_receipts_for_verification(monkeypatch):
    # Check SUSE reads only boot receipts for verification.
    from unittest.mock import Mock

    read = Mock(
        side_effect=[
            target.libvirt.libvirtError("not booted"),
            b"tools",
            b"tools",
            b"complete",
            b"vdi",
            b"started:tester",
        ]
    )
    monkeypatch.setattr(target, "guest_file", read)
    monkeypatch.setattr(
        target, "execute", lambda *a: pytest.fail("guest-exec disabled")
    )
    monkeypatch.setattr(target.time, "sleep", lambda delay: None)
    events = []
    target.verify(
        None,
        dict(
            distribution="opensuse",
            username="tester",
            first_boot_setup=True,
            desktop_setup=True,
            tools_profile="vdi",
            post_install=[],
            baseline_snapshot=False,
        ),
        events.append,
    )
    assert [c.args[1] for c in read.call_args_list] == [
        "/etc/rtd-bootstrap-status"
    ] * 4 + ["/etc/rtd-installed", "/etc/rtd-desktop-status"]
    assert sum("Installing RTD tools" in line for line in events) == 1


def test_suse_reports_setup_failure_without_waiting_for_timeout(monkeypatch):
    # Check SUSE reports setup failure without waiting for timeout.
    monkeypatch.setattr(target, "guest_file", lambda *a: b"failed:tools")
    monkeypatch.setattr(
        target.time, "sleep", lambda delay: pytest.fail("unexpected timeout")
    )
    with pytest.raises(RuntimeError, match="rtd-bootstrap.service"):
        target.wait_for_install(
            None, dict(distribution="opensuse", first_boot_setup=True), lambda *_: None
        )


@pytest.mark.parametrize(
    "outcome,code", [("ok", 0), ("partial", 18), ("empty", 1), ("setup-error", 42)]
)
def test_setup_download_runs_only_after_success_and_cleans_up(tmp_path, outcome, code):
    """Use a fake HTTPS client. No network, guest paths or real installation."""
    import os
    import subprocess

    curl = tmp_path / "curl"
    curl.write_text("""#!/bin/sh
set -eu
while [ "$1" != -o ]; do shift; done
test "$3" = https://raw.githubusercontent.com/vonschutter/RTD-Setup/main/rtd-me.sh.cmd
test "$OUTCOME" != empty || { : > "$2"; exit 0; }
echo 'echo "setup: $*"; if [ "$OUTCOME" = setup-error ]; then exit 42; fi' > "$2"
if [ "$OUTCOME" = partial ]; then exit 18; fi
""")
    curl.chmod(0o755)
    temp = tmp_path / "private downloads"
    temp.mkdir()
    env = dict(
        os.environ, PATH=f"{tmp_path}:/usr/bin:/bin", TMPDIR=str(temp), OUTCOME=outcome
    )
    profile = guest("debian", "13", preset="debian-minimal", rtd_tools="auto")
    for command, args in (
        (
            providers.tools_install(profile),
            "--auto --components core --handoff oem --profile headless",
        ),
        (
            providers.setup_command("--update --handoff tools-only"),
            "--update --handoff tools-only",
        ),
    ):
        result = subprocess.run(
            ["bash", "-c", "trap 'echo outer' EXIT; " + command + "; echo ready"],
            env=env,
            text=True,
            capture_output=True,
            timeout=5,
            check=False,
        )
        assert result.returncode == code, result.stderr
        assert ("setup: " + args in result.stdout) == (outcome in ("ok", "setup-error"))
        assert ("ready" in result.stdout) == (code == 0)
        assert result.stdout.endswith("outer\n")
        assert not list(temp.iterdir())


def test_minecraft_only_still_checks_the_standalone_manager():
    assert "--branch main" in providers.MINECRAFT_MANAGER
    assert "sha256sum" in providers.MINECRAFT_MANAGER
    assert "RTD-Setup" not in providers.MINECRAFT_MANAGER
