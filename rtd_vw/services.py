"""Share inventory and checked machine operations between the desktop and CLI."""

import re
import secrets
import subprocess
import time
import xml.etree.ElementTree as ET
from contextlib import closing
from uuid import uuid4

import libvirt

from . import providers, store, target, transport

STATES = [
    "Unknown",
    "Running",
    "Blocked",
    "Paused",
    "Shutting down",
    "Stopped",
    "Crashed",
    "Suspended",
]
POWER = {
    "start": "create",
    "pause": "suspend",
    "resume": "resume",
    "shutdown": "shutdown",
    "off": "destroy",
    "restart": "reboot",
    "reset": "reset",
    "undefine": "undefine",
}


def attributes(xml, name):
    root = ET.fromstring(xml)
    marker = root.find(f"./metadata/{{{target.TEMPLATE_NS}}}template")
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


def inventory(uri):
    with closing(transport.connect(uri)) as conn:
        info = conn.getInfo()
        data = dict(
            arch=info[0],
            memory=info[1],
            cpus=info[2],
            free=conn.getFreeMemory() // 1048576,
            kvm="type='kvm'" in conn.getCapabilities(),
            vms=[],
            networks=[],
            pools=[],
        )
        for d in conn.listAllDomains():
            state, maximum, ram, cpu, ns = d.info()
            data["vms"].append(
                dict(
                    name=d.name(),
                    **attributes(d.XMLDesc(0), d.name()),
                    uuid=d.UUIDString(),
                    state=STATES[state],
                    cpu=cpu,
                    memory=ram // 1024,
                    time_ns=ns,
                    sample_ns=time.monotonic_ns(),
                )
            )
        for net in conn.listAllNetworks():
            xml = ET.fromstring(net.XMLDesc(0))
            mode = xml.find("forward")
            ip = xml.find("ip")
            summary = (
                mode.get("mode", "routed").upper() if mode is not None else "Isolated"
            )
            if ip is not None:
                summary += " · " + ip.get("address", "")
            data["networks"].append(
                dict(
                    name=net.name(),
                    summary=summary,
                    active=bool(net.isActive()),
                    autostart=bool(net.autostart()),
                )
            )
        for pool in conn.listAllStoragePools():
            state, size, used, free = pool.info()
            active = bool(pool.isActive())
            definition = (
                ET.fromstring(pool.XMLDesc(0)) if active else ET.Element("pool")
            )
            data["pools"].append(
                dict(
                    name=pool.name(),
                    path=definition.findtext("target/path"),
                    directory=definition.get("type") == "dir",
                    active=active,
                    autostart=bool(pool.autostart()),
                    capacity=size,
                    used=used,
                    free=free,
                )
            )
        return data


def track(host, label, fn):
    i = store.start(host, label)
    try:
        result = fn()
    except Exception as exc:
        store.finish(i, "failed", str(exc)[:500])
        raise
    store.finish(i, "completed", "Completed")
    return result


def submit(
    p,
    trust=False,
    download=False,
    reviewed=None,
    rerun=False,
    expected_uuid=None,
    override=None,
    commands="",
    accept_license=False,
    windows_index=None,
    virtio_iso=None,
    windows_key="",
):
    uri = store.hosts()[p.host]
    if rerun:
        jobs = providers.script_jobs(p, store.SCRIPTS, trust)
        if not jobs:
            raise ValueError("No scripts in profile")
        with closing(transport.connect(uri)) as conn:
            uuid = domain(conn, p.name, expected_uuid, "automate").UUIDString()
        data = p.model_dump() | dict(
            id=secrets.token_hex(16),
            post_install=jobs,
            uuid=uuid,
            rerun=True,
            baseline_snapshot=False,
        )
    elif download:
        data = p.model_dump() | dict(
            id=secrets.token_hex(16), download=True, ubuntu_desktop=p.ubuntu_desktop
        )
    else:
        if p.install_mode == "auto" and override is None:
            if p.distribution in ("windows", "rhel", "sles") and not accept_license:
                raise ValueError(
                    "Confirm the guest OS license for this deployment (--accept-license)."
                )
            if p.distribution == "windows":
                if not windows_index or not 1 <= windows_index <= 999:
                    raise ValueError(
                        "Choose the Windows edition index from the installation image (1–999)."
                    )
                if (
                    not virtio_iso
                    or not virtio_iso.startswith("/")
                    or not virtio_iso.lower().endswith(".iso")
                ):
                    raise ValueError(
                        "Supply the absolute path to a trusted virtio-win ISO on the target host."
                    )
                if p.bus != "sata" or p.nic != "e1000e":
                    raise ValueError(
                        "Use SATA and e1000e for Windows Setup without additional storage or network drivers."
                    )
                if p.version == "11" and (
                    p.firmware != "secure"
                    or not p.tpm
                    or p.disk_gib < 64
                    or p.memory_mib < 4096
                    or p.cores * p.sockets * p.threads < 2
                ):
                    raise ValueError(
                        "Windows 11 requires Secure Boot, TPM, 64 GiB disk, 4 GiB RAM and 2 vCPUs."
                    )
        data = providers.plan(
            p,
            store.SCRIPTS,
            trust,
            override=override,
            commands=commands,
            accept_license=accept_license,
            windows_index=windows_index,
            virtio_iso=virtio_iso,
            windows_key=windows_key,
        )
        # Bind Activity to the real domain before virt-install starts, even on SSH hosts.
        data["uuid"] = str(uuid4())
    if reviewed is not None and reviewed != data["post_install"]:
        raise ValueError("Script changed after review; please review again")
    i = store.start(
        p.host,
        (
            "Download " + p.version
            if download
            else ("Automate " if rerun else "Deploy ") + p.name
        ),
        data["id"],
        vm_uuid=data.get("uuid") if not rerun else None,
    )
    try:
        if not transport.address(uri) and not rerun:
            paths = store.local_paths()
            data["iso_directory"] = paths["iso"]
            if not download:
                data["definition_directory"] = paths["definitions"]
        transport.launch(uri, data)
    except PermissionError as exc:
        store.finish(i, "failed", str(exc))
        raise
    except (subprocess.TimeoutExpired, RuntimeError) as exc:
        reason = f"Submission unconfirmed for task {i}. Check Activity and the host before submitting again."
        store.finish(i, "unconfirmed", reason)
        raise RuntimeError(reason) from exc
    except Exception:
        store.finish(i, "failed", "Could not launch target worker")
        raise
    return {"task": i}


ALLOWED_STATES = {
    "start": {"Stopped"},
    "pause": {"Running"},
    "resume": {"Paused"},
    "shutdown": {"Running"},
    "restart": {"Running"},
    "off": {"Running", "Paused"},
    "reset": {"Running", "Paused"},
    "console": {"Running", "Paused"},
    "serial": {"Running", "Paused"},
    "settings": {"Stopped"},
    "clone": {"Stopped"},
    "template-copy": {"Stopped"},
    "repair-title": {"Stopped"},
    "undefine": {"Stopped"},
    "snapshot": {"Running", "Paused", "Stopped"},
    "restore": {"Running", "Paused", "Stopped"},
    "delete-snapshot": {"Running", "Paused", "Stopped"},
    "automate": {"Running"},
}


def permitted(vm, op):
    return bool(
        vm
        and not (
            op in ("clone", "template-copy") and vm.get("template_stage") == "building"
        )
        and vm["state"] in ALLOWED_STATES.get(op, ())
        and vm.get("writable", True)
    )


def domain(c, name, uuid=None, op=None):
    if uuid is None:
        return c.lookupByName(name)
    d = c.lookupByUUIDString(uuid)
    if d.name() != name or d.UUIDString() != uuid:
        raise ValueError("Machine identity has changed. Refresh and select it again.")
    if op and not permitted({"state": STATES[d.info()[0]]}, op):
        raise ValueError("Machine state or permissions changed. Refresh and try again.")
    return d


def details(uri, name, uuid=None):
    with closing(transport.connect(uri)) as c:
        d = domain(c, name, uuid)
        xml = d.XMLDesc(2 if d.isPersistent() else 0)
        snaps = []
        for s in d.listAllSnapshots():
            root = ET.fromstring(s.getXMLDesc())
            snaps.append(
                dict(
                    name=s.getName(),
                    parent=root.findtext("parent/name"),
                    created=root.findtext("creationTime"),
                    current=bool(s.isCurrent()),
                    description=root.findtext("description"),
                    memory=root.find("memory").get("snapshot", "unknown")
                    if root.find("memory") is not None
                    else "unknown",
                )
            )
        return xml, snaps


def valid(name):
    if not re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}", name):
        raise ValueError("Invalid name")
    return name


def clone_name(name):
    if name.lower().startswith("template"):
        raise ValueError("Choose a VM name that does not start with Template.")
    return valid(name)


def clone_storage(conn, source, name, pool_name):
    if not pool_name and not source.name().lower().startswith("template"):
        return ["--auto-clone"]
    # virt-clone's auto naming preserves the template prefix on extra disks.
    # Resolve each source pool separately when "Same as source" is selected.
    destinations = {}

    def destination(disk):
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
        filename = target.disk_name(name, len(args) // 2 + 1, fmt)
        if filename in existing:
            raise ValueError(f"{filename} already exists in {path}")
        args.extend(["--file", path.rstrip("/") + "/" + filename])
    if not args:
        raise ValueError("No private disks to copy")
    return args


def prepare_clone(conn, source, clone, size, *, template=False):
    xml = clone.XMLDesc(0)
    root = ET.fromstring(xml)
    marked = attributes(xml, clone.name()).get("template_stage")
    if source.UUIDString() == clone.UUIDString() or clone.isActive():
        raise ValueError("Expected an independent stopped clone")
    marker = root.find(f"./metadata/{{{target.TEMPLATE_NS}}}template")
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
        from .hardware import resize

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
    if size or marked or template or remove_title:
        conn.defineXML(ET.tostring(root, encoding="unicode"))


def copy_local_definition(uri, dom):
    if not transport.address(uri):
        try:
            target.save_definition(dom, store.profiles())
        except (OSError, libvirt.libvirtError) as exc:
            raise RuntimeError(
                f"VM changes applied but the XML copy could not be saved: {exc}"
            ) from exc


def action(host, name, op, value=None, *, uuid=None):
    uri = store.hosts()[host]

    def perform():
        with closing(transport.connect(uri)) as c:
            d = domain(c, name, uuid, op)
            if op in POWER:
                if op == "undefine" and d.isActive():
                    raise ValueError("Shut down first")
                if op == "undefine" and value == "template":
                    # Baseline snapshots and UEFI variables prevent a plain undefine.
                    flags = libvirt.VIR_DOMAIN_UNDEFINE_SNAPSHOTS_METADATA
                    if ET.fromstring(d.XMLDesc(0)).find("./os/nvram") is not None:
                        flags |= libvirt.VIR_DOMAIN_UNDEFINE_KEEP_NVRAM
                    return d.undefineFlags(flags)
                return getattr(d, POWER[op])()
            if op == "snapshot":
                d.snapshotCreateXML(
                    f"<domainsnapshot><name>{valid(value)}</name></domainsnapshot>"
                )
            elif op == "restore":
                d.revertToSnapshot(d.snapshotLookupByName(value))
            elif op == "delete-snapshot":
                d.snapshotLookupByName(value).delete()
            elif op == "repair-title":
                attrs = attributes(d.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE), name)
                if d.isActive() or not attrs.get("legacy_title"):
                    raise ValueError(
                        "Select a stopped template with a legacy RTD title."
                    )
                target.template_metadata(
                    d, attrs["template_role"], attrs["os"], attrs["template_stage"]
                )
                d.setMetadata(
                    libvirt.VIR_DOMAIN_METADATA_TITLE,
                    name,
                    None,
                    None,
                    libvirt.VIR_DOMAIN_AFFECT_CONFIG,
                )
                copy_local_definition(uri, d)
            elif op == "settings":
                if d.isActive():
                    raise ValueError("Shut down before editing hardware")
                root = ET.fromstring(value)
                if (
                    root.findtext("uuid") != d.UUIDString()
                    or root.findtext("name") != name
                ):
                    raise ValueError("Cannot change VM identity")
                store.put("backup:" + host + d.UUIDString(), d.XMLDesc(2))
                updated = c.defineXMLFlags(value, 1)
                copy_local_definition(uri, updated)
            elif op in ("clone", "template-copy"):
                if d.isActive():
                    raise ValueError("Shut down the source first")
                template = op == "template-copy"
                if template:
                    new, pool_name = value
                    if not valid(new).startswith("Template_") or not pool_name:
                        raise ValueError(
                            "Choose a Template_ name and a destination folder"
                        )
                    custom, size = False, None
                else:
                    new, custom, *sizes = value
                    clone_name(new)
                    size = sizes[0] if sizes else None
                    pool_name = sizes[1] if len(sizes) > 1 else None
                if attributes(d.XMLDesc(0), name).get("template_stage") == "building":
                    raise ValueError("Template has not finished installation")
                args = [
                    "virt-clone",
                    "--connect",
                    transport.connect_uri(uri),
                    "--original",
                    name,
                    "--name",
                    new,
                    *clone_storage(c, d, new, pool_name),
                ]
                if name.startswith("-"):
                    raise ValueError("Invalid source")
                if subprocess.run(args, capture_output=True).returncode:
                    raise RuntimeError(
                        "Clone failed; check source disks and available space"
                    )
                try:
                    prepare_clone(c, d, c.lookupByName(new), size, template=template)
                except Exception as exc:
                    raise RuntimeError(
                        f"Clone {new} exists but setup failed: {exc}"
                    ) from exc
                if custom == "agent":
                    job = secrets.token_hex(16)
                    task = store.start(host, "Personalize " + new, job)
                    try:
                        transport.launch(
                            uri,
                            dict(
                                id=job,
                                name=new,
                                uuid=c.lookupByName(new).UUIDString(),
                                personalize=True,
                            ),
                        )
                    except Exception:
                        store.finish(
                            task,
                            "failed",
                            "Clone exists; identity worker launch failed",
                        )
                        raise
                elif custom in (True, "sysprep"):
                    args = [
                        "virt-sysprep",
                        "-c",
                        transport.target_uri(uri),
                        "-d",
                        new,
                        "--operations",
                        "machine-id,ssh-hostkeys,net-hwaddr,dhcp-client-state,hostname",
                        "--hostname",
                        new,
                    ]
                    if transport.address(uri):
                        import shlex

                        args = transport.ssh(uri) + [shlex.join(args)]
                    if subprocess.run(args, capture_output=True).returncode:
                        raise RuntimeError(
                            "Clone exists but sysprep failed; keep it stopped"
                        )
                if not transport.address(uri):
                    copy_local_definition(uri, c.lookupByName(new))
                if custom == "agent":
                    return {"task": task}
            else:
                raise ValueError("Unknown operation")

    return track(host, op + " " + name, perform)


def resource(host, kind, name, op, value=None):
    def perform():
        with closing(transport.connect(store.hosts()[host])) as c:
            network = kind == "Networks"
            if op == "define":
                valid(name)
                if network:
                    import ipaddress

                    xml = ET.Element("network")
                    ET.SubElement(xml, "name").text = name
                    mode, source = value
                    if mode == "bridge":
                        ET.SubElement(xml, "forward", mode="bridge")
                        ET.SubElement(xml, "bridge", name=valid(source))
                    else:
                        subnet = ipaddress.IPv4Network(source)
                        if not 16 <= subnet.prefixlen <= 29:
                            raise ValueError("Use /16 to /29")
                        if mode == "nat":
                            ET.SubElement(xml, "forward", mode="nat")
                        ip = ET.SubElement(
                            xml,
                            "ip",
                            address=str(subnet[1]),
                            netmask=str(subnet.netmask),
                        )
                        ET.SubElement(
                            ET.SubElement(ip, "dhcp"),
                            "range",
                            start=str(subnet[2]),
                            end=str(subnet[-2]),
                        )
                    if name in [n.name() for n in c.listAllNetworks()]:
                        raise ValueError("Network already exists")
                    c.networkDefineXML(ET.tostring(xml, encoding="unicode"))
                else:
                    if not re.fullmatch(
                        "/[a-zA-Z0-9_./-]+", value
                    ) or ".." in value.split("/"):
                        raise ValueError("Invalid directory")
                    if name in [p.name() for p in c.listAllStoragePools()]:
                        raise ValueError("Pool already exists")
                    c.storagePoolDefineXML(
                        f"<pool type='dir'><name>{name}</name><target><path>{value}</path></target></pool>",
                        0,
                    )
                return
            obj = (
                c.networkLookupByName(name)
                if network
                else c.storagePoolLookupByName(name)
            )
            if op == "start":
                obj.create()
            elif op == "autostart":
                obj.setAutostart(
                    bool(value) if value is not None else not obj.autostart()
                )
            elif op == "xml":
                return obj.XMLDesc(0)
            elif not network and op == "volumes":
                return (
                    "\n".join(
                        f"{v.name()}   {v.info()[1] / 2**30:.2f} GiB"
                        for v in obj.listAllVolumes()
                    )
                    or "No volumes"
                )
            elif not network and op == "create":
                label, size = value
                if not 1 <= int(size) <= 65536:
                    raise ValueError("Invalid capacity")
                obj.createXML(
                    f"<volume><name>{valid(label)}</name><capacity unit='GiB'>{int(size)}</capacity><target><format type='qcow2'/></target></volume>",
                    0,
                )
            else:
                raise ValueError("Invalid action")

    return track(host, op + " " + name, perform)
