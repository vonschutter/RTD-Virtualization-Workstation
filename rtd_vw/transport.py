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
    remote = address(uri)
    return "qemu://" + remote.path if remote else uri


def connect_uri(uri):
    return (
        uri + "?command=" + quote(SSH, safe="") + "&no_tty=1" if address(uri) else uri
    )


def connect(uri):
    return libvirt.open(connect_uri(uri))


def ssh(uri):
    u = address(uri)
    destination = u.netloc.rsplit(":", 1)[0] if u.port else u.netloc
    return [
        SSH,
        *(["-p", str(u.port)] if u.port else []),
        destination.replace("[", "").replace("]", ""),
    ]


def python(uri, code, *args):
    if address(uri):
        return ssh(uri) + [shlex.join(["python3", "-c", code, *args])]
    return [sys.executable, "-c", code, *args]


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
scope['worker'](plan)
"""


def launch(uri, plan):
    plan["uri"] = target_uri(uri)
    result = subprocess.run(
        python(uri, BOOTSTRAP),
        input=json.dumps([Path(target.__file__).read_text(), plan]),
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


def events(uri, job):
    if not re.fullmatch("[a-f0-9]{32}", job):
        raise ValueError("Invalid task")
    code = "from pathlib import Path;import sys,os;p=Path(os.environ.get('XDG_STATE_HOME',Path.home()/'.local/state'))/'rtd-vw'/(sys.argv[1]+'.jsonl');print(p.read_text() if p.exists() else '')"
    result = subprocess.run(
        python(uri, code, job), capture_output=True, timeout=20, check=True
    )
    return [json.loads(line) for line in result.stdout.splitlines() if line]


def target_call(uri, operation, *args):
    """Run the same target helpers over verified SSH or local stdin."""
    code = """
import json,sys
source,uri,operation,args=json.load(sys.stdin)
scope={'__name__':'rtd_target'}
exec(compile(source,'<rtd-target>','exec'),scope)
try:
    print(json.dumps(scope[operation](uri,*args)))
except Exception as exc:
    sys.exit(str(exc))
"""
    if operation not in {"media_inventory", "media_digest", "home_pool"}:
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
    if address(uri):
        return ""
    from . import store

    return store.local_paths()["iso"]


def media(uri):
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
        if hashlib.file_digest(f,"sha256").hexdigest()!=sys.argv[2]:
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
    if not re.fullmatch("[a-f0-9]{32}", job) or operation not in (
        "pause",
        "resume",
        "cancel",
    ):
        raise ValueError("Invalid download control")
    code = """
from pathlib import Path
import sys,os
root=Path(os.environ.get("XDG_STATE_HOME",Path.home()/".local/state"))/"rtd-vw"
path=root/(sys.argv[1]+'.control')
path.write_text(sys.argv[2])
"""
    subprocess.run(
        python(uri, code, job, operation), check=True, timeout=20, capture_output=True
    )
