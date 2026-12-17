# Profile v1

YAML mapping, strict typed fields, no plaintext password. Host aliases refer to workstation inventory. File paths for installation media are interpreted on that host. Keyring references resolve on the desktop only. Review automation before each deployment.

See [Ubuntu example](examples/ubuntu-dev.yaml), [Debian override](examples/debian-lab.yaml) and [machine-readable field schema](profile.schema.json). The authoritative model and cross-field checks are in [profile.py](rtd_vw/profile.py). This first version uses flat hardware fields, not the illustrative nested document from the brief. Unknown fields fail closed.

|Fields|Meaning|
|---|---|
|schema_version, name, password_ref|Required: integer 1, DNS host label (also guest hostname), keyring://rtd/NAME. Keyring service rtd-vw, account NAME.|
|host, description, autostart|Inventory alias (default local), optional domain description, libvirt autostart.|
|distribution, version, media, sha256|Quote the release string. Use official for the signed catalog, otherwise an absolute target .iso path or HTTPS .iso URL plus a trusted 64-digit SHA-256. No embedded URL credentials.|
|sockets, cores, threads, cpu, memory_mib|Topology multiplies to vCPU count; host-passthrough by default.|
|pool, disk_gib, format, bus|One new managed disk. QCOW2 for internal snapshots.|
|network_type, network, nic|network = libvirt network, bridge = host bridge, user = unprivileged user networking (source ignored).|
|monitors|Integer 1–4, default 1. More than one requires SPICE and configures Virtio video outputs.|
|firmware, tpm, display|bios, uefi or secure; optional emulator TPM; spice or vnc through libvirt graphics sockets.|
|username, timezone, locale, keyboard, packages|Non-root user, IANA zone, installer locale, keyboard layout, array of package names. Explicit localization/packages for Ubuntu, Debian and Fedora.|
|post_install, baseline_snapshot|Ordered guest jobs; optional snapshot named baseline after all jobs pass.|

A child may specify `extends: base.yaml` in the same directory. Parent files must independently validate. The child replaces whole fields including arrays. Cycles, parent symlinks and path traversal are rejected. Saving via the GUI flattens inheritance.

```yaml
post_install:
  - name: configure
    type: bash
    source: library://scripts/configure.sh
    timeout_seconds: 900
    retries: 1
  - name: converge
    type: ansible-pull
    source: https://github.com/vonschutter/RTD-Ansible.git
```

Import the referenced scripts separately; exporting a profile does not copy them. Bash, Python and PowerShell entries reference UTF-8 library files up to 24 KiB. Ansible Pull uses an HTTPS repository and the default playbook. Trust applies to the repository contents at execution time. Keep secrets out of descriptions, scripts, notes and XML. A timeout does not guarantee termination of a guest process. Inspect before re-running non-idempotent steps.
