# RTD Virtualization Workstation

Experimental native Linux manager for local and SSH-connected KVM/QEMU. The GTK desktop and `rtd-vw` CLI share service code, profiles, inventory and task history. No RTD-Setup installation, web service or privileged GUI is required.

**Use disposable guests.** This is not a production release. See [verified paths](TESTING.md), [OS matrix](SUPPORTED_OPERATING_SYSTEMS.md) and [remaining work](IMPLEMENTATION_PLAN.md).

[Overview](docs/desktop.png) · [Machine workspace](docs/machine.png) · [Setup assistant](docs/new-machine.png) — screenshots use a sample inventory.

## Start

From the project directory, run the Bash launcher as your regular desktop user:

```bash
./rtd-workstation
```

The launcher also works by absolute path or symlink. It uses the project virtual environment when present, otherwise the system Python 3.11+. The GTK, libvirt and Python dependencies listed in [the packaging script](packaging/build-deb.sh) must be installed. Unlock your system keyring before creating a guest.

On Ubuntu 26.04, you can instead install the Debian package from [dist](dist/) and launch **RTD Virtualization Workstation** from the application menu or run `rtd-workstation` in a terminal.

A target needs KVM, a running libvirt QEMU driver, permissions to manage domains and storage, an active directory pool, a reachable network, Python 3.11+, python3-libvirt, virt-install, osinfo-db, xorriso, cpio, GnuPG and gpgv. Official Ubuntu downloads require the Ubuntu archive keyring. For Secure Boot/TPM install suitable OVMF firmware and swtpm. Remote access uses the desktop OpenSSH agent or an SSH config alias; verify and provision known_hosts first. No password prompts or unattended key acceptance. For SSH hosts the same user must be able to run the target tools noninteractively.

## First deployment

1. Select **Local Computer** for the system daemon, or **Add Host** for an SSH host or URI override (such as `qemu:///session`). Check **Storage pools** and **Networks** on the host page.
2. Select **New Virtual Machine** (Ctrl+N). Choose Ubuntu Server 24.04 or Debian 13, check the suggested name, and leave the verified download enabled.
3. In **Resources**, check memory, processors, disk, pool and network. Session connections default to user networking. In **Account & Setup**, select a saved password or choose **Set Password**. Only its name is saved in the profile.
4. Review the settings and choose **Create Virtual Machine**. Review any guest administrator scripts before trusting them. **Machine Actions → Run Scripts Again** repeats a profile’s steps on an existing guest without reinstalling.
5. Open **Activity** (F8) for progress and logs. Select a machine, then **Open Console**. Reconnect the display after a reboot if needed. Ctrl+Alt releases guest input. F9 toggles the sidebar, F11 toggles full screen, and Ctrl+W closes a tab without stopping its guest. After an unconfirmed submission, check the task and host before retrying.
6. For a full clone shut down the source, then select **Clone**. Choose isolated Linux guest-agent customization for a compatible systemd guest. Unchanged clones retain in-guest identity. Never bring duplicate identities onto a production network.

**Storage:** profiles, guest script library, notes and SQLite history are under `$XDG_DATA_HOME/rtd-vw` (default `~/.local/share/rtd-vw`). Target cache and job events use `$XDG_STATE_HOME/rtd-vw` (default `~/.local/state/rtd-vw`). Target ISO paths are not desktop paths. Allow room for the original ISO, system-pool staging copy, VM disks and snapshots.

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
