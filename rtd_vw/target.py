#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  target.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      Run deployment and media jobs on the target libvirt host.
#:: Value:        Let a job continue after the initiating client disconnects.
#:: Usage:        Sent by Workstation; do not run directly on the desktop host.
#:: Examples:     rtd-workstation  # Submit a deployment after reviewing the target
#:: Dependencies: Python 3.6+, libvirt bindings, virt-install and permission to manage guests.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""Self-contained worker. Keep this entire file parseable on Python 3.6:
SSH media operations compile it on older hosts, including openSUSE Leap 15.6.
"""

import base64
import fcntl
import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
import urllib.request
import urllib.error
from contextlib import ExitStack, closing, suppress
import xml.etree.ElementTree as ET
from pathlib import Path

import libvirt
import libvirt_qemu


def run(args, timeout=120, *, env=None):
    """Run a target utility with an explicit timeout."""
    result = subprocess.run(
        args,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        universal_newlines=True,
        timeout=timeout,
        env=env,
    )
    if result.returncode:
        # Never include argv, passwords or unattended data in diagnostics.
        lines = [s for s in result.stderr.splitlines() if s.startswith("ERROR")]
        detail = (
            lines[0][:300]
            if lines and args[0] == "virt-install" and "--unattended" not in args
            else ""
        )
        raise RuntimeError(f"{args[0]} exited {result.returncode} {detail}")
    return result.stdout


class SecureRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, url):
        """Validate redirects used for image retrieval."""
        if not url.startswith("https://"):
            raise ValueError("Refused insecure redirect")
        return super().redirect_request(req, fp, code, msg, headers, url)


class CloneCancelled(Exception):
    """Stop only between operations, never while a tool is writing a guest disk."""


class DownloadCancelled(Exception):
    pass


def fetch(url, path, report):
    """Read the requested installer resource."""
    opener = urllib.request.build_opener(SecureRedirect)
    with opener.open(url, timeout=60) as src, path.open("xb") as out:
        total = int(src.headers.get("Content-Length", 0))
        size = 0
        start = last = time.monotonic()

        for chunk in iter(lambda: src.read(1024**2), b""):
            out.write(chunk)
            size += len(chunk)
            now = time.monotonic()
            if now - last >= 2:
                rate = size / (now - start)
                eta = f" · {(total - size) / rate:.0f}s remaining" if total else ""
                report(
                    f"Downloading {size} / {total or '?'} bytes · {rate / 1048576:.1f} MiB/s"
                    + eta
                )
                last = now

        if total and size != total:
            raise ValueError("Incomplete download")


DEBIAN_BASE = "https://cdimage.debian.org/debian-cd/current/amd64/iso-cd/"


def debian_official(version, tmp, report):
    """Locate an official Debian installer."""
    base = DEBIAN_BASE
    sums = tmp / "SHA256SUMS"
    sig = tmp / "SHA256SUMS.sign"

    for f in (sums, sig):
        fetch(base + f.name, f, report)

    fingerprint = "DF9B9C49EAA9298432589D76DA87E80D6294BE9B"
    key = tmp / "cd.asc"
    ring = tmp / "cd.gpg"
    fetch("https://www.debian.org/CD/key-DA87E80D6294BE9B.txt", key, report)
    run(["gpg", "--batch", "--dearmor", "--output", str(ring), str(key)])
    status = run(
        ["gpgv", "--status-fd", "1", "--keyring", str(ring), str(sig), str(sums)]
    )
    if "[GNUPG:] VALIDSIG " + fingerprint + " " not in status:
        raise ValueError("Unexpected Debian CD signer")
    match = re.search(
        r"^([0-9a-f]{64})\s+\*?(debian-"
        + re.escape(version)
        + r"\.\d+\.\d+-amd64-netinst\.iso)$",
        sums.read_text(),
        re.MULTILINE,
    )
    if not match:
        raise ValueError("Debian release not in current signed catalog")
    return base + match[2], match[1]


def official(version, tmp, report, edition="live-server"):
    """Resolve trusted installation media for this distribution."""
    ring = Path("/usr/share/keyrings/ubuntu-archive-keyring.gpg")
    if not ring.is_file():
        ring = Path("/opt/rtd-virtualization-workstation/ubuntu-cd.gpg")
    base = f"https://releases.ubuntu.com/{version}/"
    sums = tmp / "SHA256SUMS"
    sig = tmp / "SHA256SUMS.gpg"

    for f in (sums, sig):
        fetch(base + f.name, f, report)

    run(
        [
            "gpgv",
            "--keyring",
            str(ring),
            str(sig),
            str(sums),
        ]
    )
    matches = re.findall(
        r"^([0-9a-f]{64})\s+\*?(ubuntu-"
        + re.escape(version)
        + r"(?:\.\d+)*-"
        + re.escape(edition)
        + r"-amd64\.iso)$",
        sums.read_text(),
        re.M,
    )
    if not matches:
        raise RuntimeError(f"No matching signed Ubuntu {edition} image")
    digest, name = max(
        matches, key=lambda m: tuple(map(int, m[1].split("-")[1].split(".")))
    )
    return base + name, digest


# Vendor-published checksums pinned to exact builds, not mutable "latest" links.
PINNED = {
    ("fedora", "44"): (
        "https://dl.fedoraproject.org/pub/fedora/linux/releases/44/Server/x86_64/iso/Fedora-Server-dvd-x86_64-44-1.7.iso",
        "85837793bfa36db6bc709b4cecd2ec116951b87d9c53c3d95eb2fac8dcf7cf1f",
    ),
    ("opensuse", "15.6"): (
        "https://download.opensuse.org/distribution/leap/15.6/iso/openSUSE-Leap-15.6-DVD-x86_64-Build710.3-Media.iso",
        "a74d4072e639c75ca127df3d869c1e57bcc44a093a969550f348a3ead561fe4f",
    ),
    ("opensuse", "16.0"): (
        "https://download.opensuse.org/distribution/leap/16.0/offline/Leap-16.0-offline-installer-x86_64-Build178.27.install.iso",
        "3c0ace903c0a78b13a09d5649ffc4409370f6d8dab2a79fea310b20ac20a2ac2",
    ),
}


def media_metadata(p):
    """Describe the media source for inventory."""
    entry = dict(
        distribution=p["distribution"],
        version=p["version"],
        official=p["media"] == "official",
    )
    if p.get("ubuntu_desktop"):
        entry["edition"] = "desktop"
    return entry


BOOT = Path("/var/lib/libvirt/boot")
FEDORA_FEED = "https://fedoraproject.org/releases.json"


def download_directory():
    """Resolve the host download directory."""
    return Path.home() / "Virtual-DVDs" / "Downloaded"


def catalog_text(url):
    """Read a distribution image listing."""
    with urllib.request.build_opener(SecureRedirect).open(url, timeout=12) as response:
        return response.read(8 * 1024**2).decode()


def fedora_images():
    """Identify available Fedora installation images."""
    result = {}

    for item in json.loads(catalog_text(FEDORA_FEED)):
        version = item.get("version", "")
        url = item.get("link", "")
        if (
            re.fullmatch(r"[0-9]{2,3}", version)
            and re.fullmatch(
                r"https://download\.fedoraproject\.org/pub/fedora/linux/releases/"
                + version
                + r"/Server/x86_64/iso/Fedora-Server-dvd-x86_64-"
                + version
                + r"-[0-9.]+\.iso",
                url,
            )
            and re.fullmatch("[a-f0-9]{64}", item.get("sha256", ""))
        ):
            result[version] = (url, item["sha256"])

    return result


def releases(system):
    """Use published stable channels, never beta, development or daily images."""
    if system == "ubuntu":
        data = catalog_text("https://changelogs.ubuntu.com/meta-release")
        versions = []

        for block in data.split("\n\n"):
            match = re.search(r"^Version: (\d{2}\.\d{2})", block, re.M)
            if (
                match
                and match[1] >= "22.04"
                and re.search(r"^Supported: 1$", block, re.M)
            ):
                versions.append(match[1])

    elif system == "debian":
        versions = re.findall(
            r"debian-(\d+)\.\d+\.\d+-amd64-netinst\.iso", catalog_text(DEBIAN_BASE)
        )
    elif system == "fedora":
        versions = list(fedora_images())
    elif system == "opensuse":
        versions = re.findall(
            r"/leap/(16\.\d+)/", catalog_text("https://get.opensuse.org/leap/")
        )
    else:
        return []
    return sorted(
        set(versions), key=lambda v: tuple(map(int, v.split("."))), reverse=True
    )


def directory_images(directory, uri=None):
    """The system boot pool is commonly searchable but not listable (0711)."""
    try:
        paths = list(directory.iterdir())
    except PermissionError:
        if directory != BOOT or not uri:
            return []
        try:
            with closing(libvirt.open(uri)) as conn:
                pools = conn.listAllStoragePools(
                    libvirt.VIR_CONNECT_LIST_STORAGE_POOLS_ACTIVE
                )
                paths = [
                    Path(vol.path())
                    for pool in pools
                    if ET.fromstring(pool.XMLDesc(0)).findtext("target/path")
                    == str(BOOT)
                    for vol in pool.listAllVolumes()
                ]
        except libvirt.libvirtError:
            return []
    except FileNotFoundError:
        return []
    return sorted(
        p
        for p in paths
        if p.parent == directory
        and p.suffix.lower() == ".iso"
        and not p.is_symlink()
        and p.is_file()
        and os.access(p, os.R_OK)
    )


def media_dirs(cache, directory=None):
    """Enumerate target image locations."""
    home = download_directory()
    return list(
        dict.fromkeys(
            [
                BOOT,
                Path(directory) if directory else home,
                home,
                home.with_name("Donloaded"),
                cache,
            ]
        )
    )


def media_identity(name):
    """Recognize common installer filenames for the picker, not for trust."""

    for distribution, pattern in (
        ("ubuntu", r"ubuntu-(\d{2}\.\d{2})(?:\.\d+)*-(desktop|live-server)-amd64"),
        ("debian", r"debian-(\d+)\.[0-9.]+-amd64-netinst"),
        ("fedora", r"Fedora-Server-dvd-x86_64-(\d+)-"),
        ("opensuse", r"(?:openSUSE-)?Leap-(\d+\.\d+)-"),
        ("opensuse", r"openSUSE-(Tumbleweed)-DVD-"),
    ):
        match = re.match(pattern, name, re.I)
        if match:
            return dict(
                distribution=distribution,
                version=match[1].lower(),
                edition=match[2] if match.lastindex == 2 else "",
            )

    return {}


def media_inventory(uri, iso_directory=None):
    """Collect media available on the target."""
    cache = state_root(create=False) / "iso"
    rows = []

    for directory in media_dirs(cache, iso_directory):

        for path in directory_images(directory, uri):
            meta = media_identity(path.name)
            if directory == cache and re.fullmatch("[0-9a-f]{64}", path.stem):
                try:
                    meta = json.loads(path.with_suffix(".json").read_text())
                except (OSError, ValueError):
                    pass
            if not isinstance(meta, dict):
                meta = {}
            rows.append(
                dict(
                    path=str(path),
                    size=path.stat().st_size,
                    distribution=meta.get("distribution"),
                    version=meta.get("version"),
                    edition=meta.get("edition", ""),
                )
            )

    return rows


def media_digest(uri, path):
    """Calculate an image digest for verification."""
    return checksum(Path(path))


def home_pool(uri, name, folder):
    """Register a dedicated directory on the target, never the entire home folder."""
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}", name):
        raise ValueError("Choose a short pool name without spaces")
    home = Path.home().resolve()
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_. -]{0,99}", folder):
        raise ValueError(
            "Enter one folder name under the host account's home directory"
        )
    path = home / folder
    if path.is_symlink() or (
        path.exists() and (not path.is_dir() or path.stat().st_uid != os.getuid())
    ):
        raise ValueError("Choose a folder owned by the target account, not a link")
    return register_disk_pool(uri, name, path, (home, path))


def local_disk_pool(uri, folder):
    """Use a selected local directory for new disks without moving existing images."""
    if uri not in ("qemu:///system", "qemu:///session"):
        raise ValueError("Select a local QEMU connection")
    path = Path(folder).resolve(strict=True)
    home = Path.home().resolve()
    if not path.is_dir() or path == home or path in home.parents:
        raise ValueError(
            "Choose a dedicated virtual disk folder, not your home or a parent folder"
        )
    name = "rtd-disks-" + hashlib.sha256(os.fsencode(path)).hexdigest()[:12]
    # Only adjust traversal on the selected folder and private user-owned parents.
    traversal = [path]

    for parent in path.parents:
        if parent == Path("/"):
            break
        attrs = parent.stat()
        if attrs.st_uid == os.getuid() and not attrs.st_mode & 0o001:
            traversal.append(parent)
        if parent == home:
            break

    return register_disk_pool(uri, name, path, reversed(traversal), selected=True)


def register_disk_pool(uri, name, path, traversal, *, selected=False):
    """Register the disk directory with libvirt."""
    with closing(libvirt.open(uri)) as conn, ExitStack() as rollback:

        for pool in conn.listAllStoragePools():
            xml = ET.fromstring(pool.XMLDesc(0))
            location = xml.findtext("target/path")
            if location == str(path) or pool.name() == name:
                if selected and xml.get("type") != "dir":
                    raise ValueError(
                        "Choose an existing directory pool or a different folder"
                    )
                if location != str(path) or (not selected and pool.name() != name):
                    raise ValueError(
                        f"Existing storage pool {pool.name()} uses {location}. Select it or choose a new name."
                    )
                if not pool.isActive():
                    pool.create()
                return pool.name()

        if selected:
            if path.stat().st_uid != os.getuid() or not os.access(
                path, os.W_OK | os.X_OK
            ):
                raise ValueError(
                    "Choose a writable folder you own or select an existing storage pool"
                )
            if any(
                f.is_symlink()
                or not f.is_file()
                or f.suffix.lower() not in {".qcow", ".qcow2", ".raw", ".img"}
                for f in path.iterdir()
            ):
                raise ValueError(
                    "Create a dedicated subfolder for virtual disks. This folder contains other files."
                )
        else:
            if path.exists() and any(path.iterdir()):
                raise ValueError("Select an empty folder dedicated to virtual disks")
            path.mkdir(mode=0o700, exist_ok=True)
        if uri == "qemu:///system":
            label = ET.fromstring(conn.getCapabilities()).findtext(
                ".//secmodel[model='dac']/baselabel[@type='kvm']", ""
            )
            match = re.fullmatch(r"\+?(\d+):\+?\d+", label)
            if not match:
                raise ValueError(
                    "Cannot identify the QEMU service account. Use a session host or an existing pool."
                )
            uid = int(match[1])
            if uid not in (0, os.getuid()):

                for directory in traversal:
                    entries = run(["getfacl", "-cpn", str(directory)]).splitlines()
                    prefix = f"user:{uid}:"
                    existing = next(
                        (line for line in entries if line.startswith(prefix)), ""
                    )
                    if existing and "x" in existing.split("#")[-1]:
                        continue
                    if existing or any("#effective:" in line for line in entries):
                        raise ValueError(
                            f"Check existing QEMU access controls on {directory} or use a session host."
                        )
                    run(["setfacl", "-m", prefix + "--x", str(directory)])
                    rollback.callback(
                        run, ["setfacl", "-x", f"user:{uid}", str(directory)]
                    )

        xml = ET.Element("pool", type="dir")
        ET.SubElement(xml, "name").text = name
        ET.SubElement(ET.SubElement(xml, "target"), "path").text = str(path)
        pool = conn.storagePoolDefineXML(ET.tostring(xml, encoding="unicode"), 0)
        try:
            pool.create()
            # Once active, the pool requires traversal even if autostart fails.
            rollback.pop_all()
            pool.setAutostart(True)
        except libvirt.libvirtError:
            if not pool.isActive():
                pool.undefine()
            raise
        return pool.name()


def checksum(path, algorithm="sha256"):
    """Resolve the expected checksum for the selected image."""
    if (
        path.is_symlink()
        or path.resolve() != path.absolute()
        or not path.is_file()
        or path.stat().st_mode & 2
    ):
        raise ValueError(f"Unsafe ISO path or permissions: {path.name}")
    with path.open("rb") as stream:
        digest = hashlib.new(algorithm)

        for chunk in iter(lambda: stream.read(1024**2), b""):
            digest.update(chunk)

        return digest.hexdigest()


def remember_media(p, cache, path, digest):
    """Save the verified media record."""
    # Keep a small receipt instead of another multi-gigabyte copy. Only allow
    # paths relative to our known ISO directories when reading the receipt.
    receipt = dict(media_metadata(p), filename=path.name)
    with tempfile.TemporaryDirectory(dir=cache) as tmp:
        meta = Path(tmp) / "media.json"
        meta.write_text(json.dumps(receipt))
        meta.replace(cache / (digest + ".json"))


def cached_offline(p, cache, report):
    """Look for a reusable offline installer."""

    for meta in sorted(
        cache.glob("*.json"), key=lambda f: f.lstat().st_mtime, reverse=True
    ):
        if meta.is_symlink() or not re.fullmatch(
            "(?:[0-9a-f]{64}|[0-9a-f]{128})", meta.stem
        ):
            continue
        try:
            entry = json.loads(meta.read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(entry, dict):
            continue
        name = entry.pop("filename", meta.stem + ".iso")
        if (
            entry != media_metadata(p)
            or not isinstance(name, str)
            or name != Path(name).name
            or not name.lower().endswith(".iso")
        ):
            continue

        for directory in media_dirs(cache, p.get("iso_directory")):
            path = directory / name
            if path.is_file() and os.access(path, os.R_OK):
                report(
                    "Offline · using previously verified ISO; latest build not confirmed"
                )
                return str(path), meta.stem

    return None


def resolve_media(p, cache, tmp, report):
    """Resolve the selected source to installation media."""
    if p["media"] != "official":
        return p["media"], p["sha256"].lower()
    report("Checking current official installer checksum")
    try:
        return vendor_media(p, tmp, report)
    except (urllib.error.URLError, TimeoutError):
        fallback = None if p.get("download") else cached_offline(p, cache, report)
        if not fallback:
            raise
        return fallback


def vendor_media(p, tmp, report):
    """Locate installer media supplied by the vendor."""
    pair = (p["distribution"], p["version"])
    if pair in PINNED:
        return PINNED[pair]
    if pair[0] == "fedora":
        image = fedora_images().get(pair[1])
        if not image:
            raise ValueError(
                "No matching Fedora Server DVD in the stable release catalog"
            )
        return image
    if pair[0] == "opensuse" and pair[1].startswith("16."):
        url = f"https://download.opensuse.org/distribution/leap/{pair[1]}/offline/Leap-{pair[1]}-offline-installer-x86_64.install.iso"
        digest = catalog_text(url + ".sha512").split()[0]
        if not re.fullmatch("[a-f0-9]{128}", digest):
            raise ValueError("Invalid Leap checksum")
        return url, digest
    if pair == ("opensuse", "tumbleweed"):
        base = "https://download.opensuse.org/tumbleweed/iso/"
        sums = tmp / "tumbleweed.sha256"
        fetch(base + "openSUSE-Tumbleweed-DVD-x86_64-Current.iso.sha256", sums, report)
        match = re.fullmatch(
            r"([0-9a-f]{64})\s+\*?(openSUSE-Tumbleweed-DVD-x86_64-Snapshot[0-9]{8}-Media\.iso)",
            sums.read_text().strip(),
        )
        if not match:
            raise ValueError("Unexpected Tumbleweed checksum format")
        return base + match[2], match[1]
    if p.get("ubuntu_desktop"):
        return official(pair[1], tmp, report, "desktop")
    resolver = debian_official if pair[0] == "debian" else official
    return resolver(pair[1], tmp, report)


def acquire(p, cache, report):
    """Acquire and verify installation media for this job."""
    cache.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=cache) as folder:
        url, digest = resolve_media(p, cache, Path(folder), report)
    algorithm = "sha512" if len(digest) == 128 else "sha256"
    if url.startswith("/"):
        report("Checking ISO checksum")
        if checksum(Path(url), algorithm) != digest:
            raise ValueError("ISO checksum mismatch")
        return Path(url)

    official = p["media"] == "official"
    name = Path(url).name if official else digest + ".iso"
    if official:

        for directory in media_dirs(cache, p.get("iso_directory")):
            # Try canonical names even without directory listing permission.
            candidates = [directory / name, directory / (digest + ".iso")]
            candidates.extend(
                path
                for path in directory_images(directory, p.get("uri"))
                if path.name.casefold() == name.casefold()
                or (
                    p["distribution"] in path.name.lower() and p["version"] in path.name
                )
            )

            for path in dict.fromkeys(candidates):
                if not path.is_file() or not os.access(path, os.R_OK):
                    continue
                report(f"Checking {path.name} in {directory}")
                try:
                    matches = checksum(path, algorithm) == digest
                except (OSError, ValueError):
                    continue
                if matches:
                    report(f"Using verified installer from {directory}")
                    remember_media(p, cache, path, digest)
                    return path

    dest = Path(p.get("iso_directory") or (download_directory() if official else cache))
    if not official and dest != cache and (cache / name).is_file():
        if checksum(cache / name) == digest:
            return cache / name
    dest.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = dest / name
    if path.exists() or path.is_symlink():
        if not official:
            if checksum(path) != digest:
                raise ValueError("ISO checksum mismatch")
            return path
        path = dest / (digest + ".iso")
    with tempfile.TemporaryDirectory(dir=dest) as folder:
        source = Path(folder) / "download"
        report(f"Downloading {name}")
        fetch(url, source, report)
        report("Checking ISO checksum")
        if checksum(source, algorithm) != digest:
            raise ValueError("ISO checksum mismatch")
        try:
            os.link(source, path)
        except FileExistsError:
            if checksum(path, algorithm) != digest:
                raise ValueError(
                    "An existing file has a different checksum; not overwriting it"
                )
    remember_media(p, cache, path, digest)
    return path


def windows_agent_files(p, tmp):
    """Stage only the matching signed serial driver and QGA from trusted media."""
    iso = Path(p["virtio_iso"])
    if not iso.is_absolute() or not iso.is_file():
        raise ValueError("The target host cannot read the specified virtio-win ISO.")
    version = p["version"]
    if version in ("10", "11"):
        version = "w" + version
    if not re.fullmatch(r"w1[01]|2k[0-9]{2}(?:R2)?", version):
        raise ValueError(
            "Choose a supported Windows version for the virtio-win driver."
        )
    files = []

    for name in ("vioser.inf", "vioser.sys", "vioser.cat", "qemu-ga-x86_64.msi"):
        src = (
            "/guest-agent/" if name.endswith(".msi") else f"/vioserial/{version}/amd64/"
        )
        dest = tmp / name
        try:
            run(
                [
                    "xorriso",
                    "-osirrox",
                    "on",
                    "-indev",
                    str(iso),
                    "-extract",
                    src + name,
                    str(dest),
                ]
            )
        except RuntimeError as err:
            raise ValueError(
                f"Missing {src}{name} on the virtio-win ISO. Check the driver release."
            ) from err
        if dest.is_symlink() or not dest.is_file() or not dest.stat().st_size:
            raise ValueError("Invalid virtio-win driver media")
        files.append(str(dest))

    script = tmp / "rtd-agent.cmd"
    script.write_text(
        "@echo off\r\n"
        'pnputil /add-driver "%~dp0vioser.inf" /install || exit /b 1\r\n'
        'msiexec /i "%~dp0qemu-ga-x86_64.msi" /qn /norestart\r\n'
        "if %errorlevel% equ 3010 exit /b 0\r\n"
        "exit /b %errorlevel%\r\n"
    )
    return [*files, str(script)]


def seed_iso(p, tmp):
    """Build the guest’s configuration seed image."""
    if "answer" in p:
        answer = tmp / p["answer_name"]
        answer.write_text(p["answer"])
        iso = tmp / "answer.iso"
        run(
            [
                "xorriso",
                "-as",
                "mkisofs",
                "-J",
                "-R",
                "-V",
                "RTDSETUP",
                "-o",
                str(iso),
                str(answer),
                *(windows_agent_files(p, tmp) if p.get("virtio_iso") else []),
            ]
        )
        return iso
    (tmp / "user-data").write_text(p["seed"])
    (tmp / "meta-data").write_text("instance-id: " + p["id"] + "\n")
    iso = tmp / "seed.iso"
    run(
        [
            "xorriso",
            "-as",
            "mkisofs",
            "-V",
            "CIDATA",
            "-o",
            str(iso),
            str(tmp / "user-data"),
            str(tmp / "meta-data"),
        ]
    )
    return iso


def upload(conn, pool, path, name):
    """Transfer the image to the target store."""
    size = path.stat().st_size
    vol = pool.createXML(
        f"<volume><name>{name}</name><capacity unit='bytes'>{size}</capacity><target><format type='raw'/><permissions><owner>{os.getuid()}</owner><mode>0600</mode></permissions></target></volume>",
        0,
    )
    try:
        stream = conn.newStream(0)
        vol.upload(stream, 0, size, 0)
        with path.open("rb") as f:
            stream.sendAll(lambda s, n, handle: handle.read(n), f)
        stream.finish()
        return vol
    except Exception:
        vol.delete(0)
        raise


TEMPLATE_NS = "urn:rtd:workstation:template:1"


def template_metadata(dom, role, distribution, stage, version=None):
    """Keep the lifecycle state out of the title displayed by virt-manager."""
    marker = ET.Element("template", role=role, distribution=distribution, stage=stage)
    if version:
        marker.set("version", version)
    dom.setMetadata(
        libvirt.VIR_DOMAIN_METADATA_ELEMENT,
        ET.tostring(marker, encoding="unicode"),
        "rtd",
        TEMPLATE_NS,
        libvirt.VIR_DOMAIN_AFFECT_CONFIG,
    )


def disk_name(name, index, fmt):
    """Choose the guest disk name."""
    suffix = f"-{index}" if index > 1 else ""
    return f"{name}{suffix}.{fmt}"


def template_disks(p):
    """Collect the disks referenced by a template."""
    if p.get("template_role", "none") == "none":
        return []
    if not re.fullmatch(r"Template_[A-Za-z0-9_.-]{1,54}", p["name"]):
        raise ValueError("A template must have a Template-prefixed domain name")
    sizes = [p["disk_gib"]] + [
        int(d["value"]) for d in p.get("devices", []) if d["kind"] == "disk"
    ]
    return [
        (disk_name(p["name"], i, p["format"]), size) for i, size in enumerate(sizes, 1)
    ]


def create_template_disks(pool, disks, fmt, created):
    """Create exclusive sparse volumes; never adopt a retained template disk."""

    for name, size in disks:
        xml = ET.Element("volume")
        ET.SubElement(xml, "name").text = name
        ET.SubElement(xml, "capacity", unit="GiB").text = str(size)
        ET.SubElement(xml, "allocation").text = "0"
        ET.SubElement(ET.SubElement(xml, "target"), "format", type=fmt)
        created.append(pool.createXML(ET.tostring(xml, encoding="unicode"), 0))


def cpu_options(conn, arch="x86_64", machine=None, virt_type="kvm"):
    """Read QEMU's usable choices, not the global list of known CPU names."""
    xml = ET.fromstring(conn.getDomainCapabilities(None, arch, machine, virt_type))
    modes = {
        node.get("name"): node for node in xml.findall("cpu/mode[@supported='yes']")
    }
    custom = modes.get("custom")
    models = (
        sorted(
            {
                node.text
                for node in custom.findall("model[@usable='yes']")
                if node.text
                and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.+-]{0,95}", node.text)
            }
        )
        if custom is not None
        else []
    )
    vcpu = xml.find("vcpu")
    return dict(
        models=models,
        modes=sorted(modes),
        host_model=xml.findtext("cpu/mode[@name='host-model']/model"),
        max_vcpus=int(vcpu.get("max", 0)) if vcpu is not None else 0,
    )


def cpu_argument(p):
    """Render the processor option for virt-install."""
    if p["cpu"] != "custom":
        return p["cpu"]
    model = p.get("cpu_model", "")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.+-]{0,95}", model):
        raise ValueError("Invalid custom CPU model")
    return "mode=custom,model=" + model + ",model.fallback=forbid,match=exact"


def command(p, iso, seed=None, pw=None):
    """Build the guest installation argument vector."""
    disks = iter(template_disks(p))

    def disk(size):
        """Prepare the requested guest disk."""
        if p.get("template_role", "none") != "none":
            name, _ = next(disks)
            return f"vol={p['pool']}/{name},bus={p['bus']}"
        return f"pool={p['pool']},size={size},format={p['format']},bus={p['bus']}"

    net = p["network_type"]
    if net != "user":
        net += "=" + p["network"]
    osid = {
        "ubuntu": "ubuntu",
        "debian": "debian",
        "fedora": "fedora",
        "opensuse": "opensuse",
        "sles": "sles",
        "windows": "win",
        "rhel": "rhel",
        "zorin": "zorin",
        "kali": "kali",
    }[p["distribution"]] + p["version"]
    args = [
        "virt-install",
        "--connect",
        p["uri"],
        "--virt-type",
        "kvm",
        "--name",
        p["name"],
        "--memory",
        str(p["memory_mib"]),
        "--cpu",
        cpu_argument(p),
        "--vcpus",
        "sockets={sockets},cores={cores},threads={threads}".format(**p),
        "--disk",
        disk(p["disk_gib"]) + ",discard=unmap",
        "--network",
        net + ",model=" + p["nic"],
        "--graphics",
        p["display"] + ",listen=none",
        "--channel",
        "unix,target.type=virtio,target.name=org.qemu.guest_agent.0",
        "--osinfo",
        osid,
        "--noautoconsole",
        "--wait=-1",
    ]
    if p.get("uuid"):
        args += ["--uuid", p["uuid"]]
    role = p.get("template_role", "none")
    if role != "none":
        stage = "manual" if p.get("install_mode") == "manual" else "building"
        args += [
            "--metadata",
            f"title={p['name']},description=RTD:{role}:{p['distribution']}:{stage}",
        ]

    for device in p.get("devices", []):
        kind, value = device["kind"], device["value"]
        if kind == "disk":
            args += [
                "--disk",
                disk(int(value)),
            ]
        elif kind in ("network", "bridge", "user"):
            args += [
                "--network",
                ("user" if kind == "user" else kind + "=" + value)
                + ",model="
                + p["nic"],
            ]
        elif kind == "sound" and p["display"] != "spice":
            args += ["--sound", "ich9"]
        elif kind == "rng":
            args += ["--rng", "/dev/urandom"]
        elif kind == "watchdog":
            args += ["--watchdog", "model=i6300esb,action=reset"]
        elif kind == "controller":
            args += ["--controller", "type=scsi,model=virtio-scsi"]

    if p["display"] == "spice":
        args += [
            "--channel",
            "spicevmc,target.type=virtio,target.name=com.redhat.spice.0",
            "--sound",
            "ich9",
            "--audio",
            "type=spice,id=1",
            "--redirdev",
            "usb,type=spicevmc",
            "--redirdev",
            "usb,type=spicevmc",
        ]
        # Do not let an unknown/new Linux osinfo ID select legacy QXL.
        # Virtio 2D requires neither host GL nor a render device.
        heads = p.get("monitors", 1)
        if heads > 1 or (
            p["distribution"] != "windows" and p.get("install_mode") != "manual"
        ):
            args += ["--video", "virtio,heads=" + str(heads)]
    if p["autostart"]:
        args += ["--autostart"]
    if p["firmware"] != "bios":
        args += [
            "--boot",
            "uefi"
            + (
                ",firmware.feature0.name=secure-boot,firmware.feature0.enabled=yes"
                if p["firmware"] == "secure"
                else ""
            ),
        ]
    if p["tpm"]:
        args += ["--tpm", "backend.type=emulator,backend.version=2.0"]
    if p.get("install_mode") == "manual":
        args.remove("--wait=-1")
        return args + ["--cdrom", str(iso)]
    # The last console= device gets installer output. Keep desktop installs
    # on the graphics display while preserving the server serial workflow.
    vdi = role == "vdi" or p.get("vdi", False)
    console = "console=tty0" if vdi else "console=tty0 console=ttyS0,115200n8"
    if seed and "answer" in p:
        args += ["--disk", f"path={seed},device=cdrom,readonly=on"]
        if p["distribution"] == "windows":
            return args + ["--cdrom", str(iso)]
        if needs_yast_dvd(p):
            # virt-install ejects the installation DVD when defining the disk boot.
            # Restore it before starting YaST's second stage.
            args.append("--noreboot")
        agama = p["answer_name"] == "agama.json"
        boot = (
            "inst.auto=label://RTDSETUP/agama.json"
            if agama
            else "autoyast=label://RTDSETUP/autoyast.xml ifcfg=*=dhcp"
        )
        return args + [
            "--location",
            str(iso)
            + ",kernel=boot/x86_64/loader/linux,initrd=boot/x86_64/loader/initrd",
            "--extra-args",
            boot,
        ]
    if seed:
        args += [
            "--disk",
            f"path={seed},device=cdrom",
            "--location",
            f"{iso},kernel=casper/vmlinuz,initrd=casper/initrd",
            "--extra-args",
            f"autoinstall noprompt {console}",
        ]
    elif "answer" in p:
        system = p["distribution"]
        if system in ("debian", "kali"):
            # Debian netinst's Graphical automated install uses the normal
            # kernel with a separate GTK initrd. Keep injecting preseed.cfg.
            kernel = (
                "install.amd/gtk/vmlinuz" if system == "kali" else "install.amd/vmlinuz"
            )
            gtk = vdi or system == "kali"
            initrd = "install.amd/gtk/initrd.gz" if gtk else "install.amd/initrd.gz"
            location = f"{iso},kernel={kernel},initrd={initrd}"
            extra = f"auto=true priority=critical {console}"
            if vdi:
                extra += " vga=788 --- quiet"
        elif system == "zorin":
            location = str(iso) + ",kernel=casper/vmlinuz,initrd=casper/initrd.zstd"
            extra = "boot=casper automatic-ubiquity only-ubiquity auto=true priority=critical ubiquity/reboot=true noprompt"
        else:
            location = (
                f"{iso},kernel=images/pxeboot/vmlinuz,initrd=images/pxeboot/initrd.img"
            )
            mode = "inst.graphical" if vdi else "inst.cmdline"
            extra = f"inst.ks=file:/{Path(pw).name} inst.repo=cdrom {mode}"
        args += [
            "--location",
            location,
            "--initrd-inject",
            str(pw),
            "--extra-args",
            extra,
        ]
    else:
        args += [
            "--cdrom" if p["distribution"] == "windows" else "--location",
            str(iso),
            "--unattended",
            f"user-login={p['username']},user-password-file={pw},admin-password-file={pw}",
        ]
    return args


def agent(dom, action, **kw):
    """Send a request through the QEMU guest agent."""
    data = {"execute": "guest-" + action, "arguments": kw}
    reply = json.loads(libvirt_qemu.qemuAgentCommand(dom, json.dumps(data), 10, 0))
    if "error" in reply:
        # Some libvirt versions pass agent errors through as JSON. A missing
        # first-boot marker is a transient result, not a malformed response.
        raise libvirt.libvirtError(f"Guest agent rejected guest-{action}")
    return reply["return"]


def execute(dom, path, args, timeout):
    """Run a guest command and wait for its result."""
    pid = agent(dom, "exec", path=path, arg=args, **{"capture-output": True})["pid"]
    end = time.monotonic() + timeout

    while time.monotonic() < end:
        result = agent(dom, "exec-status", pid=pid)
        if result["exited"]:
            return result.get("exitcode", -1)
        time.sleep(2)

    raise TimeoutError("Guest command timeout; process may still be running")


def builtin_autoyast(p):
    """Check whether the built-in AutoYaST workflow applies."""
    return p.get("answer_name") == "autoyast.xml" and not p.get("custom_answer")


def needs_yast_dvd(p):
    """Determine whether the installer needs the full YaST DVD."""
    # The staged bootstrap runs on the installed disk. Only the traditional
    # YaST second stage still needs the DVD after reboot.
    return builtin_autoyast(p) and not p.get("first_boot_setup")


def restore_install_dvd(dom, iso):
    """Populate the installer tray emptied by virt-install, never the answer CD."""
    flags = libvirt.VIR_DOMAIN_AFFECT_CONFIG
    xml = ET.fromstring(dom.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE))

    for disk in xml.findall("./devices/disk[@device='cdrom']"):
        source = disk.find("source")
        if source is not None and source.get("file") == str(iso):
            return
        if source is None or not source.attrib:
            if source is None:
                source = ET.SubElement(disk, "source")
            source.set("file", str(iso))
            dom.updateDeviceFlags(ET.tostring(disk, encoding="unicode"), flags)
            return

    raise RuntimeError("Cannot restore installation DVD for YaST configuration")


SUSE_BOOT_STEPS = {
    b"starting": "Checking installed SUSE account",
    b"prerequisites": "Preparing RTD dependencies",
    b"tools": "Installing RTD tools on the installed SUSE system",
    b"desktop": "Preparing the first desktop login",
}


def wait_for_install(dom, p, report):
    """Monitor guest installation and report progress."""
    windows = p["distribution"] == "windows"
    report("Waiting for guest agent and installed system")
    last_phase = None

    for _ in range(360):
        try:
            if windows:
                ready = (
                    execute(
                        dom,
                        "cmd.exe",
                        [
                            "/c",
                            r'reg query "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Setup\State" /v ImageState | findstr /C:"IMAGE_STATE_COMPLETE"',
                        ],
                        30,
                    )
                    == 0
                )
            elif p.get("first_boot_setup"):
                phase = guest_file(dom, "/etc/rtd-bootstrap-status")
                if phase.startswith(b"failed:"):
                    step = SUSE_BOOT_STEPS.get(phase[7:], "RTD first boot")
                    raise RuntimeError(
                        f"Setup failed: {step}. Check journalctl -b -u rtd-bootstrap.service "
                        "inside the guest. Correct the problem and reboot to retry setup."
                    )
                if phase in SUSE_BOOT_STEPS and phase != last_phase:
                    report(SUSE_BOOT_STEPS[phase])
                    last_phase = phase
                ready = phase == b"complete"
            elif builtin_autoyast(p):
                # Tumbleweed disables guest-exec. YaST checks the account and
                # writes this marker in stage two, not during disk installation.
                handle = agent(dom, "file-open", path="/etc/rtd-installed", mode="r")
                agent(dom, "file-close", handle=handle)
                ready = True
            elif p.get("custom_answer"):
                ready = (
                    execute(dom, "/usr/bin/test", ["-f", "/etc/os-release"], 30) == 0
                )
            elif p["distribution"] == "ubuntu":
                ready = (
                    execute(
                        dom,
                        "/bin/sh",
                        [
                            "-c",
                            "test -f /etc/rtd-installed && test -f /var/lib/cloud/instance/boot-finished",
                        ],
                        30,
                    )
                    == 0
                )
            else:
                ready = execute(dom, "/usr/bin/id", [p["username"]], 30) == 0
            if ready:
                break
        except libvirt.libvirtError:
            pass
        time.sleep(5)
    else:
        if p.get("first_boot_setup"):
            raise RuntimeError(
                "SUSE setup was not confirmed. Check the console, qemu-guest-agent "
                "and journalctl -b -u rtd-bootstrap.service inside the guest."
            )
        raise RuntimeError("Cannot verify installed OS: check guest agent and console")


def guest_receipt(dom, name):
    """Read the guest provisioning receipt."""
    return guest_file(dom, "/var/lib/rtd/" + name)


def guest_file(dom, path):
    """Retrieve a file through the guest agent."""
    # Even guests without guest-exec can report readiness via guest-file.
    handle = agent(dom, "file-open", path=path, mode="r")
    try:
        result = agent(dom, "file-read", handle=handle, count=64)
        return base64.b64decode(result.get("buf-b64", "")).strip()
    finally:
        agent(dom, "file-close", handle=handle)


def verify_desktop(dom, p, report):
    """Check the expected desktop provisioning result."""
    template = p.get("template_role", "none") != "none"
    report(
        "Checking first login for clones"
        if template
        else "Waiting for RTD desktop and Software Bundles"
    )
    expected = ("staged:" if template else "started:") + p["username"]
    # Allow the guest service its extension download budget plus greeter startup.

    for _ in range(540):
        try:
            receipt = (
                guest_file(dom, "/etc/rtd-desktop-status")
                if p.get("first_boot_setup")
                else guest_receipt(dom, "workstation-desktop-ready")
            )
            if receipt == expected.encode():
                return
            break
        except libvirt.libvirtError:
            time.sleep(2)

    raise RuntimeError(
        "RTD desktop setup not confirmed. Check the console and "
        "journalctl -b -u rtd-first-login.service -u rtd-first-bundles.service inside the guest."
    )


def verify(dom, p, report, *, ready=False):
    """Verify the installed guest against the deployment request."""
    if not ready:
        wait_for_install(dom, p, report)
    if p.get("tools_profile"):
        report("Checking RTD guest tools: " + p["tools_profile"])
        installed = (
            guest_file(dom, "/etc/rtd-installed")
            if p.get("first_boot_setup")
            else guest_receipt(dom, "components-ready")
        )
        if installed != p["tools_profile"].encode():
            raise RuntimeError("RTD guest profile does not match the deployment")
        if p.get("desktop_setup"):
            verify_desktop(dom, p, report)
    if p["post_install"] and builtin_autoyast(p):
        commands = agent(dom, "info")["supported_commands"]
        if not any(c["name"] == "guest-exec" and c["enabled"] for c in commands):
            raise RuntimeError(
                "YaST finished, but the guest agent disables guest-exec. "
                "Post-install scripts were not run."
            )

    for job in p["post_install"]:
        kind = job["type"]
        if kind == "ansible-pull":
            path, args = "/usr/bin/ansible-pull", ["-U", job["source"]]
        elif kind == "powershell":
            path, args = (
                "powershell.exe",
                [
                    "-NoProfile",
                    "-EncodedCommand",
                    base64.b64encode(job["content"].encode("utf-16le")).decode(),
                ],
            )
        else:
            path, args = (
                ("/bin/bash" if kind == "bash" else "/usr/bin/python3"),
                ["-c", job["content"]],
            )

        for attempt in range(job["retries"] + 1):
            report(f"Guest script {job['name']} · attempt {attempt + 1}")
            started = time.monotonic()
            code = execute(dom, path, args, job["timeout_seconds"])
            report(
                f"{job['name']} exited {code} after {time.monotonic() - started:.1f}s"
            )
            if code == 0:
                break
        else:
            raise RuntimeError(f"Guest script {job['name']} exited {code}")

    if p["baseline_snapshot"]:
        report("Creating baseline")
        dom.snapshotCreateXML(
            "<domainsnapshot><name>baseline</name></domainsnapshot>", 0
        )


def installer_environment(tmp):
    """Keep virt-install logs and injected boot images private to this job."""
    cache = tmp / "cache"
    boot = cache / "virt-manager" / "boot"
    try:
        boot.mkdir(mode=0o700, parents=True)
        with tempfile.TemporaryFile(dir=boot):
            pass
    except PermissionError as exc:
        raise PermissionError(
            "The target account needs write access to its RTD installation workspace."
        ) from exc
    return dict(os.environ, XDG_CACHE_HOME=str(cache.resolve()))


def discard_unattached(conn, name, volumes, *, uuid=None, root=None, pool=None):
    """Remove only this job’s new volumes when libvirt confirms there is no guest."""
    if not volumes:
        return
    lookups = [(conn.lookupByName, name)]
    if uuid:
        lookups.append((conn.lookupByUUIDString, uuid))

    for lookup, key in lookups:
        try:
            lookup(key)
            return
        except libvirt.libvirtError as exc:
            if exc.get_error_code() != libvirt.VIR_ERR_NO_DOMAIN:
                return

    for vol in volumes:
        try:
            if root is not None:
                path = Path(vol.path())
                check_references(conn, dict(path=str(path), pool=pool))
            vol.delete(0)
            if root is not None and re.fullmatch(
                r"rtd-[0-9a-f]{32}-(installer|answer)\.iso", path.name
            ):
                with suppress(FileNotFoundError):
                    (root / ("stage-" + path.stem[4:] + ".json")).unlink()
        except (libvirt.libvirtError, OSError, ValueError, ET.ParseError):
            pass  # Preserve the original installation error. Never guess ownership.


def save_definition(dom, directory):
    """Keep an atomic, private copy of persistent XML without libvirt secret flags."""
    folder = Path(directory)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    name = dom.name()
    stem = "rtd-" + dom.UUIDString()
    if name.startswith("Template") and re.fullmatch(r"[a-zA-Z0-9_.@-]{1,150}", name):
        stem = name + "-" + dom.UUIDString()
    dest = folder / (stem + ".xml")
    xml = dom.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        source = Path(tmp) / "definition.xml"
        source.touch(mode=0o600)
        source.write_text(xml)
        source.replace(dest)


def stage_media(conn, pool, p, source, kind, root):
    """Only newly uploaded copies receive a private, per-job cleanup receipt."""
    token = f"{p['id']}-{kind}"
    name = f"rtd-{token}.iso"
    volume = upload(conn, pool, source, name)
    try:
        path = Path(volume.path())
        stat = path.stat()
        receipt = dict(
            path=str(path),
            device=stat.st_dev,
            inode=stat.st_ino,
            pool=p["pool"],
            guest=p["name"],
            uuid=p["uuid"],
            size=stat.st_size,
        )
        if kind == "live":
            receipt["image"] = source.name
        with tempfile.TemporaryDirectory(dir=root) as folder:
            temp = Path(folder) / "receipt"
            temp.write_text(json.dumps(receipt))
            temp.replace(root / f"stage-{token}.json")
        return volume
    except Exception:
        volume.delete(0)  # Not yet handed to virt-install.
        raise


def staged_volume(conn, root, token):
    """Resolve staged storage from its recorded token."""
    if not re.fullmatch(r"[a-f0-9]{32}-(installer|answer|live)", token):
        raise ValueError("Invalid media receipt")
    file = root / f"stage-{token}.json"
    if file.is_symlink():
        raise ValueError("Invalid media receipt")
    receipt = json.loads(file.read_text())
    path = Path(receipt["path"])
    name = f"rtd-{token}.iso"
    if path.name != name or path.is_symlink() or not path.is_file():
        raise ValueError("Staged media is unavailable")
    stat = path.stat()
    if (stat.st_dev, stat.st_ino, stat.st_size) != (
        receipt["device"],
        receipt["inode"],
        receipt["size"],
    ):
        raise ValueError("Staged media changed; refusing cleanup")
    volume = conn.storagePoolLookupByName(receipt["pool"]).storageVolLookupByName(name)
    if volume.path() != str(path):
        raise ValueError("Storage location changed; refusing cleanup")
    return receipt, volume


def check_references(conn, receipt, *, eject=False):
    """Fail closed on unknown usage. Only eject the owner's stopped CD tray."""
    path = Path(receipt["path"])
    trays = []

    for guest in conn.listAllDomains():
        active = guest.isActive()
        definitions = []
        if active:
            definitions.append((guest.XMLDesc(0), False))
        if guest.isPersistent():
            definitions.append(
                (guest.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE), not active)
            )
        if not active and guest.hasManagedSaveImage(0):
            definitions.append((guest.managedSaveGetXMLDesc(0), False))
        definitions.extend(
            (snap.getXMLDesc(), False) for snap in guest.listAllSnapshots()
        )

        for xml, stopped in definitions:

            for disk in ET.fromstring(xml).iter("disk"):

                for src in disk.iter("source"):
                    file = src.get("file") or src.get("dev")
                    if file:
                        if file != str(path) and not (
                            os.path.exists(file) and path.samefile(file)
                        ):
                            continue
                    elif (src.get("pool"), src.get("volume")) != (
                        receipt["pool"],
                        path.name,
                    ):
                        continue
                    if not (
                        eject
                        and stopped
                        and guest.UUIDString() == receipt["uuid"]
                        and guest.name() == receipt["guest"]
                        and disk.get("device") == "cdrom"
                        and disk.find("source") is src
                        and not guest.hasManagedSaveImage(0)
                    ):
                        raise ValueError(
                            "Media still referenced by a guest or snapshot. Shut down the installer and check attachments."
                        )
                    disk.remove(src)
                    trays.append((guest, ET.tostring(disk, encoding="unicode")))

    for guest, xml in trays:
        if guest.isActive():
            raise ValueError("Guest started during cleanup")
        guest.updateDeviceFlags(xml, libvirt.VIR_DOMAIN_AFFECT_CONFIG)


def staged_media(uri, token=None):
    """List owned copies or remove one explicitly selected, inactive job's copy."""
    if uri != "qemu:///system":
        return []
    root = state_root(create=False)
    if token is None:
        items = []
        with closing(libvirt.open(uri)) as conn:

            for file in sorted(root.glob("stage-*.json")):
                key = file.stem[len("stage-") :]
                try:
                    record, _ = staged_volume(conn, root, key)
                except (OSError, ValueError, KeyError, libvirt.libvirtError):
                    continue
                items.append(
                    dict(
                        token=key,
                        guest=record["guest"],
                        size=record["size"],
                        path=record["path"],
                    )
                )

        return items
    with closing(libvirt.open(uri)) as conn:
        record, _ = staged_volume(conn, root, token)
        with (root / (token.split("-")[0] + ".jsonl")).open("rb") as log:
            try:
                fcntl.flock(log, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError(
                    "Installation still running; keep its media attached."
                ) from None
            # A temporary live attachment must never edit a saved definition.
            check_references(conn, record, eject=not token.endswith("-live"))
            check_references(conn, record)
            _, volume = staged_volume(conn, root, token)
            volume.delete(0)
            (root / f"stage-{token}.json").unlink()
            if token.endswith("-live"):
                Path(log.name).unlink()
    return []


def live_guest(conn, guest, instance=None):
    """Bind the picker to this boot, not just a reusable name or persistent UUID."""
    dom = deployment_domain(conn, guest)
    if dom.info()[0] not in (libvirt.VIR_DOMAIN_RUNNING, libvirt.VIR_DOMAIN_PAUSED):
        raise ValueError("Start or resume the machine before inserting a disc.")
    if instance is not None and dom.ID() != instance:
        raise ValueError("The machine restarted. Refresh its CD/DVD drives and retry.")
    xml = ET.fromstring(dom.XMLDesc(0))
    if xml.find("metadata/{urn:rtd:workstation:clone:1}pending") is not None:
        raise ValueError("Wait for the clone to finish before changing media.")
    return dom, xml


def cdroms(xml):
    """Only file-backed optical drives can be changed to another file here."""
    return {
        disk.find("target").get("dev"): disk
        for disk in xml.findall("./devices/disk[@device='cdrom'][@type='file']")
        if disk.find("target") is not None
    }


def disc_path(disk):
    """Read the inserted disc path from the domain XML."""
    source = disk.find("source")
    return source.get("file", "") if source is not None else ""


def live_token(path):
    """Derive the identifier for live installation media."""
    match = re.fullmatch(r"rtd-([0-9a-f]{32}-live)\.iso", Path(path).name)
    return match[1] if match else None


def live_media(uri, guest, directory=None):
    """Return only the current optical trays and images on the selected VM host."""
    drives = []
    with closing(libvirt.open(uri)) as conn:
        dom, xml = live_guest(conn, guest)
        instance = dom.ID()

        for dev, disk in cdroms(xml).items():
            path = disc_path(disk)
            label = Path(path).name
            token = live_token(path)
            if token:
                with suppress(OSError, ValueError, KeyError, libvirt.libvirtError):
                    receipt, _ = staged_volume(conn, state_root(create=False), token)
                    if receipt["path"] == path:
                        label = receipt["image"]
            drives.append(dict(dev=dev, path=path, label=label))

    images = [r for r in media_inventory(uri, directory) if not live_token(r["path"])]
    return dict(instance=instance, drives=drives, images=images)


def live_pool(conn, xml, size):
    """Prefer a guest disk's directory, then the standard image and boot pools."""
    folders = [
        str(Path(src.get("file")).parent)
        for src in xml.findall("./devices/disk[@device='disk']/source[@file]")
    ] + ["/var/lib/libvirt/images", str(BOOT)]
    eligible = {}

    for pool in conn.listAllStoragePools(libvirt.VIR_CONNECT_LIST_STORAGE_POOLS_ACTIVE):
        definition = ET.fromstring(pool.XMLDesc(0))
        folder = definition.findtext("target/path")
        if definition.get("type") == "dir" and pool.info()[3] >= size:
            if folder in folders or pool.name() == "default":
                eligible[folder] = pool

    for folder in folders:
        if folder in eligible:
            return eligible[folder]

    return next(iter(eligible.values()), None)


def selected_cdrom(xml, dev, previous):
    """Check that the requested drive still contains the expected disc."""
    disk = cdroms(xml).get(dev)
    if disk is None or disc_path(disk) != previous:
        raise ValueError("The CD/DVD drive changed. Refresh and select it again.")
    return disk


def update_cdrom(dom, xml, dev, previous, path):
    """Change one live tray without force, or hot-plug a read-only optical drive."""
    live = libvirt.VIR_DOMAIN_AFFECT_LIVE
    if dev:
        disk = selected_cdrom(xml, dev, previous)
        if path == previous:
            raise ValueError("That disc is already in the selected drive.")

        for child in list(disk):
            if child.tag in ("source", "backingStore"):
                disk.remove(child)

        disk.find("target").attrib.pop("tray", None)
        driver = disk.find("driver")
        if driver is None:
            driver = ET.SubElement(disk, "driver", name="qemu")
        driver.set("type", "raw")
        if disk.find("readonly") is None:
            ET.SubElement(disk, "readonly")
        if path:
            ET.SubElement(disk, "source", file=path)
        try:
            dom.updateDeviceFlags(ET.tostring(disk, encoding="unicode"), live)
        except libvirt.libvirtError as exc:
            if previous:
                raise ValueError(
                    "Could not change the disc. Unmount it in the guest, refresh "
                    "and try again. " + str(exc)
                ) from exc
            raise
        return
    if not path or previous:
        raise ValueError("Select an occupied CD/DVD drive to eject.")
    used = {node.get("dev") for node in xml.findall("./devices/disk/target")}
    target = next(
        ("sd" + c for c in "abcdefghijklmnopqrstuvwxyz" if "sd" + c not in used), None
    )
    if not target:
        raise ValueError("No free CD/DVD device name. Select an existing drive.")
    # IDE and SATA cannot be hot-plugged. Prefer an existing controller.
    buses = {
        c.get("type")
        for c in xml.findall("./devices/controller")
        if c.get("model") != "none"
    }
    bus = "usb" if "usb" in buses else "scsi"
    disk = ET.Element("disk", type="file", device="cdrom")
    ET.SubElement(disk, "driver", name="qemu", type="raw")
    ET.SubElement(disk, "source", file=path)
    ET.SubElement(disk, "target", dev=target, bus=bus)
    ET.SubElement(disk, "readonly")
    try:
        dom.attachDeviceFlags(ET.tostring(disk, encoding="unicode"), live)
    except libvirt.libvirtError as exc:
        raise ValueError(
            "Cannot add a temporary CD/DVD drive. Use an existing tray or shut down "
            "and add CD/DVD in Machine Settings. " + str(exc)
        ) from exc


def change_media(uri, guest, instance, dev, previous, path):
    """Insert/eject on the VM host. Only private system copies need staging."""
    source = Path(path) if path else None
    if source and (
        not source.is_absolute()
        or source.suffix.lower() != ".iso"
        or source.is_symlink()
        or not source.is_file()
        or not source.stat().st_size
        or not os.access(source, os.R_OK)
    ):
        raise ValueError("Choose a readable, nonempty ISO file on this host.")
    job = None
    with closing(libvirt.open(uri)) as conn, ExitStack() as stack:
        dom, xml = live_guest(conn, guest, instance)
        if dev:
            selected_cdrom(xml, dev, previous)
        # A system QEMU process normally cannot traverse the user's home.
        # Never chmod the original or grant access to its parent directories.
        if source and uri == "qemu:///system" and source.parent != BOOT:
            pool = live_pool(conn, xml, source.stat().st_size)
            if pool:
                root = state_root()
                job = os.urandom(16).hex()
                plan = dict(guest, id=job, pool=pool.name())
                guard = stack.enter_context((root / (job + ".jsonl")).open("x"))
                fcntl.flock(guard, fcntl.LOCK_EX)
                try:
                    volume = stage_media(conn, pool, plan, source, "live", root)
                except Exception:
                    Path(guard.name).unlink()
                    raise
                path = volume.path()
        try:
            # A large upload may outlive a reboot or another viewer's change.
            if job:
                dom, xml = live_guest(conn, guest, instance)
            update_cdrom(dom, xml, dev, previous, path)
        except Exception:
            if job:
                stack.close()
                # Never remove a volume if libvirt attached it before returning
                # an error. Retain the receipt for Media Manager in that case.
                with suppress(
                    OSError, ValueError, KeyError, libvirt.libvirtError, ET.ParseError
                ):
                    staged_media(uri, job + "-live")
            raise
    token = live_token(previous)
    if token and uri == "qemu:///system":
        try:
            with closing(libvirt.open(uri)) as conn:
                receipt, _ = staged_volume(conn, state_root(create=False), token)
            if receipt["path"] == previous and receipt["uuid"] == guest["uuid"]:
                staged_media(uri, token)
        except (OSError, ValueError, KeyError, libvirt.libvirtError, ET.ParseError):
            return (
                "A staging copy remains. Check Media Manager → Clean Up Staged Media."
            )
    return ""


def deployment_domain(conn, p):
    """Never adopt a replacement guest after a potentially hours-long install."""
    dom = conn.lookupByUUIDString(p["uuid"])
    if dom.UUIDString() != p["uuid"] or dom.name() != p["name"]:
        raise ValueError("Guest identity changed. No further setup will be attempted.")
    return dom


def deploy(p, root, report):
    """Run the deployment stages with progress reporting."""
    report("Checking virtualization access and installation workspace")
    try:
        conn = libvirt.open(p["uri"])
    except libvirt.libvirtError as exc:
        raise RuntimeError(
            f"Cannot open {p['uri']} as the target account. Check libvirt service and noninteractive authorization: {exc}"
        ) from exc
    if not os.access("/dev/kvm", os.R_OK | os.W_OK) and p["uri"] == "qemu:///session":
        raise ValueError("KVM unavailable to session user")
    if p.get("cpu") == "custom":
        cpu_argument(p)
        choices = cpu_options(conn)
        if p["cpu_model"] not in choices["models"]:
            raise ValueError("Custom CPU model is not usable on the selected KVM host")
        if (
            choices["max_vcpus"]
            and p["sockets"] * p["cores"] * p["threads"] > choices["max_vcpus"]
        ):
            raise ValueError("CPU topology exceeds the host machine limit")
    if p["name"] in [d.name() for d in conn.listAllDomains()]:
        raise ValueError("Domain already exists")
    pool = conn.storagePoolLookupByName(p["pool"])
    disks = template_disks(p)
    if disks:
        pool.refresh(0)
        existing = set(pool.listVolumes())

        for filename, _ in disks:
            if filename in existing:
                raise ValueError(
                    f"{filename} already exists. Choose a different template name or storage folder."
                )

    required = p["disk_gib"] + sum(
        int(d["value"]) for d in p.get("devices", []) if d["kind"] == "disk"
    )
    if not pool.isActive() or pool.info()[3] < required * 1024**3:
        raise ValueError("Inactive pool or insufficient capacity")
    if (
        p["network_type"] == "network"
        and not conn.networkLookupByName(p["network"]).isActive()
    ):
        raise ValueError("Inactive network")
    with tempfile.TemporaryDirectory(dir=root) as folder:
        tmp = Path(folder)
        env = installer_environment(tmp)
        # Probe the same binary and account before downloading or staging media.
        osinfo = run(["virt-install", "--osinfo", "list"], env=env)
        iso = acquire(p, root / "iso", report)
        report("Preparing installation media")
        pw = tmp / "password"
        seed = None
        if p.get("install_mode") == "manual":
            pass
        elif "seed" in p or p.get("answer_name") in (
            "Autounattend.xml",
            "autoyast.xml",
            "agama.json",
        ):
            seed = seed_iso(p, tmp)
        elif "answer" in p:
            pw = tmp / p["answer_name"]
            pw.write_text(p["answer"])
        else:
            pw.write_text(p["password"] + "\n")
        volumes = []
        created = []
        try:
            if p["uri"] == "qemu:///system":
                media = [iso] + ([seed] if seed else [])
                if pool.info()[3] < required * 1024**3 + sum(
                    Path(src).stat().st_size for src in media
                ):
                    raise ValueError(
                        "Insufficient pool space for disks and staged installation media"
                    )

                for src in media:
                    kind = "installer" if src == iso else "answer"
                    vol = stage_media(conn, pool, p, src, kind, root)
                    volumes.append(vol)
                    if src == iso:
                        iso = vol.path()
                    else:
                        seed = vol.path()

            if disks:
                create_template_disks(pool, disks, p["format"], created)
            report("Installing · follow progress in the console")
            args = command(p, iso, seed, pw)
            # Newer Linux releases may not have an entry in the target OS database.
            if p["distribution"] != "windows":
                pos = args.index("--osinfo") + 1
                if args[pos] not in osinfo.replace(",", " ").split():
                    args[pos] = "detect=on,require=off"
            run(args, timeout=21600, env=env)
        except Exception:
            discard_unattached(
                conn,
                p["name"],
                volumes + created,
                uuid=p.get("uuid"),
                root=root,
                pool=p["pool"],
            )
            raise
        dom = deployment_domain(conn, p)
        manual = p.get("install_mode") == "manual"
        if disks:
            template_metadata(
                dom,
                p["template_role"],
                p["distribution"],
                "manual" if manual else "building",
                p["version"],
            )
        if disks or p.get("description"):
            dom.setMetadata(
                libvirt.VIR_DOMAIN_METADATA_DESCRIPTION,
                p.get("description") or None,
                None,
                None,
                libvirt.VIR_DOMAIN_AFFECT_CONFIG,
            )
        if manual:
            return dom
        # Windows specialize and YaST configuration need media across reboot.
        staged = bool(p.get("virtio_iso")) or needs_yast_dvd(p)
        try:
            if not dom.isActive():
                if needs_yast_dvd(p):
                    restore_install_dvd(dom, iso)
                dom.create()
            if staged:
                wait_for_install(dom, p, report)
        finally:
            dom = deployment_domain(conn, p)
            report("Removing installer media")

            for flags in (
                libvirt.VIR_DOMAIN_AFFECT_CONFIG,
                libvirt.VIR_DOMAIN_AFFECT_LIVE,
            ):
                if flags == libvirt.VIR_DOMAIN_AFFECT_LIVE and not dom.isActive():
                    continue
                xml = dom.XMLDesc(
                    libvirt.VIR_DOMAIN_XML_INACTIVE
                    if flags == libvirt.VIR_DOMAIN_AFFECT_CONFIG
                    else 0
                )

                for disk in ET.fromstring(xml).findall(
                    "./devices/disk[@device='cdrom']"
                ):
                    src = disk.find("source")
                    if src is not None and src.get("file") in (str(seed), str(iso)):
                        disk.remove(src)
                        dom.updateDeviceFlags(
                            ET.tostring(disk, encoding="unicode"), flags
                        )

            for vol in volumes:
                token = Path(vol.path()).stem[len("rtd-") :]
                record, owned = staged_volume(conn, root, token)
                check_references(conn, record)
                owned.delete(0)
                (root / f"stage-{token}.json").unlink()

    verify(deployment_domain(conn, p), p, report, ready=staged)
    if p.get("template_role", "none") != "none":
        dom = deployment_domain(conn, p)
        report("Shutting down verified template")
        if dom.isActive():
            dom.shutdown()

        for _ in range(120):
            if not dom.isActive():
                break
            time.sleep(2)
        else:
            raise RuntimeError(
                "Template did not shut down. Check its console before cloning."
            )

        template_metadata(
            dom, p["template_role"], p["distribution"], "ready", p["version"]
        )
    return dom


def state_root(*, create=True):
    """Resolve the target’s private job state directory."""
    root = (
        Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "rtd-vw"
    )
    if create:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
    return root


def worker(p, clone_job=None):
    """Coordinate a detached deployment or clone request."""
    os.umask(0o077)
    root = state_root()
    log = root / (p["id"] + ".jsonl")

    # A lock survives long silent installer phases and is released on process death.
    guard = log.open("a")
    fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
    control = root / (p["id"] + ".control")

    def write_event(message, state):
        """Append a state transition to the worker journal."""
        with log.open("a") as f:
            f.write(json.dumps([time.time(), state, message]) + "\n")

    def check_clone_cancel():
        """Honor cancellation before the next clone operation."""
        if control.exists() and control.read_text() == "cancel":
            raise CloneCancelled

    def report(message, state="running"):
        """Record a progress update for the workstation."""
        if p.get("download") and control.exists():
            paused = False

            while control.exists():
                op = control.read_text()
                if op == "cancel":
                    raise DownloadCancelled
                if op != "pause":
                    break
                if not paused:
                    write_event("Download paused", "running")
                paused = True
                time.sleep(1)

        write_event(message, state)

    try:
        report("Checking target")
        if p.get("rerun"):
            conn = libvirt.open(p["uri"])
            dom = conn.lookupByUUIDString(p["uuid"])
            if dom.name() != p["name"] or not dom.isActive():
                raise ValueError("Expected running guest")
            verify(dom, p, report)
            report("Automation verified", "completed")
        elif p.get("clone"):
            check_clone_cancel()
            clone_job(p, report, check_clone_cancel)
        elif p.get("personalize"):
            personalize(p, report)
        elif p.get("download"):
            report(str(acquire(p, root / "iso", report)), "completed")
        else:
            dom = deploy(p, root, report)
            if p.get("definition_directory"):
                try:
                    save_definition(dom, p["definition_directory"])
                except (OSError, libvirt.libvirtError) as exc:
                    report(f"VM created but XML copy could not be saved: {exc}")
            if p.get("install_mode") == "manual":
                report(
                    "Installer started · finish setup in Console, then shut down",
                    "completed",
                )
            else:
                report(
                    "Template ready"
                    if p.get("template_role", "none") != "none"
                    else "Installed and verified",
                    "completed",
                )
    except CloneCancelled:
        write_event(
            "Clone cancelled at a safe checkpoint. Any unfinished copy remains blocked. "
            "Inspect its definition and retained disks before retrying.",
            "cancelled",
        )
    except DownloadCancelled:
        write_event("Download cancelled", "cancelled")
    except Exception as exc:
        reason = (
            "Operation timed out"
            if isinstance(exc, subprocess.TimeoutExpired)
            else str(exc)[:500]
        )
        if p.get("clone"):
            reason += " · Inspect the clone and retained disks before retrying. Keep incomplete copies stopped."
        write_event(reason, "failed")
    finally:
        guard.close()
        with suppress(FileNotFoundError):
            control.unlink()


def personalize(p, report):
    """First boot a *new* systemd clone with all network links disabled."""
    import uuid

    conn = libvirt.open(p["uri"])
    d = conn.lookupByUUIDString(p["uuid"])
    if d.name() != p["name"] or d.isActive():
        raise ValueError("Expected stopped clone")
    xml = d.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE | libvirt.VIR_DOMAIN_XML_SECURE)
    root = ET.fromstring(xml)
    if root.findall("./devices/hostdev"):
        raise ValueError("Cannot isolate passthrough devices")

    for nic in root.findall("./devices/interface"):
        link = nic.find("link")
        if link is None:
            link = ET.SubElement(nic, "link")
        link.set("state", "down")

    # Do not consume a template's one-shot login while resetting identity.
    # This marker is only in the isolated boot XML; the original is restored.
    channel = ET.SubElement(root.find("devices"), "channel", type="null")
    ET.SubElement(channel, "target", type="virtio", name="org.rtd.personalizing.0")
    report("Starting clone with network links down")
    conn.defineXML(ET.tostring(root, encoding="unicode"))
    d.create()

    for _ in range(120):
        try:
            agent(d, "ping")
            break
        except libvirt.libvirtError:
            time.sleep(2)
    else:
        raise RuntimeError("No guest agent; clone left isolated")

    machine = uuid.uuid4().hex
    report("Generating guest identity and SSH host keys")
    script = """set -eu
test -d /run/systemd/system
systemctl stop --no-block systemd-networkd-wait-online.service || true
hostnamectl set-hostname "$1"
printf '%s\\n' "$2" > /etc/machine-id
if test -f /var/lib/dbus/machine-id && ! test -L /var/lib/dbus/machine-id; then
    cp /etc/machine-id /var/lib/dbus/machine-id
fi
if command -v ssh-keygen >/dev/null; then
    rm -f /etc/ssh/ssh_host_*_key /etc/ssh/ssh_host_*_key.pub
    ssh-keygen -A
fi
test "$(cat /etc/machine-id)" = "$2"
test "$(hostname)" = "$1"
sync
"""
    if execute(d, "/bin/sh", ["-c", script, "rtd", d.name(), machine], 120) != 0:
        raise RuntimeError("Guest identity setup failed; clone left isolated")
    d.shutdownFlags(libvirt.VIR_DOMAIN_SHUTDOWN_GUEST_AGENT)

    for _ in range(180):
        if not d.isActive():
            break
        time.sleep(2)
    else:
        raise RuntimeError("Shutdown timed out; clone left isolated")

    conn.defineXML(xml)
    report(
        "Identity verified · network configuration restored · clone stopped",
        "completed",
    )
