#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  presets.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      RTD-Setup 8c2b20a VM menu recipes, expressed as guest packages, not host shell.
#:: Value:        Offer repeatable provisioning choices without configuring the host.
#:: Usage:        Use through the installed rtd-vw command as a regular user.
#:: Examples:     rtd-vw profile validate examples/ubuntu-dev.yaml
#:: Dependencies: Python 3.11+ and the Workstation runtime declared in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""RTD-Setup 8c2b20a VM menu recipes, expressed as guest packages, not host shell."""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Preset:
    title: str
    distribution: str
    role: str
    packages: tuple[str, ...]
    size: str
    environment: str = ""
    version: str = ""


CATALOG: dict[str, Preset] = {}


def add(
    key,
    title,
    distribution,
    packages="",
    *,
    role="server",
    size="S",
    environment="",
    version="",
):
    """Register a provisioning recipe with its supported guest defaults."""
    CATALOG[key] = Preset(
        title, distribution, role, tuple(packages.split()), size, environment, version
    )


for key, title, packages in [
    ("server", "Server", "ubuntu-server"),
    ("lamp", "LAMP", "apache2 mysql-server php libapache2-mod-php php-mysql"),
    ("postfix", "Postfix", "postfix"),
    ("bind", "Bind9", "bind9 bind9-utils"),
    ("dhcp", "DHCP", "kea-dhcp4-server"),
    ("samba", "Samba", "samba"),
    ("print", "Print", "cups cups-client"),
    ("graphical", "Graphical Server", "ubuntu-server xubuntu-desktop"),
    ("docker", "Docker", "docker.io"),
    (
        "minecraft",
        "Minecraft Server",
        "ubuntu-server default-jre byobu curl ca-certificates wget jq dialog",
    ),
]:
    add(
        "ubuntu-" + key,
        "Ubuntu · " + title,
        "ubuntu",
        packages,
        size="M" if key in ("docker", "minecraft", "graphical") else "S",
    )

add("debian-print", "Debian · Print", "debian", "cups cups-client")
add("debian-minimal", "Debian · Minimal", "debian", "openssh-server")
add("fedora-minimal", "Fedora · Minimal", "fedora")
add(
    "fedora-ansible",
    "Fedora · Ansible",
    "fedora",
    "ansible",
    environment="@network-server",
)
# Additional preseed roles exposed by the library outside the VM menu.
add(
    "debian-kvm",
    "Debian · KVM host",
    "debian",
    "qemu-system libvirt-daemon-system git ansible",
)
add(
    "debian-minecraft",
    "Debian · Minecraft Server",
    "debian",
    "default-jre byobu curl ca-certificates wget jq dialog ansible",
    size="M",
)
add("debian-ansible", "Debian · Ansible", "debian", "ansible")

for title, package in [
    ("GNOME", "ubuntu-desktop"),
    ("KDE", "kubuntu-desktop"),
    ("Xfce", "xubuntu-desktop"),
    ("MATE", "ubuntu-mate-desktop"),
    ("LXQt", "lubuntu-desktop"),
    ("Cinnamon", "cinnamon-desktop-environment lightdm slick-greeter"),
]:
    add(
        "ubuntu-" + title.lower(),
        "Ubuntu · " + title,
        "ubuntu",
        package,
        role="vdi",
        size="M",
    )

for title in ("GNOME", "Cinnamon", "KDE", "LXDE"):
    add(
        "debian-" + title.lower(),
        "Debian · " + title,
        "debian",
        "task-" + title.lower() + "-desktop",
        role="vdi",
    )

for title in ("Workstation", "KDE", "MATE", "Cinnamon", "Budgie", "i3", "Sway"):
    env = (
        "workstation-product" if title == "Workstation" else title.lower() + "-desktop"
    )
    add(
        "fedora-" + title.lower(),
        "Fedora · " + title,
        "fedora",
        role="vdi",
        size="M",
        environment="@^" + env + "-environment",
    )

for title in ("KDE", "GNOME", "Xfce", "LXDE", "MATE", "Cinnamon"):
    add(
        "opensuse-" + title.lower(),
        "openSUSE · " + title,
        "opensuse",
        role="vdi",
        environment=title.lower(),
        version="tumbleweed",
    )

for version in ("10", "11"):
    add(
        "windows-" + version,
        "Windows " + version,
        "windows",
        role="vdi",
        size="M",
        version=version,
    )

add("zorin-core", "Zorin OS · Core", "zorin", role="vdi")
add(
    "kali-standard",
    "Kali · Standard desktop",
    "kali",
    "kali-desktop-xfce",
    role="vdi",
    size="M",
)
add(
    "rhel-workstation",
    "Red Hat Enterprise Linux · Workstation",
    "rhel",
    role="vdi",
    environment="@^workstation-product-environment",
)


def template_name(system, role, preset="", custom=""):
    """Match VM Tool's Template_OS_Server/VDI labels, including custom builds."""
    os_label = {"opensuse": "SUSE", "rhel": "RHEL", "sles": "SLES"}.get(
        system, system.capitalize()
    )
    category = "VDI" if role == "vdi" else "Server"
    base = f"Template_{os_label}_{category}"
    if custom:
        if custom.startswith(base + "_") or custom == base:
            return custom
        custom = re.sub(r"^(?:template[_.-]*)+", "", custom, flags=re.I)
        return base + ("_" + custom if custom else "")
    if preset:
        label = CATALOG[preset].title.split(" · ")[-1].removesuffix(" Server")
        if label != "Server":
            base += "_" + label.replace(" ", "_")
    return base


def template_copy_name(name):
    """Use one canonical prefix even for copies of older template names."""
    suffix = re.sub(r"^(?:template[_.-]*)+", "", name, flags=re.I)
    suffix = re.sub(r"[^a-zA-Z0-9._-]+", "-", suffix).strip("_.-")
    return "Template_" + (suffix or "Guest")


def suggest(base, used, *, clone=False):
    """Strip legacy timestamps and internal suffixes before numbering new guests."""
    if clone:
        base = base.split("__")[0]
        base = re.sub(r"^(?:template[_.-]*)+", "", base, flags=re.I)
        base = re.sub(r"_\d{4}(?:-\d{2}){4}$", "", base)
        base = re.sub("[^a-z0-9]+", "-", base.lower()).strip("-") or "guest"
        if base.startswith("template"):
            base = "guest-" + base
    index = 1

    while True:
        suffix = f"-{index:02}" if clone else (f"-{index}" if index > 1 else "")
        name = base[: 63 - len(suffix)].rstrip("-_") + suffix
        if name not in used:
            return name
        index += 1
