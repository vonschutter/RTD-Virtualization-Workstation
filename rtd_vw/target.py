"""Self-contained target worker. Only Python stdlib and libvirt are needed here."""

import base64
import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

import libvirt
import libvirt_qemu


def run(args, timeout=120, *, env=None):
    result = subprocess.run(
        args, capture_output=True, text=True, timeout=timeout, env=env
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
        if not url.startswith("https://"):
            raise ValueError("Refused insecure redirect")
        return super().redirect_request(req, fp, code, msg, headers, url)


class DownloadCancelled(Exception):
    pass


def fetch(url, path, report):
    with (
        urllib.request.build_opener(SecureRedirect).open(url, timeout=60) as src,
        path.open("xb") as out,
    ):
        total = int(src.headers.get("Content-Length", 0))
        size = 0
        start = last = time.monotonic()
        while chunk := src.read(1024**2):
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


def debian_official(version, tmp, report):
    base = "https://cdimage.debian.org/debian-cd/current/amd64/iso-cd/"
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
    entry = dict(
        distribution=p["distribution"],
        version=p["version"],
        official=p["media"] == "official",
    )
    if p.get("ubuntu_desktop"):
        entry["edition"] = "desktop"
    return entry


def resolve_media(p, cache, tmp, report):
    if p["media"] != "official":
        return p["media"], p["sha256"].lower()
    pair = (p["distribution"], p["version"])
    if pair in PINNED:
        return PINNED[pair]
    # Only reuse a previously authenticated catalog download, not an arbitrary
    # user upload which happens to have the same distribution and version.
    if not p.get("download"):
        for meta in sorted(
            cache.glob("*.json"), key=lambda f: f.lstat().st_mtime, reverse=True
        ):
            if meta.is_symlink() or not re.fullmatch("[0-9a-f]{64}", meta.stem):
                continue
            try:
                entry = json.loads(meta.read_text())
            except (OSError, ValueError):
                continue
            if entry == media_metadata(p) and meta.with_suffix(".iso").is_file():
                report("Using verified installer from ISO store")
                return str(meta.with_suffix(".iso")), meta.stem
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
    cache.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=cache) as folder:
        tmp = Path(folder)
        url, digest = resolve_media(p, cache, tmp, report)
        local = url.startswith("/")
        path = Path(url) if local else cache / (digest + ".iso")
        source = path
        if not local and not path.exists():
            source = tmp / "download"
            fetch(url, source, report)
        report("Checking SHA-256")
        if (
            source.is_symlink()
            or source.resolve() != source.absolute()
            or not source.is_file()
            or source.stat().st_mode & 2
        ):
            raise ValueError("Unsafe ISO path or permissions")
        with source.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != digest:
                raise ValueError("ISO checksum mismatch")
        if source != path:
            source.replace(path)
        if not local:
            meta = tmp / "metadata"
            meta.write_text(json.dumps(media_metadata(p)))
            meta.replace(path.with_suffix(".json"))
        return path


def seed_iso(p, tmp):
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


def command(p, iso, seed=None, pw=None):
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
        p["cpu"],
        "--vcpus",
        "sockets={sockets},cores={cores},threads={threads}".format(**p),
        "--disk",
        "pool={pool},size={disk_gib},format={format},bus={bus},discard=unmap".format(
            **p
        ),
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
        args += ["--metadata", f"title=RTD:{role}:{p['distribution']}:{stage}"]
    for device in p.get("devices", []):
        kind, value = device["kind"], device["value"]
        if kind == "disk":
            args += [
                "--disk",
                f"pool={p['pool']},size={int(value)},format={p['format']},bus={p['bus']}",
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
        if p.get("monitors", 1) > 1:
            args += ["--video", "virtio,heads=" + str(p["monitors"])]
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
        agama = p["answer_name"] == "agama.json"
        boot = (
            "inst.auto=label://RTDSETUP/agama.json"
            if agama
            else "autoyast=label://RTDSETUP/autoyast.xml"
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
            extra = "boot=casper automatic-ubiquity file=/preseed.cfg auto=true priority=critical ubiquity/reboot=true noprompt"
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
    data = {"execute": "guest-" + action, "arguments": kw}
    return json.loads(libvirt_qemu.qemuAgentCommand(dom, json.dumps(data), 10, 0))[
        "return"
    ]


def execute(dom, path, args, timeout):
    pid = agent(dom, "exec", path=path, arg=args, **{"capture-output": True})["pid"]
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        result = agent(dom, "exec-status", pid=pid)
        if result["exited"]:
            return result.get("exitcode", -1)
        time.sleep(2)
    raise TimeoutError("Guest command timeout; process may still be running")


def verify(dom, p, report):
    windows = p["distribution"] == "windows"
    report("Waiting for guest agent and installed system")
    for _ in range(360):
        try:
            if windows:
                ready = (
                    execute(
                        dom,
                        "cmd.exe",
                        ["/c", "if not exist C:\\Windows\\explorer.exe exit /b 1"],
                        30,
                    )
                    == 0
                )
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
        raise RuntimeError("Cannot verify installed OS: check guest agent and console")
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


def discard_unattached(conn, name, volumes):
    """Only undo this job's staging when libvirt confirms there is no guest."""
    if not volumes:
        return
    try:
        conn.lookupByName(name)
    except libvirt.libvirtError as exc:
        if exc.get_error_code() == libvirt.VIR_ERR_NO_DOMAIN:
            for vol in volumes:
                try:
                    vol.delete(0)
                except libvirt.libvirtError:
                    pass  # Preserve the original installation error.


def deploy(p, root, report):
    report("Checking virtualization access and installation workspace")
    try:
        conn = libvirt.open(p["uri"])
    except libvirt.libvirtError as exc:
        raise RuntimeError(
            f"Cannot open {p['uri']} as the target account. Check libvirt service and noninteractive authorization: {exc}"
        ) from exc
    if not os.access("/dev/kvm", os.R_OK | os.W_OK) and p["uri"] == "qemu:///session":
        raise ValueError("KVM unavailable to session user")
    if p["name"] in [d.name() for d in conn.listAllDomains()]:
        raise ValueError("Domain already exists")
    pool = conn.storagePoolLookupByName(p["pool"])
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
        try:
            if p["uri"] == "qemu:///system":
                for src in [iso] + ([seed] if seed else []):
                    vol = upload(conn, pool, src, "rtd-" + p["id"] + "-" + src.name)
                    volumes.append(vol)
                    if src == iso:
                        iso = vol.path()
                    else:
                        seed = vol.path()
            report("Installing · follow progress in the console")
            args = command(p, iso, seed, pw)
            # Newer Linux releases may not have an entry in the target OS database.
            if p["distribution"] in (
                "fedora",
                "sles",
                "opensuse",
                "kali",
                "rhel",
                "zorin",
            ):
                pos = args.index("--osinfo") + 1
                if args[pos] not in osinfo.replace(",", " ").split():
                    args[pos] = "detect=on,require=off"
            run(args, timeout=21600, env=env)
        except Exception:
            discard_unattached(conn, p["name"], volumes)
            raise
        dom = conn.lookupByName(p["name"])
        if p.get("install_mode") == "manual":
            if p.get("description"):
                dom.setMetadata(
                    libvirt.VIR_DOMAIN_METADATA_DESCRIPTION,
                    p["description"],
                    None,
                    None,
                    libvirt.VIR_DOMAIN_AFFECT_CONFIG,
                )
            return
        if not dom.isActive():
            dom.create()
        report("Removing installer media")
        for flags in (libvirt.VIR_DOMAIN_AFFECT_CONFIG, libvirt.VIR_DOMAIN_AFFECT_LIVE):
            xml = dom.XMLDesc(
                libvirt.VIR_DOMAIN_XML_INACTIVE
                if flags == libvirt.VIR_DOMAIN_AFFECT_CONFIG
                else 0
            )
            for disk in ET.fromstring(xml).findall("./devices/disk[@device='cdrom']"):
                src = disk.find("source")
                if src is not None and src.get("file") in (str(seed), str(iso)):
                    disk.remove(src)
                    dom.updateDeviceFlags(ET.tostring(disk, encoding="unicode"), flags)
        for vol in volumes:
            vol.delete(0)
        if p.get("description"):
            dom.setMetadata(
                libvirt.VIR_DOMAIN_METADATA_DESCRIPTION,
                p["description"],
                None,
                None,
                libvirt.VIR_DOMAIN_AFFECT_CONFIG,
            )
    verify(dom, p, report)
    if p.get("template_role", "none") != "none":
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
        dom.setMetadata(
            libvirt.VIR_DOMAIN_METADATA_TITLE,
            f"RTD:{p['template_role']}:{p['distribution']}:ready",
            None,
            None,
            libvirt.VIR_DOMAIN_AFFECT_CONFIG,
        )


def state_root():
    root = (
        Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "rtd-vw"
    )
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    return root


def worker(p):
    os.umask(0o077)
    root = state_root()
    log = root / (p["id"] + ".jsonl")

    control = root / (p["id"] + ".control")

    def write_event(message, state):
        with log.open("a") as f:
            f.write(json.dumps([time.time(), state, message]) + "\n")

    def report(message, state="running"):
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
        elif p.get("personalize"):
            personalize(p, report)
        elif p.get("download"):
            report(str(acquire(p, root / "iso", report)), "completed")
        else:
            deploy(p, root, report)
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
    except DownloadCancelled:
        write_event("Download cancelled", "cancelled")
    except Exception as exc:
        write_event(
            "Operation timed out"
            if isinstance(exc, subprocess.TimeoutExpired)
            else str(exc)[:500],
            "failed",
        )
    finally:
        control.unlink(missing_ok=True)


def personalize(p, report):
    """First boot a *new* systemd clone with all network links disabled."""
    import uuid

    conn = libvirt.open(p["uri"])
    d = conn.lookupByUUIDString(p["uuid"])
    if d.name() != p["name"] or d.isActive():
        raise ValueError("Expected stopped clone")
    xml = d.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE)
    root = ET.fromstring(xml)
    if root.findall("./devices/hostdev"):
        raise ValueError("Cannot isolate passthrough devices")
    for nic in root.findall("./devices/interface"):
        link = nic.find("link")
        if link is None:
            link = ET.SubElement(nic, "link")
        link.set("state", "down")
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
