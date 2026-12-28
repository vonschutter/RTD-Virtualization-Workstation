# Product requirements

Target Linux x86-64 KVM hosts and a non-root Linux desktop. Preserve RTD CLI behavior. A release must support local and SSH inventory, lifecycle, embedded console, hardware editing, verified media, unattended provisioning, trusted automation, reusable profiles, templates, snapshots, storage and networks. Both interfaces must use the same services.

Release gate: on a clean remote host choose a release, verify media, set hardware, identity, localization and packages, trust a script, save a profile, launch, observe the installer, disconnect and reconnect, verify first boot and script result, take a baseline, clone and verify independent identity. Repeat per advertised media combination. A running domain alone is never evidence of success. Keep unfinished items visible in IMPLEMENTATION_PLAN.md.
