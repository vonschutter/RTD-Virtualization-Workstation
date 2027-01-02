#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  rtd.py // Linux
#:: Author(s):    RTD team
#:: Version:      0.4.0
#::
#:: Purpose:      Read-only interoperability with RTD-Setup metadata v1.
#:: Value:        List existing RTD templates without changing their metadata.
#:: Usage:        Use through the installed rtd-vw command as a regular user.
#:: Examples:     rtd-vw host list
#:: Dependencies: Python 3.11+ and the Workstation runtime declared in pyproject.toml.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

"""Read-only interoperability with RTD-Setup metadata v1."""

import json
import subprocess

from . import transport

READ = """
from pathlib import Path
import os,json
root=Path(os.environ.get('RTD_VM_TEMPLATE_METADATA_DIR','/var/lib/rtd/libvirt/vm-templates'))
out={}
for path in root.glob('*.json'):
    try:
        if path.is_symlink() or path.stat().st_size>65536:continue
        row=json.loads(path.read_text())
        if row.get('schema')!='rtd.vm-template.defaults.v1':continue
        out[row['vm_name']]={k:row.get(k) for k in ('role','os_family','ready_to_clone','automation_status','support_level','notes')}
    except (OSError,ValueError,TypeError,KeyError,AttributeError):continue
# Piggyback on the existing metadata request; do not launch another SSH probe.
cpu={}
try:
    records=Path('/proc/cpuinfo').read_text().split('\\n\\n')
    common=None
    for record in records:
        fields={k.strip():v.strip() for k,v in (line.split(':',1) for line in record.splitlines() if ':' in line)}
        if not fields: continue
        if fields.get('model name'): cpu.setdefault('brand',fields['model name'])
        flags=set(fields.get('flags',fields.get('Features','')).split())
        if flags: common=flags if common is None else common & flags
    if common: cpu['flags']=sorted(common)
except (OSError,ValueError): pass
print(json.dumps([out,cpu]))
"""


def snapshot(uri):
    """Read an RTD metadata snapshot without modifying it."""
    result = subprocess.run(
        transport.python(uri, READ),
        text=True,
        capture_output=True,
        timeout=30,
        check=True,
    )
    return json.loads(result.stdout)


def templates(uri):
    """Enumerate templates found in the metadata directory."""
    return snapshot(uri)[0]
