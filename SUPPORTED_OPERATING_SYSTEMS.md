# Operating system qualification

No release is production-certified. Tests used x86-64 KVM, BIOS, one VirtIO disk and NIC, user networking and DHCP. A provider appearing in the wizard does not mean that media is qualified.

|Guest and media|Method|Evidence|
|---|---|---|
|Ubuntu Server 24.04.5 live-server amd64|Signed SHA256SUMS, casper kernel/initrd, CIDATA Subiquity|Installed and verified locally and via loopback SSH. Guest agent, automation, baseline, first-boot identity and SPICE/VNC exercised.|
|Debian 13.8.0 amd64 netinst|Signed SHA256SUMS, injected preseed.cfg|Installed locally. Guest reported Debian 13, configured account, installer marker and active SSH.|
|Ubuntu Server 22.04|Same server adapter|Not installed in this test.|
|Fedora Server DVD|Injected ks.cfg and installer kernel|Experimental; generated only. Do not substitute live Workstation media.|
|openSUSE Leap, SLES|virt-install --unattended with target osinfo database|Experimental. Requires matching AutoYaST-capable media, release ID and guest agent. Agama-only releases are not supported.|
|Windows 10/11 and Server|Licensed user-supplied media and target libosinfo Autounattend scripts|Experimental. Version is the osinfo suffix, e.g. 11 or 2k22. No Windows media tested. No automatic VirtIO driver pack, product key handling or guest-agent installer. Without an installed QEMU guest agent verification fails.|

Official catalogs resolve a current point release, so a newer image is not automatically qualified. For reproducibility select a specific ISO and pin its digest. Tested SHA-256:

- Ubuntu: `97f3d7ffb032c3eb3b23d2c8be9cc76e60c2c1f2c0146ba5ba9fe01cafae0fd8`
- Debian: `3770c7a54890f7574a68a8b402e553806a81d6bccfb379554caad3a9a857931e`

Commercial media is never bundled. Ubuntu Desktop, Fedora Workstation live, ARM guests, Agama and arbitrary customized media are not qualified.
