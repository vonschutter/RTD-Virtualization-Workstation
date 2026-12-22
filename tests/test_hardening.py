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
    monkeypatch.setattr(store, "ROOT", tmp_path / "db")
    monkeypatch.setattr(store, "SCRIPTS", tmp_path / "scripts")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    return target.state_root()


def test_helpers_preserve_safe_import_path(tmp_path):
    command = transport.python(
        "qemu:///system", "import sys;print(sys.flags.safe_path)"
    )
    assert subprocess.check_output(command, cwd=tmp_path, text=True).strip() == "True"
    assert "python3 -P -c" in transport.python("qemu+ssh://lab/system", "pass")[-1]


def test_nonprivate_password_ignored_not_locale(tmp_path, monkeypatch):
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
    conn = Mock()
    guest = conn.lookupByUUIDString.return_value
    guest.UUIDString.return_value = uid
    guest.name.return_value = name
    with pytest.raises(ValueError, match="identity"):
        target.deployment_domain(conn, dict(name="lab", uuid="id"))
    conn.lookupByName.assert_not_called()
    guest.setMetadata.assert_not_called()


def test_schema_upgrade_and_read_only_queries(history):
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


def test_incremental_journal_batch_and_no_duplicate_writes(history, monkeypatch):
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
    store.add("slow", "qemu+ssh://slow/system")
    store.start("slow", "Slow", "d" * 32)
    store.start("local", "Fast", "e" * 32)
    released = threading.Event()
    healthy = threading.Event()
    calls = []

    def read(uri, jobs):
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
    token, guest, vol, _, _ = media
    assert target.staged_media("qemu:///system")[0]["token"] == token

    def eject(xml, flags):
        assert ET.fromstring(xml).find("source") is None
        assert flags == libvirt.VIR_DOMAIN_AFFECT_CONFIG
        guest.XMLDesc.return_value = "<domain/>"

    guest.updateDeviceFlags.side_effect = eject
    target.staged_media("qemu:///system", token)
    assert guest.XMLDesc.call_count == 2
    vol.delete.assert_called_once_with(0)
    assert not target.staged_media("qemu:///system")


def test_event_refresh_only_invalidates_one_domain(monkeypatch):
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
    import sys

    job = "b" * 32
    (history / (job + ".jsonl")).write_text('[1,"completed","done"]\n')
    monkeypatch.setattr(
        transport, "python", lambda uri, code: [sys.executable, "-P", "-c", code]
    )
    result = transport.event_batch("qemu+ssh://lab/session", {job: 0})
    assert result[job][2] == [[1, "completed", "done"]]
