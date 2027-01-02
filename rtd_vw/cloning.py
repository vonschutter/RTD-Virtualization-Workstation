#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  cloning.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      Shared domain helpers and detachable clone worker; keep remote dependencies
#::               minimal.
#:: Value:        Keep disk copies and guest definitions aligned.
#:: Usage:        Use through the Workstation launcher as the desktop user.
#:: Examples:     rtd-workstation
#:: Dependencies: Python 3.11+ and the Workstation runtime declared in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""Shared domain helpers and detachable clone worker; keep remote dependencies minimal."""

import re
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from contextlib import closing

import libvirt

# On the host, transport appends this module to the standalone target worker.
if __name__ != "rtd_target":
    from .target import (
        TEMPLATE_NS,
        deployment_domain,
        disk_name,
        personalize,
        run,
        save_definition,
        state_root,
    )


def attributes(xml, name):
    """Collect the domain attributes needed for cloning."""
    root = xml if isinstance(xml, ET.Element) else ET.fromstring(xml)
    if root.find(f"metadata/{PENDING}") is not None:
        return dict(clone_pending=True, os="unknown")
    marker = root.find(f"./metadata/{{{TEMPLATE_NS}}}template")
    legacy = name.startswith("Template") and root.findtext("title", "").startswith(
        "RTD:"
    )
    if marker is not None:
        return dict(
            legacy_title=legacy,
            template_role=marker.get("role"),
            os=marker.get("distribution"),
            template_stage=marker.get("stage"),
        )
    # Older builds used the display title. During virt-install only, the
    # description carries the stage until we can set namespaced metadata.
    value = root.findtext("title", "")
    if name.startswith("Template") and value == name:
        value = root.findtext("description", "")
    match = re.fullmatch(r"RTD:(server|vdi):([a-z0-9]+):(building|manual|ready)", value)
    if match:
        return dict(
            template_role=match[1],
            os=match[2],
            template_stage=match[3],
            legacy_title=legacy,
        )
    identity = root.find("./metadata/{*}libosinfo/{*}os")
    hint = (
        (identity.get("id", "") if identity is not None else "") + " " + name
    ).lower()

    for family in (
        "opensuse",
        "sles",
        "zorin",
        "kali",
        "ubuntu",
        "debian",
        "fedora",
        "windows",
        "centos",
        "rocky",
        "almalinux",
        "rhel",
        "archlinux",
        "freebsd",
    ):
        if family in hint:
            return dict(os=family)

    return dict(os="windows" if re.search(r"\bwin\d", hint) else "unknown")


def memory_mib(root):
    """Read the guest memory allocation in MiB."""
    node = root.find("memory")
    if node is None:
        raise ValueError("Missing memory size")
    unit = node.get("unit", "KiB").lower()
    scales = {"b": 1, "bytes": 1}

    for power, prefix in enumerate("kmgtpe", 1):
        scales[prefix] = scales[prefix + "ib"] = 1024**power
        scales[prefix + "b"] = 1000**power

    if unit not in scales:
        raise ValueError("Unknown memory unit")
    return int(node.text) * scales[unit] // 2**20


def simple_topology(root):
    """Never silently discard a hand-tuned CPU layout in the editor or a clone."""
    vcpu = root.find("vcpu")
    if (
        vcpu is None
        or vcpu.get("current") is not None
        or vcpu.get("cpuset")
        or any(
            root.find(path) is not None
            for path in ("vcpus", "cpu/numa", "cputune", "numatune")
        )
    ):
        raise ValueError(
            "This guest uses NUMA, CPU pinning or hotplug. Use Advanced XML."
        )
    topology = root.find("cpu/topology")
    if topology is not None and any(
        v != "1"
        for k, v in topology.attrib.items()
        if k not in ("sockets", "cores", "threads")
    ):
        raise ValueError("Multi-die or clustered topology requires Advanced XML.")
    return topology


def resize(root, cpu, ram):
    """Apply the selected size to the clone definition."""
    if not 1 <= cpu <= 512 or not 128 <= ram <= 4194304:
        raise ValueError("Invalid CPU or memory size")
    if cpu != int(root.findtext("vcpu")):
        topology = simple_topology(root)
        if topology is not None:
            factor = int(topology.get("sockets", "1")) * int(
                topology.get("threads", "1")
            )
            if not factor or cpu % factor:
                raise ValueError(
                    "This vCPU count conflicts with the sockets and threads. Change CPU Model & Topology or keep the source size."
                )
            topology.set("cores", str(cpu // factor))
        root.find("vcpu").text = str(cpu)
    if ram != memory_mib(root):

        for node in root.findall("memory") + root.findall("currentMemory"):
            node.set("unit", "MiB")
            node.text = str(ram)


def clone_storage(conn, source, name, pool_name):
    """Copy the source storage for the new guest."""
    if not pool_name and not source.name().lower().startswith("template"):
        return ["--auto-clone"]
    # virt-clone's auto naming preserves the template prefix on extra disks.
    # Resolve each source pool separately when "Same as source" is selected.
    destinations = {}

    def destination(disk):
        """Resolve the destination for a cloned volume."""
        key = pool_name
        if not key:
            src = disk.find("source")
            if src is None:
                raise ValueError("Choose a destination directory for this template")
            key = src.get("pool")
            if not key and src.get("file"):
                try:
                    volume = conn.storageVolLookupByPath(src.get("file"))
                    key = volume.storagePoolLookupByVolume().name()
                except libvirt.libvirtError as exc:
                    raise ValueError(
                        "Choose a destination directory for unmanaged template disks"
                    ) from exc
        if not key:
            raise ValueError("Choose a destination directory for this template")
        if key not in destinations:
            pool = conn.storagePoolLookupByName(key)
            definition = ET.fromstring(pool.XMLDesc(0))
            path = definition.findtext("target/path")
            if (
                not pool.isActive()
                or definition.get("type") != "dir"
                or not path
                or not path.startswith("/")
            ):
                raise ValueError("Choose an active directory pool for the clone")
            pool.refresh(0)
            destinations[key] = path, set(pool.listVolumes())
        return destinations[key]

    disks = ET.fromstring(source.XMLDesc(0)).findall("./devices/disk[@device='disk']")
    args = []

    for disk in disks:
        if disk.find("readonly") is not None or disk.find("shareable") is not None:
            if name.startswith("Template_"):
                raise ValueError(
                    "A template copy requires private disks. Detach shared or read-only disks first."
                )
            continue
        driver = disk.find("driver")
        fmt = driver.get("type") if driver is not None else "raw"
        if fmt not in ("raw", "qcow2") or disk.get("type") not in ("file", "volume"):
            raise ValueError("Choose source storage for non-file or special disks")
        path, existing = destination(disk)
        filename = disk_name(name, len(args) // 2 + 1, fmt)
        if filename in existing:
            raise ValueError(f"{filename} already exists in {path}")
        args.extend(["--file", path.rstrip("/") + "/" + filename])

    if not args:
        raise ValueError("No private disks to copy")
    return args


def prepare_clone(conn, source, clone, size, *, template=False):
    """Prepare the clone definition and its storage plan."""
    xml = clone.XMLDesc(libvirt.VIR_DOMAIN_XML_SECURE)
    root = ET.fromstring(xml)
    marked = attributes(xml, clone.name()).get("template_stage")
    if source.UUIDString() == clone.UUIDString() or clone.isActive():
        raise ValueError("Expected an independent stopped clone")
    marker = root.find(f"./metadata/{{{TEMPLATE_NS}}}template")
    if marker is not None:
        root.find("metadata").remove(marker)
    title = root.find("title")
    remove_title = title is not None and (
        template or marked or (title.text or "").lower().startswith("template")
    )
    if remove_title:
        root.remove(title)
    if template:
        ET.SubElement(root, "title").text = clone.name()
    if size:
        cpu, ram, disk = size
        resize(root, cpu, ram)
        boot = root.find("./devices/disk[@device='disk']")
        if (
            boot is None
            or boot.find("readonly") is not None
            or boot.find("shareable") is not None
        ):
            raise ValueError("Clone needs a writable, private boot disk")
        paths = "./devices/disk[@device='disk']/source"
        path = boot.find("source").get("file")
        if not path or any(
            n.get("file") == path
            for n in ET.fromstring(source.XMLDesc(0)).findall(paths)
        ):
            raise ValueError("Cannot grow an unmanaged or shared disk")
        volume = conn.storageVolLookupByPath(path)
        if volume.info()[1] < disk * 2**30:
            volume.resize(disk * 2**30, 0)
    if size or marked or template or remove_title or marker is not None:
        conn.defineXML(ET.tostring(root, encoding="unicode"))


PENDING = "{urn:rtd:workstation:clone:1}pending"


def draft_clone(xml, p):
    """Mark the new definition before virt-clone exposes it to other clients."""
    root = ET.fromstring(xml)
    if root.find(f"metadata/{PENDING}") is not None:
        raise ValueError("Source clone setup is incomplete")
    if p["identity"] and root.findall("devices/hostdev"):
        raise ValueError("Detach passthrough devices before isolated personalization")
    if p.get("size"):
        # Reject incompatible CPU layouts before virt-clone copies any disks.
        resize(root, *p["size"][:2])
    meta = root.find("metadata")
    if meta is None:
        meta = ET.SubElement(root, "metadata")
    ET.SubElement(meta, PENDING, job=p["id"])
    links = []
    if p["identity"]:

        for nic in root.findall("devices/interface"):
            link = nic.find("link")
            links.append(None if link is None else link.get("state"))
            if link is None:
                link = ET.SubElement(nic, "link")
            link.set("state", "down")

    return ET.tostring(root, encoding="unicode"), links


def finish_clone(conn, guest, job, links):
    """Finish registering the cloned guest."""
    root = ET.fromstring(
        guest.XMLDesc(libvirt.VIR_DOMAIN_XML_SECURE | libvirt.VIR_DOMAIN_XML_INACTIVE)
    )
    marker = root.find(f"metadata/{PENDING}")
    if guest.isActive() or marker is None or marker.get("job") != job:
        raise ValueError("Expected this job’s stopped, incomplete clone")
    interfaces = root.findall("devices/interface")
    if links and len(interfaces) != len(links):
        raise ValueError("Clone network configuration changed during setup")

    for index, previous in enumerate(links):
        nic = interfaces[index]
        link = nic.find("link")
        if link is None or link.get("state") != "down":
            raise ValueError("Clone network configuration changed during setup")
        if previous is None:
            nic.remove(link)
        else:
            link.set("state", previous)

    root.find("metadata").remove(marker)
    return conn.defineXML(ET.tostring(root, encoding="unicode"))


def clone_job(p, report, check_cancel):
    """Run on the host. A failed operation never removes existing guest storage."""
    uri = p["uri"]
    with closing(libvirt.open(uri)) as conn:
        source = conn.lookupByUUIDString(p["source_uuid"])
        if source.name() != p["source"] or source.isActive():
            raise ValueError("Expected the original stopped source")
        xml = source.XMLDesc(
            libvirt.VIR_DOMAIN_XML_SECURE | libvirt.VIR_DOMAIN_XML_INACTIVE
        )
        if attributes(xml, source.name()).get("template_stage") == "building":
            raise ValueError("Source installation is incomplete")
        draft, links = draft_clone(xml, p)
        paths = clone_storage(conn, source, p["name"], p["pool"])
        report("Copying guest disks · leave the source stopped")
        with tempfile.TemporaryDirectory(dir=state_root()) as folder:
            config = Path(folder) / "source.xml"
            config.write_text(draft)
            if source.isActive() or source.name() != p["source"]:
                raise ValueError("Source changed during clone preparation")
            check_cancel()
            run(
                [
                    "virt-clone",
                    "--connect",
                    uri,
                    "--original-xml",
                    str(config),
                    "--uuid",
                    p["uuid"],
                    "--name",
                    p["name"],
                    *paths,
                ],
                timeout=21600,
            )
        check_cancel()
        guest = deployment_domain(conn, p)
        report("Preparing the stopped clone")
        prepare_clone(conn, source, guest, p["size"], template=p["template"])
        check_cancel()
        if p["identity"] == "agent":
            # Never interrupt an isolated boot between start and verified shutdown.
            personalize(p, lambda message, *_: report(message))
        elif p["identity"] == "sysprep":
            report("Resetting Linux machine identity offline")
            if deployment_domain(conn, p).isActive():
                raise ValueError("Clone must remain stopped")
            run(
                [
                    "virt-sysprep",
                    "-c",
                    uri,
                    "-d",
                    p["name"],
                    "--operations",
                    "machine-id,ssh-hostkeys,net-hwaddr,dhcp-client-state,hostname",
                    "--hostname",
                    p["name"],
                ],
                timeout=3600,
            )
        # Commit point: after this, the guest can start and the task must
        # report the real outcome rather than acknowledging late cancellation.
        check_cancel()
        guest = finish_clone(conn, deployment_domain(conn, p), p["id"], links)
        if p.get("definition_directory"):
            try:
                save_definition(guest, p["definition_directory"])
            except (OSError, libvirt.libvirtError) as exc:
                report(f"Clone created but XML copy failed: {exc}")
        report("Clone ready · stopped", "completed")
