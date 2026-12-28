# Profile v1

YAML mapping, strict typed fields, no plaintext password. Host aliases refer to workstation inventory. File paths for installation media are interpreted on that host. Keyring references resolve on the desktop only. Review automation before each deployment.

See [Ubuntu example](../examples/ubuntu-dev.yaml), [Debian override](../examples/debian-lab.yaml) and [machine-readable field schema](../profile.schema.json). The authoritative model and cross-field checks are in [profile.py](../rtd_vw/profile.py). This first version uses flat hardware fields, not the illustrative nested document from the brief. Unknown fields fail closed.

|Fields|Meaning|
|---|---|
|schema_version, name, password_ref|Required: integer 1 and DNS host label for regular VMs (the Template prefix is reserved). Optional password reference defaults to keyring://rtd/guest; ignored for manual boot. Keyring service rtd-vw, account NAME. The alternative rtd://build-defaults resolves the local RTD credential at submission, never the literal hash.|
|preset|Optional RTD recipe ID, e.g. ubuntu-lamp or fedora-kde. List via `rtd-vw profile presets --json`. Use a matching distribution and role, or none for an ordinary VM. Interactive boot cannot use a recipe.|
|full_name, user_group|Display name and Linux group. sudo and wheel map to the appropriate distro group.|
|rtd_tools|Linux automatic builds: off (default for existing YAML), auto (match preset), headless, desktop or vdi. New Linux presets selected in the wizard request auto. Use off for manual, Windows or custom answer files. Desktop and VDI tools on a graphical build enable [one automatic login](HELP.md#finish-setting-up-a-linux-desktop) for the configured username and one privileged launch of the software chooser; headless and off do not.|
|disk_layout|Guest partitioning: default preserves the native installer strategy. Use lvm on Ubuntu, Debian, Kali, Fedora or RHEL; home for separate /home on Debian or Kali; plain for standard partitions on Fedora or RHEL. SUSE, Zorin and Windows use default. This is separate from the disk image size, format and bus.|
|template_role|none (regular VM), server or vdi. Template names are normalized to Template_OS_Server or Template_OS_VDI plus an optional suffix, at most 63 characters. Built-in answers use a DNS-safe hostname. Templates cannot autostart. The domain name and display title match. Private disks use the domain name plus the format extension, with numbered suffixes starting at `-2` for extra disks. See [server example](../examples/server-template.yaml).|
|install_mode|auto (default) or manual. [Interactive boot](../examples/interactive.yaml) excludes post-install jobs and baseline snapshots.|
|ssh_keys|List of OpenSSH public keys for built-in Linux installations. Never supply private keys.|
|devices|Additional hardware list: each entry has kind and optionally a string value. disk requires GiB as a string, network/bridge require a name. user, sound, rng, watchdog and controller have no value.|
|host, description, autostart|Inventory alias (default local), optional domain description, libvirt autostart.|
|distribution, version, media, sha256|Quote the release string. Use official for the signed Ubuntu/Debian catalog, pinned vendor build or current Fedora/openSUSE HTTPS checksum, otherwise an absolute target .iso path or HTTPS .iso URL plus a trusted 64-digit SHA-256. No embedded URL credentials.|
|sockets, cores, threads, memory_mib|Sockets × cores per socket × threads per core gives the total allocation, at most 512 vCPUs and subject to the target machine limit.|
|cpu, cpu_model|Use `host-passthrough` (default), `host-model`, `maximum` or `custom`. Only `cpu: custom` requires a nonempty `cpu_model`, e.g. `cpu_model: Haswell-v4` if listed by `rtd-vw host cpu --host lab`. Omit the model for other modes. The target checks usability before preparing media; no model fallback.|
|pool, disk_gib, format, bus|Primary managed disk. The wizard resolves host-specific VM/template storage defaults to an explicit pool name. QCOW2 for internal snapshots.|
|network_type, network, nic|network = libvirt network, bridge = host bridge, user = unprivileged user networking (source ignored).|
|monitors|Integer 1–4, default 1. More than one requires SPICE and configures Virtio video outputs.|
|firmware, tpm, display|bios, uefi or secure; optional emulator TPM; spice or vnc through libvirt graphics sockets.|
|username, timezone, locale, keyboard, packages|Non-root user, IANA zone, installer locale, keyboard layout, array of package names. Package names apply to Linux; Windows locale and time zone support depends on media and mappings.|
|post_install, baseline_snapshot|Ordered guest jobs; optional snapshot named baseline after all jobs pass.|

Sizes expand to numeric hardware values. Desktop preferences, one-off answers and inline commands are not embedded in YAML.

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
