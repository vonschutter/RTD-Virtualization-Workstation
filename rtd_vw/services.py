#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  services.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      Share inventory and checked machine operations between the desktop and CLI.
#:: Value:        Keep UI and command-line operations subject to the same checks.
#:: Usage:        Use through the installed rtd-vw command as a regular user.
#:: Examples:     rtd-vw host list
#:: Dependencies: Python 3.11+ and the Workstation runtime declared in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""Share inventory and checked machine operations between the desktop and CLI."""

import ipaddress
import re
import secrets
import subprocess
import time
import xml.etree.ElementTree as ET
from contextlib import closing
from pathlib import Path
from uuid import uuid4

import libvirt

from . import processors, providers, store, target, transport
from .cloning import (
    attributes as attributes,
    clone_storage as clone_storage,
    prepare_clone as prepare_clone,
)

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


def inventory(uri):
    """One-shot snapshot for CLI and explicit connection tests."""
    with closing(transport.connect(uri)) as conn:
        return sample(conn, topology(conn), {})


def sample(conn, resources, definitions):
    """Fetch counters in one RPC when possible. Cache only immutable XML-derived fields."""
    stats = (
        libvirt.VIR_DOMAIN_STATS_STATE
        | libvirt.VIR_DOMAIN_STATS_VCPU
        | libvirt.VIR_DOMAIN_STATS_BALLOON
        | libvirt.VIR_DOMAIN_STATS_CPU_TOTAL
    )
    try:
        domains = conn.getAllDomainStats(stats)
    except libvirt.libvirtError:
        domains = [(d, {}) for d in conn.listAllDomains()]
    rows = []
    current = {}
    stamp = time.monotonic_ns()

    for d, values in domains:
        try:
            uid, name = d.UUIDString(), d.name()
            counters = ("state.state", "balloon.current", "vcpu.current", "cpu.time")
            if all(key in values for key in counters):
                state, ram, cpu, ns = (values[key] for key in counters)
            else:
                state, _, ram, cpu, ns = d.info()
            key = (uid, name, state)
            attrs = definitions.get(key)
            if attrs is None:
                root = ET.fromstring(d.XMLDesc(0))
                attrs = attributes(root, name)
                attrs["processor"] = processors.guest_info(root)
            current[key] = attrs
            rows.append(
                dict(
                    name=name,
                    uuid=uid,
                    state=STATES[state],
                    cpu=cpu,
                    memory=ram // 1024,
                    time_ns=ns,
                    sample_ns=stamp,
                    **attrs,
                )
            )
        except libvirt.libvirtError as exc:
            if exc.get_error_code() != libvirt.VIR_ERR_NO_DOMAIN:
                raise

    definitions.clear()
    definitions.update(current)
    return dict(resources, vms=rows)


def topology(conn):
    """Resolve processor topology for the requested allocation."""
    info = conn.getInfo()
    capabilities = conn.getCapabilities()
    data = dict(
        arch=info[0],
        memory=info[1],
        cpus=info[2],
        free=conn.getFreeMemory() // 1048576,
        kvm="type='kvm'" in capabilities,
        processor=processors.capabilities(conn, capabilities),
        networks=[],
        pools=[],
    )

    for net in conn.listAllNetworks():
        try:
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
        except libvirt.libvirtError as exc:
            if exc.get_error_code() != libvirt.VIR_ERR_NO_NETWORK:
                raise

    for pool in conn.listAllStoragePools():
        try:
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
        except libvirt.libvirtError as exc:
            if exc.get_error_code() != libvirt.VIR_ERR_NO_STORAGE_POOL:
                raise

    return data


def track(host, label, fn):
    """Register a background operation in task history."""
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
    """Submit a validated host operation."""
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
    if not transport.address(uri) and not rerun:
        paths = store.local_paths()
        data["iso_directory"] = paths["iso"]
        if not download:
            data["definition_directory"] = paths["definitions"]
    label = (
        "Download " + p.version
        if download
        else ("Automate " if rerun else "Deploy ") + p.name
    )
    return launch_task(
        p.host, uri, label, data, data.get("uuid") if not rerun else None
    )


def launch_task(host, uri, label, data, vm_uuid=None):
    """Start the worker and return its task identifier."""
    i = store.start(
        host,
        label,
        data["id"],
        vm_uuid=vm_uuid,
        uri=uri,
        clone_source=data.get("source_uuid"),
    )
    try:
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


def cancel_task(task):
    """Send only a request to the original endpoint. The worker decides the outcome."""
    rows = store.tasks(task)
    if not rows:
        raise ValueError("Unknown task")
    row = rows[0]
    if not (
        row["state"] == "running"
        and row["job"]
        and (row["clone_source"] or row["label"].startswith("Download "))
    ):
        raise ValueError("Only running clone and download jobs can be cancelled.")
    transport.control(row["uri"], row["job"], "cancel")
    return {"task": task, "cancellation_requested": True}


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
    "iso": {"Running", "Paused"},
    "ssh": {"Running"},
    "rdp": {"Running"},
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
    """Check whether the guest operation is allowed."""
    return bool(
        vm
        and not (
            vm.get("clone_pending")
            and op not in ("console", "serial", "shutdown", "off", "undefine")
        )
        and not (
            op in ("clone", "template-copy") and vm.get("template_stage") == "building"
        )
        and vm["state"] in ALLOWED_STATES.get(op, ())
        and vm.get("writable", True)
    )


def domain(c, name, uuid=None, op=None):
    """Look up the requested guest on the selected connection."""
    d = c.lookupByName(name) if uuid is None else c.lookupByUUIDString(uuid)
    if uuid is not None and (d.name() != name or d.UUIDString() != uuid):
        raise ValueError("Machine identity has changed. Refresh and select it again.")
    if op and not permitted(
        attributes(d.XMLDesc(0), name) | {"state": STATES[d.info()[0]]}, op
    ):
        raise ValueError("Machine state or permissions changed. Refresh and try again.")
    return d


def fit_gnome(uri, uuid, size, cancelled):
    """Run only the fixed, user-approved temporary GNOME display adjustment."""
    if cancelled.is_set():
        return
    with closing(transport.connect(uri)) as conn:
        dom = conn.lookupByUUIDString(uuid)
        root = ET.fromstring(dom.XMLDesc(0))
        vm = attributes(root, dom.name()) | {"state": STATES[dom.info()[0]]}
        model = root.find("./devices/video/model")
        if (
            dom.UUIDString() != uuid
            or not permitted(vm, "automate")
            or vm.get("os") in ("windows", "freebsd", "macos")
            or root.find("./devices/graphics[@type='spice']") is None
            or len(root.findall("./devices/video")) != 1
            or model is None
            or model.get("heads", "1") != "1"
        ):
            raise ValueError("Select a running single-display SPICE guest.")
        channel = root.find("./devices/channel/target[@name='org.qemu.guest_agent.0']")
        if channel is None or channel.get("state") == "disconnected":
            raise ValueError("GNOME Auto-Fit needs a connected QEMU guest agent.")
        script = Path(__file__).with_name("guest_display.py").read_text()
        if cancelled.is_set():
            return
        result = target.execute(
            dom, "/usr/bin/python3", ["-I", "-c", script, *map(str, size)], 20
        )
        if result == 2:
            raise ValueError("Unlock the active GNOME Wayland desktop and try again.")
        if result == 3:
            raise ValueError(
                "GNOME has no matching preferred mode for a single virtual monitor."
            )
        if result:
            raise ValueError(
                "Check GNOME, Python GObject and the guest display settings."
            )


def _usable_addresses(values):
    """Deduplicate unicast suggestions, preferring IPv4 for dual-stack guests."""
    addresses = set()

    for value in values:
        try:
            ip = ipaddress.ip_address(value)
        except ValueError:
            continue
        if not (
            ip.is_loopback
            or ip.is_link_local
            or ip.is_unspecified
            or ip.is_multicast
            or ip.is_reserved
            or "%" in str(ip)
        ):
            addresses.add(ip)

    return [str(ip) for ip in sorted(addresses, key=lambda a: (a.version, int(a)))]


def _workstation_arp(macs):
    """Read only complete local ARP entries for the selected VM's bridged NICs."""
    if not macs:
        return []
    try:
        lines = Path("/proc/net/arp").read_text().splitlines()
    except OSError:
        return []
    matches = []

    for line in lines:
        fields = line.split()
        if len(fields) != 6 or fields[3].lower() not in macs:
            continue
        try:
            if int(fields[2], 0) & 2:  # Linux ATF_COM: hardware address resolved
                matches.append(fields[0])
        except ValueError:
            continue

    return _usable_addresses(matches)


def guest_addresses(uri, name, uid, op="ssh"):
    """Use the host's domifaddr APIs before consulting the workstation's LAN cache."""
    with closing(transport.connect(uri)) as conn:
        guest = domain(conn, name, uid, op)
        root = ET.fromstring(guest.XMLDesc(0))
        nics = {
            mac.get("address").lower(): nic.get("type")
            for nic in root.findall("devices/interface")
            if (mac := nic.find("mac[@address]")) is not None
        }
        sources = [libvirt.VIR_DOMAIN_INTERFACE_ADDRESSES_SRC_LEASE]
        agent = root.find("devices/channel/target[@name='org.qemu.guest_agent.0']")
        if agent is not None and agent.get("state") != "disconnected":
            sources.append(libvirt.VIR_DOMAIN_INTERFACE_ADDRESSES_SRC_AGENT)
        if nics:
            sources.append(libvirt.VIR_DOMAIN_INTERFACE_ADDRESSES_SRC_ARP)

        for source in sources:
            try:
                interfaces = guest.interfaceAddresses(source, 0)
            except libvirt.libvirtError:
                continue
            # Exclude container bridges, VPNs and unrelated neighbor records.
            addresses = _usable_addresses(
                item.get("addr")
                for interface in interfaces.values()
                if not nics
                or (interface.get("hwaddr") or "").lower() in nics
                or (
                    source == libvirt.VIR_DOMAIN_INTERFACE_ADDRESSES_SRC_LEASE
                    and not interface.get("hwaddr")
                )
                for item in interface.get("addrs") or []
            )
            if addresses:
                return addresses

    # A bridge forwards Ethernet frames without necessarily populating the
    # hypervisor's IPv4 neighbor table. The desktop may share that LAN.
    return _workstation_arp(
        {mac for mac, kind in nics.items() if kind in ("bridge", "direct")}
    )


def guest_services(uri, name, uid, ssh, rdp, cancelled=None):
    """Check only the selected guest's two connection targets, using dialog defaults."""
    if cancelled is not None and cancelled.is_set():
        return set()
    addresses = guest_addresses(uri, name, uid)
    remote = bool(transport.address(uri))
    routes = {}

    for service, saved, default, via in (
        ("ssh", ssh, 22, "jump"),
        ("rdp", rdp, 3389, "tunnel"),
    ):
        host = saved.get("host") or (addresses[0] if addresses else None)
        if not host:
            continue
        try:
            port = str(saved.get("port") or default)
            endpoint = transport.address(transport.ssh_uri(host, "", port, "system"))
        except ValueError:
            continue
        route = uri if remote and saved.get(via, True) else "qemu:///system"
        routes.setdefault(route, {})[service] = (endpoint.hostname, endpoint.port)

    available = set()

    for route, targets in routes.items():
        if cancelled is not None and cancelled.is_set():
            break
        try:
            available.update(transport.check_guest_ports(route, targets, quick=True))
        except (OSError, ValueError, subprocess.SubprocessError):
            # One failed route must not hide a reachable service on the other.
            continue

    return available


def details(uri, name, uuid=None):
    """Read the guest definition and state."""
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
    """Reject stale or incompatible guest selections."""
    if not re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}", name):
        raise ValueError("Invalid name")
    return name


def clone_name(name):
    """Suggest a destination name for a clone."""
    if name.lower().startswith("template"):
        raise ValueError("Choose a VM name that does not start with Template.")
    return valid(name)


def copy_local_definition(uri, dom):
    """Copy the local guest definition for review."""
    if not transport.address(uri):
        try:
            target.save_definition(dom, store.profiles())
        except (OSError, libvirt.libvirtError) as exc:
            raise RuntimeError(
                f"VM changes applied but the XML copy could not be saved: {exc}"
            ) from exc


def clone_review(uri, name, uid, size, host):
    """Prepare the clone plan before modifying storage."""
    with closing(transport.connect(uri)) as conn:
        dom = domain(conn, name, uid, "clone")
        root = ET.fromstring(dom.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE))
        guest = processors.guest_details(conn, dom, root, host)
        return processors.clone_check(host, guest, size)


def action(host, name, op, value=None, *, uuid=None, warning=None):
    """Dispatch a checked guest operation."""
    uri = store.hosts()[host]

    def perform():
        """Execute the requested operation on the open domain."""
        with closing(transport.connect(uri)) as c:
            d = domain(c, name, uuid, op)
            if op in (
                "start",
                "settings",
                "restore",
                "undefine",
                "snapshot",
                "delete-snapshot",
            ) and store.copying(uri, d.UUIDString()):
                store.sync(endpoints={uri})
                if store.copying(uri, d.UUIDString()):
                    raise ValueError(
                        "Copy still running. Leave the source stopped and check Activity."
                    )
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
                root = ET.fromstring(d.XMLDesc(0))
                if warning and processors.guest_info(root)["windows11"]:
                    cpu = processors.host_details(c, uri, root)
                    guest = processors.guest_details(c, d, root, cpu)
                    note, warn = processors.clone_check(cpu, guest, size)
                    if warn:
                        warning(note)
                if attributes(root, name).get("template_stage") == "building":
                    raise ValueError("Template has not finished installation")
                identity = "sysprep" if custom is True else custom
                if identity not in (False, "sysprep", "agent"):
                    raise ValueError("Choose a guest identity policy")
                if any(vm.name() == new for vm in c.listAllDomains()):
                    raise ValueError("Destination already exists")
                plan = dict(
                    id=secrets.token_hex(16),
                    clone=True,
                    source_uuid=d.UUIDString(),
                    source=name,
                    uuid=str(uuid4()),
                    name=new,
                    pool=pool_name,
                    size=size,
                    identity=identity,
                    template=template,
                )
                if not transport.address(uri):
                    plan["definition_directory"] = str(store.profiles())
                return launch_task(host, uri, op + " " + new, plan)
            else:
                raise ValueError("Unknown operation")

    if op in ("clone", "template-copy"):
        return perform()
    return track(host, op + " " + name, perform)


def resource(host, kind, name, op, value=None):
    """Route a storage or network request."""
    def perform():
        """Execute the operation on the selected host resource."""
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
