# Operating system qualification

No release is production-certified. Tests used x86-64 KVM, BIOS, one VirtIO disk and NIC, user networking and DHCP. A provider appearing in the wizard does not mean that media is qualified.

|Guest and media|Method|Evidence|
|---|---|---|
|Ubuntu Server 24.04.5 live-server amd64|Signed SHA256SUMS, casper kernel/initrd, CIDATA Subiquity|Installed and verified locally and via loopback SSH. Guest agent, automation, baseline, first-boot identity and SPICE/VNC exercised.|
|Ubuntu Desktop 24.04 amd64|Official GNOME VDI media, cloud-config|Signed catalog selection checked; desktop installation not verified.|
|Debian 13.8.0 amd64 netinst|Signed SHA256SUMS, injected preseed.cfg|Cinnamon VDI GTK startup verified separately. Server installed locally. Guest reported Debian 13, configured account, installer marker and active SSH.|
|Ubuntu Server 22.04|Same server adapter|Not installed in this test.|
|Fedora Server 44 DVD|Pinned SHA-256, injected kickstart.cfg and installer kernel|Experimental; generated only. Do not substitute live Workstation media.|
|openSUSE Leap 15.6, SLES 15|AutoYaST autoyast.xml on RTDSETUP media|Experimental. Pinned Leap DVD, user-supplied SLES ISO. Registration may require input.|
|openSUSE Leap 16.0|[Agama profile](https://agama-project.github.io/docs/user/reference/profile/users) in agama.json on RTDSETUP media|Experimental. Pinned offline image. Boot paths, patterns and product selection need installation testing.|
|Windows 10/11 and Server|Licensed user-supplied media and built-in Autounattend.xml|Experimental. Version is the osinfo suffix, e.g. 11 or 2k22. No Windows media tested. Accept licensing and select an edition in Setup if prompted. Password encoding is reversible. Unmapped time zones use UTC. No automatic VirtIO driver pack, product key handling or guest-agent installer. Without an installed QEMU guest agent verification fails.|

The release picker checks stable Ubuntu, Debian, Fedora and openSUSE channels. Ubuntu and Debian resolve a current point release before searching local files. Verified the Ubuntu 26.04.1 Desktop image in a boot pool and resolved catalog entries for Ubuntu Server 26.10, Debian 13.8.0, Fedora 45 Server and Leap 16.1. These are media checks, not full installation tests. New Fedora Server images use the release JSON SHA-256; newer Leap offline media use the vendor SHA-512. For reproducibility select a specific ISO and pin its digest. Tested SHA-256:

- Ubuntu: `97f3d7ffb032c3eb3b23d2c8be9cc76e60c2c1f2c0146ba5ba9fe01cafae0fd8`
- Debian: `3770c7a54890f7574a68a8b402e553806a81d6bccfb379554caad3a9a857931e`

Commercial media is never bundled. Ubuntu Desktop, Fedora Workstation live, ARM guests, Agama and arbitrary customized media are not qualified.

## RTD preset coverage

The [recipe catalog](HELP.md#use-rtd-auto-install-presets) describes software selection, not OS qualification. The Tumbleweed DVD uses the publisher's current HTTPS SHA-256 listing and AutoYaST. Fedora desktop recipes require access to the matching Everything repository. RHEL Workstation expects a supplied installation DVD and Kickstart; subscription packages may require separate registration. Zorin Core expects a Ubiquity image with casper/initrd.zstd. Kali expects an installer image with the graphical Debian installer, not live media. These additional media, desktop patterns and service configurations have not been qualified end-to-end.
