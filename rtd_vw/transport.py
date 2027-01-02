#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  transport.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      Send target jobs through verified SSH or local stdin without exposing arguments.
#:: Value:        Use one job format for local and remote hosts.
#:: Usage:        Use through the installed rtd-vw command as a regular user.
#:: Examples:     rtd-vw host list
#:: Dependencies: Python 3.11+ and the Workstation runtime declared in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""Send target jobs through verified SSH or local stdin without exposing arguments."""

import hashlib
import ipaddress
import json
import re
import shlex
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote, urlsplit

import libvirt

from . import target

SSH = str(Path(__file__).with_name("ssh-strict").resolve())


def ssh_uri(host, user, port, scope):
    """Build a strict SSH endpoint from separate, editable connection fields."""
    host, user, port = host.strip(), user.strip(), port.strip()
    if ":" in host:
        try:
            host = (
                f"[{ipaddress.IPv6Address(host.removeprefix('[').removesuffix(']'))}]"
            )
        except ValueError as exc:
            raise ValueError("Enter a hostname or IP address without a port.") from exc
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]*|\[[0-9a-f:]+\]", host):
        raise ValueError("Enter a hostname, IP address or SSH alias.")
    if user and not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", user):
        raise ValueError("Enter an SSH username without a password or @host.")
    if port and (not re.fullmatch("[0-9]{1,5}", port) or not 1 <= int(port) <= 65535):
        raise ValueError("SSH port must be between 1 and 65535, or blank.")
    uri = (
        "qemu+ssh://"
        + (user + "@" if user else "")
        + host
        + (":" + port if port else "")
        + "/"
        + scope
    )
    address(uri)
    return uri


def address(uri):
    """Extract the host endpoint from a connection URI."""
    if uri in ("qemu:///system", "qemu:///session"):
        return None
    if not re.fullmatch(
        r"qemu\+ssh://(?:[a-zA-Z0-9_][a-zA-Z0-9_.-]*@)?(?:[a-zA-Z0-9][a-zA-Z0-9.-]*|\[[0-9a-fA-F:]+\])(?::[0-9]{1,5})?/(?:session|system)",
        uri,
    ):
        raise ValueError(
            "Expected qemu:///system, qemu:///session or qemu+ssh://user@host:port/system"
        )
    u = urlsplit(uri)
    if u.port == 0:
        raise ValueError("Invalid port")
    return u


def target_uri(uri):
    """Build the URI understood by the target worker."""
    remote = address(uri)
    return "qemu://" + remote.path if remote else uri


def connect_uri(uri):
    """Choose the libvirt connection URI for this host."""
    return (
        uri + "?command=" + quote(SSH, safe="") + "&no_tty=1" if address(uri) else uri
    )


def connect(uri):
    """Open the selected libvirt connection."""
    return libvirt.open(connect_uri(uri))


def ssh(uri):
    """Build the verified SSH argument vector."""
    u = address(uri)
    destination = u.netloc.rsplit(":", 1)[0] if u.port else u.netloc
    return [
        SSH,
        *(["-p", str(u.port)] if u.port else []),
        destination.replace("[", "").replace("]", ""),
    ]


def guest_ssh(uri, uid, host, user="", port="", jump=False):
    """Interactive guest login, separate from unattended hypervisor credentials."""
    guest = address(ssh_uri(host, user, port, "system"))
    remote = address(uri)
    argv = [
        "ssh",
        "-S",
        "none",
        "-o",
        "StrictHostKeyChecking=ask",
        "-o",
        "ForwardAgent=no",
        "-o",
        "ForwardX11=no",
        "-o",
        "ClearAllForwardings=yes",
        "-o",
        "ConnectTimeout=12",
        "-o",
        "ServerAliveInterval=15",
        "-o",
        "ServerAliveCountMax=3",
    ]
    if jump:
        if not remote:
            raise ValueError("A jump connection requires an SSH virtualization host.")
        # Separate guest keys even when several hosts use the same private subnet.
        identity = hashlib.sha256(f"{uri}/{uid}".encode()).hexdigest()[:24]
        argv.extend(["-J", remote.netloc, "-o", "HostKeyAlias=rtd-guest-" + identity])
    if guest.username:
        argv.extend(["-l", guest.username])
    if guest.port:
        argv.extend(["-p", str(guest.port)])
    return [*argv, "--", guest.hostname]


def python(uri, code, *args):
    """Run Python on the selected target."""
    if address(uri):
        # Isolated mode works on pre-3.11 hosts (e.g. Leap 15.6). It excludes
        # the working directory, PYTHONPATH and user site from SSH helpers.
        return ssh(uri) + [shlex.join(["python3", "-I", "-c", code, *args])]
    return [sys.executable, "-P", "-c", code, *args]


# One short-lived helper per route, not one SSH connection per service. The
# guest receives a TCP handshake only. No login, banner or protocol data.
CHECK_GUEST_PORTS = """
import json, socket, sys
from concurrent.futures import ThreadPoolExecutor

timeout, endpoints = json.load(sys.stdin)
def reachable(item):
    key, (host, port) = item
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return key
    except OSError:
        return None

with ThreadPoolExecutor(max_workers=2) as pool:
    print(json.dumps([key for key in pool.map(reachable, endpoints.items()) if key]))
"""


def check_guest_ports(uri, endpoints, *, quick=False):
    """Check SSH/RDP for a selected VM. Bound DNS and SSH setup as well as TCP."""
    if not endpoints or not endpoints.keys() <= {"ssh", "rdp"}:
        raise ValueError("Expected guest SSH or RDP settings")
    remote = address(uri)
    result = subprocess.run(
        python(uri, CHECK_GUEST_PORTS),
        input=json.dumps([1 if quick else 3, endpoints]).encode(),
        capture_output=True,
        check=True,
        timeout=(4 if remote else 2) if quick else (16 if remote else 5),
    )
    return endpoints.keys() & set(json.loads(result.stdout))


# Fork on the target only after receiving the complete request. Close all SSH
# descriptors so a disconnected client cannot kill the installer via SIGPIPE.
BOOTSTRAP = """
import sys,json,os,tempfile
source,plan=json.load(sys.stdin)
scope={'__name__':'rtd_target'}
exec(compile(source,'<rtd-target>','exec'),scope)
# Verify that the detached child will be able to publish task events.
os.umask(0o077)
try:
    with tempfile.TemporaryFile(dir=scope['state_root']()):
        pass
except OSError:
    os._exit(77)
if os.fork():os._exit(0)
os.setsid()
with open(os.devnull,'r+') as null:
    for fd in range(3):os.dup2(null.fileno(),fd)
scope['worker'](plan, scope.get('clone_job'))
"""


def launch(uri, plan):
    """Launch a detached job from the validated plan."""
    plan["uri"] = target_uri(uri)
    source = Path(target.__file__).read_text()
    if plan.get("clone"):
        source += "\n" + Path(__file__).with_name("cloning.py").read_text()
    result = subprocess.run(
        python(uri, BOOTSTRAP),
        input=json.dumps([source, plan]),
        text=True,
        capture_output=True,
        timeout=40,
    )
    if result.returncode == 77:
        raise PermissionError(
            "Cannot write task history on the target. Check free space and the account’s XDG_STATE_HOME/rtd-vw (default ~/.local/state/rtd-vw)."
        )
    if result.returncode == 255 and address(uri):
        if "Permission denied" in result.stderr:
            raise PermissionError(
                "SSH authentication failed. Verify the host login and load its key in the SSH agent."
            )
        if "Host key verification failed" in result.stderr:
            raise PermissionError(
                "SSH host key verification failed. Verify the host fingerprint before reconnecting."
            )
    if result.returncode:
        raise RuntimeError(
            "Worker unavailable: check SSH, Python 3.11+ and libvirt on target"
        )


def read_journals(requests):
    """Self-contained: shipped unchanged to the target, no RTD import required."""
    import fcntl
    import json
    import os
    from pathlib import Path
    import time

    root = (
        Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "rtd-vw"
    )
    results = {}

    for job, offset in requests.items():
        path = root / (job + ".jsonl")
        try:
            with path.open("rb") as stream:
                stat = os.fstat(stream.fileno())
                start = 0 if offset > stat.st_size else offset
                stream.seek(start)
                # Only consume complete lines. Limit catch-up work per poll.
                raw = stream.read(256 * 1024)
                raw = raw[: raw.rfind(b"\n") + 1]
                events = [json.loads(line) for line in raw.splitlines() if line]
                active = True
                try:
                    fcntl.flock(stream, fcntl.LOCK_SH | fcntl.LOCK_NB)
                    active = False
                except BlockingIOError:
                    pass
                results[job] = [
                    start,
                    start + len(raw),
                    events,
                    active,
                    time.time() - stat.st_mtime,
                ]
        except FileNotFoundError:
            results[job] = None
        except (ValueError, OSError):
            results[job] = "unreadable"

    return results


def event_batch(uri, requests):
    """Fetch journal entries for several tasks together."""
    import inspect

    for job, offset in requests.items():
        if (
            not re.fullmatch("[a-f0-9]{32}", job)
            or not isinstance(offset, int)
            or offset < 0
        ):
            raise ValueError("Invalid task cursor")

    if not address(uri):
        return read_journals(requests)
    code = (
        inspect.getsource(read_journals)
        + "\nimport sys,json;print(json.dumps(read_journals(json.load(sys.stdin))))"
    )
    result = subprocess.run(
        python(uri, code),
        input=json.dumps(requests),
        text=True,
        capture_output=True,
        timeout=20,
        check=True,
    )
    return json.loads(result.stdout)


def events(uri, job):
    """Read a complete journal for explicit callers; desktop polling uses cursors."""
    entries = []
    offset = 0

    while True:
        batch = event_batch(uri, {job: offset})[job]
        if batch is None:
            return entries
        if batch == "unreadable":
            raise ValueError("Unreadable target journal")
        _, end, lines, _, _ = batch
        entries.extend(lines)
        if end <= offset or not lines:
            return entries
        offset = end


def target_call(uri, operation, *args):
    """Run the same target helpers over verified SSH or local stdin."""
    code = """
import json,sys
source,uri,operation,args=json.load(sys.stdin)
scope={'__name__':'rtd_target'}
try:
    exec(compile(source,'<rtd-target>','exec'),scope)
except SyntaxError:
    sys.exit("Host Python %d.%d cannot load the RTD helper. Check the target Python version." % sys.version_info[:2])
except ImportError as exc:
    sys.exit("Missing host Python dependency: " + str(exc))
try:
    print(json.dumps(scope[operation](uri,*args)))
except Exception as exc:
    sys.exit(str(exc))
"""
    if operation not in {
        "media_inventory",
        "media_digest",
        "live_media",
        "change_media",
        "home_pool",
        "staged_media",
    }:
        raise ValueError("Unknown target operation")
    result = subprocess.run(
        python(uri, code),
        input=json.dumps(
            [Path(target.__file__).read_text(), target_uri(uri), operation, args]
        ),
        capture_output=True,
        text=True,
        timeout=600,
    )
    if result.returncode:
        raise ValueError(result.stderr.strip()[-450:] or "Target unavailable")
    return json.loads(result.stdout)


def media_directory(uri):
    """Resolve the target installation media directory."""
    if address(uri):
        return ""
    from . import store

    return store.local_paths()["iso"]


def media(uri):
    """Read the available host images."""
    return target_call(uri, "media_inventory", media_directory(uri))


def add_media(uri, source):
    """Stream a local ISO to the selected host without overwriting existing files."""
    path = Path(source)
    if (
        path.suffix.lower() != ".iso"
        or not path.is_file()
        or path.is_symlink()
        or not path.stat().st_size
    ):
        raise ValueError("Choose a nonempty ISO file")
    code = """
import hashlib,os,sys,tempfile,shutil
from pathlib import Path
directory = Path(sys.argv[3]) if sys.argv[3] else Path.home() / "Virtual-DVDs" / "Downloaded"
directory.mkdir(mode=0o700,parents=True,exist_ok=True)
dest = directory / Path(sys.argv[1]).name
if dest.exists(): sys.exit("An ISO with this name already exists.")
with tempfile.TemporaryDirectory(dir=directory) as tmp:
    path=Path(tmp)/"media"
    with path.open("wb") as out:
        shutil.copyfileobj(sys.stdin.buffer,out,1024**2)
    with path.open("rb") as f:
        digest=hashlib.sha256()
        for chunk in iter(lambda: f.read(1024**2), b""):
            digest.update(chunk)
        if digest.hexdigest()!=sys.argv[2]:
            sys.exit("ISO transfer checksum mismatch")
    path.chmod(0o600)
    os.link(path,dest)
print(dest)
"""
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
        stream.seek(0)
        result = subprocess.run(
            python(uri, code, path.name, digest, media_directory(uri)),
            stdin=stream,
            capture_output=True,
            timeout=21600,
        )
    if result.returncode:
        raise ValueError(
            result.stderr.decode(errors="replace").strip()[-450:]
            or "ISO transfer failed"
        )
    return result.stdout.decode().strip()


def control(uri, job, operation):
    """Send a control request to the selected job."""
    if not re.fullmatch("[a-f0-9]{32}", job) or operation not in (
        "pause",
        "resume",
        "cancel",
    ):
        raise ValueError("Invalid task control")
    code = """
from pathlib import Path
import sys,os,tempfile
root=Path(os.environ.get("XDG_STATE_HOME",Path.home()/".local/state"))/"rtd-vw"
path=root/(sys.argv[1]+'.control')
with tempfile.TemporaryDirectory(dir=root) as tmp:
    request=Path(tmp)/"operation"
    request.write_text(sys.argv[2])
    request.replace(path)
"""
    subprocess.run(
        python(uri, code, job, operation), check=True, timeout=20, capture_output=True
    )
