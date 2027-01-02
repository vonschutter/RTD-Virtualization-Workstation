# Repository search and semantic map

Search from the checkout. Use quotes for a question; results are ranked file locations and the symbol or heading containing the matching passage.

```bash
python3 tools/index.py --semantic "where does a remote host look for ISO images?"
python3 tools/index.py --semantic --scope code "why does the console keep reconnecting?" -n 3
python3 tools/index.py --semantic --scope tests --json "cancel a running clone"
python3 tools/index.py --show Display.lost
```

**First use on a new machine:** run `python3 tools/index.py --semantic --setup` with Python 3.11+, venv and pip (system or project virtual environment). This downloads a CPU runtime and a checksum-verified, quantized [MiniLM model](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/tree/1110a243fdf4706b3f48f1d95db1a4f5529b4d41) into `$XDG_CACHE_HOME/rtd-vw/semantic-index` (default `~/.cache/rtd-vw/semantic-index`). No service, API key, GPU or change to the workstation runtime is needed.

**Refresh:** searches work offline. Run `python3 tools/index.py --semantic` for current counts or add `--rebuild` for a fresh scan. Changed files are re-embedded, and deleted files are removed. Scopes are `code`, `docs`, `tests`, `config` and `all` (default). Scores combine normalized vector similarity with matching rare terms and an exact symbol bonus. They are rankings, not probabilities. Use the existing symbol search or `rg` for exhaustive matches.

**Privacy:** the ignored `.repo-semantic.sqlite3` holds normalized passage text and vectors, not just filenames. It includes eligible tracked and non-ignored untracked source, tests, scripts, Markdown and configuration up to 1 MiB per file. Keep private files out of the checkout or Git-ignore them before indexing. Symlinks, images, binary data and signing keys are skipped. Neither source nor queries are sent to a service.

## Implementation entry points

Each row adds the description on the left to the search context of the linked definitions. Follow the links from left to right for the main execution path. Use the qualified names with `--show` to print the current source.

| What you want to find | Entry points |
|---|---|
| Edit a server name, host address, SSH login or port | [ConnectionEditor.respond](../rtd_vw/desktop.py) → [ssh_uri](../rtd_vw/transport.py) → [edit_host](../rtd_vw/store.py) |
| Refresh host inventory and virtual machine state on libvirt events | [HostSession.read](../rtd_vw/inventory.py) → [sample](../rtd_vw/services.py) |
| Plot host CPU load, memory consumption and disk usage | [HostMonitor.panel](../rtd_vw/metrics.py) → [HostMonitor.sample](../rtd_vw/metrics.py) |
| Open a VM display over SSH or local libvirt graphics sockets | [VMWorkspace.open_display](../rtd_vw/workspace.py) → [stream](../rtd_vw/console.py) → [_graphics_bridge](../rtd_vw/console.py) |
| Show SSH and RDP buttons only for reachable services on the selected VM | [VMWorkspace.check_services](../rtd_vw/workspace.py) → [guest_services](../rtd_vw/services.py) → [check_guest_ports](../rtd_vw/transport.py) |
| Connect to an RDP desktop, check a guest port and offer missing Remmina packages | [RemoteDesktop.check](../rtd_vw/rdp.py) → [check_port](../rtd_vw/rdp.py) → [install_client](../rtd_vw/rdp.py) → [launch](../rtd_vw/rdp.py) |
| Suggest and refresh SSH or RDP guest IPs from DHCP, guest agent or ARP | [GuestAddress.lookup](../rtd_vw/guest_address.py) → [guest_addresses](../rtd_vw/services.py) → [_workstation_arp](../rtd_vw/services.py) |
| Resolve terminal fonts and preview Starship or Powerline prompt glyphs | [terminal](../rtd_vw/console.py) → [resolve](../rtd_vw/terminal_fonts.py) → [settings](../rtd_vw/terminal_fonts.py) |
| Connect to a guest SSH shell directly or through the virtualization host | [Window.guest_ssh](../rtd_vw/desktop.py) → [GuestLogin.choose](../rtd_vw/ssh_terminal.py) → [guest_addresses](../rtd_vw/services.py) → [guest_ssh](../rtd_vw/transport.py) → [SSHWorkspace.start](../rtd_vw/ssh_terminal.py) |
| Stop a console reconnect loop after repeated disconnections | [Display.lost](../rtd_vw/console.py) → [Display.pause_retries](../rtd_vw/console.py) |
| Wake a blank console without disconnecting the guest monitor | [Display.wake_display](../rtd_vw/console.py) → [Display.display_ready](../rtd_vw/console.py) |
| Fit a single GNOME Wayland monitor if SPICE resize stalls | [Display.check_fit](../rtd_vw/console.py) → [fit_gnome](../rtd_vw/services.py) → [temporary_layout](../rtd_vw/guest_display.py) |
| Take over a remote SPICE console left open on another computer | [Display.take_over](../rtd_vw/console.py) → [Display.fd](../rtd_vw/console.py) |
| Resize guest screen resolution to fit the window | [Display.queue_resolution](../rtd_vw/console.py) → [Display.send_resolution](../rtd_vw/console.py) |
| Share clipboard only with the focused guest | [Display.sync_clipboard](../rtd_vw/console.py) |
| Redirect a USB device into a VM | [Display.choose_usb](../rtd_vw/console.py) → [spice_devices](../rtd_vw/hardware.py) |
| Close a detached display and release console resources | [VMWorkspace.close_console](../rtd_vw/workspace.py) → [Display.cleanup](../rtd_vw/console.py) |
| Find ISO images on remote hosts in the boot pool or download folder | [Manager.load](../rtd_vw/media.py) → [media_inventory](../rtd_vw/target.py) → [media_dirs](../rtd_vw/target.py) |
| Discover the latest supported operating system release | [refresh_releases](../rtd_vw/media.py) → [releases](../rtd_vw/target.py) |
| Download, verify and reuse a cached installer ISO | [acquire](../rtd_vw/target.py) → [resolve_media](../rtd_vw/target.py) → [checksum](../rtd_vw/target.py) |
| Remove temporary installation media without deleting original disks | [Manager.clean_media](../rtd_vw/media.py) → [staged_media](../rtd_vw/target.py) → [check_references](../rtd_vw/target.py) |
| Choose where QCOW2 disks live, including a home directory | [local_host_tab](../rtd_vw/defaults.py) → [local_disk_pool](../rtd_vw/target.py) → [register_disk_pool](../rtd_vw/target.py) |
| Store guest passwords in the keyring and read legacy RTD credentials | [credentials](../rtd_vw/wizard.py) → [password](../rtd_vw/providers.py) → [password](../rtd_vw/legacy.py) |
| Configure default accounts, SSH public keys and T-shirt sizes | [preferences](../rtd_vw/defaults.py) → [account](../rtd_vw/legacy.py) → [public_keys](../rtd_vw/legacy.py) |
| Create a VM from a profile and submit an unattended deployment | [Wizard.submit](../rtd_vw/wizard.py) → [submit](../rtd_vw/services.py) → [plan](../rtd_vw/providers.py) |
| Edit auto-unattend settings and preview native installer answers | [Editor](../rtd_vw/unattend.py) → [os_options](../rtd_vw/defaults.py) → [Wizard.apply_unattend](../rtd_vw/wizard.py) |
| Stage the one-time graphical login and start the privileged OEM bundle picker | [tools_install](../rtd_vw/providers.py) → [setup_command](../rtd_vw/providers.py) → RTD Setup and Core login functions → [verify_desktop](../rtd_vw/target.py) |
| Generate unattended Debian and Kali desktop Preseed answers | [debian](../rtd_vw/providers.py) |
| Generate Ubuntu cloud-config or Zorin Ubiquity installation answers | [ubuntu](../rtd_vw/providers.py) → [zorin](../rtd_vw/providers.py) |
| Generate Fedora and RHEL Kickstart installation files | [fedora](../rtd_vw/providers.py) |
| Generate openSUSE and SLES AutoYaST or Agama profiles | [suse](../rtd_vw/answers.py) |
| Recover a SUSE guest missing RTD tools or track first-boot setup | [suse_repair](../rtd_vw/providers.py) → [suse_stage](../rtd_vw/answers.py) → [wait_for_install](../rtd_vw/target.py) |
| Generate Windows unattended setup, edition selection and VirtIO drivers | [windows](../rtd_vw/answers.py) → [windows_agent_files](../rtd_vw/target.py) |
| Launch a detached installer and verify first boot via the guest agent | [launch](../rtd_vw/transport.py) → [deploy](../rtd_vw/target.py) → [wait_for_install](../rtd_vw/target.py) |
| Insert, replace or eject an ISO on a running VM | [Manager.change_disc](../rtd_vw/media.py) → [change_media](../rtd_vw/target.py) → [update_cdrom](../rtd_vw/target.py) |
| Edit virtual hardware, CPU allocation, RAM and devices | [Hardware.edit](../rtd_vw/hardware.py) → [configure](../rtd_vw/hardware.py) → [resize](../rtd_vw/cloning.py) |
| Choose a virtual CPU model, sockets, cores and threads | [ProcessorEditor.edit](../rtd_vw/hardware.py) → [edit_cpu](../rtd_vw/processors.py) → [cpu_options](../rtd_vw/target.py) |
| Check Windows 11 processor requirements and compare hosts before migration | [Window.compare_processors](../rtd_vw/desktop.py) → [compatibility](../rtd_vw/processors.py) → [windows_check](../rtd_vw/processors.py) → [migration_check](../rtd_vw/processors.py) |
| Manage machine templates, naming and deployment from a preset | [Manager.present_manager](../rtd_vw/templates.py) → [template_name](../rtd_vw/presets.py) → [suggest](../rtd_vw/presets.py) |
| Clone a virtual machine and replace its machine ID and SSH host keys | [clone_job](../rtd_vw/cloning.py) → [personalize](../rtd_vw/target.py) → [finish_clone](../rtd_vw/cloning.py) |
| Cancel a running clone or template copy at a safe checkpoint | [cancel_task](../rtd_vw/services.py) → [worker.check_clone_cancel](../rtd_vw/target.py) |
| Track deployment progress, recover interrupted tasks and show Activity | [Window.poll](../rtd_vw/desktop.py) → [JournalPoller.schedule](../rtd_vw/store.py) → [read_journals](../rtd_vw/transport.py) |
| Install dependencies for Debian, Fedora and SUSE hosts | [select_packages](../packaging/prerequisites.sh) → [ensure_prerequisites](../packaging/prerequisites.sh) |
| Verify the downloaded installer revision before elevation | [bootstrap](../install.sh) |
| Show the retro installer sidebar, Zenity checklist, dialog or text | [install_progress](../packaging/progress.sh) → [progress_frame](../packaging/progress.sh) → [prepare_zenity_theme](../packaging/progress.sh) |
| Uninstall the workstation or purge tracked packages | [remove_workstation](../install.sh) → [purge_packages](../install.sh) |
