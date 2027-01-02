#!/bin/sh
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  build-deb.sh // Linux
#:: Author(s):    RTD team
#:: Version:      Repository revision
#::
#:: Purpose:      Stage the Debian package under a temporary build root.
#:: Value:        Build a distributable package without changing the live installation.
#:: Usage:        Run from the checkout as a regular user; output goes to dist/.
#:: Examples:     sh packaging/build-deb.sh
#:: Dependencies: POSIX shell, dpkg-deb, sed and coreutils.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

set -eu
cd "$(dirname "$0")/.."
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
pkg="$stage/usr/lib/python3/dist-packages/rtd_vw"
docs="$stage/usr/share/doc/rtd-vw"
mkdir -p "$stage/DEBIAN" "$pkg" "$docs/examples" "$stage/usr/bin" "$stage/usr/share/applications" dist
cp rtd_vw/*.py rtd_vw/*.css rtd_vw/ssh-strict "$pkg/"
cp doc/*.md profile.schema.json "$docs/"
cp examples/*.yaml "$docs/examples/"
# The installed examples and schema sit alongside their guide.
sed -i 's|](../examples/|](examples/|g;s|](../profile.schema.json)|](profile.schema.json)|g' "$docs/CONFIGURATION_SCHEMA.md"
mkdir -p "$docs/images"
cp doc/images/*.png doc/images/installer.svg "$docs/images/"
cp rtd-vw.desktop "$stage/usr/share/applications/"
install -D -m 644 rtd_vw/rtd-vw.svg "$stage/usr/share/icons/hicolor/scalable/apps/rtd-vw.svg"
printf '#!/usr/bin/python3\nfrom rtd_vw.cli import main\nraise SystemExit(main())\n' >"$stage/usr/bin/rtd-vw"
chmod 755 "$stage/usr/bin/rtd-vw"
install -D -m 755 rtd-workstation "$stage/usr/lib/rtd-vw/rtd-workstation"
install -D -m 644 packaging/prerequisites.sh "$stage/usr/lib/rtd-vw/packaging/prerequisites.sh"
ln -s ../lib/rtd-vw/rtd-workstation "$stage/usr/bin/rtd-workstation"
cat >"$stage/DEBIAN/control" <<'CONTROL'
Package: rtd-vw
Version: 0.4.0
Section: admin
Priority: optional
Architecture: all
Maintainer: RTD Virtualization Workstation <maintainer@localhost>
Depends: python3 (>= 3.11), python3-gi, python3-gi-cairo, python3-libvirt, python3-keyring (>= 24), python3-secretstorage, python3-pydantic (>= 2.6), python3-yaml (>= 6), gir1.2-gtk-3.0, gir1.2-gtk-vnc-2.0, gir1.2-spiceclientgtk-3.0, gir1.2-vte-2.91, openssh-client, openssl, libvirt-clients, virt-install | virtinst
Recommends: remmina, remmina-plugin-rdp, gir1.2-libvirt-glib-1.0, acl, gstreamer1.0-plugins-good, gstreamer1.0-pulseaudio, xorriso, gpgv, gpg, ubuntu-keyring, osinfo-db
Description: RTD Virtualization Workstation (experimental)
 Native GTK desktop and command line client for KVM and QEMU.
CONTROL
chmod -R go-w "$stage"
chmod 755 "$stage"
dpkg-deb --root-owner-group --build "$stage" dist/rtd-vw_0.4.0_all.deb
