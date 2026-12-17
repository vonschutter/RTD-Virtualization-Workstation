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
print(json.dumps(out))
"""


def templates(uri):
    result = subprocess.run(
        transport.python(uri, READ),
        text=True,
        capture_output=True,
        timeout=30,
        check=True,
    )
    return json.loads(result.stdout)
