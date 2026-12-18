#!/usr/bin/env bash
#
#::                           RTD Virtualization Workstation Installer
#::                                I N S T A L L    H E L P E R
#::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#:::::::::::::::::::::::::::://           install.sh          //::::::::::::::::::::::::::::::::::::::// Linux //::::::::
#:: Software:   rtd-virtualization-workstation
#:: Script:     install.sh
#:: Author(s):  RTD Team (vonschutter)
#:: Version:    1.0
#::
#:: Purpose:     Install the checkout system-wide, or stage it under DESTDIR for packaging.
#::
#:: Usage:       "sudo ./install.sh"  |  "./install.sh --check"  |  "curl -fsSL URL | bash"
#::
#:: Requires:    bash >= 4.4
#::
#:: Notes:      DESTDIR stages files only; no host packages are changed.
#::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::


set -euo pipefail
umask 022
# Print phase boundaries, not estimated download times. Keep logged output readable.
install_progress() {
    local index=$1 n remaining='' bar='' percent
    local -a steps=('Check system' 'Install packages' 'Verify runtime' 'Copy workstation' 'Register desktop menu' 'Complete')
    if [[ -n ${DESTDIR:-} ]]; then
        steps=('Check staging path' 'Copy workstation' 'Register desktop menu' 'Complete')
        if (( index >= 3 )); then index=$((index - 2)); fi
    fi
    if (( index == 0 )); then
        printf '\n  RTD Virtualization Workstation  |  Installer\n  --------------------------------------------\n'
    fi
    percent=$((100 * index / (${#steps[@]} - 1)))
    for ((n=0; n<25; n++)); do
        if (( n * 4 < percent )); then bar+='#'; else bar+='-'; fi
    done
    for ((n=index+1; n<${#steps[@]}; n++)); do
        remaining+="${remaining:+ → }${steps[n]}"
    done
    printf '\n  [%s] %3d%%  %s\n' "$bar" "$percent" "${steps[index]}"
    if [[ -n $remaining ]]; then printf '  Remaining: %s\n' "$remaining"; fi
}

# Capture at top level: stdin has no source path. Never trust a checkout
# just because it happens to be in the caller's current working directory.
script=${BASH_SOURCE[0]:-}
source_dir=
if [[ -n $script && -f $script ]]; then
    source_dir=$(dirname -- "$(readlink -f -- "$script")")
fi

install_git() {
    # The checkout and its full prerequisite helper are not available yet.
    if command -v apt-get >/dev/null; then
        "$@" apt-get update
        "$@" apt-get install -y --no-remove git ca-certificates
    elif command -v zypper >/dev/null; then
        "$@" zypper --non-interactive install git-core ca-certificates
    elif command -v dnf >/dev/null; then
        "$@" dnf install -y git-core ca-certificates
    else
        echo "Install Git and CA certificates first (no APT, DNF or Zypper found)." >&2
        return 1
    fi
}

bootstrap() {
    local repository=https://github.com/vonschutter/RTD-Virtualization-Workstation.git
    local -a elevate=()
    if [[ -z $root && ${1:-} != --check && $EUID != 0 ]]; then
        if ! command -v sudo >/dev/null; then
            echo "Run the installer as root or install sudo." >&2
            return 1
        fi
        elevate=(sudo --)
    fi
    if ! command -v git >/dev/null; then
        if [[ -n $root || ${1:-} == --check ]]; then
            echo "Git is required for a standalone download. Run from a checkout instead." >&2
            return 1
        fi
        echo "Installing Git and CA certificates…"
        install_git "${elevate[@]}"
        command -v git >/dev/null || { echo "Git installation failed." >&2; return 1; }
    fi

    checkout_tmp=$(mktemp -d -- "${TMPDIR:-/tmp}/rtd-workstation.XXXXXXXX")
    trap 'rm -r -- "$checkout_tmp" </dev/null' EXIT
    trap 'exit 129' HUP
    trap 'exit 130' INT
    trap 'exit 143' TERM
    echo "Downloading RTD Virtualization Workstation…"
    GIT_TERMINAL_PROMPT=0 git clone --depth 1 --single-branch --branch master \
        -- "$repository" "$checkout_tmp/repo"
    if [[ ! -f $checkout_tmp/repo/install.sh || ! -f $checkout_tmp/repo/packaging/prerequisites.sh ||
          ! -f $checkout_tmp/repo/rtd_vw/__main__.py ]]; then
        echo "The downloaded checkout is missing installer files." >&2
        return 1
    fi
    "${elevate[@]}" /bin/bash "$checkout_tmp/repo/install.sh" "$@"
}

# Bash must receive the complete block before a streamed install can start.
{
    prefix=/opt/rtd-virtualization-workstation
    root=${DESTDIR:-}
    case ${1:-} in
        --help|-h) echo "Usage: sudo ./install.sh (install dependencies and application) or ./install.sh --check (read only)"; exit 0 ;;
        --check|'') ;;
        *) echo "Unknown option: $1. See --help." >&2; exit 2 ;;
    esac
    if (( $# > 1 )); then echo "Too many arguments. See --help." >&2; exit 2; fi
    if [[ -n $root && ${1:-} == --check ]]; then
        echo "--check inspects the running system. Unset DESTDIR first." >&2
        exit 2
    fi
    if [[ -n $root && $root != /* ]]; then
        echo "DESTDIR must be an absolute path." >&2
        exit 1
    fi
    if [[ -z $source_dir || ! -f $source_dir/packaging/prerequisites.sh || ! -f $source_dir/rtd_vw/__main__.py ]]; then
        bootstrap "$@" </dev/null
        exit 0
    fi
    if [[ -z $root && $EUID != 0 && ${1:-} != --check ]]; then
        echo "Run sudo ./install.sh to install for all users." >&2
        exit 1
    fi

    app=$root$prefix
    applications=$root/usr/local/share/applications
    cd -- "$source_dir"
    if [[ -L $app || ( $source_dir -ef $app && ${1:-} != --check ) ]]; then
        echo "Install from a separate checkout into a non-symlink directory." >&2
        exit 1
    fi

    if [[ ${1:-} != --check ]]; then install_progress 0; fi
    if [[ -z $root ]]; then
        export PATH=/usr/sbin:/usr/bin:/sbin:/bin
        # shellcheck source=packaging/prerequisites.sh
        source ./packaging/prerequisites.sh
        ensure_prerequisites "${1:-install}"
        echo "Prerequisite checks passed."
        if [[ ${1:-} == --check ]]; then exit 0; fi
    fi

    install_progress 3
    # Copy the working sources, not Git metadata, virtual environments, caches,
    # downloaded packages or unrelated files from the developer's checkout.
    mkdir -p -- "$app" "$applications"
    for file in .gitignore ./*.md pyproject.toml profile.schema.json rtd-vw.desktop packaging/ubuntu-cd.asc \
        rtd_vw/*.py rtd_vw/*.css docs/*.png image/README/*.png examples/*.yaml tests/*.py; do
        install -D -m 644 -- "$file" "$app/$file"
    done
    for file in install.sh rtd-workstation rtd_vw/ssh-strict packaging/*.sh tools/index.py; do
        install -D -m 755 -- "$file" "$app/$file"
    done

    install_progress 4
    # One XDG desktop entry serves both GNOME and KDE. Leave the packaged
    # desktop template in the installation unchanged.
    entry=$(mktemp "$applications/.rtd-vw.XXXXXX.desktop")
    trap 'if [[ -f $entry ]]; then unlink "$entry"; fi' EXIT
    sed "s|^Exec=.*|Exec=$prefix/rtd-workstation|" "$app/rtd-vw.desktop" > "$entry"
    if command -v desktop-file-validate >/dev/null; then
        desktop-file-validate "$entry"
    fi
    chmod 644 "$entry"
    mv -fT -- "$entry" "$applications/rtd-vw.desktop"
    if [[ -z $root ]] && command -v update-desktop-database >/dev/null; then
        update-desktop-database "$applications" || echo "Could not refresh the desktop cache." >&2
    fi
    install_progress 5
    printf 'Installed in %s\nMenu entry: %s/rtd-vw.desktop\n' "$app" "$applications"
}
