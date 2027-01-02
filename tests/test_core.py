#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  test_core.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      Exercise plans and service boundaries without modifying real guests.
#:: Value:        Catch regressions in the shared provisioning services before deployment.
#:: Usage:        Run from the checkout as a normal user, without sudo.
#:: Examples:     .venv/bin/python -m pytest -q tests/test_core.py
#:: Dependencies: Workstation test environment, pytest and the dependencies in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""Exercise plans and service boundaries without modifying real guests."""

import base64
import hashlib
import json
from pathlib import Path

import libvirt
import pytest
import yaml

from rtd_vw import profile, providers, services, store, target, transport


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    # Redirect workstation state to the test account.

    for name, value in [
        ("ROOT", tmp_path),
        ("SCRIPTS", tmp_path / "scripts"),
        ("PROFILES", tmp_path / "profiles"),
    ]:
        monkeypatch.setattr(store, name, value)

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    return tmp_path


def guest(**values):
    # Build a guest profile with selected overrides.
    return profile.Profile.model_validate(
        dict(schema_version=1, name="lab", password_ref="keyring://rtd/lab") | values
    )


@pytest.mark.parametrize(
    "bad",
    [
        dict(username="operator"),
        dict(name="-flag"),
        dict(network="a,mac=bad"),
        dict(cores=-1),
        dict(password="secret"),
        dict(password_ref="plaintext"),
        dict(packages=[";shutdown"]),
        dict(media="http://host/example.iso"),
        dict(media="/tmp/other.iso"),
        dict(timezone="invalid/zone"),
    ],
)
def test_reject_unsafe_profile(bad):
    # Reject unsafe fields without echoing credentials in validation errors.
    with pytest.raises(ValueError) as err:
        guest(**bad)
    assert "secret" not in str(err.value)


def test_profile_inheritance(tmp_path):
    # Round-trip an inherited override and reject circular profile references.
    (tmp_path / "base.yaml").write_text(profile.dump(guest()))
    p = profile.parse("extends: base.yaml\ncores: 4", tmp_path)
    assert p.cores == 4 and profile.parse(profile.dump(p)) == p
    (tmp_path / "loop.yaml").write_text("extends: loop.yaml")
    with pytest.raises(ValueError):
        profile.load(tmp_path / "loop.yaml")


@pytest.mark.parametrize(
    "uri",
    [
        "qemu+ssh://-p/system",
        "qemu+ssh://a/system?no_verify=1",
        "qemu+ssh://a:0/system",
        "qemu+ssh://u:p@a/system",
        "test:///default",
        "qemu+ssh://a;whoami/system",
    ],
)
def test_reject_uri(uri):
    # Reject unsupported connection addresses before invoking libvirt.
    with pytest.raises(ValueError):
        transport.address(uri)


def test_ssh():
    # Keep the user and port in SSH arguments and require a verified host key.
    uri = "qemu+ssh://user@server:2222/system"
    assert transport.ssh(uri)[1:] == ["-p", "2222", "user@server"]
    assert transport.target_uri(uri) == "qemu:///system"
    assert "StrictHostKeyChecking=yes" in Path(transport.SSH).read_text()


def test_seed_and_command(tmp_path):
    # Keep the password out of both rendered previews and process arguments.
    p = guest(packages=["git"])
    seed = providers.ubuntu(p, "example-secret")
    assert "example-secret" not in seed
    assert "[REDACTED]" in providers.ubuntu(p)
    doc = yaml.safe_load(seed)["autoinstall"]
    assert doc["identity"]["password"].startswith("$6$")
    assert "qemu-guest-agent" in doc["packages"]
    data = p.model_dump() | dict(id="abc", seed=seed, uri="qemu:///session")
    path = target.seed_iso(data, tmp_path)
    assert path.is_file()
    args = target.command(data, "/tmp/ubuntu.iso", path)
    assert "autoinstall" in args[-1] and "example-secret" not in str(args)


@pytest.mark.parametrize(
    "dist,version",
    [
        ("debian", "12"),
        ("fedora", "41"),
        ("windows", "11"),
        ("opensuse", "15.6"),
        ("sles", "15"),
    ],
)
def test_osinfo_adapter(dist, version):
    # Match installer arguments to the guest distribution and media type.
    data = guest(
        distribution=dist, version=version, media="/media/os.iso", sha256="a" * 64
    ).model_dump()
    args = target.command(
        data | dict(uri="qemu:///system"), data["media"], pw="/private/password"
    )
    assert (
        "--unattended" in args and "admin-password-file=/private/password" in args[-1]
    )
    assert ("--cdrom" in args) == (dist == "windows")


def test_trust(isolated, monkeypatch):
    # Refuse untrusted deployment inputs before contacting the target.
    store.hosts()
    (store.SCRIPTS / "job.sh").write_text("exit 0")
    monkeypatch.setattr(providers, "password", lambda ref: "not-a-real-password")
    p = guest(post_install=[dict(name="test", source="library://scripts/job.sh")])
    with pytest.raises(ValueError):
        providers.plan(p, store.SCRIPTS)
    assert (
        providers.plan(p, store.SCRIPTS, True)["post_install"][0]["content"] == "exit 0"
    )


def test_media_integrity(tmp_path):
    # Accept a matching local image and reject it after its contents change.
    f = tmp_path / "input.iso"
    f.write_bytes(b"local sample")
    data = dict(media=str(f), sha256=hashlib.sha256(f.read_bytes()).hexdigest())
    assert target.acquire(data, tmp_path / "cache", lambda _: None) == f
    f.write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="checksum"):
        target.acquire(data, tmp_path / "cache", lambda _: None)


def test_test_driver_inventory(monkeypatch):
    # Read domains and pools from the libvirt test driver rather than the host.
    monkeypatch.setattr(transport, "connect", lambda _: libvirt.open("test:///default"))
    data = services.inventory("not-a-real-host")
    assert data["vms"][0]["name"] == "test"
    assert data["pools"]


def test_history(isolated):
    # Keep independent task outcomes available after the worker finishes.
    store.add("example", "qemu:///session")
    with pytest.raises(ValueError):
        services.track("example", "operation", lambda: services.valid("-bad"))
    assert store.tasks()[0]["state"] == "failed"
    i = store.start("example", "Test", "1" * 32)
    folder = isolated / "rtd-vw"
    folder.mkdir()
    (folder / ("1" * 32 + ".jsonl")).write_text(
        json.dumps([123, "completed", "Verified"]) + "\n"
    )
    store.sync()
    assert store.tasks(i)[0]["state"] == "completed"


def test_no_false_success(monkeypatch):
    # Report a verification failure instead of announcing a successful deployment.
    monkeypatch.setattr(target, "execute", lambda *_: 1)
    monkeypatch.setattr(target.time, "sleep", lambda _: None)
    with pytest.raises(RuntimeError, match="Cannot verify"):
        target.verify(None, guest().model_dump(), lambda _: None)


def test_metadata_reader(tmp_path, monkeypatch):
    # Recognize a template marked ready for cloning in RTD metadata.
    from rtd_vw import rtd

    monkeypatch.setenv("RTD_VM_TEMPLATE_METADATA_DIR", str(tmp_path))
    (tmp_path / "template.json").write_text(
        json.dumps(
            dict(
                schema="rtd.vm-template.defaults.v1",
                vm_name="Template-Server",
                ready_to_clone=True,
            )
        )
    )
    assert rtd.templates("qemu:///session")["Template-Server"]["ready_to_clone"]


def test_detached_worker(isolated):
    # Follow a worker through its journal independently of the desktop.
    import time

    image = isolated / "fixture.iso"
    image.write_bytes(b"local sample")
    p = guest(media=str(image), sha256=hashlib.sha256(image.read_bytes()).hexdigest())
    i = services.submit(p, download=True)["task"]

    for _ in range(50):
        store.sync()
        if store.tasks(i)[0]["state"] != "running":
            break
        time.sleep(0.1)

    assert store.tasks(i)[0]["state"] == "completed"


@pytest.mark.parametrize(
    "dist,version,filename",
    [("debian", "13", "preseed.cfg"), ("fedora", "41", "ks.cfg")],
)
def test_linux_injection(dist, version, filename, tmp_path, monkeypatch):
    # Verify that each Linux installer receives its native answer filename.
    monkeypatch.setattr(providers, "password", lambda _: "example-secret")
    p = guest(
        distribution=dist,
        version=version,
        media="/media/os.iso",
        sha256="b" * 64,
        packages=["git"],
    )
    plan = providers.plan(p, tmp_path)
    assert "example-secret" not in str(plan)
    assert "qemu-guest-agent" in plan["answer"] and "git" in plan["answer"]
    args = target.command(
        plan | {"uri": "qemu:///session"}, p.media, pw=tmp_path / filename
    )
    assert args[args.index("--initrd-inject") + 1].endswith(filename)
    assert "spice,listen=none" in args


def test_paused_download_cancel(isolated):
    # Allow cancellation while a transfer is paused.
    job = "2" * 32
    (isolated / "rtd-vw").mkdir()
    transport.control("qemu:///session", job, "cancel")
    old = target.os.umask(0o077)
    try:
        target.worker(dict(id=job, download=True))
    finally:
        target.os.umask(old)
    assert transport.events("qemu:///session", job)[-1][1] == "cancelled"


def test_scripts_only_no_password(isolated, monkeypatch):
    # Prepare script-only provisioning without resolving a login password.
    store.hosts()
    (store.SCRIPTS / "job.sh").write_text("exit 0")
    monkeypatch.setattr(transport, "connect", lambda _: libvirt.open("test:///default"))
    plans = []
    monkeypatch.setattr(transport, "launch", lambda _, data: plans.append(data))
    p = guest(
        name="test", post_install=[dict(name="test", source="library://scripts/job.sh")]
    )
    services.submit(p, True, rerun=True)
    assert "password" not in plans[0] and plans[0]["rerun"]


def test_credential_redaction(tmp_path):
    # Keep credential values out of the recorded operation.
    with pytest.raises(ValueError) as raised:
        profile.parse("schema_version: 1\nname: test\npassword: not-to-log")
    assert "not-to-log" not in str(raised.value)


def test_identity_and_state_rechecked_at_dispatch():
    # Check identity and state rechecked at dispatch.
    from unittest.mock import Mock
    from rtd_vw import services

    connection = Mock()
    domain = connection.lookupByUUIDString.return_value
    domain.UUIDString.return_value = "different"
    domain.name.return_value = "vm"
    domain.XMLDesc.return_value = "<domain/>"
    with pytest.raises(ValueError, match="identity"):
        services.domain(connection, "vm", "original", "off")
    domain.UUIDString.return_value = "original"
    domain.info.return_value = (5, 0, 0, 0, 0)
    with pytest.raises(ValueError, match="state"):
        services.domain(connection, "vm", "original", "off")
    assert services.domain(connection, "vm", "original", "start") == domain
    connection.lookupByName.assert_not_called()


def test_bash_launcher_preserves_relative_paths(tmp_path, monkeypatch):
    # Check Bash launcher preserves relative paths.
    import subprocess
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    (tmp_path / "input.yaml").write_bytes(
        (root / "examples/ubuntu-dev.yaml").read_bytes()
    )
    subprocess.run(
        [root / "rtd-workstation", "profile", "validate", "input.yaml"],
        cwd=tmp_path,
        check=True,
    )
    assert not (tmp_path / "data/rtd-vw/history.db").exists()


def test_unconfirmed_launch_reconciles_without_resubmitting(isolated, monkeypatch):
    # Check unconfirmed launch reconciles without resubmitting.
    def interrupted(*args):
        # Interrupt the simulated operation.
        raise RuntimeError("SSH interrupted")

    monkeypatch.setattr(transport, "launch", interrupted)
    with pytest.raises(RuntimeError, match="Submission unconfirmed"):
        services.submit(guest(), download=True)
    assert store.tasks()[0]["state"] == "unconfirmed"
    monkeypatch.setattr(
        transport,
        "event_batch",
        lambda _, jobs: {
            job: [0, 32, [[100, "running", "Downloading"]], True, 0] for job in jobs
        },
    )
    store.sync()
    assert store.tasks()[0]["state"] == "running"


@pytest.mark.parametrize(
    "dist,version,filename",
    [
        ("ubuntu", "24.04", "user-data"),
        ("debian", "13", "preseed.cfg"),
        ("fedora", "44", "kickstart.cfg"),
        ("opensuse", "15.6", "autoyast.xml"),
        ("opensuse", "16.0", "agama.json"),
        ("sles", "15", "autoyast.xml"),
        ("windows", "11", "Autounattend.xml"),
    ],
)
def test_native_answers(dist, version, filename, tmp_path, monkeypatch):
    # Check the generated answer format against the selected operating system.
    import xml.etree.ElementTree as ET

    monkeypatch.setattr(providers, "password", lambda ref: "secret<&>")
    p = guest(
        distribution=dist,
        version=version,
        username="alice",
        locale="de_DE.UTF-8",
        keyboard="de",
        template_role="vdi",
        ssh_keys=["ssh-ed25519 AAAA test"],
        media="/os.iso",
        sha256="b" * 64,
    )
    plan = providers.plan(p, tmp_path, True, commands="echo review")
    assert plan["answer_name"] == filename
    doc = plan.get("answer", plan.get("seed"))
    assert "alice" in doc and "secret<&>" not in doc
    assert plan["post_install"][0]["type"] == (
        "powershell" if dist == "windows" else "bash"
    )
    if filename.endswith(".xml"):
        ET.fromstring(doc)
    if filename == "agama.json":
        data = json.loads(doc)
        assert "sshPublicKeys" not in data["user"] and "root" not in data
        assert data["localization"]["timezone"] == "UTC"
        keys, admin = data["scripts"]["post"]
        assert admin["name"] == "rtd-admin" and admin["chroot"]
        assert "unix-user:alice" in admin["content"]
        assert keys["chroot"] and keys["name"] == "rtd-user-keys"
        assert "/home/alice" in keys["content"]
        assert base64.b64encode(b"ssh-ed25519 AAAA test\n").decode() in keys["content"]
    if filename == "user-data":
        assert (
            yaml.safe_load(doc)["autoinstall"]["ssh"]["authorized-keys"] == p.ssh_keys
        )
    aux = filename.endswith((".xml", ".json")) or filename == "user-data"
    iso = target.seed_iso(plan, tmp_path) if aux else None
    args = target.command(
        plan | dict(uri="qemu:///session"), p.media, iso, tmp_path / filename
    )
    assert f"title={p.name},description=RTD:vdi:{dist}:building" in args
    assert doc not in str(args) and "--unattended" not in args
    if aux:
        assert iso.is_file() and str(iso) in str(args)


def test_bypass_keyring_and_separate_hardware(tmp_path, monkeypatch):
    # Check bypass keyring and separate hardware.
    monkeypatch.setattr(
        providers, "password", lambda *_: pytest.fail("unexpected keyring lookup")
    )
    p = guest(
        install_mode="manual",
        devices=[
            {"kind": "disk", "value": "35"},
            {"kind": "bridge", "value": "br0"},
            {"kind": "rng"},
        ],
    )
    data = providers.plan(p, tmp_path)
    assert "answer" not in data and "seed" not in data
    args = target.command(data | dict(uri="qemu:///session"), "/boot.iso")
    assert "--cdrom" in args and "--wait=-1" not in args and "--location" not in args
    assert (
        args.count("--disk") == 2
        and "bridge=br0,model=virtio" in args
        and "--rng" in args
    )
    with pytest.raises(ValueError):
        providers.plan(guest(), tmp_path, override="custom")
    plan = providers.plan(
        guest(), tmp_path, True, override="custom", commands="ignored"
    )
    assert (
        plan["seed"] == "custom" and plan["custom_answer"] and not plan["post_install"]
    )


def test_reuse_verified_catalog_without_network(tmp_path, monkeypatch):
    # Check reuse verified catalog without network.
    digest = hashlib.sha256(b"known").hexdigest()
    iso = tmp_path / (digest + ".iso")
    iso.write_bytes(b"known")
    meta = iso.with_suffix(".json")
    meta.write_text(
        json.dumps(dict(distribution="ubuntu", version="24.04", official=True))
    )

    def offline(*args):
        # Simulate an unavailable network.
        raise target.urllib.error.URLError("offline")

    monkeypatch.setattr(target, "official", offline)
    assert target.acquire(guest().model_dump(), tmp_path, lambda *_: None) == iso
    iso.write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="checksum"):
        target.acquire(guest().model_dump(), tmp_path, lambda *_: None)


def test_template_state_and_clone_size():
    # Respect the source template state and minimum clone disk capacity.
    from unittest.mock import Mock
    import xml.etree.ElementTree as ET

    base = """<domain><title>RTD:server:debian:building</title><vcpu>2</vcpu><memory unit="MiB">2048</memory><devices><disk device="disk"><source file="/base"/></disk></devices></domain>"""
    assert not services.permitted(
        services.attributes(base, "base") | {"state": "Stopped"}, "clone"
    )
    conn, source, clone = Mock(), Mock(), Mock()
    source.XMLDesc.return_value = base
    clone.isActive.return_value = False
    clone.XMLDesc.return_value = base.replace("building", "ready").replace(
        "/base", "/copy"
    )
    vol = conn.storageVolLookupByPath.return_value
    vol.info.return_value = (0, 40 * 2**30)
    services.prepare_clone(conn, source, clone, [4, 8192, 80])
    conn.storageVolLookupByPath.assert_called_once_with("/copy")
    vol.resize.assert_called_once_with(80 * 2**30, 0)
    root = ET.fromstring(conn.defineXML.call_args.args[0])
    assert (
        root.find("title") is None
        and root.findtext("vcpu") == "4"
        and root.findtext("memory") == "8192"
    )
    services.prepare_clone(conn, source, clone, [1, 2048, 24])
    assert vol.resize.call_count == 1
    clone.XMLDesc.return_value = base
    with pytest.raises(ValueError, match="shared"):
        services.prepare_clone(conn, source, clone, [4, 8192, 100])


def test_remove_stopped_template_and_reject_reserved_clone(isolated, monkeypatch):
    # Check remove stopped template and reject reserved clone.
    conn = libvirt.open("test:///default")
    name = "Template_Debian_Server"
    guest = conn.defineXML(
        f"<domain type='test'><name>{name}</name><memory>1024000</memory>"
        "<os><type>hvm</type></os></domain>"
    )
    guest.snapshotCreateXML("<domainsnapshot><name>baseline</name></domainsnapshot>")
    uid = guest.UUIDString()
    monkeypatch.setattr(store, "hosts", lambda: {"local": "test:///default"})
    monkeypatch.setattr(transport, "connect", lambda _: conn)
    monkeypatch.setattr(conn, "close", lambda: None)
    with pytest.raises(ValueError, match="Template"):
        services.action("local", name, "clone", ("TEMPLATE-copy", False), uuid=uid)
    services.action("local", name, "undefine", "template", uuid=uid)
    assert name not in [vm.name() for vm in conn.listAllDomains()]
    libvirt.virConnect.close(conn)


def test_deployment_records_console_uuid(isolated, monkeypatch):
    # Track the deployed domain by UUID when opening its console.
    plan = {}
    monkeypatch.setattr(
        transport, "launch", lambda uri, data: plan.update(data, uri=uri)
    )
    result = services.submit(
        guest(install_mode="manual", media="/test.iso", sha256="d" * 64)
    )
    row = store.tasks(result["task"])[0]
    args = target.command(plan, "/test.iso")
    assert row["vm_uuid"] == args[args.index("--uuid") + 1] == plan["uuid"]


def test_install_private_cache_and_failed_staging(isolated, monkeypatch):
    # Check install private cache and failed staging.
    from unittest.mock import Mock
    import os

    # Simulate the SSH user's unusable virt-manager cache without changing ownership.
    cache = isolated / "shared"
    cache.mkdir()
    (cache / "virt-manager").write_text("unusable")
    monkeypatch.setenv("XDG_CACHE_HOME", str(cache))
    conn, volume = Mock(), Mock()
    conn.listAllDomains.return_value = []
    conn.storagePoolLookupByName.return_value.info.return_value = (2, 0, 0, 100 * 2**30)
    missing = libvirt.libvirtError("No guest")
    monkeypatch.setattr(missing, "get_error_code", lambda: libvirt.VIR_ERR_NO_DOMAIN)
    conn.lookupByName.side_effect = missing
    monkeypatch.setattr(target.libvirt, "open", lambda uri: conn)
    monkeypatch.setattr(target, "stage_media", lambda *_: volume)
    volume.path.return_value = "/pool/staged.iso"
    seen = []

    def run(args, timeout=120, *, env):
        # Capture the requested host operation.
        boot = Path(env["XDG_CACHE_HOME"]) / "virt-manager/boot"
        assert boot.is_relative_to(isolated) and boot.is_dir()
        assert boot.stat().st_mode & 0o077 == 0
        assert os.environ["XDG_CACHE_HOME"] == str(cache)
        seen.append(boot)
        if "--osinfo" in args and "list" in args:
            return "debian13, debiantrixie"
        assert "--initrd-inject" in args
        raise RuntimeError("installation failed")

    def acquire(*args):
        # Substitute test media for the installer download.
        assert len(seen) == 1
        (isolated / "verified.iso").touch()
        return isolated / "verified.iso"

    monkeypatch.setattr(target, "run", run)
    monkeypatch.setattr(target, "acquire", acquire)
    plan = guest(
        distribution="debian", version="13", preset="debian-cinnamon"
    ).model_dump()
    plan.update(
        uri="qemu:///system", id="a" * 32, answer_name="preseed.cfg", answer="test"
    )
    with pytest.raises(RuntimeError, match="installation failed"):
        target.deploy(plan, isolated, lambda *_: None)
    assert len(seen) == 2 and seen[0] == seen[1] and not seen[0].exists()
    volume.delete.assert_called_once_with(0)
    conn.lookupByName.side_effect = None
    target.discard_unattached(conn, "lab", [volume])
    volume.delete.assert_called_once_with(0)


@pytest.mark.parametrize(
    "status,stderr,reason",
    [
        (255, "Permission denied (publickey).", "SSH authentication"),
        (255, "Host key verification failed.", "fingerprint"),
        (77, "", "XDG_STATE_HOME"),
    ],
)
def test_launch_access_failures_are_definite(
    isolated, monkeypatch, status, stderr, reason
):
    # Check launch access failures are definite.
    from subprocess import CompletedProcess

    store.add("lab", "qemu+ssh://tester@lab/system")
    monkeypatch.setattr(
        transport.subprocess,
        "run",
        lambda *a, **k: CompletedProcess([], status, "", stderr),
    )
    with pytest.raises(PermissionError, match=reason):
        services.submit(guest(host="lab"), download=True)
    task = store.tasks()[0]
    assert task["state"] == "failed" and reason in task["detail"]


def test_iso_search_order_verifies_build_and_preserves_old_files(isolated, monkeypatch):
    # Check ISO search order verifies build and preserves old files.
    monkeypatch.setenv("HOME", str(isolated))
    boot = isolated / "boot"
    boot.mkdir()
    monkeypatch.setattr(target, "BOOT", boot)
    cache = isolated / "cache"
    downloads = target.download_directory()
    downloads.mkdir(parents=True)
    name = "ubuntu-26.04.1-live-server-amd64.iso"
    digest = hashlib.sha256(b"current").hexdigest()
    data = guest(version="26.04").model_dump()
    monkeypatch.setattr(
        target, "official", lambda *_: ("https://example.test/" + name, digest)
    )
    seen = []

    def download(url, path, report):
        # Record the requested download.
        seen.append(url)
        path.write_bytes(b"current")

    monkeypatch.setattr(target, "fetch", download)

    for folder in (downloads, boot):
        (folder / name).write_bytes(b"current")

    def acquire():
        # Return the fixture installer image.
        return target.acquire(data, cache, lambda *_: None)

    assert acquire() == boot / name
    (boot / name).write_bytes(b"old")
    assert acquire() == downloads / name
    assert not seen
    (downloads / name).write_bytes(b"older")
    result = acquire()
    assert result.parent == downloads and result.read_bytes() == b"current"
    assert (downloads / name).read_bytes() == b"older"
    assert acquire() == result and len(seen) == 1
    monkeypatch.setattr(
        target, "official", lambda *_: (_ for _ in ()).throw(TimeoutError())
    )
    assert acquire() == result


def test_import_media_non_overwriting_and_target_hash(isolated, monkeypatch):
    # Check import media non overwriting and target hash.
    monkeypatch.setenv("HOME", str(isolated))
    path = isolated / "Debian-13.8.0-amd64-netinst.iso"
    path.write_bytes(b"installer")
    uri = "qemu:///session"
    added = Path(transport.add_media(uri, path))
    assert added == target.download_directory() / path.name
    assert added.read_bytes() == path.read_bytes()
    assert (
        transport.target_call(uri, "media_digest", str(added))
        == hashlib.sha256(b"installer").hexdigest()
    )
    assert target.media_identity(path.name)["version"] == "13"
    path.write_bytes(b"replacement")
    with pytest.raises(ValueError, match="already exists"):
        transport.add_media(uri, path)
    assert added.read_bytes() == b"installer"


def test_live_release_filtering(monkeypatch):
    # Offer only applicable installer releases in the live catalog.
    data = "Version: 26.04.1 LTS\nSupported: 1\n\nVersion: 26.10\nSupported: 1\n\nVersion: 27.04\nSupported: 0"
    monkeypatch.setattr(target, "catalog_text", lambda url: data)
    assert target.releases("ubuntu") == ["26.10", "26.04"]
    data = json.dumps(
        [
            dict(
                version=v,
                sha256="b" * 64,
                link=f"https://download.fedoraproject.org/pub/fedora/linux/releases/{v}/Server/x86_64/iso/Fedora-Server-dvd-x86_64-{v}-1.4.iso",
            )
            for v in ("45", "46 Beta")
        ]
    )
    assert target.releases("fedora") == ["45"]
    data = 'href="debian-13.8.0-amd64-netinst.iso"'
    assert target.releases("debian") == ["13"]
    data = '<a href="/leap/16.1/">'
    assert target.releases("opensuse") == ["16.1"]


def test_home_pool_limits_access_and_rejects_escape(isolated, monkeypatch):
    # Check home pool limits access and rejects escape.
    from unittest.mock import Mock

    monkeypatch.setenv("HOME", str(isolated))
    c = Mock()
    c.listAllStoragePools.return_value = []
    c.getCapabilities.return_value = "<capabilities><host><secmodel><model>dac</model><baselabel type='kvm'>+64055:+991</baselabel></secmodel></host></capabilities>"
    c.storagePoolDefineXML.return_value.name.return_value = "rtd-machines"
    monkeypatch.setattr(target.libvirt, "open", lambda uri: c)
    calls = []

    def acl(args):
        # Record the requested access grant.
        calls.append(args)
        return ""

    monkeypatch.setattr(target, "run", acl)
    uri = "qemu:///system"
    with pytest.raises(ValueError):
        target.home_pool(uri, "rtd-machines", "../escape")
    assert target.home_pool(uri, "rtd-machines", "Virtual Machines") == "rtd-machines"
    assert [a for a in calls if a[0] == "setfacl"] == [
        ["setfacl", "-m", "user:64055:--x", str(path)]
        for path in (isolated, isolated / "Virtual Machines")
    ]
    c.storagePoolDefineXML.return_value.setAutostart.assert_called_once_with(True)

    calls.clear()
    c.storagePoolDefineXML.side_effect = RuntimeError("definition denied")
    with pytest.raises(RuntimeError, match="definition denied"):
        target.home_pool(uri, "rtd-templates", "Templates")
    assert calls[-2:] == [
        ["setfacl", "-x", "user:64055", str(path)]
        for path in (isolated / "Templates", isolated)
    ]


def test_interrupted_official_download(isolated, monkeypatch):
    # Do not reuse a partial installer after an interrupted transfer.
    monkeypatch.setenv("HOME", str(isolated))
    monkeypatch.setattr(target, "BOOT", isolated / "boot")
    monkeypatch.setattr(
        target,
        "official",
        lambda *_: (
            "https://example.test/ubuntu-26.04-live-server-amd64.iso",
            "a" * 64,
        ),
    )

    def interrupted(url, path, report):
        # Simulate an interrupted operation.
        path.write_bytes(b"partial")
        raise target.DownloadCancelled

    monkeypatch.setattr(target, "fetch", interrupted)
    with pytest.raises(target.DownloadCancelled):
        target.acquire(
            guest(version="26.04").model_dump(), isolated / "cache", lambda *_: None
        )
    assert not list(target.download_directory().iterdir())


def test_custom_local_paths_and_remote_isolation(isolated, monkeypatch):
    # Check custom local paths and remote isolation.
    monkeypatch.setenv("HOME", str(isolated))
    definitions = isolated / "VM definitions"
    media = isolated / "ISO images"
    store.put("local-paths", dict(definitions=str(definitions), iso=str(media)))
    remote = "qemu+ssh://lab/system"
    store.add("lab", remote)
    plans = {}
    monkeypatch.setattr(
        transport, "launch", lambda uri, plan: plans.update({uri: plan})
    )

    for host in ("local", "lab"):
        services.submit(
            guest(host=host, install_mode="manual", media="/test.iso", sha256="d" * 64)
        )

    local = plans["qemu:///system"]
    assert local["definition_directory"] == str(definitions)
    assert local["iso_directory"] == str(media)
    assert (
        "iso_directory" not in plans[remote]
        and "definition_directory" not in plans[remote]
    )
    assert not transport.media_directory(remote)
    src = isolated / "test.iso"
    src.write_bytes(b"manual")
    assert transport.add_media("qemu:///session", src) == str(media / src.name)
    monkeypatch.setattr(target, "BOOT", isolated / "boot")
    digest = hashlib.sha256(b"official").hexdigest()
    monkeypatch.setattr(
        target, "official", lambda *_: ("https://example.test/ubuntu.iso", digest)
    )
    monkeypatch.setattr(
        target, "fetch", lambda url, path, report: path.write_bytes(b"official")
    )
    plan = local | dict(media="official")
    assert (
        target.acquire(plan, isolated / "cache", lambda *_: None)
        == media / "ubuntu.iso"
    )
    assert {
        row["path"] for row in target.media_inventory("qemu:///session", str(media))
    } == {str(media / "ubuntu.iso"), str(media / src.name)}
    with libvirt.open("test:///default") as conn:
        dom = conn.lookupByName("test")
        services.copy_local_definition(remote, dom)
        assert not definitions.exists()
        services.copy_local_definition("qemu:///system", dom)
        xml = definitions / ("rtd-" + dom.UUIDString() + ".xml")
        assert xml.stat().st_mode & 0o777 == 0o600
        assert xml.read_text() == dom.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE)


def test_local_disk_folder_registration(isolated, monkeypatch):
    # Expose the selected disk directory as a local storage location.
    from unittest.mock import Mock
    from xml.etree import ElementTree as ET

    monkeypatch.setenv("HOME", str(isolated))
    uri = "qemu:///session"
    conn = Mock()
    monkeypatch.setattr(target.libvirt, "open", lambda _: conn)
    conn.listAllStoragePools.return_value = []
    folder = isolated / "Storage" / "VM disks"
    folder.mkdir(parents=True)
    with pytest.raises(ValueError, match="dedicated"):
        target.local_disk_pool(uri, isolated)
    with pytest.raises(ValueError, match="local QEMU"):
        target.local_disk_pool("qemu+ssh://lab/system", folder)
    other = folder / "notes.txt"
    other.touch()
    with pytest.raises(ValueError, match="other files"):
        target.local_disk_pool(uri, folder)
    other.unlink()
    image = folder / "existing.qcow2"
    image.write_bytes(b"existing")
    pool = conn.storagePoolDefineXML.return_value
    pool.name.return_value = "existing-pool"
    target.local_disk_pool(uri, folder)
    xml = conn.storagePoolDefineXML.call_args.args[0]
    assert ET.fromstring(xml).findtext("target/path") == str(folder)
    pool.XMLDesc.return_value = xml
    conn.listAllStoragePools.return_value = [pool]
    assert target.local_disk_pool(uri, folder) == "existing-pool"
    conn.storagePoolDefineXML.assert_called_once()
    assert image.read_bytes() == b"existing"


def test_template_volume_names_and_public_title(tmp_path):
    # Check template volume names and public title.
    import xml.etree.ElementTree as ET
    from unittest.mock import Mock

    p = guest(
        name="Lab",
        template_role="server",
        install_mode="manual",
        media="/dvd.iso",
        sha256="b" * 64,
        devices=[dict(kind="disk", value="12")],
    )
    data = p.model_dump() | dict(uri="qemu:///session")
    name = "Template_Ubuntu_Server_Lab"
    disks = target.template_disks(data)
    assert disks == [(name + ".qcow2", p.disk_gib), (name + "-2.qcow2", 12)]
    pool = Mock()
    created = []
    target.create_template_disks(pool, disks, "qcow2", created)
    assert [
        ET.fromstring(call.args[0]).findtext("name")
        for call in pool.createXML.call_args_list
    ] == [d[0] for d in disks]
    args = target.command(data, p.media)
    assert args[args.index("--name") + 1] == name
    assert f"title={name},description=RTD:server:ubuntu:manual" in args

    for filename, _ in disks:
        assert any(arg.startswith(f"vol={p.pool}/{filename},") for arg in args)

    dom = Mock()
    dom.name.return_value = name
    dom.UUIDString.return_value = "test-uuid"
    dom.XMLDesc.return_value = f"<domain><name>{name}</name></domain>"
    target.save_definition(dom, tmp_path)
    assert (tmp_path / f"{name}-test-uuid.xml").read_text() == dom.XMLDesc.return_value
    with pytest.raises(ValueError, match="Template"):
        target.template_disks(data | {"name": "lab"})


def test_native_template_metadata_removed_from_deployed_clone():
    # Check native template metadata removed from deployed clone.
    from unittest.mock import Mock
    import xml.etree.ElementTree as ET

    xml = f"""<domain><name>lab</name><title>Template_Debian_VDI</title>
    <metadata><rtd:template xmlns:rtd="{target.TEMPLATE_NS}" role="vdi" distribution="debian" stage="ready"/></metadata></domain>"""
    assert services.attributes(xml, "lab")["template_stage"] == "ready"
    conn, source, clone = Mock(), Mock(), Mock()
    clone.XMLDesc.return_value = xml
    clone.name.return_value = "lab"
    clone.isActive.return_value = False
    services.prepare_clone(conn, source, clone, None)
    clean = ET.fromstring(conn.defineXML.call_args.args[0])
    assert clean.find("title") is None
    assert clean.find("./metadata/{*}template") is None


def test_deploy_same_pool_does_not_inherit_extra_disk_names():
    # Check deploy same pool does not inherit extra disk names.
    from unittest.mock import Mock

    conn, source = Mock(), Mock()
    source.name.return_value = "Template_Lab"
    source.XMLDesc.return_value = """<domain><devices>
    <disk type="file" device="disk"><source file="/images/Template_Lab.qcow2"/><driver type="qcow2"/></disk>
    <disk type="file" device="disk"><source file="/images/Template_Lab-2.qcow2"/><driver type="qcow2"/></disk>
    </devices></domain>"""
    conn.storageVolLookupByPath.return_value.storagePoolLookupByVolume.return_value.name.return_value = "images"
    pool = conn.storagePoolLookupByName.return_value
    pool.XMLDesc.return_value = (
        '<pool type="dir"><target><path>/images</path></target></pool>'
    )
    pool.listVolumes.return_value = []
    assert services.clone_storage(conn, source, "lab", None) == [
        "--file",
        "/images/lab.qcow2",
        "--file",
        "/images/lab-2.qcow2",
    ]
    pool.listVolumes.return_value = ["Template_Copy-2.qcow2"]
    with pytest.raises(ValueError, match="already exists"):
        services.clone_storage(conn, source, "Template_Copy", "images")


def test_connection_edits_preserve_task_uri_and_alias(isolated):
    # Check connection edits preserve task uri and alias.
    original = "qemu+ssh://alex@old:2222/system"
    store.add("lab", original)
    task = store.start("lab", "Existing install", "a" * 32)
    new = transport.ssh_uri("192.0.2.19", "test", "2202", "session")
    store.edit_host("lab", original, new, {"lab"})
    assert store.hosts()["lab"] == "qemu+ssh://test@192.0.2.19:2202/session"
    assert store.get("offline") == ["lab"]
    assert store.tasks(task)[0]["uri"] == original
    with pytest.raises(ValueError, match="changed"):
        store.edit_host("lab", original, "qemu:///session", set())
    assert store.hosts()["lab"] == new and store.get("offline") == ["lab"]
    uri = transport.ssh_uri("2001:db8::1", "alex", "2200", "system")
    assert uri == "qemu+ssh://alex@[2001:db8::1]:2200/system"
    assert transport.ssh(uri)[1:] == ["-p", "2200", "alex@2001:db8::1"]

    for host, user, port in [
        ("a:23", "", ""),
        ("-oBad", "", ""),
        ("a", "u:x", ""),
        ("x", "", "65536"),
    ]:
        with pytest.raises(ValueError):
            transport.ssh_uri(host, user, port, "system")


def test_media_worker_compatible_with_older_ssh_python(isolated, monkeypatch):
    """The host compiles the entire payload even for a directory listing."""
    import ast
    import sys
    from rtd_vw import cloning

    for module in (target, cloning):
        ast.parse(Path(module.__file__).read_text(), feature_version=(3, 6))

    monkeypatch.setenv("HOME", str(isolated))
    # Do not enumerate the workstation’s real system pool during this test.
    payload = isolated / "worker.py"
    payload.write_text(
        Path(target.__file__).read_text() + "\nBOOT = Path.home() / 'boot'\n"
    )
    monkeypatch.setattr(target, "__file__", str(payload))
    uri = "qemu+ssh://root@lab/system"

    def older_host(host, code, *args):
        # Simulate a host with an older runtime.
        assert host == uri
        ast.parse(code, feature_version=(3, 6))
        # Simulate the missing 3.11 digest API in both remote scripts.
        prelude = "import hashlib; del hashlib.file_digest\n"
        return [sys.executable, "-I", "-c", prelude + code, *args]

    monkeypatch.setattr(transport, "python", older_host)
    media = isolated / "sample.iso"
    media.write_bytes(b"sample" * 200000)
    added = transport.add_media(uri, media)
    assert added == str(target.download_directory() / media.name)
    rows = transport.media(uri)
    assert any(r["path"] == added and r["size"] == media.stat().st_size for r in rows)
    assert not (isolated / "rtd-vw").exists()
    assert (
        transport.target_call(uri, "media_digest", added)
        == hashlib.sha256(media.read_bytes()).hexdigest()
    )
    assert (
        target.checksum(Path(added), "sha512")
        == hashlib.sha512(media.read_bytes()).hexdigest()
    )


def test_guest_ssh_interactive_route_and_identity():
    # Check guest SSH interactive route and identity.
    uri = "qemu+ssh://admin@[2001:db8::1]:2201/system"
    direct = transport.guest_ssh(uri, "uuid", "vm.example", "alice", "2222")
    assert direct[0] == "ssh" and "-J" not in direct and "BatchMode=yes" not in direct
    assert "StrictHostKeyChecking=ask" in direct and "ForwardAgent=no" in direct
    assert direct[-6:] == ["-l", "alice", "-p", "2222", "--", "vm.example"]
    jump = transport.guest_ssh(uri, "uuid", "2001:db8::20", jump=True)
    assert jump[jump.index("-J") + 1] == "admin@[2001:db8::1]:2201"
    assert jump[-2:] == ["--", "2001:db8::20"]
    assert "-l" not in jump and "-p" not in jump
    key = next(x for x in jump if x.startswith("HostKeyAlias="))
    assert key not in transport.guest_ssh(uri, "another", "2001:db8::20", jump=True)
    with pytest.raises(ValueError):
        transport.guest_ssh("qemu:///system", "id", "example", jump=True)

    for invalid in ("-oProxyCommand=x", "user@example", "host;echo", "a b", "a:22"):
        with pytest.raises(ValueError):
            transport.guest_ssh(uri, "id", invalid)


def test_guest_addresses_try_leases_then_agent(monkeypatch):
    # Check guest addresses try leases then agent.
    from unittest.mock import Mock, call

    conn = Mock()
    guest = conn.lookupByUUIDString.return_value
    guest.UUIDString.return_value = "guest-id"
    guest.name.return_value = "server"
    guest.info.return_value = (libvirt.VIR_DOMAIN_RUNNING,)
    channel = (
        "<channel><target name='org.qemu.guest_agent.0' state='connected'/></channel>"
    )
    guest.XMLDesc.return_value = f"<domain><devices>{channel}</devices></domain>"
    monkeypatch.setattr(transport, "connect", lambda _: conn)

    def lookup():
        # Resolve the guest from the test inventory.
        return services.guest_addresses("qemu:///system", "server", "guest-id")

    addresses = {
        "eth0": {
            "addrs": [
                {"addr": addr}
                for addr in [
                    "127.0.0.1",
                    "::1",
                    "fe80::a",
                    "0.0.0.0",
                    "bad",
                    "2001:db8::2",
                    "192.0.2.1",
                    "192.0.2.1",
                ]
            ]
        }
    }
    guest.interfaceAddresses.side_effect = [
        libvirt.libvirtError("no leases"),
        addresses,
    ]
    assert lookup() == ["192.0.2.1", "2001:db8::2"]
    assert guest.interfaceAddresses.call_args_list == [
        call(libvirt.VIR_DOMAIN_INTERFACE_ADDRESSES_SRC_LEASE, 0),
        call(libvirt.VIR_DOMAIN_INTERFACE_ADDRESSES_SRC_AGENT, 0),
    ]
    guest.interfaceAddresses.side_effect = [addresses]
    assert lookup() == ["192.0.2.1", "2001:db8::2"]
    guest.XMLDesc.return_value = f"""<domain><devices>{channel}<interface>
        <mac address="52:54:00:ab:cd:ef"/></interface></devices></domain>"""
    guest.interfaceAddresses.side_effect = [
        {},
        {
            "docker0": {
                "hwaddr": "02:42:00:00:00:01",
                "addrs": [{"addr": "172.17.0.1"}],
            },
            "ens3": {"hwaddr": "52:54:00:AB:CD:EF", "addrs": [{"addr": "192.0.2.5"}]},
        },
    ]
    assert lookup() == ["192.0.2.5"]
    guest.interfaceAddresses.side_effect = [{}, libvirt.libvirtError("no agent"), {}]
    assert lookup() == []
    guest.UUIDString.return_value = "other"
    with pytest.raises(ValueError, match="identity"):
        lookup()
    conn.close.assert_called()


def test_bridged_guest_address_sources_are_mac_scoped(monkeypatch):
    # Check bridged guest address sources are mac scoped.
    from unittest.mock import Mock, call

    conn = Mock()
    guest = conn.lookupByUUIDString.return_value
    guest.UUIDString.return_value = "guest-id"
    guest.name.return_value = "windows11"
    guest.info.return_value = (libvirt.VIR_DOMAIN_RUNNING,)
    mac = "52:54:00:ab:cd:ef"
    xml = f"""<domain><devices><interface type="bridge"><mac address="{mac}"/>
        <source bridge="br0"/></interface></devices></domain>"""
    guest.XMLDesc.return_value = xml
    monkeypatch.setattr(transport, "connect", lambda _: conn)

    def lookup():
        # Supply the lookup result for this fixture.
        return services.guest_addresses(
            "qemu+ssh://lab/system", "windows11", "guest-id", "rdp"
        )

    arp = Mock(
        return_value=f"""IP address HWtype Flags MAC Mask Device
192.0.2.3 0x1 0x2 52:54:00:11:22:33 * eno1
192.0.2.8 0x1 0x0 {mac} * eno1
192.0.2.9 0x1 0x2 {mac.upper()} * eno1
127.0.0.1 0x1 0x2 {mac} * eno1
bad row"""
    )
    monkeypatch.setattr(services.Path, "read_text", arp)
    guest.interfaceAddresses.side_effect = [
        {},
        {
            "vnet2": {"hwaddr": mac.upper(), "addrs": [{"addr": "192.0.2.18"}]},
            "other": {"hwaddr": "52:54:00:ab:cd:02", "addrs": [{"addr": "192.0.2.12"}]},
        },
    ]
    assert lookup() == ["192.0.2.18"]
    assert guest.interfaceAddresses.call_args_list == [
        call(libvirt.VIR_DOMAIN_INTERFACE_ADDRESSES_SRC_LEASE, 0),
        call(libvirt.VIR_DOMAIN_INTERFACE_ADDRESSES_SRC_ARP, 0),
    ]
    arp.assert_not_called()
    guest.interfaceAddresses.side_effect = [{}, libvirt.libvirtError("unsupported")]
    assert lookup() == ["192.0.2.9"]
    arp.side_effect = PermissionError()
    guest.interfaceAddresses.side_effect = [{}, {}]
    assert lookup() == []
    guest.XMLDesc.return_value = xml.replace('type="bridge"', 'type="network"')
    arp.reset_mock()
    guest.interfaceAddresses.side_effect = [{}, {}]
    assert lookup() == []
    arp.assert_not_called()


def test_selected_guest_services_use_one_address_and_group_routes(monkeypatch):
    # Check selected guest services use one address and group routes.
    from unittest.mock import Mock

    uri = "qemu+ssh://admin@lab:2202/system"
    addresses = Mock(return_value=["192.0.2.18", "2001:db8::18"])
    probe = Mock(side_effect=lambda route, targets, quick: set(targets))
    monkeypatch.setattr(services, "guest_addresses", addresses)
    monkeypatch.setattr(transport, "check_guest_ports", probe)

    def check(ssh=None, rdp=None):
        # Record the requested check.
        return services.guest_services(uri, "test", "uid", ssh or {}, rdp or {})

    assert check() == {"ssh", "rdp"}
    addresses.assert_called_once_with(uri, "test", "uid")
    probe.assert_called_once_with(
        uri, {"ssh": ("192.0.2.18", 22), "rdp": ("192.0.2.18", 3389)}, quick=True
    )
    probe.reset_mock()
    probe.side_effect = [OSError("no route"), {"rdp"}]
    assert check(
        {"host": "vm.example", "port": "2200", "jump": False}, {"port": 3390}
    ) == {"rdp"}
    assert probe.call_args_list[0].args == (
        "qemu:///system",
        {"ssh": ("vm.example", 2200)},
    )
    assert probe.call_args_list[1].args == (uri, {"rdp": ("192.0.2.18", 3390)})
    probe.reset_mock()
    addresses.return_value = []
    assert not check()
    probe.assert_not_called()


def test_guest_service_check_sends_no_login_data():
    # Check guest service check sends no login data.
    import socket

    with socket.socket() as up, socket.socket() as down:

        for port in (up, down):
            port.bind(("127.0.0.1", 0))

        up.listen()
        up.settimeout(2)
        assert transport.check_guest_ports(
            "qemu:///system",
            {"ssh": up.getsockname(), "rdp": down.getsockname()},
            quick=True,
        ) == {"ssh"}
        with up.accept()[0] as peer:
            peer.settimeout(1)
            assert peer.recv(1) == b""


def test_deselection_during_address_lookup_skips_guest_connections(monkeypatch):
    # Check deselection during address lookup skips guest connections.
    from threading import Event

    cancelled = Event()

    def lookup(*args):
        # Resolve the requested fixture instead of using a live host.
        cancelled.set()
        return ["192.0.2.18"]

    monkeypatch.setattr(services, "guest_addresses", lookup)
    monkeypatch.setattr(
        transport,
        "check_guest_ports",
        lambda *_args, **_kwargs: pytest.fail("stale check"),
    )
    assert not services.guest_services(
        "qemu:///system", "lab", "uid", {}, {}, cancelled
    )
