#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
pkg="$stage/usr/lib/python3/dist-packages/rtd_vw"
docs="$stage/usr/share/doc/rtd-vw"
mkdir -p "$stage/DEBIAN" "$pkg" "$docs/examples" "$stage/usr/bin" "$stage/usr/share/applications" dist
cp rtd_vw/*.py rtd_vw/*.css rtd_vw/ssh-strict "$pkg/"
cp *.md profile.schema.json "$docs/"
cp examples/*.yaml "$docs/examples/"
mkdir -p "$docs/docs"
cp docs/*.png "$docs/docs/"
cp rtd-vw.desktop "$stage/usr/share/applications/"
for entry in rtd-vw:cli rtd-workstation:desktop; do
    binary="$stage/usr/bin/${entry%:*}"
    printf '#!/usr/bin/python3\nfrom rtd_vw.%s import main\nraise SystemExit(main())\n' "${entry#*:}" >"$binary"
    chmod 755 "$binary"
done
cat >"$stage/DEBIAN/control" <<'CONTROL'
Package: rtd-vw
Version: 0.3.0
Section: admin
Priority: optional
Architecture: all
Maintainer: RTD Virtualization Workstation <maintainer@localhost>
Depends: python3 (>= 3.11), python3-gi, python3-gi-cairo, python3-libvirt, python3-keyring, python3-pydantic (>= 2.6), python3-yaml, gir1.2-gtk-3.0, gir1.2-gtk-vnc-2.0, gir1.2-spiceclientgtk-3.0, gir1.2-vte-2.91, openssh-client, openssl, libvirt-clients, virt-install | virtinst
Recommends: gstreamer1.0-plugins-good, gstreamer1.0-pulseaudio, xorriso, gpgv, gpg, ubuntu-keyring, osinfo-db
Description: RTD Virtualization Workstation (experimental)
 Native GTK desktop and command line client for KVM and QEMU.
CONTROL
chmod -R go-w "$stage"
chmod 755 "$stage"
dpkg-deb --root-owner-group --build "$stage" dist/rtd-vw_0.3.0_all.deb
