#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  profile.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      One strict document for the editor, CLI and deployment service.
#:: Value:        Reject unsupported guest combinations before allocating storage.
#:: Usage:        Use through the installed rtd-vw command as a regular user.
#:: Examples:     rtd-vw profile validate examples/ubuntu-dev.yaml
#:: Dependencies: Python 3.11+ and the Workstation runtime declared in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""One strict document for the editor, CLI and deployment service."""

import re
from pathlib import Path
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .presets import CATALOG, template_name

Name = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$")]


def disk_layouts(system):
    """List partition layouts supported by the selected system."""
    if system in ("debian", "kali"):
        return {
            "default": "All files in one partition",
            "home": "Separate /home",
            "lvm": "Guided LVM",
        }
    if system == "ubuntu":
        return {"default": "Direct", "lvm": "Guided LVM"}
    if system in ("fedora", "rhel"):
        return {"default": "Automatic", "plain": "Standard partitions", "lvm": "LVM"}
    return {"default": "Installer default"}


SIZES = {
    "XS": [1, 2048, 24],
    "S": [2, 4096, 40],
    "M": [4, 8192, 80],
    "L": [8, 16384, 160],
    "XL": [16, 32768, 320],
}


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


class Script(Model):
    name: Name
    type: Literal["bash", "python", "powershell", "ansible-pull"] = "bash"
    source: str = Field(
        pattern=r"^library://scripts/[a-zA-Z0-9][a-zA-Z0-9_.-]*$|^https://[a-zA-Z0-9.-]+/[a-zA-Z0-9_./-]+$"
    )
    timeout_seconds: int = Field(default=1800, ge=1, le=86400)
    retries: int = Field(default=0, ge=0, le=5)

    @model_validator(mode="after")
    def location(self):
        """Allow HTTPS sources only for Ansible Pull jobs."""
        if self.source.startswith("https:") != (self.type == "ansible-pull"):
            raise ValueError("Only Ansible Pull uses an HTTPS repository")
        return self


class Device(Model):
    kind: Literal[
        "disk", "network", "bridge", "user", "sound", "rng", "watchdog", "controller"
    ]
    value: str = ""

    @model_validator(mode="after")
    def check(self):
        """Validate the value against the selected device kind."""
        if self.kind == "disk":
            if not self.value.isdecimal() or not 1 <= int(self.value) <= 65536:
                raise ValueError("Disk size must be 1–65536 GiB")
        elif self.kind in ("network", "bridge"):
            if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}", self.value):
                raise ValueError("Enter a network or bridge name")
        elif self.value:
            raise ValueError("No value needed for this device")
        return self


class Profile(Model):
    """Describe a Workstation v1 guest profile for YAML editors and validation tools.

    rtd_vw/profile.py generates this schema. The CLI and deployment wizard use
    the same Profile model for cross-field checks. Run rtd-vw profile validate
    examples/ubuntu-dev.yaml before deployment. Use credential references, not
    plaintext secrets. Change the model and regenerate profile.schema.json
    together; editing the schema alone cannot change provisioning behavior.
    """

    schema_version: Literal[1]
    name: Name
    host: Name = "local"
    preset: str = Field(default="", json_schema_extra={"enum": ["", *CATALOG]})
    full_name: str = Field(
        default="", max_length=80, pattern=r"^[\p{L}\p{M}0-9 ._'-]*$"
    )
    user_group: str = Field(default="", pattern=r"^([a-z][a-z0-9_-]{0,30})?$")
    rtd_tools: Literal["off", "auto", "headless", "desktop", "vdi"] = "off"
    template_role: Literal["none", "server", "vdi"] = "none"
    install_mode: Literal["auto", "manual"] = "auto"
    ssh_keys: list[
        Annotated[
            str,
            Field(
                pattern=r"^(ssh-(ed25519|rsa)|ecdsa-sha2-nistp(256|384|521)|sk-[a-zA-Z0-9@.-]+) [A-Za-z0-9+/]+={0,3}( [^\r\n]*)?$",
                max_length=8192,
            ),
        ]
    ] = []
    devices: list[Device] = Field(default_factory=list, max_length=32)
    description: str = Field(default="", max_length=256, pattern=r"^[^\n\r\x00]*$")
    distribution: Literal[
        "ubuntu",
        "debian",
        "fedora",
        "opensuse",
        "sles",
        "windows",
        "rhel",
        "zorin",
        "kali",
    ] = "ubuntu"
    version: Name = "24.04"
    media: str = Field(
        default="official",
        pattern=r"^official$|^/[A-Za-z0-9_./ '+()~-]+\.[iI][sS][oO]$|^https://[a-zA-Z0-9.-]+/[a-zA-Z0-9_./-]+\.iso$",
    )
    sha256: str = Field(default="", pattern=r"^([A-Fa-f0-9]{64})?$")
    cores: int = Field(default=2, ge=1, le=512)
    sockets: int = Field(default=1, ge=1, le=16)
    threads: int = Field(default=1, ge=1, le=8)
    cpu: Literal["host-passthrough", "host-model", "maximum", "custom"] = (
        "host-passthrough"
    )
    cpu_model: str = Field(default="", pattern=r"^([a-zA-Z0-9][a-zA-Z0-9_.+-]{0,95})?$")
    memory_mib: int = Field(default=4096, ge=1024, le=4194304)
    disk_gib: int = Field(default=40, ge=8, le=65536)
    disk_layout: Literal["default", "home", "lvm", "plain"] = "default"
    pool: Name = "default"
    format: Literal["qcow2", "raw"] = "qcow2"
    bus: Literal["virtio", "sata", "scsi"] = "virtio"
    network_type: Literal["network", "bridge", "user"] = "network"
    network: Name = "default"
    nic: Literal["virtio", "e1000e"] = "virtio"
    firmware: Literal["bios", "uefi", "secure"] = "bios"
    tpm: bool = False
    display: Literal["spice", "vnc"] = "spice"
    monitors: int = Field(default=1, ge=1, le=4)
    autostart: bool = False
    username: str = Field(default="rtduser", pattern=r"^[a-z][a-z0-9_-]{0,30}$")
    password_ref: str = Field(
        default="keyring://rtd/guest",
        pattern=r"^(keyring://rtd/[a-zA-Z0-9_.-]+|rtd://build-defaults)$",
    )
    timezone: str = "Etc/UTC"
    keyboard: Name = "us"
    locale: Name = "en_US.UTF-8"
    packages: list[Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9+.-]*$")]] = []
    post_install: list[Script] = []
    baseline_snapshot: bool = False

    @property
    def recipe(self):
        """Resolve the selected preset in the recipe catalog."""
        return CATALOG.get(self.preset)

    @property
    def vdi(self):
        """Identify desktop templates by role or preset."""
        return self.template_role == "vdi" or bool(
            self.recipe and self.recipe.role == "vdi"
        )

    @property
    def ubuntu_desktop(self):
        """Check whether this profile requests an Ubuntu desktop."""
        # The Desktop ISO installs GNOME. Other flavours need a clean server
        # base so they don't inherit a second desktop and login manager.
        return (
            self.vdi
            and self.distribution == "ubuntu"
            and self.version != "22.04"
            and self.media == "official"
            and self.preset in ("", "ubuntu-gnome")
        )

    @property
    def tools_profile(self):
        """Resolve the guest tools selection."""
        if self.rtd_tools != "auto":
            return self.rtd_tools
        if self.vdi:
            return "vdi"
        if self.preset == "ubuntu-graphical" or self.distribution == "zorin":
            return "desktop"
        return "headless"

    @property
    def hostname(self):
        """Derive a hostname from the profile."""
        # Libvirt permits RTD's underscores; unattended guest hostnames do not.
        return re.sub(r"[_.]+", "-", self.name).rstrip("-")

    @property
    def group(self):
        """Choose the distribution’s default administrator group."""
        rpm = self.distribution in ("fedora", "rhel", "opensuse", "sles")
        if self.user_group in ("", "sudo", "wheel"):
            return "wheel" if rpm else "sudo"
        return self.user_group

    @model_validator(mode="after")
    def supported(self):
        """Check cross-field constraints before deployment."""
        if self.disk_layout not in disk_layouts(self.distribution):
            raise ValueError("Choose a disk layout supported by this installer")
        if (self.cpu == "custom") != bool(self.cpu_model):
            raise ValueError(
                "Set cpu_model only for custom CPU mode and choose a model"
            )
        if self.sockets * self.cores * self.threads > 512:
            raise ValueError("CPU topology may not exceed 512 vCPUs")
        if self.preset:
            recipe = CATALOG.get(self.preset)
            if (
                not recipe
                or recipe.distribution != self.distribution
                or self.template_role not in ("none", recipe.role)
                or self.install_mode != "auto"
            ):
                raise ValueError(
                    "Select an RTD preset matching the OS, role and auto install mode"
                )
            if self.distribution == "windows" and self.version != recipe.version:
                raise ValueError("Choose the matching Windows release")
        if self.display != "spice" and self.monitors != 1:
            raise ValueError("Multiple monitors require SPICE")
        if self.template_role != "none":
            self.name = template_name(
                self.distribution, self.template_role, custom=self.name
            )
            if len(self.name) > 63:
                raise ValueError(
                    "Shorten the template name to 63 characters including the RTD prefix"
                )
        elif self.name.lower().startswith("template"):
            raise ValueError("Names beginning with Template are reserved for templates")
        elif not re.fullmatch("[a-zA-Z0-9]([a-zA-Z0-9-]*[a-zA-Z0-9])?", self.name):
            raise ValueError("Use a DNS hostname as VM name")
        if self.username in (
            "root",
            "operator",
            "admin",
            "daemon",
            "systemd",
            "nobody",
            "bin",
            "sys",
            "sync",
            "games",
            "mail",
            "www-data",
            "backup",
            "proxy",
            "ubuntu",
        ):
            raise ValueError("Use a non-root account")
        try:
            ZoneInfo(self.timezone)
        except (KeyError, ValueError):
            raise ValueError("Unknown timezone") from None
        if self.media == "official":
            releases = {
                "ubuntu": r"(?:22|2[4-9]|[3-9]\d)\.(?:04|10)",
                "debian": r"1[3-9]",
                "fedora": r"(?:4[4-9]|[5-9]\d)",
                "opensuse": r"15\.6|16\.\d+|tumbleweed",
            }
            if not re.fullmatch(releases.get(self.distribution, r"(?!)"), self.version):
                raise ValueError(
                    "Choose a supported Ubuntu, Debian, Fedora or openSUSE catalog release"
                )
        elif not self.sha256 or ".." in self.media.split("/"):
            raise ValueError("Supply safe media path and SHA-256")
        if (
            self.install_mode == "auto"
            and self.distribution == "ubuntu"
            and not re.fullmatch(r"(?:22|2[4-9]|[3-9]\d)\.(?:04|10)", self.version)
        ):
            raise ValueError("Choose a supported Ubuntu release such as 26.04")
        if self.distribution == "windows" and any(
            step.type != "powershell" for step in self.post_install
        ):
            raise ValueError("Select PowerShell for Windows")
        if self.distribution != "windows" and any(
            step.type == "powershell" for step in self.post_install
        ):
            raise ValueError("PowerShell requires Windows")
        if self.rtd_tools != "off" and (
            self.install_mode == "manual" or self.distribution == "windows"
        ):
            raise ValueError("RTD tools require an automatic Linux install")
        if self.install_mode == "manual" and (
            self.post_install or self.baseline_snapshot
        ):
            raise ValueError(
                "Manual boot cannot run scripts or take an automatic snapshot"
            )
        if self.template_role != "none" and self.autostart:
            raise ValueError("Disable autostart for a template")
        if self.baseline_snapshot and self.format != "qcow2":
            raise ValueError("Baseline requires qcow2")
        return self


def parse(data, base=None, seen=()):
    """Resolve inheritance and validate the merged document."""
    try:
        obj = yaml.safe_load(data)
    except yaml.YAMLError:
        raise ValueError("Malformed YAML") from None
    if not isinstance(obj, dict):
        raise ValueError("Expected profile mapping")
    if "extends" in obj:
        parent = obj.pop("extends")
        if (
            not base
            or not re.fullmatch(r"[A-Za-z0-9_-]+\.yaml", str(parent))
            or parent in seen
            or len(seen) > 8
        ):
            raise ValueError("Invalid or circular profile inheritance")
        path = base / parent
        if path.is_symlink():
            raise ValueError("Invalid parent")
        obj = parse(path.read_text(), base, (*seen, parent)).model_dump() | obj
    return Profile.model_validate(obj)


def load(path):
    """Read a profile relative to its containing directory."""
    path = Path(path)
    return parse(path.read_text(), path.parent)


def dump(profile):
    """Serialize the validated profile as portable YAML."""
    return yaml.safe_dump(profile.model_dump(), sort_keys=False)
