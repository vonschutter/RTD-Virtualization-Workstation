"""One strict document for the editor, CLI and deployment service."""

import re
from pathlib import Path
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

Name = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$")]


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
        if self.source.startswith("https:") != (self.type == "ansible-pull"):
            raise ValueError("Only Ansible Pull uses an HTTPS repository")
        return self


class Profile(Model):
    schema_version: Literal[1]
    name: Name
    host: Name = "local"
    description: str = Field(default="", max_length=256, pattern=r"^[^\n\r\x00]*$")
    distribution: Literal[
        "ubuntu", "debian", "fedora", "opensuse", "sles", "windows"
    ] = "ubuntu"
    version: Name = "24.04"
    media: str = Field(
        default="official",
        pattern=r"^official$|^/[A-Za-z0-9_./ -]+\.iso$|^https://[a-zA-Z0-9.-]+/[a-zA-Z0-9_./-]+\.iso$",
    )
    sha256: str = Field(default="", pattern=r"^([A-Fa-f0-9]{64})?$")
    cores: int = Field(default=2, ge=1, le=512)
    sockets: int = Field(default=1, ge=1, le=16)
    threads: int = Field(default=1, ge=1, le=8)
    cpu: Literal["host-passthrough", "host-model", "maximum"] = "host-passthrough"
    memory_mib: int = Field(default=4096, ge=1024, le=4194304)
    disk_gib: int = Field(default=40, ge=8, le=65536)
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
    password_ref: str = Field(pattern=r"^keyring://rtd/[a-zA-Z0-9_.-]+$")
    timezone: str = "Etc/UTC"
    keyboard: Name = "us"
    locale: Name = "en_US.UTF-8"
    packages: list[Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9+.-]*$")]] = []
    post_install: list[Script] = []
    baseline_snapshot: bool = False

    @model_validator(mode="after")
    def supported(self):
        if self.display != "spice" and self.monitors != 1:
            raise ValueError("Multiple monitors require SPICE")
        if not re.fullmatch("[a-zA-Z0-9]([a-zA-Z0-9-]*[a-zA-Z0-9])?", self.name):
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
            if (self.distribution, self.version) not in (
                ("ubuntu", "22.04"),
                ("ubuntu", "24.04"),
                ("debian", "13"),
            ):
                raise ValueError(
                    "Official catalog: Ubuntu Server 22.04/24.04 or Debian 13"
                )
        elif not self.sha256 or ".." in self.media.split("/"):
            raise ValueError("Supply safe media path and SHA-256")
        if self.distribution == "ubuntu" and self.version not in ("22.04", "24.04"):
            raise ValueError("Ubuntu Server adapter expects 22.04 or 24.04")
        if self.distribution == "windows" and any(
            step.type != "powershell" for step in self.post_install
        ):
            raise ValueError("Select PowerShell for Windows")
        if self.distribution != "windows" and any(
            step.type == "powershell" for step in self.post_install
        ):
            raise ValueError("PowerShell requires Windows")
        if self.distribution not in ("ubuntu", "debian", "fedora") and (
            self.packages
            or self.timezone != "Etc/UTC"
            or self.keyboard != "us"
            or self.locale != "en_US.UTF-8"
        ):
            raise ValueError(
                "Custom packages and localization require Ubuntu, Debian or Fedora"
            )
        if self.baseline_snapshot and self.format != "qcow2":
            raise ValueError("Baseline requires qcow2")
        return self


def parse(data, base=None, seen=()):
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
    path = Path(path)
    return parse(path.read_text(), path.parent)


def dump(profile):
    return yaml.safe_dump(profile.model_dump(), sort_keys=False)
