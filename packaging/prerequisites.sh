#!/usr/bin/env bash
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::  prerequisites.sh // Linux
#:: Author(s):    RTD team
#:: Version:      Repository revision
#::
#:: Purpose:      Detect the package family and check Workstation runtime dependencies.
#:: Value:        Separate read-only probes from privileged package repair.
#:: Usage:        Source from install.sh; use --check before requesting --repair.
#:: Examples:     ./install.sh --check
#::               sudo ./install.sh --repair
#:: Dependencies: Bash, os-release, Python 3 and the native package manager.
#:::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::

detect_family() {
        # Match the system ID or a compatible parent to a supported package family.
        local id
        local -a related
        read -r -a related <<< "${ID_LIKE:-}"

        for id in "${ID:-}" "${related[@]}"; do

                case "${id,,}" in
                        debian|ubuntu|linuxmint|pop|raspbian) echo debian; return ;;
                        fedora|rhel|centos|rocky|almalinux|nobara) echo fedora; return ;;
                        suse|opensuse*|sles|sled|sle) echo suse; return ;;
                esac

        done

        echo "Unsupported system: ${PRETTY_NAME:-unknown}. Expected Debian, Fedora or SUSE family." >&2
        return 1
}

select_packages() {
        # Populate the native package and optional RDP lists for this distribution.
        packages=(acl ca-certificates desktop-file-utils openssl xorriso cpio osinfo-db swtpm)
        rdp_packages=(remmina remmina-plugin-rdp)

        case "$1" in
                debian)
                        manager=apt-get
                        packages+=(python3 python3-gi python3-gi-cairo python3-libvirt python3-keyring
                                python3-secretstorage python3-yaml python3-pydantic gir1.2-gtk-3.0
                                gir1.2-gtk-vnc-2.0 gir1.2-libvirt-glib-1.0 gir1.2-spiceclientgtk-3.0 gir1.2-vte-2.91
                                gstreamer1.0-plugins-good openssh-client libvirt-clients
                                libvirt-daemon-system qemu-system-x86 qemu-system-gui qemu-utils
                                guestfs-tools ovmf swtpm-tools gpg gpgv tzdata)
                ;;
                fedora)
                        manager=dnf
                        rdp_packages=(remmina remmina-plugins-rdp)
                        packages+=(python3 python3-gobject python3-cairo python3-libvirt python3-keyring
                                'python3dist(secretstorage)' 'python3dist(pyyaml)' python3-pydantic
                                gtk3 gtk-vnc2 libvirt-glib spice-gtk3 vte291 gstreamer1-plugins-good
                                openssh-clients libvirt-client libvirt-daemon-kvm libvirt-daemon-config-network
                                qemu-kvm qemu-img qemu-ui-spice-core qemu-char-spice qemu-audio-spice
                                qemu-device-usb-redirect qemu-device-display-virtio-vga virt-install guestfs-tools edk2-ovmf
                                swtpm-tools gnupg2 gnupg2-verify tzdata)
                ;;
                suse)
                        manager=zypper
                        packages+=(python3 python3-gobject python3-gobject-cairo python3-pycairo
                                python3-libvirt-python python3-keyring python3-SecretStorage python3-PyYAML
                                python3-pydantic typelib-1_0-Gtk-3_0 typelib-1_0-GtkVnc-2_0
                                typelib-1_0-LibvirtGLib-1_0 typelib-1_0-SpiceClientGtk-3_0 typelib-1_0-Vte-2_91
                                gstreamer-plugins-good openssh-clients libvirt-client libvirt-daemon-qemu
                                libvirt-daemon-config-network qemu-x86 qemu-tools qemu-spice qemu-audio-spice qemu-chardev-spice
                                qemu-hw-usb-redirect qemu-hw-display-virtio-vga virt-install guestfs-tools qemu-ovmf-x86_64 gpg2 timezone)
                ;;
                *) return 1 ;;
        esac

}

rdp_available() {
        # Check whether the desktop can launch an RDP session.
        local plugin
        command -v remmina >/dev/null || return 1

        for plugin in /usr/{,local/}lib{,64,/*}/remmina/plugins/remmina-plugin-rdp.so; do
                if [[ -f $plugin ]]; then return 0; fi
        done

        return 1
}

# Keep RDP in its own recorded transaction: some enterprise repositories
# omit Remmina. Missing it must not prevent use of SSH, SPICE or VNC.
install_rdp_client() {
        # Install the optional remote desktop client for this platform.
        if rdp_available; then return; fi
        echo "Installing Remote Desktop support: ${rdp_packages[*]}"

        case "$manager" in
                apt-get) install_transaction apt-get install -y --no-remove "${rdp_packages[@]}" ;;
                dnf) install_transaction dnf install -y "${rdp_packages[@]}" ;;
                zypper) install_transaction zypper --non-interactive install "${rdp_packages[@]}" ;;
        esac

}

# Only snapshot package changes around installation, not repository refreshes,
# Python checks, wheel downloads or the rest of the workstation installation.
install_transaction() {
        # Run the selected package manager transaction.
        if declare -F tracked_install >/dev/null; then
                tracked_install "$@"
        else
                "$@"
        fi
}

install_packages() {
        # Provision the host packages needed by Workstation.
        command -v "$manager" >/dev/null || {
                echo "Package manager $manager not found. Enable the distribution's package repositories first." >&2
                return 1
        }

        case "$manager" in
                apt-get)
                        apt-get update || return 1
                        # Debian 12 and Ubuntu 24.04 still package the tools as virtinst.
                        if apt-cache show virt-install 2>/dev/null | grep '^Package: virt-install$' >/dev/null; then
                                set -- "$@" virt-install
                        else
                                set -- "$@" virtinst
                        fi
                        # Newer Debian derivatives split the QEMU SPICE modules out.
                        if apt-cache show qemu-system-modules-spice 2>/dev/null | grep '^Package: qemu-system-modules-spice$' >/dev/null; then
                                set -- "$@" qemu-system-modules-spice
                        fi
                        install_transaction apt-get install -y --no-remove "$@"
                ;;
                dnf) install_transaction dnf install -y "$@" ;;
                zypper) install_transaction zypper --non-interactive install "$@" ;;
        esac

}

# Check the actual interpreter and typelibs, not just package database entries.
check_native_python() {
        # Probe the distribution Python runtime used by the installed launcher.
        "${1:-/usr/bin/python3}" -I - <<'PY'
import sys
if sys.version_info < (3, 11):
    sys.exit("RTD needs a distribution with Python 3.11 or newer and matching GTK/libvirt bindings.")
import cairo, gi, libvirt, libvirt_qemu
from importlib import import_module
gi.check_version("3.42.0")
gi.require_foreign("cairo")
for name, version in (("Gtk", "3.0"), ("GtkVnc", "2.0"), ("SpiceClientGLib", "2.0"),
                      ("SpiceClientGtk", "3.0"), ("Vte", "2.91")):
    gi.require_version(name, version)
    import_module("gi.repository." + name)
if libvirt.getVersion() < 9_000_000:
    sys.exit("RTD needs libvirt 9 or newer.")
PY
}

check_python_packages() {
        # Check Python imports in the target interpreter.
        "$1" -I - <<'PY'
import re, sys
from importlib.metadata import version
for package, minimum in (("pydantic", (2, 6)), ("keyring", (24, 0)), ("PyYAML", (6, 0))):
    current = version(package)
    if tuple(map(int, re.findall(r"\d+", current)[:2])) < minimum:
        sys.exit(f"{package} {current} is too old; need {minimum[0]}.{minimum[1]} or newer.")
import keyring, yaml, secretstorage
from pydantic import model_validator
PY
}

check_commands() {
        # Report missing host utilities before starting a guest operation.
        local cmd missing=0

        for cmd in ssh openssl virsh virt-install virt-clone virt-sysprep qemu-img \
                        qemu-system-x86_64 swtpm swtpm_setup getfacl setfacl xorriso cpio gpg gpgv desktop-file-validate; do
                if ! command -v "$cmd" >/dev/null; then
                        echo "Missing command: $cmd" >&2
                        missing=2
                fi
        done

        return "$missing"
}

# No package manager, host connection, or daemon probe on desktop startup.
# Missing tools allow a partial desktop; missing Python bindings do not.
check_console_runtime() {
        # Probe graphical console support separately from the command-line tools.
        check_native_python "$1" || return 1
        check_python_packages "$1" || return 1
        check_commands
}

check_prerequisites() {
        # Combine package, command and runtime checks without installing software.
        local failed=0
        : "${app:?Set the installation path first}"
        if ! rdp_available; then
                echo "Optional Remote Desktop support missing: install Remmina and its RDP plugin." >&2
        fi
        check_commands || failed=1
        if ! command -v virtqemud >/dev/null && ! command -v libvirtd >/dev/null; then
                echo "Missing libvirt QEMU daemon (virtqemud or libvirtd)." >&2
                failed=1
        fi
        if command -v qemu-system-x86_64 >/dev/null; then
                # -spice help exits 1 even when supported; the audio backend list exits 0.
                if ! qemu-system-x86_64 -audiodev help 2>&1 | grep -w spice >/dev/null ||
                                ! qemu-system-x86_64 -device help 2>/dev/null | grep 'usb-redir' >/dev/null; then
                        echo "QEMU lacks SPICE or USB redirection support." >&2
                        failed=1
                fi
        fi
        check_native_python "$1" || failed=1
        check_python_packages "$1" || failed=1
        if [[ ! -d /usr/share/osinfo/os ]]; then
                echo "Missing operating system database (osinfo-db)." >&2
                failed=1
        fi
        if [[ ! -r /usr/share/keyrings/ubuntu-archive-keyring.gpg && ! -s $app/ubuntu-cd.gpg ]]; then
                echo "Missing Ubuntu CD verification key." >&2
                failed=1
        fi
        if [[ ! -c /dev/kvm ]]; then
                echo "Warning: /dev/kvm unavailable. Local KVM needs hardware virtualization; remote hosts can still be used." >&2
        fi
        if [[ -d /run/systemd/system ]] && command -v systemctl >/dev/null &&
                        ! systemctl is-active --quiet libvirtd.socket libvirtd.service virtqemud.socket virtqemud.service; then
                echo "Warning: local libvirt is inactive. Start the appropriate libvirtd or virtqemud socket for local guests." >&2
        fi
        return "$failed"
}

ensure_prerequisites() {
        # Repair missing prerequisites and check the resulting runtime.
        local family python=/usr/bin/python3
        if [[ -r /etc/os-release ]]; then
                # shellcheck source=/dev/null
                source /etc/os-release
        else
                # shellcheck source=/dev/null
                source /usr/lib/os-release
        fi
        family=$(detect_family)
        select_packages "$family"
        if [[ -x $app/.venv/bin/python ]]; then
                python=$app/.venv/bin/python
        fi
        if [[ $1 == --check ]]; then
                check_prerequisites "$python"
                return
        fi
        if declare -F install_progress >/dev/null; then install_progress 1; fi
        echo "Installing RTD prerequisites for ${PRETTY_NAME:-$family} with $manager…"
        install_packages "${packages[@]}"
        if ! install_rdp_client; then
                echo "Remote Desktop support unavailable. You can retry from the VM overview." >&2
        fi
        check_native_python
        if ! check_python_packages "$python"; then
                echo "Installing compatible Python packages in $app/.venv (system Python is unchanged)."
                if [[ $family == debian ]]; then
                        install_transaction apt-get install -y --no-remove python3-venv
                else
                        install_packages python3-pip
                fi
                /usr/bin/python3 -I -m venv --system-site-packages "$app/.venv"
                python=$app/.venv/bin/python
                "$python" -I -m pip --isolated install --only-binary=:all: \
                        'pydantic>=2.6,<3' 'keyring>=24' 'PyYAML>=6' SecretStorage
        fi
        if [[ ! -r /usr/share/keyrings/ubuntu-archive-keyring.gpg ]]; then
                # Ubuntu CD Image Automatic Signing Key (2012), not a system trust anchor.
                local fingerprint
                fingerprint=$(gpg --batch --show-keys --with-colons packaging/ubuntu-cd.asc |
                        awk -F: '$1 == "fpr" {print $10}')
                [[ $fingerprint == 843938DF228D22F7B3742BC0D94AA3F0EFE21092 ]] || {
                        echo "Unexpected Ubuntu CD key." >&2
                        return 1
                }
                mkdir -p "$app"
                gpg --batch --yes --dearmor --output "$app/ubuntu-cd.gpg" packaging/ubuntu-cd.asc
        fi
        if declare -F install_progress >/dev/null; then install_progress 2; fi
        check_prerequisites "$python"
}
