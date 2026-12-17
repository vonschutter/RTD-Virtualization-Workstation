# RTD Virtualization Workstation

Experimental native Linux manager for local and SSH-connected KVM/QEMU. The GTK desktop and `rtd-vw` CLI share service code, profiles, inventory and task history. No RTD-Setup installation, web service or privileged GUI is required.

**Use disposable guests.** This is not a production release. See [verified paths](TESTING.md), [OS matrix](SUPPORTED_OPERATING_SYSTEMS.md) and [remaining work](IMPLEMENTATION_PLAN.md).

[Overview](docs/desktop.png) · [Machine workspace](docs/machine.png) · [Setup assistant](docs/new-machine.png) — screenshots use a sample inventory.

## Install for GNOME or KDE

On x86-64 Debian/Ubuntu, Fedora or openSUSE/SUSE, choose **one** of these commands. Only run a downloaded script if you trust its source.

**With curl:**

```bash
curl -fsSL https://raw.githubusercontent.com/vonschutter/RTD-Virtualization-Workstation/master/install.sh | bash
```

**With wget:**

```bash
wget -qO- https://raw.githubusercontent.com/vonschutter/RTD-Virtualization-Workstation/master/install.sh | bash
```

Both commands work without an existing checkout. The script uses sudo when needed, installs Git and CA certificates if Git is missing, shallow-clones the master branch into a private temporary directory, runs the installer, then removes the checkout on success or failure. You can also download the script, inspect it and run `bash install.sh`.

**From an existing checkout** (uses your local files without cloning):

```bash
sudo ./install.sh
```

The [installer](install.sh) detects the distribution and installs [prerequisites](packaging/prerequisites.sh) using APT, DNF or Zypper. This includes the desktop bindings, QEMU/libvirt, media and cloning tools, SPICE, UEFI and software TPM support. It needs accessible package repositories and a distribution providing Python 3.11+, PyGObject 3.42+ and libvirt 9+. Derivatives need equivalent packages in their enabled repositories. If the distribution’s Python libraries are too old, the installer uses PyPI wheels in a private virtual environment with access to the system GTK bindings.

Run `./install.sh --check` without sudo for a read-only runtime check. The installer does not change group membership, start services, configure storage or provision remote hosts. Local KVM requires hardware virtualization, access to the libvirt service and a configured pool and network. A nonempty `DESTDIR` stages files only and skips host changes.

Search for **RTD Virtualization Workstation** in the application menu. Launch it as your regular user, not with sudo. The installer copies the project to `/opt/rtd-virtualization-workstation` and registers `/usr/local/share/applications/rtd-vw.desktop` for all users. It skips Git metadata, virtual environments, caches and builds. Run the same command after updating the checkout to refresh the installation. User settings and VMs are not copied or changed.

## Start without installing

From the project directory, run the Bash launcher as your regular desktop user:

```bash
./rtd-workstation
```

The launcher checks the selected Python interpreter, GTK and console bindings before opening the desktop. It never installs packages at startup. CLI commands skip this check. Use `./install.sh --check` for the full local virtualization toolchain.

The launcher also works by absolute path or symlink. It uses the project virtual environment when present, otherwise the system Python 3.11+. The GTK, libvirt and Python dependencies listed in [the packaging script](packaging/build-deb.sh) must be installed. Unlock your system keyring before creating a guest.

On Ubuntu 26.04, you can instead install the Debian package from [dist](dist/) and launch **RTD Virtualization Workstation** from the application menu or run `rtd-workstation` in a terminal.

A target needs KVM, a running libvirt QEMU driver, permissions to manage domains and storage, an active directory pool, a reachable network, Python 3.11+, python3-libvirt, virt-install, osinfo-db, xorriso, cpio, GnuPG and gpgv. Official Ubuntu downloads use the target’s Ubuntu archive keyring or the Ubuntu CD signing key installed by this script under `/opt/rtd-virtualization-workstation`. The latter is checked against fingerprint `843938DF228D22F7B3742BC0D94AA3F0EFE21092` and is not added to system trust. For Secure Boot/TPM install suitable OVMF firmware and swtpm. Remote access uses the desktop OpenSSH agent or an SSH config alias; verify and provision known_hosts first. No password prompts or unattended key acceptance. For SSH hosts the same user must be able to run the target tools noninteractively.

## First deployment

1. Select **Local Computer** for the system daemon, or **Add Host** for an SSH host or URI override (such as `qemu:///session`). Check **Storage pools** and **Networks** on the host page.
2. Select **New Virtual Machine** (Ctrl+N). Choose Ubuntu Server 24.04 or Debian 13, check the suggested name, and leave the verified download enabled.
3. In **Resources**, check memory, processors, disk, pool and network. Session connections default to user networking. In **Account & Setup**, select a saved password or choose **Set Password**. Only its name is saved in the profile.
4. Review the settings and choose **Create Virtual Machine**. Review any guest administrator scripts before trusting them. **Machine Actions → Run Scripts Again** repeats a profile’s steps on an existing guest without reinstalling.
5. Open **Activity** (F8) for progress and logs. Select a machine, then **Open Console**. Reconnect the display after a reboot if needed. Ctrl+Alt releases guest input. F9 toggles the sidebar, F11 toggles full screen, and Ctrl+W closes a tab without stopping its guest. After an unconfirmed submission, check the task and host before retrying.
6. For a full clone shut down the source, then select **Clone**. Choose isolated Linux guest-agent customization for a compatible systemd guest. Unchanged clones retain in-guest identity. Never bring duplicate identities onto a production network.

**Storage:** profiles, guest script library, notes and SQLite history are under `$XDG_DATA_HOME/rtd-vw` (default `~/.local/share/rtd-vw`). Target cache and job events use `$XDG_STATE_HOME/rtd-vw` (default `~/.local/state/rtd-vw`). Target ISO paths are not desktop paths. Allow room for the original ISO, system-pool staging copy, VM disks and snapshots.

## Console Options

Open a running machine’s **Console** and select **Console Options** below the display. Local and SSH connections use the same controls. No public graphics port is required.

![1797540654759](image/README/1797540654759.png)

- **Share Clipboard While Focused** is off by default. Enable it only for a trusted guest, then focus its display. Clipboard integration requires a graphical guest login with a running SPICE agent; a text-only server console is not a desktop clipboard.
- **USB Devices…** lets you select individual devices on the workstation. Unmount storage first. Deselect to return a device to the workstation. Reconnection releases redirected devices; select them again if needed.
- **Guest Audio** starts on. **Share Microphone** starts off. Changing either reconnects the display and releases USB devices. The guest needs a working sound driver and the workstation needs a GStreamer audio backend.
- **Show Monitor 2** and subsequent entries open separate windows you can move onto other screens. If necessary, enable those outputs in the guest’s display settings. Each console remembers open monitor windows across a reconnect.
- **Reconnect Automatically** retries dropped connections with increasing delays up to 30 seconds. **Reconnect** tries immediately. Closing the VM tab or disconnecting the host stops retries. VNC supports reconnect; the other options above require SPICE.

For **new machines**, choose **Resources → Advanced Hardware → Display → SPICE** and set **Monitors** (1–4). New SPICE guests get an agent channel, two USB redirection slots and SPICE audio. Ubuntu, Debian and Fedora setup requests the `spice-vdagent` package; a desktop session and compatible graphics drivers are still required.

For **existing SPICE machines**, shut down the guest and open **Settings → Graphics spice → SPICE Devices…**. Choose the additions and monitor count, review the draft, then apply. This does not install guest software. Install and start the SPICE guest agent in the guest (SPICE Guest Tools on Windows). Close and reopen an existing console tab after changing display hardware.

## CLI

Use the installed command or replace `rtd-vw` with `./rtd-workstation` from source.

```sh
rtd-vw host list --json
rtd-vw host add lab qemu+ssh://user@kvm.example.org:2222/system
rtd-vw host test --host lab
rtd-vw vm list --host lab
rtd-vw iso download ubuntu --version 24.04 --host lab
rtd-vw iso list --host lab
rtd-vw profile validate examples/ubuntu-dev.yaml
rtd-vw deploy --profile examples/ubuntu-dev.yaml
rtd-vw task list
rtd-vw task logs 1
rtd-vw vm snapshot ubuntu-dev-01 --name before-upgrade
rtd-vw vm shutdown ubuntu-dev-01
# Once stopped:
rtd-vw vm clone ubuntu-dev-01 --name ubuntu-dev-02 --guest-identity
```

The example targets **local**, not lab. Provision its keyring reference first. Add `--trust-scripts` only after review. Asynchronous submission returns a task ID, not installation success. Use `--json` for structured results. Exit codes: 0 success/accepted, 1 operation failed, 2 usage or validation error.

[Architecture](ARCHITECTURE.md) · [Requirements](REQUIREMENTS.md) · [RTD mapping](RTD_INTEGRATION.md) · [Configuration](CONFIGURATION_SCHEMA.md)
