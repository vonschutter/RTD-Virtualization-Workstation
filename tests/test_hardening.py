#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  test_hardening.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      Regression tests for isolated deployment, bounded refresh and recovery. No live
#::               hosts.
#:: Value:        Catch regressions in hardening before deployment.
#:: Usage:        Run from the checkout as a normal user, without sudo.
#:: Examples:     .venv/bin/python -m pytest -q tests/test_hardening.py
#:: Dependencies: Workstation test environment, pytest and the dependencies in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""Regression tests for isolated deployment, bounded refresh and recovery. No live hosts."""

import fcntl
import os
import sqlite3
import subprocess
import threading
import xml.etree.ElementTree as ET
from unittest.mock import Mock

import libvirt
import pytest

from rtd_vw import (
    background,
    cli,
    cloning,
    inventory,
    legacy,
    services,
    store,
    target,
    transport,
)


@pytest.fixture
def history(monkeypatch, tmp_path):
    # Isolate task history from the current user.
    monkeypatch.setattr(store, "ROOT", tmp_path / "db")
    monkeypatch.setattr(store, "SCRIPTS", tmp_path / "scripts")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    return target.state_root()


def test_helpers_preserve_safe_import_path(tmp_path):
    # Check helpers preserve safe import path.
    command = transport.python(
        "qemu:///system", "import sys;print(sys.flags.safe_path)"
    )
    assert subprocess.check_output(command, cwd=tmp_path, text=True).strip() == "True"
    import shlex

    remote = transport.python(
        "qemu+ssh://lab/system", "import sys;print(sys.flags.isolated, '' in sys.path)"
    )
    command = shlex.split(remote[-1])
    assert command[:3] == ["python3", "-I", "-c"]
    assert (
        subprocess.check_output(command, cwd=tmp_path, text=True).strip() == "1 False"
    )


def test_nonprivate_password_ignored_not_locale(tmp_path, monkeypatch):
    # Check nonprivate password ignored not locale.
    cfg = tmp_path / "build.inf"
    cfg.write_text(
        "Preference_InitialUserPassword=sample\nPreference_InitialKeyboardLayout=se\n"
    )
    monkeypatch.setenv("_OEM_USER_VM_PREFERENCES", str(cfg))
    monkeypatch.delenv("_OEM_USER_PASSWORD", raising=False)
    cfg.chmod(0o644)
    assert legacy.preferences()["InitialKeyboardLayout"] == "se"
    with pytest.raises(ValueError, match="0600"):
        legacy.password()
    cfg.chmod(0o600)
    assert legacy.password() == "sample"


@pytest.mark.parametrize("name,uid", [("wrong", "id"), ("lab", "replacement")])
def test_reject_reused_domain_name(name, uid):
    # Reject a different domain that has taken the original guest’s name.
    conn = Mock()
    guest = conn.lookupByUUIDString.return_value
    guest.UUIDString.return_value = uid
    guest.name.return_value = name
    with pytest.raises(ValueError, match="identity"):
        target.deployment_domain(conn, dict(name="lab", uuid="id"))
    conn.lookupByName.assert_not_called()
    guest.setMetadata.assert_not_called()


def test_schema_upgrade_and_read_only_queries(history):
    # Check schema upgrade and read only queries.
    store.ROOT.mkdir()
    with sqlite3.connect(store.ROOT / "history.db") as c:
        c.execute(
            "create table tasks(id integer primary key,started real,updated real,host text,label text,state text,detail text,job text,uri text)"
        )
        c.execute("insert into tasks(detail,state) values('historical','completed')")
    assert store.tasks(summary=True)[0]["detail"] == "historical"
    store.put_many({"test": 1, "second": 2})
    with store.db() as c:
        c.execute("begin immediate")
        assert store.get("test") == 1
        assert store.get("second") == 2
        assert c.total_changes == 0


@pytest.mark.parametrize("has_clone_source", [False, True])
def test_v1_history_allows_vm_start_after_upgrade(
    history, monkeypatch, has_clone_source
):
    # Check v1 history allows VM start after upgrade.
    store.ROOT.mkdir()
    with sqlite3.connect(store.ROOT / "history.db") as c:
        c.executescript("""
            create table hosts(name text primary key,uri text);
            insert into hosts values('local','qemu:///system');
            create table deployments(task integer primary key,vm_uuid text not null);
            create table tasks(id integer primary key,started real,updated real,host text,
                label text,state text,detail text,job text,uri text,
                cursor integer not null default 0,latest text not null default '');
            insert into tasks(id,state,detail,uri,cursor,latest)
                values(1,'running','journal','qemu:///system',42,'last event');
            insert into deployments values(1,'old-guest');
            pragma user_version=1;
        """)
        if has_clone_source:
            c.execute("alter table tasks add column clone_source text")
            c.execute("update tasks set clone_source='old-source'")

    conn = Mock()
    guest = conn.lookupByUUIDString.return_value
    guest.name.return_value = "windows11"
    guest.UUIDString.return_value = "guest-id"
    guest.info.return_value = (libvirt.VIR_DOMAIN_SHUTOFF, 0, 0, 0, 0)
    guest.XMLDesc.return_value = "<domain/>"
    monkeypatch.setattr(transport, "connect", lambda _: conn)
    services.action("local", "windows11", "start", uuid="guest-id")
    guest.create.assert_called_once_with()
    new, old = store.tasks()
    assert new["state"] == "completed" and new["clone_source"] is None
    assert old["cursor"] == 42 and old["latest"] == "last event"
    assert old["detail"] == "journal" and old["vm_uuid"] == "old-guest"
    assert store.copying("qemu:///system", "old-source") is has_clone_source
    with store.db() as c:
        assert c.execute("pragma user_version").fetchone()[0] == store.SCHEMA_VERSION
        assert c.total_changes == 0


def test_incremental_journal_batch_and_no_duplicate_writes(history, monkeypatch):
    # Check incremental journal batch and no duplicate writes.
    jobs = ["a" * 32, "b" * 32]
    tasks = [store.start("local", "Test", j) for j in jobs]
    raw = b'[15, "running", "First"]\n'
    log = history / (jobs[0] + ".jsonl")
    log.write_bytes(raw + b'[16,"completed",')
    batch = Mock(wraps=transport.event_batch)
    monkeypatch.setattr(transport, "event_batch", batch)
    store.sync()
    assert batch.call_count == 1 and len(batch.call_args.args[1]) == 2
    assert store.tasks(tasks[0])[0]["cursor"] == len(raw)
    with store.db() as c:
        version = c.execute("pragma data_version").fetchone()[0]
        store.sync()
        assert c.execute("pragma data_version").fetchone()[0] == version
    assert batch.call_args.args[1][jobs[0]] == len(raw)
    with log.open("ab") as f:
        f.write(b'"Done"]\n')
    store.sync()
    row = store.tasks(tasks[0])[0]
    assert row["detail"].count("First") == 1 and row["state"] == "completed"
    assert "First" not in store.tasks(tasks[0], summary=True)[0]["detail"]


def test_active_lock_and_interrupted_job_recovery(history):
    # Check active lock and interrupted job recovery.
    job = "c" * 32
    task = store.start("local", "Install", job)
    log = history / (job + ".jsonl")
    log.write_text('[1,"running","Installing"]\n')
    os.utime(log, (1, 1))
    with log.open("a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        store.sync()
        store.sync()
        assert store.tasks(task)[0]["state"] == "running"
    store.sync()
    assert store.tasks(task)[0]["state"] == "unconfirmed"
    with log.open("a") as f:
        f.write('[2,"completed","Recovered"]\n')
    store.sync()
    assert store.tasks(task)[0]["state"] == "completed"


def test_slow_target_does_not_block_healthy_and_backs_off(history, monkeypatch):
    # Check slow target does not block healthy and backs off.
    store.add("slow", "qemu+ssh://slow/system")
    store.start("slow", "Slow", "d" * 32)
    store.start("local", "Fast", "e" * 32)
    released = threading.Event()
    healthy = threading.Event()
    calls = []

    def read(uri, jobs):
        # Return the fixture read result.
        calls.append(uri)
        if "slow" in uri:
            released.wait(3)
            raise TimeoutError
        healthy.set()
        return {key: [0, 1, [[1, "completed", "done"]], False, 0] for key in jobs}

    monkeypatch.setattr(transport, "event_batch", read)
    poller = store.JournalPoller()
    try:
        store.sync(poller)
        assert healthy.wait(2)
        store.sync(poller)
    finally:
        released.set()
        background.journals.queue.join()
    store.sync(poller)
    assert calls.count("qemu+ssh://slow/system") == 1
    assert store.tasks()[0]["state"] == "completed"


def test_persistent_session_and_event_invalidation(monkeypatch):
    # Check persistent session and event invalidation.
    conn = Mock()
    connect = Mock(return_value=conn)
    monkeypatch.setattr(transport, "connect", connect)
    monkeypatch.setattr(inventory, "_events", True)
    topology = Mock(return_value=dict(networks=[], pools=[]))
    monkeypatch.setattr(services, "topology", topology)
    guest = Mock()
    guest.UUIDString.return_value = "id"
    guest.name.return_value = "lab"
    guest.XMLDesc.return_value = "<domain/>"
    stats = {
        "cpu.time": 1,
        "state.state": 1,
        "balloon.current": 4096,
        "vcpu.current": 2,
    }
    conn.getAllDomainStats.return_value = [(guest, stats)]
    session = inventory.HostSession("qemu:///session")
    assert session.read()["vms"][0]["time_ns"] == 1
    stats["cpu.time"] = 2
    assert session.read()["vms"][0]["time_ns"] == 2
    guest.info.assert_not_called()
    guest.XMLDesc.assert_called_once()
    topology.assert_called_once()
    connect.assert_called_once()
    session.changed()
    assert session.ready()
    session.read()
    assert topology.call_count == guest.XMLDesc.call_count == 2
    session.close()
    conn.domainEventDeregisterAny.assert_called_once()
    conn.close.assert_called_once()


def test_disappearing_guest_is_not_a_host_failure(monkeypatch):
    # Check disappearing guest is not a host failure.
    conn, vanished, guest = Mock(), Mock(), Mock()
    err = libvirt.libvirtError("gone")
    monkeypatch.setattr(err, "get_error_code", lambda: libvirt.VIR_ERR_NO_DOMAIN)
    vanished.info.side_effect = err
    guest.info.return_value = (1, 0, 1024, 2, 1)
    guest.XMLDesc.return_value = "<domain/>"
    guest.name.return_value = "lab"
    conn.getAllDomainStats.return_value = [(vanished, {}), (guest, {})]
    assert [v["name"] for v in services.sample(conn, {}, {})["vms"]] == ["lab"]


def test_clone_identity_and_guard():
    # Require an explicit identity choice before cloning the guest.
    args = ["vm", "clone", "Template_lab", "--name", "test"]
    with pytest.raises(SystemExit):
        cli.parser().parse_args(args)
    assert cli.parser().parse_args(args + ["--keep-identity"]).keep_identity
    xml = "<domain><devices><interface/><interface><link state='down'/></interface></devices></domain>"
    draft, links = cloning.draft_clone(xml, dict(id="job", identity="agent"))
    assert links == [None, "down"]
    assert draft.count('state="down"') == 2
    guest = Mock()
    guest.XMLDesc.return_value = draft
    guest.isActive.return_value = False
    conn = Mock()
    assert not services.permitted(
        services.attributes(draft, "lab") | dict(state="Stopped"), "start"
    )
    with pytest.raises(ValueError):
        cloning.finish_clone(conn, guest, "other", links)
    conn.defineXML.assert_not_called()
    cloning.finish_clone(conn, guest, "job", links)
    result = conn.defineXML.call_args.args[0]
    assert "pending" not in result and result.count('state="down"') == 1


def test_clone_source_guard(history):
    # Recheck the source before applying the clone plan.
    uid = "lab-id"
    uri = "qemu:///system"
    task = store.start("local", "clone result", "d" * 32, clone_source=uid)
    assert store.copying(uri, uid)
    with pytest.raises(ValueError, match="progress"):
        store.start("local", "other copy", "c" * 32, clone_source=uid)
    store.finish(task, "completed", "ready")
    assert not store.copying(uri, uid)


@pytest.fixture
def media(history, monkeypatch):
    # Simulate media discovery.
    conn = Mock()
    monkeypatch.setattr(target.libvirt, "open", lambda uri: conn)
    vol = conn.storagePoolLookupByName.return_value.storageVolLookupByName.return_value
    job = "f" * 32
    token = job + "-answer"
    path = history / f"rtd-{token}.iso"
    path.write_text("copy")
    vol.path.return_value = str(path)
    monkeypatch.setattr(target, "upload", lambda *_: vol)
    plan = dict(id=job, uuid="uid", name="demo", pool="default")
    target.stage_media(conn, Mock(), plan, "original", "answer", history)
    log = history / (job + ".jsonl")
    log.touch()
    guest = Mock()
    guest.isActive.return_value = False
    guest.isPersistent.return_value = True
    guest.hasManagedSaveImage.return_value = False
    guest.listAllSnapshots.return_value = []
    guest.UUIDString.return_value = "uid"
    guest.name.return_value = "demo"
    guest.XMLDesc.return_value = f'<domain><devices><disk device="cdrom"><source file="{path}"/></disk></devices></domain>'
    conn.listAllDomains.return_value = [guest]
    return token, guest, vol, log, path


@pytest.mark.parametrize(
    "reason", ["active", "other", "snapshot", "changed", "worker", "saved"]
)
def test_staged_cleanup_refuses_unsafe_media(media, reason):
    # Check staged cleanup refuses unsafe media.
    token, guest, vol, log, path = media
    if reason == "active":
        guest.isActive.return_value = True
    elif reason == "other":
        guest.UUIDString.return_value = "other"
    elif reason == "snapshot":
        snap = Mock()
        snap.getXMLDesc.return_value = guest.XMLDesc.return_value
        guest.listAllSnapshots.return_value = [snap]
    elif reason == "saved":
        guest.hasManagedSaveImage.return_value = True
        guest.managedSaveGetXMLDesc.return_value = guest.XMLDesc.return_value
    elif reason == "changed":
        path.write_text("replaced")
    with log.open("a") as f:
        if reason == "worker":
            fcntl.flock(f, fcntl.LOCK_EX)
        with pytest.raises(ValueError):
            target.staged_media("qemu:///system", token)
    guest.updateDeviceFlags.assert_not_called()
    vol.delete.assert_not_called()


def test_cleanup_rechecks_stopped_guest_after_eject(media):
    # Check cleanup rechecks stopped guest after eject.
    token, guest, vol, _, _ = media
    assert target.staged_media("qemu:///system")[0]["token"] == token

    def eject(xml, flags):
        # Record an ejection request.
        assert ET.fromstring(xml).find("source") is None
        assert flags == libvirt.VIR_DOMAIN_AFFECT_CONFIG
        guest.XMLDesc.return_value = "<domain/>"

    guest.updateDeviceFlags.side_effect = eject
    target.staged_media("qemu:///system", token)
    assert guest.XMLDesc.call_count == 2
    vol.delete.assert_called_once_with(0)
    assert not target.staged_media("qemu:///system")


def test_event_refresh_only_invalidates_one_domain(monkeypatch):
    # Check event refresh only invalidates one domain.
    conn = Mock()
    guests = [Mock(), Mock()]

    for idx, guest in enumerate(guests):
        guest.UUIDString.return_value = str(idx)
        guest.name.return_value = f"guest{idx}"
        guest.info.return_value = (1, 0, 2048, 2, 1)
        guest.XMLDesc.return_value = "<domain/>"

    conn.getAllDomainStats.return_value = [(guest, {}) for guest in guests]
    monkeypatch.setattr(transport, "connect", lambda _: conn)
    topology = Mock(return_value={})
    monkeypatch.setattr(services, "topology", topology)
    session = inventory.HostSession("qemu:///session")
    session.read()
    session.changed(conn, guests[0], 0, 0, None)
    session.read()
    session.close()
    assert [guest.XMLDesc.call_count for guest in guests] == [2, 1]
    topology.assert_called_once()


def test_remote_journal_reader_runs_standalone(history, monkeypatch):
    # Check remote journal reader runs standalone.
    import sys

    job = "b" * 32
    (history / (job + ".jsonl")).write_text('[1,"completed","done"]\n')
    monkeypatch.setattr(
        transport, "python", lambda uri, code: [sys.executable, "-P", "-c", code]
    )
    result = transport.event_batch("qemu+ssh://lab/session", {job: 0})
    assert result[job][2] == [[1, "completed", "done"]]


def test_desktop_preferences_remain_responsive_under_exclusive_lock(history):
    # Check desktop preferences remain responsive under exclusive lock.
    store.put("favorites", ["before"])
    errors = []
    with store.desktop_preferences(errors.append):
        with store.db() as writer:
            writer.execute("begin exclusive")
            # No SQLite reads or lock waits on the desktop thread.
            assert store.get("favorites") == ["before"]
            store.put_many({"favorites": ["after"], "theme": "Dark"})
            store.put("theme", "Light")
            copy = store.get("favorites")
            copy.clear()
            assert store.get("favorites") == ["after"]
            assert store.get("theme") == "Light"
    assert not errors
    assert store.get("favorites") == ["after"]
    assert store.get("theme") == "Light"


@pytest.mark.parametrize("during", ["before", "copy", "sysprep", "agent", "committed"])
def test_clone_cancellation_only_between_safe_phases(history, monkeypatch, during):
    """Use a simulated disk copy and verify cancellation never releases a partial clone."""
    job = "a" * 32
    p = dict(
        id=job,
        uri="qemu:///session",
        source_uuid="src-id",
        source="src",
        name="dest",
        uuid="dest-id",
        clone=True,
        pool="images",
        template=False,
        size=None,
        identity="agent" if during == "agent" else "sysprep",
    )
    task = store.start("local", "clone dest", job, clone_source="src-id", uri=p["uri"])
    conn = Mock()
    source = conn.lookupByUUIDString.return_value
    source.name.return_value = "src"
    source.isActive.return_value = False
    source.XMLDesc.return_value = "<domain><devices><interface/></devices></domain>"
    guest = Mock()
    guest.isActive.return_value = False
    monkeypatch.setattr(cloning.libvirt, "open", lambda _: conn)
    monkeypatch.setattr(cloning, "clone_storage", lambda *_: [])
    monkeypatch.setattr(cloning, "deployment_domain", lambda *_: guest)
    monkeypatch.setattr(cloning, "prepare_clone", Mock())
    calls = []

    def step(phase):
        # Advance the simulated deployment.
        calls.append(phase)
        if phase == during:
            assert cli.dispatch(cli.parser().parse_args(["task", "cancel", str(task)]))[
                "cancellation_requested"
            ]
            assert store.copying(p["uri"], p["source_uuid"])

    def run(args, timeout):
        # Capture the requested worker command.
        if args[0] == "virt-clone":
            assert timeout == 21600
            step("copy")
        else:
            assert args[0] == "virt-sysprep" and timeout == 3600
            step("sysprep")

    monkeypatch.setattr(cloning, "run", run)

    def personalize(*_):
        # Record the guest personalization request.
        step("agent")
        calls.append("stopped")

    monkeypatch.setattr(cloning, "personalize", personalize)
    monkeypatch.setattr(cloning, "finish_clone", lambda *_: step("committed"))
    step("before")
    old = os.umask(0o077)
    try:
        target.worker(p, cloning.clone_job)
    finally:
        os.umask(old)
    store.sync()
    row = store.tasks(task)[0]
    assert not store.copying(p["uri"], p["source_uuid"])
    assert not (history / (job + ".control")).exists()
    assert row["state"] == ("completed" if during == "committed" else "cancelled")
    if during == "agent":
        assert calls[-1] == "stopped"
    elif during != "committed":
        assert calls[-1] == during
    assert ("committed" in calls) == (during == "committed")
    with pytest.raises(ValueError):
        services.cancel_task(task)


def test_cancel_rejects_non_clone_deployments(history, monkeypatch):
    # Check cancel rejects non clone deployments.
    control = Mock()
    monkeypatch.setattr(transport, "control", control)
    task = store.start("local", "Deploy guest", "c" * 32)
    with pytest.raises(ValueError):
        services.cancel_task(task)
    control.assert_not_called()


def test_live_iso_tray_preserves_controller_and_disks():
    # Check live ISO tray preserves controller and disks.
    dom = Mock()
    xml = ET.fromstring("""<domain><devices>
      <disk type="file" device="disk"><source file="/disk"/><target dev="vda"/></disk>
      <disk type="file" device="cdrom"><source index="1"/><target dev="sda" bus="sata" tray="open"/>
        <address type="drive" unit="3"/></disk>
    </devices></domain>""")
    target.update_cdrom(dom, xml, "sda", "", "/one & two.iso")
    payload, flags = dom.updateDeviceFlags.call_args.args
    disk = ET.fromstring(payload)
    assert flags == libvirt.VIR_DOMAIN_AFFECT_LIVE
    assert disk.find("target").attrib == {"dev": "sda", "bus": "sata"}
    assert disk.find("address").get("unit") == "3"
    assert disk.find("source").attrib == {"file": "/one & two.iso"}
    assert (
        disk.find("readonly") is not None and disk.find("driver").get("type") == "raw"
    )
    with pytest.raises(ValueError, match="drive changed"):
        target.update_cdrom(dom, xml, "vda", "/disk", "/new.iso")
    with pytest.raises(ValueError, match="drive changed"):
        target.update_cdrom(dom, xml, "sda", "/stale.iso", "")
    dom.updateDeviceFlags.assert_called_once()
    target.update_cdrom(dom, xml, "sda", "/one & two.iso", "")
    assert ET.fromstring(dom.updateDeviceFlags.call_args.args[0]).find("source") is None
    dom.attachDeviceFlags.assert_not_called()


@pytest.mark.parametrize("bus", ["usb", "scsi"])
def test_hotplug_temporary_cdrom(bus):
    # Attach installer media without persisting an unintended drive change.
    dom = Mock()
    xml = ET.fromstring(f"""<domain><devices><controller type="{bus}"/>
        <disk device="disk"><target dev="sda"/></disk></devices></domain>""")
    target.update_cdrom(dom, xml, "", "", "/disc.iso")
    payload, flags = dom.attachDeviceFlags.call_args.args
    disk = ET.fromstring(payload)
    assert flags == libvirt.VIR_DOMAIN_AFFECT_LIVE
    assert disk.get("device") == "cdrom" and disk.find("readonly") is not None
    assert disk.find("target").attrib == {"dev": "sdb", "bus": bus}
    assert disk.find("source").get("file") == "/disc.iso"
    dom.updateDeviceFlags.assert_not_called()


def test_live_iso_checks_identity_and_rolls_back_unused_copy(history, monkeypatch):
    # Check live ISO checks identity and rolls back unused copy.
    conn, dom, pool, volume = Mock(), Mock(), Mock(), Mock()
    guest = dict(uuid="123", name="demo")
    uri = "qemu:///system"
    source = history / "repair.iso"
    source.write_bytes(b"image")
    monkeypatch.setattr(target.libvirt, "open", lambda uri: conn)
    conn.lookupByUUIDString.return_value = dom
    dom.name.return_value = "demo"
    dom.UUIDString.return_value = "123"
    dom.info.return_value = [libvirt.VIR_DOMAIN_RUNNING]
    dom.XMLDesc.return_value = "<domain><devices/></domain>"
    dom.ID.return_value = 7
    conn.listAllDomains.return_value = []
    pool.name.return_value = "default"
    conn.storagePoolLookupByName.return_value = pool
    pool.storageVolLookupByName.return_value = volume
    monkeypatch.setattr(target, "live_pool", lambda *_: pool)

    def upload(c, p, path, name):
        # Simulate a storage upload.
        assert c == conn and p == pool and path == source
        copy = history / name
        copy.write_bytes(source.read_bytes())
        volume.path.return_value = str(copy)
        dom.ID.return_value = 8
        return volume

    monkeypatch.setattr(target, "upload", upload)
    with pytest.raises(ValueError, match="restarted"):
        target.change_media(uri, guest, 7, "", "", str(source))
    volume.delete.assert_called_once_with(0)
    assert not list(history.glob("stage-*")) and source.read_bytes() == b"image"
    dom.name.return_value = "other"
    with pytest.raises(ValueError, match="identity"):
        target.change_media(uri, guest, 8, "", "", str(source))
    dom.attachDeviceFlags.assert_not_called()
    dom.updateDeviceFlags.assert_not_called()
