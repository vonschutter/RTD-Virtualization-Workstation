# Operating system qualification

No release is production-certified. Tests used x86-64 KVM, BIOS, one VirtIO disk and NIC, user networking and DHCP. A provider appearing in the wizard does not mean that media is qualified.

|Guest and media|Method|Evidence|
|---|---|---|
|Ubuntu Server 24.04.5 live-server amd64|Signed SHA256SUMS, casper kernel/initrd, CIDATA Subiquity|Installed and verified locally and via loopback SSH. Guest agent, automation, baseline, first-boot identity and SPICE/VNC exercised.|
|Ubuntu Desktop 24.04 amd64|Official GNOME VDI media, cloud-config|Signed catalog selection checked; desktop installation not verified.|
|Ubuntu Desktop 26.04 LTS amd64|GNOME, CIDATA Subiquity|Installed unattended, including security updates. After disk boot the guest agent confirmed the user, Swedish keyboard, Ubuntu desktop session, installation marker and cloud-init completion.|
|Debian 13.8.0 amd64 netinst|Signed SHA256SUMS, injected preseed.cfg|Server installed locally. Guest reported Debian 13, configured account, installer marker and active SSH.|
|Debian 13.8.0 amd64 netinst|GTK Preseed, GNOME, RTD VDI tools|Fresh KVM install completed with Git and Python installed by pkgsel. Verified SSH key, disabled APT CD source, one automatic graphical login, wallpaper, privileged bundle dashboard and normal sign-in on reboot.|
|Debian 13.4.0 amd64 netinst|GTK Preseed, Cinnamon|Unattended install and disk boot. Guest agent confirmed the user, Swedish keyboard, Cinnamon session and installation marker.|
|Kali 2026.3 amd64 installer|GTK Preseed, Xfce|Unattended install and disk boot. Verified user, Swedish keyboard, Xfce session and installation marker via guest agent.|
|Zorin OS 18.1 Core|Ubiquity, injected Preseed|Unattended install and disk boot. Verified user, Swedish keyboard, Zorin desktop and installation marker via guest agent.|
|Ubuntu Server 22.04|Same server adapter|Not installed in this test.|
|Fedora Server 44 DVD|Pinned SHA-256, injected kickstart.cfg and installer kernel|Minimal preset installed unattended; user, Fedora 44 and installer marker confirmed by guest agent after disk boot. Do not substitute live media.|
|Fedora Server 44 DVD + Everything|Graphical Kickstart, KDE|Installed unattended. Verified Fedora 44, the user, Plasma session and installation marker via guest agent after disk boot.|
|openSUSE Tumbleweed DVD Snapshot20261227 + OSS|AutoYaST, GNOME, RTD VDI|Tested disk installation and first boot under KVM. Verified RTD tools, temporary sign-in, wallpaper, GTK picker and SPICE with guest-exec disabled. See [test details](TESTING.md#rtd-first-desktop-login).|
|openSUSE Tumbleweed DVD Snapshot20260420 + OSS|AutoYaST, KDE|Installed unattended with the DVD retained during second-stage setup. Verified the login screen, account, Plasma session and second-stage marker. The guest agent permitted file reads but disabled guest-exec, so optional guest scripts require separate configuration.|
|openSUSE Leap 15.6, SLES 15|AutoYaST autoyast.xml on RTDSETUP media|Experimental. Generated profiles checked, not installed. Use full SLES media; product selected, registration deferred.|
|openSUSE Leap 16.0|[Agama profile](https://agama-project.github.io/docs/user/reference/profile/users) in agama.json on RTDSETUP media|Offline image installed unattended. Verified the account and SSH key, RTD setup, Plasma login and wallpaper, GTK bundle picker, SPICE and guest-agent receipts.|
|RHEL 9 and 10|User-supplied DVD and Kickstart|Parsed generated answers with matching pykickstart validators. No licensed installation tested.|
|Windows 10/11 and Server|Licensed user-supplied media and Autounattend.xml|Experimental. Generated and parsed XML and created answer CDs with real virtio-win drivers and guest agent for 10, 11 and 2k22. No licensed install tested. See [Windows prerequisites](HELP.md#install-windows-11). Password encoding is reversible. Unmapped time zones use UTC.|

The release picker checks stable Ubuntu, Debian, Fedora and openSUSE channels. Ubuntu and Debian resolve a current point release before searching local files. Verified the Ubuntu 26.04.1 Desktop image in a boot pool and resolved catalog entries for Ubuntu Server 26.10, Debian 13.8.0, Fedora 45 Server and Leap 16.1. These are media checks, not full installation tests. New Fedora Server images use the release JSON SHA-256; newer Leap offline media use the vendor SHA-512. For reproducibility select a specific ISO and pin its digest. Tested SHA-256:

- Ubuntu: `97f3d7ffb032c3eb3b23d2c8be9cc76e60c2c1f2c0146ba5ba9fe01cafae0fd8`
- Debian: `3770c7a54890f7574a68a8b402e553806a81d6bccfb379554caad3a9a857931e`

Commercial media is never bundled. Do not extrapolate these results to live Fedora images, ARM guests, custom media or different hardware.

## RTD preset coverage

The [recipe catalog](HELP.md#use-rtd-auto-install-presets) describes software selection, not OS qualification. The Tumbleweed DVD uses the publisher's current HTTPS SHA-256 listing and AutoYaST. Fedora desktop recipes require access to the matching Everything repository. RHEL Workstation expects a supplied installation DVD and Kickstart; subscription packages may require separate registration. Zorin Core expects a Ubiquity image with casper/initrd.zstd. Kali expects an installer image with the graphical Debian installer, not live media. Only the combinations explicitly marked as installed above have guest-boot evidence. Service configuration, external repositories and other presets require separate checks.
