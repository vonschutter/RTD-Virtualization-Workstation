"""Send target jobs through verified SSH or local stdin without exposing arguments."""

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


def address(uri):
    if uri in ("qemu:///system", "qemu:///session"):
        return None
    if not re.fullmatch(
        r"qemu\+ssh://(?:[a-zA-Z0-9_][a-zA-Z0-9_.-]*@)?[a-zA-Z0-9][a-zA-Z0-9.-]*(?::[0-9]{1,5})?/(?:session|system)",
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
    return [SSH, *(["-p", str(u.port)] if u.port else []), u.netloc.split(":")[0]]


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


def media(uri):
    code = """
from pathlib import Path
import json,os,re
cache=Path(os.environ.get("XDG_STATE_HOME",Path.home()/".local/state"))/"rtd-vw/iso"
result=[]
for path in cache.glob("*.iso"):
    if not re.fullmatch("[a-f0-9]{64}",path.stem) or path.is_symlink() or not path.is_file():continue
    meta=path.with_suffix(".json")
    label=json.loads(meta.read_text()) if meta.is_file() else {}
    result.append(dict(path=str(path),sha256=path.stem,size=path.stat().st_size,distribution=label.get('distribution'),version=label.get('version'),edition=label.get('edition','')))
print(json.dumps(result))
"""
    return json.loads(
        subprocess.run(
            python(uri, code), check=True, timeout=20, capture_output=True
        ).stdout
    )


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
