# RTD Virtualization Workstation • User guide

## Start here

Use this guide alongside the workstation. Open **☰ → Help** or press **F1** outside a guest console. Search with **Ctrl+F**, select a topic on the left and click any screenshot to enlarge it. **Escape** clears the search or closes Help. The guide works offline.

### What do you want to do?

- [Make a first test VM](#build-your-first-lab-from-start-to-finish) · [Install or update Workstation](#install-launch-and-update)
- [Connect a server](#connect-an-ssh-host) · [Find a missing VM](#find-the-right-libvirt-inventory)
- [Choose storage](#prepare-storage-and-networks) · [Build a private network](#build-an-isolated-lab-network) · [Get an ISO](#choose-or-download-an-iso)
- [Edit unattended answers](#auto-unattend-editor) · [Install Linux automatically](#install-ubuntu-automatically) · [Install Windows 11](#install-windows-11) · [Boot an ISO manually](#boot-an-iso-manually)
- [Create a template](#create-a-template) · [Deploy or clone](#deploy-a-template-or-clone) · [Check a clone](#verify-a-new-clone)
- [Graphical console](#use-the-console-and-serial-port) · [SSH](#open-an-ssh-terminal) · [RDP](#connect-with-remote-desktop-rdp) · [USB and clipboard](#share-clipboard-usb-and-sound)
- [Change hardware](#change-existing-hardware) · [Attach a disk](#attach-a-data-disk) · [Attach or eject an ISO](#attach-an-iso-to-a-running-machine) · [Change boot order](#change-a-dvd-or-boot-order)
- [Roll back a change](#practise-a-snapshot-rollback) · [Back up a VM](#back-up-a-vm-before-making-changes) · [Recover a failed job](#track-tasks-and-recover-failures) · [Troubleshoot](#troubleshoot-common-problems)
- [Reuse a profile](#save-and-reuse-profiles) · [Run a guest script](#run-guest-setup-scripts) · [Use the CLI](#run-a-deployment-from-the-terminal)

Choose the home button or press **Ctrl+Home** in this window to return to this list.

### Your first ten minutes

1. Choose **Local Computer** if the VM will run here. Otherwise follow **Connect an SSH host**. The host supplies the CPU, RAM, disks and installer files. The guest is the machine you create on it.
2. Open **Storage pools** on that host and confirm an active pool has enough free space. Open **Networks** and check for an active network, or plan to use user networking.
3. For an unattended installation, open **☰ → Preferences** and set a guest password. To answer the installer questions yourself, skip this step.
4. Choose **New Virtual Machine**. Follow **Install Ubuntu automatically** or **Boot an ISO manually**. If you already have a prepared base machine, choose **Deploy Template** instead.
5. Press **F8** to follow Activity. Once the VM is running, select it and choose **Open Console**. Press **Ctrl+Alt** to release guest input.

![Overview with hosts, recent machines and templates](images/desktop.png)

**Before you begin:** This is an experimental workstation. Practice on disposable guests. Keep separate backups before changing hardware, restoring snapshots or cloning systems that contain real credentials.

## Build your first lab from start to finish

**Goal:** Build one disposable Ubuntu Server, confirm it works, then create a reusable copy. Use a unique name and an internet-connected lab network. Never reuse the writable disks of an existing machine. This example uses the local system connection; the same steps work on one connected SSH host.

### 1. Check the target

1. Choose **Local Computer**. Check that the URI is `qemu:///system` and that the host is connected. If not, follow [Find the right libvirt inventory](#find-the-right-libvirt-inventory).
2. Open **Storage pools**. Pick an active pool with room for a 40 GiB disk, installation media and a later independent copy. The example uses the original S size: 2 vCPUs and 4 GiB RAM. Check actual values because presets are editable.
3. Open **Networks**. Use an active NAT network with DHCP and internet access, not an isolated network. The installer needs package mirrors.

### 2. Create and observe

1. Open [installation defaults](#set-installation-defaults). Save a test account and a unique password reference. Add only a public SSH key.
2. Follow [Install Ubuntu automatically](#install-ubuntu-automatically) using `ubuntu-lab-01`. Before creating it, read the host, pool, network and account back from Review.
3. Press **F8**. Open the Deploy row to follow media preparation, then watch **Console**. Do not start a second installation because a download is slow. Wait for verification, not just **Running**.

### 3. Prove it works

1. Sign in through Console. Inside the guest run `hostname`, `ip -brief address` and `df -h /`. Look for the intended name, a non-loopback address and a mounted root filesystem.
2. If SSH is enabled, choose [SSH Terminal](#open-an-ssh-terminal) and check `hostname` again. The result should identify the guest, not the virtualization server.
3. Create a test file with `touch ~/lab-ready`. Shut down from the guest. Wait for **Stopped**, start it and verify `ls -l ~/lab-ready`. If installation restarts, [eject the DVD](#change-a-dvd-or-boot-order).
4. Remove the test file and any private data, then shut down. To repeat the exercise, use **Machine Actions → Create Template Copy** rather than renaming the original. Follow [Create a template](#create-a-template) and [Verify a new clone](#verify-a-new-clone).

**Stopping here?** Leave the test VM stopped. Removing its definition does not free the disk. See [Power, snapshots and removal](#power-snapshots-and-removal).

## RTD Admin Tools and macOS KVM

Use **Main Menu → Create macOS VM…** on the local system connection. Install RTD Core Admin Tools first. The launcher opens the existing GTK assistant as the desktop user and refreshes the inventory when it closes. It cannot target a remote or session libvirt connection. Defining a VM does not complete macOS Recovery.

New Linux presets in the wizard select **Guest admin tools → RTD · match preset**. Review the chosen profile before launching. The guest downloads RTD Setup from the current GitHub `main` branch, checks the installer against the fetched Git content and runs it as root. Choose **No RTD suite** to skip it. Existing profiles default to off. Minecraft presets retain their manager-only install when the suite is off. Custom answers, manual boot and Windows do not run the Linux installer.

On an automatic Linux desktop build with **Desktop** or **VDI** tools, Workstation signs in the configured account **once**, sets the RTD wallpaper and opens **RTD Software Bundles** as guest administrator without a password prompt. Anyone with console access can install software during that first session. Choose **Core only** or **No RTD suite** if that is inappropriate. Text servers never get automatic console login. Templates defer the interactive step until each clone starts normally.

### Finish setting up a Linux desktop

1. In **New Virtual Machine** or **Create Template**, select a Linux desktop preset (or Ubuntu Graphical Server) and **Guest admin tools → RTD · match preset**. Review the username and first-login notice. The guest needs network access to the package repositories and GitHub.
2. Follow **Activity → Open Console**. For a template, wait for the verified template to stop, then deploy it and start the clone. The isolated identity-reset boot does not count as a desktop login.
3. Wait for **RTD Software Bundles** to open automatically. The guest checks its network and packages first. Choose **Add software**, select applications or whole bundles, then **Review changes** and confirm. Older versions use **Install Bundles** or **Add Bundles to this computer**. Stay signed in while packages install. Closing the chooser skips bundle installation. Workstation checks desktop startup; it does not wait for your package choices.

![The Software Bundle Manager on Ubuntu with Install Bundles at the bottom left](images/guest-bundles.png)

To configure the desktop, choose **OEM setup** in RTD Software Bundles. Choose one system action, select **Review changes**, read the effects and choose **Apply**. Pending software selections, including failed packages, stay in the software tab. You do not need to discard them. OEM changes cannot be uninstalled like applications.

4. On first login, review **Choose OEM applications**. Theme Studio Plus! is selected by default; Virtualization Workstation is optional. Choose **Continue** to install or **Skip to bundles** to go straight to software selection. To change the appearance after installation, search the guest’s application overview for **RTD Theme Studio**, **plus-themes** or the older **RTD Plus! Theme Manager**, or open the **RTD** menu. Launch it as the desktop user, not with sudo. In GNOME choose **Plus! Themes**, select a theme and check which parts to apply. On Plasma the manager offers the KDE themes and opens System Settings.

**If a theme needs additional software:** Desktop builds prepare the GTK bindings and an archive reader inside the guest. If Theme Manager offers to install a missing package, review its name and approve the installation to continue. Shell and layout extensions may require signing out and back in. With an older manager that only reports a missing reader, repair RTD Setup inside the guest, then retry **Apply selected parts**. Do not run Theme Manager itself with sudo.

![GNOME Theme Manager with the Plus! Themes gallery and individual appearance choices](images/guest-plus.png)

5. Sign out or reboot. The normal sign-in screen returns; subsequent logins leave your wallpaper and bundle selections alone. To revisit bundle choices, open **RTD Software Bundles**. That is a normal launch and requires guest administrator authorization.

**Troubleshooting:** If the tools appeared but the desktop did not start, sign in and run `journalctl -b -u rtd-first-login.service -u rtd-first-bundles.service` in the guest. For wallpaper errors, check `journalctl --user -b`. Workstation reports a failed handoff rather than treating downloaded files as proof of desktop startup. On a previously installed desktop with the RTD suite, you can run `rtd-oem-bundle-manager` and `rtd-theme-studio` (older installations: `/opt/rtd/themes/plus-themes.sh --manager`) as the guest user without rebuilding. Updating Workstation does not change existing guest accounts or turn on automatic login in existing machines.

### Repair an existing SUSE VM

If Tumbleweed or Leap reached the desktop but RTD tools are missing, shortcuts are absent or GNOME asks for a locked Administrator account, you do not have to reinstall the OS. Use this only on your own VM, not a template or the virtualization host.

1. In the **guest**, check `cat /etc/rtd-bootstrap-status`. If it shows a failed step, read `sudo journalctl -b -u rtd-bootstrap.service`. Restore repository or network access and reboot to retry. If it says `complete`, the repair updates the managed suite without repeating automatic login.
2. Take a snapshot before repairing the guest. On the workstation open **☰ → Auto Unattend Editor**. Choose the guest's SUSE release, matching desktop preset, **RTD · match preset** and the existing username (check with `id -un` in the guest).
3. In **Preview** choose **repair-rtd.sh → Save Repair Script…**. Save it as `repair-rtd.sh`. Transfer just this script to the guest. If you have a repair ISO, [attach it to the running VM](#attach-an-iso-to-a-running-machine) instead and open the disc in the guest. The script contains no password, disk setup or custom post-install commands.
4. Sign in as the intended guest user, open a terminal in the folder containing the script and run `sudo bash ./repair-rtd.sh`. Enter that account’s login password. The repair does not change passwords, partitions or boot order.
5. **If RTD was already installed**, the script updates the suite from GitHub and repairs graphical administrator prompts. Sign out and back in. Press **Super+A** and look for the **RTD** folder, or search for **RTD Software Bundles**. If needed, run `bash /opt/rtd/core/_rtd_library --app-folder` as the GNOME desktop user, without sudo. Later authentication prompts should name that user, not root.
6. **If setup never ran**, save your work and reboot the guest with network access. A desktop preset signs in **once** and opens the privileged bundle picker. Keep the console private. The next boot should return to normal sign-in.

The optional **Arc GTK theme** is separate from the Arc icons supplied by Theme Studio. Tumbleweed uses `gtk3-metatheme-arc` when available. Choose **RAR extraction** for Unarchiver, and **Extension Manager** for the SUSE package. If AppIndicator came from GNOME Extensions, sign out and back in before enabling it in Extensions.

![Tumbleweed GNOME after repair, showing RTD Software Bundles next to the openSUSE welcome window](images/guest-tumbleweed.png)

GNOME can open its overview on first login. Select **Software Bundles** on the left of the openSUSE welcome window to continue.

### Repair a tools-only Ubuntu desktop

If you want the complete first-login experience on a previously built **Ubuntu GNOME VM**, take a snapshot first. This is optional and enables one automatic sign-in on the next boot. Do not run these commands on the virtualization host, a shared desktop or a template.

1. Copy `rtd_vw/guest_setup.py` from the updated Workstation checkout to the affected guest. Sign in as the guest account that should receive the setup and open a terminal in the folder containing the copy.
2. Check that `cat /var/lib/rtd/components-ready` says `desktop` or `vdi`. If it does not, this procedure is not for that machine.
3. In the **guest** terminal, run:

```bash
sudo bash /opt/rtd/rtd-me.sh.cmd --auto --components core,desktop --profile desktop --handoff workstation
sudo install -Dm644 guest_setup.py /usr/local/lib/rtd-workstation/guest_setup.py
sudo python3 -I /usr/local/lib/rtd-workstation/guest_setup.py stage "$(id -un)" ubuntu-gnome machine installer
```

4. If every command succeeded, reboot the guest. Setup prepares the guest without a factory account. The final command stages the graphical login. If first login was already consumed, use the existing application shortcuts instead of deleting the marker.

## Install, launch and update

### Install from a checkout

1. Open a terminal in the project directory on a supported x86-64 Debian, Fedora or SUSE family system. Run `./install.sh --check` to inspect the local runtime without installing anything.
2. To install for all users, run `sudo ./install.sh`. The installer uses your distribution's package manager. Its progress bar counts phases, not elapsed time. Wait for the final menu entry path.
3. Search the GNOME or KDE application menu for **RTD Virtualization Workstation**. Start it as your normal desktop user, never as root.
4. If you prefer to run from the checkout, use `./rtd-workstation` instead. It checks the desktop runtime and local tools. If any are missing, the launcher can offer a repair. Review the installer location and approve only a trusted checkout. Declining leaves the system unchanged. Missing core bindings prevent startup.
5. To update a checkout installation, close the application, update the checkout, then run the installer again from that checkout. Do not run the installation from inside its destination.

### Follow installation progress

The installer uses Zenity when it can open a desktop window. Otherwise it tries **dialog** in the terminal, then falls back to a text progress bar and a list of remaining steps. No extra software is required for progress reporting.

![Zenity installer with a retro workstation illustration and two of five steps complete](images/installer-zenity.png)

The heading shows the current step. Boxes are checked automatically when each step finishes. The segmented bar shows overall progress: two of five completed steps means 40%, even if one step takes longer than the others. The illustration and colors apply only to this installer window. Keep the terminal open for package prompts and the final installation paths. Closing the progress window does not cancel the installation. If a step fails, the terminal shows the failed step and diagnostic output.

### Repair dependencies

Run `./install.sh --check` to diagnose missing components without changing the system. Run `sudo ./install.sh --repair` from the checkout or `sudo /opt/rtd-virtualization-workstation/install.sh --repair` for a script installation. This reruns dependency setup and verification without copying application code or replacing the menu entry. The installer also attempts to install Remmina and its RDP plugin. If your repositories lack the optional client, other features remain usable. For a Debian package installation, use the system package manager to repair its dependencies.

### Install from a standalone script

1. Open a terminal in a fresh directory, not an old checkout. Download the installer with `curl -fL https://raw.githubusercontent.com/vonschutter/RTD-Virtualization-Workstation/master/install.sh -o install.sh`. With wget instead, run `wget -O install.sh https://raw.githubusercontent.com/vonschutter/RTD-Virtualization-Workstation/master/install.sh`.
2. Stop on any download error. Review the file with `less install.sh` and check `bash install.sh --help`. Replace old saved scripts that still default to a fixed revision.
3. Run `bash install.sh`. A standalone script installs Git and CA certificates if needed, fetches the latest commit on **master** into a temporary directory, prints the commit ID and requests administrator privileges for installation. Wait for the final menu entry path.
4. To choose a specific source version instead, use `bash install.sh --revision FULL_COMMIT_ID` with a trusted 40-character commit ID. A mismatch stops the installation. Running from a checkout uses local files unless you specify `--revision` or use `--development` to fetch master.
5. Launch **RTD Virtualization Workstation** from the menu as your normal user. To confirm the installed copy is complete, run `/opt/rtd-virtualization-workstation/install.sh --check` and open **Help**. To update a standalone installation, close the app and repeat the download and installation using a fresh script.

### Find the right command

- The checkout installer puts the launcher at `/opt/rtd-virtualization-workstation/rtd-workstation`. To check that installation use `/opt/rtd-virtualization-workstation/install.sh --check`.
- With the Debian package, use `rtd-workstation` to open the desktop or `rtd-vw --help` for the command line.
- Installing the desktop does not prepare a remote host, grant libvirt permissions, create pools or start host services. If the desktop opens but no guests appear, check the host connection and scope.

### Uninstall or purge

1. Close Workstation. If you installed a Debian package, remove it with your package manager instead of the script.
2. Open a terminal in your checkout or download the current installer separately. You can remove an older installation without reinstalling.
3. Run `sudo ./install.sh --uninstall` to remove the program and menu shortcut but keep prerequisites.
4. For a full removal, shut down guests first and run `sudo ./install.sh --purge` instead. You can also run this later from a separate installer copy. It removes the private Python environment, Ubuntu verification key and newly installed packages recorded by the installer, potentially including QEMU and libvirt.

Neither option targets VM disks or personal preferences. Packages already present or installed before tracking began are left alone. Avoid other package changes during installation because tracking compares package inventories. If other software requires a tracked package, review the dependency error before retrying purge. Use uninstall alone if you still need the virtualization tools.

## Find machines and hosts

1. Select **Overview** for recent machines and host summaries. Select a host name or **Manage** to see that host's machines and resources.
2. Press **Ctrl+F** in the main window. Type part of a machine name, host display name or state, such as `Stopped`. Clear the query to restore the full inventory. **F9** shows or hides the sidebar.
3. Select a machine in the sidebar. Choose **Overview**, **Console** or **Snapshots** above the machine display. Use **Views** in the header to switch between open machines and SSH sessions, or **Close View**. Check the host name and VM name in the header before using the three-dot **Machine Actions** menu. Two hosts can have identically named machines.
4. Right-click a machine and choose **Toggle Favorite** to pin it. Choose it again to remove the favorite. A template belongs under **Templates** instead of the ordinary machine list.
5. On the machine's **Overview**, review the allocation and CPU chart. Enter a note such as the purpose of the guest and choose **Save notes**. Do not record passwords here.

![A Debian VM with SSH available and no RDP button, plus processor usage and notes](images/machine.png)

### Why is an SSH or RDP button missing?

When you select a running guest, Workstation checks whether the SSH and Remote Desktop ports accept connections. The overview and console toolbar show only the reachable shortcuts. An open SSH terminal remains accessible without another login.

- If the VM is still starting, wait for networking and select it again or press **F5** outside the console. Workstation does not continuously poll guest ports.
- For a custom port, different network interface or SSH alias, use **Machine Actions** or right-click the guest and choose **SSH Terminal…** or **Remote Desktop (RDP)…**. These menu entries remain available even if detection fails.
- By default, the check uses the first suggested address, TCP 22 for SSH and TCP 3389 for RDP. Saved settings override these defaults. For a private guest the check runs from the virtualization host unless you selected a direct connection.
- A responding port is not a verified identity. Check the SSH fingerprint or desktop certificate before signing in. The quick check does not send guest credentials.

**Reading the icons:** A computer represents the local host and a server represents another host. Colored badges indicate known operating systems. A folded corner identifies a template. A generic VM badge means the OS could not be identified.

### Read host resource graphs

Choose **Overview** to compare hosts, or select **Local Computer** or a remote host to focus on it. The graphs show the last minute, with a new sample every two seconds. Each graph uses a fixed 0–100% scale.

- **CPU** shows how busy all logical processors were during the previous interval. Allow two samples for the first percentage. Waiting for disk I/O is not counted as CPU work.
- **Memory** shows used RAM out of total RAM. Linux counts reclaimable memory as available, so filesystem caches do not appear as exhausted RAM.
- **Disk** shows used space out of total capacity on the filesystem containing the default VM disk folder, not disk transfer speed. Hover to see the path. With no default directory pool, the host root filesystem is shown. If a custom location is unavailable, the graph does not silently substitute another disk.

A dash means no reading, not zero usage. Workstation retries failed connections. Switching to a VM or terminal pauses dashboard sampling; this does not stop VMs or installations.

![Selected host with CPU, memory and disk history](images/host-status.png)

## Connect an SSH host

### Prepare the target

1. Confirm the remote account can use libvirt. Remote ISO browsing and SPICE/VNC consoles need Python 3.6+ and system libvirt Python bindings with graphics support. For provisioning, check Python 3.11 or later, the libvirt Python bindings, virt-install, osinfo-db, xorriso, cpio and the required signing keys on that host.
2. In a terminal, connect with your usual SSH command, for example `ssh alex@kvmserver1`. Verify the host fingerprint through a trusted channel before accepting it. Set up your SSH agent or SSH configuration so another connection does not require a password.
3. Check unattended access with `ssh -o BatchMode=yes alex@kvmserver1 virsh -c qemu:///system list --all`. Substitute your actual login and host. Resolve authentication or permission errors before continuing.

### Add it to the sidebar

1. Select **Add Host**. Set **Friendly alias** to a unique short name such as `lab`. Set **Hostname or SSH alias** to `kvmserver1` and **Username** to `alex`, or use an SSH alias that supplies the login.
2. Leave the port blank for your SSH default. Choose **system** for the host-wide libvirt inventory or **session** for machines owned by the SSH user. These inventories are separate.
3. Leave **Override libvirt URI** blank unless you intend to replace those connection settings. For a second local connection to your personal inventory, use a new alias and `qemu:///session` as the override.
4. Choose **Test and add**. Select the new host, check the URI and inspect its storage pools. If the inventory is unexpectedly empty, verify the scope and account.
5. On the remote host page, choose **SSH Terminal** for a shell on the virtualization server. This is not a guest terminal. **Disconnect** closes workstation access without shutting down guests. Choose **Connect** to return.

![Adding an SSH server named lab on a nonstandard port, using the system inventory](images/add-host.png)

**Example:** For the screenshot, substitute your server for `lab.example`. Test with `ssh -p 2222 alex@lab.example`, then repeat with `ssh -p 2222 -o BatchMode=yes alex@lab.example virsh -c qemu:///system list --all`. Port 2222 is an example, not the default.

### Edit a saved connection

1. Select the host and choose **Edit Connection…**, or right-click its sidebar entry. This works even when the host is offline.
2. To rename the sidebar entry, change **Server name** (for example, from `kvmserver1` to `isis`) and choose **Save Name**. This works offline and leaves open consoles and the SSH destination unchanged.
3. To change the destination, enter a hostname, SSH alias, IPv4 or IPv6 address. Leave the SSH username or port blank to use your SSH defaults. For a local connection, only the libvirt scope is editable.
4. Choose **Test and Connect** to check access before saving. A failed test leaves the saved connection unchanged. If SSH reports a changed host key, verify the new fingerprint with the host administrator before updating your trusted keys.
5. Alternatively, choose **Save Offline** to save without contacting the host. Choose **Connect** when it is reachable.

The original alias remains the internal identifier for saved profiles. If you also change the destination, profiles will use the new destination. Earlier tasks retain their original connection. If asked to close open consoles and SSH terminals, finish any shell work first. Closing the views does not shut down VMs. **Disconnect** also closes this host’s serial and SSH terminals after confirmation. Save shell work first. Detached jobs continue on the target; reconnect to resume monitoring.

![Edit Connection with a sample SSH endpoint](images/edit-connection.png)

## Find the right libvirt inventory

**Symptom:** A VM appears in virt-manager but not in Workstation, or the host looks empty.

1. Clear the inventory filter. Expand the host and **Templates**. A name beginning with Template or a template marker can put the guest in the template group.
2. Select the host. Read its URI. A local system connection and the current user's session are independent inventories. A remote session is owned by the SSH login, not by the user sitting at the workstation.
3. On the machine running the hypervisor, compare `virsh -c qemu:///system list --all` and `virsh -c qemu:///session list --all` as the intended account. Do not use sudo for the session comparison: that changes the user.
4. If the VM is in the other inventory, use **Add Host** with a separate alias such as `local-session` and **Override libvirt URI** set to `qemu:///session`. For remote guests choose the matching account and scope in [Add Host](#connect-an-ssh-host). Do not recreate the disk.
5. Press **F5**. Open the VM's Overview and compare its UUID with `virsh -c qemu:///system domuuid ubuntu-lab-01`, substituting the correct scope and name. The UUID is a better check than the name alone.

**Still empty?** Read the SSH error in **Details**. Confirm that the same login can access libvirt without an interactive privilege prompt. Connection labels can differ from hostnames.

## Prepare storage and networks

### Configure the local VM host

1. Open **☰ → Preferences → Local VM Host**. Connect **Local Computer** to change its disk folder and network, even when a remote VM is selected.
2. **VM definitions** is the local folder for **Save Profile**, **Open Profile** and **Export Profile**. It defaults to `~/.local/share/rtd-vw/profiles` unless XDG data storage is customized. The workstation also writes a private `rtd-<UUID>.xml` copy (or `Template_…-<UUID>.xml` for a template) after local creation, cloning or hardware edits. Libvirt manages the active definitions. Editing or deleting a copy does not change the VM. These copies are not disk backups.
3. Under **Local storage → VM disk files (.qcow2)**, replace `/var/lib/libvirt/images` with a folder such as `~/Virtual Machines/Disks`, or click **Browse** to choose a folder on another drive. Use a dedicated folder, not your whole home directory. Click **Save**, then **Use Folder** if prompted. Workstation creates a missing folder and registers it with libvirt. This is the default for new local disks and clones. Templates use it unless you choose a separate location under **☰ → Storage Locations**. Existing files are not moved; keep external drives mounted at the same path.
4. **Bootable ISOs** is the destination for local downloads and **Media Manager → Add ISO**. Use **Browse** or type an absolute path or a path starting with `~/`. Save creates missing folders and checks new paths for write access.
5. Under **Default network**, choose **Automatic**, **User networking** or an active virtual network. Click **Save** and open a new creation wizard. Existing machines, disks and files are not moved. To use a profile from the old folder, choose **Import Profile** and save it again.

![Local VM Host preferences showing VM definitions, disk files, bootable ISOs and networking](images/local-host.png)

### Store machines and templates in your home folder

1. Open **☰ → Storage Locations**. Choose the host and either **Virtual machines** or **Templates**. Defaults are independent for each host connection and type. This changes new deployments only; it does not move existing disks.
2. Select an active pool by path and free space, or choose **Create a folder in my home**. The home folder belongs to the account on the selected host, including the SSH login for a remote host.
3. For home storage, accept **Virtual Machines** or **Virtual Templates**, or choose a dedicated empty folder name and a unique pool name. Workstation creates the directory, starts the pool and enables autostart.
4. On a system connection, review the access prompt. Workstation uses the QEMU account reported by libvirt and grants directory traversal only, not directory listing. The host needs `getfacl` and `setfacl`. Host security policy and encrypted home mounts can still restrict access; use an existing permitted pool or a session connection where appropriate.
5. In **New Virtual Machine** or **Create Template**, check **Resources → Storage Location**. Clear **Remember** for a one-time choice. Saved profiles keep their explicit pool. When deploying a template, choose **Store disks in** to place the full copy in another directory pool.

### Create a directory pool

1. Select the intended host and choose **Storage pools**. If an active directory pool already has sufficient space, reuse it. Include room for media copies, extra disks and later snapshots.
2. Otherwise prepare an existing directory on the target with suitable libvirt access. Choose **New Pool**, supply a unique name and the absolute directory path on the host, then choose **Define**.
3. Choose **Start** if the pool is inactive. Enable automatic start if you want it available after a host reboot. Refresh and check free space.
4. Use **Volumes** to inspect storage. **New Volume** creates a separate QCOW2 volume; the new machine assistant creates its own primary disk, so you normally do not need to preallocate one.

![The images pool is active with capacity available; lab-data must be started before use](images/pools.png)

### Choose connectivity

1. For a simple session guest, select **User networking** in Resources. This provides outbound connectivity without configuring a host bridge. It does not make the guest directly reachable from your LAN.
2. For host-managed networking, open **Networks → New Network**. Give the network a unique name. Choose **nat** for outbound access or **isolated** for a private lab without normal internet access.
3. For NAT or isolated mode enter a non-overlapping IPv4 subnet such as `192.168.125.0/24`. For **bridge** enter the name of an existing host bridge instead, such as `br0`. Do not enter a subnet in bridge mode.
4. Choose **Define**, start the network if needed, and optionally enable automatic start. In the assistant choose **Virtual network** and the network name. For a direct bridge connection choose **Host bridge** and the bridge name.
5. If installation needs packages from the internet, confirm the guest can reach DNS and package mirrors. An isolated network is usually unsuitable for a network installer.

## Build an isolated lab network

**Goal:** Put two disposable guests on the same virtual switch without providing normal internet forwarding. Finish package installation first. Keep a working console, since changing the NIC may break SSH or RDP.

1. Select the target host and open **Networks → New Network…**. Enter `lab`, choose `isolated` and enter an unused subnet such as `192.168.125.0/24`. Check LAN, VPN and existing libvirt routes first. Use a network address, not a single host IP.

![Defining an isolated network named lab](images/create-network.png)

2. Choose **Define** and **Refresh**. If the card says **Inactive**, click **Start**. Enable **Autostart** if the network should come up when the host reboots. Use **View XML** to confirm the bridge, subnet and DHCP range.

![The new lab network is defined but not yet active](images/networks.png)

3. Shut down the first VM. Open **Overview → Settings → Network → Change Settings…**. Choose `network`, enter `lab` in **Network or bridge** and leave the existing adapter model unless its driver needs changing. Apply the device edit, then **Apply** the VM settings. Repeat for the second VM on the same host.

![Connecting a VirtIO network adapter to lab](images/network-adapter.png)

4. Start both VMs and sign in through Console. Run `ip -brief address` on Linux or `ipconfig` on Windows. The addresses should be different and on the chosen subnet. Test an application you control between the two guests. A guest firewall may reject ping.
5. Check every other NIC. A second adapter on NAT or a bridge can still provide outside access. Isolation does not prevent communication with the host. To restore normal access, shut down and change the adapter back to its original network.

**If startup fails:** Confirm the network is active on this host and the exact name matches. A bridge connection expects an existing host bridge, not the name of a libvirt network.

## Set installation defaults

1. Open the upper-right **☰ → Preferences → Auto Install**. Choose a non-root guest username and a credential name such as `lab-guest`. This is a guest account, not the SSH host login.
2. Enter the password twice. Leave both password fields blank to keep an existing keyring entry. A new credential name with no stored password must be set before automatic installation.
3. Set language, keyboard and time zone. For example, use `en_US.UTF-8`, `us` and `Etc/UTC`. For Swedish settings try `sv_SE.UTF-8`, `se` and `Europe/Stockholm` with compatible guest media.
4. Under **Keys & Commands**, paste one OpenSSH public key per line, for example the contents of your `id_ed25519.pub` file. Never paste the private key. Linux answers use these keys.
5. Enter optional Linux Bash or Windows PowerShell commands in their respective boxes. Leave them empty if no setup is needed. Commands are stored as text and run with administrative privileges after guest verification. Never put secrets in them.
6. Choose **Save**, then open a new assistant to check the defaults. Changes apply across hosts to new drafts. A saved profile keeps its own values, but changing a password under an existing credential name affects every profile that uses that name.

![Auto Install preferences and keyring credential fields](images/preferences.png)

**For a one-off change:** Edit Account & Setup in the assistant. Choose **Set Password** with a different credential name to avoid replacing a shared password.

## Save or replace a guest password

1. Unlock the desktop keyring. Choose **☰ → Credentials…**. Enter a recognizable credential name such as `lab-login`, then type the password twice. The screenshot deliberately shows empty password fields.
2. Choose **Save**. If a replacement prompt appears, check which other profiles use that name. To keep their existing password, cancel and use a new name.

![Saving a named password in the desktop keyring](images/credentials.png)

3. In the creation assistant, open **Account & Setup**. Choose the saved password reference, or use **Set Password…** to create another. Verify the name on Review. To use it for all new drafts, set **Credential name** in [installation defaults](#set-installation-defaults).
4. Reopen the profile and check that only a reference such as `keyring://rtd/lab-login` is present. On another workstation create the same keyring name before deployment.

**Changing an existing login:** Saving a password here does not change an installed VM. Sign in to that guest and use its account tools, for example `passwd` on Linux. A profile, a template and a live guest are separate things.

## Choose or download an ISO

### Use the host's ISO store

1. Open **☰ → Media Manager** and choose a connected host by its sidebar display name. This may differ from the internal alias used by the CLI and saved profiles. The list shows readable ISO images on that host. Select a row to see its full path or choose **Calculate SHA-256**. Use **Refresh** after adding files outside Workstation.
2. Choose **Add ISO** to copy a local ISO to the selected host. The target checks the transfer digest before publishing the file. Existing files are never overwritten. For a remote host, the copy uses the same verified SSH connection as deployment.
3. Choose **Download** to fetch an official installer. Follow the job in **Activity**. Pause, resume and cancel apply to standalone downloads, not an installation in progress.
4. In the creation assistant, leave **Find or download the verified official installer** enabled. Workstation checks the release checksum and looks first in `/var/lib/libvirt/boot`, then in the configured local ISO folder and `~/Virtual-DVDs/Downloaded` on the target. It also checks the spelling `Donloaded` and the older private cache. A filename alone is not proof of a match. Missing verified images download to the chosen local folder or, by default and on SSH hosts, `~/Virtual-DVDs/Downloaded`.
5. **Release** suggests the newest published stable version for supported catalogs. Choose another release, such as Ubuntu 26.04 LTS, to stay on that series. Edited values, pinned recipes and saved profiles take priority. If a catalog is unreachable, the picker has built-in suggestions; Activity identifies any previously verified build used offline.

![Media Manager with boot pool and home directory images](images/media.png)

### Clean up installation copies

1. On a system connection, finish or abandon the installation and shut down the guest. Keep the DVD attached until all installer stages are complete.
2. Open **☰ → Media Manager**, select the original host and choose **Clean Up Staged Media…**. Select the guest’s installer or answer copy and choose **Review**.
3. Check the exact path and guest. **Delete Copy** can eject that copy from the original stopped guest and remove it from the pool. It is not a general disk or ISO deletion tool.
4. An active worker, different guest, snapshot, saved state or changed file can block cleanup. Check **Activity** and the guest’s storage before trying again. Only copies with ownership receipts from this version are tracked. Do not delete unrecognized files by name.

### Supply your own media

1. Obtain the installer and its trusted SHA-256 digest from the publisher. Use an installer image, not a live desktop image, for the built-in server automation.
2. Clear the official installer option. Choose **Media Manager → Use ISO** for an image already on the host, **Choose ISO** for a local host, or enter an absolute target path or HTTPS URL. **Add ISO** copies an image to a remote host first.
3. Compare the calculated **SHA-256** with the publisher’s digest. A transfer checksum alone does not establish authenticity. Check the release and installer type before continuing.
4. Official catalogs cover Ubuntu Server and Desktop, Debian netinst, Fedora Server DVD, openSUSE Leap and Tumbleweed. Supply licensed SLES or Windows media yourself. A catalog entry does not imply a fully tested unattended installation.

## Auto Unattend Editor

Under **Language & location**, select the locale, keyboard layout and time zone from the lists. Imported values remain available even if this host lacks the matching locale. Windows lists use the identifiers supported by its answer file. New automatic Linux builds default to matching RTD tools, including without a preset. Select **No RTD suite** to opt out.

Open **☰ → Auto Unattend Editor** to prepare answers before connecting to a host. To change only the current VM or template, select **Auto install** in the creation assistant and click **Auto Unattend Editor**. You can reopen it from **Account & Setup** or **Review**.

### Prepare a Debian GNOME desktop

1. In the main-menu editor choose **Debian**, release **13** and the **Debian · GNOME** preset. Give the machine a name. The right pane shows the generated **preseed.cfg**. In the assistant, the OS and preset come from the Machine step instead.
2. Use the menu beside **Settings** to jump to **Guest account**. Set the username, full name and group. Select a saved credential, or enter a new credential name and matching passwords. Empty password fields keep the reference. Replacing a shared password affects every profile that uses it.
3. At **System disk**, choose the size, format, bus, firmware and supported partitioning scheme. Debian offers a single partition, separate /home or guided LVM. These are instructions for a new guest disk, not a way to resize a running VM. Automatic setup can erase the target disk.

![Auto Unattend Editor showing Debian GNOME settings beside a redacted Preseed preview](images/auto-unattend.png)

4. Set the locale, keyboard and time zone. Under **SSH public keys**, paste one public key per line or use **Add Local Keys** to import supported public keys from ~/.ssh. Do not paste private keys.
5. Under **Software & automation**, enter extra packages separated by spaces and any post-install commands. Use Bash on Linux or PowerShell on Windows. Commands are stored as plain text and run separately through the guest agent after verification. Review them before approving execution.
6. In **Preview**, switch between the native answer, RTD guest setup and post-install commands when present. The answer changes with the OS: Ubuntu cloud-config, Debian/Kali/Zorin Preseed, Fedora/RHEL Kickstart, openSUSE Leap 16 Agama JSON, other supported SUSE AutoYaST XML, or Windows Autounattend XML. Virtual disk size and format are applied by the host, so they need not appear in the installer file.

![Disk layout and local key controls with the separate post-install Bash preview](images/auto-unattend-disk.png)

### Apply, save or customize

- **Use in New VM** takes the current settings, including the machine name, release and preset, into the creation assistant. Check the target host and media. It does not start installation or change your defaults.
- **Save Defaults** shares the account, public keys, locale and command lists with Preferences. Disk settings, packages and tool choices are specific to the selected OS. Save changes for one OS before closing the editor. Existing profiles are not rewritten.
- **Apply to Machine** updates just the open VM or template draft. A new named credential is saved in the keyring, not in the draft.
- **Save Draft** writes the full selected document, including embedded data, with owner-only permissions. **Edit Copy** lets you edit the full text before saving it separately. The preview does not fetch stored passwords. Do not deploy a draft containing [REDACTED]. Credentials in custom files are your responsibility; the editor does not substitute the keyring password into a custom file.
- To use a complete custom answer, select **Custom Answer File** on the Machine step. **Edit Custom Answer** changes the copy in memory, not the original file. **Use Built-in** restores generated answers. A custom answer replaces built-in setup; review it before granting trust.

### Debian stops at “Failed to run preseeded command”

An older installer could ask APT to update from a netinst CD-ROM while fetching Git. If the installer log reports a missing CD-ROM Release file, use an updated Workstation build to generate a fresh answer. The current generator requests curl and CA certificates during package installation. It downloads only the Setup launcher, which manages Git, Python and the selected RTD components. It also disables CD-ROM entries for later package updates. An answer already injected into a running installer is not changed by updating Workstation. Keep the existing guest disk if you need to recover it.

On a successful desktop build, check **Activity** and open the console. Debian can show its welcome tour above RTD Software Bundles. Choose **Skip** to see the dashboard. Subsequent boots return to the sign-in screen.

![RTD Software Bundle Manager after automatic installation on Debian 13.8 GNOME](images/debian-first-login.png)

## Install Ubuntu automatically

This walkthrough creates a regular Ubuntu Server guest. Use a disposable machine and a network with access to the package mirrors.

1. Choose **New Virtual Machine** or press **Ctrl+N**. Confirm the host, set **Create as** to **Virtual machine**, and give it a unique name such as `ubuntu-lab-01`.
2. Choose **Ubuntu**, release `24.04`, and **Auto install**. Leave verified official media enabled. Keep the built-in definition and choose **Next**.
3. Under **Resources**, try **S** if the host has enough capacity. The original S preset uses 2 vCPUs, 4096 MiB of memory and a 40 GiB disk. Check the active pool and choose an internet-connected network.
4. Under **Account & Setup**, confirm the username and saved password name. Use **Set Password** if needed. Add public keys or commands for this guest. Expand **Localization, Packages & Snapshot** to change those options.
5. On **Review**, check the target, media, disk sizes, network and user. Use **Edit** beside a section to correct it. **View Redacted Configuration** lets you inspect the generated plan without the guest password.
6. Choose **Create Virtual Machine** once. Review any scripts before granting trust. The live progress window shows preparation and download events. The console opens automatically when the guest starts.
7. If you chose **Run in Background**, return to **Activity** and choose the deployment, then **Open Console**. Wait for Activity to report verification, then sign in with the guest account. A running VM alone does not mean installation has finished.

![Account, SSH keys and commands for one installation](images/account.png)

**Try Debian instead:** Choose Debian 13 and the official netinst image. Keep internet access available throughout package installation. The assistant generates Preseed rather than Ubuntu cloud-config.

### Prepare for an unattended installation

- Use an installer image, not a live desktop image, for Fedora and Kali. Fedora uses the Server DVD and its matching Everything repository for desktop and SPICE packages. Kali uses the full installer and its rolling archive. Zorin Core needs the Ubiquity installer.
- Keep DHCP, DNS and internet access available for package installation. Tumbleweed uses the OSS repository for packages missing from the DVD. An unreachable mirror or an unavailable package can still fail the installation.
- Allow Workstation to manage the SUSE DVD. With RTD tools selected, AutoYaST and Agama stage setup on disk. The first boot downloads the tools before the desktop appears; follow **Activity** for progress. AutoYaST without RTD tools still needs the DVD for stage two. Tumbleweed can disable guest-agent command execution: built-in RTD setup and verification do not need it, but separate post-install commands and scripts do.
- For RHEL, SLES or Windows, use licensed installation media. The built-in workflow asks you to confirm the guest OS license once per deployment, **before** it starts. Cancel if you have not reviewed or accepted the applicable terms. Use the full SLES 15 offline image; register the installed system separately. For RHEL use a full installation DVD.
- Custom answers replace these defaults and must handle installation, licenses, and guest-agent setup themselves. Watch **Activity** until verification succeeds.

## Install Windows 11

**Before starting:** Use licensed x64 media and a host with appropriate CPU support. See [Check processor compatibility](#check-processor-compatibility). Manual installation is also available through [Boot an ISO manually](#boot-an-iso-manually).

1. Open **Media Manager**, select the destination host, and import the Windows ISO. Compare its SHA-256 with the publisher's value. Make the matching virtio-win ISO available on the same host.
2. Choose **New Virtual Machine**. Select Windows, version 11 and **Auto install**. Choose the verified ISO. Use a non-template name such as `win11-lab-01` or create the Windows 11 VDI preset in Template Manager.
3. In **Resources → Advanced Hardware**, check the settings below. In **Account & Setup**, select a named keyring password. Review the selected edition and license before submission.

### Supply the Windows installation details

1. Use a matching x64 installation ISO and a keyring password, not a Linux hash. Choose **SATA** and **e1000e**. Windows 11 also needs Secure Boot, a TPM, 2 vCPUs, at least 4 GiB RAM and a 64 GiB disk.
2. On the host, make a trusted virtio-win ISO readable by the deployment account. Check the edition index on your Windows media, for example with `wiminfo /path/to/sources/install.wim` on mounted media (or use `install.esd`). Index numbers vary between releases.
3. On submission enter the index, the absolute path to the virtio-win ISO **on the VM host**, and a matching setup key if required. The installer uses the serial driver and QEMU guest agent from that ISO, not the entire driver suite. It keeps the answer CD attached through Windows setup.
4. Confirm the license only if authorized. The index, setup key and license choice are not saved to the profile. Protect installation media: the temporary answer contains a reversible password and any supplied product key. Activation, media-specific boot prompts and organization enrollment are not automated.
5. For CLI deployments use `--accept-license`, `--windows-index N` and `--virtio-iso /path/to/virtio-win.iso`. To supply a setup key, use `--windows-key-stdin` and pipe it from a secret manager, not a command-line argument.

![Windows media prompt with an example index and host path. Read the correct index from your own ISO; do not assume 6.](images/windows-media.png)

### Check the first boot

1. Watch Console through reboots. Let the installed drive start rather than pressing a key to boot the DVD again.
2. After verification, sign in. Use `msinfo32` to check the firmware and Secure Boot state, `tpm.msc` for the TPM and Device Manager for missing drivers. Resolve licensing and updates inside Windows.
3. For desktop resizing, install the SPICE guest components separately. For [RDP](#connect-with-remote-desktop-rdp), confirm that the edition can host it and enable Remote Desktop inside Windows. These are different services.

## Boot an ISO manually

1. Choose **New Virtual Machine**, confirm the host and guest name, and choose the OS and release. Select **Boot ISO · interactive setup**.
2. Use official media or supply the ISO and trusted checksum. Review the hardware, storage pool and network. For Windows 11 check Secure Boot, TPM, SATA storage and an adapter supported by your media.
3. Continue to **Review**. The assistant skips Account & Setup because it will not send passwords, answer files, post-install jobs or a baseline snapshot request.
4. Choose **Create Virtual Machine** and wait for the console to open. Click the display to direct the keyboard to the guest. Follow the guest installer's prompts, including account and disk selection.
5. Complete reboots in the console. If prompted to boot from the installer again, let the installed disk boot instead. Check that the installer is no longer mounted before reusing the machine as a template.
6. Log in and verify the OS yourself. Install the QEMU guest agent for later managed automation and the SPICE agent for supported graphical integration.

![Interactive Debian installer in the SPICE console](images/console.png)

**Success means something different here:** A completed launch task confirms installer startup, not a working installed OS. If a staged ISO remains on a system pool, check all disk references before removing any files.

## Use a custom answer file

### Match the installer format

- Ubuntu Server or Ubuntu Desktop 24.04 and newer: cloud-config `user-data` containing an autoinstall section.
- Debian: `preseed.cfg`. Fedora Server DVD: `kickstart.cfg`.
- Leap 15.6 and SLES 15: `autoyast.xml`. Leap 16.x: Agama `agama.json`.
- Windows: `Autounattend.xml`. Windows Setup may still request edition selection or licensing. Encoded Windows passwords are reversible, not encrypted.

### Override a single installation

1. Select the correct OS, release, installer and **Auto install** first. Review the file yourself, especially disk selection, account creation, repositories and commands. An answer can erase guest disks and execute privileged code.
2. Make sure the file installs and starts the QEMU guest agent. Without it, automatic verification can time out even when the guest boots.
3. Choose **Custom Answer File** and select a nonempty UTF-8 text file of at most 1 MiB on the desktop. The assistant reads that version now. If you edit it later, select it again.
4. Confirm the displayed filename. The custom file replaces the built-in answer, account defaults and setup jobs. The account page is skipped. Changing OS, version or mode clears the selection. **Use Built-in** restores normal setup.
5. Review the target hardware and confirm trust only if you recognize the answer. The custom content is not exported to YAML. Protect the original and any staged installer media.
6. Follow Activity and the console. Fedora, SUSE and Windows automation is experimental. Custom Windows answers must install a compatible VirtIO serial driver and QEMU guest agent.

## Check processor compatibility

### Why does Windows Update reject my processor?

1. Select the **host** in the sidebar and choose **Processor Compatibility…** below its resource graphs. The first line is the physical processor name reported by Linux. The KVM host model is the virtual model libvirt can expose. These names can differ.
2. Select the **VM → Overview → Processor Compatibility…**. If prompted, leave **Compare with** on **Current host only** and choose **Check**. The report works while the VM is running. It shows the running CPU and any different next-boot configuration.
3. Check the Windows 11 section for the host family, CPU instructions, vCPU count, memory, first disk, TPM 2.0 and Secure Boot capability. Confirm that the first disk is the Windows disk. A configured device is not proof that Windows is using it. In Windows, run **msinfo32** for the processor, BIOS mode and Secure Boot state, and **tpm.msc** for the TPM version.
4. If the physical processor is too old, adding cores or changing the virtual model cannot make it supported. For example, a fourth-generation Intel Core remains outside the listed families even with host passthrough. Compare a newer host instead. If only guest features are missing, check the selected CPU model and any disabled instructions.

This is a preliminary x64 check, not a guarantee of an upgrade. It recognizes common Intel Core and AMD Ryzen families, not every processor. Check unknown models and other releases against [Microsoft’s VM requirements](https://learn.microsoft.com/en-us/windows/whats-new/windows-11-requirements#virtual-machine-support) and the Windows 11 25H2 lists for [Intel](https://learn.microsoft.com/en-us/windows-hardware/design/minimum/supported/windows-11-25h2-supported-intel-processors) and [AMD](https://learn.microsoft.com/en-us/windows-hardware/design/minimum/supported/windows-11-25h2-supported-amd-processors).

### Compare two hosts before a move

1. Connect both hosts. On the machine's **Overview**, choose **Processor Compatibility…**, choose the destination under **Compare with**, then **Check**. Nothing is copied, shut down or migrated.
2. Look for an architecture or CPU mismatch, host-dependent features and models usable on both hosts. A shared model is a candidate, not proof that it exposes all the instructions needed by this guest. A running VM may show a resolved CPU different from its saved definition. Recheck after shutdown before a cold move.
3. Do not live migrate between Intel and AMD or dissimilar passthrough hosts. Test an isolated, powered-off copy first. Check storage, networks, firmware, TPM state and passthrough devices separately. For encrypted Windows systems, have the recovery key available before changing hardware.

### Change CPU mode and layout

1. Shut down the VM or template. Select **Overview → Settings → Processors and memory**. Use **Host CPU & Features…** to see CPU flags and usable models.

![A stopped Windows VM showing the host processor warning and CPU controls](images/cpu-settings.png)

2. Choose **CPU Model & Topology…**. **Host passthrough** is the default for a machine staying on one host. **Host model** lets libvirt choose a close match at boot. **Custom model** selects a named CPU reported usable on this host, without silently falling back to another model. **Maximum** requests the hypervisor's maximum available features, not a portable baseline.
3. Set sockets, cores per socket and threads per core. For four vCPUs, try **1 × 4 × 1**. The product is the new allocation. Complex layouts such as NUMA, CPU pinning and hotplug require **Advanced XML**. Changing the allocation later preserves sockets and threads, so the new total must divide evenly by their product.
4. Choose **Update Draft**, review the changes, then **Apply** and confirm. Restart and check the guest. **Cancel** or **Discard edits** abandons an unapplied draft. After applying, use **Load backup** when available to restore the previous definition.

![Choosing a custom CPU model and four cores in the processor editor](images/cpu-editor.png)

For new VMs and templates, open **Resources → Advanced Hardware**. Set cores under **Resources** and CPU mode, sockets and threads under **Advanced Hardware**. For Windows 11, review warnings before creating a VM, building a template or cloning a recognized Windows 11 source. **Continue Anyway** does not bypass Windows checks.

## Size and add hardware

### Customize the size menu

1. Open **☰ → Preferences → T-Shirt Sizes**. Edit any of **XS**, **S**, **M**, **L** or **XL**. Enter vCPU count, memory in MiB and disk capacity in GiB. For example, 8 GiB of RAM is `8192` MiB.
2. Save and open a new creation or deployment dialog. Choose the size and read the actual numbers. Changing a preset does not resize existing guests.
3. For a new VM you can then edit a value to use a custom allocation. Check the total processor count if you also change sockets or threads under Advanced Hardware.

![Five editable CPU, memory and disk presets](images/sizes.png)

### Add devices before creating a VM

1. In **Resources**, select a pool and primary network. Choose **Add Hardware**, select a device and continue.
2. For an additional disk, enter its capacity in GiB. For another adapter, supply the existing network or bridge name, or use user-mode networking. Other choices include sound, a random number generator, watchdog and a VirtIO SCSI controller.
3. Review the additional devices. Use **Remove** to discard one from the draft. SPICE already includes a sound card. Ensure the installer targets the intended OS disk if more than one is present.
4. Expand **Advanced Hardware** to check disk bus, format, firmware, TPM, display and monitors. Choose QCOW2 if you need an automatic baseline. Do not enable host autostart for a template.
5. Continue and verify the final allocation. Allow room for all additional disks, media staging and snapshots, not only the primary disk.

![Resources with an M preset and an extra 32 GiB disk](images/resources.png)

## Use RTD auto-install presets

1. Open **☰ → Template Manager** and choose a recipe and **Create Template** to make a reusable base, or **New Virtual Machine** for a single VM. Select **Auto install**. Choose **RTD auto-install preset** on the Machine page.
2. Select a server workload or desktop. The assistant suggests the OS, release, machine name and configured S or M size. For templates it also selects Server or VDI. The regular VM workflow keeps a regular VM. You can adjust resources before creation.
3. Check the package summary below the media options. Leave verified downloads enabled for supported media. For Windows, RHEL, Zorin and Kali, provide the matching installer ISO and trusted SHA-256. Fedora desktop packages require internet access. Check that the release still provides the requested desktop.
4. On **Account & Setup**, review the username, password reference and SSH keys. Expand localization to check the full name and Linux group. Review the rendered configuration and expected installation disk before submitting.
5. To start over, choose **Standard installation**. Switching to interactive boot or choosing a custom answer clears the preset. Saved profiles keep the preset ID and numeric hardware settings.

![Ubuntu LAMP preset and package summary](images/new-machine.png)

### Included recipes

- Ubuntu servers: base, LAMP, Postfix, Bind9, DHCP, Samba, print, graphical, Docker and Minecraft.
- Debian servers: print and minimal, plus KVM host, Minecraft and Ansible. Fedora servers: minimal and Ansible.
- Ubuntu desktops: GNOME, KDE (Kubuntu), Xfce (Xubuntu), MATE, LXQt (Lubuntu) and Cinnamon. Debian: GNOME, Cinnamon, KDE and LXDE.
- Fedora: Workstation, KDE, MATE, Cinnamon, Budgie, i3 and Sway. openSUSE Tumbleweed: KDE, GNOME, Xfce, LXDE, MATE and Cinnamon.
- Other desktops: Windows 10 and 11, Zorin OS Core, Kali and Red Hat Enterprise Linux Workstation.

These are package and installer recipes, not production service configurations. Configure sites, application credentials and network bindings after installation. Keep DHCP servers isolated until configured. The Minecraft presets install Java and the checksum-verified RTD manager. Run `rtd-minecraft-server` inside the guest to finish setup. No game license is accepted automatically.

### Bring in existing RTD accounts

1. Before you save Workstation preferences, new drafts use your local RTD build defaults when available. To reload them later, choose **☰ → Preferences → Auto Install → Load RTD Defaults**. Review the fields before choosing **Save**. This does not edit the RTD file.
2. The credential label **RTD defaults** refers to your original build password. A Linux password hash is reused directly, not displayed or hashed again. For Windows, choose **Set Password** and save a separate keyring credential. Use owner-only permissions (0600) on the original defaults file. Workstation ignores passwords and hashes from files accessible to other users; select a new keyring password instead. If it is removed, select a new credential.
3. Open **Keys & Commands**. Unless RTD disables key copying, the assistant initially selects one local public key, preferring Ed25519 then RSA. **Add Local Public Keys** adds the other supported public keys from your desktop account. No remote or private key files are imported.
4. Each listed key can authorize a guest login. Remove keys you do not want copied and save. Clear the list and save to opt out. Existing YAML profiles keep their original keys; making a template also makes those keys available to its clones.

## Create a template

A template is a reusable base guest. Prepare a **Server template** for services or a **Desktop template (VDI)** for graphical workstations. Supported Linux VDI answers request desktop packages.

![Template Manager showing unattended server recipes](images/templates.png)

1. Open **☰ → Template Manager**. Choose **Servers** or **Desktops (VDI)**. Select a row and click **Create Template**. The Installation column shows which unattended answer file will be generated from your preferences. For a build from scratch, choose **Custom Template** instead. It starts in interactive ISO mode; you can also switch to Auto install and select a custom answer file.
2. Select a connected host. Keep the proposed name or enter a descriptive suffix. The wizard adds the OS and role, for example `Template_Debian_VDI_KDE`. The built-in installer uses hyphens instead of underscores in the guest hostname.
3. Leave official media enabled where available, or supply a verified ISO. Choose a modest base disk size. Clones can grow their disk but cannot shrink it through the size menu.
4. Choose hardware, account settings and any common packages. Avoid personal keys, production secrets and fixed host-specific network settings in a reusable image.
5. Confirm the role and host in **Review**. Choose **Create Template**. Keep the progress window open to follow the installer automatically. Automatic setup checks the guest agent, runs approved jobs and shuts down the template before marking it ready.
6. Expand **Templates** in the sidebar. A folded badge indicates a template. A building template cannot be cloned. For a manual build, finish setup, verify the disk boots without the ISO, then shut down the guest yourself.

![Machine page with the server template role selected](images/new-machine.png)

### Watch the installer

1. The live progress window follows media preparation, download and startup on the selected host. **Open Console** becomes available when the guest starts, which may take a few seconds to appear in the host inventory.
2. Leave automatic opening selected to switch straight to the console. To keep reading events instead, clear the checkbox. During an unattended installation, you usually only need to watch. For a manual build, follow the installer prompts.
3. Choose **Run in Background** to keep working without an automatic switch. This does not cancel the build. Press **F8**, select the deployment in **Activity** and choose **Open Console** to return. You can also use **Details** on the task banner.
4. The display can disconnect during reboots. Use the event history to check whether verification has finished. An automated template normally shuts down after verification. Once it is ready, use **Deploy Template** rather than starting the template again.

![Live Debian template installation events with Open Console](images/install-progress.png)

### Graphical desktop installation

A VDI preset uses the desktop installation path even when you create a regular VM. Debian and Kali use the GTK installer with Preseed. Fedora and RHEL request graphical Anaconda with Kickstart. For a custom Debian ISO, check that it contains `install.amd/gtk/initrd.gz`.

![Debian 13 graphical installer loading components during a Cinnamon VDI boot](images/debian-graphical.png)

Ubuntu GNOME and the default Ubuntu VDI from 24.04 onward use the official Desktop ISO. Other Ubuntu desktops use the Server ISO with the selected desktop packages so they do not also install GNOME. The server installer shows text on the graphical console. Manual ISO boots retain the installer menu provided by the disc.

**Stuck on kernel messages?** For a build started with an earlier version, select **Serial Terminal** below the display and check Activity before retrying. Changing installer mode requires a new build, not a console reconnect. Do not start a second installation on the same disks.

### Remove a template

1. Shut down the template. Open **☰ → Template Manager → Installed**. Select the template and verify the host. A running or read-only guest cannot be removed here.
2. Choose **Remove** and check the confirmation. Removing the definition also removes libvirt snapshot metadata. The disk files, existing full clones and installation recipes remain. Manage leftover volumes separately in **Storage Pools**.

### Reuse an existing machine

1. Shut down the source, then right-click it and choose **Create Template Copy**. This creates a separate, stopped machine. The original guest and disks remain unchanged. Allow enough space for a full copy.
2. Review **Template name** and **Store disks in**. Choose **Create Copy**. Names are prefixed with `Template_`. A retained disk with the same name is never reused; choose a different name or directory.
3. Check **Template Manager → Installed**. For example, `Template_Lab` appears under that name in virt-manager and `virsh list --all`. Run `virsh domblklist Template_Lab` on the same connection to see `Template_Lab.qcow2` and any additional disks such as `Template_Lab-2.qcow2`.
4. The old **Toggle Template** command was a local bookmark, not a libvirt change. Guests marked only by that bookmark now appear as ordinary machines. Create a template copy to share one with other libvirt clients. Existing RTD template metadata and legacy template names are still recognized.
5. If virt-manager shows an old title like `RTD:vdi:fedora:ready`, shut down that template, open **Template Manager → Installed**, select it and choose **Fix Display Name**. This changes only the display title and stores the original status in libvirt metadata.

![Making a separate template named Template_Lab from a stopped VM, with its own destination pool](images/template-copy.png)

## Deploy a template or clone

1. Choose **Deploy Template** on the overview. On **Installed**, check the source name and host, then choose **Deploy**. Check any RTD metadata, then continue. For an ordinary stopped machine, use **Machine Actions → Clone**.
2. Accept the suggested VM name or enter your own. For example, `Template_Ubuntu_Server_LAMP` becomes `ubuntu-server-lamp-01`. The number increases if needed. Names starting with `template` in any capitalization are reserved. The full copy is created on the source host. Make sure the pool has room for all source disks and any requested growth.
3. Select a guest identity policy to enable **Deploy**. No option rotates account passwords or removes authorized user keys. **Unchanged** copies in-guest identity. Keep duplicates off shared networks. **Isolated Linux guest-agent boot** personalizes a compatible systemd guest with network links down. **Offline virt-sysprep** needs the appropriate libguestfs tools on the host.
4. Check **Store disks in**. Keep the source allocation or choose a **T-Shirt size**. CPU and memory follow the preset. The first private managed disk grows only when the requested size is larger. Extra disks are not scaled.
5. Choose **Deploy** or **Clone** and review the credential warning. The copy runs on the target, not in the window. Keep the source shut down until **Activity** confirms completion, including personalization. Do not start it from another manager during copying.
6. If a clone shows **Setup incomplete**, Workstation blocks normal startup. Inspect the task log and disks. If personalization failed, leave the guest isolated. After checking that the worker has stopped, remove only the failed definition if appropriate, retaining its disks, and retry with a fresh name. Do not manually clear the safety marker.
7. Open the new guest from the host list. Verify its hostname, credentials, SSH host keys and network identity before connecting it to a shared network. Expand partitions and filesystems inside the guest to use any extra disk capacity.

![Deployment dialog with identity policy and size selection](images/deployment.png)

**Example:** A template with a 40 GiB disk deployed using the original M preset gets an 80 GiB virtual disk. Choosing the original XS preset instead leaves the disk at 40 GiB. Neither changes the template.

## Verify a new clone

**Example:** The source is `Template_Debian_Server` and the copy is `debian-web-01`. Keep the source off. If you chose **Unchanged**, disconnect the copy from shared networks before first boot.

1. Open **Activity** and wait for the full copy and any personalization to finish. Do not treat the first appearance of the new name as success.
2. Compare the source and copy on the target using `virsh domblklist Template_Debian_Server` and `virsh domblklist debian-web-01` on the correct connection. Each writable private disk should use a different file or volume. Sharing a read-only ISO is different. If a writable source is shared unexpectedly, do not start either VM until you understand it.
3. Open **Overview** for the copy, check the UUID and allocation, and inspect its network settings. Verify distinct interface MAC addresses using `virsh domiflist debian-web-01` and the matching command for the source.
4. Start the copy in isolation. On Linux, compare `hostname`, `cat /etc/machine-id` and the SSH host key fingerprint against previously recorded source values. On Windows follow your organization's image generalization and enrollment procedure. Linux guest-agent personalization is not Windows Sysprep.
5. Change shared account passwords and review authorized keys, static addresses and application identities. Confirm the guest filesystem can use the intended capacity. Increasing a virtual disk does not necessarily grow its partition or filesystem.
6. Connect the approved network, test the intended service, then create a [checkpoint](#practise-a-snapshot-rollback) if the storage supports it.

**If identity setup failed:** Do not start the incomplete clone from another client. See [Track tasks and recover failures](#track-tasks-and-recover-failures).

## Open an SSH terminal

For a text-only server, SSH sends terminal input and output instead of screen images. You get a resizable shell with scrollback. No graphical desktop, SPICE tools or serial login service is needed.

### Connect to a guest

1. Make sure the guest is running, its network is up and an SSH server is listening. On Linux, use the console to check `ip addr` and `systemctl status ssh` (Debian/Ubuntu) or `systemctl status sshd` (Fedora/SUSE). Permit the SSH port only from trusted sources.
2. Select the VM and choose **Overview → SSH Terminal…**. You can also right-click the machine or use **SSH…** below its console. The overview shortcut does not open a display or take over another viewer.
3. Check **Guest address**. Select a suggested IP or type an IP, hostname or SSH alias. The refresh button beside the field asks for updated addresses without overwriting a saved or manually entered value.
4. Enter the **guest** username, not necessarily the account used to manage the host. Leave the username or port blank to use your OpenSSH defaults. The usual port is 22.
5. For a remote host, **Connect through…** uses the saved virtualization host as an SSH jump host. It must allow TCP forwarding and reach the guest. Clear this option for a directly reachable address. A user-mode virtual network may need a port forward; no forwarding rules are created for you.
6. To replace **Open Console** on this VM's overview with **Open SSH**, select **Use SSH as the main connection for this VM**. Choose **Connect**. Workstation saves the address, username, port and choices per host and VM, never the password. To change them later, close the SSH session and choose **SSH Terminal…** again.

![Guest SSH login with a detected private address, jump host and preferred SSH connection](images/guest-ssh.png)

7. Verify the fingerprint before accepting a new key. For example, compare an ED25519 fingerprint with `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` in the guest console. Jump connections identify guest keys separately so identical private addresses on different hosts do not collide. If a key changes unexpectedly, stop and check the guest identity and IP address.
8. Use your SSH key or agent, or type the password in the terminal if the server allows it. **Ctrl+Shift+C** copies selected text and **Ctrl+Shift+V** pastes. Type `exit` to log out.

### Fix missing prompt icons or a login script printed as text

Open **☰ → Preferences → Appearance → Terminal font**. **Automatic** checks installed monospace Nerd Fonts for prompt glyphs and prefers SauceCodePro, the RTD-Setup desktop default. Compare the preview, choose another installed Nerd Font or **System monospace**, then **Save**. Open SSH and serial terminals update without reconnecting. This does not change the graphical guest display.

![Appearance preferences with automatic Nerd Font detection and prompt preview](images/terminal-font.png)

If no compatible font is found, install a monospace Nerd Font on the workstation, not just inside the VM. Restart Workstation after installing fonts. If only a specific symbol is missing, check that the guest prompt uses glyphs supported by your installed font version.

![The same prompt in the default terminal font and SauceCodePro Nerd Font](images/prompt-fonts.png)

A login banner containing Bash code is a separate guest-side issue. Fedora displays files in `/etc/motd.d` as text. For an older RTD guest, update Core as a unit and run `cd /opt/rtd`. The login entry point requires the adjacent library and configuration. As the affected account, run `bash rtd-me.sh.cmd --login-user` to repair the legacy X11 startup command, then `sudo bash rtd-me.sh.cmd --login-system` to repair the greeting. Log out and reconnect. Do not rerun full OEM setup or execute a script copied from a login banner.

### Return to an open SSH session

The guest stays highlighted in the sidebar. Switch between **Console** and **SSH** above the display without starting another shell. The **SSH** tab appears only while you have a terminal open. Switching to another VM does not end your session.

![The selected Debian VM and its SSH tab between Console and Snapshots](images/ssh-session.png)

- From the console, choose **Show SSH**. From the VM overview or machine menu, choose **Return to SSH**. From another VM, use **Views → SSH · machine · host**. These return to the same terminal, including its scrollback.
- **Reconnect** is for a session that has ended. It opens a new connection to the same destination; it cannot recover a terminated shell.
- **Close SSH** closes only the terminal. The VM stays open. Closing the entire VM view or disconnecting the virtualization host also ends its SSH session.

### Find a guest IP for SSH or RDP

Both dialogs use the host's libvirt API (the same address sources as `virsh domifaddr`). They try DHCP leases, a configured QEMU guest agent and the host's ARP table. For a bridged or direct adapter, the workstation also checks its own IPv4 neighbor cache for the VM's exact MAC address. A bridge can carry guest traffic without the hypervisor learning its IP.

- While the field is empty, the dialog retries up to three times at four-second intervals. Typing or closing the dialog stops retries. Use **Refresh guest IP addresses** beside the field to look again.
- Choose another address from the list if the guest has multiple addresses. An old DHCP lease or ARP entry can outlive an address change. Verify the destination before trusting an SSH key or RDP certificate.
- If the field stays empty, use `ip addr` on Linux or `ipconfig` on Windows in the console. For consistent discovery on bridged networks, configure the QEMU guest-agent channel and run the QEMU guest agent inside the guest. The address lookup does not scan the network.

### Connect to the virtualization server

Select the connected remote **host**, not a VM, then choose **SSH Terminal** beside the storage and network actions. This uses the verified host connection and its non-interactive SSH authentication. The sidebar highlights the server. Choose **Return to SSH** on its host page to resume that same terminal. Closing a terminal ends that shell, not the VM.

## Connect with Remote Desktop (RDP)

1. Select the running guest and choose **Overview → Remote Desktop (RDP)…**. You can also right-click the VM or choose **RDP…** below its console. The desktop opens in a separate Remmina window, not in the SPICE console.
2. Confirm the guest address. Workstation suggests an address using the same lookup as SSH and checks one selected TCP port, initially **3389**. Use **Refresh guest IP addresses** beside the field to repeat discovery. If discovery fails, enter a routable guest IP address or hostname. For a different address or port, select **Check port** after editing.
3. For remote hosts, **Use SSH tunnel** is selected by default. Workstation checks reachability from the virtualization host, then Remmina manages the SSH tunnel. The host needs Python 3 for the check and must allow TCP forwarding. Remmina must be able to authenticate to it with your SSH keys or agent. Clear the checkbox and check the port again if your workstation can reach the guest directly.
4. If **Install RDP Support…** appears, the local client or plugin is missing. Review the packages, choose **Install** and authenticate with the system prompt. Close the package output when it finishes. Workstation rechecks availability. Installation affects this workstation, not your guest.

![A reachable RDP port on a Windows guest behind an SSH virtualization host](images/guest-rdp.png)

5. **Connect** becomes available when the port responds and the client is installed. A TCP response does not verify the protocol or credentials. Verify the SSH host key if prompted, check the guest certificate and sign in through Remmina. Workstation remembers the address, port and route for this VM, not the password.
6. If the check fails, verify the guest is running, the service is listening and the firewall permits the selected route. Check the address again after DHCP changes. A successful remote check followed by a failed connection can indicate an SSH forwarding restriction or different SSH key configuration in Remmina.

### Configure the guest

- **Windows:** Enable Remote Desktop on a supported Pro, Enterprise, Education or Server edition. Grant the login account access and keep Network Level Authentication enabled. Windows Home cannot accept incoming Microsoft Remote Desktop sessions.
- **Linux:** Use GNOME Remote Login for a remote login session, GNOME Desktop Sharing for an existing desktop, or xrdp with a compatible graphical session such as Xorg with xorgxrdp. A server with only a TTY has no desktop to share. Use SSH instead.
- **Network:** Check the port configured on the target (normally TCP 3389). GNOME may use 3390 for Desktop Sharing if Remote Login already uses 3389. Use a trusted network, VPN or an SSH tunnel to reach a private VM. Do not expose RDP to the public internet.

For example, if the SSH host can reach the guest, run `ssh -N -L 127.0.0.1:13389:192.168.122.58:3389 admin@lab.example` on your workstation with your own addresses. Leave it open, select **RDP** in Remmina, connect to `127.0.0.1:13389` and verify the guest certificate. Stop the tunnel with **Ctrl+C** when done. An RDP session may differ from the physical console. For firmware, installation or recovery before networking starts, use the VM console.

## Use the console and serial port

1. Select a running or paused machine. Choose **Open Console** or **Machine Actions → Open Console**. A paused guest cannot process input until resumed.
2. Click the guest display to type into it. Press **Ctrl+Alt** to release input before using workstation shortcuts. Use the keyboard icon to send Ctrl+Alt+Delete to the guest.
3. Use the camera icon to save a PNG. Check that the display does not contain passwords or confidential information first.
4. Choose the window icon to detach the display. Move it to another monitor or return it to the main window using the same control. Use **F11** outside guest focus for full screen.
5. Choose **Serial Terminal** for a guest serial console. A blank terminal can mean that the guest has no serial console or login service configured. Use the display connection button to return to graphics.
6. If the connection drops, **Console Options → Reconnect Automatically** retries with increasing delays up to 30 seconds. **Reconnect** retries immediately. Closing the view stops retries without stopping the VM.

### Detach a display or take a screenshot

1. Open **Console** and wait for the guest display. Use the window icon beside **Console Options** to move the display to a separate window. This moves the current connection rather than starting a competing viewer.
2. Place the detached window on the desired physical monitor. Keep the main window available for other guest views. Use the return icon or close the detached window to put the display back in the VM's console.
3. To record a problem, hide private data inside the guest, choose the camera icon and select a PNG destination on the workstation. Open the saved file and check it before sharing.
4. To release the connection completely, close the machine view. Closing the detached window alone just returns it to Workstation. If you also have a live SSH shell, save work before confirming that the view may be closed.

### Take over a remote SPICE console

1. Open the guest’s **Console**. On **Console already in use** or **Reconnect paused**, choose **Take Over Console…** next to **Reconnect** or under **Console Options**. Check the VM and host before confirming. Cancel leaves the first viewer connected.
2. Confirm **Take Over Console** to move the display here. The other viewer shows **Console moved** and pauses automatic reconnect. Its redirected USB devices disconnect; do not interrupt active storage transfers. The VM keeps running, and the same guest desktop stays signed in.
3. **Reconnect** is different: it only tries to connect normally and never forces a transfer. To release the first console yourself, use **Views → Close View** on the first workstation. Switching to Overview or minimizing the window does not release it.

Both RTD viewers must support takeover and use the same SSH account, libvirt scope and guest UUID. This does not terminate unrelated SSH sessions or control VNC or third-party viewers. If **No compatible viewer found** appears, RTD has not taken control. If the first viewer is already closed, choose **Reconnect**. Otherwise, on the older workstation choose **Views → Close View** or exit RTD. If the older version has **Console Options → Reconnect Automatically**, turning that off there also prevents it from reclaiming the display. Restart both clients with the updated application for future handoffs. No workstation package is needed on the virtualization host.

**Reconnect paused**: older viewers and other console applications may retake the display automatically. If the connection drops repeatedly soon after opening, Workstation pauses retries rather than competing for the display. Close other viewers, check the host connection and choose **Reconnect**. A single dropped connection still retries automatically when enabled.

### Wake a black display

If the guest is running and its console went black after a period of inactivity, select **Console Options → Wake Display**. This sends a single Shift key and, on SPICE with the agent connected, re-enables the primary display. It does not enter a password or unlock the desktop. Sign in normally when the lock screen appears. Use **Reconnect** for a lost connection, not to wake a sleeping monitor.

A single-head SPICE console keeps the virtual monitor connected even when the guest stops supplying frames. Workstation does not send keys automatically or change the guest's idle and lock policies.

### Match the guest resolution to the console

1. Open **Console Options → Scale Display** and enable **Auto resize VM with window** (SPICE only, on by default). This asks the guest to change its desktop resolution, independently of image scaling.
2. Resize the window or press **F9** to hide the sidebar. Check the resolution in the guest’s display settings. To verify that the image is not simply being stretched, select **Never** while leaving auto resize checked.
3. If the status says **Waiting for guest agent**, check that the VM has a SPICE agent channel. Install **spice-vdagent** on Linux or **SPICE Guest Tools** on Windows and sign in to a graphical desktop. The console retries the current size when the agent connects. Some guest display drivers or desktop sessions may not support the requested resolution.

4. If the single-screen status shows the original size even though the agent is connected, first sign in and unlock the guest. For GNOME on Wayland, choose **Console Options → GNOME Wayland Auto-Fit** and approve it for this connection. Keep **Auto resize VM with window** enabled. This is especially useful on existing QXL machines. It is not needed for a guest that resizes normally.

Auto-Fit first requests the new size through SPICE. Only if the guest display stays at a different resolution does it use the QEMU guest agent to run a temporary Python helper. The helper starts with guest system privileges, switches to the active local desktop user, and asks GNOME to apply the matching preferred virtual display mode. It does not change saved monitor settings or run on a locked desktop, login screen or multi-monitor layout. It needs guest agent command execution, Python 3 and PyGObject in the guest. Turn it off or disconnect to end permission.

New automatic Linux SPICE installations use Virtio video. To change an older Linux guest, shut it down fully, open **Settings → Video → Change Settings**, choose **virtio**, review the hardware change, apply it and start the VM again. This changes the video adapter, not the SPICE connection or the guest disk. Keep the existing model for guests without a Virtio display driver.

**Always**, **Only when Fullscreen** and **Never** control viewer scaling on both SPICE and VNC. Scaling changes the displayed image, not the guest resolution. To keep the VM at a fixed resolution, turn off auto resize and choose **Always**. These choices survive reconnects while the view stays open.

![Console controls together below the guest display](images/console.png)

**Which terminal?** Serial Terminal reaches the guest without a network. **SSH…** below the console opens a network shell on the guest. **SSH Terminal** on the host page connects to the virtualization server.

## Share clipboard, USB and sound

These integration features require SPICE. VNC supports display and reconnect, not the SPICE sharing menu. The QEMU guest agent used for provisioning and the SPICE desktop agent serve different purposes.

### Clipboard

1. Sign in to a graphical guest session. Install and start the SPICE guest agent in the guest if needed. A text-only server console does not provide a desktop clipboard.
2. Choose **Console Options → Share Clipboard While Focused** on a trusted guest. Focus the display and test with harmless text in both directions.
3. Disable sharing when finished. Do not use shared clipboard for passwords or sensitive data.

### USB redirection

1. Save work and unmount removable storage on the workstation. Do not redirect the device you need for host input or connectivity.
2. Open **Console Options → USB Devices**. Select the local device and check that it appears in the guest.
3. Eject storage inside the guest before deselecting it. Reconnects release redirected devices. If a device disappears, reconnect the display first, then select the device again.

### Audio and microphone

1. **Guest Audio** starts enabled. Check the guest sound driver, guest volume, desktop audio output and GStreamer backend.
2. Enable **Share Microphone** only when needed. Changing audio options reconnects the display and releases redirected USB devices. Eject USB storage first.
3. Turn microphone sharing off when finished. If SPICE devices are missing, see **Use multiple monitors** for the hardware dialog.

## Use multiple monitors

1. For a new VM, open **Resources → Advanced Hardware**, choose **SPICE** and set **Monitors** from 1 to 4. For an existing SPICE VM, shut down the guest first.
2. On the stopped machine, open **Settings → Graphics spice → SPICE Devices**. Choose the monitor count and any needed agent channel, USB or audio devices. Review and apply the changes.
3. Close and reopen the machine view after changing the hardware. Start the guest, open its console and log in to the desktop.
4. Open **Console Options → Show Monitor 2**. Repeat for other configured displays. Move each window to the intended physical monitor.
5. In the guest's display settings, enable the extra outputs, arrange their relative positions and select an extended desktop. Use compatible graphics drivers and a running SPICE agent.
6. If a window stays blank, confirm the guest recognizes the output. Detaching the primary display only moves that display; it does not add another virtual monitor.

![SPICE hardware options for a second monitor, agent channel, audio and USB slots](images/spice-devices.png)

## Change existing hardware

1. Shut down the guest normally and wait for **Stopped**. Select the VM and choose **Settings** on its overview. Running guests cannot be edited here.
2. Select the allocation entry and choose **Change allocation** for CPU and RAM. Select an existing device for its settings, or choose **Add hardware** for another device. File paths refer to the target host.
3. Check disk sources, buses, network names and display settings carefully. **Remove from definition** detaches a device; it does not erase the underlying disk contents.
4. Use **Discard edits** to return to the opening definition. Use **Advanced XML** only if you understand libvirt XML and the host paths it grants access to.
5. Choose **Apply**, check the host and machine in the confirmation, and start the guest. Validate the changed hardware inside the guest.
6. If the change prevents booting, return to Settings while stopped and use **Load backup** when available. Review the restored draft and apply it. This backup is a previous VM definition, not a copy of the guest disks.

## Attach a data disk

**Goal:** Add a separate 20 GiB QCOW2 disk to a stopped Linux guest. This does not enlarge the existing OS disk. Back up important data first.

1. Choose the host and open **Storage pools**. Check the active directory pool's path with **View XML**, then **Volumes** to avoid a name collision. Choose **New Volume…**, enter `data.qcow2` and size `20`, and choose **Create**.

![Creating a 20 GiB QCOW2 volume in the images pool](images/create-volume.png)

2. Refresh **Volumes**. Record the full path on the host. If the pool directory is `/var/lib/libvirt/images`, the example path is `/var/lib/libvirt/images/data.qcow2`. Do not use a disk already writable by another VM.
3. With the VM stopped, open **Settings → Add hardware → Existing disk**. Enter the absolute path and an unused device name such as `vdb`. This dialog adds a VirtIO QCOW2 disk. Confirm the guest has a VirtIO storage driver. Leave **Read only** off for a new writable data volume.

![Attaching data.qcow2 as vdb without changing the boot disk](images/attach-disk.png)

4. Choose **Add**. Inspect the new entry, then **Apply** and confirm the VM. Start it and run `lsblk -o NAME,SIZE,TYPE,FSTYPE,MOUNTPOINTS` inside Linux. Identify the new device by capacity and existing filesystems; never format a device just because its name is vdb.
5. To detach it, unmount the data filesystem in the guest, remove any automatic mount dependency, shut down and use **Remove from definition** on the correct disk. Apply and verify that the VM boots. The volume remains in the pool.

## Attach an ISO to a running machine

1. Select the running or paused VM. Open **⋮ Machine Actions → Attach ISO…**, right-click the VM and choose **Attach ISO…**, or use **☰ → Attach ISO…**. Check the VM name in the title and the host shown in the dialog.
2. Keep the selected empty CD/DVD drive or choose another. If no drive is free, **New temporary CD/DVD drive** adds a read-only USB or SCSI drive where the virtual hardware permits it. There is no need to shut down or install a guest agent.
3. Select an ISO already on the host. For a local machine, **Browse…** selects a file on this computer. For an SSH host, **Upload ISO…** copies a local file into that host's ISO store, verifies it and selects it.
4. Choose **Attach ISO**. Resume a paused VM. Open the disc in the guest's file manager; Linux users can also run `lsblk -o NAME,TYPE,LABEL,MOUNTPOINTS` to identify the optical device. Inserting a disc does not boot the VM from it.

![Attach ISO dialog showing an empty CD/DVD drive and the openSUSE repair disc selected](images/attach-iso.png)

5. To change or remove the disc, first finish reading it and unmount it inside the guest. Reopen **Attach ISO…** and select the occupied drive. Choose **Eject**, or select another image and choose **Replace ISO**. Workstation asks before removing the current disc and never forces a locked tray.

This changes only the running VM. A full shutdown and start restores the saved drives and media. On system connections, Workstation may stage a private copy in a libvirt pool so QEMU can read it. Ejecting or replacing the disc removes an unused staging copy, not the original or uploaded ISO. If you shut down first, see [Clean up installation copies](#choose-or-download-an-iso).

## Change a DVD or boot order

Use these steps for a permanent change or if the virtual hardware cannot add a drive while running. To insert a disc temporarily, use [Attach ISO](#attach-an-iso-to-a-running-machine) instead.

1. Shut down and open **Settings**. Select the CD/DVD entry, not the writable OS disk. Read its current source. If no drive exists, use **Add hardware → CD/DVD** and choose an unused device.

![A stopped machine with the virtual DVD selected and its current ISO path visible](images/hardware.png)

2. Choose **Change Settings…**. To eject, clear **Disk path**. To change media, enter the new ISO's absolute path on the hypervisor and keep **Read only** selected. Choose **Apply** in the device dialog.
3. Select **Firmware and boot → Change Settings…**. If the editor offers **First boot device**, select `hd` for routine use or `cdrom` for recovery media. Per-device boot order requires **Advanced XML**. Do not change firmware type to solve a DVD boot loop.
4. Review the draft, choose **Apply** again and confirm. Start the guest and watch Console. If you used recovery media, eject it and restore disk-first boot when done.
5. To free space occupied by installation copies, use [Clean up installation copies](#choose-or-download-an-iso) only after confirming the installation is finished.

## Share a host folder with a Linux guest

1. On the VM host, prepare a dedicated directory containing only files the guest may access. Do not share your whole home, SSH directory or system folders. Verify the QEMU account and host security policy allow the intended access.
2. Shut down the VM. In **Settings → Add hardware → Shared folder**, enter the **Host directory** (for example `/srv/share`) and a unique **Guest tag** such as `shared`. Add it to the draft and review before applying.
3. This device uses VirtioFS. The host needs virtiofsd, the VM needs compatible shared memory backing and the guest needs a VirtioFS driver. Adding the device alone does not configure every prerequisite. If startup fails, inspect the host error and revert the draft or [load the saved definition](#change-existing-hardware).
4. In a supported Linux guest, create an empty mount point with `sudo mkdir -p /mnt/shared`. For an initial read-only test, run `sudo mount -t virtiofs -o ro shared /mnt/shared`. The source is the tag, not the host path.
5. Check `findmnt /mnt/shared` and read a harmless test file. Unmount with `sudo umount /mnt/shared` before removing the device. A guest-side read-only mount is not a host security boundary.

## Power, snapshots and removal

### Operate a guest safely

1. Confirm the active view and host. Open **Machine Actions → Power**. Use **Start** for a stopped guest, **Pause** to suspend execution in memory and **Resume** to continue.
2. Prefer **Shut Down** or **Restart** for a running guest. Wait for its state to change. **Force Power Off** and **Reset** can lose unsaved data or damage a filesystem.
3. Closing a view only closes the workstation view. To stop the guest, explicitly request shutdown and check its state.

### Make and restore a checkpoint

1. Save work and check free pool space. Use compatible QCOW2 storage. A snapshot is not an independent backup.
2. Open **Snapshots → Take Snapshot**. Enter a unique name such as `before-upgrade`. Refresh the snapshot tree and confirm the entry is present. The dot marks the current snapshot.
3. To roll back, choose **Restore Snapshot** and confirm the intended snapshot by name. Changes made after the checkpoint can be lost. Verify the guest after restoration.
4. Choose **Delete Snapshot** only when you no longer need that restore point. Check the tree and related checkpoints before confirming.

### Remove a VM definition

Shut down the guest, verify the host and back up the definition and important data first. **Machine Actions → Remove Definition** removes the registration, not its storage. Do not delete retained volumes until you have checked whether another definition relies on them.

## Practise a snapshot rollback

Use a disposable guest with compatible storage. This exercise intentionally discards a test change. A snapshot on the same storage cannot protect against loss of that storage.

1. In the guest create a file called `before.txt` in your home folder. Save and close applications. Shut down and wait for **Stopped**. Check free space in the pool.
2. Open **Snapshots → Take Snapshot**. Enter `before-upgrade` and confirm. Wait for **Activity** to complete, then click the circular refresh button. Check that the snapshot appears under its parent. The dot indicates the current checkpoint.

![The snapshot tree with before-upgrade below baseline and the current checkpoint marked](images/snapshots.png)

3. Start the VM, create `after.txt` beside the first file, confirm both are present and shut down again. Save anything you want to keep outside the VM before restoring.
4. Choose **Restore Snapshot**. Select `before-upgrade` in the confirmation workflow itself. Highlighting a row in the tree does not select the operation's target. Read the name and host before confirming.
5. Check Activity. Start the VM if stopped. The first file should exist and the second should be absent. If the result differs, check which storage participated in the snapshot before making other changes.
6. To retire the test checkpoint, shut down, choose **Delete Snapshot**, select its exact name and confirm. Refresh the tree. Deleting a snapshot is not the same as reverting to it.

**If a snapshot is refused:** Read the task error. Disk format, firmware state, TPM, shared devices and the host's snapshot capabilities can impose restrictions. Do not remove required security devices to force a snapshot. Use a separate verified backup instead.

## Save and reuse profiles

1. Prepare a guest with the built-in assistant. On **Review**, choose **View Redacted Configuration** to inspect settings, then **Save as Profile** and give the profile a recognizable name.
2. To reuse it, choose **☰ → Open Profile**, select the profile and review it. Change the guest name if the original already exists. Confirm the target pool, network and saved password reference.
3. To bring in YAML, choose **☰ → Import Profile**. Review the draft, resolve any missing host alias and use **Save as Profile** to keep a local copy. Importing is not the same as launching it.
4. Choose **☰ → Export Profile** to save YAML for another workstation. Move any referenced guest scripts separately and create equivalent keyring credentials on the other desktop.
5. **Edit YAML** changes the current draft. Keep `schema_version: 1` and quote version strings such as `"24.04"`. A password reference looks like `keyring://rtd/guest`. Never include a plaintext password.

![Review page with edit, profile and redacted configuration actions](images/review.png)

**What is saved?** Profiles contain resolved hardware values, not a live link to a size preset. Inline commands and custom answer contents are not exported. For reusable automation, attach a script from the guest script library.

### Move a profile to a different workstation

1. On the first desktop, export a test profile and record its host alias, media path, disk pool, network name, keyring reference and script filenames. Review the YAML for private information before moving it.
2. On the other desktop, add the host under the same alias. If you need a different alias, edit the exported copy’s `host` field before import. Test the connection and recreate the credential by name. Check all paths on the destination host.
3. Import missing scripts through **Account & Setup → Add Script…** in a separate draft, then cancel that draft. The local script library keeps the imported copies.
4. Choose **Import Profile…**. Check the name is unused, review each applicable page, and save a new local profile. No VM, disk, snapshot or saved password was transferred by exporting YAML.

## Run guest setup scripts

1. On **Account & Setup**, enter one-off commands in the appropriate Bash or PowerShell field. For a reusable file choose **Add Script**, select a trusted file up to 24 KiB and choose the interpreter, timeout and retry count.
2. Use Bash or Python for Linux, PowerShell for Windows. Scripts are copied into the desktop library. Use a different filename if a different script already has that name.
3. For **Ansible Pull**, supply a trusted HTTPS repository and ensure the guest has Ansible and network access. Review the repository before approving execution.
4. Check the listed steps. **Remove Last** removes the most recently attached job. Commands run before the listed jobs. Only use retries for operations that are safe to repeat.
5. On submission inspect the code and approve execution only if trusted. The worker waits for the guest agent and checks exit status. Follow each attempt in Activity. An optional automatic baseline follows successful jobs.
6. To repeat a saved profile's jobs without reinstalling, select a running guest, choose **Machine Actions → Run Scripts Again**, then choose the profile. Check the destination and every step again. This repeats the profile jobs, not previous inline commands.

**If execution stalls:** Confirm the guest has booted, the QEMU guest agent is installed and running, and the requested interpreter exists. A SPICE clipboard agent does not replace the QEMU guest agent.

### Try a harmless verification script

1. On the workstation, save a text file named `verify.sh` containing the line `test -r /etc/os-release && echo guest-ready`. This tests for an OS identification file and prints a marker; it does not install software.
2. In a Linux auto-install draft, choose **Account & Setup → Add Script…**. Select the file. Choose **bash**, a timeout of **60** seconds and **0** retries. Choose **Apply**.

![Selecting the guest interpreter, timeout and retry count](images/guest-script.png)

3. Save a profile, then review the generated job and destination. Approve only the script you wrote. After installation, check Activity for successful execution. A nonzero exit is a failure even if earlier installer stages succeeded.
4. To try it again without recreating the VM, open the running guest and use **Run Scripts Again…** with the matching profile. Review all jobs in that profile first, not just the last one.

**Sharing a profile:** Use **☰ → Guest Scripts…** to review a library entry. Exporting YAML does not package its scripts or keyring secrets. On the destination workstation import the trusted script through **Add Script…** in a separate draft, then open the profile and verify its job list.

## Track tasks and recover failures

1. Press **F8** or choose **Activity**. Match the task label, host and time. Select the task to inspect its event history. For a running standalone download, choose **Show details**.
2. Distinguish an accepted submission from a completed installation. Target work runs separately from the desktop. Closing a view or restarting the workstation does not cancel an installation.
3. If submission is **unconfirmed**, do not immediately submit again. Reconnect the host, refresh with **F5**, inspect Activity and check the target inventory for a matching domain. The worker may already be running. A silent installer with an active worker is not considered abandoned. A missing journal or stopped worker with no final result can become unconfirmed after two minutes. F5 also resets retry delays. No job is automatically resubmitted.
4. If verification times out, open the console. Check for installer prompts, a missing guest agent, network failures or a failed post-install command. A guest may already be installed even though verification failed.
5. If a clone or install fails, inspect the domain, storage volumes and attached CDs before retrying. Failed jobs can leave partial disks or sensitive staged answer media. Do not delete files based only on their names.
6. Use **Activity → Export** to save the task history as JSON. Review it for private host names, paths and other details before sharing it. **Acknowledge Alerts** is not a retry or repair action.

![Activity showing completed download, deployment and snapshot tasks on the same host](images/activity.png)

### Recover after closing the application

1. Reopen Workstation under the same desktop account. Reconnect the original host and press **F5**. Do not submit a replacement job yet.
2. Open **Activity**. Match the task ID, host and guest name. A **Deploy** row reopens installation progress. For a running standalone download, select **Show details**; the other actions pause, resume or cancel that download only.
3. Compare the last event to the actual guest state. If the installer is still running, use **Open Console**. If the machine is installed but verification is waiting, check the guest agent and installation marker instead of reinstalling.
4. If the host is unreachable, keep the task ID and restore the connection first. Export the history before troubleshooting a failed job. Remove private names, paths and script output from any copy you share.

### Cancel a clone or template copy

1. Open **Activity** (F8), select the running copy, choose **Cancel clone…** and confirm the host and guest. From the CLI use `rtd-vw task cancel 42` with the actual task ID.
2. Keep the source stopped until **Activity** shows the final state. A cancellation request does not interrupt disk writes, offline sysprep or an isolated identity boot. The worker stops at the next safe checkpoint. A request received after finalization may be too late.
3. **Cancelled** does not mean that disks have been deleted. Inspect any **Setup incomplete** guest and its storage before retrying. Do not start it from another manager. Jobs started by versions without clone cancellation need to finish normally.

### Where work is stored

- Desktop state: `$XDG_DATA_HOME/rtd-vw`, normally `~/.local/share/rtd-vw`. This includes preferences, notes, profiles, guest script files and task history. New passwords are kept in the desktop keyring. RTD build references use the existing RTD preferences file.
- Target state: `$XDG_STATE_HOME/rtd-vw`, normally `~/.local/state/rtd-vw` on the target account. This includes the ISO cache and job events. Guest disks live in the selected libvirt pool.

## Back up a VM before making changes

Workstation does not provide a complete VM backup or live-migration wizard. **Export Profile**, **Load backup** and snapshots are not substitutes for a recoverable, independent copy.

1. Choose a maintenance window, finish all deployment or clone tasks and shut the VM down. Confirm the host, libvirt scope, name, UUID and **Stopped** state. Keep it stopped for an offline copy.
2. On the target, inspect `virsh domblklist VM_NAME --details` on that same connection. Record every disk and any backing files, not just the first QCOW2 image. Note firmware variables, TPM state, encryption recovery material and the network configuration.
3. Use your host's supported backup tool to capture the persistent definition, storage chain and required guest state. Store the copy on independent storage. Protect the backup as carefully as the live VM; it can contain credentials.
4. Verify the backup with the tool's integrity checks, then restore a test copy to a separate location with networking isolated. Never start the restored guest on the original writable disk. Confirm it boots and open a known file.
5. For a different host, also [compare processor compatibility](#check-processor-compatibility). Recreate required networks, storage and firmware support before attempting the move. Keep the original until recovery has been tested.

## Troubleshoot common problems

### The launcher closes or the host is offline

1. Start the launcher in a terminal to see errors. Use the read-only installation check described under **Install, launch and update**. Repair missing dependencies with the matching installer rather than running the desktop as root.
2. On the host card choose **Connect** or **Retry**. Check the failure details, libvirt service, account permissions and selected scope. For remote hosts, test SSH in batch mode and verify host keys independently.
3. A warning about local KVM does not necessarily prevent remote management. For local guests, confirm hardware virtualization and access to the correct libvirt connection.

### Permission denied during deployment

1. Check the target shown in **Activity**. For an SSH host the installer runs as the remote login, not the desktop user. The SSH key must work without a password prompt, and the account needs noninteractive libvirt access for the selected scope and storage pool.
2. If an older task reports a failure writing `~/.cache/virt-manager/boot`, use the updated workstation and retry after checking for an existing guest. Each deployment now uses its own private boot cache. You do not need to change ownership of the shared cache or run Workstation with sudo.
3. For a task history or workspace error, check free space and write access to `$XDG_STATE_HOME/rtd-vw` (normally `~/.local/state/rtd-vw`) on the target. For a libvirt authorization error, check the selected connection and host access policy. Do not make VM storage world-writable.

### Creation will not advance

1. Read the message next to the highlighted field. Check for an existing VM name, inactive pool, insufficient disk space or an inactive virtual network.
2. For a credential error, unlock the desktop keyring. Choose **Set Password**, check the credential name and retry. For manual setup, choose interactive boot instead.
3. For an ISO error, check the path on the target and the expected digest. If the official build is unavailable, obtain a compatible installer and checksum from its publisher.

### The display is black or a command is disabled

If the host lists VMs but a graphical console cannot connect, check the bridge separately. On the remote host, as the same SSH user, run `python3 -I -c 'import libvirt; print(hasattr(libvirt.virDomain, "openGraphicsFD"))'`. Expect `True`. The bridge uses isolated mode, which excludes user packages and PYTHONPATH. On openSUSE Leap 15.6, the distribution package is `python3-libvirt-python`. There is no need to change the guest, expose SPICE ports or upgrade the host’s Python just to view the console.

1. Check that the host is online and the VM is running, not stopped or paused. Select **Reconnect**. If the guest uses a serial console, try **Serial Terminal**.
2. For missing clipboard, audio or monitor controls, confirm SPICE rather than VNC. Check guest drivers and agents. With a text installer, clipboard integration is not expected.
3. For disabled settings or cloning, shut down the guest and wait for **Stopped**. A template still marked as building must complete successfully before deployment. Check its Activity history rather than repeatedly starting another build.

## Keyboard shortcuts and CLI

### Main window

- **F1** opens Help. **Ctrl+N** creates a VM. **Ctrl+F** searches inventory.
- **Ctrl+Page Up** and **Ctrl+Page Down** switch views. **Ctrl+W** closes the current machine view.
- **F5** refreshes. **F8** toggles Activity. **F9** toggles the sidebar. **F11** toggles full screen.
- **Ctrl+Alt** releases guest input. Click outside a guest display or terminal before using application shortcuts.

### Help window

- **Ctrl+Home** returns to Start here. **Ctrl+F** focuses the topic search. Enter one or more words. All words must occur in the same topic. Select a result to read it.
- **Escape** clears a search, or closes Help when the search is empty. **Ctrl+W** closes Help. Click a screenshot to inspect it at full size.

### Check the same inventory from a terminal

Use `rtd-vw` with the Debian package. From a checkout replace it with `./rtd-workstation`. Substitute your own host alias, profile path and task number.

1. List known targets: `rtd-vw host list --json`
2. Test an alias: `rtd-vw host test --host lab`
3. Inspect guests: `rtd-vw vm list --host lab`
4. Inspect the ISO cache: `rtd-vw iso list --host lab`
5. Validate a profile without deploying it: `rtd-vw profile validate examples/interactive.yaml`
6. Inspect recent work: `rtd-vw task list` and `rtd-vw task logs 1`
7. Clone a stopped compatible Linux template: `rtd-vw vm clone Template_Ubuntu_Server --name lab-01 --guest-identity`. Choose exactly one of `--guest-identity`, `--sysprep` or `--keep-identity`. The last option preserves duplicate identities. Follow the returned task ID until completion.
8. Display the available operations and flags: `rtd-vw --help` or `rtd-vw vm clone --help`

## Run a deployment from the terminal

Use a disposable local lab. This example runs from a checkout. The installed Debian CLI uses `rtd-vw` in place of `./rtd-workstation`. A script installation can run `/opt/rtd-virtualization-workstation/rtd-workstation` with the same arguments.

1. Run `./rtd-workstation host list --json`, then `./rtd-workstation host test --host local`. Check the URI, active pool and network. Confirm the name `debian-interactive` is unused with `./rtd-workstation vm list --host local`.
2. Run `./rtd-workstation profile validate examples/interactive.yaml` and `./rtd-workstation profile show examples/interactive.yaml`. Validation checks the input, not host permissions or free space. This profile starts an interactive installer; it does not create an account.
3. When ready to allocate storage and start the VM, run `./rtd-workstation deploy --profile examples/interactive.yaml` once. Record the task ID. A successful submission is not proof of installation.
4. Run `./rtd-workstation task list` and `./rtd-workstation task logs 42`, replacing 42 with that ID. Open the guest in the desktop console and [finish the interactive installation](#boot-an-iso-manually).
5. After setup, shut down cleanly with `./rtd-workstation vm shutdown debian-interactive --host local`. Check for **Stopped** in the VM list. Use `./rtd-workstation vm start debian-interactive --host local` to restart.
6. For an unattended profile, create the matching credential first. Review any script before adding `--trust-scripts`. Do not put credentials in the command line. For examples of restoring checkpoints and deleting definitions use the interactive UI, which displays the target before confirmation.

[Return to the task list](#start-here)

## Change the theme or fit a small screen

Open **☰ → Preferences → Appearance → Theme**. Select a theme to preview it immediately. Choose **Save** to use it on future launches or **Cancel** to restore the previous look. Your host and guest desktops keep their own settings.

### Compare the four themes

- **System** follows the desktop’s GTK theme. The example uses Yaru, so your colors and controls may look different.
- **Light** and **Dark** request light or dark controls from GTK. The examples use Adwaita. If your desktop theme offers only one variant, these choices may look alike.
- **Windows Classic (Compact)** uses a shorter blue title bar, square buttons and tighter rows without reducing the font size. It uses GTK’s built-in Adwaita and needs no additional theme package or GNOME session.

![System and Light above Dark and Windows Classic (Compact), all showing the same sample inventory](images/theme-comparison.png)

Compare the bottom of each panel. At the same window and font size, the compact layout shows two recent machines where the others show only the **Recent Machines** heading.

### Read the compact dashboard

![Windows Classic overview with two hosts, resource graphs and four recent machines](images/compact-classic.png)

The left pane groups favorites, hosts and templates. The graphs on the right show CPU, memory and disk use for **Local Computer** and **Lab Server**. Below them, each recent machine lists its host, assigned CPUs and memory, and power state. For example, **Build Agent** is running on **Lab Server** with 4 vCPUs and 4 GiB of memory.

### Make more room for the guest

In a VM view, Classic puts the machine name, host and state on one line. In any theme, press **F9** to hide the inventory, **F8** to hide Activity if open and **F11** for full screen. Release guest input with **Ctrl+Alt** first.
