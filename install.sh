#!/usr/bin/env bash
#
#::                           RTD Virtualization Workstation Installer
#::                                I N S T A L L    H E L P E R
#::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#:::::::::::::::::::::::::::://           install.sh          //::::::::::::::::::::::::::::::::::::::// Linux //::::::::
#:: Software:   rtd-virtualization-workstation
#:: Script:     install.sh
#:: Author(s):  RTD Team (vonschutter)
#:: Version:    1.2
#::
#:: Purpose:     Install, repair, remove or purge RTD Workstation while preserving guests and personal data.
#::
#:: Value:        Check prerequisites before authorizing a live installation.
#::
#:: Usage:       "sudo ./install.sh"  |  "./install.sh --check"  |  "curl -fsSL URL | bash"
#::
#:: Removal:    sudo ./install.sh --uninstall  |  sudo ./install.sh --purge
#::
#:: Examples:     ./install.sh --check
#::
#:: Dependencies: bash >= 4.4
#::
#:: Notes:      Progress uses Zenity, dialog or text. DESTDIR stages files only.
#::             Upgrades retire the unmodified managed Python login helper;
#::             new guest answers use the installed Core Bash library.
#::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::
#::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::


set -euo pipefail
umask 022

# Capture at top level: stdin has no source path. Never trust a checkout
# just because it happens to be in the caller's current working directory.
script=${BASH_SOURCE[0]:-}
source_dir=
if [[ -n $script && -f $script ]]; then
        source_dir=$(dirname -- "$(readlink -f -- "$script")")
fi

# Track new package names, including dependencies, across upgrades. The receipt
# lives outside /opt so an uninstall can be followed by a purge later.
package_inventory() {
        # Record installed packages so purge can distinguish pre-existing software.

        case "$1" in
                deb) dpkg-query -W -f='${Package}:${Architecture}\n' ;;
                rpm) rpm -qa --qf '%{NAME}.%{ARCH}\n' | grep -v '^gpg-pubkey\.' ;;
        esac | LC_ALL=C sort -u

}

tracked_install() {
        # Track the package changes made by this installation.
        local backend state=/var/lib/rtd-vw-installer
        if command -v dpkg-query >/dev/null && command -v apt-get >/dev/null; then
                backend=deb
        elif command -v rpm >/dev/null; then
                backend=rpm
        else
                "$@"
                return
        fi
        (
                export LC_ALL=C
                [[ ! -L $state && ! -L $state/$backend ]] || exit 1
                # Optional transactions may be called in a conditional (no errexit).
                install -d -m 700 "$state" || exit 1
                temp=$(mktemp -d "$state/run.XXXXXXXX") || exit 1
                trap 'rm -r -- "$temp"' EXIT
                package_inventory "$backend" > "$temp/before" || exit 1
                # A failed lock acquisition may mean another installer was active.
                # Never claim changes observed during a failed transaction.
                "$@" || exit "$?"
                package_inventory "$backend" > "$temp/after" || exit 1
                comm -13 "$temp/before" "$temp/after" >> "$state/$backend"
        )
}

purge_packages() {
        # Remove packages attributed to Workstation rather than the entire dependency set.
        local state=/var/lib/rtd-vw-installer backend receipt name current pending
        local -a added
        [[ ! -L $state ]] || return 1
        if [[ ! -d $state ]]; then
                echo "No package receipt. Leaving untracked system packages installed."
                return
        fi

        for backend in deb rpm; do
                receipt=$state/$backend
                [[ ! -L $receipt ]] || return 1
                [[ -f $receipt ]] || continue
                current=$(package_inventory "$backend") || return 1
                pending=$(LC_ALL=C sort -u "$receipt" | LC_ALL=C comm -12 - <(printf '%s\n' "$current")) || return 1
                added=()

                while IFS= read -r name; do
                        [[ -n $name ]] || continue
                        [[ $name =~ ^[a-zA-Z0-9][a-zA-Z0-9_.+:-]*$ ]] || return 1
                        added+=("$name")
                done <<< "$pending"

                if (( ${#added[@]} )); then
                        printf 'Removing installer-added packages: %s\n' "${added[*]}"
                        # Refuse dependency cascades. Never run a global autoremove.

                        case $backend in
                                deb) dpkg --dry-run --purge "${added[@]}" && dpkg --purge "${added[@]}" || return 1 ;;
                                rpm) rpm -e --test "${added[@]}" && rpm -e "${added[@]}" || return 1 ;;
                        esac

                fi
                unlink "$receipt" || return 1
        done

        rmdir --ignore-fail-on-non-empty "$state"
}

refresh_menu() {
        # Refresh desktop registration after changing the launcher.
        if [[ -z $root ]] && command -v update-desktop-database >/dev/null; then
                update-desktop-database "$applications" || echo "Could not refresh the desktop cache." >&2
        fi
}

# Pre-receipt installations shipped these files. Avoid deleting unrelated
# files merely because they share the application's installation directory.
legacy_files() {
        # Also recognize the previous layout, so older installations can be removed.
        local -a guides=({ARCHITECTURE,CONFIGURATION_SCHEMA,GNOME_UX_PLAN,HELP,IMPLEMENTATION_PLAN,README,REQUIREMENTS,RTD_INTEGRATION,SEMANTIC_INDEX,SUPPORTED_OPERATING_SYSTEMS,TESTING}.md)
        local -a screenshots=({account,activity,add-host,attach-disk,attach-iso,auto-unattend,auto-unattend-disk,compact-classic,console,cpu-editor,cpu-settings,create-network,create-volume,credentials,debian-first-login,debian-graphical,deployment,desktop,edit-connection,guest-bundles,guest-plus,guest-tumbleweed,guest-rdp,guest-script,guest-ssh,hardware,help,host-status,install-progress,installer-zenity,local-host,machine,media,network-adapter,networks,new-machine,overview,pools,preferences,prompt-fonts,remote-console,resources,review,sizes,snapshots,spice-devices,ssh-session,template-copy,templates,terminal-font,theme-comparison,windows-media}.png)
        printf '%s\n' .gitignore install.sh rtd-workstation pyproject.toml profile.schema.json rtd-vw.desktop \
                AGENTS.md "${guides[@]}" "${guides[@]/#/doc/}" \
                packaging/{build-deb.sh,installer.css,installer.svg,prerequisites.sh,progress.sh,ubuntu-cd.asc} tools/{index,semantic_index}.py \
                image/README/1797540654759.png doc/images/{1797540654759.png,installer.svg} "${screenshots[@]/#/docs/}" "${screenshots[@]/#/doc/images/}" \
                examples/{debian-lab,interactive,server-template,ubuntu-dev}.yaml tests/test_{console,core,desktop,guest_setup,hardening,index,install,presets,processors,rdp,unattended}.py \
                rtd_vw/{__init__,__main__,answers,background,cli,cloning,console,defaults,desktop,guest_address,guest_display,guest_setup,hardware,help_viewer,icons,inventory,legacy,media,metrics,navigation,presets,processors,profile,providers,rdp,resources,rtd,services,ssh_terminal,store,target,templates,terminal_fonts,transport,unattend,widgets,wizard,workspace}.py \
                rtd_vw/ssh-strict rtd_vw/workstation.css rtd_vw/classic.css rtd_vw/rtd-vw.svg
}

remove_workstation() {
        # Remove installed files and optionally purge tracked packages.
        local mode=$1 menu=$applications/rtd-vw.desktop file dir
        local -a files=()
        echo "RTD Virtualization Workstation · ${mode#--}"
        # A staged tree must never redirect removal into the live system.

        for dir in opt opt/rtd-virtualization-workstation usr usr/local usr/local/share usr/local/share/applications; do
                if [[ -L $root/$dir ]]; then
                        echo "Refusing removal through symlink: $root/$dir" >&2
                        return 1
                fi
        done

        if [[ -d $app ]]; then
                if [[ -L $app/.rtd-files ]]; then echo "Unsafe installation receipt." >&2; return 1; fi
                if [[ -f $app/.rtd-files ]]; then
                        mapfile -t files < "$app/.rtd-files"
                elif [[ -f $app/rtd-workstation && -f $app/rtd_vw/__main__.py && -f $app/rtd-vw.desktop ]]; then
                        mapfile -t files < <(legacy_files)
                else
                        echo "No recognized installation in $app; preserving its contents."
                fi

                for dir in rtd_vw tests tools packaging doc doc/images docs image image/README examples; do
                        if [[ -L $app/$dir ]]; then
                                echo "Refusing removal through symlink: $app/$dir" >&2
                                return 1
                        fi
                done

                for file in "${files[@]}"; do
                        if [[ ! $file =~ ^((rtd_vw|tests|tools|packaging|doc|doc/images|docs|image/README|examples)/)?[^/]+$ || $file == . || $file == .. ]]; then
                                echo "Unsafe installation path: $file" >&2
                                return 1
                        fi
                done

                if (( ${#files[@]} )); then
                        echo "Removing application files from $app"

                        for file in "${files[@]}"; do
                                if [[ -f $app/$file || -L $app/$file ]]; then unlink "$app/$file"; fi
                        done

                        for dir in rtd_vw tests tools; do
                                if [[ -d $app/$dir/__pycache__ && ! -L $app/$dir/__pycache__ ]]; then
                                        find "$app/$dir/__pycache__" -maxdepth 1 -type f -name '*.pyc' -delete
                                fi
                        done

                        if [[ $mode == --purge ]]; then
                                if [[ -d $app/.venv && ! -L $app/.venv && -f $app/.venv/pyvenv.cfg ]]; then
                                        rm -r --one-file-system -- "$app/.venv"
                                fi
                                if [[ -f $app/ubuntu-cd.gpg ]]; then unlink "$app/ubuntu-cd.gpg"; fi
                        fi
                        if [[ -e $app/.venv || -e $app/ubuntu-cd.gpg ]]; then
                                printf '%s\n' "${files[@]}" > "$app/.rtd-files"
                        elif [[ -f $app/.rtd-files ]]; then
                                unlink "$app/.rtd-files"
                        fi

                        for dir in rtd_vw/__pycache__ tools/__pycache__ tests/__pycache__ rtd_vw packaging doc/images doc docs image/README image examples tests tools .; do
                                if [[ -d $app/$dir && ! -L $app/$dir ]]; then
                                        rmdir --ignore-fail-on-non-empty -- "$app/${dir%.}"
                                fi
                        done

                fi
        fi
        if [[ -f $menu && ! -L $menu ]] && grep -Fxq "Exec=$prefix/rtd-workstation" "$menu"; then
                echo "Removing desktop entry: $menu"
                unlink "$menu"
                refresh_menu
        fi
        if [[ $mode == --purge && -z $root ]]; then
                purge_packages || { echo "Package purge incomplete. Receipt retained; check dependency errors before retrying." >&2; return 1; }
        fi
        echo "Done. Guest storage and user settings were not removed."
}

install_git() {
        # The checkout and its full prerequisite helper are not available yet.
        if command -v apt-get >/dev/null; then
                "$@" apt-get update || return 1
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
        # Obtain a checkout for a streamed installation.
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
                # Collect the bootstrap transaction under the same privilege as the package manager.
                "${elevate[@]}" /bin/bash -c "$(declare -f package_inventory tracked_install install_git)
            set -euo pipefail
            tracked_install install_git"
                command -v git >/dev/null || { echo "Git installation failed." >&2; return 1; }
        fi

        checkout_tmp=$(mktemp -d -- "${TMPDIR:-/tmp}/rtd-workstation.XXXXXXXX")
        trap 'rm -r -- "$checkout_tmp" </dev/null' EXIT
        trap 'exit 129' HUP
        trap 'exit 130' INT
        trap 'exit 143' TERM
        local repo=$checkout_tmp/repo fetched
        echo "Downloading RTD Virtualization Workstation ($revision)…"
        # Do not let an enclosing repository, replacement objects or hooks change
        # what is verified. Fetch the exact object before checking out any files.
        unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_OBJECT_DIRECTORY GIT_COMMON_DIR GIT_ALTERNATE_OBJECT_DIRECTORIES
        export GIT_TERMINAL_PROMPT=0 GIT_NO_REPLACE_OBJECTS=1
        git init --quiet --template= "$repo"
        local -a checkout=(git -C "$repo" -c core.hooksPath=/dev/null)
        "${checkout[@]}" fetch --quiet --no-tags --no-recurse-submodules --depth 1 "$repository" "$revision"
        fetched=$("${checkout[@]}" rev-parse --verify 'FETCH_HEAD^{commit}')
        if [[ ! $fetched =~ ^[0-9a-f]{40}$ || ( $revision != refs/heads/master && $fetched != "$revision" ) ]]; then
                echo "Downloaded commit does not match the selected revision. Refusing installation." >&2
                return 1
        fi
        "${checkout[@]}" checkout --quiet --detach "$fetched"
        if [[ $("${checkout[@]}" rev-parse --verify HEAD) != "$fetched" ]] ||
                        ! "${checkout[@]}" diff-index --quiet "$fetched" --; then
                echo "Checkout verification failed. Refusing installation." >&2
                return 1
        fi
        echo "Installing verified checkout: $fetched"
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
        # Standalone downloads follow master. A checkout uses its local files.
        revision=refs/heads/master

        case ${1:-} in
                --revision)
                        if [[ ! ${2:-} =~ ^[0-9a-fA-F]{40}$ ]]; then
                                echo "Supply a trusted full 40-character commit ID after --revision." >&2
                                exit 2
                        fi
                        revision=${2,,}
                        source_dir=
                        shift 2 ;;
                --development)
                        # Keep the existing way to request a fresh checkout from a local tree.
                        source_dir=
                        shift ;;
        esac

        case ${1:-} in
                --help|-h)
                        echo "Usage: sudo ./install.sh              Install or upgrade"
                        echo "       bash install.sh --revision SHA  Fetch and verify a full commit ID"
                        echo "       bash install.sh --development   Fetch master even from a checkout"
                        echo "       Standalone default: latest commit on master"
                        echo "       ./install.sh --check           Check requirements (read only)"
                        echo "       sudo ./install.sh --repair     Install missing prerequisites, including RDP support"
                        echo "       sudo ./install.sh --uninstall  Remove application files and the menu entry"
                        echo "       sudo ./install.sh --purge      Also remove private runtime, signing key and tracked new packages"
                        echo "Neither removal option deletes guest disks or user settings."
                        exit 0 ;;
                --check|--repair|--uninstall|--purge|'') ;;
                *) echo "Unknown option: $1. See --help." >&2; exit 2 ;;
        esac

        if (( $# > 1 )); then echo "Too many arguments. See --help." >&2; exit 2; fi
        if [[ -n $root && ( ${1:-} == --check || ${1:-} == --repair ) ]]; then
                echo "$1 targets the running system. Unset DESTDIR first." >&2
                exit 2
        fi
        if [[ -n $root && ( $root != /* || $(realpath -m -- "$root") == / ) ]]; then
                echo "DESTDIR must be an absolute staging path other than /." >&2
                exit 1
        fi
        app=$root$prefix
        applications=$root/usr/local/share/applications
        if [[ ${1:-} == --uninstall || ${1:-} == --purge ]]; then
                if [[ -z $root && $EUID != 0 ]]; then
                        echo "Run sudo ./install.sh $1 to remove the system installation." >&2
                        exit 1
                fi
                export PATH=/usr/sbin:/usr/bin:/sbin:/bin
                cd /
                remove_workstation "$1"
                exit 0
        fi
        if [[ -z $source_dir || ! -f $source_dir/packaging/prerequisites.sh || ! -f $source_dir/rtd_vw/__main__.py ]]; then
                bootstrap "$@" </dev/null
                exit 0
        fi
        if [[ -z $root && $EUID != 0 && ${1:-} != --check ]]; then
                echo "Run sudo ./install.sh to install for all users." >&2
                exit 1
        fi

        cd -- "$source_dir"
        if [[ -L $app || ( $source_dir -ef $app && ${1:-} != --check && ${1:-} != --repair ) ]]; then
                echo "Install from a separate checkout into a non-symlink directory." >&2
                exit 1
        fi

        if [[ -z $root ]]; then export PATH=/usr/sbin:/usr/bin:/sbin:/bin; fi
        if [[ ${1:-} != --check ]]; then
                # shellcheck source=packaging/progress.sh
                source ./packaging/progress.sh
                entry=
                trap 'finish_progress "$?"; if [[ -n $entry && -f $entry ]]; then unlink "$entry"; fi' EXIT
                install_progress 0
        fi
        if [[ -z $root ]]; then
                # shellcheck source=packaging/prerequisites.sh
                source ./packaging/prerequisites.sh
                ensure_prerequisites "${1:-install}"
                echo "Prerequisite checks passed."
                if [[ ${1:-} == --check ]]; then exit 0; fi
                if [[ ${1:-} == --repair ]]; then
                        install_progress 3
                        exit 0
                fi
        fi

        install_progress 3
        # Copy the working sources, not Git metadata, virtual environments, caches,
        # downloaded packages or unrelated files from the developer's checkout.
        mkdir -p -- "$app" "$applications"
        if [[ -L $app/.rtd-files ]]; then echo "Unsafe installation receipt." >&2; exit 1; fi
        if [[ ! -e $app/.rtd-files && -f $app/rtd-workstation && -f $app/rtd_vw/__main__.py ]]; then
                legacy_files > "$app/.rtd-files"
        fi

        for file in .gitignore ./*.md doc/*.md pyproject.toml profile.schema.json rtd-vw.desktop packaging/{ubuntu-cd.asc,installer.css} \
                        rtd_vw/*.py rtd_vw/*.css rtd_vw/rtd-vw.svg doc/images/*.png doc/images/installer.svg examples/*.yaml tests/*.py; do
                install -D -m 644 -- "$file" "$app/$file"
                printf '%s\n' "${file#./}" >> "$app/.rtd-files"
        done

        for file in install.sh rtd-workstation rtd_vw/ssh-strict packaging/*.sh tools/{index,semantic_index}.py; do
                install -D -m 755 -- "$file" "$app/$file"
                printf '%s\n' "${file#./}" >> "$app/.rtd-files"
        done

        # Only retire the known, previously shipped helper. Never remove an
        # untracked file or a locally edited copy just because the name matches.
        obsolete=rtd_vw/guest_setup.py
        if [[ ! -e $source_dir/$obsolete && -f $app/$obsolete && ! -L $app/$obsolete ]] &&
                        grep -Fxq "$obsolete" "$app/.rtd-files" &&
                        [[ $(sha256sum < "$app/$obsolete" | cut -d' ' -f1) == cda639b242808335b401868824a624d6275d7f008b041434f08d326ad0fb37c9 ]]; then
                unlink "$app/$obsolete"
                sed -i '\|^rtd_vw/guest_setup\.py$|d' "$app/.rtd-files"
        fi

        sort -u -o "$app/.rtd-files" "$app/.rtd-files"
        install_progress 4
        # One XDG desktop entry serves both GNOME and KDE. Leave the packaged
        # desktop template in the installation unchanged.
        entry=$(mktemp "$applications/.rtd-vw.XXXXXX.desktop")
        sed "s|^Exec=.*|Exec=$prefix/rtd-workstation|; s|^Icon=.*|Icon=$prefix/rtd_vw/rtd-vw.svg|" "$app/rtd-vw.desktop" > "$entry"
        if command -v desktop-file-validate >/dev/null; then
                desktop-file-validate "$entry"
        fi
        chmod 644 "$entry"
        mv -fT -- "$entry" "$applications/rtd-vw.desktop"
        refresh_menu
        install_progress 5
        stop_viewer
        trap - EXIT
        printf 'Installed in %s\nMenu entry: %s/rtd-vw.desktop\n' "$app" "$applications"
}
