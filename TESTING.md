# Verification

Use disposable domains and volumes only. Never run mutation tests on a real inventory. Use libvirt test driver for API tests and a private session daemon with isolated XDG directories for KVM. Record actual verification separately from planned coverage.

## Automated suite

With system Python dependencies and pytest available, run `python3 -m pytest -q`. GTK tests require a display and skip when unavailable. The suite uses temporary data directories and libvirt's test driver; it never creates production domains. It covers validation, inheritance, key handling, scripts, checksums, seed ISO generation, CLI service paths, detached workers, task journaling, GTK initialization and hardware editing. GTK may emit an upstream GLib deprecation warning.

## 0.2.0 desktop verification

The isolated GTK tests cover duplicate machine names on separate hosts, tab and sidebar targeting, replacement UUIDs, offline hosts, hardware editing, autostart control binding, setup defaults, field errors, draft retention and double submission. A simulated interrupted launch verifies task reconciliation without resubmitting. The Bash launcher test validates a relative profile from an unrelated working directory.

[Overview](docs/desktop.png), [machine](docs/machine.png) and [setup](docs/new-machine.png) use a synthetic inventory, not live guests. The display smoke harness exercised a 1024 × 560 window and 710 × 520 assistant with Adwaita light, dark and HighContrast (125% text). This is not a usability study. Orca announcements, guest input capture and live SPICE/VNC detach/reconnect on the redesigned shell remain manual checks.

## 0.1.0 real integration record · 2026-12-17

Ubuntu 26.04, Python 3.14, libvirt 12, virt-install 5.1, KVM. Fresh HOME and XDG directories, short runtime socket paths, a dedicated unprivileged libvirtd, qemu:///session, a new empty directory pool, disposable QCOW2 volumes, user-mode networking and a loopback-only SSH server with an ephemeral pinned host key and client key. No mutations to existing user VMs or RTD-Setup. All test domains were stopped and the private daemon, keys, images and volumes removed.

- Installed Ubuntu Server with no installer input. The first run exposed a reserved username; the default and validator were corrected. Verified QGA OS information, installer marker and cloud-init boot completion. Opened an actual embedded VNC console. Exercised pause, resume, graceful shutdown, snapshot, restore, deletion and a new managed volume. Defined an isolated network without activating a host bridge.
- Repeated deployment with signed catalog resolution and cached ISO, guest Bash check and internal baseline. Verified the script's output file. Tested SSH scripts-only rerun and event retrieval.
- Submitted Ubuntu through the GTK wizard to the loopback SSH session. The harness supplied a random disposable password at the keyring lookup boundary and accepted review dialogs. Closed the client during installation. Reconnected over SSH, viewed the live SPICE installer and later the installed login screen, confirmed script exit 0, output file and baseline snapshot. See [console capture](docs/remote-console.png) and [dashboard](docs/overview.png). A deliberately missing ISO tested failure reporting.
- Full clone of a stopped guest: separate QCOW2 path, UUID and MAC. Applied XML changes. Ran isolated guest-agent customization via SSH. Rebooted clone and source; compared hostnames, machine IDs and SSH public host key digests. All three differed.
- Debian 13 netinst: validated signed manifest and cached digest, injected Preseed, waited for reboot and QGA, then confirmed Debian 13, installer marker, configured account and active SSH service.

## Remaining verification

Do not extrapolate loopback SSH to a separate production server. System-daemon installation, real desktop keyring interaction, LDAP/polkit restrictions, Windows and SUSE media, Fedora DVD, Ansible Pull, offline sysprep, firmware/TPM, cancellation under real network failure, independent hosts, live migration and clean OS package installation have not been qualified. For new tests create a new unprivileged session with isolated HOME, XDG_RUNTIME_DIR, XDG_CONFIG_HOME, XDG_CACHE_HOME, XDG_DATA_HOME and XDG_STATE_HOME. Ensure the private socket exists and inventory is empty before creating a pool. Use fresh keys and passwords. Never point destructive tests at qemu:///system on a shared workstation.
