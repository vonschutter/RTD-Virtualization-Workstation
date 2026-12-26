# RTD capability matrix

Reviewed [RTD-Setup](https://github.com/vonschutter/RTD-Setup/tree/8c2b20a0ff4963698ff8940407ada40a1b5b9bc7) at 8c2b20a, including core/_rtd_library and modules/vm-tool.mod. This is format and tool interoperability, not a dependency on an installed RTD checkout.

|Reference|Reuse / refactor|Constraints, dependencies and risk|
|---|---|---|
|rtd-vm-tool, rtd-vm-tool-gtk|Retain server/VDI distinction and template names, replace menu dispatch|Root, Byobu, Zenity, dialog and ambient variables are not a safe service API; never source the library|
|write_host, write_status, write_information, write_warning, write_error|Replace terminal output with structured events|Do not parse translated text or log arguments; media::write_iso writes physical media and is deliberately excluded|
|ubuntu::download_iso, kvm::get_fedora_workstation_iso, system::download_and_manipulate_iso_debian|Reuse release/source conventions, require verified content|Mirror changes, desktop vs server boot paths; never accept an unverified fallback|
|system::make_preseed_cfg, generate_cloudconfig, generate_ks_cfg_file, generate_autoyast_file, oem::task::auto_install_iso_windows|Reuse installer formats not shell interpolation; generate native answers and allow a trusted per-deployment replacement|Installer versions, edition, drivers and answer injection need per-media tests|
|kvm::make_vm_now_from_ubuntu_com and siblings, create_expanding_vm_hardisk, wait_for_domain_start|Keep casper, CIDATA, virt-install and guest-agent channel; separate disk allocation and readiness|Running does not mean installed. Do not invoke broad cleanup_unused_qcow_images|
|kvm::template_metadata_write, clone_template_vm::_clone_from_category|Read JSON labels, reuse virt-clone and optional offline virt-sysprep / virt-customize|Stopped source, libguestfs required for customization. Never assume a clone has a unique in-guest identity|
|kvm::cicd::_render_user_data, configure_vm_with_ansible_pull, GTK post-clone handler|Carry forward first-boot ansible-pull and RTD guest scripts with explicit trust|No arbitrary host callback, no embedded repository credentials. Review repository contents before granting guest root|
|Missing in menu stack|Multi-host navigation, embedded displays, persistent deployment tracking, schema and API|SSH host keys, libvirt ACLs, transient failures, daemon/session lifetime|

The desktop discovers RTD v1 metadata by VM name, legacy template names and local template marks. Template Manager uses the RTD Server and VDI catalogs, with a manual ISO option. New names follow `Template_OS_Server_Workload` or `Template_OS_VDI_Desktop`. The clone dialog strips RTD prefixes, timestamps and internal suffixes before numbering the guest. New server/VDI templates carry a libvirt title of the form `RTD:server:ubuntu:building`, changing to `ready` after verification and shutdown. Interactive builds use `manual` and require operator confirmation. Full clones remove the template title. The CLI accepts `vm clone SOURCE --name NAME --tshirt-size M --guest-identity`; the same XS–XL settings drive desktop deployment. No RTD-Setup metadata is overwritten.

## RTD Admin Tools and macOS KVM

Use **Main Menu → Create macOS VM…** on the local system connection. Install RTD Core Admin Tools first. The launcher opens the existing GTK assistant as the desktop user and refreshes the inventory when it closes. It cannot target a remote or session libvirt connection. Defining a VM does not complete macOS Recovery.

New Linux presets in the wizard select **Guest admin tools → RTD · match preset**. Review the chosen profile before launching. This downloads a checksum-verified RTD installer from GitHub and runs it as root in the guest. Choose **No RTD suite** to skip it. Existing profiles default to off. Minecraft presets retain their manager-only install when the suite is off. Custom answers, manual boot and Windows do not run the Linux installer.

Core only is for servers. Desktop and VDI include Core, Desktop and Themes. Workstation owns verification, snapshots and shutdown; no second OEM reseal is scheduled. Agama requires guest execution after the OS boots. Other built-in Linux renderers stage the tools in their native installation hooks. A missing or mismatched guest receipt blocks verification. Network access is required for the selected repositories.

## Installation recipes and account migration

[Presets](rtd_vw/presets.py) map all 14 server and 28 desktop entries from vm-tool.mod, plus Debian KVM, Minecraft and Ansible variants. [Providers](rtd_vw/providers.py) render guest-native answers without importing shell functions. Fedora desktop and Ansible recipes add the Everything repository. Minecraft installs the RTD manager from the pinned RTD-Core-Admin-Tools revision after SHA-256 verification; it does not run it automatically.

The [reader](rtd_vw/legacy.py) uses `$XDG_CONFIG_HOME/rtd/build_defaults.inf` (default `~/.config/rtd/build_defaults.inf`), or `_OEM_USER_VM_PREFERENCES`. Saved Preference_InitialUser, InitialUserFullName, InitialUserGroup, InitialUserPassword, InitialKeyboardLayout, InitialLanguage, InitialLanguageEncoding, InitialTimeZone and CopySSHKey fields take precedence over their OEM environment defaults. The parser does not source the file or import disk and wireless secrets. A time zone misplaced in the encoding column by an older form is recovered. A stored workstation account wins until explicitly reloaded.

Only regular files owned by the desktop user and not writable by group or others are read. Keep build defaults private (mode 0600). Public key discovery reads `~/.ssh/*.pub`, ignores symlinks, deduplicates key material and omits comments. A saved empty key list stays empty. No hash or private key is exported to a profile.
