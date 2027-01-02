# Verification

Use disposable domains and volumes only. Never run mutation tests on a real inventory. Use libvirt test driver for API tests and a private session daemon with isolated XDG directories for KVM. Record actual verification separately from planned coverage.

On this workstation use a private per-run directory under `$HOME/.cache/codex-vm` for all VM test disks, writable overlays and VM-tool temporary files. Check `df -hT` for disk-backed capacity, export `TMPDIR` to that directory, and use absolute disk paths. Stop and wait for each disposable guest before deleting its own test files. Do not put VM disks in RAM-backed temporary storage.

## Automated suite

With system Python dependencies and pytest available, run `python3 -m pytest -q`. GTK tests require a display and skip when unavailable. The suite uses temporary data directories and libvirt's test driver; it never creates production domains. It covers validation, inheritance, key handling, scripts, checksums, seed ISO generation, CLI service paths, detached workers, task journaling, GTK initialization and hardware editing. GTK may emit an upstream GLib deprecation warning.

Installer tests use temporary `DESTDIR` trees for current and legacy removal, standalone purge, repeat runs and preservation of unrelated files. Mock Debian and RPM tools verify package tracking and dependency refusal without removing host packages.

The progress tests use substitute viewers and a pseudo-terminal to check selection order, checkboxes, percentages, per-process theme isolation, cleanup, fallback and error propagation. The illustrated sidebar was rendered with Zenity 3.44 and 4.2 on an isolated X display. The [Zenity screenshot](images/installer-zenity.png) shows the native GTK 4 viewer with simulated phase updates. A real terminal gauge was also exercised without installing packages.

## Auto Unattend Editor and Debian netinst

The GTK tests exercise all installer families without fetching a credential or submitting a deployment. They also cover per-OS defaults, preview-only media, one-machine overrides, custom answer editing, private exports and opening a new VM from the editor.

Debian 13.8.0 amd64 netinst was booted under KVM with the graphical installer, an injected GNOME Preseed, a disposable public key and RTD tools enabled. Confirm the installer log shows the completed RTD bootstrap, the installed SSH public key matches, no CD-ROM repository remains enabled, and the OEM picker opens on first login. Reboot and check that only the greeter starts. The original issue failed during an in-target APT update while the netinst source was still registered.

## RTD first desktop login

Run `.venv/bin/python -m pytest -q tests/test_guest_setup.py tests/test_unattended.py`. The tests cover the generated hooks for Linux machines and templates, including the AutoYaST and Agama first-boot service, and assert there is no embedded login program. Core’s login tests cover display-manager configuration, isolated clone boots, GTK picker identity and failure receipts. Static tests do not establish that a mirror, installer, policy agent or desktop works on every release.

The guest session resolver was checked with 200 generated Linux machine/template configurations (114 graphical, 86 without graphical handoff), plus seven Windows XML cases without the Linux launcher. These checks cover option validation and session mapping, not 207 OS installations.

Disposable offline live guests exercised Ubuntu 26.04 (Ubuntu on Wayland), Zorin 18.1 (Zorin on X11), Fedora 43 Workstation (GNOME on Wayland) and Fedora 43 KDE (Plasma on Wayland). All four started the requested session and GTK picker, removed temporary overrides and skipped a second automatic login. Package and extension operations were stubbed. Other releases require separate installation tests before claiming live qualification.

Checked 106 generated machine and template plans covering all 43 Linux presets and 10 additional release/desktop combinations. Parsed the installer answers, checked the shell hooks, ran debconf-set-selections in check-only mode for Preseed and used the matching pykickstart validators for Fedora and RHEL. Also checked the current RTD Setup headless, desktop and VDI component trees in isolated roots. These are not 106 boot tests.

On Tumbleweed DVD Snapshot20261227, tested GNOME with an isolated KVM disk and a guest agent that disables command execution. Check `/etc/rtd-bootstrap-status` for `complete`, `/etc/rtd-installed` for the expected profile, and `/etc/rtd-desktop-status` for the account. The GNOME test exposed the SUSE sysconfig override: after updating the first-login helper on the test disk, verified automatic login, branded wallpaper, GTK Software Bundles, file-only host verification, a connected SPICE agent and normal password login on the following boot.

Repeated the Tumbleweed workflow from an installed disk with no RTD service, tools or receipts. Mounted the repair CD read-only, ran the exported script with sudo as the test user and rebooted. Verified the complete setup and a normal greeter on the following boot. For Leap 16.0, used the offline ISO with an Agama KDE profile, a test SSH key and the UTC default. Compared the installed authorized key with the original, then verified Git installation, RTD setup, SDDM sign-in, Plasma wallpaper, GTK Software Bundles, file-only verification and SPICE.

On a disposable Tumbleweed GNOME disk, confirmed the login password works for both sudo and a graphical PolicyKit prompt named for the installation user. An unattended sudo check without a password failed as expected. Verified 14 visible launchers and the RTD app folder. Selected an OEM action with a package pending and confirmed the choice stayed in the Add software tab. Verified Extension Manager, Unarchiver, the optional Arc GTK theme and AppIndicator, plus the GLib resource compiler and Sass. Tested the repair script's existing-installation path on a separate overlay of the original installation: it downloaded the current components, refreshed 14 launchers and left the first-login marker unchanged.

For a live check, build a disposable desktop with a non-default username. Inspect `journalctl -b -u rtd-first-login.service` in the guest and verify `/var/lib/rtd/workstation-desktop-ready` says `started:USERNAME`. Check the graphical session belongs to that account, both wallpaper modes where available, the interactive bundle chooser and the **RTD Plus! Theme Manager** launcher. Reboot without installing any bundles: the greeter must return. Verify that neither the login override nor new passwordless sudo permissions remain. A template should instead say `staged:USERNAME` until the clone's first ordinary boot, including when a guest-agent identity reset was selected.

The Ubuntu 26.04 KVM check used a fresh Desktop installation with the pinned RTD suite, then staged the updated hook separately before graphical startup. The installer update step was interrupted for this lab run; this was not a full unattended install certification. GNOME/GDM, Xfce/LightDM and Plasma/SDDM were exercised on this Ubuntu base. Separate disposable overlays tested the template UUID guard, the isolation channel and a normal clone boot. The [desktop walkthrough](HELP.md#finish-setting-up-a-linux-desktop) shows the GNOME applications.

The privileged first-login tests ran in isolated Ubuntu 26.04 GNOME/Wayland and Debian 13 Xfce/X11 guests built from cloud images with the pinned RTD suite. Use a user outside sudo and wheel, check the desktop and OEM process owners, and confirm the manager opens without authenticating. Verify that `sudo -n true` and an attempted repeat of the OEM command using `sudo -n` are denied and that the sudoers files match their pre-launch checksums. Close the picker or log out and check that `rtd-first-bundles.service` is inactive. Reboot and confirm a normal greeter. The Zenity-only path was also checked in the Debian guest.

## Live optical media

In an isolated session libvirt daemon, inserted, replaced and ejected a read-only ISO on running and paused Q35 guests. Checked the live XML and device list, including an image with spaces and an ampersand in its name. Hot-plugged USB and SCSI optical drives without a restart. Repeated upload, discovery, insert and eject through a loopback SSH server with a private known-hosts file.

Exercised the system-pool staging path against that same private daemon and compared the staged bytes. Replacement and ejection removed the unused copies. Regression tests cover stale VM and tray selections, rejected data disks, a restart during upload, remote confirmation and the GTK menus. The [dialog screenshot](images/attach-iso.png) uses example media.

## SPICE blanking and GNOME display fit

A private Ubuntu 26.04 GNOME Wayland KVM guest was tested with QXL and Virtio 2D over a private Unix SPICE socket. With widget-managed single-head resizing, blanking caused the QXL connector to disconnect and a keypress did not restore it. With Workstation managing the primary display, idle blanking left the connector connected. Wake Display restored the output on both adapters with the session still locked.

Virtio followed 1200×731, 1376×823 and 1152×704 using native SPICE. QXL stayed at 1024×768 until the approved guest helper set GNOME's preferred mode. Verify the mode via the SPICE monitor configuration, not just the backing surface: the 1376×823 monitor used a 1408×832 padded surface. The isolated test used the real GTK display and guest helper with the libvirt transport replaced by direct lab sockets. Unit tests cover identity, authorization, stale sizes, cancellation, hardware editing and the no-reconnect path.

## Illustrated offline help

Help topics and in-guide links come from the same Markdown handbook. Tests resolve internal chapter links, validate local PNG paths, open a linked walkthrough, return home, search and enlarge a screenshot. The new hardware, storage, network, Windows media, credentials, snapshots and Activity examples use native GTK windows with isolated sample data. They do not represent operations on a production host.

## Compact appearance

The GTK appearance tests preview and cancel the classic theme, save it, reopen with the saved choice, check new and existing machine pages and restore the desktop theme. The [compact screenshot](images/compact-classic.png) and [theme comparison](images/theme-comparison.png) use a simulated inventory and counters. Each comparison panel shows the top 1024 × 555 pixels of a native GTK dashboard using the same sample data and font. System shows Yaru; Light and Dark use Adwaita. On this workstation the sample header went from 47 to 34 pixels and inventory rows from 34 to 24 pixels with the desktop font unchanged. Exact sizes depend on the GTK font and display settings.

## Review regression checks

Installer tests save a standalone script, then advance a local mirror. Both streamed and saved scripts must install the updated installer and source files from master. An explicit `--revision` must reproduce the selected older checkout, and a mismatched revision must fail before running downloaded code. The GTK suite covers stale display and snapshot callbacks, detached-window cleanup and reconnect. SQLite contention tests hold an exclusive lock during cached preference reads and writes. Simulated copy, sysprep and guest-agent phases test cancellation before work, during a phase and after finalization; no real disks are modified by these tests.

## Hardening and performance checks

- The isolated GTK disconnect test repeatedly opens a simulated SPICE display, disconnects the host and reconnects without closing the VM workspace. After 100 cycles the toolbar returned to its original child count each time and no old viewer weak references survived cleanup. This tests object retention, not a long-running process RSS ceiling.
- With a private session daemon, diskless KVM guests and the native GLib event integration, tested the initial connection plus nine rapid reconnects per protocol (SPICE and VNC). Both reached display readiness every time. The event subscriber observed guest shutdown; the private host had no running domains afterward. Do not iterate the default GLib context on a separate libvirt thread.
- An isolated session worker performed a real detached clone from a stopped disposable QCOW2 source, resized the copy and cleared its pending marker. Tested staged-volume cleanup against the private daemon with the system endpoint substituted: the stopped guest’s CD was ejected, the copy deleted and the original preserved. No production system pool was changed.
- A synthetic 200-task GTK callback benchmark previously took 14.18 ms median with 900-line histories and Activity hidden. Using last-event summaries, the hidden callback measured 0.045 ms and an unchanged visible list 0.163 ms after warm-up on this workstation. These are callback timings, not end-to-end latency or older-hardware results.
- [Hardening tests](../tests/test_hardening.py) cover credential permissions, UUID mismatches, database migration, partial journals, unchanged writes, slow hosts, abandoned jobs, per-VM invalidation, clone isolation and refusal to delete media still in use. The full physical host matrix, multi-hour soak and fresh unattended installations are separate qualification work.

## SSH console compatibility

On openSUSE Leap 15.6 (Python 3.6.15), reproduced the unsupported `-P` interpreter option and verified the corrected `python3 -I` command, libvirt import, graphics lookup, SPICE bridge socket open/close and host metrics. The socket probe sent no display protocol or input data to the existing guest. Separately, on a private session daemon with pinned loopback SSH and disposable diskless guests, SPICE and VNC both reached display readiness and reconnected after forced SSH bridge loss.

## Competing remote SPICE viewers

Using a disposable diskless KVM guest, isolated session daemon and pinned loopback SSH server, reproduced two viewers repeatedly replacing each other. Verified that the second updated viewer reports a busy console without disconnecting the first, that closing the first enables a manual handoff and that terminating one SSH bridge still triggers automatic recovery. Repeated with a simulated older viewer without the reservation; retries paused and manual reconnect succeeded after closing the older viewer. Tested confirmed takeover in both directions with two updated viewers on a separate disposable guest. Cancel left the original viewer connected. In each direction the displaced viewer paused and the guest remained active. After a later forced SSH interruption, only the current viewer reconnected. Automated tests also reject a mismatched libvirt scope and verify that no automatic retry replays the takeover. No production console was opened or disconnected.

## Media and home storage

Verified the remote GTK Media Manager on openSUSE Leap 15.6 (Python 3.6.15). It showed the saved display name while routing by the internal alias, found all four readable ISOs in the boot directory, and returned a SHA-256 matching the host’s `sha256sum` for the smallest ISO. No ISO was copied to or deleted from the remote host. The automated test checks the target payload against Python 3.6 syntax and simulates ISO import, browsing and hashing without the newer `hashlib.file_digest` API in an isolated directory.

Enumerated the boot pool and home ISO folders on local and SSH targets without changing directory permissions. Confirmed that the signed Ubuntu 26.04 catalog selected the existing 26.04.1 Desktop ISO without downloading it. The Media Manager screenshot uses sample data. In an isolated session daemon, registered two home pools, defined a disposable template with a QCOW2 disk, and verified that a full clone landed in the other pool. System-mode ACL commands are tested with a mock, not by modifying a user's home permissions.

## Deployment permissions

Verified a remote virt-install 5.0.0 dry run against the libvirt test driver with a root-owned default virt-manager cache. The unprivileged user extracted Debian GTK boot media, injected a test Preseed and generated installation XML in a private workspace. Confirmed cleanup. No guest was started. Tests cover SSH refusal, host-key failure, unwritable state, startup ordering and cleanup of staged media after a failed launch.

## Unattended installer trials

See the [media-by-media results](SUPPORTED_OPERATING_SYSTEMS.md). These are direct QEMU/KVM tests, not tests of every GUI or remote deployment path. Render a built-in plan with disposable credentials, use the matching installer kernel, initrd and kernel arguments, inject the answer or attach its seed CD, and install to a new empty disk with DHCP. Do not answer installer questions. Boot the installed disk and verify the configured account and expected desktop via the guest agent. For Ubuntu check cloud-init completion, not just guest-agent startup. For AutoYaST retain the DVD during second-stage configuration and check its completion marker. Stop the guest and wait before removing test data.

Real boots caught questions that syntax checks missed: Debian keyboard selection, Kali security repositories, Zorin third-party drivers and the AutoYaST second-stage DVD request. Fedora 44 Anaconda aborted on its own progress screen with `graphical --non-interactive`; the graphical Kickstart instead supplies complete answers without that switch. The Fedora and RHEL Kickstarts were also checked with matching F44, F45, RHEL9 and RHEL10 validators. Windows answer CDs were built with real virtio-win files; successful XML parsing and ISO creation do not prove Windows Setup will finish.

## Graphical VDI startup

Booted the cached Debian 13 netinst kernel and GTK initrd with generated Cinnamon Preseed and the deployment kernel arguments in a disposable KVM guest. Verified [graphical installer progress](images/debian-graphical.png) without a disk or network; this is a boot check, not a full Cinnamon installation. Checked Ubuntu Desktop 24.04 selection against the signed release catalog. Automated tests cover regular desktop VMs, templates, serial server defaults, graphical Kickstart and ISO cache separation.

## 0.3.0 console verification

- 50 automated tests passed, including SPICE/VNC configuration, monitor mapping, non-destructive hardware drafts, retry cancellation, duplicate disconnects, and closed or offline VM tabs.
- With a private session libvirt daemon, disposable diskless KVM domains and a pinned loopback SSH server, exercised SPICE and VNC locally and over SSH. Used the GTK workspace with the test domains supplied directly to inventory. Detached and reattached each display, disconnected the local viewer or terminated the remote main bridge, observed a new live display, then closed the tab and checked retry cleanup.
- SPICE reported two USB slots and a playback channel receiving data; the disabled record channel received none. Opened a second Virtio display window and observed channel traffic. Verified that the clipboard option enabled GTK clipboard synchronization when focused and disabled it on focus loss. Also exercised the native USB chooser without redirecting a device.
- Not verified: transfer of clipboard contents between desktop applications, physical USB passthrough, audible playback or microphone capture, extended desktop layout with guest drivers, Windows guest tools or a separate physical SSH server. A diskless test guest cannot qualify these. No existing guest definitions were changed.

## 0.2.0 desktop verification

The isolated GTK tests cover duplicate machine names on separate hosts, tab and sidebar targeting, replacement UUIDs, offline hosts, hardware editing, autostart control binding, setup defaults, field errors, draft retention and double submission. A simulated interrupted launch verifies task reconciliation without resubmitting. The Bash launcher test validates a relative profile from an unrelated working directory.

[Overview](images/desktop.png), [machine](images/machine.png) and [setup](images/new-machine.png) use a synthetic inventory, not live guests. The display smoke harness exercised a 1024 × 560 window and 710 × 520 assistant with Adwaita light, dark and HighContrast (125% text). This is not a usability study. Orca announcements, guest input capture and live SPICE/VNC detach/reconnect on the redesigned shell remain manual checks.

## 0.1.0 real integration record · 2026-12-17

Ubuntu 26.04, Python 3.14, libvirt 12, virt-install 5.1, KVM. Fresh HOME and XDG directories, short runtime socket paths, a dedicated unprivileged libvirtd, qemu:///session, a new empty directory pool, disposable QCOW2 volumes, user-mode networking and a loopback-only SSH server with an ephemeral pinned host key and client key. No mutations to existing user VMs or RTD-Setup. All test domains were stopped and the private daemon, keys, images and volumes removed.

- Installed Ubuntu Server with no installer input. The first run exposed a reserved username; the default and validator were corrected. Verified QGA OS information, installer marker and cloud-init boot completion. Opened an actual embedded VNC console. Exercised pause, resume, graceful shutdown, snapshot, restore, deletion and a new managed volume. Defined an isolated network without activating a host bridge.
- Repeated deployment with signed catalog resolution and cached ISO, guest Bash check and internal baseline. Verified the script's output file. Tested SSH scripts-only rerun and event retrieval.
- Submitted Ubuntu through the GTK wizard to the loopback SSH session. The harness supplied a random disposable password at the keyring lookup boundary and accepted review dialogs. Closed the client during installation. Reconnected over SSH, viewed the live SPICE installer and later the installed login screen, confirmed script exit 0, output file and baseline snapshot. See [console capture](images/remote-console.png) and [dashboard](images/overview.png). A deliberately missing ISO tested failure reporting.
- Full clone of a stopped guest: separate QCOW2 path, UUID and MAC. Applied XML changes. Ran isolated guest-agent customization via SSH. Rebooted clone and source; compared hostnames, machine IDs and SSH public host key digests. All three differed.
- Debian 13 netinst: validated signed manifest and cached digest, injected Preseed, waited for reboot and QGA, then confirmed Debian 13, installer marker, configured account and active SSH service.

## SSH terminal checks

GTK tests cover guest and host selection, address suggestions, manual overrides, saved primary actions, stale dialogs, disconnect, child exit and reconnect. Switching among the VM console, SSH and other machines reuses the original terminal. A separate local PTY check retained keyboard focus, output and input across three round trips. The [SSH session screenshot](images/ssh-session.png) uses sample inventory and simulated shell output. Transport tests cover IPv6, jump ports, host key separation and unavailable address sources. A separate local check opened an embedded VTE session directly and through an OpenSSH jump on two loopback ports with disposable keys and a restricted test server. Both returned the expected output and confirmed a remote TTY.

Verified client-side VTE font selection with installed SauceCodePro Nerd Font and the original monospace fallback. The [comparison](images/prompt-fonts.png) feeds both terminals the same sample ANSI prompt. Tests simulate missing glyphs, check fallback and font size, and confirm preference save, cancel and cleanup without opening a network connection.

## Guest address discovery

The GTK sidebar tests cover SSH only, RDP only, both, neither, stopped guests, late results and session reuse. A separate GTK run with a sample inventory and real loopback listeners confirmed that reselection updates both sets of buttons. Tests also cover saved port and route overrides, sharing a helper for both services and cancellation during address discovery.

Tested a running Windows VM with a bridged NIC, no configured agent and no host DHCP lease. Initially neither the host ARP table nor `virsh domifaddr` reported IPv4. Both dialogs' lookup paths matched the workstation's cached entry by MAC. The selected RDP port responded from the host, whose ARP table then confirmed the same mapping. Automated checks cover stale results, cancellation, manual edits, refresh and rejection of incomplete or unrelated neighbor entries.

## Remote Desktop checks

- Used isolated X displays and a disposable, loopback-only FreeRDP server. The installed Remmina client opened the generated profile, showed the certificate and authenticated with a temporary account. Verified the test desktop both directly and through a private SSH server restricted to forwarding the test port. This does not qualify every Windows or Linux guest.
- Checked a closed port, a responding listener, SSH failures and timeouts, profile permissions and cleanup, stale callbacks, changes to the address or route and installation consent. Package tests use simulated APT, DNF and Zypper commands. No host packages were changed. The [RDP dialog](images/guest-rdp.png) uses sample inventory and a simulated successful check.

## Processor checks

- [Processor tests](../tests/test_processors.py) cover constrained CPU models, topology, Windows warnings, migration comparisons and CLI reports. [GTK tests](../tests/test_desktop.py) exercise draft edits, changing hosts, and cancelling Windows template creation or deployment before submission.
- In an isolated libvirt session, started a diskless Q35 KVM guest with host passthrough, host model, custom EPYC-Rome and maximum. Verified four vCPUs (1 socket × 2 cores × 2 threads) in live XML, expanded the custom model and compared it on the same host. Destroyed each transient guest and confirmed empty inventory.
- Compared a running Windows 11 VM on an Intel Haswell host with an AMD Ryzen host using read-only queries. Confirmed the old-family warning and cross-vendor migration warning. This did not test a Windows upgrade or move the VM.

## Remaining verification

Do not extrapolate loopback SSH to a separate production server. System-daemon installation, real desktop keyring interaction, LDAP/polkit restrictions, Windows and SUSE media, Fedora DVD, Ansible Pull, offline sysprep, firmware/TPM, cancellation under real network failure, independent hosts, live migration and clean OS package installation have not been qualified. For new tests create a new unprivileged session with isolated HOME, XDG_RUNTIME_DIR, XDG_CONFIG_HOME, XDG_CACHE_HOME, XDG_DATA_HOME and XDG_STATE_HOME. Ensure the private socket exists and inventory is empty before creating a pool. Use fresh keys and passwords. Never point destructive tests at qemu:///system on a shared workstation.

## 0.4.0 workflow verification

- 73 tests passed. Automated coverage includes native answer generation, XML and JSON parsing, auxiliary CD creation, one-off overrides, manual boot without keyring access, cache integrity, hardware arguments, template grouping, size selection and clone disk guards.
- In an isolated KVM session, started an interactive server template with two disks and RNG, stopped it and ran virt-clone. The clone had 4 vCPUs, 6128 MiB RAM and a 10 GiB primary disk, with no template marker. The source retained 2 vCPUs, 4096 MiB RAM and an 8 GiB primary disk. This checks boot, not OS installation.
- Repeated SPICE and VNC detach, reattach and forced reconnect checks locally and over pinned loopback SSH. The [console capture](images/console.png) shows an actual Debian installer boot menu over SPICE. The [overview](images/desktop.png), [assistant](images/new-machine.png) and [preferences](images/preferences.png) use isolated sample data. Earlier captures are historical.
- Full RHEL, SLES and Windows installations and physical host upgrades remain unverified. For each new medium, check the selected disk, installed locale, key access, agent, post-install exit status, template shutdown and clone identity before qualifying it.

## RTD preset and account coverage

The suite selects every bundled preset in GTK and checks profile round trips, renderer output and virt-install arguments. Synthetic account tests cover hash reuse, Windows rejection of Linux hashes, SSH public-key preference, duplicate removal, copy opt-out and symlink exclusion. The Tumbleweed media test uses a mock checksum catalog. These checks do not certify full OS installs, guest package availability or service configuration.

### SPICE guest resolution

Booted the Ubuntu 26.04.1 Desktop live ISO in disposable QEMU/KVM with Virtio video, a private SPICE Unix socket and the SPICE agent channel, without a disk or network. The embedded viewer reported a 1280 × 800 framebuffer before the agent connected, then 1120 × 720 to match the console. With **Scale Display → Never** and **Auto resize VM with window** still checked, enlarging the console to 1280 × 800 changed the guest framebuffer to 1280 × 800. Checked the SPICE display pixbuf dimensions, not a scaled window screenshot.

### Template identity across libvirt clients

In a disposable libvirt session, created two sparse QCOW2 volumes, generated the manual install XML with virt-install and defined the guest. Verified both the domain name and title using `virsh dumpxml --inactive`. Checked the RTD stage metadata, deployed a regular two-disk guest using the source folder, then created a separate template copy. The template disk names started with `Template_`; the deployed disks were `lab.qcow2` and `lab-2.qcow2` and had no inherited template title or status.
