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

The desktop discovers RTD v1 metadata by VM name, legacy template names and local template marks. New server/VDI templates carry a libvirt title of the form `RTD:server:ubuntu:building`, changing to `ready` after verification and shutdown. Interactive builds use `manual` and require operator confirmation. Full clones remove the template title. The CLI accepts `vm clone SOURCE --name NAME --tshirt-size M`; the same XS–XL settings drive desktop deployment. No RTD-Setup metadata is overwritten.
