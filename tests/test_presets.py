#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  test_presets.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      Check RTD migration and answer generation with synthetic credentials only.
#:: Value:        Catch regressions in preset handling before deployment.
#:: Usage:        Run from the checkout as a normal user, without sudo.
#:: Examples:     .venv/bin/python -m pytest -q tests/test_presets.py
#:: Dependencies: Workstation test environment, pytest and the dependencies in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""Check RTD migration and answer generation with synthetic credentials only."""

import base64
import hashlib
import json
import xml.etree.ElementTree as ET

import pytest
import yaml

from rtd_vw import legacy, presets, profile, providers, target


@pytest.fixture
def home(tmp_path, monkeypatch):
    # Use a temporary account for migration settings.
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.delenv("_OEM_USER_VM_PREFERENCES", raising=False)
    cfg = tmp_path / ".config/rtd/build_defaults.inf"
    cfg.parent.mkdir(parents=True)
    cfg.touch(mode=0o600)
    (tmp_path / ".ssh").mkdir()
    return cfg


def test_import_account_and_crypt_hash(home, tmp_path):
    # Import a legacy account without exposing a stored password hash.
    saved = "$6$random$" + "a" * 86
    home.write_text(
        "Preference_InitialUser=labuser\nPreference_InitialUserFullName=Lab User\nPreference_InitialUserGroup=sudo\nPreference_InitialUserPassword="
        + saved
        + "\nPreference_InitialLanguage=sv_SE\nPreference_InitialLanguageEncoding=Europe/Stockholm\nPreference_InitialTimeZone=loader\nPreference_InitialKeyboardLayout=se\n"
    )
    data = legacy.account({})
    assert data["locale"] == "sv_SE.UTF-8" and data["timezone"] == "Europe/Stockholm"
    assert data["password_ref"] == legacy.REFERENCE and data["keyboard"] == "se"
    p = profile.Profile(schema_version=1, name="lab", **data)
    assert saved not in profile.dump(p) and saved not in providers.ubuntu(p)
    plan = providers.plan(p, tmp_path)
    identity = yaml.safe_load(plan["seed"])["autoinstall"]["identity"]
    assert identity == dict(
        hostname="lab", username="labuser", realname="Lab User", password=saved
    )
    with pytest.raises(ValueError, match="Windows requires"):
        providers.plan(p.model_copy(update={"distribution": "windows"}), tmp_path)
    home.write_text("Preference_InitialUserPassword=sample=a=b\n")
    assert legacy.password() == "sample=a=b"


def test_public_files_only(home, tmp_path):
    # Exclude private key material when collecting public credentials.
    ssh = tmp_path / ".ssh"

    def key(byte):
        # Supply the test credential reference.
        blob = b"\0\0\0\x0bssh-ed25519\0\0\0\x20" + byte * 32
        return "ssh-ed25519 " + base64.b64encode(blob).decode()

    (ssh / "id_ed25519.pub").write_text(key(b"a") + " local user\n")
    (ssh / "backup.pub").write_text(key(b"a") + " duplicate\n" + key(b"b"))
    (ssh / "id_rsa").write_text(key(b"c"))
    (ssh / "link.pub").symlink_to(ssh / "id_rsa")
    (ssh / "fake.pub").write_text(
        "-----BEGIN OPENSSH PRIVATE KEY-----\nssh-ed25519 broken"
    )

    for path in ssh.glob("*.pub"):
        if not path.is_symlink():
            path.chmod(0o644)

    assert legacy.public_keys() == [key(b"a"), key(b"b")]
    assert legacy.account({})["ssh_keys"] == [key(b"a")]
    home.write_text(
        "Preference_CopySSHKey=NO\nPreference_InitialUser=$(touch SHOULD_NOT_RUN)\n"
    )
    assert legacy.account({"username": "normal", "ssh_keys": []}) == dict(
        username="normal", ssh_keys=[]
    )


@pytest.mark.parametrize("key", presets.CATALOG)
def test_rtd_recipe(key, tmp_path, monkeypatch):
    # Translate a menu recipe into guest provisioning choices.
    recipe = presets.CATALOG[key]
    version = recipe.version or {
        "ubuntu": "24.04",
        "debian": "13",
        "fedora": "44",
        "rhel": "9",
        "zorin": "17",
        "kali": "rolling",
    }.get(recipe.distribution)
    p = profile.Profile(
        schema_version=1,
        name="lab",
        distribution=recipe.distribution,
        version=version,
        preset=key,
        template_role=recipe.role,
        media="/install.iso",
        sha256="b" * 64,
    )
    assert profile.parse(profile.dump(p)) == p
    monkeypatch.setattr(providers, "password", lambda _: "test-only")
    plan = providers.plan(p, tmp_path)
    doc = plan.get("answer", plan.get("seed"))
    assert "test-only" not in doc
    assert all(package in doc for package in recipe.packages)
    if recipe.environment:
        assert recipe.environment in doc
    if key.endswith("minecraft"):
        assert "sha256sum" in doc and "rtd-minecraft-server" in doc
    if recipe.distribution == "ubuntu":
        packages = yaml.safe_load(doc)["autoinstall"]["packages"]
        assert ("ubuntu-desktop" in packages) == (key == "ubuntu-gnome")
    if plan["answer_name"].endswith(".xml"):
        ET.fromstring(doc)
    if plan["answer_name"] == "agama.json":
        json.loads(doc)
    seed = (
        "aux.iso"
        if plan["answer_name"].endswith((".xml", ".json", "user-data"))
        else None
    )
    args = target.command(
        plan | dict(uri="qemu:///session"),
        p.media,
        seed,
        tmp_path / plan["answer_name"],
    )
    assert "--unattended" not in args and "test-only" not in str(args)
    if recipe.distribution in ("fedora", "rhel"):
        desktop = recipe.role == "vdi"
        assert ("inst.graphical" in args[-1]) == desktop
        assert ("inst.cmdline" in args[-1]) != desktop
        assert ("graphical" in doc.splitlines()) == desktop
        assert ("cmdline" in doc.splitlines()) != desktop
    if recipe.role == "vdi":
        assert "console=ttyS0" not in " ".join(args)


def test_tumbleweed_catalog(tmp_path, monkeypatch):
    # Resolve the rolling openSUSE entry from the release catalog.
    monkeypatch.setenv("HOME", str(tmp_path))
    digest = hashlib.sha256(b"image").hexdigest()

    def fetch(url, path, report):
        # Return the fixture payload without a network request.
        assert url.startswith("https://download.opensuse.org/tumbleweed/iso/")
        if url.endswith("sha256"):
            path.write_text(
                digest + "  openSUSE-Tumbleweed-DVD-x86_64-Snapshot20261216-Media.iso\n"
            )
        else:
            path.write_bytes(b"image")

    monkeypatch.setattr(target, "fetch", fetch)
    p = profile.Profile(
        schema_version=1,
        name="vm",
        distribution="opensuse",
        version="tumbleweed",
        preset="opensuse-kde",
    )
    assert (
        target.acquire(p.model_dump(), tmp_path, lambda *_: None).name
        == "openSUSE-Tumbleweed-DVD-x86_64-Snapshot20261216-Media.iso"
    )


def test_rtd_names_and_reserved_clone_prefix():
    # Check RTD names and reserved clone prefix.
    from rtd_vw import services

    p = profile.Profile(schema_version=1, name="Lab", template_role="server")
    assert p.name == "Template_Ubuntu_Server_Lab"
    assert p.hostname == "Template-Ubuntu-Server-Lab"
    assert (
        presets.suggest(
            "Template_Debian_VDI_KDE__base", {"debian-vdi-kde-01"}, clone=True
        )
        == "debian-vdi-kde-02"
    )
    assert presets.suggest("template-Template", set(), clone=True) == "guest-01"
    assert services.clone_name("finance-01") == "finance-01"
    with pytest.raises(ValueError, match="Template"):
        services.clone_name("tEMPlateSomething")


@pytest.mark.parametrize(
    "role,preset,desktop",
    [
        ("none", "debian-cinnamon", True),
        ("vdi", "debian-cinnamon", True),
        ("vdi", "", True),
        ("server", "debian-minimal", False),
        ("none", "", False),
    ],
)
def test_debian_installer_display(tmp_path, monkeypatch, role, preset, desktop):
    # Verify the console options used during a Debian installation.
    monkeypatch.setattr(providers, "password", lambda _: "test-only")
    p = profile.Profile(
        schema_version=1,
        name="lab",
        distribution="debian",
        version="13",
        template_role=role,
        preset=preset,
    )
    plan = providers.plan(p, tmp_path)
    args = target.command(
        plan | {"uri": "qemu:///session"}, "/debian.iso", pw=tmp_path / "preseed.cfg"
    )
    location = args[args.index("--location") + 1]
    boot = args[args.index("--extra-args") + 1]
    assert "kernel=install.amd/vmlinuz" in location
    assert ("initrd=install.amd/gtk/initrd.gz" in location) == desktop
    assert ("console=ttyS0" not in boot) == desktop
    assert "auto=true priority=critical" in boot and "console=tty0" in boot
    assert args[args.index("--initrd-inject") + 1].endswith("preseed.cfg")
    if preset == "debian-cinnamon":
        assert "task-cinnamon-desktop" in plan["answer"]


def test_ubuntu_desktop_media_separate_from_server(tmp_path, monkeypatch):
    # Check Ubuntu desktop media separate from server.
    def fetch(url, path, report):
        # Simulate retrieval from the configured source.
        if path.name == "SHA256SUMS":
            path.write_text(
                "a" * 64
                + " *ubuntu-24.04.5-live-server-amd64.iso\n"
                + "b" * 64
                + " *ubuntu-24.04.5-desktop-amd64.iso\n"
            )

    monkeypatch.setattr(target, "fetch", fetch)
    monkeypatch.setattr(target, "run", lambda args: None)
    monkeypatch.setattr(providers, "password", lambda _: "test-only")

    for preset, digest in [
        ("ubuntu-gnome", "b"),
        ("ubuntu-kde", "a"),
        ("ubuntu-server", "a"),
    ]:
        p = profile.Profile(schema_version=1, name="test", preset=preset)
        data = providers.plan(p, tmp_path)
        url, checksum = target.resolve_media(data, tmp_path, tmp_path, lambda *_: None)
        assert checksum == digest * 64
        assert ("-desktop-" in url) == (preset == "ubuntu-gnome")
        iso = tmp_path / (checksum + ".iso")
        iso.touch()
        iso.with_suffix(".json").write_text(json.dumps(target.media_metadata(data)))
        assert target.cached_offline(data, tmp_path, lambda *_: None)[0] == str(iso)
