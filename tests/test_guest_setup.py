#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  test_guest_setup.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      Exercise the guest-side first-login contract without touching a host login
#::               manager.
#:: Value:        Catch regressions in guest setup before deployment.
#:: Usage:        Run from the checkout as a normal user, without sudo.
#:: Examples:     .venv/bin/python -m pytest -q tests/test_guest_setup.py
#:: Dependencies: Workstation test environment, pytest and the dependencies in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""Exercise the guest-side first-login contract without touching a host login manager."""

import json
import shlex
import subprocess

import pytest
import yaml

from rtd_vw import presets, profile, providers, target


@pytest.mark.parametrize(
    "key", [k for k, r in presets.CATALOG.items() if r.distribution != "windows"]
)
def test_linux_handoffs(key, tmp_path, monkeypatch):
    # Exercise the guest-side handoff on the supported Linux families.
    recipe = presets.CATALOG[key]
    version = recipe.version or {"ubuntu": "26.04", "debian": "13", "fedora": "44"}.get(
        recipe.distribution, "10"
    )
    monkeypatch.setattr(providers, "password", lambda _: "only-a-test")

    for role in ("none", recipe.role):
        p = profile.Profile(
            schema_version=1,
            name="lab",
            distribution=recipe.distribution,
            version=version,
            username="alice",
            preset=key,
            template_role=role,
            media="/install.iso",
            sha256="d" * 64,
            rtd_tools="auto",
        )
        plan = providers.plan(p, tmp_path, accept_license=True)
        hook = providers.tools_install(p)
        assert hook.count("RTD-Setup/main/rtd-me.sh.cmd") == 1
        assert "git " not in hook and "sha256sum" not in hook
        if "seed" in plan:
            commands = yaml.safe_load(plan["seed"])["autoinstall"]["late-commands"]
            command = next(item for item in commands if "RTD-Setup/main" in item)
            assert shlex.split(command)[-1] == hook
        else:
            assert hook in plan["answer"]
        subprocess.run(["bash", "-n"], input=hook, text=True, check=True)
        if recipe.role == "server" and key != "ubuntu-graphical":
            assert "--components core --handoff oem --profile headless" in hook
            assert "guest_setup" not in hook and "desktop_setup" not in plan
            continue
        assert plan["desktop_setup"]
        assert "--components core,desktop --handoff workstation" in hook
        assert "rtd-oem-enable-config.sh" not in hook
        assert f"--guest-user alice --first-login {key}" in hook
        assert ("--on-clone" in hook) == (role != "none")
        assert "'" not in hook  # d-i and Ubiquity single-quote the shell command
        assert len(hook) < 550
        assert not any(
            token in hook for token in ("base64", "gzip", "guest_setup", "python3")
        )
        assert "yad" not in providers.packages(p)


def test_verify_rejects_staging_as_success_on_vm(monkeypatch):
    # Check verify rejects staging as success on VM.
    monkeypatch.setattr(target, "guest_receipt", lambda dom, name: b"staged:alice")
    with pytest.raises(RuntimeError, match="not confirmed"):
        target.verify_desktop(None, {"username": "alice"}, lambda msg: None)
    target.verify_desktop(
        None, {"username": "alice", "template_role": "vdi"}, lambda msg: None
    )


@pytest.mark.parametrize(
    "distribution,version",
    [
        ("ubuntu", "22.04"),
        ("ubuntu", "24.04"),
        ("ubuntu", "26.04"),
        ("debian", "13"),
        ("kali", "rolling"),
        ("fedora", "44"),
        ("rhel", "10"),
        ("opensuse", "15.6"),
        ("opensuse", "16.0"),
        ("opensuse", "tumbleweed"),
        ("sles", "15.6"),
        ("zorin", "18.1"),
    ],
)
def test_custom_vdi_without_recipe(distribution, version, tmp_path, monkeypatch):
    # Build a desktop template without relying on a catalog preset.
    monkeypatch.setattr(providers, "password", lambda _: "only-a-test")
    p = profile.Profile(
        schema_version=1,
        name="lab",
        distribution=distribution,
        version=version,
        username="builder",
        template_role="vdi",
        media="/install.iso",
        sha256="d" * 64,
        rtd_tools="auto",
    )
    plan = providers.plan(p, tmp_path, accept_license=True)
    artifact = plan.get("answer") or plan["seed"]
    session = {
        "ubuntu": "ubuntu-gnome",
        "kali": "kali-standard",
        "zorin": "zorin-core",
    }.get(distribution, "gnome")
    assert f"--guest-user builder --first-login {session} --on-clone" in " ".join(
        artifact.split()
    )
    if distribution == "kali":
        assert "kali-desktop-xfce" in artifact
    if distribution == "opensuse" and version == "16.0":
        assert "tools_install" not in plan and plan["first_boot_setup"]
        post = json.loads(plan["answer"])["scripts"]["post"][0]
        assert post["chroot"] and "rtd-bootstrap.service" in post["content"]
        assert providers.tools_install(p) in post["content"]

    for tools in ("off", "headless"):
        p.rtd_tools = tools
        assert "guest_setup" not in providers.tools_install(p)
        assert not providers.desktop_setup(p)


def test_sway_login_includes_and_enables_a_greeter():
    p = profile.Profile(
        schema_version=1,
        name="sway",
        distribution="fedora",
        version="44",
        preset="fedora-sway",
        username="alice",
        rtd_tools="auto",
        media="/install.iso",
        sha256="d" * 64,
    )
    assert {"sddm", "sway-config-fedora"} <= set(providers.packages(p))
    assert "services --enabled=sshd,qemu-guest-agent,sddm" in providers.fedora(p)
    p.rtd_tools = "off"
    assert "sddm" not in providers.fedora(p)


def test_setup_owns_group_and_login_when_enabled():
    p = profile.Profile(
        schema_version=1,
        name="desk",
        distribution="ubuntu",
        version="24.04",
        preset="ubuntu-gnome",
        username="alice",
        user_group="lab",
        rtd_tools="auto",
    )
    commands = yaml.safe_load(providers.ubuntu(p))["autoinstall"]["late-commands"]
    assert (
        "--guest-user alice --guest-group lab --first-login ubuntu-gnome" in commands[1]
    )
    assert not any("usermod" in command for command in commands)
    p.rtd_tools = "off"
    assert "usermod -aG lab alice" in " ".join(providers.ubuntu(p).split())


def test_repair_uses_the_same_bootstrap_without_installing_an_os():
    # Check repair uses the same bootstrap without installing an os.
    p = profile.Profile(
        schema_version=1,
        name="suse-lab",
        distribution="opensuse",
        version="tumbleweed",
        username="alice",
        preset="opensuse-gnome",
        rtd_tools="auto",
    )
    script = providers.suse_repair(p)
    subprocess.run(["bash", "-n"], input=script, text=True, check=True)
    assert "systemd-detect-virt --vm" in script and "SUDO_USER" in script
    assert "workstation-login-used" in script and "rtd-bootstrap.service" in script
    assert providers.tools_install(p) in script
    refresh = script.split("if [ -e /etc/rtd-installed ]", 1)[1].split("exit 0", 1)[0]
    assert providers.setup_command("--update --handoff tools-only") in refresh
    assert "unix-user:alice" in refresh and "git " not in refresh
    assert "rtd-first-login" not in refresh and "rtd-bootstrap.service" not in refresh

    for term in (
        "<partitioning",
        "user_password",
        "sudoers.d",
        "systemctl reboot",
        "keyring://",
    ):
        assert term not in script

    for change in (
        {"template_role": "vdi"},
        {"rtd_tools": "off"},
        {"distribution": "ubuntu"},
    ):
        with pytest.raises(ValueError):
            providers.suse_repair(p.model_copy(update=change))
