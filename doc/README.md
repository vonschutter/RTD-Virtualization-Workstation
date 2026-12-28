# RTD Virtualization Workstation

Experimental native Linux manager for local and SSH-connected KVM/QEMU. The GTK desktop and `rtd-vw` CLI share service code, profiles, inventory and task history. No RTD-Setup installation, web service or privileged GUI is required.

**Use disposable guests.** This is not a production release. See [verified paths](TESTING.md), [OS matrix](SUPPORTED_OPERATING_SYSTEMS.md) and [remaining work](IMPLEMENTATION_PLAN.md).

[Overview](images/desktop.png) · [Machine workspace](images/machine.png) · [Setup assistant](images/new-machine.png) — screenshots use a sample inventory.

For development, see the [semantic index and code map](SEMANTIC_INDEX.md) to find implementation entry points by behavior.

## Workstation Help

Open **☰ → Help** or press **F1** outside a guest display or terminal. The [illustrated user guide](HELP.md) works offline and stays open alongside the workstation. Press **Ctrl+F** to search across topics, then select a result. Click a screenshot to inspect it at full size. **Escape** clears the search or closes the guide.

[Preview the Help window](images/help.png) · [Build your first lab](HELP.md#build-your-first-lab-from-start-to-finish) · [Deploy a template](HELP.md#deploy-a-template-or-clone) · [Restore a checkpoint](HELP.md#practise-a-snapshot-rollback) · [Troubleshooting](HELP.md#troubleshoot-common-problems)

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

Both commands install the **latest commit on `master`**. The standalone installer installs Git and CA certificates if needed, fetches the branch into a private temporary directory, checks out the fetched commit, prints its ID and runs that revision’s installer. It removes the temporary checkout on exit. Download a fresh copy if you saved an older installer that still defaults to a fixed revision.

For a reproducible source version, use a reviewed installer and pass a trusted full 40-character commit ID instead. The installer refuses a different commit. This does not authenticate the bootstrap script itself or pin operating system packages.

```bash
bash install.sh --revision FULL_COMMIT_ID
```

**From an existing checkout** (uses the files on disk without pulling or cloning; `bash install.sh --development` explicitly fetches the latest `master` instead):

```bash
sudo ./install.sh
```

The [installer](../install.sh) detects the distribution and installs [prerequisites](../packaging/prerequisites.sh) using APT, DNF or Zypper. This includes the desktop bindings, QEMU/libvirt, media and cloning tools, SPICE, UEFI and software TPM support. It needs accessible package repositories and a distribution providing Python 3.11+, PyGObject 3.42+ and libvirt 9+. Derivatives need equivalent packages in their enabled repositories. If the distribution’s Python libraries are too old, the installer uses PyPI wheels in a private virtual environment with access to the system GTK bindings.

The installer shows a [progress bar and checklist](images/installer-zenity.png) using **Zenity** on a graphical desktop or **dialog** in an interactive terminal. Zenity 3 and 4 get an illustrated, 1990s-style sidebar and a segmented progress bar without changing your desktop theme. If neither viewer is usable, the installer prints the text progress bar and remaining steps. Progress measures completed phases, not download time.

Run `./install.sh --check` without sudo for a read-only runtime check. The installer does not change group membership, start services, configure storage or provision remote hosts. Local KVM requires hardware virtualization, access to the libvirt service and a configured pool and network. A nonempty `DESTDIR` stages files only and skips host changes.

Search for **RTD Virtualization Workstation** in the application menu. Launch it as your regular user, not with sudo. The installer copies the project to `/opt/rtd-virtualization-workstation` and registers `/usr/local/share/applications/rtd-vw.desktop` for all users. It skips Git metadata, virtual environments, caches and builds. Run the same command after updating the checkout to refresh the installation. User settings and VMs are not copied or changed.

## Remove a script installation

From a checkout or a separate copy of the updated installer, choose one command:

- `sudo ./install.sh --uninstall` removes the application and desktop menu entry, keeping prerequisites.
- `sudo ./install.sh --purge` also removes the private Python environment, Ubuntu verification key and system packages recorded as newly installed. Shut down guests first: these packages can include QEMU and libvirt.

Purge works directly or after uninstall. Neither command targets guest disks or personal settings. Older installations without package records keep their system packages. The installer compares package inventories before and after successful transactions, so avoid concurrent package changes. If a dependency check blocks removal, the package record is retained for retry. For a Debian package installation, use the distribution package manager instead.

## Start without installing

From the project directory, run the Bash launcher as your regular desktop user:

```bash
./rtd-workstation
```

The launcher checks Python, GTK, console bindings and local tools before opening the desktop. If components are missing it offers to run a trusted installer with administrator approval. CLI commands skip this check. Use `./install.sh --check` for read-only diagnostics or `sudo ./install.sh --repair` to repair dependencies without reinstalling the application.

The launcher also works by absolute path or symlink. It uses the project virtual environment when present, otherwise the system Python 3.11+. The GTK, libvirt and Python dependencies listed in [the packaging script](../packaging/build-deb.sh) must be installed. Unlock your system keyring before creating a guest.

On Ubuntu 26.04, you can instead build and install the Debian package from the project directory:

```bash
sh packaging/build-deb.sh
sudo apt install ./dist/rtd-vw_0.4.0_all.deb
```

The build script creates the package locally in `dist/`; the generated package is not included in the repository. Launch **RTD Virtualization Workstation** from the application menu or run `rtd-workstation` in a terminal.

For **remote SPICE/VNC consoles and ISO browsing**, the SSH host needs Python 3.6+ and libvirt bindings with `openGraphicsFD` available to `python3 -I`. Install the distribution bindings, not a user-only Python package. The desktop itself still needs Python 3.11+.

For **provisioning**, a target needs KVM, a running libvirt QEMU driver, permissions to manage domains and storage, an active directory pool, a reachable network, Python 3.11+, python3-libvirt, virt-install, osinfo-db, xorriso, cpio, GnuPG and gpgv. Official Ubuntu downloads use the target’s Ubuntu archive keyring or the Ubuntu CD signing key installed by this script under `/opt/rtd-virtualization-workstation`. The latter is checked against fingerprint `843938DF228D22F7B3742BC0D94AA3F0EFE21092` and is not added to system trust. For Secure Boot/TPM install suitable OVMF firmware and swtpm. Remote access uses the desktop OpenSSH agent or an SSH config alias; verify and provision known_hosts first. No password prompts or unattended key acceptance. For SSH hosts the same user must be able to run the target tools noninteractively.

## RTD presets and existing accounts

Open **☰ → [Auto Unattend Editor](HELP.md#auto-unattend-editor)** for one-page guest account, disk layout, SSH key, localization, package and command settings with a live redacted installer preview. Save defaults or use the draft for a new VM. From the VM or template assistant, apply changes to just that build.

Select **RTD auto-install preset** in New Virtual Machine or Create Template. The [illustrated preset guide](HELP.md#use-rtd-auto-install-presets) covers the 14 server and 28 VDI choices from RTD-Setup and three additional Debian roles. List the IDs with `./rtd-workstation profile presets`. These are installation recipes, not prebuilt images or fully configured network services.

New drafts use available RTD account settings and one local SSH public key by default. Existing workstation preferences take precedence. Choose **Preferences → Auto Install → Load RTD Defaults** to reload, or **Keys & Commands → Add Local Public Keys** to include more identities. Review the keys before saving. A Linux password hash cannot be used as a Windows password. Only owner-private RTD files (0600) supply credentials.

## Choose media and storage

- **☰ → Preferences → [Local VM Host](images/local-host.png)** sets the local profile and XML copy folder, disk folder, ISO destination and default network. Under **Local storage → VM disk files (.qcow2)**, enter a path or use **Browse** to choose where to store new disks instead of `/var/lib/libvirt/images`. Libvirt still manages live definitions. Existing files are not moved.

- **☰ → [Media Manager](images/media.png)** lists local or SSH host media. Add ISO copies and verifies a local file on that host. Automatic installation checks the current release checksum against `/var/lib/libvirt/boot`, then the configured local ISO folder, `~/Virtual-DVDs/Downloaded`, the legacy spelling `Donloaded` and the private cache before downloading.
- New drafts suggest current Ubuntu, Debian, Fedora and openSUSE releases. Use **Release** to choose a different version, including Ubuntu 26.04 LTS. Saved profiles retain their release.
- **☰ → Storage Locations** sets per-host defaults for VMs and templates. Choose an active pool or create a [home directory pool](HELP.md#store-machines-and-templates-in-your-home-folder). Override it under **Resources** or choose the destination when cloning.

## RTD Admin Tools and macOS KVM

Use **Main Menu → Create macOS VM…** on the local system connection. Install RTD Core Admin Tools first. The launcher opens the existing GTK assistant as the desktop user and refreshes the inventory when it closes. It cannot target a remote or session libvirt connection. Defining a VM does not complete macOS Recovery.

New Linux presets in the wizard select **Guest admin tools → RTD · match preset**. Review the chosen profile before launching. The guest downloads RTD Setup from the current GitHub `main` branch, checks the installer against the fetched Git content and runs it as root. Choose **No RTD suite** to skip it. Existing profiles default to off. Minecraft presets retain their manager-only install when the suite is off. Custom answers, manual boot and Windows do not run the Linux installer.

On an automatic Linux desktop build with **Desktop** or **VDI** tools, Workstation signs in the configured account **once**, sets the RTD wallpaper and opens **RTD Software Bundles** as guest administrator without a password prompt. Anyone with console access can install software during that first session. Choose **Core only** or **No RTD suite** if that is inappropriate. Text servers never get automatic console login. Templates defer the interactive step until each clone starts normally. See [first login and desktop customization](HELP.md#finish-setting-up-a-linux-desktop) or [repair an existing SUSE VM](HELP.md#repair-an-existing-suse-vm).

## Create and deploy templates

**Overview** and each [host status page](images/host-status.png) show one minute of CPU, memory and disk usage, updated every two seconds. Disk usage is for the filesystem holding the default VM disk folder. No additional monitoring software is required.

![Overview with per-host resource graphs and recent machines](images/desktop.png)

Choose **Processor Compatibility…** on a host or VM overview to [check Windows 11 requirements and compare connected hosts](HELP.md#check-processor-compatibility) without migrating. For a stopped machine, **Settings → Processors and memory → [CPU Model & Topology](images/cpu-editor.png)** edits the virtual processor. The Windows check is preliminary; changing a virtual model cannot qualify an unsupported physical CPU.

1. Open **☰ → Preferences**. In [Auto Install](images/preferences.png), set the guest username, password, language, keyboard and time zone. **Keys & Commands** accepts one SSH public key per line, plus separate Bash and PowerShell commands. These defaults apply to new drafts on every host. Profiles keep their own values. New passwords live in the desktop keyring; leave the password fields blank to keep an existing credential. No shared password, keys or commands ship with the application. Do not put secrets in command text.
2. Open **☰ → [Template Manager](images/templates.png)**. Choose **Servers** or **Desktops (VDI)**, select a preset and click **Create Template**. For interactive ISO setup with full hardware controls, choose **Custom Template** instead. Names follow the RTD pattern, such as `Template_Ubuntu_Server_LAMP`. VDI presets use the [graphical installer](HELP.md#graphical-desktop-installation) where supported, including Debian GTK with Preseed. The [assistant](images/new-machine.png) checks the selected host’s ISO store, rechecks the digest, and downloads missing official media. Use **Media Manager** to browse, add or download an ISO. For licensed Windows, RHEL or SLES media supply a target path or HTTPS URL and SHA-256. See [unattended installation prerequisites](HELP.md#prepare-for-an-unattended-installation) for license confirmation, Windows edition selection and guest drivers.
3. In [Resources](images/resources.png), choose a size or enter your own values. **Add Hardware** adds disks, network adapters, sound, random number generation, a watchdog or a SCSI controller. SPICE already includes a sound card. Configure the five presets under [Preferences → T-Shirt Sizes](images/sizes.png).
4. Check [Account & Setup](images/account.png) and the [review](images/review.png), then create the template. The [live progress window](images/install-progress.png) opens the console when the guest starts. Choose **Run in Background** to prevent the switch, then use **Activity → select the deployment → Open Console** when ready. An automated template waits for guest-agent verification and shutdown before it becomes ready. Inspect **Activity** for errors. To reuse a stopped VM, choose **Machine Actions → Create Template Copy**. This preserves the source and creates a separate libvirt domain and disks named `Template_…`, visible in virt-manager and virsh. Templates appear under **Templates**, not in Recent Machines or Favorites. Folded badges distinguish templates from ordinary guests.
5. On the overview, select [Deploy Template](images/deployment.png). On **Installed**, select the source and click **Deploy**. Keep the suggested name (for example `ubuntu-server-lamp-01`) or enter a unique name that does not start with `template`. Explicitly choose an identity policy and size. Deployment makes a full clone on the source host. Leave the source stopped until Activity confirms completion or cancellation. To request cancellation, select the running clone in Activity and choose **Cancel clone…**. The worker finishes the current disk or identity operation before stopping. Identity customization does not change account passwords. Keep the source size or choose a preset: CPU and RAM change, but the first managed disk only grows. Expand partitions and filesystems in the clone as needed. **Unchanged** copies guest identity and credentials. Use the isolated Linux guest-agent or offline sysprep option where appropriate; review network settings and credentials before first use.

6. To retire a stopped template, select **Installed → Remove** and confirm the host and name. This removes its definition and snapshot metadata, not disk files, existing clones or built-in recipes.

To [insert, replace or eject an ISO while a VM is running](HELP.md#attach-an-iso-to-a-running-machine), right-click the VM and choose **Attach ISO…**. The live change does not alter its saved boot order or hardware.

## Choose an installation mode

The same options apply to **New Virtual Machine** and **Create Template**.

- **Auto install** uses the [OS-specific definition](SUPPORTED_OPERATING_SYSTEMS.md). Edit account, keys, localization and commands for this guest without changing your defaults. Review commands before approving administrator access. Inline commands are not exported with YAML; use a script library reference for a reusable job.
- **Custom Answer File** reads one trusted UTF-8 file (up to 1 MiB) on the desktop. It replaces the built-in answer and skips the account and automation page. The file can erase guest disks and execute commands. Provide the right format for the selected OS, including guest-agent installation. Its contents are not saved to a profile or shown in the redacted preview. Changing OS, release or mode clears the selection.
- **Boot ISO · interactive setup** sends no answer, credentials or scripts. Open **Console** to complete setup. Activity confirms boot, not a successful installation. Eject the ISO after setup and shut down before cloning. A system-pool staging copy can remain until you remove it after checking it is unused.

## First deployment

1. Select **Local Computer** for the system daemon, or **Add Host** for an SSH host or URI override (such as `qemu:///session`). Check **Storage pools** and **Networks** on the host page. Use [Edit Connection](images/edit-connection.png) to change a saved host’s display name, address, SSH login, port or libvirt scope, even while offline.
2. Select **New Virtual Machine** (Ctrl+N). Choose Ubuntu Server 24.04 or Debian 13, check the suggested name, and leave the verified download enabled.
3. In **Resources**, check memory, processors, disk, pool and network. Session connections default to user networking. In **Account & Setup**, select a saved password or choose **Set Password**. Only its name is saved in the profile.
4. Review the settings and choose **Create Virtual Machine**. Review any guest administrator scripts before trusting them. **Machine Actions → Run Scripts Again** repeats a profile’s steps on an existing guest without reinstalling.
5. Open **Activity** (F8) for progress and logs. Select a machine, then **Open Console**. Use the **Overview**, **Console** and **Snapshots** buttons above the display. Switch machines from the sidebar or the **Views** menu. **Console Options → Scale Display → Auto resize VM with window** requests the actual console resolution from the SPICE guest agent. The separate scaling choices affect only the displayed image on SPICE and VNC. Reconnect the display after a reboot if needed. Ctrl+Alt releases guest input. F9 toggles the sidebar, F11 toggles full screen, and Ctrl+W closes a view without stopping its guest. After an unconfirmed submission, check the task and host before retrying.
6. For a full clone shut down the source, then select **Clone**. Choose isolated Linux guest-agent customization for a compatible systemd guest. Unchanged clones retain in-guest identity. Never bring duplicate identities onto a production network.

**Deployment permissions:** The local or SSH account needs libvirt access and writable target state. The worker checks access before downloading and uses a private, temporary virt-install cache, independent of the desktop virt-manager cache. See [permission troubleshooting](HELP.md#permission-denied-during-deployment).

**Storage:** by default, profiles, guest script library, notes and SQLite history are under `$XDG_DATA_HOME/rtd-vw` (default `~/.local/share/rtd-vw`). Unless customized locally, official ISO downloads go to `~/Virtual-DVDs/Downloaded` on the target. Cache receipts and job events use `$XDG_STATE_HOME/rtd-vw` (default `~/.local/state/rtd-vw`). Target ISO paths are not desktop paths. Allow room for the original ISO, system-pool staging copy, VM disks and snapshots. After an interrupted or manual installation, use [Clean Up Staged Media](HELP.md#clean-up-installation-copies) on the original system connection.

## SSH terminals and remote desktops

Select a running guest in the sidebar. The [VM overview](images/machine.png) and console toolbar show **SSH** and **RDP** shortcuts only for reachable ports. The check uses each connection’s saved address, port and route, defaulting to the first detected address and TCP ports 22 and 3389. Select the guest again or press **F5** to recheck. If a shortcut is missing, right-click the guest or open **Machine Actions** to enter settings manually.

SSH and RDP suggest [guest IP addresses](HELP.md#find-a-guest-ip-for-ssh-or-rdp) from libvirt DHCP leases, the guest agent or the host's ARP table. For bridged and direct networks, the workstation can also match cached IPv4 addresses to the guest's MAC. Use the refresh button beside **Guest address** if the VM has just started.

For a running server VM, choose **Overview → [SSH Terminal…](images/guest-ssh.png)** for a resizable shell without opening the graphical console. Confirm the guest address and account. A remote virtualization host can act as an SSH jump host for private VM networks. Select **Use SSH as the main connection for this VM** for one-click access next time. The [SSH tab](images/ssh-session.png) stays beside **Console** while the session is open. Switch back to it without logging in again. To administer the hypervisor itself, select the remote host in the sidebar and click **SSH Terminal** instead. See [SSH setup and troubleshooting](HELP.md#open-an-ssh-terminal).

For Powerline or Starship prompts, **Preferences → Appearance → [Terminal font](images/terminal-font.png)** automatically selects a compatible local Nerd Font when available. Change it without reconnecting. See [prompt and login banner troubleshooting](HELP.md#fix-missing-prompt-icons-or-a-login-script-printed-as-text).

Choose **Overview → [Remote Desktop (RDP)…](images/guest-rdp.png)** on a running VM. Workstation checks the selected guest port (default TCP 3389) directly or from the SSH host. **Connect** opens Remmina only after a successful check. See [RDP setup and troubleshooting](HELP.md#connect-with-remote-desktop-rdp). The graphical and serial consoles remain available for boot and network recovery.

The installer attempts to add Remmina and its RDP plugin. If either is missing, **Install RDP Support…** offers to install the local packages after confirmation: `remmina` and `remmina-plugin-rdp` on Debian/Ubuntu and SUSE, or `remmina` and `remmina-plugins-rdp` on Fedora. Package availability depends on enabled repositories. The installer does not enable remote access inside a guest.

## Console Options

Open a running machine’s **Console** and select **Console Options** below the display. Local and SSH connections use the same controls. No public graphics port is required.

Reconnect, Serial Terminal, available SSH and RDP shortcuts, display controls and the Ctrl+Alt release hint share the bottom bar. The keyboard icon sends Ctrl+Alt+Delete.

![Debian installer over a loopback SSH SPICE connection](images/console.png)

- **Share Clipboard While Focused** is off by default. Enable it only for a trusted guest, then focus its display. Clipboard integration requires a graphical guest login with a running SPICE agent; a text-only server console is not a desktop clipboard.
- **USB Devices…** lets you select individual devices on the workstation. Unmount storage first. Deselect to return a device to the workstation. Reconnection releases redirected devices; select them again if needed.
- **Guest Audio** starts on. **Share Microphone** starts off. Changing either reconnects the display and releases USB devices. The guest needs a working sound driver and the workstation needs a GStreamer audio backend.
- **Show Monitor 2** and subsequent entries open separate windows you can move onto other screens. If necessary, enable those outputs in the guest’s display settings. Each console remembers open monitor windows across a reconnect.
- **Wake Display** wakes a blank console without unlocking the OS. Single-display SPICE consoles show the guest resolution; if GNOME Wayland ignores a requested size, [enable the temporary Auto-Fit fallback](HELP.md#match-the-guest-resolution-to-the-console) for that connection.
- **Reconnect Automatically** retries dropped connections with increasing delays up to 30 seconds. **Reconnect** tries immediately. Closing the VM view or disconnecting the host stops retries. VNC supports reconnect; the other options above require SPICE.

For **new machines**, choose **Resources → Advanced Hardware → Display → SPICE** and set **Monitors** (1–4). Automatic Linux SPICE installs use Virtio video, including for a single screen. New SPICE guests get an agent channel, two USB redirection slots and SPICE audio. Ubuntu, Debian and Fedora setup requests the `spice-vdagent` package; a desktop session and compatible graphics drivers are still required.

For **existing SPICE machines**, shut down the guest and open **Settings → Graphics spice → SPICE Devices…**. Choose the additions and monitor count, review the draft, then apply. This does not install guest software. Install and start the SPICE guest agent in the guest (SPICE Guest Tools on Windows). Close and reopen an existing console view after changing display hardware.

## CLI

Use the installed command or replace `rtd-vw` with `./rtd-workstation` from source.

```sh
rtd-vw host list --json
rtd-vw host add lab qemu+ssh://user@kvm.example.org:2222/system
rtd-vw host test --host lab
rtd-vw host cpu --host lab
rtd-vw vm list --host lab
# Substitute an existing guest name. Omit --destination to inspect the source only.
rtd-vw vm compatibility my-vm --host lab --destination local
rtd-vw iso download ubuntu --version 24.04 --host lab
rtd-vw iso list --host lab
rtd-vw profile validate examples/ubuntu-dev.yaml
rtd-vw profile validate examples/interactive.yaml
rtd-vw deploy --profile examples/server-template.yaml
# Once the template is ready and stopped:
# Clones return a task ID. Choose --guest-identity, --sysprep or explicitly --keep-identity.
rtd-vw vm clone Template_Ubuntu_Server --name lab-01 --tshirt-size M --guest-identity
rtd-vw deploy --profile examples/ubuntu-dev.yaml
rtd-vw task list
rtd-vw task logs 1
rtd-vw vm snapshot ubuntu-dev-01 --name before-upgrade
rtd-vw vm shutdown ubuntu-dev-01
# Once stopped:
rtd-vw vm clone ubuntu-dev-01 --name ubuntu-dev-02 --guest-identity
```

The example targets **local**, not lab. Provision its keyring reference first. Add `--trust-scripts` only after review. Asynchronous submission returns a task ID, not installation success. Use `--json` for structured results. Exit codes: 0 success/accepted, 1 operation failed, 2 usage or validation error.

## Compare themes

Open **☰ → Preferences → Appearance → Theme** to preview a theme. Choose **Save** to keep it or **Cancel** to restore the previous look. This changes Workstation only, not the guest desktop.

![The same Workstation overview in System, Light, Dark and Windows Classic (Compact), with two recent VMs visible in the compact layout](images/theme-comparison.png)

**System** follows your desktop’s GTK theme (Yaru here). **Light** and **Dark** request the corresponding GTK variant (Adwaita shown). **Windows Classic (Compact)** uses a shorter blue title bar, square buttons and tighter rows. At the same font size and window dimensions, the compact view shows two machines under **Recent Machines** where the other three views reach only the heading.

<details>
<summary>See the full Windows Classic (Compact) dashboard</summary>

![Windows Classic overview showing the inventory, resource graphs for Local Computer and Lab Server, and four recent machines](images/compact-classic.png)

The left pane groups favorites, hosts and templates. On the right, each host has CPU, memory and disk graphs. The recent machines list shows which host each VM belongs to, its assigned CPUs and memory, and whether it is running or stopped. No extra desktop theme is required.

</details>

[Architecture](ARCHITECTURE.md) · [Requirements](REQUIREMENTS.md) · [RTD mapping](RTD_INTEGRATION.md) · [Configuration](CONFIGURATION_SCHEMA.md)
