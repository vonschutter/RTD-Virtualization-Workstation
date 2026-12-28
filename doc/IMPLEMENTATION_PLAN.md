# Running implementation checklist

Status as of 2026-12-18. Checks mark a delivered increment, not full production qualification. See [test evidence](TESTING.md). Unchecked items are not represented as working features.

|Phase|Delivered increment|Remaining release work|
|---|---|---|
|1|[x] RTD checkout matched upstream; matrix, boundaries and risks documented|[ ] Track future RTD schema changes|
|2|[x] GTK shell, contextual header, recent guests, searchable inventory, tabs, themes, persisted panes and notes, dashboard|[ ] Folders, drag-and-drop, tags and detailed aggregate graphs|
|3|[x] Multi-host URI inventory, SSH agent/config aliases, strict keys, test-and-add, persistent inventory, lifecycle events and periodic reconciliation|[ ] Separate physical host and system-daemon qualification; guided preparation, per-host defaults and full dependency checks|
|4|[x] Power controls, removal without disks, embedded VNC/SPICE, detachable displays, serial and SSH terminals, automatic display reconnect, SPICE clipboard, USB selection, audio and monitor windows|[ ] Physical USB, guest desktop and audio endpoint qualification; additional shortcuts and migration|
|5|[x] Interactive ISO boot, custom answers, global setup defaults, extra disks and NICs, setup assistant and profile review, CPU, memory, disk, NIC, firmware, TPM, offline device XML, backup/rollback|[ ] Disk import, live editing, pinning and further device-specific editors|
|6|[x] Signed Ubuntu/Debian catalogs, pinned Fedora/Leap downloads, custom HTTPS and local checksums, content cache, progress, staged media cleanup, pause/resume/cancel for separate download jobs|[ ] Persistent partial transfers, cross-host copy, cache eviction and additional signed catalogs|
|7|[x] Ubuntu Server CIDATA and Debian Preseed installations; Fedora Kickstart generator and native AutoYaST and Agama generation|[ ] Qualify Fedora/SUSE media, desktops, static IP, encryption, advanced partitions and multi-user policies|
|8|[x] User media and built-in Windows answer generation, SATA/e1000e defaults and PowerShell transport|[ ] Licensed Windows testing, edition/driver selection, automatic agent install, Sysprep and multiple reboot handling|
|9|[x] Ordered trusted guest jobs via QGA, exit checks, retries, incremental batched task events, interrupted-worker detection, scripts-only mode, RTD labels and Ansible Pull adapter|[ ] Full stage scheduling, non-root jobs, arguments, secret injection, safe output capture and post-reboot continuation|
|10|[x] Server/VDI creation, separate template inventory, detached sized full clones, explicit identity policy, Linux identity regeneration, offline sysprep option, snapshot hierarchy and baseline|[ ] Linked clone dependency tracking, versioned templates and per-snapshot storage measurement|
|11|[x] Pool/network inspection, directory pools, QCOW2 creation, NAT/isolated/bridge definitions, DHCP range, activation and autostart|[ ] LVM/NFS creation, conversion/resizing, orphan analysis, reservations, DNS and forwarding editor|
|12|[x] CLI, Bash and desktop launchers, phased installer progress, packaging, automated tests, examples and documentation|[ ] Clean installation/upgrade CI, full cross-distribution and hardware matrix, interruption recovery, notifications and scheduled deployments|

## Desktop usability

See the [GNOME usability plan](GNOME_UX_PLAN.md) for the 0.2.0 changes and outstanding accessibility and usability checks.

## Release order

1. Exercise system-daemon volume ownership, AppArmor/SELinux, constrained SSH sessions, failed installs and orphan recovery on separate lab hosts. Require a verified guest, script exit and independent clone identity for each release.
2. Qualify explicit installer and driver combinations. Preserve media hashes and guest-agent evidence. Reject unsupported combinations rather than substituting a generic install.
3. Extend the profile schema with migration tests before adding storage, network and automation fields. Add destructive storage operations only with dependency checks and explicit review.
