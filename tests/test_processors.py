#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  test_processors.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      CPU policy, compatibility and migration checks with isolated domain definitions.
#:: Value:        Catch regressions in processors before deployment.
#:: Usage:        Run from the checkout as a normal user, without sudo.
#:: Examples:     .venv/bin/python -m pytest -q tests/test_processors.py
#:: Dependencies: Workstation test environment, pytest and the dependencies in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""CPU policy, compatibility and migration checks with isolated domain definitions."""

import json
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import Mock

import libvirt
import pytest

from rtd_vw import cli, cloning, processors, profile, services, target

HOST = {
    "arch": "x86_64",
    "vendor": "Intel",
    "brand": "Intel(R) Core(TM) i5-4460S CPU @ 2.90GHz",
    "flags": ["lm", "nx", "cx16", "sse4_2", "popcnt"],
    "modes": ["host-model", "host-passthrough", "custom"],
    "models": ["Haswell", "qemu64"],
    "max_vcpus": 8,
}
NEW = HOST | {
    "vendor": "AMD",
    "brand": "AMD Ryzen 5 5600X 6-Core Processor",
    "models": ["EPYC-Rome", "qemu64"],
}
XML = """<domain type="kvm"><name>Template_Windows11_VDI</name><uuid>identity</uuid>
<memory unit="MiB">4096</memory><vcpu placement="static">4</vcpu>
<os><type arch="x86_64" machine="pc-q35-8.2">hvm</type><loader secure="yes"/></os>
<cpu mode="host-passthrough" migratable="on" check="none"/>
<devices><tpm model="tpm-tis"><backend type="emulator" version="2.0"/></tpm>
<disk device="disk"><target dev="vda"/></disk></devices></domain>"""


def test_host_specific_choices_and_unknown_fallback():
    # Check host specific choices and unknown fallback.
    conn = Mock()
    caps = "<capabilities><host><cpu><arch>x86_64</arch><vendor>Intel</vendor><model>Haswell</model></cpu></host></capabilities>"
    conn.getDomainCapabilities.return_value = """<domainCapabilities><vcpu max="128"/><cpu>
    <mode name="host-model" supported="yes"><model>Haswell</model></mode>
    <mode name="maximum" supported="no"/>
    <mode name="custom" supported="yes">
      <model usable="yes">Haswell-v4</model><model usable="no">Broadwell</model>
      <model usable="unknown">uncertain</model><model usable="yes">qemu64,disable=nx</model>
    </mode></cpu></domainCapabilities>"""
    result = processors.capabilities(conn, caps, "q35")
    assert result["models"] == ["Haswell-v4"] and result["max_vcpus"] == 128
    assert result["modes"] == ["custom", "host-model"]
    conn.getDomainCapabilities.assert_called_once_with(None, "x86_64", "q35", "kvm")
    conn.getDomainCapabilities.side_effect = libvirt.libvirtError("unsupported")
    fallback = processors.capabilities(conn, caps)
    assert fallback["vendor"] == "Intel" and "unavailable" in fallback


def test_processor_draft_and_topology_do_not_change_source():
    # Check processor draft and topology do not change source.
    root = ET.fromstring(XML)
    before = ET.tostring(root)
    draft = processors.edit_cpu(root, HOST, "custom", "Haswell", 2, 2, 2)
    assert ET.tostring(root) == before
    assert draft.findtext("uuid") == "identity"
    assert draft.find("vcpu").get("placement") == "static"
    assert draft.findtext("vcpu") == "8"
    assert draft.find("cpu/topology").attrib == {
        "sockets": "2",
        "cores": "2",
        "threads": "2",
    }
    assert draft.find("cpu").attrib == {"mode": "custom", "match": "exact"}
    assert (
        draft.findtext("cpu/model") == "Haswell"
        and draft.find("cpu/model").get("fallback") == "forbid"
    )
    assert ET.tostring(draft.find("devices")) == ET.tostring(root.find("devices"))
    changed = processors.edit_cpu(draft, HOST, "host-model", None, 1, 2, 1)
    assert changed.find("cpu/model") is None
    assert changed.find("cpu").attrib == {"mode": "host-model"}


@pytest.mark.parametrize("topo", [(0, 2, 1), (1, 3, 3), (1, 1, 9)])
def test_bad_topology_or_host_limit(topo):
    # Reject inconsistent CPU geometry and allocations above host limits.
    with pytest.raises(ValueError):
        processors.edit_cpu(ET.fromstring(XML), HOST, "host-model", "", *topo)


def test_cpu_policy_guards():
    # Reject processor combinations unsupported by the selected policy.
    root = ET.fromstring(XML)
    with pytest.raises(ValueError, match="usable"):
        processors.edit_cpu(root, HOST, "custom", "EPYC", 1, 2, 2)
    feature = ET.SubElement(
        root.find("cpu"), "feature", policy="disable", name="sse4.2"
    )
    with pytest.raises(ValueError, match="Advanced XML"):
        processors.edit_cpu(root, HOST, "host-model", "", 1, 2, 2)
    safe = processors.edit_cpu(root, HOST, "host-passthrough", "", 1, 2, 2)
    assert safe.find("cpu/feature").attrib == feature.attrib
    assert "sse4.2" in processors.windows_check(NEW, processors.guest_info(safe))[0]
    ET.SubElement(root, "cputune")
    with pytest.raises(ValueError, match="pinning"):
        processors.edit_cpu(root, HOST, "host-passthrough", "", 1, 2, 2)


def test_custom_profile_round_trip_and_command():
    # Check custom profile round trip and command.
    p = profile.Profile(
        schema_version=1,
        name="unit",
        cpu="custom",
        cpu_model="Haswell-v4",
        sockets=2,
        cores=2,
        threads=2,
    )
    assert profile.parse(profile.dump(p)) == p
    args = target.command(
        p.model_dump() | {"uri": "qemu:///session"}, "installer.iso", "seed"
    )
    assert (
        args[args.index("--cpu") + 1]
        == "mode=custom,model=Haswell-v4,model.fallback=forbid,match=exact"
    )
    assert args[args.index("--vcpus") + 1] == "sockets=2,cores=2,threads=2"
    assert (
        json.loads((Path(__file__).parents[1] / "profile.schema.json").read_text())
        == profile.Profile.model_json_schema()
    )


@pytest.mark.parametrize(
    "fields",
    [
        {"cpu": "custom"},
        {"cpu_model": "Haswell"},
        {"cpu": "custom", "cpu_model": "Haswell,disable=nx"},
        {"sockets": 16, "cores": 512},
    ],
)
def test_bad_cpu_profile(fields):
    # Stop invalid processor settings at profile validation.
    with pytest.raises(ValueError):
        profile.Profile(schema_version=1, name="unit", **fields)


def test_template_metadata_and_compatibility_warnings():
    # Check template metadata and compatibility warnings.
    guest = processors.guest_info(ET.fromstring(XML))
    assert guest["windows11"] and guest["tpm2"] and guest["secure"]
    assert processors.clone_check(NEW, guest, None)[1]  # Unknown disk capacity.
    guest["disk_gib"] = 100
    message, warn = processors.clone_check(HOST, guest, None)
    assert warn and "generation 4" in message and "unsupported" in message
    assert not processors.clone_check(NEW, guest, None)[1]
    message, warn = processors.clone_check(NEW, guest, [1, 2048, 24])
    assert warn and "2 vCPUs" in message and "4 GiB" in message
    assert processors.windows_check({})[1]
    assert "POPCNT" in processors.windows_check(NEW | {"flags": ["lm"]})[0]
    assert not processors.clone_check(HOST, guest | {"windows11": False}, None)[1]
    root = ET.fromstring(XML.replace("Template_Windows11_VDI", "Generic"))
    meta = ET.SubElement(root, "metadata")
    ET.SubElement(
        meta, f"{{{target.TEMPLATE_NS}}}template", distribution="windows", version="11"
    )
    assert processors.guest_info(root)["windows11"]


def test_clone_growth_and_model_features():
    # Preserve required CPU features while increasing clone resources.
    guest = processors.guest_info(ET.fromstring(XML)) | {"disk_gib": 40}
    assert processors.clone_check(NEW, guest, None)[1]
    assert not processors.clone_check(NEW, guest, [4, 4096, 80])[1]
    assert guest["disk_gib"] == 40
    flags = [flag for flag in NEW["flags"] if flag != "popcnt"]
    guest.update(mode="custom", model_flags=flags, disk_gib=100)
    text, warn = processors.clone_check(NEW, guest, [4, 4096, 20])
    assert warn and "Virtual CPU model lacks: POPCNT" in text
    assert "OS disk" not in text


def test_clone_checks_topology_before_copying():
    # Check clone checks topology before copying.
    source = processors.edit_cpu(ET.fromstring(XML), HOST, "host-model", None, 2, 1, 2)
    xml = ET.tostring(source, encoding="unicode")
    plan = {"size": [6, 4096, 100], "identity": False, "id": "clone"}
    with pytest.raises(ValueError, match="sockets and threads"):
        cloning.draft_clone(xml, plan)
    plan["size"][0] = 8
    draft, _ = cloning.draft_clone(xml, plan)
    assert ET.fromstring(draft).find("cpu/topology").attrib == {
        "sockets": "2",
        "cores": "2",
        "threads": "2",
    }
    assert source.findtext("vcpu") == "4"


@pytest.mark.parametrize("model,cores", [("unsupported", 2), ("Haswell", 9)])
def test_deploy_rechecks_cpu_before_storage(monkeypatch, model, cores):
    # Check deploy rechecks CPU before storage.
    conn = Mock()
    monkeypatch.setattr(target.libvirt, "open", lambda uri: conn)
    monkeypatch.setattr(target, "cpu_options", lambda _: HOST)
    plan = {
        "uri": "qemu:///system",
        "cpu": "custom",
        "cpu_model": model,
        "sockets": 1,
        "cores": cores,
        "threads": 1,
    }
    with pytest.raises(ValueError, match="CPU"):
        target.deploy(plan, None, lambda _: None)
    conn.storagePoolLookupByName.assert_not_called()


def test_migration_uses_exact_guest_machine_and_no_mutations():
    # Check migration uses exact guest machine and no mutations.
    conn = Mock()
    root = ET.fromstring(XML)
    text = processors.migration_check(conn, root, HOST, NEW)
    assert "Do not live migrate" in text and "Common usable CPU models: qemu64" in text
    draft = processors.edit_cpu(root, HOST, "custom", "Haswell", 1, 2, 1)
    conn.compareHypervisorCPU.return_value = libvirt.VIR_CPU_COMPARE_INCOMPATIBLE
    assert "CPU mismatch" in processors.migration_check(conn, draft, HOST, NEW)
    args = conn.compareHypervisorCPU.call_args.args
    assert args[:4] == (None, "x86_64", "pc-q35-8.2", "kvm")
    assert ET.fromstring(args[4]).findtext("model") == "Haswell"
    conn.compareHypervisorCPU.return_value = libvirt.VIR_CPU_COMPARE_IDENTICAL
    assert "CPU model check passed" in processors.migration_check(
        conn, draft, HOST, HOST
    )
    assert "Review required" in processors.migration_check(conn, draft, HOST, {})
    conn.compareHypervisorCPU.side_effect = libvirt.libvirtError("not supported")
    assert "Review required" in processors.migration_check(conn, draft, HOST, HOST)
    conn.defineXML.assert_not_called()


def test_read_only_report_and_cli(monkeypatch):
    # Compare CLI processor output with the read-only inspection report.
    conn = Mock()
    guest = conn.lookupByName.return_value
    guest.name.return_value = "Template_Windows11_VDI"
    guest.XMLDesc.return_value = XML
    guest.blockInfo.return_value = [100 * 2**30, 0, 0]
    monkeypatch.setattr(services.store, "hosts", lambda: {"local": "src", "lab": "dst"})
    monkeypatch.setattr(processors.transport, "connect", lambda _: conn)
    monkeypatch.setattr(
        processors, "host_details", lambda _, uri, root: HOST if uri == "src" else NEW
    )
    args = cli.parser().parse_args(
        ["vm", "compatibility", guest.name(), "--destination", "lab"]
    )
    report = cli.dispatch(args)["report"]
    assert "100 GiB" in report and "i5-4460S" in report and "5600X" in report
    assert "Do not live migrate" in report
    guest.create.assert_not_called()
    guest.shutdown.assert_not_called()
    guest.migrate.assert_not_called()
    conn.defineXML.assert_not_called()
