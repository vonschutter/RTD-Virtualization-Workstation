#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  processors.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      Read-only host and guest CPU inspection, compatibility guidance and offline CPU
#::               drafts.
#:: Value:        Identify incompatible processors before moving a guest.
#:: Usage:        Use through the installed rtd-vw command as a regular user.
#:: Examples:     rtd-vw host list
#:: Dependencies: Python 3.11+ and the Workstation runtime declared in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""Read-only host and guest CPU inspection, compatibility guidance and offline CPU drafts."""

import re
import subprocess
import xml.etree.ElementTree as ET
from contextlib import closing
from copy import deepcopy

import libvirt

from . import rtd, target, transport
from .cloning import memory_mib, simple_topology

MODES = {
    "host-passthrough": "Host passthrough",
    "host-model": "Host model",
    "custom": "Custom model",
    "maximum": "Maximum",
}
HINTS = {
    "host-passthrough": "Expose the host CPU directly. Best for one host; avoid live migration between different processors.",
    "host-model": "Let libvirt choose a close match. The model may change when booting on another host.",
    "custom": "Choose a model KVM reports as usable. Fallback is disabled. A virtual model does not change Microsoft’s host CPU requirements.",
    "maximum": "Expose the maximum features available from this hypervisor. Not a portable CPU baseline.",
}

# CPU instructions are a separate check from Microsoft's processor family list.
FEATURES = {
    "lm": "64-bit",
    "nx": "NX",
    "cx16": "CMPXCHG16B",
    "sse4_2": "SSE4.2",
    "popcnt": "POPCNT",
}
REFERENCE = "https://learn.microsoft.com/windows/whats-new/windows-11-requirements#virtual-machine-support"


def capabilities(conn, xml, machine=None, arch=None, virt_type="kvm"):
    """Read host capabilities; an unavailable domain API must not hide the inventory."""
    cpu = ET.fromstring(xml).find("host/cpu")
    if cpu is None:
        return {}
    data = {
        "arch": cpu.findtext("arch"),
        "vendor": cpu.findtext("vendor"),
        "model": cpu.findtext("model"),
        "topology": dict(cpu.find("topology").attrib)
        if cpu.find("topology") is not None
        else {},
    }
    try:
        data.update(target.cpu_options(conn, arch or data["arch"], machine, virt_type))
    except (libvirt.libvirtError, ValueError, ET.ParseError, AttributeError) as exc:
        data["unavailable"] = str(exc)
    return data


def inspect_host(uri):
    """Collect processor details for the selected host."""
    with closing(transport.connect(uri)) as conn:
        return host_details(conn, uri)


def host_details(conn, uri, root=None):
    """Format the host processor inventory."""
    typ = root.find("os/type") if root is not None else None
    data = capabilities(
        conn,
        conn.getCapabilities(),
        typ.get("machine") if typ is not None else None,
        typ.get("arch") if typ is not None else None,
        root.get("type", "kvm") if root is not None else "kvm",
    )
    try:
        data.update(rtd.snapshot(uri)[1])
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return data


def windows_family(host):
    """Conservative x64 screening, not an exhaustive CPU allowlist or certification."""
    brand = host.get("brand", "")
    intel = re.search(
        r"\bCore(?:\(TM\))?\s+i[3579]-(\d{4,5})([A-Z0-9]*)", brand, re.IGNORECASE
    )
    if intel and "Intel" in brand:
        number = intel[1]
        generation = int(number[:2]) if number.startswith("1") else int(number[0])
        if 2 <= generation <= 6:
            return (
                "unsupported",
                f"Intel Core generation {generation} is outside the Windows 11 supported families.",
            )
        if 8 <= generation <= 14:
            return "listed", f"Intel Core generation {generation} is a listed family."
    amd = re.search(
        r"\bRyzen [3579] (?:PRO )?([4-9])\d{3}[A-Z0-9]*\b", brand, re.IGNORECASE
    )
    if amd and "AMD" in brand:
        return "listed", f"Ryzen {amd[1]}000 is a listed family."
    return (
        "unknown",
        "Processor eligibility is unknown. Check the exact model with Microsoft.",
    )


def windows_check(host, guest=None):
    """Return evidence rather than treating an unknown processor as supported."""
    family, reason = windows_family(host)
    problems, notes = [], []
    if family != "listed":
        problems.append(reason)
    else:
        notes.append(reason)
    if host.get("arch") and host["arch"] != "x86_64":
        problems.append("This check covers Windows 11 x64 only.")
    elif host.get("flags"):
        missing = [label for key, label in FEATURES.items() if key not in host["flags"]]
        if missing:
            problems.append("Host lacks: " + ", ".join(missing) + ".")
    else:
        problems.append("Host instruction flags unavailable.")
    if guest:
        if guest.get("arch") and guest["arch"] != "x86_64":
            problems.append("Guest architecture is not x86-64.")
        if guest.get("vcpus", 0) < 2:
            problems.append("Allocate at least 2 vCPUs.")
        if guest.get("memory", 0) < 4096:
            problems.append("Allocate at least 4 GiB RAM.")
        if guest.get("disk_gib") is None:
            problems.append("Verify at least 64 GiB of OS disk capacity.")
        elif guest["disk_gib"] < 64:
            problems.append("Provide at least 64 GiB of OS disk capacity.")
        if not guest.get("tpm2"):
            problems.append("TPM 2.0 not confirmed.")
        if not guest.get("secure"):
            problems.append("UEFI Secure Boot capability not confirmed.")
        if guest.get("model_flags") is not None:
            absent = [
                label
                for key, label in FEATURES.items()
                if key not in guest["model_flags"]
            ]
            if absent:
                problems.append("Virtual CPU model lacks: " + ", ".join(absent) + ".")
        elif guest.get("mode") not in ("host-passthrough", "maximum"):
            problems.append(
                "Verify the instructions available in the guest; the selected model may hide host features."
            )
        if guest.get("disabled"):
            problems.append("Guest CPU disables: " + ", ".join(guest["disabled"]) + ".")
    title = "Review required" if problems else "No obvious blocker detected"
    text = f"Windows 11 x64 · {title}\n{host.get('brand') or host.get('model') or 'Unknown processor'}\n"
    text += " ".join(problems + notes)
    if family == "unsupported":
        text += "\nChanging the virtual CPU cannot qualify unsupported host hardware."
    return (
        text
        + "\nPreliminary check against Windows 11 25H2 families, not a Microsoft certification.",
        bool(problems),
    )


def layout_text(topology):
    """Describe the socket, core and thread layout."""
    return " × ".join(
        f"{topology[key]} {key.rstrip('s') if topology[key] == '1' else key}"
        for key in ("sockets", "dies", "clusters", "cores", "threads")
        if key in topology and (key not in ("clusters", "dies") or topology[key] != "1")
    )


def summary(host):
    """Summarize processor capabilities."""
    return "\n".join(
        filter(
            None,
            [
                host.get("brand") or "Physical CPU name unavailable",
                " · ".join(
                    filter(
                        None, (host.get("arch"), host.get("vendor"), host.get("model"))
                    )
                ),
                layout_text(host.get("topology", {})),
                "KVM host model: " + (host.get("host_model") or "unavailable"),
            ],
        )
    )


def report(host):
    """Build the compatibility report."""
    flags = host.get("flags", [])
    return "\n\n".join(
        [
            summary(host),
            windows_check(host)[0],
            "Host CPU features\n" + (", ".join(flags) or "Unavailable"),
            "Usable custom models\n"
            + (", ".join(host.get("models", [])) or "Unavailable"),
            REFERENCE,
        ]
    )


def guest_info(root):
    """Extract the processor model from a guest definition."""
    cpu = root.find("cpu")
    model = root.findtext("cpu/model")
    mode = (
        cpu.get("mode", "custom" if model else "default")
        if cpu is not None
        else "default"
    )
    vcpu = root.find("vcpu")
    typ = root.find("os/type")
    loader = root.find("os/loader")
    secure = (loader is not None and loader.get("secure") == "yes") or root.find(
        "os/firmware/feature[@name='secure-boot'][@enabled='yes']"
    ) is not None
    layout = root.find("cpu/topology")
    marker = root.find(f"./metadata/{{{target.TEMPLATE_NS}}}template")
    osinfo = root.find("./metadata/{*}libosinfo/{*}os")
    hint = (
        (osinfo.get("id", "") if osinfo is not None else "")
        + " "
        + root.findtext("name", "")
    )
    windows11 = bool(re.search(r"win(?:dows)?[ /_.-]*11(?!\d)", hint, re.IGNORECASE))
    if (
        marker is not None
        and marker.get("distribution") == "windows"
        and marker.get("version")
    ):
        windows11 = marker.get("version") == "11"
    disabled = [
        f.get("name")
        for f in root.findall("cpu/feature")
        if f.get("policy") in ("disable", "forbid")
        and f.get("name", "").replace(".", "_") in FEATURES
    ]
    return {
        "mode": mode,
        "model": model,
        "arch": typ.get("arch") if typ is not None else None,
        "machine": typ.get("machine") if typ is not None else None,
        "vcpus": int(vcpu.get("current", vcpu.text)) if vcpu is not None else 0,
        "topology": dict(layout.attrib) if layout is not None else {},
        "memory": memory_mib(root) if root.find("memory") is not None else 0,
        "tpm2": root.find("devices/tpm/backend[@version='2.0']") is not None,
        "secure": secure,
        "windows11": windows11,
        "disabled": disabled,
    }


def guest_summary(guest):
    """Format guest processor settings for display."""
    mode = MODES.get(guest["mode"], guest["mode"])
    if guest.get("model"):
        mode += " · " + guest["model"]
    layout = layout_text(guest["topology"])
    return f"{mode} · {guest['vcpus']} vCPU" + (
        "\n" + layout if layout else " · Automatic topology"
    )


def edit_cpu(root, host, mode, model, sockets, cores, threads):
    """Only alter the requested fields. Refuse to flatten advanced layouts."""
    draft = deepcopy(root)
    info = guest_info(draft)
    topology = simple_topology(draft)
    total = sockets * cores * threads
    limit = min(512, host.get("max_vcpus") or 512)
    if not (
        1 <= sockets <= 16
        and 1 <= cores <= 512
        and 1 <= threads <= 8
        and total <= limit
    ):
        raise ValueError(
            f"Use 1–16 sockets, 1–512 cores and 1–8 threads, at most {limit} vCPUs."
        )
    cpu = draft.find("cpu")
    if cpu is None:
        cpu = ET.SubElement(draft, "cpu")
    if mode != info["mode"] or (mode == "custom" and model != info["model"]):
        if mode not in MODES or mode not in host.get("modes", []):
            raise ValueError("This CPU mode is not reported as supported on this host.")
        if mode == "custom" and model not in host.get("models", []):
            raise ValueError("Select a model reported as usable by this host.")
        if any(node.tag not in ("model", "topology") for node in cpu) or set(
            cpu.attrib
        ) - {"mode", "match", "check", "migratable"}:
            raise ValueError(
                "Custom CPU features or policies are present. Use Advanced XML to change modes."
            )
        old = cpu.find("model")
        if old is not None:
            if old.get("vendor_id"):
                raise ValueError("Preserve the custom vendor ID using Advanced XML.")
            cpu.remove(old)
        cpu.attrib.clear()
        cpu.set("mode", mode)
        if mode == "custom":
            cpu.set("match", "exact")
            cpu.insert(0, ET.Element("model", fallback="forbid"))
            cpu[0].text = model
    if topology is None:
        topology = ET.SubElement(cpu, "topology")
    topology.attrib.update(sockets=str(sockets), cores=str(cores), threads=str(threads))
    draft.find("vcpu").text = str(total)
    return draft


def profile_info(profile):
    """Read processor settings from a deployment profile."""
    return {
        "vcpus": profile.cores * profile.sockets * profile.threads,
        "memory": profile.memory_mib,
        "disk_gib": profile.disk_gib,
        "mode": profile.cpu,
        "tpm2": profile.tpm,
        "secure": profile.firmware == "secure",
    }


def model_flags(conn, root, vm, host):
    """Expand a CPU baseline on demand. This is not a query inside the guest."""
    if vm["mode"] == "host-model":
        name = host.get("host_model")
    elif vm["mode"] == "custom":
        name = vm["model"]
    else:
        return None
    if not name:
        return None
    cpu = ET.Element("cpu")
    ET.SubElement(cpu, "model").text = name

    for node in root.findall("cpu/feature"):
        cpu.append(deepcopy(node))

    try:
        expanded = ET.fromstring(
            conn.baselineHypervisorCPU(
                None,
                vm["arch"],
                vm["machine"],
                root.get("type", "kvm"),
                [ET.tostring(cpu, encoding="unicode")],
                libvirt.VIR_CONNECT_BASELINE_CPU_EXPAND_FEATURES,
            )
        )
    except (AttributeError, libvirt.libvirtError, ET.ParseError):
        return None
    return (
        sorted(
            f.get("name", "").replace(".", "_")
            for f in expanded.findall("feature")
            if f.get("policy", "require") == "require"
        )
        or None
    )


def clone_check(host, guest, size):
    """Check the proposed clone’s processor requirements."""
    if not guest.get("windows11"):
        return "", False
    if size:
        guest = guest | {"vcpus": size[0], "memory": size[1]}
        # Cloning can grow the first private disk, but never shrinks it.
        if guest.get("disk_gib") is not None or size[2] >= 64:
            guest["disk_gib"] = max(guest.get("disk_gib") or 0, size[2])
    return windows_check(host, guest)


def first_disk_gib(dom, root):
    """Read the first disk capacity in GiB."""
    disk = root.find("./devices/disk[@device='disk']/target")
    if disk is not None and disk.get("dev"):
        try:
            return dom.blockInfo(disk.get("dev"))[0] / 2**30
        except libvirt.libvirtError:
            pass


def guest_details(conn, dom, root, host):
    """Fetch optional evidence on demand, never for every VM on a polling tick."""
    guest = guest_info(root)
    guest["disk_gib"] = first_disk_gib(dom, root)
    guest["model_flags"] = model_flags(conn, root, guest, host)
    return guest


def migration_check(conn, root, source, destination):
    """Compare CPU requirements without attempting a migration or changing either host."""
    vm = guest_info(root)
    arch, machine = vm["arch"], vm["machine"]
    mode = vm["mode"]
    issues = []
    notes = []
    if arch and destination.get("arch") and arch != destination["arch"]:
        issues.append(f"Different architectures: {arch} and {destination['arch']}.")
    if destination.get("unavailable"):
        notes.append(
            f"Could not verify machine type {machine}: {destination['unavailable']}"
        )
    elif not destination.get("modes"):
        notes.append("Destination CPU modes could not be verified.")
    if (
        destination.get("modes")
        and mode not in destination["modes"]
        and mode != "default"
    ):
        issues.append(f"Destination does not offer {mode}.")
    limit = destination.get("max_vcpus")
    if limit and int(root.findtext("vcpu", "0")) > limit:
        issues.append(f"Destination machine type permits at most {limit} vCPUs.")
    if (
        source.get("vendor")
        and destination.get("vendor")
        and source["vendor"] != destination["vendor"]
    ):
        notes.append(
            "Different CPU vendors. Do not live migrate. Test a powered-off copy first."
        )
    if mode in ("host-passthrough", "maximum"):
        notes.append(
            "Host-dependent CPU. Do not live migrate between dissimilar hosts. A cold boot exposes the destination CPU."
        )
        if source.get("flags") and destination.get("flags"):
            missing = sorted(set(source["flags"]) - set(destination["flags"]))
            if missing:
                notes.append(
                    "Source-only host flags (not necessarily guest requirements): "
                    + ", ".join(missing)
                )
    elif mode == "host-model":
        notes.append(
            "Host model is selected again on cold boot. The guest CPU may change."
        )
    if mode == "custom" and vm["model"]:
        if "models" in destination and vm["model"] not in destination["models"]:
            notes.append(f"{vm['model']} is not listed as usable on the destination.")
        cpu = deepcopy(root.find("cpu"))

        for child in list(cpu):
            if child.tag not in {"model", "vendor", "feature"}:
                cpu.remove(child)

        try:
            result = conn.compareHypervisorCPU(
                None,
                arch,
                machine,
                root.get("type", "kvm"),
                ET.tostring(cpu, encoding="unicode"),
            )
        except (libvirt.libvirtError, AttributeError) as exc:
            notes.append(f"CPU comparison unavailable: {exc}")
        else:
            if result == libvirt.VIR_CPU_COMPARE_INCOMPATIBLE:
                issues.append(
                    f"Destination cannot provide {vm['model']} with the requested CPU features."
                )
            elif result not in (
                libvirt.VIR_CPU_COMPARE_IDENTICAL,
                libvirt.VIR_CPU_COMPARE_SUPERSET,
            ):
                notes.append("Libvirt could not confirm the requested CPU.")
    elif mode not in ("host-passthrough", "maximum", "host-model"):
        notes.append("No explicit CPU model to compare.")
    if root.find("cpu/numa") is not None or root.find("cputune") is not None:
        notes.append("Verify NUMA placement and CPU pinning on the destination.")
    if root.findall("devices/hostdev"):
        notes.append("Check host-specific passthrough devices.")
    common = sorted(set(source.get("models", [])) & set(destination.get("models", [])))
    status = (
        "CPU mismatch"
        if issues
        else "Review required"
        if notes
        else "CPU model check passed"
    )
    return "\n".join(
        [
            status,
            *issues,
            *notes,
            "Common usable CPU models: " + (", ".join(common) or "None confirmed"),
            "CPU preflight only. Check disk access, networks, firmware, TPM state and device compatibility separately.",
        ]
    )


def compatibility(uri, name, uid=None, destination=None):
    """Inspect one VM and optionally compare its CPU against a second connection."""
    with closing(transport.connect(uri)) as conn:
        dom = conn.lookupByUUIDString(uid) if uid else conn.lookupByName(name)
        if dom.name() != name or (uid and dom.UUIDString() != uid):
            raise ValueError("Machine identity changed. Refresh first.")
        root = ET.fromstring(dom.XMLDesc(0))
        source = host_details(conn, uri, root)
        vm = guest_details(conn, dom, root, source)
        configured = vm
        if dom.isActive() and dom.isPersistent():
            configured = guest_info(
                ET.fromstring(dom.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE))
            )
        changed = any(
            vm[key] != configured[key]
            for key in ("mode", "model", "vcpus", "topology", "disabled")
        )
    parts = [
        f"{name} · {vm['arch']} · {vm['machine']}",
        guest_summary(vm)
        + ("\nNext boot: " + guest_summary(configured) if changed else ""),
        f"{vm['memory'] / 1024:g} GiB RAM · "
        + (
            f"{vm['disk_gib']:g} GiB first disk"
            if vm["disk_gib"] is not None
            else "Disk capacity unknown"
        ),
        "TPM 2.0: "
        + ("configured" if vm["tpm2"] else "not confirmed")
        + " · Secure Boot capability: "
        + ("configured" if vm["secure"] else "not confirmed"),
        "Current host\n" + summary(source),
        windows_check(source, vm)[0],
    ]
    if destination:
        with closing(transport.connect(destination)) as conn:
            dest = host_details(conn, destination, root)
            dest_vm = vm | {"model_flags": model_flags(conn, root, vm, dest)}
            if changed:
                parts.append(
                    "Comparison uses the running CPU. Recheck the persistent definition after shutdown."
                )
            parts.extend(
                [
                    "Destination host\n" + summary(dest),
                    migration_check(conn, root, source, dest),
                    windows_check(dest, dest_vm)[0],
                ]
            )
    if vm["model_flags"]:
        parts.append(
            "Expanded guest model features (estimate)\n" + ", ".join(vm["model_flags"])
        )
    parts.extend(
        [
            "Current host features\n"
            + (", ".join(source.get("flags", [])) or "Unknown"),
            REFERENCE,
        ]
    )
    return "\n\n".join(parts)
